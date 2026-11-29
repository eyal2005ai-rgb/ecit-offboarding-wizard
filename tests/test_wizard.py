import os
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from app.graph import GraphError
from app.tasks import script as ps
from app.tasks import wizard as wz
from app.tasks.base import Status

UID = "11111111-1111-1111-1111-111111111111"
USER = {"id": UID, "displayName": "Dana O'Brien", "userPrincipalName": "dana@contoso.com",
        "accountEnabled": True, "jobTitle": "Sales", "department": "EMEA", "onPremisesSyncEnabled": None}
ORG = {"id": "tid-1", "displayName": "Contoso Ltd",
       "verifiedDomains": [{"name": "contoso.com", "isInitial": False},
                           {"name": "contoso.onmicrosoft.com", "isInitial": True}]}

GROUPS = [
    {"@odata.type": "#microsoft.graph.group", "id": "g-team", "displayName": "Sales Team",
     "groupTypes": ["Unified"], "mailEnabled": True, "securityEnabled": False,
     "resourceProvisioningOptions": ["Team"]},
    {"@odata.type": "#microsoft.graph.group", "id": "g-sec", "displayName": "VPN users",
     "groupTypes": [], "mailEnabled": False, "securityEnabled": True},
    {"@odata.type": "#microsoft.graph.group", "id": "g-dl", "displayName": "All EMEA", "mail": "emea@contoso.com",
     "groupTypes": [], "mailEnabled": True, "securityEnabled": False},
    {"@odata.type": "#microsoft.graph.group", "id": "g-dyn", "displayName": "All staff",
     "groupTypes": ["DynamicMembership"], "mailEnabled": False, "securityEnabled": True,
     "membershipRule": "user.accountEnabled -eq true"},
    {"@odata.type": "#microsoft.graph.group", "id": "g-sync", "displayName": "AD group",
     "groupTypes": [], "mailEnabled": False, "securityEnabled": True, "onPremisesSyncEnabled": True},
    {"@odata.type": "#microsoft.graph.directoryRole", "id": "r-1", "displayName": "Helpdesk Administrator"},
]


class FakeGraph:
    USER_FIELDS = "id"

    def __init__(self, fail_paths=()):
        self.calls = []
        self.fail_paths = set(fail_paths)

    def _check(self, method, path):
        self.calls.append((method, path))
        for f in self.fail_paths:
            if f in path:
                raise GraphError(403, "Authorization_RequestDenied", "denied")

    def get(self, path, **kw):
        self._check("GET", path)
        if path.endswith("/manager"):
            return {"displayName": "Mia Manager", "userPrincipalName": "mia@contoso.com", "mail": "mia@contoso.com"}
        if path.startswith(f"/users/{UID}") and path.count("/") == 2:
            return {**USER, "licenseAssignmentStates": [
                {"skuId": "sku-e3", "assignedByGroup": None},
                {"skuId": "sku-pbi", "assignedByGroup": "g-sec"}]}
        return {"value": []}

    def get_all(self, path, **kw):
        self._check("GET", path)
        if path.endswith("/memberOf"):
            return GROUPS
        if path.endswith("/ownedObjects"):
            return [{"@odata.type": "#microsoft.graph.group", "id": "g-team", "displayName": "Sales Team"}]
        if path.endswith("/licenseDetails"):
            return [{"skuId": "sku-e3", "skuPartNumber": "SPE_E3"}, {"skuId": "sku-pbi", "skuPartNumber": "POWER_BI_PRO"}]
        if path.endswith("/ownedDevices"):
            return [{"@odata.type": "#microsoft.graph.device", "id": "d1", "displayName": "DANA-LAPTOP",
                     "operatingSystem": "Windows", "accountEnabled": True, "trustType": "AzureAd"}]
        if path.endswith("/registeredDevices"):
            return [{"@odata.type": "#microsoft.graph.device", "id": "d1", "displayName": "DANA-LAPTOP",
                     "operatingSystem": "Windows", "accountEnabled": True},
                    {"@odata.type": "#microsoft.graph.device", "id": "d2", "displayName": "iPhone",
                     "operatingSystem": "iOS", "accountEnabled": True, "trustType": "Workplace"}]
        return []

    def list_auth_methods(self, uid):
        self._check("GET", f"/users/{uid}/authentication/methods")
        return [{"@odata.type": "#microsoft.graph.passwordAuthenticationMethod", "id": "pw"},
                {"@odata.type": "#microsoft.graph.microsoftAuthenticatorAuthenticationMethod", "id": "m1",
                 "displayName": "iPhone 15"}]

    def patch(self, path, body):
        self._check("PATCH", path)

    def post(self, path, body=None):
        self._check("POST", path)
        self.last_post = (path, body)

    def delete(self, path):
        self._check("DELETE", path)


