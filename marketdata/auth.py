"""Headless Fyers login using user id + PIN + TOTP.

Flow (Fyers API v3):
  1. send_login_otp_v2  (fy_id)              -> request_key
  2. verify_otp         (TOTP code)          -> request_key
  3. verify_pin_v2      (PIN)                -> trade access token
  4. api/v3/token       (bearer trade token) -> redirect URL carrying auth_code
  5. SessionModel.generate_token(auth_code)  -> API access_token

The resulting token is cached in .tokens/fyers_token.json and reused for the
rest of the IST day as long as Fyers still accepts it.
"""
from __future__ import annotations

import base64
import json
import logging
import threading
import time
from datetime import datetime
from urllib.parse import parse_qs, urlparse

import pyotp
import requests
from fyers_apiv3 import fyersModel

from .config import IST, LOG_DIR, TOKEN_FILE, FyersCredentials
from .credentials import fyers_credentials

log = logging.getLogger(__name__)

VAGATOR = "https://api-t2.fyers.in/vagator/v2"
API_V3 = "https://api-t1.fyers.in/api/v3"


class FyersLoginError(RuntimeError):
    pass


def _b64(value: str) -> str:
    return base64.b64encode(str(value).encode()).decode()


def _post(session: requests.Session, url: str, payload: dict, step: str, headers: dict | None = None) -> dict:
    try:
        resp = session.post(url, json=payload, headers=headers, timeout=20, allow_redirects=False)
    except requests.RequestException as exc:
        raise FyersLoginError(f"{step}: network error: {exc}") from exc
    if resp.status_code == 429:
        raise FyersLoginError(f"{step}: Fyers is rate-limiting this machine's IP (HTTP 429, too many login "
                              "attempts). It clears on its own if no login is tried for a while.")
    try:
        data = resp.json()
    except ValueError:
        raise FyersLoginError(f"{step}: non-JSON response (HTTP {resp.status_code}): {resp.text[:300]}")
    if resp.status_code not in (200, 308) or data.get("s") == "error":
        raise FyersLoginError(f"{step} failed (HTTP {resp.status_code}): {data.get('message') or data}")
    return data


def _fresh_totp(secret: str) -> str:
    """Return a TOTP code, waiting for the next window if the current one is about to expire."""
    totp = pyotp.TOTP(secret)
    remaining = totp.interval - (time.time() % totp.interval)
    if remaining < 5:
        time.sleep(remaining + 0.5)
    return totp.now()


def _extract_auth_code(data: dict) -> str:
    url = data.get("Url") or data.get("url") or (data.get("data") or {}).get("url") or ""
    code = parse_qs(urlparse(url).query).get("auth_code", [None])[0]
    if not code:
        raise FyersLoginError(f"auth_code missing in token response: {data}")
    return code


def login(creds: FyersCredentials) -> str:
    """Perform the full headless login and return a fresh API access token."""
    try:
        pyotp.TOTP(creds.totp_secret).now()
    except Exception as exc:  # binascii.Error etc.
        raise FyersLoginError("FYERS_TOTP_SECRET is not a valid base32 TOTP secret") from exc

    s = requests.Session()
    log.info("Fyers login: requesting OTP session for %s", creds.user_id)
    d = _post(s, f"{VAGATOR}/send_login_otp_v2", {"fy_id": _b64(creds.user_id), "app_id": "2"}, "send_login_otp")
    request_key = d["request_key"]

    d = _post(s, f"{VAGATOR}/verify_otp", {"request_key": request_key, "otp": _fresh_totp(creds.totp_secret)}, "verify_totp")
    request_key = d["request_key"]

    d = _post(
        s,
        f"{VAGATOR}/verify_pin_v2",
        {"request_key": request_key, "identity_type": "pin", "identifier": _b64(creds.pin)},
        "verify_pin",
    )
    trade_token = d["data"]["access_token"]

    d = _post(
        s,
        f"{API_V3}/token",
        {
            "fyers_id": creds.user_id,
            "app_id": creds.app_id,
            "redirect_uri": creds.redirect_uri,
            "appType": creds.app_type,
            "code_challenge": "",
            "state": "marketdata",
            "scope": "",
            "nonce": "",
            "response_type": "code",
            "create_cookie": True,
        },
        "authorize_app",
        headers={"Authorization": f"Bearer {trade_token}"},
    )
    auth_code = _extract_auth_code(d)

    session = fyersModel.SessionModel(
        client_id=creds.client_id,
        secret_key=creds.secret_key,
        redirect_uri=creds.redirect_uri,
        response_type="code",
        grant_type="authorization_code",
    )
    session.set_token(auth_code)
    resp = session.generate_token()
    token = resp.get("access_token") if isinstance(resp, dict) else None
    if not token:
        raise FyersLoginError(f"generate_token failed: {resp}")
    log.info("Fyers login successful")
    return token


