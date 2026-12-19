# Kubernetes nodes: weekly image clean-up

Every Sunday at 04:30 (New York) each node runs `crictl rmi --prune`, which removes container images
that no pod uses. Without it, old app versions and retired apps pile up in containerd: k8s-w1 reached
81% full with 67 images, and a prune freed about 26 GB. The kubelet only cleans up on its own at 85%.

## Quick start

```bash
ansible-playbook -i k8s-m1,k8s-w1,k8s-w2, -u packer --become k8s-nodes/deploy.yml --check --diff   # dry run
ansible-playbook -i k8s-m1,k8s-w1,k8s-w2, -u packer --become k8s-nodes/deploy.yml                  # deploy
```

Use the nodes' addresses (10.10.101.251 to .253) if the names don't resolve from where you run it.

## Details

- **Files:** [`image-prune.sh`](image-prune.sh) goes to `/usr/local/sbin`, [`image-prune.cron`](image-prune.cron)
  to `/etc/cron.d/image-prune`. The log is `/var/log/image-prune.log` on each node and records the disk
  use before and after.
- **Safe to run:** images a running container uses are never removed. A pod that later needs a removed
  image pulls it again, so the first start after a prune can be slow for a big image such as `ollama`.
- **Run it now:** `sudo /usr/local/sbin/image-prune.sh` on a node.
- **In Semaphore:** make a template as described in [`deploy.yml`](deploy.yml), then refresh
  [`semaphore/settings.json`](../semaphore/settings.json) (see [its README](../semaphore/README.md)).
- **Not checked for stray files yet:** see the note in [`deploy.yml`](deploy.yml).
