# Split the contract into CONTRACT.md and docs/contract/

- Date: 2026-11-30
- Decided by: the owner, at the Session 1 gate
- Status: done in the same session
- Overtaken in part on 2026-12-11: `docs/contract/tools-v1.json` was withdrawn with config
  schema 1, and the tool file is `docs/contract/tools-v2.json`
  (`2026-12-11-schema-1-withdrawn.md`).

## Decision

The owner's words: "You can split the contract, that's fine."

`docs/CONTRACT.md` came out at 1,146 lines against KICKOFF's "a few pages only", because
the DDL and the tool schemas it must contain do not fit in less. They now live in three
files that the binary and the tests can load as they are:

- `docs/contract/shard-v1.sql`
- `docs/contract/catalog-v1.sql`
- `docs/contract/tools-v1.json`

`docs/CONTRACT.md` keeps an index of the tables and tools, and is 631 lines.

## Consequences

- The contract is `docs/CONTRACT.md` together with `docs/contract/`. The gate approval and
  the freeze cover all four files.
- This decision is about where the text lives. It does not approve the contract's content.
