# Access control, audit and SSO stay in the Apache-2.0 core

- Date: 2026-12-05
- Decided by: the owner, accepting recommendation D17 of the decision list of
  2026-12-04, on decisions 4, 7 and 8 of `docs/landscape/reviews/2026-12.md`
- Status: in effect

## Decision 8: what stays open

Access control, audit and single sign-on are part of the Apache-2.0 project, and are
never held back for a paid or hosted edition. That covers what exists today (identities
and chains, vaults per scope, reach, credentials, the write log with its read-set, and
`status`) and what is still to come, single sign-on included.

`docs/VISION.md` already says access control "is not left to a hosted edition". This
note makes it a promise and extends it to audit and SSO. The review found the opposite
in the field: PipesHub keeps audit logs, group permissions and SSO in its enterprise
edition, Sourcebot gates features by licence, and Basic Memory and Graphiti keep shared
use in paid products. An organisation's memory that is open source all the way down is
the clearest difference Exograph has.

Consequences:

- A contribution or change that moves any of these out of the core, or makes them
  depend on something that is not Apache-2.0, needs a new decision by the owner.
- Hosting the server for others, support, and services remain open questions; this note
  does not decide them.

## Decision 4: conflicting facts

Explicit supersession only. A writer replaces a line by naming its line id (a
supersession pointer, contract 4.4); no model decides, and the server does not try
to detect that two lines disagree. Two current lines that differ are both returned.
Detecting conflicts without a model can be reopened when an evaluation question fails
without it.

## Decision 7: code depth

Deferred to `docs/IDEAS.md` ("Read less code by using its structure"). Code depth stays
as built (tree-sitter symbols, references by name, manifest edges, history), and effort
goes to memory, attribution, time and access. The idea of using structure to cut what an
agent reads comes back when understanding questions exist that fail without it.
