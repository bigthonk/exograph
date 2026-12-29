# Can this reader see the correction?

Choose the check that matches your workflow.

1. **After [a successful `note_append`](../../docs/GUIDE.md#writing-as-a-person)**
   (`check` / `check.py`): verify that an open reader sees the acknowledged bytes,
   search hits and outgoing relations before acting. Keep the acknowledgement from
   that one write and never repeat a write to check visibility. If the writer timed
   out without an acknowledgement, this check cannot settle whether the write
   happened. Adding `check_incoming=True` (or `--check-incoming`) brackets the
   receipt check's own probes with incoming replacement-edge checks and allows
   consistent cross-note replacements on the subject note. This check covers
   only its own probes.
2. **Around a multi-read answer** (`check_answer`): bracket a read-only answer
   callback with scoped incoming `supersedes` replacement-edge checks at both ends
   to detect a correction written in a **different note** between reads of an
   unchanged target.

## On the session that will act

Put this directory on your Python path. Pass the **reader's** existing synchronous
MCP adapter and the successful write's `structuredContent` to `check`.

```python
from freshness import check

report = check(reader.call, receipt, timeout=3, attempts=12)
if report["status"] != "fresh":
    print(report)
    raise RuntimeError("Pause and verify the decision before acting")
```

By default (`check_incoming=False`), `check` preserves the existing receipt-only
behaviour (same-note checks only). Pass `check_incoming=True` to opt into a scoped
incoming replacement-edge check at both ends of the round (and to allow consistent
cross-note replacements on the subject note).

### Bracketing a multi-read answer

Checking only the target note's checksum misses a `[supersedes]` correction written
in another note between two reads, because the target note's bytes do not change.
Wrap a read-only multi-read answer with `check_answer`.

```python
from freshness import check_answer

targets = [{"vault": "org", "note": "schedule.md", "line_id": line_id}]

def answer(session):
    ok1, first = session(
        "read", {"vault": "org", "note": "schedule.md", "verbosity": "detailed"}
    )[:2]
    ok2, hits = session(
        "search", {"vault": ["org"], "path": "schedule.md", "scope": ["notes"], "query": "Alder"}
    )[:2]
    if not (ok1 and ok2):
        raise RuntimeError("target read or search failed")
    matches = [ln for ln in first.get("lines", []) if ln["loc"]["line_id"] == line_id]
    if not matches:
        raise RuntimeError("target line missing")
    superseded = any(ln.get("superseded_by") for ln in matches)
    return {"superseded": superseded, "hits": len(hits.get("hits", []))}

report = check_answer(
    reader.call, targets, answer,
    check_incoming=True, timeout=5, attempts=12,
)
if report["status"] != "stable":
    raise RuntimeError(f"Unverified answer: {report['status']} ({report['reason']})")
result = report["answer"]
```

- The helper may run `answer` again after a change. Keep it free of side
  effects, use only the supplied session for reads, and return a value computed
  from that attempt. Perform any write separately, after checking the report.
- Each target names an explicit `vault` and exact `note` path, with an optional
  `line_id` (12 hex digits) to scope the incoming walk to that observation line,
  and an optional expected `checksum`.
- `session(tool, args)` enforces read-only tools (`search`, `read`, `symbol`,
  `map`, `history`, `links`, `status`) and refuses `note_append` or unknown tools
  immediately with `unknown` / `write_refused` without retrying any write.
- At both ends of each attempt, the helper reads each initial target note in full
  (`read`, `verbosity="detailed"`) and walks incoming `kind=["relation"]`,
  `name="supersedes"` edges hop by hop via `links` (`direction="in"`, `depth=1`,
  `limit=200`) up to `max_depth` (default 32, max 64) and `max_nodes` (default
  200, max 1000). Subsequent hops use `links` only (they do not call `read` on
  each replacement note). This covers chains deeper than `links`'s single-call
  `depth=5` limit while staying scoped to the replacement chain.
- Unrelated edits to other notes, or replacements targeting a different `line_id`
  in the same note when scoped by `line_id`, do not invalidate the answer.
- Passing `check_incoming=False` checks only target revisions at both ends
  (`reason: "target_revision_only"`), useful for comparing against target-only
  checks.

`call(tool, arguments)` returns `(ok, structuredContent)` or the
[`eval/mcp.py`](../../eval/mcp.py) triple with elapsed seconds. Calls run
serially on background threads. Use a thread-compatible adapter and reserve
the session for the check. A timeout stops waiting, even for a blocked call.
Python cannot cancel that call. Close or discard the transport on `deadline`
or `transport` before doing anything else.

## From a checkout

Run with Python 3.9+ and the portable binary. The command starts **one**
local stdio reader and keeps it across input lines. Send a compact JSON
object per line on stdin and read a flushed JSON report for each. For example,
feed a previously captured receipt file with one or more lines.

```sh
python3 examples/client-freshness/check.py --binary rattle/rust/target/debug/exograph \
  --root myroot --as person:ben --timeout 3 --attempts 12 < receipts.jsonl
```

Add `--check-incoming` (with optional `--max-depth` and `--max-nodes`) to enable
the opt-in incoming replacement-edge check on both ends of each receipt round.

Use your own configured identity. Share only `vault`, `note`, `checksum` and
`written` (line numbers and line IDs) plus `unresolved` and `cut` if present, and only
with readers entitled to those details. The check uses the exact vault and
note from the receipt. It never assumes the writer's identity or reads vault
files. Local `serve` can perform its usual background indexing. To test an
already open editor session, import the helper there. A separate command
only measures its own session.

The command exits 0 if all checks passed and 1 on a warning. An in-flight
timeout (`deadline`) or transport failure ends the stream. If the remaining
time cannot cover the next 100 ms pause, you get the last round's result.
An incomplete round that runs out of time between calls or during validation
gives `unknown` with `budget_exhausted`. Both leave the stream open.
The default budget per check is 5 seconds
and 20 attempts, whichever runs out first. The maximum is 300 seconds and
100 attempts. The monotonic clock starts on entry to `check` or `check_answer`
and includes the first handshake, calls, optional `settle` wait, and waits of
up to 100 ms between rounds. Process launch, waiting for input and shutdown are
outside that budget.

## Reading a report

`attempts`, `elapsed_ms` and `observed` show the rounds started, total time
and distinct checksums of the subject or target notes in the last round.
Helper-generated diagnostic fields (`observed`, `reason`, `incoming`) omit note
text, error messages and other notes' checksums. For `check_answer`,
`report["answer"]` carries whatever your `answer` callback returned on `stable`
and is caller-controlled. Return a minimal derived value if you log or forward
the full report.

- **fresh** (`check`) / **stable** (`check_answer`):
  - For `check`, one round matched the acknowledged bytes and written line IDs in
    detailed `read`, the exact observation lines and replacement markers in
    literal notes `search`, and outgoing citation counts per line and same-note
    `supersedes` edges in `links` (plus consistent incoming chains at both ends
    when `check_incoming=True`). No successes carry over.
  - For `check_answer`, target revisions and (when `check_incoming=True`) the
    scoped incoming replacement chain matched at both ends and across target
    reads during `answer`. The report sets `"atomic_snapshot": false` and
    `"guarantee": "observed_stability"` (or `"target_revision_only"` when
    `check_incoming=False`), and returns `report["answer"]`.
- **stale** means a revision mismatch (`revision_mismatch`,
  `inconsistent_target_revision`), a changed incoming replacement chain between
  ends or between `read` and `links` (`changed_chain`), or an explicit
  `not_indexed` error. For `check_answer`, `report["answer"]` is `null`.
  A newer write to the target also changes its checksum. Check which revision you need.
- **unknown** means there is insufficient evidence. In this case `check_answer`
  sets `answer` to `null` and `check` omits the key. Reasons include explicit `refused`, a vault absent from the reported scope
  (`vault_unavailable`), incomplete pages (`incomplete_page`: `truncated`,
  `more`, `cut`, `partial`, `cursor`), hitting the chain traversal bound
  (`chain_limit`), unverifiable intermediate queries (`unverifiable_query`:
  grouped results or a relation query outside the verified scope), refused
  writes (`write_refused`),
  caller errors (`answer_failed`), and `deadline` / `budget_exhausted`.
  [An inaccessible vault and a missing note](../../docs/CONTRACT.md#73-who-reaches-what)
  can both give `not_found`. Neither proves absence.

### Missing data vs. negative result

When `check_incoming=True`, `report["incoming"]` distinguishes a verified
negative result from missing or incomplete data:

- **Negative result** (target readable, complete pages, zero incoming
  replacements): `status` is `"stable"` (`check_answer`) or `"fresh"` (`check`),
  and `incoming` is `{"checked": true, "edges": 0, "depth": 0, "changed": false}`.
- **Missing or incomplete data** (`not_found`, `refused`, `vault_unavailable`,
  `incomplete_page`, `chain_limit`, `unverifiable_query`, `deadline`,
  `budget_exhausted`): `status` is `"unknown"`, `incoming` is
  `{"checked": false, "edges": null, "depth": null, "changed": null}`, and
  `check_answer` sets `answer` to `null`.

### Observed stability vs. atomic snapshot and limitations

- **Observed stability is not an atomic snapshot.** Exograph's MCP tools are
  separate calls without a server-side multi-note snapshot transaction. Reports
  explicitly mark `"atomic_snapshot": false`. A write committed after the
  closing check can still supersede the answer, and an out-of-band edit-and-revert
  of another note that starts and finishes strictly between the two ends without
  touching the target cannot be ruled out. Use `expected_checksum` on any
  subsequent write.
- **Scoped to incoming `supersedes` replacement edges.** Non-replacement
  relations in other notes (such as `[contradiction]`, `[endorsed]`, or `src:`
  citations) are not treated as replacement edges and do not invalidate the check.
- **Page, read and chain bounds.** Both endpoint checks read each initial target
  note in full (`read`, `verbosity="detailed"`, subject to the server's default
  `read` limit), and each incoming hop requests one `links` page of up to 200
  edges. Replacement notes at hops >= 2 are traversed via `links` only and are
  not read in full. Any truncated note, paged `links` or `search` reply
  (`more: true`), partial target span (`loc.lines`), `cut` reply, or chain
  exceeding `max_depth` or `max_nodes` invalidates the check with `unknown`
  rather than returning a partial answer.
- **Verifiable intermediate queries.** Inside `check_answer(..., check_incoming=True)`,
  `session` serializes adapter calls, closes once the attempt ends, and fails
  closed on grouped note searches and links in a covered vault. For relation
  queries, pass an explicit `vault`, the canonical path of a target or a note in
  its opening replacement chain, and `depth=1`. A title alone can be ambiguous.
  A request with a `cursor` cannot establish a complete result.
- **Index lag.** Both samples can see the same old index. On a server with
  asynchronous indexing, `settle` adds a delay in seconds before the closing
  sample (`0 <= settle < timeout`). This gives indexing time to catch up
  without guaranteeing that it has finished.
- **Receipt scope.** `check` handles small, generated observation notes with
  resolved sources or same-note corrections (plus incoming cross-note
  replacements when `check_incoming=True`). Each written line needs an outgoing
  edge. It can return `unknown` for other relations, outgoing cross-note
  replacements, glob-like paths, unresolved pointers, unsourced writes or results
  beyond one page.

## Reproduce

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
EXOGRAPH_BIN=rattle/rust/target/debug/exograph \
  python3 -m unittest discover -s examples/client-freshness -v
```

The live tests use isolated temporary homes and the
[public timetable](../../eval/freshness/README.md). They cover the following cases.

- receipt checks across creation, append, same-note correction, obsolete receipt,
  hidden vault, missing note, and stalled handshake.
- an interleaved second writer adding a cross-note correction between two reads
  of an unchanged target (showing both the missed update without incoming checks
  and invalidation + recovery with `check_incoming=True`).
- unrelated edits in another note and corrections targeting a different line.
- a 7-hop cross-note replacement chain (deeper than `links` `depth=5`) extended
  mid-answer to 8 hops, plus `max_depth` invalidation.
- quiet stable snapshots, CLI `--check-incoming`, access boundaries, and
  simulated mid-answer access loss across live `exograph serve` sessions
  (switching from an authorized team member to an unauthorized reader because
  `exograph serve` loads `exograph.toml` at startup).

Without `EXOGRAPH_BIN`, only the portable binary tests are skipped. The unit
controls additionally cover delayed visibility (`not_indexed` and torn views),
incomplete pages at hop 1 and deeper hops, inconsistent target revisions
(including mid-answer ABA), cyclic chains, chain node/depth caps, refused writes,
mixed checksums, alternating successes, and blocked calls.
