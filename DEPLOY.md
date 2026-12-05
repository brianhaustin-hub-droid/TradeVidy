# TradeVidy — go-live checklist (nothing local)

This is the short path from the current repository to a fully online,
multi-platform setup. Detailed docs are in [`README.md`](README.md) and
[`integrations/README.md`](integrations/README.md).

> **One unavoidable manual step:** the Supabase REST API cannot run DDL. You
> must paste [`sql/apply_all.sql`](sql/apply_all.sql) into the Supabase SQL
> Editor once. Everything else can be done from the dashboard/CLI.

---

## 0. What is already implemented in this repo

- `sql/001_init.sql` — candles, signals, alerts, performance, checkpoints.
- `sql/002_cloud.sql` — distributed lock, heartbeat, run audit, dispatch
  claims, provider telemetry, RPC functions.
- `sql/003_pg_cron.sql` — optional Supabase-native scheduler.
- `sql/004_markets.sql` — dynamic market registry, exchange-aware identity,
  `performance_by_market` view (additive; existing rows are preserved).
- `tradevidy.engine --cloud` — Postgres lock + state hydration + heartbeat.
- `supabase/functions/dispatch/` — deduplicating dispatch + executor failover.
- `cloudflare/dispatcher/` — free Cloudflare cron + GitHub fallback.
- `.github/workflows/` — primary, backup, and watchdog GitHub schedules.
- `scripts/webhook_server.py` — generic executor endpoint for any VM/container.
- `Dockerfile` — portable executor image.
- Integrations for Oracle VM, Cloud Run, Lambda, Render, Fly, Railway,
  Google Apps Script, cron-job.org, Upstash QStash, Val Town, Supabase pg_cron.

---

## 1. Apply the schema (required)

Supabase Dashboard → **SQL Editor** → **New query** → paste
[`sql/apply_all.sql`](sql/apply_all.sql) → **Run**.

Verify locally:

```powershell
.\.venv\Scripts\python.exe scripts\cloud_status.py
```

Expected: `Last status: (never)` and no `cloud tables missing` error.
`--check` will fail until the first engine run, which is expected.

Alternative (direct connection):

```powershell
.\.venv\Scripts\python.exe -m pip install "psycopg[binary]"
$env:SUPABASE_DB_URL="postgresql://postgres.<ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres"
.\.venv\Scripts\python.exe scripts\apply_sql.py
```

---

## 2. Push to GitHub

```powershell
git init
git add .
git commit -m "TradeVidy cloud engine + multi-platform failover"
git branch -M main
git remote add origin https://github.com/YOUR_USER/tradevidy.git
git push -u origin main
```

Use a **public** repository for unlimited standard GitHub Actions minutes.

---

## 3. Add GitHub secrets

Repository → **Settings → Secrets and variables → Actions**.

Secrets:

```
SUPABASE_URL
SUPABASE_SECRET_KEY
TELEGRAM_BOT_TOKEN
TELEGRAM_CHAT_ID
```

Optional variables:

```
TRADEVIDY_UNIVERSE=dynamic
TRADEVIDY_MAX_MARKETS=40
TRADEVIDY_QUOTES=USDT,USDC,USD
TRADEVIDY_EXCHANGES=binance,okx,coinbase,bybit,kraken,kucoin,mexc
TRADEVIDY_MIN_QUOTE_VOLUME=1000000
TRADEVIDY_TIMEFRAME=1h
TRADEVIDY_CONSENSUS_MODE=four_of_five
# Pin a static list only if you want discovery disabled:
# TRADEVIDY_SYMBOLS=BTC/USDT,ETH/USDT,SOL/USDT,LINK/USDT,AVAX/USDT
```

Then run **Actions → TradeVidy Engine (primary) → Run workflow** once.
Check `scripts/cloud_status.py` locally: `last_status=success`.

---

## 4. Deploy the dispatch Edge Function

```powershell
npm install -g supabase
supabase login
supabase link --project-ref YOUR_PROJECT_REF
supabase functions deploy dispatch --no-verify-jwt
```

Set secrets (use the token already in your local `.env` as `TRIGGER_TOKEN`):

```powershell
supabase secrets set TRIGGER_TOKEN="PASTE_FROM_DOTENV"
supabase secrets set GITHUB_TOKEN=github_pat_...
supabase secrets set GITHUB_REPO=YOUR_USER/tradevidy
supabase secrets set GITHUB_WORKFLOW=engine.yml
supabase secrets set GITHUB_REF=main
```

The GitHub token needs **Actions: write** on that repository only.

