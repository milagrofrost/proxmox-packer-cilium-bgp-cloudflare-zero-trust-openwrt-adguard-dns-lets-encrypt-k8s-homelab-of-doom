# How things get deployed

**One rule: what runs here comes from this repo.** Change the file, merge it, then deploy it. Don't
edit a script on a server by hand. If you must fix something live, put the same change in the repo
straight after; the nightly check below notices when you forget.

## What deploys what

| What | Runs on | Lives in | Deployed by | Checked |
|---|---|---|---|---|
| Apps | Kubernetes | [7-all-the-apps](7-all-the-apps) | Argo CD, when you merge ([how](UPDATES.md)) | Argo CD, daily report |
| VM template | Proxmox | [1-packer](1-packer) | Packer, by hand | |
| The 3 VMs | Proxmox | [2-terraform](2-terraform) | Terraform, by hand or Semaphore | Semaphore: nightly `plan` |
| Cloudflare Access | Cloudflare | [4-zero-trust](4-zero-trust) | Terraform, by hand or Semaphore | Semaphore: nightly `plan`; daily [access check](4-zero-trust/access-check/README.md), and a [config check](4-zero-trust/access-config-check/README.md) of who may sign in |
| Daily report | Proxmox host | [homelab-report](homelab-report) | Ansible playbook in [proxmox-host](proxmox-host) | Semaphore: nightly dry run |
| Backup check, config backup, CPU governor | Proxmox host | [proxmox-host](proxmox-host) | Ansible playbook | same |
| Backups and watchers | Raspberry Pi | [pi](pi) | Ansible playbook | same |
| Weekly image clean-up | The 3 Kubernetes nodes | [k8s-nodes](k8s-nodes) | Ansible playbook | Semaphore: nightly dry run |
| Database copies | Control plane (k8s-m1) | [k8s-m1](k8s-m1) | Ansible playbook | Semaphore: nightly dry run; the daily backup check reads its status file |
| Barn Pi set-up and Bluetooth record | Barn Pi | [barn-pi](barn-pi) | Ansible playbook | |
| Semaphore itself | Raspberry Pi | [semaphore](semaphore) | `install.sh`, once | its backup is checked daily |

## By hand, or with Semaphore

You don't need Semaphore. It runs the same Terraform and Ansible you would run yourself, then adds a
schedule, a history, and a message when something differs. Start by hand and add it whenever you like.

**By hand**, from a machine with Terraform and Ansible (Linux, macOS or WSL):

```bash
cd 2-terraform/files && terraform plan                  # apply when the plan is what you expect
ansible-playbook -i HOST, -u root proxmox-host/deploy.yml --check --diff   # dry run: changes nothing
ansible-playbook -i HOST, -u root proxmox-host/deploy.yml                  # deploy
```

For the Pi use your own sudo user instead of `root`, and add `--ask-become-pass`. Each folder's README
has its exact command, and a copy-it-yourself option for the scripts.

**With Semaphore** ([setup](semaphore/README.md)): add this repo once, then make one template per
playbook. Tick **Dry Run** and **Diff** the first time. Merging doesn't deploy hosts by itself, you
press Run.

## Catching a hand edit

A dry run shows what would change and changes nothing. Add `-e fail_on_drift=true` and it also
**fails** when a host differs from the repo, so something can alert on it. Schedule that nightly in
Semaphore (arguments `--check --diff --extra-vars=fail_on_drift=true`) and a script someone edited on
a server shows up the next morning. The Pi, Proxmox and node playbooks also flag scripts, cron jobs and
service units that nothing in the repo installs, so a file dropped on a host by hand is caught too
(see [ansible/](ansible/README.md)).

## Checks on pull requests

Two workflows run on every pull request. Each check inside them runs only when files it covers change,
so a docs-only change finishes in seconds.

- **[Validate](.github/workflows/validate.yml)** covers the apps: manifests, Helm charts and the repo's
  rules. It's required to merge.
- **[Hosts](.github/workflows/hosts.yml)** covers what lands on the hosts: playbook syntax (with the
  same Ansible Semaphore uses) and a test of the stray-file check, `shellcheck` and a compile check on
  the scripts, the daily report's tests, the Cloudflare config check's tests, and the Semaphore settings record. It isn't required yet.

After a merge, the daily [access check](.github/workflows/access-check.yml) confirms that every
published app still asks for a sign-in.

## What isn't in the repo

- **Secrets.** Tokens, passwords, keys and the Telegram bot stay on the hosts or in Semaphore's store.
- **Device settings.** The router and AdGuard settings, NFS exports, and Proxmox storage and backup
  jobs live on the machines and aren't versioned yet. The exception is UpDog's scripts on the router:
  they live in the [updog repo](https://github.com/milagrofrost/updog) and are installed by the
  "Deploy Updog router" Semaphore template, with a nightly "Drift check: Updog router".
  The router backup script and its two helpers are installed the same way from a private repo, by "Deploy
  router backup scripts", and the nightly "Drift check: router backup" also fails if backups stop.
  The Wake-on-LAN relay comes from [homeass-pc-control](https://github.com/milagrofrost/homeass-pc-control),
  installed by "Deploy wol-relay" and watched by "Drift check: wol-relay".
- **Semaphore's own settings** (templates, schedules) live in its database, backed up nightly. A copy
  with the secrets left out is in [semaphore/settings.json](semaphore/settings.json).
