# TradeVidy

Rules-based crypto signal platform: a Python engine that runs in the cloud, a
static trading workstation, and a public track record.

- `tradevidy/` — signal engine, storage, alerts, charts (Python)
- `web/` — browser workstation (React + `openalgo-charts`, static build)
- `docs/` — architecture and decision records

Start with [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) and
[`docs/DECISIONS.md`](docs/DECISIONS.md).

## What is built

- Public OHLCV ingestion from Binance REST with a public-data-mirror fallback.
- Closed-candle only logic (no partial candles / no repaint).
- Indicators:
  - RSI(14)
  - StochRSI(14, 14, 3, 3)
  - MACD(12, 26, 9)
  - Bollinger Bands(20, 2)
  - OBV + OBV MA(20)
- 5-indicator consensus:
  - `four_of_five` (default)
  - `five_of_five`
  - `pairwise_or`
- Local SQLite runtime store (`data/tradevidy.db`).
- Optional Supabase Postgres sync through PostgREST.
- Optional Telegram alert delivery.
- Fixed-horizon performance tracking (research/audit only; no fees or slippage).
- **Cloud mode with multi-platform redundancy**:
  - Supabase-backed distributed lock (`engine_lock`).
  - State hydration from Postgres (`pull_state`) so a fresh runner never
    re-sends an old alert.
  - Heartbeat + audit log (`engine_runs`, `provider_events`).
  - Deduplicated dispatch function for trigger-only platforms.
  - Independent schedulers and executors (GitHub Actions, Cloudflare Workers,
    Supabase pg_cron, Google Apps Script, cron-job.org, QStash, Oracle VM,
    Cloud Run, Lambda, Render, Fly, Railway).
- Unit tests for indicators, consensus, SQLite persistence, and cloud locking.
- **Web workstation** (`web/`):
  - `openalgo-charts` (Apache-2.0) with 113 indicators, drawing tools and replay.
  - Binance → mirror → Coinbase data adapter, no API key.
  - Signal markers and the public performance record read from Supabase.
  - Static build — deployable to Cloudflare Pages with no server.

## What is deliberately not built yet

- Cloudflare Pages deployment of `web/dist`
- The school / lessons site
- Paper-trading broker and order ticket
- Backtesting runner (`vectorbt`)
- Tauri desktop package
- Live trading / order execution
- Bot swarm / Brian orchestrator
- Payments

## Requirements

- Windows 10/11
- **Python 3.11 or newer, 64-bit** (3.12 recommended)
- Internet access for Binance public API and Supabase
- A Supabase account/project (free tier)
- Optional: Telegram account for alerts

> If `python --version` opens the Microsoft Store or says “Python was not found”, Python is not installed on PATH. Install it first:
>
> ```powershell
> winget install -e --id Python.Python.3.12
> ```
>
> During install, tick **Add python.exe to PATH**, then open a new PowerShell window.

## 1. Create the Python environment