Test:

```powershell
$env:DISPATCH_URL="https://YOUR_PROJECT_REF.supabase.co/functions/v1/dispatch"
$env:TRIGGER_TOKEN="PASTE_FROM_DOTENV"
.\.venv\Scripts\python.exe scripts\dispatch_once.py --force
```

Expected: `HTTP 200`, `status=dispatched`.

---

## 5. Deploy the Cloudflare Worker cron (free)

```powershell
cd cloudflare\dispatcher
npm install
npx wrangler login
npx wrangler secret put DISPATCH_URL
npx wrangler secret put TRIGGER_TOKEN
npx wrangler secret put GITHUB_TOKEN   # optional direct fallback
npx wrangler secret put GITHUB_REPO    # optional direct fallback
npx wrangler deploy
```

The Worker has one cron trigger at `:37`, after GitHub's `:17` primary. The
dispatch function checks the last processed candle, so when the primary already
ran this is a free no-op. If the primary failed or was dropped, the Worker
dispatches a retry.

---

## 6. Add more independent clocks (pick any)

| Platform | Action |
|---|---|
| Supabase pg_cron | Run `sql/003_pg_cron.sql` (replace the project ref, create the Vault secret) |
| Google Apps Script | Paste `integrations/google-apps-script/Code.gs`, run `installHourlyTrigger()` |
| cron-job.org | Follow `integrations/cron-job.org/README.md` |
| Upstash QStash | `python integrations/upstash/schedule_qstash.py` |
| Val Town | Paste `integrations/val-town/tradevidy.ts`, add an hourly interval |
| GCP Cloud Scheduler | See comments in `integrations/cloud-run/deploy.sh` |
| AWS EventBridge | Schedule the Lambda from `integrations/aws/` |

All of them call the same dispatch endpoint. Only one wins per candle; the rest
return `duplicate` or `fresh` and cost nothing.

---

## 7. Add at least one non-GitHub executor (recommended)

This is what makes the setup survive GitHub Actions exhaustion.

### Oracle Always Free VM (cheapest permanent option)

```bash
sudo mkdir -p /opt/tradevidy
# copy the repo to /opt/tradevidy, then create /opt/tradevidy/.env
sudo bash /opt/tradevidy/integrations/oracle-vm/install.sh
```

This installs:

- `tradevidy-engine.timer` — hourly one-shot run.
- `tradevidy-webhook.service` — HTTP endpoint for the dispatch function.

Put the webhook behind HTTPS (Caddy or Cloudflare Tunnel), then add it to the
Edge Function:

```powershell
supabase secrets set EXECUTOR_WEBHOOKS='[{"name":"oracle-vm","url":"https://vm.example.com/run","token":"PASTE_TRIGGER_TOKEN"}]'
```

### Google Cloud Run (free tier)

```bash
export PROJECT_ID=...
export REGION=us-central1
export SUPABASE_URL=...
export SUPABASE_SECRET_KEY=...
export TELEGRAM_BOT_TOKEN=...
export TELEGRAM_CHAT_ID=...
export TRIGGER_TOKEN=...
bash integrations/cloud-run/deploy.sh
```

Add the printed URL to `EXECUTOR_WEBHOOKS`.

---

## 8. Verify the whole chain

```powershell
.\.venv\Scripts\python.exe scripts\cloud_status.py --runs 20
.\.venv\Scripts\python.exe scripts\cloud_status.py --check --max-age-minutes 150
```

What good looks like:

- `Last status: success`
- `Last candle ts` equals the latest closed candle open time.
- One `engine_runs` row per hour, with different `platform` values over time.
- `provider_events` shows `accepted`, `duplicate`, or `fresh`.
- Telegram receives a message only for `LONG`/`SHORT` signals, once.

---

## 9. Failure behaviour

| Failure | What happens |
|---|---|
| GitHub minutes exhausted | other clocks keep firing; webhook executors take over |
| GitHub schedule delayed/dropped | `:07`/`:27`/`:37`/`:47` clocks cover the hour |
| Cloudflare cron missed | GitHub/Supabase/Apps Script still fire |
| Executor crashes mid-run | lock expires after 30 min; next trigger takes over |
| Dispatch endpoint unreachable | Cloudflare Worker calls GitHub API directly |
| Telegram fails | alert marked `failed`, checkpoint withheld, next run retries |
| Supabase paused | nothing runs until the project is unpaused |

Free tiers are best-effort and have no SLA. This design maximises uptime on
free infrastructure; it is not a guarantee for 150k active users or $0 at scale.
