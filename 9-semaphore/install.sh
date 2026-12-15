#!/usr/bin/env bash
# Install Semaphore UI (+ Terraform, Ansible, git) as a native systemd service on a Debian or Ubuntu
# machine (arm64 or amd64). Optional: the rest of this repo works without it.
#
#   ./install.sh                         dry run: checks this machine, prints what it WOULD do
#   sudo ./install.sh --apply            do it
#   ./install.sh --remote user@host      dry run on another machine over SSH (nothing copied permanently)
#   ./install.sh --remote user@host --apply
#
# Safe to re-run. It never touches disks, mounts or NFS exports. It creates no admin user and stores no
# passwords: see README.md for that step. Run with --help for the options.
set -euo pipefail

# ---- settings: change here, or override with a flag / an environment variable of the same name ----
: "${SEMAPHORE_VERSION:=2.20.23}"
: "${TERRAFORM_VERSION:=1.9.4}"      # match the version your Terraform state was written with
: "${PORT:=3000}"
: "${BIND:=}"                        # empty = all interfaces. 127.0.0.1 = this machine only
: "${MAX_PARALLEL_TASKS:=2}"         # how many Terraform/Ansible jobs may run at once
: "${MEMORY_MAX:=1G}"                # hard memory cap for Semaphore and the jobs it starts
: "${INSTALL_TERRAFORM:=1}"
: "${INSTALL_ANSIBLE:=1}"
: "${DATA_DIR:=/var/lib/semaphore}"
CONF_DIR="/etc/semaphore"
CONF="${CONF_DIR}/config.json"
UNIT="/etc/systemd/system/semaphore.service"
HASHICORP_FPR="D55C0D1AC78A8D8126CB631CFC9CA96ACA026560"   # confirm at https://www.hashicorp.com/trust
# --------------------------------------------------------------------------------------------------

APPLY=0
REMOTE=""
usage() { sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; cat <<'H'

Options:
  --apply                  make the changes (default is a dry run)
  --remote USER@HOST       run on another machine over SSH (needs sudo there for --apply)
  --port N                 web port (default 3000)
  --bind ADDR              listen address (default all; 127.0.0.1 for local only)
  --semaphore-version X    default 2.20.23
  --terraform-version X    default 1.9.4
  --no-terraform           skip Terraform        --no-ansible    skip Ansible
  --max-parallel N         concurrent jobs (default 2)
  --memory-max SIZE        systemd MemoryMax (default 1G)
  --data-dir PATH          database and job scratch space (default /var/lib/semaphore)
  -h, --help
H
}

ORIG_ARGS=("$@")
while [ $# -gt 0 ]; do
  case "$1" in
    --apply) APPLY=1 ;;
    --remote) REMOTE="${2:?--remote needs user@host}"; shift ;;
    --port) PORT="${2:?}"; shift ;;
    --bind) BIND="${2:?}"; shift ;;
    --semaphore-version) SEMAPHORE_VERSION="${2:?}"; shift ;;
    --terraform-version) TERRAFORM_VERSION="${2:?}"; shift ;;
    --no-terraform) INSTALL_TERRAFORM=0 ;;
    --no-ansible) INSTALL_ANSIBLE=0 ;;
    --max-parallel) MAX_PARALLEL_TASKS="${2:?}"; shift ;;
    --memory-max) MEMORY_MAX="${2:?}"; shift ;;
    --data-dir) DATA_DIR="${2:?}"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

# ---- remote mode: copy this script to a temp file on the target, run it there, remove it ----
if [ -n "$REMOTE" ]; then
  fwd=(); skip=0
  for a in "${ORIG_ARGS[@]}"; do
    if [ "$skip" -eq 1 ]; then skip=0; continue; fi
    if [ "$a" = "--remote" ]; then skip=1; continue; fi
    fwd+=("$(printf '%q' "$a")")
  done
  tmp=$(ssh "$REMOTE" 'mktemp /tmp/semaphore-install.XXXXXX')
  trap 'ssh "$REMOTE" "rm -f $tmp" >/dev/null 2>&1 || true' EXIT
  ssh "$REMOTE" "cat > $tmp" < "$0"
  if [ "$APPLY" -eq 1 ]; then ssh -t "$REMOTE" "sudo bash $tmp ${fwd[*]}"; else ssh "$REMOTE" "bash $tmp ${fwd[*]}"; fi
  exit $?
