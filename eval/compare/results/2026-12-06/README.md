# Comparison set 2: the result files of 2026-12-06

These files cover eleven systems on the 199 questions of comparison set 2.
The README, website and [benchmark guide](../../../../docs/BENCHMARKS.md) use the
[December 18 build](../2026-12-18/) for Exograph and this archive for the other
ten systems. Each row holds the question id and class, who asked, the expected
answer (`want`), the answer given (`given`), the score, token totals and seconds.
All but the reconstructed Cognee rows also hold the final message (`text`) and
the tool calls with their arguments.

All timestamps are UTC, from each file's `when`, which `run.py` sets when it writes the
file. Model `claude-opus-5-5`, effort `low`, in every file.

## Recompute the published numbers

No model, no network, Python standard library only. From the repository root:

```sh
# Recompute exact answers, input tokens per exact answer, the six question groups
# and correct abstentions. Check both archives and the three published comparisons.
python3 eval/compare/report.py eval/compare/results/2026-12-06 --check
python3 eval/compare/report.py eval/compare/results/2026-12-18 --check
python3 eval/compare/publish.py

# The token gate: Exograph against the plain agent. Printed "ratio 3.12, limit 3.50: pass"
# when the limit was 3.5; since 2026-12-18 the limit is 3.15 (../2026-12-18).
python3 eval/compare/gate.py eval/compare/results/2026-12-06

# The same for the earlier build of the same day: ratio 3.09.
python3 eval/compare/gate.py eval/compare/results/2026-12-06 --system exograph2-wave3

# The Exograph and plain-agent columns of the matrix's 64-question sample table: the
# full-run rows of exograph2-wave3 and baseline, kept to the sample's questions.
python3 eval/compare/report.py eval/compare/results/2026-12-06 --sample 64

# The tests, which hold the published numbers against these files.
python3 eval/compare/report_test.py
```

`report.py` rounds input tokens per exact answer to the nearest token, as the README
does; `gate.py` rounds down (7,010 for the plain agent, 7,011 in the README).

Recomputed on 2026-12-11, on the tree of commit `3b20cc7` with these files added: every
exact-answer count and every token figure of the README table and of the set-2 tables of
`docs/landscape/matrix.md` comes out of these files as published. Set-up times, CPU and
the tools' own model calls are not in these files.

## The files

| File | System | Version | `when` | Exact | Input tokens |
|---|---|---|---|---|---|
| `exograph2.json` | Exograph | the build of pull request #10 (see "The Exograph build") | 2026-12-06T22:21:46Z | 198 | 4,330,073 |
| `baseline.json` | Plain agent: the same model with grep, file reads, directory listings and read-only git | `Baseline` in `eval/compare/systems.py` | 2026-12-05T19:07:47Z | 180 | 1,261,914 |
| `cognee2.json` | Cognee | 1.6.11, cognee-mcp main-f63e43e | 2026-12-06T22:17:39Z | 127 | 5,408,964 |
| `pipeshub2.json` | PipesHub | 1.3.0 | 2026-12-06T19:43:24Z | 115 | 13,241,768 |
| `basic-memory.json` | Basic Memory | 1.0.0 | 2026-12-06T18:36:49Z | 115 | 7,167,718 |
| `krimto.json` | Krimto | 0.2.47 image (its health check reports 0.2.46) | 2026-12-06T17:58:10Z | 83 | 1,781,583 |
| `mms.json` | mcp-memory-service | 13.2.1 | 2026-12-06T18:43:23Z | 83 | 8,142,924 |
| `sourcebot.json` | Sourcebot | v4.17.4 | 2026-12-06T18:11:39Z | 75 | 3,829,562 |
| `graphiti.json` | Graphiti | graphiti-core 0.32.1, MCP server 1.1.5 | 2026-12-06T20:17:25Z | 51 | 10,214,018 |
| `cbm.json` | codebase-memory-mcp | 0.12.1 | 2026-12-06T18:16:14Z | 47 | 4,747,193 |
| `zoekt.json` | Zoekt | image `ghcr.io/sourcegraph/zoekt:latest` as pulled on 2026-12-06 | 2026-12-06T18:25:03Z | 42 | 538,344 |

Versions are those the run notes record. The notes, the seeded stores and the run logs
are not published, except Cognee's two logs below.

Other files:

- `exograph2-wave3.json`: Exograph's earlier full run of the same day
  (2026-12-06T17:03:44Z), 199 of 199 at 4,311,031 input tokens. The benchmark guide and the
  matrix cite it as the earlier build.
- `exograph2-chain-reworded-run1.json` and `-run2.json`: the ten chain questions asked
  again after they were reworded, on the store the final run used
  (2026-12-07T00:15:37Z and 00:16:26Z). 10 of 10 each, 162,166 input tokens each.
- `questions.json`: the question set as the runs of 2026-12-06 asked it. It is byte for
  byte `eval/compare/sets/set2-questions.json` at commit `0c6cfb1`. The tracked set has
  since had the text of its ten chain questions reworded (commit `135a332`); ids, askers
  and answers are the same. The two chain-only runs used the reworded text. Rows kept
  from earlier partial runs are listed below.
