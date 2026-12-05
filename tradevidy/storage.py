"""SQLite persistence for local engine state.

The market identity is ``(exchange, market_type, instrument_id)``. A display
symbol such as ``BTC/USDT`` is not unique across exchanges, so every candle and
signal row carries its full identity.

Schema upgrades are additive: an existing database is rebuilt into the new
shape with every row copied, never deleted.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .markets import Market
from .models import AlertRecord, Candle, PerformanceRecord, Signal, votes_json

logger = logging.getLogger(__name__)


def _candles_ddl(table: str = "candles") -> str:
    return f"""
CREATE TABLE IF NOT EXISTS {table} (
    exchange TEXT NOT NULL DEFAULT 'binance',
    market_type TEXT NOT NULL DEFAULT 'spot',
    instrument_id TEXT NOT NULL DEFAULT '',
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    timestamp INTEGER NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    volume REAL NOT NULL,
    quote_volume REAL,
    is_closed INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL DEFAULT 'binance',
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (exchange, market_type, instrument_id, timeframe, timestamp)
);
"""


def _signals_ddl(table: str = "signals") -> str:
    return f"""
CREATE TABLE IF NOT EXISTS {table} (
    id TEXT PRIMARY KEY,
    exchange TEXT NOT NULL DEFAULT 'binance',
    market_type TEXT NOT NULL DEFAULT 'spot',
    instrument_id TEXT NOT NULL DEFAULT '',
    base TEXT NOT NULL DEFAULT '',
    quote TEXT NOT NULL DEFAULT '',
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    candle_ts INTEGER NOT NULL,
    close REAL,
    score INTEGER NOT NULL,
    signal TEXT NOT NULL CHECK (signal IN ('LONG', 'SHORT', 'NONE')),
    votes TEXT NOT NULL DEFAULT '{{}}',
    consensus_mode TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (exchange, market_type, instrument_id, timeframe, candle_ts, consensus_mode)
);
"""


_MARKETS_DDL = """
CREATE TABLE IF NOT EXISTS markets (
    id TEXT PRIMARY KEY,
    exchange TEXT NOT NULL,
    market_type TEXT NOT NULL,
    instrument_id TEXT NOT NULL,
    base TEXT NOT NULL,
    quote TEXT NOT NULL,
    symbol TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    price_precision INTEGER,
    quantity_precision INTEGER,
    min_notional REAL,
    tick_size REAL,
    last_price REAL,
    volume_24h REAL,
    quote_volume_24h REAL,
    spread_bps REAL,
    is_eligible INTEGER NOT NULL DEFAULT 0,
    ineligible_reason TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

_OTHER_DDL = """
CREATE TABLE IF NOT EXISTS alerts (
    id TEXT PRIMARY KEY,
    signal_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    sent_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (signal_id, channel),
    FOREIGN KEY (signal_id) REFERENCES signals (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS performance (
    signal_id TEXT PRIMARY KEY,
    outcome TEXT NOT NULL CHECK (outcome IN ('WIN', 'LOSS', 'FLAT')),
    exit_ts INTEGER NOT NULL,
    exit_price REAL NOT NULL,
    return_pct REAL NOT NULL,
    evaluated_at TEXT NOT NULL,
    FOREIGN KEY (signal_id) REFERENCES signals (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS engine_checkpoints (
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    last_ts INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (symbol, timeframe)
);
"""

_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_candles_symbol_tf_ts
    ON candles (symbol, timeframe, timestamp);
CREATE INDEX IF NOT EXISTS idx_signals_created_at
    ON signals (created_at);
CREATE INDEX IF NOT EXISTS idx_markets_eligible
    ON markets (is_eligible, quote_volume_24h DESC);
CREATE INDEX IF NOT EXISTS idx_markets_exchange
    ON markets (exchange, status);
"""

SCHEMA = _candles_ddl() + _signals_ddl() + _MARKETS_DDL + _OTHER_DDL + _INDEXES

_IN_MEMORY_NAMES = {":memory:", "file::memory:", "file:tradevidy?mode=memory"}


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


class Storage:
    """Small SQLite wrapper. SQLite is the runtime cache; Postgres is the source."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        raw = str(self.db_path)
        # Cloud executors use an in-memory cache; Postgres is the source of
        # truth and SupabaseSync.pull_state() hydrates this store each run.
        if raw in _IN_MEMORY_NAMES:
            self.conn = sqlite3.connect(":memory:", timeout=30, check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA foreign_keys=ON")
            self._init_schema()
            logger.info("SQLite ready in memory (cloud cache)")
            return

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), timeout=30, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self._init_schema()
        logger.info("SQLite ready at %s", self.db_path)

    def _init_schema(self) -> None:
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.executescript(_INDEXES)
        self.conn.commit()

    # ------------------------------------------------------------------
    # Schema migration (additive; never drops user data)
    # ------------------------------------------------------------------
    def _migrate(self) -> None:
        self.conn.execute("PRAGMA foreign_keys=OFF")
        try:
            if "exchange" not in _columns(self.conn, "candles"):
                logger.info("Migrating candles to exchange-aware primary key")
                old_count = int(
                    self.conn.execute("SELECT COUNT(*) FROM candles").fetchone()[0]
                )
                self.conn.execute("DROP TABLE IF EXISTS candles_new")
                self.conn.executescript(_candles_ddl("candles_new"))
                self.conn.execute(
                    """
                    INSERT OR IGNORE INTO candles_new (
                        exchange, market_type, instrument_id, symbol, timeframe,
                        timestamp, open, high, low, close, volume, quote_volume,
                        is_closed, source, fetched_at
                    )
                    SELECT 'binance', 'spot', replace(symbol, '/', ''), symbol,
                           timeframe, timestamp, open, high, low, close, volume,
                           quote_volume, is_closed, source, fetched_at
                    FROM candles
                    """
                )
                new_count = int(
                    self.conn.execute("SELECT COUNT(*) FROM candles_new").fetchone()[0]
                )
                if new_count < old_count:
                    self.conn.execute("DROP TABLE candles_new")
                    raise RuntimeError(
                        "candles migration would lose rows; original kept"
                    )
                self.conn.execute("DROP TABLE candles")
                self.conn.execute("ALTER TABLE candles_new RENAME TO candles")

            if "exchange" not in _columns(self.conn, "signals"):
                logger.info("Migrating signals to exchange-aware identity")
                old_count = int(
                    self.conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
                )
                self.conn.execute("DROP TABLE IF EXISTS signals_new")
                self.conn.executescript(_signals_ddl("signals_new"))
                self.conn.execute(
                    """
                    INSERT OR IGNORE INTO signals_new (
                        id, exchange, market_type, instrument_id, base, quote,
                        symbol, timeframe, candle_ts, close, score, signal, votes,
                        consensus_mode, created_at
                    )
                    SELECT id, 'binance', 'spot', replace(symbol, '/', ''),
                           CASE WHEN instr(symbol, '/') > 0
                                THEN substr(symbol, 1, instr(symbol, '/') - 1)
                                ELSE symbol END,
                           CASE WHEN instr(symbol, '/') > 0
                                THEN substr(symbol, instr(symbol, '/') + 1)
                                ELSE '' END,
                           symbol, timeframe, candle_ts, close, score, signal,
                           votes, consensus_mode, created_at
                    FROM signals
                    """
                )
                new_count = int(
                    self.conn.execute("SELECT COUNT(*) FROM signals_new").fetchone()[0]
                )
                if new_count < old_count:
                    self.conn.execute("DROP TABLE signals_new")
                    raise RuntimeError(
                        "signals migration would lose rows; original kept"
                    )
                self.conn.execute("DROP TABLE signals")
                self.conn.execute("ALTER TABLE signals_new RENAME TO signals")
            self.conn.commit()
        finally:
            self.conn.execute("PRAGMA foreign_keys=ON")

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------
    # Candles
    # ------------------------------------------------------------------
    def upsert_candles(self, candles: Sequence[Candle]) -> int:
        if not candles:
            return 0
        rows = [
            (
                candle.exchange,
                candle.market_type,
                candle.instrument_id or candle.symbol.replace("/", ""),
                candle.symbol,
                candle.timeframe,
                candle.timestamp,
                candle.open,
                candle.high,
                candle.low,
                candle.close,
                candle.volume,
                candle.quote_volume,
                1,
                candle.source,
                candle.fetched_at,
            )
            for candle in candles
        ]
        self.conn.executemany(
            """
            INSERT INTO candles (
                exchange, market_type, instrument_id, symbol, timeframe,
                timestamp, open, high, low, close, volume, quote_volume,
                is_closed, source, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (exchange, market_type, instrument_id, timeframe, timestamp)
            DO UPDATE SET
                symbol = excluded.symbol,
                open = excluded.open,
                high = excluded.high,
                low = excluded.low,
                close = excluded.close,
                volume = excluded.volume,
                quote_volume = excluded.quote_volume,
                is_closed = excluded.is_closed,
                source = excluded.source,
                fetched_at = excluded.fetched_at
            """,
            rows,
        )
        self.conn.commit()
        return len(rows)

    def get_recent_candles(
        self,
        symbol: str,
        timeframe: str,
        limit: int = 500,
        exchange: Optional[str] = None,
        instrument_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        where = "symbol = ? AND timeframe = ?"
        params: List[Any] = [symbol, timeframe]
        if exchange and instrument_id:
            where += " AND exchange = ? AND instrument_id = ?"
            params.extend([exchange, instrument_id])
        params.append(limit)
        rows = self.conn.execute(
            f"""
            SELECT exchange, market_type, instrument_id, symbol, timeframe,
                   timestamp, open, high, low, close, volume, quote_volume,
                   is_closed, source, fetched_at
            FROM candles
            WHERE {where}
            ORDER BY timestamp DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def candles_after(
        self,
        symbol: str,
        timeframe: str,
        timestamp: int,
        limit: int,
        exchange: Optional[str] = None,
        instrument_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        where = "symbol = ? AND timeframe = ? AND timestamp > ?"
        params: List[Any] = [symbol, timeframe, timestamp]
        if exchange and instrument_id:
            where += " AND exchange = ? AND instrument_id = ?"
            params.extend([exchange, instrument_id])
        params.append(limit)
        rows = self.conn.execute(
            f"""
            SELECT timestamp, open, high, low, close, volume
            FROM candles
            WHERE {where}
            ORDER BY timestamp ASC
            LIMIT ?
            """,
            params,
        ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # Signals
    # ------------------------------------------------------------------
    def save_signal(self, signal: Signal) -> bool:
        cursor = self.conn.execute(
            """
            INSERT OR IGNORE INTO signals (
                id, exchange, market_type, instrument_id, base, quote, symbol,
                timeframe, candle_ts, close, score, signal, votes,
                consensus_mode, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                signal.id,
                signal.exchange,
                signal.market_type,
                signal.instrument_id,
                signal.base,
                signal.quote,
                signal.symbol,
                signal.timeframe,
                signal.candle_ts,
                signal.close,
                signal.score,
                signal.signal,
                votes_json(signal.votes),
                signal.consensus_mode,
                signal.created_at,
            ),
        )
        self.conn.commit()
        inserted = cursor.rowcount > 0
        if inserted:
            logger.info(
                "Stored signal %s %s %s %s score=%+d",
                signal.signal,
                signal.symbol,
                signal.exchange,
                signal.timeframe,
                signal.score,
            )
        return inserted

    def signal_exists(self, signal_id: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM signals WHERE id = ? LIMIT 1", (signal_id,)
        ).fetchone()
        return row is not None

    def alert_exists(self, signal_id: str, channel: str) -> bool:
        row = self.conn.execute(
            """
            SELECT 1 FROM alerts
            WHERE signal_id = ? AND channel = ? AND status = 'sent'
            LIMIT 1
            """,
            (signal_id, channel),
        ).fetchone()
        return row is not None

    def save_alert(self, alert: AlertRecord) -> None:
        self.conn.execute(
            """
            INSERT INTO alerts (id, signal_id, channel, status, error, sent_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (id) DO UPDATE SET
                status = excluded.status,
                error = excluded.error,
                sent_at = excluded.sent_at
            """,
            (
                alert.id,
                alert.signal_id,
                alert.channel,
                alert.status,
                alert.error,
                alert.sent_at,
            ),
        )
        self.conn.commit()

    def get_checkpoint(self, symbol: str, timeframe: str) -> Optional[int]:
        row = self.conn.execute(
            """
            SELECT last_ts FROM engine_checkpoints
            WHERE symbol = ? AND timeframe = ?
            """,
            (symbol, timeframe),
        ).fetchone()
        return int(row["last_ts"]) if row else None

    def set_checkpoint(self, symbol: str, timeframe: str, last_ts: int) -> None:
        self.conn.execute(
            """
            INSERT INTO engine_checkpoints (symbol, timeframe, last_ts, updated_at)
            VALUES (?, ?, ?, datetime('now'))
            ON CONFLICT (symbol, timeframe) DO UPDATE SET
                last_ts = excluded.last_ts,
                updated_at = excluded.updated_at
            """,
            (symbol, timeframe, last_ts),
        )
        self.conn.commit()

    def get_signals(self, limit: int = 10_000) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT id, exchange, market_type, instrument_id, base, quote, symbol,
                   timeframe, candle_ts, close, score, signal, votes,
                   consensus_mode, created_at
            FROM signals
            ORDER BY candle_ts ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    def get_unscored_signals(self, limit: int = 500) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT s.id, s.exchange, s.market_type, s.instrument_id, s.symbol,
                   s.timeframe, s.candle_ts, s.close, s.signal, s.score,
                   s.created_at
            FROM signals s
            LEFT JOIN performance p ON p.signal_id = s.id
            WHERE s.signal IN ('LONG', 'SHORT') AND p.signal_id IS NULL
            ORDER BY s.candle_ts ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    def save_performance(self, record: PerformanceRecord) -> None:
        self.conn.execute(
            """
            INSERT INTO performance (
                signal_id, outcome, exit_ts, exit_price, return_pct, evaluated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (signal_id) DO UPDATE SET
                outcome = excluded.outcome,
                exit_ts = excluded.exit_ts,
                exit_price = excluded.exit_price,
                return_pct = excluded.return_pct,
                evaluated_at = excluded.evaluated_at
            """,
            (
                record.signal_id,
                record.outcome,
                record.exit_ts,
                record.exit_price,
                record.return_pct,
                record.evaluated_at,
            ),
        )
        self.conn.commit()

    # ------------------------------------------------------------------
    # Market registry cache
    # ------------------------------------------------------------------
    def upsert_markets(self, markets: Sequence[Market]) -> int:
        if not markets:
            return 0
        rows = [
            (
                m.id,
                m.exchange,
                m.market_type,
                m.instrument_id,
                m.base,
                m.quote,
                m.symbol,
                m.status,
                m.price_precision,
                m.quantity_precision,
                m.min_notional,
                m.tick_size,
                m.last_price,
                m.volume_24h,
                m.quote_volume_24h,
                m.spread_bps,
                1 if m.is_eligible else 0,
                m.ineligible_reason,
                m.first_seen,
                m.last_seen,
                m.last_seen,
            )
            for m in markets
        ]
        self.conn.executemany(
            """
            INSERT INTO markets (
                id, exchange, market_type, instrument_id, base, quote, symbol,
                status, price_precision, quantity_precision, min_notional,
                tick_size, last_price, volume_24h, quote_volume_24h, spread_bps,
                is_eligible, ineligible_reason, first_seen, last_seen, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (id) DO UPDATE SET
                status = excluded.status,
                price_precision = excluded.price_precision,
                quantity_precision = excluded.quantity_precision,
                min_notional = excluded.min_notional,
                tick_size = excluded.tick_size,
                last_price = excluded.last_price,
                volume_24h = excluded.volume_24h,
                quote_volume_24h = excluded.quote_volume_24h,
                spread_bps = excluded.spread_bps,
                is_eligible = excluded.is_eligible,
                ineligible_reason = excluded.ineligible_reason,
                last_seen = excluded.last_seen,
                updated_at = excluded.updated_at
            """,
            rows,
        )
        self.conn.commit()
        return len(rows)

    def get_markets(
        self,
        exchange: Optional[str] = None,
        status: Optional[str] = None,
    ) -> List[Market]:
        where = "1 = 1"
        params: List[Any] = []
        if exchange:
            where += " AND exchange = ?"
            params.append(exchange)
        if status:
            where += " AND status = ?"
            params.append(status)
        rows = self.conn.execute(
            f"SELECT * FROM markets WHERE {where} ORDER BY quote_volume_24h DESC",
            params,
        ).fetchall()
        return [
            Market(
                exchange=str(row["exchange"]),
                market_type=str(row["market_type"]),
                instrument_id=str(row["instrument_id"]),
                base=str(row["base"]),
                quote=str(row["quote"]),
                status=str(row["status"]),
                price_precision=row["price_precision"],
                quantity_precision=row["quantity_precision"],
                min_notional=row["min_notional"],
                tick_size=row["tick_size"],
                last_price=row["last_price"],
                volume_24h=row["volume_24h"],
                quote_volume_24h=row["quote_volume_24h"],
                spread_bps=row["spread_bps"],
                is_eligible=bool(row["is_eligible"]),
                ineligible_reason=row["ineligible_reason"],
                first_seen=str(row["first_seen"]),
                last_seen=str(row["last_seen"]),
            )
            for row in rows
        ]

    def market_cache_fresh(self, ttl_hours: int = 6) -> bool:
        row = self.conn.execute(
            "SELECT MAX(updated_at) AS ts FROM markets"
        ).fetchone()
        if not row or not row["ts"]:
            return False
        try:
            updated = datetime.fromisoformat(str(row["ts"]).replace("Z", "+00:00"))
        except ValueError:
            return False
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - updated).total_seconds()
        return age < max(int(ttl_hours), 1) * 3600

    def reconcile_markets(
        self,
        discovered: Sequence[Market],
        queried_exchanges: Sequence[str],
    ) -> int:
        """Mark cached markets missing from a successful discovery as delisted."""
        if not queried_exchanges:
            return 0
        present = {m.id for m in discovered}
        placeholders = ",".join("?" for _ in queried_exchanges)
        rows = self.conn.execute(
            f"SELECT id FROM markets WHERE exchange IN ({placeholders})",
            list(queried_exchanges),
        ).fetchall()
        missing = [str(row["id"]) for row in rows if str(row["id"]) not in present]
        if not missing:
            return 0
        now = datetime.now(timezone.utc).isoformat()
        self.conn.executemany(
            "UPDATE markets SET status = 'delisted', updated_at = ? WHERE id = ?",
            [(now, market_id) for market_id in missing],
        )
        self.conn.commit()
        logger.info("Marked %d market(s) as delisted", len(missing))
        return len(missing)

    def counts(self) -> Dict[str, int]:
        result: Dict[str, int] = {}
        for table in ("candles", "signals", "alerts", "performance", "markets"):
            row = self.conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
            result[table] = int(row["n"]) if row else 0
        return result