```powershell
cd C:\Users\MWAS\Desktop\tradevidy
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Verify:

```powershell
python --version
python -c "import pandas, numpy, requests; print('deps ok')"
```

## 2. Create the Supabase project

1. Go to <https://supabase.com> and create a free project.
2. Wait until the database is ready.
3. Open **SQL Editor** → **New query**.
4. Paste the contents of [`sql/001_init.sql`](sql/001_init.sql) and run it.
5. Paste the contents of [`sql/002_cloud.sql`](sql/002_cloud.sql) and run it.
   This adds the distributed lock, run audit log, dispatch claims, and
   provider telemetry used by every online executor.
6. Optional: run [`sql/003_pg_cron.sql`](sql/003_pg_cron.sql) to add Supabase's
   own scheduler as one more independent clock.
7. Go to **Project Settings → API** and copy:
   - **Project URL**
   - **Secret** key (`sb_secret_...`) — this is the current name for the old
     **service_role** key. Do **not** use the **Publishable** key
     (`sb_publishable_...`, formerly `anon`).

Put them in `.env`:

```powershell
Copy-Item .env.example .env
notepad .env
```

```dotenv
SUPABASE_URL=https://YOUR_PROJECT_REF.supabase.co
SUPABASE_SECRET_KEY=PASTE_SECRET_KEY_HERE
# Legacy name also works:
# SUPABASE_SERVICE_ROLE_KEY=PASTE_SERVICE_ROLE_KEY_HERE
```

**Security:** the service-role key bypasses Row Level Security. Never put it in the frontend, Cloudflare Pages variables, GitHub, screenshots, or chat. Only the local engine uses it. The browser will later use the **anon** key with RLS.

If the local SQLite database already has candles/signals before Supabase is configured, run the one-time backfill:

```powershell
python scripts/backfill_supabase.py
```

## 3. Optional: Telegram alerts

1. Message **@BotFather** on Telegram.
2. Create a bot with `/newbot`; copy the token.
3. Start a chat with your bot and send it any message.
4. Get your chat ID:

```powershell
$token = "PASTE_BOT_TOKEN"
Invoke-RestMethod "https://api.telegram.org/bot$token/getUpdates" | ConvertTo-Json -Depth 5
```

Look for `message.chat.id` in the response. Then set:

```dotenv
TELEGRAM_BOT_TOKEN=123456:ABC...
TELEGRAM_CHAT_ID=123456789
```

If the target is a **channel**, the bot must be an administrator and a new post must be made after adding it. For a public channel, you can resolve the ID directly:

```powershell
python scripts/telegram_chat_id.py --chat https://t.me/YOUR_CHANNEL
```

For a private channel/group, use the `getUpdates` path above; the ID will be negative (channels usually start with `-100`).

Or run the helper:

```powershell
python scripts/telegram_chat_id.py
```

Then test the full alert formatting:

```powershell
python scripts/test_telegram_alert.py
```

If Telegram is not configured, the engine still stores signals and marks alerts as `skipped`.

## 4. Check the setup

```powershell
python scripts/check_setup.py
```

This verifies the Python environment, Binance connectivity, Supabase connectivity, and Telegram bot (without printing secrets).

## 5. Run the engine

One cycle:

```powershell
python -m tradevidy.engine --once
```

Continuous mode (wakes at candle close):

```powershell
python -m tradevidy.engine --loop
```

Dry run (fetch + calculate + log, no database writes or alerts):

```powershell
python -m tradevidy.engine --once --dry-run --log-level DEBUG
```

Useful options:

```powershell
python -m tradevidy.engine --once                      # dynamic universe (default)
python -m tradevidy.engine --once --max-markets 20     # cap a cycle
python -m tradevidy.engine --once --universe static --symbols BTC/USDT,ETH/USDT
python -m tradevidy.engine --once --timeframe 15m
python -m tradevidy.engine --once --consensus-mode five_of_five
python -m tradevidy.engine --once --consensus-mode pairwise_or
```

## 6. Run tests

```powershell
python -m unittest discover -t . -s tests -v
```

## 7. Deploy online (recommended — nothing local)

The production path does not need this PC to stay on.

```text
many schedulers
  (GitHub · Cloudflare · Supabase pg_cron · Apps Script · cron-job.org · QStash)
        │
        ▼
Supabase dispatch Edge Function  ── claim one bucket per candle
        │
        ├─ 1. GitHub Actions workflow_dispatch
        ├─ 2. executor webhook #1 (Cloud Run / Oracle VM / ...)
        └─ 3. executor webhook #2
        │
        ▼
engine in cloud mode
  claim_engine_lock() → pull_state() → run cycle → finish_engine_run()
        │
        ├─ Supabase Postgres (source of truth)
        └─ Telegram Bot API
