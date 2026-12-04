"""SQLite persistence for local engine state."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .models import AlertRecord, Candle, PerformanceRecord, Signal, votes_json

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS candles (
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
    PRIMARY KEY (symbol, timeframe, timestamp)
);

CREATE INDEX IF NOT EXISTS idx_candles_symbol_tf_ts
    ON candles (symbol, timeframe, timestamp);

CREATE TABLE IF NOT EXISTS signals (
    id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    candle_ts INTEGER NOT NULL,
    close REAL NOT NULL,
    score INTEGER NOT NULL,
    signal TEXT NOT NULL CHECK (signal IN ('LONG', 'SHORT', 'NONE')),
    votes TEXT NOT NULL DEFAULT '{}',
    consensus_mode TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (symbol, timeframe, candle_ts, consensus_mode)
);

CREATE INDEX IF NOT EXISTS idx_signals_created_at
    ON signals (created_at);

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


class Storage:
    """Small SQLite wrapper. SQLite is the runtime source of truth on the PC."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        raw = str(self.db_path)
        # Cloud executors use an in-memory cache; Postgres is the source of
        # truth and SupabaseSync.pull_state() hydrates this store each run.
        if raw in {":memory:", "file::memory:", "file:tradevidy?mode=memory"}:
            self.conn = sqlite3.connect(":memory:", timeout=30, check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.executescript(SCHEMA)
            self.conn.commit()
            logger.info("SQLite ready in memory (cloud cache)")
            return

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), timeout=30, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        logger.info("SQLite ready at %s", self.db_path)

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:  # noqa: BLE001
            pass

    def upsert_candles(self, candles: Sequence[Candle]) -> int:
        if not candles:
            return 0
        rows = [
            (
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
                symbol, timeframe, timestamp, open, high, low, close, volume,
                quote_volume, is_closed, source, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (symbol, timeframe, timestamp) DO UPDATE SET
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
        self, symbol: str, timeframe: str, limit: int = 500
    ) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT symbol, timeframe, timestamp, open, high, low, close, volume,
                   quote_volume, is_closed, source, fetched_at
            FROM candles
            WHERE symbol = ? AND timeframe = ?
            ORDER BY timestamp DESC
            LIMIT ?
            """,
            (symbol, timeframe, limit),
        ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def candles_after(
        self, symbol: str, timeframe: str, timestamp: int, limit: int
    ) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT timestamp, open, high, low, close, volume
            FROM candles
            WHERE symbol = ? AND timeframe = ? AND timestamp > ?
            ORDER BY timestamp ASC
            LIMIT ?
            """,
            (symbol, timeframe, timestamp, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def save_signal(self, signal: Signal) -> bool:
        cursor = self.conn.execute(
            """
            INSERT OR IGNORE INTO signals (
                id, symbol, timeframe, candle_ts, close, score, signal,
                votes, consensus_mode, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                signal.id,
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
                "Stored signal %s %s %s score=%+d",
                signal.signal,
                signal.symbol,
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
            SELECT id, symbol, timeframe, candle_ts, close, score, signal,
                   votes, consensus_mode, created_at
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
            SELECT s.id, s.symbol, s.timeframe, s.candle_ts, s.close, s.signal,
                   s.score, s.created_at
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

    def counts(self) -> Dict[str, int]:
        result: Dict[str, int] = {}
        for table in ("candles", "signals", "alerts", "performance"):
            row = self.conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
            result[table] = int(row["n"]) if row else 0
        return result
