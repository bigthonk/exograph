# Basic Memory

Looked at on 2026-12-03 (probe) and scored on 2026-12-06. Version 1.0.0 from PyPI.
AGPL-3.0: run and described, no code copied. About 4,800 stars on 2026-12-03. Revised
2026-12-11: every statement below is from the project's own README at the tag
[`v1.0.0`][readme] or its repository at commit [`9a99b36`][main] (`main` on 2026-12-02,
after that release), read on 2026-12-11, or from the committed result file. Findings
that rested only on the unpublished probe were removed; `../README.md` says how these
pages were made.

## What its own material says

- **What it is.** Markdown notes on the user's disk, read and written by an assistant
  over MCP, with full-text and semantic search ([README][readme]).
- **Sharing between people is the cloud product.** "Basic Memory Teams" gives a team "a
  single, shared cloud workspace". The README's "Cloud vs. local" table lists the local
  install as free, on "Your disk", with cross-device sync "Manual (Git, Syncthing,
  etc.)", and both as AGPL-3.0: "Both paths use the same OSS engine and the same
  Markdown files" ([README][readme], [README at `main`][main-readme]).
- **A write can replace a note.** `bm_write` is documented as "Create notes or
  explicitly overwrite an existing target. Guard overwrites with `expected_checksum`"
  ([`docs/1.0.md`][doc10]).
- **Telemetry.** "Minimal, anonymous events to understand the CLI-to-cloud conversion
  funnel": cloud promotion impressions, cloud sign-in attempts and outcomes, and
  opt-outs, sent to the project's Umami instance. Not collected: "file contents, note
  titles, knowledge base data, PII, IP addresses, per-command or per-tool tracking".
  `BASIC_MEMORY_NO_PROMOS=1` "disables promos and all telemetry" ([README][readme]).

## Set 2

`eval/compare/results/2026-12-06/basic-memory.json`, one run of 199 questions on
2026-12-06: **115 exact**, 62,328 input tokens per exact answer.

| Group | Exact |
|---|---|
| Access | 36 of 36 |
| Authorship, chain, kind, owner | 35 of 38 (authorship 12/12, chain 7/10, kind 8/8, owner 8/8) |
| Read-set | 0 of 10 |
| As-of, current, supersession | 44 of 44 |
| History and code | 0 of 71 |

How it was set up (`eval/compare/system_basic_memory.py`, `seed_basic_memory.py`):
version 1.0.0 in Docker with no network, local `bge-small-en-v1.5` embeddings and no
model key. Three things in that set-up bear on the score:

- **Access is the deployment's doing, not the tool's.** The local version has no users,
  so each asker got a server that mounts only the projects its chain may read. Access
  is perfect by construction and says nothing about Basic Memory.
- **Authorship and time were written into the notes by the seeder**: the writer and
  chain in each observation's text, and supersession as closed `@effective` intervals.
- **No repository was mounted.** Basic Memory is not a code index, so the 71 code and
  history questions are a forced 0.

Read-sets had nowhere to go.

## Not tried

The cloud product and its team workspaces, the Postgres backend, the reranker and the
importers.

## What it means for Exograph

Basic Memory's note conventions are the ones Exograph's vault parser reads, and the two
share the claim that Markdown is the truth. With the facts written into the notes it
answered every access and time question on set 2 and nearly every authorship question,
at about three times Exograph's tokens. What Exograph adds for an organisation is what
the local version does not set out to do: an author on every line set by the server,
scopes the server enforces, a record of what a writer had read, and the code's history
beside the notes.

[readme]: https://github.com/basicmachines-co/basic-memory/blob/v1.0.0/README.md
[main]: https://github.com/basicmachines-co/basic-memory/tree/9a99b36071f37648be6549c9b812929e97717f09
[main-readme]: https://github.com/basicmachines-co/basic-memory/blob/9a99b36071f37648be6549c9b812929e97717f09/README.md
[doc10]: https://github.com/basicmachines-co/basic-memory/blob/9a99b36071f37648be6549c9b812929e97717f09/docs/1.0.md
