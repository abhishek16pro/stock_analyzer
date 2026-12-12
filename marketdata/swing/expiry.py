"""NSE monthly expiry of stock derivatives.

Rule: last Thursday of the month for contracts expiring up to 31 Aug 2025; last Tuesday from 1 Sep 2025 (NSE
circular, effective Sep 2025). When that day is a holiday, the previous trading day. Holidays come from the
trading calendar itself (days the NIFTY 50 traded), so the calendar is exact for history; for months beyond the
data the nominal weekday is used.

Stock F&O is physically settled (since 2018-19), so a swing trade must be closed before expiry day:
`exit_index` gives the last session a position may be held (the session before expiry).
"""
from __future__ import annotations

import calendar
from bisect import bisect_left, bisect_right
from datetime import date

import numpy as np

TUESDAY_FROM = date(2025, 9, 1)


def nominal_expiry(year: int, month: int) -> date:
    weekday = calendar.TUESDAY if date(year, month, 1) >= TUESDAY_FROM else calendar.THURSDAY
    last = calendar.monthrange(year, month)[1]
    d = date(year, month, last)
    while d.weekday() != weekday:
        d = date(year, month, d.day - 1)
    return d


def monthly_expiries(trading_days: list[date]) -> list[date]:
    """Actual expiry date of every month covered by the calendar (sorted)."""
    if not trading_days:
        return []
    days = sorted(trading_days)
    out = []
    y, m = days[0].year, days[0].month
    while (y, m) <= (days[-1].year, days[-1].month):
        nom = nominal_expiry(y, m)
        if nom > days[-1]:
            out.append(nom)                       # beyond the data: holidays unknown
        else:
            i = bisect_right(days, nom) - 1       # last trading day on or before the nominal date
            if i >= 0 and (days[i].year, days[i].month) == (y, m):
                out.append(days[i])
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


class ExpiryCalendar:
    """Expiry lookups on the index grid of a trading calendar."""

    def __init__(self, trading_days: list[date]):
        self.days = list(trading_days)
        self.expiries = monthly_expiries(self.days)
        # index of each expiry on the calendar (expiries beyond the data map past the end)
        self.exp_idx = np.array([bisect_left(self.days, e) for e in self.expiries], dtype=np.int64)

    def expiry_for_entry(self, entry_idx: int, min_sessions: int) -> tuple[date, int] | None:
        """The nearest monthly contract that leaves at least `min_sessions` sessions to hold (entry day included,
        expiry day excluded); otherwise the next month. Returns (expiry date, last holding index)."""
        k = int(np.searchsorted(self.exp_idx, entry_idx, side="right"))   # first expiry strictly after entry
        while k < len(self.expiries):
            last_hold = int(self.exp_idx[k]) - 1
            if last_hold - entry_idx + 1 >= min_sessions:
                return self.expiries[k], last_hold
            k += 1
        return None
