#!/usr/bin/env python3
"""Check that Cloudflare Access still lets in exactly the people the Terraform says.

Reads the live group, application and policy from the Cloudflare API with a read-only token and
compares them with ../terraform/main.tf and the list of allowed emails. It changes nothing.

Exit status: 0 everything matches, 1 something differs (the output says what), 2 the check itself
didn't work (not configured, or the API wouldn't answer), which says nothing about Cloudflare.

It reads the same four variables Terraform does. A fifth, ACCESS_EXTRA_POLICIES, is optional: a
comma-separated list of names of policies on the application that are there on purpose (such as a
bypass for the home network). The output names any unexpected address, so keep it out of public logs.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.cloudflare.com/client/v4"

# These mirror ../terraform/main.tf. test_check_config.py fails if they drift apart.
GROUP_NAME = "Default Group"
APP_NAME = "Default Application"
APP_TYPE = "self_hosted"
SESSION = "24h"
POLICY_NAME = "Default Policy"
POLICY_DECISION = "allow"

# Optional. See the top of this file.
EXTRA_POLICIES = "ACCESS_EXTRA_POLICIES"

NEEDED = (
    "TF_VAR_cloudflare_api_token",
    "TF_VAR_cloudflare_account_id",
    "TF_VAR_cloudflare_zone",
    "TF_VAR_allowed_emails",
)


class CantCheck(Exception):
    """The check itself didn't work, so it says nothing about what Cloudflare holds."""


def api_errors(body):
    try:
        text = "; ".join(f"{e.get('code')}: {e.get('message')}" for e in body.get("errors") or [])
    except AttributeError:
        text = ""
    return text or "no detail"


def make_get(token):
    """A function that fetches one API path and returns the parsed reply, or raises CantCheck."""

    def get(path, params=None):
        url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
        request = urllib.request.Request(
            url, headers={"Authorization": "Bearer " + token, "User-Agent": "access-config-check"}
        )
        problem = "no reply"
        for attempt in range(3):
            try:
                with urllib.request.urlopen(request, timeout=20) as reply:
                    body = json.load(reply)
            except urllib.error.HTTPError as error:
                try:
                    detail = api_errors(json.load(error))
                except ValueError:
                    detail = "no detail"
                problem = f"HTTP {error.code} ({detail})"
                if error.code != 429 and error.code < 500:
                    break  # a refusal won't change on a second try
            except (urllib.error.URLError, TimeoutError, ValueError) as error:
                problem = type(error).__name__
            else:
                if body.get("success"):
                    return body
                problem = "the API said no (" + api_errors(body) + ")"
                break
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
        raise CantCheck(f"{path}: {problem}")

    return get


def list_all(get, path):
    """Every entry of a list endpoint, following the pages."""
    items = []
    for page in range(1, 21):
        body = get(path, {"page": page, "per_page": 50})
        batch = body.get("result") or []
        items.extend(batch)
        total = (body.get("result_info") or {}).get("total_count")
        if not batch or (total is not None and len(items) >= total) or (total is None and len(batch) < 50):
            return items
    raise CantCheck(f"{path}: more than 1000 entries")


def parse_emails(text):
    """The addresses in allowed_emails, written the way Terraform reads it from the environment
    (or as JSON), lowercased."""
    text = (text or "").strip()
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if data is not None:
        try:
            found = [item["email"]["email"] for item in data]
        except (KeyError, TypeError):
            raise CantCheck("allowed_emails is not a list of {email = {email = ...}}") from None
    else:
        found = re.findall(r'email\s*=\s*"([^"]+)"', text)
    emails = sorted({e.strip().lower() for e in found if isinstance(e, str) and e.strip()})
    if not emails:
        raise CantCheck("allowed_emails holds no addresses, so there is nothing to compare")
    return emails


def parse_names(text):
    """The names in a comma-separated list, without blanks."""
    return {name.strip() for name in (text or "").split(",") if name.strip()}


def split_rules(rules):
    """(the email addresses, the kinds of any other rule) in a list of Access rules."""
    emails, other = set(), set()
    for rule in rules or []:
        inner = rule.get("email") if isinstance(rule, dict) else None
        if isinstance(inner, dict) and isinstance(inner.get("email"), str) and len(rule) == 1:
            emails.add(inner["email"].strip().lower())
        else:
            other.update(rule if isinstance(rule, dict) else {"unknown"})
    return emails, other


def kinds(rules):
    names = {key for rule in rules or [] if isinstance(rule, dict) for key in rule}
    return ", ".join(sorted(names)) or "nothing"


