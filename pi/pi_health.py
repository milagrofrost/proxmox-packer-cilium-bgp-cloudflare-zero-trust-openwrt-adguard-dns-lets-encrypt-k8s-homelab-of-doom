#!/usr/bin/env python3
# Runs on the Pi and writes its health to NFS, where the report on c30 reads it.
import json, os, re, subprocess, time

OUT = "/nfsshare/apps/_backup-status/pi-health.json"


def run(*a, timeout=60):
    try:
        return subprocess.run(a, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""


def smart(dev):
    out = run("smartctl", "-d", "sat", "-H", "-A", "-l", "selftest", dev)
    r = {"health": "unknown", "bad": 0, "selftest": "", "temp": None}
    m = re.search(r"self-assessment test result:\s*(\S+)", out)
    if m:
        r["health"] = m.group(1)
    for line in out.splitlines():
        a = line.split()
        if len(a) >= 10 and a[0] in ("5", "197", "198") and a[9].isdigit():
            r["bad"] += int(a[9])
        if len(a) >= 10 and a[0] == "194" and a[9].isdigit():
            r["temp"] = int(a[9])
    m = re.search(r"^# ?1\s+(.*)$", out, re.M)
    if m:
        r["selftest"] = re.sub(r"\s{2,}", " ", m.group(1))[:70]
    return r


d = {"time": int(time.time()), "boot": open("/proc/sys/kernel/random/boot_id").read().strip(), "mounts": {}, "used": {}, "smart": {}}
for path in ("/nfsshare", "/usbdrive", "/"):
    d["mounts"][path] = os.path.ismount(path)
    if d["mounts"][path]:
        st = os.statvfs(path)
        d["used"][path] = round(100 * (1 - st.f_bavail / max(1, st.f_blocks)), 1)
for line in run("lsblk", "-dno", "NAME,TYPE").splitlines():
    p = line.split()
    if len(p) == 2 and p[1] == "disk" and p[0].startswith("sd"):
        d["smart"][p[0]] = smart("/dev/" + p[0])
m = re.search(r"throttled=(\S+)", run("vcgencmd", "get_throttled"))
d["throttled"] = m.group(1) if m else None
d["kernel_errors"] = len(re.findall(r"I/O error|EXT4-fs error|Medium Error", run("journalctl", "-k", "-b", "--no-pager", "-q", timeout=90)))
d["updates"] = len([x for x in run("apt", "list", "--upgradable").splitlines() if "/" in x])
# Size of each newest snapshot, so the report can spot a sudden drop.
d["snapshots"] = {}
for name, dest in (("apps", "/usbdrive/apps-nightly"), ("photos-matt", "/usbdrive/photos-nightly/matt"), ("photos-amanda", "/usbdrive/photos-nightly/amanda")):
    latest = os.path.join(dest, "latest")
    if os.path.isdir(latest):
        sizes = [int(x) for x in run("find", os.path.realpath(latest), "-type", "f", "-printf", "%s\n", timeout=300).split()]
        d["snapshots"][name] = {"files": len(sizes), "bytes": sum(sizes)}
tmp = OUT + ".tmp"
json.dump(d, open(tmp, "w"))
os.replace(tmp, OUT)
