"""Simple fixed-horizon outcome tracking.

This is a research/audit tool, not proof of profitability. It deliberately
ignores fees, slippage, funding, and position sizing.
"""

from __future__ import annotations

import logging
from typing import Optional

from .models import PerformanceRecord
from .storage import Storage
from .supabase_sync import SupabaseSync

logger = logging.getLogger(__name__)


def evaluate_pending(
    storage: Storage,
    horizon: int = 4,
    sync: Optional[SupabaseSync] = None,
) -> int:
    """Score every completed signal after `horizon` subsequent closed candles."""
    if horizon < 1:
        return 0

    pending = storage.get_unscored_signals(limit=1000)
    evaluated = 0

    for row in pending:
        try:
            future = storage.candles_after(
                symbol=row["symbol"],
                timeframe=row["timeframe"],
                timestamp=int(row["candle_ts"]),
                limit=horizon,
                exchange=row.get("exchange"),
                instrument_id=row.get("instrument_id"),
            )
            if len(future) < horizon:
                continue

            exit_candle = future[horizon - 1]
            entry_price = float(row["close"])
            exit_price = float(exit_candle["close"])
            if entry_price <= 0:
                continue

            raw_return_pct = ((exit_price - entry_price) / entry_price) * 100.0
            signal = str(row["signal"])
            return_pct = raw_return_pct if signal == "LONG" else -raw_return_pct

            if return_pct > 0.000001:
                outcome = "WIN"
            elif return_pct < -0.000001:
                outcome = "LOSS"
            else:
                outcome = "FLAT"

            record = PerformanceRecord(
                signal_id=row["id"],
                outcome=outcome,
                exit_ts=int(exit_candle["timestamp"]),
                exit_price=exit_price,
                return_pct=return_pct,
            )
            storage.save_performance(record)
            if sync is not None:
                sync.sync_performance(record)
            evaluated += 1
            logger.info(
                "Scored %s %s %s: %s (%+.4f%%)",
                row["symbol"],
                row["timeframe"],
                signal,
                outcome,
                return_pct,
            )
        except Exception:  # noqa: BLE001 - one bad signal must not stop the engine
            logger.exception("Could not score signal %s", row.get("id"))

    if evaluated:
        logger.info("Evaluated %d signal(s) at horizon=%d", evaluated, horizon)
    return evaluated
