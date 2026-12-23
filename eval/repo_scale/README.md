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

**A size that was not run is reported.** 32 and 100 are optional. The table, the JSON and
the last line always name all three sizes, as `passed`, `failed` or `not run`, each of the
last two with its reason. A profile that failed shows no figures in the table; the JSON
keeps what was measured before it stopped. The exit code is 1 when a size that was asked
for fails.

## Result

Every answer was right at all three sizes, in both implementations: 296, 1,400 and 4,528
answers. The one changed repository made 3 anchors drift, whatever the size.

Release builds of commit `17560a35c`, on 2026-12-23, on Linux x86-64 with 64 processors
that other work kept busy (load average 147 before the first run, 89 before the second),
with the roots on a memory file system. Sync and start times are the median of three with
the range; the others are the median and the 95th percentile of 60 calls (10 for the last
row).

The original (`src/`):

| Repositories | 8 | 32 | 100 |
|---|---|---|---|
| Decisions | 5 | 29 | 97 |
| Text at the first heads, bytes | 53,810 | 217,092 | 679,956 |
| Mirrors, bytes | 88,648 | 350,693 | 1,093,610 |
| Index after the first sync, bytes | 1,761,280 | 6,729,728 | 20,799,488 |
| Index after the changes, bytes | 1,798,144 | 7,393,280 | 23,007,232 |
| Sync, from nothing, s | 0.10 (0.09 to 0.10) | 0.34 (0.34 to 0.35) | 1.07 (1.06 to 1.07) |
| Sync, nothing changed, s | 0.03 (0.03 to 0.03) | 0.08 (0.08 to 0.08) | 0.26 (0.24 to 0.26) |
| Sync, one repository changed, s | 0.04 (0.03 to 0.04) | 0.10 (0.10 to 0.10) | 0.30 (0.30 to 0.30) |
| New server to its first answer, ms | 20 (19 to 20) | 62 (60 to 67) | 132 (131 to 134) |
| Search: one decision, in the notes, ms | 1.0 / 1.6 | 1.0 / 1.5 | 1.1 / 1.2 |
| Search: one decision, in code and notes, ms | 3.2 / 4.5 | 8.2 / 9.9 | 107.3 / 115.3 |
| Search: a name in one repository, ms | 1.6 / 2.3 | 4.4 / 5.6 | 92.4 / 95.4 |
| Search: a name in every repository, first page, ms | 3.3 / 4.4 | 10.5 / 12.5 | 117.0 / 124.7 |
| Drift: how many anchors drifted (status), ms | 2.7 / 4.0 | 8.3 / 9.4 | 32.6 / 34.5 |
| Drift: one decision with its drift (read), ms | 0.4 / 0.7 | 0.4 / 0.6 | 0.4 / 0.6 |
| Drift: anchors into the changed repository (links), ms | 0.9 / 1.3 | 0.9 / 1.4 | 1.1 / 1.6 |
| Drift: anchors into every repository (links, all of them), ms | 5.9 / 9.0 | 27.0 / 32.2 | 110.0 / 121.3 |

The rewrite (`rattle/rust/`), on the same corpus:

| Repositories | 8 | 32 | 100 |
|---|---|---|---|
| Index after the first sync, bytes | 364,505 | 1,478,134 | 4,638,378 |
| Index after the changes, bytes | 392,696 | 1,506,325 | 4,666,569 |
| Sync, from nothing, s | 0.03 (0.03 to 0.03) | 0.10 (0.10 to 0.10) | 0.29 (0.29 to 0.30) |
| Sync, nothing changed, s | 0.01 (0.01 to 0.01) | 0.02 (0.02 to 0.02) | 0.05 (0.05 to 0.06) |
| Sync, one repository changed, s | 0.01 (0.01 to 0.01) | 0.02 (0.02 to 0.02) | 0.06 (0.05 to 0.06) |
| New server to its first answer, ms | 6 (6 to 6) | 26 (24 to 28) | 57 (53 to 81) |
| Search: one decision, in the notes, ms | 0.2 / 0.3 | 0.8 / 0.8 | 2.2 / 2.2 |
| Search: one decision, in code and notes, ms | 0.3 / 0.5 | 1.1 / 1.2 | 30.0 / 32.5 |
| Search: a name in one repository, ms | 0.2 / 0.2 | 0.4 / 0.5 | 28.1 / 29.4 |
| Search: a name in every repository, first page, ms | 0.5 / 0.6 | 0.9 / 1.1 | 30.1 / 31.5 |
| Drift: how many anchors drifted (status), ms | 0.4 / 0.4 | 1.5 / 1.6 | 10.8 / 11.0 |
| Drift: one decision with its drift (read), ms | 0.2 / 0.2 | 0.4 / 0.5 | 1.0 / 1.1 |
| Drift: anchors into the changed repository (links), ms | 0.4 / 0.5 | 0.8 / 0.9 | 2.0 / 2.0 |
| Drift: anchors into every repository (links, all of them), ms | 2.5 / 4.0 | 23.7 / 23.9 | 202.0 / 207.6 |

