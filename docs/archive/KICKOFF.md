# Original Exograph project brief

> Historical record. For current guidance, see [Contributing](../../CONTRIBUTING.md) and the [architecture](../ARCHITECTURE.md).

You are helping build Exograph, an open-source, MCP-first, code-aware memory engine. The owner has limited hours: he reviews and decides; you implement. This file governs how you work. `docs/ARCHITECTURE.md` describes the system as built. The design research written before the build, and the evidence behind it, is `docs/archive/2026-11-design-research.md`; where it and this file disagree, this file wins and you say so. `docs/VISION.md` says what the project is for: the shared memory of an organisation, not of one person.

## What we are building, in six lines

- One Rust binary. Local over stdio first; hosted over HTTP later.
- Two sources of truth, both in git: a Markdown vault (immutable sources plus assistant-written notes made of dated, provenance-tagged observation lines) and bare mirrors of code repositories.
- Everything else is a disposable index: one SQLite file per repository plus a catalog, keyed by git object IDs. Deleting the index directory and rebuilding must always be safe.
- No LLM in the indexing path. Models are spent at query time only.
- Eight MCP tools: `search`, `read`, `symbol`, `map`, `history`, `links`, `note_append`, `status`. Tools return locations (repo, path, lines, symbol, commit), never prose summaries.
- Authorship is a second axis beside provenance: immutable author records, a `by:name@id` stamp on each line, and a server-recorded read-set on every write.

Target scale: hundreds of repositories, dozens of languages, fresh within minutes of a push.

## Naming

- Project, Rust package and binary are all `exograph`. The owner reserves the package name on the registry himself; do not publish anything. Every `Cargo.toml` in the workspace carries `publish = false` until the owner removes it, and you never run `cargo publish` or `cargo login`.
- Never name a binary, alias or package `exo`. An unrelated open-source Rust project (exograph.dev, a GraphQL backend framework) uses `exo` for its CLI and holds the `exograph` GitHub organisation. Say "unrelated to exograph.dev" once in the README.
- MCP server name: `exograph`.

## Rules that do not bend

1. **Scope.** Do the session's task and nothing else. No new features, tools, modules or dependencies without asking. The previous version of this project grew to 36 components; the cap here is ten modules (`git`, `text`, `syntax`, `history`, `vault`, `store`, `mcp`, plus reserved `embed` and `forge`).
2. **No feature without a failing evaluation question.** If nothing in `eval/` needs it, it does not get built.
3. **Stop at review gates.** Each session below names its gates. At a gate, summarise what you did, show the numbers, list open questions, and wait.
4. **Licences.** The project is Apache-2.0. No AGPL, GPL or LGPL code, no source-available code. Run `cargo deny` in CI. Verify a dependency's licence from its own repository before adding it, and record it in `docs/DEPENDENCIES.md`. Basic Memory is AGPL: use its Markdown conventions as a format reference only and copy none of its code.
5. **Data.** Public repositories and synthetic fixtures only. Never read, copy or index the owner's real vault or any private or proprietary code in this repository's tests, fixtures or docs. The fixture vault under `fixtures/vault/` is invented content in the real format.
6. **Git.** Commit locally in small commits with clear messages. Do not push, force-push, rewrite history or create remotes without being asked.
7. **Honest numbers.** Report measurements as measured, including failures. Label estimates as estimates. If something could not be built or tested, say so plainly.
8. **Tests carry correctness.** The owner will not catch subtle Rust bugs by reading. Every module ships with tests, and the standing integration test is: delete the index, rebuild, and get identical answers.
9. **If you notice you are following a rule you invented for yourself that is slowing the work, stop and say so.** Do not silently narrow or expand the task.

## Not doing (yet)

Human UI. Embeddings (the table and fusion point are reserved; the work is stage 5). A graph database. Index-time summaries or any LLM-extracted structure. Agent-written SQL as a tool. LSP servers or build-integrated indexers inside the binary. A Writers page, dashboards, review queues or anything else from the previous system.

## Decisions already made

| Decision | Choice |
|---|---|
| Language | Rust, one static binary |
| Store | SQLite with FTS5 |
| Parsing | tree-sitter, runtime and grammars vendored and pinned together |
| Git | `gix` for local reads; system `git` subprocess for fetch and ls-remote |
| MCP | Rust MCP SDK (`rmcp`), stdio first |
| Text index | FTS5 trigram behind a narrow trait; replaced by owned trigram postings if it fails the gates below |
| Master copy of knowledge | Files in git, never the database |
| Tenancy | One root and one process per data owner; no shared index. Replaced on 2026-12-03: one vault per scope (person, team, organisation), each its own git repository, served by one process; see `docs/decisions/2026-12-03-scopes-identity-agents.md` |
| Licence | Apache-2.0 with DCO sign-off |

