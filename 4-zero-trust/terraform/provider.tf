terraform {
  # State is a local file by default. To keep it somewhere else (for example on the machine running
  # Semaphore), leave this block as it is and set the path at init time:
  #   TF_CLI_ARGS_init="-backend-config=path=/var/lib/semaphore/tfstate/cloudflare.tfstate"
  backend "local" {}

  required_providers {
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "5.0.0-alpha1"
    }
  }
}

provider "cloudflare" {
  api_token = var.cloudflare_api_token
}
