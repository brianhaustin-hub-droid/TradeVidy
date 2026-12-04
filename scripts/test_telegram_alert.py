"""Send one clearly-labelled test alert through the TradeVidy alert path.

Usage:
    python scripts/test_telegram_alert.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tradevidy.alerts import TelegramAlerter  # noqa: E402
from tradevidy.config import Settings  # noqa: E402
from tradevidy.models import Signal  # noqa: E402


def main() -> int:
    settings = Settings.from_env()
    if not settings.telegram_enabled:
        print("Telegram is not configured in .env")
        return 1

    signal = Signal.create(
        symbol="TEST/USDT",
        timeframe=settings.timeframe,
        candle_ts=1_796_000_000_000,
        close=123.456,
        score=4,
        signal="LONG",
        votes={"rsi": 1, "stochrsi": 1, "macd": 1, "bollinger": 1, "obv": 0},
        consensus_mode=settings.consensus_mode,
    )
    alerter = TelegramAlerter(
        bot_token=settings.telegram_bot_token,
        chat_id=settings.telegram_chat_id,
        timeout=settings.request_timeout,
    )
    ok, error = alerter.send_signal(signal)
    print(f"sent={ok} error={error}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
