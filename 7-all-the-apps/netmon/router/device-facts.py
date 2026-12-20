#!/usr/bin/env python3
"""Collect what devices say about themselves, for netmon.

Runs on the OpenWrt router as a small service (see 0-dependencies/openwrt.md). It listens, passively, for the three
things a device announces on the home network and keeps the facts per MAC address:

  - mDNS / Bonjour (UDP 5353): the device's name ("Matts-iPhone.local"), the services it offers (AirPlay, Chromecast,
    printing, HomeKit ...) and the model and friendly name in their records
  - SSDP / UPnP (UDP 1900): the "SERVER" string and device types TVs, speakers and routers announce
  - DHCP requests (UDP 67): the host name, the vendor class ("android-dhcp-14", "MSFT 5.0") and the list of options
    asked for, whose order identifies the kind of system

tcpdump does the capturing with a filter, so this program only sees those few packets. The facts go to
/var/run/netmon/devices.json (RAM, every 30 seconds) and to /root/netmon/device-facts.json every ten minutes, so they
survive a reboot: many devices announce only rarely, so the picture builds up over days. Python standard library only.
"""
import json
import os
import select
import struct
import subprocess
import time

IFACE = "br-lan"
FILTER = "udp and (dst port 5353 or dst port 1900 or src port 1900 or dst port 67)"
OUT = "/var/run/netmon/devices.json"
KEEP = "/root/netmon/device-facts.json"
WRITE_EVERY = 30
SAVE_EVERY = 600
MAX_DEVICES = 400
MAX_SERVICES = 16

# mDNS TXT keys that name or date a device. The first one found wins.
FRIENDLY_KEYS = ("fn", "name", "friendlyname")
MODEL_KEYS = ("am", "md", "model")
# What a shared printer calls itself. Kept apart: a Mac sharing a label printer is not a label printer.
PRINTER_KEYS = ("ty", "product", "usb_mdl")


def text(raw, limit=80):
    return raw.decode("utf-8", "replace").replace("\x00", "").strip()[:limit]


# ---- the capture ---------------------------------------------------------------------------------

def pcap_records(data):
    """Split what tcpdump writes into (packet bytes, rest). The 24-byte file header is dropped first by the caller."""
    out = []
    while len(data) >= 16:
        size = struct.unpack("<I", data[8:12])[0]
        if size > 65535:  # not a pcap record: the stream is out of step
            raise ValueError("bad pcap record")
        if len(data) < 16 + size:
            break
        out.append(data[16:16 + size])
        data = data[16 + size:]
    return out, data


def frame(data):
    """(source MAC, source IPv4 or None, source port, destination port, UDP payload), or None if not UDP."""
    if len(data) < 14:
        return None
    mac = ":".join(f"{b:02x}" for b in data[6:12])
    kind, at = struct.unpack("!H", data[12:14])[0], 14
    if kind == 0x8100 and len(data) >= 18:
        kind, at = struct.unpack("!H", data[16:18])[0], 18
    ip = None
    if kind == 0x0800 and len(data) >= at + 20:
        length = (data[at] & 15) * 4
        if data[at + 9] != 17:
            return None
        ip = ".".join(str(b) for b in data[at + 12:at + 16])
        at += length
    elif kind == 0x86DD and len(data) >= at + 40:
        if data[at + 6] != 17:
            return None
        at += 40
    else:
        return None
    if len(data) < at + 8:
        return None
    sport, dport = struct.unpack("!HH", data[at:at + 4])
    return mac, ip, sport, dport, data[at + 8:]


# ---- mDNS ----------------------------------------------------------------------------------------

def dns_name(msg, at):
    """A possibly compressed DNS name at `at`: (name, offset after it)."""
    labels, jumped, end, hops = [], False, at, 0
    while True:
        if at >= len(msg) or hops > 20:
            raise ValueError("bad name")
        n = msg[at]
        if n == 0:
            at += 1
            break
        if n & 0xC0 == 0xC0:
            pointer = ((n & 0x3F) << 8) | msg[at + 1]
            if not jumped:
                end = at + 2
            at, jumped, hops = pointer, True, hops + 1
            continue
        labels.append(text(msg[at + 1:at + 1 + n], 63))
        at += 1 + n
    return ".".join(labels), (end if jumped else at)


