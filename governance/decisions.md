# Decision log

Every decision made under [GOVERNANCE.md](../GOVERNANCE.md) goes here, newest first: what, which rule, who
decided, and why. One entry is a few lines. If the same kind of case could come up again, the entry should end
with a pointer to the rule it created or changed.

An entry is added when an agent acts under an **act** rule on something unusual, and always when it asked and the
owner answered. Routine automerges (a Renovate pull request that merged itself) are in the pull request list and
do not need an entry.

Entry format:

    ### D<number>: <title> (<date>)
    - Rule: <id from rules.yaml, or "none">
    - Decided by: <owner | agent>
    - What: ...
    - Why: ...
    - Rule written: <id, or "no">

---

### D16: Guacamole, a browser desktop for minnie (2026-12-30)
- Rule: new-app-or-public-name
- Decided by: owner
- What: A new app, `7-all-the-apps/guacamole.yaml`, published as `guacamole.frostbit.in` behind Cloudflare Access.
- Why: The owner asked for a web remote desktop to his PC. Merging the pull request is the approval of the name.
- Rule written: no.

### D15: Flying K8s comes into the repo (2026-12-21)
- Rule: new-app-or-public-name
- Decided by: owner
- What: The hand-applied `flying-k8s` deployment becomes `7-all-the-apps/flying-k8s.yaml`, rather than being deleted.
- Why: The flying toasters demo still reads what it uploads.
- Rule written: no.

### D14: Open WebUI counts as an app that keeps data (2026-12-21)
- Rule: upgrade-check-held, change-the-rules
- Decided by: owner (approved the upgrade, then asked for this change)
- What: Merged the held upgrade from v0.3.32 to v0.14.3 after a backup to the NFS server. It converted the
  database. Added `open-webui` to `stateful_apps` and `STATEFUL`, and moved it from Renovate tier 2 to tier 3.
- Why: Its database changes between versions, so putting the old image back does not undo an upgrade, and a
  patch should not merge itself.
- Rule written: yes, the stateful list.

### D13: Two held upgrades let through with the label (2026-12-17)
- Rule: upgrade-check-held
- Decided by: owner (after the agent read the release notes and checked what each app holds)
- What: Added `upgrade-check-ok` to the changedetection.io 0.60.10 to 0.71.4 and esphome 2026.10.2 to 2026.12.1
  pull requests, then merged them with mybibliotheca 3.0.4. Both apps came back healthy; changedetection kept its
  watches and ran its own data migrations (it keeps `url-watches-before-NN.json` copies).
- Why: changedetection's release notes carry about ten security fixes; esphome's two breaking notes cover
  components that no config here uses (its folder holds no active devices). The new scan findings were the same
  two OpenSSL advisories (CVE-2026-107494 and CVE-2026-124709) that also held the redis rebuild closed in D8.
- Rule written: no. If freshly built images keep being held only by those two advisories, write a rule for it.
- mybibliotheca 3.0.4 was merged without the label (the check was clean). It waits for a manual Sync.

### D12: Samba replaced, keeping the same login and sharing all of /nfsshare (2026-12-17)
- Rule: apply-by-hand
- Decided by: owner (told the agent to replace it, keep the login, use Kubernetes secrets, and share all of nfsshare)
- What: `dperson/samba` (2021, no version tag) is replaced by `dockurr/samba` 4.23.10 with a digest. The login stays
  the same but now comes from the `smb-users` Secret, created by hand and never committed. The share is still all of
  `/nfsshare`, read-write. The empty `pxe` guest share is gone.
- Why: The old image was unmaintained and could not be tracked by Renovate. The agent had advised retiring it, or at
  least narrowing the share, and noted the password is the same as the username; the owner chose to keep both.
- Rule written: no. The old password stays in git history, so only changing the login would remove it.

### D11: Docs follow the cluster, not the other way round (2026-12-17)
- Rule: change-the-rules
- Decided by: owner
- What: Deleted the unused `custom-ingresses` chart and its guide folder, and pointed the one link to it at the
  `gateways` chart's README, which already covers the same ground. Added a line to AGENTS.md: if something is not
  deployed and nothing needs it, delete it and fix the docs.
- Why: The chart was never installed in the cluster; `gateways` manages all six proxies. Keeping it only because
  a document mentioned it made the repo describe a cluster that does not exist.
- Rule written: an AGENTS.md ground rule, not a governance rule. Deleting repo files goes through a pull request
  the owner merges, so it needs no standing permission.

