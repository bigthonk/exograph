# Contract version 2 is frozen as built

- Date: 2026-12-05
- Decided by: the owner, accepting the recommendations D1, D7 to D11, D14 and D15 of
  the decision list of 2026-12-04 (checked against `main` at a513b2d)
- Status: in effect
- Overtaken in part on 2026-12-11: config schema 1 is withdrawn, so D8's "Schema 1 keeps
  `mixed`" no longer applies (`2026-12-11-schema-1-withdrawn.md`). Records, commits and
  answers that carry `mixed` are still read as they are.

## Decision

`docs/CONTRACT.md` section 7 and the choices 15 to 57 of its table 7.8 are ratified as
built, and the contract is frozen at version 2. The code, the tests and the access
evaluation (54 of 54 on set 2) already run on it, so revising it first would only have
made churn. Version 2 keeps version 1 wherever section 7 is silent, so the freeze
covers sections 0 to 6 as well; this note reads the owner's "ratify and freeze as v2"
that way, since no earlier note records the Session 1 approval of version 1.

What is not built is still in the contract and says so: the hosted-mode vault commits
of 7.7.

## Settled at the freeze

Each is a row of table 7.8.

- **D8, `mixed`.** `kind = "mixed"` is refused for an agent in a schema-2 config. A
  person working through an agent is the chain `person:<name> > agent:<name>`, which
  already says more than the kind did. Schema 1 keeps `mixed`, and records, commits and
  answers that carry it are read as they are, since dropping a value that was accepted
  would break the contract.
- **D14, the read-set.** It keeps recording every location the server served to the
  session, concise hits included, and anchors keep their one strict form, which is what
  keeps line ids stable. The field is named for what it holds: `served`, in the write
  log and in `note_append` at `detailed`. Log lines written before carry `read_set` and
  are read as written; the log is never rewritten.
- **D15, small gaps.**
  - `internal` is the ninth error code: the server failed, not the request.
  - `status` counts `rejected_authors` under `vault`, only in the vaults the caller
    reads, as 5.1 always said it would report them.
  - A `Link` from an observation line carries `by: { actor, kind }`, as a search hit
    does, so one `links` call tells a person's line from a model's.
  - The cross-repository resolvers `openapi` and `generated-client`, and the commit
    signal `agent-trace`, were named and never built. They are removed. An OpenAPI
    document still provides routes (`api.source = 'openapi'`), which are matched by
    `route-literal`.
  - The rest is ratified as behaviour: `resolved` lists each `ref` and `commit` given as
    well as each `When`; `map` has no cursor; after its first character an agent name
    may hold letters of either case; an argument that does not apply is accepted when it
    equals its default; an unknown tool is `invalid_argument` on `tool`.
- **D7, roles inside a vault.** None in version 2. The vault is the boundary, and a fact
  that only some members may read goes in a narrower vault. A read-only grant waits for
  an evaluation question that fails without it.
- **D9, a departed owner's agent.** An agent whose owner left and that has no team is
  suspended, and its vault is sealed: no chain reaches it, and its unfinished work stays
  as written. Naming a new owner restores access. It fails closed.
- **D10, revoked credentials.** Deferred. Lines written under a credential that is
  later revoked are not flagged; their write-log entries keep the credential's id, so
  the flag can be added later (as `revoked` on the author in answers) without losing
  anything.
- **D11, erasing a line.** Not in version 2 and not in v0.1. A line written is in the
  vault's git for good. A private vault is a separate repository, so what is written
  there never enters a shared vault's history.

## Consequences

- Any further change to `docs/CONTRACT.md` or `docs/contract/` needs a decision note.
- `docs/decisions/2026-12-03-contract-v2.md` is marked ratified.
- The first public release bar's item 1 ("the contract is frozen") is met once the
  README says which parts are stable.
