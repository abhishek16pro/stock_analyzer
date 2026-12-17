"""Costs of a long stock-option trade (buy, then sell before expiry; never exercised).

Statutory charges by date (rates on the PREMIUM turnover; edit here if they change):
  STT (sell side)       0.0625% until 30 Sep 2024, 0.1% from 1 Oct 2024, 0.15% from 1 Apr 2026 (Union Budget
                        2026-27; verify against your contract notes)
  NSE transaction       0.05% until 30 Sep 2024, 0.03503% from 1 Oct 2024 (NSE's uniform rate)
  SEBI fee              Rs 10 per crore = 0.0001%
  Stamp duty (buy)      0.003%
  GST                   18% on brokerage + transaction + SEBI fee
  Brokerage             Rs 20 per order (discount broker: an assumption, confirm with yours)

Execution (not in the data, so ESTIMATED; reports show 0.5x / 1x / 2x):
  The bhavcopy has trades, not quotes. Every fill pays half the bid/ask spread plus `impact_pct`, with the spread
  taken from the contract's liquidity on the signal day (contracts traded). Default tiers come from Fyers option-chain
  snapshots of near-the-money strikes (16 Dec 2026, chain.spread_stats): median full spread 1.2% (>= 1000 contracts),
  1.7% (200-999), 2.7% (50-199), 17% (< 50). The model uses roughly the 75th percentile of each tier, and contracts
  under 50 traded are not traded at all (see simulate.SimSpec.min_contracts). Stop fills pay `stop_slip_pct` more.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date

STT_SELL = ((date(2026, 4, 1), 0.15), (date(2024, 10, 1), 0.1), (date(2000, 1, 1), 0.0625))
EXCHANGE = ((date(2024, 10, 1), 0.03503), (date(2000, 1, 1), 0.05))
SEBI_PCT = 0.0001
STAMP_BUY_PCT = 0.003
GST = 0.18


def _rate(table, d: date) -> float:
    for start, pct in table:
        if d >= start:
            return pct
    return table[-1][1]


@dataclass(frozen=True)
class OptionCosts:
    brokerage_rs: float = 20.0
    # full bid/ask spread (% of premium) by contracts traded on the signal day: [(min contracts, spread %)]
    spread_tiers: tuple = ((1000, 1.6), (200, 2.4), (50, 4.0), (0, 20.0))
    impact_pct: float = 0.25           # per fill, on top of half the spread
    stop_slip_pct: float = 1.0         # extra on stop fills (fast markets)
    slippage_mult: float = 1.0         # sensitivity: 0.5 / 1 / 2

    def spread_pct(self, contracts: float) -> float:
        for lo, pct in self.spread_tiers:
            if contracts >= lo:
                return pct
        return self.spread_tiers[-1][1]

    def fill_slip(self, contracts: float, stop: bool = False) -> float:
        """Fraction of the premium lost on one fill."""
        pct = self.spread_pct(contracts) / 2 + self.impact_pct + (self.stop_slip_pct if stop else 0.0)
        return pct * self.slippage_mult / 100

    def charges(self, buy_value: float, sell_value: float, buy_day: date, sell_day: date) -> float:
        """Rs of statutory charges + brokerage for one round trip (premium turnovers in Rs)."""
        exch = (buy_value * _rate(EXCHANGE, buy_day) + sell_value * _rate(EXCHANGE, sell_day)) / 100
        sebi = (buy_value + sell_value) * SEBI_PCT / 100
        brok = 2 * self.brokerage_rs
        stt = sell_value * _rate(STT_SELL, sell_day) / 100
        stamp = buy_value * STAMP_BUY_PCT / 100
        return brok + exch + sebi + stt + stamp + GST * (brok + exch + sebi)

    def as_dict(self) -> dict:
        d = asdict(self)
        d["spread_tiers"] = [list(t) for t in self.spread_tiers]
        return d

    @classmethod
    def from_dict(cls, d: dict | None) -> "OptionCosts":
        d = dict(d or {})
        if "spread_tiers" in d:
            d["spread_tiers"] = tuple(tuple(t) for t in d["spread_tiers"])
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


def schedule() -> dict:
    """The rate tables, for reports."""
    return {"stt_sell_pct": [[str(a), b] for a, b in STT_SELL], "exchange_pct": [[str(a), b] for a, b in EXCHANGE],
            "sebi_pct": SEBI_PCT, "stamp_buy_pct": STAMP_BUY_PCT, "gst": GST}
