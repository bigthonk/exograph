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
keeps what was measured before it stopped. The JSON is written at the start and again
after each size, so a run that is killed still says what is missing. The exit code is 1 when a size that was asked
for fails.

## Result

Every answer was right at all three sizes, in both implementations: 680, 3,176 and
10,248 answers. The one changed repository made 3 anchors drift, whatever the size.

Release builds of commit `330651d46`, on 2026-12-23, on Linux x86-64 with 64 processors
that other work kept busy (load average 39 before the first run, 106 before the second),
with the roots on a memory file system. Sync and start times are the median of three with
the range, and the rebuild is a single one; the others are the median and the 95th
percentile of 60 calls (10 for the last row).

The original (`src/`):

| Repositories | 8 | 32 | 100 |
|---|---|---|---|
| Decisions | 5 | 29 | 97 |
| Text at the first heads, bytes | 53,900 | 217,542 | 681,426 |
| Mirrors, bytes | 88,676 | 350,862 | 1,094,083 |
| Index after the first sync, bytes | 1,761,280 | 6,729,728 | 20,799,488 |
| Index after the changes, bytes | 1,949,696 | 7,782,400 | 23,986,176 |
| Sync, first, s | 0.10 (0.09 to 0.10) | 0.36 (0.34 to 0.37) | 1.07 (1.05 to 1.07) |
| Sync, nothing changed, s | 0.03 (0.02 to 0.03) | 0.08 (0.08 to 0.08) | 0.25 (0.24 to 0.26) |
| Sync, one repository changed, s | 0.03 (0.03 to 0.04) | 0.10 (0.10 to 0.10) | 0.33 (0.30 to 0.35) |
| Sync, rebuild after the changes, s | 0.10 | 0.34 | 1.06 |
| New server to its first answer, ms | 19 (18 to 19) | 55 (54 to 60) | 162 (160 to 186) |
| Search: one decision, in the notes, ms | 1.1 / 1.9 | 0.9 / 1.3 | 1.4 / 3.2 |
| Search: one decision, in code and notes, ms | 3.7 / 5.2 | 8.1 / 9.9 | 122.8 / 144.9 |
| Search: a name in one repository, ms | 1.7 / 2.6 | 4.0 / 4.1 | 105.8 / 114.3 |
| Search: a name in every repository, first page, ms | 3.1 / 4.2 | 9.3 / 10.2 | 134.4 / 151.0 |
| Drift: how many anchors drifted (status), ms | 3.0 / 4.3 | 8.0 / 8.3 | 32.2 / 34.8 |
| Drift: a decision with drifted anchors (read), ms | 0.4 / 0.9 | 0.3 / 0.3 | 0.4 / 0.5 |
| Drift: any decision (read), ms | 0.4 / 0.6 | 0.3 / 0.3 | 0.4 / 0.5 |
| Drift: anchors into the changed repository (links), ms | 1.1 / 2.2 | 0.8 / 0.8 | 1.0 / 1.2 |
| Drift: anchors into every repository (links, all of them), ms | 5.7 / 7.5 | 20.8 / 21.5 | 101.4 / 118.0 |

The rewrite (`rattle/rust/`), on the same corpus:

| Repositories | 8 | 32 | 100 |
|---|---|---|---|
| Index after the first sync, bytes | 365,773 | 1,483,719 | 4,654,446 |
| Index after the changes, bytes | 394,853 | 1,512,799 | 4,683,526 |
| Sync, first, s | 0.03 (0.03 to 0.03) | 0.11 (0.10 to 0.11) | 0.33 (0.33 to 0.33) |
| Sync, nothing changed, s | 0.01 (0.01 to 0.01) | 0.02 (0.02 to 0.02) | 0.06 (0.06 to 0.06) |
| Sync, one repository changed, s | 0.01 (0.01 to 0.01) | 0.02 (0.02 to 0.02) | 0.06 (0.06 to 0.07) |
| Sync, rebuild after the changes, s | 0.03 | 0.11 | 0.30 |
| New server to its first answer, ms | 8 (8 to 8) | 35 (32 to 38) | 53 (52 to 60) |
| Search: one decision, in the notes, ms | 0.3 / 0.3 | 0.9 / 1.3 | 2.5 / 2.8 |
| Search: one decision, in code and notes, ms | 0.4 / 0.5 | 1.3 / 1.6 | 36.8 / 38.0 |
| Search: a name in one repository, ms | 0.2 / 0.3 | 0.4 / 0.5 | 32.5 / 33.9 |
| Search: a name in every repository, first page, ms | 0.5 / 0.5 | 1.4 / 1.5 | 34.9 / 37.2 |
| Drift: how many anchors drifted (status), ms | 0.4 / 0.6 | 1.8 / 2.2 | 12.3 / 13.5 |
| Drift: a decision with drifted anchors (read), ms | 0.2 / 0.2 | 0.4 / 0.5 | 1.1 / 1.2 |
| Drift: any decision (read), ms | 0.2 / 0.2 | 0.5 / 0.5 | 1.1 / 1.2 |
| Drift: anchors into the changed repository (links), ms | 0.4 / 0.5 | 0.9 / 1.0 | 2.1 / 2.3 |
| Drift: anchors into every repository (links, all of them), ms | 2.8 / 3.0 | 27.4 / 28.7 | 214.9 / 230.7 |

- **A search that covers code slows down sharply between 32 and 100 repositories**: 14 to
  27 times slower in the original and 25 to 83 times in the rewrite, for 3 times the
  repositories. Both keep at most 32 repositories open in a session (`MAX_OPEN` in
  `src/mcp/views.rs` and `rattle/rust/crates/exo_tools/src/store.rs`) and close the one
  used longest ago, so a search that visits more than 32 in order opens every one of them
  again each time. In a trial build of the rewrite with room for 128, the same three
  searches took 3.6, 1.0 and 3.1 ms at 100. The limit is there to save file descriptors,
  and this evaluation does not change it.
- **Syncing one changed repository costs little more than syncing none.** Most of an
  incremental sync is looking at the repositories that did not change.
- **Reading a decision, or asking about one repository, stays near a millisecond or two.**
  No single call lists the drifted anchors of all repositories: `status` counts them, and
  finding them without knowing what changed takes a `links` call for each repository.

**A disk changes the sync times.** The original waits for the disk at every repository. On
a disk that other work kept busy, its first sync of 8 repositories took 1.1 s instead of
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

Every question is asked after each of the three first syncs, between the first change and
its sync, after each of the three changes is synced, and after `index/` is deleted and
rebuilt:

- for each decision, a search over code and notes finds its note and line and nothing
  else; `read` gives its text, and each line with the state, basis and head of its
  anchors; and each anchor still opens the text it was pinned to;
- for each repository, the anchors into it with their drift, its package edges in both
  directions, where its functions and a constant are defined, and every line in any
  repository that calls its `quote_` function;
- `status`: the indexed heads, the numbers of notes and lines, and how many anchors drifted.

Locations are compared whole: repository or vault, path, commit or checksum, lines, symbol
and line id.

Callers in other repositories are found by a literal search. `symbol` answers callers
within one repository; between repositories there are package edges.

Every sync must also report exactly the repositories that moved. After the rebuild every
answer except `status`, which holds the time of indexing, must be the same JSON.

**The control** is the moment after the change and before the sync. The index is a commit
behind, so the answers must still be the old ones, and scoring them against the new head
must mark exactly the 21 questions that `corpus.AFFECTED` lists by hand. `run_test.py`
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
