# Extracurriculars

Extras to try once the cluster is running.

| Extra | What it covers |
|---|---|
| [ArgoCD](argocd/README.md) | A first try at GitOps with Argo CD. What this lab runs today is in [argocd/](../argocd/README.md) |
| [Internal app, external access](internal-app-external-access/README.md) | Exposing the Hubble UI, or any app that serves HTTPS itself, through an Nginx proxy that a Helm chart deploys |
| [NFS backend storage](nfs-backend-storage/README.md) | Using an NFS server for the cluster's persistent volumes (the apps in [7-all-the-apps](../7-all-the-apps/README.md) keep their data on one) |
