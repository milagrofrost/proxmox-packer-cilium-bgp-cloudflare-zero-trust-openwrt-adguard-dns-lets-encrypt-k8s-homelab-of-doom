# Access config check

Asks Cloudflare who is allowed in and compares the answer with the Terraform in
[../terraform](../terraform). It needs a read-only token and changes nothing.

The [access check](../access-check/README.md) asks "does each hostname still ask for a sign-in?". This
one asks "who may sign in?". Run both.

## Run it

It reads the same four variables Terraform does:

    export TF_VAR_cloudflare_api_token=...      # the read-only token below
    export TF_VAR_cloudflare_account_id=...
    export TF_VAR_cloudflare_zone=example.com
    export TF_VAR_allowed_emails='[{email={email="..."}}]'
    export ACCESS_EXTRA_POLICIES=...            # optional, see below
    python3 check_config.py

Exit `0` means everything matches, `1` means something differs (each line says what), `2` means the
check itself couldn't run. Python 3 is enough, nothing to install.

## Run it nightly in Semaphore

Make a template of type Python (or Bash running `python3`) for `4-zero-trust/access-config-check/check_config.py`,
with the variable group your Terraform drift check already uses, and give it a schedule. Any non-zero exit
fails the run, which sends the alert. See [semaphore](../../semaphore/README.md).

## Policies you added on purpose

A policy on the application that Terraform doesn't create, such as a bypass for your home network, is
flagged. To say it belongs, list its name (comma-separated if there are several) in
`ACCESS_EXTRA_POLICIES`, in the Semaphore variable group. Any other new policy is still flagged. It
matches names only, so it won't notice if a listed policy's rules change.

## The token

Create it in the Cloudflare dashboard under My Profile > API Tokens, with only:

- Account > Access: Apps and Policies > **Read**
- Account > Access: Organizations, Identity Providers, and Groups > **Read**
- Zone > Zone > **Read**, for your zone

## What it checks

- The group allows exactly the addresses in `allowed_emails`, and has no other kind of rule.
- The application is still for `*.<your domain>`, with its 24 hour session.
- The application has one policy, which allows only that group.

It doesn't check other applications, such as the ones that are open on purpose, and it doesn't look at
who has signed in. The names it expects are copied from [main.tf](../terraform/main.tf), and its test fails
if the two stop matching.

Terraform's own `plan` would do this job, but the provider this repo pins (`5.0.0-alpha1`) always reports
one difference on the policy, and every newer release rejects the current code. This check doesn't depend
on the provider.

The output names any unexpected address, so keep it out of public logs.
