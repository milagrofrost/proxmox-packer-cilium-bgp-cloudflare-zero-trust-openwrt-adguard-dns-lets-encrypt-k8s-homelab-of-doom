#!/bin/bash
# Weekly clean-up of unused container images on a Kubernetes node.
# Old app versions and retired apps leave images behind in containerd, and k8s-w1 once sat at 81%
# full because of them. Images a running container uses are never removed; a pod that later needs a
# removed image pulls it again.
set -u
ENDPOINT=unix:///run/containerd/containerd.sock
used() { df --output=pcent / | tail -1 | tr -dc '0-9'; }

echo "$(date -Is) start: / is $(used)% full, $(crictl --runtime-endpoint "$ENDPOINT" images -q | wc -l) images"
# Deleting big images is slow; the default 2 second timeout makes crictl give up part-way.
crictl --runtime-endpoint "$ENDPOINT" --timeout 10m rmi --prune
rc=$?
echo "$(date -Is) done (exit $rc): / is $(used)% full, $(crictl --runtime-endpoint "$ENDPOINT" images -q | wc -l) images"
exit "$rc"
