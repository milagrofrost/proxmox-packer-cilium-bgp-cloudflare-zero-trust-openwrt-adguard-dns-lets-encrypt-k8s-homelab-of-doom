# Argo CD

Argo CD runs in the cluster, reads this repo and applies what has been merged to `main`.
Renovate opens a pull request, a person merges it, Argo CD applies it.

> ⚠️ **Following this repo to build your own cluster? Don't apply `apps/` as it is.**
> It points at **this** repo, so your cluster would run my apps, and my future changes would reach
> it too. Fork the repo first, change `repoURL` in `apps/apps.yaml` (twice) and `apps/root.yaml` to
> your fork, and remove the files in `7-all-the-apps` that you don't want. The ones you keep still
> hold my domain and addresses.

## Rules

- **One file, one app.** `apps/apps.yaml` makes an Application for every file in `7-all-the-apps`,
  named after the file. Add a file, merge it, and it shows up in Argo CD.
- **Secrets in the repo are placeholders.** `Secret` data is ignored, with
  `RespectIgnoreDifferences=true`. Any other placeholder (`claim-…`, `xxxx`) needs its own entry in
  `ignoreDifferences` before the app is synced, as `PLEX_CLAIM` has.
- **No pruning.** Removing something from the repo does not delete it from the cluster.
- **Merged changes apply by themselves**, except for `homeass`, `mybibliotheca`, `mybibliotheca-db`
  and `plex`, which wait for **Sync**. Back up apps with databases before
  pressing it. The list is in `apps/apps.yaml`. Changes made by hand are not reverted.
- **Cluster parts stay manual:** Cilium, Gateway API, address pools and everything in `3-k8s-setup`.
- The web page is on the internet as `argocd.frostbit.in` (`install/external.yaml`), behind the Cloudflare
  Access sign-in, and on the home network by its own address. Argo CD's own `admin` login is a second
  lock. The `argocd` command line won't get through Access; use `--port-forward` or the home address.

Single sign-on (`dex`) and notifications are switched off to save memory.

## Install or upgrade

    kubectl apply --server-side -k argocd/install
    kubectl apply -f argocd/apps/

The second command is needed only once. After that the `argocd-apps` Application applies merged
changes to `apps/` by itself.

Argo CD does not update itself. To upgrade, change the version and the image digests in
`install/kustomization.yaml`.

The first password for `admin` is in the `argocd-initial-admin-secret` Secret. Change it after signing
in, then delete that Secret.

## Still to do

- The `gateways` chart, which was installed with Helm, is not in Argo CD yet.
