"""Central configuration: secrets come from .env, watchlists from config/symbols.yaml."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

IST = ZoneInfo("Asia/Kolkata")
TOKEN_FILE = ROOT / ".tokens" / "fyers_token.json"
LOG_DIR = ROOT / "logs"
REPORT_DIR = ROOT / "reports"
SETTINGS_FILE = Path(os.getenv("SETTINGS_FILE", str(ROOT / "config" / "settings.yaml")))

POSTGRES_DSN = os.getenv("POSTGRES_DSN", "postgresql://engine:engine@localhost:5434/market")
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6380/0")


def configure_libpq() -> None:
    """Make psycopg usable where Windows Application Control blocks psycopg-binary's DLLs.

    Uses psycopg's pure-Python implementation with the (signed) libpq.dll shipped by a
    local PostgreSQL install, or the folder given in LIBPQ_DIR. Must run before psycopg is imported.
    """
    if os.name != "nt" or os.getenv("PSYCOPG_IMPL"):
        return
    candidates = [os.getenv("LIBPQ_DIR", "")]
    candidates += sorted((str(p.parent) for p in Path("C:/Program Files/PostgreSQL").glob("*/bin/libpq.dll")),
                         reverse=True)
    for folder in candidates:
        if folder and Path(folder, "libpq.dll").exists():
            os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")
            os.environ["PSYCOPG_IMPL"] = "python"
            return


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class FyersCredentials:
    client_id: str      # API app id incl. type suffix, e.g. "ABCD1234-100"
    secret_key: str
    redirect_uri: str
    user_id: str        # Fyers login id, e.g. "XA12345"
    pin: str
    totp_secret: str

    @property
    def app_id(self) -> str:
        return self.client_id.split("-", 1)[0]

    @property
    def app_type(self) -> str:
        return self.client_id.split("-", 1)[1] if "-" in self.client_id else "100"

    def __repr__(self) -> str:  # never leak secrets into logs/tracebacks
        return f"FyersCredentials(client_id={self.client_id!r}, user_id={self.user_id!r})"


# field -> accepted env var names (first non-empty wins)
_ENV_NAMES = {
    "client_id": ("FYERS_CLIENT_ID", "FYERS_APP_ID"),
    "secret_key": ("FYERS_SECRET_KEY",),
    "redirect_uri": ("FYERS_REDIRECT_URI",),
    "user_id": ("FYERS_USER_ID", "FYERS_FY_ID"),
    "pin": ("FYERS_PIN",),
    "totp_secret": ("FYERS_TOTP_SECRET",),
}


def _env_first(names: tuple[str, ...]) -> str:
    for name in names:
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def fyers_credentials() -> FyersCredentials:
    values = {field: _env_first(names) for field, names in _ENV_NAMES.items()}
    missing = [" or ".join(_ENV_NAMES[f]) for f, v in values.items() if not v]
    if missing:
        raise ConfigError(f"Missing in .env: {', '.join(missing)} (see .env.example)")
    values["totp_secret"] = values["totp_secret"].replace(" ", "").upper()
    return FyersCredentials(**values)


@dataclass
class Settings:
    """Collector settings. The list of stocks is NOT here: it lives in the `subscriptions` table."""
    historical_resolutions: dict[str, date]   # resolution -> backfill start date
    tick_stream_maxlen: int
    candle_stream_maxlen: int
    reference_symbol: str
    daily_jump_pct: float
    thin_day_ratio: float


_RELATIVE_MARGIN_DAYS = 3   # stay just inside the broker's lookback window
# Fyers serves intraday candles (1, 5, 60-minute ...) for exactly the last 365 days (probed 2026-12-09:
# today-365 works, today-366 returns -50). `max` in settings.yaml means "as far back as Fyers allows".
INTRADAY_HISTORY_DAYS = 365
DAILY_MAX_LOOKBACK = "5y"


def _to_date(value, resolution: str = "1") -> date:
    """Accept a date, 'YYYY-MM-DD', a lookback like '5y', '18m', '90d' (relative to today IST),
    or 'max' = the deepest history Fyers serves for that resolution."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip().lower()
    if text == "max":
        if resolution.upper() in ("D", "1D"):
            return _to_date(DAILY_MAX_LOOKBACK)
        return datetime.now(IST).date() - timedelta(days=INTRADAY_HISTORY_DAYS)
    if text[:-1].isdigit() and text[-1:] in ("y", "m", "d"):
        n, unit = int(text[:-1]), text[-1]
        today = datetime.now(IST).date()
        if unit == "d":
            return today - timedelta(days=n)
        months = n * 12 if unit == "y" else n
        y, m = divmod(today.year * 12 + today.month - 1 - months, 12)
        start = date(y, m + 1, min(today.day, 28))
        return start + timedelta(days=_RELATIVE_MARGIN_DAYS)
    return date.fromisoformat(text)


def load_settings(path: Path = SETTINGS_FILE) -> Settings:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {} if path.exists() else {}
    hist = raw.get("historical") or {}
    rt = raw.get("realtime") or {}
    ver = raw.get("verification") or {}
    # YAML parses unquoted `1:` as int and `2020-01-01` as date; normalise both.
    resolutions = {str(k).strip(): _to_date(v, str(k).strip())
                   for k, v in (hist.get("resolutions") or {"1": "max"}).items()}
    return Settings(
        historical_resolutions=resolutions,
        tick_stream_maxlen=int(rt.get("tick_stream_maxlen", 50_000)),
        candle_stream_maxlen=int(rt.get("candle_stream_maxlen", 11_250)),
        reference_symbol=str(ver.get("reference_symbol", "NSE:NIFTY50-INDEX")),
        daily_jump_pct=float(ver.get("daily_jump_pct", 20)),
        thin_day_ratio=float(ver.get("thin_day_ratio", 0.8)),
    )
