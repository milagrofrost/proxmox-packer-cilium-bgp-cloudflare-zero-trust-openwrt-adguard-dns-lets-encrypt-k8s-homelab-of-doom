# Runbook

For a person looking after this lab: what to do when something arrives, and what to do now and then.
It points at the longer pages instead of repeating them.

| Jump to | When |
|---|---|
| [An update pull request](#an-update-pull-request) | Renovate, auto-revert or the maintenance bot opened one |
| [Back up before an upgrade](#back-up-before-an-upgrade) | Before touching anything that keeps data |
| [Something sent an alert](#something-sent-an-alert) | Email, Telegram or a red check |
| [Routine](#routine) | Weekly, monthly and yearly chores |
| [Planned work](#planned-work) | Reboots, node and cluster upgrades |

## Before you start

Commands run in PowerShell on a PC with `ssh`, `kubectl`, `helm` and `git`.

| Machine | Log in with |
|---|---|
| Proxmox host | `ssh root@10.10.101.249` |
| Control plane (`k8s-m1`) | `ssh packer@10.10.101.251` |
| NFS Pi (app data, backups, Semaphore) | `ssh frost@10.10.101.210` |
| Router | `ssh root@10.10.101.1` |

**Merging to `main` deploys.** The four apps that wait for **Sync** in Argo CD (argocd.frostbit.in) are
`homeass`, `influxdb`, `mybibliotheca` and `mybibliotheca-db`.

## An update pull request

Read the **Upgrade check** comment on it, then find the first row that fits.

| What it is | How to tell | Do this |
|---|---|---|
| gateways chart | Changes `gateways-with-https-backends/` | [Merge, then run Helm](#gateways-chart) |
| App that keeps data | Label `tier-3-stateful`, or an app in [this table](#back-up-before-an-upgrade) | [Back up first](#apps-that-keep-data) |
| Major version | You ticked it on the Dependency Dashboard issue | Read the upstream migration notes. Back up. Expect to change config |
| Held | Upgrade check is red | [Decide](#a-held-update) |
| Same version, rebuilt | Only the `@sha256:` changes, check is green | Merge |
| New version, no data | Version changes, check is green | Skim the release notes, merge |
| Auto-revert | Label `auto-revert` | An app went Degraded after an upgrade. Check it recovers once merged |
| Maintenance bot fix | Its base is a `renovate/` branch | It repairs a failed Validate. Read the diff, merge it into that branch, then handle the update itself |

Some updates merge themselves (stateless apps, and patches for small-data apps) after 3 days and
green checks. You only see those in the notices.

**Never merge while Validate is red.** To skip a version, close the pull request.

### After any merge

1. Argo CD shows the app **Synced** and **Healthy**. You also get a Telegram message.
2. Open the app and do the one thing you use it for.
3. If `7-all-the-apps/` changed, the [Access check](.github/workflows/access-check.yml) runs by
   itself. It must pass.

To undo, revert the pull request (and press Sync if the app waits for it). If the new version changed
the data, that isn't enough: see [RESTORE.md](RESTORE.md).

### A held update

| The comment says | Usual answer |
|---|---|
| A breaking change in something you don't use | Add the label `upgrade-check-ok`, then merge |
| A breaking change that affects you | Make the config change it asks for, or leave the pull request open |
| New CRITICAL/HIGH findings on a same-version rebuild | Close it. Renovate offers the next build |
| New findings on a new version, but it also fixes security bugs | Weigh the two. Your call |
| The scan could not run | Re-run the check. Don't let it through unscanned |

Past calls, with reasons, are in [governance/decisions.md](governance/decisions.md). Add yours there.

### Apps that keep data

**Waiting for Sync** (`homeass`, `influxdb`, `mybibliotheca`, `mybibliotheca-db`): merge, back up,
then press Sync. Nothing changes until you do.

**Not waiting** (`open-webui`, `mosquito`, `minecraft-hub`, `icloudpd`): **merging deploys at once,
so back up before you merge.**

### Home Assistant

1. Back up (both steps in [the table](#back-up-before-an-upgrade)).
2. Merge, then press **Sync** on `homeass`. If the new pod sits waiting, the old one is still
   holding the port; give it a minute.
3. Check: the page loads, MQTT devices report, voice commands work, the HALO lights respond, and
   an automation or two has run.

### gateways chart

Merging changes nothing in the cluster. After the merge, from an up-to-date `main`:

```powershell
helm upgrade gateways 7-all-the-apps/gateways-with-https-backends --dry-run
```

Check that only what the pull request changed is different, then:

```powershell
helm upgrade gateways 7-all-the-apps/gateways-with-https-backends
```

Open one of the proxied pages (router, c30, semaphore). To undo: `helm history gateways`, then
`helm rollback gateways <revision>`.

## Back up before an upgrade

Nightly backups exist, but they can be a day old, and copying a database while it runs can give a
broken copy.

| App | Back up like this |
|---|---|
| `homeass` | Settings → System → Backups → create one. Then run the [database copy](#database-copy) |
| `mybibliotheca`, `mybibliotheca-db` | [Database copy](#database-copy), then [set it aside](#database-copy) |
| `influxdb`, `open-webui`, `mosquito`, `minecraft-hub` | [Cold copy](#cold-copy) |
| `icloudpd` | [Cold copy](#cold-copy), once per account |

### Database copy

Covers Home Assistant's history and MyBibliotheca's Postgres, nothing else. It should end with `OK`.

```powershell
ssh packer@10.10.101.251 sudo /usr/local/sbin/app-db-dumps.sh
```

**The next 03:45 run overwrites these files**, before the nightly snapshot picks them up. To keep the
MyBibliotheca dump, set it aside:

```powershell
ssh frost@10.10.101.210 'sudo cp -p /nfsshare/apps/_db-dumps/mybibliotheca.sql.gz /nfsshare/apps/_db-dumps/mybibliotheca.pre-upgrade-$(date +%Y%m%d).sql.gz'
```

Home Assistant's own backup already holds its database, so it needs no extra copy.

### Cold copy

Stops the app, copies its folder, starts it again. Don't merge anything while it is stopped, or
Argo CD may start it mid-copy. `<app>` is both the namespace and the folder name.

`icloudpd` is different: the namespace is `icloudpd`, and each account has a Deployment and a folder
both called `icloudpd-<account>`. Use that in place of `deploy/deploy` and of the folder `<app>`.

```powershell
kubectl -n <app> scale deploy/deploy --replicas=0
```

```powershell
ssh frost@10.10.101.210 'sudo cp -a /nfsshare/apps/<app> /nfsshare/apps/<app>.pre-upgrade-$(date +%Y%m%d)'
```

```powershell
kubectl -n <app> scale deploy/deploy --replicas=1
```

Delete the copy a week or so after the upgrade has proved good.

### What is backed up without you

| What | When | Kept | Where |
|---|---|---|---|
| All app folders (file copy) | 09:30 UTC | 30 daily, then weekly, then monthly | Pi, second drive |
| Database copies | 03:45 New York | Latest, plus what the snapshots hold | With the app folders |
| Home Assistant's own backup | 03:00 | Set in Home Assistant | Its app folder |
| Photos | 10:30 UTC | As app folders | Pi, second drive |
| Cluster objects (Velero) | Hourly | 30 days | Google Cloud |
| VMs `k8s-m1` and `k8s-w1` | 02:00 | 3 days | Pi |
| Proxmox host config | 01:30 | 14 days | Pi |
| Semaphore | Daily | 30 days | Pi, and an encrypted copy off it |

Velero does **not** hold app data. `k8s-w2` is not backed up; rebuild it. Both drives are in the same
Pi.

## Something sent an alert

| Alert | Look here first |
|---|---|
| "App backups need attention" email | `/var/log/apps-backup.log` on the Pi, `/var/log/app-db-dumps.log` on `k8s-m1` |
| Daily report lists a problem | `/var/log/homelab-report.log` on the Proxmox host |
| Telegram: app not healthy, or sync failed | The app in Argo CD, then `kubectl -n <app> get pods` and `kubectl -n <app> logs deploy/deploy` |
| Telegram from Gatus: a check is down | The history at gatus.frostbit.in, then the app or machine it names |
| Degraded right after an upgrade | An app without data gets an auto-revert pull request. With data: [RESTORE.md](RESTORE.md) |
| Semaphore drift check failed | A host differs from the repo. Put the change in the repo, or redeploy ([DEPLOYING.md](DEPLOYING.md)) |
| Access check failed | **Do this first.** A published name may not be asking for sign-in ([how it works](4-zero-trust/access-check/README.md)) |
| iCloud login expiring | Sign in again with icloudpd `--auth-only`, or send `user auth` to its Telegram bot |
| The report stopped arriving | The Pi warns you. Check cron and the log on the Proxmox host |

Argo CD's messages (upgraded, unhealthy, sync failed, waiting for Sync) travel through Home Assistant.
**If Home Assistant is down, you get none of those.** [Gatus](7-all-the-apps/gatus.yaml) messages Telegram
itself, so it still reports a service that stops answering, Home Assistant included. It runs in the cluster,
so **if the cluster or the Proxmox host is down, Gatus is silent too.**

## Routine

**Weekly**
- [ ] Clear the open pull requests.
- [ ] Look at the Dependency Dashboard issue for waiting major versions.
- [ ] Read the warnings in the daily report, not only the critical ones (disk filling, certificates,
      logins).
- [ ] In Argo CD, nothing is left waiting for Sync or out of sync.

**Monthly**
- [ ] Sign in to iCloud again for each account (about every 30 days).
- [ ] Update the NFS Pi: `sudo apt update && sudo apt full-upgrade`. A reboot stops every app with data.
- [ ] Do the same on the barn Pi for kernel and firmware.
- [ ] Check free space on the Pi's two drives and the worker nodes.

**Every few months**
- [ ] Restore something into a scratch copy ([drill](RESTORE.md#drill)).
- [ ] Check token expiry dates: the auto-revert and maintenance bot tokens, and Cloudflare's.

**Yearly**
- [ ] Kubernetes control plane certificates expire **2027-11-03**. A `kubeadm upgrade` renews them.
      Check with `ssh packer@10.10.101.251 sudo kubeadm certs check-expiration`.

## Planned work

**Rebooting a node.** Check certificate expiry. Back up Home Assistant. Then one node at a time:

```powershell
kubectl drain <node> --ignore-daemonsets --delete-emptydir-data
```

Reboot it, wait until it is Ready, then:

```powershell
kubectl uncordon <node>
```

`k8s-m1` is the only control plane, so the API is away while it restarts.

**Rebooting the NFS Pi or the Proxmox host** takes the apps down. Scale Home Assistant to 0 first,
because its database has been corrupted before.

**Upgrading Kubernetes or Cilium.** Read [the upgrade notes](3-k8s-setup/upgrade-notes-2026-11.md):
versions move together, and `kubeadm upgrade apply` needs `--skip-phases addon/kube-proxy`.
Afterwards set `KUBERNETES` in [validate.py](.github/validate/validate.py).

**containerd** has [its own plan](3-k8s-setup/containerd-upgrade.md), not yet run.

**Retiring an app.** Nothing is pruned. Remove it from the repo, then from the cluster, and delete
its data last, after looking at what is there.

**Argo CD** doesn't update itself. See [argocd/README.md](argocd/README.md#install-or-upgrade).
