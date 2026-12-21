# Secrets

The values live in Google Secret Manager. This repo only names them, in an `ExternalSecret`, and the
[External Secrets Operator](https://external-secrets.io) writes the Kubernetes Secret.

## Set up (once, after a rebuild, and after a signing key change)

```powershell
gcloud auth login
```

```powershell
./argocd/external-secrets/setup-google.ps1 -Project <project-id>
```

Commit what it writes into `store.yaml`, and merge. Argo CD installs the operator.
Check it with `kubectl get clustersecretstore google`, which should say `Valid`.

## Adding a secret

1. Create it in Secret Manager, named `<namespace>-<secret name>`. A secret that several apps share
   is just `<secret name>`, and each namespace that uses it is listed in
   [guards.yaml](../apps/guards.yaml), which refuses any other name. A secret with several keys is one JSON object,
   so it counts once. One that is already in the cluster can be copied without showing it:

   ```powershell
   ./argocd/external-secrets/copy-to-google.ps1 -Namespace <namespace> -Name <secret name>
   ```
2. Put an `ExternalSecret` with that `<secret name>` in the app's file, pointing at the `google` store.

## Details

- An app's `ExternalSecret` is in its file in `7-all-the-apps`. Those for cluster parts (Velero,
  Cloudflare, AdGuard) and for Screen Hub are in [`cluster.yaml`](cluster.yaml).
- The Cloudflare tunnel's credentials stay with cloudflare-operator, which creates them.
- There is no Google key. The operator signs in with
  [Workload Identity Federation](https://cloud.google.com/iam/docs/workload-identity-federation-with-kubernetes):
  Google trusts short-lived tokens that the cluster signs for one ServiceAccount, and lets it read
  only. Google holds a copy of the cluster's public signing keys, so a rebuild or a new signing key
  stops syncing until the script runs again. Secrets already in the cluster stay.
- Argo CD's webhook secret and notification values, and velero-ui's two Secrets, are merged into
  Secrets their installers make. velero-ui reads its admin password at start, so restart `vui-api`
  after changing it.
- Secrets not moved yet are still made by hand.
