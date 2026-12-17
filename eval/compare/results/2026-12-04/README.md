# Comparison set 2: the 64-question sample of 2026-12-04

The result files behind the table "History: the 64-question sample of 2026-12-04" in
`docs/landscape/matrix.md`: four tools on the 64 questions `run.py --sample 64` takes
from set 2 (four per class, default seed), before the full runs of
`../2026-12-06/`. Timestamps are UTC, from each file's `when`. Model `claude-opus-5-5`,
effort `low`.

| File | System | `when` | Exact | Input tokens | Input tokens per exact answer |
|---|---|---|---|---|---|
| `krimto.json` | Krimto | 2026-12-04T06:24:03Z | 25 of 64 | 581,497 | 23,260 |
| `pipeshub2.json` | PipesHub | 2026-12-04T06:24:49Z | 25 of 64 | 5,277,254 | 211,090 |
| `cognee2.json` | Cognee | 2026-12-04T06:28:05Z | 22 of 64 | 2,067,801 | 93,991 |
| `cbm.json` | codebase-memory-mcp | 2026-12-04T04:24:08Z | 18 of 64 | 1,562,673 | 86,815 |

Cognee and PipesHub were set up differently for the full runs (`docs/landscape/matrix.md`,
"Set-up handicaps"), so their sample rows are not a subset of their full-run files.
Krimto's and codebase-memory-mcp's are: 57 of each tool's 64 rows here are also rows of
`../2026-12-06/krimto.json` and `../2026-12-06/cbm.json`.

## Recompute the table

No model, no network. From the repository root:

```sh
# The four columns of the sample table for these tools, by question group.
python3 eval/compare/report.py eval/compare/results/2026-12-04 \
    --questions eval/compare/results/2026-12-06/questions.json --check

# The Exograph and plain-agent columns: full-run rows kept to the sample's questions
# (the rows of exograph2-wave3 and baseline).
python3 eval/compare/report.py eval/compare/results/2026-12-06 --sample 64
```

Recomputed on 2026-12-11, every cell of the sample table comes out as published.

## How each file was put together

Worked out on 2026-12-11 by matching every row to the lines of the run logs, which are
not published.

- `cbm.json`: one run of the 64 questions. Sixteen code and history questions
  (c2 c3 c4 h5 k01 k08 k09 k13 k15 k19 k20 k27 k35 k37 k38 k39) were asked as `alice`,
  the asker before commit `6222a45` made it `amara`; the tool has no identities.
- `krimto.json`: 36 rows of the first run, 16 of a rerun of those code and history
  questions as `amara`, 12 of a rerun of the writer questions after they were reworded
  to ask for the writer's name (commit `d19036a`).
- `cognee2.json` and `pipeshub2.json`: 52 rows of the first run and 12 of the rerun of
  the writer questions.

The question file of that day was not kept beside the results. Each row holds its
expected answer, and `--check` finds every stored score unchanged against the set of
`../2026-12-06/questions.json`. The expected answers of the read-set questions g072 and
g076 are those of the answer-key fix of commit `6db753e`, which is later than every
`when` here: the files were scored again after it, without a new run.

## What was changed before publishing

As for `../2026-12-06/`: the `questions` field, which held an absolute path, is now
`<run dir>/questions.json`. These four files held no e-mail address outside the invented
`.example` domains. Every other byte is as written by the run. `pipeshub2.json` quotes
two record links on `localhost`, from the throwaway deployment of that run; they are
left as written.
