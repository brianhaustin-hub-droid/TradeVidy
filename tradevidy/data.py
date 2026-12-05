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
from dataclasses import replace
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence

import requests

from .markets import Market
from .models import Candle

logger = logging.getLogger(__name__)

COINBASE_URL = "https://api.exchange.coinbase.com"
COINBASE_GRANULARITIES = {60, 300, 900, 3600, 21600, 86400}
OKX_URL = "https://www.okx.com"

# OKX uses a different bar token format (uppercase H/D/W).
OKX_BARS: Dict[str, str] = {
    "1m": "1m",
    "3m": "3m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1H",
    "2h": "2H",
    "4h": "4H",
    "6h": "6H",
    "8h": "8H",
    "12h": "12H",
    "1d": "1D",
    "3d": "3D",
    "1w": "1W",
}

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
    api_symbol: Optional[str] = None,
    exchange: str = "binance",
    market_type: str = "spot",
    instrument_id: str = "",
) -> List[Candle]:
    url = f"{base_url.rstrip('/')}/api/v3/klines"
    params = {
        "symbol": api_symbol or binance_symbol(symbol),
        "interval": timeframe,
        "limit": min(max(limit, 1), 1000),
    }
    response = requests.get(url, params=params, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list):
        raise DataError(f"Unexpected Binance response for {symbol}: {type(payload).__name__}")
    candles = _parse_klines(payload, symbol=symbol, timeframe=timeframe, source=source)
    if exchange != "binance" or instrument_id:
        candles = [
            replace(
                candle,
                exchange=exchange,
                market_type=market_type,
                instrument_id=instrument_id or symbol.replace("/", ""),
            )
            for candle in candles
        ]
    return candles


def _fetch_coinbase(
    symbol: str,
    timeframe: str,
    limit: int,
    timeout: int,
    product: Optional[str] = None,
    exchange: str = "coinbase",
    market_type: str = "spot",
    instrument_id: str = "",
) -> List[Candle]:
    """Fetch candles from Coinbase Exchange (independent of Binance)."""
    granularity = timeframe_ms(timeframe) // 1000
    if granularity not in COINBASE_GRANULARITIES:
        raise DataError(f"Coinbase does not support {timeframe} granularity")

    product_id = product or symbol.replace("/", "-").upper()
    response = requests.get(
        f"{COINBASE_URL}/products/{product_id}/candles",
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
            exchange=exchange,
            market_type=market_type,
            instrument_id=instrument_id or product_id,
            source="coinbase",
            fetched_at=_iso_from_ms(now_ms),
        )
        if _validate_candle(candle):
            by_timestamp[open_time] = candle

    candles = [by_timestamp[key] for key in sorted(by_timestamp)]
    return candles[-limit:] if limit else candles


def _fetch_okx(
    market: Market,
    timeframe: str,
    limit: int,
    timeout: int,
) -> List[Candle]:
    """Fetch closed OKX Spot candles, paginating when more than 300 are needed."""
    bar = OKX_BARS.get(timeframe.lower())
    if bar is None:
        raise DataError(f"OKX does not support {timeframe} bars")

    interval = timeframe_ms(timeframe)
    now_ms = int(time.time() * 1000)
    by_timestamp: Dict[int, Candle] = {}
    cursor: Optional[str] = None
    remaining = max(limit, 1)

    while remaining > 0:
        params = {
            "instId": market.instrument_id,
            "bar": bar,
            "limit": min(remaining, 300),
        }
        if cursor:
            params["after"] = cursor
        response = requests.get(
            f"{OKX_URL}/api/v5/market/candles",
            params=params,
            timeout=timeout,
        )
        response.raise_for_status()
        payload = response.json()
        if str(payload.get("code")) != "0":
            raise DataError(f"OKX error for {market.instrument_id}: {payload.get('msg')}")
        data = payload.get("data") or []
        if not data:
            break

        for row in data:
            if len(row) < 9:
                continue
            # OKX row: [ts_ms, o, h, l, c, vol, volCcy, volCcyQuote, confirm]
            if str(row[8]) != "1":
                continue
            open_time = int(row[0])
            if now_ms < open_time + interval:
                continue
            candle = Candle(
                symbol=market.symbol,
                timeframe=timeframe,
                timestamp=open_time,
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=float(row[5]),
                quote_volume=float(row[7]) if row[7] not in (None, "") else None,
                exchange="okx",
                market_type=market.market_type,
                instrument_id=market.instrument_id,
                source="okx",
                fetched_at=_iso_from_ms(now_ms),
            )
            if _validate_candle(candle):
                by_timestamp[open_time] = candle

        cursor = str(data[-1][0])
        remaining -= len(data)
        if len(data) < 300:
            break
        time.sleep(0.15)

    candles = [by_timestamp[key] for key in sorted(by_timestamp)]
    return candles[-limit:] if limit else candles


