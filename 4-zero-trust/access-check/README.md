# Access check

A GitHub Action runs [check.py](check.py) once a day. It requests every published hostname without
signing in, and sends a Telegram message naming any that Cloudflare Access didn't stop, or that it
couldn't check. No message means everything asked for a sign-in.

The run's output ends with a smiley 🙂 when everything asked for a sign-in. No smiley means
something didn't, or couldn't be checked.

This repo is public, so the run's log never names a hostname, and a finding doesn't fail the run.
A failed run means the check itself didn't work.

## Setup

Add the secrets (each command asks for the value):

    gh secret set TELEGRAM_BOT_TOKEN
    gh secret set TELEGRAM_CHAT_ID

For hostnames that are meant to be open, add them, separated by spaces, to `ACCESS_CHECK_OPEN`.

## What it covers

- `TunnelBinding` names in `7-all-the-apps` and the gateways chart's values, plus the `EXTRA` list
  in the script. A tunnel added by hand isn't checked until you list it there.
- Only the front page of each name. A rule that opens some other path isn't noticed.
- Running it at home reports everything as open if your connection is allowed to skip the sign-in.

GitHub switches scheduled workflows off after 60 days without activity in a public repo, and emails
you when it does.
