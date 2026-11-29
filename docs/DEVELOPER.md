# Offboarding Wizard for M365 — developer notes

Free tool by ECIT · info@ecit.co.il · ecit.co.il

## Flow

1. **Snapshot** (`app/tasks/wizard.py: take_snapshot`) — read-only: user, manager, memberOf
   (groups + directory roles), owned groups, licenceDetails + licenseAssignmentStates, owned and
   registered devices, authentication methods. Anything that can't be read becomes a note; the
   snapshot never fails as a whole.
2. **Options** — the steps the admin ticked plus the mailbox / OneDrive choices.
3. **Plan** (`build_plan`) — pure function of snapshot + options: the preview text.
4. **Execute** (`execute`) — Graph steps in a fixed order: block sign-in, reset password, remove
   MFA, remove groups, remove licences, revoke sessions (last). One failing step never stops the
   others; each returns Done / Partly done / Failed / Skipped.
5. **Script** (`app/tasks/script.py`) — Exchange Online / OneDrive changes Graph can't make.
   All values are single-quoted PowerShell literals. When the mailbox is converted to shared,
   licences are removed by the script after the conversion (and only if the mailbox is under
   50 GB), never by the app.
6. **Report** (`app/audit.py`) — branded PDF and a line in `audit-log.jsonl`:
   - Mac: `~/Library/Application Support/ECITOffboardingWizard/reports/`
   - Windows: `%APPDATA%\ECITOffboardingWizard\reports\`

Group handling: Microsoft 365 groups / Teams and cloud security groups are removed with Graph;
distribution lists and mail-enabled security groups go to the script; dynamic, on-premises
synced and role-assignable groups are skipped with the reason.

Devices are only listed: disabling a device with delegated Graph needs
`Directory.AccessAsUser.All`, which is far broader than this app should ask for.

## Run from source (Mac or Windows)

```bash
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m pytest -q tests        # fake Microsoft 365 — no tenant needed
python main.py
```

On machines with PowerShell (the GitHub build runners) the tests also parse the generated
script with PowerShell's own parser.

## Build installers (unsigned)

- Push a tag `v*` or start the workflow by hand: GitHub Actions (`.github/workflows/release.yml`)
  builds Windows + both Mac versions and publishes a release with `SHA256SUMS.txt`.
- Mac by hand: `./packaging/build_mac.sh` (set `DMG_NAME` to rename the .dmg)
- Windows by hand: `packaging\build_windows.bat` (needs Inno Setup 6)

## Project layout

```
main.py                  entry point (EULA gate → main window)
app/config.py            name, version, Graph permissions, folders
app/connections.py       saved tenant connections (admin's own app registration per tenant)
app/auth.py              Microsoft sign-in (MSAL, delegated, in-memory)
app/graph.py             Graph REST client with paging and throttling retries
app/tasks/offboarding.py account lock steps (block, password, MFA, revoke)
app/tasks/wizard.py      snapshot, options, plan, execute
app/tasks/script.py      Exchange Online / OneDrive PowerShell script
app/audit.py             JSONL log + branded PDF report
app/ui/                  wizard window, connections, EULA/About dialogs
docs/                    setup guide + PowerShell script for the admin's app registration
resources/               logo, icon, EULA, third-party notices
packaging/               PyInstaller spec, build scripts, Inno Setup installer
tests/                   unit tests with a fake Graph
```

If you change `resources/EULA.txt`, bump `EULA_VERSION` in `app/config.py` so users accept the
new text.
