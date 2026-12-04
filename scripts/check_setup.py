"""Quick setup check for TradeVidy.

Usage:
    python scripts/check_setup.py
"""

from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

from tradevidy.config import Settings  # noqa: E402
from tradevidy.data import DataError, fetch_ohlcv, timeframe_ms  # noqa: E402
from tradevidy.supabase_sync import SupabaseSync  # noqa: E402


def _env_value(name: str) -> str:
    return os.getenv(name, "").strip()


def mask(value: str, keep: int = 4) -> str:
    if not value:
        return "(not set)"
    if len(value) <= keep * 2:
        return "*" * len(value)
    return f"{value[:keep]}...{value[-keep:]}"


def describe_key(value: str) -> str:
    if not value:
        return "missing"
    if value.startswith("sb_secret_"):
        return "secret key (server-side, correct)"
    if value.startswith("sb_publishable_"):
        return "publishable key (browser key, WRONG for engine)"
    if value.startswith("eyJ"):
        try:
            payload = value.split(".")[1]
            payload += "=" * (-len(payload) % 4)
            claims = json.loads(base64.urlsafe_b64decode(payload))
            role = claims.get("role", "unknown")
            if role == "service_role":
                return "legacy JWT role=service_role (correct)"
            if role == "anon":
                return "legacy JWT role=anon (WRONG for engine)"
            return f"legacy JWT role={role}"
        except Exception:  # noqa: BLE001
            return "legacy JWT (could not decode)"
    return "unrecognized key format"


def main() -> int:
    print(f"Python: {sys.version.split()[0]}")
    print(f"Executable: {sys.executable}")

    settings = Settings.from_env()
    try:
        timeframe_ms(settings.timeframe)
    except DataError as exc:
        print(f"FAIL timeframe: {exc}")
        return 2

    print(f"Symbols: {', '.join(settings.symbols)}")
    print(f"Timeframe: {settings.timeframe}")
    print(f"Consensus: {settings.consensus_mode}")
    print(f"SQLite: {settings.sqlite_path}")
    print(f"Supabase URL: {settings.supabase_url or '(not set)'}")
    print(
        f"Supabase key: {mask(settings.supabase_service_key)} "
        f"| {describe_key(settings.supabase_service_key)}"
    )
    print(f"Telegram token: {mask(settings.telegram_bot_token)}")
    print(f"Telegram chat: {settings.telegram_chat_id or '(not set)'}")

    print("\nMarket data check...")
    try:
        candles = fetch_ohlcv(
            symbol=settings.symbols[0],
            timeframe=settings.timeframe,
            limit=settings.warmup + 10,
            base_url=settings.binance_base_url,
            fallback_url=settings.binance_fallback_url,
            timeout=settings.request_timeout,
        )
        print(f"OK {settings.symbols[0]}: {len(candles)} closed candles")
        if candles:
            last = candles[-1]
            print(
                f"Latest close: {last.close:,.6f} at "
                f"{last.timestamp} ({last.source})"
            )
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL market data: {exc}")
        return 1

    print("\nSupabase check...")
    sync = SupabaseSync(
        url=settings.supabase_url,
        service_key=settings.supabase_service_key,
        timeout=settings.request_timeout,
    )
    if not sync.enabled:
        print("SKIP Supabase not configured")
    elif sync.health_check():
        print("OK Supabase reachable")
    else:
        print("WARN Supabase configured but not reachable (or schema not installed)")

    print("\nCloud coordination check...")
    if not sync.enabled:
        print("SKIP Supabase not configured")
    elif sync.cloud_health_check():
        print("OK cloud lock tables present (sql/002_cloud.sql applied)")
    else:
        print("WARN run sql/002_cloud.sql (engine_lock missing)")
    print(f"Cloud mode: {'on' if settings.cloud_mode else 'off'}")
    print(f"Platform label: {settings.platform}")
    print(f"Dispatch URL: {mask(_env_value('DISPATCH_URL'))}")
    print(f"Trigger token: {mask(_env_value('TRIGGER_TOKEN'))}")

    print("\nTelegram check...")
    if not settings.telegram_enabled:
        print("SKIP Telegram not configured")
    else:
        try:
            response = requests.get(
                f"https://api.telegram.org/bot{settings.telegram_bot_token}/getMe",
                timeout=settings.request_timeout,
            )
            payload = response.json()
            if payload.get("ok"):
                print(f"OK bot: @{payload['result'].get('username', 'unknown')}")
            else:
                print(f"WARN Telegram response: {payload}")
        except requests.RequestException as exc:
            print(f"WARN Telegram request failed: {exc}")

    print("\nSetup check complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