```

### 7.1 Push the repository to GitHub

The workflows are in `.github/workflows/`:

| Workflow | Schedule | Role |
|---|---|---|
| `engine.yml` | `17 * * * *` | primary executor |
| `engine-backup.yml` | `47 */6 * * *` | independent backup executor |
| `watchdog.yml` | `23 */2 * * *` | checks heartbeat, runs engine if stale |

A **public** repository gets unlimited standard GitHub-hosted runner minutes.
A private repository on GitHub Free gets ~2,000 minutes/month; the schedules
above stay under that.

### 7.2 Add GitHub secrets

**Settings → Secrets and variables → Actions → New repository secret**

```
SUPABASE_URL
SUPABASE_SECRET_KEY
TELEGRAM_BOT_TOKEN
TELEGRAM_CHAT_ID
```

Optional repository **variables** (not secrets):

```
TRADEVIDY_UNIVERSE=dynamic
TRADEVIDY_MAX_MARKETS=40
TRADEVIDY_QUOTES=USDT,USDC,USD
TRADEVIDY_EXCHANGES=binance,okx,coinbase,bybit,kraken,kucoin,mexc
TRADEVIDY_MIN_QUOTE_VOLUME=1000000
TRADEVIDY_TIMEFRAME=1h
TRADEVIDY_CONSENSUS_MODE=four_of_five
# Set this only to pin a static list and disable discovery:
# TRADEVIDY_SYMBOLS=BTC/USDT,ETH/USDT,SOL/USDT,LINK/USDT,AVAX/USDT
```

Never put the service/secret key in a Cloudflare Pages build or frontend.

### 7.3 Deploy the dispatch Edge Function

```powershell
# install the Supabase CLI once
npm install -g supabase

supabase login
supabase link --project-ref YOUR_PROJECT_REF
supabase functions deploy dispatch --no-verify-jwt
```

Set its secrets:

```powershell
supabase secrets set TRIGGER_TOKEN="$(python -c "import secrets;print(secrets.token_urlsafe(48))")"
supabase secrets set GITHUB_TOKEN=github_pat_...
supabase secrets set GITHUB_REPO=your-user/tradevidy
supabase secrets set GITHUB_WORKFLOW=engine.yml
supabase secrets set GITHUB_REF=main
# optional extra executors:
supabase secrets set EXECUTOR_WEBHOOKS='[{"name":"oracle-vm","url":"https://vm.example.com/run","token":"SAME_TOKEN"}]'
```

The GitHub token needs **Actions: write** on the repository only.

Test it:

```powershell
$env:DISPATCH_URL="https://YOUR_PROJECT_REF.supabase.co/functions/v1/dispatch"
$env:TRIGGER_TOKEN="PASTE_TRIGGER_TOKEN"
python scripts/dispatch_once.py --force
```

### 7.4 Add Cloudflare Workers cron

```powershell
cd cloudflare/dispatcher
npm install
npx wrangler login
npx wrangler secret put DISPATCH_URL
npx wrangler secret put TRIGGER_TOKEN
# optional direct-GitHub fallback if the Edge Function is unreachable:
npx wrangler secret put GITHUB_TOKEN
npx wrangler secret put GITHUB_REPO
npx wrangler deploy
```

Free plan: 100k requests/day and 5 cron triggers. This Worker runs one
fallback cron at `:37`; the dispatch function returns `fresh` when GitHub's
`:17` primary already covered the candle, so the normal cost is one request.

### 7.5 Add more independent clocks (optional, all free)

| Platform | Setup |
|---|---|
| Supabase pg_cron | Run `sql/003_pg_cron.sql` |
| Google Apps Script | `integrations/google-apps-script/Code.gs` |
| cron-job.org | `integrations/cron-job.org/README.md` |
| Upstash QStash | `python integrations/upstash/schedule_qstash.py` |
| Val Town | `integrations/val-town/tradevidy.ts` |
| GCP Cloud Scheduler | comments in `integrations/cloud-run/deploy.sh` |
| AWS EventBridge | `integrations/aws/` |

Every one of these hits the same dispatch endpoint. Only one dispatch per
candle bucket wins; the rest return `duplicate` and cost nothing.

### 7.6 Add independent executors (optional)

A trigger-only platform can only dispatch; it cannot run pandas. If GitHub
Actions is exhausted, point `EXECUTOR_WEBHOOKS` at a host that can:

| Host | Free? | Guide |
|---|---|---|
| Oracle Always Free VM | Yes | `integrations/oracle-vm/` |
| Google Cloud Run | Free tier | `integrations/cloud-run/` |
| AWS Lambda | Free tier | `integrations/aws/` |
| Render web service | Free (sleeps) | `render.yaml` |
| Fly.io | Cheap | `fly.toml` |
| Railway | Usage-based | `railway.toml` |
| Any Docker host | Depends | `Dockerfile` |

Each runs `scripts/webhook_server.py` (or a scheduled one-shot). They all use
the same lock, so two executors can never send the same Telegram alert twice.

### 7.7 Verify

```powershell
python scripts/cloud_status.py
python scripts/cloud_status.py --check --max-age-minutes 150
```

Expected: a fresh `last_run_at`, `last_status=success`, and one `engine_runs`
row per hour. `provider_events` shows which scheduler fired and whether the
executor accepted the dispatch.

### 7.8 What happens when a free tier runs out

- GitHub minutes exhausted → other schedulers still fire; webhook executors run.
- A cron is delayed or dropped → the other clocks cover that hour.
- An executor crashes mid-run → the lock expires after
  `TRADEVIDY_LOCK_TTL_SECONDS` and the next trigger takes over.
- Telegram fails → the alert row is `failed`, the checkpoint is withheld, and
  the next run retries the same signal.

Free tiers remain best-effort and have no SLA. Supabase Free pauses projects
after long inactivity; the hourly heartbeat normally prevents that.

## 8. Frontend (deferred)

When we build it:

- Cloudflare Pages hosts the frontend.
- Browser uses **only** the Supabase publishable/anon key.
- RLS protects public reads.
- Service-role operations stay in the online workers / Edge Functions.
- The free tier is a starting point, not a guarantee for 150k active users.

## 9. Local development (optional)

The original local workflow still works for development:

```powershell
python -m tradevidy.engine --once
python -m tradevidy.engine --loop
python -m tradevidy.engine --once --dry-run --log-level DEBUG
```

Cloud mode can also be tested locally against the real Supabase project:

```powershell
python -m tradevidy.engine --once --cloud --platform local-test
```

Do not leave a local scheduler running alongside the online ones; it is safe
because of the lock, but it is unnecessary.

## Data source notes

Primary endpoint:

```text
GET https://api.binance.com/api/v3/klines
    ?symbol=BTCUSDT&interval=1h&limit=500
