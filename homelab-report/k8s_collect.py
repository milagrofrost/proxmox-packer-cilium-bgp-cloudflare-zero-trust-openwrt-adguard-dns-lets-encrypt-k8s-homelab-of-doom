# Runs on k8s-m1 and prints a short JSON summary of the cluster. Read-only.
import calendar, json, re, subprocess, time

K = ["kubectl", "--kubeconfig", "/etc/kubernetes/admin.conf"]
now = time.time()


def get(*a):
    r = subprocess.run(K + list(a) + ["-o", "json"], capture_output=True, text=True)
    return json.loads(r.stdout).get("items", []) if r.returncode == 0 else []


def ts(s):
    return calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S"))


out = {"nodes": [], "pods": [], "restarts": {}, "certs": [], "services": {}, "kubeadm": {}}
for n in get("get", "nodes"):
    ready = any(c["type"] == "Ready" and c["status"] == "True" for c in n["status"]["conditions"])
    out["nodes"].append({"name": n["metadata"]["name"], "ready": ready, "version": n["status"]["nodeInfo"]["kubeletVersion"]})

for p in get("get", "pods", "-A"):
    ns, name = p["metadata"]["namespace"], p["metadata"]["name"]
    pod = f"{ns}/{name}"
    cs = p["status"].get("containerStatuses", [])
    out["restarts"][pod] = sum(c.get("restartCount", 0) for c in cs)
    if p["status"].get("phase") == "Succeeded":
        continue
    wait = [c["state"]["waiting"].get("reason", "") for c in cs if "waiting" in c.get("state", {})]
    crash = [w for w in wait if w in ("CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull", "CreateContainerError", "CreateContainerConfigError")]
    age = now - ts(p["metadata"]["creationTimestamp"])
    if p["metadata"].get("deletionTimestamp"):
        if now - ts(p["metadata"]["deletionTimestamp"]) > 600:
            out["pods"].append({"pod": pod, "state": "stuck", "reason": ""})
    elif crash:
        out["pods"].append({"pod": pod, "state": "crash", "reason": crash[0]})
    elif age > 600 and (not cs or not all(c.get("ready") for c in cs)):
        out["pods"].append({"pod": pod, "state": "notready", "reason": ",".join(wait) or p["status"].get("phase", "")})

out["kube_proxy"] = any(d["metadata"]["name"] == "kube-proxy" for d in get("get", "ds", "-n", "kube-system"))

for c in get("get", "certificates.cert-manager.io", "-A"):
    ok = any(x["type"] == "Ready" and x["status"] == "True" for x in c.get("status", {}).get("conditions", []))
    after = c.get("status", {}).get("notAfter")
    out["certs"].append({"name": c["metadata"]["namespace"] + "/" + c["metadata"]["name"], "ready": ok, "ts": ts(after) if after else None})

for s in get("get", "svc", "-A"):
    for ing in s.get("status", {}).get("loadBalancer", {}).get("ingress", []) or []:
        if ing.get("ip"):
            for port in s["spec"].get("ports", []):
                out["services"][f"{ing['ip']}:{port['port']}"] = s["metadata"]["namespace"] + "/" + s["metadata"]["name"]

backups = get("get", "backups.velero.io", "-n", "velero")
good = [ts(b["status"]["completionTimestamp"]) for b in backups if b.get("status", {}).get("phase") == "Completed" and b["status"].get("completionTimestamp")]
recent = [b for b in backups if now - ts(b["metadata"]["creationTimestamp"]) < 86400]
sched = get("get", "schedules.velero.io", "-n", "velero")
out["velero"] = {
    "last_ok": max(good) if good else None,
    "ok_24h": sum(1 for b in recent if b.get("status", {}).get("phase") == "Completed"),
    "failed_24h": sum(1 for b in recent if "Fail" in b.get("status", {}).get("phase", "")),
    "paused": any(s["spec"].get("paused") for s in sched),
}

r = subprocess.run(["kubeadm", "certs", "check-expiration"], capture_output=True, text=True)
for name, when in re.findall(r"^(\S+)\s+([A-Z][a-z]{2} \d\d, \d{4} \d\d:\d\d) UTC", r.stdout, re.M):
    out["kubeadm"][name] = calendar.timegm(time.strptime(when, "%b %d, %Y %H:%M"))

# Images: anything floating on a moving tag, and every digest in use for the weekly pull test.
unpinned, images = set(), set()
for p in get("get", "pods", "-A"):
    ns = p["metadata"]["namespace"]
    for c in p["spec"]["containers"]:
        img, last = c["image"], c["image"].split("/")[-1]
        if "@sha256" not in img and (":" not in last or last.split(":")[-1] in ("latest", "main", "stable", "edge")):
            unpinned.add(f"{ns}: {img}")
    for c in p["status"].get("containerStatuses", []):
        if "@sha256" in c.get("imageID", ""):
            images.add(c["imageID"])
out["unpinned"], out["images"] = sorted(unpinned), sorted(images)

# Which NFS folder each running app has attached, so the report can spot one that's empty.
pv_path = {p["metadata"]["name"]: p["spec"].get("nfs", {}).get("path") for p in get("get", "pv")}
claim_path = {(c["metadata"]["namespace"], c["metadata"]["name"]): pv_path.get(c["spec"].get("volumeName")) for c in get("get", "pvc", "-A")}
volumes = {}
for p in get("get", "pods", "-A"):
    ns = p["metadata"]["namespace"]
    for v in p["spec"].get("volumes", []):
        path = claim_path.get((ns, v.get("persistentVolumeClaim", {}).get("claimName")))
        if path:
            volumes[f"{ns}:{v['name']}"] = path
