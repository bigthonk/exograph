# Shorter tool descriptions

- Date: 2026-12-17
- Decided by: the owner, on a recommendation put the same day ("yeah go ahead")
- Status: in effect; measured on 2026-12-18 (below)

## Why

A client sends every tool's name, description and input schema to the model on every
turn. In the set-2 run of 2026-12-06 (`docs/EVAL.md`, "Token gate") Exograph spent
21,759 input tokens per question over 3.04 turns, about 7,170 a turn. The plain agent
spent 1,965 a turn. The eight tool definitions were 15,276 characters as `tools/list`
serves them, about 4,500 tokens: most of the difference. Answers make up the rest (4,359
characters a call against the plain agent's 1,085). Review decision 6 of
`docs/landscape/reviews/2026-12.md` already asked for shorter descriptions.

## Decision

The descriptions in `docs/contract/tools-v2.json` keep what a caller needs to make a
call: which parameters go with which `op` or target, what is required, what the
defaults are, and the formats of ids and points in history. They drop:

- rules the server enforces with an error that names the field, already in the contract
  (the `path` glob bounds, the 20 sources and 65,536 bytes of a line, the write reach,
  an ambiguous note name);
- descriptions of answers the answer itself shows (resolver and tier on each edge, the
  notes search's limit of 100,000 lines, that `note_append` runs `git init` and never
  commits);
- the detail of how a date resolves, kept to one sentence: a bare date includes its
  whole day as either bound.

Where a description was the only place a rule was stated, the rule moves word for word
to `docs/CONTRACT.md` section 3.1, which is as normative. Contract row 97 records this.
No parameter, type, default, bound or pattern changed, and neither did any answer or
error, so the code is unchanged and so is every test.

`tools/list` now serves 12,205 characters, 20% fewer. The text of the descriptions went from
7,898 characters to 4,948 (37% less); the rest is schema that a call needs (names, types,
enums, defaults, patterns).

## Measured

On the owner's instruction, before merging: both builds on the 199 questions of
comparison set 2, side by side on the same evening, on the run directory and questions
of the published 2026-12-06 run (`eval/compare/results/2026-12-18/`).

| Build | Exact | Input tokens per exact answer | Ratio to the plain agent |
|---|---|---|---|
| Shorter descriptions (`6bc1419`) | 199 of 199 | 20,562 | 2.93 |
| Before them, `main` (`8001313`) | 199 of 199 | 22,450 | 3.20 |

8.4% fewer input tokens per exact answer and no loss of accuracy. Every question group
got cheaper except access, which is level. On the questions that took as many turns in
both runs, the saving is a median 731 tokens a turn, close to the estimate of about 850
made before the run.

Against the other tools of `docs/landscape/matrix.md`, whose rows of 2026-12-06 stand
since nothing of theirs changed: Exograph now spends fewer input tokens per exact answer
than any of the memory tools (Krimto, the nearest, 21,465 for 83 exact). Only Zoekt
(12,818, 42 exact, code only) and the plain agent spend less.

The token gate is lowered from 3.5 to 3.15, so the build before this change would fail
it (`eval/compare/gate.py`). The README, the matrix and `docs/EVAL.md` give the new
figures, and keep the 2026-12-06 run as an earlier row.

## Not done here

A further cut would need fewer parameters or smaller answers, and both change what a
tool does. They are for the owner to decide, each with an evaluation question.
