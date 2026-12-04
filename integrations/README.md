# TradeVidy integrations

Every entry below is an **independent clock and/or executor**. The design is
deliberately redundant:

- Any number of them may fire in the same hour.
- `engine_lock` in Postgres lets only one executor run.
- `engine_checkpoints` makes a second run a no-op.
- `alerts (signal_id, channel)` unique constraint prevents duplicate Telegram
  messages even if a run is retried.

## Schedulers (trigger-only)

These cannot run Python, so they call the Supabase `dispatch` Edge Function.

| Platform | Free? | Config |
|---|---|---|
| GitHub Actions schedules | Yes (public unlimited) | `.github/workflows/` |
| Cloudflare Workers Cron | Yes | `cloudflare/dispatcher/` |
| Supabase pg_cron + pg_net | Yes | `sql/003_pg_cron.sql` |
| Google Apps Script | Yes | `integrations/google-apps-script/` |
| cron-job.org | Yes | `integrations/cron-job.org/` |
| Upstash QStash | 1k msgs/day | `integrations/upstash/` |
| Val Town | Yes, limited | `integrations/val-town/` |
| GCP Cloud Scheduler | 3 jobs free | `integrations/cloud-run/deploy.sh` comments |
| AWS EventBridge | Large free tier | `integrations/aws/` |

## Executors (actually run the engine)

| Platform | Free? | Config |
|---|---|---|
| GitHub Actions | Yes | `.github/workflows/engine*.yml` |
| Oracle Always Free VM | Yes | `integrations/oracle-vm/` |
| Google Cloud Run | Free tier | `integrations/cloud-run/` |
| AWS Lambda | Free tier | `integrations/aws/` |
| Render | Cron paid / web free | `render.yaml` |
| Fly.io | Cheap, not free | `fly.toml` |
| Railway | Usage-based | `railway.toml` |
| Any Docker host | Depends | `Dockerfile` |

## The failover chain

```
scheduler(s) ──> dispatch Edge Function
                     │  claim_dispatch(bucket)  (one per candle)
                     ├─ 1. GitHub Actions workflow_dispatch
                     ├─ 2. EXECUTOR_WEBHOOKS[0]  (Cloud Run / Oracle / ...)
                     ├─ 3. EXECUTOR_WEBHOOKS[1]
                     └─ records provider_events
                              │
                              ▼
                    engine (cloud mode)
                     claim_engine_lock()
                     pull_state()
                     run cycle
                     finish_engine_run()
```

## What "free tier exhausted" looks like

| Failure | Effect | Recovery |
|---|---|---|
| GitHub Actions minutes exhausted | `workflow_dispatch` still queues but job fails | Other schedulers keep firing; webhook executors take over |
| GitHub scheduler drops a run | no run at :17 | :27/:37/:47 triggers still fire |
| Cloudflare cron missed | no run from that provider | GitHub/Supabase/Apps Script still fire |
| Supabase project paused | no DB, no lock, no dispatch | Unpause in dashboard; free projects pause after inactivity |
| One executor crashes | lock expires after `TRADEVIDY_LOCK_TTL_SECONDS` | next trigger takes over |
| Telegram API fails | alert row marked `failed`, checkpoint withheld | next run retries the same signal |

## Honest limits

- Free tiers are best-effort, not SLAs.
- 150k active users will not stay on $0. The redundancy plan keeps the MVP
  alive on free tiers; it is not a guarantee for scale.
- Supabase Free pauses after inactivity. The hourly heartbeat usually prevents
  that, but a long total outage still pauses the project.
