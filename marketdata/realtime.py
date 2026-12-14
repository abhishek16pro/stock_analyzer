"""Realtime market data: Fyers data websocket -> Redis.

The websocket callback only enqueues messages; a writer thread drains the queue
and writes to Redis in pipelined batches, so a slow Redis never blocks the feed.
Ticks are also aggregated into 1-minute candles.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
from datetime import datetime
from datetime import time as dtime

import redis
from fyers_apiv3.FyersWebsocket import data_ws

from . import redis_keys as K
from .auth import get_access_token
from .config import IST, LOG_DIR, REDIS_URL
from .credentials import fyers_credentials

log = logging.getLogger(__name__)

SUBSCRIBE_BATCH = 100
CANDLE_CLOSE_GRACE_SEC = 3   # close a candle this long after its minute ends even with no new tick


def redis_client() -> redis.Redis:
    return redis.Redis.from_url(REDIS_URL, decode_responses=True, health_check_interval=30)


# ------------------------------------------------------------------ candles

class CandleAggregator:
    """Builds fixed-interval OHLCV candles from ticks, using the exchange trade time.

    Volume comes from the day's cumulative traded volume (`vol_traded_today`),
    so a candle's volume is the difference across the minute.
    """

    def __init__(self, interval_sec: int = 60):
        self.interval = interval_sec
        self._current: dict[str, dict] = {}
        self._last_cum_vol: dict[str, int] = {}
        self._last_closed: dict[str, int] = {}
        self._seen: set[str] = set()   # symbols whose first (partial) candle has been opened
        self._lock = threading.Lock()

    def update(self, symbol: str, ts: int, price: float, cum_vol: int | None,
               last_qty: int | None) -> tuple[dict | None, dict | None]:
        """Apply a tick. Returns (closed_candle_or_None, current_candle_or_None)."""
        bucket = ts - ts % self.interval
        with self._lock:
            if bucket <= self._last_closed.get(symbol, -1):
                return None, None  # late tick for an already-closed candle
            cur = self._current.get(symbol)
            closed = None
            if cur is not None and bucket < cur["t"]:
                return None, None
            if cur is None or bucket > cur["t"]:
                if cur is not None:
                    closed = self._close(symbol, cur)
                base = self._last_cum_vol.get(symbol)
                if base is None and cum_vol:
                    base = max(0, cum_vol - (last_qty or 0))
                # p=1 marks a partial candle: the first one after (re)start may have missed earlier ticks
                cur = {"t": bucket, "o": price, "h": price, "l": price, "c": price, "v": 0,
                       "p": 0 if symbol in self._seen else 1, "_v0": base}
                self._seen.add(symbol)
                self._current[symbol] = cur
            else:
                cur["h"] = max(cur["h"], price)
                cur["l"] = min(cur["l"], price)
                cur["c"] = price
            if cum_vol:
                if cur["_v0"] is None:
                    cur["_v0"] = cum_vol
                cur["v"] = max(0, cum_vol - cur["_v0"])
                self._last_cum_vol[symbol] = cum_vol
            return closed, _public(cur)

    def _close(self, symbol: str, cur: dict) -> dict:
        self._last_closed[symbol] = cur["t"]
        return _public(cur, symbol)

    def close_stale(self, now: float) -> list[dict]:
        """Close candles whose interval ended more than the grace period ago."""
        out = []
        with self._lock:
            for symbol, cur in list(self._current.items()):
                if now >= cur["t"] + self.interval + CANDLE_CLOSE_GRACE_SEC:
                    out.append(self._close(symbol, cur))
                    del self._current[symbol]
        return out

    def flush(self) -> list[dict]:
        with self._lock:
            out = [self._close(s, {**c, "p": 1}) for s, c in self._current.items()]  # cut short by shutdown
            self._current.clear()
        return out


def _public(cur: dict, symbol: str | None = None) -> dict:
    d = {k: v for k, v in cur.items() if not k.startswith("_")}
    if symbol:
        d["symbol"] = symbol
    return d


# ------------------------------------------------------------------ writer

class RedisWriter(threading.Thread):
    def __init__(self, client: redis.Redis, tick_maxlen: int, candle_maxlen: int):
        super().__init__(name="redis-writer", daemon=True)
        self.r = client
        self.tick_maxlen = tick_maxlen
        self.candle_maxlen = candle_maxlen
        self.q: queue.Queue[dict] = queue.Queue(maxsize=200_000)
        self.agg = CandleAggregator(60)
        self._stop_evt = threading.Event()
        self.ticks = 0
        self.candles = 0
        self.dropped = 0
        self.last_msg_at = 0.0

    def put(self, msg: dict) -> None:
        try:
            self.q.put_nowait(msg)
        except queue.Full:
            self.dropped += 1
            if self.dropped % 1000 == 1:
                log.warning("Tick queue full; dropped %d ticks so far", self.dropped)

    def stop(self) -> None:
        self._stop_evt.set()

    def run(self) -> None:
        last_status = 0.0
        while not (self._stop_evt.is_set() and self.q.empty()):
            batch = self._drain(max_items=1000, timeout=0.5)
            pipe = self.r.pipeline(transaction=False)
            for msg in batch:
                self._write_tick(pipe, msg)
            for candle in self.agg.close_stale(time.time()):
                self._write_closed_candle(pipe, candle)
            now = time.time()
            if now - last_status >= 5:
                self._write_status(pipe, "streaming")
                last_status = now
            self._execute(pipe)

        pipe = self.r.pipeline(transaction=False)
        for candle in self.agg.flush():
            self._write_closed_candle(pipe, candle)
        self._write_status(pipe, "stopped")
        self._execute(pipe)

    def _drain(self, max_items: int, timeout: float) -> list[dict]:
        try:
            batch = [self.q.get(timeout=timeout)]
        except queue.Empty:
            return []
        while len(batch) < max_items:
            try:
                batch.append(self.q.get_nowait())
            except queue.Empty:
                break
        return batch

    def _execute(self, pipe) -> None:
        if not len(pipe):
            return
        try:
            results = pipe.execute(raise_on_error=False)
        except redis.RedisError as exc:
            log.error("Redis write failed, batch lost: %s", exc)
            time.sleep(1)
            return
        for res in results:
            if isinstance(res, Exception) and "equal or smaller" not in str(res):
                log.warning("Redis command error: %s", res)

    def _write_tick(self, pipe, msg: dict) -> None:
        symbol = msg["symbol"]
        fields = {k: v for k, v in msg.items() if isinstance(v, (int, float, str)) and not isinstance(v, bool)}
        fields["recv_ts"] = round(time.time(), 3)
        pipe.hset(K.last_tick(symbol), mapping=fields)
        pipe.xadd(K.tick_stream(symbol), fields, maxlen=self.tick_maxlen, approximate=True)
        pipe.publish(K.TICK_CHANNEL, json.dumps(fields, separators=(",", ":")))
        self.ticks += 1
        self.last_msg_at = time.time()

        ts = int(msg.get("last_traded_time") or msg.get("exch_feed_time") or time.time())
        closed, current = self.agg.update(
            symbol, ts, float(msg["ltp"]), _int_or_none(msg.get("vol_traded_today")),
            _int_or_none(msg.get("last_traded_qty")),
        )
        if closed:
            self._write_closed_candle(pipe, closed)
        if current:
            pipe.hset(K.candle_current(symbol), mapping=current)

    def _write_closed_candle(self, pipe, candle: dict) -> None:
        symbol = candle["symbol"]
        body = {k: candle[k] for k in ("t", "o", "h", "l", "c", "v", "p")}
        # Stream id = candle start in ms, so consumers can XRANGE by time.
        pipe.xadd(K.candle_stream(symbol), body, id=f"{candle['t'] * 1000}-0",
                  maxlen=self.candle_maxlen, approximate=True)
        pipe.publish(K.CANDLE_CHANNEL, json.dumps(candle, separators=(",", ":")))
        pipe.delete(K.candle_current(symbol))
        self.candles += 1

    def _write_status(self, pipe, state: str) -> None:
        pipe.hset(K.STATUS, mapping={
            "state": state,
            "updated_at": datetime.now(IST).isoformat(timespec="seconds"),
            "last_msg_at": datetime.fromtimestamp(self.last_msg_at, IST).isoformat(timespec="seconds") if self.last_msg_at else "",
            "ticks": self.ticks,
            "candles": self.candles,
            "dropped": self.dropped,
            "queue": self.q.qsize(),
        })


def _int_or_none(value) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ websocket

class MarketStream:
    """Fyers websocket session writing to Redis. Symbols can be changed while connected.

    Non-blocking: start() / update_symbols() / stop(). `run()` is the blocking CLI wrapper.
    """

    def __init__(self, tick_maxlen: int, candle_maxlen: int):
        self.tick_maxlen = tick_maxlen
        self.candle_maxlen = candle_maxlen
        self.r = redis_client()
        self.r.ping()
        self.symbols: list[str] = []
        self._lock = threading.Lock()
        self.writer: RedisWriter | None = None
        self.socket = None
        self.started_at: float | None = None

    @property
    def running(self) -> bool:
        return self.socket is not None

    def connected(self) -> bool:
        try:
            return bool(self.socket and self.socket.is_connected())
        except Exception:
            return False

    # callbacks run on the websocket thread: keep them cheap
    def _on_connect(self) -> None:
        with self._lock:
            symbols = list(self.symbols)
        log.info("Websocket connected; subscribing %d symbols", len(symbols))
        self._subscribe(symbols)
        self._publish_symbols(symbols)
        self.r.hset(K.STATUS, mapping={"state": "connected", "last_error": "",
                                       "connected_at": datetime.now(IST).isoformat(timespec="seconds")})

    def _subscribe(self, symbols: list[str]) -> None:
        for i in range(0, len(symbols), SUBSCRIBE_BATCH):
            self.socket.subscribe(symbols=symbols[i:i + SUBSCRIBE_BATCH], data_type="SymbolUpdate")

    def _unsubscribe(self, symbols: list[str]) -> None:
        for i in range(0, len(symbols), SUBSCRIBE_BATCH):
            self.socket.unsubscribe(symbols=symbols[i:i + SUBSCRIBE_BATCH], data_type="SymbolUpdate")

    def _publish_symbols(self, symbols: list[str]) -> None:
        pipe = self.r.pipeline()
        pipe.delete(K.SYMBOLS)
        if symbols:
            pipe.sadd(K.SYMBOLS, *symbols)
        pipe.execute()

    def _on_message(self, msg) -> None:
        if isinstance(msg, dict) and "symbol" in msg and msg.get("ltp") is not None:
            if self.writer:
                self.writer.put(msg)
        else:
            log.info("Websocket: %s", msg)

    def _on_error(self, msg) -> None:
        log.error("Websocket error: %s", msg)
        try:
            self.r.hset(K.STATUS, mapping={"last_error": str(msg)[:500]})
        except redis.RedisError:
            pass

    def _on_close(self, msg) -> None:
        log.warning("Websocket closed: %s", msg)
        try:
            self.r.hset(K.STATUS, "state", "disconnected")
        except redis.RedisError:
            pass

    def start(self, symbols: list[str]) -> None:
        if self.running:
            raise RuntimeError("stream already running")
        if not symbols:
            raise ValueError("No symbols to stream")
        creds = fyers_credentials()
        token = get_access_token(creds=creds)
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with self._lock:
            self.symbols = sorted(set(symbols))
        self.writer = RedisWriter(self.r, self.tick_maxlen, self.candle_maxlen)
        self.writer.start()
        self.socket = data_ws.FyersDataSocket(
            access_token=f"{creds.client_id}:{token}",
            log_path=str(LOG_DIR),
            litemode=False,
            write_to_file=False,
            reconnect=True,
            reconnect_retry=50,
            on_connect=self._on_connect,
            on_close=self._on_close,
            on_error=self._on_error,
            on_message=self._on_message,
        )
        self.started_at = time.time()
        self.socket.connect()
        log.info("Stream started for %d symbols", len(self.symbols))

    def update_symbols(self, symbols: list[str]) -> tuple[list[str], list[str]]:
        """Subscribe/unsubscribe the difference. Returns (added, removed)."""
        new = set(symbols)
        with self._lock:
            old = set(self.symbols)
            self.symbols = sorted(new)
        added, removed = sorted(new - old), sorted(old - new)
        if self.connected():
            if removed:
                self._unsubscribe(removed)
            if added:
                self._subscribe(added)
            self._publish_symbols(self.symbols)
        if added or removed:
            log.info("Stream symbols updated: +%d -%d (now %d)", len(added), len(removed), len(self.symbols))
        return added, removed

    def stop(self) -> None:
        if not self.running:
            return
        try:
            self.socket.close_connection()
        except Exception as exc:
            log.debug("close_connection: %s", exc)
        self.socket = None
        if self.writer:
            self.writer.stop()
            self.writer.join(timeout=15)
            log.info("Stream stopped. ticks=%d candles=%d dropped=%d",
                     self.writer.ticks, self.writer.candles, self.writer.dropped)

    def _stop_requested(self) -> bool:
        try:
            if self.r.get(K.CONTROL) == "stop":
                self.r.delete(K.CONTROL)
                return True
        except redis.RedisError:
            pass
        return False

    def run(self, symbols: list[str], stop_at: dtime | None = dtime(15, 35)) -> None:
        """Blocking CLI mode: stream until stop_at, Ctrl+C, or a stop request via Redis."""
        if stop_at and datetime.now(IST).time() >= stop_at:
            log.info("Already past %s IST; running until Ctrl+C", stop_at.strftime("%H:%M"))
            stop_at = None
        self.r.delete(K.CONTROL)
        self.start(symbols)
        log.info("Streaming %d symbols to Redis%s. Ctrl+C to stop.", len(self.symbols),
                 f" until {stop_at.strftime('%H:%M')} IST" if stop_at else "")
        last_report = time.time()
        try:
            while True:
                time.sleep(1)
                if stop_at and datetime.now(IST).time() >= stop_at:
                    log.info("Reached stop time %s IST", stop_at.strftime("%H:%M"))
                    break
                if self._stop_requested():
                    log.info("Stop requested via %s", K.CONTROL)
                    break
                if time.time() - last_report >= 60:
                    last_report = time.time()
                    log.info("ticks=%d candles=%d queue=%d dropped=%d",
                             self.writer.ticks, self.writer.candles, self.writer.q.qsize(), self.writer.dropped)
        except KeyboardInterrupt:
            log.info("Stopping (Ctrl+C)")
        finally:
            self.stop()
