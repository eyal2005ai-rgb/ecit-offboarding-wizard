# Offboarding Wizard for M365

*Free tool by ECIT IT Services. Not affiliated with or endorsed by Microsoft.*

A desktop app that walks you through offboarding a leaving employee from Microsoft 365, step by
step, and documents every step in a PDF report. By [ECIT IT Services](https://ecit.co.il).

![Offboarding Wizard for M365](assets/wizard-review.png)

## Download

| Platform | Download | Requirements |
|---|---|---|
| Windows | [Offboarding-Wizard-for-M365-0.1.0-setup.exe](https://github.com/eyal2005ai-rgb/ecit-offboarding-wizard/releases/download/v0.1.0/Offboarding-Wizard-for-M365-0.1.0-setup.exe) | Windows 10/11 64-bit, no admin rights needed |
| Mac (Apple silicon, M1 and later) | [Offboarding-Wizard-for-M365-0.1.0-mac-apple-silicon.dmg](https://github.com/eyal2005ai-rgb/ecit-offboarding-wizard/releases/download/v0.1.0/Offboarding-Wizard-for-M365-0.1.0-mac-apple-silicon.dmg) | macOS 11 or later |
| Mac (Intel) | [Offboarding-Wizard-for-M365-0.1.0-mac-intel.dmg](https://github.com/eyal2005ai-rgb/ecit-offboarding-wizard/releases/download/v0.1.0/Offboarding-Wizard-for-M365-0.1.0-mac-intel.dmg) | macOS 11 or later |

All versions: see [Releases](https://github.com/eyal2005ai-rgb/ecit-offboarding-wizard/releases). Product page: [ecit.co.il](https://ecit.co.il). SHA-256 checksums are attached to each release (`SHA256SUMS.txt`).

## The steps

1. **Employee:** search by name or email. The wizard takes a read-only snapshot of the account:
   manager, groups and Teams, admin roles, licences, devices and MFA methods.
2. **Account lock:** block sign-in, reset the password to a random value nobody sees, remove MFA
   methods, and revoke every session (done last).
3. **Groups and licences:** remove the user from Microsoft 365 groups, Teams and cloud security
   groups; optionally remove licences. Dynamic, on-premises synced and role-assignable groups are
   listed but left alone, with the reason.
4. **Mailbox and OneDrive:** convert the mailbox to shared, give a manager or colleague full
   access, set an automatic reply, forward new mail, hide from the address book, remove from
   distribution lists, and give access to the OneDrive files. Microsoft Graph can't do these, so
   the wizard writes a **PowerShell script** for you to review and run (it removes the licences
   after the conversion, so no email is lost).
5. **Review and run:** a full preview first; you confirm by typing the employee's email address.
6. **Done:** a PDF report with what was done and the snapshot from before the changes, plus the
   script. Devices are listed for you to collect and, if needed, wipe in Intune.

## One-time setup in your tenant

The app has **no built-in app registration**. You register it once in your own Microsoft Entra
tenant (about 5 minutes), then enter the Directory (tenant) ID and Application (client) ID under
**Connections…** in the app. MSPs add one connection per customer tenant.

- Step by step: [docs/SETUP_APP_REGISTRATION.md](docs/SETUP_APP_REGISTRATION.md) (also shown inside the app)
- Or run [docs/create-app-registration.ps1](docs/create-app-registration.ps1) as a Global Administrator

Delegated Microsoft Graph permissions only, so the app can never do more than your own admin
role: `User.Read`, `User.Read.All`, `User.EnableDisableAccount.All`,
`User-PasswordProfile.ReadWrite.All`, `User.RevokeSessions.All`,
`UserAuthenticationMethod.ReadWrite.All`, `GroupMember.ReadWrite.All`,
`LicenseAssignment.ReadWrite.All`, `Device.Read.All`, `RoleManagement.Read.Directory`.

## Privacy

The app runs on your computer and talks only to Microsoft. Your sign-in stays in memory and is
gone when you close the app. Connections (IDs only), reports and scripts are saved only on your
computer. ECIT receives nothing.

## First launch

The installers are not code-signed. On Windows click **More info → Run anyway**. On a Mac
right-click the app → **Open** (or System Settings → Privacy & Security → **Open Anyway**).

## License

Free to use under the End User License Agreement shown during installation
([resources/EULA.txt](resources/EULA.txt)). Not affiliated with Microsoft.
Questions: info@ecit.co.il

Building from source: [docs/DEVELOPER.md](docs/DEVELOPER.md).
