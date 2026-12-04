"""Public market-data ingestion for TradeVidy.

Primary source: Binance public Spot REST API (no API key required for klines).
Fallback 1: Binance public data mirror (data-api.binance.vision).
Fallback 2: Coinbase Exchange public candles (independent infrastructure).

Binance blocks some cloud regions with HTTP 451, so the order is adaptive:
whichever source last succeeded is tried first on the next symbol.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence

import requests

from .models import Candle

logger = logging.getLogger(__name__)

COINBASE_URL = "https://api.exchange.coinbase.com"
COINBASE_GRANULARITIES = {60, 300, 900, 3600, 21600, 86400}

# Remember the last source that worked so a geo-blocked endpoint is not
# retried for every symbol in the same process.
_PREFERRED_SOURCE: Optional[str] = None


def _preferred_source() -> Optional[str]:
    return _PREFERRED_SOURCE


def _set_preferred_source(source: str) -> None:
    global _PREFERRED_SOURCE
    _PREFERRED_SOURCE = source

# Binance kline interval -> duration in milliseconds.
TIMEFRAME_MS: Dict[str, int] = {
    "1m": 60_000,
    "3m": 3 * 60_000,
    "5m": 5 * 60_000,
    "15m": 15 * 60_000,
    "30m": 30 * 60_000,
    "1h": 60 * 60_000,
    "2h": 2 * 60 * 60_000,
    "4h": 4 * 60 * 60_000,
    "6h": 6 * 60 * 60_000,
    "8h": 8 * 60 * 60_000,
    "12h": 12 * 60 * 60_000,
    "1d": 24 * 60 * 60_000,
    "3d": 3 * 24 * 60 * 60_000,
    "1w": 7 * 24 * 60 * 60_000,
}


class DataError(RuntimeError):
    """Raised when market data cannot be fetched or validated."""


def timeframe_ms(timeframe: str) -> int:
    try:
        return TIMEFRAME_MS[timeframe.lower()]
    except KeyError as exc:
        supported = ", ".join(sorted(TIMEFRAME_MS))
        raise DataError(f"Unsupported timeframe {timeframe!r}. Supported: {supported}") from exc


def binance_symbol(symbol: str) -> str:
    """Convert BTC/USDT to BTCUSDT for the Binance REST API."""
    return symbol.replace("/", "").replace("-", "").replace("_", "").upper()


def _iso_from_ms(timestamp_ms: int) -> str:
    return datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc).isoformat()


def _validate_candle(candle: Candle) -> bool:
    prices = (candle.open, candle.high, candle.low, candle.close)
    if any(value <= 0 for value in prices):
        return False
    if candle.volume < 0:
        return False
    if candle.high < max(candle.open, candle.low, candle.close):
        return False
    if candle.low > min(candle.open, candle.high, candle.close):
        return False
    return True


def _parse_klines(
    rows: Sequence[Sequence[object]],
    symbol: str,
    timeframe: str,
    source: str,
) -> List[Candle]:
    interval = timeframe_ms(timeframe)
    now_ms = int(time.time() * 1000)
    by_timestamp: Dict[int, Candle] = {}

    for row in rows:
        if len(row) < 7:
            continue
        open_time = int(row[0])
        # Binance includes the currently forming candle. Only keep completed candles.
        if now_ms < open_time + interval:
            continue

        candle = Candle(
            symbol=symbol,
            timeframe=timeframe,
            timestamp=open_time,
            open=float(row[1]),
            high=float(row[2]),
            low=float(row[3]),
            close=float(row[4]),
            volume=float(row[5]),
            quote_volume=float(row[7]) if len(row) > 7 and row[7] is not None else None,
            source=source,
            fetched_at=_iso_from_ms(now_ms),
        )
        if _validate_candle(candle):
            by_timestamp[open_time] = candle

    return [by_timestamp[key] for key in sorted(by_timestamp)]


def _fetch_once(
    symbol: str,
    timeframe: str,
    limit: int,
    base_url: str,
    timeout: int,
    source: str,
) -> List[Candle]:
    url = f"{base_url.rstrip('/')}/api/v3/klines"
    params = {
        "symbol": binance_symbol(symbol),
        "interval": timeframe,
        "limit": min(max(limit, 1), 1000),
    }
    response = requests.get(url, params=params, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list):
        raise DataError(f"Unexpected Binance response for {symbol}: {type(payload).__name__}")
    return _parse_klines(payload, symbol=symbol, timeframe=timeframe, source=source)


def _fetch_coinbase(
    symbol: str,
    timeframe: str,
    limit: int,
    timeout: int,
) -> List[Candle]:
    """Fetch candles from Coinbase Exchange (independent of Binance)."""
    granularity = timeframe_ms(timeframe) // 1000
    if granularity not in COINBASE_GRANULARITIES:
        raise DataError(f"Coinbase does not support {timeframe} granularity")

    product = symbol.replace("/", "-").upper()
    response = requests.get(
        f"{COINBASE_URL}/products/{product}/candles",
        params={"granularity": granularity},
        headers={"User-Agent": "tradevidy/1.0"},
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list):
        raise DataError(f"Unexpected Coinbase response for {symbol}")

    interval = timeframe_ms(timeframe)
    now_ms = int(time.time() * 1000)
    by_timestamp: Dict[int, Candle] = {}
    # Coinbase rows are [time_s, low, high, open, close, volume], newest first.
    for row in payload:
        if len(row) < 6:
            continue
        open_time = int(row[0]) * 1000
        if now_ms < open_time + interval:
            continue
        candle = Candle(
            symbol=symbol,
            timeframe=timeframe,
            timestamp=open_time,
            open=float(row[3]),
            high=float(row[2]),
            low=float(row[1]),
            close=float(row[4]),
            volume=float(row[5]),
            quote_volume=None,
            source="coinbase",
            fetched_at=_iso_from_ms(now_ms),
        )
        if _validate_candle(candle):
            by_timestamp[open_time] = candle

    candles = [by_timestamp[key] for key in sorted(by_timestamp)]
    return candles[-limit:] if limit else candles


def fetch_ohlcv(
    symbol: str,
    timeframe: str,
    limit: int = 500,
    base_url: str = "https://api.binance.com",
    fallback_url: str = "https://data-api.binance.vision",
    timeout: int = 20,
) -> List[Candle]:
    """Fetch closed OHLCV candles.

    Tries Binance, then its public data mirror, then Coinbase Exchange.
    The source that worked last is tried first, so a geo-blocked endpoint
    costs at most one failed request per process.
    Raises DataError only when every source fails.
    """
    attempts = [
        (base_url, "binance"),
        (fallback_url, "binance.vision"),
        (COINBASE_URL, "coinbase"),
    ]
    preferred = _preferred_source()
    if preferred:
        attempts.sort(key=lambda item: 0 if item[1] == preferred else 1)
    errors: List[str] = []

    for url, source in attempts:
        try:
            if source == "coinbase":
                candles = _fetch_coinbase(symbol, timeframe, limit, timeout)
            else:
                candles = _fetch_once(
                    symbol=symbol,
                    timeframe=timeframe,
                    limit=limit,
                    base_url=url,
                    timeout=timeout,
                    source=source,
                )
            if not candles:
                raise DataError("source returned no closed candles")
            _set_preferred_source(source)
            logger.debug(
                "Fetched %s %s candles for %s from %s",
                len(candles),
                timeframe,
                symbol,
                source,
            )
            return candles
        except Exception as exc:  # noqa: BLE001 - deliberately fall through
            errors.append(f"{source}: {exc}")
            logger.warning("Market data source failed for %s: %s", source, exc)

    raise DataError(f"Could not fetch {symbol} {timeframe}: {'; '.join(errors)}")


def fetch_many(
    symbols: Sequence[str],
    timeframe: str,
    limit: int = 500,
    base_url: str = "https://api.binance.com",
    fallback_url: str = "https://data-api.binance.vision",
    timeout: int = 20,
    pause_seconds: float = 0.35,
) -> Dict[str, List[Candle]]:
    """Fetch pairs sequentially to keep memory and rate-limit pressure low."""
    result: Dict[str, List[Candle]] = {}
    for symbol in symbols:
        result[symbol] = fetch_ohlcv(
            symbol=symbol,
            timeframe=timeframe,
            limit=limit,
            base_url=base_url,
            fallback_url=fallback_url,
            timeout=timeout,
        )
        time.sleep(pause_seconds)
    return result


def latest_closed_timestamp(timeframe: str, now_ms: Optional[int] = None) -> int:
    """Return the open time of the most recently completed candle."""
    interval = timeframe_ms(timeframe)
    current = int(time.time() * 1000) if now_ms is None else now_ms
    return (current // interval - 1) * interval
