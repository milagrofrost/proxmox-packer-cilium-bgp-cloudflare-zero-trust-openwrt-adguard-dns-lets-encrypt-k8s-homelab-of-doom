#!/bin/bash
# Make consistent copies of live app databases on NFS, for the Pi's nightly snapshot to pick up.
export KUBECONFIG=/etc/kubernetes/admin.conf
M=/mnt/app-db-dumps; D=$M/_db-dumps; S=$M/_backup-status; fail=""
mkdir -p $M
mount -t nfs -o vers=4 10.10.101.210:/nfsshare/apps $M || { echo "cannot mount NFS"; exit 1; }
trap 'cd /; umount $M' EXIT
mkdir -p $D $S

# Home Assistant (SQLite). Runs inside the pod, because WAL can't be read safely from another NFS client.
if ! kubectl -n homeass exec -i deploy/deploy -- python3 - 2>&1 <<'PY'
import os, sqlite3, sys
os.makedirs("/config/_db-dumps", exist_ok=True)
tmp = "/config/_db-dumps/home-assistant_v2.backup.db.tmp"
out = tmp[:-4]
if os.path.exists(tmp):
    os.remove(tmp)
src = sqlite3.connect("file:/config/home-assistant_v2.db?mode=ro", uri=True, timeout=60)
dst = sqlite3.connect(tmp)
with dst:
    src.backup(dst, pages=2000, sleep=0.05)
ok = dst.execute("PRAGMA quick_check").fetchone()[0]
dst.close(); src.close()
if ok != "ok":
    os.remove(tmp)
    sys.exit("quick_check failed: " + ok)
os.replace(tmp, out)
PY
then fail="$fail homeassistant"; fi

# MyBibliotheca (PostgreSQL). The database lives on k8s-w2's own disk, so this dump is the only copy that leaves the node.
# It only replaces the last good dump once pg_dump has finished and written its end marker.
if ! (
  set -o pipefail
  kubectl -n mybibliotheca exec deploy/postgres -- pg_dump -U bibliotheca --clean --if-exists --no-owner bibliotheca | gzip > $D/mybibliotheca.sql.gz.tmp &&
    gzip -dc $D/mybibliotheca.sql.gz.tmp | tail -n 8 | grep -q 'PostgreSQL database dump complete' &&
    mv $D/mybibliotheca.sql.gz.tmp $D/mybibliotheca.sql.gz
); then
  rm -f $D/mybibliotheca.sql.gz.tmp
  fail="$fail mybibliotheca"
fi

if [ -n "$fail" ]; then st="FAIL$fail"; else st="OK"; fi
echo "$(date +%s) $(date -Is) $st" > $S/db-dumps
echo "$st"
[ -z "$fail" ]
