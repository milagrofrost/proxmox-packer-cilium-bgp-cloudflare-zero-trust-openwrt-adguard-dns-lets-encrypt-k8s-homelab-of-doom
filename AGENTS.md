# Instructions for AI agents

This repo is both a build guide and the record of a running homelab: Proxmox, a three-node
Kubernetes cluster with Cilium, Cloudflare Zero Trust, and apps with their data on an NFS server.
It is **public**.

## Ground rules

- **No secrets or private details.** No tokens, keys, passwords, claim codes or email addresses. Scan
  what you are about to commit, and **stop** on a hit until you have checked it. A push once went
  through despite one.
- Ask before pushing, merging, applying to the cluster, rebooting, deleting data or publishing
  anything to the internet.
  [GOVERNANCE.md](GOVERNANCE.md) lists the few kinds of change that have a standing permission, and how to ask
  about everything else. Where it says "act" for one kind of change, that is the only exception to this rule.
- **Merging to `main` deploys.** Argo CD applies most apps by itself; read [UPDATES.md](UPDATES.md)
  before changing one. Change apps through a pull request, not with `kubectl apply`.
- **Hosts get their scripts from this repo.** What runs on the Proxmox host and the Pi lives in
  `homelab-report/`, `proxmox-host/` and `pi/`, and is deployed with Semaphore or `ansible-playbook`
  (see [DEPLOYING.md](DEPLOYING.md)). Don't edit or add scripts on a host by hand: change the repo,
  merge, dry-run with `--check --diff`, then deploy. If something must be fixed live, put the same
  change in the repo straight after. A script, cron job or service unit on a host that nothing in the
  repo installs fails the nightly check. Changed a Semaphore template or schedule in the UI? Refresh
  `semaphore/settings.json` too (see [semaphore/README.md](semaphore/README.md)). A pull request that
  touches these folders runs the [Hosts](.github/workflows/hosts.yml) checks.

- **The repo describes the cluster as it is.** If something is not deployed and nothing needs it, delete it
  and fix the docs that mention it. Don't keep things because a doc points at them.

## Adding or changing an app (`7-all-the-apps/`)

- **One file per app, named after it**, such as `homeass.yaml`: Namespace, Secret, Service, PV, PVC,
  Deployment, Gateway, HTTPRoute, TunnelBinding, as far as the app needs them. A database may have
  its own file (`mybibliotheca-db.yaml`). Don't invent files like `external.yaml`.
  `template/template.yaml` is the starting point. Don't rename an app's file: Argo CD names the
  app after it, so a rename makes it a different app.
- Say what a new app is for in a `catalog.frostbit.in/purpose` annotation on its Namespace. The
  [catalog page](7-all-the-apps/catalog.yaml) finds the rest by itself.
- **An app with a web interface gets a name and a tunnel, like `dir.yaml` and `homeass.yaml`.**
  Copy the Gateway, HTTPRoute and TunnelBinding from `template/template.yaml`, so it is
  `<app>.frostbit.in` with a certificate, behind the Cloudflare Access sign-in. Put the external-dns
  annotation on the Gateway, not the Service, or two records fight over the name. Add the name to
  `published:` in `.github/validate/rules.yaml`. Only the owner decides that an app is home network
  only; an agent doesn't choose it as a safe default. When he does, skip the TunnelBinding and say in
  the file that he asked and why. If he hasn't said, give it the name and the tunnel.
- A web page that runs outside the cluster (the Pi, the Proxmox host, the router) goes in the
  [gateways chart](7-all-the-apps/gateways-with-https-backends/values.yaml) instead. That chart is
  applied by hand with `helm upgrade`, so say so in the pull request.
- Each app has its own namespace. Persistent data goes on the NFS server, under `/nfsshare/apps/<app>`.
- **Pin images as `name:version@sha256:…`.** `latest` upgrades an app when its pod restarts or moves,
  and without the version tag Renovate can't offer updates.
