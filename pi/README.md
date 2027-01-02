# Raspberry Pi: backups and watchers

The scripts that run on the Raspberry Pi that serves NFS: nightly snapshots of the app data and photos
to the second drive, a health file for the [daily report](../homelab-report/README.md), and a watcher that
tells you if that report stops running. This is a copy of what runs there.

## Quick start

```bash
# On the Pi, as root, from this folder
install -m 0755 apps-backup.sh photos-backup.sh pi_health.py pi_verify.py pi_watch.sh /usr/local/sbin/
install -m 0644 photos-backup.exclude /usr/local/etc/
for f in *.cron; do install -m 0644 "$f" "/etc/cron.d/${f%.cron}"; done   # cron ignores names with a dot

# The snapshots use rsync-time-backup (not copied here), saved as rsync_tmbackup.sh
install -m 0755 rsync_tmbackup.sh /usr/local/sbin/    # from github.com/laurent22/rsync-time-backup
```

## What runs, and when

Times are the Pi's own clock.

| Job | When | What it does |
|---|---|---|
| `apps-backup.sh` | 09:30 daily | Snapshots `/nfsshare/apps` to `/usbdrive/apps-nightly`: daily for a month, then weekly, then monthly |
| `photos-backup.sh` | 10:30 daily | The same for each iCloud account's photo downloads, into `/usbdrive/photos-nightly` |
| `pi_health.py` | 12:00 daily | Writes `pi-health.json` for the c30 report to read |
| `pi_watch.sh` | hourly | Sends a Telegram message if the c30 report's status file is over 26 hours old, then at most one reminder a day |
| `pi_verify.py` | Sundays 11:15 | Reads random snapshot files back and compares them with the live copies. Also re-runs daily while the last proof shows a failure |

## Details

- **Status files.** Each backup job writes one line (`<epoch> <time> OK|FAIL ...`) to
  `/nfsshare/apps/_backup-status/`. The Proxmox host's `apps-backup-check.sh` reads them over NFS and emails
  you when one is missing, failed or too old, so a dead Pi still raises an alert.
- **Safe on a missing drive.** The backups check that `/nfsshare` and `/usbdrive` are mounted and take a lock,
  so a run can't fill the SD card or overlap itself.
- **Secrets stay out of the repo.** `pi_watch.sh` reads the Telegram token and chat ID at run time from a
  config file on the NFS share.
- **Accounts and paths** (`matt`, `amanda`, the drive names) are written into the scripts. Change them for
  your own lab.
- **Semaphore's own backup** has its own folder: [`semaphore/backup.sh`](../semaphore/backup.sh) and its
  cron file. It isn't in the quick start above, because not every Pi runs Semaphore.
- **Deploying.** [`deploy.yml`](deploy.yml) installs everything on this page, plus Semaphore's backup
  (skip it with `-e deploy_semaphore_backup=false`). Dry-run it first; if the Pi already matches the repo it
  reports `changed=0`:
  ```bash
  ansible-playbook -i PI_ADDRESS, -u YOUR_USER pi/deploy.yml --check --diff
  ```
  It also runs as a [Semaphore](../semaphore/README.md) Ansible template. It stops if `rsync_tmbackup.sh`
  isn't installed.
- **Keep the Pi and the repo in step.** Change the file here, then deploy it, or copy it to the Pi by hand.

## Avi-on lights bridge

[`avionmqtt`](avionmqtt/) connects Avi-on (HALO Home) Bluetooth lights to the MQTT broker, so Home
Assistant sees them as ordinary lights. It runs on the Pi as `avionmqtt.service`, from a virtualenv in
`/home/frost/avionmqtt-venv`, and `deploy.yml` installs it with pinned package versions.

- **Settings first.** Copy [`settings.example.yaml`](avionmqtt/settings.example.yaml) to
  `/home/frost/avionmqtt/settings.yaml`, fill in the Avi-on account and `chmod 600` it. The playbook stops
  without it.
- **Two local patches** are applied to the installed packages:
  [`mqtt-state.patch`](avionmqtt/mqtt-state.patch) (every published state carries `state`, and current
  Home Assistant discovery fields) and [`mesh-link-check.patch`](avionmqtt/mesh-link-check.patch)
  (reconnects within seconds when the Bluetooth link drops, instead of on the next command). When you
  change a package version, check that both still apply.
- **Lights not responding?** `journalctl -u avionmqtt` (its times are the Pi's own clock).

