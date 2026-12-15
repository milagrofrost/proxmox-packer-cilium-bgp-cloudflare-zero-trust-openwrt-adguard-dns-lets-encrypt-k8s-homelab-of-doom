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