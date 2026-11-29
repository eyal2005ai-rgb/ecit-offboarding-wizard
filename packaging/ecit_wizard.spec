# PyInstaller spec — run from the project root:  pyinstaller packaging/ecit_wizard.spec
import sys
from pathlib import Path

root = Path(SPECPATH).parent
icon = str(root / "resources" / "ecit_icon.png")   # square; Pillow converts it to .ico/.icns

a = Analysis([str(root / "main.py")], pathex=[str(root)],
             datas=[(str(root / "resources"), "resources"), (str(root / "docs"), "docs")],
             excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.Qt3DCore"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Offboarding Wizard for M365",
          console=False, icon=icon)
coll = COLLECT(exe, a.binaries, a.datas, name="Offboarding Wizard for M365")
if sys.platform == "darwin":
    app = BUNDLE(coll, name="Offboarding Wizard for M365.app", icon=icon,
                 bundle_identifier="il.co.ecit.offboardingwizard",
                 info_plist={"CFBundleShortVersionString": "0.1.0", "NSHighResolutionCapable": True})
