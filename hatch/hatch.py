#!/usr/bin/env python3
"""Write the app file for a one-container app, from a container image or a GitHub repository.

    python hatch/hatch.py vaultwarden/server
    python hatch/hatch.py https://github.com/owner/repo

It reads the image's ports and data folders from its registry (nothing is downloaded or run), asks you to
confirm them, fills in 7-all-the-apps/template/template.yaml and updates the lists that need the new name.
It only edits files in this repo: no git commands, nothing on the cluster. It stops, rather than guess, at
anything that needs a second container, secrets or access to the host. See README.md.
"""
import argparse
import importlib.util
import json
import pathlib
import re
import sys
import urllib.error
import urllib.request

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
TEMPLATE = "7-all-the-apps/template/template.yaml"
APPSET = "argocd/apps/apps.yaml"
RULES = ".github/validate/rules.yaml"
GOVERNANCE = "governance/rules.yaml"
AUTO_REVERT = ".github/auto-revert/auto_revert.py"
NFS_HOST = "frost@10.10.101.210"

# Namespaces an app may not use (argocd/apps/projects.yaml), and names that are already taken.
RESERVED = {"argocd", "cert-manager", "cilium-secrets", "cloudflare-operator-system", "default",
            "external-secrets", "kubernetes-dashboard", "screenhub", "velero", "velero-ui", "template"}
COMPOSE_NAMES = ["compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml"]
# Compose settings this script will not translate.
TOO_MUCH = ["depends_on", "privileged", "network_mode", "devices", "cap_add", "pid", "env_file", "command",
            "entrypoint"]
SECRET_NAME = re.compile(r"PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY|PRIVATE_KEY|DATABASE_URL", re.I)
ACCEPT = ", ".join([
    "application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json", "application/vnd.docker.distribution.manifest.v2+json"])


class Stop(Exception):
    """Something this script should not decide."""


# --- reading the image and the repository ---------------------------------------------------------

def parse_image(ref):
    """'ghcr.io/o/r:1.2@sha256:..' -> (registry, repository, tag or None)."""
    ref = ref.split("@")[0]
    first, slash, rest = ref.partition("/")
    if slash and ("." in first or ":" in first or first == "localhost"):
        registry, path = first, rest
    else:
        registry, path = "docker.io", ref
    path, colon, tag = path.rpartition(":") if ":" in path else (path, "", "")
    if registry == "docker.io" and "/" not in path:
        path = "library/" + path
    if not re.fullmatch(r"[a-z0-9._/-]+", path) or (tag and not re.fullmatch(r"[\w][\w.-]*", tag)):
        raise Stop(f"'{ref}' does not look like an image name")
    return registry, path, tag or None


class Registry:
    def __init__(self, registry, repository):
        self.base = "https://" + ("registry-1.docker.io" if registry == "docker.io" else registry)
        self.repository, self.token = repository, None

    def get(self, what):
        """(digest header, parsed JSON) for /v2/<repository>/<what>. Signs in anonymously when asked."""
        url = f"{self.base}/v2/{self.repository}/{what}"
        for attempt in (1, 2):
            headers = {"Accept": ACCEPT}
            if self.token:
                headers["Authorization"] = "Bearer " + self.token
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as reply:
                    return reply.headers.get("Docker-Content-Digest"), json.load(reply)
            except urllib.error.HTTPError as error:
                challenge = error.headers.get("WWW-Authenticate", "")
                if error.code != 401 or attempt == 2 or not challenge.startswith("Bearer "):
                    raise
                fields = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
                if not fields.get("realm", "").startswith("https://"):
                    raise
                query = f"service={fields.get('service', '')}&scope=repository:{self.repository}:pull"
                with urllib.request.urlopen(f"{fields['realm']}?{query}", timeout=30) as reply:
                    answer = json.load(reply)
                self.token = answer.get("token") or answer.get("access_token")

    def image(self, tag):
        """(digest, image config) for the linux/amd64 build of a tag, or None if there is no such tag."""
        try:
            digest, manifest = self.get(f"manifests/{tag}")
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            raise
        if "manifests" in manifest:
            builds = [m["digest"] for m in manifest["manifests"]
                      if (m.get("platform") or {}).get("os") == "linux"
                      and m["platform"].get("architecture") == "amd64"]
            if not builds:
                raise Stop(f"{tag} has no linux/amd64 build, and the nodes need one")
            _, manifest = self.get(f"manifests/{builds[0]}")
        if "config" not in manifest:
            # Docker's first manifest format, long retired: it has no list of ports or data folders.
            raise Stop("that image is in an old format this cannot read. Look for a newer image of the app")
        _, blob = self.get(f"blobs/{manifest['config']['digest']}")
        return digest, blob.get("config") or {}


