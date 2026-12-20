# OpenWRT with k8s and cilium
## Use Case
- OpenWRT can be used with a Kubernetes cluster for service meshing.
- Cilium creates BGP peering with OpenWRT to advertise new k8s service IPs.
- OpenWRT can then route traffic to the correct service IP.
- OpenWRT can also run AdGuardHome for DNS filtering and more importantly DNS rewriting for k8s service IPs.
- Internal DNS resolution can be done using AdGuardHome DNS rewriting.

## Specific Setup (deviations possible, but this is what I did)
- OpenWRT running on a Raspberry Pi 4.
- OpenWRT acting as the main home router.
- OpenWRT router with AdGuardHome installed.
- OpenWRT running bird for BGP peering with Cilium.
- LAN network is using the internal NIC on the Raspberry Pi.
- WAN network is using the USB NIC on the Raspberry Pi.
- All home devices use the OpenWRT router (adguardhome) as the DNS server.
- My internal network name is `br-lan` on OpenWRT.

## OpenWRT Setup
- Install AdGuardHome from OpenWRT package manager.
  - AdguardHome will be aviailable at `http://<router-ip>:8080`
  - Set up AdGuardHome to your personal preferences.  Not needed for k8s setup.
- Install bird1-ipv4 from OpenWRT package manager.
- Install bird1cl-ipv4 from OpenWRT package manager.

## Bird Configuration
- SSH into the OpenWRT router.
- vi /etc/bird4.conf
```conf
router id 10.10.101.1;

protocol kernel {
  persist;
  scan time 20;
  import all;
  export all;
}

protocol device {
  scan time 10;
}

protocol direct {
  interface "br-lan";
}

protocol bgp k8sm1 {
  local as 65000;
  neighbor 10.10.101.241 as 65001;
  import all;
}

protocol bgp k8sw1 {
  local as 65000;
  neighbor 10.10.101.242 as 65001;
  import all;
}

protocol bgp k8sw2 {
  local as 65000;
  neighbor 10.10.101.243 as 65001;
  import all;
}
```
### Semi-Optional Customizations
- Change the `router id` to the IP of the OpenWRT router.
- Change the `neighbor` IPs to the IPs of the k8s nodes. 
- Change the `local as` to a unique AS number for the router itself.
- Change the `neighbor as` to a unique AS number for the k8s nodes.
- Change the `interface` to the internal network name of the OpenWRT router.

- Restart the bird service.
  `service bird4 restart`

## BIRD/BGP Troubleshooting
- Checking bird configuration
`bird4 -c /etc/bird4.conf`
- Checking bird status
`ps | grep bird`
- Checking bird peers
`birdcl4 show protocols`
- Checking bird routes
`birdcl4 show route all`

## AdGuard Troubleshooting
Where the external-dns k8s provider makes it's DNS rewrites
http://ROUTER_IP:8080/#custom_rules

## Who is using the internet connection
Packages: `nlbwmon`, `luci-app-nlbwmon`, `vnstat2`, `luci-app-vnstat2`.

**Look:** LuCI, *Network > Bandwidth* (per device and per kind of traffic) and
*Network > vnStat* (totals by hour, day and month). From a shell: `nlbw -c show -g ip` (per device),
`nlbw -c show -g ip,layer7` or `vnstat -i eth1 -d` (WAN totals per day).

**Set up as:**
- `nlbwmon` counts only traffic that leaves the local networks (`local_network` in
  `/etc/config/nlbwmon`). It keeps one database per month.
- `vnstat` watches `br-lan` (the LAN side) and `eth1` (the WAN port, so what the provider sees).
- Both databases are in `/root/netmon/`, **not** the default `/var/lib/...`: on OpenWrt `/var` is
  `/tmp`, so the history was lost at every reboot. `nlbwmon` commits every hour, `vnstat` saves every
  30 minutes (`SaveInterval` in `/etc/vnstat.conf`), to keep SD card writes small.

**It can stop counting without saying so.** `nlbwmon` ran for 7 months with an empty database
(`nlbw -c json -g ip` shows `"data":[]`) and the months in `/root/netmon/nlbwmon/` were 36 bytes.
`/etc/init.d/nlbwmon restart` fixed it on 2026-12-19. If a month is empty or the page shows nothing,
restart it. The cause was not found.

**The cluster page (`netmon.frostbit.in`, `7-all-the-apps/netmon.yaml`)** reads these through a read-only
`rpcd` login. On the router, by hand (they are not deployed from this repo):
- `/etc/config/rpcd` has `config login 'netmon'` with a password hash (`uhttpd -m <password>`) and
  `list read 'netmon'`. The password goes only into the cluster's `router` Secret (`kubectl -n netmon create secret ...`).
- `/usr/share/rpcd/acl.d/netmon.json` lets that login run only `/usr/sbin/nlbw -c json *` and
  `/usr/bin/vnstat --json *`, `/bin/cat /proc/net/nf_conntrack` (the live connections; `file read` stops at 4 KB, so it is run
  with `cat`), `/usr/bin/tail -c 200000 /root/adguardhome/data/querylog.json` (the newest DNS lookups, so the page can
  name addresses; 200000 is about the most one call returns), `/bin/cat /var/run/netmon/netify.json` (the app tally
  below), `/bin/cat /var/run/netmon/devices.json` (what devices announce, below), `/bin/cat /proc/net/arp` and read
  `/tmp/dhcp.leases`. `/etc/init.d/rpcd reload` applies a change.
