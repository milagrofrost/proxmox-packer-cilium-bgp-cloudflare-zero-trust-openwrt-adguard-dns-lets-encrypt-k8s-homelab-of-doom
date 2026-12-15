# var.cloudflare_account_id
# var.cloudflare_api_token
# var.allowed_emails

variable "cloudflare_account_id" {
  type = string
}

variable "cloudflare_api_token" {
  type = string
}

variable "allowed_emails" {
  # The type matters: without it, a value passed as TF_VAR_allowed_emails is read as plain text.
  type = list(object({
    email = object({
      email = string
    })
  }))
}

variable "cloudflare_zone" {
  type = string
}