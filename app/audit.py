"""Audit trail: one JSON line per run + a branded PDF report."""
from __future__ import annotations

import json
import platform
import re
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

from .config import (APP_NAME, APP_VERSION, BRAND_LINE, EULA_VERSION, PUBLISHER, REPORT_TITLE,
                     audit_dir, resource_path)
from .tasks.base import Status, StepResult


def build_record(task_id: str, tenant: dict, admin_upn: str, target: dict,
                 results: list[StepResult], snapshot: dict | None = None,
                 script_path: str = "", options: dict | None = None) -> dict:
    now = datetime.now(timezone.utc)
    return {
        "app": APP_NAME, "version": APP_VERSION, "eula_version": EULA_VERSION,
        "task": task_id,
        "time_utc": now.isoformat(timespec="seconds"),
        "time_local": now.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z"),
        "computer": platform.node(),
        "tenant": {"id": tenant.get("id", ""), "name": tenant.get("displayName", "")},
        "admin": admin_upn,
        "target": {"id": target.get("id"), "name": target.get("displayName"),
                   "upn": target.get("userPrincipalName")},
        "snapshot": snapshot or {},
        "options": options or {},
        "results": [{**asdict(r), "status": r.status.value} for r in results],
        "script": script_path,
    }


def append_jsonl(record: dict, folder: Path | None = None) -> Path:
    folder = folder or audit_dir()
    path = folder / "audit-log.jsonl"
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return path


_STATUS_COLOR = {
    Status.OK.value: colors.HexColor("#1e7d32"),
    Status.PARTIAL.value: colors.HexColor("#b26a00"),
    Status.FAILED.value: colors.HexColor("#c62828"),
    Status.SKIPPED.value: colors.HexColor("#616161"),
}


def _esc(text) -> str:
    return (str(text if text is not None else "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def report_stem(record: dict) -> str:
    stamp = record["time_utc"].replace(":", "").replace("-", "")[:15]
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", record["target"]["upn"] or "user")[:60]
    return f"offboarding_{safe}_{stamp}"


def write_pdf(record: dict, folder: Path | None = None) -> Path:
    folder = folder or audit_dir()
    path = folder / f"{report_stem(record)}.pdf"

    styles = getSampleStyleSheet()
    small = ParagraphStyle("small", parent=styles["Normal"], fontSize=8, textColor=colors.grey)
    cell = ParagraphStyle("cell", parent=styles["Normal"], fontSize=9, leading=11)
    h4 = styles["Heading4"]
    story = []

    logo = resource_path("ecit_logo.png")
    header_left = (Image(str(logo), width=38 * mm, height=14 * mm, kind="proportional") if logo.exists()
                   else Paragraph("<b>ECIT</b>", styles["Title"]))
    header = Table([[header_left, Paragraph(f"<b>{APP_NAME}</b><br/>{REPORT_TITLE}", styles["Heading3"])]],
                   colWidths=[50 * mm, 120 * mm])
    header.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    story += [header, Spacer(1, 6 * mm)]

    t = record["target"]
    info = [
        ["Employee", f"{t['name']} ({t['upn']})"],
        ["Tenant", f"{record['tenant']['name']} ({record['tenant']['id']})"],
        ["Performed by", record["admin"]],
        ["Date & time", f"{record['time_local']}  (UTC {record['time_utc']})"],
        ["Computer", record["computer"]],
        ["App version", f"{APP_NAME} {record['version']}"],
    ]
    story += [_kv_table(info, cell), Spacer(1, 6 * mm)]

    # ---- results
    story.append(Paragraph("<b>What was done</b>", h4))
    rows = [[Paragraph("<b>Step</b>", cell), Paragraph("<b>Result</b>", cell), Paragraph("<b>Details</b>", cell)]]
    for r in record["results"]:
        detail = _esc(r["detail"])
        if r.get("items"):
            detail += "<br/>" + "<br/>".join("• " + _esc(i) for i in r["items"])
        color = _STATUS_COLOR.get(r["status"], colors.black).hexval()[2:]
        rows.append([Paragraph(_esc(r["title"]), cell),
                     Paragraph(f'<font color="#{color}"><b>{r["status"]}</b></font>', cell),
                     Paragraph(detail, cell)])
    if len(rows) == 1:
        rows.append([Paragraph("—", cell), Paragraph("", cell), Paragraph("No account changes were selected.", cell)])
    st = Table(rows, colWidths=[42 * mm, 25 * mm, 103 * mm], repeatRows=1)
    st.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.lightgrey),
                            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f3f3")),
                            ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [st, Spacer(1, 6 * mm)]

    # ---- script
    if record.get("script"):
        story.append(KeepTogether([
            Paragraph("<b>Mailbox and OneDrive — your next step</b>", h4),
            Paragraph("These changes need Exchange Online / SharePoint PowerShell. The wizard saved a script "
                      "for you to review and run; it was <b>not</b> run by the wizard:", cell),
            Paragraph(_esc(record["script"]), cell), Spacer(1, 4 * mm)]))

    # ---- snapshot (state before the changes)
    snap = record.get("snapshot") or {}
    if snap:
        story.append(Paragraph("<b>Before the changes (snapshot)</b>", h4))
        u = snap.get("user", {})
        rows = [
            ["Job / department", _esc(" · ".join(x for x in (u.get("job"), u.get("department")) if x) or "—")],
            ["Sign-in", "enabled" if u.get("enabled", True) else "blocked"],
            ["Source", "Synced from on-premises AD" if u.get("synced") else "Cloud account"],
            ["Manager", _esc(snap.get("manager") or "—")],
            ["Licences", "<br/>".join(map(_esc, snap.get("licenses") or [])) or "—"],
            ["Groups and Teams", "<br/>".join(map(_esc, snap.get("groups") or [])) or "—"],
            ["Owner of groups", "<br/>".join(map(_esc, snap.get("owned_groups") or [])) or "—"],
            ["Admin roles", "<br/>".join(map(_esc, snap.get("roles") or [])) or "—"],
            ["Devices", "<br/>".join(map(_esc, snap.get("devices") or [])) or "—"],
            ["MFA methods", "<br/>".join(map(_esc, snap.get("methods") or [])) or "—"],
        ]
        if snap.get("notes"):
            rows.append(["Could not read", "<br/>".join(map(_esc, snap["notes"]))])
        story += [_kv_table(rows, cell, escape=False), Spacer(1, 4 * mm),
                  Paragraph("Keep this snapshot: it shows what to restore if the employee comes back.", small)]

    story += [Spacer(1, 6 * mm),
              Paragraph("The new password was generated randomly and was not displayed or recorded. "
                        "Session revocation can take a few minutes to reach every app.", small)]

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.grey)
        canvas.drawString(15 * mm, 10 * mm, BRAND_LINE)
        canvas.drawRightString(195 * mm, 10 * mm,
                               f"Provided as-is under the {PUBLISHER} EULA ({record['eula_version']}). Page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=15 * mm, bottomMargin=18 * mm,
                            title=f"{REPORT_TITLE} - {t['upn']}", author=PUBLISHER)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return path


def _kv_table(rows, cell, escape: bool = True) -> Table:
    data = [[Paragraph(f"<b>{a}</b>", cell), Paragraph(_esc(b) if escape else b, cell)] for a, b in rows]
    tbl = Table(data, colWidths=[35 * mm, 135 * mm])
    tbl.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.lightgrey),
                             ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f3f3f3")),
                             ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return tbl
