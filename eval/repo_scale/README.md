# Is a decision that spans services still found when one repository changes?

An organisation of 8, 32 or 100 small repositories, and a note for each decision that
three of the services share. One repository changes. This checks that every decision is
still found, that the anchors into the change surface as drifted and no others do, and
measures what sync, search and finding the drift cost as the number of repositories
grows. No model, no network, no key.

```sh
cargo build --release --locked
python3 eval/repo_scale/run.py                                  # 8 repositories
python3 eval/repo_scale/run.py --sizes 8 32 100 --out report.json \
    --revision "$(git rev-parse --short HEAD)"                  # all three
python3 eval/repo_scale/run_test.py                             # checks the evaluation, no binary needed
```

It needs Python 3.9 or newer on Linux or macOS, and git 2.29 or newer. `--binary` takes
any build, such as the rewrite (`cargo build --release -p exograph` in `rattle/rust`).

**A size that was not run is reported.** 32 and 100 are optional. A run ends with a table
and a last line that name all three sizes, as `passed`, `failed` or `not run`, and between
them the reason for each of the last two. A profile that failed shows no figures in the
table. With `--out`, the JSON has the same, and what a failed profile measured before it
stopped. It is written at the start and again after each size, so it says what is missing
also when the run was killed, or could not start and printed no table. The exit code is 1
when a size that was asked for fails.

## Result

Every answer was right at all three sizes, in both implementations: 858, 4,026 and
13,002 answers. The one changed repository made 3 anchors drift, whatever the size.

Release builds of commit `330651d46`, on 2026-12-23, on Linux x86-64 with 64 processors
that other work kept busy (load average 36 before the first run, 38 before the second),
with the roots on a memory file system. Sync and start times are the median of three with
the range, and the rebuild is a single one; the others are the median and the 95th
percentile of 60 calls (10 for the last row).

The original (`src/`):

| Repositories | 8 | 32 | 100 |
|---|---|---|---|
| Decisions | 5 | 29 | 97 |
| Text at the first heads, bytes | 54,035 | 218,325 | 684,045 |
| Mirrors, bytes | 88,771 | 351,469 | 1,096,283 |
| Index after the first sync, bytes | 1,761,280 | 6,729,728 | 20,799,488 |
| Index after the changes, bytes | 2,154,496 | 8,470,528 | 24,223,744 |
| Sync, first, s | 0.09 (0.09 to 0.09) | 0.34 (0.33 to 0.35) | 1.09 (1.09 to 1.16) |
| Sync, nothing changed, s | 0.02 (0.02 to 0.03) | 0.08 (0.08 to 0.08) | 0.24 (0.24 to 0.24) |
| Sync, one repository changed, s | 0.03 (0.03 to 0.03) | 0.10 (0.10 to 0.10) | 0.30 (0.29 to 0.30) |
| Sync, rebuild after the changes, s | 0.09 | 0.33 | 1.06 |
| New server to its first answer, ms | 17 (17 to 17) | 64 (59 to 66) | 132 (131 to 139) |
| Search: one decision, in the notes, ms | 0.8 / 1.1 | 0.9 / 1.0 | 1.1 / 1.3 |
| Search: one decision, in code and notes, ms | 2.9 / 3.5 | 7.8 / 9.4 | 102.7 / 114.0 |
| Search: a name in one repository, ms | 1.4 / 1.5 | 3.9 / 4.0 | 91.8 / 96.5 |
| Search: a name in every repository, first page, ms | 2.5 / 2.8 | 8.3 / 8.8 | 117.8 / 122.8 |
| Drift: how many anchors drifted (status), ms | 2.2 / 2.5 | 7.8 / 8.1 | 34.5 / 44.1 |
| Drift: a decision with drifted anchors (read), ms | 0.3 / 0.4 | 0.3 / 0.3 | 0.5 / 1.0 |
| Drift: any decision (read), ms | 0.3 / 0.4 | 0.3 / 0.3 | 0.5 / 1.2 |
| Drift: anchors into the changed repository (links), ms | 0.7 / 0.9 | 0.8 / 0.8 | 1.0 / 1.6 |
| Drift: anchors into every repository (links, all of them), ms | 3.8 / 4.4 | 20.4 / 22.2 | 104.7 / 116.0 |

The rewrite (`rattle/rust/`), on the same corpus:

