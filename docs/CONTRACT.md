# Exograph contract, version 2

> **Implementation note for 0.2.0.** The SQL files and physical index layout
> below describe the original Rust engine. The portable release uses
> [file-based indexes](ARCHITECTURE.md#portable-rust-storage) and implements
> [hosted commits](../rattle/rust/crates/exo_tools/src/commits.rs).
> Keep the index directory in place while a portable server runs. It contains
> the active indexer lock and recent activity.
> This [clarification](decisions/2026-12-27-portable-storage.md) changes no contract rule.

**Status: frozen at version 2 on 2026-12-05** (`docs/decisions/2026-12-05-contract-v2-frozen.md`).
The contract is this file together with the files in `docs/contract/`. Any change
needs a decision note in `docs/decisions/`. `KICKOFF.md` governs. The reasons behind each
shape are in the design research written before the build
(`docs/archive/2026-11-design-research.md`, "the architecture" in this file) and are not
repeated here. Section 6 lists the choices
version 1 makes that the architecture left open, and section 7.8 those of version 2.

| Part | Holds |
|---|---|
| This file | The rules, the layout of a root, an index of the tables and tools, the response shapes, the vault format and authorship |
| `docs/contract/shard-v1.sql` | DDL of the index file kept for each repository |
| `docs/contract/catalog-v1.sql` | DDL of the catalog file kept for each root |
| `docs/contract/tools-v1.json` | Input schemas of the eight MCP tools on a schema-1 root |
| `docs/contract/tools-v2.json` | The same on a schema-2 root (section 7.6) |
| `docs/contract/api-v1.json` | The web UI's HTTP API over the eight tools, `/api/*` (section 7.4, row 98) |

**Version 2 is section 7.** It replaces the single data owner of sections 1 and 5 with
vaults per scope, identity from a credential and agents as identities of their own
(`docs/decisions/2026-12-03-scopes-identity-agents.md`). Sections 0 to 6 are version 1,
and hold wherever section 7 is silent. The code implements all of it, except the
hosted-mode vault commits of 7.7.

**Config schema 1, its tool file `tools-v1.json` and the schema-1 meaning of the
`--agent` flag are withdrawn** (2026-12-11, before the first release:
`docs/decisions/2026-12-11-schema-1-withdrawn.md`; 7.8 row 95). A root is of
`schema = 2`. A file that says `schema = 1` is a config error, and no command starts on
it. Everything section 7 says of a schema-2 root stands, and `--agent <name>` is
`--as agent:<name>` (7.4). Sections 0 to 6 stay as written, but for the name of the tool
file in 3.1, and are read as the shapes version 2 inherits. There is one tool file,
`docs/contract/tools-v2.json`; the `tools-v1.json` of the table above is deleted. What
section 1 specifies and 7.1 and 7.2 do not replace (`[index]`, `[fetch]`, `[[repo]]`,
`[legacy]` and the `model` and `harness` pins of `[agents.<name>]`) is that of a
schema-2 config. What this file, or a comment in the files of `docs/contract/`, says a
schema-1 root does is no longer promised. Version 1 author records are still read (7.5).

## 0. Rules and encodings

1. **Two truths.** Truth is the files in the vault and the git objects in the mirrors.
   Everything under `index/` is derived from them.
2. **Derived means reproducible.** Every index row is a function of truth at the indexed
   heads, the config, this schema version and the parsers built into the binary. No row
   depends on ingest order, on the clock or on which process wrote it, except columns
   marked `state`.
3. **Delete and rebuild gives identical answers.** Tool responses therefore never contain
   integer ids or `state` values (`status` is the exception), and every list has a total
   order, given in section 3.2.
4. **Locations, not prose.** Tools return locations, typed fields and verbatim source
   text. The server never writes a summary.
5. **Nothing is dropped silently.** When the server cannot honour a filter or an option
   it says so, as an error or in the response. Every truncation is flagged.
6. **Every derived fact is labelled.** Edges carry `extracted` with a resolver and a tier.
   Author fields carry a trust label. "No signal" is reported as `unknown`, never `human`.

| Thing | In tool calls and vault text | In SQL |
|---|---|---|
| Git object id | full lowercase hex | `BLOB`, 20 or 32 bytes |
| Time | RFC 3339 in UTC: `2026-11-30T22:14:05Z` | `INTEGER`, Unix seconds |
| Date on a note line | `YYYY`, `YYYY-MM` or `YYYY-MM-DD` | `TEXT`, same form |
| Lines | `[first, last]`, 1-based, inclusive | two `INTEGER` columns |
| Path | `/`-separated, relative, UTF-8 (other paths are skipped and counted in `status`); in a vault also without `\` (7.8 row 107) | `TEXT` |
| Repository id | host and path of the clone URL: `github.com/acme/payments` | `TEXT` |
| Note checksum | `sha256:` and 64 hex digits, over the file's bytes | `BLOB`, 32 bytes |

The three files in `docs/contract/` and the `ts` block in section 3.2 are normative and
machine-checkable. The binary and the tests load the three files as they are.

## 1. A root on disk

One root per data owner, one server process per client, and roots never open each other's
files.

```
<root>/
├── exograph.toml                    config, written by the owner; only `init` and `repo` write it
├── .lock                            held by each vault write from before it reads the note until
│                                    the note is renamed into place; outside index/ so deleting
│                                    the index cannot admit a second writer
├── vault/                           TRUTH. The owner's git working tree. Exograph reads it and
│   │                                appends through note_append. It never runs git here.
│   ├── sources/                     immutable inputs; note_append refuses every path under it
│   ├── **/*.md                      derived notes (section 4)
│   └── .exograph/
│       ├── authors/<id>.md          author records (section 5.1), never rewritten
│       └── writes/<YYYY-MM>/<session>.jsonl    write log (section 5.2), append-only
├── mirrors/                         TRUTH, re-fetchable. Bare repositories. Exograph changes them
│   └── <repository id>.git/         only by running system git to clone and fetch (7.8 row 85).
└── index/                           DERIVED. `rm -rf index/` is always safe.
    ├── lease.lock                   held by the one process that indexes; the rest read
    ├── catalog-v1.sqlite            section 2.2
    ├── events-v1.sqlite             live activity (7.8 row 100), live history only
    └── shards/<repository id>-v1.sqlite        section 2.1, one file per repository
```

The `v1` in an index filename is this contract's schema version. A binary built for another
version ignores these files and builds its own.

```toml
# <root>/exograph.toml
schema    = 1
principal = "alex"                 # the accountable person or organisation for this root

[vault]
path = "vault"                     # relative to the root, or absolute

[index]
max_text_bytes = 2097152           # larger files are not text-indexed

[fetch]
poll_seconds = 90

[[repo]]
url  = "git@github.com:acme/payments.git"   # repository id: github.com/acme/payments
refs = ["HEAD"]                             # tracked refs; "HEAD" is the remote's default branch
# id = "example.test/acme/payments"         # optional override, for local fixtures

[agents.claude-code]               # one table per agent name that may write
kind    = "ai"                     # human | ai | mixed; default "ai"
# model   = "anthropic/claude-fable-5-2"    # pinning a field marks it "configured";
# harness = "claude-code"                   # without a pin the client's own report is used

[legacy]                           # kind of each name that appears in stamps without an id
claude = "ai"
alex   = "human"
```

The config holds no secrets: fetching uses whatever credentials system git already has.
The agent name is fixed when the owner's client configuration starts the server process.
No tool argument can set or change it.

Everything the server creates under the root that holds note text is open to the
server's user only: directories it creates in a vault (the vault itself on a schema-2
root, `vaults/<kind>/`, note directories, `.exograph/` and below) and the `index/`
directory are 0700, and notes it writes, author records, write-log files and index
databases (SQLite gives its journal files the same mode) are 0600, whatever the umask.
Directories and files the owner made keep their modes until the server rewrites a file;
the root directory itself is the owner's to protect.

## 2. Index schema

The schema is two SQL files, executed as they are to create an index:
`docs/contract/shard-v1.sql` for each repository and `docs/contract/catalog-v1.sql` for the
root. They are the normative text, and the comment beside each column says what it means.
The tables below are an index to them.

- All ordinary tables are `STRICT`. Integer ids are local to one file and never leave the
  process.
- The indexes in the files are a minimum. Adding or dropping one is not a contract change.
- A table marked reserved has its shape fixed for a later stage. It exists from the start
  and stays empty until then.
- The DDL needs SQLite 3.43 or newer, and the binary bundles its own copy.

### 2.1 Shard: one file per repository

| Table | One row per | Filled by |
|---|---|---|
| `meta` | setting of this file: repository id, object format, parser set, text index kind | store |
| `head` | tracked ref, with the commit the index describes | git |
| `blob` | distinct file content | text |
| `blob_text` | file content: its trigram postings, without the text | text |
| `sym` | definition found in a file content | syntax |
| `ref` | unresolved reference found in a file content | syntax |
| `dep` | package that a manifest provides or requires | syntax |
| `api` | route, RPC or topic declared in a file | syntax |
| `tree` | file at the head of a tracked ref | git |
| `edge` | reference resolved to a definition, with its resolver and tier | syntax |
| `commits` | commit | history |
| `commit_text` | commit: the words of its message, without the text | history |
| `chain` | commit on the first-parent history of a tracked ref, in order | history |
| `change` | path that a commit changed, against its first parent | history |
| `symkey` | symbol identity across commits: path, qualified name and kind | history |
| `sym_touch` | symbol that a commit added, modified or deleted | history |
| `contrib` | attribution signal found on a commit | history |
| `attr` | line range attributed to one contributor | history |
| `lineage` (reserved) | symbol renamed or moved by a commit | history |
| `validity` (reserved) | stretch of first-parent history in which a symbol existed | history |

Resolvers and tiers, as used by `edge` here and by `xedge` in the catalog:

| Tier | Meaning | Symbol resolvers | Cross-repository resolvers |
|---|---|---|---|
| 1 | Compiler-accurate, or declared outright | `scip` | `manifest` |
| 2 | Followed through an import or an interface definition | `import` | `proto` |
| 3 | The name is unique in scope | `unique-name` | |
| 4 | Name or literal match with several candidates | `fuzzy` | `route-literal` |

### 2.2 Catalog: one file per root

| Table | One row per | Filled by |
|---|---|---|
| `meta` | setting of this file | store |
| `repo` | repository | git |
| `repo_ref` | tracked ref: its indexed head, and what the poller last saw | git |
| `xedge` | edge between two repositories: package, schema or route | syntax |
| `identity` | commit email mapped to a person by `.mailmap` | history |
| `owner` | CODEOWNERS pattern and owner | history |
| `note` | Markdown file in the vault | vault |
| `note_text` | note: its words, without the text | vault |
| `author` | author record, or implicit author | vault |
| `write` | `note_append` call, from the write log | vault |
| `write_read` | entry in the read-set of a write | vault |
| `obs` | observation line in a derived note | vault |
| `rel` | pointer from a note to a note | vault |
| `link` | `code://` anchor in a note | vault |
| `vec` (reserved) | embedding of a symbol or of an observation line | embed |

## 3. The eight MCP tools

Server name `exograph`. Tools: `search`, `read`, `symbol`, `map`, `history`, `links`,
`note_append`, `status`. Seven are read-only; `note_append` is the only write.

- Every tool takes `verbosity`. `concise` (the default) returns locations and typed fields.
  `detailed` adds verbatim source text and per-item detail. Neither level returns prose.
- A result is returned as `structuredContent`, and the same JSON is repeated in one text
  block for clients that ignore structured content.
- The schema file shares `$defs` for brevity. The server inlines them, so no `$ref`,
  `oneOf`, `anyOf` or `allOf` reaches a client. "Exactly one of" rules are stated in the
  descriptions and enforced by the server with `invalid_argument`.
- A `When` value may be a commit, a ref or a date. Every response lists what each one
  resolved to (`resolved`), so an agent can always say which commit it is describing.
- A `search` filter is a condition on hits. Where a scope has no such attribute (a dash
  below), nothing in that scope can match, and the response names the scope and the
  filter under `skipped` (rule 5).

| Filter | `code` | `notes` | `commits`, `diffs` |
|---|---|---|---|
| `repo`, `ref` | yes | - | yes |
| `lang` | yes | - | - |
| `path` | repository path | vault path | changed path |
| `kind` | definitions of that symbol kind | lines of that category | - |
| `author` | - | the line's author | commit author and attribution |
| `since`, `until` | - | the line's own date | commit range |
| `as_of` | the tree at that commit | lines valid on that date | - |

### 3.1 Input schemas

The input schemas are in `docs/contract/tools-v2.json` (JSON Schema 2020-12), with each
tool's description and annotations. That file is the normative text. Parameters that
several tools share (`repo`, `ref`, `path`, `cursor`, `verbosity`, the points in history
and `author`) are described once, in `search`. `tools/list` serves each schema with
`$defs` inlined and without the keywords that only validate (`additionalProperties:
false`, `minLength: 1`, `minItems: 1`, `uniqueItems`, `minProperties: 1`); the server
still enforces them and names the field it refuses. In summary:

| Tool | Must be given | Other parameters |
|---|---|---|
| `search` | `query` | `mode`, `scope`, `case_sensitive`, `repo`, `ref`, `path`, `lang`, `kind`, `author`, `since`, `until`, `as_of`, `group_by`, `limit`, `cursor` |
| `read` | one target: `anchor`, or `repo` with `path`, or `repo` with `commit`, or `note` | `symbol`, `lines`, `ref`, `as_of`, `max_lines` |
| `symbol` | `op` | `name`, `repo`, `ref`, `path`, `kind`, `depth`, `limit`, `cursor` |
| `map` | nothing | `node`, `ref`, `budget_tokens` |
| `history` | `op` | `repo`, `ref`, `path`, `symbol`, `lines`, `query`, `mode`, `since`, `until`, `first_parent`, `author`, `group_by`, `limit`, `cursor` |
| `links` | one subject: `repo` or `note` | `path`, `symbol`, `line_id`, `direction`, `kind`, `depth`, `group_by`, `limit`, `cursor` |
| `note_append` | `note`, and at least one of `observations` and `relations` | `expected_checksum`, `title`, `type`, `model` |
| `status` | nothing | `repo` |

Every tool also takes `verbosity`.

Arguments are bounded so that one call has bounded work: a `path` glob is at most
1,024 characters and 64 segments (the parts between slashes, not counting empty parts
and `.`); an observation of `note_append` cites at most 20 sources, none twice at the
same place, and no line it writes is longer than 65,536 bytes (`invalid_line`).

The tool file's descriptions say what a caller needs to make a call, since a client sends
them to the model on every turn. Until row 97 of 7.8 they also stated the rules below,
which hold as written here:

- **Points in history.** `as_of`, `since` and `until` take a commit id (7 to 64 hex
  digits), a ref name (`main`, `refs/tags/v3.2`) or a date (`2026-09-30` or an RFC 3339
  time, in UTC). A date resolves, by committer time, to a commit on the first-parent
  chain of the ref: the commit nearest the head that is not later than the date (as an
  upper bound or `as_of`), or that is earlier than the date (as a lower bound). A date
  without a time means the end of that day as an upper bound and its start as a lower
  bound, so both bounds include the named day.
- **Globs.** In `repo` and `vault`, `*` matches inside one segment. A `search` given no
  `vault` searches every vault the caller may read. Only vaults the caller may read are
  searched, and the response lists them.
- **`search`.** In mode `words`, whitespace and control characters separate the words.
  Notes are searched for them without the punctuation of a sentence around them (7.8 row
  108); code, commit messages and diffs for the words as written.
  In `author`, `id` is an author record id, and `person` matches a commit author by name
  or email after `.mailmap`.
- **`read`.** The lines that replace a superseded line hold from their own date.
- **`symbol`.** Every edge states its resolver and tier.
- **`history`.** `since` defaults to the beginning. With `first_parent: true` there is
  one entry per commit on the first-parent chain, so a merge counts once with everything
  it brought in. With `false`, every non-merge commit reachable from `until` is listed
  (and `log` given `path` also lists a merge whose path differs from every parent, as
  `git log -- <path>` does), so a change made on a merged branch is listed under the
  commit that made it, with its own author.
- **`map`.** Its answer is deterministic.
- **`links`.** `kind` defaults to every kind. An `evidence` edge goes to what the line's
  author was served before writing it.
- **`note_append`.** A line that replaces another has category `supersedes`; its text
  points at the line it replaces with `[[Note Title#^<line id>]]`, and `endorsed` and
  `contradiction` point at the line they review the same way. `superseded` is taken as
  `supersedes`. A pointer finds only a line of the note's own vault, so such a line is
  written with the `vault` of the line it points at. One that finds no line is written
  all the same, replaces nothing, and is listed under `unresolved` in the answer. The
  lines go to a derived note. `model` is ignored when the config
  pins a model for the agent (5.1).

### 3.2 Response shapes

Fields below a `// detailed` line appear only at `detailed`. Everything else appears at
both levels. `?` marks a field that is absent when it does not apply.

**Cuts.** Every answer, an error answer included, is bounded in bytes: at most 256 KiB
of compact JSON (the MCP result carries it twice, as `structuredContent` and as text).
Over that, the content strings (under `text`, `body`, `signature` and `subject`) are
shortened, the longest first and all to one length, never below 256 bytes, on a
character boundary; each object that held one gets `cut: true`. If that is not enough,
the longest list of the answer loses items from its end and the answer gets `cut:
true`: ask again with a smaller `limit` or a narrower range. If one item is still too
large, every other string except locations, ids and cursors is shortened the same way,
and then the longest list anywhere in the answer loses items from its end, its object
and the answer saying `cut: true`. An answer still over the cap after that is refused
with `invalid_argument` on `arguments`. In an error answer over the cap, each message,
field and reason longer than 4 KiB keeps at most its first 4 KiB, cut on a character
boundary and ending in `...`, and the `candidates` lose items from their end. A commit
whose `files` or `symbols` held more than 500 entries keeps the first 500 and says
`cut: true`. `cut` is absent when nothing was cut, and any object of an answer may
carry it.

Every list is totally ordered, so a rebuilt index returns it in the same order:

| List | Order |
|---|---|
| Search hits | score descending, then repository, path and line ascending |
| Commits | head first along the first-parent chain; with `first_parent: false`, committer time descending, then commit id ascending |
| Symbols, edges and links | depth, then repository, path and line ascending |
| Groups | count descending, then key ascending |
| Children, blame spans, observation lines | by name, or in file order |

```ts
// ---- shared ----
type Oid   = string;                             // full lowercase hex
type Lines = [first: number, last: number];
type CodeLoc   = { repo: string; path: string; commit: Oid; lines?: Lines; symbol?: string };
type CommitLoc = { repo: string; commit: Oid };
type NoteLoc   = { note: string; checksum: string; lines?: Lines; line_id?: string };
type Loc       = CodeLoc | CommitLoc | NoteLoc;

type Resolved = { input: string; as: "commit" | "ref" | "date"; repo: string; ref: string; commit: Oid; commit_time: string };
type Base  = { resolved?: Resolved[] };          // one entry per When argument and per `ref` or `commit` given, per repository (7.8, 65)
type Page  = { more: boolean; cursor?: string };
type Group = { key: string; count: number };

type Label  = { provenance: "extracted"; resolver: string; tier: 1 | 2 | 3 | 4 };
type Trust  = "configured" | "client-reported";
type Author = { id: string; kind: "human" | "ai" | "mixed" | "unknown"; principal: string; agent: string;
                model?: string; model_trust?: Trust; harness?: string; harness_trust?: Trust;
                origin: "record" | "implicit" };
type Drift  = { anchor: string; line: number; drift: "none" | "changed" | "gone" | "unresolved";
                basis: "symbol" | "lines" | "blob"; head?: Oid };

type Commit = { loc: CommitLoc; time: string; subject: string;
  cut?: true;                                    // files or symbols kept their first 500, or a string was cut
  // detailed
  author?: { name: string; email: string }; parents?: Oid[]; body?: string;
  files?: { path: string; status: "A" | "M" | "D" | "T"; added?: number; deleted?: number }[];
  symbols?: { path: string; symbol: string; touch: "A" | "M" | "D" }[];
  contrib?: { kind: "human" | "ai" | "mixed" | "unknown"; name?: string; tool?: string; model?: string;
              signal: string; tier: 1 | 2 | 3 }[] };   // empty: no attribution signal, which means unknown

type ObsLine = { loc: NoteLoc; category: string;
  provenance: "stated" | "inferred" | "hunch" | null;  // null: the line carries no tag
  author: Author; written?: string;                    // stamp date
  date?: string; valid?: { from: string; to?: string };
  sources: { target: string; at?: string; resolved: boolean }[]; unsourced?: string;
  pointers: { type: "endorses" | "supersedes" | "contradicts"; target: string; line_id: string; resolved: boolean }[];
  anchors: Drift[]; write_id?: string;
  superseded_by?: NoteLoc[] };                         // the lines that supersede this one (4.4)

type ReadSet = { code: string[]; commits: string[]; notes: { path: string; checksum: string }[];
                 tools: { [tool: string]: number } };   // the read-set: what was served (5.2)

type SymbolInfo = { loc: CodeLoc; kind: string; name: string;
  // detailed
  signature?: string; parent?: string; refs?: number };

// ---- search ----
type SearchResult = Base & Page & { hits?: Hit[]; groups?: Group[];     // groups replaces hits when group_by is set
  skipped?: { scope: string; filter: string }[];                        // scopes a filter could not match
  unindexed?: { repos?: string[]; notes?: true };  // selected by a glob or the default, not searched: no index yet
  partial?: { repo?: string; stopped_at?: Oid;     // commit scans cut at their limit on work: hits cover the commits
                                                   // after stopped_at; until: stopped_at with a narrower path asks for the rest
              vault?: string; note?: string }[];   // the notes search, past 100,000 hits, stopped inside `note` of `vault`:
                                                   // hits rank the notes before it in vault and path order, and its lines
                                                   // read so far; a narrower path, vault or query asks for the rest
  match?: "partial"; words?: number };           // no hit held every word of a words query: notes lines holding at
                                                 // least half of its `words` words, most first
type Hit = { loc: Loc; scope: "code" | "notes" | "commits" | "diffs"; score: number;
  refs?: number; tier?: 1 | 2 | 3 | 4;           // code: references to the enclosing symbol, and their best tier
  matched?: number;                              // with match: "partial", the query's words this hit holds
  cut?: true;
  superseded_by?: NoteLoc[];                     // notes: the lines that supersede the hit's line (4.4)
  // detailed
  text?: string[];                               // the matching lines, verbatim
  signature?: string;                            // code: the enclosing symbol's signature
  line?: ObsLine;                                // notes
  commit?: Commit };                             // commits, diffs

// ---- read ----
type ReadResult = Base & { loc: Loc; text: string;       // a file span, a note span, or a unified diff, verbatim
  truncated: boolean; next?: Lines;
  cut?: true;                                    // text was shortened to the byte cap: no span holds the rest
  drift?: Drift[];                               // note: every anchor in the span whose drift is not "none"
  superseded?: { line: number; by: NoteLoc[] }[]; // note: every line in the span that later lines supersede (4.4)
  // detailed
  outline?: SymbolInfo[];                        // code: symbols overlapping the span
  cited_by?: NoteLoc[];                          // code: observation lines whose anchors point into the span
  lines?: ObsLine[];                             // note: every observation line in the span
  commit?: Commit };                             // diff

// ---- symbol ----
type SymbolResult = Base & Page & {
  symbols?: SymbolInfo[];                        // op definitions, outline
  edges?: SymbolEdge[];                          // op references, callers, callees
  exhaustive: boolean };                         // true only if every edge is tier 1; otherwise more may exist
type SymbolEdge = Label & { from: CodeLoc; to: CodeLoc; kind: "call" | "import" | "type"; depth: number;
  cut?: true;
  // detailed
  text?: string };                               // the line at `from`

// ---- map ----
type MapResult = Base & { node: string; kind: "root" | "group" | "repo" | "dir";
  children: { node: string; kind: "group" | "repo" | "dir" | "file"; files: number; bytes: number }[];
  notes: NoteLoc[];                              // observation lines anchored at or below this node
  truncated: boolean;                            // lists were cut to fit budget_tokens
  // detailed
  languages?: { lang: string; bytes: number }[];
  manifests?: CodeLoc[]; entry_points?: CodeLoc[];
  routes?: { name: string; method?: string; loc: CodeLoc }[];
  top_modules?: { path: string; in_degree: number }[];
  churn?: { days: 90; commits: number; authors: number };   // counted back from the head commit's time, not from now
  owners?: { pattern: string; owners: string[] }[] };

// ---- history ----
type HistoryResult = Base & Page & {
  commits?: Commit[];                            // op log, pickaxe; newest first
  blame?: { lines: Lines; commit: Commit;        // op blame; in line order
            cut?: true }[];                      // blame hit its limit on work: lines unchanged since commit, maybe older (7.8 row 94)
  groups?: { key: string; commits: number; added: number; deleted: number; authors: number }[];   // op activity
  signals?: { commits: number; with_signal: number } };  // set when author or kind was used: AI counts are a lower bound

// ---- links ----
type LinksResult = Base & Page & { edges?: Link[]; groups?: Group[] };
type Link = { kind: "package" | "schema" | "route" | "anchor" | "relation" | "evidence";
  from: Loc | { repo: string }; to: Loc | { repo: string }; depth: number;
  name?: string;                                 // package, service or route name; relation type
  label?: Label;                                 // package, schema, route
  drift?: Drift;                                 // anchor
  cut?: true;
  by?: { actor: string; kind: Author["kind"] };  // anchor, relation, evidence: who wrote the observation line at `from`
  // detailed
  text?: string };                               // the source line that states the link

// ---- note_append ----
type AppendResult = { note: string; checksum: string;       // checksum after the write
  write_id: string; author: Author;
  written: { line: number; line_id: string }[];
  unresolved?: Unresolved[];                     // the written lines that should point at a line and point at none (4.4)
  // detailed
  text?: string[];                               // the lines exactly as written
  served?: ReadSet };                            // the read-set, as logged (section 5.2)
type Unresolved = { line: number;                // as in `written`
  type: "endorses" | "supersedes" | "contradicts";
  target?: string; line_id?: string;             // the pointer as written; both left out when the line has none
  elsewhere?: { vault: string; note: string }[] };  // at most 5 notes that hold a line with that id

// ---- status ----
type StatusResult = {
  server: { version: string; schema: number; role: "indexer" | "reader"; principal: string; agent?: string;
            config_error?: string };             // why the exograph.toml on disk is not in force (7.8 row 104); left out when it is
  totals: { repos: number; behind: number; max_lag_seconds: number };
  repos: RepoStatus[];                           // concise: only repositories that are behind or were named in the call
  vault: { notes: number; lines: number;
           defects: number;                      // observation lines with no provenance tag or no evidence
           drifted: number;                      // anchors whose drift is not "none"
           rejected_authors: number;             // author records whose id does not match their fields (5.1)
           skipped: { oversize: number;          // notes over 8 MiB: not indexed and not served (3.3)
                      unreadable: number };      // notes, folders and write-log files the server could not read, plus symbolic links and notes and folders with a non-UTF-8 name or a `\` in it (7.8 row 107)
           failed_commits?: number };            // hosted: commit ticks in a row that failed (7.7); left out when 0
  // detailed
  author?: Author };                             // how this session's writes will be attributed
type RepoStatus = { repo: string; ref: string; indexed?: Oid;
  lag_seconds: number | null;                    // 0 when up to date; null before the first remote check
  sync_error?: { message: string;                // why the repository's last clone, fetch, remote check or index pass failed: one line
                 since: string };                // when the first failure of that run was seen (7.8 row 106); left out when no failure is on record
  // detailed
  indexed_at?: string; remote?: Oid; checked_at?: string;
  blobs?: number; text_bytes?: number; symbols?: number; commits?: number;
  skipped?: { binary: number; oversize: number; not_utf8: number;
              commits?: number } };              // commits whose change or notes tree was past the tree budget (7.8 row 93)
```

### 3.3 Errors

A failed call returns `isError: true` with `{ "error": { "code": ..., "message": ... } }`.

| Code | Meaning | Extra fields |
|---|---|---|
| `invalid_argument` | Schema violation, a broken "exactly one of" rule, or an argument that does not apply to the chosen `op` | `field` |
| `not_found` | No such repository, path, symbol, commit or ref; or no note served by that name: none exists, or its file is over 8 MiB, which the server does not read (the message says so, and `status` counts it under `vault.skipped.oversize`) | |
| `not_indexed` | It exists, but the index cannot answer for that revision or scope; or the commit's tree, or its change, expands to more than 2,000,000 entries or 256 MiB of paths, counting a shared subtree at every path (a "git bomb"; 7.8 row 84) | |
| `ambiguous` | Several candidates match | `candidates: Loc[]` |
| `cursor_expired` | An indexed head moved since the cursor was issued | |
| `stale_checksum` | The note changed since the caller read it | `checksum` (current) |
| `refused` | Write target is under `sources/`, under a directory whose name starts with a dot, has a file or directory name that starts with `-`, or is outside the vault; or the server was started without an agent listed in `exograph.toml`; or, over HTTP, a token that is not good, a credential id with too many failed attempts, or a session that already has 32 tool calls waiting (7.4) | |
| `invalid_line` | A line failed validation | `index`, `reason` |
| `internal` | The server failed: a disk, SQLite, git or config error, not a fault in the request; or the server is stopping and the write was not made (7.4) | |

## 4. Vault format

The reader accepts the vault as it is written today. Exograph never rewrites an existing
line, and what it writes is the canonical form below.

### 4.1 Notes

A note is a UTF-8 Markdown file, optionally starting with YAML frontmatter between `---`
lines. The reader uses `title`, `type` and `author` and ignores other keys. It must accept
what existing tools emit: plain, single-quoted and double-quoted scalars, including ones
wrapped onto following lines, and both list forms. Notes under `sources/` are immutable
and are indexed as text only. Every other note is derived, and its observation and
relation lines are parsed. Lines inside fenced code blocks are never parsed.
`sources/` is the top-level directory named exactly `sources` on disk. `note_append`
refuses a first directory that is `sources` after full case folding, canonical
decomposition with combining marks dropped, compatibility mapping and TR39 look-alike
mapping (`ſources`, `ṡources`, `ѕources`, `ʂources`, `ｓｏｕｒｃｅｓ`), or that the
file system resolves to `sources/`, any directory that starts with a dot or a
look-alike of one, and any file or directory name that starts with `-`.

`note_append` adds observations at the end of the note's `## Observations` section and
relations at the end of `## Relations`, creating a missing section at the end of the file.
It changes no existing byte. A note it creates starts with this frontmatter and heading:

```
---
title: Pricing
type: project
derived: true
author: claude-code
created: 2026-11-30
---
# Pricing
```

### 4.2 Lines

```
observation = "- [" category "] " text
relation    = "- " rel-type " [[" target "]]"

category    = one or more characters other than "]"          ; "[ ]", "[x]" and "[-]" are checkboxes, not categories
rel-type    = lowercase letter, then letters, digits or "_"
target      = a note title, or a path relative to the vault

Tokens recognised anywhere in an observation's text:
provenance  = "#stated" | "#inferred" | "#hunch"             ; exactly one per line
stamp       = "(by:" name [ "@" author-id ] " " date ")"     ; who wrote the line, and when
source      = "src:[[" target "]]" [ " @m" number | " @" date | " p." number ]
unsourced   = "(unsourced - owner fiat, " where ")"          ; instead of a source, for the owner's own rules and decisions
effective   = "@effective:" date                             ; directly after the category
            | "@effective[" date "," [ date ] ")"            ; from inclusive, to exclusive; open when the second date is absent
anchor      = "code://" ...                                  ; section 4.3
pointer     = "[[" target "#^" line-id "]]"                  ; section 4.4
wiki-link   = "[[" target "]]"
obs-date    = "(" date ")" as the last thing on the line     ; when the observation was true or said

name        = lowercase letter or digit, then letters, digits or "-"
author-id   = 8 lowercase hex digits
date        = YYYY | YYYY-MM | YYYY-MM-DD
```

Reading is by token and ignores order, so existing lines parse unchanged. Where a token
that belongs once on a line (provenance, stamp, `@effective`, the unsourced marker) appears
more than once, the last one counts. Writing is canonical, in this order: category,
`@effective`, text, provenance, stamp, sources or the unsourced marker, observation date.

```
- [decision] Price lookups go through code://github.com/acme/payments/src/price.rs#PricingClient.price@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c #inferred (by:claude-code@015ee0e9 2026-11-30) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)
- [status] @effective[2026-06-10,2026-07-27) Quotes were served from the legacy cache #stated (by:claude-code@015ee0e9 2026-11-30) src:[[Pricing review 2026-11-28]] @m9 (2026-07-27)
- depends_on [[Claims Intake]]
```

- **Provenance.** A note line carries `stated`, `inferred` or `hunch`. The fourth value,
  `extracted`, belongs to parser output (edges) and is never written on a note line.
- **Evidence.** `note_append` accepts an observation only if it has at least one source
  under `sources/`, or at least one `code://` anchor, or the unsourced marker. A source
  that points at a derived note is refused.
- **Stamp.** `note_append` always writes `(by:<agent>@<author-id> <today>)`, where today
  is the server's local date; the exact time is in the write log. A stamp without an id,
  or a line with no stamp, resolves to an implicit author: the stamp's name, else the
  note's frontmatter `author`, else `unknown`.
- **Validity.** `valid_from` is the `@effective` start, else the observation date.
  `valid_to` is the `@effective` end, else the start of the first line that supersedes
  this one (section 4.4), else open.
- **Relations.** A relation line gives `rel` a row of its own type. A `src:` gives a
  `src` row. Any other wiki-link gives a `mentions` row.
- **Defects.** A derived observation with no provenance tag, or with no evidence, is
  indexed anyway and counted in `status` as a defect.

### 4.3 Code anchors

```
anchor   = "code://" repository-id "/" path [ "#" fragment ] "@" commit
         | "code://" repository-id "@" commit                 ; a whole commit
fragment = "L" first [ "-L" last ]                            ; a line span
         | qualified-name                                     ; a symbol, as in sym.qname
commit   = 40 or 64 lowercase hex digits                      ; 7 or more are accepted when reading
```

- An anchor never contains whitespace. Within its token, the commit is the run of hex
  digits after the last `@` that is followed by at least 7 of them, and the anchor ends
  with that run, so a following `)` or `.` is not part of it. The fragment starts at the
  first `#`.
- The repository id is the longest configured repository id that prefixes the rest. If
  none does, the first three segments are taken as the repository id and the drift is
  `unresolved`.
- Whitespace and `%` are percent-encoded everywhere, and `#` inside the path. Nothing
  else needs encoding.
- If several symbols in the file share the qualified name, the anchor means the first in
  file order.

Drift compares the target at the pinned commit with the same path at the indexed head of
the repository's first tracked ref.

| `drift` | Meaning |
|---|---|
| `none` | The target's bytes are identical |
| `changed` | The path still exists, and the target's bytes differ |
| `gone` | The path, or the symbol, no longer exists |
| `unresolved` | The repository is not mirrored, or the pinned commit is not in the mirror |

`basis` says what was compared: `symbol` (the symbol's span), `lines` (the text of the
line span) or `blob` (the whole file: used for file anchors, and for a symbol when either
version could not be parsed).

### 4.4 Line ids and pointers

A line id is the first 12 hex digits of the SHA-256 of the line's bytes, taken without
the leading whitespace and `- ` marker and without trailing whitespace. Ids are computed,
never written on the line they name, so existing lines have ids without being touched.
Identical lines in one note share an id, and a pointer to it means each of them.
The first example line in section 4.2 has line id `7eb7bae91f7a`.

`[[Note Title#^<line-id>]]` points at one observation line. In a line whose category is
`endorsed`, `supersedes` or `contradiction`, each pointer gives `rel` a row of type
`endorses`, `supersedes` or `contradicts` from that line to the line pointed at. This is
how a review is recorded without touching the original line:

```
- [endorsed] Checked against the handler [[Pricing#^7eb7bae91f7a]] #stated (by:alex@2911fed2 2026-12-02) (unsourced - owner fiat, review 2026-12-02) (2026-12-02)
```

The category names what the line does: a `[supersedes]` line replaces the line it points
at, which stays in the note as it was. Notes written before this rule use `[superseded]`
for the same thing, and it is read the same way. `note_append` accepts either and writes
`supersedes`; answers give `supersedes` as the category of both (`ObsLine.category`, and
the `kind` filter and `group_by: "kind"` of `search`), while `read` text stays verbatim.

So that no reader has to work out which way a pointer runs, the line that is replaced
says so: `ObsLine.superseded_by` and a notes search hit's `superseded_by` list the lines
that supersede it, and a `read` of a note lists under `superseded` each line in the span
that later lines supersede, with those lines (`by`). These come from the index, and name
only lines the caller may read that the file still holds as indexed. A line is listed
whatever the superseding line's own date; `valid.to` says from when it stops holding.

If the line pointed at is later edited, its id changes and the pointer stops resolving.
`read` reports that on the pointing line (`resolved: false`).

A line can point at none from the start: its note is in another vault than the line it
names, the id is mistyped, or it has no `[[Note Title#^<line id>]]`. Then the old line
stays current. The answer to the `note_append` that wrote the line says so under
`unresolved`, at either verbosity: one entry for each pointer of a `supersedes`,
`endorsed` or `contradiction` line that `read` would give as `resolved: false`, and one
without `target` and `line_id` for such a line without a pointer. `elsewhere` names the
notes, in the vaults the caller may read, that hold a line with that id: at most 5, by
vault and then path. A place there is not counted as served. The member is left out when
every such line finds its line, and also when the server could not read the written lines
back; one that somebody else changed or moved by then has no entry. The write has landed
all the same.

## 5. Authorship

### 5.1 Author records

An author is an immutable record at `vault/.exograph/authors/<id>.md`, frontmatter only:

```
---
type: author
id: 015ee0e9
kind: ai
principal: alex
agent: claude-code
model: anthropic/claude-fable-5-2
model_trust: client-reported
harness: claude-code 2.1.332
harness_trust: client-reported
created: 2026-11-30
---
```

| Field | Source | Trust |
|---|---|---|
| `principal` | `exograph.toml` | trusted |
| `agent` | the server's start-up configuration | trusted |
| `kind` | `[agents.<name>]` in `exograph.toml`; default `ai` | trusted |
| `model` | `[agents.<name>]` if pinned there, else the `model` argument of `note_append`, else absent | `configured` or `client-reported` |
| `harness` | `[agents.<name>]` if pinned there, else the MCP client's reported name and version, else absent | `configured` or `client-reported` |

The id is the first 8 hex digits of the SHA-256 of these eight lines, each ending in a
line feed, with absent values left empty:

```
exograph-author/1
kind=ai
principal=alex
agent=claude-code
model=anthropic/claude-fable-5-2
model_trust=client-reported
harness=claude-code 2.1.332
harness_trust=client-reported
```

That block hashes to `015ee0e9`, the id above (`shasum -a 256`, first 8 digits).

- A new model, harness version or trust label is a new author, with no one deciding it.
- A human author is the same record with `kind: human` and no model.
- The server writes a record the first time that author writes, and never changes one. A
  record whose id does not match its fields is rejected and reported in `status`. An id
  already held by a different record of the vault is not an error: the new author's
  record then takes a `salt` (7.5).
- **Implicit authors** are not files. For a name found in a stamp without an id, or in a
  note's frontmatter, the index holds a record with that name as `agent`, the root's
  principal, the kind given under `[legacy]` in `exograph.toml`, else the `kind` of the
  name's `[agents]` table (`ai` when the table gives none), else `unknown`, and no model
  or harness.
- The MCP protocol reports the client's name and version (`clientInfo`: in `initialize`
  up to protocol 2025-11-25, in request `_meta` from 2026-07-28). It never reports
  the model, which is why `note_append` takes one.

### 5.2 Write log

Each server process appends to its own file,
`vault/.exograph/writes/<YYYY-MM>/<session>.jsonl`, one JSON object per `note_append`
call. One file per session means two processes never write the same file, so the log
merges in git without conflicts. `<session>` is 12 random hex digits chosen at start-up;
`<YYYY-MM>` is the month the session started.

```json
{
  "v": 1,
  "id": "8c41d2e09a7b.3",
  "order": 1207,
  "time": "2026-11-30T22:14:05Z",
  "session": "8c41d2e09a7b",
  "author": "015ee0e9",
  "note": "projects/pricing.md",
  "before": "sha256:<64 hex>",
  "after": "sha256:<64 hex>",
  "lines": ["- [decision] Price lookups go through ... (2026-11-28)"],
  "served": {
    "code": ["code://github.com/acme/payments/src/price.rs#PricingClient.price@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c"],
    "commits": ["code://github.com/acme/payments@9b1c0d2e3f4a5b6c7d8e9f0a1b2c3d4e5f6a7b8c"],
    "notes": [{ "path": "sources/reviews/pricing-review-2026-11-28.md", "checksum": "sha256:<64 hex>" }],
    "tools": { "search": 7, "read": 4, "symbol": 2 }
  }
}
```

In the file each object is on one line. The example is wrapped for reading.

- `id` is `<session>.<n>`, with `n` counting this session's writes from 1.
- `order` is the write's place in its vault's write order: one more than the highest
  `order` of an entry in that vault's log, taken under `<root>/.lock`, so it orders
  the vault's writes as they were made, whatever their sessions and seconds, and no
  two entries of a vault share a number, while one root writes the vault. Two clones
  of a vault written apart and then merged can repeat numbers; their entries are
  still taken in `order`. It counts per vault, so it says nothing about writes to
  other vaults. It is at most 2^53; a line with a larger one is damaged. Lines
  written before it was recorded have none.
- `before` and `after` are the note's checksums around the write. `before` is `null`
  when the write created the note.
- `lines` holds the lines exactly as written to the note.
- `served`, the read-set, is everything the server served to this session before the write, without
  duplicates: `code` and `commits` as anchors at the granularity served (a symbol, a line
  span or a file), `notes` by path and checksum, and `tools` as the number of calls per
  tool. It is recorded by the server from its own responses, every location in every
  answer, concise hits included: it says what the writer was shown, not what it used. A
  client cannot add to it. Lines logged before the freeze name it `read_set`, and are
  read as written. On a schema-2 root a note of another vault is named only when
  everyone who reads the logged vault also reads that one (7.5); the others are left
  out and counted in `"redacted": <n>`, after `notes`, which is absent when nothing
  was left out. The `note_append` answer still shows the writer all it was served.
- Each note left out is named by a read line in the log of its own vault, in the file
  of the same session, written after the entry and before the note, one line per
  vault: `{"v": 1, "write": "<id>", "time": ..., "vault": "<vault written>", "notes":
  [{"path": ..., "checksum": ..., "at": <n>}]}`. `write` and `vault` say whose
  read-set it completes, and `at` is the note's place, from 0, among the `notes` of
  the whole read-set. A read line has no `id` and no `note`, so it is never taken for a
  write; one whose write is not indexed adds nothing. In `write_read` its notes are
  rows of the write (`vault` the vault written), with `note_vault` the vault of the
  read line and `ord` 2^32 + `at`. Older servers count a read line as a damaged entry.
- The log is truth. It is never rewritten, and the catalog tables `write` and
  `write_read` are rebuilt from it.
- The log line is written first, then the note. A log entry whose lines are not in the
  note is an abandoned write and is ignored. So is an entry with the same `note` and
  `before` as another whose `after` the note was found in later (its checksum now, or
  the `before` of another entry) when its own `after` was not: the other one landed.
  So is an entry followed by another with the same `note`, `before`, `after` and
  `lines`: the later one found the note unchanged, so the earlier never landed, and a
  retry with identical lines gets the credit, whatever its session and second. Entries
  follow one another in `order`; lines without it come by `time`, then `session`.
- A write to a note lands whole or not at all. Of two concurrent writes that expect the
  same checksum, exactly one succeeds.

## 6. What version 1 decides

The architecture left these open. Each is settled above, and the freeze covers them.

| # | Choice made here | Where |
|---|---|---|
| 1 | The table for commits is named `commits`, because `COMMIT` is an SQL keyword. | 2.1 |
| 2 | Added tables the architecture implies but does not list: `meta`, `head` (so the indexed-head flip is in the same transaction as the data), `chain` (first-parent order), `symkey`, `repo_ref`, `write_read`, and three FTS tables. | 2 |
| 3 | The text index stores trigram postings per blob with no positions (`detail=none`). Candidates are an AND of trigrams, verified against text read from git. | 2.1 |
| 4 | `change` rows carry no rename detection. A rename is a delete and an add; similarity belongs to `lineage`. | 2.1 |
| 5 | A commit with no attribution signal has no `contrib` row, and tools report it as `unknown`. | 2.1 |
| 6 | `identity` and `owner` are keyed per repository, since `.mailmap` and CODEOWNERS are per-repository files. | 2.2 |
| 7 | Verbosity levels are `concise` and `detailed`. No `$ref` or schema combinator reaches a client. A `search` filter that cannot apply to a scope is reported under `skipped`, not rejected. | 3 |
| 8 | `links` also serves note-to-note relations and write-log evidence edges, since no other tool can walk them. | 3.1 |
| 9 | `note_append` takes structured lines and renders them itself. It can create a note. It never touches frontmatter or existing lines. | 3.1, 4 |
| 10 | Valid time uses the `@effective` qualifier. Line ids are content hashes, and `[[Title#^id]]` pointers express endorsement, supersession and contradiction. | 4.2, 4.4 |
| 11 | Anchors may also name a line span (`#L10-L42`) or a whole commit. Drift has four values and states what was compared. | 4.3 |
| 12 | Author ids are 8 hex digits and also cover `kind` and the two trust labels, beyond the four fields the architecture names. | 5.1 |
| 13 | Author records and the write log live under `vault/.exograph/`. The log is one file per session, and the read-set is kept in full until its size is measured. | 1, 5 |
| 14 | The agent name comes from how the server process is started; only agents listed in `exograph.toml` may write. | 1, 5.1 |

Not in this contract, to be added by decision note in the stage that needs them: the
blame cache, an index over diff text, and any table for forge sources.

## 7. Version 2: scopes, identity and access

**Status: frozen on 2026-12-05** (`docs/decisions/2026-12-05-contract-v2-frozen.md`).
Implemented: 7.1 to 7.7; hosted mode (7.4, and the commits of 7.7) is a preview in
v0.1. Decided in outline in `docs/decisions/2026-12-03-scopes-identity-agents.md`; the
shapes were proposed in `docs/decisions/2026-12-03-contract-v2.md`. Where this section
is silent, version 1 holds. The failing questions that version 2 must pass are `a1` to `a8` in
`eval/compare/facts.py`.

### 7.1 Identities

There are three kinds of identity, each written `<kind>:<name>` with `name` as in 4.2:

- `person:<name>`, a human member of the organisation;
- `agent:<name>`, a lasting identity with credentials of its own. It is not a session and
  not a model;
- `team:<name>`, a group of people and agents. A team owns a vault and holds grants. It
  never writes.

```toml
# <root>/exograph.toml, schema 2
schema       = 2
organisation = "larkspur"            # replaces `principal`

[people.alice]
teams = ["platform"]

[people.bob]

[agents.juno]
kind  = "ai"                         # human | ai; default "ai"
owner = "team:platform"              # required: a person or a team
teams = ["platform"]                 # grants when it acts as itself
# ceiling = ["org", "team", "person", "agent"]   # vault kinds it may reach when acting
#                                                # for someone else; default all four
# model, harness: pinned as in version 1

[agents.alice-assistant]
kind  = "ai"
owner = "person:alice"
```

- A team exists when a person or an agent names it. Names are unique across people,
  agents and teams, with case ignored (two names that differ only in case would share
  a vault directory on a file system that ignores case).
- Every agent has exactly one owner. An agent owned by a person may act for that person
  only. An agent owned by a team may act for any person in that team.
- When an owner leaves (their `[people.<name>]` table is removed), each agent they owned
  passes to the first team that agent belongs to; an agent with no team is suspended
  and its credentials refused until it is given an owner. Lines already written keep
  the owner recorded at the time.
- So an `owner = "person:<name>"` with no `[people.<name>]` table is read as an owner
  who left, not as an error. The config is refused when an agent has no owner, when
  the owner is an agent, when it is `team:<name>` and no person or agent names that
  team, when it is `person:<name>` and the name is an agent's or a team's, and when a
  name is used twice across people, agents and teams.
- `kind = "mixed"` is refused in schema 2: a person working through an agent is the
  chain `person:<name> > agent:<name>` (7.3), not a kind. Schema 1 keeps `mixed`, and
  records and answers that carry it are read as they are.
- A suspended agent's own vault, `agent/<name>`, is sealed: no chain reaches it, the
  owner who left included, and its unfinished work stays there as written. Naming a new
  owner in `exograph.toml` restores access, by the rules of 7.3.
- A schema-1 file is read through the same model: its principal is the only person,
  every listed agent is owned by `person:<principal>`, with no teams and a full
  ceiling. Schema-2 keys (`organisation`, `[people]`, `owner`, `teams`, `ceiling`) are
  refused in schema 1, and `principal` and `[vault]` in schema 2.

### 7.2 Vaults

```
<root>/
├── exograph.toml
├── vaults/                          TRUTH. One git working tree per vault
│   ├── org/
│   ├── team/<name>/
│   ├── person/<name>/
│   └── agent/<name>/
├── credentials/                     STATE. One file per credential, holding a hash of the
│                                    token, never the token. Not truth, not derived, never in a vault
├── mirrors/                         as version 1
└── index/                           as version 1, plus the vault of every note row, and
                                     events-v1.sqlite (7.8 row 100)
```

- A vault's id is its path under `vaults/`: `org`, `team/platform`, `person/alice`,
  `agent/juno`. A vault is created, with `git init`, the first time something is
  written to it.
- A vault's directory, and its kind's directory under `vaults/`, are used only when
  spelled on disk exactly as the id. A directory the file system finds by folding case,
  such as a departed `bob`'s `person/bob` for a new `person:bOb`, belongs to another
  name: reads see no such vault, and a write to it is `refused` until the owner renames
  or removes the directory.
- Each vault keeps its own `.exograph/authors/` and `.exograph/writes/` as in 5.1 and
  5.2, so a vault can be moved, cloned or deleted without the others.
- A note is named by its vault and its path inside the vault. `NoteLoc` gains
  `vault: string`. The same path in two vaults is two notes.
- A schema-1 root is read as schema 2 with one vault, `person/<principal>`, at the
  configured vault path, and the principal as its only person.

### 7.3 Who reaches what

A caller is a **chain**: the identity the work is for, then each agent that acted, last
of all the one making the call. A person working directly is a chain of one. An agent
acting as itself is a chain of one. `alice-assistant` acting for Alice is
`person:alice > agent:alice-assistant`. If that agent calls `review-bot`, the chain is
`person:alice > agent:alice-assistant > agent:review-bot`.

| First in the chain | Reaches |
|---|---|
| `person:P` | `org`; `team/T` for each team of P; `person/P`; `agent/A` for each agent A that P owns or that a team of P owns, to read only |
| `agent:A` | `org`; `team/T` for each team of A; `agent/A` |

Each further agent in the chain cuts the reach down to the vault kinds in its
`ceiling`, and to nothing if it may not act for the chain's first identity (7.1). Reach
never grows along a chain.

Every agent after the first identity must be allowed to act for that first identity,
whatever the agents between them:

| First in the chain | A later agent may act when its owner is |
|---|---|
| `person:P` | `person:P`, or a team P is in |
| `agent:A` | a team A is in |

An agent owned by a person acts only for that person, never for an agent. An agent
owned by a team acts for any member of the team, person or agent. A chain names no
identity twice, and every identity in it must be in the config. A chain that reaches
nothing (an identity the config does not hold, a suspended agent, an agent that may
not act) is refused as a whole, with the reason: the stdio server does not start,
and a write is `refused`.

- Read and write reach are the same except that an owner's reach into an agent's vault
  is read-only. There are no roles inside a vault (read but not write) in version 2: the
  vault is the boundary, and a fact that only some members may read goes in a narrower
  vault.
- A vault outside the caller's reach answers exactly as a vault that does not exist:
  `not_found`, never `refused`, so its existence does not leak (Krimto's rule).
- Every response that searched notes lists the vaults it searched under `vaults`. It
  never names one outside the caller's reach, and rule 5 is met by listing what was
  searched.
- `note_append` writes into one vault. Without a `vault` argument it writes into the
  chain's own private vault: `person/P` when the chain starts with a person, `agent/A`
  when it starts with an agent. Sharing is a deliberate act.

### 7.4 Credentials and transports

- **Local, over stdio**, for one person on their own machine:
  `exograph serve --root <dir> --as <identity> [--for <identity>]...`. The caller can
  read every file anyway, so the server labels identity `local`: it is enforced for
  answers but proves nothing. `--as` names the actor; `--for` is given once for each
  earlier identity, in chain order:
  `--as agent:review-bot --for person:alice --for agent:alice-assistant`. A `--for`
  value may also hold several identities (`person:alice > agent:alice-assistant`).
- The version 1 flag `--agent <name>` stays. On a schema-1 root it means
  `--as agent:<name> --for person:<principal>`, except that the principal's own name,
  when listed under `[agents]`, is the principal acting alone, `person:<principal>`;
  as in version 1 a name that is not listed starts a server that reads and cannot
  write. On a schema-2 root it means `--as agent:<name>` and is checked like `--as`.
- **Hosted, over streamable HTTP**: `exograph serve --root <dir> --http <addr>`. Every
  request carries `Authorization: Bearer <token>`. The server takes the chain from the
  credential and from nothing else, and labels identity `credential`.
  - MCP is served at `/mcp`. The server binds only a loopback address unless
    `--allow-remote` is given. It does not speak TLS; a remote deployment terminates TLS
    in front of it.
  - A request whose token is good is then checked before any path is served, on every
    route: it must carry one `Host` header, which with the authority of an
    absolute-form target names `localhost`, `127.0.0.1`, `[::1]`, the address the server
    is bound to (not a wildcard address), or a name given with
    `--allowed-host <name>`, repeatable. A name without a port matches any port;
    `<name>:<port>` matches only that port. A request with an `Origin` header is
    refused, since no browser client is supported, except on the routes of the web UI
    below. Either is `403` with the body of 3.3, code `refused`. `--allow-remote` changes only which addresses may be bound, never
    this check: behind a TLS proxy, pass the name clients use with `--allowed-host`, or
    have the proxy send a loopback `Host`.
  - A client has 10 seconds to send a request's head, counted from the connection's
    start or the end of the previous answer; then it is disconnected, which also
    closes idle kept-alive connections. At most 128 connections are served at once,
    and with `--allow-remote` at most 32 from one source; a connection beyond that is
    closed as it comes in. The proxy in front of a remote deployment should also time
    out and buffer request heads, as every client then shares its address.
  - A missing, malformed, unknown, wrong, expired or revoked token, a credential whose
    parent is revoked or expired, and a chain that no longer reaches anything all get
    the same answer: `401`, `WWW-Authenticate: Bearer`, and the body of 3.3 with code
    `refused` and message `unauthorized`, given no sooner than 100 ms after the request
    came in, whichever check failed. A config that cannot be read is `503` with code
    `internal`.
  - Failed attempts are counted by source (the peer's address; an IPv6 address by its
    /64) and credential id a token names (`exg_<id>_...`), whether or not a credential
    of that id exists, and by source alone. After 10 refused tokens for one id from one
    source within 60 seconds of the first, or 100 from one source over any ids, every
    wrong token from that source, for that id or for any, is answered `429`, with
    `Retry-After` in seconds and the body of 3.3, code `refused`, saying there were too
    many failed attempts, until the 60 seconds are over. The token is still checked and
    the right one gets in, so no one can lock a credential's owner out, from another
    address or from behind the same proxy. A `429` of a wrong token also takes at least
    100 ms. A good token clears the count for its source and id. A token without an id
    is counted only by source; a request without a token is not counted.
    At most 4096 ids are counted at once; a refusal is never dropped to make room,
    and while every counted id is refused a new one is not counted.
  - The credential, its parents, and its chain under `exograph.toml` are checked again
    on every request, so a revocation or a person who left takes effect at the next
    request. The `[people]` and `[agents]` tables are read again for every request;
    a running server, hosted or not, follows the `[[repo]]` tables too (7.8 row 104);
    any other change to `exograph.toml` needs a restart.
  - An MCP session belongs to the credential that opened it. A request in that session
    with another credential is answered `404`, as a session that does not exist.
    An issued credential and the credentials exchanged from it, and from those, may
    have at most 32 sessions open together, and the server at most 128 over every
    credential; fewer when the process has few file descriptors (sessions may hold at
    most half of those free at start, and one line at most half of the sessions). A
    request without a session id (one that would open a session, and a request on
    protocol `2026-07-28`, which opens none) is answered `429` when the line has its
    share, and `503` when the server has its total, with the body of 3.3, code
    `refused`. A session ends on `DELETE` or after five minutes without a request.
  - Each MCP session is one write-log session (5.2) with its own read-set, as one stdio
    process is. A request on protocol `2026-07-28`, which has no sessions, is a
    write-log session of its own. A session's tool calls run one at a time; calls of
    different sessions run side by side, except writes (`note_append`), which run one
    at a time across all sessions and never during a hosted commit (7.7). Calls sent
    at once in one MCP session wait their turn behind its running call, at most 32 of
    them; a call sent while 32 wait is answered at once as a failed call, code
    `refused`. A waiting call that the client cancels (`notifications/cancelled`)
    leaves the queue without running and gets no answer. A connection that closes
    cancels nothing: the call keeps its place and runs, and the client may resume its
    stream with `Last-Event-ID` to read the answer.
- **The web UI** (`docs/decisions/2026-12-21-embedded-ui.md`; row 98). `exograph serve
  --http <addr> --ui` also serves the UI's pages at `/` and its API at `/api/*`, which
  `docs/contract/api-v1.json` specifies: `POST /api/<tool>` runs one of the eight tools
  for the caller, as an MCP `tools/call` does, and `GET /api/session` names the caller
  and its vaults. `/api/*` is authenticated as `/mcp` is, with the same `401`, `429`
  and `Host` rule. The pages and `/api/*` accept an `Origin` that is the server itself
  (`http://` or `https://` followed by exactly the request's `Host`) and refuse any
  other with `403`; `/mcp` and `/credential` still refuse every `Origin`. Pages hold no
  data and need no token. `exograph ui --as person:<name>` serves the same pages and
  API to one person on their own machine: it binds `127.0.0.1` only, the bearer token
  is one it makes for the run, and the caller is that person with identity `local`, as
  over stdio. It never commits a vault (7.7). `GET /api/events` streams the live
  activity of the root to the caller as server-sent events, and `GET /api/trace` pages
  back through it, newest first (row 100).
- **Stopping.** A stdio server stops when its client closes standard input; either
  server stops on SIGTERM or SIGINT. It then takes no more requests and waits up to 35
  seconds for its tool calls, running or queued (a write waits up to 30 seconds for the
  root's write lock). After that no write begins: one that gets the lock later fails
  with `internal` and writes nothing, and one under way is finished. A hosted server
  then commits once more (7.7). The process exits with status 0. Over stdio, the
  answers of calls that end within 5 seconds of the end of input are written, and no
  later ones: such a call is done but not answered. A client keeps reading standard
  output after it closes standard input, until the process exits, or an answer can be
  cut short.
- `exograph credential issue --root <dir> --as <identity> [--for <identity>]...
  [--expires <duration>]` runs on the host. It checks the chain as 7.3 does, prints the
  credential with its token once, and stores the token's SHA-256 under `credentials/`.
  Without `--expires` (`90s`, `45m`, `12h`, `30d`, at most `3650d`) the credential
  does not expire.
  `exograph credential revoke --root <dir> <id>` marks it revoked; lines written with it
  keep their author, and their write-log entries keep the credential's reference (7.5). Answers do
  not flag lines written under a credential revoked later. `exograph credential list
  --root <dir>` prints every credential with its state (`live`, `revoked` or `expired`)
  and its reference (`ref`), and never a token; a file that is not a readable credential is skipped with a
  warning on standard error, and authenticates nothing.
- A credential is one file, `credentials/<id>.json`, mode 0600, in a directory of mode
  0700:

  ```json
  {"v":1,"id":"3f9a0c1d2b4e","chain":"person:alice > agent:alice-assistant",
   "created":"2026-12-03T10:00:00Z","expires":"2026-12-03T11:00:00Z",
   "parent":"0a1b2c3d4e5f","token_sha256":"<64 hex digits>"}
  ```

  `expires`, `parent` and `revoked` (a time) are left out when empty. The id is twelve
  random hex digits. A token is `exg_<id>_<64 hex digits>`, the last part 32 bytes from
  the operating system's random source; the server finds the file by the id and
  compares the SHA-256 of the whole token in constant time.
- **Exchange**: `POST /credential/exchange` with a valid token and `{"agent": "<name>"}`
  returns a token for the same chain with that agent added, if 7.1 allows it to act for
  the chain's first identity. It expires within an hour and cannot be exchanged into a
  longer chain than eight.
  - It expires an hour after the exchange, or when its parent does if that is sooner.
    Its file names the parent, and it is refused whenever any credential up its line of
    parents is revoked or expired.
  - An issued credential and the credentials exchanged from it, and from those, share
    one count: together they may be exchanged at most 10 times in 60 seconds, and may
    have at most 64 live exchanged credentials at once. More are `429` with
    `Retry-After` and the body of 3.3, code `refused`. When the server starts, and
    every 10 minutes while it runs, the files of exchanged credentials that expired an
    hour or more ago are removed; issued credentials are never removed.
  - The answer is `200` with `{"id", "token", "chain": [...], "expires"}`. A body that
    is not `{"agent": "<name>"}`, a name that is not an agent's, an agent already in the
    chain and a chain longer than eight are `400`; an agent that may not act is `403`.
    Both carry the error body of 3.3, with the reason.

### 7.5 Author records

Version 2 replaces `principal` and `agent` with the chain and its owners:

```
---
type: author
id: 6907aef2
kind: ai
actor: agent:review-bot
chain: person:alice > agent:alice-assistant > agent:review-bot
owners: agent:alice-assistant=person:alice; agent:review-bot=team:platform
identity_trust: credential
model: anthropic/claude-opus-5-5
model_trust: client-reported
harness: claude-code 2.1.334
harness_trust: client-reported
created: 2026-11-09
---
```

| Field | Source | Trust |
|---|---|---|
| `chain` | the credential, or the `--as` and `--for` start-up flags | `identity_trust` |
| `actor` | the last identity in `chain`; not hashed, as it is implied | as `chain` |
| `kind` | the actor's `kind`, or `human` for a person | as `chain` |
| `owners` | the owner of each agent in the chain, at the time of writing, in chain order | as `chain` |
| `identity_trust` | `credential` over HTTP, `local` over stdio | trusted |
| `model`, `harness` | as version 1 | as version 1 |

The id is the first 8 hex digits of the SHA-256 of these nine lines, each ending in a
line feed, with absent values left empty:

```
exograph-author/2
kind=ai
chain=person:alice > agent:alice-assistant > agent:review-bot
owners=agent:alice-assistant=person:alice; agent:review-bot=team:platform
identity_trust=credential
model=anthropic/claude-opus-5-5
model_trust=client-reported
harness=claude-code 2.1.334
harness_trust=client-reported
```

That block hashes to `6907aef2`. The stamp on a line is unchanged: `(by:<actor name>@<id>
<date>)`. Version 1 records stay valid and are read as a chain of one, the `agent`, with
`identity_trust: local`.

- All new writes, on schema-1 roots too, get version 2 records. On a schema-1 root a
  write through `--agent claude-code` is the chain `person:<principal> > agent:claude-code`,
  so the same model and harness give another id than version 1 gave.
- A person alone has no owners; the `owners` line is then left out of the record and
  hashed as empty.
- A version 1 record, and the implicit author of a legacy name on a schema-1 root, is
  presented as `person:<principal>` when its agent is the principal's own name, and
  otherwise as `agent:<name>` owned by `person:<principal>`: in version 1 the
  principal answered for every agent. On a schema-2 root an implicit author is
  `person:<name>` for a name under `[people]`, else `agent:<name>`, with no owner.
  Implicit authors keep their version 1 ids.
- The `author` filter's `principal` matches the chain's first name or the name of any
  owner; `agent` matches the actor's name.
- **Salt.** An id has 32 bits, and `model` and `harness` are client-reported, so a
  writer can search for fields whose id equals the id another author will get, and
  write first. When a write finds the id of its fields held by a valid record with
  other fields, or by an author the config defines, it uses its own salted record in
  that vault if it has one (found by its fields), else writes a new record with
  `salt: <16 random hex digits>` after `harness_trust`. The id of a salted record
  hashes the nine lines and then `salt=<salt>` and a line feed. No one can take a
  salted id ahead of its author. A record without `salt` hashes as before, so every
  existing id stays valid. A file at the id that is not a valid record is still never
  rewritten, and the write is refused. A `model` argument is at most 200 characters.

Each write-log entry (5.2) also records `vault` and, as `credential`, the credential's
reference: not its id, which every token carries and which a vault's git history would
spread, but the first 16 hex digits of the SHA-256 of `exograph-credential-ref/1`, a
line feed, and the hex `token_sha256` of its file. Only the host's `credentials/` maps a
reference back to its credential (`credential list` prints both). Its read-set names
notes as `{vault, path, checksum}`. The log, and in hosted mode the vault's git, is open
to every reader of the vault, so a note of vault W is named in the entry in the log of
vault V only when every identity of the config whose reach (7.3) holds V also holds W.
Otherwise the entry counts it in `redacted`, and the note is named instead by a read
line (5.2) in the log of W, which is open to exactly those who may know it. So a vault's
log names only notes of vaults that every one of its readers reads. A write to `org`
never names a note of a team, person or agent vault in `org`; a write to a private vault
names everything its one reader read. The index joins the read lines to their writes,
so the read-set and its evidence edges (`links`) show each caller every note of it in a
vault the caller reads, and nothing of the rest: not its path, and not the count, which
only the raw log holds. The entry keeps `"v": 1`; `vault` follows `author` and comes
before `note`; `credential` sits between them and is left out over stdio. Until writes
take a `vault` argument, the single-vault code writes into `person/<principal>` on a
schema-1 root and `org` on a schema-2 root (`vaults/org`),
and refuses a caller that may not write there.

### 7.6 Responses and tools

```ts
type Author = { id: string; kind: "human" | "ai" | "mixed" | "unknown";
                actor: string; chain: string[]; owners: { [agent: string]: string };
                identity_trust: "credential" | "local";
                model?: string; model_trust?: Trust; harness?: string; harness_trust?: Trust;
                origin: "record" | "implicit" };
```

| Tool | Change |
|---|---|
| all reading notes | `NoteLoc` gains `vault`. Responses list the vaults searched under `vaults` |
| `search` | New `vault` filter (vault ids, with `*`). A note hit carries `vault`, and at `concise` also `by: { actor, kind }`, so who wrote a line needs no second call. The `author` filter matches any identity in the chain |
| `read`, `links` | A note target takes `vault`. Without it, a path found in exactly one vault in reach resolves there, and in several is `ambiguous` |
| `note_append` | New `vault`; default as in 7.3 |
| `status` | Reports the caller's chain, `identity_trust` and the vaults in reach. `server` gains `chain`, `identity_trust`, `vaults` (read) and `write_vaults` (default first), and keeps `principal` (schema 2: the organisation) and `agent` (the actor's name) |

The input schemas of a schema-2 root are `docs/contract/tools-v2.json`: version 1 plus
`vault` on `search`, `read`, `links` and `note_append`. A schema-1 root keeps
`tools-v1.json`.

### 7.7 Git in vaults

In local mode the server runs git in a vault only to create it (`git init`, 7.2), and
never commits. In hosted mode it
is the only writer of every vault: it commits the writes it has made, at most every
`commit_seconds` (default 30), with the write ids in the commit message. Pushing vaults
to a remote and edits made outside the server are not in version 2. Nor is erasing a
line from history: a line written is in the vault's git for good. A private vault is a
separate repository, so what is written there never enters a shared vault's history.

- `commit_seconds` is set in `exograph.toml`, schema 2 only, and is at least 1:

  ```toml
  [hosted]
  commit_seconds = 30
  ```

- Every `commit_seconds` the server commits each vault written since its last commit,
  with no write running: `git add -A` in the vault, leaving out the server's own
  temporary files (`.<name>.<session or author>-<16 hex>.tmp`), then one commit by
  `exograph <exograph@localhost>`, hooks not run: every git command the server runs
  in a vault sets `core.hooksPath=/dev/null` and `core.fsmonitor=false`, so no hook
  of the vault's `.git` runs, `--no-verify` or not. Its subject is `exograph: <n> writes`
  and its body has one `Exograph-Write: <write id>` line for each write-log entry (5.2)
  the commit adds; a read line is no entry. A write counts as written to its vault and
  to every vault its caller reads, where it may have left read lines. At start it does the same for every vault, so writes made before
  (by a local server, or before a restart) are committed at the first tick. When it
  stops (7.4) it commits once more, after its last write.
- A vault whose commit fails stays pending and is tried again at the next tick.
  `status` counts in `vault.failed_commits` the ticks in a row that failed, summed
  over the vaults the caller reads, until each vault's next commit succeeds. At start,
  holding the root's write lock, the server removes a vault's `.git/index.lock` that is
  older than the server, which a git stopped in the middle of a commit leaves, and says
  so on standard error; a newer one is left alone.
- A vault directory without its own `.git` is not committed. A schema-1 vault is
  never committed (row 46).

### 7.8 What version 2 decides

| # | Choice | Where |
|---|---|---|
| 15 | `organisation` replaces `principal`; identities are `person:`, `agent:` and `team:` names in one namespace | 7.1 |
| 16 | An agent owned by a person acts only for that person; one owned by a team acts for any person in it | 7.1 |
| 17 | A departed owner's agents pass to their first team, or are suspended | 7.1 |
| 18 | Vaults live under `vaults/<kind>/<name>`, each a git repository with its own authors and write log | 7.2 |
| 19 | Reach is fixed by the first identity in the chain and only narrowed by later agents, through a `ceiling` of vault kinds | 7.3 |
| 20 | An unreachable vault is `not_found`, never `refused` | 7.3 |
| 21 | A write without a `vault` goes to the chain's private vault | 7.3 |
| 22 | Tokens are stored hashed under `credentials/`, outside every vault and the index; exchange adds one agent, for at most an hour, up to eight links | 7.4 |
| 23 | Author ids hash the chain, the owners and `identity_trust` (`exograph-author/2`); the line stamp is unchanged | 7.5 |
| 24 | A search hit on a note says who wrote it at `concise` | 7.6 |
| 25 | In hosted mode the server commits to vaults on a timer | 7.7 |
| 26 | A person owner with no `[people]` table has left (not a config error); the other owner errors are listed | 7.1 |
| 27 | A schema-1 file reads as one person, the principal, who owns every listed agent | 7.1 |
| 28 | Every later agent must be able to act for the chain's first identity; for an agent first, only an agent owned by a team that agent is in qualifies | 7.3 |
| 29 | A chain that reaches nothing is refused whole, with the reason, rather than served with an empty reach; no identity appears twice | 7.3 |
| 30 | `--for` repeats once per earlier identity, or holds a chain; `--agent` keeps its version 1 meaning on schema-1 roots and is `--as agent:<name>` on schema-2 roots | 7.4 |
| 31 | New writes are version 2 records on every root; version 1 records and implicit authors are presented in the version 2 shape as described, keeping their ids | 7.5 |
| 32 | The `principal` filter matches the chain's first name or any owner's name | 7.5 |
| 33 | The write log keeps `"v": 1` and adds `vault` and `credential` (absent over stdio) | 7.5 |
| 34 | A schema-1 root reads as before for every caller: one vault, `person/<principal>`. A write there names that vault or none; any other vault is `refused`. Its answers gain `vault` on note locations and no `vaults` list | 7.2 |
| 35 | On a schema-2 root, a session without a caller reads no vault | 7.3 |
| 36 | A write to a vault outside the write reach is `refused` whether or not the vault exists, with the same wording either way | 7.3 |
| 37 | An owner reads its agents' vaults and does not write them | 7.3 |
| 38 | Vaults are ordered by id text. Note ids follow (vault, path). Equal scores order by repository, vault, path, line | 7.2 |
| 39 | Wiki links, `src:` citations and pointers resolve inside the note's own vault | 7.2 |
| 40 | Author records, the write log and the counts are kept per vault. `status` counts only the vaults the caller reads | 7.2 |
| 41 | `vaults` lists the vaults in reach that the call looked in, from the config, whether or not they hold anything yet | 7.6 |
| 42 | A search `vault` pattern matching no readable vault matches nothing, without an error. `vault` is a dash for code, commits and diffs | 7.6 |
| 43 | `author.agent` matches any agent in the chain. `by` is on every observation-line hit, at both verbosities | 7.6 |
| 44 | A name is looked up by path, then by title, in each readable vault. Found in several, it is `ambiguous`, and each candidate names its vault | 7.6 |
| 45 | `vault` on `read` and `links` applies to a note target only | 7.6 |
| 46 | The server runs `git init` when a write creates a vault, in local mode too. If that fails, the empty directory is removed. A schema-1 root never runs git | 7.7 |
| 47 | A read-set note is `{vault, path, checksum}`. An entry without `vault` means the vault whose log holds it | 7.5 |
| 48 | An evidence edge to a note outside the reader's reach is left out | 7.3 |
| 49 | On a schema-2 root, `group_by: path` over notes keys groups `<vault>:<path>` | 7.6 |
| 50 | In `catalog-v1.sql`, `note` is unique by (vault, path); `author`, `write` and `write_read` are keyed by vault too; `write_read.note_vault` names the vault of a note read | 7.2 |
| 51 | Hosted mode serves MCP at `/mcp`, binds a loopback address unless `--allow-remote`, and leaves TLS to a proxy in front; with a good token, a `Host` that is not a loopback name, the bound address or an `--allowed-host` name, or any `Origin`, is `403` on every route | 7.4 |
| 52 | Every bad token, for whatever reason, gets the same `401`; the credential, its parents and its chain are checked on every request, and `[people]` and `[agents]` are re-read each time | 7.4 |
| 53 | An MCP session is bound to the credential that opened it; another credential in it gets `404` | 7.4 |
| 54 | Each MCP session is one write-log session; a sessionless (`2026-07-28`) request is its own; calls run one at a time across sessions | 7.4 |
| 55 | A credential is `credentials/<id>.json` (0600, directory 0700) with the token's SHA-256; a token is `exg_<id>_<64 hex>`, compared by hash in constant time; no `--expires` means no expiry | 7.4 |
| 56 | An exchanged credential lives at most an hour and never past its parent, names its parent, and dies with any revoked or expired ancestor; refusals are `400` or `403` with the 3.3 body | 7.4 |
| 57 | `history` `log` and `pickaxe` given `path` default to `first_parent: false`, so "which commit changed this file" names the commit that made the change and its author, as `git log -- <path>` does, not the merge that brought it in. Everything else still defaults to the first-parent chain. Both tool files (schema 1 and 2) drop the schema default and say this in the description | 3.1 |
| 58 | Version 2 is frozen as built: choices 15 to 57 are ratified, and sections 0 to 6 with them (`docs/decisions/2026-12-05-contract-v2-frozen.md`) | all |
| 59 | `kind = "mixed"` is refused for an agent in a schema-2 config: a person working through an agent is the chain `person:<name> > agent:<name>`. Schema 1 keeps it, and records and answers that carry `mixed` are read as they are | 7.1 |
| 60 | The read-set records every location served, concise hits included, and anchors keep one strict form. Its field is `served` in the write log and in `note_append`; log lines that name it `read_set` are read as written | 3.2, 5.2 |
| 61 | `internal` is the error code of a failure inside the server | 3.3 |
| 62 | `status` counts `vault.rejected_authors`, author records whose id does not match their fields, in the vaults the caller reads | 3.2, 5.1, 7.2 |
| 63 | A `Link` from an observation line carries `by: { actor, kind }` at both verbosities, as a search hit does; a link from any other line, or between repositories, has none | 3.2, 7.6 |
| 64 | The resolvers `openapi` and `generated-client` and the commit signal `agent-trace` were never built and are removed. An OpenAPI document still provides routes, matched by `route-literal` | 2.1 |
| 65 | Ratified as behaviour: `resolved` lists each `ref` and `commit` given as well as each `When` (and `map` its default ref as `HEAD`); `map` has no cursor, so a cut list is read again with a larger `budget_tokens` or from a child node; an agent name's later letters may be of either case; an argument that does not apply is accepted when it equals its default; an unknown tool is `invalid_argument` on `tool` | 3, 4.2 |
| 66 | No roles inside a vault: the vault is the boundary, and a fact for some members only goes in a narrower vault | 7.3 |
| 67 | A suspended agent's vault is sealed, its owner who left included, until a new owner is named | 7.1 |
| 68 | Lines written under a credential revoked later are not flagged; their write-log entries keep the credential's id | 7.4 |
| 69 | No erasing a line from a vault's history; a private vault is a separate repository | 7.7 |
| 70 | The line that replaces another is categorised `[supersedes]`, naming what it does; `[superseded]` in existing notes is read the same, and `note_append` writes either as `supersedes`. A replaced line carries `superseded_by`, and `read` lists `superseded` lines in its span, so the direction of the pointer is never inferred | 4.4 |
| 71 | Every vault write holds `<root>/.lock` (outside `index/`), and flushes the note's directory after the rename, so deleting the index cannot admit a second writer and a reported write survives a crash | 1, 4.1 |
| 72 | An implicit author's kind comes from `[legacy]`, else from its `[agents]` table, else `unknown`, so the frontmatter author of a note `note_append` created is not `unknown` | 5.1 |
| 73 | Of write-log entries with the same `note` and `before`, one whose `after` the note was found in later (its checksum now, or another entry's `before`) rules out those whose `after` was not; of the rest, only the last of those with the same `after` and `lines` can be a write, so a retry is credited with its lines. The log is taken in `order`, the vault's write counter (5.2), so a retry from any session in the same second gets the credit and each of two identical lines keeps its own write; lines without `order`, written before it, fall back on time and then session id | 5.2 |
| 74 | A `words` search that finds no hit in any scope answers with the notes lines and titles holding at least half its words, marked `match: "partial"` with `words`, each hit with `matched`; only in the vaults already searched, never for code, commits or diffs | 3.2 |
| 75 | A search answer names what a glob or the default selected and no index could search (`unindexed`), and serves the hits of a commit scan cut at its limit on work, and of a notes search that met more than 100,000 hits, with `partial` instead of failing | 3.2 |
| 76 | Every answer, an error included, is at most 256 KiB of compact JSON; content strings are shortened first, then the longest list, then any other string but locations, ids and cursors, then the longest nested list; whatever was cut carries `cut: true`, and so does a commit whose files or symbols were cut at 500 | 3.2 |
| 77 | `commit_seconds` is `[hosted] commit_seconds` in `exograph.toml`, schema 2 only. Each tick stages the whole vault but the server's own temporary files (`git add -A`; the server is its only writer) and makes one commit by `exograph`, naming each write as an `Exograph-Write:` line, read from the write-log lines the commit adds. Every vault is committed at the first tick, which takes in writes made before the server started | 7.7 |
| 78 | Failed tokens are limited per credential id named, not per source address: behind the TLS proxy hosted mode needs, every client has the proxy's address. 10 refusals in 60 seconds make that id `429` with `Retry-After` for the rest of the window, its right token too, whether or not the id exists; a `401` takes at least 100 ms. Both, and every bad token, answer with the 3.3 body, code `refused` | 3.3, 7.4 |
| 79 | Hosted mode ships in v0.1 as a preview, and is run behind a proxy that terminates TLS | 7.4 |
| 80 | Note hits are ranked from the notes the caller may search only: the term statistics of the ranking never count a vault outside its reach, so a score cannot tell whether a word occurs there | 3.2, 7.3 |
| 81 | Identity names that differ only in case are refused, across people, agents and teams | 7.1 |
| 82 | Replaces 78's keying: failed tokens are counted per source and credential id (10 in 60 s) and per source (100 in 60 s); a counted source or id answers wrong tokens `429`, but the right token is still checked and gets in, so knowing an id, which is not secret, or sharing a proxy cannot lock anyone out. The write log records a credential reference, a hash over the token's hash, instead of the credential id (security review H3) | 7.4, 7.5 |
| 83 | Replaces 54's "calls run one at a time across sessions": only a session's own calls, and writes across all sessions (with the hosted commit), run one at a time, so one slow call holds up only its session | 7.4, 7.7 |
| 84 | A tree listing (indexing a head, `as_of`) is refused with `not_indexed` when the tree expands to more than 2,000,000 entries or 256 MiB of paths; a tree diff may spend twice that. Sizes are measured from each distinct subtree once, before anything is expanded, so a "git bomb" costs milliseconds. Indexing a ref that hits it fails that repository's sync with the reason and keeps the head it had | 3.3 |
| 85 | A mirror holds the remote's branches, tags and notes only (`git clone --bare --no-local`, then `fetch --prune` with `refs/heads/*`, `refs/tags/*` and `refs/notes/*`), plus any tracked ref named in full outside those; other refs, such as `refs/pull/*`, are never fetched, and a mirror that holds them from an earlier version loses them at its next fetch. A tracked ref outside branches and tags must be written as a full name | 1 |
| 86 | `note_append` refuses a first directory that folds to or looks like `sources` (full case folding, NFKC forms, TR39 look-alikes) or that is `sources/` on disk, and a directory that starts with a look-alike of a dot; `sources/` is only the entry spelled exactly `sources` on disk | 4.1 |
| 87 | An author whose id is already held by another record of the vault writes a salted record (`salt`, 64 random bits, hashed as a tenth line) instead of failing; unsalted ids are unchanged; `model` is at most 200 characters. A squatter can still make a victim's id unpredictable, and older servers reject salted records | 5.1, 7.5 |
| 88 | What the server creates that holds note text is owner-only: directories 0700, and notes, author records, write-log files and index databases 0600, whatever the umask; temporary files are created with `O_EXCL` under random names and never through a link | 1 |
| 89 | A write-log entry names a read-set note of another vault only when every reader of the logged vault also reads that vault; the rest are counted in `served.redacted` and named instead by a read line (`write`, `vault`, `notes` with `at`) in the log of the note's own vault. So no vault's log or git history names a note some of its readers cannot read, and the index joins the read lines back to their write: the read-set and its evidence edges show each caller the notes of it the caller reads, and nothing, count included, of the rest. Entries logged before this keep what they hold | 5.2, 7.5 |
| 90 | A vault directory is used only when its name on disk is spelled exactly as the vault id; one reached by case folding (a departed identity's, found under a new case twin) is never read, and a write to it is `refused` (security review A2) | 7.2 |
| 91 | Extends 86: a segment is put in canonical decomposition (NFD) before combining marks are dropped, so precomposed letters (`ṡ ŝ ó`) count as their base letter, and the look-alike table covers letters with a hook, stroke, bar or tail that does not decompose (`ʂ ꞩ ø ʉ ɍ ȼ ɇ`, Cyrillic `ꙅ`) for every letter of `sources` (security review FS-4) | 4.1 |
| 92 | A commit or ref named by `as_of`, `since`, `until`, `commit` or an anchor is answered only when a tracked ref of that repository reaches it: it has an index row, or the mirror's tip of a tracked ref reaches it (`merge-base`, cached). Otherwise it is `not_found`, as if the mirror lacked it, though branches the config does not track are fetched; `resolved.ref` is a tracked ref that reaches the commit, the call's own first. A commit rewound off every tracked ref is no longer served (GC-6) | 3.2, 3.3 |
| 93 | A commit in history whose tree, or change from its first parent, is past the tree budget of row 84 does not fail the sync: it is indexed without its `change` and `sym_touch` rows, and a `refs/notes/ai` commit whose tree is past it gives no note rows (as if the ref were absent). Both are counted in `status` as `skipped.commits` (left out when 0), so the rest of the repository is indexed; `read`/`history` of such a commit's change is still `not_indexed`. A head past the budget still fails as in row 84 | 3.2, 3.3 |
| 94 | `history` blame has a limit on work: its line diffs may compare at most 1,000,000 lines (both sides of each diff counted, an upper bound measured before blaming) and its walk at most 100,000 commits. Past either, the blame stops at the commit where the limit was reached (gix's `since`): the spans it traced before are exact, and the lines left are put on that commit with `cut: true`, meaning they are unchanged since it but may be older, as git's boundary commits | 3.2 |
| 95 | Config schema 1, its tool file `tools-v1.json` and the schema-1 meaning of the `--agent` flag are withdrawn before the first release (`docs/decisions/2026-12-11-schema-1-withdrawn.md`). Replaces rows 27 and 34, the schema-1 half of row 30, and what rows 46, 57 and 59 and sections 7.1, 7.2, 7.4, 7.5, 7.6 and 7.7 say of a schema-1 root, 7.5 on its writes and on the owner of its implicit authors included. `exograph.toml` says `schema = 2`; `schema = 1` is a config error that says the schema was withdrawn and names the decision note, so no command starts on such a root. `--agent <name>` is `--as agent:<name>`, checked like `--as`. There is one tool file, `tools-v2.json`. Unchanged: version 1 author records, which stay valid and are read as 7.5 says (row 31); `[legacy]` and implicit authors, which have no owner and whose id is still the `exograph-author/1` hash of 5.1 with the organisation as its `principal`; `mixed` on records already written, on `[legacy]` names and on commits; and every shape of sections 0 to 6 that version 2 inherits | 1, 3.1, 7.1, 7.2, 7.4, 7.5, 7.6, 7.7 |
| 96 | The command line gains `exograph init` (`docs/decisions/2026-12-16-install-and-init.md`): it writes a new root's `exograph.toml`, one person who owns one agent per MCP client, checked like any config, and never replaces an existing one. It then registers `exograph serve --root <root> --as agent:<client> --for person:<person>` with each client. `--root` may be left out of every command: the root is then `$EXOGRAPH_ROOT`, or `~/exograph` when that is unset. Nothing a tool answers changes, and neither does the layout of a root | 7.4 |
| 97 | The descriptions in `tools-v2.json` are shortened (`docs/decisions/2026-12-17-shorter-tool-descriptions.md`): `tools/list` serves 12,205 characters for the eight tools instead of 15,276. A rule that only a description stated, and that a caller does not need to make a call, moves word for word to 3.1, which is as normative. No parameter, type, default, bound or pattern changes, nor any answer or error | 3.1 |
| 98 | The web UI (`docs/decisions/2026-12-21-embedded-ui.md`): `serve --http --ui` and `exograph ui` serve its pages and the API of `docs/contract/api-v1.json` at `/api/*`, where each tool runs for the caller through the path of an MCP `tools/call`, with the same reach. On those routes an `Origin` that is the server itself is accepted and any other refused; `/mcp` and `/credential` refuse every `Origin` as before. `exograph ui` binds loopback only, serves one person with identity `local`, and never commits. No tool's arguments, answers or errors change | 1, 7.4, 7.7 |
| 99 | The web UI's read routes (`docs/decisions/2026-12-21-api-read-routes.md`): `GET /api/graph` and `GET /api/review` answer the `Graph` and `Review` types of `docs/contract/api-v1.json`, from parameters in the query string. Each runs for the caller the server established, in the vaults that caller reads (7.3). A vault outside them is `not_found`, worded as for one that does not exist, and nothing of it is counted, named or linked. `graph` reads the index. `review` applies the queue rule of the UI spec (defects, drifted anchors, unreviewed inferences) to what `read` serves the caller. An answer is at most 256 KiB, and its cursor is the tools'. No tool's arguments, answers or errors change | 7.3, 7.8 |
| 100 | Live activity (`docs/decisions/2026-12-21-live-activity-events.md`): every tool call a server runs, over stdio, `/mcp` or `/api/<tool>`, is recorded in `index/events-v1.sqlite`, a bounded file outside the catalog (1,000 events a session, 5,000 in all, 24 hours) that holds no note text and that no tool reads; deleting it loses live history only. `GET /api/events` (`api-v1.json`, `streams`) streams them as server-sent events to a caller who made the call, or is the person who owns the agent that did, cut to the vaults the caller reads by the reach of 7.3, with the caller checked again before each batch, before any event once the last check is a second old, and every 15 s; `GET /api/trace` pages back through the same events, cut the same way. No tool's arguments, answers or errors change | 1, 7.3, 7.4 |
| 101 | The web UI's write sessions (`docs/decisions/2026-12-21-api-write-sessions.md`): `POST /api/session/new` opens a session of its own, with its own read-set and write-log session (5.2), named on tool calls by the `Exograph-Session` header of `docs/contract/api-v1.json`. It is the opening credential's alone (any other gets `not_found`, as for an id never opened), and it ends when a `note_append` in it succeeds, on `DELETE /api/session/<id>`, or after 5 minutes without a request; it writes once. Hosted, write sessions count toward the session caps of 7.4 with MCP sessions (32 per line of credentials, in all as measured). Through `/api`, `note_append` writes only for a person chain of one (else `refused`), with every observation `stated` (else `invalid_argument` on its `provenance`), and ignores `model`. MCP is unchanged | 5.2, 7.4 |
| 102 | The review inbox's triage routes (`docs/decisions/2026-12-21-api-triage-routes.md`): `POST /api/review/draft` drafts a `[supersedes]` line, and `POST /api/review/accept`, `/correct` and `/dismiss` append the person's review through `note_append` only, `#stated`, for a person chain of one. A call with `Exograph-Session` runs in that write session, as a tool call does; without the header it runs in the credential's API session. A successful triage write ends the write session, as a successful `note_append` does. A vault the caller cannot read is `not_found`. No tool's arguments, answers or errors change | 5.2, 7.3, 7.8 |
| 103 | Agent Activity (`docs/decisions/2026-12-21-api-activity.md`): `GET /api/activity` answers the `Activity` type of `docs/contract/api-v1.json`: the AI writes (author kind `ai` or `mixed`) of the catalog's `write` table in the vaults the caller reads (7.3), newest first, each with the lines the index attributes to it as `read` serves them to that caller now; a line its note no longer holds is left out, and a write the index attributes no observation line to (all gone, its note moved, or relations only) is not listed. Filters: `agent` (actor or name), `vault` (one outside reach is `not_found`, worded as one that does not exist), `provenance` (only those lines), `since` and `until` (a UTC day or an RFC 3339 time, inclusive). Nothing of an unreadable vault is counted, named or paged over. An answer is at most 256 KiB; its cursor is the tools', bound to the filters, and holds the place of the last write sent. No tool's arguments, answers or errors change | 7.3, 7.8 |
| 104 | Running servers follow the config's repositories (`docs/decisions/2026-12-23-running-servers-follow-repos.md`): every server process reads `exograph.toml` again, before each tool call and at every tick of its indexer thread, and puts a changed `[[repo]]` list in force without a restart. The lease holder then syncs the repositories added or changed, and drops the rows and shards of those removed, at that tick. Between ticks the thread waits at most 5 seconds (less with a shorter `poll_seconds`); the work of a tick, such as a sync that is already running, is finished first, and so is a retry of the same repository. A file that cannot be read or does not parse leaves the list that was in force, and `status` gives the reason on one line as `server.config_error` (or, when the catalog cannot be read and `status` fails, in the message of that error: a process that takes the lease over does not rebuild it before it has read the file); a hosted server, which checks every request's caller against the file, goes on refusing requests while the file is bad. No tool's arguments change | 3.2, 7.4 |
| 105 | The command line gains `exograph repo add`, `repo remove` and `repo list` (`docs/decisions/2026-12-23-repo-command.md`). `add` takes a clone URL or a local path, appends a `[[repo]]` table to `exograph.toml` and prints the entry; an id that is configured already is `refused`. A local path stands for its origin when that is a remote that answers, else for the local repository itself, and standard error says which. `remove` cuts the table out. Both hold the root's write lock and rename the new file into place, and leave a file alone that they cannot change without touching anything else. Running servers follow the file (row 104). `exograph sync` beside a process that holds the lease is `refused` as before, and now says what to do. There is no MCP tool for this: what is indexed is served to every caller, so adding is the owner's act | 7.1 |
| 106 | `status` says why a repository fails (`docs/decisions/2026-12-23-status-says-why-a-repository-fails.md`): every `RepoStatus` entry of a repository whose last clone, fetch, remote check or index pass failed has `sync_error`, at either verbosity. `message` is the latest failure on one line of at most 500 characters, with `<root>` where it named the root's directory (the record is written without that place, and the place the root has when `status` answers is taken out again); `since` is when the first failure of that run of failures was seen. The member is left out once a sync fetched and ended without an error or the remote answers a check, and for a repository with no failure on record. It is the repository's and says nothing of one ref: `lag_seconds` keeps its values and its meaning, so `null` is still a ref whose freshness is not known, with the member or without. An answer that the members fill past the cap is cut as any other (3.2): the `repos` list loses entries from its end. `RepoStatus` of `docs/contract/api-v1.json` has the same member. The frozen original (`docs/decisions/2026-12-23-freeze-the-original.md`) does not give it. No tool's arguments or errors change | 3.2 |
| 107 | The names a note's file can have (`docs/decisions/2026-12-23-names-a-note-can-have.md`): a vault path has no `\`. Outside dot-directories, a `.md` file or a folder with one in its name is not indexed and not served by any tool or `/api` route, and is counted under `vault.skipped.unreadable`, a folder once, whatever it holds; `not_found` for such a name says so. Outside dot-directories, count a non-UTF-8 name on a folder or a regular `.md` file the same way, and each symbolic link once without following it (`docs/decisions/2026-12-24-vault-skipped-counts.md`). Any other UTF-8 name of a regular `.md` file outside dot-directories is a note's, white space and control characters included. `read` and `links` look for a note's name as it is given, and without the white space around it only when that means no note, by path or by title, so a path that an answer gives means that file. The frozen original (`docs/decisions/2026-12-23-freeze-the-original.md`) does neither. No tool's arguments change | 0, 3.2, 7.6 |
| 108 | The words of a question (`docs/decisions/2026-12-24-words-of-a-question.md`): in mode `words`, notes are searched for each word without backticks or quotation marks (`" ' “ ” „ ‘ ’ ‚ « » ‹ ›`) around it, sentence punctuation (`. , ; : ? ! … – —`, `。，、；：？！`, `؟ ، ؛`) or a closing bracket that nothing in the word opens at its end, `¿`, `¡` or an opening bracket that nothing in it closes at its start, and a pair of brackets around all of it (`( )`, `[ ]`, `{ }`, `（ ）`, `「 」`). The dot of `.env` and the brackets of `f()` stay. Punctuation alone is no word unless the query has nothing else. `words` and `matched` (row 74) count the words searched for. Code, commit messages, diffs and the other modes take the query as written | 3.1, 3.2 |
| 109 | `note_append` says which corrections point at no line (`docs/decisions/2026-12-25-corrections-that-point-at-no-line.md`): `AppendResult` gains `unresolved`, at either verbosity, with an entry for each pointer of a written `supersedes`, `endorsed` or `contradiction` line that finds no line in the note's vault, and one for such a line without a pointer. `elsewhere` in it names at most 5 notes, in vaults the caller may read, that hold a line with that id. The line is written as before, and the member is left out when there is nothing to say. `AppendResult` of `docs/contract/api-v1.json` has the same member. The frozen original (`docs/decisions/2026-12-23-freeze-the-original.md`) does not give it. No tool's arguments or errors change | 3.1, 3.2, 4.4 |

Still open, by the owner's choice: flagging lines written under a credential later
revoked, whether `mixed` stays a kind or becomes a chain, roles inside a vault, and what
happens to a departed owner's agent's private vault and unfinished work.

Left open by the hosted-mode work, for the owner: whether a client without sessions should keep one read-set across its requests.

