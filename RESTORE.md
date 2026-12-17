# Restoring an app after a bad upgrade

Reverting a pull request puts the old **image** back. It does not undo what the new version did to the
app's **data**. For Home Assistant, Plex and MyBibliotheca (Postgres) you may also need to put the data back.
Those apps wait for **Sync** in Argo CD for this reason (see [UPDATES.md](UPDATES.md)).

> **Status: written from what is on the servers, not yet tried.** The files and commands below were checked
> read-only on 2026-12-17. No restore has been run. Do the [drill](#drill) once, on a quiet evening, and
> fix whatever this page got wrong.

## What backups exist

| What | Made by | When | Where | Kept |
|---|---|---|---|---|
| Copy of every app folder | `pi/apps-backup.sh` (rsync snapshots) | 09:30 UTC daily | Pi: `/usbdrive/apps-nightly/<date>/<app>/` | a daily one for 30 days, a weekly one for a year, then monthly |
| Home Assistant history database | [`app-db-dumps.sh`](k8s-m1/README.md) on k8s-m1 (a consistent SQLite copy, taken inside the pod and checked) | 03:45 New York daily | `/nfsshare/apps/homeass/_db-dumps/home-assistant_v2.backup.db`, and inside each snapshot | only the latest file; older ones are in the snapshots |
| Postgres dump (MyBibliotheca) | `app-db-dumps.sh` on k8s-m1 | 03:45 New York daily | `/nfsshare/apps/_db-dumps/mybibliotheca.sql.gz`, and inside each snapshot | only the latest file; older ones are in the snapshots |
| Home Assistant's own backup | Home Assistant | 03:00 daily | `/nfsshare/apps/homeass/backups/Automatic_backup_*.tar` (about 650 MB, holds the config and `home-assistant_v2.db`) | HA decides |
| Plex's own database copies | Plex | every 3 days, 02:00 | `.../Plex Media Server/Plug-in Support/Databases/com.plexapp.plugins.library.db-YYYY-MM-DD` | the last few |

Things to know before you rely on them:

- **The nightly snapshot copies files while the app is running.** A SQLite database caught mid-write can be
  inconsistent. For Home Assistant use the `_db-dumps` copy (or its own backup), and for Plex its own dated
  copies. Use the snapshot for everything else in the folder.
- **Home Assistant's configuration and its database are separate things.** The configuration is the YAML files
  (`configuration.yaml`, `automations.yaml`, ...) and the `.storage/` folder (integrations, devices, dashboards,
  helpers). `home-assistant_v2.db` only holds history: states, events and long-term statistics. Losing it loses
  graphs, not setup.
- `librenms.sql.gz` in `/nfsshare/apps/_db-dumps` is from 4 November and stale, while the status check says OK.
- **Home Assistant's history database has been corrupted before**, including during the 3 November 2026 upgrade
  (`home-assistant_v2.db.corrupt.2026-11-03-upgrade`). Home Assistant sets the broken file aside and starts a new
  one. That loses history graphs, not your configuration.
- Run `sudo /usr/local/sbin/app-db-dumps.sh` on the control plane right before syncing Home Assistant or
  MyBibliotheca, so the copies are minutes old instead of up to a day. For a Home Assistant update also make a
  backup on its Backups page (Settings, System, Backups), which includes the configuration.

## The same steps for every app

1. **Stop the app** so nothing writes while you restore:
   `kubectl -n <namespace> scale deploy/deploy --replicas=0`
2. **Move the current data aside, don't delete it.** That is your undo for the restore. The data folders are
   on the Pi (`ssh frost@10.10.101.210`, then `sudo`): `sudo mv /nfsshare/apps/<app> /nfsshare/apps/<app>.before-restore-$(date +%Y%m%d)`.
   Recreate the folder and put the old data in it (below).
3. **Revert the upgrade pull request** and merge it, so the repo holds the old image again.
4. **Press Sync** on the app in Argo CD. It brings the Deployment back to one replica with the old image.
5. **Check it works**, then delete the `.before-restore-…` folder a week later, not before.

Match owners and modes of the folder you moved aside (`ls -ln` on it) after copying data in.

## Home Assistant (`homeass`, namespace `homeass`)

Take the newest backup from **before** the upgrade. The file name has the date.

    # on the Pi, with homeass stopped and the folder moved aside as above
    sudo mkdir /nfsshare/apps/homeass
    B=/nfsshare/apps/homeass.before-restore-YYYYMMDD/backups/Automatic_backup_<version>_<date>.tar
    sudo tar -xOf "$B" homeassistant.tar.gz | sudo tar -xzf - --strip-components=1 -C /nfsshare/apps/homeass

The archive's `data/` folder is the whole `/config`: `configuration.yaml`, `.storage/`, and
`home-assistant_v2.db`. Copy the `backups/` folder back from the moved-aside one so the other backups survive:
`sudo cp -a /nfsshare/apps/homeass.before-restore-YYYYMMDD/backups /nfsshare/apps/homeass/`.

If only the history database is damaged, leave the configuration alone: stop Home Assistant, then copy
`_db-dumps/home-assistant_v2.backup.db` over `home-assistant_v2.db` and delete `home-assistant_v2.db-wal` and
`-shm`. If you only need a file back (an automation, a dashboard), take it from the snapshot instead:
`/usbdrive/apps-nightly/<date>/homeass/automations.yaml`, no restore of the whole folder.

## Plex (`plex`, namespace `plex`)

The whole folder is small (about 214 MB), so restore all of it from the last snapshot before the upgrade. Pick the
snapshot by date: `ls /usbdrive/apps-nightly` on the Pi.

    # on the Pi, with plex stopped and the folder moved aside as above
    sudo rsync -aH /usbdrive/apps-nightly/<date>/plex/ /nfsshare/apps/plex/

If only the database is damaged, put back one of Plex's own copies instead. In the `Databases` folder, with Plex stopped:

    sudo cp -a com.plexapp.plugins.library.db-YYYY-MM-DD com.plexapp.plugins.library.db
    sudo rm -f com.plexapp.plugins.library.db-wal com.plexapp.plugins.library.db-shm

Do the same for `com.plexapp.plugins.library.blobs.db` if needed. The stock `sqlite3` can't run
`PRAGMA integrity_check` on Plex's files (it lacks Plex's `icu_root` collation), though it can read them. Plex
will tell you if a database is bad when it starts.

