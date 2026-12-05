"""Optional Supabase sync through the PostgREST API.

The service-role key is used only by server-side workers. Never expose it in a
browser, frontend, Cloudflare Pages build, or public repository.

This module also provides the cloud coordination primitives used when the
engine runs on a scheduler (GitHub Actions, Cloud Run, Oracle VM, ...):

    claim_lock()    -> only one executor works per candle
    pull_state()    -> checkpoints/alerts from Postgres, so duplicate runs are no-ops
    finish_run()    -> release lock + write heartbeat/audit row
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

import requests

from .markets import Market
from .models import (
    AlertRecord,
    Candle,
    PerformanceRecord,
    Signal,
    decode_votes,
    utc_now_iso,
)

logger = logging.getLogger(__name__)


class SupabaseSync:
    def __init__(
        self,
        url: str = "",
        service_key: str = "",
        timeout: int = 20,
        batch_size: int = 250,
    ) -> None:
        self.url = (url or "").rstrip("/")
        self.service_key = service_key or ""
        self.timeout = timeout
        self.batch_size = max(batch_size, 1)
        # A deployment that has not run the latest migration should not log the
        # same "table missing" warning for every batch.
        self._missing_tables: set = set()

    @property
    def enabled(self) -> bool:
        return bool(self.url and self.service_key)

    def _headers(self) -> Dict[str, str]:
        return {
            "apikey": self.service_key,
            "Authorization": f"Bearer {self.service_key}",
            "Content-Type": "application/json",
            "Prefer": "resolution=merge-duplicates,return=minimal",
        }

    # ------------------------------------------------------------------
    # Low-level helpers
    # ------------------------------------------------------------------
    def _upsert(
        self,
        table: str,
        rows: Sequence[Dict[str, Any]],
        on_conflict: str,
    ) -> bool:
        if not self.enabled or not rows:
            return True
        if table in self._missing_tables:
            return False

        endpoint = f"{self.url}/rest/v1/{table}"
        try:
            response = requests.post(
                endpoint,
                params={"on_conflict": on_conflict},
                headers=self._headers(),
                json=list(rows),
                timeout=self.timeout,
            )
            if response.status_code not in {200, 201, 204}:
                if response.status_code == 404:
                    self._missing_tables.add(table)
                logger.warning(
                    "Supabase upsert failed for %s (%s): %s",
                    table,
                    response.status_code,
                    response.text[:300],
                )
                return False
            return True
        except requests.RequestException as exc:
            logger.warning("Supabase request failed for %s: %s", table, exc)
            return False

    def _insert(self, table: str, rows: Sequence[Dict[str, Any]]) -> bool:
        if not self.enabled or not rows:
            return True
        if table in self._missing_tables:
            return False
        headers = self._headers()
        headers["Prefer"] = "return=minimal"
        try:
            response = requests.post(
                f"{self.url}/rest/v1/{table}",
                headers=headers,
                json=list(rows),
                timeout=self.timeout,
            )
            if response.status_code not in {200, 201, 204}:
                if response.status_code == 404:
                    self._missing_tables.add(table)
                logger.warning(
                    "Supabase insert failed for %s (%s): %s",
                    table,
                    response.status_code,
                    response.text[:300],
                )
                return False
            return True
        except requests.RequestException as exc:
            logger.warning("Supabase insert failed for %s: %s", table, exc)
            return False

    def _get(
        self,
        table: str,
        params: Dict[str, str],
    ) -> Optional[List[Dict[str, Any]]]:
        if not self.enabled:
            return None
        if table in self._missing_tables:
            return None
        try:
            response = requests.get(
                f"{self.url}/rest/v1/{table}",
                headers=self._headers(),
                params=params,
                timeout=self.timeout,
            )
            if response.status_code not in {200, 206}:
                if response.status_code == 404:
                    self._missing_tables.add(table)
                logger.warning(
                    "Supabase read failed for %s (%s): %s",
                    table,
                    response.status_code,
                    response.text[:300],
                )
                return None
            payload = response.json()
            return payload if isinstance(payload, list) else None
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Supabase read failed for %s: %s", table, exc)
            return None

    def _rpc(self, function: str, payload: Dict[str, Any]) -> Any:
        if not self.enabled:
            return None
        try:
            response = requests.post(
                f"{self.url}/rest/v1/rpc/{function}",
                headers=self._headers(),
                json=payload,
                timeout=self.timeout,
            )
            if response.status_code not in {200, 201, 204}:
                logger.warning(
                    "Supabase RPC %s failed (%s): %s",
                    function,
                    response.status_code,
                    response.text[:300],
                )
                return None
            if response.status_code == 204 or not response.content:
                return True
            try:
                return response.json()
            except ValueError:
                return True
        except requests.RequestException as exc:
            logger.warning("Supabase RPC %s failed: %s", function, exc)
            return None

    # ------------------------------------------------------------------
    # Writes used by the engine
    # ------------------------------------------------------------------
    def sync_candles(self, candles: Sequence[Candle]) -> bool:
        if not self.enabled or not candles:
            return True
        all_ok = True
        rows = [candle.to_dict() for candle in candles]
        for start in range(0, len(rows), self.batch_size):
            batch = rows[start : start + self.batch_size]
            if not self._upsert(
                "candles",
                batch,
                "exchange,market_type,instrument_id,timeframe,timestamp",
            ):
                all_ok = False
        return all_ok

    def sync_signal(self, signal: Signal) -> bool:
        return self._upsert(
            "signals",
            [signal.to_supabase_row()],
            "id",
        )

    def sync_signal_rows(self, rows: Sequence[Dict[str, Any]]) -> bool:
        return self._upsert("signals", rows, "id")

    def sync_alert(self, alert: AlertRecord) -> bool:
        return self._upsert(
            "alerts",
            [alert.to_supabase_row()],
            "id",
        )

    def sync_performance(self, record: PerformanceRecord) -> bool:
        return self._upsert(
            "performance",
            [record.to_supabase_row()],
            "signal_id",
        )

    def sync_markets(self, rows: Sequence[Dict[str, Any]]) -> bool:
        if not rows:
            return True
        all_ok = True
        for start in range(0, len(rows), self.batch_size):
            batch = list(rows[start : start + self.batch_size])
            if not self._upsert("markets", batch, "id"):
                all_ok = False
        return all_ok

    def sync_checkpoint(self, symbol: str, timeframe: str, last_ts: int) -> bool:
        return self._upsert(
            "engine_checkpoints",
            [
                {
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "last_ts": last_ts,
                }
            ],
            "symbol,timeframe",
        )

    # ------------------------------------------------------------------
    # Health
    # ------------------------------------------------------------------
    def health_check(self) -> bool:
        if not self.enabled:
            return False
        try:
            # engine_checkpoints is service-role only, so this verifies the
            # key actually has server-side privileges rather than anon access.
            response = requests.get(
                f"{self.url}/rest/v1/engine_checkpoints",
                headers=self._headers(),
                params={"select": "symbol", "limit": 1},
                timeout=self.timeout,
            )
            return response.status_code in {200, 206}
        except requests.RequestException as exc:
            logger.warning("Supabase health check failed: %s", exc)
            return False

    def cloud_health_check(self) -> bool:
        """True when sql/002_cloud.sql has been applied."""
        rows = self._get(
            "engine_lock",
            {"select": "id", "id": "eq.global", "limit": "1"},
        )
        return rows is not None

    # ------------------------------------------------------------------
    # Cloud coordination
    # ------------------------------------------------------------------
    def claim_lock(self, owner: str, platform: str, ttl_seconds: int = 1800) -> bool:
        result = self._rpc(
            "claim_engine_lock",
            {
                "p_owner": owner,
                "p_platform": platform,
                "p_ttl_seconds": max(int(ttl_seconds), 60),
            },
        )
        return result is True

    def finish_run(
        self,
        owner: str,
        platform: str,
        timeframe: str,
        status: str,
        signals: int = 0,
        detail: str = "",
        candle_ts: Optional[int] = None,
    ) -> bool:
        result = self._rpc(
            "finish_engine_run",
            {
                "p_owner": owner,
                "p_platform": platform,
                "p_timeframe": timeframe,
                "p_status": status,
                "p_signals": int(signals),
                "p_detail": detail[:1000],
                "p_candle_ts": int(candle_ts) if candle_ts else None,
            },
        )
        return result is not None

    def record_provider_event(
        self,
        provider: str,
        event: str,
        status: str,
        bucket: Optional[str] = None,
        detail: Optional[str] = None,
    ) -> bool:
        return self._insert(
            "provider_events",
            [
                {
                    "provider": provider,
                    "event": event,
                    "bucket": bucket,
                    "status": status,
                    "detail": (detail or "")[:1000] or None,
                }
            ],
        )

    def get_lock_state(self) -> Optional[Dict[str, Any]]:
        rows = self._get(
            "engine_lock",
            {"select": "*", "id": "eq.global", "limit": "1"},
        )
        return rows[0] if rows else None

    def get_recent_runs(self, limit: int = 10) -> List[Dict[str, Any]]:
        rows = self._get(
            "engine_runs",
            {
                "select": "platform,status,signals,started_at,finished_at,detail",
                "order": "started_at.desc",
                "limit": str(max(limit, 1)),
            },
        )
        return rows or []

    def get_recent_provider_events(self, limit: int = 20) -> List[Dict[str, Any]]:
        rows = self._get(
            "provider_events",
            {
                "select": "provider,event,status,detail,created_at",
                "order": "created_at.desc",
                "limit": str(max(limit, 1)),
            },
        )
        return rows or []

    def pull_state(self, storage: Any, lookback_hours: int = 168) -> bool:
        """Hydrate the local (often in-memory) store from Postgres.

        Cloud executors start with an empty database on every run. Without this
        pull the engine would not know which candles were already processed and
        would send the same Telegram alert again. Aborting on failure is safer
        than guessing, so callers must treat ``False`` as fatal.
        """
        if not self.enabled:
            return False

        checkpoints = self._get(
            "engine_checkpoints",
            {"select": "symbol,timeframe,last_ts"},
        )
        if checkpoints is None:
            return False
        for row in checkpoints:
            storage.set_checkpoint(
                str(row["symbol"]),
                str(row["timeframe"]),
                int(row["last_ts"]),
            )

        # Market metadata is a cache, not critical state: a missing table (an
        # older deployment) must not abort the cycle.
        market_rows = self._get(
            "markets",
            {
                "select": "*",
                "order": "quote_volume_24h.desc.nullslast",
                "limit": "5000",
            },
        )
        if market_rows:
            try:
                storage.upsert_markets(
                    [Market.from_row(row) for row in market_rows]
                )
            except Exception:  # noqa: BLE001 - discovery can rebuild it
                logger.exception("Could not hydrate the market registry cache")

        lookback_hours = max(int(lookback_hours), 24)
        since_ms = int((time.time() - lookback_hours * 3600) * 1000)
        signals = self._get(
            "signals",
            {
                "select": "*",
                "candle_ts": f"gte.{since_ms}",
                "order": "candle_ts.asc",
                "limit": "5000",
            },
        )
        if signals is None:
            return False
        for row in signals:
            votes = row.get("votes") or {}
            if isinstance(votes, str):
                votes = decode_votes(votes)
            symbol = str(row["symbol"])
            base = str(row.get("base") or "")
            quote = str(row.get("quote") or "")
            if not base or not quote:
                parts = symbol.split("/", 1)
                base = base or (parts[0] if parts else symbol)
                quote = quote or (parts[1] if len(parts) > 1 else "")
            storage.save_signal(
                Signal(
                    id=str(row["id"]),
                    symbol=symbol,
                    timeframe=str(row["timeframe"]),
                    candle_ts=int(row["candle_ts"]),
                    close=float(row["close"]),
                    score=int(row["score"]),
                    signal=str(row["signal"]),
                    votes={str(k): int(v) for k, v in votes.items()},
                    consensus_mode=str(row["consensus_mode"]),
                    exchange=str(row.get("exchange") or "binance"),
                    market_type=str(row.get("market_type") or "spot"),
                    instrument_id=str(
                        row.get("instrument_id") or symbol.replace("/", "")
                    ),
                    base=base,
                    quote=quote,
                    created_at=str(row.get("created_at") or utc_now_iso()),
                )
            )

        since_iso = (
            datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
        ).isoformat()
        alerts = self._get(
            "alerts",
            {
                "select": "id,signal_id,channel,status,error,sent_at,created_at",
                "created_at": f"gte.{since_iso}",
                "limit": "5000",
            },
        )
        if alerts is None:
            return False
        for row in alerts:
            storage.save_alert(
                AlertRecord(
                    id=str(row["id"]),
                    signal_id=str(row["signal_id"]),
                    channel=str(row["channel"]),
                    status=str(row["status"]),
                    error=row.get("error"),
                    sent_at=row.get("sent_at"),
                )
            )
        return True


def log_supabase_status(sync: SupabaseSync) -> None:
    if not sync.enabled:
        logger.info("Supabase sync disabled (SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY unset)")
        return
    if sync.health_check():
        logger.info("Supabase sync enabled and reachable")
    else:
        logger.warning("Supabase sync configured but health check failed")
