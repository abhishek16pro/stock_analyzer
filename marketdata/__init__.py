"""Market data layer: Fyers login, historical collection (Postgres), realtime ticks (Redis)."""
from .config import configure_libpq

configure_libpq()
