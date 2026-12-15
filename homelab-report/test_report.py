#!/usr/bin/env python3
"""Feeds report.py faked failures and checks each one gets flagged. Changes nothing and sends nothing."""
import json, os, sys, tempfile, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import report as R

now = time.time()
fails = 0


def expect(label, *needles):
    global fails
    text = "\n".join(f"{r['level']} {r['area']} {r['name']} {r['detail']}" for r in R.results)
    missing = [n for n in needles if n not in text]
    print(("PASS " if not missing else "FAIL ") + label + (f"  missing: {missing}" if missing else ""))
    fails += bool(missing)
    R.results.clear()


# Kubernetes
bad = {
    "nodes": [{"name": "k8s-w1", "ready": False, "version": "v1.36.6"}, {"name": "k8s-w2", "ready": True, "version": "v1.35.0"}],
    "kube_proxy": True,
    "pods": [{"pod": "a/crash", "state": "crash", "reason": "CrashLoopBackOff"}, {"pod": "a/stuck", "state": "stuck", "reason": ""}, {"pod": "a/nr", "state": "notready", "reason": "x"}],
    "restarts": {"a/flappy": 9},
    "certs": [{"name": "a/soon", "ready": True, "ts": now + 2 * 86400}, {"name": "a/broken", "ready": False, "ts": None}],
    "kubeadm": {"apiserver": now + 5 * 86400},
    "services": {},
    "velero": {"paused": True, "last_ok": now - 86400, "ok_24h": 1, "failed_24h": 3},
}
R.guest = lambda vm, s, t=120: (0, json.dumps(bad), "") if "COLLECT" in s else (1, "", "agent down")
R.check_kube({"restarts": {"a/flappy": 1}})
expect("kubernetes failures", "node k8s-w1 is not Ready", "different versions", "kube-proxy is installed", "a/crash is crash-looping", "a/stuck stuck", "a/nr not ready", "a/flappy restarted 8", "a/soon expiring", "a/broken not ready", "kubeadm cert (apiserver) expiring", "Velero schedule is paused", "no recent good backup", "3 failed", "can't check k8s-w1")

# Router
fake = """START=100
LIMIT=150
LEASE aa:aa 10.10.101.249 HS110
ARP 10.10.101.249 aa:aa
ARP 10.10.101.210 dc:a6
ARP 10.10.101.252 00:00:00:00:00:00
BGP k8sm1temp Established
BGP k8sw1temp Active
ROUTES=40
"""
R.run = lambda *a, **k: (0, fake, "")
out = R.check_router({"macs": {"10.10.101.249": "40:2c"}})
expect("router failures", "inside the DHCP range 100-249", "leased to HS110", "changed MAC", "k8s-w1 (10.10.101.252) isn't answering", "k8sw1temp is Active")
assert out["routes"] == 40

R.run = lambda *a, **k: (255, "", "Connection refused")
R.check_router({})
expect("router unreachable", "couldn't read the router")

# Status files, Pi and iCloud, using a fake NFS folder
d = tempfile.mkdtemp()
st = os.path.join(d, "_backup-status")
os.makedirs(st)
open(os.path.join(st, "nightly"), "w").write(f"{int(now - 40 * 3600)} old OK latest=x\n")
open(os.path.join(st, "db-dumps"), "w").write(f"{int(now)} now FAIL homeassistant\n")
open(os.path.join(st, "semaphore"), "w").write(f"{int(now)} now FAIL /usbdrive is not mounted\n")
os.makedirs(os.path.join(d, "icloudpd-matt"))
open(os.path.join(d, "icloudpd-matt", "DAYS_REMAINING"), "w").write("2\n")
json.dump({"time": now - 40 * 3600, "boot": "b", "mounts": {"/usbdrive": False, "/nfsshare": True}, "used": {"/nfsshare": 97},
           "smart": {"sda": {"health": "FAILED!", "bad": 8, "temp": 65, "selftest": "Completed: read failure"}},
           "throttled": "0x50005", "kernel_errors": 5, "updates": 99}, open(os.path.join(st, "pi-health.json"), "w"))
R.tempfile.mkdtemp = lambda prefix="": d
R.run = lambda *a, **k: (0, "", "")
R.check_nfs({"pi_errors": 1, "pi_boot": "b"})
expect("backup, iCloud and Pi failures", "app snapshot is 40h old", "database copies reported failure", "photo snapshot has no status", "Semaphore backup reported failure", "matt's Apple login has 2 days", "no login status for amanda",
       "Pi health file is 40h old", "/usbdrive is not mounted", "Pi /nfsshare is 97% full", "Pi sda SMART FAILED", "Pi sda has 8 bad", "Pi sda failed its last self-test", "running hot", "throttling", "4 new disk errors", "99 pending updates")

R.run = lambda *a, **k: (32, "", "mount failed")
R.tempfile.mkdtemp = lambda prefix="": tempfile.gettempdir() + "/homelab-test-none"
os.makedirs(R.tempfile.mkdtemp(), exist_ok=True)
R.check_nfs({})
expect("NFS server down", "can't mount the NFS server")

# Apps
R.probe = lambda t: {"1.1.1.1:80": 0, "1.1.1.2:80": 503, "1.1.1.3:80": 200, "1.1.1.5:80": 0}.get(t, 0)
R.time.sleep = lambda s: None
R.check_apps({"1.1.1.1:80": "a/dead", "1.1.1.2:80": "a/err", "1.1.1.3:80": "a/ok", "1.1.1.5:80": "a/closed-before", "1.1.1.6:80": "a/new"},
             {"apps": {"1.1.1.1:80": 200, "1.1.1.2:80": 302, "1.1.1.3:80": 200, "1.1.1.4:80": 200, "1.1.1.5:80": 0}})
expect("app failures", "a/dead (1.1.1.1:80) is down", "a/err (1.1.1.2:80) is down", "1.1.1.4:80 no longer exists", "1 new services")
assert not any("a/ok" in r["name"] or "closed-before" in r["name"] for r in R.results)

# A healthy cluster flags nothing
good = dict(bad, nodes=[{"name": "k8s-w1", "ready": True, "version": "v1"}], kube_proxy=False, pods=[], restarts={"a/flappy": 1}, certs=[{"name": "a/ok", "ready": True, "ts": now + 60 * 86400}],
            kubeadm={"apiserver": now + 300 * 86400}, velero={"paused": False, "last_ok": now - 1800, "ok_24h": 24, "failed_24h": 0})
R.guest = lambda vm, s, t=120: (0, json.dumps(good), "") if "COLLECT" in s else (0, "/dev/vda 100 5 95 5% /", "")
R.check_kube({"restarts": {"a/flappy": 1}})
print(("PASS " if not R.results else "FAIL ") + "healthy cluster raises no alarms", [r["name"] for r in R.results] or "")
fails += bool(R.results)
print("FAILED:" if fails else "ALL PASSED", fails or "")
sys.exit(1 if fails else 0)
