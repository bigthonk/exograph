# Synthetic overlap fixtures

These public synthetic fixtures pair the [exploration sample](../../exploration/sample.json)
from #958 with four planned questions in [planned.json](planned.json) under
separate project names, using the declared conditions in
[declarations.json](declarations.json).

Comparing the novel retry proposal (`Quill`) against each planned question
exercises all four classifications:

- **Northstar (`planned-northstar-retry-dup`)**: paraphrase with a different
  `test_id` and wording, matching all four declared conditions -> `equivalent`.
- **Harbor (`planned-harbor-mobile-retry`)**: identical question wording,
  different `population.cohort` (`mobile-offline-v2` vs `desktop-sync-v1`) ->
  `distinct`.
- **Cedar (`planned-cedar-retry-threshold`)**: same intervention, population
  and observable outcome, different `decision_threshold.value` (`3` vs `2`
  copies) -> `shared_measurement_only`.
- **Beacon (`planned-beacon-missing-threshold`)**: `decision_threshold` is
  `null` -> `insufficient_information` (not a negative result; report status is
  `incomplete`, exit 1).

The novel rename proposal from the same sample differs on intervention,
observable outcome and decision threshold, so it is `distinct` from Northstar,
Harbor and Cedar, and `insufficient_information` with Beacon while Beacon's
threshold is missing.

No credentials, private vaults or model calls are used.