- A new file becomes an Argo CD app by itself and applies on merge. If the app has a database, add it
  to the manual list in `argocd/apps/apps.yaml` in the same pull request.
- A Deployment that mounts a volume uses `strategy: Recreate`.
- A placeholder other than `Secret` data needs an `ignoreDifferences` entry in
  `argocd/apps/apps.yaml`, or a sync writes it over the real value.
- The [Validate](.github/workflows/validate.yml) check enforces several of these. A new public
  hostname, or an exception to a rule, goes in `.github/validate/rules.yaml`; say so in the pull request.
- Apps don't need a copy of the Cloudflare token for certificates: the `cloudflare-issuer`
  ClusterIssuer reads the one in `cert-manager`. Only `ddns` declares its own, because it calls
  Cloudflare itself.
- Real secrets are never committed. They come from Google Secret Manager
  ([argocd/external-secrets](argocd/external-secrets/README.md)) or are created by hand.
- LoadBalancer addresses come from the Cilium pool in `3-k8s-setup/files/lb-pool.yaml`.
- An app whose code lives elsewhere gets a short folder with a link, such as `screenhub/`
  ([milagrofrost/screen-hub](https://github.com/milagrofrost/screen-hub), which packages its code,
  so it has its own Application in `argocd/apps/screenhub.yaml` instead of a file here).

## Publishing to the internet

- A `TunnelBinding` puts an app on the internet. The Cloudflare Access application for the whole
  domain is what asks for a Google sign-in; some hostnames are deliberately excepted. Check the
  current rules before assuming a new name is protected, above all for an app with no login.
- A test from the home network does not show what the internet sees. Check from outside, such as a
  phone with Wi-Fi off.
- **Anything that speaks HTTP or HTTPS gets the same external setup**: a status page, a dashboard or an
  API gets the Gateway, HTTPRoute and TunnelBinding from `template/template.yaml`, not just a LoadBalancer
  address. Every published name is behind the Cloudflare Access sign-in by default. The home network
  bypasses Access, so you can't prove it from here. The [Access check](.github/workflows/access-check.yml)
  does: once a day, and when `7-all-the-apps/` changes, it asks each published name for its front page from
  GitHub's network, signed out. It reads every `fqdn:` in the app files, so a new TunnelBinding is covered
  automatically, and the log ends with a smiley only when every name asked for a sign-in. Run it after a
  merge (`workflow_dispatch`) to get the proof.

## Oddities

- Cilium replaces kube-proxy. kubeadm installs kube-proxy by default, so upgrades need
  `--skip-phases addon/kube-proxy`.
- Read [the upgrade notes](3-k8s-setup/upgrade-notes-2026-11.md) before upgrading anything: versions
  of Kubernetes, Cilium and Gateway API move together.
- Check certificate expiry before rebooting a node.
- Home Assistant uses host networking and keeps SQLite on NFS, which has been corrupted more than
  once. Back it up before stopping it.
- Home Assistant is a plain container, so it has no add-ons. Its configuration lives on the NFS
  share, not in this repo.
- Velero backups do **not** include the app data on NFS.
- `1-packer` targets a newer Kubernetes than the VM template that has actually been built.
- external-dns runs an old image that no longer gets updates.

The dated notes in `claude-to-the-rescue/` explain how several of these were found. Versions and
status in them may have moved on, so check the cluster.

## Review guidelines

For reviewers of pull requests, including Codex.

- Treat as serious: a secret or private detail, an image without a version and digest, a new
  `TunnelBinding` (it puts an app on the internet), a new entry in `.github/validate/rules.yaml`, or
  anything that would delete or orphan data.
- Check new and changed app files against the rules above and [UPDATES.md](UPDATES.md).
- For an image update, treat a new major version as serious, and any version change to an app with a
  database or to Home Assistant as needing a backup first.
- If you could not see what changed inside an image, say so. Don't guess.
