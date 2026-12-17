#!/usr/bin/env python3
"""Look at the image changes in a pull request before they deploy.

For every container image whose version changed it
  1. reads the upstream release notes between the old and new version and looks for
     breaking-change wording (sources.json says where the notes live),
  2. scans the old and the new image with Trivy and reports CRITICAL/HIGH findings that
     have a fix and are NEW in the new image.

It writes a markdown comment and exits 1 when something should hold the upgrade: a strong
breaking-change signal, a new fixable CRITICAL/HIGH finding, a major version jump, or a scan that
could not run (an unchecked upgrade is not allowed to merge itself).
Standard library only. Release notes need GH_TOKEN (any token; it is only used to read public repos).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_RELEASES = 100  # newest releases fetched per image
MAX_LISTED = 8      # releases shown in the comment
MAX_LINES = 5       # matching lines shown per release
MAX_COMMENT = 60000  # GitHub's limit is 65536 characters

STRONG = re.compile(
    r"breaking[ -]changes?|\bBREAKING\b|backwards?[- ]incompatible|incompatible change"
    r"|migration (is )?required|requires? (a )?(manual )?migration|action required"
    r"|manual (intervention|step|migration)|cannot be (rolled back|downgraded)"
    r"|(irreversible|one-way)|before (upgrading|you upgrade)|⚠",
    re.I,
)
WEAK = re.compile(
    r"deprecat|\bremoved?\b|no longer|renamed|migrat|\bschema\b|\bdatabase\b|drops? support"
    r"|environment variable|config(uration)? change",
    re.I,
)
SECURITY = re.compile(r"CVE-\d{4}-\d+|GHSA-[\w-]+|security (fix|update|advisory)|vulnerabilit", re.I)
IMAGE_LINE = re.compile(r"^[+-]\s*-?\s*image:\s*['\"]?([^\s'\"#]+)")


# ---------- reading the diff ----------

def split_ref(ref):
    """'docker.io/library/nginx:1.31.8@sha256:ab' -> (name, tag, digest)."""
    digest = None
    if "@" in ref:
        ref, digest = ref.split("@", 1)
    tag = None
    last = ref.rsplit("/", 1)[-1]
    if ":" in last:
        ref, tag = ref.rsplit(":", 1)
    return normalize_name(ref), tag, digest


def normalize_name(name):
    name = name.lower()
    if name.startswith("docker.io/"):
        name = name[len("docker.io/"):]
    if "/" not in name:
        name = "library/" + name
    return name


def parse_diff(text):
    """Returns [{file, name, old, new}] for images that changed. old/new are full refs."""
    removed, added, cur = {}, {}, None
    for line in text.splitlines():
        if line.startswith("+++ "):
            cur = line[4:].removeprefix("b/")
            continue
        if line.startswith("--- "):
            continue
        m = IMAGE_LINE.match(line)
        if not m or cur is None:
            continue
        ref = m.group(1)
        if "${" in ref or "{{" in ref:
            continue
        name = split_ref(ref)[0]
        (removed if line[0] == "-" else added).setdefault((cur, name), []).append(ref)
    changes = []
    for key, news in added.items():
        olds = removed.get(key)
        if not olds:
            continue  # a new image, not an upgrade
        for old, new in zip(olds, news):
            o, n = split_ref(old), split_ref(new)
            if o[1] == n[1] and o[2] == n[2]:
                continue
            if o[2] and n[2] and o[2] == n[2]:
                continue  # same image, only the tag name changed (pinning)
            if any(c["old"] == old and c["new"] == new and c["name"] == key[1] for c in changes):
                continue  # the same image named twice, in two places or two files
            changes.append({"file": key[0], "name": key[1], "old": old, "new": new})
    return changes


# ---------- versions and release notes ----------

def parse_version(text, hyphen=False):
    if not text:
        return None
    if hyphen:
        text = re.sub(r"(?<=\d)-(?=\d)", ".", text)
    m = re.search(r"\d+(?:\.\d+)*", text)
    return tuple(int(x) for x in m.group(0).split(".")) if m else None


def is_major_jump(old, new, calver=False):
    if calver or not old or not new:
        return False
    return new[0] > old[0]


def select_releases(releases, old, new, hyphen=False):
    """Releases with old < version <= new, newest first. Skips drafts and pre-releases."""
    out = []
    for r in releases:
        if r.get("draft") or r.get("prerelease"):
            continue
        v = parse_version(r.get("tag_name", ""), hyphen)
        if v and old < v <= new:
            out.append((v, r))
    out.sort(key=lambda x: x[0], reverse=True)
    return [r for _, r in out]


def scan_notes(body):
    """-> (strong lines, weak lines, security lines)."""
    strong, weak, sec = [], [], []
    for raw in (body or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        short = line[:200] + ("..." if len(line) > 200 else "")
        if STRONG.search(line):
            strong.append(short)
        elif SECURITY.search(line):
            sec.append(short)
        elif WEAK.search(line):
            weak.append(short)
    return strong, weak, sec


def fetch_releases(repo, token):
    url = f"https://api.github.com/repos/{repo}/releases?per_page={MAX_RELEASES}"
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        **({"Authorization": f"Bearer {token}"} if token else {}),
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def notes_for(change, sources, token, fetch=fetch_releases):
    """Adds a 'notes' dict to the change: what the release notes say, or why they could not be read."""
    name, otag, _ = split_ref(change["old"])
    _, ntag, _ = split_ref(change["new"])
    src = sources.get(name)
    notes = {"source": None, "releases": [], "strong": 0, "major": False, "problem": None}
    change["notes"] = notes
    if not src:
        notes["problem"] = "no release-notes source is listed in sources.json"
        return
    notes["source"] = src["repo"]
    hyphen = bool(src.get("hyphen_version"))
    old_v, new_v = parse_version(otag, hyphen), parse_version(ntag, hyphen)
    if not otag or not ntag or old_v is None or new_v is None:
        notes["problem"] = "could not read a version from the tags"
        return
    if old_v == new_v:
        notes["problem"] = "same version, only the image was rebuilt"
        return
    notes["major"] = is_major_jump(old_v, new_v, bool(src.get("calver")))
    try:
        releases = select_releases(fetch(src["repo"], token), old_v, new_v, hyphen)
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        notes["problem"] = f"could not fetch releases ({type(e).__name__})"
        return
    if not releases:
        notes["problem"] = "no releases found between the two versions"
        return
    for r in releases:
        strong, weak, sec = scan_notes(r.get("body"))
        notes["strong"] += len(strong)
        notes["releases"].append({
            "tag": r["tag_name"], "url": r.get("html_url", ""),
            "strong": strong, "weak": weak, "security": sec,
        })


# ---------- Trivy ----------

def trivy_findings(ref, run=subprocess.run):
    """Fixable CRITICAL/HIGH findings of an image as {(id, package): severity}."""
    cmd = ["trivy", "image", "--quiet", "--format", "json", "--scanners", "vuln",
           "--severity", "CRITICAL,HIGH", "--ignore-unfixed", ref]
    p = run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or "trivy failed").strip()[-300:])
    found = {}
    for res in json.loads(p.stdout or "{}").get("Results") or []:
        for v in res.get("Vulnerabilities") or []:
            found[(v["VulnerabilityID"], v["PkgName"])] = v["Severity"]
    return found


def scan_change(change, scan=trivy_findings):
    """Adds 'vulns' to the change: new findings the old image did not have."""
    result = {"new": [], "total_new_image": None, "problem": None}
    change["vulns"] = result
    try:
        after = scan(change["new"])
        result["total_new_image"] = len(after)
        if not after:
            return
        before = scan(change["old"])
    except (RuntimeError, OSError, ValueError) as e:
        result["problem"] = str(e)[:300] or type(e).__name__
        return
    for key in sorted(set(after) - set(before)):
        result["new"].append({"id": key[0], "package": key[1], "severity": after[key]})


# ---------- verdict and comment ----------

def verdict(change):
    """-> list of reasons this change should be held (empty = fine)."""
    reasons = []
    n = change.get("notes") or {}
    if n.get("strong"):
        reasons.append(f"{n['strong']} release-note line(s) warn about breaking changes")
    if n.get("major"):
        reasons.append("major version jump")
    v = change.get("vulns") or {}
    if v.get("problem"):
        reasons.append("the vulnerability scan could not run, so this is unchecked")
    if v.get("new"):
        reasons.append(f"{len(v['new'])} new fixable CRITICAL/HIGH finding(s)")
    return reasons


def render(changes, overridden=False):
    held = [c for c in changes if verdict(c)]
    out = ["<!-- upgrade-check -->", "## Upgrade check", ""]
    if held and overridden:
        out += ["Held by the checks below, but the `upgrade-check-ok` label is set, so this passes.", ""]
    elif held:
        out += ["**Held.** Read the points below. If they are fine, add the `upgrade-check-ok` label to let it through.", ""]
    else:
        out += ["No breaking-change wording and no new fixable CRITICAL/HIGH findings.", ""]
    for c in changes:
        _, otag, _ = split_ref(c["old"])
        name, ntag, _ = split_ref(c["new"])
        out.append(f"### `{name}`: `{otag or 'digest'}` to `{ntag or 'digest'}`")
        reasons = verdict(c)
        if reasons:
            out.append("Held: " + "; ".join(reasons) + ".")
        n = c.get("notes", {})
        if n.get("problem"):
            out.append(f"- Release notes: not checked, {n['problem']}.")
        else:
            rels = n.get("releases", [])
            out.append(f"- Release notes: read {len(rels)} release(s) from {n['source']}.")
            shown = 0
            for r in rels:
                if shown >= MAX_LISTED:
                    break
                lines = [("breaking", l) for l in r["strong"]] + [("security", l) for l in r["security"]]
                if not lines:
                    continue
                shown += 1
                out.append(f"  - [{r['tag']}]({r['url']})")
                for kind, l in lines[:MAX_LINES]:
                    out.append(f"    - {kind}: {l}")
            if not shown:
                weak = sum(len(r["weak"]) for r in rels)
                out.append(f"  - Nothing about breaking changes or security. {weak} line(s) mention removals, "
                           "deprecations or migrations; worth a skim.")
        v = c.get("vulns")
        if v is None:
            pass
        elif v.get("problem"):
            out.append(f"- Vulnerability scan: could not run ({v['problem']}).")
        elif v.get("total_new_image") == 0:
            out.append("- Vulnerability scan: the new image has no fixable CRITICAL/HIGH findings.")
        else:
            new = v.get("new", [])
            out.append(f"- Vulnerability scan: the new image has {v.get('total_new_image')} fixable CRITICAL/HIGH "
                       f"finding(s); {len(new)} are new compared with the old image.")
            for f in new[:10]:
                out.append(f"  - {f['severity']} {f['id']} in {f['package']}")
        out.append("")
    text = "\n".join(out)
    if len(text) > MAX_COMMENT:
        text = text[:MAX_COMMENT].rsplit("\n", 1)[0] + "\n\n(Cut short, the comment was too long. Open the releases linked above for the rest.)"
    return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--comment", default="upgrade-comment.md")
    ap.add_argument("--no-trivy", action="store_true")
    ap.add_argument("--overridden", action="store_true", help="the upgrade-check-ok label is set")
    a = ap.parse_args()
    diff = subprocess.run(
        ["git", "diff", "--unified=0", f"{a.base}...{a.head}", "--", "*.yaml", "*.yml"],
        capture_output=True, text=True, check=True).stdout
    changes = parse_diff(diff)
    if not changes:
        print("no image changes")
        return 0
    with open(os.path.join(HERE, "sources.json"), encoding="utf-8") as f:
        sources = {k: v for k, v in json.load(f).items() if not k.startswith("_")}
    token = os.environ.get("GH_TOKEN", "")
    for c in changes:
        notes_for(c, sources, token)
        if not a.no_trivy:
            scan_change(c)
    with open(a.comment, "w", encoding="utf-8") as f:
        f.write(render(changes, a.overridden))
    held = [c for c in changes if verdict(c)]
    for c in held:
        print(f"HELD {c['name']}: {'; '.join(verdict(c))}")
    return 1 if held and not a.overridden else 0


if __name__ == "__main__":
    sys.exit(main())
