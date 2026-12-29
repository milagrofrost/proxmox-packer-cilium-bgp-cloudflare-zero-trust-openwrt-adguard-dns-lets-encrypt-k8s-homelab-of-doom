# Shared Ansible pieces

Used by the host playbooks: [`pi/`](../pi), [`proxmox-host/`](../proxmox-host) (which also deploys
the [daily report](../homelab-report)), [`k8s-nodes/`](../k8s-nodes), [`k8s-m1/`](../k8s-m1) and [`barn-pi/`](../barn-pi).

- [`fail-on-drift.yml`](fail-on-drift.yml): makes a dry run with `-e fail_on_drift=true` fail when a
  deployed file differs from the repo. Each playbook includes it after its copy tasks, so the rule is
  written once.
- [`unmanaged-files.yml`](unmanaged-files.yml): described below.

## Catching files the repo doesn't know about

The copy tasks in each playbook notice when a deployed file is edited. They can't notice a file that
was never in the repo, such as a script dropped on a host by hand. `unmanaged-files.yml` does.

It runs at the end of `pi/deploy.yml`, `proxmox-host/deploy.yml` and `k8s-nodes/deploy.yml` (which
also covers the control plane's files from `k8s-m1/`). Add `-e fail_on_drift=true` to a
dry run and a stray file fails the run, which is what the nightly drift checks in Semaphore use:

```bash
ansible-playbook -i HOST, -u USER pi/deploy.yml --check --diff -e fail_on_drift=true
```

When it fails, the message names the files. For each one, do one of these:

1. **Put it in the repo**, add a task that installs it, and list its path in `known_files`.
2. **List it in `known_files` with a reason**, if it belongs on that host but not in the repo.
3. **Delete it** from the host.

## Details

- **Where it looks:** `/usr/local/{sbin,bin,lib,etc}`, `/etc/cron.d`, `/etc/systemd/system`, and
  `*.sh` / `*.py` at the top of `/root`. Not home folders or `/opt`.
- **What it ignores:** any file an OS package owns (it asks `dpkg`), so system cron jobs don't
  count. It also skips symlinks, which includes systemd's "enabled" links. A playbook can name more to
  skip in `unmanaged_ignore` (file name patterns). The nodes skip `snap-*.mount`, which snap rewrites
  under a new name at every refresh.
- **Debian or Ubuntu only.** It depends on `dpkg-query`.
- **It checks that a file exists, not what is in it.** Edits to files the repo installs are caught by
  the copy tasks, as before.
- **A new host:** set `known_files` in its playbook, then add the same `include_tasks` line the others
  end with. Without `known_files` the check stops with a message, instead of passing silently.
- **Trying it somewhere harmless:** point it at a test folder with
  `-e '{"unmanaged_watch_dirs": ["/tmp/test"], "unmanaged_root_dir": "/tmp/test"}'`.
- **Tests:** `ansible/test-unmanaged-files.sh` plants stray files in a temp folder and checks all of the
  above, and `ansible/test-fail-on-drift.sh` checks the drift rule. Both run on every pull request that
  touches `ansible/`.
