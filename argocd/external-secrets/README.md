# Secrets

The values live in Google Secret Manager. This repo only names them, in an `ExternalSecret`, and the
[External Secrets Operator](https://external-secrets.io) writes the Kubernetes Secret.

## Set up (once, and after a rebuild)

```powershell
gcloud auth login
```

```powershell
./argocd/external-secrets/setup-google.ps1 -Project <project-id>
```

Commit the project ID it writes into `store.yaml`, and merge. Argo CD installs the operator.
Check it with `kubectl get clustersecretstore google`, which should say `Valid`.

## Adding a secret

1. Create it in Secret Manager, named `<namespace>-<secret name>`, or just `<secret name>` if
   several apps share it. A secret with several keys is one JSON object, so it counts once. One that
   is already in the cluster can be copied without showing it:

   ```powershell
   ./argocd/external-secrets/copy-to-google.ps1 -Namespace <namespace> -Name <secret name>
   ```
2. Put an `ExternalSecret` in the app's file, pointing at the `google` store.

## Details

- An app's `ExternalSecret` is in its file in `7-all-the-apps`. Those for cluster parts (Velero,
  Cloudflare, AdGuard) and for Screen Hub are in [`cluster.yaml`](cluster.yaml).
- The Cloudflare tunnel's credentials stay with cloudflare-operator, which creates them.
- The only Secret made by hand is `external-secrets/gcpsm-credentials`, a read-only key. Losing it
  costs nothing: delete it and run the script again for a new one.
- Argo CD's webhook secret and notification values, and velero-ui's two Secrets, are merged into
  Secrets their installers make. velero-ui reads its admin password at start, so restart `vui-api`
  after changing it.
- Secrets not moved yet are still made by hand.
