# How many sources are behind five reports?

The lift question in [the continuity evaluation](../../eval/continuity/README.md)
asks how many origins support a claim about Quay Street. Counting the five
direct citations gives the wrong answer. Follow the Scout bulletin to the
Digest and the Digest to the operator's notice. The evening paper also
cites that notice. Four paths end at the notice and one at Priya's field
visit. That makes **two visible recorded origins**.

## Replay offline

From the repository root with Python 3.9 or later, run the following commands.
No server, model, key or network is needed.

```sh
python3 examples/source-lineage/lineage.py --replay --vault org --note claims.md --line-id 41dd9bed37a1
python3 examples/source-lineage/lineage.py --replay --vault org --note claims.md --line-id 41dd9bed37a1 --json
python3 examples/source-lineage/lineage.py --garden --vault org --note watering.md --line-id 58c5a310473c
python3 -m unittest discover -s examples/source-lineage -v
```

| Note | Line ID | Expected result |
| --- | --- | --- |
| claims.md | `95dc972e5f14` | Three paths to the notice, one origin |
| claims.md | `41dd9bed37a1` | Five paths to two origins |
| claims.md | `0491b7b99873` | One visible visit, a cycle and an unresolved citation, incomplete |
| review.md | `202c8133b040` | Endorses only the first claim, one origin |

[record.py](record.py) adapts the scenario into synthetic Markdown. It
makes the reporting chain explicit with `src:` on hand-written derived
notes. Exograph indexes these links, although `note_append` only accepts
source notes under `sources/` as `src:` targets. The original evaluation's
prose and scoring labels are never inputs to the walk. [lift.jsonl](lift.jsonl)
holds the resulting public tool calls, one array of tool, arguments and
structured reply per line. A replay has one fixed reader and no fallback.

The separate `--garden` replay uses [garden.jsonl](garden.jsonl), recorded
as Bob from the synthetic [Garden walk](../why/README.md). One source is
cited and two versions were served. To capture a fresh run, add `--garden`
to the recording command below and omit the pipe to `diff`. The server's
stamp date and write ID can change. Use the new line ID from the first
reply when replaying a replacement recording.

## Which origins still support the claim?

Add `--as-of YYYY-MM-DD` to a replay or live inspection. Omit it to keep
the original citation count and skip the withdrawal checks.

```sh
python3 examples/source-lineage/lineage.py --replay --vault org --note claims.md \
  --line-id 41dd9bed37a1 --as-of 2026-03-22
```

| As of | Recorded | Supported | What changed in the extended example |
| --- | --- | --- | --- |
| March 20 | 2 | 2 | Five reports trace to the notice and visit. |
| March 21 | 2 | 2 | A new report about the stairs cites the visit. |
| March 22 | 2 | 1 | City Lifts withdraws the notice in `corrections.md#^3993e03a299c`. |
| March 25 | 2 | 0 | Priya corrects the March 20 visit in `field.md#^5c14001a81eb`. |

On March 22, look under `sources/notice.md` for the withdrawal and all four
paths it affects. The direct citation, Digest, Scout via Digest and the
evening paper all lose support together. Priya's visit still counts. In
`--json`, each origin's `status` and `withdrawals` apply to all its `paths`.
Each withdrawal includes the exact observation location and dates.

To record a withdrawal, use the existing `note_append` workflow in the
source's vault. Use category `withdrawal`, provenance `stated` and a single
whole-document source. This example uses the following convention.

```md
- [withdrawal] City Lifts withdraws the notice. #stated (by:alex 2026-03-22) src:[[Notice]] (2026-03-22)
```

The inspector checks incoming `src` links to each primary document. It reads
each citing observation and confirms a withdrawal's outgoing link against
the same vault, path and checksum. A newer report, prose, a mention or an
unrelated replacement cannot withdraw a source. The example trusts the
tag and dates. It cannot authenticate the writer or discover a withdrawal
with no resolved link to the source.

The day includes its write stamps. Both reports and withdrawals must have
been written by then and fall within the validity interval returned today
(start inclusive, end exclusive). This keeps Priya's backdated correction
out of the March 22 answer. Edits, deletions, later changes to validity and
today's permissions can change a past answer. No old vault is reconstructed.

An origin needs a fully stated path and a successful check to count as
supported. Uncertain provenance, unavailable paths and ambiguous withdrawals
make the view incomplete. Check `gaps` and each origin's `problems`. A confirmed
withdrawal stays visible even if another check fails. `origin_count` counts
the origins reached. On an incomplete walk `supported_origin_count` is
`null` (unknown), distinct from a complete zero. The extra pass checks up
to 128 distinct citing observations, with the same page limits as below.
Code pins, mixed source versions and the Garden replay without incoming
links cannot establish dated support.