def floating(tag):
    """A tag that names no particular version: latest, stable, 2, v2-alpine."""
    return not re.search(r"\d[.-]\d", tag)


def version_tag(registry, config, digest):
    """The version tag that is the same build as `digest`, going by the image's own version label."""
    version = (config.get("Labels") or {}).get("org.opencontainers.image.version")
    if not version or not re.fullmatch(r"[\w][\w.-]*", version):
        return None
    for tag in (version, "v" + version, version.removeprefix("v")):
        found = registry.image(tag)
        if found and found[0] == digest and not floating(tag):
            return tag
    return None


def compose_hints(text):
    """What a Compose file says about a one-container app. Raises Stop for anything more."""
    data = yaml.safe_load(text) or {}
    services = data.get("services") or {}
    if len(services) != 1:
        raise Stop(f"the Compose file has {len(services)} services ({', '.join(services) or 'none'}), "
                   "and this script writes one container")
    service = next(iter(services.values()))
    more = [key for key in TOO_MUCH if service.get(key)]
    if more:
        raise Stop(f"the Compose file uses {', '.join(more)}, which needs a person to translate")
    image = re.sub(r"\$\{[A-Za-z_]\w*:?-([^}]*)\}", r"\1", service.get("image") or "")
    if not image or "$" in image:
        raise Stop("the Compose file names no fixed image. Run this again with the image name")

    ports = []
    for port in service.get("ports") or []:
        inside = port.get("target") if isinstance(port, dict) else str(port).split("/")[0].split(":")[-1]
        if str(inside).isdigit():
            ports.append(int(inside))

    folders = []
    for volume in service.get("volumes") or []:
        if isinstance(volume, dict):
            target = volume.get("target")
        else:
            parts = str(volume).split(":")
            target = parts[1] if len(parts) > 1 else parts[0]
        if "docker.sock" in str(volume):
            raise Stop("it wants the Docker socket, which is control of the host")
        if target and target not in ("/etc/localtime", "/etc/timezone"):
            folders.append(target)

    env = service.get("environment") or {}
    names = list(env) if isinstance(env, dict) else [str(e).split("=")[0] for e in env]
    secrets = [n for n in names if SECRET_NAME.search(n)]
    if secrets:
        raise Stop(f"it wants {', '.join(secrets)}. Secrets need setting up by hand "
                   "(argocd/external-secrets/README.md)")
    return {"image": image, "ports": ports, "folders": folders, "env": names}


def github_compose(url):
    match = re.fullmatch(r"https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?", url)
    if not match:
        raise Stop("give the repository's front page, such as https://github.com/owner/repo")
    owner, repo = match.groups()
    for name in COMPOSE_NAMES:
        try:
            address = f"https://raw.githubusercontent.com/{owner}/{repo}/HEAD/{name}"
            with urllib.request.urlopen(address, timeout=30) as reply:
                return reply.read().decode("utf-8"), name
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
    raise Stop("there is no Compose file at the top of that repository. Run this again with the image name")


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40].strip("-")


# --- writing --------------------------------------------------------------------------------------

