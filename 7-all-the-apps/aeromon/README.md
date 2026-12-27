# AeroMon

Watches the Aerohive access points, in the house and the barn: clients, roaming, signal, channels and syslog.

One pod in the `aeromon` namespace. The code and manifests live in their own repo:
**[milagrofrost/aeromon](https://github.com/milagrofrost/aeromon)**

Argo CD applies it from that repo, through [argocd/apps/aeromon.yaml](../../argocd/apps/aeromon.yaml).
A push to its `main` applies by itself, within the hour. Nothing is pruned.

It is on the internet as `aeromon.frostbit.in`, through the `TunnelBinding` in its own repo. The page has no
login of its own: the Cloudflare Access sign-in in front of it is the only protection. The nightly
[access check](../../4-zero-trust/access-check/check.py) lists the name, so a gap in Access gets reported.

The access points' login and SNMP community are `aeromon-ssh-login` in Google Secret Manager. History is
in `/nfsshare/apps/aeromon` on the NFS server, with a daily copy in `backup/`.
