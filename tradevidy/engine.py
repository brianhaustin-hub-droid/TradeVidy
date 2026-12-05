"""TradeVidy RBA engine entry point.

Run once:
    python -m tradevidy.engine --once

Run continuously at candle close:
    python -m tradevidy.engine --loop

The engine is intentionally sequential and lightweight for a 4 GB PC.
"""

from __future__ import annotations

import argparse
import logging
import os
import socket
import time
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import pandas as pd

from .alerts import TelegramAlerter
from .charts import render_signal_chart
from .config import Settings, parse_symbols, safe_platform_name
from .consensus import compute_votes, decide, format_votes, score_votes
from .data import TIMEFRAME_MS, DataError, fetch_ohlcv, timeframe_ms
from .indicators import add_indicators, indicator_ready, last_two_rows
from .models import AlertRecord, Signal, make_alert_id, utc_now_iso
from .performance import evaluate_pending
from .storage import Storage
from .supabase_sync import SupabaseSync, log_supabase_status

logger = logging.getLogger(__name__)

CANDLE_COLUMNS = ("timestamp", "open", "high", "low", "close", "volume")


def _frame(rows: Sequence[dict]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=CANDLE_COLUMNS)
    df = pd.DataFrame(rows)
    missing = set(CANDLE_COLUMNS).difference(df.columns)
    if missing:
        raise ValueError(f"Candle frame missing columns: {sorted(missing)}")
    return df.sort_values("timestamp").reset_index(drop=True)


