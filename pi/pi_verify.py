#!/usr/bin/env python3
"""Weekly proof that backups can actually be read. Runs on the Pi. Only writes its own results file.

Picks random files from the newest snapshots and compares them to the live copies, then opens the
database copies. A live file that changed since the snapshot is skipped, not counted as a failure.
"""
import gzip, hashlib, json, os, random, sqlite3, sys, tempfile, shutil, time

OUT = os.environ.get("PROOF_OUT", "/nfsshare/apps/_backup-status/backup-proof.json")
SAMPLE = int(os.environ.get("PROOF_SAMPLE", "100"))
MAX_BYTES = 300 * 1024 * 1024
SETS = json.loads(os.environ.get("PROOF_SETS", "null")) or {
    "apps": ["/usbdrive/apps-nightly", "/nfsshare/apps"],
    "photos-matt": ["/usbdrive/photos-nightly/matt", "/nfsshare/nfsshare/backups/matt_icloudpd"],
    "photos-amanda": ["/usbdrive/photos-nightly/amanda", "/nfsshare/nfsshare/backups/amanda_icloudpd"],
}


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_set(dest, live):
    r = {"snapshot": None, "compared": 0, "changed": 0, "gone": 0, "failures": []}
    latest = os.path.join(dest, "latest")
    if not os.path.isdir(latest):
        r["failures"].append("no latest snapshot")
        return r
    r["snapshot"] = os.readlink(latest)
    root = os.path.realpath(latest)
    files = []
    for d, _, names in os.walk(root):
        files += [os.path.join(d, n) for n in names]
    r["files"] = len(files)
    if not files:
        r["failures"].append("snapshot is empty")
        return r
    for path in random.sample(files, min(SAMPLE, len(files))):
        rel = os.path.relpath(path, root)
        src = os.path.join(live, rel)
        try:
            st = os.lstat(path)
            if os.path.islink(path) or st.st_size > MAX_BYTES:
                continue
            if not os.path.exists(src):
                r["gone"] += 1
                sha(path)
                continue
            ss = os.stat(src)
            if int(ss.st_mtime) != int(st.st_mtime) or ss.st_size != st.st_size:
                r["changed"] += 1
                sha(path)
                continue
            r["compared"] += 1
            if sha(path) != sha(src):
                r["failures"].append(f"differs from live: {rel}"[:120])
        except OSError as e:
            r["failures"].append(f"can't read {rel}: {e.strerror}"[:120])
    if r["compared"] == 0:
        r["failures"].append("no files could be compared")
    return r


def check_ha(root):
    src = os.path.join(root, "homeass/_db-dumps/home-assistant_v2.backup.db")
    if not os.path.exists(src):
        return {"ok": False, "detail": "Home Assistant copy is missing"}
    with tempfile.TemporaryDirectory() as t:
        p = os.path.join(t, "ha.db")
        shutil.copyfile(src, p)
        try:
            c = sqlite3.connect(p)
            res = c.execute("PRAGMA integrity_check").fetchone()[0]
            rows = c.execute("select count(*) from states").fetchone()[0]
            c.close()
        except sqlite3.Error as e:
            return {"ok": False, "detail": f"Home Assistant copy won't open: {e}"[:120]}
    return {"ok": res == "ok" and rows > 0, "detail": f"integrity {res[:40]}, {rows} rows"}


def check_bibliotheca(root):
    # No Postgres on the Pi, so this proves the dump is whole and has tables. The restore itself was tested on the cluster.
    src = os.path.join(root, "_db-dumps/mybibliotheca.sql.gz")
    if not os.path.exists(src):
        return {"ok": False, "detail": "MyBibliotheca dump is missing"}
    tables, tail = 0, b""
    try:
        with gzip.open(src, "rb") as f:
            for line in f:
                tables += line.startswith(b"CREATE TABLE")
                tail = (tail + line)[-400:]
    except (OSError, EOFError) as e:
        return {"ok": False, "detail": f"MyBibliotheca dump won't read: {e}"[:120]}
    done = b"PostgreSQL database dump complete" in tail
    return {"ok": done and tables > 0, "detail": f"{tables} tables, " + ("complete" if done else "cut short")}


d = {"time": int(time.time()), "sets": {name: check_set(*paths) for name, paths in SETS.items()}, "databases": {}}
apps = SETS.get("apps")
if apps and os.path.isdir(os.path.join(apps[0], "latest")):
    d["databases"]["homeassistant"] = check_ha(os.path.realpath(os.path.join(apps[0], "latest")))
    d["databases"]["mybibliotheca"] = check_bibliotheca(os.path.realpath(os.path.join(apps[0], "latest")))
tmp = OUT + ".tmp"
json.dump(d, open(tmp, "w"), indent=1)
os.replace(tmp, OUT)
for name, s in d["sets"].items():
    print(name, {k: v for k, v in s.items()})
print(d["databases"])
