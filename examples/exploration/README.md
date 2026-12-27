# Which question is worth one more test?

Quill, Atlas and Loft each report duplicate saves after a retry. No open
task or decision connects them. The same symptom after a double click
has a different trigger, and a copy of Quill's report adds no evidence.
One experiment could help all three teams. Drop the acknowledgement
after saving a decision, retry once and count durable copies. A single
copy would cast doubt on duplicate writes even if a client shows two.

Run this example from the repository root with Python 3.9 or newer.

```sh
python3 -I examples/exploration/explore.py < examples/exploration/sample.json
python3 -B -m unittest discover -s examples/exploration -v
```

The [sample](sample.json) gives two proposals in order. Retry comes first
with three projects and a six-minute estimate. Rename comes next with two
projects and four minutes. Restart also spans two projects but would
exceed both the ten-minute total and the cap of one question per topic.

Each candidate wraps a [v1 investigation request](https://github.com/bigthonk/exograph/issues/915)
with a reason to ask, an effort estimate and a stopping condition. The
request cites the original observations and leaves `decision_refs` empty.
It includes a question with a test procedure, two hypotheses and rules for
interpreting observations. `supported` and `refuted` concern the first
hypothesis in that test only. A single save cannot prove a display bug.

## Use it between tasks

1. Follow the [memory workflow](../memory-workflow/WORKFLOW.md). Check
   the chain with `status`, search notes within the intended audience,
   read current lines and verify their sources. Check the
   [source lineage](../source-lineage/README.md) of apparent repeats.
   Bring in the pending requests and checked results for the same reader
   and patterns. Never combine readers' views.
2. Prepare a snapshot like the sample. This is a manual adapter. The
   server enforces access, and the example trusts the supplied scope,
   labels, sequence numbers and history. Keep inputs and reports in that
   audience. Use stable opaque references you can resolve back to the
   observations. Supply only readable records. Set `complete` to false
   on a missing source, a partial search or an incomplete history.
3. Review the ranked hypotheses. Only if someone elects to schedule one,
   check scope, test registration, budget and approval again and pass
   just its `request` to an executor. The retry case uses the test ID from
   [Factory issue 110](https://github.com/bigthonk/factory/issues/110)
   and the observation names `single_save` and `duplicate_save` proposed
   in [Factory PR 118](https://github.com/bigthonk/factory/pull/118).
   Rename and restart are local proposals
   with no assumed executor. The program reads stdin and prints JSON.
   It never runs a test, opens an issue or writes to memory.
4. Retain the full request in `history` when scheduled. After separately
   verifying a result, attach it to that entry and keep the original
   evidence and limitations. Include the updated history on every run.
   The report's `prior` is a summary and cannot replace that history.

## Snapshot rules

- `readable_refs` lists the observation refs expected in this snapshot.
  Extra rows are ignored. Refs can have up to 256 characters.
  Each original has an immutable `ref`, `project`,
  observation sequence `seq`, `trigger` and `symptom`. A copy gives its own
  `ref` and a `repeats` link. Only the final original counts, even if the
  copy has a new project or date. Unmarked copies cannot be detected.
- `policy.projects` and `policy.topics` narrow the selection. The three
  entries in [TESTS](explore.py) define the recognized trigger and symptom
  pairs and their topics. Other pairs do not generate questions. Topic
  names must match exactly. A project can have no observations, so check
  the spelling of project names yourself. Rank by
  distinct projects reporting the failure (at least two), then lower
  estimated minutes, then test ID. Include contrary observations such
  as `single_save` in the citations, without counting them as failures.
  Greedily take those that fit `limit`, `per_topic` and the remaining
  `minutes`. Each cap is a nonnegative integer. Costs are estimates.
- `history` contains one entry per request ID, initially just
  `{"request": ...}`. Include only investigations for these patterns.
  History evidence must resolve to originals for the indicated test.
  A request can cite both outcomes, including both sides of a dispute.
  Put readable decision and result references in `readable_context_refs`.
  The helper checks references and correlation. It cannot authenticate
  the records or judge whether a result's interpretation is sound.
- Any pending request blocks that pattern. For completed work, include
  `result` and `closed_seq` on the entry. Use one shared event order for
  observations and closures, including when backfilling old records.
  Only an original failure observed strictly after the latest closure
  reopens the question. A later success alone does not, even after a
  supported result. Keep trial outputs in `result_refs` with their original
  identities. The selector excludes them and their copies from discovery.
  A result that lists its own request's inputs as outputs makes the
  snapshot incomplete. A trial record can describe a timeout even when
  neither expected outcome was observed.
  Keep the verified `limitations` as a list of strings suitable for this
  audience. The report includes them with the request and attempt IDs.
  Even `failed` and `inconclusive` attempts exhaust this budget. Neither
  refutes the hypothesis. This rule groups all instances of a pattern
  and can suppress distinct causes with the same labels.
- Exit 0 and `coverage: complete` with no candidates means nothing
  qualified under this policy. Missing or cyclic evidence, an unknown
  topic or an eligible request over 32 evidence refs yields `incomplete`,
  exit 1 and no proposals. The same applies if any history for a selected
  topic cites observations outside the selected projects, even if the
  projects are entirely disjoint. This prevents silently issuing the
  same test again. Malformed JSON gets a diagnostic. None of these
  outcomes is a negative test.

## Replay a negative result

Run from `examples/exploration/` in Python. The result below is synthetic.

```python
import json
from pathlib import Path
from explore import propose

snapshot = json.loads(Path("sample.json").read_text())
request = propose(snapshot)["candidates"][0]["request"]
snapshot["readable_context_refs"] = ["trial"]
snapshot["history"].append({
    "request": request, "closed_seq": 9,
    "result": {
        "version": 1, "request_id": request["id"], "attempt_id": "run1",
        "outcome": "refuted", "result_refs": ["trial"],
        "limitations": ["One disposable writer"],
    },
})
assert all(c["request"]["test_id"] != request["test_id"]
           for c in propose(snapshot)["candidates"])
snapshot["records"].append(dict(snapshot["records"][0], ref="fresh", seq=10))
snapshot["readable_refs"].append("fresh")
report = propose(snapshot)
assert "fresh" in report["candidates"][0]["request"]["evidence_refs"]
assert report["prior"][0]["outcome"] == "refuted"
```

The tests also check the [continuity lift question](../../eval/continuity/README.md).
Three reports trace to one source. Five trace to two. That checks the
copy rule separately from the synthetic cross-project examples.
