"""Google OAuth for a personal Windows desktop app; never send tokens over MCP.

OAuth is intentionally interactive and separate from the stdio server. Tokens
live in the OS credential manager through keyring, NOT files or source control.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from .oauth_recovery import GoogleAuthError, Coordinator, audit, classify
from msp_bonds_mcp.core.paths import runtime_dir

APP_SERVICE = "msp-bonds-mcp-google-v1"
SCOPES = {
    "drive": ["https://www.googleapis.com/auth/drive"],
    "gmail": ["https://www.googleapis.com/auth/gmail.readonly"],
    "gmail_write": ["https://www.googleapis.com/auth/gmail.modify"],
}
ENV_OAUTH_CLIENT = "MSP_GOOGLE_OAUTH_CLIENT"


def _credential_name(account: str, service: str) -> str:
    if service not in SCOPES or not account or len(account) > 120:
        raise GoogleAuthError("AUTH_ACCOUNT_OR_SERVICE_INVALID", stage="validate")
    return f"{account.strip().lower()}:{service}"


def _keyring():
    if os.name != "nt":
        raise GoogleAuthError("AUTH_WINDOWS_STORE_REQUIRED", stage="validate")
    try:
        import keyring
        # Do not silently use a plaintext or unsupported backend.
        backend = keyring.get_keyring()
        if backend.priority <= 0 or not type(backend).__module__.startswith("keyring.backends.Windows"):
            raise GoogleAuthError("AUTH_STORE_BACKEND_UNAVAILABLE", stage="validate")
        return keyring
    except ImportError as exc:
        raise GoogleAuthError("AUTH_KEYRING_MISSING", stage="validate") from None


def _load_json(account: str, service: str):
    raw = _keyring().get_password(APP_SERVICE, _credential_name(account, service))
    return json.loads(raw) if raw else None


def token_state(account: str, service: str) -> dict:
    # No refresh here. Reports only presence and unchanged requested scopes.
    try:
        data = _load_json(account, service)
        if data is not None and (type(data) is not dict or not data):
            raise GoogleAuthError("AUTH_STORE_INVALID", stage="parse")
        return {"service": service, "configured": data is not None,
                "scopes": SCOPES[service], "contains_token_values": False}
    except Exception as exc:
        err = classify(exc, "parse" if isinstance(exc, json.JSONDecodeError) else "read")
        audit(runtime_dir(), service=service, stage=err.stage, code=err.code,
              error_type=err.error_type, http_status=err.http_status)
        raise err from None


def _coordinator(account: str, service: str):
    name = _credential_name(account, service)
    try:
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request
    except ImportError:
        raise GoogleAuthError("AUTH_GOOGLE_LIBRARY_MISSING", stage="sdk") from None
    return Coordinator(runtime_dir(), service, SCOPES[service],
                       lambda: _load_json(account, service),
                       lambda raw: _keyring().set_password(APP_SERVICE, name, raw),
                       Credentials.from_authorized_user_info, Request), Credentials


def load_credentials(account: str, service: str):
    coordinator, constructor = _coordinator(account, service)
    return coordinator.managed(constructor)


def interactive_login(account: str, service: str):
    if service not in SCOPES:
        raise GoogleAuthError("AUTH_SERVICE_INVALID", stage="validate")
    raw_path = os.environ.get(ENV_OAUTH_CLIENT, "").strip()
    if not raw_path:
        raise GoogleAuthError("AUTH_CLIENT_CONFIG_MISSING", stage="validate")
    path = Path(raw_path).expanduser()
    if not path.is_file():
        raise GoogleAuthError("AUTH_CLIENT_FILE_MISSING", stage="validate")
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise GoogleAuthError("AUTH_OAUTH_LIBRARY_MISSING", stage="validate") from exc
    flow = InstalledAppFlow.from_client_secrets_file(str(path), scopes=SCOPES[service])
    creds = flow.run_local_server(host="localhost", port=0, open_browser=True,
                                  authorization_prompt_message="Open this Google consent URL: {url}",
                                  access_type="offline", prompt="consent")
    coordinator, _ = _coordinator(account, service)
    coordinator.persist_login(creds)
    return {"service": service, "authorized": True, "tokens_exposed": False}


def service_client(account: str, service: str):
    try:
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise GoogleAuthError("AUTH_API_LIBRARY_MISSING", stage="sdk") from exc
    creds = load_credentials(account, service)
    return build("drive", "v3", credentials=creds, cache_discovery=False) if service == "drive" else build("gmail", "v1", credentials=creds, cache_discovery=False)


def workspace_client(account: str, service: str):
    if service not in ("docs", "sheets"):
        raise GoogleAuthError("AUTH_WORKSPACE_SERVICE_INVALID", stage="validate")
    try:
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise GoogleAuthError("AUTH_API_LIBRARY_MISSING", stage="sdk") from exc
    creds = load_credentials(account, "drive")
    return build("docs" if service == "docs" else "sheets", "v1" if service == "docs" else "v4", credentials=creds, cache_discovery=False)
