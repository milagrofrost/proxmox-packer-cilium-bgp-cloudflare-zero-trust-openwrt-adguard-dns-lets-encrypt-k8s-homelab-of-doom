# Control plane (k8s-m1): database copies

One job that runs on the Kubernetes control plane (`k8s-m1`, 10.10.101.251). This is a copy of what runs
there, taken on 2026-12-17 (the files are byte for byte the same as on the host).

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

## Install it by hand

There is no Ansible playbook for this host yet, so nothing checks that the host still matches these files.

```bash
# On k8s-m1, as root, from this folder
install -m 0755 app-db-dumps.sh /usr/local/sbin/
install -m 0644 app-db-dumps.cron /etc/cron.d/app-db-dumps    # cron ignores names with a dot
```

## Things to know

- **Only two databases are copied.** Home Assistant and MyBibliotheca. Plex keeps its own dated copies, and
  the other apps have no database worth a dump. An old `librenms.sql.gz` in `_db-dumps` is from 4 November, from
  before this script, and nothing refreshes it.
- **The comment about MyBibliotheca is out of date.** It says the database is on k8s-w2's own disk. Its volume
  is on NFS (`/nfsshare/apps/mybibliotheca-postgres`, see `7-all-the-apps/mybibliotheca-db.yaml`). The copy is
  left as it is on the host, so the files stay identical. Fix the comment here and on the host together.
- **It runs inside the pods** with the admin kubeconfig (`/etc/kubernetes/admin.conf`), so it works only on the
  control plane.
- **Each new copy replaces the last good one only when the new one is finished and checked**, so a failed
  run leaves yesterday's copy in place. The snapshots keep older ones.