@pytest.fixture
def snap():
    return wz.take_snapshot(FakeGraph(), USER)


def test_classify_groups(snap):
    by_name = {g.name: g for g in snap.groups}
    assert by_name["Sales Team"].kind == "Team" and by_name["Sales Team"].removable
    assert by_name["VPN users"].kind == "Security group" and by_name["VPN users"].removable
    assert by_name["All EMEA"].via_script and not by_name["All EMEA"].removable
    assert not by_name["All staff"].removable and "Dynamic" in by_name["All staff"].note
    assert not by_name["AD group"].removable
    assert snap.roles == ["Helpdesk Administrator"]
    assert snap.owned_groups == ["Sales Team"]


def test_snapshot_licences_devices_methods(snap):
    lic = {x.name: x for x in snap.licenses}
    assert lic["SPE_E3"].direct and not lic["POWER_BI_PRO"].direct
    assert lic["POWER_BI_PRO"].via_groups == ["VPN users"]
    assert [d.name for d in snap.devices] == ["DANA-LAPTOP", "iPhone"]
    assert snap.methods == ["Microsoft Authenticator on iPhone 15"]
    assert snap.manager["userPrincipalName"] == "mia@contoso.com"
    assert snap.notes == []


def test_snapshot_keeps_going_when_reads_fail():
    s = wz.take_snapshot(FakeGraph(fail_paths=["/ownedDevices", "/licenseDetails"]), USER)
    assert any("licences" in n for n in s.notes)
    assert any("ownedDevices" in n for n in s.notes)
    assert s.groups  # the rest was still read


def test_plan_and_execute_order(snap):
    opts = wz.Options(steps=set(wz.ORDER))
    plan = wz.build_plan(snap, opts)
    # the distribution list is handled by the script, so a script step is planned too
    assert [p.step_id for p in plan] == wz.ORDER + ["script"]
    g = FakeGraph()
    results = wz.execute(g, snap, opts)
    assert [r.step_id for r in results] == wz.ORDER
    assert all(r.status in (Status.OK, Status.SKIPPED) for r in results), results
    # sessions are revoked last
    assert g.calls[-1] == ("POST", f"/users/{UID}/revokeSignInSessions")
    deletes = [p for m, p in g.calls if m == "DELETE" and "/members/" in p]
    assert sorted(deletes) == sorted([f"/groups/g-team/members/{UID}/$ref", f"/groups/g-sec/members/{UID}/$ref"])
    # only the direct licence is removed
    posts = [p for m, p in g.calls if m == "POST"]
    assert posts == [f"/users/{UID}/assignLicense", f"/users/{UID}/revokeSignInSessions"]


def test_licences_removed_by_api_only_without_conversion(snap):
    g = FakeGraph()
    wz.execute(g, snap, wz.Options(steps={wz.STEP_LICENSES}))
    assert g.last_post == (f"/users/{UID}/assignLicense", {"addLicenses": [], "removeLicenses": ["sku-e3"]})
    g2 = FakeGraph()
    res = wz.execute(g2, snap, wz.Options(steps={wz.STEP_LICENSES}, convert_shared=True))
    assert res[0].status == Status.SKIPPED and "script" in res[0].detail
    assert not any(m == "POST" for m, _ in g2.calls)


def test_group_failure_is_partial(snap):
    g = FakeGraph(fail_paths=["/groups/g-sec/"])
    res = wz.execute(g, snap, wz.Options(steps={wz.STEP_GROUPS}))
    assert res[0].status == Status.PARTIAL
    assert any("NOT removed from VPN users" in i for i in res[0].items)


