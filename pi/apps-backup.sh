#!/bin/bash
# Nightly snapshot of app volumes to the second drive. Older sets in /usbdrive/apps and
# /usbdrive/backups are from 2022-2023 and are kept separate so expiry can't touch them.
SRC=/nfsshare/apps/
DEST=/usbdrive/apps-nightly
ST=/nfsshare/apps/_backup-status/nightly
exec 9>/run/apps-backup.lock
flock -n 9 || { echo "already running"; exit 1; }

status() { mkdir -p "$(dirname $ST)"; echo "$(date +%s) $(date -Is) $1" > $ST; echo "$(date -Is) $1"; }

mountpoint -q /nfsshare || { echo "/nfsshare not mounted"; exit 1; }
mountpoint -q /usbdrive || { status "FAIL backup drive not mounted"; exit 1; }
mkdir -p "$DEST"; touch "$DEST/backup.marker"

before=$(readlink "$DEST/latest")
HOME=/root /usr/local/sbin/rsync_tmbackup.sh --strategy "1:1 30:7 365:30" "$SRC" "$DEST/"
rc=$?
latest=$(readlink "$DEST/latest")
if [ $rc -eq 0 ] && [ -n "$latest" ] && [ "$latest" != "$before" ]; then
  status "OK latest=$latest free=$(df -h --output=avail /usbdrive | tail -1 | xargs)"
else
  status "FAIL rc=$rc latest=$latest"
  exit 1
fi
