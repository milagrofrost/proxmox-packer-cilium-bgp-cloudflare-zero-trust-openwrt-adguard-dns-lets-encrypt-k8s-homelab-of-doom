# Control plane (k8s-m1): database copies

One job that runs on the Kubernetes control plane (`k8s-m1`, 10.10.101.251), deployed from this folder
with Ansible.

## Quick start

```bash
ansible-playbook -i k8s-m1, -u packer k8s-m1/deploy.yml --check --diff   # dry run: changes nothing
ansible-playbook -i k8s-m1, -u packer k8s-m1/deploy.yml                  # deploy
```

Use 10.10.101.251 if the name doesn't resolve from where you run it.

## What runs, and when

| Job | When | What it does |
|---|---|---|
| `app-db-dumps.sh` | 03:45 New York | Mounts the NFS server's app folder, then makes a consistent copy of Home Assistant's history database (SQLite, taken inside the pod and checked with `quick_check`) at `homeass/_db-dumps/home-assistant_v2.backup.db`, and a `pg_dump` of MyBibliotheca at `_db-dumps/mybibliotheca.sql.gz`. It writes `_backup-status/db-dumps` (`OK`, or `FAIL` and the app names), which the [daily backup check](../proxmox-host/README.md) reads. |

The [Pi's nightly snapshot](../pi/README.md) runs about an hour later and picks the copies up. To restore from them,
see [RESTORE.md](../RESTORE.md).

## Run it now

```bash
sudo /usr/local/sbin/app-db-dumps.sh    # prints OK, or FAIL and the app names; log is /var/log/app-db-dumps.log
```

## Deploying and drift

- **Files:** [`app-db-dumps.sh`](app-db-dumps.sh) goes to `/usr/local/sbin`, [`app-db-dumps.cron`](app-db-dumps.cron)
  to `/etc/cron.d/app-db-dumps`. [`deploy.yml`](deploy.yml) installs both and refuses any host that is not
  the control plane.
- **Edited on the host?** A dry run with `-e fail_on_drift=true` fails and shows the difference.
- **Stray files:** the [node playbook](../k8s-nodes/README.md) looks for them on all three nodes, this one
  included.
- **In Semaphore:** the templates "Deploy control plane database copies" (start it by hand, with Dry Run and
  Diff ticked first) and "Drift check: control plane" (a dry run every night at 08:55 UTC that fails if the
  host differs from the repo) use the inventory `k8s-m1`. The record is
  [`semaphore/settings.json`](../semaphore/settings.json) (see [its README](../semaphore/README.md)).

## Things to know

- **Only two databases are copied.** Home Assistant and MyBibliotheca. The other apps have no database
  worth a dump. An old `librenms.sql.gz` in `_db-dumps` is from 4 November, from
  before this script, and nothing refreshes it.
- **The comment about MyBibliotheca is out of date.** It says the database is on k8s-w2's own disk. Its volume
  is on NFS (`/nfsshare/apps/mybibliotheca-postgres`, see `7-all-the-apps/mybibliotheca-db.yaml`). The copy is
  left as it is for now. Fix it here, then deploy.
- **It runs inside the pods** with the admin kubeconfig (`/etc/kubernetes/admin.conf`), so it works only on the
  control plane.
- **Each new copy replaces the last good one only when the new one is finished and checked**, so a failed
  run leaves yesterday's copy in place. The snapshots keep older ones.