def test_validate_options(snap):
    assert wz.validate_options(wz.Options(steps=set(), grant_mailbox=True), snap, "admin@contoso.com")
    assert wz.validate_options(wz.Options(steps={wz.STEP_BLOCK}, delegate="dana@contoso.com",
                                          grant_mailbox=True), snap, "")
    assert wz.validate_options(wz.Options(steps={wz.STEP_BLOCK}, forward_to="not an email"), snap, "")
    assert wz.validate_options(wz.Options(steps=set()), snap, "")
    assert not wz.validate_options(wz.Options(steps={wz.STEP_BLOCK}, delegate="mia@contoso.com",
                                              grant_mailbox=True), snap, "")


def test_ps_quote():
    assert ps.ps_quote("O'Brien") == "'O''Brien'"
    assert ps.ps_quote("a\u2019b") == "'a''b'"
    assert ps.ps_quote("$(Remove-Item C:\\)") == "'$(Remove-Item C:\\)'"


def test_script_contents(snap):
    opts = wz.Options(steps=set(wz.ORDER), convert_shared=True, delegate="mia@contoso.com",
                      grant_mailbox=True, grant_onedrive=True, auto_reply="Bye '$env:USERNAME' #>",
                      forward_to="mia@contoso.com", hide_from_gal=True)
    assert opts.needs_script(snap)
    text = ps.build_script(snap, opts, ORG, "admin@contoso.com", "x.ps1")
    assert "$User = 'dana@contoso.com'" in text
    assert "Set-Mailbox -Identity $User -Type Shared" in text
    assert "Add-MailboxPermission -Identity $User -User 'mia@contoso.com'" in text
    assert "$AutoReply = 'Bye ''$env:USERNAME'' #>'" in text
    assert "$DistributionGroups = @('emea@contoso.com')" in text
    assert "$Licences = @('sku-e3')" in text
    assert "https://contoso-admin.sharepoint.com" in text
    assert text.index("Type Shared") < text.index("Set-MgUserLicense")
    # the comment header can't be closed early by user data
    header = text.split("#>", 1)[0]
    assert "<#" in header and "[CmdletBinding()]" not in header


def test_no_script_when_nothing_selected(snap):
    opts = wz.Options(steps={wz.STEP_BLOCK}, remove_distribution_lists=False)
    assert not opts.needs_script(snap)


def test_pdf_report(snap, tmp_path):
    from app import audit
    opts = wz.Options(steps=set(wz.ORDER))
    results = wz.execute(FakeGraph(), snap, opts)
    rec = audit.build_record("offboarding", ORG, "admin@contoso.com", snap.user, results,
                             snapshot=snap.as_dict(), script_path="/tmp/x.ps1")
    path = audit.write_pdf(rec, tmp_path)
    assert path.exists() and path.stat().st_size > 2000
    assert audit.report_stem(rec).startswith("offboarding_dana_contoso.com_")


def _pwsh():
    import shutil
    return shutil.which("pwsh") or shutil.which("powershell")


@pytest.mark.skipif(not _pwsh(), reason="PowerShell not installed (runs on the GitHub build machines)")
@pytest.mark.parametrize("variant", ["full", "mailbox_only", "dl_only"])
def test_script_parses_in_powershell(snap, tmp_path, variant):
    import subprocess
    if variant == "full":
        opts = wz.Options(steps=set(wz.ORDER), convert_shared=True, delegate="mia@contoso.com",
                          grant_mailbox=True, grant_onedrive=True, auto_reply="Line 1\nIt's \"quoted\" $x #>",
                          forward_to="mia@contoso.com", hide_from_gal=True)
    elif variant == "mailbox_only":
        opts = wz.Options(steps=set(), convert_shared=True, hide_from_gal=True)
    else:
        opts = wz.Options(steps={wz.STEP_GROUPS})
    path = tmp_path / "offboard.ps1"
    path.write_text(ps.build_script(snap, opts, ORG, "admin@contoso.com", path.name), encoding="utf-8-sig")
    cmd = ("$e=$null; $t=$null; [System.Management.Automation.Language.Parser]::ParseFile("
           f"'{path}', [ref]$t, [ref]$e) | Out-Null; if ($e) {{ $e | ForEach-Object {{ $_.ToString() }}; exit 1 }}")
    r = subprocess.run([_pwsh(), "-NoProfile", "-NonInteractive", "-Command", cmd],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
