# Daily homelab report

A health check that runs every morning on the Proxmox host. It emails the result to root and sends a
Telegram message when something is wrong. This is a copy of what runs there: the repo holds the code, the
host runs it.

It looks at backups, certificates and logins that are about to expire, nodes and pods, drive health, disk
space, the network card, IP conflicts, whether apps answer, and whether alert mail is getting out.

## Quick start

```bash
# On the Proxmox host, as root
install -d /usr/local/lib/homelab-report
install -m 0755 report.py k8s_collect.py /usr/local/lib/homelab-report/
install -m 0644 homelab-report.cron /etc/cron.d/homelab-report

/usr/local/lib/homelab-report/report.py --no-send    # run every check, send nothing
```

The cron file runs it at 07:30 New York time and appends to `/var/log/homelab-report.log`.

## Details

- **What's here:** `report.py` (the report), `k8s_collect.py` (reads the cluster), `test_report.py` and
  `test_stage2.py` (self-contained tests that use made-up data and send nothing), and the cron file.
- **Secrets stay out of the repo.** The Telegram token and chat ID are read at run time from a config file
  on the NFS share, and the SSH key it uses for the router lives under `/root/.ssh/` on the host.
- **Tests:** `python3 test_report.py` and `python3 test_stage2.py` print `ALL PASSED`. Run them before
  changing a check.
- **Accounts and addresses** (the iCloud accounts, the NFS server, the repo it compares against) are
  constants near the top of `report.py`. Change them for your own lab.
- **Keep the host and the repo in step.** Change the file here, then deploy it. The Proxmox host's
  [`deploy.yml`](../proxmox-host/deploy.yml) copies the runtime files to the host and is meant for a
  [Semaphore](../semaphore/README.md) Ansible template. Tick "Dry run" first: if the host already
  matches the repo it reports `changed=0`.