Unverified and yours to check before first use: the licences of `rusqlite`, `rmcp`, `regex` and `gix` (and any MPL crate `gix` links statically).

## Session plan

Work one session at a time. Do not start a session until the owner says the previous gate passed.

### Session 1: scaffold and contract

1. Create the Cargo workspace, `LICENSE` (Apache-2.0), `README.md` stub, `deny.toml`, a CI workflow (build, test, clippy, fmt, cargo-deny), `docs/DEPENDENCIES.md`, and an empty `docs/decisions/` folder.
2. Propose a project permission allowlist for the commands you need (cargo, read-only git, ripgrep), so later sessions do not stall on prompts. The owner approves it.
3. Write `docs/CONTRACT.md`, a few pages only:
   - on-disk layout of a root (config, vault, mirrors, index);
   - SQL DDL for every table in the data model of the design research;
   - the eight tool signatures as JSON Schema, with response shapes at two verbosity levels;
   - the vault line grammar, including `code://host/org/repo/path#symbol@commit` anchors and the `by:name@id` stamp;
   - the author record and write-log formats.

**Gate:** the owner reviews and approves `docs/CONTRACT.md`. After approval it is frozen; changes need a decision note in `docs/decisions/`.

### Session 2: evaluation harness and corpus

1. Write `docs/EVAL.md` and propose a corpus of 20 to 50 public repositories: a few where a compiler-accurate indexer runs, one organisation with about ten interdependent repositories, two or three very large ones, and a long tail of languages. Verify each is public and permissively licensed for this use.
2. Build `eval/` in four tiers:
   - **Oracle checks, no LLM:** brute-force search as the oracle for text search; `git log` and `git blame` for history; package manifests for cross-repo dependencies; a compiler-accurate indexer for references on the repositories that support one.
   - **Hidden-future questions:** freeze a repository at a date, take pull requests merged after it, and score by set overlap on files and commits.
   - **Planted facts:** scripts that inject known facts into forks (a duplicated function across two repositories, a symbol renamed across commits, commits with attribution trailers, a chain of AI-written notes three hops deep).
   - **Owner questions:** an empty file the owner fills later.
3. Scoring is exact match or set overlap. No LLM judges. Record accuracy, tokens, tool calls and latency. The baseline is a plain agent with grep and file reads on the same corpus.

**Gate:** corpus list approved; tier 1 runs end to end against the baseline; the owner skims 30 sampled questions.

### Session 3: text-index spike

Fetch bare mirrors for the corpus, build the blob-keyed shard schema, ingest with FTS5 trigram, verify candidates with a real regex engine against blob text.

**Gate (measured, not estimated):** index no larger than 3x indexed text; selective-query p95 under 200 ms across all shards; full rebuild under 30 minutes. If any gate fails, propose the owned trigram index and stop.

### Sessions 4 onward: one module each

| Stage | Build | Exit gate |
|---|---|---|
| Thin slice | Fetch loop, `search`, `read`, `status` over stdio | The owner uses it from his own AI sessions |
| Syntax | tree-sitter symbols and references for the top languages by bytes, link step with resolver tiers, `symbol`, deterministic `map`, manifests | Structural eval questions pass; relink cost per push measured |
| History | Commit and change rows, commit-message search, symbol-touch rows, blame cache, date-to-commit resolution, attribution ingest from trailers and `refs/notes/ai`, `history` | Push to queryable under two minutes by polling; "what changed under this path last quarter" is one call |
| Vault | Parser for the vault format, note search, anchors with drift flags, author registry, write log with read-set, `links`, `note_append` | Delete and rebuild gives identical eval answers |
| Scale and hybrid | Whole corpus, cross-repo detectors, embeddings as a ranking signal inside `search` | Embeddings are kept only if they move the eval |

Later, each only when a named eval failure calls for it: forge sources and pull-request notes, the symbol lineage matcher, precise index ingest, HTTP with OAuth.

## How to report at the end of every session

Five short parts: what was built; the numbers; what failed or was skipped; decisions that need the owner; what the next session should start with. Write any decision the owner makes to `docs/decisions/YYYY-MM-DD-<slug>.md`.
