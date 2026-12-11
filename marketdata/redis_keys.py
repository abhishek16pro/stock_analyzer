"""Redis key layout for realtime data. Strategies/backtester should import from here.

  md:tick:last:{symbol}           HASH    latest full quote (all fields Fyers sends)
  md:tick:stream:{symbol}         STREAM  raw ticks (capped, MAXLEN ~ tick_stream_maxlen)
  md:candle:1m:{symbol}           STREAM  closed 1-minute candles, entry id = candle start epoch ms
  md:candle:1m:current:{symbol}   HASH    the still-forming 1-minute candle
  md:ticks                        PUBSUB  every tick as JSON
  md:candles:1m                   PUBSUB  every closed 1-minute candle as JSON
  md:stream:status                HASH    streamer health (state, last_msg_at, counters)
  md:stream:symbols               SET     symbols currently subscribed
  md:stream:aliases               HASH    app symbol -> real contract streamed for it (MCX:GOLD-CONT -> MCX:GOLD27FEBFUT)
"""


def last_tick(symbol: str) -> str:
    return f"md:tick:last:{symbol}"


def tick_stream(symbol: str) -> str:
    return f"md:tick:stream:{symbol}"


def candle_stream(symbol: str, tf: str = "1m") -> str:
    return f"md:candle:{tf}:{symbol}"


def candle_current(symbol: str, tf: str = "1m") -> str:
    return f"md:candle:{tf}:current:{symbol}"


TICK_CHANNEL = "md:ticks"
CANDLE_CHANNEL = "md:candles:1m"
STATUS = "md:stream:status"
SYMBOLS = "md:stream:symbols"
ALIASES = "md:stream:aliases"     # continuous commodity series -> the contract whose ticks stand in for it
CONTROL = "md:stream:control"   # set to "stop" to ask a running streamer to shut down gracefully
