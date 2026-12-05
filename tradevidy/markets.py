"""Dynamic market discovery and trading-pair registry.

A market is identified by ``(exchange, market_type, instrument_id)``. The
display symbol (``BTC/USDT``) is *not* an identity: the same display symbol on
Binance and OKX is two different markets, and ``BTC/USD`` is not an equivalent
fallback for ``BTC/USDT``.

Discovery uses only public endpoints; no API key is required.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import requests

logger = logging.getLogger(__name__)

EXCHANGES: Tuple[str, ...] = (
    "binance",
    "okx",
    "coinbase",
    "bybit",
    "kraken",
    "kucoin",
    "mexc",
    "bitget",
)
MARKET_TYPES: Tuple[str, ...] = ("spot", "margin", "perpetual", "futures")
DEFAULT_QUOTES: Tuple[str, ...] = ("USDT", "USDC", "USD")
DEFAULT_EXCHANGES: Tuple[str, ...] = EXCHANGES

BINANCE_HOSTS: Tuple[str, ...] = (
    "https://api.binance.com",
    "https://data-api.binance.vision",
)
OKX_HOST = "https://www.okx.com"
COINBASE_HOST = "https://api.coinbase.com"

# Leveraged tokens and stablecoin bases are not useful signal candidates.
# The prefix requirement keeps ordinary tickers such as JUP out of the filter.
_LEVERAGED_RE = re.compile(
    r"^[A-Z0-9]{2,}(?:UP|DOWN|BULL|BEAR|\d+[LS])$"
)
_STABLECOIN_BASES = {
    "USDT",
    "USDC",
    "BUSD",
    "DAI",
    "TUSD",
    "FDUSD",
    "USDD",
    "PYUSD",
    "USDE",
    "USD1",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_leveraged(base: str) -> bool:
    return bool(_LEVERAGED_RE.search((base or "").upper()))


def is_stablecoin(base: str) -> bool:
    return (base or "").upper() in _STABLECOIN_BASES


def _spread_bps(bid: Optional[float], ask: Optional[float]) -> Optional[float]:
    if not bid or not ask or bid <= 0 or ask <= 0 or ask < bid:
        return None
    mid = (bid + ask) / 2.0
    if mid <= 0:
        return None
    return (ask - bid) / mid * 10_000.0


def _float(value: object) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class Market:
    """One tradable instrument on one exchange."""

    exchange: str
    market_type: str
    instrument_id: str
    base: str
    quote: str
    status: str = "active"
    price_precision: Optional[int] = None
    quantity_precision: Optional[int] = None
    min_notional: Optional[float] = None
    tick_size: Optional[float] = None
    last_price: Optional[float] = None
    volume_24h: Optional[float] = None
    quote_volume_24h: Optional[float] = None
    spread_bps: Optional[float] = None
    is_eligible: bool = False
    ineligible_reason: Optional[str] = None
    first_seen: str = field(default_factory=_utc_now)
    last_seen: str = field(default_factory=_utc_now)

    @property
    def symbol(self) -> str:
        return f"{self.base}/{self.quote}"

    @property
    def id(self) -> str:
        return f"{self.exchange}:{self.market_type}:{self.instrument_id}"

    def to_row(self) -> Dict[str, object]:
        return {
            "id": self.id,
            "exchange": self.exchange,
            "market_type": self.market_type,
            "instrument_id": self.instrument_id,
            "base": self.base,
            "quote": self.quote,
            "symbol": self.symbol,
            "status": self.status,
            "price_precision": self.price_precision,
            "quantity_precision": self.quantity_precision,
            "min_notional": self.min_notional,
            "tick_size": self.tick_size,
            "last_price": self.last_price,
            "volume_24h": self.volume_24h,
            "quote_volume_24h": self.quote_volume_24h,
            "spread_bps": self.spread_bps,
            "is_eligible": self.is_eligible,
            "ineligible_reason": self.ineligible_reason,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "updated_at": self.last_seen,
        }

    @classmethod
    def from_row(cls, row: Mapping[str, object]) -> "Market":
        """Rebuild a market from a Supabase/PostgREST row."""
        now = _utc_now()

        def text(key: str, default: str = "") -> str:
            value = row.get(key)
            return str(value) if value not in (None, "") else default

        def number(key: str) -> Optional[float]:
            return _float(row.get(key))

        def integer(key: str) -> Optional[int]:
            value = number(key)
            return int(value) if value is not None else None

        return cls(
            exchange=text("exchange"),
            market_type=text("market_type", "spot"),
            instrument_id=text("instrument_id"),
            base=text("base"),
            quote=text("quote"),
            status=text("status", "active"),
            price_precision=integer("price_precision"),
            quantity_precision=integer("quantity_precision"),
            min_notional=number("min_notional"),
            tick_size=number("tick_size"),
            last_price=number("last_price"),
            volume_24h=number("volume_24h"),
            quote_volume_24h=number("quote_volume_24h"),
            spread_bps=number("spread_bps"),
            is_eligible=bool(row.get("is_eligible")),
            ineligible_reason=(
                str(row["ineligible_reason"])
                if row.get("ineligible_reason") not in (None, "")
                else None
            ),
            first_seen=text("first_seen", now),
            last_seen=text("last_seen", text("updated_at", now)),
        )


@dataclass(frozen=True)
class MarketFilters:
    """Configurable eligibility rules applied to discovered markets."""

    exchanges: Tuple[str, ...] = DEFAULT_EXCHANGES
    market_types: Tuple[str, ...] = ("spot",)
    quotes: Tuple[str, ...] = DEFAULT_QUOTES
    min_quote_volume_24h: float = 1_000_000.0
    max_spread_bps: float = 100.0
    max_markets: int = 60
    exclude_leveraged: bool = True
    exclude_stablecoin_bases: bool = True

    def reason(self, market: Market) -> Optional[str]:
        """Return ``None`` when eligible, otherwise a short reason code."""
        if market.status != "active":
            return f"status:{market.status}"
        if market.exchange not in self.exchanges:
            return "exchange"
        if market.market_type not in self.market_types:
            return "market_type"
        if market.quote.upper() not in {q.upper() for q in self.quotes}:
            return "quote"
        if self.exclude_leveraged and is_leveraged(market.base):
            return "leveraged"
        if self.exclude_stablecoin_bases and is_stablecoin(market.base):
            return "stablecoin-base"
        if market.last_price is None or market.last_price <= 0:
            return "no_price"
        if (
            market.quote_volume_24h is None
            or market.quote_volume_24h < self.min_quote_volume_24h
        ):
            return "low_volume"
        if market.spread_bps is not None and market.spread_bps > self.max_spread_bps:
            return "wide_spread"
        return None

    def annotate(self, market: Market) -> Market:
        reason = self.reason(market)
        return replace(
            market,
            is_eligible=reason is None,
            ineligible_reason=reason,
        )


def select_eligible(
    markets: Sequence[Market],
    filters: MarketFilters,
) -> List[Market]:
    """Annotate, filter and rank markets by liquidity."""
    annotated = [filters.annotate(m) for m in markets]
    eligible = [m for m in annotated if m.is_eligible]
    eligible.sort(
        key=lambda m: (
            -(m.quote_volume_24h or 0.0),
            m.spread_bps if m.spread_bps is not None else 10_000.0,
        )
    )
    return eligible[: max(filters.max_markets, 0)]


# ---------------------------------------------------------------------------
# Discovery adapters
# ---------------------------------------------------------------------------


def _binance_status(raw: str) -> str:
    value = (raw or "").upper()
    if value == "TRADING":
        return "active"
    if value in {"BREAK", "HALT"}:
        return "suspended"
    return "delisted"


def _binance_precision(step: Optional[float]) -> Optional[int]:
    if not step or step <= 0:
        return None
    text = f"{step:.16f}".rstrip("0")
    return len(text.split(".")[1]) if "." in text else 0


def discover_binance_spot(timeout: int = 20) -> List[Market]:
    """Discover active Binance Spot markets (mirror fallback)."""
    last_error: Optional[Exception] = None
    for host in BINANCE_HOSTS:
        try:
            info_response = requests.get(
                f"{host}/api/v3/exchangeInfo", timeout=timeout
            )
            info_response.raise_for_status()
            info = info_response.json()
            tickers_response = requests.get(
                f"{host}/api/v3/ticker/24hr", timeout=timeout
            )
            tickers_response.raise_for_status()
            tickers = tickers_response.json()
            if not isinstance(info, dict) or not isinstance(tickers, list):
                raise ValueError("unexpected Binance payload")
            stats = {
                str(t.get("symbol")): t
                for t in tickers
                if isinstance(t, dict) and t.get("symbol")
            }
            out: List[Market] = []
            for item in info.get("symbols") or []:
                if not isinstance(item, dict):
                    continue
                if not item.get("isSpotTradingAllowed", True):
                    continue
                symbol = str(item.get("symbol") or "")
                base = str(item.get("baseAsset") or "").upper()
                quote = str(item.get("quoteAsset") or "").upper()
                if not symbol or not base or not quote:
                    continue
                tick = stats.get(symbol, {})
                last = _float(tick.get("lastPrice"))
                bid = _float(tick.get("bidPrice"))
                ask = _float(tick.get("askPrice"))
                quote_volume = _float(tick.get("quoteVolume"))
                filters = {
                    str(f.get("filterType")): f
                    for f in item.get("filters") or []
                    if isinstance(f, dict)
                }
                tick_size = _float(
                    (filters.get("PRICE_FILTER") or {}).get("tickSize")
                )
                step_size = _float(
                    (filters.get("LOT_SIZE") or {}).get("stepSize")
                )
                min_notional = _float(
                    (filters.get("NOTIONAL") or {}).get("minNotional")
                    or (filters.get("MIN_NOTIONAL") or {}).get("minNotional")
                )
                out.append(
                    Market(
                        exchange="binance",
                        market_type="spot",
                        instrument_id=symbol,
                        base=base,
                        quote=quote,
                        status=_binance_status(str(item.get("status") or "")),
                        tick_size=tick_size,
                        quantity_precision=_binance_precision(step_size),
                        min_notional=min_notional,
                        last_price=last,
                        volume_24h=_float(tick.get("volume")),
                        quote_volume_24h=quote_volume,
                        spread_bps=_spread_bps(bid, ask),
                    )
                )
            if out:
                return out
        except Exception as exc:  # noqa: BLE001 - try the mirror next
            last_error = exc
            logger.warning("Binance discovery failed on %s: %s", host, exc)
    if last_error:
        raise last_error
    return []


def _okx_status(raw: str) -> str:
    value = (raw or "").lower()
    if value == "live":
        return "active"
    if value in {"suspend", "preopen"}:
        return "suspended"
    return "delisted"


def discover_okx_spot(timeout: int = 20) -> List[Market]:
    """Discover active OKX Spot markets."""
    instruments_response = requests.get(
        f"{OKX_HOST}/api/v5/public/instruments",
        params={"instType": "SPOT"},
        timeout=timeout,
    )
    instruments_response.raise_for_status()
    instruments = instruments_response.json()
    tickers_response = requests.get(
        f"{OKX_HOST}/api/v5/market/tickers",
        params={"instType": "SPOT"},
        timeout=timeout,
    )
    tickers_response.raise_for_status()
    tickers = tickers_response.json()
    if str(instruments.get("code")) != "0":
        raise ValueError(f"OKX instruments error: {instruments.get('msg')}")
    if str(tickers.get("code")) != "0":
        raise ValueError(f"OKX tickers error: {tickers.get('msg')}")
    stats = {
        str(t.get("instId")): t
        for t in tickers.get("data") or []
        if isinstance(t, dict) and t.get("instId")
    }
    out: List[Market] = []
    for item in instruments.get("data") or []:
        if not isinstance(item, dict):
            continue
        inst_id = str(item.get("instId") or "")
        base = str(item.get("baseCcy") or "").upper()
        quote = str(item.get("quoteCcy") or "").upper()
        if not inst_id or not base or not quote:
            continue
        tick = stats.get(inst_id, {})
        last = _float(tick.get("last"))
        bid = _float(tick.get("bidPx"))
        ask = _float(tick.get("askPx"))
        quote_volume = _float(tick.get("volCcy24h"))
        min_size = _float(item.get("minSz"))
        out.append(
            Market(
                exchange="okx",
                market_type="spot",
                instrument_id=inst_id,
                base=base,
                quote=quote,
                status=_okx_status(str(item.get("state") or "")),
                tick_size=_float(item.get("tickSz")),
                min_notional=(min_size * last) if min_size and last else min_size,
                last_price=last,
                volume_24h=_float(tick.get("vol24h")),
                quote_volume_24h=quote_volume,
                spread_bps=_spread_bps(bid, ask),
            )
        )
    return out


def _coinbase_status(raw: str) -> str:
    value = (raw or "").lower()
    if value in {"online", "post_only", "limit_only"}:
        return "active"
    if value == "offline":
        return "suspended"
    return "delisted"


def discover_coinbase_spot(timeout: int = 20) -> List[Market]:
    """Discover Coinbase Advanced Trade Spot markets (public endpoint)."""
    out: List[Market] = []
    offset = 0
    limit = 250
    while offset < 1000:
        response = requests.get(
            f"{COINBASE_HOST}/api/v3/brokerage/market/products",
            params={"limit": limit, "offset": offset},
            timeout=timeout,
        )
        response.raise_for_status()
        payload = response.json()
        products = payload.get("products") or []
        if not isinstance(products, list):
            raise ValueError("unexpected Coinbase payload")
        for item in products:
            if not isinstance(item, dict):
                continue
            product_type = str(item.get("product_type") or "SPOT").upper()
            if product_type not in {"SPOT", ""}:
                continue
            product_id = str(item.get("product_id") or "")
            base = str(item.get("base_currency_id") or "").upper()
            quote = str(item.get("quote_currency_id") or "").upper()
            if not product_id or not base or not quote:
                continue
            last = _float(item.get("price"))
            volume_base = _float(item.get("volume_24h"))
            quote_volume = _float(item.get("quote_volume_24h"))
            if quote_volume is None and volume_base is not None and last:
                quote_volume = volume_base * last
            min_funds = _float(item.get("quote_min_size"))
            out.append(
                Market(
                    exchange="coinbase",
                    market_type="spot",
                    instrument_id=product_id,
                    base=base,
                    quote=quote,
                    status=_coinbase_status(str(item.get("status") or "")),
                    tick_size=_float(item.get("quote_increment")),
                    min_notional=min_funds,
                    last_price=last,
                    volume_24h=volume_base,
                    quote_volume_24h=quote_volume,
                    spread_bps=None,
                )
            )
        if len(products) < limit:
            break
        offset += limit
    return out


# ---------------------------------------------------------------------------
# Additional public spot exchanges: Bybit, Kraken, KuCoin, MEXC
# ---------------------------------------------------------------------------

BYBIT_HOST = "https://api.bybit.com"
KRAKEN_HOST = "https://api.kraken.com"
KUCOIN_HOST = "https://api.kucoin.com"
MEXC_HOST = "https://api.mexc.com"


def _bybit_base_quote(symbol: str) -> Tuple[str, str]:
    clean = (symbol or "").upper().strip()
    for quote in ("USDT", "USDC", "USD", "FDUSD", "TUSD", "BTC"):
        if clean.endswith(quote) and len(clean) > len(quote):
            return clean[: -len(quote)], quote
    if len(clean) > 4:
        return clean[:-4], clean[-4:]
    return clean, "USDT"


def discover_bybit_spot(timeout: int = 20) -> List[Market]:
    """Discover Bybit Spot markets through the public v5 ticker endpoint."""
    response = requests.get(
        f"{BYBIT_HOST}/v5/market/tickers",
        params={"category": "spot"},
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    if int(payload.get("retCode") or 0) != 0:
        raise ValueError(f"Bybit tickers error: {payload.get('retMsg')}")
    result = payload.get("result") or []
    if isinstance(result, dict):
        result = result.get("list") or []
    out: List[Market] = []
    for item in result:
        symbol = str(item.get("symbol") or "")
        base, quote = _bybit_base_quote(symbol)
        if not symbol or not base or not quote:
            continue
        out.append(
            Market(
                exchange="bybit",
                market_type="spot",
                instrument_id=symbol,
                base=base,
                quote=quote,
                status="active",
                last_price=_float(item.get("lastPrice")),
                quote_volume_24h=_float(item.get("turnover24h") or item.get("turnover")),
                spread_bps=_spread_bps(
                    _float(item.get("bid1Price") or item.get("bidPrice")),
                    _float(item.get("ask1Price") or item.get("askPrice")),
                ),
            )
        )
    return out


_KRAKEN_BASE_MAP = {
    "XBT": "BTC",
    "XXBT": "BTC",
    "XETH": "ETH",
    "XXRP": "XRP",
    "XXMR": "XMR",
    "XXLM": "XLM",
    "XXDG": "DOGE",
    "XDG": "DOGE",
    "XZEC": "ZEC",
    "XLTC": "LTC",
    "XBCH": "BCH",
    "XADA": "ADA",
    "XREP": "REP",
}


def _kraken_pair(pair: str) -> Optional[Tuple[str, str]]:
    """Normalize a Kraken pair key to (base, quote); None when not USD-ish."""
    clean = (pair or "").upper().split(":", 1)[0]
    base: Optional[str] = None
    quote: Optional[str] = None
    for token, normalized in (
        ("USDT", "USDT"),
        ("USDC", "USDC"),
        ("ZUSD", "USD"),
        ("USD", "USD"),
    ):
        if clean.endswith(token) and len(clean) > len(token):
            base = clean[: -len(token)]
            quote = normalized
            break
    if base is None or quote is None or not base:
        return None
    base = _KRAKEN_BASE_MAP.get(base, base)
    return base, quote


def discover_kraken_spot(timeout: int = 20) -> List[Market]:
    """Discover Kraken Spot markets through the public Ticker endpoint."""
    response = requests.get(
        f"{KRAKEN_HOST}/0/public/Ticker",
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("error"):
        raise ValueError(f"Kraken tickers error: {payload.get('error')}")
    result = payload.get("result") or {}
    if not isinstance(result, dict):
        return []
    out: List[Market] = []
    for pair, ticker in result.items():
        if not isinstance(pair, str) or not isinstance(ticker, dict):
            continue
        if ":" in pair:
            continue  # skip :BTNL-style extra books
        parsed = _kraken_pair(pair)
        if parsed is None:
            continue
        base, quote = parsed
        instrument_id = pair.upper().split(":", 1)[0]
        c = ticker.get("c") or []
        a = ticker.get("a") or []
        b = ticker.get("b") or []
        v = ticker.get("v") or []
        p = ticker.get("p") or []
        last = _float(c[0] if isinstance(c, list) and len(c) > 0 else c)
        ask = _float(a[0] if isinstance(a, list) and len(a) > 0 else None)
        bid = _float(b[0] if isinstance(b, list) and len(b) > 0 else None)
        base_volume_24h = _float(v[1] if isinstance(v, list) and len(v) > 1 else v)
        vwap_24h = _float(p[1] if isinstance(p, list) and len(p) > 1 else None)
        quote_volume_24h = (
            base_volume_24h * vwap_24h
            if base_volume_24h is not None and vwap_24h
            else base_volume_24h
        )
        out.append(
            Market(
                exchange="kraken",
                market_type="spot",
                instrument_id=instrument_id,
                base=base,
                quote=quote,
                status="active",
                last_price=last,
                quote_volume_24h=quote_volume_24h,
                spread_bps=_spread_bps(bid, ask),
            )
        )
    return out


def discover_kucoin_spot(timeout: int = 20) -> List[Market]:
    """Discover KuCoin Spot markets: symbols + allTickers stats."""
    response = requests.get(f"{KUCOIN_HOST}/api/v1/symbols", timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    if str(payload.get("code") or "0") not in ("0", "200000"):
        raise ValueError(f"KuCoin symbols error: {payload.get('msg')}")
    symbols_data = payload.get("data") or []

    ticker_map: Dict[str, dict] = {}
    try:
        ticker_response = requests.get(
            f"{KUCOIN_HOST}/api/v1/market/allTickers",
            timeout=timeout,
        )
        ticker_response.raise_for_status()
        ticker_payload = ticker_response.json()
        if str(ticker_payload.get("code") or "0") in ("0", "200000"):
            data = ticker_payload.get("data") or {}
            tickers = data.get("ticker") if isinstance(data, dict) else data
            for t in tickers or []:
                if isinstance(t, dict) and t.get("symbol"):
                    ticker_map[str(t.get("symbol"))] = t
    except Exception as exc:  # noqa: BLE001 - symbols alone are still useful
        logger.warning("KuCoin allTickers unavailable: %s", exc)

    out: List[Market] = []
    for item in symbols_data:
        if not isinstance(item, dict):
            continue
        symbol = str(item.get("symbol") or "")
        if "-" not in symbol:
            continue
        base, quote = symbol.split("-", 1)
        if not base or not quote:
            continue
        t = ticker_map.get(symbol, {})
        out.append(
            Market(
                exchange="kucoin",
                market_type="spot",
                instrument_id=symbol,
                base=base.upper(),
                quote=quote.upper(),
                status="active" if item.get("enableTrading", True) else "suspended",
                last_price=_float(t.get("last")) or _float(item.get("last")),
                quote_volume_24h=_float(t.get("volValue")) or _float(item.get("turnover")),
                spread_bps=_spread_bps(_float(t.get("buy")), _float(t.get("sell"))),
            )
        )
    return out


def discover_mexc_spot(timeout: int = 20) -> List[Market]:
    """Discover MEXC Spot markets through the public ticker/24hr endpoint."""
    response = requests.get(
        f"{MEXC_HOST}/api/v3/ticker/24hr",
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    result = payload if isinstance(payload, list) else payload.get("data") or []
    out: List[Market] = []
    for item in result:
        if not isinstance(item, dict):
            continue
        symbol = str(item.get("symbol") or "")
        base, quote = _mexc_base_quote(symbol)
        if not symbol or not base or not quote:
            continue
        out.append(
            Market(
                exchange="mexc",
                market_type="spot",
                instrument_id=symbol,
                base=base.upper(),
                quote=quote.upper(),
                status="active",
                last_price=_float(item.get("lastPrice")),
                quote_volume_24h=_float(item.get("quoteVolume")),
                spread_bps=_spread_bps(
                    _float(item.get("bidPrice")),
                    _float(item.get("askPrice")),
                ),
            )
        )
    return out


BITGET_HOST = "https://api.bitget.com"


def _mexc_base_quote(symbol: str) -> Tuple[str, str]:
    clean = (symbol or "").upper().strip()
    if "_" in clean:
        base, quote = clean.split("_", 1)
        if base and quote:
            return base, quote
    for quote in ("USDT", "USDC", "USD", "FDUSD", "TUSD", "BTC"):
        if clean.endswith(quote) and len(clean) > len(quote):
            return clean[: -len(quote)], quote
    if len(clean) > 4:
        return clean[:-4], clean[-4:]
    return clean, "USDT"


def _bitget_base_quote(symbol: str) -> Tuple[str, str]:
    clean = (symbol or "").upper().strip()
    for quote in ("USDT", "USDC", "USD", "FDUSD", "TUSD", "BTC"):
        if clean.endswith(quote) and len(clean) > len(quote):
            return clean[: -len(quote)], quote
    if len(clean) > 4:
        return clean[:-4], clean[-4:]
    return clean, "USDT"


def discover_bitget_spot(timeout: int = 20) -> List[Market]:
    """Discover Bitget Spot markets via the public spot tickers endpoint."""
    response = requests.get(f"{BITGET_HOST}/api/v2/spot/market/tickers", timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) else payload
    if isinstance(data, dict):
        data = data.get("data") or []
    out: List[Market] = []
    for item in data or []:
        if not isinstance(item, dict):
            continue
        symbol = str(item.get("symbol") or "")
        base, quote = _bitget_base_quote(symbol)
        if not symbol or not base or not quote:
            continue
        out.append(
            Market(
                exchange="bitget",
                market_type="spot",
                instrument_id=symbol,
                base=base,
                quote=quote,
                status="active",
                last_price=_float(item.get("lastPr")),
                quote_volume_24h=_float(item.get("quoteVolume")),
                spread_bps=_spread_bps(_float(item.get("bidPr")), _float(item.get("askPr"))),
            )
        )
    return out


DISCOVERERS = {
    "binance": discover_binance_spot,
    "okx": discover_okx_spot,
    "coinbase": discover_coinbase_spot,
    "bybit": discover_bybit_spot,
    "kraken": discover_kraken_spot,
    "kucoin": discover_kucoin_spot,
    "mexc": discover_mexc_spot,
    "bitget": discover_bitget_spot,
}


def discover_all(
    exchanges: Sequence[str] = DEFAULT_EXCHANGES,
    timeout: int = 20,
) -> Tuple[List[Market], List[str]]:
    """Run each discovery adapter. Returns markets and the exchanges that worked."""
    markets: List[Market] = []
    queried: List[str] = []
    for exchange in exchanges:
        discover = DISCOVERERS.get(exchange)
        if discover is None:
            logger.warning("Unknown exchange %s; skipped", exchange)
            continue
        try:
            found = discover(timeout=timeout)
            if found:
                markets.extend(found)
                queried.append(exchange)
                logger.info("Discovered %d %s markets", len(found), exchange)
        except Exception as exc:  # noqa: BLE001 - one exchange must not stop the rest
            logger.warning("Discovery failed for %s: %s", exchange, exc)
        time.sleep(0.2)
    return markets, queried


class MarketRegistry:
    """Cache-first registry backed by SQLite and (optionally) Supabase."""

    def __init__(
        self,
        storage: object,
        sync: object = None,
        timeout: int = 20,
        ttl_hours: int = 6,
        exchanges: Sequence[str] = DEFAULT_EXCHANGES,
    ) -> None:
        self.storage = storage
        self.sync = sync
        self.timeout = timeout
        self.ttl_hours = max(int(ttl_hours), 1)
        self.exchanges = tuple(exchanges)
        self.last_discovery = False

    def _sync(self, markets: Sequence[Market]) -> None:
        if self.sync is None or not getattr(self.sync, "enabled", False):
            return
        try:
            self.sync.sync_markets([market.to_row() for market in markets])
        except Exception:  # noqa: BLE001 - the local cache is enough to continue
            logger.exception("Could not sync markets to Supabase")

    def refresh(self, force: bool = False) -> List[Market]:
        if not force and self.storage.market_cache_fresh(self.ttl_hours):
            self.last_discovery = False
            return self.storage.get_markets()

        discovered, queried = discover_all(self.exchanges, self.timeout)
        self.last_discovery = bool(discovered)
        if discovered:
            self.storage.reconcile_markets(discovered, queried)
            self.storage.upsert_markets(discovered)
            return self.storage.get_markets()

        cached = self.storage.get_markets()
        if cached:
            logger.warning("Discovery returned nothing; using %d cached markets", len(cached))
            return cached
        return []

    def eligible(self, filters: MarketFilters) -> List[Market]:
        """Refresh, persist eligibility, sync to Supabase and return the cap."""
        markets = self.refresh()
        annotated = [filters.annotate(market) for market in markets]
        # Persist eligibility so the browser can explain why a market is not in
        # the scanner, and so a cold cloud executor reuses the same metadata.
        self.storage.upsert_markets(annotated)
        selected = select_eligible(annotated, filters)
        # Full metadata is written on discovery; between discoveries only the
        # eligible tail changes materially, which keeps free-tier writes small.
        self._sync(annotated if self.last_discovery else selected)
        return selected
