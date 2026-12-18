# Upgrading containerd on the nodes

Status: **plan only, not yet run.** Items marked **(verify)** have not been checked.

## Why
The nodes run Ubuntu's `containerd 2.2.1-0ubuntu1~24.04.3` (with `runc 1.3.3`). That version cannot create containers from images whose `/etc/passwd` or `/etc/group` is an absolute symlink. The error is `openat etc/passwd: path escapes from parent` ([containerd#12683](https://github.com/containerd/containerd/issues/12683)). The fix is in upstream containerd 2.2.3 (backports #13015 for passwd and #13019 for group).

Ubuntu has not packaged it: noble only has 2.2.1 builds (`.1` to `.4`), and the changelog for them has no symlink fix. A routine `apt upgrade` will not fix this.

First hit by `jlesage/qdirstat` (the `dir` app): `v26.09.1`, `v26.11.3` and `v26.12.1` fail, `v26.05.1` works. These images link `/etc/passwd`, `/etc/group` and `/etc/shadow` to `/tmp/.passwd` etc. Renovate is restricted to `v26.00`-`v26.05` for `dir` until the nodes are upgraded (see the rule in `renovate.json`).

## Do this only if you need it
Other images on jlesage baseimage 4.14 or newer will hit the same error. If `dir` on `v26.05.1` is all that matters, staying on Ubuntu's package is fine.

## Before you start
1. **Version:** the latest 2.2.x (2.2.10 as of 2026-10-13), so it is a patch-level move from 2.2.1.
2. **Source (verify which works):**
   - Docker's apt repo, package `containerd.io`. Check that it carries the version for noble: `apt-cache madison containerd.io`.
   - Or the GitHub release tarball.
   - `containerd.io` normally bundles its own `runc`, which conflicts with Ubuntu's `runc` package.
3. **Backup:** run a Velero backup of the namespaces that matter, and copy `/etc/containerd/config.toml` on each node.
4. **Access:** `packer@10.10.101.251` and `.252` accept `id_ed25519`. `.253` (`k8s-w2`) did not. Fix that first.

## Order
One worker at a time, then the control plane last. `k8s-m1` is the only control-plane node, so the API is unavailable while its containerd restarts. Running pods keep running.

Nodes: `k8s-m1` 10.10.101.251, `k8s-w1` 10.10.101.252, `k8s-w2` 10.10.101.253.

## Per node
From the PC:
```bash
kubectl drain <node> --ignore-daemonsets --delete-emptydir-data
```
On the node:
```bash
sudo cp -a /etc/containerd/config.toml /root/config.toml.bak
sudo systemctl stop kubelet containerd
# install the new containerd and runc here (apt or tarball)
sudo apt-mark hold containerd.io
sudo systemctl daemon-reload
sudo systemctl start containerd kubelet
containerd --version
```
Then from the PC:
```bash
kubectl uncordon <node>
kubectl get node <node>
```
Check that the node is Ready and that its Cilium and NFS pods are healthy before moving to the next node.

## Watch for
- **Config format:** `1-packer/k8s/build.pkr.hcl` writes `containerd config default` and sets `SystemdCgroup = true`. A new upstream version may want the config regenerated. Keep that setting.
- **Volume apps:** they use `Recreate`, so expect a short outage for NFS-backed apps such as `dir`, `ftp` and `smb` while the node drains.
- **Holds:** `kubeadm`, `kubectl` and `kubelet` are held. containerd was not.

## Rollback
Reinstall `containerd=2.2.1-0ubuntu1~24.04.3` and `runc` from Ubuntu, restore `/root/config.toml.bak`, restart containerd and kubelet.

## Afterwards
- Update `1-packer/k8s/build.pkr.hcl` (the `apt install ... containerd` line) so rebuilt nodes get the same version.
- Confirm a newer `dir` image starts, then remove the qdirstat `allowedVersions` rule from `renovate.json`.
