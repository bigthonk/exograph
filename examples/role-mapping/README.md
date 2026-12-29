# Can two projects review the same Cedar decision?

In the [Cedar staffing exercise](../../eval/disagreement/README.md#who-adopted-cedars-1400-staffing-correction),
an agent may review the draft. Publication needs a person. Suppose the
[Ferries policy](../decision-policy/policy.json) calls its reviewer an
`editor` and the [Staffing policy](staffing.json) calls theirs a `duty lead`.
Which pair can review staffing through 14:00 for publication?

The [mapping](mapping.json) pairs Dee and Maya for that decision only.
Both have the required local role. Neither controls a participant in
either case. Substituting Dee's authorized agent on the draft side passes
both individual policies and the evidence check, but fails the combined
human requirement. Even two `editor` roles need an explicit mapping.

## Replay

From the repository root on Linux with Python 3.10+ and Cargo, run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
EXOGRAPH=rattle/rust/target/debug/exograph python3 -I -B examples/role-mapping/test_mapping.py -v
```

The tests create a temporary home and synced root, use the public
[Cedar case](../decision-policy/cedar.json) with Dee as reviewer on the
left and `class` set to `publication` and `reviewer` to `lead` on the right,
and check the example mapping against the generated lines. They also
withdraw a relation, check access as different readers, and replay the
eligible pair after deleting and rebuilding the index. The dated example
assumes a local date in [2026-03-20, 2100-01-01).

## Check a pair before requesting review

1. Follow [decision policy](../decision-policy/README.md#from-a-disputed-result)
   separately for each project. Obtain each current policy independently.
   Prepare two complete cases, including all authors and prior participants.
   Use one synced root, one authorized reader and a common namespace for
   canonical actor and person IDs. Resolve aliases within each policy.
   Stop if access, ownership, evidence or the rosters are uncertain.
2. Identify the exact shared `[decision]` line independently. Have the projects
   confirm a single pairing as in [mapping.json](mapping.json). On each side,
   keep the issuing project, the reviewer's canonical ID in `participant`,
   the exact case `scope` and `class`, and the inclusive `from` and exclusive
   `to` dates in YYYY-MM-DD. Pin the **whole** corresponding policy using
   the decision-policy digest. For example, from the checkout run

   ```sh
   (cd examples/decision-policy && python3 -B -c 'import evaluate as e, pathlib; print(e.digest(e.load(pathlib.Path("policy.json"), "policy")))')
   ```

3. For each side supply one [joint-evidence condition](../joint-evidence/README.md#save-the-rule-alongside-the-handoff)
   in `evidence`. Use the exact required role and a dated observation in
   that policy's vault citing the issuer's source. Check the full source,
   its checksum, classification and origin yourself. Mark an explicit
   refusal `unmet`. To withdraw a mapping, supersede its observation and
   sync. Never reuse another project's evidence to fill an empty slot.
4. Keep inputs and output private to readers allowed to see **both**
   cases, mappings, policies and sources. Choose the root, binary, caller,
   delegation chain and decision yourself. Repeat `--for` in chain order
   for delegation. Add `--vault` for each evidence vault outside the
   decision's vault. The server still enforces the reader's access.

```sh
python3 -I -B examples/role-mapping/mapping.py --root "$ROOT" --binary "$EXOGRAPH" \
  --as person:tomas --decision "$DECISION" --mapping pair.json \
  --left-policy ferries.json --left-case draft.json \
  --right-policy staffing.json --right-case publication.json
```

| Result | Exit | Meaning |
| --- | --- | --- |
| `eligible` | 0 | Both sources qualify together, each reviewer has the local role, and the pair satisfies both policies. |
| `ineligible` | 1 | A checked condition failed. See `reason` and the two evidence results. |
| `unknown` | 2 | No checkable pair. Missing, out-of-scope, ambiguous, corrected, disputed and inaccessible inputs yield only this status. |

A missing `--mapping` also gives `unknown`. The example withholds the entire
pair if either source is unavailable, even if the visible one fails.
Otherwise each side cites the policy version, vault and digest and keeps
its relation, checked source location and provenance. The stricter
`human_only` applies to **both** reviewers. Their owners must differ from
one another and from every participant owner across both cases.

## Limits

This is a local, read-only eligibility check. Identity is self-reported.
Checked pairs carry `authorized: false`. Obtain both actual choices separately
through the existing review process. Nothing resolves the ferry dispute.
The example trusts the operator's files, issuer labels, case-to-decision
association and interpretation of source prose. It cannot authenticate
a person, detect omitted participants or discover an undisclosed change
in ownership. Refresh all inputs after changes.

Only one explicit pair of distinct issuers and distinct policy digests
is supported per run. No role inheritance or transitive mappings. Both
source observations and the mapping intervals must be current today.
The [joint reader's limits](../joint-evidence/README.md#limits) apply.
Reads are separate, so recheck on a stable root. No hosted access, live
writes, credentials or model calls are needed.
