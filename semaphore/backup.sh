#!/usr/bin/env bash
# Nightly backup of Semaphore: a consistent copy of its database, its config and secrets, and the
# Terraform state it uses. One compressed file per run, kept for KEEP_DAYS days.
#
#   sudo DEST=/path/to/backups ./backup.sh --dry-run    check what would be saved, write nothing
#   sudo DEST=/path/to/backups ./backup.sh              take a backup
#
# DEST must NOT be reachable by other machines (for example not an NFS export): the backup contains
# Semaphore's encryption key and the secrets it stores.
#
# Settings (environment variables):
#   DEST           where backups go (required)
#   KEEP_DAYS      how long to keep them (default 30; the newest 3 are always kept)
#   REQUIRE_MOUNT  a mount point that must be mounted, such as a backup drive (optional)
#   STATUS_FILE    if set, one line is written there after each run: "<epoch> <time> OK ..." or "... FAIL ..."
#   DATA_DIR       Semaphore's data (default /var/lib/semaphore)
#   CONF_DIR       Semaphore's config (default /etc/semaphore)
#   OFFSITE_CONF   if this file exists, offsite.sh uploads an encrypted copy (default /etc/semaphore-offsite.conf)
set -euo pipefail

DRY=0; [ "${1:-}" = "--dry-run" ] && DRY=1
: "${DEST:?set DEST to the backup folder}"
: "${OFFSITE_CONF:=/etc/semaphore-offsite.conf}"; : "${OFFSITE_SCRIPT:=/usr/local/sbin/semaphore-offsite.sh}"
: "${KEEP_DAYS:=30}"; : "${DATA_DIR:=/var/lib/semaphore}"; : "${CONF_DIR:=/etc/semaphore}"
STATE_DIR="${DATA_DIR}/tfstate"
DB="${DATA_DIR}/semaphore.sqlite"
NAME="semaphore-$(date +%Y-%m-%d-%H%M).tar.gz"

status() {   # same shape as the other backup status files: "<epoch> <iso time> OK|FAIL <detail>"
  [ "$DRY" -eq 1 ] && return 0
  [ -n "${STATUS_FILE:-}" ] || return 0
  mkdir -p "$(dirname "$STATUS_FILE")"
  echo "$(date +%s) $(date -Is) $1" > "$STATUS_FILE"
  chmod 0644 "$STATUS_FILE"   # one line, no secrets; monitors on other machines read it
}
fail() { echo "FAIL: $*" >&2; status "FAIL $*"; exit 1; }
trap 'fail "unexpected error near line $LINENO"' ERR

[ "$(id -u)" -eq 0 ] || fail "run as root"
command -v sqlite3 >/dev/null || fail "sqlite3 is not installed"
[ -r "$DB" ] || fail "cannot read the database at $DB"
[ -r "${CONF_DIR}/config.json" ] || fail "cannot read ${CONF_DIR}/config.json"
exec 9>/run/semaphore-backup.lock
flock -n 9 || { echo "already running"; exit 1; }
if [ -n "${REQUIRE_MOUNT:-}" ]; then mountpoint -q "$REQUIRE_MOUNT" || fail "$REQUIRE_MOUNT is not mounted"; fi

if [ "$DRY" -eq 1 ]; then WORK=$(mktemp -d /tmp/semaphore-backup.XXXXXX); else
  umask 077; mkdir -p "$DEST"; chmod 0700 "$DEST"; WORK=$(mktemp -d "${DEST}/.work.XXXXXX"); fi
trap 'rm -rf "$WORK"' EXIT
trap 'rm -rf "$WORK"; fail "unexpected error near line $LINENO"' ERR
umask 077

# 1. The database, copied with SQLite's own backup so it is consistent while Semaphore is running.
sqlite3 "$DB" ".backup '${WORK}/semaphore.sqlite'"
[ "$(sqlite3 "${WORK}/semaphore.sqlite" 'PRAGMA integrity_check;')" = "ok" ] || fail "database copy failed its integrity check"

# 2. Config and secrets (config.json holds the key that decrypts everything stored in the database).
cp -a "$CONF_DIR" "${WORK}/etc-semaphore"

# 3. Terraform state, if this machine holds any.
[ -d "$STATE_DIR" ] && cp -a "$STATE_DIR" "${WORK}/tfstate"

if [ "$DRY" -eq 1 ]; then echo "would include:"; else echo "including:"; fi
(cd "$WORK" && find . -type f -printf '  %p (%s bytes)\n' | sort)
if [ "$DRY" -eq 1 ]; then echo "dry run: nothing written to ${DEST}, no status file, nothing pruned"; exit 0; fi

# 4. One archive, then check it is readable and has what a restore needs.
tar czf "${DEST}/${NAME}" -C "$WORK" .
tar tzf "${DEST}/${NAME}" > "${WORK}/list.txt"
for need in ./semaphore.sqlite ./etc-semaphore/config.json; do
  grep -qxF "$need" "${WORK}/list.txt" || fail "archive is missing $need"
done

# 5. Prune old ones, always keeping the newest three.
ls -1t "${DEST}"/semaphore-*.tar.gz | tail -n +4 | while read -r f; do
  if [ -n "$(find "$f" -mtime +"$KEEP_DAYS" -print)" ]; then rm -f "$f"; fi
done

size=$(du -h "${DEST}/${NAME}" | cut -f1); count=$(ls -1 "${DEST}"/semaphore-*.tar.gz | wc -l)
echo "OK ${NAME} ${size}, ${count} kept"

# 6. An encrypted copy off this machine, when it has been set up. A failure here fails the run.
if [ -f "$OFFSITE_CONF" ]; then
  OFFSITE_CONF="$OFFSITE_CONF" "$OFFSITE_SCRIPT" "${DEST}/${NAME}" || fail "offsite upload failed (the local backup ${NAME} is fine)"
fi
status "OK latest=${NAME} size=${size} kept=${count}"
