# Architecture: the system as built

## Portable Rust storage

**Exograph 0.2.0 uses file-based indexes under `index/rattle-v1/`.** Both
implementations are Rust. Check `exograph --version` on the executable your
client starts, then match it to the [release build](../.github/workflows/release.yml).

| Implementation | Where to look | Role |
|---|---|---|
| Portable Rust | [Cargo workspace](../rattle/rust/Cargo.toml) | Builds the distributed 0.2.0 binary |
| Original Rust | [Root manifest](../Cargo.toml) and [source](../src/) | Frozen comparison implementation with bundled SQLite |
| Native Rattle | [Native sources](../rattle/rt/) | Separate implementation for verification and comparison |

The portable engine reads Markdown vaults and repository mirrors. Its
[store](../rattle/rust/crates/exo_tools/src/store.rs) maintains these files
relative to the root.

| Path | Purpose |
|---|---|
| `index/rattle-v1/vault/index` and `index/rattle-v1/vault/stamp` | Encoded notes and the file metadata and digests used to check freshness |
| `index/rattle-v1/repos/` | Repository state, cached facts, per-ref graph, history and text search data |
| `index/rattle-v1/sync.lock` | Local indexer lease |
| `index/events-v1.rattle` | [Recent activity](../rattle/rust/crates/exo_cli/src/events/store.rs), separate from vault history |

