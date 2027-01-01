# Exograph architecture

An assistant can find a decision without having the conversation that
produced it. The note holds the decision, the evidence explains it and
a link to the earlier line records what changed.

```mermaid
flowchart TD
  A[Assistant] -->|MCP| T[Exograph tools]
  B[Browser UI] -->|Local HTTP| S[Exograph server]
  S --> T
  T -->|Read and append| V[Markdown vaults]
  T -->|Search| I[Derived indexes]
  V -->|Sync| I
  G[Git mirrors] -->|Sync| I
  T -->|Read pinned revisions| G
```

## Follow a correction

1. An assistant calls `status` to check which vaults it can use. The
   [access layer](../crates/exo_access/) evaluates the caller's identity and scope.
2. The assistant searches for a decision and reads the note. A result locates
   the original line. A code reference can identify a file at a specific commit.
3. With permission, the assistant calls `note_append` with the current checksum
   and a correction linked to the earlier line. The [write path](../crates/exo_write/NOTES.md)
   checks the request, records authorship and replaces the file atomically.
   If the checksum is stale, the assistant must read the new state first.
4. Another session can follow the correction and inspect the evidence for
   both answers. The assistant interprets the evidence. Exograph supplies
   the records through [eight tools](GUIDE.md#the-eight-tools).

## Portable release

[Release CI](../.github/workflows/release.yml) packages the Cargo binary in
[the root workspace](../crates/exograph/cargo/main.rs) with the web UI.
It reads the root configuration, Markdown vaults and Git mirrors directly.
After `exograph sync`, look under `index/rattle-v1/` for the indexer lease
(`sync.lock`), the notes index and its stamp (`vault/index`, `vault/stamp`),
and each configured repository's state and per-ref indexes under `repos/`.
See the [on-disk layout](../crates/exo_tools/NOTES.md#the-index-on-disk)
and [live activity store](../crates/exo_cli/src/events/store.rs)
(`index/events-v1.rattle`).

The release builds its own index beside any existing SQLite files. Stop the
old server before switching. Notes are readable immediately. Run
`exograph sync --no-fetch` to index existing mirrors for code queries.
Leave the old files in place. [Package tests](../packaging/test_install.py)
also exercise switching back.


## Local and hosted

In local use, assistants start the server over stdio. The embedded UI runs
with `exograph ui --open`. Local users manage their own Git commits. Programs
that can read the files directly can bypass the server's access rules.

In the [hosted preview](GUIDE.md#self-hosted-quickstart), the server checks
credentials and commits writes. The operator provides transport security.
[Tool dispatch and indexing](../crates/exo_tools/NOTES.md) describes how
sessions, repository views and commits fit together.

## What to change

| Area | Start here |
| --- | --- |
| Client behavior and file formats | [Contract](CONTRACT.md) |
| Command line and server | [CLI](../crates/exo_cli/) |
| Browser experience | [UI](../ui/) |
| Native proofs and comparisons | [Rattle](RATTLE.md) |
| Paths after the move to the root | [Migration guide](portable-cutover.md) |

The [original SQLite design](archive/sqlite-architecture.md) documents the
archived implementation. Its table definitions and locks are historical.
