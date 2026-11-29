"""Central configuration for the Offboarding Wizard for M365."""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Offboarding Wizard for M365"
APP_ID = "ECITOffboardingWizard"
APP_VERSION = "0.1.0"
PUBLISHER = "ECIT IT Services"
CONTACT_EMAIL = "info@ecit.co.il"
WEBSITE = "https://ecit.co.il"
BRAND_LINE = f"Free tool by ECIT · {CONTACT_EMAIL} · ecit.co.il"
REPORT_TITLE = "Offboarding report"

# ---------------------------------------------------------------------------
# Microsoft Entra app registration
# There is NO built-in client ID. Each admin registers the app in their own
# tenant (see docs/SETUP_APP_REGISTRATION.md) and enters the tenant and
# Application (client) ID in the app: Connections → Add. See app/connections.py.
# ---------------------------------------------------------------------------
GRAPH_BASE = "https://graph.microsoft.com/v1.0"

# Delegated Microsoft Graph permissions, with the reason shown to the admin.
SCOPE_REASONS: list[tuple[str, str]] = [
    ("User.Read", "Show who is signed in"),
    ("User.Read.All", "Find the employee; read manager and licences for the snapshot"),
    ("User.EnableDisableAccount.All", "Block sign-in"),
    ("User-PasswordProfile.ReadWrite.All", "Reset password"),
    ("User.RevokeSessions.All", "Sign the user out everywhere"),
    ("UserAuthenticationMethod.ReadWrite.All", "Remove MFA methods"),
    ("GroupMember.ReadWrite.All", "List and remove group and team memberships"),
    ("LicenseAssignment.ReadWrite.All", "Remove licences (optional step)"),
    ("Device.Read.All", "List the user's devices for the snapshot"),
    ("RoleManagement.Read.Directory", "Warn when the employee holds an admin role"),
]
SCOPES = [s for s, _ in SCOPE_REASONS]

EULA_VERSION = "1.0"


def resource_path(relative: str) -> Path:
    """Path to a bundled resource; works from source and from a PyInstaller build."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "resources" / relative


def docs_path(relative: str) -> Path:
    """Path to a bundled document (setup guide, PowerShell script)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "docs" / relative


def data_dir() -> Path:
    """Per-user writable folder for settings and audit logs."""
    if sys.platform == "win32":
        root = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    path = root / APP_ID
    path.mkdir(parents=True, exist_ok=True)
    return path


def audit_dir() -> Path:
    path = data_dir() / "reports"
    path.mkdir(parents=True, exist_ok=True)
    return path
