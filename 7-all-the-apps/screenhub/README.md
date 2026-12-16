# Screen Hub

Sends video, pictures, text, AI pictures and speech to Roku TVs from Home Assistant.

Two pods in the `screenhub` namespace: the hub, and Whisper for speech to text. The code,
manifests, Home Assistant entries and rebuild steps live in their own repo:
**[milagrofrost/screen-hub](https://github.com/milagrofrost/screen-hub)**

Argo CD applies it from that repo, through [argocd/apps/screenhub.yaml](../../argocd/apps/screenhub.yaml).
It waits for **Sync** until you turn on automatic sync there.

It uses the Cilium load balancer pool from section 3, the NFS server from section 6 and the
[Home Assistant](../homeass.yaml) deployment in this folder. It has no login, so keep it on your LAN.
