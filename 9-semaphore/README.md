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

### Backups (keep them off this machine)
- `/var/lib/semaphore/semaphore.sqlite`, copied with `sqlite3 ... ".backup"`, not while it's mid-write.
- `/etc/semaphore/config.json`. Its `access_key_encryption` value is the important one: without it every
  secret stored in Semaphore is unreadable.
- Your Terraform state.

### Remove it
```bash
sudo systemctl disable --now semaphore && sudo apt-get remove semaphore
sudo rm -rf /var/lib/semaphore /etc/semaphore    # deletes its database and secrets
```
