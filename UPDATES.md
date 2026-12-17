# How updates work

**Merging to `main` is deploying.** Argo CD watches this repo and applies what is merged.

1. [Renovate](renovate.json) opens a pull request when a pinned image has a newer version.
2. You read it and merge it.
3. Argo CD applies it within seconds if the GitHub webhook is set up (see [argocd/README.md](argocd/README.md)), otherwise within the hour. Some apps wait for **Sync** (see below).
4. Home Assistant sends you a Telegram message when an app is upgraded, is unhealthy, or is waiting for Sync (see [argocd/README.md](argocd/README.md)). The daily health report lists waiting updates and anything that differs from the repo.

Argo CD's page is at argocd.frostbit.in, behind the Cloudflare Access sign-in. Its rules are in [argocd/README.md](argocd/README.md).
Scripts on the Proxmox host and the Pi are deployed differently: see [DEPLOYING.md](DEPLOYING.md).

## Checks before merging

Every pull request runs [Validate](.github/workflows/validate.yml): both Helm charts lint and render,
every manifest is checked against the Kubernetes and CRD schemas, and the repo's rules are applied
(pinned images, placeholder secrets, `Recreate` with volumes, host access, databases waiting for
Sync, and which hostnames go on the internet). What is allowed through is listed in
[rules.yaml](.github/validate/rules.yaml). Don't merge while it is red.

To run it yourself, with helm, kustomize, kubeconform and PyYAML installed:

    python .github/validate/validate.py

After a Kubernetes upgrade, change `KUBERNETES` in [validate.py](.github/validate/validate.py).

## Which apps wait for Sync

| App | Why | Before pressing Sync |
|---|---|---|
| `homeass` | A new version can change its database | Back up |
| `mybibliotheca`, `mybibliotheca-db` | The same | Back up |
| `plex` | The same | Check last night's snapshot of its folder |

Every other app in `7-all-the-apps` applies on merge. Most restart, with a short outage.

To back up Home Assistant and mybibliotheca right now, run this on the control plane:

    sudo /usr/local/sbin/app-db-dumps.sh

## Reading a Renovate pull request

- A **digest** update is a rebuild of the same version. It is low risk.
- A **version** update deserves a look at the release notes, above all for apps with data.
- A **major** version is only offered after you tick it on the Dependency Dashboard issue. A new
  postgres major can't read the old data without a migration, and mosquitto 2 refuses anonymous
  clients unless configured to allow them.
- Closing a pull request tells Renovate to skip that update.
- Images with no version tag are never updated.

## Rolling back

Revert the pull request. Argo CD applies the old image, or offers it for Sync. For an app without data, this
happens by itself: if it turns Degraded within 30 minutes of an upgrade, a revert pull request is opened for you
(see [argocd/README.md](argocd/README.md)).

For an app with a database this may not be enough: if the new version changed the data, restore it
from a backup too. The steps are in [RESTORE.md](RESTORE.md); they have been checked against the servers but not yet drilled.

## Still done by hand

- The `gateways` Helm chart (`7-all-the-apps/gateways-with-https-backends`), so merging its `nginx`
  update changes nothing in the cluster.
- Cluster parts in `3-k8s-setup`. Read the upgrade notes first.
- Argo CD itself: `kubectl apply --server-side -k argocd/install`.
- Removing things. Nothing is pruned, so deleting from the repo leaves it running.
