# Ideas

Ideas worth coming back to, not yet planned. The [evaluation rule](../CONTRIBUTING.md#the-evaluation-rule) still applies: an idea becomes
work only with a failing evaluation question that it would fix. Each entry says what that
question could be.

## Read less code by using its structure

- Raised by: the owner, 2026-12-03.
- The idea: an agent with grep reads whole files and long match lists to find the few
  lines it needs. A syntax tree, and the code seen as a graph of definitions, calls,
  imports and dependencies, should let it read far less: a symbol's signature and
  outline instead of its file, the callers of a function instead of every match of its
  name, the path between two symbols instead of the files in between. It should also
  give a better understanding of the codebase as a whole.
- What exists today: Exograph parses ten languages with tree-sitter and indexes symbols,
  references by name, links across repositories through manifests, and touched symbols
  per commit (`symbol`, `map`, `links`, `history`). It does not yet use them to cut what
  an agent reads, and its references are by name, not resolved calls.
- What was measured: on the six code questions of the 2026-12-03 run the plain agent
  was cheap. It read 5,727 characters of tool results in 12 calls, about 4,300 input
  tokens per question. Exograph read less (4,570 characters in 8 calls) but spent about
  15,400 input tokens per question, almost all of it its own tool definitions. Those
  questions are lookups ("which file defines X"), which grep does well. The gain the
  idea describes would show on questions that need understanding: what a change to a
  function affects, how a request flows from an entry point, what a module depends on.
  The current set does not ask any.
- The failing questions it needs: understanding questions on the corpus with answers
  checkable from code (the callers of a function across repositories, the functions on
  the path from an entry point to a call, the symbols a commit's change reaches),
  scored on correctness and on **tokens per correct answer** against the plain agent.
- In tension with: decision 7 of `docs/landscape/reviews/2026-12.md`, which recommends
  no more code depth. That recommendation rests on lookup questions only. This idea is
  the case for testing it on harder ones before deciding.
  On 2026-12-05 decision 7 was deferred to this entry
  (`docs/decisions/2026-12-05-access-audit-sso-stay-open.md`): code depth stays as built
  until such questions exist.
- Others to learn from: codebase-memory-mcp (MIT) builds a call graph across languages in
  seconds (`docs/landscape/tools/codebase-memory-mcp.md`); Cognee and PipesHub build code
  graphs too.