## MyBibliotheca (namespaces `mybibliotheca`: Postgres `postgres`, the app `deploy`)

Restore from the dump into Postgres. This also works for a Postgres **major** upgrade, because the dump is SQL
rather than files. Use the dump from before the upgrade (the one in the matching snapshot if the newest is
already from after it).

    # stop the app, keep Postgres up
    kubectl -n mybibliotheca scale deploy/deploy --replicas=0
    # load the dump (it was made with --clean --if-exists, so it drops and recreates the tables itself)
    # run from a PC that has kubectl; the dump is streamed from the Pi, nothing is copied
    ssh frost@10.10.101.210 'zcat /nfsshare/apps/_db-dumps/mybibliotheca.sql.gz' | kubectl -n mybibliotheca exec -i deploy/postgres -- psql -q -U bibliotheca -d bibliotheca -v ON_ERROR_STOP=1

Print nothing else on the Pi side: any extra line in that stream is read as SQL, and `ON_ERROR_STOP` makes the
load stop at it. This form was tested into an empty database, not yet over a live one that has data in it.

To go back to an older Postgres **major** version, the data folder can't be reused:
move `/nfsshare/apps/mybibliotheca-postgres` aside, make a new empty one with the same owner and mode
(see the comments at the top of `7-all-the-apps/mybibliotheca-db.yaml`), revert the image, let Postgres start
on the empty folder, then load the dump as above. For a patch or minor bump, reverting the image is enough.

The app's covers and uploads (about 4.9 GB) are files in `/nfsshare/apps/mybibliotheca`, restored from the snapshot.

## Drill

To run a restored Home Assistant safely, put it in its own namespace with a `NetworkPolicy` that denies all egress, and prove it is blocked before you start it. Otherwise a copy with your real config can reach the broker and devices and run automations, such as waking the kids' PCs or the garage door.

The Postgres and Home Assistant drills are done. The Plex one is skipped for now and edit the page with what you learn:

- [x] Restore `mybibliotheca.sql.gz` into a scratch Postgres (same image) and check the row counts against the live database. **Done 2026-12-17:** the dump from that morning loaded into an empty `postgres:17.11-alpine` pod with no errors in about 1 second (the database is small), and all 42 tables had exactly the same row counts as the live database. The scratch namespace was deleted afterwards.
- [x] Unpack the newest Home Assistant backup into an empty folder and start a throwaway Home Assistant on it. **Done 2026-12-17**, in a scratch namespace with all outbound traffic blocked (checked first: the MQTT broker, the NFS server, Home Assistant and the internet were all unreachable), so the copy couldn't switch anything on. Unpacking `Automatic_backup_2025.11.1_2026-12-17_03.00` took 27 s and came to 1.7 GB; `check_config` passed in 14 s; Home Assistant 2025.11.1 started, logged its start-up after about 3.5 minutes (slowed by the blocked network) and its web page answered 200. The history database had 1.4 million state rows and passed `quick_check`. Every error in the log was the blocked network, plus the custom integration `jackery`, which downloads a Python package when it starts and so needs internet on a fresh install.
- [ ] Skipped: copy a Plex dated database into an empty Plex config folder and check it starts and lists the libraries. Plex may be retired, so this wasn't worth doing yet; do it if Plex stays.
- Times: Postgres about 1 s, Home Assistant unpack 27 s, its database copy 9 s.
- [ ] Add an Ansible playbook for `k8s-m1/`, so a hand edit of `app-db-dumps.sh` is noticed like the Pi's and Proxmox's scripts. Until then the folder is a copy, installed by hand.
- [x] Restore the Home Assistant `home-assistant_v2.backup.db` copy into a scratch Home Assistant, not just the full backup. **Done 2026-12-17:** copied over `home-assistant_v2.db` in 9 s with the `-wal` and `-shm` files removed. Home Assistant started, the recorder accepted it (with the usual "not shut down cleanly" warning) and it held 1,406,449 states, the newest from 08:45 UTC, when the copy was made.
