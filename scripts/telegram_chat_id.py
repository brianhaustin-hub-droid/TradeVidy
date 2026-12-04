"""Discover the Telegram chat ID for the configured TradeVidy bot.

The bot cannot message you until you have started a conversation with it.

Usage:
    python scripts/telegram_chat_id.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

from tradevidy.config import Settings  # noqa: E402


def _safe(text: object) -> str:
    """Avoid Windows console encoding failures from emoji in chat titles."""
    return str(text).encode("ascii", "replace").decode("ascii")


def _get_json(url: str, timeout: int = 20) -> dict:
    response = requests.get(url, timeout=timeout)
    try:
        return response.json()
    except ValueError as exc:
        raise RuntimeError(f"Non-JSON response from Telegram: {response.text[:200]}") from exc


def _extract_chats(updates: list) -> Dict[int, Tuple[str, str]]:
    chats: Dict[int, Tuple[str, str]] = {}
    for update in updates:
        objects = [
            update.get("message"),
            update.get("edited_message"),
            update.get("channel_post"),
            update.get("edited_channel_post"),
            (update.get("callback_query") or {}).get("message"),
        ]
        for obj in objects:
            if not obj:
                continue
            chat = obj.get("chat") or {}
            chat_id = chat.get("id")
            if chat_id is None:
                continue
            title = (
                chat.get("title")
                or chat.get("username")
                or " ".join(
                    part
                    for part in (chat.get("first_name"), chat.get("last_name"))
                    if part
                )
                or "unknown"
            )
            chats[int(chat_id)] = (str(chat.get("type") or "unknown"), title)
    return chats


def _normalize_chat_ref(raw: str) -> str:
    value = raw.strip()
    if value.startswith("https://t.me/"):
        value = value[len("https://t.me/") :]
    elif value.startswith("t.me/"):
        value = value[len("t.me/") :]
    value = value.strip("/").split("/")[0]
    if value and not value.startswith("@") and not value.lstrip("-").isdigit():
        value = f"@{value}"
    return value


def _resolve_chat(base: str, chat_ref: str, timeout: int) -> int:
    ref = _normalize_chat_ref(chat_ref)
    data = _get_json(
        f"{base}/getChat?chat_id={requests.utils.quote(ref, safe='')}",
        timeout,
    )
    if not data.get("ok"):
        print(f"Could not resolve {ref!r}: {data}")
        return 1
    result = data["result"]
    print(f"TELEGRAM_CHAT_ID={result.get('id')}")
    print(f"Type: {result.get('type')}")
    print(
        "Title: "
        + _safe(result.get("title") or result.get("username") or result.get("first_name"))
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Find the Telegram chat ID")
    parser.add_argument(
        "--chat",
        help="public channel username/link or numeric chat ID, e.g. @mychannel",
    )
    args = parser.parse_args()

    settings = Settings.from_env()
    token = settings.telegram_bot_token
    if not token:
        print("TELEGRAM_BOT_TOKEN is empty in .env")
        return 1

    base = f"https://api.telegram.org/bot{token}"
    me = _get_json(f"{base}/getMe", settings.request_timeout)
    if not me.get("ok"):
        print(f"Telegram getMe failed: {me}")
        return 1

    username = me["result"].get("username", "")
    print(f"Bot: @{username}")

    if args.chat:
        return _resolve_chat(base, args.chat, settings.request_timeout)

    webhook = _get_json(f"{base}/getWebhookInfo", settings.request_timeout)
    webhook_url = (webhook.get("result") or {}).get("url")
    if webhook_url:
        print(f"WARNING: this bot has a webhook set: {webhook_url}")
        print("Remove the webhook before relying on getUpdates.\n")

    print(f"Open this link and send /start: https://t.me/{username}\n")

    updates = _get_json(f"{base}/getUpdates", settings.request_timeout)
    if not updates.get("ok"):
        print(f"Telegram getUpdates failed: {updates}")
        return 1

    raw_updates = updates.get("result", [])
    print(f"Pending updates: {len(raw_updates)}")
    if raw_updates:
        print("Update types: " + ", ".join(sorted({key for item in raw_updates for key in item})))

    chats = _extract_chats(raw_updates)
    if not chats:
        print("\nNo chat found yet.")
        print("For a channel:")
        print("  1. Make sure @%s is an administrator with at least Post Messages rights." % username)
        print("  2. Post a NEW message in the channel after adding the bot.")
        print("  3. Run this script again.")
        print("\nIf the channel is public, you can resolve it directly:")
        print("  python scripts/telegram_chat_id.py --chat https://t.me/YOUR_CHANNEL")
        return 0

    print("\nFound chat(s):")
    for chat_id, (chat_type, title) in chats.items():
        print(f"  TELEGRAM_CHAT_ID={chat_id}   # {_safe(chat_type)}: {_safe(title)}")
    print("\nPut the correct chat ID in .env, then run:")
    print("  python scripts/check_setup.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
