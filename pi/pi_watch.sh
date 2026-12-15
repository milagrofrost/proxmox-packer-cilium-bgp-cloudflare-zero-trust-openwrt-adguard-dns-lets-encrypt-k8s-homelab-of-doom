#!/bin/bash
# Runs hourly on the Pi. If the report on c30 stops running, nothing there can tell you, so this does.
STAMP=${STAMP:-/nfsshare/apps/_backup-status/homelab-report}
MARK=/var/lib/homelab-watch-alerted
MAX_H=${MAX_H:-26}
CONF=/nfsshare/apps/icloudpd-matt/icloudpd.conf

last=$(cut -d' ' -f1 "$STAMP" 2>/dev/null)
age=$(( ($(date +%s) - ${last:-0}) / 3600 ))
if [ "$age" -lt "$MAX_H" ]; then
  rm -f "$MARK"
  exit 0
fi
# Only remind once a day.
if [ -f "$MARK" ] && [ -z "$(find "$MARK" -mmin +1380)" ]; then exit 0; fi

token=$(sed -n 's/^telegram_token=//p' "$CONF"); chat=$(sed -n 's/^telegram_chat_id=//p' "$CONF")
[ -n "$token" ] && [ -n "$chat" ] || { echo "no Telegram settings"; exit 1; }
text="Homelab report hasn't run in ${age} hours. Check c30 (10.10.101.249)."
[ "${last:-0}" = 0 ] && text="Homelab report has no status file. Check c30 (10.10.101.249)."
if printf 'url = "https://api.telegram.org/bot%s/sendMessage"\n' "$token" | curl -sf -m 20 -o /dev/null -K - --data-urlencode "chat_id=$chat" --data-urlencode "text=$text"; then
  touch "$MARK"; echo "alert sent: $text"
else
  echo "alert FAILED: $text"; exit 1
fi