```

Fallback:

```text
GET https://data-api.binance.vision/api/v3/klines
    ?symbol=BTCUSDT&interval=1h&limit=500
```

No API key is required for public klines. If Binance is unavailable in your region, we can add Kraken/Bybit/Coinbase adapters next.

## Signal logic (current default)

Each indicator votes `+1` (LONG), `-1` (SHORT), or `0` (neutral) on the latest **closed** candle.

`four_of_five`:

```text
score = RSI vote + StochRSI vote + MACD vote + Bollinger vote + OBV vote
LONG  if score >= +4
SHORT if score <= -4
otherwise NONE
```

`pairwise_or`:

```text
LONG  = (RSI_LONG AND MACD_LONG) OR (BOLLINGER_LONG AND OBV_LONG)
SHORT = (RSI_SHORT AND MACD_SHORT) OR (BOLLINGER_SHORT AND OBV_SHORT)
```

Indicator criteria are documented in [`tradevidy/consensus.py`](tradevidy/consensus.py). Thresholds should be backtested before any real-money use.

## Important limitations

- This is **not financial advice**.
- Signals are research output; there is no guarantee of profitability.
- Fixed-horizon performance ignores fees, slippage, funding, liquidity, and position sizing.
- Free tiers have quotas and no SLA.
- Public exchange APIs can rate-limit or change without notice.
- The engine does not execute trades or hold funds.
- Do not expose `SUPABASE_SERVICE_ROLE_KEY` or `TELEGRAM_BOT_TOKEN`.

## Next implementation steps

1. Run `sql/002_cloud.sql` in Supabase (the lock tables are required for cloud mode).
2. Push this repository to GitHub and add the four Actions secrets.
3. Deploy the `dispatch` Edge Function and set `TRIGGER_TOKEN` + `GITHUB_TOKEN`.
4. Enable the three workflows and run `engine.yml` once manually.
5. Deploy the Cloudflare Worker cron.
6. Add at least one independent executor (Oracle VM or Cloud Run) to
   `EXECUTOR_WEBHOOKS`.
7. Confirm `python scripts/cloud_status.py` shows a fresh heartbeat.
8. Then build the frontend on Cloudflare Pages.
