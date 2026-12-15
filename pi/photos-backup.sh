#!/bin/bash
# Nightly snapshot of iCloud photo downloads to the second drive, one set per account.
ST=/nfsshare/apps/_backup-status/photos
EX=/usr/local/etc/photos-backup.exclude
exec 9>/run/photos-backup.lock
flock -n 9 || { echo "already running"; exit 1; }
status() { echo "$(date +%s) $(date -Is) $1" > $ST; echo "$(date -Is) $1"; }
mountpoint -q /nfsshare || { echo "/nfsshare not mounted"; exit 1; }
mountpoint -q /usbdrive || { status "FAIL backup drive not mounted"; exit 1; }
res=""; bad=0
for a in matt amanda; do
  D=/usbdrive/photos-nightly/$a; mkdir -p "$D"; touch "$D/backup.marker"
  before=$(readlink "$D/latest")
  HOME=/root /usr/local/sbin/rsync_tmbackup.sh --strategy "1:1 30:7 365:30" "/nfsshare/nfsshare/backups/${a}_icloudpd/" "$D/" "$EX"
  rc=$?; latest=$(readlink "$D/latest")
  if [ $rc -eq 0 ] && [ -n "$latest" ] && [ "$latest" != "$before" ]; then res="$res $a=$latest"; else res="$res $a=FAILED(rc=$rc)"; bad=1; fi
done
if [ $bad = 0 ]; then status "OK$res free=$(df -h --output=avail /usbdrive | tail -1 | xargs)"; else status "FAIL$res"; exit 1; fi
