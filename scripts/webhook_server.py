"""Tiny HTTP webhook that runs the TradeVidy engine once.

This is the generic "executor endpoint" used by the dispatch Edge Function when
GitHub Actions is unavailable. It can run on any container/VM host:

    Oracle Always Free VM, Cloud Run, Render web service, Fly machine,
    Railway, a Raspberry Pi, ...

It uses only the Python standard library, verifies a shared token, returns
immediately, and refuses overlapping runs.

Usage:
    set TRIGGER_TOKEN=long-random-string
    python scripts/webhook_server.py --port 8080

Endpoints:
    GET  /health   -> process + busy state
    POST /run      -> start one cloud engine run (requires x-trigger-token)
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN_LOCK = threading.Lock()
LAST_RESULT = {"status": "never"}

try:  # Local convenience; cloud hosts inject real environment variables.
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass


def platform_name() -> str:
    return os.getenv("TRADEVIDY_PLATFORM", "webhook").strip() or "webhook"


def engine_command() -> list[str]:
    return [
        sys.executable,
        "-m",
        "tradevidy.engine",
        "--once",
        "--cloud",
        "--platform",
        platform_name(),
    ]


def run_engine() -> None:
    global LAST_RESULT
    try:
        completed = subprocess.run(
            engine_command(),
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=int(os.getenv("TRADEVIDY_RUN_TIMEOUT", "900")),
        )
        tail = (completed.stdout or "")[-4000:]
        err = (completed.stderr or "")[-2000:]
        LAST_RESULT = {
            "status": "success" if completed.returncode == 0 else "failed",
            "returncode": completed.returncode,
            "stdout": tail,
            "stderr": err,
        }
        print(
            f"engine run finished rc={completed.returncode}\n{tail}\n{err}",
            flush=True,
        )
    except Exception as exc:  # noqa: BLE001
        LAST_RESULT = {"status": "failed", "error": str(exc)}
        print(f"engine run crashed: {exc}", flush=True)
    finally:
        RUN_LOCK.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "TradeVidyWebhook/1.0"

    def log_message(self, fmt: str, *args: object) -> None:  # noqa: D401
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.send_header("cache-control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.split("?")[0] not in {"/", "/health"}:
            self._send(404, {"error": "not found"})
            return
        self._send(
            200,
            {
                "ok": True,
                "service": "tradevidy-webhook",
                "platform": platform_name(),
                "busy": RUN_LOCK.locked(),
                "last": LAST_RESULT,
            },
        )

    def do_POST(self) -> None:  # noqa: N802
        if self.path.split("?")[0] not in {"/", "/run", "/trigger"}:
            self._send(404, {"error": "not found"})
            return

        expected = os.getenv("TRIGGER_TOKEN", "")
        supplied = self.headers.get("x-trigger-token", "")
        if not expected or supplied != expected:
            self._send(401, {"error": "unauthorized"})
            return

        if not RUN_LOCK.acquire(blocking=False):
            self._send(429, {"error": "engine already running"})
            return

        threading.Thread(target=run_engine, daemon=True).start()
        self._send(
            202,
            {
                "status": "accepted",
                "platform": platform_name(),
            },
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="TradeVidy webhook executor")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8080")))
    parser.add_argument("--host", default=os.getenv("HOST", "0.0.0.0"))
    args = parser.parse_args()

    if not os.getenv("TRIGGER_TOKEN"):
        print("TRIGGER_TOKEN is required", file=sys.stderr)
        return 2
    if not os.getenv("SUPABASE_URL") or not (
        os.getenv("SUPABASE_SECRET_KEY") or os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    ):
        print("SUPABASE_URL and a secret key are required", file=sys.stderr)
        return 2

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(
        f"TradeVidy webhook listening on {args.host}:{args.port} "
        f"as platform={platform_name()}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
