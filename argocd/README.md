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
  `ignoreDifferences` before the app is synced.
- **Apps are fenced in.** The `apps`, `screenhub` and `aeromon` projects ([apps/projects.yaml](apps/projects.yaml))
  keep apps out of the cluster's own namespaces and allow few cluster-wide objects.
  [apps/guards.yaml](apps/guards.yaml) lets an `ExternalSecret` ask only for `<namespace>-<its name>`.
  This limits a bad file in `7-all-the-apps`. It does not stop someone who can merge to `main`, who can
  change these files too.
- **No pruning.** Removing something from the repo does not delete it from the cluster.
- **Merged changes apply by themselves**, except for `homeass`, `influxdb`, `mybibliotheca` and `mybibliotheca-db`,
  which wait for **Sync**. Back up apps with databases before
  pressing it. The list is in `apps/apps.yaml`. Changes made by hand are not reverted.
- **Cluster parts stay manual:** Cilium, Gateway API, address pools and everything in `3-k8s-setup`.
- The web page is on the internet as `argocd.frostbit.in` (`install/external.yaml`), behind the Cloudflare
  Access sign-in, and on the home network by its own address. Argo CD's own `admin` login is a second
  lock. The `argocd` command line won't get through Access; use `--port-forward` or the home address.

## Webhook from GitHub

Argo CD asks GitHub for changes every hour as a fallback, and at once when GitHub calls its webhook.
The webhook path skips the Cloudflare sign-in (see [4-zero-trust](../4-zero-trust/terraform/README.md)),
and Argo CD refuses a call that isn't signed with the shared secret.

Two things sit **outside this repo**, in Cloudflare, and both are needed:

- The Access bypass for `argocd.frostbit.in/api/webhook`, from the Terraform above.
- A **firewall custom rule**, `argocd webhook from GitHub`, first in the list of custom rules for the
  zone (Security > Security rules). It skips the remaining custom rules for a POST to that host and path
  from GitHub's webhook addresses. Without it the "block known bots" rule stops GitHub's sender
  (`GitHub-Hookshot`) with a Cloudflare "Attention Required" page, before Access sees it. The address list
  is `local.github_hook_ips` in [main.tf](../4-zero-trust/terraform/main.tf), and the two must match.

If deliveries in GitHub's Recent Deliveries start failing with a 403 and that page, check this rule's list
against `https://api.github.com/meta` (the `hooks` entry).

The secret is kept in Google Secret Manager (`argocd-argocd-secret`, see
[external-secrets](external-secrets/README.md)), which fills it in. To set up a new one, do this and save
the value there too, or it is overwritten within an hour:

1. Make a secret and keep it out of git:

       SECRET=$(openssl rand -hex 20)
       kubectl -n argocd patch secret argocd-secret --type merge \
         -p "{\"stringData\":{\"webhook.github.secret\":\"$SECRET\"}}"
       kubectl -n argocd rollout restart deploy argocd-server

2. In the GitHub repo, Settings > Webhooks > Add webhook: payload URL `https://argocd.frostbit.in/api/webhook`,
   content type `application/json`, the same secret, and only the **push** event.

3. Under Recent Deliveries, a green tick means it got through. Merge something and the app refreshes in seconds.

Single sign-on (`dex`) is switched off to save memory.

## Notifications

Argo CD's notifications controller sends messages to Telegram, by two routes:

- **Directly**, when an app is **not healthy** or **fails to sync**. It uses Gatus's bot and chat, and works when Home Assistant
  is down. The `telegram-token` and `telegram-chat-id` keys are a copy of `token` and `chat_id` from the `telegram`
  secret in Google Secret Manager, so change both if the bot changes.
- **Through a Home Assistant webhook**, when an app is **upgraded and healthy** or has a change **waiting for a
  manual Sync** (`homeass`, `influxdb`, `mybibliotheca`, `mybibliotheca-db`).

The values in `argocd-notifications-secret` come from Google Secret Manager, so change them there. The commands
below are for making the Home Assistant ones the first time. The rules are in
[install/notifications-cm.yaml](install/notifications-cm.yaml), which you apply by hand (see
[Install or upgrade](#install-or-upgrade)). Two things for the second route sit **outside this repo**:

1. **The Home Assistant automation.** Copy [notifications-homeass-automation.yaml](notifications-homeass-automation.yaml)
   into Home Assistant, with a new secret `WEBHOOK_ID` (`openssl rand -hex 24`) and your Telegram notify entity.
2. **The address Argo CD calls**, which holds that id, so it stays out of git:

       kubectl -n argocd patch secret argocd-notifications-secret --type merge \
         -p '{"stringData":{"homeass-webhook-url":"http://service.homeass.svc.cluster.local:8123/api/webhook/WEBHOOK_ID"}}'
       kubectl -n argocd rollout restart deploy argocd-notifications-controller

To check it, send a test notice (the first line is the template, then an app) and look at the controller log if
nothing arrives:

    kubectl -n argocd exec deploy/argocd-notifications-controller -- \
      argocd admin notifications template notify app-degraded gatus --recipient telegram
    kubectl -n argocd logs deploy/argocd-notifications-controller

Things to know:

- **If Home Assistant is down, the upgraded and waiting-for-Sync messages are lost.** The unhealthy and sync-failed
  ones still arrive.
- Only a sync that finished in the last 30 minutes counts as an upgrade, so switching this on doesn't announce
  every app. After a restart of the controller, an app that is still unhealthy or waiting for Sync is announced again.
- Keep the app list in `on-waiting-for-sync` in step with the manual list in [apps/apps.yaml](apps/apps.yaml).

## Auto-revert

When an app turns **Degraded within 30 minutes of an upgrade**, Argo CD's notifications ask GitHub to run the
[Auto-revert](../.github/workflows/auto-revert.yml) workflow. It opens a pull request that puts that app's file back
to what it was before the change, and adds a rule to `renovate.json` so Renovate doesn't offer the bad version again.
The pull request is labelled `auto-revert` and assigned to you. If the repository allows auto-merge it merges itself
once Validate passes; otherwise it waits for you. Merging deploys the old version.

It will **not** revert `homeass`, `influxdb`, `mybibliotheca`, `mybibliotheca-db`, `mosquito`, `icloudpd`, `minecraft-hub` or `open-webui`
(the `STATEFUL` list in [auto_revert.py](../.github/auto-revert/auto_revert.py)): a new version of those may have changed
their data, which putting the image back won't undo. You still get the Telegram notice, then use [RESTORE.md](../RESTORE.md).
It also refuses when the last change to the app is over 6 hours old, was itself a revert, or has been changed again since,
and it opens only one pull request per app at a time.

Setup, outside this repo:

1. Make a **fine-grained personal access token** for this repository only, with Contents and Pull requests
   *read and write*, and a short expiry you'll remember to renew.
2. Give it to GitHub Actions, and to Argo CD (each command asks for the value, so it stays out of your shell history):

       gh secret set AUTO_REVERT_TOKEN
       read -rs T && kubectl -n argocd patch secret argocd-notifications-secret --type merge \
         -p "{\"stringData\":{\"github-dispatch-token\":\"$T\"}}"; unset T

3. Optional, so reverts and Renovate's automerges don't wait for you: Settings > General > *Allow auto-merge*.
4. `kubectl apply --server-side -k argocd/install`

To test without changing anything, run the workflow by hand (Actions > Auto-revert > Run workflow) with an app name,
the current commit and **dry run** ticked. The result is on the run's summary page.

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
