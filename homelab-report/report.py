#!/usr/bin/env python3
"""Daily homelab health report. Runs on c30 and only reads, apart from its own status files.

  report.py                    run all checks, save history, send email and Telegram
  report.py --no-send          run all checks and print only
  report.py --update-baseline  accept what's up right now as the new normal

HOMELAB_STATE overrides the state folder, which is how the failure tests work.
"""
import base64, concurrent.futures as cf, datetime as dt, glob, json, os, re, shutil, socket, subprocess, sys, tempfile, time, urllib.request

STATE = os.environ.get("HOMELAB_STATE", "/var/lib/homelab-report")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = "milagrofrost/proxmox-packer-cilium-bgp-cloudflare-zero-trust-openwrt-adguard-dns-lets-encrypt-k8s-homelab-of-doom"
NFS_APPS = "10.10.101.210:/nfsshare/apps"
ROUTER = "root@10.10.101.1"
ROUTER_KEY = "/root/.ssh/homelab-report-router"
KEY_IPS = {"10.10.101.249": "c30", "10.10.101.210": "nfs", "10.10.101.251": "k8s-m1", "10.10.101.252": "k8s-w1", "10.10.101.253": "k8s-w2"}
VMS = {103: "k8s-m1", 101: "k8s-w1", 102: "k8s-w2"}
ICLOUD = ["matt", "amanda"]
now = time.time()
results, metrics, expiries, updates = [], {}, [], []


def add(level, area, name, detail=""):
    results.append({"level": level, "area": area, "name": name, "detail": str(detail)})


def run(cmd, timeout=60, shell=False, stdin=None):
    try:
        r = subprocess.run(cmd, shell=shell, capture_output=True, text=True, timeout=timeout, input=stdin)
        return r.returncode, r.stdout, r.stderr
    except Exception as e:
        return 99, "", str(e)


def load(path, default):
    try:
        return json.load(open(path))
    except Exception:
        return default


def human(hours):
    return f"{hours:.0f}h" if hours < 72 else f"{hours / 24:.0f}d"


def expiry(area, name, when_ts, warn=30, crit=7):
    days = (when_ts - now) / 86400
    expiries.append((days, f"{area}: {name}"))
    if days <= crit:
        add("CRIT", area, f"{name} expiring", f"{days:.0f} days left")
    elif days <= warn:
        add("WARN", area, f"{name} expiring", f"{days:.0f} days left")


def usage(area, name, pct, warn=80, crit=90):
    metrics[f"{area}/{name}"] = pct
    if pct >= crit:
        add("CRIT", area, f"{name} is {pct:.0f}% full")
    elif pct >= warn:
        add("WARN", area, f"{name} is {pct:.0f}% full")


def counter(prev, area, name, pattern, boot):
    """Flag any increase in a kernel log count, allowing for reboots resetting it."""
    _, out, _ = run(["journalctl", "-k", "-b", "--no-pager", "-q"], 90)
    count = len(re.findall(pattern, out))
    metrics[f"{area}/{name}"] = count
    if not prev:
        grew = 0
    elif prev.get("boot") == boot:
        grew = count - prev.get("counters", {}).get(name, count)
    else:
        grew = count
    if grew > 0:
        add("CRIT" if name == "io_errors" else "WARN", area, f"{name} increased by {grew}", f"now {count} since boot")
    return count


# ---------- c30 ----------
def smart_parse(dev):
    rc, out, _ = run(["smartctl", "-H", "-A", "-l", "selftest", dev], 40)
    if "SMART support is" not in out and "Device Model" not in out and "self-assessment" not in out:
        rc, out, _ = run(["smartctl", "-d", "sat", "-H", "-A", "-l", "selftest", dev], 40)
    return smart_eval(out)


def smart_eval(out):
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


def smart_flag(area, dev, s):
    if s["health"] not in ("PASSED", "OK", "unknown"):
        add("CRIT", area, f"{dev} SMART {s['health']}")
    if s["bad"]:
        add("CRIT", area, f"{dev} has {s['bad']} bad or pending sectors")
    if re.search(r"read failure|failure|Fatal", s["selftest"]):
        add("CRIT", area, f"{dev} failed its last self-test", s["selftest"])
    if s["temp"] and s["temp"] >= 60:
        add("WARN", area, f"{dev} running hot at {s['temp']}C")


BACKUP_DIR = "/mnt/pve/pi-backups"


