# Comparison set 1: the result files of 2026-12-03

The result files behind the table of "Stage 3: first scored run, and where it stopped"
in `docs/landscape/hands-on.md`: four systems on the 22 questions of comparison set 1
(c1 to c6, h1 to h6, o1 to o10), as `run.py` wrote them, and `questions.json`, the set
as it was asked. `hands-on.md` dates the run 2026-12-03; the `when` of each file is UTC
and reads 2026-12-04. Model `claude-opus-5-5`, effort `low`, in every file.

| File | System | `when` | Rows | Exact on the 22 |
|---|---|---|---|---|
| `baseline.json` | Plain agent: grep, file reads, read-only git, a folder of notes | 2026-12-04T02:42:00Z | 30 | 19 |
| `exograph-localids.json` | Exograph, first run, repository ids built from local paths | 2026-12-04T02:03:19Z | 22 | 20 |
| `exograph.json` | Exograph, rerun with the real repository ids | 2026-12-04T02:42:40Z | 30 | 21 |
| `cognee.json` | Cognee 1.6.11 | 2026-12-04T02:25:46Z | 22 | 12 |
| `pipeshub.json` | PipesHub 1.3.0 | 2026-12-04T02:27:45Z | 22 | 14 |

`baseline.json` and `exograph.json` hold eight more rows, the identity questions a1 to
a8, added the same day for contract version 2
(`docs/decisions/2026-12-03-contract-v2.md`). Each system answered 3 of the 8.

## The Exograph rows were produced on a schema-1 root

Both Exograph files were produced on a root of config `schema = 1`: one principal, one
vault, and each session started with `--agent <name>`. That config was withdrawn on
2026-12-11, before the first release
(`docs/decisions/2026-12-11-schema-1-withdrawn.md`). The binary no longer starts on such
a root, and the code that built and asked it went with it: the Exograph half of
`eval/compare/seed.py` and the `exograph` adapter of `eval/compare/systems.py`.

Rerunning the Exograph rows needs the tree of commit `cd019a2`, the last before the
withdrawal: build the binary there, then `seed.py <run> <corpus> <binary>` and
`run.py <run> baseline,exograph` as that tree has them. These files do not record the
commit of the binary that produced them.

The plain agent's rows do not depend on it. They rerun on the current tree:
`python3 eval/compare/questions.py <corpus> > <run>/questions.json`, then
`seed.py <run> <corpus>`, then `run.py <run> baseline`. A run spends real money on the
API. The comparison sets that followed ask Exograph on a schema-2 root (`seed2.py --v2`,
the system `exograph2`); their files are in `../2026-12-06/`.

## Recompute the table

No model, no network. From the repository root:

```sh
python3 eval/compare/report.py eval/compare/results/2026-12-03 --check
```

It prints the totals of every row of each file, 30 for the two files that hold a1 to a8,
and scores every stored answer again. The table in `hands-on.md` is over the 22
questions only: leave out the rows whose `id` starts with `a`. Recomputed that way on
2026-12-12, every figure of that table (exact answers, tool calls, input and cached
tokens, output tokens, seconds) comes out of these files as published, and `--check`
finds every stored score unchanged.

## What was changed before publishing

The e-mail addresses of two commit authors, quoted in four final messages (two in
`exograph.json`, two in `exograph-localids.json`), were replaced by `[email removed]` on
2026-12-11. Nothing else was changed, and the withdrawal of schema 1 changed no byte of
these files.
