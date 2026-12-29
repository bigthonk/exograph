# Can this reader see the correction?

Use this check after [a successful note_append](../../docs/GUIDE.md#writing-as-a-person)
and before acting on a cited observation. Keep the acknowledgement from that
one write. Never repeat the write to check visibility. If the writer timed out
without an acknowledgement, this check cannot settle whether the write happened.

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
100 attempts. The monotonic clock starts on entry to `check` and includes
the first handshake, calls and waits of up to 100 ms between rounds.
Process launch, waiting for input and shutdown are outside that budget.

## Reading a report

`attempts`, `elapsed_ms` and `observed` show the rounds started, total time
and distinct checksums of the subject note per tool in the last round.
The report omits note text, error messages and other notes' checksums.

- **fresh** means one round matched the acknowledged bytes and written line
  IDs in detailed `read`, the exact observation lines and replacement markers
  in literal notes `search`, and outgoing citation counts per line and exact
  same-note `supersedes` edges in `links`. No successes carry over.
- **stale** means a revision mismatch or an explicit `not_indexed` error.
  A newer write also changes the checksum. Check which revision you need.
- **unknown** means there is insufficient evidence. This includes explicit
  `refused`, a vault absent from the reported scope, incomplete replies and
  `deadline`. [An inaccessible vault and a missing note](../../docs/CONTRACT.md#73-who-reaches-what)
  can both give `not_found`. Neither proves absence.

This example handles small, generated observation notes with resolved sources
or same-note corrections. Each written line needs an outgoing edge. It can
return unknown for other relations, cross-note replacements, glob-like paths,
unresolved pointers, unsourced writes or results beyond one page (200 hits or
edges, subject to server size limits). Source notes have independent checksums.
The check detects mixed versions of a given source in the links reply, but a
receipt cannot attest to source contents or title resolution. This is a
sample across three calls. A later edit can invalidate it. Use
`expected_checksum` on a subsequent write.

## Reproduce

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
EXOGRAPH_BIN=rattle/rust/target/debug/exograph \
  python3 -m unittest discover -s examples/client-freshness -v
```

The live test uses an isolated temporary home and the
[public timetable](../../eval/freshness/README.md). One writer appends and
corrects a departure while a second session stays open. It also checks an
obsolete receipt, a hidden vault and a missing note. Without `EXOGRAPH_BIN`,
only the portable test is skipped. The controls include mixed checksums,
alternating successes, a blocked call and a stalled handshake.
