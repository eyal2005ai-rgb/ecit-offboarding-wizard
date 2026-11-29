; Inno Setup script — shows the ECIT EULA as an accept screen before installing.
#define AppName "Offboarding Wizard for M365"
#define AppVersion "0.1.0"

[Setup]
AppId={{08CE6D58-A8D8-4D25-9119-990421AAB584}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=ECIT IT Services
AppPublisherURL=https://ecit.co.il
AppSupportURL=mailto:info@ecit.co.il
DefaultDirName={autopf}\Offboarding Wizard for M365
DefaultGroupName=ECIT
LicenseFile=..\resources\EULA.txt
OutputDir=..\dist
OutputBaseFilename=Offboarding-Wizard-for-M365-{#AppVersion}-setup
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
WizardStyle=modern

[Files]
Source: "..\dist\Offboarding Wizard for M365\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Offboarding Wizard for M365"; Filename: "{app}\Offboarding Wizard for M365.exe"
Name: "{autodesktop}\Offboarding Wizard for M365"; Filename: "{app}\Offboarding Wizard for M365.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"

[Run]
Filename: "{app}\Offboarding Wizard for M365.exe"; Description: "Launch Offboarding Wizard for M365"; Flags: postinstall nowait skipifsilent
