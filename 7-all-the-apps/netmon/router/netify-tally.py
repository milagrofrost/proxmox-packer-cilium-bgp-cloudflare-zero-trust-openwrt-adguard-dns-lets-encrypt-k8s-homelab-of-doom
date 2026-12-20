#!/usr/bin/env python3
"""Tally what netifyd sees, for netmon.

Runs on the OpenWrt router as a small service (see 0-dependencies/openwrt.md). It reads netifyd's local socket,
which streams one JSON object per connection and per update, and keeps running totals of the bytes each device
moved per app, plus the site name seen on each remote address. Every 15 seconds it writes them to
/var/run/netmon/netify.json (RAM). netmon reads that file through the read-only `netmon` login and works out what
moved in each window from the growth of the totals, the same way it does for the router's open connections.

Only the Python standard library, so nothing to install beyond python3-light. Totals start again from zero when this
program restarts; netmon sees the drop and skips that reading.
"""
import json
import os
import socket
import time

SOCKET = "/var/run/netifyd/netifyd.sock"
OUT = "/var/run/netmon/netify.json"
WRITE_EVERY = 15          # seconds
FORGET_AFTER = 1800       # drop a connection nothing has been heard about for this long
NAMES_KEEP = 1500         # remote addresses whose names are shared, newest first
MAX_FLOWS = 20000         # safety cap on connections remembered

# Pretty names for the few apps whose Netify id would read badly; everything else is title-cased.
PRETTY = {"apple-itunes": "Apple (iTunes)", "google-play": "Google Play", "xbox-live": "Xbox Live",
          "amazon-advertising": "Amazon advertising", "gmail": "Gmail", "ntp": "NTP", "nist": "NIST"}
# Two-label endings that need three labels to name a site.
THREE = {"co.uk", "com.au", "co.nz", "co.jp", "com.br", "co.za", "com.mx", "co.in"}
# Protocols that carry a name which is not who the traffic went to (the name is what was looked up).
NAME_IS_A_QUESTION = {"DNS", "mDNS", "LLMNR", "NetBIOS", "DoH_DoT"}


def pretty(app):
    app = app[len("netify."):] if app.startswith("netify.") else app
    if app in PRETTY:
        return PRETTY[app]
    return " ".join(w.capitalize() for w in app.replace("_", "-").split("-"))


def site(name):
    """The part of a host name that names who runs it: www.google.com -> google.com."""
    parts = [p for p in name.strip(".").lower().split(".") if p]
    if len(parts) < 2 or all(p.isdigit() for p in parts):
        return None
    keep = 3 if ".".join(parts[-2:]) in THREE and len(parts) >= 3 else 2
    return ".".join(parts[-keep:])


def describe(flow):
    """What to call a connection: (label, kind, server name). kind is app, site or protocol."""
    protocol = flow.get("detected_protocol_name") or ""
    if protocol in NAME_IS_A_QUESTION:
        return protocol, "protocol", None
    name = flow.get("host_server_name") or (flow.get("ssl") or {}).get("client_sni") or flow.get("dns_host_name") or None
    app = flow.get("detected_application_name") or "Unknown"
    if app != "Unknown":
        return pretty(app), "app", name
    if name and site(name):
        return site(name), "site", name
    return protocol or "Unknown", "protocol", name


def objects(data):
    """Split netifyd's stream, '{"length": N}' then N bytes of JSON, into (objects, rest)."""
    out = []
    while True:
        end = data.find(b"\n")
        if end < 0:
            break
        head = data[:end].strip()
        if not head:
            data = data[end + 1:]
            continue
        try:
            size = int(json.loads(head)["length"])
        except (ValueError, KeyError, TypeError):
            data = data[end + 1:]
            continue
        if len(data) < end + 1 + size:
            break
        try:
            out.append(json.loads(data[end + 1:end + 1 + size]))
        except ValueError:
            pass
        data = data[end + 1 + size:]
    return out, data


class Tally:
    def __init__(self, now=time.time):
        self.now = now
        self.flows = {}      # digest -> {ip, remote, label, kind, name, seen}
        self.apps = {}       # "ip|label" -> [down, up, kind]
        self.names = {}      # remote address -> [name, label, seen, how]
        self.unmatched = 0   # bytes for connections that were open before this program started
        self.since = int(now())

    def feed(self, obj):
        kind = obj.get("type")
        flow = obj.get("flow") or {}
        if kind == "flow":
            self.seen(flow)
        elif kind in ("flow_stats", "flow_purge"):
            self.count(flow)
            if kind == "flow_purge":
                self.flows.pop(flow.get("digest"), None)

    def seen(self, flow):
        if flow.get("other_type") != "remote" or not flow.get("digest"):
            return
        label, how, name = describe(flow)
        if len(self.flows) >= MAX_FLOWS and flow["digest"] not in self.flows:
            return
        now = self.now()
        self.flows[flow["digest"]] = {"ip": flow.get("local_ip"), "remote": flow.get("other_ip"),
                                      "label": label, "kind": how, "name": name, "seen": now}
        if name and flow.get("other_ip") and (flow.get("detected_protocol_name") or "") not in NAME_IS_A_QUESTION:
            self.names[flow["other_ip"]] = [name, label, now, how]

    def count(self, flow):
        down, up = int(flow.get("other_bytes") or 0), int(flow.get("local_bytes") or 0)
        meta = self.flows.get(flow.get("digest"))
        if meta is None:
            self.unmatched += down + up
            return
        meta["seen"] = self.now()
        row = self.apps.setdefault(f'{meta["ip"]}|{meta["label"]}', [0, 0, meta["kind"]])
        row[0] += down
        row[1] += up

    def tidy(self):
        cutoff = self.now() - FORGET_AFTER
        self.flows = {d: m for d, m in self.flows.items() if m["seen"] >= cutoff}
        newest = sorted(self.names.items(), key=lambda kv: kv[1][2], reverse=True)[:NAMES_KEEP]
        self.names = dict(newest)

    def document(self):
        self.tidy()
        return {"t": int(self.now()), "since": self.since, "unmatched": self.unmatched,
                "apps": self.apps, "names": {a: [n[0], n[1], n[3]] for a, n in self.names.items()}}


def write(doc, path=OUT):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, separators=(",", ":"))
    os.replace(tmp, path)


def run():
    while True:
        tally = Tally()
        try:
            s = socket.socket(socket.AF_UNIX)
            s.connect(SOCKET)
            s.settimeout(WRITE_EVERY)
            buf, last = b"", 0.0
            while True:
                try:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                    found, buf = objects(buf)
                    for obj in found:
                        tally.feed(obj)
                except socket.timeout:
                    pass
                if time.time() - last >= WRITE_EVERY:
                    write(tally.document())
                    last = time.time()
        except OSError:
            pass            # netifyd is not up yet, or just restarted
        time.sleep(5)


if __name__ == "__main__":
    run()
