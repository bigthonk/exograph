# Does one edit make each assistant reload the vault?

This measures the portable Rust rewrite on a synthetic team vault. Two readers
search at the same time, a writer appends one observation, then both readers
search for it. The test holds the indexer lease during this sequence so it
measures the interval **before the next background sync**.

[Results at 1k, 10k and 100k notes](results.md) include per-reader read
activity, latency, peak memory and index size.

## Run it

Linux with readable `/proc`, GNU time at `/usr/bin/time`, Python 3.9+ and the
repository's Rust toolchain. No model, network service or private data is needed.
From a clean checkout, build the optimized binary and give the runner the commit
it was built from. The JSON also includes the binary's SHA-256.

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 eval/memory_scale/run_test.py
python3 eval/memory_scale/run.py --revision "$(git rev-parse HEAD)"
```

The default is just 20 notes and one trial of each mode. Both scripts accept a
different binary (a positional path for `run_test.py`, `--binary PATH` for
`run.py`). Use the rewrite's release binary, as the experiment relies on its
index layout. Larger runs are explicit.

```sh
python3 eval/memory_scale/run.py --revision "$(git rev-parse HEAD)" --notes 1000 10000 --samples 5
python3 eval/memory_scale/run.py --revision "$(git rev-parse HEAD)" --notes 100000 --samples 3
```

Each size gets a new temporary root. By default 20% of its notes are immutable
dispatch logs and 80% are authored parcel notes. Use `--source-percent 80` to
reverse the mix. Each authored note starts with one dated, stamped observation
citing a message in a log. The paths, contents, queries and edit order are
deterministic. The live writer supplies its own timestamps and IDs.

## What a sample measures

A trial pair runs both modes in alternating order across pairs. **Persistent**
uses two separate `serve` processes and a third for the writer. They handshake
over MCP stdio before timing. **Fresh** runs each tool in a new `exograph call`
process. The first case times a request through its JSON response. The second
includes GNU time, startup and exit. Each search phase contributes two latencies
per trial, one per reader launched from a barrier. The readers stay connected
across the write in persistent mode. The write falls between queries so each
query has exactly one expected version.

1. **first** starts from a synced index. Both readers must find the one parcel
   token in the right note, with its on-disk checksum, exact line, source and
   message number. Check both locations, the structured category, provenance,
   date and author, the line ID computed from disk and the search response
   shape. Cut, skipped, unindexed and partial results fail.
2. **repeat** asks the identical question and requires identical answers.
3. **append** calls `note_append` with the old checksum and one new receipt.
   Check that the old bytes survive, the receipt occurs once and the returned
   line number and checksum match disk. Check the requested text, provenance,
   author stamp, date and citation against the actual appended bytes. Verify
   the caller and author ID against the response and the write ID against the
   session log. The stamp must carry the local date at the start or end of
   the write, to allow for a midnight rollover.
4. **changed** searches for the new receipt. Both readers must find that line ID
   and new checksum with the source resolved. **repeat_changed** must give
   identical answers again. An untimed search checks that both readers still
   find the original observation with only its note checksum changed.
5. **rebuild** closes the processes, releases the lock, removes only the temporary
   root's `index/` and times `sync --no-fetch`. Verify exact note and observation
   counts, no skips or defects, then compare the complete answers for both
   observations with fresh calls. Compare the synced Markdown paths, lengths
   and modification times before and after the edit. Only the target note may
   differ, excluding internal author records. This check cannot detect an
   unrelated edit that preserves both length and modification time.
   Verification and deletion are outside the sync timing.

An untimed fresh call after every sync, including the initial one, checks that
the stored index is usable. A broken index could otherwise pass replay because
the rewrite silently rebuilds in memory. In the temporary fixture only, move
the first dispatch log aside, put a blank file with the same path, length and
modification time in its place, and restore the original after the call.
This preserves the current `rattle-v1`
stamp. Only the stored index can now resolve the citation to the missing title
`Dispatch 0`. The smoke suite truncates the initial and rebuilt indexes in
separate runs and requires both controls to fail.

Each trial edits a different note. Prior edits and write logs remain. There must
be at least twice as many authored notes as trial pairs. Any failed check stops
the run with a nonzero exit and no JSON report.

## Reading the JSON

- `n` counts operations. Latencies use nearest-rank p50 and p95 in milliseconds.
  With fewer than 20 observations p95 is the maximum. Two readers in a trial
  share the filesystem cache and compete for resources.
- `peak_rss_kib` is the largest individual process high-water mark through that
  phase (`VmHWM` for a live server, GNU time `%M` for a command). Persistent
  values include earlier calls. They cannot be summed to get a concurrent peak.
- `index_bytes` is the largest sum of logical file sizes under `index/` for that
  phase. The disk index stays unchanged until rebuild. The vault is separate.
- For persistent calls, `read_calls` and `read_bytes` summarize per-request
  deltas of Linux `/proc/PID/io` counters `syscr` and `rchar`. These include
  stdin, cached reads and reads returning EOF. They exclude metadata walks
  such as `stat`. Physical disk traffic may be much lower.

The lease is the rewrite's `index/rattle-v1/sync.lock`, taken with `flock` after
the initial sync. This keeps the background indexer from rewriting the stamp
partway through a trial. The experiment leaves OS caches intact. It measures
selective, single-hit note searches on short files, with no code repositories,
HTTP clients or overlapping writes.
