# 🤖 Semaphore (optional): Terraform drift checks and script deploys

Not needed for the rest of this repo. Add it if you want a nightly `terraform plan` to catch drift,
click-to-apply changes, and a way to push scripts and cron jobs to your hosts.
[Semaphore UI](https://semaphoreui.com) is a small open-source web front end for Terraform, Ansible
and shell scripts.

## Quick start

Run it on an always-on Debian or Ubuntu machine that is **not** in your Kubernetes cluster (a Raspberry
Pi, a small VM). It needs about 1 GB of free RAM.

```bash
./install.sh --remote you@host-ip            # dry run: shows what it would do, changes nothing
./install.sh --remote you@host-ip --apply    # install it
```

Then create your admin user and open `http://<host-ip>:3000`:

```bash
sudo -u semaphore semaphore user add --admin --login admin --name Admin \
  --email you@example.com --password 'choose-one' --config /etc/semaphore/config.json
```

It is plain HTTP: keep it on your LAN. Details are below.

---

## Details

### Install options
Run `./install.sh` on the machine itself instead of `--remote` if you prefer (`sudo` for `--apply`). A dry
run needs no sudo. The script never touches disks, mounts or NFS exports, and is safe to re-run.

| Option | Default | Use it to |
|---|---|---|
| `--terraform-version X` | 1.9.4 | match the version your state was written with |
| `--no-terraform`, `--no-ansible` | | skip a tool you don't use |
| `--port N`, `--bind 127.0.0.1` | 3000, all interfaces | change the port, or keep it local |
| `--max-parallel N` | 2 | run more jobs at once on a bigger machine |
| `--memory-max 2G` | 1G | raise the memory cap |

It installs Semaphore, Terraform (held at that version), Ansible and git, makes a locked-down `semaphore`
user, and runs a systemd service capped at 1 GB of RAM.

### First steps in the UI
1. **Key Store:** the SSH key for your hosts, and your Proxmox API token.
2. **Repository:** this repo (HTTPS is fine).
3. **Environment:** your Terraform variables, so they stay out of the repo.
4. **Task Templates:** a scheduled *plan* (a non-empty plan is your drift signal), a manual *apply*, and
   an Ansible template using [`examples/deploy-script.yml`](examples/deploy-script.yml). Run deploys as a
   dry run first.

> ⚠️ Move your Terraform state off a local file first. Semaphore uses a fresh checkout every run and can't
> see a state file on your PC. Use a remote backend before you schedule anything.

### Nightly checks and alerts
- **Drift checks for scripts.** Copy a deploy template and add the arguments
  `--check --diff --extra-vars=fail_on_drift=true`. Scheduled nightly, it changes nothing and **fails**
  when a host's scripts differ from the repo.
- **Be told.** Semaphore only alerts on a failed run. Set `SEMAPHORE_TELEGRAM_ALERT=true`,
  `SEMAPHORE_TELEGRAM_TOKEN` and `SEMAPHORE_TELEGRAM_CHAT` (put the last two in a root-only file and load
  it with a systemd drop-in), then turn on alerts in the project's settings. A plain `terraform plan` also
  ends green when it finds changes, so give the Terraform check `TF_CLI_ARGS_plan=-detailed-exitcode` too.
- Each run also sends a success message. Tick **Suppress success notifications** on a template if that is noisy.

### A webhook from GitHub
A push to `main` can start a job. Here it starts a dry run of the barn Pi, so you're told when there is
something to deploy. It changes nothing on the Pi.

1. **Cloudflare sign-in:** apply [4-zero-trust](../4-zero-trust/terraform/README.md). It lets GitHub's
   addresses past the sign-in on `semaphore.frostbit.in/api/integrations` only.
2. **Firewall:** add a custom rule, `semaphore webhook from GitHub`, next to the
   [Argo CD one](../argocd/README.md#webhook-from-github) and the same as it, but for a POST to host
   `semaphore.frostbit.in` with a path starting `/api/integrations/`.
3. **Template:** copy `Deploy barn Pi` as `Drift check: barn Pi`, with the arguments
   `--check --diff --extra-vars=fail_on_drift=true`.
4. **Secret:** make one with `openssl rand -hex 20`. Put it in the Key Store as a **String**.
5. **Integration:** Integrations, New, for that template. Tick **Dry Run**, pick auth method **GitHub
   Webhooks** and that secret.
6. **Matcher:** open the integration and switch on **Use project alias**; matchers only apply then. Add
   one on the body, JSON, key `ref`, `==`, value `refs/heads/main`.
7. **Address:** back on the Integrations list, **Add alias**. Semaphore may show it as `localhost:3000`;
   the path is what counts.
8. **GitHub:** Settings, Webhooks, Add webhook. Payload URL `https://semaphore.frostbit.in` plus that
   path, content type `application/json`, the same secret, **push** events only.

**More jobs on the same webhook:** repeat steps 5 and 6 for each. They share the address and the
secret. The dry runs for the Kubernetes nodes, control plane, home Pi, Proxmox host and barn Pi all
start on a merge, with **Suppress success notifications** ticked, so a message means something differs
or a run broke. That silences their nightly runs too. Jobs from other repos need their own webhook.

A green tick under Recent Deliveries means it got through. The address list in the two Cloudflare rules
is GitHub's and changes now and then.

### Backups
[`backup.sh`](backup.sh) saves everything Semaphore needs in one file per run: the database (a consistent
copy, even while it's running), `/etc/semaphore` (its encryption key and any secrets files) and the
Terraform state kept on the machine. It checks the copy before calling it good, and keeps 30 days.

```bash
sudo DEST=/path/to/backups ./backup.sh --dry-run    # shows what it would save, writes nothing
sudo DEST=/path/to/backups ./backup.sh              # takes a backup
```

Run it nightly from cron: [`backup.cron`](backup.cron) is a ready-made entry (edit the paths for your
machine), installed as `/etc/cron.d/semaphore-backup`. The [Pi playbook](../pi/deploy.yml) installs both.

- **Keep `DEST` private and off the machine's own disk.** The backup holds the key that decrypts every
  secret stored in Semaphore, so don't put it on an NFS export other machines can read.
- Set `STATUS_FILE` to get a one-line `OK` or `FAIL` after each run, for a monitor to read, and
  `REQUIRE_MOUNT` to refuse to run when a backup drive isn't mounted.
- **Restore:** stop Semaphore, unpack the archive, copy `semaphore.sqlite` to `/var/lib/semaphore/`,
  `etc-semaphore/` to `/etc/semaphore/` and `tfstate/` to `/var/lib/semaphore/tfstate/` (keep the
  owners and modes), then start it again.

**Offsite copy.** When `/etc/semaphore-offsite.conf` exists, [`offsite.sh`](offsite.sh) encrypts each
backup with `age` and pushes it to a private git repo. The Pi holds only the public key, so keep the
private key somewhere else. Set up by hand, once: the private repo, a deploy key with write access to
it, a `known_hosts` file with the git server's published host key, and the settings file (its format
is at the top of the script). A failed upload makes the run `FAIL`.

### A record of its settings

Templates, schedules and variable groups live in Semaphore's database, so a change made in the UI
leaves no trace in git. [`settings.json`](settings.json) is a readable copy of them with the secrets
left out: key names but no keys, variable names but no values (apart from plain settings such as
`TF_CLI_ARGS_*`), and `<ip>` and `<user>` in place of addresses and logins. It's a record, not a backup
(that's `backup.sh`, above).

Refresh it after you change something in the UI, then commit the result (`--project-id` is your
project's number):

```bash
sudo -u semaphore semaphore projects export --project-id 1 --config /etc/semaphore/config.json \
  | python3 export-settings.py > settings.json
```

[`export-settings.py`](export-settings.py) copies only a list of known fields and refuses to write
anything that still looks like an address, email or token. Read the diff before you commit it anyway.

### Remove it
```bash
sudo systemctl disable --now semaphore && sudo apt-get remove semaphore
sudo rm -rf /var/lib/semaphore /etc/semaphore    # deletes its database and secrets
```
