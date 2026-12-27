# Does one edit make each assistant reload the vault?

This measures the portable Rust rewrite on a synthetic team vault across two
refresh regimes (**settled** and **immediate**). Two readers search at the same
time, a separate writer session appends one observation, then both readers
search, follow references, and read the note before a clean rebuild. The runner
holds the indexer lease during each trial so it measures the interval **before
the next background sync**, using public observable operations without parsing
private stamp bytes.

[Results at 1k and 10k notes](results.md) (along with the earlier pre-#949
baseline) separate read calls, read bytes, elapsed time, peak memory and index
size.

## Run it

Run this alongside the [session and rebuild checks](../../docs/EVAL.md#how-to-run).
The runner supplies its own roots and uses the same MCP driver. It leaves the
evaluation root and saved answers from that workflow untouched. For the
existing [refresh regression check](../../rattle/rust/crates/exo_tools/NOTES.md),
run these commands after building the same release binary. The first checks
the settled read budget and the second starts immediately.

```sh
python3 rattle/rust/crates/exo_tools/tests/refresh.py rattle/rust/target/release/exograph
python3 rattle/rust/crates/exo_tools/tests/refresh.py rattle/rust/target/release/exograph --young
```

Supported Linux needs readable `/proc/<pid>/io` and `/proc/<pid>/status`, GNU
time at `/usr/bin/time`, Python 3.9+ and the repository's Rust toolchain. No
model, network service or private data is needed. Each run uses public synthetic
fixtures and an isolated temporary `HOME` (clearing `EXOGRAPH_ROOT`).

From a clean checkout, build the optimized portable binary and run the colocated
tests and runner:

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 eval/memory_scale/run_test.py
python3 eval/memory_scale/run.py --revision "$(git rev-parse HEAD)"
```

The default runs 20 notes with one trial pair for both `--start settled` and
`--start immediate`. Both scripts accept a different binary (a positional path
for `run_test.py`, `--binary PATH` for `run.py`). Larger runs are explicit:

```sh
python3 eval/memory_scale/run.py --revision "$(git rev-parse HEAD)" --notes 1000 10000 --samples 3
python3 eval/memory_scale/run.py --revision "$(git rev-parse HEAD)" --notes 1000 10000 --start settled --samples 5
python3 eval/memory_scale/run.py --revision "$(git rev-parse HEAD)" --notes 100000 --start settled --samples 3
```

On hosts where `/proc/<pid>/io`, `/proc/<pid>/status` (`VmHWM`), or
`/usr/bin/time` is unavailable, pass `--allow-unsupported-counters` to report
missing counters as `null` with explicit reasons instead of failing. On Linux,
missing counters fail by default so silent counter loss cannot masquerade as
zero reads or zero memory.

Each `(notes, start)` case uses temporary roots. By default 20% of notes are
immutable dispatch logs and 80% are authored parcel notes. Use
`--source-percent 80` to reverse the mix. Each authored note starts with one
dated, stamped observation citing a message in a log. Paths, contents, queries
and edit order are deterministic; the live writer supplies its own timestamps
and IDs.

## Settled and immediate refreshes

Both regimes use a freshly seeded temporary root per trial so settled and
immediate runs start from identical edit histories, write logs and author
records. Both use public observable operations (file creation, wall-clock
waiting, `sync --no-fetch`, and MCP tool calls) and never parse private
`vault/stamp` bytes:

- **settled** waits by wall clock until every file under `vaults/` has aged past
  the 3-second settle window (`max(mtime, ctime) + 3 < now`) and runs `sync
  --no-fetch` before starting the readers. Connected readers therefore open
  settled note bodies against a settled index before the separate writer
  appends.
- **immediate** runs `sync --no-fetch` and the trial right after seeding,
  checking wall-clock file timestamps (`SETTLE_SECONDS = 3`) before `first`,
  after `first` and after `changed`, and checking process-local monotonic
  elapsed time (`OWN_WAIT_SECONDS = 3`, anchored immediately before `first`
  starts — before any reader's `Files::since` is initialized) after `first` and
  after `changed`.

## What a sample measures

A trial pair runs both modes in alternating order across pairs. **Persistent**
uses two separate `serve` processes for readers and a third `serve` process for
the writer. They handshake over MCP stdio before timing. **Fresh** runs each
tool in a new `exograph call` process. Persistent calls time the MCP request
through its JSON response; fresh calls include GNU time, process startup and
exit. Each search phase contributes two observations per trial, one per reader
launched from a barrier.

1. **first** starts after `sync --no-fetch` writes a non-empty stored vault
   index artifact (`index/rattle-v1/vault/index`) and after confirming the
   target and cited source still match their deterministic seeded bytes. Both
   readers must find the one parcel token in the right note, with its on-disk
   checksum, exact line, source, message number, exact vault reach and no
   unexpected supersession, pointers or anchors. Every response is checked
   against the contract v2 shapes (`eval/mcp.py`), including locations,
   category, provenance, date, author and computed line ID. Partial, cut,
   unindexed and skipped results fail.
2. **repeat** asks the identical question and requires identical answers.
3. **append** calls `note_append` from the separate writer session (or fresh
   process) with the old checksum and one new receipt. Checks validate the
   contract v2 response shape (rejecting unknown fields, `cut`, and any
   unresolved pointers or non-empty `served` prior read set on the fresh writer session), verify that
   the note actually grew and changed checksum on disk (catching an accidentally
   inactive writer), that the old bytes survive, that the appended bytes match
   the returned line number, checksum, author ID, date (allowing midnight
   rollover) and citation, and that the write ID appears in the session log.
4. **changed** searches for the new receipt from both readers. Both must return
   the new line ID, write ID, author, date, new checksum, resolved source, exact
   expected vault reach and no unexpected supersession, pointers or anchors.
   **repeat_changed** must give identical answers again. Logical `index/` size
   is measured after each phase outside timing (excluding transient `.tmp`
   files; includes runtime files such as `events-v1.rattle`).
5. **Untimed reader verification (before rebuild)** checks both readers for:
   - original observation search (`parcel*`) with only its note checksum
     updated and exact expected vault reach;
   - outgoing references (`links` with `direction: "out"`,
     `kind: ["relation"]`), requiring exact vault reach and both the original
     and appended citation edges with `from` location, `by` attribution and
     `text` matching the independently verified search hits, plus exact target
     source checksums;
   - full note `read`, requiring exact vault reach (`["team/dispatch"]`), exact
     text, checksum, no unexpected supersession or drift, and structured `lines`
     matching the verified search observations;
   - `status`, confirming `server.role == "reader"`, Alice's exact identity
     (`chain`, `principal`, `agent` and `author`), exact expected vault and
     write-vault reach, and zero `vault.skipped` / `defects` /
     `rejected_authors` (distinguishing missing or skipped data from a negative
     result), and comparing normalized status identically across both readers;
   - access boundary check using `person:bob` (not a member of `dispatch`),
     confirming Bob's exact identity and vault reach (`["org", "person/bob"]`),
     complete negative searches for both the original (`parcel*`) and appended
     (`receipt*`) tokens (`hits == []`, not partial/cut/unindexed/skipped), no
     `team/dispatch` in `vaults` or `write_vaults`, and `not_found`/`refused`
     errors on `links` and `read` whose code and path-normalized message match a
     non-existent control note in the same vault and disclose no checked fixture
     tokens, metadata, write IDs or source text.
6. **rebuild** closes all sessions, releases the lease, removes only the
   temporary root's `index/` and times `sync --no-fetch`, verifying the rebuilt
   `index/rattle-v1/vault/index` artifact exists and measuring `index/` size
   immediately after `sync` (before post-rebuild verification calls can write
   runtime files). The runner compares the target to its post-append bytes and
   verifies exact note and observation counts with no skips or
   defects, compares both a public filesystem metadata snapshot and the exact
   deterministic bytes of every non-edited Markdown file under `vaults/`
   (excluding `.exograph/`, catching even same-tick, same-length collateral
   edits), compares **both readers'** answers for `search` (old and new),
   `links` (references), `read` (checksums, text and structured observations)
   and normalized `status` identically against fresh calls on the clean
   rebuild, and re-runs the `person:bob` access-boundary check for both tokens
   after rebuild.

Each trial edits a distinct authored note; there must be at least twice as many
authored notes as trial pairs. Any failed check exits nonzero without emitting a
JSON report.

## Reading the JSON and schema conversion (v1 -> v2)

Reports carry `"schema_version": 2`. All v1 measurement fields are preserved at
the same paths:

- Top level: `revision`, `binary_sha256`, `machine`, `samples`, `cases`, plus v2
  additions `schema_version`, `starts`, and `counter_support`.
- Per case: `notes`, `sources`, `authored`, `persistent`, `fresh`, plus v2
  addition `start` (`"settled"` or `"immediate"`).
- Per phase (metrics kept strictly separate):
  - `n`: operation count.
  - `p50_ms`, `p95_ms`: nearest-rank elapsed wall-time percentiles in
    milliseconds (with fewer than 20 observations, `p95_ms` is the maximum).
  - `peak_rss_kib`: largest individual process high-water mark (`VmHWM` for a
    live server, GNU time `%M` for a one-shot command), or `null` if
    unsupported. Persistent values include earlier calls in the same process and
    cannot be summed for a concurrent peak.
  - `index_bytes`: largest sum of logical file sizes under `index/` for that
    phase.
  - `read_calls`, `read_bytes`: `{min, p50, max}` per-request deltas of Linux
    `/proc/<pid>/io` `syscr` and `rchar` when supported, or `null` when
    unsupported.
  - `unsupported_counters`: present whenever one or more counters are `null`,
    mapping each unsupported counter name to its reason string. Unsupported
    counters are never coerced to `0`, distinguishing missing data from a zero
    measurement or negative result.

**Converting a v1 report to v2:**

1. Set `schema_version = 2`.
2. Set `starts = ["unspecified"]` (v1 did not separate settled and immediate
   starts; its first trial ran immediately after seeding while later trials on
   the same root could age past the settle window) and add `start = "unspecified"`
   to each entry in `cases`.
3. Add `counter_support = null` (not recorded in v1).
4. On any v1 phase missing `read_calls` or `read_bytes` (all `fresh` phases and
   `persistent.rebuild`), set those keys to `null` and add
   `unsupported_counters` with the reason `"one-shot process exits before /proc/<pid>/io can be sampled"`.
5. Note on `index_bytes`: v1 measured `index/` once before each trial and reused
   that single value for all pre-rebuild phases, whereas v2 measures `index/`
   after each phase (and immediately after initial and rebuild `sync`).
   Historical per-phase `index_bytes` growth cannot be reconstructed from a v1
   report.

## Limitations

- **Do not infer wall-time savings from fewer reads.** Fewer `syscr` calls or
  `rchar` bytes do not automatically reduce wall time because sessions still
  walk the vaults, open each note to verify access and identity, reload logs and
  author records, and rebuild the in-memory index. Always inspect `p50_ms`,
  `p95_ms`, `read_calls`, `read_bytes` and `peak_rss_kib` separately.
- **OS cache and counter scope:** `/proc/<pid>/io` `syscr` and `rchar` count
  reads served from the OS page cache as well as stdin frames and EOF checks,
  and exclude metadata operations such as `stat` and `openat`. They do not
  measure physical disk I/O. One-shot commands (`fresh` and `rebuild`) exit
  before `/proc/<pid>/io` can be polled, so their I/O counters are always
  reported as unsupported (`null`).
- **Stored index**. After each sync the runner hashes the nonempty
  `index/rattle-v1/vault/index` file as opaque bytes and checks that it stayed
  unchanged through the reader comparisons. This catches truncation after
  sync. A corrupt index produced by sync itself could still pass if the
  readers silently rebuild in memory. Public MCP answers cannot establish
  which path the readers took. An index layout change may require updating
  the file and lease paths. The runner never reads `vault/stamp`.
- **Indexer lease:** The runner holds `flock` on `index/rattle-v1/sync.lock`
  during each trial to prevent background sync from rewriting the index mid-trial
  and checks `status.server.role == "reader"` via MCP. It does not read or parse
  any stamp bytes.
- **Immediate timing on very large vaults:** If seeding, initial sync and the
  first concurrent searches take longer than the 3-second settle window (for
  example at 100,000 notes or on slow storage), `--start immediate` fails its
  young-file check rather than silently reporting settled runs as immediate.
  Use `--start settled` for those sizes.
- **Workload scope:** Synthetic single-hit note searches on short Markdown files
  with warm OS caches, no code repositories, no network filesystems, no HTTP
  clients and no overlapping concurrent writes. Non-Linux hosts cannot verify
  `/proc/<pid>/io` counters.