A [session](../rattle/rust/crates/exo_tools/src/notes.rs) checks the notes
against the saved index and can rebuild in memory. A new session still reads
the notes to verify checksums. Copying an index alone cannot restore a vault.
Leave the index directory in place while the server runs. Removing it can
remove a live lease and discard recent activity.
Keep the vault files, author records, write logs, Git history and configuration
when moving a root. See the [upgrade instructions](GUIDE.md#install).

The [write path](../rattle/rust/crates/exo_write/NOTES.md) uses a separate
root write lock. It records the write in the log before replacing the note
by rename. [Hosted Git commits](../rattle/rust/crates/exo_tools/src/commits.rs)
batch writes on a timer. A Git commit can lag behind the note on disk.

An upgraded root may still contain `index/catalog-v1.sqlite` and `index/shards/`.
The [portable store](../rattle/rust/crates/exo_tools/NOTES.md) leaves those
files alone. Their presence cannot tell you which binary is running. To check
the current layout, use an empty temporary root with the 0.2.0 binary.

```sh
example=$(mktemp -d) || exit 1
exograph init --root "$example/root" --name sample --org sample --no-clients
exograph sync --root "$example/root"
find "$example/root/index" -type f
```

Expect `rattle-v1/sync.lock`, `rattle-v1/vault/index` and `rattle-v1/vault/stamp`
under `index/`. This example leaves the temporary root for inspection.

## Frozen original Rust implementation

**All sections below describe the original root package.** Its SQL tables,
module paths and lock names are historical reference material for comparisons.
For the distributed 0.2.0 build use [portable Rust storage](#portable-rust-storage).

For the original, `docs/CONTRACT.md` and the files in
`docs/contract/` are the specification, cited below as "contract 7.3"; where this file
and the contract differ, the contract holds. The research behind the design, written
before the build, is archived in `docs/archive/2026-11-design-research.md`.

Exograph is one Rust binary that serves eight MCP tools over a root on disk. Two things
in a root are truth, and both are git repositories: vaults of Markdown notes, and bare
mirrors of code repositories. Everything else is an index derived from those two, which
can be deleted and rebuilt. The crate calls no language model and forbids `unsafe`.

## A root on disk

A root is a directory with an `exograph.toml` (contract 1 and 7.2).

```
<root>/
├── exograph.toml     config: people, agents, teams, repositories. The server only reads it
├── .lock             held by each note write until the note has landed
├── vaults/           TRUTH. One git working tree per vault:
│   │                 org/, team/<name>/, person/<name>/, agent/<name>/
│   └── <vault>/
│       ├── **/*.md   derived notes, made of observation and relation lines
│       ├── sources/  immutable inputs; `note_append` refuses every path under it
│       └── .exograph/
│           ├── authors/<id>.md                     author records, never rewritten
│           └── writes/<YYYY-MM>/<session>.jsonl    the write log, append-only
├── credentials/      STATE. One file per credential, holding a hash of its token
├── mirrors/          TRUTH, re-fetchable. One bare repository per [[repo]] of the config
└── index/            DERIVED. Original engine layout only
    ├── lease.lock                                  held by the one process that indexes
    ├── catalog-v1.sqlite                           one per root
    └── shards/<repository id>-v1.sqlite            one per repository
```

A vault is created, with `git init`, the first time something is written to it, and
keeps its own author records and write log. The config holds no secrets: fetching uses
whatever credentials system git has. git runs with a cleared environment: only the
variables that fetch credentials, ssh and proxies need reach it (`PASSED_ENV` in
`src/git/mod.rs`; the list and the reasons are in `docs/ASSUMPTIONS.md`, "Git runs with a
cleared environment"), and never looks for a repository above the directory it runs in
(`docs/ASSUMPTIONS.md`, "No git command looks for a repository above the directory it
runs in"). What the server creates that holds note text is
open to its own user only (0700, 0600). The config says `schema = 2`. The earlier
form, `schema = 1` with one principal and one vault, was withdrawn before the first
release, and no command starts on it; `docs/decisions/2026-12-11-schema-1-withdrawn.md`
says how to convert such a root.

## Vaults, identities and reach

Access is by vault, and reach follows from identity (contract 7.1 to 7.3; `src/access`).
`exograph.toml` declares three kinds of identity: `person:<name>`, `agent:<name>` and
`team:<name>`. An agent is a lasting identity with exactly one owner, a person or a
team; it is not a session and not a model. A team owns a vault and never acts.

A caller is a **chain**: the identity the work is for, then each agent that acted, the
one making the call last. `person:alice > agent:alice-assistant` is Alice's assistant
acting for Alice. The first identity fixes the reach:

| First in the chain | Reads and writes | Reads only |
|---|---|---|
| `person:P` | `org`, `team/T` for each team of P, `person/P` | `agent/A` for each agent that P, or a team of P, owns |
| `agent:A` | `org`, `team/T` for each team of A, `agent/A` | |

- Each later agent must be allowed to act for the first identity: an agent owned by a
  person acts for that person only, an agent owned by a team for any member of the team.
  It then cuts the reach down to the vault kinds in its `ceiling`. Reach never grows.
- A chain that reaches nothing (an unknown identity, an agent that may not act, an agent
  left without an owner) is refused whole, with the reason.
- A vault outside the caller's reach answers as one that does not exist: `not_found` on
  a read, and one `refused` wording on a write whether or not the vault exists.
- A write that names no vault goes to the chain's own private vault, `person/P` or
  `agent/A`. There are no roles inside a vault: the vault is the boundary.
- Reach covers notes only. Code, commits and diffs from the mirrors are served to every
  caller of a root.

## Notes: the line grammar and what the server stamps

A note is a Markdown file with optional YAML frontmatter. Its `## Observations` and
`## Relations` sections hold lines of two shapes (contract 4; `src/vault/parse.rs`):

```
- [decision] Price lookups go through code://github.com/acme/payments/src/price.rs#PricingClient.price@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c #inferred (by:claude-code@015ee0e9 2026-11-30) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)
- depends_on [[Payments Gateway]]
```

| Token | Says |
|---|---|
| `[category]` | what the line is; `supersedes`, `endorsed` and `contradiction` act on another line |
| `@effective:<date>`, `@effective[<from>,<to>)` | when the observation holds |
| `#stated`, `#inferred`, `#hunch` | provenance; one per line |
| `(by:<name>@<author id> <date>)` | the stamp: who wrote the line, and when |
| `src:[[<note under sources/>]]`, or `(unsourced - owner fiat, <where>)` | evidence |
| `code://<repository id>/<path>#<symbol or line span>@<commit>` | an anchor to code at a pinned commit |
| `[[<note>#^<line id>]]` | a pointer to one line of a note |
| `(<date>)`, last on the line | when the observation was true or said |

Reading is by token and ignores order, so notes written by hand or by other tools parse
as they are. Writing goes through `note_append`, which takes structured fields, renders
each line in one canonical order, and writes the rest itself:

- **The stamp**, `(by:<actor>@<author id> <today>)`, from the session's chain. No tool
  argument sets the author, and text that already holds a stamp, a provenance tag, a
  citation or a closing date is refused.
- **The author record**, the first time that author writes to the vault. Its id is the
  first 8 hex digits of a SHA-256 over the kind, the chain, the owner of each agent in
  it, how the identity is known (`local` or `credential`), and the model and harness
  with their trust labels (contract 7.5), so a new model or harness version is a new
  author. Model and harness are `client-reported` unless the config pins them.

An observation is accepted only with evidence: a source under `sources/`, a `code://`
anchor, or the unsourced marker. The server never changes an existing byte of a note.
A line's id is the first 12 hex digits of the SHA-256 of the line without its leading
`- ` and trailing whitespace (contract 4.4), computed and never written. Replacing,
endorsing and contradicting are new lines that point at the old one.
An anchor pins a commit: the index compares the target at that commit with the same path
at the indexed head and reports drift as `none`, `changed`, `gone` or `unresolved`.

## The write path and the write log

`note_append` is the only write (contract 4.1, 5.2 and 7.5; `src/vault/append.rs`,
`src/vault/writelog.rs`). One call does this, in order:

1. Checks the arguments, finds the target vault, and checks that the chain may write it.
2. Takes `<root>/.lock`, so the writers of a root take turns, and reads the note. A note
   that changed since the caller read it (`expected_checksum`) is `stale_checksum`.
3. Validates and renders every line. One bad line fails the call and nothing is written.
4. Creates the vault and the author record if they are new, then appends one JSON line
   to the session's write log.
5. Writes the note through a temporary file renamed over it: it lands whole or not at all.

The log line holds the write id, the time, the author id, the vault, the note, its
checksums before and after, the lines as written, and `served`, the **read-set**: every
location the server served to this session before the write. The server collects it
from its own responses (`src/mcp/readset.rs`): code and commits as anchors, notes by
vault, path and checksum. It says what the writer was shown, not what it used, and a
client cannot add to it.

- The log is truth and is never rewritten; the index tables for writes are rebuilt from
  it. A log line whose text is not in the note is an abandoned write and is ignored.
- A vault's log is open to every reader of that vault. So a log line names a note of
  another vault only when every reader of the written vault also reads that one. The
  others are counted (`redacted`) and named by a read line in the log of their own
  vault. The index joins the two, and `links` shows each caller the part it may read.
- A write does not touch the index. The process that holds the indexer lease checks the
  vaults' files at least every 5 seconds and rebuilds the vault tables when they change.

## The index

In the frozen original, apart from the lease file, everything under `index/` is SQLite, built by
`src/store/indexer.rs` (contract 0 and 2; the DDL is in `docs/contract/`).

| File | Holds | Built from |
|---|---|---|
| A shard per repository | File contents by blob id and their trigram postings; definitions, unresolved references, packages and routes found in each content; the tree at each tracked head; resolved edges; commits, what each changed and which symbols it touched; attribution | the mirror |
| The catalog | Repositories and tracked refs; edges between repositories; `.mailmap` and CODEOWNERS; per vault, the notes and their words, authors, writes and read-sets, observation lines, pointers and anchors | the shards and the vaults |

- **Contents stay in git and in the vaults.** The index holds trigram postings for file
  contents and words for notes and commit messages; of the text itself it keeps only
  symbol signatures, commit subjects and note titles. A code query becomes a
  requirement on trigrams, which gives candidates; each is read from git and checked
  with a regex engine.
- **Rows are keyed by git object id.** A file content is indexed once, however many
  paths, refs and commits hold it. A repository is indexed in one transaction, so an
  interrupted pass leaves the index as it was. The vault pass is a full rebuild.
- **Delete and rebuild gives identical answers** (contract rules 2 and 3). Rows are a
  function of truth at the indexed heads, the config, the schema version and the parsers
  in the binary: not of ingest order or the clock, apart from columns marked `state`.
  Tool answers carry no integer ids, and every list has a total order
  (`tests/pipeline.rs` holds the standing test).
- **One process indexes.** Several server processes may share a root. The one that holds
  `index/lease.lock` writes the index; the others read. It asks each remote with
  `git ls-remote` every `[fetch] poll_seconds` (default 90) and fetches and indexes the
  repositories that are behind. There are no webhooks.

## Code mirrors and history

A mirror is a bare clone that holds the remote's branches, tags and notes (`src/git`).
The network and every write to a mirror go through the system `git` binary; local reads
go through `gix`, in-process. A commit is served only when a tracked ref reaches it.

Structure comes from tree-sitter grammars compiled into the binary, for ten languages:
C, C++, C#, Go, Java, JavaScript, Python, Ruby, Rust and TypeScript (`src/syntax`). Each
file content gives definitions and unresolved references. A link step per tracked head
resolves them and labels every edge with how: `import` (tier 2), `unique-name` (tier 3)
or `fuzzy` (tier 4). No compiler or language server runs, so no symbol edge is tier 1
and a list of callers may be incomplete. Package manifests, proto files and route
literals give the edges between repositories.

### The git-history model

Two kinds of time are kept apart (`src/history`): a position in the commit graph, and
wall-clock time. A `since`, `until` or `as_of` may be a commit, a ref or a date; a date
is resolved to a commit on the first-parent chain of a tracked ref, and the answer says
which commit (`resolved`).

- **Indexed for each commit:** its metadata and the words of its message, its place on
  the first-parent chain of each tracked ref, the paths it changed against its first
  parent with line counts, the symbols it touched, and attribution read from commit
  trailers and from git notes under `refs/notes/ai`. A commit with no attribution
  signal is reported as `unknown`, never as `human`.
- **Computed from the mirror at query time:** a commit's diff, pickaxe, the `diffs`
  scope of `search`, and blame. The work has a limit, and an answer that reached it says
  so (`cut`, `partial`). A rename is a delete and an add.

## The eight tools

| Tool | Answers | Reads |
|---|---|---|
| `search` | Ranked hits for words, a literal or a regex, in four scopes: code, notes, commit messages and diffs | index, then git and the vaults |
| `read` | Verbatim text: a file span at a commit, a symbol, a `code://` anchor, a note, or a commit's diff. For a note, also drift and superseded lines | git, the vaults, index |
| `symbol` | Definitions, references, callers, callees, or the outline of a file; each edge with resolver and tier | index |
| `map` | A deterministic description of the root, a group of repositories, a repository or a directory: children, languages, manifests, entry points, routes, churn, owners, and the notes anchored there | index |
| `history` | Commit log for a path, a symbol or a range; blame; pickaxe; activity counts | index; git for blame and pickaxe |
| `links` | Edges that are not symbol references: between repositories, from note lines to code, between notes, and from a line to what its author was served | index |
| `note_append` | The only write: appends validated lines to a note, stamps the author, logs the read-set | the vault |
| `status` | Indexed commit and lag per repository, counts for the vaults in reach, and who the caller is | index |

The seven reading tools are annotated read-only. Every tool takes `verbosity`: `concise`
returns locations and typed fields, `detailed` adds verbatim text, and neither returns
prose. An answer is at most 256 KiB, and whatever was cut is flagged. The input schemas
are `docs/contract/tools-v2.json`, which the binary loads as it is; the response shapes
and the nine error codes are in contract 3.

## Local and hosted

The same binary and the same tools run in two modes (contract 7.4 and 7.7).

| | Local: `serve`, over stdio | Hosted: `serve --http <addr>`, a preview |
|---|---|---|
| Clients | One MCP client per process; processes may share a root | Many clients of one process, over streamable HTTP at `/mcp` |
| Who the caller is | The chain given at start with `--as` and `--for`, labelled `local`. Without `--as`, a session reads code and no vault, and cannot write | The chain of the bearer credential of each request and nothing else, labelled `credential` |
| Enforced | Reach, on every answer and write. A chain that may not act does not start | The same. The credential, its parents and its chain are checked on every request, so a revocation holds from the next request |
| Not enforced | The identity itself: whoever starts the process chooses it, and can read the files anyway | Transport security: the server speaks no TLS, and binds only a loopback address unless `--allow-remote` is given. It does check, on every route, that `Host` is a loopback name, the bound address or an `--allowed-host` name, and refuses any `Origin` |
| Git in vaults | `git init` for a new vault; never a commit | The server is the only writer. It commits each written vault every `[hosted] commit_seconds` (default 30), with an `Exograph-Write:` trailer per write |
| Sessions | One write-log session and read-set per process | One per MCP session, bound to the credential that opened it; at most 32 per line of credentials (an issued credential and those exchanged from it) and 128 in all, fewer with few file descriptors |

- A credential is issued on the host with `exograph credential issue`, which prints the
  token once. The root keeps its SHA-256 in `credentials/<id>.json`, never the token
  (`src/access/credential.rs`). Every bad token gets the same `401`, and a source that
  keeps sending bad ones gets `429`.
- `POST /credential/exchange` gives the holder of a token a new one for the same chain
  with one more agent, if that agent may act. It lasts at most an hour.
- Not in hosted mode: TLS, OAuth or single sign-on (the server issues and checks its own
  tokens), pushing vaults to a remote, and edits to a vault made outside the server.

### The web UI

The UI (`ui/`, issue #34) is a single-page app built into the binary by the `ui` Cargo
feature, off by default (`npm run build` writes `ui/dist/embed.rs`, which
`src/mcp/api/assets.rs` includes; without the feature the pages say how to build the UI).
It reads and writes only through `/api/*` (`src/mcp/api/`, contract row 98,
`docs/contract/api-v1.json`), and each `/api/<tool>` call runs `Handler::run`, the
function behind an MCP `tools/call`, for the caller of the request, so what the UI shows
is what the same caller gets over MCP.

`Handler::run` also records each call it runs, whatever the transport, as one live
activity event in `index/events-v1.sqlite` (`src/mcp/events/`, contract row 100), handed
to a recorder thread so that the call never waits. `GET /api/events` (`src/mcp/api/events.rs`)
streams them to the UI as server-sent events: an `EventHub` polls the file, which every
server process of the root writes, and each subscription reads from its own cursor,
cut to its caller by the chain rule and the reach of contract 7.3. `GET /api/trace`
(`src/mcp/api/trace.rs`) pages back through the same events, newest first.

| | `exograph ui --as person:<name>` | `serve --http <addr> --ui` |
|---|---|---|
| Who | One person, identity `local`, as `serve` over stdio | The bearer credential of each request, as `/mcp` |
| Token | Made for the run; the printed link carries it after `#` | The person's own credential, pasted into the sign-in page |
| Bound to | `127.0.0.1` only | As `--http` and `--allow-remote` say |
| Git in vaults | Never a commit | Timed commits, with the server's other writes |

Pages hold no data and need no token; `/api/*` and the pages accept an `Origin` that is
the server itself and refuse any other. `/mcp` still refuses every `Origin`.

## Locks

Both servers run tokio on one runtime thread. None of the first three locks below is
ever taken on that thread, and no lock is held across an `.await` (audit P1, S-1 and
H-1); the leaf locks of item 4 that the runtime thread takes are held for one update
each. A tool call first waits, without a thread, for its session's turn (one call runs;
over HTTP at most 32 more wait, and a call cancelled by `notifications/cancelled` leaves
the queue; one whose connection closes keeps its place) and only then for a place among
the calls of the process (28 for reads, 4 for writes); both are tokio semaphores, and
the blocking thread that runs the call holds them until it ends (`src/mcp/server.rs`,
`Handler::run`). A stopping server keeps the runtime running while it waits for the
calls, so a call that waits its turn still runs (`close_running`). `initialize` takes
neither the session nor a thread: it leaves the client's name in a leaf slot that the
session's next call records. On the blocking thread the locks are taken in this order,
and never the other way round:

1. `Pending::writing`, by a hosted write for its whole call and by the commit tick
   (`src/mcp/commits.rs`), so writes run one at a time and never during a commit.
2. The session (`Shared`, a mutex around `Ctx`), for the whole tool call. Over HTTP the
   process's own session is locked first, alone, only to copy the indexer lease, and let
   go before anything else is taken. Over stdio the indexer thread takes the session for
   moments, to change its role.
3. `<root>/.lock`, a file lock every write holds from before it reads the note until the
   note is renamed into place, shared with every other process on the root
   (`src/vault/append.rs`). The indexer lease, `index/lease.lock`, is held by its process
   for as long as it indexes and is never waited for.
4. Leaf locks, held for one lookup or update with nothing taken under them: the set of
   pending vaults (`Pending::vaults`, after the session is let go), the regex cache of
   the validator, the blame cache, the cache of ancestor answers of a mirror, the
   client name `initialize` left for the next call (`Announced`), and the indexer's
   signal. The runtime thread takes two of them, for moments: the indexer's signal,
   when a call reports a damaged index or nudges the indexer after a write
   (`Handler::run`), and `Announced`, in `initialize`.

The HTTP layer's own maps (live sessions, failed attempts, exchanges, the live exchanged
credentials of each line, open connections) are leaf locks taken on the runtime thread
for one update each, never with another lock and never across an `.await`; rmcp's
session table is read before the session map is locked, not under it. The token check,
the config and the exchange's file work run on blocking threads and take no lock.

**Poison.** A panic in a tool call is caught (`run_tool_prepared`) before it can leave a
call half recorded, so every mutex of the servers takes over a poisoned lock and goes on:
the session, `Pending`, the signal, `Announced`, the HTTP maps and the regex cache. The blame cache
and the cache of ancestor answers skip a poisoned lock instead, and the answer is worked
out again. tokio's semaphores do not poison.

## Module map

| Module | Holds |
|---|---|
| `src/access` | Identities, chains, vault ids, reach, and the credentials of the hosted server |
| `src/git` | Mirrors: clone and fetch through system git; refs, trees, contents, diffs, walks and blame through `gix` |
| `src/history` | Commits, changes, symbol touches, attribution, `.mailmap` and CODEOWNERS, date resolution, and the diff, pickaxe and blame queries |
| `src/mcp` | The eight tools, input validation, response types, cursors, the read-set, the stdio server, the HTTP server and its timed commits, and the web UI's `/api/*` and embedded pages (`src/mcp/api/`) |
| `src/store` | The config, the layout of a root, the two kinds of index file, the indexer lease, and the pipeline that calls the other modules |
| `src/syntax` | Symbols and references per language, manifests and interface files, the link step, edges between repositories |
| `src/text` | The trigram index over file contents, query planning, verification against git, ranking |
| `src/vault` | The note parser, anchors and drift, author records, the write log, the vault pass of the indexer, and `note_append` |

`src/main.rs` is the command line (`serve`, `sync`, `call`, `credential`). `mcp::call_tool`
is the one entry point for a tool call: both servers, the command line, the tests and
the evaluation go through it.

## What is not built

- Embeddings. The `vec` table is reserved and empty; search is lexical.
- Symbol history across renames. `lineage` and `validity` are reserved and empty.
- A compiler-accurate resolver. The contract names tier 1 (`scip`); no code produces it.
- Pull requests, issues and reviews as sources; webhooks; an index of diff text or blame.
- Roles inside a vault, access rules per repository, and erasing a line from history.
- TLS, OAuth and single sign-on in hosted mode, and pushing vaults to a remote.
- A user interface in the binary. `demo/viz/` is a separate program over the same tools.

## How this file was checked

Written on 2026-12-11 from the sources at commit `3b20cc7`, the contract and the decision
notes. The same day these were run with the release binary on a scratch root with one
small repository, and held: the layout and file modes; reach for five chains; a write's
stamp, author record, log line and refusals; read-set redaction between vaults; nine
tool answers byte for byte the same after `rm -rf index/` and a sync; drift; and over
loopback HTTP, the `401`, the session binding, an exchange, a revocation and the timed
commits. The rest is from reading the code and the contract. Nothing here was measured
at scale; `docs/EVAL.md` holds the measurements.

The "Locks" section was written on 2026-12-14 from the sources of the audit P1 load
fixes, by reading the code; nothing in it was measured.

The sentences on `schema = 1` in "A root on disk" were rewritten when that schema was
withdrawn. The refusal was seen on 2026-12-12 with the build of commit `574ba44`: no
command started on a root whose config says `schema = 1`.