| Repositories | 8 | 32 | 100 |
|---|---|---|---|
| Index after the first sync, bytes | 369,786 | 1,506,810 | 4,732,570 |
| Index after the changes, bytes | 398,866 | 1,535,890 | 4,761,650 |
| Sync, first, s | 0.03 (0.03 to 0.03) | 0.10 (0.10 to 0.10) | 0.30 (0.30 to 0.31) |
| Sync, nothing changed, s | 0.01 (0.01 to 0.01) | 0.02 (0.02 to 0.02) | 0.06 (0.06 to 0.06) |
| Sync, one repository changed, s | 0.01 (0.01 to 0.01) | 0.02 (0.02 to 0.02) | 0.06 (0.06 to 0.06) |
| Sync, rebuild after the changes, s | 0.03 | 0.10 | 0.30 |
| New server to its first answer, ms | 6 (5 to 6) | 34 (30 to 35) | 58 (54 to 64) |
| Search: one decision, in the notes, ms | 0.2 / 0.3 | 0.8 / 0.8 | 2.2 / 2.2 |
| Search: one decision, in code and notes, ms | 0.3 / 0.4 | 1.1 / 1.2 | 31.0 / 32.1 |
| Search: a name in one repository, ms | 0.2 / 0.2 | 0.3 / 0.4 | 28.9 / 29.8 |
| Search: a name in every repository, first page, ms | 0.4 / 0.4 | 1.1 / 1.2 | 31.6 / 33.0 |
| Drift: how many anchors drifted (status), ms | 0.3 / 0.4 | 1.5 / 1.6 | 11.3 / 11.9 |
| Drift: a decision with drifted anchors (read), ms | 0.2 / 0.2 | 0.4 / 0.4 | 1.0 / 1.1 |
| Drift: any decision (read), ms | 0.1 / 0.2 | 0.4 / 0.4 | 1.1 / 1.1 |
| Drift: anchors into the changed repository (links), ms | 0.4 / 0.4 | 0.8 / 0.8 | 1.9 / 2.0 |
| Drift: anchors into every repository (links, all of them), ms | 2.3 / 2.4 | 24.0 / 25.3 | 198.3 / 200.8 |

- **A search that covers code slows down sharply between 32 and 100 repositories**: 13 to
  24 times slower in the original and 28 to 85 times in the rewrite, for 3 times the
  repositories. Both keep at most 32 repositories open in a session (`MAX_OPEN` in
  `src/mcp/views.rs` and `rattle/rust/crates/exo_tools/src/store.rs`) and close the one
  used longest ago, so a search that visits more than 32 in order opens every one of them
  again each time. In a trial build of the rewrite with room for 128, the same three
  searches took 3.2, 0.9 and 3.0 ms at 100. The limit is there to save file descriptors,
  and this evaluation does not change it.
- **Syncing one changed repository costs little more than syncing none.** Most of an
  incremental sync is looking at the repositories that did not change.
- **Reading a decision, or asking about one repository, stays near a millisecond or two.**
  No single call lists the drifted anchors of all repositories: `status` counts them, and
  finding them without knowing what changed takes a `links` call for each repository.

**A disk changes the sync times.** The original waits for the disk at every repository. On
a disk that other work kept busy, its first sync of 8 repositories took 0.7 s instead of
0.1. The roots go where `TMPDIR` says; the tables are from `TMPDIR=/dev/shm`.

## The organisation

`corpus.py` generates it, and works out every right answer from the text it generated.

- **Repositories.** Each has 10 commits and 12 files of invented Rust, about 7 KB. Service
  `svc-007` defines `quote_007`, `legacy_007` and constants of its own, and `settle`, a
  name they all have. It requires the packages of up to three services before it and calls
  their `quote_` functions. The code is there to be indexed and is never compiled.
- **Stable commits.** Names, dates and texts are fixed, and a service depends only on
  earlier ones, so the 8 repositories are the first 8 of the 32 and of the 100, with the
  same commit ids. `corpus.DIGESTS` and `corpus.CHANGED_HEADS` pin them, and a run on
  other commits fails.
- **Pre-seeded mirrors.** The commits are written straight into `mirrors/` and indexed with
  `sync --no-fetch`. Cloning and fetching are not measured. The addresses in the config
  end in `.invalid` and cannot be reached.
- **Decisions.** Each service from `svc-003` on has a note in the vault `org`, with five
  anchors in three services, pinned to the first heads. The README of that service names the
  decision too, so a search for it has hits in both code and notes.

`svc-003` is the one that changes, in three commits:

| Anchor into `svc-003` | What the change does | Expected drift |
|---|---|---|
| `src/api.rs#quote_003` | the function's body changes | `changed` |
| `src/limits.rs#L3-L4` | a value on the lines changes | `changed` |
| `src/legacy.rs#legacy_003` | the file is removed | `gone` |
| `src/api.rs#settle` | the function moves down, its text stays | `none` |
| `Cargo.toml` | nothing | `none` |

