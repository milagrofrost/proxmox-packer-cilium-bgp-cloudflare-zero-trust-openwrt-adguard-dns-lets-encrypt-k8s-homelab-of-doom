#!/usr/bin/env bash
# Tests fail-on-drift.yml on this machine. A tiny playbook copies a file into a temp folder, then
# includes the drift check, and the test confirms that it fails only when a dry run with
# fail_on_drift=true would change something. Needs ansible-playbook. Changes nothing outside its
# temp folder.
#
#   ansible/test-fail-on-drift.sh
set -u

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export ANSIBLE_NOCOLOR=1 ANSIBLE_LOCALHOST_WARNING=False ANSIBLE_INVENTORY_UNPARSED_WARNING=False

echo "from the repo" > "$work/src.txt"

cat > "$work/play.yml" <<EOF
- hosts: all
  gather_facts: false
  vars:
    fail_on_drift: false
  tasks:
    - ansible.builtin.copy:
        src: $work/src.txt
        dest: $work/dest.txt
        mode: "0644"
      register: drift_file
    - ansible.builtin.include_tasks: $here/fail-on-drift.yml
      vars:
        drift_results: "{{ [drift_file] }}"
EOF

# run [ansible-playbook flags]: the output goes to $work/out.
run() { ansible-playbook -i localhost, -c local "$@" "$work/play.yml" > "$work/out" 2>&1; }

failures=0
pass() { echo "ok    $1"; }
fail() {
    echo "FAIL  $1"
    tail -15 "$work/out" | sed 's/^/        /'
    failures=$((failures + 1))
}
said() { grep -qF -- "$1" "$work/out"; }

# 1. The host (the temp folder) has no copy yet: a drift check must fail.
run --check -e fail_on_drift=true
rc=$?
if [ "$rc" -ne 0 ] && said "The host differs from the repo"; then
    pass "a drift check fails when a file would change"
else
    fail "a drift check fails when a file would change"
fi

# 2. The same dry run without the option only reports.
run --check
rc=$?
if [ "$rc" -eq 0 ]; then
    pass "a dry run without the option does not fail"
else
    fail "a dry run without the option does not fail"
fi

# 3. A real run installs the file, and must not have touched anything it was not asked to.
run -e fail_on_drift=true
rc=$?
if [ "$rc" -eq 0 ] && cmp -s "$work/src.txt" "$work/dest.txt"; then
    pass "a normal deploy ignores the option and installs the file"
else
    fail "a normal deploy ignores the option and installs the file"
fi

# 4. Now the file matches, so the drift check passes.
run --check -e fail_on_drift=true
rc=$?
if [ "$rc" -eq 0 ] && said "The host matches the repo"; then
    pass "a drift check passes once the host matches"
else
    fail "a drift check passes once the host matches"
fi

# 5. Edit the installed file behind the repo's back: the drift check must catch it.
echo "edited by hand" > "$work/dest.txt"
run --check -e fail_on_drift=true
rc=$?
if [ "$rc" -ne 0 ] && said "The host differs from the repo"; then
    pass "a drift check fails after a hand edit"
else
    fail "a drift check fails after a hand edit"
fi

if [ "$failures" -eq 0 ]; then
    echo "ALL PASSED"
else
    echo "FAILED: $failures"
    exit 1
fi
