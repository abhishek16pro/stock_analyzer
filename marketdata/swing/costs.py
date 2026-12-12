"""Transaction costs for swing trades in Indian stocks: stock futures, or cash delivery.

Statutory rates in force in 2026 (edit here if they change); the broker part is an assumption until confirmed:
  futures   STT 0.02% sell side, NSE transaction 0.00173%, SEBI 0.0001%, stamp 0.002% buy side,
            GST 18% on brokerage + exchange + SEBI
  delivery  STT 0.1% buy AND sell, NSE transaction 0.00297%, SEBI 0.0001%, stamp 0.015% buy side,
            GST 18% as above, DP charge per stock sold (Rs, incl. GST)
  brokerage per order: the lower of a flat Rs amount and a % of the order value (discount-broker model)

Not from history, therefore ESTIMATES (reports say so and show 1x / 0.75x / 0.5x / 0.25x):
  spread    per stock and day, `spread_model`:
              "tiered" (default since SW-0006): by the stock's average traded value - >= Rs 500 cr 0.03%,
                       >= 100 cr 0.05%, >= 25 cr 0.10%, else 0.20% - and never below one tick (0.05) / price;
              "abdi_ranaldo" (SW-0001..0005): estimated from daily C/H/L. Checked against known spreads it is
                       unreliable (RELIANCE 0.16%, INFY 0.26% in 2024 vs ~0.01-0.02% real) and was replaced.
            half of it is paid on every fill, plus `impact_pct` per side; stop orders pay an extra `stop_slip_pct`
  carry     a long future costs about (interest - dividend yield) per year vs the spot price series; a short
            future would earn it, but that credit is NOT counted (conservative)

Option buying is NOT modelled: an option's P&L depends on its own premium, IV and decay, so it needs real option
prices (Fyers Prime expired-contract data), not the stock's candles.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

STATUTORY = {
    "futures": {"stt_buy": 0.0, "stt_sell": 0.02, "exchange": 0.00173, "sebi": 0.0001, "stamp_buy": 0.002},
    "cash": {"stt_buy": 0.1, "stt_sell": 0.1, "exchange": 0.00297, "sebi": 0.0001, "stamp_buy": 0.015},
}
GST = 0.18


@dataclass(frozen=True)
class CostModel:
    vehicle: str = "futures"            # futures | cash
    brokerage_rs: float = 20.0          # flat Rs per order ...
    brokerage_pct: float = 0.03         # ... or this % of the order value, whichever is lower
    dp_charge_rs: float = 16.0          # cash delivery: per stock sold (CDSL + broker, incl. GST)
    impact_pct: float = 0.02            # % per side on top of half the estimated spread
    stop_slip_pct: float = 0.05         # % extra when a stop order fills
    carry_pct_year: float = 5.5         # futures, longs only: interest minus dividend yield
    mult: float = 1.0                   # cost sensitivity multiplier (1, 0.75, 0.5, 0.25)
    spread_model: str = "tiered"        # tiered | abdi_ranaldo (see module doc)

    def to_dict(self) -> dict:
        return asdict(self)

    def side_pct(self, buy: bool, notional: float, half_spread_pct: float, stop: bool = False) -> float:
        """Cost of one fill as % of its notional."""
        st = STATUTORY[self.vehicle]
        brok = min(self.brokerage_rs, notional * self.brokerage_pct / 100) / notional * 100 if notional > 0 else 0
        stat = (st["stt_buy"] + st["stamp_buy"]) if buy else st["stt_sell"]
        fees = st["exchange"] + st["sebi"]
        pct = brok + stat + fees + GST * (brok + fees) + half_spread_pct + self.impact_pct
        if stop:
            pct += self.stop_slip_pct
        if not buy and self.vehicle == "cash" and notional > 0:
            pct += self.dp_charge_rs / notional * 100
        return pct * self.mult

    def trade_cost_rs(self, side: int, qty: int, entry: float, exit_: float, sessions_held: int,
                      half_spread_entry: float, half_spread_exit: float, stop_exit: bool) -> float:
        """Rs cost of a round trip. side 1 = long (buy then sell), -1 = short (sell then buy)."""
        n_in, n_out = qty * entry, qty * exit_
        c = n_in * self.side_pct(side == 1, n_in, half_spread_entry) / 100
        c += n_out * self.side_pct(side != 1, n_out, half_spread_exit, stop_exit) / 100
        if self.vehicle == "futures" and side == 1:
            c += n_in * self.carry_pct_year / 100 * sessions_held / 250 * self.mult
        return c

    def round_trip_pct(self, notional: float = 500000.0, half_spread_pct: float = 0.03) -> dict:
        """Illustration for reports: % of notional for one long round trip held 10 sessions."""
        buy = self.side_pct(True, notional, half_spread_pct)
        sell = self.side_pct(False, notional, half_spread_pct)
        carry = self.carry_pct_year * 10 / 250 * self.mult if self.vehicle == "futures" else 0.0
        return {"buy_pct": round(buy, 4), "sell_pct": round(sell, 4), "carry_10_sessions_pct": round(carry, 4),
                "total_pct": round(buy + sell + carry, 4), "notional": notional,
                "half_spread_pct": half_spread_pct}


TIERS = ((500e7, 0.03), (100e7, 0.05), (25e7, 0.10), (0.0, 0.20))   # (min avg traded value Rs, full spread %)
TICK = 0.05


def tiered_spread(tv, price):
    """Full spread as a FRACTION (same unit as features.spread_est), arrays or scalars."""
    import numpy as np
    tv = np.asarray(tv, dtype=float)
    pct = np.full(tv.shape, TIERS[-1][1])
    for lo, sp in reversed(TIERS[:-1]):
        pct = np.where(tv >= lo, sp, pct)
    with np.errstate(invalid="ignore", divide="ignore"):
        frac = np.maximum(pct / 100, TICK / np.asarray(price, dtype=float))
    return np.where(np.isfinite(frac), frac, TIERS[-1][1] / 100)


def from_dict(d: dict | None) -> CostModel:
    d = dict(d or {})
    d.setdefault("spread_model", "abdi_ranaldo")      # specs frozen before the field existed (SW-0001..0005)
    allowed = CostModel.__dataclass_fields__
    return CostModel(**{k: v for k, v in d.items() if k in allowed})
