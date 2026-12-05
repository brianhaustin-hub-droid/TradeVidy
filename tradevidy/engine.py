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
from .data import (
    TIMEFRAME_MS,
    DataError,
    fetch_market_ohlcv,
    latest_closed_timestamp,
    timeframe_ms,
)
from .indicators import add_indicators, indicator_ready, last_two_rows
from .markets import Market, MarketFilters, MarketRegistry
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


def checkpoint_key(market: Market) -> str:
    """Key used in ``engine_checkpoints``.

    Binance spot keeps the display symbol so existing checkpoints remain
    valid. Every other market gets an exchange-qualified key.
    """
    if market.exchange == "binance" and market.market_type == "spot":
        return market.symbol
    return f"{market.exchange}:{market.market_type}:{market.instrument_id}"


def legacy_market(symbol: str) -> Market:
    parts = symbol.split("/", 1)
    base = parts[0]
    quote = parts[1] if len(parts) > 1 else "USDT"
    return Market(
        exchange="binance",
        market_type="spot",
        instrument_id=symbol.replace("/", ""),
        base=base,
        quote=quote,
    )


def candle_is_fresh(candles: Sequence, timeframe: str, now_ms: Optional[int] = None) -> bool:
    """True only when the newest closed candle is the expected latest candle."""
    if not candles:
        return False
    expected = latest_closed_timestamp(timeframe, now_ms)
    return int(candles[-1].timestamp) == expected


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
        # Cross-exchange dedupe: one Telegram alert per symbol/candle/side.
        self._alerted_keys: set = set()
        # Every market known this cycle, used to build equivalence-checked
        # fallbacks without a second discovery call.
        self._all_markets: List[Market] = []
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
            self._alerted_keys.add(
                (signal.symbol, signal.timeframe, signal.candle_ts, signal.signal)
            )
            return True

        # One alert per symbol/candle/side even when the same pair is traded on
        # several exchanges. Signals are still stored per exchange.
        dedupe_key = (
            signal.symbol,
            signal.timeframe,
            signal.candle_ts,
            signal.signal,
        )
        if dedupe_key in self._alerted_keys:
            logger.info(
                "Alert already handled for %s %s %s; skipping %s",
                signal.symbol,
                signal.timeframe,
                signal.signal,
                signal.exchange,
            )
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
            self._alerted_keys.add(dedupe_key)
            return True

        chart = None
        try:
            candles = self.storage.get_recent_candles(
                signal.symbol,
                signal.timeframe,
                limit=140,
                exchange=signal.exchange,
                instrument_id=signal.instrument_id,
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

        self._alerted_keys.add(dedupe_key)
        ok, error = self.alerter.send_signal(signal, chart=chart)
        if not ok:
            # Allow the next equivalent market (or the next cycle) to try.
            self._alerted_keys.discard(dedupe_key)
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

    def _market_filters(self) -> MarketFilters:
        s = self.settings
        return MarketFilters(
            exchanges=s.market_exchanges,
            market_types=s.market_types,
            quotes=s.market_quotes,
            min_quote_volume_24h=s.min_quote_volume_24h,
            max_spread_bps=s.max_spread_bps,
            max_markets=s.max_markets,
        )

    def _universe(self) -> List[Market]:
        """Resolve the markets to process for this cycle."""
        s = self.settings
        if s.universe != "dynamic" or s.symbols_explicit:
            markets = [legacy_market(symbol) for symbol in s.symbols]
            self._all_markets = markets + [
                Market(
                    exchange=exchange,
                    market_type="spot",
                    instrument_id=f"{m.base}-{m.quote}",
                    base=m.base,
                    quote=m.quote,
                )
                for m in markets
                for exchange in ("okx", "coinbase")
            ]
            return markets

        registry = MarketRegistry(
            self.storage,
            self.sync,
            timeout=s.request_timeout,
            ttl_hours=s.registry_ttl_hours,
            exchanges=s.market_exchanges,
        )
        selected = registry.eligible(self._market_filters())
        # Keep every discovered market so a failed venue can fall back to an
        # equivalent base+quote listing without a second discovery call.
        self._all_markets = registry.refresh()
        if not selected:
            logger.warning(
                "Dynamic universe is empty; falling back to the configured symbols"
            )
            fallback = [legacy_market(symbol) for symbol in s.symbols]
            self._all_markets = fallback
            return fallback
        return selected

    def _fallbacks_for(self, market: Market) -> List[Market]:
        """Only same base+quote markets may stand in for each other."""
        return [
            m
            for m in self._all_markets
            if m.exchange != market.exchange
            and m.market_type == market.market_type
            and m.base.upper() == market.base.upper()
            and m.quote.upper() == market.quote.upper()
        ]

    def _process_market(self, market: Market) -> Optional[Signal]:
        settings = self.settings
        timeframe = settings.timeframe
        key = checkpoint_key(market)
        label = f"{market.exchange}:{market.instrument_id}"

        candles = fetch_market_ohlcv(
            market,
            timeframe=timeframe,
            limit=settings.history_limit,
            timeout=settings.request_timeout,
            fallbacks=self._fallbacks_for(market),
            base_url=settings.binance_base_url,
            fallback_url=settings.binance_fallback_url,
        )
        if len(candles) < settings.warmup:
            logger.warning(
                "Skipping %s: only %d closed candles (warmup=%d)",
                label,
                len(candles),
                settings.warmup,
            )
            return None

        # Never generate a signal from a stale or incomplete candle.
        if settings.require_fresh_candle and not candle_is_fresh(candles, timeframe):
            logger.warning(
                "Skipping %s: newest closed candle %s is stale (expected %s)",
                label,
                candles[-1].timestamp if candles else "none",
                latest_closed_timestamp(timeframe),
            )
            return None

        if settings.dry_run:
            logger.info("DRY RUN: would persist %d candles for %s", len(candles), label)
        else:
            checkpoint = self.storage.get_checkpoint(key, timeframe)
            self.storage.upsert_candles(candles)
            # First run backfills history; later runs only sync the recent tail
            # to keep Supabase free-tier write volume low.
            self.sync.sync_candles(candles if checkpoint is None else candles[-10:])

        rows = [candle.to_dict() for candle in candles]
        df = _frame(rows)
        df = add_indicators(df)
        if not indicator_ready(df):
            logger.warning("Indicators not ready for %s yet", label)
            return None

        last, prev = last_two_rows(df)
        candle_ts = int(last["timestamp"])
        self._latest_candle_ts = max(self._latest_candle_ts, candle_ts)
        checkpoint = self.storage.get_checkpoint(key, timeframe)
        if checkpoint is not None and candle_ts <= checkpoint:
            logger.info(
                "No new closed candle for %s %s (last_ts=%s)",
                label,
                timeframe,
                checkpoint,
            )
            return None

        votes = compute_votes(last, prev)
        score = score_votes(votes)
        decision = decide(votes, settings.consensus_mode)
        record = Signal.create(
            symbol=market.symbol,
            timeframe=timeframe,
            candle_ts=candle_ts,
            close=float(last["close"]),
            score=score,
            signal=decision,
            votes=votes,
            consensus_mode=settings.consensus_mode,
            exchange=market.exchange,
            market_type=market.market_type,
            instrument_id=market.instrument_id,
            base=market.base,
            quote=market.quote,
        )

        logger.info(
            "Decision %s %s %s %s score=%+d votes=[%s]",
            record.signal,
            market.symbol,
            label,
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
            self.storage.set_checkpoint(key, timeframe, candle_ts)
            self.sync.sync_checkpoint(key, timeframe, candle_ts)
        return record

    def _process_symbol(self, symbol: str) -> Optional[Signal]:
        """Backward-compatible entry point for a single Binance spot pair."""
        return self._process_market(legacy_market(symbol))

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
        self._alerted_keys.clear()
        self._latest_candle_ts = 0
        markets = self._universe()
        logger.info(
            "Cycle start %s | %d markets | timeframe=%s | mode=%s | dry_run=%s",
            started.isoformat(),
            len(markets),
            self.settings.timeframe,
            self.settings.consensus_mode,
            self.settings.dry_run,
        )

        results: List[Signal] = []
        for market in markets:
            label = f"{market.exchange}:{market.instrument_id}"
            try:
                record = self._process_market(market)
                if record is not None:
                    results.append(record)
            except DataError as exc:
                logger.warning("Data problem for %s: %s", label, exc)
            except Exception:  # noqa: BLE001 - continue with other markets
                logger.exception("Unhandled error processing %s", label)
            # Small pause between markets; keeps public API usage gentle.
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
        "--universe",
        choices=["dynamic", "static"],
        help="dynamic discovery (default) or a fixed --symbols list",
    )
    parser.add_argument(
        "--max-markets",
        type=int,
        help="cap on eligible markets processed per cycle",
    )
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
        updates["symbols_explicit"] = True
        if not args.universe:
            updates["universe"] = "static"
    if args.universe:
        updates["universe"] = args.universe
    if args.max_markets:
        updates["max_markets"] = max(args.max_markets, 1)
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