def mdns_facts(msg):
    """What an mDNS answer says about its sender: {"host", "services", "friendly", "model"}. Questions say nothing."""
    out = {"host": None, "services": {}, "friendly": None, "model": None, "printer": None}
    try:
        flags, qd, an, ns, ar = struct.unpack("!HHHHH", msg[2:12])
        if not flags & 0x8000:
            return out
        at = 12
        for _ in range(qd):
            _, at = dns_name(msg, at)
            at += 4
        for _ in range(an + ns + ar):
            owner, at = dns_name(msg, at)
            rtype, _cls, _ttl, size = struct.unpack("!HHIH", msg[at:at + 10])
            at += 10
            data, at = msg[at:at + size], at + size
            low = owner.lower()
            if rtype in (1, 28) and low.endswith(".local") and low.count(".") == 1:
                out["host"] = owner[:-len(".local")]
            elif rtype == 12:
                target, _ = dns_name(msg, at - size)
                if low == "_services._dns-sd._udp.local":
                    add_service(out["services"], target, None)
                elif low.startswith("_") and target.lower().endswith(low):
                    add_service(out["services"], low, target[:-len(low) - 1])
            elif rtype == 16:
                txt(data, out)
    except (ValueError, struct.error, IndexError):
        pass
    return out


def add_service(services, kind, instance):
    kind = ".".join(kind.lower().split(".")[:2])  # _airplay._tcp
    if len(services) < MAX_SERVICES or kind in services:
        services[kind] = (instance or services.get(kind) or "")[:60]


def txt(data, out):
    at = 0
    while at < len(data):
        n = data[at]
        item, at = data[at + 1:at + 1 + n], at + 1 + n
        key, _, value = item.partition(b"=")
        key, value = text(key, 30).lower(), text(value)
        if not value:
            continue
        if key in FRIENDLY_KEYS and not out["friendly"]:
            out["friendly"] = value
        elif key in MODEL_KEYS and not out["model"]:
            out["model"] = value
        elif key in PRINTER_KEYS and not out["printer"]:
            out["printer"] = value


# ---- SSDP ----------------------------------------------------------------------------------------

def ssdp_facts(payload):
    """{"server", "types"} from a NOTIFY or a response, or None."""
    lines = payload.decode("latin-1", "replace").split("\r\n")
    if not lines or not (lines[0].startswith("NOTIFY") or lines[0].startswith("HTTP/1.1 200")):
        return None
    headers = {}
    for line in lines[1:]:
        key, _, value = line.partition(":")
        headers[key.strip().lower()] = value.strip()
    kind = headers.get("nt") or headers.get("st") or ""
    return {"server": headers.get("server", "")[:100], "type": kind[:100]}


# ---- DHCP ----------------------------------------------------------------------------------------

def dhcp_facts(payload):
    """{"host", "vendor", "fp"} from a client's request or discover, or None."""
    if len(payload) < 241 or payload[0] != 1 or payload[236:240] != b"\x63\x82\x53\x63":
        return None
    out, at = {"host": None, "vendor": None, "fp": None}, 240
    while at < len(payload):
        code = payload[at]
        if code == 255:
            break
        if code == 0:
            at += 1
            continue
        if at + 1 >= len(payload):
            break
        size = payload[at + 1]
        value, at = payload[at + 2:at + 2 + size], at + 2 + size
        if code == 12:
            out["host"] = text(value, 63)
        elif code == 60:
            out["vendor"] = text(value, 60)
        elif code == 55:
            out["fp"] = ",".join(str(b) for b in value)
    return out


def guess_os(fp, vendor):
    """A cautious guess at the system, from the DHCP vendor class or the order of options asked for."""
    vendor = vendor or ""
    if vendor.startswith("android-dhcp-"):
        return "Android " + vendor[len("android-dhcp-"):]
    if vendor.startswith("MSFT 5.0"):
        return "Windows"
    if vendor.startswith("dhcpcd"):
        return "Linux"
    if vendor.startswith("udhcp"):
        return "Embedded Linux"
    if fp and fp.startswith("1,121,3,6,15,119,252"):
        return "Apple (iOS or macOS)"
    return None


