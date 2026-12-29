# Proxmox host: backup check, config backup and CPU governor

Two small jobs and one boot-time setting that run on the Proxmox host itself, next to the [daily report](../homelab-report/README.md).
This is a copy of what runs there.

## Quick start

```bash
# On the Proxmox host, as root, from this folder
install -m 0755 apps-backup-check.sh /usr/local/sbin/
for f in *.cron; do install -m 0644 "$f" "/etc/cron.d/${f%.cron}"; done   # cron ignores names with a dot
install -m 0644 cpu-governor.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now cpu-governor

DRY=1 /usr/local/sbin/apps-backup-check.sh    # run the check and print the result, send no email
```

## What runs, and when

| Job | When | What it does |
|---|---|---|
| `apps-backup-check.sh` | 08:00 New York | Reads the Pi's backup status files over NFS (app snapshot, database copies, photos, Semaphore) and the iCloud login countdown, and emails root if one is missing, failed, over 30 hours old, or a login expires within 7 days |
| `pve-host-config-backup` (cron only) | 01:30 | Archives `/etc/pve`, `fstab`, the network config and `hosts` to the Pi-backed storage, and deletes archives older than 14 days. VM backups don't include these files |
| `cpu-governor.service` | At every start | Sets the CPU governor to `schedutil`, so the clock drops when the host is idle |

## Details

- **Undo the governor.** `systemctl disable cpu-governor`, then reboot, or write `performance` back to
  `/sys/devices/system/cpu/cpu*/cpufreq/scaling_governor`. Remove it from `deploy.yml` too, or the next deploy
  turns it on again. The dry run compares the unit file only, not the governor in use.
- **Why the check lives here.** It runs on the Proxmox host, not the Pi, so a dead Pi still raises an alert.
  The Pi's own [`pi_watch.sh`](../pi/README.md) does the reverse and notices if the host stops running its report.
- **Mail goes to the local `root` alias.** Getting that mail out of the host (a Gmail relay) is set up by a
  separate script that isn't in this repo, because it deals with a mail credential.
- **The config backup is skipped if its storage isn't mounted**, so a missing drive can't fill the boot disk.
- **Keep the host and the repo in step.** Change the file here, then deploy it. [`deploy.yml`](deploy.yml)
  puts everything this repo installs on the host: these two jobs, the governor service and the [daily report](../homelab-report/README.md).
  It is meant for a [Semaphore](../semaphore/README.md) Ansible template: tick "Dry run" first, and if the host
  already matches the repo it reports `changed=0`.
