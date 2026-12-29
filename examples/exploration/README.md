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
2. [Collect from one vault](#collect-from-one-vault) or prepare a snapshot
   like the sample by hand. The server enforces access. For a manual
   snapshot the example trusts the supplied scope,
   labels, sequence numbers and history. Keep inputs and reports in that
   audience. Use stable opaque references you can resolve back to the
   observations. Supply only readable records. Set `complete` to false
   on a missing source, a partial search or an incomplete history.
3. Review the ranked hypotheses. A [premise review](#check-whether-the-trial-still-applies)
   has no request to send. For a request, only if someone elects to schedule it,
   check scope, test registration, budget and approval again and pass
   just its `request` to an executor. The retry case uses the test ID from
   [Factory issue 110](https://github.com/bigthonk/factory/issues/110)
   and the observation names `single_save` and `duplicate_save` proposed
   in [Factory PR 118](https://github.com/bigthonk/factory/pull/118).
   Rename and restart are local proposals with no assumed executor.
   Both commands print JSON. Neither runs a test, opens an issue or
   writes to memory.
4. Retain the full request in `history` when scheduled. After separately
   verifying a result, attach it to that entry and keep the original
   evidence and limitations. Include the updated history on every run.
   The report's `prior` is a summary and cannot replace that history.

## Collect from one vault

For a team keeping the labeled observations below, run the collector at
step 2 on a stable, synced local root. Set `ROOT` to that root's directory
and replace `person:alex` with your own identity. Repeat
`--for` in chain order when acting for someone. Local identities are
asserted, so use this only where you already have access. The example
uses the portable binary's [one-shot calls](../../docs/CONTRACT.md#3-the-eight-mcp-tools)
and never opens the vault files itself.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH=rattle/rust/target/debug/exograph
python3 -I examples/exploration/collect.py --binary "$EXOGRAPH" \
  --root "$ROOT" --as person:alex --vault org \
  --project Quill --project Atlas --project Loft --allow-cross-project \
  --topic writes --topic search --minutes 10 --limit 3 --per-topic 1
```

Use one dedicated set of notes per vault. These are plain Markdown
conventions for this example. Each note starts with the filename stem
as its heading. Use one entry per line, as in `exploration/Quill.md`.

```md
# Quill

- [project] Quill #stated (2026-03-20)
- [finding] 1 retry_after_ack_loss duplicate_save #stated (2026-03-20)
```

The project marker is required even for a project with no findings.
A finding gives the shared sequence number, trigger and symptom.
The request cites this one as `org/exploration/Quill.md#^d01356a04e09`.
For a **copy**, use an explicit line pointer in the same vault. For
example, Atlas could carry this line after its project marker.

```md
- [endorsed] repeats [[exploration/Quill.md#^d01356a04e09]] #stated (2026-03-20)
```

Keep a shared register at `exploration/history.md`. With no requests
yet, its entire contents for the sample are

```md
# history

- [scope] Quill Atlas Loft #stated (2026-03-20)
```

The selected projects must match that set exactly. Multiple projects
also require `--allow-cross-project`. The flag cannot grant vault access.
When someone schedules a question, append a line with category
`[request]` and the complete request as single-line JSON, followed by
the same `#stated (YYYY-MM-DD)` suffix with the actual date. After
checking the result, append a `[closed]` line in the same format with
the JSON object containing `closed_seq` and `result` from the
[replay](#replay-a-negative-result). The result names the request ID.
Use each attempt ID only once across the register, including when
combining manual closures with recovered trials.
Use exact finding or copy refs for evidence. Decision and result refs
can also point to a project entry like
`- [context] One durable save #stated (2026-03-21)`.
The [live tests](test_collect.py) build the full sample and exercise
this sequence. Run the unittest command above with `EXOGRAPH` exported
as shown to require the live tests. Without that variable, they skip
when the default debug build is unavailable.

### Recover a retry trial on another machine

The [offline handoff](../../eval/exploration_handoff/README.md) keeps a
private `trial.json`. Its result ID alone cannot tell a second reader what
was measured. Before retiring that home, have the person responsible for
the register verify the trial and review these three entries for sharing
in the **same** authorized vault. Keep the private plan and approval local.
Use the dated, single-line Markdown convention above. The collector only
reads the entries. To check a proposed copy between steps 1 and 2, keep
the reservation before dispatch and run the [closure preflight](PREFLIGHT.md).

1. Record the scheduled v1 request in `history.md` as `[request]`. Keep its
   ID. For the published sample, resolve `a1`, `b1` and `c1` in
   `evidence_refs` to the exact Quill, Atlas and Loft lines after checking
   each against the plan's project, sequence, trigger and symptom. Keep
   the full vault, path and line ID of this request as `request_ref`.
2. In a selected project note such as `Atlas.md`, add a `[receipt]` with
   the JSON produced by `json.dumps({"request_ref": request_ref, "attempt":
   trial["attempt"]})`, where `trial` is the parsed private record. Keep
   this new line's full reference as `receipt_ref`. The attempt holds the
   executor's `id`, opaque `ref`, `counts` and `error`. A measurement has
   three counts (null where missing) and a null error. Failed or
   interrupted attempts have null counts and an error message. Review
   errors and limitations for the intended readers too.
3. Once verified, append a `[closed]` entry in `history.md` using
   `json.dumps({"closed_seq": 9, "receipt_ref": receipt_ref, "result":
   trial["result"]})`. Use the actual closure sequence in your register.
   Nine follows the eight events in the sample.

On the second machine, sync the shared notes and run the same
`collect.py` command above with the new root and reader. This receipt
format uses the [investigation example](../investigations/investigate.py)
on Linux. It checks the one-attempt retry rules and recomputes the v1
result from the recorded attempt. In `prior`, `result_refs` cites the
readable receipt. `recovery` gives the request and closure lines, original
result ID and counts. For example, `[1, 2, 2]` supports a duplicate
surviving rebuild. `[1, 1, 1]` refutes it for this fixture. Neither a new
question wording nor a linked copy spends another attempt. A fresh
independent failure after closure can justify a new proposal unless the
closure has the explicit conditions below. Review its
new evidence and seek separate approval.

No local state is needed. A scope-only register explicitly reports no
requests. A request alone stays pending. An orphan receipt, unavailable
line, or mismatch stops the report as incomplete. Keep the work on hold
and reconcile the record. The [two-home tests](test_recovery.py) cover
these cases. This cannot recover an unshared trial, detect deletion of
all traces, authenticate the writer or restore the executor's reservation.
Do not rerun the handoff with an empty state directory to recover it.

### Check whether the trial still applies

The [retry fixture](../investigations/retry.py) retries once on a refreshed
checksum and checks the durable count after rebuilding the index. To track
these two conditions, keep their sources in the selected project notes.
For example, put the first line in Quill and the second in Atlas. This
example records the two premises after the sample's eight events and
closes the trial at event 11. Use the actual order for an existing trial.

```md
- [premise] 9 retry_policy refresh_once #stated (2026-03-20)
- [premise] 10 measurement_point after_rebuild #stated (2026-03-20)
```

After verifying both lines against the original trial, append one
`[premises]` entry to `history.md` after its recovered `[closed]` entry.
Use the same dated format with the single-line JSON from
`json.dumps({"closed_ref": closed_ref, "retry_policy": policy_ref, "measurement_point": point_ref})`.
Use full references to the closure and both original lines, including
the vault. Keep the request, receipt and closure intact. Without this
entry the collector retains the original fresh-failure rule. Counts
alone cannot establish which policy applies today.

When a condition changes, append a replacement in a selected project.
For example, to check for the saved decision before retrying, point at
the exact Quill line above.

```md
- [supersedes] 12 retry_policy check_first [[exploration/Quill.md#^13ba7e8c882d]] #stated (2026-03-21)
```

Sync and run the same `collect.py` command. Read
`prior[].recovery.conditions` alongside the original result and counts.
`recovery.premises_ref` cites the register entry that binds them.

| Status | What the reader verified |
| --- | --- |
| `holds` | The current value matches the original, even after a new revision or a reversal. |
| `changed` | The replacement chain ends in a different value. Both lines and values are shown. |
| `unverified` | The pinned source is missing or its current value is `revoked`. Coverage is incomplete. No proposals are returned, even for other topics. |

Only a changed condition on the latest pinned trial can produce a
`review` candidate for that trial. It cites the closure and the new evidence.
It carries no executable `request`. Another report, even a later failure,
cannot change a pinned policy. The usual topic, project, time, pending
request and proposal limits still apply. Review whether a different
procedure is needed. The original executor only tests its fixed procedure.

Use `refresh_once` or `check_first` for retry policy and `after_rebuild`
or `before_rebuild` for measurement point. Use `revoked` to withdraw
either source. Point each replacement at its direct predecessor.
The original must hold at closure, and replacements must follow closure
in strictly increasing event order with nondecreasing dates. A fork,
unresolved pointer, mismatched condition, out-of-scope correction or
ambiguous latest closure stops collection. The reader only checks visible
records. It cannot detect a deleted replacement with no trace left.

### Limits of collection

- Two passes check the caller's `status`, search each exact path,
  compare every hit to a detailed `read` and check copy and replacement edges both
  ways with `links`. The collector checks note checksums and line IDs
  against the text. The two passes must agree. There is no atomic
  snapshot across calls. Recheck before scheduling.
- Select one to eight distinct project names of up to 64 ASCII letters,
  digits, underscores or hyphens, starting with a letter or digit.
  `history` is reserved. Each note must fit one read of 200 lines,
  one search of 100 hits and one page of 100 relations. That allows
  at most 56 calls with a ten-second timeout each. A failed command also
  prints a diagnostic on stderr without quoting its arguments or output.
- Missing history, a skipped file, a cut or unfinished reply, an
  unresolved copy, a revision mismatch or a supersession outside the
  premise convention stops the whole report with `coverage: incomplete`
  and exit 1. This includes a correction in a different note. Review
  the correction and reconcile the inputs before asking again. Other
  relations, including disputes, also stop collection. A complete
  empty report means no question qualified. Neither outcome refutes
  a hypothesis. The skipped-file count in `status` covers all readable
  vaults. Even a skip elsewhere stops collection because that count
  cannot rule out a missing correction here.
- This narrow format takes direct dated statements, including retry
  receipts, explicit copies and the premise replacements above.
  A date after today on the local machine stops collection.
  It does not interpret prose, author stamps, sources, code anchors or
  effective intervals. Handwritten statements without evidence can
  appear as defects in `status`. Check origin and authorization separately.
  The collector cannot detect an unmarked copy, an unrecorded or deleted
  trial, or an incorrect event order. Keep the register complete and
  retain prior evidence. Use the manual workflow for other note formats.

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
  supported result. In manual snapshots, keep trial outputs in
  `result_refs` with their original identities. For recovered trials
  the collector uses the shared receipt line here and preserves the
  executor's ID in `recovery.result_ref`. The selector excludes trial
  outputs and their copies from discovery.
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
