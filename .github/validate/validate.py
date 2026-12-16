#!/usr/bin/env python3
"""Check the repo's Kubernetes manifests before they are merged. Merging to main deploys.

  python .github/validate/validate.py

Needs PyYAML, helm, kustomize and kubeconform. Three checks:
  1. Helm: both charts lint and render.
  2. Schemas: every manifest, rendered chart and the Argo CD install match what the API accepts.
  3. Rules: the ones in AGENTS.md that a machine can check. Exceptions are in rules.yaml.
"""
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]

KUBERNETES = "1.36.6"  # what the cluster runs; change it with an upgrade
CRD_SCHEMAS = (
    "https://raw.githubusercontent.com/datreeio/CRDs-catalog/"
    "d2e317b7e8745be8edec578f8fab731be1a4a345/"
    "{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"
)
# No published schema for these, so only the rules look at them.
NO_SCHEMA = "TunnelBinding,ClusterTunnel,CustomResourceDefinition,Kustomization"

CHARTS = [
    "7-all-the-apps/gateways-with-https-backends",
    "6-extracurriculars/internal-app-external-access/custom-ingresses",
]
# Not manifests until something fills them in.
NOT_YAML_YET = [f"{chart}/templates/" for chart in CHARTS] + ["7-all-the-apps/template/"]
# What Argo CD applies. Every document in these has to be a manifest.
DEPLOYED = re.compile(r"^(7-all-the-apps|argocd/apps)/[^/]+\.ya?ml$")

PLACEHOLDER = "aGVsbG8NCg=="
PINNED = re.compile(r"^[^@\s]+:(?!latest@)[\w][\w.-]*@sha256:[0-9a-f]{64}$")
DATABASE = re.compile(r"(^|/)(postgres|postgis|mariadb|mysql|mongo)[:@]")
MANUAL_LIST = re.compile(r"has \.path\.filename \(list ([^)]*)\)")


def pod_spec(doc):
    kind, spec = doc.get("kind"), doc.get("spec") or {}
    if kind == "Pod":
        return spec
    if kind == "CronJob":
        spec = (spec.get("jobTemplate") or {}).get("spec") or {}
    if kind in ("Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob"):
        return (spec.get("template") or {}).get("spec") or {}
    return {}


def containers(pod):
    return (pod.get("initContainers") or []) + (pod.get("containers") or [])


def label(doc):
    meta = doc.get("metadata") or {}
    return "/".join(filter(None, [doc.get("kind"), meta.get("namespace"), meta.get("name")]))


def secret_findings(path, doc):
    """This repo is public. A Secret in it holds the placeholder and nothing else."""
    if doc.get("kind") != "Secret":
        return
    real = [k for k, v in (doc.get("data") or {}).items() if v != PLACEHOLDER]
    real += list(doc.get("stringData") or {})
    for key in real:
        # Name the key, never the value: this ends up in a public log.
        yield ("secret", path, f"{label(doc)} {key}",
               "holds something other than the placeholder; create real secrets by hand")


def image_findings(path, doc):
    for container in containers(pod_spec(doc)):
        image = container.get("image", "")
        if not PINNED.match(image):
            yield ("image", path, image, "pin it as name:version@sha256:…")


def app_findings(path, doc, manual_sync):
    pod, meta = pod_spec(doc), doc.get("metadata") or {}
    name = label(doc)

    if doc.get("kind") == "Deployment":
        mounts = any("persistentVolumeClaim" in v or "hostPath" in v for v in pod.get("volumes") or [])
        if mounts and (doc["spec"].get("strategy") or {}).get("type") != "Recreate":
            yield ("recreate", path, name, "mounts a volume, so needs strategy: Recreate")

    if doc.get("kind") == "Namespace" and path.startswith("7-all-the-apps/"):
        if not (meta.get("annotations") or {}).get("catalog.frostbit.in/purpose"):
            yield ("purpose", path, name, "say what it is for in catalog.frostbit.in/purpose")

    access = [key for key in ("hostNetwork", "hostPID", "hostIPC") if pod.get(key)]
    access += ["hostPath" for v in pod.get("volumes") or [] if "hostPath" in v]
    for container in containers(pod):
        security = container.get("securityContext") or {}
        if security.get("privileged"):
            access.append("privileged")
        access += (security.get("capabilities") or {}).get("add") or []
    if doc.get("kind") == "ClusterRoleBinding":
        access.append("cluster-wide-role")
    for what in sorted(set(access)):
        yield ("host-access", path, f"{name} {what}", "reaches outside its own namespace or container")

    file = path.rsplit("/", 1)[-1]
    if path.startswith("7-all-the-apps/") and file not in manual_sync:
        if any(DATABASE.search(c.get("image", "")) for c in containers(pod)):
            yield ("database-sync", path, name,
                   "a database must wait for Sync: add the file to the list in argocd/apps/apps.yaml")


def hostnames(doc):
    if doc.get("kind") != "TunnelBinding":
        return []
    return [(s.get("spec") or {}).get("fqdn") or s.get("name") for s in doc.get("subjects") or []]


