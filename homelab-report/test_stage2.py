#!/usr/bin/env python3
"""Feeds the stage 2 checks faked failures. Changes nothing real and sends nothing."""
import json, os, socket, sys, tempfile, threading, time

state = tempfile.mkdtemp()
os.environ["HOMELAB_STATE"] = state
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import report as R

now = time.time()
fails = 0


def expect(label, *needles, absent=()):
    global fails
    text = "\n".join(f"{r['level']} {r['area']} {r['name']} {r['detail']}" for r in R.results)
    missing = [n for n in needles if n not in text] + [f"should not flag: {n}" for n in absent if n in text]
    print(("PASS " if not missing else "FAIL ") + label + (f"  problems: {missing}" if missing else ""))
    fails += bool(missing)
    R.results.clear()


# Home Assistant
R.check_ha({"ha": {"ok": True, "check": "*** page 12 bad", "newest": now - 3600, "unavailable": 20, "gone": {"Porch": 3.0, "envy": 5.0, "P1S_1": 2.0, "Lamp": 0.3}, "corrupt": 2, "mqtt_errors": 1, "disabled": ["On Air ON"], "setup_failed": ["waze"]}}, {"ha_unavailable": 3})
assert [w for w in ("Porch", "envy", "P1S_1", "Lamp") if "gone for over a day: " + w in repr(R.results)] == ["Porch"], R.results
expect("Home Assistant failures", "integrity check", "written nothing", "recorder errors", "connect to MQTT", "automation disabled: On Air ON", "failed to load: waze", "device gone for over a day: Porch")
R.check_ha({"ha": {"ok": False, "error": "no pod"}}, {})
expect("Home Assistant unreachable", "couldn't read its database")
R.check_ha({"ha": {"ok": True, "check": "ok", "newest": now - 30, "unavailable": 20, "corrupt": 0, "mqtt_errors": 0, "disabled": [], "setup_failed": []}}, {"ha_unavailable": 18})
expect("healthy Home Assistant raises no alarms", absent=["homeassistant"])

# Drift
R.check_drift({"drift": {"repo": True, "files": {"plex.yaml": 4}, "errors": ["x.yaml"]}, "unpinned": ["a: nginx:latest"], "leftovers": ["Gateway default/gateway"]})
expect("drift", "differs from repo: plex.yaml", "couldn't compare x.yaml", "1 apps on moving", "leftover: Gateway default/gateway")
R.check_drift({"drift": {"repo": False, "files": {}, "errors": []}})
expect("repo missing", "couldn't find the repo")

# Router additions
fake = """START=100
LIMIT=100
ARP 10.10.101.210 02:00:00:00:00:01
ARP 10.10.101.249 40:2c
ARP 10.10.101.251 76:77
ARP 10.10.101.252 62:c1
ARP 10.10.101.253 bc:24
OLDBGP k8sm1 start
HOST nfs 10.10.101.210 02:00:00:00:00:02
HOST ok 10.10.101.249 40:2C
ROUTES=47
"""
orig_run = R.run
R.run = lambda *a, **k: (0, fake, "")
R.check_router({})
expect("router drift", "dead BGP peer in its config: k8sm1", "reservation for nfs", absent=["reservation for ok"])
R.run = orig_run

# Empty volumes
vr = tempfile.mkdtemp()
os.makedirs(os.path.join(vr, "apps/full")); open(os.path.join(vr, "apps/full/x"), "w").close(); os.makedirs(os.path.join(vr, "apps/empty"))
R.check_volumes({"volumes": {"a:ok": "/nfsshare/apps/full", "b:bad": "/nfsshare/apps/empty", "c:gone": "/nfsshare/apps/none"}}, vr)
expect("empty volumes", "b:bad has an empty volume", "c:gone's volume folder is missing", absent=["a:ok"])

# Image pull test
R.guest = lambda vm, s, t=120: (0, "FAIL gcr.io/dead/img@sha256:abc\ndone\n", "")
R.check_images({"images": ["gcr.io/dead/img@sha256:abc", "ok@sha256:def"]})
expect("dead image", "can no longer be pulled: gcr.io/dead/img")

# Forecast, from fake daily history
hist = os.path.join(state, "history")
os.makedirs(hist)
for i in range(10):
    t = now - (10 - i) * 86400
    json.dump({"time": t, "metrics": {"kubernetes/k8s-w1 disk": 70 + i * 2, "kubernetes/flat disk": 50, "proxmox/disk slow": 40 + i * 0.5, "ignored": 5}}, open(os.path.join(hist, f"2026-01-{i + 10}.json"), "w"))
