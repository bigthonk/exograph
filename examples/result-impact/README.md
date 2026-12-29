# Which retry policies need another look?

The dock investigation counted one save, two after retry and two after
rebuilding the index. Orders cites the result directly. Mail cites a
premise based on it, but now uses request IDs. A control found only one
copy. **Both reviews stay open** when Dock withdraws the finding.
The reader proposes checks for the owners. It changes no policy, opens
no tasks and sends no messages.

## Replay the example

From the repository root on Linux with Python 3.11+, Git and Cargo, run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH_BIN="${CARGO_TARGET_DIR:-$PWD/rattle/rust/target}/debug/exograph"
python3 -B -m unittest discover -v -s examples/result-impact
```

The tests run the [retry investigation](../investigations/) from approval
through acceptance in temporary homes, both with local records and with
the [public exploration request](../exploration/). They also compare
the private import with a [shared register](#review-from-the-shared-register-after-losing-the-executor)
after deleting the executor home. They extend the
[impact question](../../eval/impact/README.md) to an accepted finding
shared by several projects. A direct-only check misses Mail. No account,
model, network or deployed service is needed for the tests.

To see the JSON, follow the investigation through `investigate accept`.
Keep its `investigate` shell function, `EXOGRAPH_BIN` and the `work` directory
created with `work=$(mktemp -d)` at the start of that flow. In a new shell,
set `work` to **that existing directory** and restore the function.
Use the original
`--records FILE` too if you selected one. The replay builds temporary
synthetic vaults for the accepted result. Its `--revoke` adds a withdrawal
only in that disposable fixture.

```sh
ref=$(investigate read | python3 -c 'import json,sys;print(json.load(sys.stdin)["observations"][-1]["result"]["result_refs"][0])')
python3 -B examples/result-impact/replay_impact.py --state "$work/state" \
  --binary "$EXOGRAPH_BIN" --result "$ref"
python3 -B examples/result-impact/replay_impact.py --state "$work/state" \
  --binary "$EXOGRAPH_BIN" --result "$ref" --revoke
```

| Project | Path from the result | After withdrawal |
| --- | --- | --- |
| Orders | Direct citation by the order check | Seek independent support |
| Mail | Via the resend premise | Also check the correction about request IDs |
| Other | Same policy name and a mention | No proposal |

The result changes from `revoked: false` to `revoked: true`. The conflicting
control stays alongside the finding and `disputed` stays true. The tests
also remove an inaccessible consumer and compare the entire output for
each fixed request. Selecting just the three projects above gives the same
complete report before and after removal. Explicitly requesting the fourth
as well gives the same incomplete report either way. The tests also repeat
the read after deleting and rebuilding the index.

## Start with an imported exploration request

Follow [Import the exploration sample](../investigations/README.md#import-the-exploration-sample)
through `imported accept`. Keep that private `$trial` directory. Check that
`imported read` says `complete`. The replay below uses the original request
file, state and executable. It builds disposable project vaults and runs
the reader in another process. No receipt fields need to be copied.

```sh
replay() {
    HOME="$trial" python3 -B examples/result-impact/replay_impact.py \
        --binary "$trial/exograph" --state "$trial/state" \
        --import-request "$trial/request.json"
}
replay > "$trial/reviews.json"
replay | cmp - "$trial/reviews.json"
cat "$trial/reviews.json"
```

Expect the same two open reviews on each read. Check `finding.result` for
the original exploration request ID, attempt `:1` and the opaque reference
issued by the importer. The counts come from its one verified trial.
The importer rechecks the public Quill, Atlas and Loft premises and the
approved build. A changed request, stale approval, pending attempt,
failed trial or inconclusive counts cannot establish a finding.

For an existing synced root, follow the sharing and citation steps below.
Use the approved `$trial` inputs in place of `--records` and `--result`.
For example, to check just Orders and Mail as their authorized reader, run

```sh
HOME="$trial" python3 -B examples/result-impact/impact.py \
  --binary "$trial/exograph" --state "$trial/state" \
  --import-request "$trial/request.json" --root "$ROOT" --as person:alex \
  --project team/orders --project team/mail
