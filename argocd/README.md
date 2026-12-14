# Argo CD

Argo CD runs in the cluster, reads this repo and applies what has been merged to `main`.
Renovate opens a pull request, a person merges it, Argo CD applies it.

## Rules

- **One Application per app**, in `apps/`, each reading one file from `7-all-the-apps`.
- **Secrets in the repo are placeholders.** Every Application ignores `Secret` data and sets
  `RespectIgnoreDifferences=true`. Check a file for other placeholders (`claim-…`, `xxxx`) before
  adding it.
- **No pruning.** Removing something from the repo does not delete it from the cluster.
- **Apps with data stay on manual sync** (Home Assistant, mybibliotheca, mosquitto and the like), so
  they can be backed up first. Apps without data may sync automatically once proven.
- **Cluster parts stay manual:** Cilium, Gateway API, address pools and everything in `3-k8s-setup`.
- The web page is on the home network only. Don't add a `TunnelBinding`.

Single sign-on (`dex`) and notifications are switched off to save memory.

## Install or upgrade

    kubectl apply --server-side -k argocd/install
    kubectl apply -f argocd/apps/

Argo CD does not update itself. To upgrade, change the version and the image digests in
`install/kustomization.yaml`.

The first password for `admin` is in the `argocd-initial-admin-secret` Secret. Change it after signing
in, then delete that Secret.

## Plan

1. `draw`, manual sync (done).
2. Other apps without data.
3. Apps with data, manual sync.
4. The `gateways` chart, which was installed with Helm, last.