def review(found, published, rules):
    """Take out what rules.yaml allows, and complain about entries that no longer match anything."""
    allowed = {(rule, entry) for rule, entries in (rules.get("exceptions") or {}).items()
               for entry in entries}
    used, problems = set(), []
    for rule, path, subject, message in found:
        entry = f"{path} {subject}"
        if (rule, entry) in allowed:
            used.add((rule, entry))
        else:
            problems.append(f"[{rule}] {path}: {subject}: {message}")
    for rule, entry in sorted(allowed - used):
        problems.append(f"[stale] rules.yaml: {rule}: '{entry}' matches nothing, so remove it")

    listed = set(rules.get("published") or [])
    for host in sorted(set(published) - listed):
        problems.append(f"[published] {published[host]}: {host} goes on the internet. "
                        "Check what Cloudflare Access does for it, then add it to rules.yaml")
    for host in sorted(listed - set(published)):
        problems.append(f"[stale] rules.yaml: published: '{host}' is in no TunnelBinding, so remove it")
    return problems


def repo_yaml():
    out = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "*.yaml", "*.yml"],
        cwd=ROOT, check=True, capture_output=True, encoding="utf-8").stdout
    return sorted(p for p in out.split("\0") if p and (ROOT / p).is_file())


def run(*command):
    """Run a tool; return its output, or None if it failed (its own message is printed)."""
    if not shutil.which(command[0]):
        sys.exit(f"{command[0]} is not installed")
    done = subprocess.run(command, cwd=ROOT, capture_output=True, encoding="utf-8")
    if done.returncode:
        print(done.stdout + done.stderr)
        return None
    return done.stdout


class Loader(yaml.SafeLoader):
    """PyYAML keeps the last of two equal keys without a word; the cluster may not."""

    def construct_mapping(self, node, deep=False):
        keys = [key.value for key, _ in node.value if key.value != "<<"]
        for key in keys:
            if keys.count(key) > 1:
                raise yaml.constructor.ConstructorError(
                    None, None, f"'{key}' is there twice", node.start_mark)
        return super().construct_mapping(node, deep)


def documents(text):
    return [d for d in yaml.load_all(text, Loader) if d is not None]


def without_nulls(value):
    """The API server reads `matches: null` as not set. The schemas would reject it."""
    if isinstance(value, dict):
        return {k: without_nulls(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [without_nulls(v) for v in value]
    return value


def main():
    problems = []
    manifests = {}  # where it came from -> documents

    with tempfile.TemporaryDirectory() as tmp:
        def rendered(source, text):
            if text is None:
                problems.append(f"[render] {source}: did not render")
                return
            manifests[source] = documents(text)

        for chart in CHARTS:
            if run("helm", "lint", "--quiet", chart) is None:
                problems.append(f"[helm] {chart}: lint failed")
            rendered(chart, run("helm", "template", "check", chart))
        rendered("argocd/install", run("kustomize", "build", "argocd/install"))

        for path in repo_yaml():
            if path.startswith(tuple(NOT_YAML_YET)) or path.startswith(".github/"):
                continue
            try:
                docs = documents((ROOT / path).read_text(encoding="utf-8-sig"))
            except yaml.YAMLError as error:
                problems.append(f"[yaml] {path}: {' '.join(str(error).split())}")
                continue
            found = [d for d in docs if isinstance(d, dict) and d.get("apiVersion") and d.get("kind")]
            if DEPLOYED.match(path) and len(found) != len(docs):
                problems.append(f"[yaml] {path}: a document has no apiVersion or kind")
            # Chart.yaml and Helm values files have no kind.
            if found and not path.endswith("kustomization.yaml"):
                manifests[path] = found

        # kubeconform reads copies, named after where they came from.
        copies = []
        for source, docs in manifests.items():
            copy = pathlib.Path(tmp, source.replace("/", "__").removesuffix(".yaml") + ".yaml")
            copy.write_text(yaml.safe_dump_all(map(without_nulls, docs)), encoding="utf-8")
            copies.append(str(copy))

        print(f"Checking {len(manifests)} files and renders against Kubernetes {KUBERNETES}")
        schemas = run("kubeconform", "-strict", "-summary", "-kubernetes-version", KUBERNETES,
                      "-schema-location", "default", "-schema-location", CRD_SCHEMAS,
                      "-skip", NO_SCHEMA, *copies)
        if schemas is None:
            problems.append("[schema] kubeconform failed, see above")
        else:
            print(schemas.strip())

    appset = (ROOT / "argocd/apps/apps.yaml").read_text(encoding="utf-8")
    listed = MANUAL_LIST.search(appset)
    manual_sync = set(re.findall(r'"([^"]+)"', listed.group(1))) if listed else set()

    found, published = [], {}
    for source, docs in manifests.items():
        deployed = bool(DEPLOYED.match(source)) or source in CHARTS
        for doc in docs:
            found += secret_findings(source, doc)
            if deployed or source == "argocd/install":
                found += image_findings(source, doc)
            if deployed:
                found += app_findings(source, doc, manual_sync)
            if deployed or source == "argocd/install":
                published.update({host: source for host in hostnames(doc)})

    rules = yaml.safe_load((ROOT / ".github/validate/rules.yaml").read_text(encoding="utf-8"))
    problems += review(found, published, rules)

    if problems:
        print(f"\n{len(problems)} problem(s):")
        for problem in problems:
            print(f"  {problem}")
        sys.exit(1)
    print("All checks passed")


if __name__ == "__main__":
    main()
