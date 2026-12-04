# cron-job.org (free external clock)

cron-job.org is a free external scheduler. It cannot run Python, but it can call
the dispatch function, which triggers the real executor.

## Create the job

1. Sign in at https://cron-job.org
2. **Create cronjob**
3. Title: `TradeVidy hourly`
4. URL:

   ```
   https://YOUR_PROJECT_REF.supabase.co/functions/v1/dispatch
   ```

5. Schedule: **Every hour**, minute `27` (avoid :00 and :17/:37).
6. Request method: `POST`
7. Request body:

   ```json
   {"provider":"cron-job-org"}
   ```

8. Enable **Custom headers** and add:

   | Header | Value |
   |---|---|
   | `x-trigger-token` | your `TRIGGER_TOKEN` |
   | `Content-Type` | `application/json` |

9. Enable failure notifications so you know if the endpoint is down.

## Why it helps

cron-job.org runs on its own infrastructure. If GitHub's scheduler is delayed
or Cloudflare's cron misses a run, this still fires. The Supabase lock and
dispatch claim make the extra call a harmless no-op.

## Free tier notes

- 1-minute resolution.
- Limited execution history.
- 30-second timeout.
- Best-effort, like every free scheduler.