```

The importer grants no vault access. Keep the private ledger and approved
copies together under the same audience. The reader compares each source
with the receipt and counts. A missing or different copy leaves coverage
incomplete. A coordinated rewrite of the trusted ledger and copies cannot
be detected. Only the public retry request is supported.

## Review from the shared register after losing the executor

Use this path when the [handoff trial](../../eval/exploration_handoff/)
was verified and shared **before** the executor disappeared. Follow
[Recover a retry trial](../exploration/README.md#recover-a-retry-trial-on-another-machine)
to record the request, receipt and closure. Keep the exact result copies
and policy links described in steps 2 and 3 below. Use the handoff's
original attempt ID and result reference in those copies. The register
expects a 32-digit hexadecimal attempt ID. The private importer's
`:1` attempts cannot be published in this format. Never rewrite an ID
or run another trial to reconstruct missing evidence.

As the new reviewer, check the [workflow identity and audience](../memory-workflow/WORKFLOW.md).
You need access to the register, Dock and each consumer. In your synced
`$ROOT`, use the collector's `prior` entry for the chosen trial. Set
`ref` to its `recovery.result_ref`. The register projects match its scope
line exactly. The separate `--project` arguments select consumer vaults.
Repeat `--for` for acting parents. The cross-project flag grants no access.

```sh
python3 -B examples/result-impact/impact.py --binary "$EXOGRAPH_BIN" \
  --root "$ROOT" --as person:alex --register org --result "$ref" \
  --register-project Quill --register-project Atlas --register-project Loft \
  --allow-cross-project --project team/orders --project team/mail --project team/other