fi

say()  { printf '\n== %s\n' "$*"; }
do_it() { if [ "$APPLY" -eq 1 ]; then "$@"; else printf '   [dry-run] %s\n' "$*"; fi; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

[ "$APPLY" -eq 0 ] || [ "$(id -u)" -eq 0 ] || die "--apply needs root: run it with sudo."

say "Preflight"
case "$(uname -m)" in
  aarch64|arm64) ARCH=arm64 ;;
  x86_64|amd64)  ARCH=amd64 ;;
  *) die "unsupported CPU: $(uname -m) (need arm64 or amd64)." ;;
esac
. /etc/os-release
case "${ID:-}" in debian|ubuntu|raspbian) ;; *) die "written for Debian or Ubuntu, got ${PRETTY_NAME:-unknown}." ;; esac
command -v systemctl >/dev/null || die "systemd is required."
avail_mb=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
[ "$avail_mb" -ge 700 ] || die "only ${avail_mb} MB RAM available, want at least 700."
root_free_gb=$(df -BG --output=avail / | tail -1 | tr -dc '0-9')
[ "$root_free_gb" -ge 3 ] || die "only ${root_free_gb} GB free on /, want at least 3."
if ss -tln 2>/dev/null | grep -q ":${PORT} "; then
  systemctl is-active --quiet semaphore 2>/dev/null || die "port ${PORT} is already in use by something else."
fi
echo "   ok: ${PRETTY_NAME}, ${ARCH}, ${avail_mb} MB RAM available, ${root_free_gb} GB free on /"
echo "   mode: $([ "$APPLY" -eq 1 ] && echo APPLY || echo 'DRY RUN (no changes)')"
echo "   plan: Semaphore ${SEMAPHORE_VERSION} on port ${PORT}, max ${MAX_PARALLEL_TASKS} jobs, ${MEMORY_MAX} memory cap"
echo "         terraform: $([ "$INSTALL_TERRAFORM" = 1 ] && echo "${TERRAFORM_VERSION}" || echo skip), ansible: $([ "$INSTALL_ANSIBLE" = 1 ] && echo yes || echo skip)"

say "Packages"
pkgs="git sqlite3 curl gnupg ca-certificates openssl"
[ "$INSTALL_ANSIBLE" = 1 ] && pkgs="$pkgs ansible"
do_it apt-get update -qq
do_it apt-get install -y --no-install-recommends $pkgs

if [ "$INSTALL_TERRAFORM" = 1 ]; then
  say "Terraform ${TERRAFORM_VERSION} from the HashiCorp apt repo"
  if dpkg -s terraform 2>/dev/null | grep -q "^Version: ${TERRAFORM_VERSION}"; then
    echo "   already installed"
  elif [ "$APPLY" -eq 1 ]; then
    install -d -m 0755 /usr/share/keyrings
    curl -fsSL https://apt.releases.hashicorp.com/gpg | gpg --dearmor --yes -o /usr/share/keyrings/hashicorp.gpg
    got=$(gpg --show-keys --with-colons /usr/share/keyrings/hashicorp.gpg | awk -F: '/^fpr/ {print $10; exit}')
    [ "$got" = "$HASHICORP_FPR" ] || die "HashiCorp key fingerprint mismatch (got ${got}). Check https://www.hashicorp.com/trust before changing it."
    echo "deb [signed-by=/usr/share/keyrings/hashicorp.gpg] https://apt.releases.hashicorp.com ${VERSION_CODENAME} main" \
      > /etc/apt/sources.list.d/hashicorp.list
    apt-get update -qq
    apt-get install -y "terraform=${TERRAFORM_VERSION}-*"
    apt-mark hold terraform
  else
    echo "   [dry-run] add the HashiCorp key (fingerprint checked) and repo, install terraform=${TERRAFORM_VERSION}-*, hold it"
  fi
