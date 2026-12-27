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

## Upgrade check

A second check, [Upgrade check](.github/workflows/upgrade-check.yml), runs on pull requests that change an
image version. It posts one comment with what it found and fails when something looks risky:

- **Release notes.** It reads the upstream releases between the old and new version (where they live is
  listed in [sources.json](.github/upgrade-check/sources.json)) and looks for breaking-change wording such as
  "BREAKING", "migration required" or "before upgrading". A new major version also counts, except for
  apps numbered by date. Images that are not in `sources.json` (postgres, python, ...) get no note scan.
- **Vulnerabilities.** Trivy scans the old and the new image and reports CRITICAL or HIGH findings that have
  a fix and are new in the new image. If the scan can't run, the change is held too.

Renovate won't merge a pull request with a failing check, so a risky tier 1 or 2 upgrade waits for you. To let
one through, read the comment and add the `upgrade-check-ok` label. It only reads the notes and scans; it
can't tell whether a breaking change affects your setup, so a held upgrade is a prompt to look, not a verdict.
Weak wording ("removed", "deprecated", "migrated") is not enough to hold anything.

To try it on an existing pull request, run the workflow by hand with the pull request's number.

## Which apps wait for Sync

| App | Why | Before pressing Sync |
|---|---|---|
| `homeass` | A new version can change its database | Back up |
| `influxdb` | An upgrade can change how it stores the speed test history | Back up |
| `mybibliotheca`, `mybibliotheca-db` | The same | Back up |
| `unifi` | An upgrade can change its MongoDB data | Download a backup in its settings |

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
from a backup too. The steps are in [RESTORE.md](RESTORE.md); the database restores have been drilled into scratch copies,
but never over a live app.

## Still done by hand

- The `gateways` Helm chart (`7-all-the-apps/gateways-with-https-backends`), so merging its `nginx`
  update changes nothing in the cluster.
- Cluster parts in `3-k8s-setup`. Read the upgrade notes first.
- Argo CD itself: `kubectl apply --server-side -k argocd/install`.
- Removing things. Nothing is pruned, so deleting from the repo leaves it running.
