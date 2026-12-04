"""Generate a self-contained TradeVidy dashboard snapshot from Supabase.

Usage:
    python scripts/dashboard.py            # writes dashboard.html
    python scripts/dashboard.py --open     # also opens it in the default browser

Reads SUPABASE_URL / SUPABASE_SECRET_KEY from the environment or .env.
The generated file contains data only, never credentials.
"""

from __future__ import annotations

import argparse
import html
import os
import webbrowser
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]

TF_MS = {"1m": 60_000, "5m": 5 * 60_000, "15m": 15 * 60_000, "30m": 30 * 60_000,
         "1h": 60 * 60_000, "4h": 4 * 60 * 60_000, "1d": 24 * 60 * 60_000}


def load_env() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def fmt_ts(ms: int | str | None) -> str:
    if not ms:
        return "–"
    if isinstance(ms, str) and "-" in ms and "T" in ms:
        try:
            return datetime.fromisoformat(ms.replace("Z", "+00:00")).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            return ms[:16]
    return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")


def age_minutes(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        then = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - then).total_seconds() / 60
    except ValueError:
        return None


class Supabase:
    def __init__(self, url: str, key: str) -> None:
        self.url = url.rstrip("/")
        self.headers = {"apikey": key, "Authorization": f"Bearer {key}"}

    def get(self, table: str, params: dict) -> list:
        response = requests.get(
            f"{self.url}/rest/v1/{table}", headers=self.headers, params=params, timeout=20
        )
        response.raise_for_status()
        return response.json()

    def rpc(self, name: str, body: dict) -> object:
        response = requests.post(
            f"{self.url}/rest/v1/rpc/{name}",
            headers={**self.headers, "Content-Type": "application/json"},
            json=body,
            timeout=20,
        )
        response.raise_for_status()
        return response.json()


def signal_class(signal: str) -> str:
    return {"LONG": "long", "SHORT": "short"}.get(signal, "none")


