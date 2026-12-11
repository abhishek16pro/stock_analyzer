"""Trading sessions per exchange (IST).

NSE cash   09:15-15:30, 375 one-minute bars.
MCX        09:00-23:30 during US daylight saving (2nd Sunday of March .. 1st Sunday of November), 09:00-23:55
           otherwise. Matrices always span 09:00-23:55 (895 bars); on 23:30 days the last 25 minutes are empty.
Bar i starts at `start + i` minutes. Strategy times (opening range, entry deadline, square-off) are bar indices
in their own session.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import time as dtime


@dataclass(frozen=True)
class Session:
    name: str
    start_min: int        # minutes after midnight of bar 0
    bars: int             # matrix width (latest possible close - start)
    square_off: int       # bar index: open positions close at the close of the bar before it
    min_bars: int         # fewer bars than this = half / special session, skipped by the backtests
    close_label: str      # for texts, e.g. "15:30" or "23:30 / 23:55"

    def index(self, t: str | dtime) -> int:
        """'09:30' -> index of the bar starting at that time."""
        if isinstance(t, str):
            t = dtime.fromisoformat(t)
        return t.hour * 60 + t.minute - self.start_min

    def time(self, i: int) -> str:
        m = self.start_min + int(i)
        return f"{m // 60:02d}:{m % 60:02d}"

    @property
    def start(self) -> str:
        return self.time(0)

    def public(self) -> dict:
        return {"name": self.name, "start": self.start, "bars": self.bars, "square_off": self.time(self.square_off),
                "square_off_index": self.square_off, "close": self.close_label}


NSE = Session("NSE", 9 * 60 + 15, 375, 360, 300, "15:30")
# Square-off 23:15: 15 minutes before the earliest MCX close (23:30 in US summer time).
MCX = Session("MCX", 9 * 60, 895, 14 * 60 + 15, 700, "23:30 / 23:55")
SESSIONS = {"NSE": NSE, "MCX": MCX}


def session_for(symbol: str) -> Session:
    return MCX if symbol.upper().startswith("MCX:") else NSE
