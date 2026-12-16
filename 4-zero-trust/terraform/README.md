# Cloudflare Zero Trust, with Terraform

Puts one Cloudflare Access application in front of every hostname on your domain, and lets in only the
email addresses you list. The API token is created in [the Zero Trust step](../README.md).

## Quick start

```sh
cp terraform.tfvars.example terraform.tfvars    # then fill in the four values below
terraform init
terraform plan      # read it before you apply
terraform apply
```

## Variables

| Variable | What it is |
|---|---|
| `cloudflare_account_id` | Your Cloudflare account ID |
| `cloudflare_api_token` | The token from the step above. Keep `terraform.tfvars` out of git: it is already ignored |
| `cloudflare_zone` | Your domain, such as `example.com` |
| `allowed_emails` | The people who may sign in: a list of `{ email = { email = "..." } }`, see the example file |

## What it creates

- **`cloudflare_zero_trust_access_group`:** the group of allowed emails.
- **`cloudflare_zero_trust_access_application`:** one application for `*.<your domain>`, with a 24 hour session.
- **`cloudflare_zero_trust_access_policy`:** allows that group into the application.
- **A second application, for `argocd.<your domain>/api/webhook`,** with a bypass policy for GitHub's webhook addresses, so GitHub can tell
  Argo CD about a push. Argo CD checks the webhook's secret itself. Leave it out if you don't use webhooks.
- A lookup of your zone (`cloudflare_zones`), which creates nothing.

A daily [access check](../access-check/README.md) tests every published hostname from the outside, and
reports any that don't ask for a sign-in. A [config check](../access-config-check/README.md) compares who
may sign in with this code, reading the group and policy from Cloudflare.

## With Semaphore (optional)

Same idea as the [Proxmox Terraform](../../semaphore/README.md) templates: one to apply, one to watch.

1. **Check the state first.** The `-backend-config=path=` in `TF_CLI_ARGS_init` must point at the real
   state file on the Semaphore machine (here `/var/lib/semaphore/tfstate/cloudflare.tfstate`). An empty
   one makes the first plan try to create everything again.
2. **Apply template:** type Terraform, path `4-zero-trust/terraform`, a `default` workspace inventory,
   and a variable group with the `TF_VAR_*` values and `TF_CLI_ARGS_init`, but **not**
   `TF_CLI_ARGS_plan=-detailed-exitcode`. With it, a plan that finds changes exits non-zero and the run
   fails before you can confirm. Read the plan, then confirm.
3. **Drift template (optional):** the same path, with the variable group that does have
   `-detailed-exitcode`. Run it by hand. **Don't schedule it:** this provider always reports one change on
   the policy, so a nightly plan would fail every night. The nightly
   [config check](../access-config-check/README.md) does that job.
4. Refresh [settings.json](../../semaphore/settings.json) afterwards, as the Semaphore README says.

Apply from one place only. The state is a single file, so applying from a laptop as well splits it.

## Good to know

- **The state file is the only record of what Terraform made.** It is a local `terraform.tfstate` here
  (ignored by git), so back it up. To keep it somewhere else, such as a server that runs scheduled checks,
  set its path when you initialise, and leave `provider.tf` alone:
  `TF_CLI_ARGS_init="-backend-config=path=/path/to/cloudflare.tfstate" terraform init`
- **Passing `allowed_emails` as an environment variable** (`TF_VAR_allowed_emails`) works too. Write it as
  one line: `[{email={email="a@example.com"}},{email={email="b@example.com"}}]`.
- **The provider is pinned to `5.0.0-alpha1`.** It is an alpha, and later 5.x releases changed attribute
  names. Run `terraform plan` and read it before moving to a newer one.
- **Unsupported attribute errors** usually mean the provider version doesn't match the code.
