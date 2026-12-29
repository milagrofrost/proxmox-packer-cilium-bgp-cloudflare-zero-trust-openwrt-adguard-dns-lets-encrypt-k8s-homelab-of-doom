data "cloudflare_zones" "default" {
  name = var.cloudflare_zone
}


resource "cloudflare_zero_trust_access_group" "default" {
  account_id = var.cloudflare_account_id
  name       = "Default Group"

  include = var.allowed_emails
}

resource "cloudflare_zero_trust_access_application" "default" {
  zone_id                   = data.cloudflare_zones.default.result[0].id
  name                      = "Default Application"
  domain                    = "*.${var.cloudflare_zone}"
  type                      = "self_hosted"
  session_duration          = "24h"
  auto_redirect_to_identity = false
}

# Allow everyone in the Default Group (the emails in allowed_emails) to reach the application
resource "cloudflare_zero_trust_access_policy" "default" {
  account_id = var.cloudflare_account_id
  app_id     = cloudflare_zero_trust_access_application.default.id
  name       = "Default Policy"
  precedence = "100"
  decision   = "allow"

  # An access group is referenced as a `group`. An `email_list` is a different thing, and pointing it at
  # a group's id never matches what Cloudflare stores, so every plan would show a change.
  include = [{
    group = {
      id = cloudflare_zero_trust_access_group.default.id
    }
  }]
}

# GitHub can't sign in with Google, so Argo CD's webhook path skips the sign-in. Cloudflare picks the
# most specific application, so everything else on argocd.<domain> still asks. Argo CD itself checks
# the webhook's signature with a shared secret (see argocd/README.md), so a request without it is refused. Only GitHub's addresses get through the bypass.
# GitHub's webhook sender addresses, from https://api.github.com/meta (the "hooks" list). They change
# now and then: if GitHub's Recent Deliveries start failing, refresh this list and apply.
locals {
  github_hook_ips = [
    "9.234.106.48/28",
    "9.234.98.160/28",
    "9.234.98.176/28",
    "192.30.252.0/22",
    "185.199.108.0/22",
    "140.82.112.0/20",
    "143.55.64.0/20",
    "2a0a:a440::/29",
    "2606:50c0::/32",
  ]
}

resource "cloudflare_zero_trust_access_application" "argocd_webhook" {
  zone_id                   = data.cloudflare_zones.default.result[0].id
  name                      = "Argo CD webhook"
  domain                    = "argocd.${var.cloudflare_zone}/api/webhook"
  type                      = "self_hosted"
  session_duration          = "24h"
  auto_redirect_to_identity = false
}

resource "cloudflare_zero_trust_access_policy" "argocd_webhook" {
  account_id = var.cloudflare_account_id
  app_id     = cloudflare_zero_trust_access_application.argocd_webhook.id
  name       = "Argo CD webhook bypass"
  precedence = "100"
  decision   = "bypass"

  include = [for range in local.github_hook_ips : { ip = { ip = range } }]
}

# The same for Semaphore, so a push to GitHub can start a job. Only the integration addresses skip the
# sign-in; Semaphore checks each call's signature (see semaphore/README.md).
resource "cloudflare_zero_trust_access_application" "semaphore_webhook" {
  zone_id                   = data.cloudflare_zones.default.result[0].id
  name                      = "Semaphore webhook"
  domain                    = "semaphore.${var.cloudflare_zone}/api/integrations"
  type                      = "self_hosted"
  session_duration          = "24h"
  auto_redirect_to_identity = false
}

resource "cloudflare_zero_trust_access_policy" "semaphore_webhook" {
  account_id = var.cloudflare_account_id
  app_id     = cloudflare_zero_trust_access_application.semaphore_webhook.id
  name       = "Semaphore webhook bypass"
  precedence = "100"
  decision   = "bypass"

  include = [for range in local.github_hook_ips : { ip = { ip = range } }]
}