def build(db: Supabase) -> str:
    health = db.rpc("get_engine_health", {}) or {}
    signals = db.get(
        "signals",
        {"select": "symbol,signal,score,close,candle_ts", "order": "candle_ts.desc", "limit": 25},
    )
    alerts = db.get(
        "alerts",
        {"select": "signal_id,status,sent_at", "order": "sent_at.desc", "limit": 12},
    )
    perf = db.get(
        "performance",
        {"select": "signal_id,outcome,return_pct,exit_price,exit_ts", "order": "evaluated_at.desc"},
    )
    signal_by_id = {
        row["id"]: row
        for row in db.get("signals", {"select": "id,symbol,signal", "limit": 1000})
    }

    age = age_minutes(health.get("last_run_at"))
    last_status = health.get("last_status")
    fresh = age is not None and age < 150
    if fresh and last_status == "success":
        status_text, status_cls = "LIVE", "ok"
    elif fresh and last_status == "skipped":
        status_text, status_cls = "LIVE · dry-run", "warn"
    elif age is not None:
        status_text, status_cls = "STALE", "bad"
    else:
        status_text, status_cls = "NO RUNS YET", "warn"

    wins = sum(1 for p in perf if p["outcome"] == "WIN")
    losses = sum(1 for p in perf if p["outcome"] == "LOSS")
    flats = sum(1 for p in perf if p["outcome"] == "FLAT")
    avg = (sum(float(p["return_pct"]) for p in perf) / len(perf)) if perf else 0.0

    latest: dict[str, dict] = {}
    for row in signals:
        latest.setdefault(row["symbol"], row)

    chips = "".join(
        f'<span class="chip {signal_class(row["signal"])}">{html.escape(sym)} '
        f'{html.escape(row["signal"])} <b>{int(row["score"]):+d}</b></span>'
        for sym, row in sorted(latest.items())
    )

    signal_rows = "".join(
        f"<tr><td>{fmt_ts(r['candle_ts'])}</td><td>{html.escape(r['symbol'])}</td>"
        f'<td><span class="tag {signal_class(r["signal"])}">{html.escape(r["signal"])}</span></td>'
        f"<td>{int(r['score']):+d}</td><td>{float(r['close']):,.6g}</td></tr>"
        for r in signals
    )

    alert_rows = ""
    for r in alerts:
        meta = signal_by_id.get(r["signal_id"], {})
        alert_rows += (
            f"<tr><td>{fmt_ts(r.get('sent_at'))}</td>"
            f"<td>{html.escape(meta.get('symbol', '?'))}</td>"
            f'<td><span class="tag {signal_class(meta.get("signal", "NONE"))}">'
            f'{html.escape(meta.get("signal", "?"))}</span></td>'
            f"<td>{html.escape(str(r.get('status') or '–'))}</td></tr>"
        )

    perf_rows = ""
    for p in perf:
        meta = signal_by_id.get(p["signal_id"], {})
        cls = {"WIN": "long", "LOSS": "short", "FLAT": "none"}.get(p["outcome"], "none")
        perf_rows += (
            f"<tr><td>{html.escape(meta.get('symbol', '?'))}</td>"
            f"<td>{html.escape(meta.get('signal', '?'))}</td>"
            f'<td><span class="tag {cls}">{p["outcome"]}</span></td>'
            f"<td>{float(p['return_pct']):+.2f}%</td><td>{float(p['exit_price']):,.6g}</td></tr>"
        )

    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TradeVidy dashboard</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 24px; background: #0b0e14; color: #d7dce5;
         font: 14px/1.5 "Segoe UI", system-ui, sans-serif; }}
  h1 {{ font-size: 22px; margin: 0 0 4px; }}
  h1 span {{ color: #7ee787; }}
  h2 {{ font-size: 14px; text-transform: uppercase; letter-spacing: .08em;
        color: #8b949e; margin: 28px 0 10px; }}
  .muted {{ color: #8b949e; font-size: 12px; }}
  .grid {{ display: grid; gap: 12px; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); }}
  .card {{ background: #12161f; border: 1px solid #21262d; border-radius: 10px; padding: 14px 16px; }}
  .card .label {{ color: #8b949e; font-size: 11px; text-transform: uppercase; letter-spacing: .06em; }}
  .card .value {{ font-size: 20px; font-weight: 600; margin-top: 2px; }}
  .ok {{ color: #7ee787; }} .bad {{ color: #ff7b72; }} .warn {{ color: #e3b341; }}
  .chip {{ display: inline-block; padding: 4px 10px; border-radius: 999px; margin: 2px;
           background: #161b22; border: 1px solid #21262d; }}
  .chip.long, .tag.long {{ color: #7ee787; border-color: #238636; }}
  .chip.short, .tag.short {{ color: #ff7b72; border-color: #da3633; }}
  .chip.none, .tag.none {{ color: #8b949e; }}
  .tag {{ padding: 1px 8px; border-radius: 999px; border: 1px solid #21262d; font-size: 12px; }}
  table {{ width: 100%; border-collapse: collapse; background: #12161f;
           border: 1px solid #21262d; border-radius: 10px; overflow: hidden; }}
  th, td {{ text-align: left; padding: 8px 12px; border-bottom: 1px solid #1c2129; }}
  th {{ color: #8b949e; font-size: 11px; text-transform: uppercase; letter-spacing: .06em; }}
  tr:last-child td {{ border-bottom: none; }}
  .cols {{ display: grid; gap: 16px; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); }}
</style></head><body>
<h1>TradeVidy <span>signal engine</span></h1>
<div class="muted">Generated {generated} · rules-based research signals · not financial advice</div>

<h2>Engine</h2>
<div class="grid">
  <div class="card"><div class="label">Status</div>
    <div class="value {status_cls}">{status_text}</div></div>
  <div class="card"><div class="label">Last run</div>
    <div class="value">{fmt_ts(health.get('last_run_at')) if health.get('last_run_at') else '–'}</div></div>
  <div class="card"><div class="label">Age</div>
    <div class="value">{f'{age:.0f} min' if age is not None else '–'}</div></div>
  <div class="card"><div class="label">Platform</div>
    <div class="value">{html.escape(str(health.get('platform') or '–'))}</div></div>
  <div class="card"><div class="label">Last candle</div>
    <div class="value">{fmt_ts(health.get('last_candle_ts'))}</div></div>
  <div class="card"><div class="label">Last detail</div>
    <div class="value">{html.escape(str(health.get('last_detail') or '–'))}</div></div>
</div>

<h2>Latest signal per pair</h2>
<div>{chips or '<span class="muted">no signals yet</span>'}</div>

<h2>Performance (4-candle horizon)</h2>
<div class="grid">
  <div class="card"><div class="label">Wins</div><div class="value ok">{wins}</div></div>
  <div class="card"><div class="label">Losses</div><div class="value bad">{losses}</div></div>
  <div class="card"><div class="label">Flat</div><div class="value">{flats}</div></div>
  <div class="card"><div class="label">Avg return</div>
    <div class="value {'ok' if avg > 0 else ('bad' if avg < 0 else '')}">{avg:+.2f}%</div></div>
</div>

<div class="cols" style="margin-top:16px">
  <div><h2>Scored signals</h2>
    <table><tr><th>Pair</th><th>Signal</th><th>Outcome</th><th>Return</th><th>Exit</th></tr>
    {perf_rows or '<tr><td colspan="5" class="muted">no scored signals yet</td></tr>'}</table></div>
  <div><h2>Alerts sent</h2>
    <table><tr><th>Time</th><th>Pair</th><th>Signal</th><th>Status</th></tr>
    {alert_rows or '<tr><td colspan="4" class="muted">no alerts yet</td></tr>'}</table></div>
</div>

<h2>Recent signals</h2>
<table><tr><th>Candle</th><th>Pair</th><th>Signal</th><th>Score</th><th>Close</th></tr>
{signal_rows or '<tr><td colspan="5" class="muted">no signals yet</td></tr>'}</table>
</body></html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="TradeVidy dashboard")
    parser.add_argument("--open", action="store_true", help="open in the default browser")
    parser.add_argument("--out", default=str(ROOT / "dashboard.html"))
    args = parser.parse_args()

    load_env()
    url = os.environ.get("SUPABASE_URL", "")
    key = os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not url or not key:
        print("SUPABASE_URL / SUPABASE_SECRET_KEY missing")
        return 1

    page = build(Supabase(url, key))
    out = Path(args.out)
    out.write_text(page, encoding="utf-8")
    print(f"dashboard written to {out}")
    if args.open:
        webbrowser.open(out.as_uri())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