def render(template, app):
    """The app file: the template's documents that this app needs, filled in."""
    text = template.replace("\r\n", "\n")
    documents = [d.strip("\n") for d in re.split(r"(?m)^---$", text) if d.strip()]
    wanted = []
    for document in documents:
        kind = re.search(r"(?m)^kind: (\S+)", document).group(1)
        if kind.startswith("PersistentVolume") and not app["folders"]:
            continue
        if kind == "TunnelBinding" and app["home_only"]:
            continue
        if kind == "Deployment":
            document = deployment(document, app["folders"])
        wanted.append(document)
    out = "\n---\n\n\n".join(wanted) + "\n"
    if app["home_only"]:
        out = (f"# Home network only: no TunnelBinding, because the owner asked. Reason: "
               f"{' '.join(app['why_home'].split())}\n") + out
    values = {"#APP_NAME": app["name"], "#APP_PURPOSE": json.dumps(app["purpose"])[1:-1],
              "#APP_PORT": str(app["port"]), "#APP_IMAGE": app["image"]}
    return re.sub("|".join(values), lambda m: values[m.group()], out)


def deployment(document, folders):
    head, found, _ = document.partition("        volumeMounts:\n")
    if not found:
        raise Stop("the template's Deployment has changed shape; update hatch.py")
    head = head.rstrip("\n")
    head = re.sub(r"(?m)^  # Stop the old pod.*\n|^  strategy:\n    type: Recreate\n", "", head)
    if not folders:
        return head
    head = head.replace("  replicas: 1\n", "  replicas: 1\n"
                        "  # Stop the old pod first, so two copies never share the same files.\n"
                        "  strategy:\n    type: Recreate\n")
    mounts = []
    for folder in folders:
        mounts.append(f"        - mountPath: {json.dumps(folder)}\n          name: persist\n")
        # With several folders, each gets its own directory inside the app's one on the NFS server.
        if len(folders) > 1:
            mounts.append(f"          subPath: {json.dumps(slug(folder))}\n")
    return (head + "\n        volumeMounts:\n" + "".join(mounts)
            + "      volumes:\n      - name: persist\n        persistentVolumeClaim:\n          claimName: nfs")


def add_to_yaml_list(text, key, item):
    """Add `- item` to the top-level list `key:`, in alphabetical order, leaving the rest as it is."""
    lines = text.split("\n")
    start = next(i for i, line in enumerate(lines) if line.rstrip() == f"{key}:")
    end = start + 1
    while end < len(lines) and lines[end].startswith("- "):
        end += 1
    entries = lines[start + 1:end]
    if any(line.rstrip() == f"- {item}" for line in entries):
        return text
    at = next((i for i, line in enumerate(entries) if line[2:].rstrip() > item), len(entries))
    ending = "\r" if lines[start].endswith("\r") else ""
    lines.insert(start + 1 + at, f"- {item}{ending}")
    return "\n".join(lines)


def replace_once(text, pattern, change, where):
    out, count = re.subn(pattern, change, text, count=1)
    if not count:
        raise Stop(f"could not find the list in {where}; update hatch.py")
    return out


def read(root, path):
    return (root / path).read_bytes().decode("utf-8")


def plan(root, app):
    """Every file to write, as {path: new text}. Nothing is written here."""
    name = app["name"]
    files = {f"7-all-the-apps/{name}.yaml": render(read(root, TEMPLATE), app)}
    if not app["home_only"]:
        files[RULES] = add_to_yaml_list(read(root, RULES), "published", f"{name}.frostbit.in")
    if app["database"]:
        # It waits for Sync, and is never reverted by itself.
        files[APPSET] = replace_once(
            read(root, APPSET), r'(has \.path\.filename \(list [^)]*)\)',
            lambda m: f'{m.group(1)} "{name}.yaml")', APPSET)
        files[AUTO_REVERT] = replace_once(
            read(root, AUTO_REVERT), r"(?m)^(STATEFUL = \{[^}]*)\}",
            lambda m: f'{m.group(1)}, "{name}"}}', AUTO_REVERT)
        files[GOVERNANCE] = add_to_yaml_list(read(root, GOVERNANCE), "stateful_apps", name)
    return files


