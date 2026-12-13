# Instructions for AI agents

This repo is both a build guide and the record of a running homelab: Proxmox, a three-node
Kubernetes cluster with Cilium, Cloudflare Zero Trust, and apps with their data on an NFS server.
It is **public**.

## Ground rules

- **No secrets or private details.** No tokens, keys, passwords, claim codes or email addresses. Scan
  what you are about to commit, and **stop** on a hit until you have checked it. A push once went
  through despite one.
- Ask before pushing, applying to the cluster, rebooting, deleting data or publishing anything to the
  internet.
- The app manifests are meant to match what is deployed. Change the repo and the cluster together,
  and run `kubectl diff` first.

## Adding or changing an app (`7-all-the-apps/`)

- **One file per app, named after it**, such as `homeass.yaml`: Namespace, Secret, Service, PV, PVC,
  Deployment, Gateway, HTTPRoute, TunnelBinding, as far as the app needs them. A database may have
  its own file (`mybibliotheca-db.yaml`). Don't invent files like `external.yaml`.
  `template/template.yaml` is the starting point.
- Each app has its own namespace. Persistent data goes on the NFS server, under `/nfsshare/apps/<app>`.
- **Pin images by digest.** `latest` upgrades an app when its pod restarts or moves to another node.
- The `cloudflare-api-token-secret` in each file is a placeholder that reflector fills from
  `default`. Real secrets are created by hand and never committed.
- LoadBalancer addresses come from the Cilium pool in `3-k8s-setup/files/lb-pool.yaml`.
- An app whose code lives elsewhere gets a short folder with a link, such as `screenhub/`
  ([milagrofrost/screen-hub](https://github.com/milagrofrost/screen-hub), applied with
  `kubectl apply -k` because it packages its code).

## Publishing to the internet

- A `TunnelBinding` puts an app on the internet. The Cloudflare Access application for the whole
  domain is what asks for a Google sign-in; some hostnames are deliberately excepted. Check the
  current rules before assuming a new name is protected, above all for an app with no login.
- A test from the home network does not show what the internet sees. Check from outside, such as a
  phone with Wi-Fi off.

## Oddities

- Cilium replaces kube-proxy. kubeadm installs kube-proxy by default, so upgrades need
  `--skip-phases addon/kube-proxy`.
- Read [the upgrade notes](3-k8s-setup/upgrade-notes-2026-11.md) before upgrading anything: versions
  of Kubernetes, Cilium and Gateway API move together.
- Check certificate expiry before rebooting a node.
- Home Assistant uses host networking and keeps SQLite on NFS, which has been corrupted more than
  once. Back it up before stopping it. A rolling restart may stall while the old pod holds the port.
- Home Assistant is a plain container, so it has no add-ons. Its configuration lives on the NFS
  share, not in this repo.
- Velero backups do **not** include the app data on NFS.
- `1-packer` targets a newer Kubernetes than the VM template that has actually been built.
- external-dns runs an old image that no longer gets updates.

The dated notes in `8-claude-to-the-rescue/` explain how several of these were found. Versions and
status in them may have moved on, so check the cluster.
