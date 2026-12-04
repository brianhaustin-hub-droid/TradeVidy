#!/usr/bin/env bash
# Install TradeVidy on an Oracle Always Free VM (Ubuntu 22.04/24.04).
#
#   sudo bash integrations/oracle-vm/install.sh
#
# Assumes the repository is at /opt/tradevidy and .env already exists there
# with SUPABASE_URL, SUPABASE_SECRET_KEY, TELEGRAM_*, TRIGGER_TOKEN.
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/tradevidy}"
SERVICE_USER="${SERVICE_USER:-tradevidy}"

if [[ ! -f "$APP_DIR/.env" ]]; then
  echo "Missing $APP_DIR/.env - create it before installing." >&2
  exit 1
fi

id -u "$SERVICE_USER" >/dev/null 2>&1 || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin "$SERVICE_USER"

apt-get update -y
apt-get install -y python3 python3-venv python3-pip

python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --no-cache-dir -r "$APP_DIR/requirements.txt"

chown -R "$SERVICE_USER:$SERVICE_USER" "$APP_DIR"
chmod 600 "$APP_DIR/.env"

install -m 644 "$APP_DIR/integrations/oracle-vm/tradevidy-engine.service" /etc/systemd/system/
install -m 644 "$APP_DIR/integrations/oracle-vm/tradevidy-engine.timer" /etc/systemd/system/
install -m 644 "$APP_DIR/integrations/oracle-vm/tradevidy-webhook.service" /etc/systemd/system/

systemctl daemon-reload
systemctl enable --now tradevidy-engine.timer
systemctl enable --now tradevidy-webhook.service

echo
echo "Installed."
echo "  Timer : systemctl list-timers tradevidy-engine.timer"
echo "  Logs  : journalctl -u tradevidy-engine.service -n 100 --no-pager"
echo "  Hook  : curl -s localhost:8080/health"
echo
echo "Open port 8080 only if you use the webhook executor, and put it behind"
echo "HTTPS (Caddy/Cloudflare Tunnel) before adding it to EXECUTOR_WEBHOOKS."
