"""Trading costs for ORB Lab sector studies: brokerage, taxes, exchange charges and slippage.

Every trade is sized to the same capital (`capital`, Rs, e.g. 1,00,000 per trade), so every cost is a fixed
percentage of the traded value and can be charged as a round-trip % of the entry price:

  pts_after_costs = pts - entry * round_trip_pct / 100

Statutory rates below are the Indian intraday rates in force in 2026 (equity delivery and F&O differ; ORB is
intraday). Edit them here if they change. Brokerage is a discount-broker model: per order, the lower of a flat
Rs amount and a % of the order value.
"""
from __future__ import annotations

# % of the traded value per side (buy = entry of a long / exit of a short; sell = the other side)
STATUTORY = {
    "NSE": {  # NSE equity intraday
        "stt_sell": 0.025,            # Securities Transaction Tax, sell side only
        "exchange": 0.00297,          # NSE transaction charge, both sides
        "sebi": 0.0001,               # SEBI turnover fee (Rs 10 per crore), both sides
        "stamp_buy": 0.003,           # stamp duty, buy side only
    },
    "MCX": {  # MCX non-agri commodity futures (gold, silver)
        "stt_sell": 0.01,             # Commodity Transaction Tax, sell side only
        "exchange": 0.0021,           # MCX transaction charge, both sides
        "sebi": 0.0001,
        "stamp_buy": 0.002,
    },
}
GST = 18.0                            # % on brokerage + exchange charges + SEBI fee

DEFAULTS = {
    "capital": 100000.0,              # Rs traded per trade (position size); all costs scale with it
    "brokerage_per_order": 20.0,      # Rs, flat per executed order ...
    "brokerage_pct": 0.03,            # ... or this % of the order value, whichever is lower
    "slippage_pct": 0.02,             # % of price lost per side to the bid/ask spread and fills
}


def clean(raw: dict | None) -> dict:
    """User input -> cost settings. Raises ValueError with a readable message."""
    out = dict(DEFAULTS)
    for k, (lo, hi) in {"capital": (1000, 1e9), "brokerage_per_order": (0, 1000), "brokerage_pct": (0, 1),
                        "slippage_pct": (0, 1)}.items():
        if raw and raw.get(k) not in (None, ""):
            try:
                v = float(raw[k])
            except (TypeError, ValueError):
                raise ValueError(f"{k}: not a number") from None
            if not lo <= v <= hi:
                raise ValueError(f"{k}: must be between {lo:g} and {hi:g}")
            out[k] = v
    return out


def breakdown(c: dict, exchange: str = "NSE") -> dict:
    """Round-trip cost of one trade as % of the traded value, item by item."""
    st = STATUTORY.get(exchange, STATUTORY["NSE"])
    per_order = min(c["brokerage_per_order"], c["capital"] * c["brokerage_pct"] / 100)
    brokerage = 2 * per_order / c["capital"] * 100
    exch, sebi = 2 * st["exchange"], 2 * st["sebi"]
    items = {
        "brokerage": brokerage,
        "stt": st["stt_sell"],
        "exchange": exch,
        "sebi": sebi,
        "stamp": st["stamp_buy"],
        "gst": GST / 100 * (brokerage + exch + sebi),
        "slippage": 2 * c["slippage_pct"],
    }
    total = sum(items.values())
    return {"exchange": exchange, "items": {k: round(v, 5) for k, v in items.items()},
            "round_trip_pct": round(total, 5),
            "round_trip_rs": round(total / 100 * c["capital"], 2), "capital": c["capital"]}


def round_trip_pct(c: dict, exchange: str = "NSE") -> float:
    return breakdown(c, exchange)["round_trip_pct"]
