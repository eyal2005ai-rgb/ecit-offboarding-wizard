"""Offboarding Wizard: snapshot -> plan (dry run) -> execute.

Graph steps run in this order:
  1. Block sign-in
  2. Reset password
  3. Remove MFA methods
  4. Remove group and team memberships (cloud groups only)
  5. Remove licences (direct assignments; done by the script instead when the mailbox is converted)
  6. Revoke all sessions (last, so anything issued meanwhile is killed too)

Exchange Online and OneDrive changes cannot be made with Microsoft Graph, so the
wizard writes a PowerShell script for them (see app/tasks/script.py) that the
admin reviews and runs.

`take_snapshot` and `build_plan` only READ. `execute` makes the changes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import quote

from ..graph import GraphClient, GraphError
from . import offboarding as acct
from .base import PlannedStep, Status, StepResult

STEP_BLOCK = acct.STEP_BLOCK
STEP_PASSWORD = acct.STEP_PASSWORD
STEP_MFA = acct.STEP_MFA
STEP_REVOKE = acct.STEP_REVOKE
STEP_GROUPS = "remove_groups"
STEP_LICENSES = "remove_licenses"

ACCOUNT_STEPS = [STEP_BLOCK, STEP_PASSWORD, STEP_MFA, STEP_REVOKE]
ORDER = [STEP_BLOCK, STEP_PASSWORD, STEP_MFA, STEP_GROUPS, STEP_LICENSES, STEP_REVOKE]
TITLES = {**acct.STEP_TITLES,
          STEP_GROUPS: "Remove group and team memberships",
          STEP_LICENSES: "Remove licences"}
DESCRIPTIONS = {sid: desc for sid, _t, desc in acct.STEPS}
DESCRIPTIONS.update({
    STEP_GROUPS: "Take the user out of Microsoft 365 groups, Teams and cloud security groups.",
    STEP_LICENSES: "Free the user's licences. Microsoft deletes an unlicensed mailbox and OneDrive "
                   "after its retention period, so convert the mailbox to shared first.",
})

GROUP_FIELDS = ("id,displayName,mail,groupTypes,mailEnabled,securityEnabled,onPremisesSyncEnabled,"
                "membershipRule,isAssignableToRole,resourceProvisioningOptions")
DEVICE_FIELDS = "id,displayName,operatingSystem,operatingSystemVersion,accountEnabled,trustType"


# ---------------------------------------------------------------------------
# Snapshot
# ---------------------------------------------------------------------------
@dataclass
class GroupInfo:
    id: str
    name: str
    kind: str
    mail: str = ""
    removable: bool = True          # removable with Microsoft Graph
    via_script: bool = False        # distribution list / mail-enabled security: Exchange script
    note: str = ""


@dataclass
class LicenseInfo:
    sku_id: str
    name: str
    direct: bool = True
    via_groups: list[str] = field(default_factory=list)


@dataclass
class DeviceInfo:
    id: str
    name: str
    os: str
    enabled: bool
    trust: str = ""

    @property
    def cloud_managed(self) -> bool:
        # Hybrid-joined devices come from on-premises AD and can't be disabled in the cloud.
        return self.trust != "ServerAd"


@dataclass
class Snapshot:
    user: dict
    manager: dict | None = None
    groups: list[GroupInfo] = field(default_factory=list)
    roles: list[str] = field(default_factory=list)
    owned_groups: list[str] = field(default_factory=list)
    licenses: list[LicenseInfo] = field(default_factory=list)
    devices: list[DeviceInfo] = field(default_factory=list)
    methods: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)   # what could not be read

    @property
    def synced(self) -> bool:
        return bool(self.user.get("onPremisesSyncEnabled"))

    def as_dict(self) -> dict:
        u = self.user
        return {
            "user": {"name": u.get("displayName"), "upn": u.get("userPrincipalName"),
                     "job": u.get("jobTitle"), "department": u.get("department"),
                     "enabled": u.get("accountEnabled"), "synced": self.synced},
            "manager": (self.manager or {}).get("userPrincipalName"),
            "groups": [f"{g.name} ({g.kind})" for g in self.groups],
            "roles": self.roles,
            "owned_groups": self.owned_groups,
            "licenses": [lic.name + ("" if lic.direct else " (via group)") for lic in self.licenses],
            "devices": [f"{d.name} ({d.os}, {'enabled' if d.enabled else 'disabled'})" for d in self.devices],
            "methods": self.methods,
            "notes": self.notes,
        }


def classify_group(g: dict) -> GroupInfo:
    types = g.get("groupTypes") or []
    unified = "Unified" in types
    team = "Team" in (g.get("resourceProvisioningOptions") or [])
    if unified:
        kind = "Team" if team else "Microsoft 365 group"
    elif g.get("mailEnabled") and g.get("securityEnabled"):
        kind = "Mail-enabled security group"
    elif g.get("mailEnabled"):
        kind = "Distribution list"
    else:
        kind = "Security group"
    info = GroupInfo(g["id"], g.get("displayName") or g["id"], kind, g.get("mail") or "")
    if "DynamicMembership" in types or g.get("membershipRule"):
        info.removable, info.note = False, "Dynamic group: membership follows a rule; change the user's attributes instead."
    elif g.get("onPremisesSyncEnabled"):
        info.removable, info.note = False, "Synced from on-premises AD: remove the user there."
    elif g.get("isAssignableToRole"):
        info.removable, info.note = False, "Role-assignable group: remove manually (needs Privileged Role Administrator)."
    elif not unified and g.get("mailEnabled"):
        info.removable, info.via_script = False, True
        info.note = "Managed in Exchange: removed by the generated PowerShell script."
    return info


def _try(snap: Snapshot, what: str, fn):
    try:
        return fn()
    except GraphError as e:
        snap.notes.append(f"Could not read {what}: {e.friendly}")
    except Exception as e:  # keep the snapshot going
        snap.notes.append(f"Could not read {what}: {e}")
    return None


def take_snapshot(graph: GraphClient, user: dict, progress: Callable[[str], None] = lambda _m: None) -> Snapshot:
    uid = quote(user["id"])
    full = _try(Snapshot(user), "user", lambda: graph.get(
        f"/users/{uid}", params={"$select": graph.USER_FIELDS + ",licenseAssignmentStates"})) or user
    snap = Snapshot(full)

    progress("Reading manager…")
    try:
        snap.manager = graph.get(f"/users/{uid}/manager",
                                 params={"$select": "id,displayName,userPrincipalName,mail"})
    except GraphError as e:
        if e.status != 404:
            snap.notes.append(f"Could not read manager: {e.friendly}")

    progress("Reading groups and roles…")
    member_of = _try(snap, "group memberships", lambda: graph.get_all(
        f"/users/{uid}/memberOf", params={"$select": GROUP_FIELDS, "$top": "999"})) or []
    for obj in member_of:
        t = obj.get("@odata.type", "")
        if t.endswith(".group"):
            snap.groups.append(classify_group(obj))
        elif t.endswith(".directoryRole"):
            snap.roles.append(obj.get("displayName") or obj.get("id"))
    snap.groups.sort(key=lambda g: (not g.removable, g.kind, g.name.lower()))
    owned = _try(snap, "owned groups", lambda: graph.get_all(
        f"/users/{uid}/ownedObjects", params={"$select": "id,displayName"})) or []
    snap.owned_groups = sorted(o.get("displayName") or o["id"] for o in owned
                               if o.get("@odata.type", "").endswith(".group"))

    progress("Reading licences…")
    details = _try(snap, "licences", lambda: graph.get_all(f"/users/{uid}/licenseDetails")) or []
    names = {g.id: g.name for g in snap.groups}
    states = full.get("licenseAssignmentStates") or []
    for d in details:
        sku = d.get("skuId", "")
        sts = [s for s in states if s.get("skuId") == sku]
        direct = not sts or any(not s.get("assignedByGroup") for s in sts)
        via = [names.get(s["assignedByGroup"], s["assignedByGroup"]) for s in sts if s.get("assignedByGroup")]
        snap.licenses.append(LicenseInfo(sku, d.get("skuPartNumber") or sku, direct, via))

    progress("Reading devices…")
    devices: dict[str, DeviceInfo] = {}
    for rel in ("ownedDevices", "registeredDevices"):
        items = _try(snap, f"devices ({rel})", lambda rel=rel: graph.get_all(
            f"/users/{uid}/{rel}", params={"$select": DEVICE_FIELDS})) or []
        for d in items:
            if d.get("@odata.type", "").endswith(".device") and d["id"] not in devices:
                os_name = " ".join(x for x in (d.get("operatingSystem"), d.get("operatingSystemVersion")) if x)
                devices[d["id"]] = DeviceInfo(d["id"], d.get("displayName") or d["id"], os_name or "?",
                                              d.get("accountEnabled", True), d.get("trustType") or "")
    snap.devices = sorted(devices.values(), key=lambda d: d.name.lower())

    progress("Reading sign-in methods…")
    methods = _try(snap, "sign-in methods", lambda: graph.list_auth_methods(user["id"])) or []
    snap.methods = [acct.describe_method(m) for m in acct.removable_methods(methods)]
    return snap


# ---------------------------------------------------------------------------
# Options and plan
# ---------------------------------------------------------------------------
@dataclass
class Options:
    steps: set[str]
    # Exchange Online / OneDrive (generated PowerShell script)
    convert_shared: bool = False
    delegate: str = ""              # UPN that gets mailbox and/or OneDrive access
    grant_mailbox: bool = False
    grant_onedrive: bool = False
    auto_reply: str = ""
    forward_to: str = ""
    hide_from_gal: bool = False
    remove_distribution_lists: bool = True

    @property
    def licenses_by_script(self) -> bool:
        """Licences are removed by the script, after the mailbox is converted to shared."""
        return STEP_LICENSES in self.steps and self.convert_shared

    def needs_script(self, snap: Snapshot) -> bool:
        return bool(self.convert_shared or (self.delegate and (self.grant_mailbox or self.grant_onedrive))
                    or self.auto_reply.strip() or self.forward_to.strip() or self.hide_from_gal
                    or (self.remove_distribution_lists and STEP_GROUPS in self.steps
                        and any(g.via_script for g in snap.groups)))


def validate_options(opts: Options, snap: Snapshot, admin_upn: str) -> list[str]:
    """Returns blocking problems with the chosen options."""
    problems = []
    upn = (snap.user.get("userPrincipalName") or "").lower()
    d = opts.delegate.strip().lower()
    if (opts.grant_mailbox or opts.grant_onedrive) and not d:
        problems.append("Enter who should get access to the mailbox / OneDrive (for example the manager).")
    if d and d == upn:
        problems.append("The person who gets access can't be the employee being offboarded.")
    f = opts.forward_to.strip()
    if f and ("@" not in f or " " in f):
        problems.append("The forwarding address is not a valid email address.")
    if f and f.lower() == upn:
        problems.append("The mailbox can't forward to itself.")
    if not opts.steps and not opts.needs_script(snap):
        problems.append("Choose at least one step.")
    return problems


def build_plan(snap: Snapshot, opts: Options) -> list[PlannedStep]:
    u = snap.user
    name = u.get("displayName") or u.get("userPrincipalName")
    plan: list[PlannedStep] = []
    synced_note = ("On-premises synced account: Microsoft may refuse this change in the cloud — "
                   "do it in Active Directory as well.")
    for sid in ORDER:
        if sid not in opts.steps:
            continue
        title = TITLES[sid]
        if sid == STEP_BLOCK:
            lines = (["Already blocked — will be set again."] if u.get("accountEnabled") is False
                     else [f"Set accountEnabled = false for {name}."])
            if snap.synced:
                lines.append(synced_note)
            plan.append(PlannedStep(sid, title, lines))
        elif sid == STEP_PASSWORD:
            lines = ["Set a random 24-character password (not displayed, not logged)."]
            if snap.synced:
                lines.append(synced_note)
            plan.append(PlannedStep(sid, title, lines))
        elif sid == STEP_MFA:
            plan.append(PlannedStep(sid, title, [f"Delete: {m}" for m in snap.methods]
                                    or ["No MFA methods registered — nothing to remove."], bool(snap.methods)))
        elif sid == STEP_GROUPS:
            lines = [f"Remove from {g.kind}: {g.name}" for g in snap.groups if g.removable]
            lines += [f"Script removes from {g.kind}: {g.name}" for g in snap.groups
                      if g.via_script and opts.remove_distribution_lists]
            lines += [f"Skip {g.name}: {g.note}" for g in snap.groups if not g.removable and not g.via_script]
            if snap.owned_groups:
                lines.append("Owner of: " + ", ".join(snap.owned_groups[:10])
                             + (" …" if len(snap.owned_groups) > 10 else "")
                             + " — ownership is kept; assign new owners in the admin center.")
            plan.append(PlannedStep(sid, title, lines or ["Not a member of any group."],
                                    any(g.removable for g in snap.groups)))
        elif sid == STEP_LICENSES:
            if opts.licenses_by_script:
                lines = ["Done by the PowerShell script, after the mailbox is converted to shared "
                         "(otherwise the mailbox would be lost)."]
                lines += [f"Licence: {lic.name}" for lic in snap.licenses if lic.direct]
                plan.append(PlannedStep(sid, title, lines, False))
            else:
                lines = [f"Remove {lic.name}" for lic in snap.licenses if lic.direct]
                lines += [f"{lic.name}: assigned through group {', '.join(lic.via_groups)} — "
                          "removed when the user leaves that group" for lic in snap.licenses if not lic.direct]
                if any(lic.direct for lic in snap.licenses):
                    lines.append("Warning: without a licence Microsoft deletes the mailbox and OneDrive "
                                 "after its retention period (normally 30 days).")
                plan.append(PlannedStep(sid, title, lines or ["No licences assigned."],
                                        any(lic.direct for lic in snap.licenses)))
        elif sid == STEP_REVOKE:
            plan.append(PlannedStep(sid, title, ["Invalidate all refresh tokens and session cookies "
                                                 "(may take a few minutes to reach every app)."]))
    if opts.needs_script(snap):
        lines = []
        if opts.convert_shared:
            lines.append("Convert the mailbox to a shared mailbox")
        if opts.delegate and opts.grant_mailbox:
            lines.append(f"Give {opts.delegate} full access to the mailbox")
        if opts.auto_reply.strip():
            lines.append("Turn on the automatic reply")
        if opts.forward_to.strip():
            lines.append(f"Forward new email to {opts.forward_to.strip()}")
        if opts.hide_from_gal:
            lines.append("Hide the mailbox from the address book")
        if opts.remove_distribution_lists and STEP_GROUPS in opts.steps:
            n = sum(1 for g in snap.groups if g.via_script)
            if n:
                lines.append(f"Remove from {n} distribution list(s) / mail-enabled security group(s)")
        if opts.licenses_by_script:
            lines.append("Then remove the licences (only if the mailbox is under 50 GB and the "
                         "conversion succeeded)")
        if opts.delegate and opts.grant_onedrive:
            lines.append(f"Give {opts.delegate} access to the user's OneDrive (site collection admin)")
        lines.append("Saved as a PowerShell script for you to review and run — the wizard does not run it.")
        plan.append(PlannedStep("script", "Mailbox and OneDrive (PowerShell script)", lines))
    return plan


# ---------------------------------------------------------------------------
# Execute
# ---------------------------------------------------------------------------
def _remove_groups(graph: GraphClient, uid: str, snap: Snapshot, progress) -> StepResult:
    title = TITLES[STEP_GROUPS]
    targets = [g for g in snap.groups if g.removable]
    if not targets:
        return StepResult(STEP_GROUPS, title, Status.SKIPPED, "No cloud groups to remove.",
                          [f"Not changed: {g.name} — {g.note}" for g in snap.groups])
    done, failed = [], []
    for g in targets:
        try:
            graph.delete(f"/groups/{quote(g.id)}/members/{quote(uid)}/$ref")
            done.append(f"Removed from {g.kind}: {g.name}")
            progress(f"  removed from {g.name}")
        except GraphError as e:
            if e.status == 404:
                done.append(f"Already not a member: {g.name}")
            else:
                failed.append(f"NOT removed from {g.name} — {e.friendly}")
    items = done + failed + [f"Not changed: {g.name} — {g.note}" for g in snap.groups if not g.removable]
    if not failed:
        return StepResult(STEP_GROUPS, title, Status.OK, f"Removed from {len(done)} group(s).", items)
    return StepResult(STEP_GROUPS, title, Status.PARTIAL if done else Status.FAILED,
                      f"{len(done)} removed, {len(failed)} failed.", items)


def _remove_licenses(graph: GraphClient, uid: str, snap: Snapshot) -> StepResult:
    title = TITLES[STEP_LICENSES]
    direct = [lic for lic in snap.licenses if lic.direct]
    via = [f"Not changed: {lic.name} — assigned through group {', '.join(lic.via_groups)}"
           for lic in snap.licenses if not lic.direct]
    if not direct:
        return StepResult(STEP_LICENSES, title, Status.SKIPPED, "No directly assigned licences.", via)
    graph.post(f"/users/{quote(uid)}/assignLicense",
               {"addLicenses": [], "removeLicenses": [lic.sku_id for lic in direct]})
    return StepResult(STEP_LICENSES, title, Status.OK, f"{len(direct)} licence(s) removed.",
                      [f"Removed: {lic.name}" for lic in direct] + via)


def execute(graph: GraphClient, snap: Snapshot, opts: Options,
            progress: Callable[[str], None] = lambda _m: None) -> list[StepResult]:
    uid = snap.user["id"]
    results: list[StepResult] = []
    for sid in ORDER:
        title = TITLES[sid]
        if sid not in opts.steps:
            continue
        if sid == STEP_LICENSES and opts.licenses_by_script:
            results.append(StepResult(sid, title, Status.SKIPPED,
                                      "Left to the PowerShell script, which removes the licences after "
                                      "converting the mailbox to shared."))
            continue
        progress(f"{title}…")
        try:
            if sid == STEP_BLOCK:
                res = acct._run_block(graph, uid)
            elif sid == STEP_PASSWORD:
                res = acct._run_password(graph, uid)
            elif sid == STEP_MFA:
                res = acct._run_mfa(graph, uid, progress)
            elif sid == STEP_GROUPS:
                res = _remove_groups(graph, uid, snap, progress)
            elif sid == STEP_LICENSES:
                res = _remove_licenses(graph, uid, snap)
            else:
                res = acct._run_revoke(graph, uid)
        except GraphError as e:
            res = StepResult(sid, title, Status.FAILED, e.friendly)
        except Exception as e:  # network errors etc. — keep going with the other steps
            res = StepResult(sid, title, Status.FAILED, f"Unexpected error: {e}")
        progress(f"{title}: {res.status.value}. {res.detail}")
        results.append(res)
    return results
