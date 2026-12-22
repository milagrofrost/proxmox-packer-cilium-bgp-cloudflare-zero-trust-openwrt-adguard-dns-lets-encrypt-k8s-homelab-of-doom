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

Each line has the source, the destination, the port, the verdict and, under `aggregate`, a count. If the
file is not there after an hour, look for `hubble` errors in the agent's log.

## Collect

Leave it for at least a week, so weekday jobs, nightly backups and a weekend are all in it. Then take a
copy from every node:

```sh
for p in $(kubectl -n kube-system get pods -l k8s-app=cilium -o name); do
  kubectl -n kube-system exec $p -c cilium-agent -- sh -c 'cat /var/run/cilium/hubble/events*.log' > "flows-${p##*/}.json"
done
```

The files are in the node's memory, so **a reboot loses them**. Collect before rebooting a node. They name
addresses on the home network and on the internet, so keep them out of this repo.

A week does not show everything: certificate renewals, restores and anything rarely used still need
their own rules, taken from the app's configuration.

## Turn it off

```sh
helm upgrade cilium cilium/cilium --version 1.20.4 -n kube-system --reuse-values --set hubble.export.static.enabled=false
kubectl -n kube-system rollout status ds/cilium
```