## Inspect a real observation

Use a stable, synced root and copy the exact vault, note path and line ID
from the observation. Local stdio accepts the caller's asserted identity
and repeated `--for` flags. The server applies visibility. Keep reports within
the same audience.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH=rattle/rust/target/debug/exograph
python3 examples/source-lineage/lineage.py --binary "$EXOGRAPH" --root "$ROOT" \
  --as person:alex --vault org --note "$NOTE" --line-id "$ID"
```

The inspector calls only [read and links](../../docs/CONTRACT.md) through
the [why example](../why/why.py). It opens no vault files or logs. It
takes outgoing `src` relations, resolved code anchors and explicit
`endorses` pointers. The last follow the reviewed line and are labeled
separately. Mentions, contradictions and replacements imply no support.
A note-level citation of a derived report can continue only if there is
one observation. A line pointer must select one exact observation.

- **Origin count** groups terminal source documents by vault and path,
  code by repository and path, and whole-commit anchors by repository
  and commit ID.
  Checksums and pinned commits distinguish versions within a group.
  Different spans or markers within one document count once. JSON retains
  the exact locations on each path. Two authors or identical wording
  alone say nothing about common origin.
- **Served** lists visible evidence edges by observation and writer.
  A writer may have seen several versions. A note citation resolves to
  today's target and cannot identify which version the writer used.
- **Incomplete** (exit 1) preserves paths that did resolve and identifies
  gaps. A missing or ambiguous observation, unresolved citation, cut
  observation or links reply, inconsistent target, failed continuation,
  cycle or exhausted budget
  prevents a complete result. Even aliases can cause a mismatch because
  relation edges omit titles. Each path stops after eight hops. The whole
  walk allows 128 visits including repeats. Each distinct target gets
  one read of up to 2,000 lines. Terminal inputs need only a location
  and checksum, so we request one line and ignore cuts to its text.
  Citations and served records each get four pages of 50 edges per
  observation. A failed page leaves earlier pages available.
  Server startup or protocol errors can instead give a diagnostic and exit 1.
- **Complete** (exit 0) covers only explicit records visible in this view.
  A source document can itself paraphrase another without a recorded link.
  Separate calls share no snapshot. These records cannot establish truth,
  independence, the relevance of every citation or what an agent used.

## How many executions are behind an adopted decision?

In the [memory workflow](../memory-workflow/WORKFLOW.md), open the adopted
line with a detailed `read`. Check that it still holds. Use its vault, path
and line ID, with the same identity and acting chain as above. For the
[reproduction checker](../reproduction-check/README.md) format, supply
the report sources and trusted runner receipts separately. Both flags
can repeat.

```sh
python3 examples/source-lineage/lineage.py --binary "$EXOGRAPH" --root "$ROOT" \
  --as person:bob --vault team/floor --note choice.md --line-id "$ID" \
  --reports team/floor sources/reports.md --runs team/floor sources/runs.md --json
```

Use `src:[[Reports]] @m4` for the fourth JSON record under `# Reports`,
counting nonblank records from one. A whole-document citation selects all
reports in that source. Put marked citations to different titles on separate
observations. Link edges omit titles, so the inspector cannot safely pair a
marker with one of several titles. As with other citations, only explicit
`src` and `endorses` paths count. A supplied report can fill in a `copy_of`
chain, but only a report reached from the decision starts one. An unrelated
receipt in a selected file contributes nothing.

Look at `receipts.document_count` for all cited source documents, including
ordinary sources outside the report catalogs. Code anchors are excluded.
`receipts.execution_count` gives the minimum number of distinct visible
executions identified by claim and run ID. Each document's
`shortest_path` and each execution's `path` show one shortest route found
within the walk limits. Follow the observation IDs, report and copy lines,
then the receipt line. Check the checksums before relying on them.
`disagreements` lists cited reports that differ from the receipt and the
result each reported.

For every copy of a receipt, look under `comparisons` for its location.
Comparisons hold test revision, fixtures, assumptions, units and conditions
fixed. A disagreement stays `disputed` regardless of how many reports cite
either run.

