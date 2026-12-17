# Exograph is memory for an organisation, and the tenancy rule is reopened

- Date: 2026-12-03
- Decided by: the owner
- Status: in effect. Its tenancy question is answered by `2026-12-03-scopes-identity-agents.md`

## Decision

The target is the shared memory of an organisation, written and read by many people and
agents, and not the memory of one person. `docs/VISION.md` records it. The owner's words:
"Memory is the thing to solve, but one of the problems, I believe, of these tools is that
they solve it for an individual." And on access: "It would obviously have to have a sort
of baked-in role-based access control, with the user being able to have essentially
private memories."

## Consequences

- KICKOFF's tenancy decision, "one root and one process per data owner; no shared index",
  is reopened. It still describes what the code does. It does not say how private and
  shared memory combine, and nothing replaces it until a later decision note does.
- `docs/CONTRACT.md` is still a draft. Its line "one root per data owner" and the
  `principal` field stay as they are until the access model is designed; that design is
  a contract change and needs its own note.
- The evaluation needs question classes for the organisational case: many authors, facts
  that one author wrote and another contradicted, what was known at a given time, and
  what a writer had read. None exists in `eval/` today.
- Comparisons with other tools (`docs/landscape/`) are made against the organisational
  case first.
- No code changes follow from this note alone.
