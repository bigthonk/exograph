# Is a novel question already planned under another project name?

Cross-project proposals from [examples/exploration](../exploration/README.md)
(#958) can describe the same test under different project names or wordings.
Before shared measurements are budgeted in
[examples/exploration_portfolio](../exploration_portfolio/README.md) (#1272),
reviewers need a read-only explanation of whether two questions are equivalent,
can share only a measurement, are distinct, or lack enough information.

Run this example from the repository root with Python 3.9 or newer.

```sh
python3 -IB examples/exploration/explore.py < examples/exploration/sample.json |
  python3 -IB examples/question-overlap/overlap.py \
    --declarations examples/question-overlap/eval/declarations.json \
    - examples/question-overlap/eval/planned.json
python3 -B -m unittest discover -s examples/question-overlap -v
```

The command above exits `1` because Beacon's planned question in the
[synthetic fixtures](eval/README.md) intentionally leaves `decision_threshold`
unset (`null`), marking the review `incomplete` while still explaining all
pairs:

- **Quill vs Northstar** (`equivalent`): different wording and `test_id`,
  identical declared intervention, population, observable outcome and decision
  threshold. Both project decisions and budget owners stay separate.
- **Quill vs Harbor** (`distinct`): identical wording, different declared
  `population.cohort` (`desktop-sync-v1` vs `mobile-offline-v2`). Wording alone
  never merges questions.
- **Quill vs Cedar** (`shared_measurement_only`): identical intervention,
  population and observable outcome, different `decision_threshold.value` (`2`
  vs `3` copies). One measurement can supply the reading while each project
  evaluates its own decision threshold.
- **Quill vs Beacon** (`insufficient_information`): `decision_threshold` is
  missing. Missing data is never reported as a negative (`distinct`) result.

Reversing the export order (`planned.json -` instead of `- planned.json`) or
reversing candidate and key orders produces identical classifications and
canonical output.

## Use from the existing workflow

1. Start from the [exploration workflow](../exploration/README.md#use-it-between-tasks).
   Run `collect.py` or `explore.py` for one reader's authorized scope to obtain
   a current v1 proposal export (`coverage`, `candidates`, `prior`).
2. Export already-planned work visible to the **same** reader in the same v1
   proposal export format (wrapping each scheduled v1 `request` inside
   `candidates`, with `coverage: "complete"` only when the reader's view is
   complete). Never combine exports from different readers' access scopes.
3. Prepare a local declarations file like [declarations.json](eval/declarations.json)
   keyed by visible `request.id`. For each visible request, declare its project,
   project decision, budget owner, and the four structured comparison
   conditions below. Keep this file and the review output inside the same
   authorized audience.
4. Run `overlap.py --declarations <file> <exports...>` (use `-` for stdin, or
   omit export paths to compare candidates within a single export on stdin).
   Inspect `pairs[].classification`, `pairs[].dimensions`, `pairs[].citations`
   and `pairs[].retained_ownership`.
5. Only if both project decision owners and budget owners agree to combine work
   or share a measurement should they arrange separate procedure approvals and
   reuse authorization before budgeting or scheduling anything. When all
   participating questions are registered `examples/exploration/` (`explore-`)
   proposals with canonical questions, hypotheses, empty `decision_refs`, no
   premise-review (`review`) candidates, and at most one current request per
   registered `test_id`, reviewers can record explicit grants in
   [examples/exploration_portfolio](../exploration_portfolio/README.md)
   (`allowed.json`) to compare measurement portfolios under a credit budget.
   Externally planned requests (such as `planned-*` exports with custom
   `test_id`s or nonempty `decision_refs`, like Cedar in the synthetic fixture),
   multiple `explore-` proposals sharing the same registered `test_id`, or
   mixed `collect.py` exports that still contain `review` candidates cannot be
   fed directly into `portfolio.py`: filter out premise-review candidates and
   coordinate externally planned or duplicate-`test_id` work outside
   `portfolio.py` (or consolidate into at most one registered proposal per
   `test_id` first). This tool produces a read-only explanation: it does not
   merge questions, reassign decisions or budgets, grant reuse permission,
   execute tests or write to memory.

## Classification rules

Every unordered question pair is oriented canonically by `request.id` and
compared solely on four declared conditions:

| `intervention` | `population` | `observable_outcome` | `decision_threshold` | Classification |
| --- | --- | --- | --- | --- |
| any missing | any | any | any | `insufficient_information` |
| match | match | match | match | `equivalent` |
| match | match | match | mismatch | `shared_measurement_only` |
| any mismatch among the three measurement conditions (with no missing condition) | | | match or mismatch | `distinct` |

- **No merging on wording alone:** `request.question` is never used to classify
  a pair. `wording_relation` (`identical` or `different`) is shown only as
  context in the explanation.
- **Both owners retained:** Every pair lists both sides in
  `retained_ownership` (`request_id`, `test_id`, `project`, `stage`,
  `project_decision`, `request_decision_refs`, `budget_owner`) and marks
  `boundaries.merged: false`, `boundaries.wording_decisive: false`,
  `boundaries.reuse_permission_granted: false`, and `boundaries.read_only: true`.
- **Missing data vs negative result:** A pair with any missing declared
  condition is classified as `insufficient_information` rather than `distinct`,
  even if another declared dimension already differs, so an incomplete
  specification is never mistaken for a complete negative comparison. The
  per-dimension breakdown still cites every declared match and mismatch.

## Declaration format

Each key in `--declarations` is a `request.id` string. Entries whose
`request.id` is absent from the visible proposal exports are ignored completely
so hidden projects cannot affect or appear in the output.

| Field | Required | Meaning |
| --- | --- | --- |
| `project` | yes | Project name label |
| `project_decision` | yes | Opaque label or reference for this project's decision record |
| `budget_owner` | yes | Opaque label for this project's budget owner (never a credential) |
| `stage` | no | Optional `"novel"` or `"planned"` tag for human review only; never affects classification |
| `intervention` | nullable | Nonempty map (1..16 keys) of exact label string, `int`, or `bool` values, or `null`/omitted when unknown |
| `population` | nullable | Nonempty map (1..16 keys) of exact label string, `int`, or `bool` values, or `null`/omitted when unknown |
| `observable_outcome` | nullable | Nonempty map (1..16 keys) of exact label string, `int`, or `bool` values, or `null`/omitted when unknown |
| `decision_threshold` | nullable | Nonempty map (1..16 keys) of exact label string, `int`, or `bool` values, or `null`/omitted when unknown |

Every label (`project`, `project_decision`, `budget_owner`, condition map keys,
and condition map string values) must be a nonblank UTF-8 string of 1..256
printable characters with no leading or trailing whitespace. Floats are
rejected inside condition maps to avoid representation ambiguity (`1` vs `1.0`,
NaN); use exact integers (such as counts or milliseconds) or canonical strings.
`bool` and `int` are compared by type and value (`1 != true`). Unknown keys
(such as an attempted `authorization` field or a misspelled condition name) are
rejected with exit code `2`.

## Exit codes and access boundaries

- **Exit 0 (`status: "complete"`):** Every input proposal export has
  `coverage: "complete"` and every visible question has all four conditions
  declared. An empty overlap set or all-`distinct` pairs under exit `0` is a
  verified negative result for the declared conditions.
- **Exit 1 (`status: "incomplete"`):** At least one upstream export has
  `coverage: "incomplete"`, or at least one visible question is missing its
  declaration or one or more of the four conditions. When an upstream export is
  incomplete, all pair comparisons are suppressed so partial views cannot leak
  or produce misleading comparisons.
- **Exit 2 (invalid input):** Malformed or duplicate-key JSON, inputs over
  256 KiB, more than 16 exports, more than 32 visible executable questions or
  more than 32 skipped premise reviews, duplicate `request.id`, a tampered
  `explore-` digest, missing ownership fields on a present declaration, empty
  condition maps, or unknown keys. Diagnostics on stderr do not echo input
  values, CLI arguments or project names.

## Limitations

- **Offline and trust-bounded:** Like `explore.py` and `portfolio.py`, this
  offline reviewer does not authenticate exports, open vault files, or enforce
  server access control itself. Enforce access via Exograph when generating
  exports (`collect.py`), keep one reader scope per run, and do not share
  outputs outside that audience.
- **Exact structural equality only:** Conditions are compared by exact key sets,
  types and values. The tool does not resolve synonyms, convert units (for
  example `1000 ms` vs `1 s`), or infer whether one population is a subset of
  another.
- **Single observable outcome per shared measurement:** Questions with the same
  intervention and population but different `observable_outcome` declarations
  are classified as `distinct` here because measuring one outcome does not
  guarantee another was instrumented. Multi-reading replays that record several
  outcomes in one run require explicit procedure grants and are planned in
  [examples/exploration_portfolio](../exploration_portfolio/README.md).
- **Premise reviews are not executable questions:** `review` candidates emitted
  by `collect.py` after a premise change are listed in `skipped_reviews` and
  excluded from pairwise question overlap.
- **Portfolio compatibility boundary:** `examples/exploration_portfolio/portfolio.py`
  only accepts registered `examples/exploration/` proposals (`explore-` IDs with
  canonical questions, hypotheses and empty `decision_refs`), allows at most one
  current request per registered `test_id`, and rejects premise-review (`review`)
  candidates in mixed `collect.py` exports. External planned proposals with
  custom `test_id`s, paraphrased wording or nonempty `decision_refs`, pairs of
  `explore-` proposals that share the same registered `test_id`, and mixed
  exports containing `review` candidates can all be inspected here, but require
  filtering out `review` candidates and separate coordination rather than direct
  input to `portfolio.py`.
- **Read-only:** Output never authorizes reuse, merges project decisions,
  transfers budget ownership, or schedules execution.
