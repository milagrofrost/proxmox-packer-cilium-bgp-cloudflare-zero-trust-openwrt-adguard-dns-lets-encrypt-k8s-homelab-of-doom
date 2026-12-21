#!/usr/bin/env python3
"""Encrypt Secrets at rest in etcd. Run as root on the control plane, by encryption.yml.

With --check it changes nothing. Running it again does only what is still missing.
It never prints a key or a Secret's value.
"""
import base64
import difflib
import json
import os
import shutil
import subprocess
import sys
import time

DIR = "/etc/kubernetes/enc"
CONFIG = f"{DIR}/encryption.yaml"
MANIFEST = "/etc/kubernetes/manifests/kube-apiserver.yaml"
# Not in manifests/: the kubelet would run a copy left there.
BACKUP = "/etc/kubernetes/tmp/kube-apiserver.yaml.before-encryption"
FLAG = f"--encryption-provider-config={CONFIG}"
KUBECTL = ["kubectl", "--kubeconfig", "/etc/kubernetes/admin.conf"]
CHECK = "--check" in sys.argv

# New lines in the manifest, each placed right under the line it follows.
INSERTS = [
    ("    - kube-apiserver\n", f"    - {FLAG}\n"),
    ("    volumeMounts:\n", f"    - mountPath: {DIR}\n      name: encryption\n      readOnly: true\n"),
    ("  volumes:\n", f"  - hostPath:\n      path: {DIR}\n      type: Directory\n    name: encryption\n"),
]
# The same for kubeadm, so that an upgrade writes the manifest with them too.
KUBEADM = f"""apiServer:
  extraArgs:
  - name: encryption-provider-config
    value: {CONFIG}
  extraVolumes:
  - name: encryption
    hostPath: {DIR}
    mountPath: {DIR}
    readOnly: true
    pathType: Directory
"""


def run(*command, stdin=None, check=True):
    done = subprocess.run(command, input=stdin, capture_output=True, text=True)
    if check and done.returncode:
        sys.exit(f"{' '.join(command[:6])}... failed: {done.stderr[-600:]}")
    return done


def write_key():
    if os.path.exists(CONFIG):
        return print("key: already there")
    if CHECK:
        return print(f"key: WOULD create {CONFIG} with a new random key")
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    key = base64.b64encode(os.urandom(32)).decode()
    # identity comes second, so Secrets written before this can still be read.
    text = f"""apiVersion: apiserver.config.k8s.io/v1
kind: EncryptionConfiguration
resources:
- resources: [secrets]
  providers:
  - secretbox:
      keys:
      - name: key1
        secret: {key}
  - identity: {{}}
"""
    with os.fdopen(os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        file.write(text)
    print("key: created")


def apiserver_up():
    running = run("pgrep", "-f", f"^kube-apiserver .*{FLAG}", check=False).returncode == 0
    return running and run(*KUBECTL, "get", "--raw", "/readyz", check=False).returncode == 0


def put_manifest(text):
    temporary = "/etc/kubernetes/tmp/kube-apiserver.yaml.new"
    with open(temporary, "w") as file:
        file.write(text)
    os.chmod(temporary, 0o600)
    os.replace(temporary, MANIFEST)  # one step, so the kubelet never sees half an edit


def edit_manifest():
    with open(MANIFEST) as file:
        old = file.read()
    if "--encryption-provider-config" in old:
        return print("apiserver: already has the flag")
    new = old
    for after, added in INSERTS:
        if new.count("\n" + after) != 1:
            sys.exit(f"{MANIFEST} is not laid out as expected near {after.strip()!r}; nothing changed")
        new = new.replace("\n" + after, "\n" + after + added)
    if CHECK:
        print("apiserver: WOULD change the manifest and restart the API:")
        return print("".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), n=1)))
    shutil.copy2(MANIFEST, BACKUP)
    put_manifest(new)
    print("apiserver: restarting, waiting up to 5 minutes")
    for _ in range(60):
        time.sleep(5)
        if apiserver_up():
            return print("apiserver: back, with encryption on")
    put_manifest(old)
    sys.exit("The API did not come back, so the old manifest was restored. No Secret was rewritten.")


def edit_kubeadm():
    config = json.loads(run(*KUBECTL, "-n", "kube-system", "get", "cm", "kubeadm-config", "-o", "json").stdout)
    text = config["data"]["ClusterConfiguration"]
    if "encryption-provider-config" in text:
        return print("kubeadm: already recorded")
    if "apiServer: {}\n" not in text:
        sys.exit("kubeadm-config has its own apiServer settings; add the encryption ones by hand")
    if CHECK:
        return print("kubeadm: WOULD record the flag and volume, so upgrades keep them")
    config["data"]["ClusterConfiguration"] = text.replace("apiServer: {}\n", KUBEADM)
    run(*KUBECTL, "replace", "-f", "-", stdin=json.dumps(config))
    print("kubeadm: recorded")


def count_secrets():
    """(all, not yet encrypted), read from etcd itself."""
    etcd = run(*KUBECTL, "-n", "kube-system", "get", "pods", "-l", "component=etcd", "-o", "name").stdout.split()[0]
    pki = "/etc/kubernetes/pki/etcd"
    out = run(*KUBECTL, "-n", "kube-system", "exec", etcd, "--", "etcdctl",
              f"--cacert={pki}/ca.crt", f"--cert={pki}/healthcheck-client.crt", f"--key={pki}/healthcheck-client.key",
              "get", "/registry/secrets/", "--prefix", "-w", "json").stdout
    values = [base64.b64decode(item["value"]) for item in json.loads(out).get("kvs", [])]
    return len(values), sum(not value.startswith(b"k8s:enc:") for value in values)


def rewrite_secrets():
    """Only a write gets encrypted, so write each Secret back unchanged."""
    total, plain = count_secrets()
    print(f"secrets: {plain} of {total} not encrypted")
    if not plain or CHECK:
        return
    for attempt in range(3):  # one that changed between read and write is caught next time round
        secrets = run(*KUBECTL, "get", "secrets", "-A", "-o", "json").stdout
        run(*KUBECTL, "replace", "-f", "-", stdin=secrets, check=False)
        total, plain = count_secrets()
        print(f"secrets: pass {attempt + 1}, {plain} of {total} not encrypted")
        if not plain:
            return
    sys.exit("Some Secrets are still not encrypted. Run this again. Do not remove the key or the flag.")


if __name__ == "__main__":
    write_key()
    edit_manifest()
    edit_kubeadm()
    rewrite_secrets()