# ---- what is kept --------------------------------------------------------------------------------

class Facts:
    def __init__(self, now=time.time):
        self.now = now
        self.devices = {}
        self.changed = False

    def device(self, mac, ip):
        d = self.devices.get(mac)
        if d is None:
            if len(self.devices) >= MAX_DEVICES:
                return None
            d = self.devices[mac] = {"first": int(self.now()), "ip": None, "host": None, "dhcp_host": None,
                                     "services": {}, "friendly": None, "model": None, "printer": None, "ssdp": None, "ssdp_type": None,
                                     "dhcp_vendor": None, "dhcp_fp": None, "os": None}
            self.changed = True
        if ip and d["ip"] != ip:
            d["ip"] = ip
            self.changed = True
        d["last"] = int(self.now())
        return d

    def set(self, d, key, value):
        if value and d.get(key) != value:
            d[key] = value
            self.changed = True

    def feed(self, data):
        got = frame(data)
        if not got:
            return
        mac, ip, sport, dport, payload = got
        if int.from_bytes(bytes.fromhex(mac.replace(":", ""))[:1], "big") & 1:
            return  # a multicast source is not a device
        d = self.device(mac, ip)
        if d is None:
            return
        if dport == 5353:
            f = mdns_facts(payload)
            self.set(d, "host", f["host"])
            self.set(d, "friendly", f["friendly"])
            self.set(d, "model", f["model"])
            self.set(d, "printer", f["printer"])
            for kind, instance in f["services"].items():
                known = d["services"]
                if kind not in known and len(known) < MAX_SERVICES:
                    known[kind] = instance
                    self.changed = True
                elif kind in known and instance and known[kind] != instance:
                    known[kind] = instance
                    self.changed = True
        elif sport == 1900 or dport == 1900:
            f = ssdp_facts(payload)
            if f:
                self.set(d, "ssdp", f["server"])
                self.set(d, "ssdp_type", f["type"])
        elif dport == 67:
            f = dhcp_facts(payload)
            if f:
                self.set(d, "dhcp_host", f["host"])
                self.set(d, "dhcp_vendor", f["vendor"])
                self.set(d, "dhcp_fp", f["fp"])
                self.set(d, "os", guess_os(f["fp"], f["vendor"]))

    def document(self):
        return {"t": int(self.now()), "devices": self.devices}


def write(doc, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, separators=(",", ":"))
    os.replace(tmp, path)


def load(path=KEEP):
    try:
        with open(path, encoding="utf-8") as f:
            devices = json.load(f)["devices"]
        return devices if isinstance(devices, dict) else {}
    except (OSError, ValueError, KeyError):
        return {}


def run():
    facts = Facts()
    facts.devices = load()
    last_write = last_save = 0.0
    while True:
        proc = subprocess.Popen(["/usr/bin/tcpdump", "-i", IFACE, "-n", "-l", "-U", "-s", "1500", "-w", "-", FILTER],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        buf, header = b"", False
        try:
            while True:
                if select.select([proc.stdout], [], [], 5)[0]:  # a quiet network must still get its files written
                    chunk = os.read(proc.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    buf += chunk
                    if not header and len(buf) >= 24:
                        buf, header = buf[24:], True
                    if header:
                        packets, buf = pcap_records(buf)
                        for packet in packets:
                            facts.feed(packet)
                if time.time() - last_write >= WRITE_EVERY:
                    write(facts.document(), OUT)
                    last_write = time.time()
                if facts.changed and time.time() - last_save >= SAVE_EVERY:
                    write(facts.document(), KEEP)
                    facts.changed, last_save = False, time.time()
        except (OSError, ValueError):
            pass
        finally:
            proc.kill()
            proc.wait()
        time.sleep(5)


if __name__ == "__main__":
    run()