def _equivalent(left: Market, right: Market) -> bool:
    """Two markets are interchangeable only if base and quote both match."""
    return (
        left.base.upper() == right.base.upper()
        and left.quote.upper() == right.quote.upper()
        and left.market_type == right.market_type
    )


def fetch_market_ohlcv(
    market: Market,
    timeframe: str,
    limit: int = 500,
    timeout: int = 20,
    fallbacks: Sequence[Market] = (),
    base_url: str = "https://api.binance.com",
    fallback_url: str = "https://data-api.binance.vision",
) -> List[Candle]:
    """Fetch candles for one exchange-specific market.

    The native exchange is tried first. Fallbacks are accepted only when they
    list the same base and quote: ``BTC/USDT`` may fall back to OKX
    ``BTC/USDT`` but never to Coinbase ``BTC/USD``.
    """
    attempts: List[Market] = [market]
    attempts.extend(f for f in fallbacks if _equivalent(market, f))
    errors: List[str] = []

    for candidate in attempts:
        try:
            if candidate.exchange == "binance":
                last_error: Optional[Exception] = None
                for host in (base_url, fallback_url):
                    try:
                        candles = _fetch_once(
                            symbol=candidate.symbol,
                            timeframe=timeframe,
                            limit=limit,
                            base_url=host,
                            timeout=timeout,
                            source="binance.vision" if "vision" in host else "binance",
                            api_symbol=candidate.instrument_id,
                            exchange="binance",
                            market_type=candidate.market_type,
                            instrument_id=candidate.instrument_id,
                        )
                        if candles:
                            break
                    except Exception as exc:  # noqa: BLE001 - try the mirror
                        last_error = exc
                        candles = []
                if last_error and not candles:
                    raise last_error
            elif candidate.exchange == "okx":
                candles = _fetch_okx(candidate, timeframe, limit, timeout)
            elif candidate.exchange == "coinbase":
                candles = _fetch_coinbase(
                    symbol=candidate.symbol,
                    timeframe=timeframe,
                    limit=limit,
                    timeout=timeout,
                    product=candidate.instrument_id,
                    exchange="coinbase",
                    market_type=candidate.market_type,
                    instrument_id=candidate.instrument_id,
                )
            else:
                raise DataError(f"Unsupported exchange {candidate.exchange}")

            if candles:
                if candidate.id == market.id:
                    return candles
                # A fallback supplied the bars, but the signal still belongs to
                # the market being evaluated. Keep the original identity so
                # checkpoints, signals and performance stay consistent, and
                # record the actual venue in ``source``.
                return [
                    replace(
                        candle,
                        exchange=market.exchange,
                        market_type=market.market_type,
                        instrument_id=market.instrument_id,
                    )
                    for candle in candles
                ]
            raise DataError("source returned no closed candles")
        except Exception as exc:  # noqa: BLE001 - deliberately fall through
            errors.append(f"{candidate.exchange}:{candidate.instrument_id}: {exc}")
            logger.warning(
                "Market source failed for %s %s: %s",
                candidate.exchange,
                candidate.instrument_id,
                exc,
            )

    raise DataError(
        f"Could not fetch {market.exchange}:{market.instrument_id} {timeframe}: "
        f"{'; '.join(errors)}"
    )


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
