#!/usr/bin/env bash
# Tests unmanaged-files.yml on this machine. It plants stray files in a temp folder and checks that
# the check names them, passes once they are listed, ignores files a package owns, and fails only
# in drift-check mode. Needs ansible-playbook and dpkg (Debian or Ubuntu). Changes nothing outside
# its temp folder.
#
#   ansible/test-unmanaged-files.sh
set -u

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export ANSIBLE_NOCOLOR=1 ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False

sbin="$work/sbin"
root="$work/root"
mkdir -p "$sbin" "$root" "$work/empty"
for f in "$sbin/known.sh" "$sbin/stray.sh" "$root/oops.sh"; do echo x > "$f"; done

# A tiny playbook that does only what the host playbooks end with.
cat > "$work/play.yml" <<EOF
- hosts: all
  gather_facts: false
  vars:
    fail_on_drift: false
  tasks:
    - ansible.builtin.include_tasks: $here/unmanaged-files.yml
EOF

# run KNOWN WATCH ROOT [ansible-playbook flags]: the first three are JSON lists and a folder.
# The output goes to $work/out.
run() {
    local known=$1 watch=$2 rootdir=$3
    shift 3
    ansible-playbook -i localhost, -c local "$@" \
        -e "{\"known_files\": $known, \"unmanaged_watch_dirs\": $watch, \"unmanaged_root_dir\": \"$rootdir\"}" \
        "$work/play.yml" > "$work/out" 2>&1
}

failures=0
pass() { echo "ok    $1"; }
fail() {
    echo "FAIL  $1"
    tail -15 "$work/out" | sed 's/^/        /'
    failures=$((failures + 1))
}
said() { grep -qF -- "$1" "$work/out"; }

watch="[\"$sbin\"]"
all_three="[\"$sbin/known.sh\", \"$sbin/stray.sh\", \"$root/oops.sh\"]"

run "[\"$sbin/known.sh\"]" "$watch" "$root" --check -e fail_on_drift=true
rc=$?
if [ "$rc" -ne 0 ] && said "nothing in this repo installs" && said "$sbin/stray.sh" && said "$root/oops.sh"; then
    pass "a drift check fails and names both unlisted files"
else
    fail "a drift check fails and names both unlisted files"
fi

run "$all_three" "$watch" "$root" --check -e fail_on_drift=true
rc=$?
if [ "$rc" -eq 0 ] && said "Nothing on the host sits outside the repo"; then
    pass "a drift check passes once every file is listed"
else
    fail "a drift check passes once every file is listed"
fi

run "[\"$sbin/known.sh\"]" "$watch" "$root" -e fail_on_drift=false
rc=$?
if [ "$rc" -eq 0 ] && said "Not installed by this repo" && said "$sbin/stray.sh"; then
    pass "a normal deploy reports strays but doesn't fail"
else
    fail "a normal deploy reports strays but doesn't fail"
fi

echo x > "$sbin/snap-x-1.mount"
run "$all_three" "$watch" "$root" --check -e fail_on_drift=true -e '{"unmanaged_ignore": ["snap-*.mount"]}'
rc=$?
if [ "$rc" -eq 0 ] && said "Nothing on the host sits outside the repo"; then
    pass "names matching unmanaged_ignore are skipped"
else
    fail "names matching unmanaged_ignore are skipped"
fi
rm "$sbin/snap-x-1.mount"

# Every file in this folder belongs to the base-files package, so none of them may be flagged.
owned_dir=/usr/share/doc/base-files
if [ -n "$(find "$owned_dir" -type f 2>/dev/null | head -1)" ]; then
    run "[]" "[\"$owned_dir\"]" "$work/empty" --check -e fail_on_drift=true
    rc=$?
    if [ "$rc" -eq 0 ]; then
        pass "files a package owns are ignored"
    else
        fail "files a package owns are ignored"
    fi
else
    echo "skip  files a package owns are ignored ($owned_dir has no files here)"
fi

ansible-playbook -i localhost, -c local --check \
    -e "{\"unmanaged_watch_dirs\": $watch, \"unmanaged_root_dir\": \"$root\"}" \
    "$work/play.yml" > "$work/out" 2>&1
rc=$?
if [ "$rc" -ne 0 ] && said "Set known_files"; then
    pass "it stops when a playbook forgot to list its files"
else
    fail "it stops when a playbook forgot to list its files"
fi

if [ "$failures" -eq 0 ]; then
    echo "ALL PASSED"
else
    echo "FAILED: $failures"
    exit 1
fi
