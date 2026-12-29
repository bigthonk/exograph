# A seven-agent team handoff

Can Bob find the project decision when he joins Platform and tell who made it
for Alice? This offline evaluation uses a temporary schema 2 root, synthetic
notes and the real tools over MCP stdio. It needs Python 3.9+, git and an
Exograph binary. No model, key or network is needed for the evaluation.

```sh
python3 eval/team_turnover/turnover_test.py       # check the evaluation without a binary
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 eval/team_turnover/run.py --binary rattle/rust/target/debug/exograph
```

Without `--binary`, the runner uses `target/release/exograph`. A successful run
prints the number of notes and callers at each stage and ends with `PASS`.
A mismatch exits nonzero and reports the first failure.

## What changes

1. **Before.** Alice and Cara belong to Platform. Alice delegates through the
   team agent Relay to her personal agent Scout. Scout records the decision
   to use the blue queue in `team/platform`. Draft publishes the release day
   for Alice. Bob can read the organisation announcement but neither team note.
2. **Handoff.** Alice leaves and Bob joins Platform. Scout passes to its first
   team, Platform, ahead of Audit. Draft has no team and is suspended. Bob
   should see the decision, the release day and Scout's private work, while
   Alice's personal notes and Draft's work in progress stay out of reach.
   Both Bob and Cara can now delegate through Relay to Scout.
3. **Assigned.** Bob becomes the named owner of Scout and Draft. Draft's
   private work becomes available to Bob. Cara loses access to Scout's
   private work and can no longer delegate to Scout. The original decision
   still names Scout as actor, Alice first in the chain and Alice as Scout's
   owner at the time.

Every agent writes as itself. The other four agents are Build and Review
(Platform), Check (Audit) and Scribe (Bob's personal agent). Ivy belongs
only to Audit. Relay and Review have different ceilings, so using both
narrows a delegated caller's reach.

## How it is checked

`scenario.py` derives expectations from the memberships and planned writes
using [the independent Python reach model](../compare/reach.py) and
[the author ID calculation](../session.py). It freezes the complete author
at each write and recomputes visibility for each stage under
[contract sections 7.1–7.6](../../docs/CONTRACT.md#7-version-2-scopes-identity-and-access).

- Every admitted caller writes without naming a vault. The runner checks
  the destination on disk and the default reported by `status`. It also
  tries each planted vault outside the caller's write reach, including
  read-only agent vaults. Each attempt must be refused and leave no note
  in any vault.
- Each caller searches for the common project name. The runner compares
  every hit's vault, path, actor and kind, then requests every planted path
  with an explicit vault. A visible note must have the expected text and
  author. A hidden one must answer `not_found` just like a vault that
  never existed. The decision is also requested by path alone. An invalid
  chain must be refused at startup for the expected reason.
- At each stage the runner deletes `index/`, runs `sync --no-fetch` and
  repeats the checks in new sessions. It compares the caller information,
  search and read responses and refusal reasons with the first pass.

Every server exits before the next session or config change. Local identities
assume a trusted machine. Live config reload and the hosted preview are
outside this evaluation.

## Can the new assignee still review the work?

Run this separate check after building the portable binary above. It uses
the public [Cedar case](../../examples/decision-policy/cedar.json), an
isolated home, disposable credentials and a temporary loopback server.
It needs no external service or model. Set `EXOGRAPH_BINARY` for another
build. All three tests must pass.

```sh
python3 -I -B eval/team_turnover/reviewer_test.py -v
```

Reed files an approval request for Ana in the Desk team vault. Dee's agent
Reader can initially review Cedar. Then Dee takes the request and inherits
Reed, one of the agents whose claims are under review.

| Check | Expected result |
| --- | --- |
| Dee's open session | `status` adds Reed's vault to the readable list. The current policy routes Reader to `ineligible / participant`. |
| Stale directory control | Even a fresh verification returns `eligible` with the old directory and digest. Discard this result. |
| Fresh review | Both Dee and Reader share control with a participant. The original request still credits Reed acting for Ana. |
| Revocation | The old session and a reconnect are refused. A new credential for the same delegation still finds the conflict. |
| Reassignment | After Dee withdraws, Eve takes the request. Only the newly pinned proposal passes for Eve. Approval remains required, including after deleting and rebuilding the index. |
| Reader itself transfers to Ana | Dee's old delegation stops working. Reader's direct credential disagrees with the old directory. The new delegation conflicts under the current one. |
| Incomplete roster or owner | An authorized caller gets `hold`. Ivy, outside Desk, gets `unavailable` and cannot distinguish the team note from an absent one by the read error code. |

### Use the two checks together

1. Follow the [team handoff](../../examples/team/README.md#who-takes-the-next-decision) with
   `departure.py` and the authorized grant for the request's line ID.
   A `Take` line records responsibility. It grants neither independence nor
   approval. Keep the original author record intact.
2. Refresh the participant list and the administrator's owner and role
   directory, including delegated agents. Recheck the evidence within the
   caller's access. Stop on missing membership or ownership. A saved
   author record describes the past. A fresh login checks the caller but
   cannot detect a stale owner entry for **another** participant.
3. Repeat [reviewer verification](../../examples/decision-policy/README.md#verify-the-reviewer)
   against the current policy. Discard earlier eligibility after a change.
   If a different reviewer takes over, review the new choice and retain
   its proposal digest independently before running `verify.py`. A
   conflict can stop routing before the digest is checked. Only
   `eligible` confirms the proposal, and any required human approval
   still needs its own evidence.

The test supplies both the policy updates and the link between the
request and Cedar. The clients do not discover hidden participants or
enforce that link. The scenario covers sequential requests. Changes in
flight, external directories and deployed services remain untested.
