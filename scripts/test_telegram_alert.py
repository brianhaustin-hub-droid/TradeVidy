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
from tradevidy.charts import render_signal_chart  # noqa: E402
from tradevidy.config import Settings  # noqa: E402
from tradevidy.data import fetch_ohlcv  # noqa: E402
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

    chart = None
    try:
        candles = fetch_ohlcv("BTC/USDT", settings.timeframe, limit=140)
        chart = render_signal_chart(
            [
                {
                    "timestamp": candle.timestamp,
                    "open": candle.open,
                    "high": candle.high,
                    "low": candle.low,
                    "close": candle.close,
                    "volume": candle.volume,
                }
                for candle in candles
            ],
            symbol="BTC/USDT chart preview",
            timeframe=settings.timeframe,
            signal="LONG",
            score=4,
        )
        print(f"chart rendered: {len(chart) if chart else 0} bytes")
    except Exception as exc:  # noqa: BLE001 - a text alert is still useful
        print(f"chart skipped: {exc}")

    alerter = TelegramAlerter(
        bot_token=settings.telegram_bot_token,
        chat_id=settings.telegram_chat_id,
        timeout=settings.request_timeout,
    )
    ok, error = alerter.send_signal(signal, chart=chart)
    print(f"sent={ok} error={error}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
