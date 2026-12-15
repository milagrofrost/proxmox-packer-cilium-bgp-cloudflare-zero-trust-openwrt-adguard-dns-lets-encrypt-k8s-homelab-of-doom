terraform {
  # State is a local file by default. To keep it somewhere else (for example on the machine running
  # Semaphore), leave this block as it is and set the path at init time:
  #   TF_CLI_ARGS_init="-backend-config=path=/var/lib/semaphore/tfstate/homelab.tfstate"
  backend "local" {}

  required_providers {
    proxmox = {
      source = "thegameprofi/proxmox"
      version = "2.9.15"	
    }
  }
}

provider "proxmox" {
  pm_api_url = "https://${var.proxmox_host_ip}:8006/api2/json"

  # Use an API token (recommended) OR a username and password. Leave the other pair unset.
  pm_api_token_id     = var.proxmox_api_token_id
  pm_api_token_secret = var.proxmox_api_token_secret
  pm_user             = var.proxmox_username
  pm_password         = var.proxmox_password
}