- **Searching all code slows down sharply between 32 and 100 repositories**: 11 to 21
  times slower in the original and 27 to 70 times in the rewrite, for 3 times the
  repositories. Both keep at most 32 repositories open in a session (`MAX_OPEN` in
  `src/mcp/views.rs` and `rattle/rust/crates/exo_tools/src/store.rs`) and close the one
  used longest ago, so a search that visits more than 32 in order opens every one of them
  again each time. In a trial build of the rewrite with room for 128, the same three
  searches took 3.1, 0.9 and 2.2 ms at 100. The limit is there to save file descriptors,
  and this evaluation does not change it.
- **Syncing one changed repository costs little more than syncing none.** Most of an
  incremental sync is looking at the repositories that did not change.
- **Reading a decision, or asking about one repository, stays near a millisecond or two.**
  No single call lists the drifted anchors of all repositories: `status` counts them, and
  finding them without knowing what changed takes a `links` call for each repository.

**A disk changes the sync times.** The original waits for the disk at every repository. On
a disk that other work kept busy, its first sync of 8 repositories took 1.8 s instead of
0.1. The roots go where `TMPDIR` says; the tables are from `TMPDIR=/dev/shm`.

## The organisation

`corpus.py` generates it, and works out every right answer from the text it generated.

- **Repositories.** Each has 10 commits and 12 files of invented Rust, about 7 KB. Service
  `svc-007` defines `quote_007`, `legacy_007` and constants of its own, and `settle`, a
  name they all have. It requires the packages of up to three services before it and calls
  their `quote_` functions.
- **Stable commits.** Names, dates and texts are fixed, and a service depends only on
  earlier ones, so the 8 repositories are the first 8 of the 32 and of the 100, with the
  same commit ids. `corpus.DIGESTS` pins them, and a run on other commits fails.
- **Pre-seeded mirrors.** The commits are written straight into `mirrors/` and indexed with
  `sync --no-fetch`. Cloning and fetching are not measured. The addresses in the config
  end in `.invalid` and cannot be reached.
- **Decisions.** Each service from `svc-003` on has a note in the vault `org`, with five
  anchors in three services, pinned to the first heads.

`svc-003` is the one that changes, in three commits:

| Anchor into `svc-003` | What the change does | Expected drift |
|---|---|---|
| `src/api.rs#quote_003` | the function's body changes | `changed` |
| `src/limits.rs#L3-L4` | a value on the lines changes | `changed` |
| `src/legacy.rs#legacy_003` | the file is removed | `gone` |
| `src/api.rs#settle` | the function moves down, its text stays | `none` |
| `Cargo.toml` | nothing | `none` |

## What is checked

Every question is asked before the change, before the sync that follows it, after the last
change is synced, and after `index/` is deleted and rebuilt:

- for each decision, a search over code and notes finds its note and line and no other
  note; `read` gives its text, and the state, basis and head of all five anchors; and each
  anchor still opens the text it was pinned to;
- for each repository, the anchors into it with their drift, its package edges in both
  directions, where its functions are defined, and every line in any repository that calls
  its `quote_` function, all with the commit they were read at;
- `status`: the indexed heads, the numbers of notes and lines, and how many anchors drifted.

Callers in other repositories are found by a literal search. `symbol` answers callers
within one repository; between repositories there are package edges.

Every sync must also report exactly the repositories that moved. After the rebuild every
answer except `status`, which holds the time of indexing, must be the same byte for byte.

**The control** is the moment after the change and before the sync. The index is a commit
behind, so the answers must still be the old ones, and scoring them against the new head
must mark exactly the 19 the change makes wrong. `run_test.py` checks `corpus.py` against
git itself, and that one wrong or missing answer to any question fails the run.

## What is measured, and what is not

- Search, drift and start times are taken by one MCP client over stdio, after the third
  change. The evaluation holds the indexer lease meanwhile, so the server only reads: it
  neither polls the remotes nor indexes while its calls are timed.
- Index bytes leave out SQLite's `-wal` and `-shm` files, whose size depends on which
  process closed last.
- No time is judged. The figures describe one machine and very small repositories, and say
  nothing about large ones, long histories, many clients or many notes
  (`docs/EVAL.md` has eight real repositories).
