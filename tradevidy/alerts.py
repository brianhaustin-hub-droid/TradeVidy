"""Telegram alert delivery."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional, Tuple

import requests

from .consensus import format_votes
from .models import Signal

logger = logging.getLogger(__name__)

DISCLAIMER = (
    "Not financial advice. Crypto is volatile and you can lose money. "
    "This is an automated rules-based research signal."
)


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
        return "\n".join(
            [
                f"TradeVidy | {signal.signal}",
                f"{signal.symbol} | {signal.timeframe}",
                f"Closed candle: {candle_time}",
                f"Price: {signal.close:,.6f}",
                f"Score: {signal.score:+d}/5",
                f"Votes: {format_votes(signal.votes)}",
                "",
                DISCLAIMER,
            ]
        )

    def send_signal(self, signal: Signal) -> Tuple[bool, Optional[str]]:
        if not self.enabled:
            return False, "telegram not configured"
        text = self.format_signal(signal)
        if self.dry_run:
            logger.info("DRY RUN Telegram alert:\n%s", text)
            return True, "dry-run"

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