- Check: logging in with an empty password must fail, and `nlbw -c commit` or `ls` through it must be refused.

## Where AdGuard Home keeps its data
`/root/adguardhome` (`uci get adguardhome.config.workdir`), on the SD card. The package's default is
`/var/adguardhome`, but on OpenWrt `/var` is `/tmp`, which is RAM: the DNS log (7 days is about 550 MB) used
30% of the router's RAM disk and was lost at every reboot. Moved on 2026-12-20 by copying the folder while
AdGuard ran, then stopping it for about 14 seconds to copy the last lines. Settings stay in `/etc/adguardhome.yaml`.
The DNS log is the page `adguard.frostbit.in` > Query Log, and what netmon reads to name addresses.

## What apps and sites the traffic is (netifyd)
`netifyd` (the Netify Agent, `opkg install netifyd`; its detection engine nDPI is already in the feed) looks at a copy
of the packets and labels each connection with an app (Amazon, Apple, Gmail ...) and the server name it reads out of the
connection (the TLS server name). It sees about 95% of internet connections by name and about half by app; the rest are
named by their site. It runs passively, so if it stops the internet is unaffected. Installed 2026-12-20 as a trial and
kept: about 1.8% of the router's CPU, 23 MB of memory, no packets dropped, no change in temperature.

Set up by hand, like the rest of this router:
- `/etc/config/netifyd`: `autoconfig 0` and one line, `list internal_if 'br-lan -F "not (src net 10.0.0.0/8 and dst net 10.0.0.0/8)"'`,
  so it watches the home side only (device addresses are still real there) and skips traffic between two private
  addresses (backups and NFS), which would only burn CPU. The package's original is a comment-only default with `autoconfig 1`.
- `/etc/netifyd.conf` keeps `enable_sink = no` (the default): nothing is sent to Netify's cloud, and the agent opens no
  network connections of its own. Check with `netifyd -s` ("sink services are disabled"). Don't run `netifyd --enable-sink`.
- `/root/netmon/netify-tally.py` is `7-all-the-apps/netmon/router/netify-tally.py` from this repo, run by
  `/etc/init.d/netmon-netify` (procd, `START=51`, respawns). It reads netifyd's socket (`/var/run/netifyd/netifyd.sock`)
  and writes running totals per device and app, plus the server name per remote address, to `/var/run/netmon/netify.json`
  (RAM, every 15 seconds). netmon turns the growth into per-app rates. Copy the script again after changing it in the repo
  and run `/etc/init.d/netmon-netify restart`. Totals start from zero at every restart, which netmon allows for.
- Connections that were already open when the service started have no label yet (their bytes go to `unmatched` in the file),
  so right after a restart a big long-lived download can be missing from the Apps card.

To remove it: `/etc/init.d/netmon-netify stop; /etc/init.d/netmon-netify disable; /etc/init.d/netifyd stop; opkg remove netifyd`,
then drop the `netify.json` line from the ACL. The page then says it can't read the app names and carries on without them.

## What the devices say about themselves
A MAC address tells you little (a vendor, if it is not a random privacy address), so netmon also uses what devices announce:
- **mDNS / Bonjour** (name, services such as AirPlay, printing or Google Cast, model), **SSDP / UPnP** (a `SERVER` string) and
  **DHCP requests** (host name, vendor class such as `android-dhcp-14`, and the order of options asked for, which tells Android,
  Windows and Apple apart). The DHCP ones are only seen when a device joins or renews, so the picture builds up over days.
- `/root/netmon/device-facts.py` is `7-all-the-apps/netmon/router/device-facts.py` from this repo, run by
  `/etc/init.d/netmon-devices` (procd, `START=52`, respawns). It starts `tcpdump -i br-lan` with a filter for those three kinds
  of packet only, so it never sees other traffic, keeps the facts per MAC, and writes them to `/var/run/netmon/devices.json`
  (RAM, every 30 s) and to `/root/netmon/device-facts.json` (SD card, every 10 minutes and only when something changed) so a
  reboot doesn't lose them. Copy the script again after changing it in the repo and run `/etc/init.d/netmon-devices restart`.
- A shared printer is kept apart (`printer`), so a Mac sharing a label printer is not described as one.
- The guesses are cautious: a plain address means nothing was heard. `random MAC` is shown for private Wi-Fi addresses (the
  locally administered bit); a few prefixes this network proved are named (Proxmox VM, Raspberry Pi, Aerohive access point).

**Your own names and notes** go in a ConfigMap you create by hand and keep out of this public repo, because they may hold personal
names: `kubectl -n netmon create configmap devices --from-file=devices.json=./devices.json`. Keys are addresses or MAC addresses
(a MAC is better for a phone that moves), values a name or `{"name": ..., "note": ...}`. They beat every other source.

To remove the listener: `/etc/init.d/netmon-devices stop; /etc/init.d/netmon-devices disable`, then drop the `devices.json` line from the ACL.
The page then says it can't read what devices announce and falls back to the DHCP name.