def check(root, app, files):
    """Validate's app rules, on the new file only. CI runs the whole check, with the schemas."""
    spec = importlib.util.spec_from_file_location("validate", root / ".github/validate/validate.py")
    validate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(validate)
    path = f"7-all-the-apps/{app['name']}.yaml"
    documents = validate.documents(files[path])
    manual = {f"{app['name']}.yaml"} if app["database"] else set()
    found = []
    for document in documents:
        found += validate.secret_findings(path, document)
        found += validate.image_findings(path, document)
        found += validate.app_findings(path, document, manual)
    problems = [f"[{rule}] {subject}: {message}" for rule, _, subject, message in found]
    if not any(d["kind"] == "Deployment" for d in documents):
        problems.append("there is no Deployment")
    if "#APP_" in files[path] or "#PERSIST" in files[path]:
        problems.append("a placeholder was left in the file")
    return problems


# --- asking ---------------------------------------------------------------------------------------

def ask(question, default=""):
    reply = input(f"{question}{f' [{default}]' if default else ''}: ").strip()
    return reply or default


def yes(question, default):
    while True:
        reply = ask(question + " (yes/no)", default).lower()
        if reply in ("y", "yes", "n", "no"):
            return reply.startswith("y")


def inspect(source, ask_tag=None, registries=None):
    """What the image (or a repository's Compose file) says, with a default for every question."""
    hints = {"ports": [], "folders": [], "env": []}
    notes = []
    if source.startswith("https://github.com/"):
        text, filename = github_compose(source)
        hints = compose_hints(text)
        notes.append(f"Read {filename}: image {hints['image']}")
        source = hints["image"]

    registry_name, repository, tag = parse_image(source)
    if registries and registry_name not in registries:
        raise Stop(f"only images from {', '.join(registries)} can be read here")
    registry = Registry(registry_name, repository)
    found = registry.image(tag or "latest")
    if not found:
        raise Stop(f"there is no tag '{tag or 'latest'}'. Give one, such as {source.split(':')[0]}:1.2.3")
    digest, config = found
    if tag is None or floating(tag):
        # Never pin "latest" or a bare "2": they move, and Renovate could not offer proper updates.
        tag = version_tag(registry, config, digest) or (ask_tag and ask_tag())
        found = registry.image(tag) if tag and not floating(tag) else None
        if not found:
            raise Stop("a full version tag that exists is needed, such as name:1.2.3 (see the image's releases)")
        digest, config = found

    exposed = [int(p.split("/")[0]) for p in config.get("ExposedPorts") or {} if p.endswith("/tcp")]
    ports = hints["ports"] or sorted(exposed, key=lambda p: (p in (443, 8443), p))
    if len(set(ports)) > 1:
        notes.append(f"It lists several ports: {', '.join(map(str, ports))}. Pick the web page's.")
    if hints["env"]:
        notes.append(f"The Compose file sets {', '.join(hints['env'])}. None of these are copied: "
                     "add any you need.")
    if config.get("User") not in (None, "", "root", "0", "0:0"):
        notes.append(f"It runs as user '{config['User']}', so its data folder has to be writable by that user.")
    folders = hints["folders"] or list(config.get("Volumes") or {})
    if not folders:
        notes.append("The image declares no data folder. Some apps save data anyway: check its documentation.")

    name = slug(repository.rsplit("/", 1)[-1])
    if name in ("server", "app", "docker", "web"):
        name = slug(repository.split("/")[-2])
    return {"image": f"{registry_name}/{repository}:{tag}@{digest}", "name": name,
            "port": ports[0] if ports else None, "folders": folders, "notes": notes}