def check_group(groups, expected):
    """(the group or None, what differs)."""
    named = [g for g in groups if g.get("name") == GROUP_NAME]
    if len(named) != 1:
        return None, [f"there should be one group named '{GROUP_NAME}', there are {len(named)}"]
    group = named[0]
    emails, other = split_rules(group.get("include"))
    found = []
    for email in sorted(emails - expected):
        found.append(f"the group allows {email}, which is not in allowed_emails")
    for email in sorted(expected - emails):
        found.append(f"allowed_emails has {email}, but the group does not allow it")
    if other:
        found.append("the group has rules that are not emails: " + ", ".join(sorted(other)))
    for part in ("exclude", "require"):
        if group.get(part):
            found.append(f"the group has {part} rules")
    return group, found


def find_app(get, account, zone):
    """(the applications with the right name, the API path they live under). Terraform creates
    the application on the zone, so look there too if the account's list doesn't have it."""
    failure = None
    try:
        base = f"/accounts/{account}"
        apps = [a for a in list_all(get, base + "/access/apps") if a.get("name") == APP_NAME]
        if apps:
            return apps, base
    except CantCheck as error:
        failure = error
    try:
        zones = get("/zones", {"name": zone}).get("result") or []
        if len(zones) == 1:
            base = f"/zones/{zones[0]['id']}"
            apps = [a for a in list_all(get, base + "/access/apps") if a.get("name") == APP_NAME]
            return apps, base
    except CantCheck as error:
        failure = failure or error
    if failure:
        raise failure
    return [], f"/accounts/{account}"


def check_app(apps, zone):
    """(the application or None, what differs)."""
    if len(apps) != 1:
        return None, [f"there should be one application named '{APP_NAME}', there are {len(apps)}"]
    app = apps[0]
    found = []
    for field, want in (("domain", "*." + zone), ("type", APP_TYPE), ("session_duration", SESSION)):
        if app.get(field) != want:
            found.append(f"the application's {field} is '{app.get(field)}', not '{want}'")
    return app, found


def check_policies(policies, group_id, allowed=frozenset()):
    """What differs in the application's policies. There should be one, allowing only the group,
    plus any others whose names are listed in `allowed`."""
    found = []
    mine = [p for p in policies if p.get("name") == POLICY_NAME]
    others = sorted(
        str(p.get("name")) for p in policies if p.get("name") != POLICY_NAME and p.get("name") not in allowed
    )
    if len(mine) != 1:
        found.append(f"the application should have one policy named '{POLICY_NAME}', it has {len(mine)}")
    else:
        policy = mine[0]
        if policy.get("decision") != POLICY_DECISION:
            found.append(f"the policy's decision is '{policy.get('decision')}', not '{POLICY_DECISION}'")
        if group_id is None or policy.get("include") != [{"group": {"id": group_id}}]:
            found.append(
                f"the policy's include is [{kinds(policy.get('include'))}] instead of the {GROUP_NAME} alone"
            )
        for part in ("exclude", "require"):
            if policy.get(part):
                found.append(f"the policy has {part} rules")
    if others:
        found.append("the application has other policies: " + ", ".join(others))
    return found


def run(env, get):
    """(exit status, lines to print). Raises CantCheck if the API can't be read."""
    account = env["TF_VAR_cloudflare_account_id"]
    zone = env["TF_VAR_cloudflare_zone"]
    expected = set(parse_emails(env["TF_VAR_allowed_emails"]))
    allowed = parse_names(env.get(EXTRA_POLICIES))
    listed = []

    group, found = check_group(list_all(get, f"/accounts/{account}/access/groups"), expected)
    apps, base = find_app(get, account, zone)
    app, more = check_app(apps, zone)
    found += more
    if app is not None:
        policies = list_all(get, f"{base}/access/apps/{app.get('id')}/policies")
        found += check_policies(policies, group.get("id") if group else None, allowed)
        listed = sorted(str(p.get("name")) for p in policies if p.get("name") in allowed)

    if found:
        return 1, [f"DIFFERS: {len(found)} thing(s) don't match the Terraform"] + ["- " + f for f in found]
    note = f", plus the {len(listed)} you listed ({', '.join(listed)})" if listed else ""
    return 0, [
        f"OK: the group allows exactly the {len(expected)} emails in allowed_emails, "
        "and the application's one policy allows only that group" + note
    ]


def main():
    missing = [name for name in NEEDED if not os.environ.get(name)]
    if missing:
        print("Can't check: these are not set: " + ", ".join(missing))
        return 2
    token = os.environ["TF_VAR_cloudflare_api_token"]
    try:
        status, lines = run(os.environ, make_get(token))
    except CantCheck as error:
        print("Can't check: " + str(error).replace(token, "<token>"))
        return 2
    print("\n".join(lines).replace(token, "<token>"))
    return status


if __name__ == "__main__":
    sys.exit(main())
