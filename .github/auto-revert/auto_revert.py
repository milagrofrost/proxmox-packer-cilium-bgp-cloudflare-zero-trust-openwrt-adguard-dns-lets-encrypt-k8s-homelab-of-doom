#!/usr/bin/env python3
"""Put one app's file back to what it was before its last change.

Argo CD's notifications call this (through .github/workflows/auto-revert.yml) when an app that was
just upgraded turns Degraded. It never touches anything but that app's file and renovate.json, and it
refuses in the cases listed in decide(). It prints a JSON plan; with --apply it also edits the files.
It does not commit, push or open the pull request: the workflow does that.
"""
import argparse
import datetime
import json
import re
import subprocess
import sys

APPS_DIR = "7-all-the-apps"
# A new version of these may change their data, which putting the image back won't undo.
# They are never reverted by this; Argo CD's notice and RESTORE.md are the way. Keep this in step with
# the "tier-3-stateful" rule in renovate.json.
STATEFUL = {"homeass", "mybibliotheca", "mybibliotheca-db", "mosquito", "icloudpd", "influxdb", "minecraft-hub", "open-webui", "unifi"}
# Only the last change counts, and only if it is recent. An app that went bad hours after an old change
# was not broken by that change.
MAX_AGE_HOURS = 6
APP_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
REV_RE = re.compile(r"^[0-9a-f]{7,40}$")
IMAGE_RE = re.compile(r"^\s*(?:-\s*)?image:\s*(\S+)\s*$", re.M)


def git(repo, *args, check=True):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError("git %s failed: %s" % (" ".join(args), r.stderr.strip()))
    return r


def show(repo, rev, path):
    r = git(repo, "show", "%s:%s" % (rev, path), check=False)
    return r.stdout if r.returncode == 0 else None


def split_image(ref):
    """'docker.io/a/b:1.2@sha256:..' -> ('docker.io/a/b', '1.2'); no tag -> (name, None)."""
    ref = ref.split("@", 1)[0]
    head, _, last = ref.rpartition("/")
    if ":" in last:
        last, tag = last.rsplit(":", 1)
        return (head + "/" if head else "") + last, tag
    return ref, None


def bad_versions(old, new):
    """Image versions that the change introduced: a tag that the old file did not use for that image."""
    old_tags = {}
    for ref in IMAGE_RE.findall(old):
        name, tag = split_image(ref)
        old_tags.setdefault(name, set()).add(tag)
    found = []
    for ref in IMAGE_RE.findall(new):
        name, tag = split_image(ref)
        if tag and tag not in old_tags.get(name, set()) and {"package": name, "tag": tag} not in found:
            found.append({"package": name, "tag": tag})
    return found


def decide(repo, app, revision, now=None):
    skip = lambda why, **kw: dict(action="skip", reason=why, app=app, **kw)
    if not APP_RE.match(app or ""):
        return skip("not an app name")
    if not REV_RE.match(revision or ""):
        return skip("not a commit")
    if app in STATEFUL:
        return skip("%s keeps data a new version may change, so it is never reverted automatically" % app)
    path = "%s/%s.yaml" % (APPS_DIR, app)
    if show(repo, "HEAD", path) is None:
        return skip("%s is not in the repo" % path)
    commit = git(repo, "log", "-1", "--format=%H", revision, "--", path, check=False).stdout.strip()
    if not commit:
        return skip("no change to %s up to %s" % (path, revision))
    when = datetime.datetime.fromtimestamp(int(git(repo, "log", "-1", "--format=%ct", commit).stdout), datetime.timezone.utc)
    now = now or datetime.datetime.now(datetime.timezone.utc)
    age_h = (now - when).total_seconds() / 3600
    if age_h > MAX_AGE_HOURS:
        return skip("the last change to %s was %.0f hours ago, too old to blame" % (path, age_h), commit=commit)
    subject = git(repo, "log", "-1", "--format=%s", commit).stdout.strip()
    if subject.lower().startswith("revert"):
        return skip("the last change was itself a revert, so reverting again would loop", commit=commit)
    if git(repo, "rev-parse", "--verify", "-q", commit + "^", check=False).returncode != 0:
        return skip("that change has no parent", commit=commit)
    old, new, head = show(repo, commit + "^", path), show(repo, commit, path), show(repo, "HEAD", path)
    if old is None:
        return skip("the file was new in that change", commit=commit)
    if old == new:
        return skip("that change did not alter the file", commit=commit)
    if head != new:
        return skip("the file has changed again since that commit, so a plain revert would undo newer work", commit=commit)
    return dict(action="revert", app=app, path=path, commit=commit, subject=subject, age_hours=round(age_h, 1),
                old_content=old, bad_versions=bad_versions(old, new))


def add_renovate_rules(repo, plan, today):
    """Tell Renovate not to offer the same version again. Digest-only rebuilds have no version to skip."""
    p = "%s/renovate.json" % repo
    raw = open(p, encoding="utf-8", newline="").read()
    nl = "\r\n" if "\r\n" in raw else "\n"
    cfg = json.loads(raw)
    rules = cfg.setdefault("packageRules", [])
    added = []
    for bv in plan["bad_versions"]:
        allowed = "!/^%s$/" % re.escape(bv["tag"])
        if any(r.get("matchPackageNames") == [bv["package"]] and r.get("allowedVersions") == allowed for r in rules):
            continue
        rules.append({
            "description": "Auto-revert: %s of %s was Degraded after it deployed on %s. Remove this rule once a fix is out." % (bv["tag"], plan["app"], today),
            "matchPackageNames": [bv["package"]],
            "allowedVersions": allowed,
        })
        added.append(bv)
    if added:
        open(p, "w", encoding="utf-8", newline="").write(json.dumps(cfg, indent=2).replace("\n", nl) + nl)
    return added


def apply(repo, plan, today=None):
    today = today or datetime.date.today().isoformat()
    with open("%s/%s" % (repo, plan["path"]), "w", encoding="utf-8", newline="") as f:
        f.write(plan["old_content"])
    return add_renovate_rules(repo, plan, today)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--app", required=True)
    ap.add_argument("--revision", required=True)
    ap.add_argument("--repo", default=".")
    ap.add_argument("--apply", action="store_true", help="edit the files (default: only print the plan)")
    a = ap.parse_args()
    plan = decide(a.repo, a.app, a.revision)
    if plan["action"] == "revert" and a.apply:
        plan["renovate_rules_added"] = apply(a.repo, plan)
    if plan["action"] == "revert":
        plan = {k: v for k, v in plan.items() if k != "old_content"}
    print(json.dumps(plan, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
