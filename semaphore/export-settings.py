#!/usr/bin/env python3
"""Turn a Semaphore project export into a record that is safe to commit.

Reads the export on stdin and writes the record on stdout:

    sudo -u semaphore semaphore projects export --project-id 1 --config /etc/semaphore/config.json \
      | python3 export-settings.py > settings.json

It is a whitelist: only the fields below are copied, so a field added by a future Semaphore version
is left out until someone adds it here. Secrets are never in the record. Variable values are hidden
unless they are plain settings (see SHOW_VALUES), and IP addresses and login names are replaced with
placeholders. Before writing anything it scans the result and refuses if something still looks like
a secret.
"""
import json
import re
import sys

# Variables whose values are plain settings, not secrets, so they are worth showing.
SHOW_VALUES = re.compile(r"^TF_CLI_ARGS_")
HIDDEN = "<set in Semaphore>"

IPV4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
SECRETISH = re.compile(r"(?i)\b(\w*(?:pass(?:word)?|secret|token|private_key|api_key)\w*)(\s*[=:]\s*)\S+")
USER = re.compile(r"(?i)\b(ansible_(?:ssh_)?user|ansible_become_user)=\S+")

# What the final scan refuses to let through: (what it is, how to spot it).
LEAKS = [
    ("an email address", EMAIL),
    ("an IP address", IPV4),
    ("a private key", re.compile(r"-----BEGIN")),
    ("a Telegram-style token", re.compile(r"\d{8,10}:[A-Za-z0-9_-]{30,}")),
    ("a long token-like string", re.compile(r"(?<![\w/.-])[A-Za-z0-9_]{32,}(?![\w/.-])")),
]


def clean(text):
    """Replace anything private in a free-form string with a placeholder."""
    text = USER.sub(lambda m: m.group(1) + "=<user>", text)
    text = IPV4.sub("<ip>", text)
    text = EMAIL.sub("<email>", text)
    return SECRETISH.sub(lambda m: m.group(1) + m.group(2) + "<hidden>", text)


def parse_json(text):
    try:
        value = json.loads(text) if text else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def variables(env):
    """Names of a variable group's variables, with values only for plain settings."""
    out = {}
    for name, value in sorted(parse_json(env.get("env")).items()):
        out[name] = clean(str(value)) if SHOW_VALUES.match(name) else HIDDEN
    return out


def by_name(items):
    return sorted(items or [], key=lambda i: i.get("name", ""))


def template_args(raw):
    try:
        args = json.loads(raw) if raw else []
    except ValueError:
        return [clean(raw)]
    return [clean(str(a)) for a in args] if isinstance(args, list) else []


def build(export):
    meta = export.get("meta") or {}
    record = {
        "_about": "A record of this Semaphore project's settings, with secrets removed. It is not a "
                  "backup: backup.sh saves the database. Regenerate it with export-settings.py.",
        "project": {
            "name": meta.get("name"),
            "max_parallel_tasks": meta.get("max_parallel_tasks"),
            "alerts": bool(meta.get("alert")),
        },
        "keys": [{"name": k.get("name"), "type": k.get("type")} for k in by_name(export.get("keys"))],
        "repositories": [
            {"name": r.get("name"), "url": r.get("git_url"), "branch": r.get("git_branch"),
             "key": r.get("ssh_key")}
            for r in by_name(export.get("repositories"))
        ],
        "inventories": [
            {"name": i.get("name"), "type": i.get("type"), "key": i.get("ssh_key"),
             "contents": clean(i.get("inventory") or "")}
            for i in by_name(export.get("inventories"))
        ],
        "variable_groups": [
            {"name": e.get("name"), "variables": variables(e)}
            for e in by_name(export.get("environments"))
        ],
        "templates": [],
        "schedules": [],
    }
    for t in by_name(export.get("templates")):
        record["templates"].append({
            "name": t.get("name"),
            "app": t.get("app"),
            "playbook": t.get("playbook"),
            "repository": t.get("repository"),
            "inventory": t.get("inventory"),
            "variable_groups": t.get("environments") or [],
            "arguments": template_args(t.get("arguments")),
            "ask_for_arguments_at_run": bool(t.get("allow_override_args_in_task")),
            "suppress_success_alerts": bool(t.get("suppress_success_alerts")),
        })
    for s in by_name(export.get("schedules")):
        params = (s.get("task_params") or {}).get("params") or {}
        record["schedules"].append({
            "name": s.get("name"),
            "template": s.get("template"),
            "cron_utc": s.get("cron_format"),
            "active": bool(s.get("active")),
            "run_options": {k: v for k, v in sorted(params.items()) if isinstance(v, bool)},
        })
    return record


def refuse_if_leaky(record):
    # The repository address is public and long, so it is not scanned.
    scanned = json.loads(json.dumps(record))
    for repo in scanned["repositories"]:
        repo["url"] = ""
    text = json.dumps(scanned)
    for what, pattern in LEAKS:
        if pattern.search(text):
            sys.exit(f"export-settings: refusing to write the record, it still contains {what}. "
                     "Nothing was written. Check build() for a field that should be hidden.")


def main():
    try:
        export = json.load(sys.stdin)
    except ValueError:
        sys.exit("export-settings: stdin is not a Semaphore project export.")
    if not isinstance(export, dict) or "templates" not in export:
        sys.exit("export-settings: stdin does not look like a Semaphore project export.")
    record = build(export)
    refuse_if_leaky(record)
    json.dump(record, sys.stdout, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
