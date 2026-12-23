# Which memory checks have run on the portable binary?

Can one named build read a source at its pin, retain an attributed write across
an index rebuild and answer the published access questions? The weekly
[evaluation](../../docs/EVAL.md) builds the original by default. Its scores
alone cannot answer this question.

## Run the checks offline

Use Python 3.9+ (standard library), Git 2.28+ and a trusted local build.
To build on x86_64 Linux from a clean checkout, run the following at the
repository root. Building may download crates.

```sh
revision=$(git rev-parse HEAD)
CARGO_TARGET_DIR="$PWD/target" cargo build --manifest-path rattle/rust/Cargo.toml \
  --release --locked --target x86_64-unknown-linux-gnu -p exograph
bin=target/x86_64-unknown-linux-gnu/release/exograph
```

For an existing binary, set `bin` to its path and `revision` to **the commit
it was built from**. The evaluation checkout can be newer. Run from the
checkout that contains this runner.

```sh
mkdir -p target
python3 eval/rewrite/run.py --binary "$bin" --revision "$revision" > target/rewrite.json
python3 eval/rewrite/run_test.py --binary "$bin"  # add --original PATH for a negative control
python3 eval/rewrite/run_test.py                  # runner checks alone
```

The JSON report includes the resolved path, version, SHA-256, platform and
source revision **as supplied**. The binary does not attest its Git revision.
The runner records the evaluation checkout's HEAD separately when available,
along with hashes of the file fixtures and tool contract.
Keep reports local or redact absolute paths before sharing. A class marked
`pass` met its own expectations. A `skip` gives the reason. An `error` makes
the command exit nonzero. The script writes no scores to the comparison tree.

Every run uses new temporary roots, a private home and local fixtures. A
Python audit hook checks subprocess launches by the evaluation scripts.
Only Git and the selected absolute executable are allowed. A script that
uses its default instead, or never launches the selected binary, fails.
In the local session the runner checks for the rewrite's
`index/rattle-v1/vault/index` after sync and rebuild because the original
can print the same version. This guards
against harness mistakes. It cannot inspect what an executable or wrapper
does internally. Pass the binary itself.

## Measured on Linux x86_64

Measured on 2026-12-23 with Python 3.12.3 and Git 2.43.0. Portable release
build of `17560a35cbb21d2a6066e60c64f08545851f4f74`,
`exograph 0.1.0`, at `target/x86_64-unknown-linux-gnu/release/exograph`
with SHA-256 `798fa8043d87f59670a0c7e25bb5e631b6434fc0af2baadfa6190436a93f2594`.
For this measurement the binary had already been built. We ran
`python3 eval/rewrite/run.py --binary "$bin" --revision "$(git rev-parse 17560a35c)"`.

| Check | Result |
|---|---|
| Source read | All 674 bytes of the [export review](../context_cost/fixture/vaults/org/sources/export-review-2026-12-08.md) matched. The synthetic timer read at its first commit matched Git (12 minutes, head 15). |
| Write | One line read back with matching checksum, line ID and write ID. Author and write log checked. The existing `session.KNOWN` exception for `note_append.vault` occurred once. |
| Rebuild | Five identical answers after deleting the index and running offline sync. Three reads, a search for the write and its evidence links. |
| [Current answers](../current/README.md) | Exact citations for 4/14 first hits, 10/14 dated searches and 14/14 traversals. Same after rebuild. |
| [Time axes](../time_axes/README.md) | The 10 answerable cases matched across four phases. Both write-time questions remain unsupported. |
| Set 2 seed | 529 events written from the committed synthetic organisation. |
| Set 2 access | Person 12/12, autonomous 12/12, delegated 12/12. |
| Set 2 attribution | Chain 10/10, owner 8/8. |

These are direct tool checks. The other 145 set-2 questions are skipped.
There is no new agent accuracy or token result.

Separate probes of `handoff` (seed 409), `context_cost` and `paraphrase`
completed on this build. The `restore` drill stopped at the initial clone
because this build cannot fetch a local path. The runner does not score
these four standalone drills.

## What the existing scripts assume

- [setup_root.py](../setup_root.py), [session.py](../session.py) and
  [oracle.py](../oracle.py) default to `target/release/exograph`. Each takes
  `--binary`. They use mirrors, vaults, Git and MCP, with no SQLite queries.
  The local session uses the existing caller, contract checks, author and log
  checks, Git oracle and `session.py --replay`. It makes a two-commit Git
  mirror first because this build cannot fetch a local path.
- Full tier 1 needs all eight public mirrors with history, including the old
  commits in `setup_root.CORPUS`. Pin and record every head, allow disk and
  time for indexing and keep the heads fixed while serving. `--mirrors`
  avoids setup downloads, but a server can still poll configured HTTPS
  remotes. The full session expects specific symbols and the oracle expects
  enough files to sample. This runner skips that corpus.
- [seed.py](../compare/seed.py) is baseline-only since schema 1 was withdrawn.
  [seed2.py](../compare/seed2.py) accepts `--exograph` and `--v2`.
  We call its Exograph seeder with an empty code corpus and pass the binary
  positionally to [access2.py](../compare/access2.py). Neither reads SQLite.
  Larger runs need the checkouts at the heads in the question file and a
  supported mirror setup for the seeder's `file://` URLs. Set 3 also uses
  changing rosters and `--v3`.
- [measure.py](../measure.py) sizes reads the original SQLite shards and
  catalog. [import_plan.py](../import_plan.py) also queries that catalog.
  Neither runs here. [compare/run.py](../compare/run.py) defaults to the
  original executable and calls a paid model. The published results and
  [compatibility fixtures](../../fixtures/compat/README.md) stay separate.
