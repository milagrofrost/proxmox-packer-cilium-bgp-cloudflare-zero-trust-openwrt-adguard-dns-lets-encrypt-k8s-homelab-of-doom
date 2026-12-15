#!/bin/bash
# Daily check that the Pi's app backups really ran. Lives on c30 so a dead Pi still raises an alert.
MAX_H=${MAX_H:-30}; DRY=${DRY:-0}; M=$(mktemp -d /tmp/appsbk.XXXX); problems=""
cleanup(){ mountpoint -q "$M" && umount "$M"; rmdir "$M"; }; trap cleanup EXIT
now=$(date +%s)
check(){ # name, file
  local line; line=$(cat "$2" 2>/dev/null)
  if [ -z "$line" ]; then problems+="$1: no status file"$'\n'; return; fi
  local t=${line%% *}; local age=$(( (now-t)/3600 ))
  case "$line" in *" OK"*) ;; *) problems+="$1: reported failure: $line"$'\n';; esac
  [ "$age" -ge "$MAX_H" ] && problems+="$1: last run was $age hours ago: $line"$'\n'
  echo "$1 age=${age}h $line"
}
if [ -n "$ST_DIR" ]; then D=$ST_DIR
elif timeout 30 mount -t nfs -o vers=4,ro,soft,timeo=100 10.10.101.210:/nfsshare/apps "$M"; then D=$M/_backup-status
else problems+="cannot mount the NFS server to check backups"$'\n'; D=/nonexistent; fi
if [ "$D" != /nonexistent ]; then check nightly-snapshot "$D/nightly"; check database-copies "$D/db-dumps"; check photo-snapshot "$D/photos"; check semaphore-backup "$D/semaphore"; fi
# iCloud logins expire about every 30 days. Add an account once it has signed in.
if [ -z "$ST_DIR" ] && [ "$D" != /nonexistent ]; then
  for a in ${ICLOUD_ACCOUNTS:-matt amanda}; do
    f="$M/icloudpd-$a/DAYS_REMAINING"; left=$(cat "$f" 2>/dev/null); chk=$(stat -c %Y "$f" 2>/dev/null || echo 0); age=$(( (now-chk)/3600 ))
    echo "icloud-$a days-left=${left:-none} checked=${age}h-ago"
    case "$left" in ''|*[!0-9]*) problems+="iCloud $a: no login status found"$'\n';; *) [ "$left" -le 7 ] && problems+="iCloud $a: Apple login expires in $left days. Re-run the icloudpd --auth-only sign-in, or send user auth to its Telegram bot, then restart the pod if needed."$'\n';; esac
    [ "$age" -ge 48 ] && problems+="iCloud $a: pod hasn't updated its login status for $age hours"$'\n'
  done
fi
if [ -n "$problems" ]; then
  echo "PROBLEM:"; echo "$problems"
  [ "$DRY" = 1 ] || printf 'App backups on the NFS server need attention:\n\n%s\nSee /var/log/apps-backup.log on the Pi and /var/log/app-db-dumps.log on k8s-m1.\n' "$problems" | mail -s "App backups need attention (c30 check)" root
  exit 1
fi
echo OK