- `cognee2.run-wave4.log.txt` and `cognee2.run-wave4-resume.log.txt`: the logs of
  Cognee's two runs, which `cognee2.json` names in its `note` as `run-wave4.log` and
  `run-wave4-resume.log`.

## Which files are one run, and which are merged

`run.py` replaces only the rows it ran when it is given a subset, and writes one `when`
for the file. On 2026-12-11 every row was matched, by its tool calls, input tokens,
output tokens and seconds, to the lines of the run logs. Eight files are one run of 199
questions. Four are not.

**One run of 199 questions:** `exograph2.json`, `exograph2-wave3.json`,
`pipeshub2.json`, `basic-memory.json`, `mms.json`, `sourcebot.json`, `graphiti.json`,
`zoekt.json`. Each file's 199 rows match the 199 lines of one log.

**`baseline.json`: four partial runs, 2026-12-04 to 2026-12-05.**

- 130 rows match a run of the 135 questions outside the 64-question sample, logged at
  about 2026-12-05T03:31Z.
- 12 rows (g034 g045 g046 g047 g048 g052 g054 g059 g084 g089 g090 g092) match a rerun of
  the sample's writer questions, logged at about 2026-12-04T06:23Z, when those questions
  were reworded to ask for the writer's name (commit `d19036a`).
- 8 rows (g014 g015 g099 g102 g111 g114 g122 g125) match no log that was kept. They are
  the eight questions reworded in commit `0c6cfb1` (2026-12-05T19:04:32Z), and the
  file's `when` is three minutes later.
- 49 rows, the rest of the sample, match no log that was kept. Sixteen of them
  (c2 c3 c4 h5 k01 k08 k09 k13 k15 k19 k20 k27 k35 k37 k38 k39) were asked as `alice`,
  the asker of the code and history questions before commit `6222a45`
  (2026-12-04T05:43:05Z) made it `amara`. The plain agent has no access control, so the
  asker changes only the name in its prompt. Row h5 stores its overlap unrounded.

**`krimto.json` and `cbm.json`: 142 rows of 2026-12-06 and 57 of 2026-12-04.** Each was
first run on the 64-question sample (`../2026-12-04/`). On 2026-12-06 the 135 other
questions were run, with seven of the sample's again: g102, g122 and g125, reworded in
`0c6cfb1`, and the sample's four read-set questions (g072 g074 g075 g076), after a fix
to the read-set answer key. The other 57 sample rows were kept. Their scores are the
ones logged when they ran, and `report.py --check` gives the same against the set as it
stands here.

- Krimto: of the 57, 16 are the code and history questions asked again as `amara` and
  12 the writer questions asked again after their rewording, both on 2026-12-04.
- codebase-memory-mcp: neither rerun was made. Its 57 kept rows hold the same sixteen
  questions asked as `alice`, and eleven writer questions in the wording of before
  `d19036a` (it scores 0 on all eleven). It has no identities and no memory.

**`cognee2.json`: 150 rows rebuilt from a log, 49 from a second run.** The first run
stopped at g096 when the API credit ran out, and `run.py` writes its file only at the
end. The 150 rows it had answered (up to g095) were rebuilt from
`cognee2.run-wave4.log.txt`: they have the score, tool-call count, input and output
tokens, seconds and answer as logged, and no final message, no call list, no turn count
and no cached-token count (stored as 0). No logged answer reaches the 90 characters at
which the log cuts an answer. The other 49 rows are the run of
`cognee2.run-wave4-resume.log.txt`.

Each of the twelve files of 199 rows holds the same 199 ids and the same expected
answers. No question has two rows: a rerun replaced the row it reran.

## The Exograph build

Neither Exograph run recorded the commit of the binary it used: **not recorded**. What
the repository's history shows:

- `exograph2.json` was written at 2026-12-06T22:21:46Z (its `when`). Pull request #10
  was merged as `e1e8259` at 2026-12-06T22:22:27Z, 41 seconds later. The head of its
  branch, `af8ca06`, was committed at 21:54:22Z and has the same tree as the merge.
- `exograph2-wave3.json` was written at 2026-12-06T17:03:44Z. Commit `a825ec3`
  published that run 15 seconds later; its parent is `70b04d7`, committed at 16:38:18Z.

This places each run against the history. It does not show which commit the binary was
built from, or when. The binary of the two chain-only runs is not recorded either.

## What was changed before publishing

The files are copies of the run folders' files, changed in two ways and no other:

- The `questions` field held the absolute path of the question file on the machine
  that ran the set. It is now `<run dir>/questions.json`, the form `run.py` has written
  since 2026-12-06. The same placeholder replaces the run folder in the two logs.
- E-mail addresses that are not at an invented `.example` domain are replaced by
  `[email removed]`: 42 in the final messages of `exograph2.json`,
  `exograph2-wave3.json`, `sourcebot.json` and `baseline.json`. They were the addresses
  of commit authors in the eight public repositories, quoted by the model beside the
  name the question asked for. No stored answer held one.

Every other byte is as written by the run. A comparison of each file with its original
found every field but `questions` and `text` identical, and `report.py --check` gives
the same scores before and after. No key, token, password or container id was found in
the files.
