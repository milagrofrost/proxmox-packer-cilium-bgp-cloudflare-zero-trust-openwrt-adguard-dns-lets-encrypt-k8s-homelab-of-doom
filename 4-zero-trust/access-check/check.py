#!/usr/bin/env python3
"""Ask each published hostname for its front page, signed out, and report any that
Cloudflare Access didn't stop. Run it from outside the home network.

In GitHub Actions the log is public, so it never names a hostname: names go to
Telegram only, and a finding doesn't fail the run. The log ends with a smiley only
when every checked hostname asked for a sign-in. The run fails only if the check
itself is broken (not configured, or the alert couldn't be sent).
"""
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
APPS = REPO / "7-all-the-apps"
CHART_VALUES = APPS / "gateways-with-https-backends" / "values.yaml"
APP_FILES = [*APPS.glob("*.yaml"), APPS / "randos" / "velero-ui" / "frontend.yaml"]
# Published from somewhere else: another repo, or added by hand.
EXTRA = ["screenhub.frostbit.in", "aeromon.frostbit.in"]


def hostnames():
    names = set(EXTRA)
    # TunnelBindings written out in the app files.
    for path in APP_FILES:
        text = path.read_text(encoding="utf-8")
        names.update(re.findall(r"^\s*fqdn:\s*([a-z0-9.-]+\.[a-z]+)\s*$", text, re.M))
    # TunnelBindings the gateways chart builds from its values.
    values = CHART_VALUES.read_text(encoding="utf-8")
    domain = re.search(r"^domain:\s*(\S+)", values, re.M).group(1)
    names.update(f"{n}.{domain}" for n in re.findall(r"^    name:\s*([a-z0-9-]+)\s*$", values, re.M))
    return sorted(names)


def judge(status, location, mitigated):
    """'protected', 'open' or 'unknown' for one reply."""
    if status in (302, 303, 307):
        host = urllib.parse.urlparse(location or "").hostname or ""
        if host.endswith(".cloudflareaccess.com"):
            return "protected"
    # A bot challenge, a refusal or a server error says nothing about the sign-in.
    if mitigated or status == 403 or status >= 500:
        return "unknown"
    return "open"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def check(name):
    opener = urllib.request.build_opener(NoRedirect)
    request = urllib.request.Request(f"https://{name}/", headers={"User-Agent": "access-check"})
    for attempt in range(2):
        try:
            try:
                reply = opener.open(request, timeout=20)
            except urllib.error.HTTPError as error:
                reply = error
            with reply:
                result = judge(reply.status, reply.headers.get("Location"),
                               reply.headers.get("cf-mitigated")), str(reply.status)
        except Exception as error:
            result = "unknown", type(error).__name__
        if result[0] != "unknown" or attempt:
            return result
        time.sleep(30)


def telegram(method, **fields):
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/{method}"
    try:
        urllib.request.urlopen(url, urllib.parse.urlencode(fields).encode(), timeout=20).close()
        return True
    except Exception as error:
        # The error's text can hold the URL, and the URL holds the token.
        print("Telegram failed:", getattr(error, "code", type(error).__name__))
        return False


def main():
    public_log = os.environ.get("GITHUB_ACTIONS") == "true"
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    alerts = bool(chat and os.environ.get("TELEGRAM_BOT_TOKEN"))
    if public_log and not (alerts and telegram("getChat", chat_id=chat)):
        sys.exit("Alerts aren't set up: add the TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID secrets.")

    expected = set(re.split(r"[\s,]+", os.environ.get("ACCESS_CHECK_OPEN", "").strip()))
    names = [n for n in hostnames() if n not in expected]
    if not names:
        sys.exit("Found no hostnames to check.")
    with ThreadPoolExecutor(8) as pool:
        results = list(zip(names, pool.map(check, names)))

    lines = []
    for heading, kind in (("NO SIGN-IN:", "open"), ("Couldn't check:", "unknown")):
        found = [f"  {name} ({detail})" for name, (result, detail) in results if result == kind]
        if found:
            lines += [heading, *found]

    if alerts and lines:
        if not telegram("sendMessage", chat_id=chat, text="Access check\n" + "\n".join(lines)):
            sys.exit("Couldn't send the alert.")
    if public_log:
        summary = f"Checked {len(names)} hostnames. Anything wrong was sent to Telegram."
        if not lines:
            summary += " \U0001F642"
        print(summary)
        # Also shown on the run's page, without opening the log.
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as page:
                page.write(summary + "\n")
    else:
        print("\n".join(lines) or f"All {len(names)} hostnames ask for a sign-in.")


if __name__ == "__main__":
    main()
