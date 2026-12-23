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