R.metrics.clear(); R.expiries.clear()
R.forecast()
expect("disk forecast", "k8s-w1 disk fills in about", absent=["flat disk", "ignored"])
assert any("k8s-w1" in n for _, n in R.expiries), "forecast missing from Coming up"
R.expiries.clear()

# Too little history must stay quiet
for f in os.listdir(hist):
    os.remove(os.path.join(hist, f))
json.dump({"time": now - 86400, "metrics": {"kubernetes/k8s-w1 disk": 10}}, open(os.path.join(hist, "2026-02-01.json"), "w"))
R.metrics["kubernetes/k8s-w1 disk"] = 90.0
R.forecast()
expect("one day of history makes no forecast", absent=["fills in"])
R.metrics.clear()

# Backup proof and snapshot sizes
d = tempfile.mkdtemp()
json.dump({"time": now - 12 * 86400, "sets": {"apps": {"compared": 90, "failures": ["differs from live: a/b.db"]}}, "databases": {"homeassistant": {"ok": False, "detail": "won't open"}}}, open(os.path.join(d, "backup-proof.json"), "w"))
R.check_proof(d, {"snapshots": {"apps": {"files": 100, "bytes": 1000}, "empty": {"files": 0, "bytes": 0}}}, {"snapshots": {"apps": {"files": 41000, "bytes": 90000}}})
expect("backup proof failures", "proof is 12 days old", "proof failed for apps", "differs from live", "copy of homeassistant", "apps snapshot shrank", "empty snapshot is empty")
R.check_proof(tempfile.mkdtemp(), {}, {})
expect("no proof yet", "no backup proof yet")
g = tempfile.mkdtemp()
json.dump({"time": now, "sets": {"apps": {"compared": 90, "failures": []}}, "databases": {"homeassistant": {"ok": True, "detail": "ok"}}}, open(os.path.join(g, "backup-proof.json"), "w"))
R.check_proof(g, {"snapshots": {"apps": {"files": 41100, "bytes": 90500}}}, {"snapshots": {"apps": {"files": 41000, "bytes": 90000}}})
expect("healthy backups raise no alarms", absent=["backups"])

# Muting
R.main.__globals__["sys"].argv = ["x"]
print("  ", end=""); R.manage_known(["x", "--ack", "sdc failed", "--until", "2026-01-01", "--note", "old"])
print("  ", end=""); R.manage_known(["x", "--ack", "w1 disk", "--until", (R.dt.datetime.now() + R.dt.timedelta(days=10)).strftime("%Y-%m-%d"), "--note", "planned"])
print("  ", end=""); rc = R.manage_known(["x", "--ack", "forever", "--until", "2099-01-01"])
assert rc == 2, "a mute must not be allowed to last for years"
print("  ", end=""); rc = R.manage_known(["x", "--ack", "no-date"])
assert rc == 2, "a mute must have a date"
known = json.load(open(os.path.join(state, "known.json")))
known.append({"match": "long gone", "until": "2099-01-01", "note": ""})
json.dump(known, open(os.path.join(state, "known.json"), "w"))
R.add("CRIT", "proxmox", "sdc failed its last self-test")
R.add("WARN", "kubernetes", "k8s-w1 disk is 80% full")
R.add("CRIT", "apps", "real problem")
muted, stale = R.apply_known()
head, text, crit, probs = R.build([], muted, stale)
ok = ("1 known" in head and "2 critical" in head and "1 warnings" not in head and len(probs) == 2
      and "mute expired 2026-01-01" in text and "k8s-w1 disk is 80% full, until" in text and "this mute can go: long gone" in text)
print(("PASS " if ok else "FAIL ") + "mutes hide what they should, and expired ones come back")
if not ok:
    print(text)
fails += not ok
R.results.clear()

# MQTT against a tiny fake broker, then one that never echoes
def broker(echo):
    srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
    def serve():
        c, _ = srv.accept()
        c.recv(256); c.sendall(b"\x20\x02\x00\x00")
        c.recv(256); c.sendall(b"\x90\x03\x00\x01\x00")
        data = c.recv(256)
        if echo:
            c.sendall(data)
        time.sleep(3)
    threading.Thread(target=serve, daemon=True).start()
    return srv.getsockname()[1]

try:
    ok = R.mqtt_roundtrip("127.0.0.1", broker(True), 2)
except Exception as e:
    ok = False; print(e)
print(("PASS " if ok else "FAIL ") + "MQTT round-trip works when the message comes back"); fails += not ok
try:
    R.mqtt_roundtrip("127.0.0.1", broker(False), 1); ok = False
except Exception:
    ok = True
print(("PASS " if ok else "FAIL ") + "MQTT round-trip fails when it doesn't"); fails += not ok

print("FAILED:" if fails else "ALL PASSED", fails or "")
sys.exit(1 if fails else 0)