# ---------------------------------------------------------------- token cache

def _load_cached(creds: FyersCredentials) -> str | None:
    if not TOKEN_FILE.exists():
        return None
    try:
        data = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if data.get("client_id") != creds.client_id:
        return None
    if data.get("date") != datetime.now(IST).date().isoformat():
        return None  # Fyers tokens are daily; always start the day with a fresh one
    return data.get("access_token")


def _save_cached(creds: FyersCredentials, token: str, prof: dict | None = None) -> None:
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(IST)
    data = (prof or {}).get("data") or {}
    TOKEN_FILE.write_text(
        json.dumps({"client_id": creds.client_id, "access_token": token,
                    "date": now.date().isoformat(), "created_at": now.isoformat(),
                    "name": data.get("name"), "fy_id": data.get("fy_id")}),
        encoding="utf-8",
    )


def token_info() -> dict:
    """Cached-token metadata without the token itself (for the UI)."""
    backoff = _backoff_info()
    try:
        data = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"logged_in": False, **backoff}
    return {
        "logged_in": data.get("date") == datetime.now(IST).date().isoformat(),
        "date": data.get("date"), "created_at": data.get("created_at"),
        "name": data.get("name"), "fy_id": data.get("fy_id"), **backoff,
    }


# ---------------------------------------------------------------- failed-login backoff
# Every Fyers call path (each queued download, the stream manager, token-expiry re-login)
# can trigger a login. Without a pause after a failure they retry back to back, Fyers
# answers HTTP 429 and blocks the IP, and repeated wrong PIN/TOTP attempts can lock the
# account. After a failure, automatic logins wait; a manual login always goes through.

FAIL_COOLDOWN_SEC = 15 * 60
RATE_LIMIT_COOLDOWN_SEC = 30 * 60
MAX_COOLDOWN_SEC = 2 * 60 * 60
_backoff = {"until": 0.0, "failures": 0, "error": None}


def _note_failure(exc: Exception) -> None:
    _backoff["failures"] += 1
    base = RATE_LIMIT_COOLDOWN_SEC if "HTTP 429" in str(exc) else FAIL_COOLDOWN_SEC
    wait = min(base * 2 ** (_backoff["failures"] - 1), MAX_COOLDOWN_SEC)
    _backoff.update(until=time.time() + wait, error=str(exc))
    log.error("Fyers login failed: %s. Automatic logins paused for %d min.", exc, wait // 60)


def _backoff_info() -> dict:
    if not _backoff["error"]:
        return {}
    until = _backoff["until"]
    return {"error": _backoff["error"],
            "retry_at": datetime.fromtimestamp(until, IST).isoformat(timespec="seconds")
            if until > time.time() else None}


def _client(creds: FyersCredentials, token: str) -> fyersModel.FyersModel:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    return fyersModel.FyersModel(client_id=creds.client_id, token=token, is_async=False, log_path=str(LOG_DIR))


def _token_works(creds: FyersCredentials, token: str) -> dict | None:
    try:
        resp = _client(creds, token).get_profile()
    except Exception as exc:
        log.debug("profile check raised %s", exc)
        return None
    return resp if isinstance(resp, dict) and resp.get("s") == "ok" else None


_LOGIN_LOCK = threading.Lock()   # the service logs in from several threads


def get_access_token(force: bool = False, creds: FyersCredentials | None = None, manual: bool = False) -> str:
    """`manual` = the user asked for this login (button / CLI): it ignores the failed-login pause."""
    with _LOGIN_LOCK:
        return _get_access_token(force, creds, manual)


def _get_access_token(force: bool, creds: FyersCredentials | None, manual: bool) -> str:
    creds = creds or fyers_credentials()
    if not force:
        cached = _load_cached(creds)
        if cached and _token_works(creds, cached):
            log.debug("Using cached Fyers token")
            return cached
    if not manual and time.time() < _backoff["until"]:
        at = datetime.fromtimestamp(_backoff["until"], IST).strftime("%H:%M")
        raise FyersLoginError(f"{_backoff['error']} (automatic login paused until {at} IST; "
                              "use Login again to retry now)")
    try:
        token = login(creds)
        prof = _token_works(creds, token)
        if not prof:
            raise FyersLoginError("Fresh token was rejected by the profile endpoint")
    except Exception as exc:
        _note_failure(exc)
        raise
    _backoff.update(until=0.0, failures=0, error=None)
    _save_cached(creds, token, prof)
    return token


def get_fyers(force_login: bool = False) -> fyersModel.FyersModel:
    """Authenticated REST client (logs in automatically when needed)."""
    creds = fyers_credentials()
    return _client(creds, get_access_token(force=force_login, creds=creds))


def profile(force_login: bool = False) -> dict:
    creds = fyers_credentials()
    token = get_access_token(force=force_login, creds=creds, manual=True)   # used by the `login` CLI
    return _token_works(creds, token) or {}
