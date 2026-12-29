# Which planned questions overlap a novel proposal?

Pair the [exploration sample](../../exploration/sample.json) from #958 with the
four planned questions in [planned.json](planned.json) under separate project
names, using the declared conditions in [declarations.json](declarations.json).

## Why this failed before `examples/question-overlap/`

Before this example existed, neither upstream tool could answer the question
below:

- `examples/exploration/explore.py` emits cross-project v1 requests keyed by
  registered `test_id` and `evidence_refs`, without comparing declared
  intervention, population, observable outcome and decision threshold across
  externally planned projects or wordings.
- `examples/exploration_portfolio/portfolio.py` requires registered `explore-`
  requests with canonical wording and empty `decision_refs`, and therefore
  rejects externally planned work (`planned-*` IDs, paraphrased questions,
  custom `test_id`s or existing `decision_refs`) rather than explaining overlap
  before budget or procedure grants exist.

## Evaluation question and expected classifications

Given the novel retry proposal (`Quill`) from `examples/exploration/sample.json`
and the four planned questions in `planned.json`, classify each pair by declared
intervention, population, observable outcome and decision threshold while
retaining both project decisions and budget owners:

- **Northstar (`planned-northstar-retry-dup`)**: paraphrase with a different
  `test_id` and wording, matching all four declared conditions -> `equivalent`
  (both project decisions and budget owners retained; no merge or reuse grant).
- **Harbor (`planned-harbor-mobile-retry`)**: identical question wording,
  different `population.cohort` (`mobile-offline-v2` vs `desktop-sync-v1`) ->
  `distinct` (wording alone does not merge questions).
- **Cedar (`planned-cedar-retry-threshold`)**: same intervention, population
  and observable outcome, different `decision_threshold.value` (`3` vs `2`
  copies) -> `shared_measurement_only`.
- **Beacon (`planned-beacon-missing-threshold`)**: `decision_threshold` is
  `null` -> `insufficient_information` (not a negative result; report status is
  `incomplete`, exit 1).

Reversing the input export order, candidate order and declaration key order
must yield identical classifications and canonical output.

The novel rename proposal from the same sample differs on intervention,
observable outcome and decision threshold, so it is `distinct` from Northstar,
Harbor and Cedar, and `insufficient_information` with Beacon while Beacon's
threshold is missing.

The colocated [tests](../test_overlap.py) verify all cases offline with public
synthetic fixtures and isolated temporary homes. No credentials, private vaults
or model calls are used.
