"""Backfill local SQLite history into Supabase.

Use this when you already have a local `data/tradevidy.db` and add Supabase
credentials later. Normal engine runs only sync a recent tail after the first
run, to keep free-tier write volume low.

Usage:
    python scripts/backfill_supabase.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tradevidy.config import Settings  # noqa: E402
from tradevidy.models import Candle, decode_votes  # noqa: E402
from tradevidy.storage import Storage  # noqa: E402
from tradevidy.supabase_sync import SupabaseSync  # noqa: E402


def main() -> int:
    settings = Settings.from_env()
    sync = SupabaseSync(
        url=settings.supabase_url,
        service_key=settings.supabase_service_key,
        timeout=settings.request_timeout,
    )
    if not sync.enabled:
        print("Supabase is not configured in .env; nothing to do.")
        return 1

    storage = Storage(settings.sqlite_path)
    try:
        total_candles = 0
        for symbol in settings.symbols:
            rows = storage.get_recent_candles(
                symbol, settings.timeframe, settings.history_limit
            )
            candles = [
                Candle(
                    symbol=row["symbol"],
                    timeframe=row["timeframe"],
                    timestamp=int(row["timestamp"]),
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=float(row["volume"]),
                    quote_volume=row["quote_volume"],
                    source=row["source"],
                    fetched_at=row["fetched_at"],
                )
                for row in rows
            ]
            if candles:
                sync.sync_candles(candles)
                total_candles += len(candles)
                print(f"{symbol}: synced {len(candles)} candles")

        signal_rows = storage.get_signals()
        for row in signal_rows:
            row["votes"] = decode_votes(row.get("votes"))
        if signal_rows:
            sync.sync_signal_rows(signal_rows)
        print(f"Synced {total_candles} candles and {len(signal_rows)} signals.")
        return 0
    finally:
        storage.close()


if __name__ == "__main__":
    raise SystemExit(main())
