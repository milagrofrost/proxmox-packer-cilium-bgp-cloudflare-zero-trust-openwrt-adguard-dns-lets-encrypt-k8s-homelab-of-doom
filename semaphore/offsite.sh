#!/usr/bin/env bash
# Puts an encrypted copy of one Semaphore backup in a private git repo, so a copy survives the loss
# of this machine. backup.sh runs it after each backup when /etc/semaphore-offsite.conf exists.
#
#   sudo ./offsite.sh /path/to/semaphore-YYYY-MM-DD-HHMM.tar.gz
#
# The archive is encrypted with age to a public key, so this machine can't read what it uploads.
# Keep the private key somewhere else: without it the copy can't be opened. Every commit in the repo
# is one backup. To restore:
#   age -d -i KEY_FILE -o semaphore.tar.gz semaphore.tar.gz.age
#
# The settings file (root only, not in this repo) holds:
#   OFFSITE_REPO          git@github.com:you/your-private-repo.git
#   OFFSITE_RECIPIENT     age1... (the public key)
#   OFFSITE_SSH_KEY       a deploy key with write access to that repo only
#   OFFSITE_KNOWN_HOSTS   a known_hosts file holding the git server's host key
set -euo pipefail

: "${OFFSITE_CONF:=/etc/semaphore-offsite.conf}"
ARCHIVE="${1:?usage: offsite.sh ARCHIVE}"
fail() { echo "FAIL: offsite: $*" >&2; exit 1; }

[ -r "$OFFSITE_CONF" ] || fail "cannot read $OFFSITE_CONF"
# shellcheck disable=SC1090
. "$OFFSITE_CONF"
: "${OFFSITE_REPO:?}" "${OFFSITE_RECIPIENT:?}" "${OFFSITE_SSH_KEY:?}" "${OFFSITE_KNOWN_HOSTS:?}"
[ -r "$ARCHIVE" ] || fail "cannot read $ARCHIVE"
command -v age >/dev/null || fail "age is not installed"
case "$OFFSITE_RECIPIENT" in age1*) ;; *) fail "OFFSITE_RECIPIENT is not an age public key" ;; esac

export GIT_SSH_COMMAND="ssh -i $OFFSITE_SSH_KEY -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=20 -o StrictHostKeyChecking=yes -o UserKnownHostsFile=$OFFSITE_KNOWN_HOSTS"
work=$(mktemp -d /tmp/semaphore-offsite.XXXXXX)
trap 'rm -rf "$work"' EXIT

timeout 120 git clone -q --depth 1 "$OFFSITE_REPO" "$work/repo" || fail "could not clone the backup repo"
age -r "$OFFSITE_RECIPIENT" -o "$work/repo/semaphore.tar.gz.age" "$ARCHIVE" || fail "encryption failed"
cd "$work/repo"
git add semaphore.tar.gz.age
git -c user.name=semaphore-backup -c user.email=semaphore-backup@localhost commit -q -m "$(basename "$ARCHIVE" .tar.gz)"
timeout 120 git push -q origin HEAD || fail "could not push to the backup repo"
echo "OK offsite copy of $(basename "$ARCHIVE") pushed"
