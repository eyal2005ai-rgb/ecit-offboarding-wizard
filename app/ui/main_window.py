"""Main window: ECIT sidebar with the wizard steps, sign-in bar, wizard pages."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QFrame, QGroupBox, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
                               QStackedWidget, QVBoxLayout, QWidget)

from .. import audit
from .. import connections as cx
from ..auth import AuthSession
from ..config import APP_NAME, APP_VERSION
from ..graph import GraphClient, GraphError
from ..tasks import offboarding as acct
from ..tasks import script as ps
from ..tasks import wizard as wz
from .common import AboutDialog, brand_footer, logo_label, run_in_background

STYLE = """
#sidebar { background: #0d2747; }
#sidebar QPushButton { color: #e8eef7; background: transparent; border: none; text-align: left;
                       padding: 9px 14px; font-size: 13px; border-radius: 6px; }
#sidebar QPushButton:hover:enabled { background: #1b3d68; }
#sidebar QLabel#stepLabel { color: #6f84a3; padding: 7px 14px; font-size: 13px; border-radius: 6px; }
#sidebar QLabel#stepLabel[current="true"] { color: white; background: #2a5a96; font-weight: bold; }
#sidebar QLabel#stepLabel[done="true"] { color: #c9d6ea; }
#sidebarTitle { color: #9fb3d1; font-size: 11px; padding: 10px 14px 2px 14px; }
#brandFooter { font-size: 10px; padding: 8px; }
#topbar { background: #f3f5f8; border-bottom: 1px solid #dde3ea; }
#navbar { border-top: 1px solid #dde3ea; }
QPushButton#dangerButton:enabled { background: #c62828; color: white; border-radius: 4px; padding: 4px 12px; min-width: 160px; min-height: 22px; }
QPushButton#primaryButton:enabled { background: #2a5a96; color: white; border-radius: 4px; padding: 4px 12px; min-width: 90px; min-height: 22px; }
QGroupBox { font-weight: bold; margin-top: 8px; }
"""

STEP_NAMES = ["Employee", "Account lock", "Groups, devices & licences", "Mailbox & OneDrive",
              "Review & run", "Done"]
P_EMPLOYEE, P_ACCOUNT, P_ACCESS, P_MAILBOX, P_REVIEW, P_DONE = range(6)


def _hint(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setStyleSheet("color:#555; font-weight:normal;")
    return lbl


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {APP_VERSION} — by ECIT")
        self.resize(1120, 800)
        self.setStyleSheet(STYLE)

        self.auth: AuthSession | None = None
        self.graph: GraphClient | None = None
        self.admin_upn = ""
        self.tenant: dict = {}
        self.user: dict | None = None
        self.snap: wz.Snapshot | None = None
        self.opts: wz.Options | None = None
        self.report_path: Path | None = None
        self.script_path: Path | None = None
        self._busy = False

        root = QWidget()
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        h.addWidget(self._build_sidebar())
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        right.addWidget(self._build_topbar())
        self.pages = QStackedWidget()
        for build in (self._page_employee, self._page_account, self._page_access, self._page_mailbox,
                      self._page_review, self._page_done):
            page = build()
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setWidget(page)
            self.pages.addWidget(scroll)
        wrap = QWidget()
        wl = QVBoxLayout(wrap)
        wl.setContentsMargins(18, 12, 18, 6)
        wl.addWidget(self.pages)
        right.addWidget(wrap, 1)
        right.addWidget(self._build_navbar())
        h.addLayout(right, 1)
        self.setCentralWidget(root)
        self._reload_connections(cx.last_used())
        self.go(P_EMPLOYEE)
        self._update_signin_ui()

    # ================================================================== chrome
    def _build_sidebar(self) -> QWidget:
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(270)
        v = QVBoxLayout(side)
        v.setContentsMargins(10, 14, 10, 8)
        v.addWidget(logo_label(56))
        t = QLabel("OFFBOARDING STEPS")
        t.setObjectName("sidebarTitle")
        v.addWidget(t)
        self.step_labels: list[QLabel] = []
        for i, name in enumerate(STEP_NAMES, 1):
            lbl = QLabel(f"{i}.  {name}")
            lbl.setObjectName("stepLabel")
            self.step_labels.append(lbl)
            v.addWidget(lbl)
        v.addStretch(1)
        about = QPushButton("About && license")
        about.clicked.connect(lambda: AboutDialog(self).exec())
        v.addWidget(about)
        v.addWidget(brand_footer())
        return side

    def _build_topbar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("topbar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(18, 8, 18, 8)
        h.addWidget(QLabel("Tenant:"))
        self.conn_combo = QComboBox()
        self.conn_combo.setMinimumWidth(200)
        h.addWidget(self.conn_combo)
        self.conn_btn = QPushButton("Connections…")
        self.conn_btn.setToolTip("Add or edit the app registration for each tenant you manage")
        self.conn_btn.clicked.connect(self.manage_connections)
        h.addWidget(self.conn_btn)
        self.signin_label = QLabel()
        h.addWidget(self.signin_label, 1)
        self.signin_btn = QPushButton()
        self.signin_btn.clicked.connect(self.toggle_sign_in)
        h.addWidget(self.signin_btn)
        return bar

    def _build_navbar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("navbar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(18, 8, 18, 10)
        self.status = QLabel()
        self.status.setStyleSheet("color:#555")
        h.addWidget(self.status, 1)
        self.back_btn = QPushButton("Back")
        self.back_btn.clicked.connect(self.back)
        self.next_btn = QPushButton("Next")
        self.next_btn.setObjectName("primaryButton")
        self.next_btn.clicked.connect(self.next)
        h.addWidget(self.back_btn)
        h.addWidget(self.next_btn)
        return bar

    # ================================================================== pages
    def _page_employee(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel("<h2>Who is leaving?</h2>"))
        welcome = _hint(
            "First time? Click <b>Connections…</b> at the top and follow the steps to register the app in "
            "your own tenant (about 5 minutes), then <b>Sign in</b> with an admin account. "
            "Nothing changes in Microsoft 365 until you review the plan and type the employee's address "
            "to confirm.")
        welcome.setTextFormat(Qt.RichText)
        lay.addWidget(welcome)
        row = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Name or email, e.g. dana or dana@contoso.com")
        self.search_edit.returnPressed.connect(self.do_search)
        self.search_btn = QPushButton("Search")
        self.search_btn.clicked.connect(self.do_search)
        row.addWidget(self.search_edit)
        row.addWidget(self.search_btn)
        lay.addLayout(row)
        self.results = QListWidget()
        self.results.setMaximumHeight(140)
        self.results.currentItemChanged.connect(self.on_pick)
        lay.addWidget(self.results)
        self.user_card = QLabel("No employee selected.")
        self.user_card.setWordWrap(True)
        self.user_card.setTextFormat(Qt.RichText)
        self.user_card.setStyleSheet("background:#f7f9fc; border:1px solid #dde3ea; padding:10px;")
        lay.addWidget(self.user_card)
        lay.addStretch(1)
        return w

    def _page_account(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel("<h2>Lock the account</h2>"))
        lay.addWidget(_hint("Recommended: keep all four. Sessions are revoked last, so anything issued "
                            "while the wizard runs is cut off too."))
        self.step_boxes: dict[str, QCheckBox] = {}
        for sid in wz.ACCOUNT_STEPS:
            lay.addLayout(self._step_box(sid, True))
        self.synced_note = _hint("")
        self.synced_note.setStyleSheet("color:#b26a00; font-weight:normal;")
        lay.addWidget(self.synced_note)
        lay.addStretch(1)
        return w

    def _page_access(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel("<h2>Groups, devices and licences</h2>"))

        g1 = QGroupBox("Groups and Teams")
        l1 = QVBoxLayout(g1)
        l1.addLayout(self._step_box(wz.STEP_GROUPS, True))
        self.groups_list = QListWidget()
        self.groups_list.setMaximumHeight(150)
        l1.addWidget(self.groups_list)
        lay.addWidget(g1)

        g2 = QGroupBox("Devices (for your information)")
        l2 = QVBoxLayout(g2)
        self.devices_list = QListWidget()
        self.devices_list.setMaximumHeight(90)
        l2.addWidget(self.devices_list)
        l2.addWidget(_hint("The wizard doesn't change devices. Collect the laptop and phone, and if needed "
                           "disable them in the Entra admin center or retire / wipe them in Intune. "
                           "They are listed in the PDF report."))
        lay.addWidget(g2)

        g3 = QGroupBox("Licences")
        l3 = QVBoxLayout(g3)
        l3.addLayout(self._step_box(wz.STEP_LICENSES, False))
        self.licenses_list = QListWidget()
        self.licenses_list.setMaximumHeight(80)
        l3.addWidget(self.licenses_list)
        l3.addWidget(_hint("If you convert the mailbox to shared (next page), the licences are removed by the "
                           "script after the conversion, so no email is lost."))
        lay.addWidget(g3)
        lay.addStretch(1)
        return w

    def _step_box(self, sid: str, checked: bool) -> QVBoxLayout:
        box = QVBoxLayout()
        box.setSpacing(0)
        cb = QCheckBox(wz.TITLES[sid])
        cb.setChecked(checked)
        self.step_boxes[sid] = cb
        box.addWidget(cb)
        hint = _hint(wz.DESCRIPTIONS[sid])
        hint.setContentsMargins(24, 0, 0, 6)
        box.addWidget(hint)
        return box

    def _page_mailbox(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel("<h2>Mailbox and OneDrive</h2>"))
        lay.addWidget(_hint("Microsoft Graph can't change these, so the wizard writes a PowerShell script for "
                            "them. You review it and run it yourself after the wizard finishes."))
        g = QGroupBox("Mailbox")
        f = QVBoxLayout(g)
        self.convert_cb = QCheckBox("Convert to a shared mailbox (keeps all email; no licence needed up to 50 GB)")
        self.convert_cb.setChecked(True)
        f.addWidget(self.convert_cb)
        self.hide_cb = QCheckBox("Hide from the address book")
        self.hide_cb.setChecked(True)
        f.addWidget(self.hide_cb)
        self.dl_cb = QCheckBox("Remove from distribution lists and mail-enabled security groups")
        self.dl_cb.setChecked(True)
        f.addWidget(self.dl_cb)
        self.reply_cb = QCheckBox("Turn on an automatic reply:")
        f.addWidget(self.reply_cb)
        self.reply_edit = QPlainTextEdit()
        self.reply_edit.setMaximumHeight(80)
        self.reply_cb.toggled.connect(self.reply_edit.setEnabled)
        self.reply_edit.setEnabled(False)
        f.addWidget(self.reply_edit)
        fw = QFormLayout()
        self.forward_edit = QLineEdit()
        self.forward_edit.setPlaceholderText("optional, e.g. manager@contoso.com")
        fw.addRow("Forward new email to:", self.forward_edit)
        f.addLayout(fw)
        lay.addWidget(g)

        g2 = QGroupBox("Hand over to a colleague")
        f2 = QVBoxLayout(g2)
        form = QFormLayout()
        self.delegate_edit = QLineEdit()
        self.delegate_edit.setPlaceholderText("Email of the manager or colleague")
        form.addRow("Person who takes over:", self.delegate_edit)
        f2.addLayout(form)
        self.mailbox_cb = QCheckBox("Give them full access to the mailbox (it appears in their Outlook)")
        self.mailbox_cb.setChecked(True)
        self.onedrive_cb = QCheckBox("Give them access to the OneDrive files (needs Windows to run that part)")
        self.onedrive_cb.setChecked(True)
        f2.addWidget(self.mailbox_cb)
        f2.addWidget(self.onedrive_cb)
        lay.addWidget(g2)
        lay.addStretch(1)
        return w

    def _page_review(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel("<h2>Review and run</h2>"))
        lay.addWidget(_hint("This is a preview: nothing has changed yet. Check the employee, the tenant and "
                            "every line, then click Run."))
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        lay.addWidget(self.preview, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.run_btn = QPushButton("Run offboarding…")
        self.run_btn.setObjectName("dangerButton")
        self.run_btn.clicked.connect(self.do_run)
        row.addWidget(self.run_btn)
        lay.addLayout(row)
        return w

    def _page_done(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.done_title = QLabel("<h2>Done</h2>")
        lay.addWidget(self.done_title)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        lay.addWidget(self.log, 1)
        row = QHBoxLayout()
        self.report_btn = QPushButton("Open PDF report")
        self.report_btn.clicked.connect(lambda: self._open(self.report_path))
        self.script_btn = QPushButton("Open PowerShell script")
        self.script_btn.clicked.connect(lambda: self._open(self.script_path))
        self.folder_btn = QPushButton("Open reports folder")
        self.folder_btn.clicked.connect(lambda: self._open(self.report_path.parent if self.report_path else None))
        self.again_btn = QPushButton("Offboard another employee")
        self.again_btn.clicked.connect(self.start_over)
        for b in (self.report_btn, self.script_btn, self.folder_btn):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.again_btn)
        lay.addLayout(row)
        return w

    # ================================================================== navigation
    def go(self, idx: int):
        self.pages.setCurrentIndex(idx)
        for i, lbl in enumerate(self.step_labels):
            lbl.setProperty("current", i == idx)
            lbl.setProperty("done", i < idx)
            lbl.style().unpolish(lbl)
            lbl.style().polish(lbl)
        self.refresh_buttons()

    def back(self):
        idx = self.pages.currentIndex()
        if idx > P_EMPLOYEE and idx < P_DONE:
            self.go(idx - 1)

    def next(self):
        idx = self.pages.currentIndex()
        if idx == P_MAILBOX:
            self.prepare_review()
        elif idx < P_REVIEW:
            self.go(idx + 1)

    def refresh_buttons(self):
        idx = self.pages.currentIndex()
        signed = self.graph is not None
        self.search_btn.setEnabled(signed and not self._busy)
        self.back_btn.setVisible(P_EMPLOYEE < idx < P_DONE)
        self.back_btn.setEnabled(not self._busy)
        self.next_btn.setVisible(idx < P_REVIEW)
        self.next_btn.setText("Preview" if idx == P_MAILBOX else "Next")
        self.next_btn.setEnabled(not self._busy and self.snap is not None)
        self.run_btn.setEnabled(not self._busy and idx == P_REVIEW and self.opts is not None)
        self.report_btn.setEnabled(self.report_path is not None)
        self.folder_btn.setEnabled(self.report_path is not None)
        self.script_btn.setEnabled(self.script_path is not None)

    def set_busy(self, busy: bool, text: str = ""):
        self._busy = busy
        self.status.setText(text)
        self.refresh_buttons()

    def start_over(self):
        self.user = self.snap = self.opts = None
        self.report_path = self.script_path = None
        self.results.clear()
        self.search_edit.clear()
        self.user_card.setText("No employee selected.")
        self.preview.clear()
        self.log.clear()
        self.go(P_EMPLOYEE)

    # ================================================================== employee
    def do_search(self):
        text = self.search_edit.text().strip()
        if len(text) < 2 or self.graph is None:
            return
        self.set_busy(True, "Searching…")
        self.results.clear()
        graph = self.graph
        run_in_background(lambda _p: graph.search_users(text), self.on_results, self.on_error)

    def on_results(self, users):
        self.set_busy(False)
        if not users:
            self.results.addItem("No users found.")
            return
        for u in users:
            state = "" if u.get("accountEnabled", True) else "  [blocked]"
            item = QListWidgetItem(f"{u.get('displayName')} — {u.get('userPrincipalName')}{state}")
            item.setData(Qt.UserRole, u)
            self.results.addItem(item)

    def on_pick(self, item, _prev=None):
        u = item.data(Qt.UserRole) if item else None
        self.user, self.snap, self.opts = u, None, None
        self.refresh_buttons()
        if not u:
            self.user_card.setText("No employee selected.")
            return
        try:
            warnings = acct.validate_target(u, self.admin_upn)
        except acct.TargetNotAllowed as e:
            self.user = None
            self.user_card.setText(f"<span style='color:#c62828'><b>{e}</b></span>")
            return
        self.user_card.setText(f"<b>{_h(u.get('displayName'))}</b> &lt;{_h(u.get('userPrincipalName'))}&gt;"
                               "<br/>Reading groups, licences and devices…")
        self._warnings = warnings
        self.set_busy(True, "Taking a snapshot of the account (read-only)…")
        graph = self.graph
        run_in_background(lambda p: wz.take_snapshot(graph, u, p), self.on_snapshot, self.on_error,
                          self.status.setText)

    def on_snapshot(self, snap: wz.Snapshot):
        if self.user is None or snap.user.get("id") != self.user.get("id"):
            return  # the admin picked someone else meanwhile
        self.snap = snap
        self.set_busy(False)
        u = snap.user
        role = " · ".join(x for x in (u.get("jobTitle"), u.get("department")) if x)
        mgr = snap.manager or {}
        card = (f"<b>{_h(u.get('displayName'))}</b> &lt;{_h(u.get('userPrincipalName'))}&gt;<br/>{_h(role)}<br/>"
                f"Sign-in: {'enabled' if u.get('accountEnabled', True) else 'BLOCKED'} · "
                f"Manager: {_h(mgr.get('displayName') or '—')}<br/>"
                f"{len(snap.groups)} group(s) · {len(snap.licenses)} licence(s) · {len(snap.devices)} device(s) · "
                f"{len(snap.methods)} MFA method(s)")
        for w in self._warnings:
            card += f"<br/><span style='color:#b26a00'>⚠ {_h(w)}</span>"
        if snap.synced:
            card += ("<br/><span style='color:#b26a00'>⚠ Synced from on-premises AD: block sign-in and the "
                     "password reset must also be done in Active Directory.</span>")
        if snap.roles:
            card += (f"<br/><span style='color:#c62828'>⚠ Has admin roles: {_h(', '.join(snap.roles))}. "
                     "Removing MFA from an admin needs Privileged Authentication Administrator.</span>")
        for n in snap.notes:
            card += f"<br/><span style='color:#777'>{_h(n)}</span>"
        card += "<br/><br/>Click <b>Next</b> to choose what to do."
        self.user_card.setText(card)
        self._fill_lists(snap)

    def _fill_lists(self, snap: wz.Snapshot):
        self.synced_note.setText("This account is synced from on-premises Active Directory: also disable it "
                                 "and reset its password there, or the next sync may undo the change."
                                 if snap.synced else "")
        self.groups_list.clear()
        for g in snap.groups:
            mark = "✓" if g.removable else ("→ script" if g.via_script else "✗ skip")
            item = QListWidgetItem(f"{mark}   {g.name}  ({g.kind})" + (f" — {g.note}" if g.note else ""))
            self.groups_list.addItem(item)
        if not snap.groups:
            self.groups_list.addItem("Not a member of any group.")
        self.devices_list.clear()
        for d in snap.devices:
            self.devices_list.addItem(f"{d.name}  ({d.os}) — {'enabled' if d.enabled else 'disabled'}"
                                      + ("" if d.cloud_managed else " — hybrid-joined"))
        if not snap.devices:
            self.devices_list.addItem("No devices registered to this user.")
        self.licenses_list.clear()
        for lic in snap.licenses:
            self.licenses_list.addItem(lic.name + ("" if lic.direct else
                                                   f"  — via group {', '.join(lic.via_groups)}"))
        if not snap.licenses:
            self.licenses_list.addItem("No licences.")
        mgr = snap.manager or {}
        self.delegate_edit.setText(mgr.get("userPrincipalName") or "")
        org = self.tenant.get("displayName") or "the company"
        name = snap.user.get("displayName") or ""
        contact = mgr.get("mail") or mgr.get("userPrincipalName") or ""
        self.reply_edit.setPlainText(
            f"Thank you for your email. {name} is no longer with {org}."
            + (f" Please contact {mgr.get('displayName')} at {contact}." if contact else ""))

    # ================================================================== review / run
    def collect_options(self) -> wz.Options:
        return wz.Options(
            steps={sid for sid, cb in self.step_boxes.items() if cb.isChecked()},
            convert_shared=self.convert_cb.isChecked(),
            delegate=self.delegate_edit.text().strip(),
            grant_mailbox=self.mailbox_cb.isChecked() and bool(self.delegate_edit.text().strip()),
            grant_onedrive=self.onedrive_cb.isChecked() and bool(self.delegate_edit.text().strip()),
            auto_reply=self.reply_edit.toPlainText() if self.reply_cb.isChecked() else "",
            forward_to=self.forward_edit.text().strip(),
            hide_from_gal=self.hide_cb.isChecked(),
            remove_distribution_lists=self.dl_cb.isChecked(),
        )

    def prepare_review(self):
        opts = self.collect_options()
        problems = wz.validate_options(opts, self.snap, self.admin_upn)
        if problems:
            QMessageBox.warning(self, "Check your choices", "\n\n".join(problems))
            return
        self.set_busy(True, "Checking…")
        graph, delegate = self.graph, opts.delegate

        def work(_p):
            if delegate and (opts.grant_mailbox or opts.grant_onedrive):
                try:
                    found = graph.get_user(delegate)
                except GraphError as e:
                    if e.status == 404:
                        raise ValueError(f"No user {delegate} was found in this tenant.") from e
                    raise
                if found.get("accountEnabled") is False:
                    raise ValueError(f"{delegate} is blocked from signing in — choose someone else.")
            return wz.build_plan(self.snap, opts)

        def done(plan):
            self.set_busy(False)
            self.opts = opts
            u = self.snap.user
            lines = ["PREVIEW — nothing has been changed yet.",
                     f"Tenant: {self.tenant.get('displayName', '')}",
                     f"Employee: {u.get('displayName')} <{u.get('userPrincipalName')}>", ""]
            for i, p in enumerate(plan, 1):
                lines.append(f"{i}. {p.title}")
                lines += [f"     • {a}" for a in p.actions]
            lines += ["", "A PDF report with a snapshot of the account before the changes is saved when "
                          "you run."]
            self.preview.setPlainText("\n".join(lines))
            self.go(P_REVIEW)

        run_in_background(work, done, self.on_error)

    def do_run(self):
        u = self.snap.user
        upn = u.get("userPrincipalName", "")
        text, ok = QInputDialog.getText(
            self, "Confirm offboarding",
            f"This changes {u.get('displayName')}'s account in Microsoft 365 now.\n"
            f"Some changes cannot be undone automatically.\n\n"
            f"Type the user's email address to confirm:\n{upn}")
        if not ok:
            return
        if text.strip().lower() != upn.lower():
            QMessageBox.warning(self, "Not confirmed", "The address you typed does not match. Nothing was changed.")
            return
        self.log.clear()
        self.done_title.setText("<h2>Running…</h2>")
        self.go(P_DONE)
        self.again_btn.setEnabled(False)
        self.set_busy(True, "Working — don't close the app.")
        graph, snap, opts = self.graph, self.snap, self.opts
        run_in_background(lambda progress: wz.execute(graph, snap, opts, progress),
                          self.on_done, self.on_run_error, self.log.appendPlainText)

    def on_done(self, results):
        snap, opts = self.snap, self.opts
        record = audit.build_record("offboarding", self.tenant, self.admin_upn, snap.user, results,
                                    snapshot=snap.as_dict(), options=_opts_dict(opts))
        stem = audit.report_stem(record)
        try:
            folder = audit.audit_dir()
            if opts.needs_script(snap):
                path = folder / f"{stem}.ps1"
                path.write_text(ps.build_script(snap, opts, self.tenant, self.admin_upn, path.name),
                                encoding="utf-8-sig")
                self.script_path = path
                record["script"] = str(path)
            audit.append_jsonl(record)
            self.report_path = audit.write_pdf(record)
            self.log.appendPlainText(f"\nReport saved: {self.report_path}")
            if self.script_path:
                self.log.appendPlainText(f"PowerShell script saved: {self.script_path}\n"
                                         "Next step: open the script, check it, and run it in PowerShell 7 "
                                         "(instructions are at the top of the script).")
        except Exception as e:  # never lose the on-screen result because of the report
            self.log.appendPlainText(f"\nCould not save the report or script: {e}")
        problems = [r for r in results if r.status.value in ("Failed", "Partly done")]
        self.done_title.setText("<h2>Finished with problems — see below</h2>" if problems
                                else "<h2>Offboarding done</h2>")
        self.log.appendPlainText("\nFinished with problems — see above." if problems else "\nFinished.")
        self.again_btn.setEnabled(True)
        self.set_busy(False)

    def on_run_error(self, message: str):
        self.log.appendPlainText(f"Error: {message}")
        self.done_title.setText("<h2>Stopped with an error</h2>")
        self.again_btn.setEnabled(True)
        self.set_busy(False)

    def on_error(self, message: str):
        self.set_busy(False)
        QMessageBox.warning(self, APP_NAME, message)

    def _open(self, path):
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    # ================================================================== sign-in
    def toggle_sign_in(self):
        if self.auth and self.auth.signed_in:
            if self._busy:
                return
            self.auth.sign_out()
            self.graph, self.admin_upn, self.tenant = None, "", {}
            self.start_over()
            self._update_signin_ui()
            return
        conn = self.conn_combo.currentData()
        if not conn:
            if not self.manage_connections():
                return
            conn = self.conn_combo.currentData()
            if not conn:
                return
        problems = cx.validate(conn)
        if problems:
            QMessageBox.warning(self, "Check the connection", "\n\n".join(problems))
            self.manage_connections(conn["name"])
            return
        cx.set_last(conn["name"])
        self.auth = AuthSession(conn["client_id"], cx.authority(conn))
        self.signin_btn.setEnabled(False)
        self.signin_label.setText("Signing in — complete the sign-in in your browser…")

        def work(_p):
            self.auth.sign_in()
            g = GraphClient(self.auth.token)
            return g, g.me(), g.organization()

        run_in_background(work, self._signed_in, self._sign_in_failed)

    def manage_connections(self, select: str = "") -> bool:
        from .connection_dialog import ConnectionDialog
        dlg = ConnectionDialog(self, select or (self.conn_combo.currentText() if self.conn_combo.currentData() else ""))
        ok = dlg.exec() == ConnectionDialog.Accepted
        self._reload_connections(getattr(dlg, "selected_name", "") if ok else "")
        return ok

    def _reload_connections(self, select: str = ""):
        select = select or (self.conn_combo.currentText() if self.conn_combo.count() else cx.last_used())
        self.conn_combo.clear()
        items = cx.load_all()
        for c in items:
            self.conn_combo.addItem(c["name"], c)
        if not items:
            self.conn_combo.addItem("(no tenant yet: click Connections…)", None)
        idx = next((i for i, c in enumerate(items) if c["name"].lower() == (select or "").lower()), 0)
        self.conn_combo.setCurrentIndex(idx)

    def _signed_in(self, result):
        self.graph, me, org = result
        self.admin_upn = me.get("userPrincipalName", "")
        self.tenant = org or {}
        self.signin_btn.setEnabled(True)
        self.start_over()
        self._update_signin_ui()
        self.search_edit.setFocus()

    def _sign_in_failed(self, msg: str):
        self.signin_btn.setEnabled(True)
        self._update_signin_ui()
        QMessageBox.critical(self, "Sign-in failed", msg)

    def _update_signin_ui(self):
        if self.graph:
            self.signin_label.setText(f"Signed in as <b>{_h(self.admin_upn)}</b> · Tenant: "
                                      f"<b>{_h(self.tenant.get('displayName', '?'))}</b>")
            self.signin_btn.setText("Sign out")
            self.conn_combo.setEnabled(False)
            self.conn_btn.setEnabled(False)
        else:
            self.conn_combo.setEnabled(True)
            self.conn_btn.setEnabled(True)
            self.signin_label.setText("Not signed in")
            self.signin_btn.setText("Sign in")
        self.refresh_buttons()


def _h(text) -> str:
    return (str(text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _opts_dict(opts: wz.Options) -> dict:
    return {"steps": sorted(opts.steps), "convert_shared": opts.convert_shared, "delegate": opts.delegate,
            "grant_mailbox": opts.grant_mailbox, "grant_onedrive": opts.grant_onedrive,
            "auto_reply": bool(opts.auto_reply.strip()), "forward_to": opts.forward_to,
            "hide_from_gal": opts.hide_from_gal, "remove_distribution_lists": opts.remove_distribution_lists}
