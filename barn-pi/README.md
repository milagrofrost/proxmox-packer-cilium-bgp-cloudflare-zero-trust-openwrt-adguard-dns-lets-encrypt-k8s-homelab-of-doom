# Barn Pi

A Raspberry Pi 4 in the barn. It is a Tailscale subnet router for that network (advertised as `192.168.0.0/23`) and serves camera
snapshots. It sits at `192.168.0.250`, and these files keep it reachable and patched.

## Quick start

```bash
# On the Pi, from a copy of this repo (needs: sudo apt install ansible-core)
ansible-playbook -i localhost, -c local barn-pi/deploy.yml --check --diff
ansible-playbook -i localhost, -c local barn-pi/deploy.yml
```

## Network

The barn is `192.168.0.x`, with its own internet. Everything between it and home goes through the Pi, over
Tailscale.

```mermaid
flowchart TB
    subgraph access["1. Getting in from home"]
        direction LR
        h["Home devices<br>no VPN app"] --> p1["Barn Pi"] --> lan["Anything on 192.168.0.x"]
    end
    subgraph health["2. Is the gear healthy?"]
        direction LR
        gear["Access point, radio link,<br>cameras, camper TV"] --> p2["Barn Pi"] --> mon["Gatus (Telegram), AeroMon,<br>Grafana, UniFi"]
    end
    subgraph intruders["3. Is someone there?"]
        direction LR
        seen["Cameras, and nearby<br>Bluetooth and Wi-Fi"] --> p3["Barn Pi"] --> look["Live view and<br>Grafana history"]
    end
    subgraph deploy["4. How changes get there"]
        direction LR
        repo["Merge to main"] --> sem["Semaphore on the home Pi<br>Deploy barn Pi, run by hand"] --> p4["Barn Pi"]
    end
    access ~~~ health ~~~ intruders ~~~ deploy
```

Merging does not deploy the Pi: run **Deploy barn Pi** in Semaphore, or the commands under Quick start.
The access point, radios, router and switch are set up by hand.

Away from home, the cameras are at `cameras.frostbit.in`, behind the Google sign-in.

Not covered yet: nothing alerts about a visitor, no video is kept (each snapshot replaces the last), and
nothing watches the R7000 or the `.11` radio. No nightly check compares the Pi with the repo.

A UniFi switch (`.111`) does the wiring underneath; the diagram shows only the network it carries.

The switch and access point can't reach `10.10.x.x`, so they send to the Pi, and nginx on the Pi passes it on:

| Sent to the Pi | Goes to |
|---|---|
| UniFi ports (TCP 8080, 8443 and others, UDP 3478 and 10001) | UniFi controller, `10.10.100.80` |
| Syslog from the access point and switch (UDP 514) | AeroMon, `10.10.100.68` |

That nginx set-up was made by hand in `/etc/nginx/nginx.conf`; `deploy.yml` doesn't install it.

## What keeps it going

| What | Does |
|---|---|
| Tailscale auto-update | Updates Tailscale by itself |
| `unattended-upgrades` | Debian security updates daily, rebooting at 04:00 if needed |
| [`barn-watch.sh`](barn-watch.sh) | Offline 15 minutes: restarts Tailscale. 2 hours: restarts networking. 12 hours: reboots |
| Hardware watchdog | Resets the board if it hangs |
| [`camera-snapshots.sh`](camera-snapshots.sh) | Saves a picture from each camera every minute |
| [`ble_watch.py`](ble_watch.py) | Records the Bluetooth devices nearby, and sends the record to the cluster |
| [`wifi_watch.py`](wifi_watch.py) | The same for WiFi devices, with a USB adapter |

See what the watcher did with `journalctl -t barn-watch`.

## Details

- **Kernel and firmware** are not updated unattended. Run `sudo apt update && sudo apt full-upgrade` now
  and then.
- **Key expiry.** Disable it for this machine in the Tailscale admin page, or it drops off the tailnet.
- **Reaching it from home.** The home router advertises `10.10.100.0/23` and the Pi advertises
  `192.168.0.0/23`, so machines at home reach it at `192.168.0.250`. While the Pi is plugged in at home,
  its `10.10.101.x` address does not answer the home network: use the Tailscale one.
- **Address.** The static address is in the NetworkManager profile `Wired connection 1`, gateway
  `192.168.0.1`. To work on the Pi on another network, add a second address there and remove it before
  taking the Pi back.
- **Camera login.** Make this once on a new Pi, as root, before deploying. It stays out of the repo:
  ```bash
  install -m 0600 /dev/null /etc/barn-cameras.env
  nano /etc/barn-cameras.env    # two lines: CAMERA_USER='...' and CAMERA_PASSWORD='...'
  ```
- **A camera that is not answering** is logged: `journalctl -t camera-snapshots`.

## Bluetooth record

Which Bluetooth devices were near the barn, and when. After the first deploy, make its token from the PC
with `./barn-pi/set-token.ps1`. Look at it in Grafana, dashboard **Barn Bluetooth**; export a table from
there as CSV to keep as evidence.

- One row a minute for each device heard (address, name, maker code, signal) and one saying the watcher
  ran, so a quiet night differs from a dead one.
- Rows wait in `/var/lib/ble-watch/queue.db` and are deleted only when InfluxDB has accepted them. With no
  connection they are kept 45 days (up to 2 GB), then the oldest go.
- In the cluster they are in InfluxDB's `speedtest` bucket, which keeps everything.
- The Pi has no hardware clock. Rows written before it got the time are corrected afterwards; any that
  couldn't be are marked `clock_ok=0`.
- It shows a device's address and signal strength at a time, **not a person**. Phones change their address
  every few minutes and can be silent while locked. No record doesn't mean nobody was there.

Logs: `journalctl -u ble-watch`.

## WiFi record

Which WiFi devices were near the barn looking for a network. Needs a USB adapter that can listen in
monitor mode (a TP-Link Archer T4U v3 is what's there). Keep it in a black USB 2 port: in a blue one it
can drown out the Pi's Bluetooth. Look at it in Grafana, dashboard **Barn WiFi**.

- One row a minute for each device heard asking: address, signal, and the network names it asked for.
  Nothing else that is overheard is kept.
- Stored, corrected and sent like the Bluetooth record, from `/var/lib/wifi-watch/queue.db`, with the same
  token.
- Phones ask only now and then, mostly with a made-up address that changes. The barn's own access point
  asks too.
- Without the adapter it waits, and the dashboard shows a gap.

Logs: `journalctl -u wifi-watch`.
