"""Telegram alert delivery."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional, Tuple

import requests

from .models import Signal

logger = logging.getLogger(__name__)

SIGNAL_EMOJI = {"LONG": "🟢", "SHORT": "🔴", "NONE": "⚪"}
VOTE_EMOJI = {1: "🟢", 0: "⚪", -1: "🔴"}
VOTE_LABELS = {
    "rsi": "RSI",
    "stochrsi": "StochRSI",
    "macd": "MACD",
    "bollinger": "Bollinger",
    "obv": "OBV",
}


class TelegramAlerter:
    def __init__(
        self,
        bot_token: str = "",
        chat_id: str = "",
        timeout: int = 20,
        dry_run: bool = False,
    ) -> None:
        self.bot_token = bot_token or ""
        self.chat_id = chat_id or ""
        self.timeout = timeout
        self.dry_run = dry_run

    @property
    def enabled(self) -> bool:
        return bool(self.bot_token and self.chat_id)

    @staticmethod
    def format_signal(signal: Signal) -> str:
        candle_time = datetime.fromtimestamp(
            signal.candle_ts / 1000, tz=timezone.utc
        ).strftime("%Y-%m-%d %H:%M UTC")
        emoji = SIGNAL_EMOJI.get(signal.signal, "⚪")
        votes = "  ".join(
            f"{VOTE_EMOJI.get(int(value), '⚪')} {VOTE_LABELS.get(key, key.title())}"
            for key, value in signal.votes.items()
        )
        return "\n".join(
            [
                f"{emoji} TradeVidy · {signal.signal}",
                f"📊 {signal.symbol} · {signal.exchange.upper()} · {signal.timeframe}",
                "",
                f"🕯 Candle: {candle_time}",
                f"💵 Close: {signal.close:,.6f}",
                f"🎯 Score: {signal.score:+d}/5 · {signal.consensus_mode}",
                "",
                f"📈 Votes: {votes}",
            ]
        )

    def send_signal(
        self, signal: Signal, chart: Optional[bytes] = None
    ) -> Tuple[bool, Optional[str]]:
        if not self.enabled:
            return False, "telegram not configured"
        text = self.format_signal(signal)
        if self.dry_run:
            logger.info("DRY RUN Telegram alert:\n%s", text)
            return True, "dry-run"

        if chart:
            url = f"https://api.telegram.org/bot{self.bot_token}/sendPhoto"
            try:
                response = requests.post(
                    url,
                    data={"chat_id": self.chat_id, "caption": text},
                    files={"photo": ("chart.png", chart, "image/png")},
                    timeout=self.timeout,
                )
                if response.status_code == 200:
                    body = response.json() if response.content else {}
                    if body.get("ok", True):
                        logger.info(
                            "Telegram chart alert sent for %s %s",
                            signal.symbol,
                            signal.signal,
                        )
                        return True, None
                    logger.warning(
                        "Chart alert rejected (%s); falling back to text", str(body)[:200]
                    )
                else:
                    logger.warning(
                        "Chart alert HTTP %s; falling back to text", response.status_code
                    )
            except requests.RequestException as exc:
                logger.warning("Chart alert failed (%s); falling back to text", exc)

        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        try:
            response = requests.post(url, json=payload, timeout=self.timeout)
            if response.status_code == 200:
                body = response.json() if response.content else {}
                if body.get("ok", True):
                    logger.info(
                        "Telegram alert sent for %s %s",
                        signal.symbol,
                        signal.signal,
                    )
                    return True, None
                return False, str(body)[:300]
            return False, f"HTTP {response.status_code}: {response.text[:300]}"
        except requests.RequestException as exc:
            return False, str(exc)