def seconds_until_next_candle(timeframe: str, offset_seconds: int = 15) -> float:
    interval = timeframe_ms(timeframe) / 1000.0
    now = time.time()
    next_close = (int(now // interval) + 1) * interval + offset_seconds
    return max(5.0, next_close - now)


class Engine:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.storage = Storage(settings.sqlite_path)
        self.sync = SupabaseSync(
            url=settings.supabase_url,
            service_key=settings.supabase_service_key,
            timeout=settings.request_timeout,
        )
        self.alerter = TelegramAlerter(
            bot_token=settings.telegram_bot_token,
            chat_id=settings.telegram_chat_id,
            timeout=settings.request_timeout,
            dry_run=settings.dry_run,
        )
        self.cloud = bool(settings.cloud_mode and self.sync.enabled)
        # Highest candle timestamp seen in this cycle; used by the dispatcher
        # to decide whether this hour is already covered.
        self._latest_candle_ts = 0
        # Unique per process. The platform prefix makes the audit log readable.
        self.owner = (
            f"{settings.platform}:{socket.gethostname()}:"
            f"{os.getpid()}:{uuid.uuid4().hex[:6]}"
        )
        log_supabase_status(self.sync)

        if settings.cloud_mode and not self.sync.enabled:
            raise RuntimeError(
                "TRADEVIDY_CLOUD=true requires SUPABASE_URL and SUPABASE_SECRET_KEY"
            )
        if settings.cloud_mode and not self.sync.cloud_health_check():
            raise RuntimeError(
                "Cloud tables missing. Run sql/002_cloud.sql in the Supabase SQL "
                "Editor before starting a cloud executor."
            )

    def close(self) -> None:
        self.storage.close()

    def _alert(self, signal: Signal) -> bool:
        """Return True when the signal can be checkpointed (sent/skipped)."""
        channel = "telegram"
        if self.storage.alert_exists(signal.id, channel):
            return True

        if not self.alerter.enabled:
            record = AlertRecord(
                id=make_alert_id(signal.id, channel),
                signal_id=signal.id,
                channel=channel,
                status="skipped",
                error="telegram not configured",
            )
            self.storage.save_alert(record)
            self.sync.sync_alert(record)
            logger.info("Telegram not configured; alert skipped for %s", signal.symbol)
            return True

        chart = None
        try:
            candles = self.storage.get_recent_candles(
                signal.symbol, signal.timeframe, limit=140
            )
            chart = render_signal_chart(
                candles,
                symbol=signal.symbol,
                timeframe=signal.timeframe,
                signal=signal.signal,
                score=signal.score,
            )
        except Exception:  # noqa: BLE001 - a chart must never block an alert
            logger.exception("Could not render chart for %s", signal.symbol)

        ok, error = self.alerter.send_signal(signal, chart=chart)
        record = AlertRecord(
            id=make_alert_id(signal.id, channel),
            signal_id=signal.id,
            channel=channel,
            status="sent" if ok else "failed",
            error=error,
            sent_at=utc_now_iso() if ok else None,
        )
        self.storage.save_alert(record)
        self.sync.sync_alert(record)
        if not ok:
            logger.warning(
                "Telegram alert failed for %s; checkpoint withheld for retry: %s",
                signal.symbol,
                error,
            )
        return ok

    def _process_symbol(self, symbol: str) -> Optional[Signal]:
        settings = self.settings
        timeframe = settings.timeframe

        candles = fetch_ohlcv(
            symbol=symbol,
            timeframe=timeframe,
            limit=settings.history_limit,
            base_url=settings.binance_base_url,
            fallback_url=settings.binance_fallback_url,
            timeout=settings.request_timeout,
        )
        if len(candles) < settings.warmup:
            logger.warning(
                "Skipping %s: only %d closed candles (warmup=%d)",
                symbol,
                len(candles),
                settings.warmup,
            )
            return None

        if settings.dry_run:
            logger.info("DRY RUN: would persist %d candles for %s", len(candles), symbol)
        else:
            checkpoint = self.storage.get_checkpoint(symbol, timeframe)
            self.storage.upsert_candles(candles)
            # First run backfills history; later runs only sync the recent tail
            # to keep Supabase free-tier write volume low.
            self.sync.sync_candles(candles if checkpoint is None else candles[-10:])

        rows = [candle.to_dict() for candle in candles]
        df = _frame(rows)
        df = add_indicators(df)
        if not indicator_ready(df):
            logger.warning("Indicators not ready for %s yet", symbol)
            return None

        last, prev = last_two_rows(df)
        candle_ts = int(last["timestamp"])
        self._latest_candle_ts = max(self._latest_candle_ts, candle_ts)
        checkpoint = self.storage.get_checkpoint(symbol, timeframe)
        if checkpoint is not None and candle_ts <= checkpoint:
            logger.info(
                "No new closed candle for %s %s (last_ts=%s)",
                symbol,
                timeframe,
                checkpoint,
            )
            return None

        votes = compute_votes(last, prev)
        score = score_votes(votes)
        decision = decide(votes, settings.consensus_mode)
        record = Signal.create(
            symbol=symbol,
            timeframe=timeframe,
            candle_ts=candle_ts,
            close=float(last["close"]),
            score=score,
            signal=decision,
            votes=votes,
            consensus_mode=settings.consensus_mode,
        )

        logger.info(
            "Decision %s %s %s score=%+d votes=[%s]",
            record.signal,
            symbol,
            timeframe,
            score,
            format_votes(votes),
        )

        if settings.dry_run:
            if record.is_high_confidence:
                logger.info("DRY RUN alert body:\n%s", self.alerter.format_signal(record))
            return record

        inserted = self.storage.save_signal(record)
        if inserted:
            self.sync.sync_signal(record)
        elif not self.storage.signal_exists(record.id):
            # Defensive: an insert failed for a reason other than duplicate.
            logger.error("Signal was not stored: %s", record.id)

        can_checkpoint = True
        if record.is_high_confidence:
            can_checkpoint = self._alert(record)

        if can_checkpoint:
            self.storage.set_checkpoint(symbol, timeframe, candle_ts)
            self.sync.sync_checkpoint(symbol, timeframe, candle_ts)
        return record

    def run_once(self) -> List[Signal]:
        """Run one cycle, using the distributed lock when in cloud mode."""
        if not self.cloud:
            return self._run_cycle()

        if not self.sync.claim_lock(
            self.owner,
            self.settings.platform,
            self.settings.lock_ttl_seconds,
        ):
            logger.info(
                "Another executor (%s) holds the cloud lock; this trigger is a no-op",
                self.settings.platform,
            )
            return []

        started = time.time()
        try:
            if not self.sync.pull_state(
                self.storage,
                self.settings.state_lookback_hours,
            ):
                raise RuntimeError(
                    "Cloud state pull failed; aborting to avoid duplicate alerts"
                )
            results = self._run_cycle()
        except Exception as exc:  # noqa: BLE001 - record then re-raise
            self.sync.finish_run(
                self.owner,
                self.settings.platform,
                self.settings.timeframe,
                "failed",
                0,
                f"{type(exc).__name__}: {exc}",
                self._latest_candle_ts or None,
            )
            raise

        elapsed = time.time() - started
        # A dry run must not claim the candle is covered; otherwise a later
        # real trigger would skip it. "skipped" still releases the lock.
        run_status = "skipped" if self.settings.dry_run else "success"
        run_candle = None if self.settings.dry_run else (self._latest_candle_ts or None)
        self.sync.finish_run(
            self.owner,
            self.settings.platform,
            self.settings.timeframe,
            run_status,
            len(results),
            f"{elapsed:.1f}s",
            run_candle,
        )
        logger.info(
            "Cloud run complete in %.1fs | platform=%s | signals=%d",
            elapsed,
            self.settings.platform,
            len(results),
        )
        return results

    def _run_cycle(self) -> List[Signal]:
        started = datetime.now(timezone.utc)
        logger.info(
            "Cycle start %s | %d symbols | timeframe=%s | mode=%s | dry_run=%s",
            started.isoformat(),
            len(self.settings.symbols),
            self.settings.timeframe,
            self.settings.consensus_mode,
            self.settings.dry_run,
        )

        results: List[Signal] = []
        for symbol in self.settings.symbols:
            try:
                record = self._process_symbol(symbol)
                if record is not None:
                    results.append(record)
            except DataError as exc:
                logger.warning("Data problem for %s: %s", symbol, exc)
            except Exception:  # noqa: BLE001 - continue with other pairs
                logger.exception("Unhandled error processing %s", symbol)
            # Small pause between pairs; keeps public API usage gentle.
            time.sleep(0.35)

        if not self.settings.dry_run:
            evaluate_pending(
                self.storage,
                horizon=self.settings.performance_horizon,
                sync=self.sync,
            )

        counts = self.storage.counts()
        logger.info(
            "Cycle done | signals=%d | rows=%s",
            len(results),
            counts,
        )
        return results

    def run_forever(self) -> None:
        logger.info("Starting TradeVidy loop; press Ctrl+C to stop")
        while True:
            try:
                self.run_once()
            except Exception:  # noqa: BLE001 - keep the loop alive
                logger.exception("Cycle failed")
            delay = seconds_until_next_candle(self.settings.timeframe)
            logger.info("Sleeping %.0f seconds until the next %s candle", delay, self.settings.timeframe)
            time.sleep(delay)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="TradeVidy RBA signal engine")
    parser.add_argument("--once", action="store_true", help="run one cycle and exit")
    parser.add_argument("--loop", action="store_true", help="run continuously at candle close")
    parser.add_argument("--symbols", help="comma-separated pairs, e.g. BTC/USDT,ETH/USDT")
    parser.add_argument("--timeframe", help="candle timeframe, e.g. 1h, 15m, 4h")
    parser.add_argument(
        "--consensus-mode",
        choices=["four_of_five", "five_of_five", "pairwise_or"],
        help="consensus rule",
    )
    parser.add_argument("--db", help="SQLite database path (use :memory: in the cloud)")
    parser.add_argument(
        "--cloud",
        action="store_true",
        help="use the Supabase distributed lock and pull state from Postgres",
    )
    parser.add_argument(
        "--platform",
        help="label for this executor in the audit log, e.g. github-primary",
    )
    parser.add_argument("--dry-run", action="store_true", help="fetch/calculate but do not persist or alert")
    parser.add_argument("--log-level", help="DEBUG, INFO, WARNING, ERROR")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings.from_env()
    updates = {}

    if args.symbols:
        updates["symbols"] = parse_symbols(args.symbols)
    if args.timeframe:
        updates["timeframe"] = args.timeframe.lower()
    if args.consensus_mode:
        updates["consensus_mode"] = args.consensus_mode
    if args.db:
        updates["sqlite_path"] = Path(args.db)
    if args.cloud:
        updates["cloud_mode"] = True
        if not args.db:
            updates["sqlite_path"] = Path(":memory:")
    if args.platform:
        updates["platform"] = safe_platform_name(args.platform)
    if args.dry_run:
        updates["dry_run"] = True
    if args.log_level:
        updates["log_level"] = args.log_level.upper()

    settings = replace(settings, **updates)
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    try:
        timeframe_ms(settings.timeframe)
    except DataError as exc:
        logger.error("%s", exc)
        return 2

    engine = Engine(settings)
    try:
        if args.loop:
            engine.run_forever()
        else:
            engine.run_once()
    finally:
        engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
