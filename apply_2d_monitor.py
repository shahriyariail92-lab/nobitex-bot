#!/usr/bin/env python3
"""apply_2d_monitor.py — Phase 2D-Monitor: local healthcheck + systemd timer (Bale alerts)"""
import os, subprocess, shutil
from datetime import datetime

BASE = '/root/nobitex-bot'
TS = datetime.now().strftime('%Y%m%d_%H%M%S')

HEALTHCHECK_SH = '''#!/bin/bash
# Healthcheck for Technicalist Pro Bot — run by systemd timer
set -u

ENV_FILE="/root/nobitex-bot/.env"
LOG_FILE="/root/nobitex-bot/healthcheck.log"
STATE_DIR="/var/lib/nobitex-healthcheck"
RATE_SECS=600
API="http://127.0.0.1:5000"

mkdir -p "$STATE_DIR"
touch "$LOG_FILE"

if [ -f "$ENV_FILE" ]; then
    BALE_TOKEN=$(grep -E '^BALE_BOT_TOKEN=' "$ENV_FILE" | cut -d= -f2- | tr -d '"' | tr -d "'" | tr -d '\\r')
    BALE_CHAT=$(grep -E '^BALE_CHAT_ID=' "$ENV_FILE" | cut -d= -f2- | tr -d '"' | tr -d "'" | tr -d '\\r')
else
    BALE_TOKEN=""
    BALE_CHAT=""
fi

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >> "$LOG_FILE"; }

send_bale() {
    local msg="$1"
    if [ -z "$BALE_TOKEN" ] || [ -z "$BALE_CHAT" ]; then
        log "BALE not configured — skipping: $msg"
        return
    fi
    local payload
    payload=$(python3 -c "import json,sys; print(json.dumps({'chat_id':sys.argv[1],'text':sys.argv[2]}, ensure_ascii=False))" "$BALE_CHAT" "$msg")
    curl -s -X POST "https://tapi.bale.ai/bot${BALE_TOKEN}/sendMessage" \\
        -H "Content-Type: application/json" \\
        -d "$payload" --max-time 10 >/dev/null 2>&1
    log "Bale sent: $msg"
}

should_alert() {
    local key="$1"
    local f="${STATE_DIR}/last_alert_${key}"
    if [ ! -f "$f" ]; then return 0; fi
    local last; last=$(cat "$f")
    local now; now=$(date +%s)
    if [ $((now - last)) -ge $RATE_SECS ]; then return 0; fi
    return 1
}

alert_once() {
    local key="$1"; local msg="$2"
    if should_alert "$key"; then
        send_bale "$msg"
        date +%s > "${STATE_DIR}/last_alert_${key}"
    fi
}

# 1) Bot active?
if ! systemctl is-active --quiet nobitex-bot; then
    log "Bot inactive — restarting"
    alert_once "bot_down" "🚨 ربات خاموش شد! تلاش برای روشن کردن مجدد..."
    systemctl start nobitex-bot
    sleep 5
    if systemctl is-active --quiet nobitex-bot; then
        alert_once "bot_recovered" "✅ ربات با موفقیت روشن شد"
        rm -f "${STATE_DIR}/last_alert_bot_down"
    else
        alert_once "bot_restart_fail" "❌ تلاش برای روشن کردن ربات ناموفق! بررسی دستی لازم است"
    fi
    exit 0
fi

# 2) API responsive?
HTTP=$(curl -s -o /tmp/hc_status.json -w "%{http_code}" --max-time 8 "${API}/status" 2>/dev/null || echo "000")
if [ "$HTTP" != "200" ]; then
    alert_once "api_down" "⚠️ API /status پاسخ نمی‌دهد (HTTP $HTTP)"
    log "API down: HTTP $HTTP"
    exit 0
fi
rm -f "${STATE_DIR}/last_alert_api_down"

# 3) Stale WS price?
curl -s --max-time 8 "${API}/analytics/attribution" -o /tmp/hc_attr.json 2>/dev/null || true
RESULT=$(python3 -c "
import json
try:
    d = json.load(open('/tmp/hc_attr.json'))
    r = d.get('resilience', {})
    age = int(r.get('price_age_sec', 0))
    stale = bool(r.get('price_is_stale', False))
    print(f'{age}|{int(stale)}')
except:
    print('0|0')
" 2>/dev/null)

AGE=$(echo "$RESULT" | cut -d'|' -f1)
STALE=$(echo "$RESULT" | cut -d'|' -f2)

if [ "$STALE" = "1" ] && [ "$AGE" -gt 120 ]; then
    alert_once "ws_stale" "⚠️ قیمت WS کهنه است (${AGE}s) — احتمالاً WebSocket نوبیتکس قطع شده"
    log "WS stale (age=${AGE}s)"
else
    rm -f "${STATE_DIR}/last_alert_ws_stale"
fi

exit 0
'''

SERVICE = '''[Unit]
Description=Technicalist Bot Healthcheck
After=nobitex-bot.service

[Service]
Type=oneshot
ExecStart=/root/nobitex-bot/healthcheck.sh
User=root
'''

TIMER = '''[Unit]
Description=Run healthcheck every 2 minutes

[Timer]
OnBootSec=3min
OnUnitActiveSec=2min
Unit=nobitex-healthcheck.service

[Install]
WantedBy=timers.target
'''


def write_file(path, content, executable=False):
    with open(path, 'w', encoding='utf-8') as f:
        f.write(content)
    if executable:
        os.chmod(path, 0o755)
    print(f"  ✅ {path}")


def main():
    print("🔧 Creating healthcheck.sh ...")
    hc_path = os.path.join(BASE, 'healthcheck.sh')
    if os.path.exists(hc_path):
        print(f"  ⏭️  {hc_path} already exists — updating")
    write_file(hc_path, HEALTHCHECK_SH, executable=True)

    print("🔧 Creating systemd units ...")
    write_file('/etc/systemd/system/nobitex-healthcheck.service', SERVICE)
    write_file('/etc/systemd/system/nobitex-healthcheck.timer', TIMER)

    print("🔄 systemctl daemon-reload ...")
    subprocess.run(['systemctl', 'daemon-reload'], check=False)

    print("🔄 enable --now nobitex-healthcheck.timer ...")
    subprocess.run(['systemctl', 'enable', '--now', 'nobitex-healthcheck.timer'], check=False)

    print("\n📊 Timer status:")
    r = subprocess.run(['systemctl', 'list-timers', '--no-pager'], capture_output=True, text=True)
    for line in r.stdout.splitlines():
        if 'healthcheck' in line or 'NEXT' in line:
            print("  " + line)

    print("\n✅ DONE — Monitor layer A installed")


if __name__ == "__main__":
    main()
