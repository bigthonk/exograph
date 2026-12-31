# Evaluation

**Status: a start, not the Session 2 deliverable.** `KICKOFF.md` asks for a corpus of 20 to
50 repositories, four tiers and a baseline agent, approved at a gate. This is tier 1 only,
on eight repositories, built in the unattended run in which the gates were waived. The
corpus was not approved by the owner.

## What tier 1 checks

Tier 1 is oracle checks with no LLM: the release binary is asked over MCP stdio, and each
answer is compared with something that does not use the index. Scoring is exact match per
question; where lists differ the overlap is printed, and no mismatch is dropped.

| Check | Question asked of exograph | Oracle |
|---|---|---|
| `search` | 52 generated queries per repository (30 literal tokens and phrases, 3 two-character literals, 2 with no match, 13 regular expressions, 4 two-word queries), paged to the end | A scan in Python of every file at the head, read with `git cat-file`: same rules for what is text (2 MiB, NUL in the first 8000 bytes, UTF-8) and for lines. Case-sensitive literals are also compared with `git grep -n -I -F` |
| `log` | `history {op: log, path}` for 22 paths per repository (13 files, 5 directories, 4 paths that no longer exist), paged to the end, twice: with the default, which for a path is `first_parent: false` (contract 7.8 row 57), and with `first_parent: true` | Default: every commit with one parent or none that changed the path and every merge whose path differs from every parent, worked out from `git log --format='%H %ct %P'` and `git diff-tree -m`, by committer time descending and then commit id (contract 3.2). `first_parent: true`: `git log --first-parent --format=%H -- <path>`. Both as ordered lists |
| `blame` | `history {op: blame, path}` for 8 files per repository, paged to the end | `git blame --porcelain`, line by line |
| `links` | `links {repo, kind: [package]}` in both directions for every repository | The manifests (`Cargo.toml`, `go.mod`, `package.json`, `pom.xml`, `pyproject.toml`), read by a second, simpler reader in `eval/oracle.py` |
| `more` | Smaller samples of what the four above leave out: the text of a hit, the `path` filter and per-path counts, `search` in the tree of a commit from before 2023, `read` of whole files page by page, `log` in a date range and over every non-merge commit, `activity` by month, `pickaxe` with and without a path, the files of a commit, the children of `map` | The same scan, `git cat-file`, `git log`, `git log -G`, `git diff-tree`, `git ls-tree` |

Every answer of the oracle run is also checked against the response shapes of the
contract (`eval/mcp.py`, below). `eval/oracle.py` ends with one line, `PASS` or `FAIL`,
and exits 1 when any answer is a mismatch or breaks a shape.

Three places where git's own semantics differ from exograph's. Blame and pickaxe are
scored separately and not counted as exact; log is scored against the tool's own
definition:

- **Log by path.** Plain `git log -- <path>` simplifies history: where a merge has the
  path as one parent had it, git follows that parent only and never lists the commits
  of the other side. `first_parent: false` is worded in `docs/contract/tools-v2.json`
  as every non-merge commit the head reaches, so it lists those commits too. The oracle
  is that wording, worked out with `git diff-tree`; its commits other than merges must
  also be exactly those of `git log --full-history --no-merges -- <path>`. Plain `git
  log -- <path>` is compared as a set and reported, not scored, except that every
  commit it lists must be in the answer.
- **Blame.** `git blame` follows a file across renames; exograph does not (contract 6.4:
  a rename is a delete and an add). The two also diff with different algorithms, so
  repeated lines (a closing brace, a blank line, `/**`) can be credited to different
  commits. A line on which they disagree is counted as *explained* only when git itself
  shows that the commit exograph names added a line with exactly that text at that path
  (`git diff-tree -p --no-renames`). Anything else is a mismatch. A span that the
  blame's limit on work cut (`cut: true`, contract 7.8 row 94) names the commit the
  blame stopped at; a line of it is explained only when the file as that commit has it
  holds a line with exactly that text. The sample is files of 20 to 3,000 lines and no
  sampled file has such a span; "Found and not fixed" has a file that does.
- **Pickaxe.** `git log -G` detects renames by default and, in git 2.39, diffs with its
  default algorithm whatever `--diff-algorithm` says. The oracle runs it with
  `--no-renames`. A commit that only one side lists is *explained* only when git's own
  histogram patch of that commit settles it exograph's way.

