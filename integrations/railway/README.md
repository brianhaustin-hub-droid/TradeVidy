# Railway fallback executor

Railway is usage-based (no permanent free tier), but it is cheap and useful as a
fallback when the free platforms are exhausted or delayed.

## One-shot cron service

1. Push this repository to GitHub.
2. Railway -> **New Project** -> **Deploy from GitHub repo**.
3. Railway detects `railway.toml` and the `Dockerfile`.
4. Add variables:

   ```
   TRADEVIDY_CLOUD=true
   TRADEVIDY_PLATFORM=railway
   TRADEVIDY_DB_PATH=:memory:
   SUPABASE_URL=...
   SUPABASE_SECRET_KEY=...
   TELEGRAM_BOT_TOKEN=...
   TELEGRAM_CHAT_ID=...
   ```

5. Confirm the cron schedule in `railway.toml` (`17 * * * *`).

## Webhook executor instead

Deploy the same repo with start command:

```
python scripts/webhook_server.py --port $PORT
```

and add `TRIGGER_TOKEN`. Then add the public URL to `EXECUTOR_WEBHOOKS` in the
dispatch function.

## Why it helps

Railway runs independently of GitHub Actions and Cloudflare. The Postgres lock
guarantees only one executor processes a candle, so adding it cannot duplicate
Telegram alerts.