### D10: nginx proxies upgraded by hand with Helm (2026-12-17)
- Rule: apply-by-hand
- Decided by: owner (asked to see the diff first, then told the agent to run it)
- What: Ran `helm upgrade gateways` from `main` (revision 5 to 6). It changed exactly six lines, the nginx image of
  the six proxies (`adguard`, `c30`, `router`, `semaphore`, `hubble`, `kube`), from 1.31.8 to 1.31.11. All six
  came back healthy with no restarts and their pages answered.
- Why: The merged Renovate update only changes the repo for this chart. The image it replaces had 68 fixable
  CRITICAL/HIGH findings; the new one has 5, and three nginx releases fixed security bugs.
- Rule written: no. The order was the pattern: dry run, show the diff, ask, apply, verify. Rollback is
  `helm rollback gateways 5`.
- Found on the way: the `custom-ingresses` chart is not installed in the cluster, and `gateways` manages all six.

### D9: Renovate may open 5 pull requests an hour, not 2 (2026-12-17)
- Rule: change-the-rules
- Decided by: owner
- What: Added `"prHourlyLimit": 5` to `renovate.json`. The limit on open pull requests stays at 5 (D1).
- Why: With Renovate's default of 2 an hour, a backlog of about 12 updates would have taken around six hours to
  appear. The open limit still caps how many wait for review at once.
- Rule written: no.

### D8: Closed a held digest update instead of merging it (2026-12-17)
- Rule: upgrade-check-held
- Decided by: owner (agent recommended it)
- What: Closed the Renovate pull request for a redis `7.4.12-alpine` digest rebuild. The Upgrade check had held it:
  the new build had 7 new fixable HIGH findings (OpenSSL and busybox) that the running build did not, and the
  cause could not be explained. Three other digest rebuilds, with no new findings, were left to merge.
- Why: A newer build of the same version should not have more findings, so the evidence was odd, and the app
  keeps data. Closing only skips that one digest; Renovate offers the next build.
- Rule written: no. If it keeps happening, add a rule for "a rebuild with more findings than the running image".

### D7: A vulnerability scan that cannot run holds the upgrade (2026-12-17)
- Rule: upgrade-check-held
- Decided by: agent proposed, owner merged it
- What: In the Upgrade check, "the scan could not run" counts as a hold, the same as a new finding. Missing
  release notes do not hold anything.
- Why: An upgrade nobody could check should not merge itself. Release notes are advice; the scan is evidence.
- Rule written: yes, upgrade-check-held says "or whose scan could not run".

### D6: Old Home Assistant database files deleted, two kept (2026-12-17)
- Rule: delete-data
- Decided by: owner (asked for the cleanup); agent chose what to keep
- What: Deleted the five old `home-assistant_v2.db.corrupt.*` sets from 2021 to April 2025, about 1 GB. Kept the
  two small files from the 2026-11-03 upgrade incident, which are recent.
- Why: They were dead copies that made every nightly backup larger. A good backup from that morning existed.
- Rule written: no.

### D5: Plex retired (2026-12-17)
- Rule: delete-data, change-the-rules, apply-by-hand
- Decided by: owner
- What: Removed Plex from the repo, then the namespace and the two volume objects from the cluster. The owner
  then confirmed deleting its 210 MB app folder from the NFS server after seeing what was in it. The nightly
  snapshots were left to age out.
- Why: The owner no longer uses it. Argo CD does not prune, so the cluster side was done by hand after the
  merge. Deletion followed a listing of the contents and a statement of what could be recovered.
- Rule written: no (a retirement is a one-off), but the order it followed is the pattern: repo first, cluster
  second, data last and only on a named target.

### D4: Token for the auto-revert workflow (2026-12-17)
- Rule: credentials
- Decided by: owner
- What: A fine-grained token for this repository only, Contents and Pull requests read and write, stored as an
  Actions secret and in Argo CD's notifications Secret, never printed. The owner chose the expiry.
- Why: The workflow has to open a pull request whose checks then run, which the default token cannot do.
- Rule written: no.

### D3: Where upgrade notices go (2026-12-17)
- Rule: none
- Decided by: owner
- What: Telegram, through Home Assistant's existing notify entity.
- Why: It is already where the owner's other alerts arrive.
- Rule written: no.

### D2: Risk tiers for Renovate (2026-12-17)
- Rule: patch-minor-tier1, patch-tier2, stateful-change
- Decided by: owner (approved the pull request)
- What: Stateless apps update themselves after a green check and a 3-day wait; apps with small data take only
  patch and digest updates; apps that keep data never merge themselves.
- Why: Match the effort to the risk, and keep the owner out of routine upgrades.
- Rule written: yes, the three rules above.

### D1: Renovate's open pull request limit stays at 5 (2026-12-17)
- Rule: none
- Decided by: owner
- What: Left `prConcurrentLimit` at 5 rather than raising it.
- Why: Fewer open pull requests to review.
- Rule written: no.
