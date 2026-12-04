"""Create an Upstash QStash schedule for TradeVidy.

QStash is a retryable HTTP scheduler. It is useful when you want delivery
retries and a dead-letter queue instead of best-effort cron.

Usage:
    set QSTASH_TOKEN=...
    set DISPATCH_URL=https://YOUR_PROJECT_REF.supabase.co/functions/v1/dispatch
    set TRIGGER_TOKEN=...
    python integrations/upstash/schedule_qstash.py

Delete the schedule:
    python integrations/upstash/schedule_qstash.py --delete
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.request
from urllib.parse import quote

QSTASH_API = "https://qstash.upstash.io/v2/schedules"


def request(method: str, url: str, token: str, body: bytes | None = None, headers=None):
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    with urllib.request.urlopen(req, timeout=30) as response:
        return response.status, response.read().decode("utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Create/delete a QStash schedule")
    parser.add_argument("--cron", default="17 * * * *")
    parser.add_argument("--delete", action="store_true")
    args = parser.parse_args()

    token = os.getenv("QSTASH_TOKEN", "").strip()
    destination = os.getenv("DISPATCH_URL", "").strip()
    trigger_token = os.getenv("TRIGGER_TOKEN", "").strip()
    if not token or not destination or not trigger_token:
        print("Set QSTASH_TOKEN, DISPATCH_URL and TRIGGER_TOKEN")
        return 2

    encoded = quote(destination, safe="")

    try:
        if args.delete:
            status, body = request("DELETE", f"{QSTASH_API}/{encoded}", token)
        else:
            payload = json.dumps({"provider": "upstash-qstash"}).encode("utf-8")
            status, body = request(
                "POST",
                f"{QSTASH_API}/{encoded}",
                token,
                body=payload,
                headers={
                    "Content-Type": "application/json",
                    "Upstash-Cron": args.cron,
                    "Upstash-Forward-x-trigger-token": trigger_token,
                },
            )
    except urllib.error.HTTPError as exc:
        print(f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')}")
        return 1

    print(f"HTTP {status}")
    print(body)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
