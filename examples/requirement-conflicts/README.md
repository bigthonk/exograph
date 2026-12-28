# Can both crossings use North?

Alder and Birch have Dispatch endorsements and North is clear. Each
[joint-evidence rule](../joint-evidence/) qualifies. But North can take
only one crossing on this tide. A third crossing on the next tide can
use the same berth without competing.

## Try it

From the repository root on Linux with Python 3.10+ and Cargo, run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH="${CARGO_TARGET_DIR:-$PWD/rattle/rust/target}/debug/exograph"
python3 -B -m unittest discover -s examples/requirement-conflicts -v
```

The [crossings question](eval/) uses temporary homes and local readers.
The tests run the [two rules](eval/crossings.json), add the third crossing,
remove each conflicting decision in turn and replay after rebuilding the
index. They also give Birch a permitted South alternative. With a Safety
pass the crossings fit. With a failed inspection they still conflict.
With no visible inspection the answer stays open.

## Check a handoff

1. Follow the [memory workflow](../memory-workflow/WORKFLOW.md). Confirm
   the reader, acting chain, scope, current lines, replacements and source
   revisions. Have the owner identify the adopted decisions and **all**
   permitted routes. Keep proposed policy changes out of those rules.
2. Put the original [joint rules](../joint-evidence/#save-the-rule-alongside-the-handoff)
   in the `rules` array of one private JSON file. Each group needs unique
   role names. Include every prerequisite, using `{"role":"berth","ref":null}`
   for a missing observation. Keep group names, roles and allocation labels
   safe for everyone who can read the report.
3. In `exclusive`, list every role that consumes a capacity-one slot.
   Identify it by exact decision reference, group ID and role. For example,
   the two entries below apply to the [sample rules](eval/crossings.json).

```json
[
  {"decision":"org:alder.md#^ee75259106c5","group":"North","role":"berth","scope":"first tide","slot":"North"},
  {"decision":"org:birch.md#^281b13f267e0","group":"North","role":"berth","scope":"first tide","slot":"North"}
]
```

Only an exact `(scope, slot)` match competes. One role can claim at most
one slot. Repeat the declaration for each route that uses it. Neither a
common source nor a matching role name implies exclusivity. An empty
array declares no competition.

4. Sync the root. Choose the expected decision references independently,
   in rule order. Run as the receiving reader on a stable root, substituting
   your references and input file. For the two-decision fixture the command
   would be

```sh
python3 -B examples/requirement-conflicts/conflicts.py --binary "$EXOGRAPH" \
  --root "$ROOT" --as agent:scout --for person:tomas \
  --decision 'org:alder.md#^ee75259106c5' --decision 'org:birch.md#^281b13f267e0' \
  < examples/requirement-conflicts/eval/crossings.json
```

Repeat `--for` in chain order. Each rule starts with its decision's vault.
Repeat `--vault` for additional evidence vaults allowed for every rule.
The local server trusts the asserted identity and enforces
[reach](../../docs/CONTRACT.md#73-who-reaches-what). Keep the input and
output within their respective access boundaries. Never pool readers.

## Read the result

| Exit | Status | What to review |
| --- | --- | --- |
| 0 | `compatible` | `for_review` gives one verified combination of group IDs in input order. |
| 1 | `impossible` | `conflict` names a smallest proven subset. `collisions` cites competing roles and sources. `without` rechecks that subset with each member omitted. |
| 2 | `unresolved` | A gap could matter. No verified combination or proven conflict is available. |

Inspect `decisions[].groups[].requirements` for all alternatives, reasons,
source locations, checksums and provenance. Individual group statuses
come from joint evidence, before allocation. A decision with only failed
routes can form a conflict on its own. A single group can also demand
the same slot twice. Ties between smallest sets follow rule order.

The search tries one whole group per decision. It skips failed groups,
reserves slots only for verified positive roles and treats unknown roles
optimistically as needing no slot. This relaxation can only rule **out**
an impossibility claim. A combination involving an unknown never counts
as verified. An omission can therefore be unresolved. A restricted, missing,
changed or out-of-scope premise has the same redacted result. Invalid
requests, unavailable or inactive decisions and failed sessions withhold
the report details.

Take the cited options to an independent reviewer. Removing a decision
is a diagnostic only. The client calls only `status`, `read` and `links`.
It cannot allocate a berth, approve an alternative or change policy.

## Limits

- Up to 64 KiB of JSON, 8 decisions, 24 groups overall, 16 per decision
  and 64 requirements overall. Counting an omitted decision as one extra
  choice gives at most 65,536 combinations across all subsets.
- The caller supplies adoption, complete routes, assessments and exact
  scopes. The checker cannot verify authority, infer overlapping times,
  find undeclared exclusions or reason about other capacities.
- [Joint-evidence limits](../joint-evidence/#limits) apply, including
  today's local date, direct sources and one 120-second session for
  the whole check. Separate reads have no common snapshot. Recheck
  after any change.
