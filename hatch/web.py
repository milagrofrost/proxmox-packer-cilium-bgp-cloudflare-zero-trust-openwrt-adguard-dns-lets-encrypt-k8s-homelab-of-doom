#!/usr/bin/env python3
"""The web page for hatch.py: paste an image, check the guesses, open a pull request.

It reads the repository fresh from GitHub for every preview, so it always uses the current template and lists.
It never touches the cluster. Without GITHUB_TOKEN it can only preview; with it, it can push a branch and open
a pull request, which a person still has to read and merge.

    REPO_DIR=. python hatch/web.py     # try it on this checkout, then http://localhost:8080
"""
import difflib
import io
import json
import os
import pathlib
import re
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import hatch

REPO = os.environ.get(
    "REPO", "milagrofrost/proxmox-packer-cilium-bgp-cloudflare-zero-trust-openwrt-adguard-dns-lets-encrypt-k8s-homelab-of-doom")
REPO_DIR = os.environ.get("REPO_DIR")
TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
PAGE = pathlib.Path(__file__).with_name("index.html")
LOGO = PAGE.with_name("logo.svg")
# The server fetches whatever it is asked for, so only from registries on this list.
REGISTRIES = ("docker.io", "ghcr.io", "lscr.io", "quay.io")
NEEDED = {hatch.TEMPLATE, hatch.APPSET, hatch.RULES, hatch.GOVERNANCE, hatch.AUTO_REVERT,
          ".github/validate/validate.py"}


def github(method, path, body=None):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "hatch"}
    if TOKEN:
        headers["Authorization"] = "Bearer " + TOKEN
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(f"https://api.github.com/repos/{REPO}/{path}", data, headers, method=method)
    with urllib.request.urlopen(request, timeout=30) as reply:
        return json.load(reply)


@contextmanager
def checkout(ref="refs/heads/main"):
    """The files the script needs, at `ref`, in a temporary folder."""
    if REPO_DIR:
        yield pathlib.Path(REPO_DIR).resolve()
        return
    with urllib.request.urlopen(f"https://codeload.github.com/{REPO}/tar.gz/{ref}", timeout=60) as reply:
        archive = io.BytesIO(reply.read())
    with tempfile.TemporaryDirectory() as tmp, tarfile.open(fileobj=archive, mode="r:gz") as tar:
        root = pathlib.Path(tmp)
        for member in tar.getmembers():
            path = member.name.partition("/")[2]
            if member.isfile() and (path in NEEDED or re.fullmatch(r"7-all-the-apps/[a-z0-9-]+\.yaml", path)):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).write_bytes(tar.extractfile(member).read())
        yield root


def inspect(request):
    return hatch.inspect(str(request.get("source", "")).strip(), registries=REGISTRIES)


def prepare(root, request):
    """(app, files) for the form's answers. The image is looked up again, not taken from the browser."""
    if request.get("needs_more"):
        raise hatch.Stop("that is more than one container and a file. Write this one by hand from the template")
    app = hatch.build_app(root, inspect(request)["image"], request)
    files = hatch.plan(root, app)
    problems = hatch.check(root, app, files)
    if problems:
        raise hatch.Stop("the file would fail Validate: " + "; ".join(problems))
    return app, files


def changes(root, files):
    result = []
    for path, text in files.items():
        old = hatch.read(root, path) if (root / path).exists() else ""
        lines = difflib.unified_diff(old.splitlines(), text.splitlines(), lineterm="", n=2)
        result.append({"path": path, "new": not old, "diff": "\n".join(list(lines)[2:])})
    return result


def preview(request):
    with checkout() as root:
        app, files = prepare(root, request)
        return {"app": app, "files": changes(root, files), "steps": steps(app), "can_open": bool(TOKEN)}


def steps(app):
    result = []
    if app["folders"]:
        result.append(f"Create the data folder before merging: ssh {hatch.NFS_HOST} "
                      f"sudo mkdir /nfsshare/apps/{app['name']}")
    if app["database"]:
        result.append(f"Add {app['name']} to the 'wait for Sync' table in UPDATES.md.")
    result.append("Read the pull request and merge it. Merging deploys"
                  + (" after you press Sync." if app["database"] else "."))
    return result


def description(app):
    """The pull request's text. A new public name is said up front (AGENTS.md)."""
    published = ("" if app["home_only"] else
                 f"**This puts a new name on the internet: `{app['name']}.frostbit.in`**, behind the Cloudflare "
                 f"Access sign-in. It is added to `published:` in `{hatch.RULES}`.\n\n")
    return (f"Written by Hatch from `{app['image'].split('@')[0]}`.\n\n{published}"
            f"Purpose: {app['purpose']}\n\nBefore merging:\n" + "\n".join(f"- {s}" for s in steps(app)))


def open_pull_request(request):
    if not TOKEN:
        raise hatch.Stop("no GitHub token is set up, so this page can only preview")
    base = github("GET", "git/ref/heads/main")["object"]["sha"]
    with checkout(base) as root:
        app, files = prepare(root, request)
    tree = github("POST", "git/trees", {
        "base_tree": github("GET", f"git/commits/{base}")["tree"]["sha"],
        "tree": [{"path": p, "mode": "100644", "type": "blob", "content": t} for p, t in files.items()]})
    commit = github("POST", "git/commits", {
        "message": f"Add {app['name']}", "tree": tree["sha"], "parents": [base]})
    branch = f"hatch/{app['name']}-{int(time.time())}"
    github("POST", "git/refs", {"ref": "refs/heads/" + branch, "sha": commit["sha"]})
    pull = github("POST", "pulls", {"title": f"Add {app['name']}",
                                     "head": branch, "base": "main", "body": description(app)})
    return {"url": pull["html_url"], "steps": steps(app)}


ACTIONS = {"/api/inspect": inspect, "/api/preview": preview, "/api/pull-request": open_pull_request}


class Handler(BaseHTTPRequestHandler):
    def send(self, status, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; "
                         "script-src 'unsafe-inline'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/healthz":
            self.send(200, b"ok", "text/plain")
        elif self.path == "/":
            self.send(200, PAGE.read_bytes(), "text/html")
        elif self.path == "/logo.svg":
            self.send(200, LOGO.read_bytes(), "image/svg+xml")
        else:
            self.send(404, {"error": "not found"})

    def do_POST(self):
        action = ACTIONS.get(self.path)
        # Another site cannot send this header without asking first, which stops it posting in your name.
        if not action or self.headers.get("X-Hatch") != "1":
            return self.send(404, {"error": "not found"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 20000:
                raise hatch.Stop("that is too much text")
            self.send(200, action(json.loads(self.rfile.read(length))))
        except hatch.Stop as reason:
            self.send(422, {"error": str(reason)})
        except urllib.error.HTTPError as error:
            self.send(502, {"error": f"{error.url.split('?')[0]} answered {error.code}"})
        except Exception as error:  # show it on the page rather than hang it
            self.log_error("%r", error)
            self.send(500, {"error": "something went wrong; see the pod's log"})


if __name__ == "__main__":
    address = os.environ.get("ADDRESS", "0.0.0.0")
    ThreadingHTTPServer((address, int(os.environ.get("PORT", 8080))), Handler).serve_forever()
