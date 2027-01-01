# Recording who talks to whom

Network policies are written from what the cluster really does. This has each Cilium agent keep an hourly
summary of connections, using the Helm values in [files/cilium-flow-export.yaml](files/cilium-flow-export.yaml).
It blocks nothing.

## Turn it on

From the repo root:

```sh
helm upgrade cilium cilium/cilium --version 1.20.4 -n kube-system --reuse-values -f 3-k8s-setup/files/cilium-flow-export.yaml
kubectl -n kube-system rollout status ds/cilium
```

This restarts the Cilium agents, two nodes at a time. Traffic already flowing carries on, but a pod that
starts while its node's agent is down waits for it. Check certificate expiry and node health first, as
for any Cilium change.

## Check it works

The first records appear after an hour. On any agent:

```sh
kubectl -n kube-system exec ds/cilium -c cilium-agent -- sh -c 'tail -n 3 /var/run/cilium/hubble/events.log'
```

Each connection line has `"flow"` in it, with the source, the destination, the port, the verdict and, under
`aggregate`, a count. The file also holds Cilium's own `agent_event` lines; ignore them. If there is still
no `"flow"` line after an hour, look for `hubble` errors in the agent's log.

## Collect

Leave it for at least a week, so weekday jobs, nightly backups and a weekend are all in it. The files on a
node are in its memory, so a reboot loses them. [flow-records](../7-all-the-apps/flow-records.yaml) copies
them every hour to `/nfsshare/apps/flow-records/<node>/<boot id>/` on the NFS server, through
2026-12-30. A reboot then loses at most the last two hours.

The copies name addresses on the home network and on the internet, so keep them out of this repo.

A week does not show everything: certificate renewals, restores and anything rarely used still need
their own rules, taken from the app's configuration.

When the week is over, delete `7-all-the-apps/flow-records.yaml` and its line in
`.github/validate/rules.yaml`. Argo CD leaves running things alone when a file is removed, so also run
(the copies stay on the NFS server):

```sh
kubectl -n argocd delete application flow-records --ignore-not-found
kubectl delete namespace flow-records
kubectl delete pv nfs-flow-records
```

## Policies written from it

Each is a `CiliumNetworkPolicy` named `web-only` at the end of the app's file: `code`, `dir`, `draw`,
`hatch`, `it-tools`, `pairdrop` and `pdf`. To see what one blocks, on any node:

```sh
kubectl -n kube-system exec ds/cilium -c cilium-agent -- hubble observe --namespace it-tools --verdict DROPPED
```

That shows only the traffic through that agent's node, so pick the agent on the app's node. To undo a
policy, revert its commit and then delete it, because Argo CD doesn't prune:
`kubectl -n it-tools delete ciliumnetworkpolicy web-only`.

## Turn it off

```sh
helm upgrade cilium cilium/cilium --version 1.20.4 -n kube-system --reuse-values --set hubble.export.static.enabled=false
kubectl -n kube-system rollout status ds/cilium
```