def check_c30(prev):
    a = "proxmox"
    boot = open("/proc/sys/kernel/random/boot_id").read().strip()
    counts = {
        "nic_hangs": counter(prev, a, "nic_hangs", r"Hardware Unit Hang", boot),
        "usb_resets": counter(prev, a, "usb_resets", r"usb \S+: (?:reset|USB disconnect)", boot),
        "io_errors": counter(prev, a, "io_errors", r"I/O error|EXT4-fs error|Medium Error", boot),
    }
    _, out, _ = run(["ethtool", "-k", "eno1"])
    on = re.findall(r"^(tcp-segmentation-offload|generic-segmentation-offload|generic-receive-offload): on", out, re.M)
    if on:
        add("WARN", a, "NIC workaround no longer applied", ", ".join(on))
    _, out, _ = run(["lsblk", "-dno", "NAME,TYPE"])
    for line in out.splitlines():
        p = line.split()
        if len(p) == 2 and p[1] == "disk":
            smart_flag(a, p[0], smart_parse(f"/dev/{p[0]}"))
    _, out, _ = run(["lvs", "--reportformat", "json", "-o", "lv_name,vg_name,data_percent,metadata_percent,lv_attr"])
    for lv in load_json(out).get("report", [{}])[0].get("lv", []):
        if lv.get("lv_attr", "").startswith("t"):
            usage(a, f"thin pool {lv['vg_name']}/{lv['lv_name']}", float(lv["data_percent"] or 0))
            usage(a, f"thin metadata {lv['vg_name']}/{lv['lv_name']}", float(lv["metadata_percent"] or 0))
    st = os.statvfs("/")
    usage(a, "disk /", 100 * (1 - st.f_bavail / max(1, st.f_blocks)))
    # The backups live on the Pi over NFS. A hung mount would freeze anything that touches it, so ask with a timeout first.
    # The drive's free space is already reported under the Pi.
    rc, _, _ = run(["timeout", "15", "mountpoint", "-q", BACKUP_DIR], 20)
    share_ok = rc == 0
    if not share_ok:
        add("CRIT", a, "VM backup share on the Pi is not mounted or not answering", BACKUP_DIR)
    # VM backups
    jobs = open("/etc/pve/jobs.cfg").read() if os.path.exists("/etc/pve/jobs.cfg") else ""
    if not re.search(r"^\s*enabled 1", jobs, re.M):
        add("CRIT", a, "VM backup job is not enabled")
    m = re.search(r"vmid ([\d,]+)", jobs)
    sizes = {}
    for vm in (m.group(1).split(",") if m and share_ok else []):
        files = sorted(glob.glob(f"{BACKUP_DIR}/dump/vzdump-qemu-{vm}-*.zst"), key=os.path.getmtime)
        if not files:
            add("CRIT", a, f"VM {vm} has no backup")
            continue
        age = (now - os.path.getmtime(files[-1])) / 3600
        sizes[vm] = os.path.getsize(files[-1])
        metrics[f"{a}/backup vm{vm} age_h"] = round(age, 1)
        if age > 30:
            add("CRIT", a, f"VM {vm} backup is {human(age)} old")
        old = prev.get("backup_sizes", {}).get(vm)
        if old and sizes[vm] < old * 0.5:
            add("WARN", a, f"VM {vm} backup shrank by over half")
    for vm in VMS:
        _, out, _ = run(["qm", "listsnapshot", str(vm)])
        for name, stamp in re.findall(r"(\S+)\s+(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", out):
            age = (now - dt.datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").timestamp()) / 86400
            if age > 7:
                add("WARN", a, f"VM {vm} snapshot {name} is {age:.0f} days old")
    _, out, _ = run(["systemctl", "--failed", "--no-legend", "--plain"])
    for line in out.splitlines():
        add("WARN", a, f"service failed: {line.split()[0]}")
    # Is alert email actually getting out?
    since = int(prev.get("time", now - 93600))
    _, out, _ = run(f"journalctl -u 'postfix*' --since '@{since}' --no-pager -q", 60, shell=True)
    bounced = len(re.findall(r"status=bounced", out))
    sent = len(re.findall(r"relay=smtp\.gmail\.com.*status=sent", out))
    metrics["mail/bounced"], metrics["mail/sent"] = bounced, sent
    if bounced:
        add("CRIT", "mail", f"{bounced} emails bounced since the last report", "alerts may not reach you")
    _, out, _ = run(["postqueue", "-p"])
    queued = len(re.findall(r"^[0-9A-F]{8,}", out, re.M))
    if queued:
        add("WARN", "mail", f"{queued} emails stuck in the queue")
    return boot, counts, sizes


def load_json(s):
    try:
        return json.loads(s)
    except Exception:
        return {}


# ---------- VMs and Kubernetes ----------
def guest(vm, script, timeout=120):
    b = base64.b64encode(script.encode()).decode()
    rc, out, err = run(["qm", "guest", "exec", str(vm), "--timeout", str(timeout), "--", "bash", "-c", f"echo {b} | base64 -d | bash"], timeout + 20)
    d = load_json(out)
    return d.get("exitcode", rc if rc else 1), d.get("out-data", ""), d.get("err-data", err)


def check_kube(prev):
    a = "kubernetes"
    for vm, name in VMS.items():
        rc, out, _ = guest(vm, "df -P / | tail -1", 30)
        m = re.search(r"(\d+)%", out)
        if rc == 0 and m:
            usage(a, f"{name} disk", float(m.group(1)))
        else:
            add("CRIT", a, f"can't check {name}", "guest agent not answering")
    code = open(os.path.join(HERE, "k8s_collect.py")).read()
    rc, out, err = guest(103, "python3 - <<'COLLECT'\n" + code + "\nCOLLECT", 280)
    k = load_json(out)
    if not k:
        add("CRIT", a, "couldn't read the cluster", (err or out)[:160])
        return {}, {}
    global CLUSTER
    CLUSTER = k
    for n in k["nodes"]:
        if not n["ready"]:
            add("CRIT", a, f"node {n['name']} is not Ready")
    versions = {n["version"] for n in k["nodes"]}
    if len(versions) > 1:
        add("WARN", a, "nodes on different versions", ", ".join(sorted(versions)))
    if k["kube_proxy"]:
        add("CRIT", a, "kube-proxy is installed", "it conflicts with Cilium here")
    for p in k["pods"]:
        if p["state"] == "crash":
            add("CRIT", a, f"pod {p['pod']} is crash-looping", p["reason"])
        elif p["state"] == "stuck":
            add("WARN", a, f"pod {p['pod']} stuck terminating")
        elif p["state"] == "notready":
            add("WARN", a, f"pod {p['pod']} not ready", p["reason"])
    old = prev.get("restarts", {})
    for pod, n in k["restarts"].items():
        if pod in old and n - old[pod] >= 3:
            add("WARN", a, f"pod {pod} restarted {n - old[pod]} times since last report")
    for c in k["certs"]:
        if not c["ready"]:
            add("CRIT", a, f"certificate {c['name']} not ready")
        if c["ts"]:
            expiry(a, f"TLS {c['name']}", c["ts"], 14, 5)
    if not k["kubeadm"]:
        add("WARN", a, "couldn't read kubeadm certificate dates")
    if k["kubeadm"]:
        name, ts = min(k["kubeadm"].items(), key=lambda x: x[1])
        expiry(a, f"kubeadm cert ({name})", ts, 30, 7)
    v = k["velero"]
    if v["paused"]:
        add("CRIT", "backups", "Velero schedule is paused")
    if v["last_ok"] is None or (now - v["last_ok"]) / 3600 > 3:
        add("CRIT", "backups", "Velero has no recent good backup", "none" if v["last_ok"] is None else f"{human((now - v['last_ok']) / 3600)} old")
    if v["failed_24h"]:
        add("WARN", "backups", f"Velero: {v['failed_24h']} failed in the last day")
    metrics["velero/ok_24h"], metrics["velero/failed_24h"] = v["ok_24h"], v["failed_24h"]
    return k["restarts"], k["services"]


# ---------- Stage 2: Home Assistant, MQTT, drift, images ----------
CLUSTER = {}


# Devices that are often switched off or asleep, so their absence means nothing.
HA_NORMALLY_OFF = ("P1S_", "battlenet", "envy", "Washer", "universal remote")


def check_ha(k, prev):
    a = "homeassistant"
    ha = k.get("ha")
    if not ha:
        return None
    if not ha.get("ok"):
        add("CRIT", a, "couldn't read its database", ha.get("error", "")[:120])
        return None
    if ha["check"] != "ok":
        add("CRIT", a, "database failed its integrity check", ha["check"])
    age = (now - (ha["newest"] or 0)) / 60
    metrics["homeassistant/newest_state_min"] = round(age, 1)
    if age > 15:
        add("CRIT", a, f"recorder has written nothing for {age:.0f} minutes")
    if ha["corrupt"]:
        add("CRIT", a, "recorder errors in the log", f"{ha['corrupt']} lines")
    if ha["mqtt_errors"]:
        add("WARN", a, "couldn't connect to MQTT since it started")
    for x in ha["disabled"]:
        add("WARN", a, f"automation disabled: {x}")
    for x in ha["setup_failed"]:
        add("WARN", a, f"integration failed to load: {x}")
    metrics["homeassistant/unavailable"] = ha["unavailable"]
    for name, days in sorted(ha.get("gone", {}).items()):
        if days >= 1 and not name.startswith(HA_NORMALLY_OFF):
            add("WARN", a, f"device gone for over a day: {name}", f"{days:.0f} days")
    return ha["unavailable"]


def mqtt_roundtrip(host="10.10.200.232", port=1883, timeout=6):
    """Publish a message and read it back through the real broker. Raises if it doesn't arrive."""
    def pkt(kind, body):
        n, enc = len(body), b""
        while True:
            n, d = n // 128, n % 128
            enc += bytes([d | (128 if n else 0)])
            if not n:
                return bytes([kind]) + enc + body

    def s16(b):
        return len(b).to_bytes(2, "big") + b

    topic, msg = f"homelab/report/{int(now)}".encode(), f"check-{int(now)}".encode()
    with socket.create_connection((host, port), timeout) as s:
        s.settimeout(timeout)
        s.sendall(pkt(0x10, s16(b"MQTT") + b"\x04\x02\x00\x1e" + s16(f"homelab-{int(now)}".encode())))
        if s.recv(4)[:1] != b"\x20":
            raise RuntimeError("broker refused the connection")
        s.sendall(pkt(0x82, b"\x00\x01" + s16(topic) + b"\x00"))
        buf = s.recv(16)
        s.sendall(pkt(0x30, s16(topic) + msg))
        end = time.time() + timeout
        while msg not in buf:
            if time.time() > end:
                raise RuntimeError("message never came back")
            buf += s.recv(256)
        s.sendall(b"\xe0\x00")
    return True


def check_mqtt():
    try:
        mqtt_roundtrip()
        metrics["mqtt/roundtrip"] = "ok"
    except Exception as e:
        add("CRIT", "apps", "MQTT message round-trip failed", str(e)[:100])


def check_drift(k):
    a = "drift"
    d = k.get("drift")
    if d is None:
        return
    if not d["repo"]:
        add("WARN", a, "couldn't find the repo on k8s-m1")
    if d.get("stale"):
        add("WARN", a, "couldn't update the repo copy on k8s-m1", "differences below may be out of date")
    for f, n in d["files"].items():
        add("WARN", a, f"live cluster differs from repo: {f}", f"{n} changed lines")
    for f in d["errors"]:
        add("WARN", a, f"couldn't compare {f} with the cluster")
    if k.get("unpinned"):
        add("WARN", a, f"{len(k['unpinned'])} apps on moving image tags", "; ".join(k["unpinned"])[:230])
    for x in k.get("leftovers", []):
        add("WARN", a, f"unfilled template leftover: {x}")


def check_volumes(k, root=None):
    """An app with an empty volume may be keeping its data somewhere a restart wipes it."""
    vols = k.get("volumes")
    if not vols:
        return
    mounts = {}
    try:
        for name, path in sorted(vols.items()):
            # Everything under /nfsshare is one share. Anything else, such as /usbdrive/gdrive, is shared folder by folder.
            share = "/nfsshare" if path == "/nfsshare" or path.startswith("/nfsshare/") else path
            if root:
                local = os.path.join(root, os.path.relpath(path, "/nfsshare"))
            else:
                if share not in mounts:
                    m = tempfile.mkdtemp(prefix="homelabvol.")
                    if run(["timeout", "40", "mount", "-t", "nfs", "-o", "vers=4,ro,soft,timeo=100", f"10.10.101.210:{share}", m])[0] != 0:
                        os.rmdir(m)
                        m = None
                    mounts[share] = m
                if not mounts[share]:
                    add("WARN", "drift", f"couldn't check {name}'s volume ({path})", "the folder wouldn't mount")
                    continue
                local = os.path.join(mounts[share], os.path.relpath(path, share))
            try:
                if not os.listdir(local):
                    add("WARN", "drift", f"{name} has an empty volume ({path})", "if this app stores data, it may not be saving where you think")
            except OSError:
                add("WARN", "drift", f"{name}'s volume folder is missing ({path})")
    finally:
        for m in filter(None, mounts.values()):
            run(["umount", m])
            os.rmdir(m)


def check_images(k):
    """Weekly: can every image in use still be pulled? Dead registries bit us twice this week."""
    imgs = k.get("images", [])
    if not imgs:
        return
    script = 'for i in ' + " ".join(imgs) + '; do timeout 50 crictl -r unix:///run/containerd/containerd.sock pull "$i" >/dev/null 2>&1 || echo "FAIL $i"; done; echo done'
    rc, out, err = guest(102, script, 280)
    if "done" not in out:
        add("WARN", "drift", "weekly image pull test didn't finish", (err or "")[:100])
    gone = re.findall(r"^FAIL (\S+)", out, re.M)
    metrics["drift/images_checked"] = len(imgs)
    for i in gone:
        add("WARN", "drift", f"image can no longer be pulled: {i.split('@')[0]}", "it only exists in a node's cache")


def forecast():
    """Days until each disk fills, from saved daily history. Needs a week of data."""
    series = {}
    for f in sorted(glob.glob(os.path.join(STATE, "history", "*.json")))[-30:]:
        h = load(f, {})
        for name, v in h.get("metrics", {}).items():
            if re.search(r"disk|thin pool|Pi /", name) and isinstance(v, (int, float)):
                series.setdefault(name, []).append((h["time"], float(v)))
    for name, pts in series.items():
        pts = pts + ([(now, metrics[name])] if name in metrics else [])
        if len(pts) < 7 or pts[-1][0] - pts[0][0] < 6 * 86400:
            continue
        mx, my = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
        den = sum((p[0] - mx) ** 2 for p in pts)
        slope = sum((p[0] - mx) * (p[1] - my) for p in pts) / den * 86400 if den else 0
        if slope <= 0.01:
            continue
        days = (100 - pts[-1][1]) / slope
        expiries.append((days, f"fills up: {name}"))
        if days <= 14:
            add("CRIT", "forecast", f"{name} fills in about {days:.0f} days", f"growing {slope:.2f}% a day")
        elif days <= 45:
            add("WARN", "forecast", f"{name} fills in about {days:.0f} days", f"growing {slope:.2f}% a day")


def check_proof(st, pi, prev):
    a = "backups"
    if pi:
        for name, s in pi.get("snapshots", {}).items():
            metrics[f"snapshots/{name} files"] = s["files"]
            old = prev.get("snapshots", {}).get(name)
            if not s["files"]:
                add("CRIT", a, f"{name} snapshot is empty")
            elif old and old["files"] and (s["files"] < old["files"] * 0.9 or s["bytes"] < old["bytes"] * 0.9):
                add("CRIT", a, f"{name} snapshot shrank sharply", f"{old['files']} to {s['files']} files, which could mean lost data or an empty source")
    p = load(os.path.join(st, "backup-proof.json"), None)
    if not p:
        add("WARN", a, "no backup proof yet")
        return
    age = (now - p["time"]) / 86400
    if age > 9:
        add("WARN", a, f"backup proof is {age:.0f} days old")
    for name, s in p["sets"].items():
        metrics[f"proof/{name} compared"] = s.get("compared", 0)
        for f in s.get("failures", [])[:5]:
            add("CRIT", a, f"backup proof failed for {name}", f)
    for name, s in p.get("databases", {}).items():
        if not s["ok"]:
            add("CRIT", a, f"backup copy of {name} isn't usable", s["detail"])


# ---------- known issues ----------
def known_path():
    return os.path.join(STATE, "known.json")


def manage_known(argv):
    """--ack TEXT --until YYYY-MM-DD [--note TEXT] | --unack TEXT | --acks"""
    os.makedirs(STATE, exist_ok=True)
    known = load(known_path(), [])
    def opt(n):
        return argv[argv.index(n) + 1] if n in argv and argv.index(n) + 1 < len(argv) else None
    if "--ack" in argv:
        text, until = opt("--ack"), opt("--until")
        if not text or not until:
            print("Needs both: --ack TEXT --until YYYY-MM-DD. Mutes always expire.")
            return 2
        day = dt.datetime.strptime(until, "%Y-%m-%d")
        if day.timestamp() - now > 180 * 86400:
            print("Pick a date within 180 days, so it can't stay hidden forever.")
            return 2
        known = [x for x in known if x["match"] != text] + [{"match": text, "until": until, "note": opt("--note") or ""}]
    elif "--unack" in argv:
        known = [x for x in known if x["match"] != opt("--unack")]
    json.dump(known, open(known_path(), "w"), indent=1)
    for x in known:
        print(f"{x['match']}  until {x['until']}  {x['note']}")
    if not known:
        print("No known issues.")
    return 0


def apply_known():
    """Moves muted problems aside. An expired mute lets its problem back in, with a note saying so."""
    known = load(known_path(), [])
    muted, used = [], set()
    today = dt.datetime.now().strftime("%Y-%m-%d")
    for r in [x for x in results if x["level"] != "OK"]:
        for k in known:
            if k["match"].lower() in key(r).lower():
                used.add(k["match"])
                if k["until"] >= today:
                    results.remove(r)
                    muted.append((r, k))
                else:
                    r["detail"] = (r["detail"] + "; " if r["detail"] else "") + f"mute expired {k['until']}"
                break
    stale = [k for k in known if k["match"] not in used]
    return muted, stale


# ---------- NFS status files, Pi, iCloud ----------
def check_nfs(prev):
    m = tempfile.mkdtemp(prefix="homelab.")
    r = run(["timeout", "40", "mount", "-t", "nfs", "-o", "vers=4,soft,timeo=100", NFS_APPS, m])
    if r[0] != 0:
        add("CRIT", "nfs", "can't mount the NFS server", r[2][:120])
        os.rmdir(m)
        return None
    st = os.path.join(m, "_backup-status")
    for f, label in (("nightly", "app snapshot"), ("db-dumps", "database copies"), ("photos", "photo snapshot"), ("semaphore", "Semaphore backup")):
        try:
            line = open(os.path.join(st, f)).read().strip()
            age = (now - int(line.split()[0])) / 3600
            metrics[f"backups/{f} age_h"] = round(age, 1)
            if " OK" not in line:
                add("CRIT", "backups", f"{label} reported failure", line[:110])
            elif age > 30:
                add("CRIT", "backups", f"{label} is {human(age)} old")
        except Exception:
            add("CRIT", "backups", f"{label} has no status yet")
    for acct in ICLOUD:
        f = os.path.join(m, f"icloudpd-{acct}", "DAYS_REMAINING")
        try:
            left = int(open(f).read().strip())
            age = (now - os.path.getmtime(f)) / 3600
            metrics[f"icloud/{acct} days_left"] = left
            expiries.append((left, f"iCloud login: {acct}"))
            if left <= 3:
                add("CRIT", "icloud", f"{acct}'s Apple login has {left} days left")
            elif left <= 7:
                add("WARN", "icloud", f"{acct}'s Apple login has {left} days left")
            if age > 48:
                add("CRIT", "icloud", f"{acct}'s pod hasn't checked in for {human(age)}")
        except Exception as e:
            add("CRIT", "icloud", f"no login status for {acct}", str(e)[:80])
    pi = load(os.path.join(st, "pi-health.json"), None)
    a = "nfs"
    if not pi:
        add("CRIT", a, "Pi health file is missing")
    else:
        age = (now - pi["time"]) / 3600
        if age > 30:
            add("CRIT", a, f"Pi health file is {human(age)} old")
        for path, ok in pi["mounts"].items():
            if not ok:
                add("CRIT", a, f"{path} is not mounted on the Pi")
            elif path in pi["used"]:
                usage(a, f"Pi {path}", pi["used"][path], 85, 95)
        for dev, s in pi["smart"].items():
            smart_flag(a, f"Pi {dev}", s)
        if pi.get("throttled") not in ("0x0", None):
            add("WARN", a, f"Pi power or heat throttling: {pi['throttled']}")
        old = prev.get("pi_errors")
        if old is not None and pi["boot"] == prev.get("pi_boot") and pi["kernel_errors"] > old:
            add("CRIT", a, f"Pi logged {pi['kernel_errors'] - old} new disk errors")
        if pi["updates"] > 40:
            add("WARN", a, f"Pi has {pi['updates']} pending updates")
    check_proof(st, pi, prev)
    return m


# ---------- router and LAN ----------
def check_router(base):
    a = "router"
    rc, out, err = run(["ssh", "-i", ROUTER_KEY, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=accept-new", ROUTER], 40)
    if rc != 0 or "START=" not in out:
        add("CRIT", a, "couldn't read the router", err[:120])
        return None
    start = int(re.search(r"START=(\d+)", out).group(1))
    limit = int(re.search(r"LIMIT=(\d+)", out).group(1))
    low, high = start, start + limit - 1
    leases = re.findall(r"^LEASE (\S+) (\S+) (\S+)", out, re.M)
    arp = dict(re.findall(r"^ARP (\S+) (\S+)", out, re.M))
    macs = {}
    for ip, name in KEY_IPS.items():
        last = int(ip.rsplit(".", 1)[1])
        if low <= last <= high:
            add("CRIT", a, f"{name} ({ip}) is inside the DHCP range {low}-{high}", "another device could be given this IP")
        for mac, lip, host in leases:
            if lip == ip:
                add("CRIT", a, f"{name}'s IP {ip} is leased to {host} ({mac})", "IP conflict")
        now_mac = arp.get(ip, "")
        if now_mac and now_mac != "00:00:00:00:00:00":
            macs[ip] = now_mac
            was = base.get("macs", {}).get(ip)
            if was and was != now_mac:
                add("CRIT", a, f"{name}'s IP {ip} changed MAC", f"{was} to {now_mac}")
        elif not now_mac or now_mac == "00:00:00:00:00:00":
            add("WARN", a, f"{name} ({ip}) isn't answering on the LAN")
    for proto, state in re.findall(r"^BGP (\S+) (\S+)", out, re.M):
        if state != "Established":
            add("CRIT", a, f"BGP session {proto} is {state}")
    for proto, state in re.findall(r"^OLDBGP (\S+) (\S+)", out, re.M):
        if state != "up":
            add("WARN", "drift", f"router has a dead BGP peer in its config: {proto}")
    for name, ip, mac in re.findall(r"^HOST (\S*) (\S+) (\S+)", out, re.M):
        seen = arp.get(ip, "")
        if seen and seen != "00:00:00:00:00:00" and seen.lower() != mac.lower():
            add("WARN", "drift", f"router's reservation for {name} ({ip}) has the wrong MAC", f"reserved {mac.lower()}, in use {seen}")
    m = re.search(r"ROUTES=(\d+)", out)
    routes = int(m.group(1)) if m else 0
    metrics["router/lb_routes"] = routes
    return {"macs": macs, "routes": routes}


# ---------- apps ----------
def probe(target):
    ip, port = target.rsplit(":", 1)
    for scheme, extra in (("http", []), ("https", ["-k"])):
        rc, out, _ = run(["curl", "-s", "-o", "/dev/null", "-m", "5", "-w", "%{http_code}"] + extra + [f"{scheme}://{target}/"], 8)
        if out.isdigit() and out != "000":
            return int(out)
    try:
        with socket.create_connection((ip, int(port)), 3):
            return 1
    except Exception:
        return 0


def up(code):
    return 0 < code < 500


def github(path):
    req = urllib.request.Request("https://api.github.com/repos/" + REPO + path,
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "homelab-report"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def check_updates():
    """Image updates Renovate has found. News rather than problems, so they don't count as warnings."""
    try:
        prs = github("/pulls?state=open&per_page=100")
        issues = github("/issues?state=open&creator=renovate%5Bbot%5D&per_page=20")
    except Exception as e:
        updates.append(f"couldn't ask GitHub: {str(e)[:80]}")
        return 0
    found = [f"{p['title']}  {p['html_url']}" for p in prs if p["user"]["login"] == "renovate[bot]"]
    dash = next((i for i in issues if i["title"] == "Dependency Dashboard"), None)
    if dash:
        part = re.search(r"^## Pending Approval$(.*?)(?=^## |\Z)", (dash["body"] or "").replace("\r", ""), re.M | re.S)
        for t in re.findall(r"^\s*- \[ \] (.+)$", part.group(1) if part else "", re.M):
            if "approve-all" not in t:
                found.append("major, needs your tick: " + re.sub(r"<!--.*?-->", "", t).strip() + "  " + dash["html_url"])
    queued = []
    if dash:
        part = re.search(r"^## Rate-Limited$(.*?)(?=^## |\Z)", (dash["body"] or "").replace("\r", ""), re.M | re.S)
        queued = [t for t in re.findall(r"^\s*- \[ \] (.+)$", part.group(1) if part else "", re.M) if "create-all" not in t]
    updates.extend(found)
    if queued:
        updates.append(f"{len(queued)} more waiting their turn for a pull request  {dash['html_url']}")
    if not found and not dash:
        updates.append("Renovate hasn't run on the repo yet, so nothing is being checked")
    return len(found) + len(queued)


def check_apps(services, base):
    targets = sorted(services)
    with cf.ThreadPoolExecutor(16) as ex:
        codes = dict(zip(targets, ex.map(probe, targets)))
    was = base.get("apps", {})
    for t in targets:
        if t in was and up(was[t]) and not up(codes[t]):
            time.sleep(2)
            codes[t] = probe(t)
            if not up(codes[t]):
                add("CRIT", "apps", f"{services[t]} ({t}) is down", f"was {was[t]}, now {codes[t] or 'no answer'}")
    for t, code in was.items():
        if t not in services and up(code):
            add("WARN", "apps", f"{t} no longer exists", "accept with --update-baseline if intended")
    new = [t for t in targets if t not in was]
    metrics["apps/up"] = sum(1 for t in targets if up(codes[t]))
    metrics["apps/total"] = len(targets)
    if was and new:
        add("WARN", "apps", f"{len(new)} new services not in baseline", ", ".join(services[t] for t in new)[:150])
    return codes


# ---------- report ----------
def key(r):
    return f"{r['area']}: {r['name']}"


def build(prev_problems, muted=(), stale=()):
    probs = [r for r in results if r["level"] != "OK"]
    crit = [r for r in probs if r["level"] == "CRIT"]
    probs.sort(key=lambda r: (r["level"] != "CRIT", r["area"], r["name"]))
    cur = {key(r) for r in probs}
    new, gone = sorted(cur - set(prev_problems or [])), sorted(set(prev_problems or []) - cur)
    head = "All good" if not probs else f"{len(crit)} critical, {len(probs) - len(crit)} warnings"
    if muted:
        head += f" ({len(muted)} known)"
    L = [f"Homelab report, {dt.datetime.now().strftime('%a %b %d %H:%M')}: {head}", ""]
    if prev_problems is not None:
        L += ["Changed since last report:"]
        L += [f"  NEW: {x}" for x in new] + [f"  FIXED: {x}" for x in gone]
        if not new and not gone:
            L += ["  Nothing changed."]
        L += [""]
    if probs:
        L += ["Problems:"]
        for r in probs:
            L += [f"  [{r['level']}] {key(r)}" + (f" ({r['detail']})" if r["detail"] else "")]
        L += [""]
    if muted or stale:
        L += ["Known issues (muted until the date shown):"]
        L += [f"  [{r['level']}] {key(r)}, until {k['until']}" + (f" ({k['note']})" if k["note"] else "") for r, k in muted]
        L += [f"  Looks fixed, so this mute can go: {k['match']}" for k in stale]
        L += [""]
    if updates:
        L += ["Image updates:"] + [f"  {u}" for u in updates] + [""]
    L += ["Coming up:"]
    L += [f"  {d:5.0f} days  {n}" for d, n in sorted(expiries)[:6]] + [""]
    L += ["Numbers:"]
    L += [f"  {k}: {v:.0f}" if isinstance(v, float) else f"  {k}: {v}" for k, v in sorted(metrics.items())]
    return head, "\n".join(L), crit, probs


def send(head, text, mount, probs, waiting=0):
    if probs:
        subject = f"Homelab: {head}"
    else:
        subject = "Homelab: all good"
    if waiting:
        subject += f", {waiting} image update{'s' if waiting > 1 else ''}"
    run(["mail", "-s", subject, "root"], 30, stdin=text)
    if probs and mount:
        conf = os.path.join(mount, "icloudpd-matt", "icloudpd.conf")
        try:
            c = dict(re.findall(r"^(telegram_token|telegram_chat_id)=(.*)$", open(conf).read(), re.M))
            short = f"Homelab: {head}\n" + "\n".join(f"- {key(r)}" for r in probs[:12])
            cfg = f'url = "https://api.telegram.org/bot{c["telegram_token"]}/sendMessage"\n'
            run(["curl", "-s", "-m", "20", "-o", "/dev/null", "-K", "-", "--data-urlencode", f"chat_id={c['telegram_chat_id']}", "--data-urlencode", f"text={short}"], 30, stdin=cfg)
        except Exception as e:
            print("telegram not sent:", e)


def main():
    if {"--ack", "--unack", "--acks"} & set(sys.argv):
        return manage_known(sys.argv)
    nosend = "--no-send" in sys.argv
    rebase = "--update-baseline" in sys.argv
    weekly = "--weekly" in sys.argv or dt.datetime.now().weekday() == 6
    os.makedirs(os.path.join(STATE, "history"), exist_ok=True)
    sp, bp = os.path.join(STATE, "state.json"), os.path.join(STATE, "baseline.json")
    prev, base = load(sp, {}), load(bp, {})
    boot, counts, sizes = check_c30(prev)
    restarts, services = check_kube(prev)
    mount = check_nfs(prev)
    pi = None
    if mount:
        pi = load(os.path.join(mount, "_backup-status", "pi-health.json"), None)
    router = check_router(base)
    codes = check_apps(services, base) if services else {}
    if router and base.get("routes") and router["routes"] < base["routes"]:
        add("CRIT", "router", f"only {router['routes']} LoadBalancer routes, expected {base['routes']}")
    if rebase or not base:
        base = {"apps": codes or base.get("apps", {}), "macs": (router or {}).get("macs", {}), "routes": (router or {}).get("routes", 0)}
        json.dump(base, open(bp, "w"), indent=1)
        print("baseline saved:", len(base["apps"]), "services,", len(base["macs"]), "MACs,", base["routes"], "routes")
    if router:
        for ip, mac in router["macs"].items():
            base.setdefault("macs", {}).setdefault(ip, mac)
    unavailable = check_ha(CLUSTER, prev)
    check_mqtt()
    check_drift(CLUSTER)
    check_volumes(CLUSTER)
    if weekly:
        check_images(CLUSTER)
    forecast()
    waiting = check_updates()
    muted, stale = apply_known()
    head, text, crit, probs = build(prev.get("problems"), muted, stale)
    print(text)
    if not nosend:
        send(head, text, mount, probs, waiting)
        json.dump({"time": now, "boot": boot, "counters": counts, "backup_sizes": sizes, "restarts": restarts,
                   "problems": [key(r) for r in probs], "pi_errors": pi and pi["kernel_errors"], "pi_boot": pi and pi["boot"],
                   "snapshots": (pi or {}).get("snapshots", {}), "ha_unavailable": unavailable}, open(sp, "w"))
        day = dt.datetime.now().strftime("%Y-%m-%d")
        json.dump({"time": now, "results": results, "metrics": metrics}, open(os.path.join(STATE, "history", day + ".json"), "w"))
        if mount:
            with open(os.path.join(mount, "_backup-status", "homelab-report"), "w") as f:
                f.write(f"{int(now)} {head}\n")
    if mount:
        run(["umount", mount])
        try:
            os.rmdir(mount)
        except OSError:
            pass
    return 1 if crit else 0


if __name__ == "__main__":
    sys.exit(main())
