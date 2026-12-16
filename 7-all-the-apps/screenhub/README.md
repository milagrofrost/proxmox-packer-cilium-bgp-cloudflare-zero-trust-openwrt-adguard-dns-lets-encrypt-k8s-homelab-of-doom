# Screen Hub

Sends video, pictures, text, AI pictures and speech to Roku TVs from Home Assistant.

Two pods in the `screenhub` namespace: the hub, and Whisper for speech to text. The code,
manifests, Home Assistant entries and rebuild steps live in their own repo:
**[milagrofrost/screen-hub](https://github.com/milagrofrost/screen-hub)**

Argo CD applies it from that repo, through [argocd/apps/screenhub.yaml](../../argocd/apps/screenhub.yaml).
A push to its `main` applies by itself (a webhook tells Argo CD), and anything deleted from that repo is
deleted in the cluster too (prune is on, since it has no persistent volumes).

It uses the Cilium load balancer pool from section 3, the NFS server from section 6 and the
[Home Assistant](../homeass.yaml) deployment in this folder.

It is on the internet as `screenhub.frostbit.in`, through the `TunnelBinding` in its own repo. The app has no
login of its own: the Cloudflare Access sign-in in front of it is the only protection. The nightly
[access check](../../4-zero-trust/access-check/check.py) lists the name, so a gap in Access gets reported.
