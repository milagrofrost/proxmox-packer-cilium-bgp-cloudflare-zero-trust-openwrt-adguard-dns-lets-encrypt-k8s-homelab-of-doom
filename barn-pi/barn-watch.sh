#!/bin/sh
# Gets the barn Pi back on the tailnet by itself. Cron runs this every 5 minutes. While Tailscale is
# offline it counts the runs, and tries something stronger the longer that lasts:
#   15 minutes, then hourly   restart tailscaled
#   2 hours                   restart NetworkManager
#   12 hours                  reboot
# The count is kept in /run, so a reboot clears it and there is at most one reboot every 12 hours.

state="${BARN_WATCH_STATE:-/run/barn-watch.count}"

online() {
    tailscale status --json 2>/dev/null | python3 -c '
import json, sys
s = json.load(sys.stdin)
sys.exit(0 if s.get("BackendState") == "Running" and s.get("Self", {}).get("Online") else 1)
' 2>/dev/null
}

say() { logger -t barn-watch "$1"; }

if online; then
    if [ -f "$state" ]; then
        say "Tailscale is back online"
        rm -f "$state"
    fi
    exit 0
fi

n=$(cat "$state" 2>/dev/null)
n=$((${n:-0} + 1))
echo "$n" > "$state"

if [ "$n" -ge 144 ]; then
    say "offline for 12 hours, rebooting"
    systemctl reboot
elif [ "$n" -eq 24 ]; then
    say "offline for 2 hours, restarting NetworkManager"
    systemctl restart NetworkManager
elif [ $((n % 12)) -eq 3 ]; then
    say "offline, restarting tailscaled"
    systemctl restart tailscaled
fi