The [seven-writer question](../../eval/writers/README.md#how-many-executions-do-seven-reports-establish)
is exercised with real concurrent writes and a synthetic decision in
[test_receipts.py](test_receipts.py). Run it from the repository root with
`EXOGRAPH` set as above.

```sh
python3 -m unittest discover -s examples/source-lineage -p test_receipts.py -v
```

Bob sees **one cited document and two executions** on the same fixture.
Four reports trace to job-17 (pass), even with a second copy of its receipt.
One traces to job-18 (fail). Two remain unknown. Alice can verify a third
job in her own vault. The test compares both answers after a rebuild.

An unavailable, malformed, cut or changed input, an ambiguous marker or
no matching report makes `inputs_complete` false. Check `unknown` for
missing links, cycles and conflicting IDs. Either condition makes the
answer incomplete (exit 1). Zero verified executions on an incomplete walk
leaves the result unknown. A verified failure or dispute alone can be
complete (exit 0). Only the selected sources are checked, through the same
reader. Keep the output within that audience. Use this view separately from
`--as-of`. It checks current records and trusts the runner IDs and explicit
links. It cannot authenticate jobs, detect unrecorded copies, establish
statistical independence or decide which result to adopt.

## If we withdraw one execution, what still supports the decision?

Take a claim and run ID from the execution view above. Check the adopted
line in the [memory workflow](../memory-workflow/WORKFLOW.md) and supply
the exact result it relies on. For example, the decision to keep the
guard relies on a `pass` for `Guard closes`. With the same reader and
source notes, preview the loss of job-17.

```sh
python3 examples/source-lineage/withdraw.py --binary "$EXOGRAPH" --root "$ROOT" \
  --as person:bob --withdraw "Guard closes" job-17 \
  --decision team/floor choice.md "$ID" pass \
  --reports team/floor sources/reports.md --runs team/floor sources/runs.md
```

Repeat `--decision VAULT NOTE LINE_ID RESULT` for each decision to review.
The JSON follows input order. Repeat `--for`, `--reports` and `--runs` as
in the execution view. This checks only the decisions and catalogs you
select. It uses the current reader's `read` and `links` results. It never
writes a withdrawal or reverses an adoption.

Check `withdrawn.locations` for every visible receipt of that execution.
For each affected decision, follow `removed_reports[].paths` from the
decision through each cited report, its copies and the receipt. All
those paths lose the same execution. For the remaining cited runs in
that claim, compare the following lists.

- `support` gives distinct executions with the requested result and
  the withdrawn run's recorded controls. `dissent` gives different
  results under those same controls. Both can be present.
- `other_controls` keeps results from different tests or inputs separate.
  This uses the [checker's ordinary comparison groups](../reproduction-check/README.md).
  An omitted field matches only another omission.
- Each original has receipt `locations` and cited `reports` with their
  paths. Check `agrees_with_run` for a report or intermediate copy that
  contradicts the runner. Copies never vote.

| Status | Interpretation |
| --- | --- |
| no visible support | The decision cited the withdrawn run and no matching original remains in this complete view. |
| surviving support | At least one matching original remains. Check dissent too. |
| unaffected | A complete walk found reports for the selected claim, all tied to other runs. |
| partial access | Check `unknown` and `problems`. Visible results remain useful, but an empty list is inconclusive. |

In the [writers test](test_receipts.py), the original report, Digest
and Relay all lose job-17. Adding a cited job-19 gives Alice surviving
support even with job-18's failure. Bob gets partial access, exactly as
if the additional receipt were missing.

Partial access gives exit 1. A readable line keeps its `decision` location
even when its sources are unavailable. If the reader cannot confirm the
line itself, `decision` is `null`. Under `problems`, `no matching report
citations` means the walk found no reports for this claim in the supplied
catalogs. Check the selection before drawing a conclusion. `incomplete
receipt or report inputs` means a requested catalog or citation could
not be verified. `affected` is `null` when the walk cannot establish
whether the decision cited the run. An unavailable or
conflicting selection gives `withdrawn: null` and exit 1. Complete
reports exit 0, including a complete loss of support. The limits above
apply, with up to 16,384 path steps per decision in the withdrawal
report. This preview trusts the supplied result, runner IDs and explicit
links. It cannot infer intent, prove independence, discover other
decisions or reconstruct past access. Keep the report with its reader.

## Verify with the portable binary

With `EXOGRAPH` set as above, the tests also reproduce the fixture and
compare a restricted reader's entire report with the allowed subset of
the Garden walk, including two served versions. Tests simulate code pins,
pagination, response reordering, aliases, overflow and incomplete replies
by editing copies of the fixtures in memory. No model trial is involved.

```sh
python3 examples/source-lineage/record.py --binary "$EXOGRAPH" | diff - examples/source-lineage/lift.jsonl
python3 -m unittest discover -s examples/source-lineage -v
```
