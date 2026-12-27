# Barn Pi

A Raspberry Pi 4 in the barn. It is a Tailscale subnet router for that network (advertised as `192.168.0.0/23`) and serves camera
snapshots. It sits at `192.168.0.250`, and these files keep it reachable and patched.

## Quick start

```bash
# On the Pi, from a copy of this repo (needs: sudo apt install ansible-core)
ansible-playbook -i localhost, -c local barn-pi/deploy.yml --check --diff
ansible-playbook -i localhost, -c local barn-pi/deploy.yml
```

## What keeps it going

| What | Does |
|---|---|
| Tailscale auto-update | Updates Tailscale by itself |
| `unattended-upgrades` | Debian security updates daily, rebooting at 04:00 if needed |
| [`barn-watch.sh`](barn-watch.sh) | Offline 15 minutes: restarts Tailscale. 2 hours: restarts networking. 12 hours: reboots |
| Hardware watchdog | Resets the board if it hangs |
| [`camera-snapshots.sh`](camera-snapshots.sh) | Saves a picture from each camera every minute |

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
