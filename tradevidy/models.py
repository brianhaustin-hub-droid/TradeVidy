"""Data models used across the TradeVidy backend."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Optional


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def make_signal_id(
    symbol: str,
    timeframe: str,
    candle_ts: int,
    consensus_mode: str,
    exchange: str = "binance",
    market_type: str = "spot",
    instrument_id: str = "",
) -> str:
    """Deterministic ID so repeated engine runs do not duplicate signals.

    Binance spot keeps the original hash so historical rows and their
    checkpoints remain valid. Every other market includes its identity so the
    same display symbol on two exchanges cannot collide.
    """
    if exchange in {"", "binance"} and market_type in {"", "spot"}:
        raw = f"{symbol}|{timeframe}|{candle_ts}|{consensus_mode}"
    else:
        raw = (
            f"{exchange}|{market_type}|{instrument_id or symbol}|"
            f"{timeframe}|{candle_ts}|{consensus_mode}"
        )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def make_alert_id(signal_id: str, channel: str) -> str:
    raw = f"{signal_id}|{channel}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


@dataclass(frozen=True)
class Candle:
    symbol: str
    timeframe: str
    timestamp: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    quote_volume: Optional[float] = None
    exchange: str = "binance"
    market_type: str = "spot"
    instrument_id: str = ""
    source: str = "binance"
    fetched_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "timestamp": self.timestamp,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
            "quote_volume": self.quote_volume,
            "exchange": self.exchange,
            "market_type": self.market_type,
            "instrument_id": self.instrument_id,
            "is_closed": True,
            "source": self.source,
            "fetched_at": self.fetched_at,
        }


@dataclass(frozen=True)
class Signal:
    id: str
    symbol: str
    timeframe: str
    candle_ts: int
    close: float
    score: int
    signal: str
    votes: Dict[str, int]
    consensus_mode: str
    exchange: str = "binance"
    market_type: str = "spot"
    instrument_id: str = ""
    base: str = ""
    quote: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    @property
    def is_high_confidence(self) -> bool:
        return self.signal in {"LONG", "SHORT"}

    @classmethod
    def create(
        cls,
        symbol: str,
        timeframe: str,
        candle_ts: int,
        close: float,
        score: int,
        signal: str,
        votes: Dict[str, int],
        consensus_mode: str,
        exchange: str = "binance",
        market_type: str = "spot",
        instrument_id: str = "",
        base: str = "",
        quote: str = "",
    ) -> "Signal":
        if not base or not quote:
            parts = symbol.split("/", 1)
            base = base or (parts[0] if parts else symbol)
            quote = quote or (parts[1] if len(parts) > 1 else "")
        return cls(
            id=make_signal_id(
                symbol,
                timeframe,
                candle_ts,
                consensus_mode,
                exchange=exchange,
                market_type=market_type,
                instrument_id=instrument_id,
            ),
            symbol=symbol,
            timeframe=timeframe,
            candle_ts=candle_ts,
            close=close,
            score=score,
            signal=signal,
            votes=dict(votes),
            consensus_mode=consensus_mode,
            exchange=exchange,
            market_type=market_type,
            instrument_id=instrument_id or symbol.replace("/", ""),
            base=base,
            quote=quote,
        )

    def to_supabase_row(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "candle_ts": self.candle_ts,
            "close": self.close,
            "score": self.score,
            "signal": self.signal,
            "votes": self.votes,
            "consensus_mode": self.consensus_mode,
            "exchange": self.exchange,
            "market_type": self.market_type,
            "instrument_id": self.instrument_id,
            "base": self.base,
            "quote": self.quote,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class AlertRecord:
    id: str
    signal_id: str
    channel: str
    status: str
    error: Optional[str] = None
    sent_at: Optional[str] = None

    def to_supabase_row(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "signal_id": self.signal_id,
            "channel": self.channel,
            "status": self.status,
            "error": self.error,
            "sent_at": self.sent_at,
        }


@dataclass(frozen=True)
class PerformanceRecord:
    signal_id: str
    outcome: str
    exit_ts: int
    exit_price: float
    return_pct: float
    evaluated_at: str = field(default_factory=utc_now_iso)

    def to_supabase_row(self) -> Dict[str, Any]:
        return {
            "signal_id": self.signal_id,
            "outcome": self.outcome,
            "exit_ts": self.exit_ts,
            "exit_price": self.exit_price,
            "return_pct": self.return_pct,
            "evaluated_at": self.evaluated_at,
        }


def votes_json(votes: Dict[str, int]) -> str:
    return json.dumps(votes, sort_keys=True, separators=(",", ":"))


def decode_votes(raw: Optional[str]) -> Dict[str, int]:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        return {str(k): int(v) for k, v in value.items()}
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
