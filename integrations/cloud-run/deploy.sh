#!/usr/bin/env bash
# Deploy the TradeVidy webhook executor to Google Cloud Run.
#
# Prerequisites:
#   gcloud auth login
#   gcloud config set project "$PROJECT_ID"
#   Cloud Run, Cloud Build, Artifact Registry APIs enabled
#
# Usage:
#   export PROJECT_ID=my-project
#   export REGION=us-central1
#   export SUPABASE_URL=https://xxxx.supabase.co
#   export SUPABASE_SECRET_KEY=sb_secret_...
#   export TELEGRAM_BOT_TOKEN=...
#   export TELEGRAM_CHAT_ID=...
#   export TRIGGER_TOKEN=long-random-string
#   bash integrations/cloud-run/deploy.sh
#
# Then add the printed URL to the dispatch function's EXECUTOR_WEBHOOKS:
#   [{"name":"cloud-run","url":"https://tradevidy-webhook-xxxx.run.app/run","token":"..."}]
#
# For production, prefer Secret Manager + --set-secrets instead of --set-env-vars.
set -euo pipefail

: "${PROJECT_ID:?set PROJECT_ID}"
: "${REGION:=us-central1}"
: "${SERVICE:=tradevidy-webhook}"

: "${SUPABASE_URL:?set SUPABASE_URL}"
: "${SUPABASE_SECRET_KEY:?set SUPABASE_SECRET_KEY}"
: "${TELEGRAM_BOT_TOKEN:?set TELEGRAM_BOT_TOKEN}"
: "${TELEGRAM_CHAT_ID:?set TELEGRAM_CHAT_ID}"
: "${TRIGGER_TOKEN:?set TRIGGER_TOKEN}"

gcloud run deploy "$SERVICE" \
  --project "$PROJECT_ID" \
  --region "$REGION" \
  --source . \
  --allow-unauthenticated \
  --command python \
  --args "scripts/webhook_server.py,--port,8080" \
  --memory 512Mi \
  --cpu 1 \
  --concurrency 4 \
  --min-instances 0 \
  --max-instances 2 \
  --timeout 900 \
  --set-env-vars "TRADEVIDY_CLOUD=true,TRADEVIDY_DB_PATH=:memory:,TRADEVIDY_PLATFORM=cloud-run,SUPABASE_URL=${SUPABASE_URL},SUPABASE_SECRET_KEY=${SUPABASE_SECRET_KEY},TELEGRAM_BOT_TOKEN=${TELEGRAM_BOT_TOKEN},TELEGRAM_CHAT_ID=${TELEGRAM_CHAT_ID},TRIGGER_TOKEN=${TRIGGER_TOKEN}"

URL="$(gcloud run services describe "$SERVICE" --project "$PROJECT_ID" --region "$REGION" --format 'value(status.url)')"
echo
echo "Webhook executor: $URL/run"
echo "Add it to EXECUTOR_WEBHOOKS with the same TRIGGER_TOKEN."
echo
echo "Optional independent scheduler (calls the Supabase dispatch function):"
echo "gcloud scheduler jobs create http tradevidy-hourly \\"
echo "  --project $PROJECT_ID --location $REGION --schedule '17 * * * *' \\"
echo "  --uri 'https://<ref>.supabase.co/functions/v1/dispatch' \\"
echo "  --http-method POST \\"
echo "  --headers 'x-trigger-token=${TRIGGER_TOKEN},content-type=application/json' \\"
echo "  --message-body '{\"provider\":\"gcp-scheduler\"}'"