def build_app(root, image, answers):
    """The answers, checked. Raises Stop for anything that cannot be used."""
    name = str(answers.get("name") or "")
    if name != slug(name) or not name or name in RESERVED or name.startswith("kube-"):
        raise Stop(f"'{name}' cannot be used: lower-case letters, digits and '-', and not a cluster namespace")
    if (root / f"7-all-the-apps/{name}.yaml").exists():
        raise Stop(f"7-all-the-apps/{name}.yaml already exists")
    taken = re.compile(rf"(?<![\w.-]){re.escape(name)}\.frostbit\.in\b")
    others = [root / RULES, *(root / "7-all-the-apps").glob("*.yaml")]
    if any(taken.search(f.read_text(encoding="utf-8")) for f in others):
        raise Stop(f"{name}.frostbit.in is already in use")
    port = str(answers.get("port") or "")
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise Stop("a port number is needed")
    folders = [f.strip() for f in answers.get("folders") or [] if f.strip()]
    if any(not f.startswith("/") for f in folders):
        raise Stop("a data folder is a full path inside the container, such as /data")
    purpose = " ".join(str(answers.get("purpose") or "").split())
    if not purpose:
        raise Stop("every app says what it is for")
    home_only = bool(answers.get("home_only"))
    why = str(answers.get("why_home") or "").strip()
    if home_only and not why:
        raise Stop("a home-only app says why")
    return {"name": name, "image": image, "port": int(port), "folders": folders,
            "database": bool(folders) and bool(answers.get("database")),
            "purpose": purpose, "home_only": home_only, "why_home": why}


def gather(root, source):
    """The command line's questions."""
    info = inspect(source, ask_tag=lambda: ask("Which full version tag, such as 1.2.3?"))
    print(f"Image: {info['image']}")
    for note in info["notes"]:
        print(note)
    if yes("Does it need a separate database, a password or a key before it will start?", "no"):
        raise Stop("that is more than one container and a file. Write this one by hand from the template")
    answers = {"name": ask("Name", info["name"]), "port": ask("Port", str(info["port"] or ""))}
    reply = ask("Data folders, separated by commas, or 'none'", ",".join(info["folders"]) or "none")
    answers["folders"] = [] if reply.lower() == "none" else reply.split(",")
    answers["database"] = bool(answers["folders"]) and yes(
        "Is there a database in there, or anything an upgrade could convert? Say yes if unsure", "yes")
    answers["purpose"] = ask("What is it for")
    answers["home_only"] = yes("Home network only? The default is a public name behind the Cloudflare sign-in", "no")
    if answers["home_only"]:
        answers["why_home"] = ask("Why home only (it is written into the file)")
    return build_app(root, info["image"], answers)


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("source", help="an image such as vaultwarden/server, or a GitHub repository URL")
    parser.add_argument("--dry-run", action="store_true", help="print the app file and change nothing")
    args = parser.parse_args(argv)
    try:
        app = gather(root, args.source)
        files = plan(root, app)
        problems = check(root, app, files)
        if problems:
            raise Stop("the file would fail Validate:\n  " + "\n  ".join(problems))
    except Stop as reason:
        print(f"\nStopped: {reason}. Nothing was written.")
        return 1
    except (urllib.error.URLError, TimeoutError) as error:
        print(f"\nCould not read from the internet: {error}. Nothing was written.")
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nStopped. Nothing was written.")
        return 1

    name = app["name"]
    if args.dry_run:
        print("\n" + files[f"7-all-the-apps/{name}.yaml"])
        print("Dry run. It would write: " + ", ".join(files))
        return 0
    for path, text in files.items():
        (root / path).write_bytes(text.encode("utf-8"))
        print(f"Wrote {path}")
    print("\nNext:")
    step = 1
    if app["folders"]:
        print(f"{step}. Create the data folder before merging:\n     ssh {NFS_HOST} sudo mkdir /nfsshare/apps/{name}")
        step += 1
    if app["database"]:
        print(f"{step}. Add {name} to the 'wait for Sync' table in UPDATES.md.")
        step += 1
    print(f"{step}. Read `git diff`, then open a pull request. Merging deploys"
          + (" after you press Sync." if app["database"] else "."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
