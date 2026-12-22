> 📹 **Following my YouTube video, or want the simpler setup?** Use the
> [`first-iteration`](https://github.com/milagrofrost/proxmox-packer-cilium-bgp-cloudflare-zero-trust-openwrt-adguard-dns-lets-encrypt-k8s-homelab-of-doom/tree/first-iteration)
> branch. It's this repo just after I recorded the
> [walkthrough](https://www.youtube.com/watch?v=gD1FABxaHek): the same guide plus the fixes I made that
> week, so it follows the video closely, but it's now dated (older versions). The video is also a good
> place to look if you hit the same snags I did. **This `main` branch is where the homelab is today.**

I hope you like my repo name. 😎 Shoutout to Github Co-Pilot for the assist on these docs. 🤖 And I blame Github Co-Pilot for any errors in the docs. 😅 I could never. 🙌

If you see any issues with the documentation, please create an issue 🐛 or a pull request 🛠️. I'm always looking to improve my documentation 📚 and code 💻. I'm also open to suggestions 💡 on how to improve the documentation and code. I'm always looking to learn new things and new ways to do things. 📖✨

⚠️ **Disclaimer**: This is not a production-ready setup. ⚙️ This is a homelab setup. 🏠 I'm not responsible for any issues or trauma 💥 that arise from using this setup in a production environment. Use at your own risk. 🚨

# 🏠 Homelab K8S Cluster with Cilium and Cloudflare 🛡️

Already running it? See [how things get deployed](DEPLOYING.md) and [how updates work](UPDATES.md).

Create your own Kubernetes cluster 🚀 with Cilium and Cloudflare. ☁️

The intention of this project is to not only share my code of my existing homelab 💾 but also to provide a guide on how to set up your own Kubernetes cluster with Cilium and Cloudflare. 🌐 This project is a culmination of my learnings 📚 from various sources and my own experiences. 🎓 I hope that this project will help others in their journey to learn Kubernetes and networking. 🌱

- 🕸️ Cilium for service mesh, envoy proxying, and network observability.
- 🌩️ Cloudflare for DNS and Zero Trust Access.
- 🔒 Cert-Manager for Let's Encrypt publicly signed certificates.
- 🧩 ExternalDNS for automatic DNS record creation on AdGuard Home DNS service.

![Cluster Diagram](images/diagram.png)

## 🛠️ Minimum Requirements

The bare minimum requirements to run the core services ⚙️ and not any other applications.

### Between all 3 nodes:
- 💾 10 GBs - and that's really THE minimum. You will need more if you plan to run applications on the cluster. 📦
- 🧠 Any proc if you’re going to let it idle. 💤 CPU requirements really depend on what you are going to run on the cluster after setup. ⚙️
- 🖴 20 GBs of disk space. This is the minimum for the OS and the core services. 📀 You will need more if you plan to run applications on the cluster.

### Example usage of how much core services will use:

![nodes usage](images/proxmox-dash.png)

## 🖥️ Example Hardware Configuration

- 🥧 **1x Raspberry Pi 4 8GB**  
  - 🛜 OpenWrt Router
  - 🛡️ AdGuard Home DNS
  - 🕸️ bird BGP routing
- 💻 **1x Dell m4800 Laptop - 24 GBs of RAM - 1TB SSD**  
  - 🖧 Proxmox hypervisor
    - 🖥️ 1 x k8s master VM and 2x k8s worker VMs
      - 🕸️ Cilium
      - 🧩 ExternalDNS
      - 🔒 Cert-Manager
      - 🌩️ Cloudflare tunnel operator

## 📜 Setup Instructions

Folders with a number are the guide: do them in order. Folders without one are about keeping it running.

- [📦 Dependencies](0-dependencies/README.md)  
  A small list of manual, very general steps to get the environment ready for automation. 🔧
  
- [📦 Packer](1-packer/README.md)  
  Create a Proxmox VM Ubuntu template by pulling an Ubuntu image 🌐 from the internet and installing the necessary software. 💻
  
- [🌍 Terraform](2-terraform/README.md)  
  Use the Packer template to create 3 VMs on Proxmox. 💾

- [🛡️ Kubernetes and Cilium](3-k8s-setup/README.md)  
  Set up Kubernetes and Cilium on the Proxmox VMs. ⚙️

- [🌩️ Cloudflare Zero Trust](4-zero-trust/README.md)  
  Using Terraform to set up Cloudflare Zero Trust Access. 🔐

- [🎯 My First App](5-my-first-app/README.md)  
  Deploying and troubleshooting 🛠️ a simple app on the cluster. 🚀

- [🤹‍♂️ Extracurriculars](6-extracurriculars/README.md)  
  For funsies, 😄 some extra stuff to do with the cluster. 🎉

- [🌐 All The Apps](7-all-the-apps/README.md)  
  All the apps that I have setup in my k8s cluster. 📦

- [🚑 Claude to the Rescue](claude-to-the-rescue/README.md)  
  How Claude Code got this homelab healthy again after a year or more of hobbling along. 🤖

- [🤖 Semaphore (optional)](semaphore/README.md)  
  A small web UI that runs the same Terraform and Ansible for you: nightly drift checks, click-to-apply,
  and script deploys. Set it up at the start or add it later. 🔍


## 🔀 By hand or with Semaphore

Steps 2 and 4 use Terraform, and later you will put scripts on your hosts. Do it either way:

- **By hand** is the default. Run Terraform from your PC and copy or `ansible-playbook` the scripts. Every
  README shows the commands, and there is nothing extra to install.
- **With [Semaphore](semaphore/README.md)** (optional) is a small web UI that runs the same Terraform and
  Ansible for you, on a schedule, and messages you when a server drifts from the repo. Set it up before
  step 2 or any time after. Nothing else depends on it.

[How things get deployed](DEPLOYING.md) has the one-page version.

## 🔧 Keeping it running

- [How things get deployed](DEPLOYING.md): what lives where, and how each piece gets onto its machine.
- [Add an app with Hatch](hatch/README.md): a script that writes the app file from a container image, no AI needed.
- [Runbook](RUNBOOK.md): what to do when an update or alert arrives, and the routine chores.
- [How updates work](UPDATES.md): Renovate opens a pull request, you merge, Argo CD applies it.
- [Daily report](homelab-report/README.md), [Proxmox host jobs](proxmox-host/README.md) and
  [Pi backups](pi/README.md): the scripts that watch the lab and back it up.
- [Barn Pi](barn-pi/README.md): the Tailscale subnet router at the barn, and what keeps it online.

## 👤 Who am I?

I'm a Cloud Engineer ☁️ by day and a Kubernetes admin 🕹️ by night. 🌙

I'm always looking to learn new things and new ways to do things. 📖✨
