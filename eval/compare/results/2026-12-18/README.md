# Comparison set 2: shorter tool descriptions, 2026-12-18

Two Exograph runs of the 199 questions of comparison set 2, made side by side to measure
contract row 97, the shorter tool descriptions
(`docs/decisions/2026-12-17-shorter-tool-descriptions.md`):

| File | Build | Exact | Input tokens | Input tokens per exact answer | Ratio to the plain agent |
|---|---|---|---|---|---|
| `exograph2.json` | branch `shorter-tool-descriptions`, commit `6bc1419` | 199 of 199 | 4,091,792 | 20,562 | 2.93 |
| `exograph2-main.json` | `main` at `8001313`, the control | 199 of 199 | 4,467,556 | 22,450 | 3.20 |

The two builds differ only in three documents, and of those only `docs/contract/tools-v2.json`
is compiled into the binary. With `note_append` hidden,
as the adapter hides it, the control sends 11,624 characters of tool definitions a turn
and the branch 9,284. On the 151 questions that took the same number of turns in both
runs, the branch spent a median of 731 fewer input tokens a turn (mean 797).

Both runs ran at the same time and finished within two minutes of each other (each
file's `when`, UTC; the
evening of 2026-12-17 in the Pacific time zone), with model `claude-opus-5-5` at effort
`low`, on the run directory of the published 2026-12-06 run copied as it was (its
`exo-root-v2` index and `workspace`, over the same local corpus). The questions are
those of that run: `questions.json` is the same file as in `../2026-12-06`, the wording
before the chain questions were changed, which is the wording every other tool was run
on. `baseline.json` is the plain agent's file of `../2026-12-06`, copied so that
`gate.py` can read this folder; the plain agent was not run again.

The other tools were not run again: nothing of theirs changed. Their result files are in
`../2026-12-06`, on the same questions.

## Recompute

```sh
python3 eval/compare/report.py eval/compare/results/2026-12-18 --check
python3 eval/compare/gate.py eval/compare/results/2026-12-18                          # ratio 2.93
python3 eval/compare/gate.py eval/compare/results/2026-12-18 --system exograph2-main  # ratio 3.20: over the limit, exits 1
```

## What the two runs show and do not show

- The cut saves tokens on every question group but access, which is level, and costs no
  accuracy: both builds answer all 199.
- Two runs are not a measure of run-to-run spread. The control spent 2.7% more per exact
  answer than the published run of 2026-12-06 (21,869), on a later build; the branch
  spent 8.4% less than the control.

## What was changed before publishing

As for `../2026-12-06`: e-mail addresses that are not at an invented `.example` domain
are replaced by `[email removed]`, 16 in the final messages (`text`) of each file. They
were the addresses of commit authors in the public repositories, quoted by the model
beside the name the question asked for. No stored answer held one. Every other field is
as `run.py` wrote it, and `report.py --check` gives the same scores before and after.