## What is checked

Every question is asked after each sync: the three first ones, the three that find nothing
changed, the three that follow a change, and the rebuild. It is asked once more between the
first change and its sync.

- for each decision, a search over code and notes finds its note, its line and the README
  that names it, and nothing else; `read` gives its text, and each line with the state, basis and head of its
  anchors; and each anchor still opens the text it was pinned to;
- for each repository, the anchors into it with their drift, its package edges in both
  directions, where its functions are defined, and every line in any repository that calls
  its `quote_` function;
- over all repositories, a listing of a function and of a constant that each of them has;
- `status`: the indexed heads, the numbers of notes and lines, and how many anchors drifted.

Locations are compared whole: repository or vault, path, commit or checksum, lines, symbol
and line id, with the scope of a hit and the kind of a link. A list must keep the contract's order across its pages, and a search that says
it left something out fails.

Callers in other repositories are found by a literal search. `symbol` answers callers
within one repository; between repositories there are package edges.

Every sync must also report exactly the repositories that moved. After the rebuild every
answer except `status`, which holds the time of indexing, must be the same JSON.

**The control** is the moment after the change and before the sync. The index is a commit
behind, so the answers must still be the old ones, and scoring them against the new head
must mark exactly the 22 questions that `corpus.AFFECTED` lists by hand. `run_test.py`
checks `corpus.py` against git itself, and that one wrong or missing answer to any question
fails the run.

## What is measured, and what is not

- The answer to a timed call is checked too, outside the time: a fast wrong one fails the
  run.
- Search, drift and start times are taken by one MCP client over stdio, after the third
  change. The evaluation holds the indexer lease meanwhile, so the server only reads: it
  neither polls the remotes nor indexes while its calls are timed.
- Index bytes leave out SQLite's `-wal` and `-shm` files, whose size depends on which
  process closed last.
- No time is judged. The figures describe one machine and very small repositories, and say
  nothing about large ones, long histories, many clients or many notes
  (`docs/EVAL.md` has eight real repositories).

## Which decisions need review after a shared correction?

After the scale run, use the same binary for the impact question. This companion
builds fresh copies of the same mirrors in a temporary home. It needs no saved root.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 -B eval/repo_scale/impact.py --binary rattle/rust/target/debug/exograph --sizes 8 32
python3 -B eval/repo_scale/impact_test.py
```

The default size is 8. Add 100 to `--sizes` for the larger run. Each successful size
prints one JSON line for `person:alex`. A failed check exits nonzero. A size without
a line has no verified result.

The first correction changes `quote_003`. Start at its repository and ask `links`
for incoming `package` and `anchor` edges together, one hop at a time. Check the
changed quote anchor against the corrected head. Visit each consumer once, in
breadth-first order, even if another path or a cycle leads back to it. In this
fixture a service's rounding decision cites its own quote function. Use that
anchor to identify the note by vault and path. A citation to a limit or to
`settle` alone doesn't qualify. Hop zero includes the corrected service itself.

The independent check starts with `corpus.depends_on` and repeatedly adds services
that require an affected package. It checks the incoming edges, visible decisions
and shortest hop counts. This variant adds three controls to the original corpus.

- The manifest of 4 also requires 5, which already requires 4. Service 5 is two
  hops from the correction. The direct check misses it.
- Service 2 consumes earlier packages. Its readable decision must stay out.
- Service 6's decision lives in Sam's private vault. The owner must find it, and
  Alex's report must be identical when the note is absent. Both readers must get
  their own results again after deleting and rebuilding the index. Vault access
  governs decisions. All configured repositories remain visible to both callers.

Each of `direct`, `limited` and `walk` reports candidates with hop counts, calls,
budget, missed and spurious counts, and coverage (fraction of expected visible
decisions found). Each page of up to six links costs one tool call. Setup, sync,
the unrelated note check and independent replays are outside each walk's budget.
The direct control stops at one hop (`depth`), the short run after two calls
(`budget`). Both are incomplete even if a partial list happens to cover every
expected note. The full run must empty the queue (`frontier_empty`) within 200
calls and agree exactly with the independent check. Missing correction evidence,
tool errors and partial answers fail the run. An empty page for a leaf can be valid.

These are review candidates for a fixed synthetic graph. Package dependencies
approximate impact. They cannot show that a decision changed, that a fix shipped,
or that every real caller or private decision was found. No notes are updated.