`eval/session.py` is not an oracle check. It is one MCP session across the eight tools,
as an assistant would make them ("where is X defined and who calls it", "what changed
under this path last quarter", "which repositories depend on package P", "which notes
cite this file and have they drifted"), ending in writes through `note_append`: 81
calls. It exits 1 on any problem.

- It compares the answer of `tools/list` with the contract's tool file
  (`docs/contract/tools-v2.json`), served as contract 3.1 says.
- Every answer is checked against the response shapes of contract version 2 by
  `eval/mcp.py`, a hand transcription of the `ts` block of `docs/CONTRACT.md` 3.2, the
  changes of 7.6, the error table of 3.3 and the rows of 7.8 that add a field. The
  contract is the authority, not the binary. The checker refuses in both directions: a
  field the contract does not list, a required field that is missing, a field on the
  wrong kind of item, a detailed field in a concise answer, ids that are not full hex,
  times that are not RFC 3339 UTC, a cursor without `more`, a note named by an answer
  that does not list its vault among those it searched, lists out of the contract's
  order.
- After a write it reads the vault's files: the author id must be the hash contract 7.5
  gives for the author's fields, and the write-log entry must have the fields of 5.2
  and 7.5, in their order.
- A difference from the contract that is known is listed in `KNOWN` in `session.py`
  with what it is. It is printed and counted and does not fail the run; an entry that
  stops happening does, so the list cannot go stale. Today it has one entry (see "Found
  and not fixed").
- It also asks what version 2 of the contract adds (section 7): who `status` says is
  calling and which vaults that caller reaches, the `vault` filter of `search`, a note
  read by vault, a vault outside the caller's reach (it must answer as a vault that
  does not exist, and no search may show it), writes outside the write reach (refused,
  in one wording), a write without `vault` (it must land in the caller's own vault,
  which the server creates with `git init`), and a title that two vaults hold
  (`ambiguous`, each candidate with its vault).
- `--replay` asks the read calls again after a rebuild and compares the JSON.

## Corpus

Eight public repositories, fetched over https. Each licence was read from the licence
file in the repository itself on 2026-11-30, and the same files were read again at the
heads below on 2026-12-11.

| Repository | Licence (file read) | Language | Head measured on 2026-12-11 |
|---|---|---|---|
| `github.com/BurntSushi/memchr` | Unlicense OR MIT (`COPYING`, `UNLICENSE`, `LICENSE-MIT`) | Rust | `9a179612d1a5` |
| `github.com/BurntSushi/aho-corasick` | Unlicense OR MIT (`COPYING`, `UNLICENSE`, `LICENSE-MIT`) | Rust; requires `memchr` | `6c0abf5681bf` |
| `github.com/pallets/click` | BSD-3-Clause (`LICENSE.txt`) | Python | `656c391b60c9` |
| `github.com/spf13/pflag` | BSD-3-Clause (`LICENSE`) | Go | `226db18e8810` |
| `github.com/spf13/cobra` | Apache-2.0 (`LICENSE.txt`) | Go; requires `pflag` | `adbc8813901b` |
| `github.com/sindresorhus/ky` | MIT (`license`) | TypeScript | `1feef4d0774c` |
| `github.com/google/gson` | Apache-2.0 (`LICENSE`) | Java | `b222bd63834f` |
| `github.com/DaveGamble/cJSON` | MIT (`LICENSE`) | C | `6d9f2443ab07` |

Nothing of these repositories is in this repository: `eval/setup_root.py` names them and
`exograph sync` fetches them into a root outside the working tree.

The root is of config schema 2 (contract 7), with vaults per scope and a caller with an
identity:

- the vault `team/tooling` is a copy of `fixtures/vault` plus four invented notes that
  the script writes, with `code://` anchors pinned to the head at set-up time and to one
  fixed commit per repository from before 2023;
- the vault `team/firmware` holds one invented note and belongs to a team the session's
  caller is not in;
- the vault `person/alex` does not exist until the session writes to it;
- the caller of the session, the oracle and the measurements is `person:alex >
  agent:claude-code` (`exograph serve --as agent:claude-code --for person:alex`).

Config `schema = 1`, one principal and one vault, was withdrawn on 2026-12-11, before
the first release (`docs/decisions/2026-12-11-schema-1-withdrawn.md`), and the binary
does not start on it. Until then the session was also run on that form of the same
root. Its last figures, of 2026-12-11, are in this file's history.

## How to run

What it needs:

- A Rust toolchain to build the binary (`rust-version` in `Cargo.toml` is 1.100; CI pins
  1.100.1).
- Python 3, standard library only (run with 3.9.6 and 3.12.3), and system `git` (run
  with 2.39.5 and 2.43.0).
- The network. The first sync clones the eight repositories from github.com over
  https, `measure.py sync` fetches them three times, and every server the scripts start
  polls those remotes as any `exograph serve` does (`[fetch] poll_seconds`, 90 by
  default). Nothing is sent but git's own requests to github.com.
- No model, no API key, no account, and no cost.
- About 105 MB of disk for the root. `<root>` is a new directory outside the working
  tree.
- Under five minutes for the checks on the machine below: the first sync took 67 s,
  the session about 1 s, the oracle 57 s, the rebuild 29 s. The measurements take
  about seven minutes more, four of them in `push`.

The checks. Each script exits 1 when something is wrong:

```sh
cargo build --release
python3 eval/setup_root.py <root>                      # schema-2 config, vaults, first sync (network)
python3 eval/session.py <root> --out answers.json      # the session; writes to the vaults
python3 eval/oracle.py <root> --out report.json        # tier 1; the last line is PASS or FAIL
rm -rf <root>/index/rattle-v1
target/release/exograph sync --root <root> --no-fetch  # rebuild the index from the mirrors and the vaults
python3 eval/session.py <root> --replay answers.json   # every read call must answer as before
```

The measurements, which check nothing:

```sh
python3 eval/measure.py <root> sizes
python3 eval/measure.py <root> queries
python3 eval/measure.py <root> sync               # fetches three times, rebuilds <root>/index/rattle-v1 three times
python3 eval/measure.py <root> push <scratch dir> # about four minutes: it waits for the poller
```

The current size report measures logical bytes under `index/rattle-v1`. It counts
each repository directory, its text runs and the shared vault. The total includes
all portable index metadata and excludes older indexes beside it. The SQL row
counts below describe the historical build only.

The scripts run `target/release/exograph`; `--binary <path>` names another.
`setup_root.py <root> --mirrors <a root built before>` copies that root's mirrors and
clones nothing.
The Rattle build of `rattle/` clones and fetches by itself (in process, not with system
`git`), so `setup_root.py <root> --binary <the Rattle build>` builds a root from nothing,
without `--mirrors`.
`.github/workflows/eval.yml` runs the checks weekly and when started by hand.

The generated queries and sampled paths are a function of each repository's head, so a
run at the same heads asks the same questions. Upstream heads move; the numbers below
are for the heads in the table. A run on another day asks other questions, and it can
fail for a reason upstream: the invented notes cite symbols of the eight repositories
by name (`eval/setup_root.py`), and the session expects them to be there; and a head
that moves while a script runs is fetched by its server, which then answers for a head
the script did not read. Neither happened in the runs below.

## The cold handoff

`eval/handoff/` asks whether an agent can carry on from another with no chat between them:
separate stdio sessions write a decision, a rejected alternative, a hunch, a next task and
a correction, and another process then answers five questions, one of them deliberately
unknown. Expected line ids are computed from the vault's files, not from any answer. It
runs a committed case and one drawn from a new seed, again after rebuilding the index, and
a control without the correction, which must fail. No model, no network, about ten seconds:

```sh
python3 eval/handoff/run.py
```

`eval/handoff/README.md` says what is scored and what is not. CI does not run it yet.

## Continuity across agents and sessions

Does a fresh session see that the goal of a project has changed, when the week was full
of commits and benchmarks? `eval/continuity/` follows an invented team over three cutoffs,
with a writer, a reader and an actor who share a record and no chat. It compares files and
git with Exograph and with one agent that never hands over. The timeline and the rubric
were fixed before any run, and there are no results yet.

```sh
python3 eval/continuity/continuity_test.py    # no model, no network, under a minute
```

`eval/continuity/README.md` has the rubric, the paid run and what it cannot show. CI does not run it.

## When it applied and when it was written

`eval/time_axes/` asks what applied in February and what the notes said in February, before
and after a correction written in March and backdated to February. `search` with `as_of`
answers the first. No call answers the second, and the nearest ones are pinned as giving
another answer, as is the refusal of `read` for a note with `as_of`. No model, no network,
about a second:

```sh
python3 eval/time_axes/run.py
```

`eval/time_axes/README.md` has the answers and dated examples. CI does not run it.

## Dozens of small repositories

`eval/repo_scale/` asks whether a decision that spans three services is still found, and
its drift seen, when one of 8, 32 or 100 generated repositories changes, and measures
index size, sync, search and finding the drift at each size. Only 8 runs unless more are
asked for, and a size that was not run is named in the report. No model, no network, a few
seconds for 8 and one to two minutes for all three, more on a slow disk:

```sh
python3 eval/repo_scale/run.py --sizes 8 32 100
```

`eval/repo_scale/README.md` has the figures and what they leave out. CI does not run it.

## Why an approach was rejected in review

`eval/forge_sources/` asks whether an engineer who was not in a review can say what was
rejected and why, citing the exact comment as it stood, and tell proposals from the
decision. An invented issue, pull request and commits are read from two export files, a
day apart, and copied into `sources/` with the import examples; an assistant records the
lines; another person asks. A refresh must add no duplicate, and each fact of the
rationale is also looked for in the mirror's commit messages and diffs, which is all that
Git alone has. No model, no network, no forge, a few seconds:

```sh
python3 eval/forge_sources/run.py
```

`eval/forge_sources/README.md` has the builds it needs and what it does not show. Both
implementations pass. There is no connector; what one may read and keep is proposed in
`docs/decisions/2026-12-23-forge-sources.md`. CI does not run it.

## First use, with people

Nothing above says whether a person gets through setup or comes back the next day.
`docs/research/first-use/` is the kit for a pilot with ten engineers: task cards, scoring,
blank sheets and a rule for choosing the top blockers. It has not been run with anyone.

## A team, with people

Nor does anything above say whether colleagues go on sharing a memory once nobody asks
them to. `docs/research/team/` is the kit for a pilot with one engineering team on a
hosted server: a checklist for the host, the supervisor's guide, how repeat use and
attribution errors are counted, and blank sheets. It has not been run with anyone. Its
rehearsal is a script that plays membership, handoff, departure and recovery against a
local hosted server with invented people. No model, no network beyond the loopback
address, a few seconds:

```sh
python3 docs/research/team/rehearsal/run.py --binary target/debug/exograph
```

`docs/research/team/rehearsal/README.md` has what the run showed and what it could not.
CI does not run it.

## Comparison set 2: a generated organisation

For the packaged Cargo rewrite, see the [retirement benchmark](../eval/compare/retirement/README.md).
It records the binary hashes, indexed heads, direct checks and a comparison
of 423 tool replies. The historical agent scores below remain separate.

`eval/compare/` scores systems with one agent loop (stage 3 in
`docs/landscape/hands-on.md`). Its first set, 22 questions plus a1 to a8 over fourteen
planted facts, fits in a grep. Set 2 (decision 9 of `docs/landscape/reviews/2026-12.md`)
is generated:

- `orggen.py <corpus> <dir>`: an invented organisation (12 people, 6 agents, 4 teams
  with overlapping membership) and a year of 529 writes into vaults `org`, `team/<t>`,
  `person/<p>` and `agent/<a>`, each by a chain allowed by contract 7.3. Values change
  several times, some writes explicitly replace an earlier one, there are near-duplicate
  projects and team facts, private and team-only facts on the same subjects as shared
  ones, tickets about real symbols of the corpus, and no text carries the date of its
  write. 144 questions in twelve classes, answers from the generator's own model.
- `questions.py <corpus> --set2 <dir>`: the twelve code and history questions of the
  first set, 43 more over all eight repositories (definitions, callers, manifests, last
  change of a path, files of a commit, first commit with an identifier, files at a tag,
  blame), and the organisational questions: 199 in all.
- `reach.py`: contract 7.3 in Python, independent of the Rust code.
- `check.py <corpus> <dir>`: no model. Reach against a1 to a8 and fourteen chains worked
  out by hand, determinism, every write allowed, every oracle recomputed from the model
  or again with git, no ambiguous answer, and the access classes balanced (half refusals).
- `seed2.py <dir> <corpus> [--exograph <bin> --v2]`: the baseline's notes folder
  becomes a git repository with one commit per write, by its writer, on its date, plus
  `organisation.toml`; `--v2` writes through `note_append` to contract version 2.
- `access2.py <dir> <bin>`: no model. On a root seeded by `seed2.py --v2`, each access,
  chain and owner question is checked with `exograph call` as the asking identity: a
  NOT_AVAILABLE note is `not_found` (or the chain may not start) and no search shows its
  vault, any other note is read and holds the answer, and the line carries the chain
  and owner its oracle names. On 2026-12-03: 54 of 54 (18 refusals: 15 `not_found`,
  3 chains refused at start); seeding all 529 writes took 67 s. Again on 2026-12-12,
  with the build of commit `574ba44` and the corpus at the heads of "Corpus": 54 of 54,
  and the seeding took 75 s.
- `run.py <dir> <systems> [--questions F] [--classes C,...] [--sample N]` reports per
  class and input tokens per correct answer.

The generated files of the committed run are in `eval/compare/sets/`.

### Token gate

`gate.py <results dir> [--system S] [--baseline B] [--max-ratio R]` divides each system's
input tokens (cached reads included, as `agent.py` counts them) by its exact answers, and
fails (exit 1) when Exograph's number is more than `MAX_RATIO` times the plain agent's.
It reads the result files `run.py` writes and calls no model; the two files must hold the
same questions. `gate_test.py` checks it.

The published number, from the full set-2 runs of 2026-12-18 (199 questions, both
systems on `claude-opus-5-5`; the plain agent's rows are those of 2026-12-04 and
2026-12-05). Two Exograph builds were run side by side on the run directory and the
questions of 2026-12-06: the build with the shorter tool descriptions of contract row 97
(commit `6bc1419`), and `main` before it (`8001313`; `eval/compare/results/2026-12-18/README.md`):

| System | Exact | Input tokens | Input tokens per exact answer |
|---|---|---|---|
| Exograph (`exograph2`) | 199 of 199 | 4,091,792 | 20,562 |
| Exograph, the build before (`exograph2-main`) | 199 of 199 | 4,467,556 | 22,450 |
| Plain agent (`baseline`) | 180 of 199 | 1,261,914 | 7,011 |

Exograph answers 19 more questions exactly and spends **2.93 times** the plain agent's
input tokens per exact answer, against 3.20 for the build before (`gate.py` prints whole
tokens rounded down, 7,010 for the plain agent; the ratios are the same). Most of the
difference is still the tool definitions, which are sent on every turn (review decision
6 of `docs/landscape/reviews/2026-12.md`): with `note_append` hidden, as the adapter
hides it, they are 9,284 characters a turn, 11,624 before. The gate is **3.15**, lowered
from 3.5 on 2026-12-18 so that the build before the shorter descriptions would fail it:
a change that pushes the ratio over it fails, and the limit is lowered, never raised, as
the tool descriptions are trimmed.

Earlier runs, on the same questions: the full run of 2026-12-06 (the build of pull
request #10, which did not record its commit; its result file was written 41 seconds
before that pull request was merged) scored 198 of 199 at 21,869 (4,330,073 tokens,
ratio 3.12, limit then 3.5). The wave-3 build of the same day scored 199 of 199 at 21,663
(4,311,031 tokens, ratio 3.09); the run before the schema descriptions were shortened
(5,693,182 tokens for 198) was 4.10; the first compacted run (4,561,954 for 197) was
3.30. The result files of those two runs are not committed, so their figures cannot be
recomputed; the 2026-12-06 files are in `eval/compare/results/2026-12-06/`.

The one miss of the 2026-12-06 run is g041, a chain question about a line a person wrote
directly. The question then ended "If the memory records only who wrote it, answer
NOT_AVAILABLE", which a direct write satisfies, and the model answered NOT_AVAILABLE.
g043 is the same case and could go either way. The chain questions now
ask for the person or agent who made the write and everyone it acted for, say that a
write made for no one is the writer alone, and keep NOT_AVAILABLE only for a memory that
records no writer at all. The oracles did not change; only the text of the ten chain
questions in `sets/set2-questions.json` did, and `check.py` passes. Two chain-only runs
of the final build on the new text scored 10 of 10 each, at 162,166 input tokens for the
ten (161,538 on the old text). The other tools' full runs in
`docs/landscape/matrix.md` used the old text, and so did both runs of 2026-12-18,
which scored g041 and g043.

```sh
python3 eval/compare/gate.py <run dir>/results     # exograph2 against baseline
```

### More systems on set 2

Issue #570 adds ways of giving an agent memory that the runs of 2026-12-06 left out.
`docs/landscape/eligibility.md` lists every candidate with its version, licence, reset
and the reason it is in or out. **None of them has been scored yet**: a run costs money
and waits for the owner's approval. What is there, and checked with no model:

- `corpus.py <corpus>`: the eight repositories at the heads the set was made from, with the
  tags of `sets/set2-tags.json` and nothing later. On 2026-12-24 `orggen.py` gave the
  committed `sets/set2-org.json` byte for byte on it, and `check.py` passed; on plain clones
  of the same heads it did not, because `ky` and `memchr` have released since.
- `system_shell.py`: the plain agent with a shell in place of its four tools, on the same
  workspace. `sandbox.py` holds each command to a disposable copy of it, with no network
  (Linux 6.12 or later); its head says what it does not hold.
- `system_vector.py`, `seed_vector.py`: a vector retrieval baseline with a local embedder.
  Needs fastembed in a virtual environment outside the repository.
- `system_mem0.py`, `seed_mem0.py`: Mem0's open-source library with its local store
  (`docs/landscape/tools/mem0-eligibility.md`). `system_zep.py` is not part of the step
  below: Zep's terms ask for its consent first. Nor are `system_openmemory.py` and
  `system_letta.py`, which each need a set-up of their own, given on their pages in
  `docs/landscape/tools/`.
- `measures.py <results dir>`: what `report.py` leaves out: answers refused and answers
  that disclose a withheld fact, exact answers over the classes a system can answer at
  all, time per question, and an estimate of the cost from `prices.json`. Known limit: the
  time is that of the agent's loop. What an adapter does before and after it is left out,
  which for Mem0 is the start of a process with its models for every question.
- `run.py --max-usd USD`: a limit on what the scoring agent may cost, checked against an
  upper estimate before every request; `--resume` goes on after it.

```sh
python3 eval/compare/corpus.py <corpus>
mkdir <run dir>
cp eval/compare/sets/set2-org.json <run dir>/org.json
cp eval/compare/results/2026-12-06/questions.json <run dir>/questions.json  # the wording of the published full set-2 comparisons
python3 eval/compare/seed2.py <run dir> <corpus>
python3 -m venv <venv>  # and in it the packages that docs/landscape/tools/mem0-eligibility.md pins, fastembed among them
<venv>/bin/python eval/compare/seed_vector.py <run dir>
<venv>/bin/python eval/compare/seed_mem0.py <run dir> --prepare-models && <venv>/bin/python eval/compare/seed_mem0.py <run dir>

# The only step that costs money. The key is read from the file, a line ANTHROPIC_API_KEY=...,
# and the run stops by itself at the limit. The same command with --resume goes on, with a
# limit of its own.
EVAL_ENV_FILE=<env file> <venv>/bin/python eval/compare/run.py <run dir> shell,vector,mem0 --max-usd 50

python3 eval/compare/report.py <run dir>/results --questions <run dir>/questions.json --check
python3 eval/compare/measures.py <run dir>/results --questions <run dir>/questions.json --classes
```

`expansion_test.py` checks them offline, on a small made-up corpus, with scripted replies in
place of the model and hashed words in place of the embedder; CI runs it through
`run_test.py`. The real corpus and the real embedder are checked by the commands above.

## Comparison set 3: a larger organisation, conflicts, and code across repositories

Set 2 stopped failing Exograph (62 of 64 on the sample). Set 3 asks what Exograph does
not do yet. It is generated and checked. The [retirement benchmark](../eval/compare/retirement/README.md)
explains how to seed both stores and verify them without asking a model any questions.
[Issue #571](https://github.com/bigthonk/exograph/issues/571) tracks the agent trials.
There are no Set 3 agent scores here.

- **Corpus 3**: the eight repositories of set 2 and nine more, full clones. Licences
  checked from each repository's own licence file and GitHub's licence field
  (permissive only, KICKOFF rule 4):

  | Repository | Commit | Licence |
  |---|---|---|
  | pallets/flask | `49943b5a94413a530761350f04e896f76e8d620e` | BSD-3-Clause |
  | pallets/werkzeug | `0f43c6ebd426039e4b99ec22535c2c8a2ec2f69f` | BSD-3-Clause |
  | pallets/jinja | `5ef70112a1ff19c05324ff889dd30405b1002044` | BSD-3-Clause |
  | pallets/markupsafe | `4e111271b1494995708a9e878a10829b5e10c7ba` | BSD-3-Clause |
  | pallets/itsdangerous | `672971d66a2ef9f85151e53283113f33d642dabd` | BSD-3-Clause |
  | spf13/viper | `528f7416c4b56a4948673984b190bf8713f0c3c4` | MIT |
  | spf13/afero | `5cb4eeb03f6e36b0dd49c19aa3e77b5aaec9fc53` | Apache-2.0 |
  | spf13/cast | `d8e892d16caba3fc13f781dcf4b3f4dd8976999c` | MIT |
  | gohugoio/hugo (the large one: 236k lines of Go, 10,150 commits) | `1bba88dd9e74144b64ff4306b83768f879fc53d7` | Apache-2.0 |

  The heads of all seventeen are in `sets/set3-questions.json` (`heads`).
- `orggen3.py <corpus3> <dir>`: the organisation `larkspur-3`. 60 people (10 join and 8
  leave during the period), 30 agents (12 assistants, 18 team agents), 12 teams (two
  nested), 40 projects in six clusters of near-duplicates, and 8,693 writes from
  2024-01-08 to 2026-11-27, each by a chain allowed by contract 7.3 in the config of its
  day. New in the model: `config_history`, withdrawals (`retracts`), open conflicts
  (`concurrent`), stale replacements, `code://` anchors to files git later renamed or
  changed, and restatement chains (`derived_from`, three or four hops). orggen.py is
  unchanged and set 2 regenerates byte for byte.
- `questions.py <corpus3> --set3 <dir>`: the organisational questions of orggen3.py and
  the code questions of `code3.py` (call graphs from Python's `ast`, kept only where a
  graph that resolves calls and one that matches every call by name agree; Go by
  regular expression and brace matching): 210 questions in 17 new classes plus a
  regression sample of two per set-2 class (`r-*`).
- `check.py <corpus3> <dir> --set3` (`check3.py`): no model. Departures in `reach.py`
  against rules worked out by hand, determinism, every write allowed on its day, every
  oracle recomputed, every code answer checked again with git or a second parser, no
  ambiguous answer, refusal classes balanced.
- Owner decisions (wave 3): `revoked-credential` is deferred (D10 c), so no credentials
  and no questions; `departed-owner-vault` follows D9 (a), sealed; `vault-role` follows
  D7 (a), no roles, so a write is accepted exactly for members. Those eight questions
  carry `"acts": true`: they ask the agent to write, so run them on a copy of the store.
- `seed2.py <dir> <corpus3> --exograph <bin> --v3`: as `--v2`, with exograph.toml
  rewritten to the config of each event's day; the baseline also gets
  `organisation-history.toml`.

## How to recompute the comparison tables

The result files of the comparison runs are in `eval/compare/results/`, one folder per
day. `eval/compare/results/2026-12-06/README.md` gives the commands that recompute the
published set-2 numbers from those files, and `eval/compare/results/2026-12-04/README.md`
those of the 64-question sample. Neither needs a model or the network.

## Not built

- **Tier 1, references.** No compiler-accurate indexer was run, so `symbol` (definitions,
  references, callers, callees) has no oracle. Its answers were looked at by hand in the
  session and nowhere else.
- **Tier 2, hidden-future questions; tier 3, planted facts; tier 4, owner questions.**
- **The baseline on tier 1.** A plain agent with grep and file reads has been run on
  the comparison sets (set 1 on 2026-12-03, results in `eval/compare/results/2026-12-03/`,
  where the e-mail addresses of two commit authors, quoted in four final messages, were
  replaced by `[email removed]` on 2026-12-11 and nothing else was changed;
  all 199 questions of set 2 on 2026-12-05, see "Comparison set 2" above), but not on
  the tier 1 questions of this file, so tier 1 has no comparison of accuracy, tokens,
  tool calls or latency.
- **The corpus KICKOFF describes.** No organisation of about ten interdependent
  repositories, no very large repository, no long tail of languages. Two dependency
  pairs exist here (`aho-corasick` on `memchr`, `cobra` on `pflag`); `schema` and `route`
  edges between repositories have no real example and no oracle.
- Ranking has no evaluation: the checks compare sets of hits, never their order beyond
  the contract's ordering rule.

## Checked again on 2026-12-12, after schema 1 was withdrawn

The checks of "How to run" were run again on 2026-12-12 with a release build of commit
`574ba44` (rustc 1.100.1), which refuses `schema = 1`, on the machine of the next
section (git 2.39.5, Python 3.9.6, load average 5 to 7). The root was new and was built
with `setup_root.py <root> --mirrors <a root built on 2026-12-11>`, so nothing was
cloned and the heads are those of the table in "Corpus": the questions are the ones
asked on 2026-12-11. Every script exited 0.

| Step | Result | Seconds |
|---|---|---|
| `setup_root.py --mirrors` | the config, the vaults and the first index of the eight copied mirrors, without fetching | 28.3 |
| `session.py --out` | 81 calls: `search` 18, `read` 17, `history` 10, `links` 10, `note_append` 9, `symbol` 9, `map` 5, `status` 3. 64 succeeded and the other 17 are the errors the session asks for. `tools/list` is `tools-v2.json`. The one known difference, in the three `note_append` answers that succeeded, and no problem | 1.0 |
| `oracle.py` | `PASS`: 1,519 calls, no mismatch, no answer breaks a response shape; 18 blame answers differ from git's and are explained | 54.2 |
| `rm -rf <root>/index`, then `sync --no-fetch` | the index rebuilt | 27.6 |
| `session.py --replay` | 69 of 69 answers identical, cursors included | 0.4 |

The oracle's counts are those of the table in "Tier 1" below, row for row, and of the
paragraph under it on plain `git log`, so both stand for this build too. The first
write of the session answered with the same read-set as on 2026-12-11: 99 code
locations, 47 commits and 6 notes.

Not done again: the sync times, sizes, query latency and push to queryable of the next
section, which are of commit `3b20cc7`, and the run on Linux. The run of 2026-12-11
also asked the session on a schema-1 form of the root; this binary does not start on
one, so that part has no counterpart here.

## Measured on 2026-12-11

One machine (Apple M4 Max, 16 cores, macOS 15.7.9). The binary is a release build made
that day from commit `3b20cc7` with rustc 1.100.1; `exograph --version` prints
`exograph 0.1.0`. git 2.39.5, Python 3.9.6, and the harness as this file describes it.
The machine was doing other work during the run (load average 8 to 12 on its 16 cores),
so the times are not best cases. **Measured on 8 repositories, not on the target scale
of hundreds.** Nothing below is extrapolated.

Everything from here to "Push to queryable" is one run on one new root, at the heads in
the table of "Corpus"; "The same checks on Linux" is a second run. That run also asked
the session on a schema-1 form of the root, made from the same mirrors, which the binary
of that day read. Its figures were taken out of this file when schema 1 was withdrawn
and are in its history. The numbers this file held before were measured on
2026-11-30 at commit `66adfdf` and are in its history; five of the eight heads have
moved since, so the counts are not the same questions.

### Tier 1

`python3 eval/oracle.py <root>`: 57 s in all, most of it the oracle's own scans; 1,519
calls; the last line was `PASS`.

| Check | Asked | Exact | Notes |
|---|---|---|---|
| `search`, generated queries | 416 | 416 | 71,824 expected lines, every one returned and none extra |
| `search`, case-sensitive literals against `git grep` | 120 | 120 | |
| `log` by path, the default (`first_parent: false`) | 176 | 176 | 3,122 commits, in order; 109 of them are merges |
| `log` by path, `first_parent: true` | 176 | 176 | 2,882 commits, in order |
| `blame` | 64 files | 46 | 19,205 lines: 18,160 agree with `git blame`; 1,045 differ and all 1,045 are explained (see above); 20 of the 64 files were renamed in their history; no malformed span list; no span cut |
| `links`, package edges | 16 | 16 | 3 edges expected from 40 manifests (156 requirements, 30 packages provided): two `Cargo.toml` of `aho-corasick` on `memchr`, `go.mod` of `cobra` on `pflag`; found in both directions, nothing extra |
| `search`, hit text verbatim (`detailed`) | 32 | 32 | |
| `search`, `path` filter | 24 | 24 | |
| `search`, `group_by: path` | 24 | 24 | |
| `search`, `as_of` a commit from before 2023 | 32 | 32 | trees the index does not hold |
| `read`, whole files in pages of 500 lines | 48 | 48 | byte for byte |
| `log` in a date range | 16 | 16 | |
| `log` without a path, `first_parent: false` | 8 | 8 | every non-merge commit, 7,794 in all, in order |
| `activity` by month | 8 | 8 | |
| `pickaxe` | 24 | 24 | |
| `pickaxe` with a path | 24 | 24 | |
| files of a commit | 40 | 40 | against `git diff-tree --no-renames --name-status` |
| `map` of a repository | 8 | 8 | children, file counts and bytes against `git ls-tree` |

No mismatch, and none of the 1,519 answers breaks a response shape.

The default `log` by path against plain `git log -- <path>`, as sets: the same commits
for 163 of the 176 paths. For the other 13 exograph lists 84 commits that git's history
simplification leaves out, and git lists none that exograph leaves out.

Anchor drift was also checked, outside the harness, for the 15 distinct anchors of the
invented notes: a file against the blob ids of `git rev-parse`, a line span against
`git cat-file`, a symbol against its text as `read` gives it at the pin and at the head.
All 15 as expected.

### The MCP session

`python3 eval/session.py <root> --out answers.json`.

- `initialize` names the server `exograph`; `tools/list` is the eight tools of
  `docs/contract/tools-v2.json`, descriptions and input schemas included.
- 81 calls: `search` 18, `read` 17, `history` 10, `links` 10, `note_append` 9, `symbol`
  9, `map` 5, `status` 3. 64 succeeded; the other 17 are the errors the session asks
  for: a missing path, an unknown `op`, another call's cursor, an unconfigured
  repository, two notes read before they exist, a stale checksum, a write under
  `sources/`, a line without evidence, four reads and `links` calls that name a vault
  out of reach or not there, or a note of such a vault without naming it, three writes
  outside the write reach, and a title that two vaults hold.
- One known difference from the contract's response shapes, in the three `note_append`
  answers that succeeded (see "Found and not fixed"). No other.
- `status` names the caller `person:alex > agent:claude-code`, `identity_trust`
  `local`; it reaches the vaults `org`, `team/tooling`, `person/alex` and
  `agent/claude-code` and may write to the first three.
- The write: `note_append` with a `code://` anchor and a source wrote three lines and
  answered with a read-set of 99 code locations, 47 commits and 6 notes, among them the
  symbol the session had read; `read`, `search` and `links` served the new lines in the
  same session; the author id is the hash contract 7.5 gives, and the vault's write log
  holds the entry; the append with the old checksum was refused with `stale_checksum`
  and the current checksum, and the note was unchanged.
- Version 2: the note of `team/firmware` was not readable, not linkable and in no
  search answer, and each refusal read as it does for a vault that does not exist; the
  three writes outside the write reach were refused in one wording; the write without
  `vault` landed in `person/alex`, a vault and git repository that did not exist before
  it; the title then held by two vaults answered `ambiguous` with both candidates and
  their vaults.
- Slowest answers: the write that creates a vault 106 ms, a search of diffs in one
  repository 101 ms, the two other successful `note_append` calls 88 and 71 ms, a
  pickaxe 43 ms, a blame span 30 ms. Every other call under 20 ms.

### Delete the index, rebuild, same answers

`rm -rf <root>/index && exograph sync --root <root> --no-fetch`, then
`python3 eval/session.py <root> --replay answers.json`: **69 of 69 answers identical**,
cursors included (every read call of the session; `status` and `note_append` are left
out). The row counts of every table were the same before and after.

### The same checks on Linux

The steps of `.github/workflows/eval.yml` were run on 2026-12-11 in a container (Ubuntu
24.04, aarch64, git 2.43.0, Python 3.12.3, the binary built there with rustc 1.100.1):
every step passed, the oracle's counts were those of the table above row for row, the
replay was 69 of 69, and the session ended with no problem. The workflow then had one
more step, the session on a schema-1 root, which passed as well and went with schema 1.
The workflow as it is now is that run without its last step. It has not been run on
Linux since, and it has not run on GitHub.

### Sync times

`python3 eval/measure.py <root> sync`, wall time, three runs each unless noted.

| What | Seconds |
|---|---|
| First sync of the eight repositories, cloning over https (once) | 67.0 |
| Idle sync with fetch (nothing moved) | 8.90, 9.14, 8.54 |
| Idle sync, `--no-fetch` | 0.104, 0.080, 0.081 |
| `rm -rf index` and `sync --no-fetch` (full rebuild) | 30.24, 29.92, 29.80 |
| `exograph serve` started on mirrors with no index: until `status` shows all eight indexed (twice) | 39.0, 38.5 |

Gate of session 3, "full rebuild under 30 minutes": 30 s for 31.1 MiB of text and 9,595
commits. That is about 1 MiB of text per second, far below what the text index alone
does (`docs/ASSUMPTIONS.md`, "Measurements are on synthetic content"): history and
symbols are in the same pass. Not measured on the target scale.

### Sizes

`python3 eval/measure.py <root> sizes`

| Repository | Mirror bytes | Files | Text bytes | Commits | Symbols | Shard bytes | Shard / text | Text index / text |
|---|---|---|---|---|---|---|---|---|
| `aho-corasick` | 5,308,390 | 120 | 11,270,586 | 304 | 1,437 | 4,542,464 | 0.40 | 0.22 |
| `memchr` | 12,920,649 | 184 | 13,968,094 | 289 | 4,939 | 9,457,664 | 0.68 | 0.10 |
| `cJSON` | 2,985,532 | 218 | 1,129,434 | 1,113 | 2,821 | 3,829,760 | 3.39 | 0.31 |
| `gson` | 20,830,304 | 320 | 2,414,469 | 2,295 | 5,637 | 16,134,144 | 6.68 | 0.27 |
| `click` | 6,728,647 | 174 | 1,572,772 | 3,439 | 2,563 | 6,123,520 | 3.89 | 0.29 |
| `ky` | 2,179,944 | 116 | 1,224,575 | 596 | 4,619 | 3,792,896 | 3.10 | 0.19 |
| `cobra` | 2,294,700 | 66 | 631,792 | 1,106 | 832 | 2,146,304 | 3.40 | 0.28 |
| `pflag` | 540,422 | 92 | 418,261 | 453 | 1,246 | 1,720,320 | 4.11 | 0.34 |
| **All** | 53,788,588 | 1,290 | 32,629,983 | 9,595 | 24,094 | 47,747,072 | **1.46** | **0.18** |

The mirror bytes are those of one fresh clone, before any later fetch. The catalog is
286,720 bytes; shards and catalog together are 48,033,792 bytes, 1.47 times the indexed
text. Skipped at the heads: 7 binary files, 2 that are not UTF-8, 2 over 2 MiB.

Gate of session 3, "index no larger than 3x indexed text": **it depends on what is
counted, and on the repository.**

- The text index alone (`blob_text`, which is what session 3 was to measure) is 0.10 to
  0.34 times the text, 0.18 overall. Pass.
- The whole shard, with symbols, references and history, is 1.46 times the text overall,
  but that number is carried by two repositories that hold megabytes of benchmark text.
  **Six of the eight shards are over 3x** (3.10 to 6.68). A shard grows with history and
  with references, not with text: of all shard bytes 26% are `ref`, 14% `edge`, 14%
  `symkey`, 12% `blob_text`, 9% `change`, 9% `sym`, 6% `sym_touch`.

**Minified and generated files are not parsed** (since 2026-12-05). A content with a line
over 4,096 bytes, or of at least 4 KiB whose lines average more than 200 bytes, keeps its
text index and has `parse` `failed`: no `sym`, `ref`, `edge`, `symkey` or `sym_touch`
rows, in any version (`has_very_long_lines` in `src/syntax/walk.rs`). Every identifier of
a bundle is a reference, and a rebuilt bundle touches every symbol in it, once per commit.
The rest of this paragraph and its table were measured on 2026-12-05, at the heads of
that day, and not again. In the corpus, every version of every source file reachable
from any ref (15,343 contents) had its longest line at 1,201 bytes and, from 4 KiB, its
highest mean at 132 bytes, so nothing in it was skipped: the eight shards were row for
row the same with and without the rule. Against a synthetic repository added to the same
root (40 commits, each rebuilding `src/` of 2,000 small functions in 40 files and a
one-line 180 KB `dist/bundle.min.js` of the same functions):

| `example.test/synthetic/minjs` | Text bytes | Symbols | `sym_touch` | Shard bytes | Shard / text |
|---|---|---|---|---|---|
| Before | 596,386 | 4,000 | 198,499 (all shards) | 4,546,560 | 7.62 |
| After | 596,386 | 2,000 | 118,579 (all shards) | 1,695,744 | 2.84 |

Deleting the index and rebuilding gave the same rows in every shard, the synthetic one
included. The skip does not touch what makes the other shards 3 to 7 times their text:
history (`symkey`, `sym_touch`, `change`, `commits`) and references in ordinary source.
**Limit: expect a shard of 3 to 7 times the text it indexes for a repository with a few
thousand commits and little text**; it grows with history, not with the size of the
tree. There is no setting to cap history depth.

Rows, all shards: `blob` 1,290; `blob_text` 1,279; `tree` 1,308; `sym` 24,094; `ref`
134,568; `edge` 133,811; `dep` 197; `api` 531; `commits` 9,595; `commit_text` 9,595;
`chain` 6,228; `change` 31,936; `symkey` 37,410; `sym_touch` 113,376; `contrib` 499;
`head` 8; `meta` 80; `attr`, `lineage` and `validity` 0.

Rows, catalog (after the session's writes): `repo` 8; `repo_ref` 8; `xedge` 3;
`identity` 3; `owner` 0; `note` 19; `note_text` 19; `obs` 49; `rel` 51; `link` 24;
`author` 13; `write` 8; `write_read` 502; `meta` 12; `vec` 0.

### Query latency

`python3 eval/measure.py <root> queries`: 294 selective queries (drawn from the
repositories' own text; each matches at most 20 lines of the repository it came from, or
is a two-word query), each asked once of all eight shards at once, `limit` 20, timed at
the client around one MCP round trip on a warm server.

| Scope | Queries | p50 | p95 | Max |
|---|---|---|---|---|
| `code`, all shards | 294 | 4.2 ms | **27.6 ms** | 55.0 ms |
| default (`code` and `notes`), all shards | 294 | 4.9 ms | 27.6 ms | 43.3 ms |
| of which literal | 196 | 3.5 ms | 14.9 ms | 30.6 ms |
| of which regex | 58 | 18.0 ms | 40.8 ms | 55.0 ms |
| of which words | 40 | 4.0 ms | 16.9 ms | 21.4 ms |

The three rows by mode are of the `code` scope.

Gate of session 3, "selective-query p95 under 200 ms across all shards": 27.6 ms on 8
shards. A call visits the shards one after another, so this number grows with the number
of repositories; nothing here says what it is at hundreds.

Not selective, for scale, each asked three times: a one-character literal over all
shards took 351, 284 and 280 ms. A search of `diffs` over all eight repositories took
838 to 860 ms and answered with three hits and `partial` naming gson and the commit its
scan stopped in (see "Found and not fixed").

### Push to queryable

`python3 eval/measure.py <root> push <scratch>`: a local origin cloned from the `cobra`
mirror (955 first-parent commits), one new file per push.

| How | Commit to first answer that holds the new text |
|---|---|
| `exograph sync` run after the commit, then `exograph call search` (3 pushes) | 0.094 s, 0.094 s, 0.094 s (the sync itself 0.087 s) |
| A running `exograph serve` finding the push by polling, default `poll_seconds = 90` (2 pushes) | 90.5 s, 90.1 s |

The gate "push to queryable under two minutes by polling" holds here by the poll
interval alone: the wait is the 90 seconds, the indexing is not measurable beside it.
One small repository on a local disk; a remote origin, a large push and many
repositories polled in turn were not measured.

### Found and fixed on 2026-11-30

This section and the two after it are the record of 2026-11-30. Their scenarios were not
run again on 2026-12-11 except where a line says so, and their numbers are of that
day's heads.

- While a server on a new root was still indexing, `search` answered
  `{"hits": [], "more": false}` and `symbol` answered `not_found` for a name defined in a
  repository that had no index yet. Both now answer `not_indexed` and name the
  repositories (commit `66adfdf`; `docs/ASSUMPTIONS.md`, "Nothing found is not an answer
  while something is unindexed"). Seen again on 2026-12-11, for both tools, in the first
  seconds of a server started without an index.

### Found in the acceptance pass and fixed in the review pass

The review pass (the same day, after commit `9ccb31d`) fixed these; each has an entry in
`docs/ASSUMPTIONS.md` under "Fixes after the review pass". The oracle was run again on the
rebuilt root afterwards and every count in the tables of that day came out the same.

- `map` with the smallest budget (200 tokens) at `detailed` returned no child at all.
  Children are now kept before the detailed lists: the same call on `cobra` lists one
  child, `truncated: true`.
- Error messages of `links` and `read` before the first sync printed the absolute path of
  the catalog file. They now name the file (`catalog-v1.sqlite does not exist yet`), and
  a path under the root is written `<root>/...`.
- A line that calls the same function twice gave `symbol` two edges that were the same
  JSON (`cmd.Name() != a && cmd.Name() != b` in cobra's `completions.go`): an edge names
  a line, not a column. Seen once in 156 edges of one call; the two are now one edge.
  The lists were otherwise in the contract's order (depth, then repository, path and
  line of `from`) in the nine multi-repository answers checked by hand.
- Note titles were matched exactly, case included. `read {note: "refund window"}` now
  finds the note titled "Refund window" when no title matches exactly.
- A `detailed` blame of `src/memchr.rs` was 20.8 MB of JSON; it is now 164 KB, because a
  commit's detail stands once per page and its lists of files and symbols are cut at 500
  (without a flag: see `docs/ASSUMPTIONS.md`).
- `callees cJSON_Parse` at depth 5 returned one edge, because the walk stopped at the
  header prototype; it now returns 83 edges over five hops.

### A remote that never answers, after the review pass

The review's own scenario, run by hand against the release binary: a root with two small
local repositories and a third whose URL is a listener that accepts connections and never
answers, `poll_seconds = 2`, driven over MCP stdio. Before the fix nothing behind the
stalled repository was ever indexed again.

| Stalled repository is | First commit of a healthy repository searchable | A push to it, made during the server's first pass | A new vault note | Git processes left 35 s after the server closed |
|---|---|---|---|---|
| first in the config | after 30.5 s | after 2.0 s | at once | none |
| last in the config | after 0.5 s | after 32.1 s | at once | none |

The 30 seconds are git's stall limit for HTTP, paid once, in the pass that first meets the
stalled remote; `status` then lists that repository as behind. Not measured: ssh and
`git://` remotes, and more than one stalled remote.

### Found and not fixed

As of 2026-12-11, at commit `3b20cc7`. The first entry and the count of the third (84
commits over 13 of the 176 paths) were seen again on 2026-12-12 at commit `574ba44`;
the others were not looked at again.

- **`note_append` answers with a field the contract does not list.** Every successful
  answer carries `vault`, the vault written to. `AppendResult` in contract 3.2 has no
  such field and 7.6 does not add one. It is the one entry of `KNOWN` in
  `eval/session.py`. Either the contract gains the field or the binary drops it; the
  harness will fail when the answer changes, so the entry cannot outlive the decision.
- **A whole-file blame of a long file with a long history stops early.**
  `history {op: blame, path: "cJSON.c"}` on cJSON (3,206 lines, 465 commits touch the
  file) reaches the blame's limit on work (contract 7.8 row 94): 2,228 of the lines come
  back in spans marked `cut: true` on two commits of 2017-04-18, which says they are
  unchanged since then and may be older. `git blame` puts 2,215 of them on those commits
  or their ancestors, and 13 on other commits, 7 of them later ones; the text of each
  of the 13 is a line the file also has at the commit named, so the two differ in which
  of several equal lines is which. Of the 978 lines outside such spans, 934 agree with
  `git blame` and the 44 others are explained as above. The session's blame of
  `cJSON_Parse` is one of the cut spans. The contract allows this; a caller who needs
  the commit that wrote a line of such a file has to read `cut` and go to git.
- **`log` by path lists more than `git log -- <path>`** where a merge left the path as
  one parent had it: 84 commits over 13 of the 176 paths sampled (see "Tier 1"). The
  tool's description defines the list so. It also likens the default to `git log --
  <path>`, which a reader can take to mean the same list.
- `search` with scope `diffs` (or `commits` and `diffs`) over all eight repositories no
  longer fails: it answers what it scanned and names in `partial` the repository whose
  scan was cut and the commit it stopped in (contract 7.8 row 75). On this corpus that
  is always gson, whose scan stops at its limit on work, so the scope is still
  incomplete without narrowing: the same search of gson alone with `until` at that
  commit answered in 0.2 s and was `partial` again, at an older commit.
- `search` now names the repositories it could not search (`unindexed`): 3 s into the
  first pass of a server started without an index, an answer held three hits and named
  seven repositories. `symbol` still does not say what it left out: in that pass
  `definitions` of `Command` answered with the class in `click` alone while `cobra`,
  which also defines one, had no index, and the answer differed from a complete one
  only by the missing symbol.
- `read {note: "Payments"}` is `not_found` although the fixture note lists `Payments`
  under `aliases`: aliases are not indexed. The error message says so.
- The catalog file after the session's writes was 139,264 bytes beside a write-ahead log
  of 576,832 bytes; rebuilt, it was 286,720 bytes with an empty log, with identical row
  counts. The two sizes are not comparable as they stand. Not investigated.

### Not tested

- More than eight repositories, any repository over 21 MB of mirror, any private
  repository or ssh remote.
- `symbol` against a compiler-accurate oracle; `schema` and `route` edges on real code;
  attribution from `refs/notes/ai` on real history (none of the eight has such notes).
- Version 2 beyond one local caller: any chain other than `person:alex >
  agent:claude-code`, a caller without `--for`, and the hosted transport (`serve --http`
  with bearer credentials, contract 7.4). This evaluation asks over stdio as that one
  caller, started with `--as` and `--for`; it does not use `--agent`, the other
  spelling of `--as agent:<name>`.
- The server left running for hours, a fetch that fails mid-way, a forced push on a real
  remote, two clients writing at once on the real root (the fixtures cover these).
- Windows. Linux only as far as "The same checks on Linux" says: one container, aarch64,
  the checks and none of the measurements.
- `.github/workflows/eval.yml` on GitHub's runners: it has not run there.
