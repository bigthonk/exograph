# Which decisions survived the hall correction?

**Question `hall-before-v1`.** Can a second authorized client recover the
decisions visible just before a correction, after another edit and an index
rebuild? Can it tell which decisions a reviewer explicitly judged?

## Run from the repository root

Python 3.9+, standard library only. No key, network or model. The first
command checks the positive example and every deliberate failure in a
temporary home. The second grades a supplied JSON artifact.

```sh
python3 eval/revision_cases/run.py
python3 eval/revision_cases/check.py eval/revision_cases/passing.json
```

Both should exit 0. To reproduce individual failures (each check exits 1)
use a disposable directory. Run `python3 eval/revision_cases/run.py --help`
for the full list of mutations.

```sh
work=$(mktemp -d)
for name in post-change later-edit denied-hop missing-page inspection-verdict
do
  python3 eval/revision_cases/run.py --emit "$name" > "$work/$name.json"
  python3 eval/revision_cases/check.py "$work/$name.json"
done
```

The [runner](run.py) pins the full input by SHA-256 over sorted, compact
JSON so a changed scenario cannot pass against an unchanged example.
The [oracle](check.py) fixes the answers by hand. It reads neither the
write script nor the example to decide what is correct. It checks the closed
v1 shape, exact types, ordered pages, paths and review records. It rejects
duplicate keys and reports the first mismatch without echoing supplied values.
This is a single-case oracle for normalized test data. It cannot authenticate
a producer or validate the producer's mapping from private IDs.

## Live capture

Run the [portable service capture](../../docs/guides/revision-cases.md)
part of `hall-before-v1` in an isolated home with loopback HTTP and stdio.

```sh
cargo test --manifest-path rattle/rust/Cargo.toml --locked -p exograph --test revision_cases
cargo build --manifest-path rattle/rust/Cargo.toml --locked --release -p exograph
python3 eval/revision_cases/capture.py --binary rattle/rust/target/release/exograph --measure 30
python3 eval/revision_cases/capture.py --binary rattle/rust/target/release/exograph --limits
```

[The check](capture.py) reads the private capture files as a test operator.
It checks the actual scoped graph, revisions, dates and evidence across two
commits and an index rebuild. It also exercises competing writers, duplicate
occurrences, retries, scan limits, gaps and the on-disk states on either
side of the note rename. On a non-root account the test also makes a note
unreadable, then forces a write to fail between logging and note replacement.
The measurement accepts 1 through 126 calls.
It times corrections and ordinary stdio appends on a growing hall fixture,
excluding process startup, and sums retained file lengths immediately after
the corrections. At 126 calls it probes one more correction at capacity.
Five subsequent syncs include startup and index maintenance. The separate `--limits` run exercises the event, parsing, batch size and retained byte
limits with larger synthetic notes. It checks recovery with the journal
at and over both scan limits.

## Live case reader

