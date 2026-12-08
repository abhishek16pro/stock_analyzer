from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from .config import LOG_DIR

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def setup_logging(verbose: bool = False, logfile: str = "marketdata.log") -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    root.handlers.clear()

    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter(_FORMAT, "%H:%M:%S"))
    root.addHandler(console)

    file_handler = RotatingFileHandler(LOG_DIR / logfile, maxBytes=10_000_000, backupCount=5, encoding="utf-8")
    file_handler.setFormatter(logging.Formatter(_FORMAT))
    root.addHandler(file_handler)

    for noisy in ("urllib3", "websocket", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
