"""Fyers credentials, stored in Postgres (`app_settings`, key 'fyers_credentials').

The database is the only place they are read from. `.env` is consulted once, on the first
read when the database holds nothing yet, so an older install keeps working: its FYERS_*
values are copied into the database and can then be deleted from `.env`.
"""
from __future__ import annotations

import logging
import os
import re

import pyotp

from .config import TOKEN_FILE, ConfigError, FyersCredentials

log = logging.getLogger(__name__)

SETTING_KEY = "fyers_credentials"

# field, label, legacy .env names (import only), secret?
FIELDS = [
    ("client_id", "App ID (with suffix, e.g. XXXX-200)", ("FYERS_CLIENT_ID", "FYERS_APP_ID"), False),
    ("secret_key", "App secret key", ("FYERS_SECRET_KEY",), True),
    ("redirect_uri", "Redirect URI", ("FYERS_REDIRECT_URI",), False),
    ("user_id", "Fyers client ID (e.g. XA12345)", ("FYERS_USER_ID", "FYERS_FY_ID"), False),
    ("pin", "4-digit PIN", ("FYERS_PIN",), True),
    ("totp_secret", "TOTP secret key", ("FYERS_TOTP_SECRET",), True),
]
_NAMES = [f for f, *_ in FIELDS]


def _from_env() -> dict[str, str]:
    out = {}
    for field, _, names, _ in FIELDS:
        value = next((v for n in names if (v := os.getenv(n, "").strip())), "")
        if value:
            out[field] = value
    return out


def _normalise(field: str, value: str) -> str:
    value = value.strip()
    return value.replace(" ", "").upper() if field == "totp_secret" else value


def load() -> dict[str, str]:
    """All stored values (empty strings for unset fields)."""
    from .db import postgres as pg
    from .subscriptions import get_setting, set_setting
    with pg.connect() as conn:
        stored = get_setting(conn, SETTING_KEY)
        if stored is None:
            stored = {k: _normalise(k, v) for k, v in _from_env().items()}
            if stored:
                set_setting(conn, SETTING_KEY, stored)
                log.info("Copied Fyers credentials from .env into the database (%s); "
                         "the FYERS_* lines in .env are no longer read", ", ".join(stored))
    return {f: str((stored or {}).get(f) or "") for f in _NAMES}


def fyers_credentials() -> FyersCredentials:
    values = load()
    missing = [label for field, label, _, _ in FIELDS if not values[field]]
    if missing:
        raise ConfigError(f"Fyers credentials missing: {', '.join(missing)}. Enter them on the Settings page.")
    return FyersCredentials(**values)


def _mask(value: str) -> str:
    return "" if not value else "•" * 6 + (value[-2:] if len(value) > 6 else "")


def read_masked() -> list[dict]:
    """For the Settings page: secrets come back masked."""
    values = load()
    return [{"field": f, "label": label, "secret": secret, "set": bool(values[f]),
             "value": _mask(values[f]) if secret else values[f]}
            for f, label, _, secret in FIELDS]


def validate(updates: dict[str, str]) -> list[str]:
    errors = []
    if "client_id" in updates and "-" not in updates["client_id"]:
        errors.append("App ID must include its suffix, e.g. XXXX-200")
    if "pin" in updates and not re.fullmatch(r"\d{4,6}", updates["pin"]):
        errors.append("PIN must be 4-6 digits")
    if "totp_secret" in updates:
        try:
            pyotp.TOTP(_normalise("totp_secret", updates["totp_secret"])).now()
        except Exception:
            errors.append("TOTP secret is not a valid base32 key")
    if "redirect_uri" in updates and not updates["redirect_uri"].startswith(("http://", "https://")):
        errors.append("Redirect URI must start with http:// or https://")
    return errors


def save(updates: dict[str, str]) -> None:
    """Apply non-empty updates for known fields."""
    from .db import postgres as pg
    from .subscriptions import set_setting
    values = load()
    values.update({k: _normalise(k, v) for k, v in updates.items() if k in values and v.strip()})
    with pg.connect() as conn:
        set_setting(conn, SETTING_KEY, values)
    TOKEN_FILE.unlink(missing_ok=True)   # credentials changed: force a fresh login next time
