"""Read/update Fyers credentials in .env without disturbing other lines or comments."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pyotp
from dotenv import dotenv_values

from ..config import ROOT, TOKEN_FILE

ENV_FILE = ROOT / ".env"

# field, label, accepted env names (first = name written when none exists yet), secret?
FIELDS = [
    ("client_id", "App ID (with suffix, e.g. XXXX-200)", ("FYERS_APP_ID", "FYERS_CLIENT_ID"), False),
    ("secret_key", "App secret key", ("FYERS_SECRET_KEY",), True),
    ("redirect_uri", "Redirect URI", ("FYERS_REDIRECT_URI",), False),
    ("user_id", "Fyers client ID (e.g. XA12345)", ("FYERS_FY_ID", "FYERS_USER_ID"), False),
    ("pin", "4-digit PIN", ("FYERS_PIN",), True),
    ("totp_secret", "TOTP secret key", ("FYERS_TOTP_SECRET",), True),
]
_SAFE = re.compile(r"[A-Za-z0-9_\-:/.@+=]*")


def _values() -> dict[str, str]:
    return {k: (v or "") for k, v in dotenv_values(ENV_FILE).items()} if ENV_FILE.exists() else {}


def _mask(value: str) -> str:
    return "" if not value else "•" * 6 + (value[-2:] if len(value) > 6 else "")


def read_credentials() -> list[dict]:
    env = _values()
    out = []
    for field, label, names, secret in FIELDS:
        value = next((env[n] for n in names if env.get(n)), "")
        out.append({
            "field": field, "label": label, "secret": secret, "set": bool(value),
            "value": _mask(value) if secret else value,
        })
    return out


def validate(updates: dict[str, str]) -> list[str]:
    errors = []
    if "client_id" in updates and "-" not in updates["client_id"]:
        errors.append("App ID must include its suffix, e.g. XXXX-200")
    if "pin" in updates and not re.fullmatch(r"\d{4,6}", updates["pin"]):
        errors.append("PIN must be 4-6 digits")
    if "totp_secret" in updates:
        try:
            pyotp.TOTP(updates["totp_secret"].replace(" ", "").upper()).now()
        except Exception:
            errors.append("TOTP secret is not a valid base32 key")
    if "redirect_uri" in updates and not updates["redirect_uri"].startswith(("http://", "https://")):
        errors.append("Redirect URI must start with http:// or https://")
    return errors


def _quote(value: str) -> str:
    return value if _SAFE.fullmatch(value) else json.dumps(value)


def write_credentials(updates: dict[str, str]) -> None:
    """Apply non-empty updates. Every alias already present in .env is updated so they never disagree."""
    names_for = {f: names for f, _, names, _ in FIELDS}
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else []
    for field, value in updates.items():
        if field not in names_for:
            continue
        if field == "totp_secret":
            value = value.replace(" ", "").upper()
        written = False
        for name in names_for[field]:
            pattern = re.compile(rf"^\s*(export\s+)?{name}\s*=")
            for i, line in enumerate(lines):
                if pattern.match(line):
                    lines[i] = f"{name}={_quote(value)}"
                    written = True
        if not written:
            lines.append(f"{names_for[field][0]}={_quote(value)}")
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    TOKEN_FILE.unlink(missing_ok=True)   # credentials changed: force a fresh login next time


def reload_env() -> None:
    """Re-read .env into this (long-running) process so new credentials apply without a restart."""
    from dotenv import load_dotenv
    load_dotenv(ENV_FILE, override=True)
