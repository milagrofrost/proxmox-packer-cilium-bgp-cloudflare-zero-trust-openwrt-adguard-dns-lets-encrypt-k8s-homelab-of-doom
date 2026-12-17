# Who decides what

This page says which changes an automated agent (Renovate, the auto-revert workflow, a Claude session)
may make on its own, which it must ask about, and how it asks. It sits on top of
[AGENTS.md](AGENTS.md), which stays the floor: where this page says "act", it is giving a **standing
permission** for that one kind of change; everything else in AGENTS.md still applies. The rules themselves are
in [governance/rules.yaml](governance/rules.yaml), and every decision made under them is logged in
[governance/decisions.md](governance/decisions.md).

> **Status: a draft, and mostly a written-down version of what already runs.** Renovate's tiers, the
> [Upgrade check](.github/workflows/upgrade-check.yml), Validate and auto-revert enforce part of it. The rest
> relies on the agent reading this page and following it. Nothing here is checked by code except that the rules
> file agrees with the app lists (see `.github/validate/test_governance.py`).

## The four levels

| Level | The agent... | The owner... |
|---|---|---|
| **act** | decides and does it | sees it in the decision log and the notices |
| **act_then_confirm** | does it, with a revert ready | is told straight away and can undo it |
| **ask_first** | prepares everything, then stops | decides |
| **never** | refuses and says why | is told what was refused |

## Picking the level

Answer five questions. **The most cautious answer wins.**

1. **Can it be undone?** A reverted image comes back. A database migration, a deleted folder, a published name
   and a created token do not, or not easily.
2. **How far does it reach?** One stateless app is small. Home Assistant, the router, the NFS server and anything
   on the internet are large.
3. **Is data at stake?** Apps that keep data are listed in `stateful_apps` in the rules file.
4. **Have we done exactly this before?** A rule that matches closely is a precedent. A major version, a new app
   or a new kind of failure is not.
5. **Did every check pass cleanly?** A held, failed, skipped or "could not run" check means the evidence is
   incomplete. Incomplete evidence is never enough to act on.

## When to stop and ask

Stop, whatever the level above says, when any of these is true:

- A rule would be broken, or you can only justify the action by bending one.
- No rule matches. A new situation is always ask-first.
- Two sources of evidence disagree, or the result is odd and you can't explain it (a newer build with more
  findings, say).
- A check could not run, or its input could not be read.
- The same action has failed twice, or you are about to retry something that was just refused.
- The action touches the rules, the tier lists, a guardrail or a permission. **An agent never widens its own
  authority.**
- The action needs a credential, or involves anything personal in a public repository.

**Silence means no.** An unanswered question leaves things as they are. It never becomes a yes.

## How to ask

Send one card, not a stream of questions:

1. **What** you want to do, and to what, in one line.
2. **Which rule** it falls under, or "no rule matches".
3. **The evidence**: what you checked and what it said, including what you could not check.
4. **Can it be undone, and how.**
5. **Your recommendation**, and the other options.

## After the owner decides

- Log it in [governance/decisions.md](governance/decisions.md) with the reason.
- If the case could come up again, write the rule: add it to `governance/rules.yaml` in a pull request. A new
  rule always needs the owner's approval, because it grants authority. That is how a new situation becomes a
  known one, so the same question is not asked every time.
- Review the log now and then. Anything the owner keeps overruling is a rule that is wrong.

## What an agent may never do on its own

Listed as `never` in the rules file: delete data, create or change credentials, change who can reach something
from the internet, widen its own permissions, and anything in a "never" rule of AGENTS.md. "On its own" means
without the owner **naming the target** in the same conversation. "Clean up" is not a name.
