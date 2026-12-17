# Five blockers to the first public release are fixed before it

- Date: 2026-12-11
- Decided by: the owner, on an audit of the repository made the same day
- Status: in effect

## Decision

An audit read the repository as a stranger would on the day it becomes public. Ten
agents took five areas (a first hour from a fresh clone, security and history, every
public claim, release engineering, and the field), and a second agent tried to refute
each finding. Five findings were confirmed as blockers. The owner's words on them and
their proposed fixes: "Your blockers and the proposed fixes make good sense go ahead
and do that."

1. **`docs/ARCHITECTURE.md` did not describe what was built.** It was the research
   written before the build. It is replaced by a description of the system as built,
   checked against the code and the contract. The research is kept, trimmed of its
   planning material, as `docs/archive/2026-11-design-research.md`.
2. **The comparison tables could not be recomputed.** The result files of every run
   behind them are committed under `eval/compare/results/`, with the commands that
   recompute each row, and CI runs the token gate on them.
3. **The checks against git failed at the current commit.** `eval/` is brought to
   contract version 2, fails on any mismatch, and runs weekly in CI. `docs/EVAL.md`
   holds numbers measured on 2026-12-11.
4. **Statements about other tools rested on probes a reader cannot check.** In
   `docs/landscape/` a statement about a named project stays only if the project's own
   public material supports it, with a link pinned to a commit or release, or if the
   committed result files reproduce it. The README's table is cut to Exograph and the
   plain agent.
5. **The README promised hand edits.** It now says what happens to a line typed by
   hand, how a person writes, and how existing notes are brought in.

## Consequences

- **One sentence of the frozen contract changed.** The preamble of `docs/CONTRACT.md`
  said the reasons behind each shape are in `docs/ARCHITECTURE.md`. It now names the
  archived research, which is what "the architecture" means throughout that file. No
  rule, table or shape changed, and contract version 2 stays frozen.
- **One earlier decision note was edited.** `2026-12-03-scopes-identity-agents.md`
  repeated probe findings about named tools that item 4 removes; they are removed or
  reworded there, with a dated line saying so.
- **Not decided here:** whether a line with no stamp should resolve to an unknown
  author instead of the note's frontmatter author, and whether prose in a note should
  be searched. Both change the contract and need their own note. The README lists the
  present behaviour as a limit under review.
- **Not decided here:** `note_append` returns a `vault` field that the contract does
  not list. The evaluation carries it as its one known difference and fails as soon as
  the answer changes.