out["volumes"] = volumes

# Leftovers from the app template that never got filled in.
left = []
for kind in ("gateways.gateway.networking.k8s.io", "httproutes.gateway.networking.k8s.io", "tunnelbindings.networking.cfargotunnel.com", "certificates.cert-manager.io", "pvc", "pv", "svc", "deploy"):
    for o in get("get", kind, "-A"):
        o["metadata"].pop("managedFields", None)
        if "#APP_NAME" in json.dumps(o):
            left.append(f"{o['kind']} {o['metadata'].get('namespace', '-')}/{o['metadata']['name']}")
out["leftovers"] = sorted(left)

def drop_tag_only(lines):
    """A version tag next to an unchanged digest is the same image, so it isn't a difference."""
    bare = lambda l: re.sub(r":\w[\w.-]*(?=@sha256:)", "", l[1:])
    old = collections.Counter(bare(l) for l in lines if l[0] == "-" and "@sha256:" in l)
    new = collections.Counter(bare(l) for l in lines if l[0] == "+" and "@sha256:" in l)
    same = {"-": old & new, "+": old & new}
    kept = []
    for l in lines:
        if "@sha256:" in l and same[l[0]][bare(l)] > 0:
            same[l[0]][bare(l)] -= 1
        else:
            kept.append(l)
    return kept


# Live config vs the repo. Only names and counts leave this script, so values like tokens stay out of the report.
import collections, glob, os
repo = glob.glob("/home/packer/proxmox-*")
drift = {"repo": bool(repo), "files": {}, "errors": []}
if repo:
    os.chdir(repo[0])
    # Merged changes are deployed by Argo CD, so compare with the latest main, not an old copy.
    try:
        p = subprocess.run(["sudo", "-u", "packer", "git", "pull", "--ff-only", "-q"], capture_output=True, text=True, timeout=90)
        drift["stale"] = p.returncode != 0
    except subprocess.TimeoutExpired:
        drift["stale"] = True
    for f in sorted(glob.glob("7-all-the-apps/*.yaml")) + ["3-k8s-setup/files/bgp.yaml", "3-k8s-setup/files/lb-pool.yaml"]:
        r = subprocess.run(K + ["diff", "-f", f], capture_output=True, text=True, timeout=60)
        if r.returncode > 1:
            drift["errors"].append(os.path.basename(f))
            continue
        lines = [l for l in r.stdout.splitlines() if re.match(r"^[-+]\s", l) and not re.search(r"generation:|resourceVersion|uid:|creationTimestamp|argocd\.argoproj\.io/tracking-id|value: (claim-|x{6,})", l)]
        lines = drop_tag_only(lines)
        if lines:
            drift["files"][os.path.basename(f)] = len(lines)
out["drift"] = drift

# Home Assistant. The script runs inside its pod because the database is in WAL mode on NFS.
HA = r"""
import json, sqlite3, time
now = time.time()
c = sqlite3.connect("file:/config/home-assistant_v2.db?mode=ro", uri=True, timeout=30)
def gone_devices():
    # A device is gone when every one of its entities is unavailable. Value: days it has been.
    load = lambda n, k: json.load(open("/config/.storage/core." + n + "_registry"))["data"][k]
    names = {d["id"]: d.get("name_by_user") or d.get("name") or d["id"] for d in load("device", "devices")}
    meta = {e: m for m, e in c.execute("select metadata_id, entity_id from states_meta")}
    since = {}
    for e in load("entity", "entities"):
        dev, mid = e.get("device_id"), meta.get(e["entity_id"])
        if not dev or mid is None or e.get("disabled_by"):
            continue
        row = c.execute("select state from states where metadata_id=? order by last_updated_ts desc limit 1", (mid,)).fetchone()
        if not row:
            continue
        start = None
        if row[0] == "unavailable":
            start = c.execute("select min(last_updated_ts) from states where metadata_id=? and state='unavailable' and last_updated_ts > coalesce((select max(last_updated_ts) from states where metadata_id=? and state!='unavailable'), 0)", (mid, mid)).fetchone()[0]
        since.setdefault(dev, []).append(start)
    return {names.get(d, d): round((now - max(s)) / 86400, 1) for d, s in since.items() if all(s)}
print(json.dumps({
    "gone": gone_devices(),
    "check": c.execute("PRAGMA quick_check").fetchone()[0][:80],
    "newest": c.execute("select max(last_updated_ts) from states").fetchone()[0],
    "unavailable": c.execute("select count(*) from (select state, max(last_updated_ts) from states group by metadata_id) where state='unavailable'").fetchone()[0],
}))
"""
ha = {"ok": False}
r = subprocess.run(K + ["-n", "homeass", "exec", "-i", "deploy/deploy", "--", "python3", "-"], input=HA, capture_output=True, text=True, timeout=120)
if r.returncode == 0:
    ha = dict(json.loads(r.stdout), ok=True)
else:
    ha["error"] = r.stderr[-160:]
log = subprocess.run(K + ["-n", "homeass", "logs", "deploy/deploy"], capture_output=True, text=True, timeout=60).stdout
log = re.sub(r"\x1b\[[0-9;]*m", "", log)
ha["disabled"] = sorted(set(re.findall(r"Automation with alias '([^']+)' failed to setup", log)))
ha["setup_failed"] = sorted(set(re.findall(r"Setup failed for (?:custom integration )?'?([\w.-]+)", log)))
ha["corrupt"] = len(re.findall(r"malformed|Recorder\._run threw", log))
ha["mqtt_errors"] = len(re.findall(r"Failed to connect to MQTT", log))
out["ha"] = ha

print(json.dumps(out))