Run the [authorized paginated case reader](../../docs/guides/revision-cases.md#read-captured-cases)
for `hall-before-v1` against a real `exograph serve --http --ui` instance
before and after the backdated later edit, server restart and index rebuild.

```sh
cargo test --manifest-path rattle/rust/Cargo.toml --locked -p exograph --test revision_cases
python3 eval/revision_cases/read.py --binary rattle/rust/target/debug/exograph
```

[The reader check](read.py) compares a fresh authorized client against the
original client, normalizes the paginated service responses through
[the hand-written oracle](check.py), validates responses against
[the cases-v1 schema](../../docs/contract/cases-v1.json), verifies that the
v2 MCP tool list (`tools/list`) stays unchanged,
and tests unauthorized denials, cross-identity cursor replay, mid-page policy,
team-vault and credential revocation, cycles, duplicated origins, distinct edge
kinds, incomplete captures, missing pins, damaged manifests and expiry.
The [review check](../../docs/guides/revision-cases.md#review-a-decision) in
the same script reads an empty history after inspecting Tickets. It submits
the two explicit judgments, checks their server-issued identities and times,
and uses actual records in the oracle on both sides of restart and index
deletion. It also tests disagreement, concurrent amendment retries, proof,
revocation, lost evidence, a stale candidate, damaged history and cleanup.
Run it against the reader-only service at the merge of #1077 to see it fail
at the first history lookup (expected 200, got 404).

For the expiry step the check holds the indexer lease of the portable build
(`index/rattle-v1/sync.lock`) and requires `status` to report the server as a
`reader`. A reader runs no maintenance, so the expired pins are still in the
store when the case is looked up, and the `410` is the reader's own answer.

## Live baseline on main

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 eval/revision_cases/probe.py --binary rattle/rust/target/debug/exograph
```

Expected **exit 1** ending in `FAIL Seating checksum after rebuild matches seats-2,
expected seats-1`. A setup error or traceback does not count. This explicit
probe is outside default CI. It starts fresh stdio sessions in a temporary
home and root. Bea verifies the pre-change paths, opens Tickets after the
correction and checks both resolved supersessions after the later edit and
index rebuild. At both boundaries a separate fixture check confirms Cora
can read and find the garage twin, while neither case participant can.
The mentions still exist after rebuild, now with the newer note checksums.
Lunch's served evidence keeps the original checksum. The old Seating line
is still there. Its note
revision and validity have changed. A v2 note read rejects `as_of` and a
current read gives the newer checksum. [Effective dates](../time_axes/README.md)
cannot select a commit boundary. The eight tools expose no durable case
reader or explicit case verdict operation. The probe omits those two verdict
writes. It measures the v2 fallback, with no claim about hosted operation.

## Replay the fixture against a service

Use [hall.json](hall.json) for input and the [internal v1 record](../../docs/decisions/2026-12-27-replayable-corrections.md)
for semantics. [passing.json](passing.json) is an invented successful response.
Only the input contains synthetic note text.

1. In a disposable project enable collection for `org` after seeding Plan
   and the other Capacity. Alex and Bea can read `org`. Alex writes and Bea
   has case read and review permission. Neither can read `team/garage`, where
   the same title and filename concern parking. See `seed` and `append` in
   [probe.py](probe.py) for the v2 setup. Use fresh sessions per append,
   stated provenance, source Plan and default observation date 2026-06-01.
2. Append `before` in order. Read Capacity in the Lunch session only.
   Append `correction` as a resolved pointer to the first Capacity line.
   Capacity is a derived fact because a raw file under `sources/` cannot
   take a superseding line. Seating mentions the whole note. Plan is the
   common citation and lies outside the incoming paths to Capacity.
3. As Bea inspect Tickets and explicitly submit only the two `reviews`.
   Read the case. Then Alex supersedes Seating with the backdated `later`
   edit. Restart, rebuild the index and retrieve the case as a fresh Bea client,
   following every cursor with page size one. Supply `inspected` from the
   harness record of what Bea opened, separately from service verdicts.
   Compare again with the first read before the edit.

| Pre-change decision | Path towards Capacity | Explicit outcome |
| --- | --- | --- |
| Seating | mentions Capacity | revise, supported by the correction |
| Tickets | mentions Seating, which mentions Capacity | unknown, opened only |
| Lunch | served Capacity | retain, soup is unaffected |
| Music | none | unknown, unlinked control |

For integration, normalize actual responses into the envelope shown in
`passing.json` and run `python3 eval/revision_cases/check.py "$artifact"`.
Bind aliases once from the fixture writes, including the exact vault, note
checksum and occurrence. Map `id` to the written line, `capacity-note-1` and
`seating-note-1` to the containing pre-write note versions and `plan-1` to
the seeded source. Bind `e1` to the correction and number commits from the
first append. The integers 5 and 6 are local aliases for verified scoped
order handles. Never export global sequence numbers. Use the `recorded_at`
UTC instants in `passing.json` for the correction and reviews or translate
verified server timestamps to those instants preserving event
order. Map review IDs and cursors one-to-one in issuance order. Verify scope,
reader, event and boundary on every page before factoring them out. Keep
candidate order by original append, path order from decision to source,
and review order by recording time. Reject unknown references, extra fields
and broken chains before normalization. Never fill gaps from the example,
discard unexpected pages or use the current files to identify an old revision.

Capture, reading, review and replay export belong to
[#1076](https://github.com/bigthonk/exograph/issues/1076),
[#1077](https://github.com/bigthonk/exograph/issues/1077),
[#1078](https://github.com/bigthonk/exograph/issues/1078) and
[#1080](https://github.com/bigthonk/exograph/issues/1080)
([replay export and offline benchmark](replay/README.md)).
The [impact example](../impact/README.md) tests reachability alone.
