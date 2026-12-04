"""Show TradeVidy cloud health across every scheduler/executor.

Usage:
    python scripts/cloud_status.py
    python scripts/cloud_status.py --check --max-age-minutes 150
    python scripts/cloud_status.py --runs 20

``--check`` exits with code 1 when the last successful run is too old or the
last run failed. Watchdog workflows use that exit code to start a fallback run.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tradevidy.config import Settings  # noqa: E402
from tradevidy.supabase_sync import SupabaseSync  # noqa: E402


def parse_ts(value: object) -> Optional[datetime]:
    if not value or not isinstance(value, str):
        return None
    text = value.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def age_minutes(value: object) -> Optional[float]:
    parsed = parse_ts(value)
    if parsed is None:
        return None
    return (datetime.now(timezone.utc) - parsed).total_seconds() / 60.0


def main() -> int:
    parser = argparse.ArgumentParser(description="TradeVidy cloud status")
    parser.add_argument("--check", action="store_true", help="exit 1 when stale/failed")
    parser.add_argument("--max-age-minutes", type=int, default=150)
    parser.add_argument("--runs", type=int, default=10)
    args = parser.parse_args()

    settings = Settings.from_env()
    sync = SupabaseSync(
        url=settings.supabase_url,
        service_key=settings.supabase_service_key,
        timeout=settings.request_timeout,
    )

    if not sync.enabled:
        print("FAIL Supabase is not configured")
        return 2
    if not sync.cloud_health_check():
        print("FAIL cloud tables missing; run sql/002_cloud.sql")
        return 2

    lock = sync.get_lock_state()
    if not lock:
        print("FAIL engine_lock row missing")
        return 2

    last_run = lock.get("last_run_at")
    last_status = lock.get("last_status")
    minutes = age_minutes(last_run)

    print(f"Platform label : {settings.platform}")
    print(f"Timeframe      : {settings.timeframe}")
    print(f"Last status    : {last_status or '(never)'}")
    print(f"Last run       : {last_run or '(never)'}")
    print(
        "Age            : "
        + (f"{minutes:.1f} minutes" if minutes is not None else "(unknown)")
    )
    print(f"Lock owner     : {lock.get('owner') or '(free)'}")
    print(f"Lock platform  : {lock.get('platform') or '-'}")
    print(f"Locked until   : {lock.get('locked_until') or '-'}")
    print(f"Last candle ts : {lock.get('last_candle_ts') or '-'}")
    if lock.get("last_detail"):
        print(f"Detail         : {lock['last_detail']}")

    runs = sync.get_recent_runs(args.runs)
    if runs:
        print("\nRecent runs")
        for run in runs:
            print(
                "  {started} | {platform:<18} | {status:<7} | signals={signals} | {detail}".format(
                    started=(run.get("started_at") or "")[:19],
                    platform=str(run.get("platform") or "-")[:18],
                    status=str(run.get("status") or "-"),
                    signals=run.get("signals", 0),
                    detail=str(run.get("detail") or ""),
                )
            )

    events = sync.get_recent_provider_events(10)
    if events:
        print("\nRecent provider events")
        for event in events:
            print(
                "  {created} | {provider:<18} | {event:<10} | {status:<10} | {detail}".format(
                    created=(event.get("created_at") or "")[:19],
                    provider=str(event.get("provider") or "-")[:18],
                    event=str(event.get("event") or "-"),
                    status=str(event.get("status") or "-"),
                    detail=str(event.get("detail") or ""),
                )
            )

    if not args.check:
        return 0

    problems = []
    if last_status != "success":
        problems.append(f"last status is {last_status or 'never'}")
    if minutes is None:
        problems.append("no heartbeat timestamp")
    elif minutes > args.max_age_minutes:
        problems.append(f"last run {minutes:.0f}m ago (limit {args.max_age_minutes}m)")

    if problems:
        print("\nSTALE: " + "; ".join(problems))
        return 1
    print("\nOK: engine heartbeat is fresh")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
