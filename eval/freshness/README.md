# When can another session see a decision?

After a writer gets an acknowledgement, how long does an already-open reader
take to read, find and follow the new observation at the same checksum?

Run from the repository root with Python 3.9+ and the standard library.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 eval/freshness/run.py --out freshness.json
python3 eval/freshness/freshness_test.py
```

Pass `--binary PATH` for another build with the same `serve` and `call`
commands. The tests on the last line need no build. They check stale
corrections, mixed checksums, alternating successes and a stalled handshake.

## Procedure

Four independent `serve` processes share a temporary root. Each person asks
all three questions before the note exists. Lee holds the indexer lease.
Ana creates the timetable, Ben appends the platform, and Ana corrects the
departure with a `supersedes` pointer to the first line. Later writes use
the previous acknowledgement's checksum.

Lee exits. The evaluation waits for exactly one surviving session to report
`indexer` through `status`, then another reader writes. Lee starts again as
a reader and a different reader writes. We check the roles before each
write. The root has a synthetic source and no repositories. No sync,
network, model or repository polling interval is involved.

After each acknowledgement we check the note on disk against the returned
SHA-256 checksum and written line ID, the requested observation and all
previous observations. Every open session, including the writer and indexer,
then answers the same questions. Pat is the control, starting a fresh
`exograph call` process for **each** tool on every attempt.

- Does detailed `read` return the whole file, all line locations and the
  replacement of the original departure?
- Does detailed notes `search` for Alder return all and only the observations,
  with the right text, locations and replacement?
- Do outgoing relation `links` include each citation to Dispatch and, from
  the correction onward, the exact edge from new departure to old?

Every timetable location must carry the acknowledged checksum. The source
has its own checksum. See [the contract](../../docs/CONTRACT.md) §§3.2 and 4.4.

## Reading the result

`links=122.50ms/1` means the first correct reply arrived 122.50 ms after
acknowledgement and one reply was stale. Missing, incomplete or outdated
answers count as stale, including `not_found` and `not_indexed`. Other tool
errors fail the run. Clients sample concurrently. Each asks read, search,
then links in order, waiting up to 100 ms between unsuccessful rounds.
The times include oracle work, scheduling, earlier calls and control startup.
They measure when each reply arrived. The index may have changed earlier.

A phase passes when every client has seen all three correct in a single
round before the shared deadline. `--deadline 12` sets the default budget in
seconds from acknowledgement. Startup, role checks, lease takeover, writes
and shutdown have separate bounded waits. A timed-out write is never retried.

`--out FILE` saves the JSON transcript on success or failure. Without it, a
failure prints the transcript on stderr. Exit 1 means failure. To reproduce,
rerun with the same binary and `--deadline`. The transcript gives monotonic
seconds since start, process lifetimes, calls with arguments and answers,
role changes, phase checksums, per-tool `first_ms` and `stale`, and
`together_ms` for the first complete round. A missing time is null.
The winning successor, generated IDs and timings can vary between runs.