```

The reader uses the collector's two passes with a zero proposal budget.
It needs no private state, approval or request file. Open the exact
`verification` references for the request, evidence, receipt and closure.
Compare the recomputed `finding` with the Dock `origin` and each copy at
the start of a review path. Follow step 5 below for the decisions.
Only the owner can apply a change. The read starts no trial.

- A verified `1, 1, 1` refutes the duplicate in this fixture and still
  leaves the reviews open. A manual closure without a verified receipt,
  missing or mismatched evidence, a failed trial or inconclusive counts
  give `incomplete` and no finding. A missing consumer copy or broken
  bridge can leave other supported paths visible with incomplete coverage.
- The [collection limits](../exploration/README.md#limits-of-collection)
  apply. In register mode each tool call has a ten-second timeout,
  including the policy reads. A timeout leaves coverage incomplete.
  The reader also searches Dock and each selected consumer for
  unresolved `src:` citations, since a deleted premise may have no incoming
  edge. Even an unrelated broken citation or more than 100 matching lines
  in one vault can leave coverage incomplete. A removed citation with no
  surviving trace is undetectable. Trust the authorized register keeper
  and a stable synced root. This cannot authenticate the original executor,
  restore its ledger or prove that the register is exhaustive.

## From the memory workflow

1. Follow the [identity and evidence checks](../memory-workflow/WORKFLOW.md).
   This example uses one vault per project. The caller must have access to
   the original `team/dock` investigation, each requested consumer vault
   and either the private ledger or the shared register. Authorize sharing
   separately. Never copy a result to a wider audience without permission.
2. In a stable, synced synthetic root, identify the same accepted result
   in each vault. [Citations resolve inside a vault](../../docs/CONTRACT.md#72-vaults).
   The example checks an exact copy in `sources/retry-REF.md` in Dock and
   each consumer. Replace `REF` with the opaque result reference above and
   `ATTEMPT` with the receipt's `attempt_id`. Copy the three counts in order.
   Use LF including the final newline. Keep this document immutable.

   ```md
   # Retry REF

   Investigation ATTEMPT counted 1, 2, 2.
   ```

3. Check the explicit links. For example, the following three lines each
   belong in a **different** note. Give the middle note the title `Risk`.
   See the [fixture](replay_impact.py) for the dated correction and cycle.

   ```md
   - [decision] Check for an order before retrying. #stated (by:alex 2026-01-01) src:[[Retry REF]] (2026-01-01)
   - [premise] A retry can resend mail. #stated (by:alex 2026-01-01) src:[[Retry REF]] (2026-01-01)
   - [decision] Queue for manual resend. #stated (by:alex 2026-01-01) src:[[Risk]] (2026-01-01)
   ```

4. Keep the same local identity. Repeat `--for` for acting parents and
   `--project` for each allowed consumer, up to eight. For shared evidence,
   use the [register command](#review-from-the-shared-register-after-losing-the-executor).
   For a local result with its private ledger, run

   ```sh
   python3 -B examples/result-impact/impact.py --state "$work/state" \
     --binary "$EXOGRAPH_BIN" --result "$ref" --root "$ROOT" --as person:alex \
     --project team/orders --project team/mail --project team/other
   ```

5. Open each location in `path`, `other_paths` and `changes` with detailed
   `read`. Check the line IDs, checksums and dates. Take the proposed checks
   to the owner. Use the workflow's separate approval and correction steps
   for any change.

## Interpretation and limits

- In private mode the reader resolves the latest accepted, conclusive
  result under the investigation lock with the same snapshot and build.
  It uses only local `status`, `read` and incoming `links` plus an outgoing
  withdrawal check. Shared mode adds `search` and the register checks above.
  Both follow resolved whole-note `src` relations through single-observation
  `[premise]` notes. The shortest path comes first. With `--import-request`,
  a whole-note citation to a premise among several observations leaves
  possible consumers open for review. Paths through `ambiguous_premises`
  need manual confirmation and the report is incomplete. The local
  `--state` plus `--result` walk stops at that ambiguity. Register reads
  use the same ambiguity warning as imports. Keywords, mentions and
  context served to a session supply no edge. As in
  [source lineage](../source-lineage/), citing a derived premise requires
  hand-authored Markdown. `note_append` accepts only primary sources.
- Here an adopted policy has its own current `[decision]` line labelled
  `#stated`. Give a new policy its own citations. Replacements do not
  inherit the old links. Use full dates and write stamps. The reader checks
  today's local date against the stamp and validity interval (end exclusive).
  A noncurrent premise stays on the review path with its current direct
  replacements. A null `by` means no such replacement was confirmed.
- A comparable control uses `[control] Counted 1, 1, 1.` or
  `[control] Counted 1, 2, 2.` followed by the label, stamp, single whole
  source citation and date as above. A current stated control with the
  opposite counts flags a dispute across the selection. Neither side wins.
  A current stated [withdrawal](../source-lineage/#which-origins-still-support-a-claim)
  citing that same document in Dock revokes the finding for all projects.
  A withdrawal of a consumer's copy affects only its reviews. Keep the
  source and record the withdrawal separately so the paths remain readable.
- Exit 0 means `review proposed` or `none recorded` in the selected view.
  Exit 1 means `incomplete`. Lists can be partial and null means unknown.
  Missing, denied or mismatched sources, ambiguous lines, skipped inputs,
  cut pages and exhausted limits can leave gaps. Status skip counts span
  all readable vaults. Each vault gets 128 incoming citation visits,
  including repeats and cycle closures. A path never repeats a line.
  Each incoming query gets four pages of 50 relations. Observation reads
  allow 2,000 lines within server response limits. Usage errors exit 2.
- Trust the local machine, asserted identity and either the private records
  and ledger or the shared register keeper. The receipt check cannot
  authenticate an operator or a control. Keep output private to the reader.
  Calls have no shared snapshot. Private reads can miss a deleted bridge
  with no incoming edge. Register reads flag surviving unresolved `src:`
  citations as incomplete. Neither mode can discover a dependency with no
  surviving record or an entirely invisible project. No comparison proves
  causation. There is no persisted review queue or live monitoring.
