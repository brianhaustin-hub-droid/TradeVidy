"""Trigger the Supabase dispatch function from any scheduler or terminal.

Uses only the standard library so it runs on a bare machine, a cron container,
or a free CI runner with no ``pip install`` step.

Usage:
    python scripts/dispatch_once.py
    python scripts/dispatch_once.py --force --provider manual
    python scripts/dispatch_once.py --executor webhook

Environment:
    DISPATCH_URL     https://<ref>.supabase.co/functions/v1/dispatch
    TRIGGER_TOKEN    shared secret configured in the Edge Function
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def main() -> int:
    parser = argparse.ArgumentParser(description="Call the TradeVidy dispatch function")
    parser.add_argument("--provider", default="manual-cli")
    parser.add_argument("--timeframe", default="")
    parser.add_argument("--executor", choices=["auto", "github", "webhook"], default="auto")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    url = os.getenv("DISPATCH_URL", "").strip()
    token = os.getenv("TRIGGER_TOKEN", "").strip()
    if not url or not token:
        print("Set DISPATCH_URL and TRIGGER_TOKEN first.")
        return 2

    body = {
        "provider": args.provider,
        "force": args.force,
        "executor": args.executor,
    }
    if args.timeframe:
        body["timeframe"] = args.timeframe

    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "content-type": "application/json",
            "x-trigger-token": token,
            "user-agent": "tradevidy-dispatch-cli",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = response.read().decode("utf-8")
            print(f"HTTP {response.status}")
            print(payload)
            return 0 if 200 <= response.status < 300 else 1
    except urllib.error.HTTPError as exc:
        print(f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')}")
        return 1
    except urllib.error.URLError as exc:
        print(f"Request failed: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
