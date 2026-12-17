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
| Postgres dump (MyBibliotheca) | `app-db-dumps.sh` on k8s-m1 | 03:45 New York daily | `/nfsshare/apps/_db-dumps/mybibliotheca.sql.gz`, and inside each snapshot | only the latest file; older ones are in the snapshots |
| Home Assistant's own backup | Home Assistant | 03:00 daily | `/nfsshare/apps/homeass/backups/Automatic_backup_*.tar` (about 650 MB, holds the config and `home-assistant_v2.db`) | HA decides |
| Plex's own database copies | Plex | every 3 days, 02:00 | `.../Plex Media Server/Plug-in Support/Databases/com.plexapp.plugins.library.db-YYYY-MM-DD` | the last few |

Things to know before you rely on them:

- **The nightly snapshot copies files while the app is running.** A SQLite database caught mid-write can be
  inconsistent. Prefer Home Assistant's own backup and Plex's own dated copies for those databases, and use the
  snapshot for everything else in the folder.
- **Home Assistant is not in `_db-dumps`.** Only `mybibliotheca.sql.gz` is made nightly. `librenms.sql.gz` there
  is from 4 November and stale. So before syncing a Home Assistant update, make a fresh backup yourself in
  Home Assistant (Settings, System, Backups, Create backup) and let it finish.
- **Home Assistant's history database has been corrupted before**, including during the 3 November 2026 upgrade
  (`home-assistant_v2.db.corrupt.2026-11-03-upgrade`). Home Assistant sets the broken file aside and starts a new
  one. That loses history graphs, not your configuration.
- Run `sudo /usr/local/sbin/app-db-dumps.sh` on the control plane right before syncing MyBibliotheca, so the dump
  is minutes old instead of up to a day.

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

Only the config matters most. If you only need a file back (an automation, a dashboard), take it from the
snapshot instead: `/usbdrive/apps-nightly/<date>/homeass/automations.yaml`, no restore of the whole folder.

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
    # empty the database and load the dump
    kubectl -n mybibliotheca exec deploy/postgres -- psql -U bibliotheca -d postgres -c "DROP DATABASE bibliotheca;" -c "CREATE DATABASE bibliotheca OWNER bibliotheca;"
    zcat /nfsshare/apps/_db-dumps/mybibliotheca.sql.gz | kubectl -n mybibliotheca exec -i deploy/postgres -- psql -U bibliotheca -d bibliotheca

(`zcat` runs wherever the dump file is readable; copy it off the Pi first if kubectl isn't there.)

To go back to an older Postgres **major** version, the data folder can't be reused:
move `/nfsshare/apps/mybibliotheca-postgres` aside, make a new empty one with the same owner and mode
(see the comments at the top of `7-all-the-apps/mybibliotheca-db.yaml`), revert the image, let Postgres start
on the empty folder, then load the dump as above. For a patch or minor bump, reverting the image is enough.

The app's covers and uploads (about 4.9 GB) are files in `/nfsshare/apps/mybibliotheca`, restored from the snapshot.

## Drill

Not done yet. Do this once and edit the page with what you learn:

- [ ] Restore `mybibliotheca.sql.gz` into a scratch Postgres (same image) and check the row counts against the live database.
- [ ] Unpack the newest Home Assistant backup into an empty folder and start a throwaway Home Assistant on it.
- [ ] Copy a Plex dated database into an empty Plex config folder and check it starts and lists the libraries.
- [ ] Time each one, and write the times here.
- [ ] Settle where `app-db-dumps.sh` should live. It isn't in this repo, which is how this page ended up unable to say what it dumps.