fi

say "Semaphore ${SEMAPHORE_VERSION} (.deb, ${ARCH}, sha256 checked)"
if dpkg -s semaphore 2>/dev/null | grep -q "^Version: ${SEMAPHORE_VERSION}"; then
  echo "   already installed"
elif [ "$APPLY" -eq 1 ]; then
  base="https://github.com/semaphoreui/semaphore/releases/download/v${SEMAPHORE_VERSION}"
  deb="semaphore_${SEMAPHORE_VERSION}_linux_${ARCH}.deb"
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
  curl -fsSL -o "${tmp}/${deb}" "${base}/${deb}"
  curl -fsSL -o "${tmp}/checksums.txt" "${base}/semaphore_${SEMAPHORE_VERSION}_checksums.txt"
  ( cd "$tmp" && grep " ${deb}\$" checksums.txt | sha256sum -c - ) || die "checksum mismatch."
  apt-get install -y "${tmp}/${deb}"
else
  echo "   [dry-run] download semaphore_${SEMAPHORE_VERSION}_linux_${ARCH}.deb and its checksums, verify, apt install"
fi

say "Service user and directories"
id semaphore >/dev/null 2>&1 || do_it useradd --system --home-dir "$DATA_DIR" --shell /usr/sbin/nologin semaphore
do_it install -d -o semaphore -g semaphore -m 0750 "$DATA_DIR" "${DATA_DIR}/tmp"
do_it install -d -o root -g semaphore -m 0750 "$CONF_DIR"

say "Config ${CONF} (fresh random secrets; left alone if it already exists)"
if [ -e "$CONF" ]; then
  echo "   exists, leaving it alone"
elif [ "$APPLY" -eq 1 ]; then
  (
    umask 077
    cat > "$CONF" <<JSON
{
  "dialect": "sqlite",
  "sqlite": { "host": "${DATA_DIR}/semaphore.sqlite" },
  "port": "${BIND}:${PORT}",
  "tmp_path": "${DATA_DIR}/tmp",
  "max_parallel_tasks": ${MAX_PARALLEL_TASKS},
  "cookie_hash": "$(openssl rand -base64 32)",
  "cookie_encryption": "$(openssl rand -base64 32)",
  "access_key_encryption": "$(openssl rand -base64 32)"
}
JSON
  )
  chown root:semaphore "$CONF"; chmod 0640 "$CONF"
  echo "   written (0640 root:semaphore). BACK UP access_key_encryption: without it stored secrets are unreadable."
else
  echo "   [dry-run] write ${CONF}: sqlite in ${DATA_DIR}, port ${BIND}:${PORT}, random cookie/access-key secrets"
fi

say "systemd unit ${UNIT}"
if [ "$APPLY" -eq 1 ]; then
  cat > "$UNIT" <<UNITEOF
[Unit]
Description=Semaphore UI
After=network-online.target
Wants=network-online.target

[Service]
User=semaphore
Group=semaphore
WorkingDirectory=${DATA_DIR}
ExecStart=/usr/bin/semaphore server --config ${CONF}
Restart=on-failure
RestartSec=5
# Keep Semaphore, and the Terraform/Ansible it starts, from starving whatever else this machine does.
MemoryMax=${MEMORY_MAX}
Nice=10
IOSchedulingClass=idle
NoNewPrivileges=true
ProtectSystem=full
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
UNITEOF
  systemctl daemon-reload
  systemctl enable --now semaphore
  sleep 3
  systemctl is-active --quiet semaphore && echo "   running" || { journalctl -u semaphore -n 20 --no-pager; die "service did not start."; }
else
  echo "   [dry-run] write the unit (MemoryMax=${MEMORY_MAX}, Nice=10, idle IO), enable and start it"
fi

say "Done"
echo "   UI: http://$(hostname -I 2>/dev/null | awk '{print $1}'):${PORT}  (plain HTTP: keep it on your LAN, do not publish it)"
echo "   Next: create the admin user, see 9-semaphore/README.md"
[ "$APPLY" -eq 1 ] || echo "   This was a dry run. Add --apply to install."
