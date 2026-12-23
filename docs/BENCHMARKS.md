# How well it works

I built this for myself first. When friends started asking what I use, I realised I had
never measured it against anything else. So this version was planned with an evaluation
from its first day (`KICKOFF.md`), of the questions I care about: who wrote what, and
for whom; what replaced what; what was true at a given time; what a writer had read
before writing; who is allowed to see what; and the code and history underneath.

Those are probably not everyone's priorities, and the questions were written by the
same project as the tool, so read the numbers with that in mind.

The setup is 199 questions about an invented organisation (12 people, 6 agents, 529
writes) over eight public repositories. Answers are scored by exact match, with no model
as judge (`docs/EVAL.md`). Both rows use the same agent loop and the same model,
`claude-opus-5-5` at low effort, one run per question. Exograph's run is of 2026-12-18,
at commit `6bc1419`, a source build made a few hours after 0.1.0 with shorter tool
descriptions; the plain agent's rows are of 2026-12-04 and 2026-12-05, on the
same questions.

| | Exact answers | Input tokens per correct answer |
|---|---|---|
| **Exograph** | **199 / 199** | 20,562 |
| The same model with grep, file reads, directory listings and read-only git, and no shell | 180 / 199 | 7,011 |

- **Where the plain agent falls short:** it misses 19 questions, 17 of them of two
  kinds. It gets 0 of 10 on what a writer had read, for which its data holds no
  record. It gets 29 of 36 on access: it is given every note and is not told the rules,
  and in all seven misses it gave a fact the asker may not see.
- **What Exograph costs:** 2.93 times the plain agent's input tokens per correct
  answer. Shorter tool descriptions brought it down from 3.20, measured against the
  build before them on the same evening, which also scored 199 of 199. CI recomputes the
  ratio from the committed result files (`eval/compare/gate.py`) and fails if it is over
  3.15. A new measurement needs a paid run, which is made by hand and committed.
- **Other tools:** nine were run on the same questions between 2026-12-04 and
  2026-12-06, each through an adapter in `eval/compare/`. None scored on what a writer
  had read. The six that hold memory scored 0 on the code's history, and the three code
  tools scored on the memory only by answering NOT_AVAILABLE where that is expected.
  The highest total was 127 of 199. Versions, set-up and scores by question class are in
  [docs/landscape/matrix.md](landscape/matrix.md); corrections from the tools'
  maintainers are welcome in the issue tracker.
- **Not shown:** how much a score moves between runs; set 3, a harder set that is
  generated but not yet run; anything beyond eight repositories.
- **Check it:** every figure here comes out of the committed result files
  ([eval/compare/results/](../eval/compare/results/)) with no model:
  `python3 eval/compare/report.py eval/compare/results/2026-12-18 --check`, and the
  same on `2026-12-06` for the other tools. The checks
  against git itself need no model either (`docs/EVAL.md`, "How to run"): 1,519 calls
  on 2026-12-11 at commit `3b20cc7`, no mismatch.
