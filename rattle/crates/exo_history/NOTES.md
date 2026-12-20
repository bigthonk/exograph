# exo_history

The history model of code without SQLite: which commits a tracked ref holds, what each
changed against its first parent, which symbols it touched, who is credited, and the
queries of the `history` tool over them. It replaces `src/history/*` of the Rust
reference and the history tables of `shard-v1.sql` and `catalog-v1.sql`. Std only, no
`unsafe`, no recursion. Depends on `exo_git` (reading a repository), `exo_diff` (line
diff, blame), `exo_code` (language of a path), `exo_syntax` (symbol spans), `exo_json`
(git-ai notes) and `exo_text` (FNV-1a, the sorted-run format).

## What each table became

One `Index` per tracked ref (`model.rs`), plain data: flat arrays, each with one stated
order, rows naming one another by position, text stored once in a string pool and named
by its position there.

| reference table | here | order | read by |
|---|---|---|---|
| `commits` | `Index::commits` (`CommitRow`: oid, author, committer, times, subject) + `Index::parents` (flat, first parent first, `parents_end` per commit) | insertion order of the reference: `commits.id` order. The position is the commit number (`seq`) | every query; `to_commit`; `resolve_when` (times) |
| `commits.oid UNIQUE` | `Index::by_oid`: commit numbers sorted by id | id | `Index::commit_seq` (binary search): every query that starts from an id |
| `commits_time` index | `Lookup::by_time` (derived, not stored) | committer time descending, id ascending | `Walk` when `first_parent` is false |
| `chain` | `Index::chain`: commit numbers, `ord` is the position | 0 at the oldest | `Walk` when `first_parent` is true, `resolve_when` for dates, `churn`, `Index::head` |
| `chain_commit` index | `Lookup::chain_ord` (derived) | per commit | `Walk::new` (where a bound or a cursor sits on the chain) |
| `change` | `Index::changes` (`ChangeRow`: commit, path, status, old and new blob, added, deleted) | (commit, path): the primary key | `changes_matching` behind `log` with a path, `activity`, `churn`, pickaxe; `to_commit` (`files`) |
| `change_path` index | not in memory (queries walk commits and test each one, as the reference does); on disk: the `p\0path` keys of `postings.rs` | | a server that wants the commits of one path without the change rows |
| `symkey` | `Index::symkeys` (path, qname, kind as string ids) | first touch: `symkey.id` order | `to_commit` (`symbols`), `Filter::build` (symbol filter) |
| `symkey UNIQUE(path,qname,kind)` | `Index::symkeys_sorted` | (path, qname, kind) | `Index::symkey` |
| scan of `symkey` by `qname` | `Lookup::keys_by_qname` (derived) | qname | `Filter::build` for `symbol` |
| `sym_touch` | `Index::touches` (commit, key, A/M/D) | (commit, key): the primary key | `to_commit` (`symbols`) |
| `sym_touch_key` index | `Lookup::touches_by_key` (derived); on disk the `s\0path\0qname\0kind` keys of `postings.rs` | (key, commit) | `Filter::build` for `symbol` |
| `contrib` (trailer rows) | `Index::contribs` | (commit, ord) | `Filter::build` (kind, agent, model, signals), `to_commit` (`contrib`) |
| `contrib` (signal `git-ai-note`) | `Index::notes.contribs`, `ord` going on from the commit's trailer rows | (commit, ord) | the same |
| `attr` | `Index::notes.attrs` | (commit, path, start line): the primary key | nothing in the `history` tool (the reference only writes it); `Index::attrs_of` |
| meta `history_notes_head`, `history_notes_skipped` | `Index::notes.head`, `.skipped` | | `ingest::sync_notes` |
| meta `history_skipped_commits` | `Index::skipped` (commit numbers, not only a count) | ascending | status reporting |
| meta `max_text_bytes`, parser set | `Index::max_text_bytes`, `Index::extractor`, `model::PARSER_SET` in the file header | | `extend`, `decode` |
| `commit_text` (FTS5: subject, body) | not stored. The documents are `source::subject_of(message)` and `source::body_of(message)` of each commit, read from git | | the `search` tool (scopes `commits`), not `history`: see "Commit-message search" |
| `identity` (catalog) | not stored: `Mailmap::identities()` of the `.mailmap` at the indexed head (`source::load_mailmap`) | email | the reference never reads the table either: every query parses `.mailmap` at the head |
| `owner` (catalog) | not stored: `owners::owner_rows(parse_codeowners(..))` of the first `CODEOWNERS` found at the head (`source::load_codeowners`) | (ord, owner) | `query::owners` (`MapResult.owners`); `owners::owners_of` applies "last matching pattern wins" |

The note rows have their own string pool, because they are rewritten whenever
`refs/notes/ai` moves while the rest of the index only grows.

`Lookup` (`lookup.rs`) holds the four derived orders. It is a sort of what is stored,
made once after `build`, `extend` or `decode` (2 ms for this repository), and is not in
the encoded file.

## Building, and why extending equals rebuilding

`ingest::build(source, extractor, head, max_text_bytes)` and
`ingest::extend(index, source, extractor, new_head)` follow `Ingest::ensure` of the
reference: for each commit of the first-parent chain, oldest first, the ancestors the
index lacks are added by (committer time, id) and then the commit itself. Per commit:
its row; the tree diff against the first parent (no renames, submodule entries and
non-UTF-8 paths left out, a first parent that is missing gives no rows, a tree past the
tree budget gives no rows and the commit is listed in `skipped`); per changed path the
line counts (`None` for binary, larger than `max_text_bytes` or missing content; `(0, 0)`
for a mode-only change; a whole-side hunk for added, deleted and retyped paths) and the
symbol touches (`delta.rs`: spans from the `Extractor`, hunks from `exo_diff`, by
`(qname, kind)`); the trailer signals.

Two rules give the property:

1. every row of a commit is a function of that commit and the repository;
2. commit numbers, string ids and symbol key ids are assigned by first use in an order
   that only the head decides.

So a push appends to every array; only the two sorted permutations (`by_oid`,
`symkeys_sorted`) are merged. When the old head is not on the first-parent chain of the
new one (a forced push, a branch merged the other way round) the old numbering is not
the one a build gives, and `extend` builds again (`RefStats::rewritten`). The note rows
are appended for new commits when the notes ref has not moved and rewritten when it has.

Tested: 40 random histories x 6 pushes each in memory (forwards, backwards, sideways,
notes ref moving and vanishing) compare `extend` with `build` on the `Index` and on the
encoded bytes; the harness does the same commit by commit over this repository and the
three synthetic ones (`extend_equals_build=true`).

A parent is not always numbered before its child: the commits a chain commit brings in
are ordered by committer time, which need not rise. Nothing here relies on it. The
reference has the same order.

## The file

`codec.rs`: magic `EXOHIST1`, version, parser set, extractor tag, id length, a table of
17 sections (length and FNV-1a 64 each), a sum of the header, then the sections; all
integers little-endian, every row fixed width. `decode` checks the sums, that the lengths
add up to the input before anything is allocated, every string (UTF-8, in bounds, none
twice), every reference between rows, the strict order of every array, that the chain
follows first parents and starts at a commit whose first parent has no row, that each
change has the sides its status needs, that symbol keys are numbered by first touch and
each touch is in a path its commit changed, that `ord` counts up (note rows from the
number of trailer rows), every code, and that absent fields are zero. Consequences,
tested: a decoded index can be queried and extended without a panic; `encode(decode(b))
== b` for every `b` that decodes; every truncation and every single-bit flip of a file
is refused; every byte of a 2 KB file's sections set to 5 values with the sums fixed up either fail or give
another valid index that encodes to exactly those bytes.

Not checked, because it needs the repository: that the rows are the ones git gives.

## Sorted runs: used for the two on-disk lookups

`postings.rs` writes the index's two inverted lookups in `exo_text`'s run format: a
document is a commit number, a key is `p\0<path>` or `s\0<path>\0<qname>\0<kind>`.
It fits because commit numbers only grow and old commits never change: a push is one new
run (`run_from(index, first_new_commit)`) that removes nothing, and a stack of runs
answers a key with the union. Tested: a stack of two runs split anywhere answers every
path and every symbol key as the index does.

The in-memory queries do not use the runs. They visit commits in contract order and test
each one (binary search in that commit's change rows; a per-commit flag for a symbol),
which is what the reference's SQL does and is what paging by "after this commit" needs.
The runs are for a server that keeps the index file on disk and wants "commits of this
path" or "commits of this symbol" without loading the change rows. A rewritten history
(`RefStats::rewritten`) invalidates the runs: write one run for the new index.

The other arrays stay in the one fixed-width file: they are read by position or by
binary search, not by key.

## Queries (`query.rs`, `blame.rs`, `pickaxe.rs`)

All take a `View { index, lookup, source, repo_id, ref_name }` and are bounded by the
index and by `limit`. They read git only for what the index does not hold: a commit's
body, `.mailmap` and `CODEOWNERS` at the head, the other parents of a merge, file
contents for blame and pickaxe, a lower bound the index has no row for.

- `resolve_when(view, input, Upper|Lower)`: a date (the chain commit nearest the head
  that is not later / is earlier), the tracked ref (its indexed head), a commit id or
  another ref. `not_found`, `not_indexed` as the reference.
- `Walk::new(view, range)` / `Walk::next`: the commits of a range in contract order.
  `first_parent`: head first along the chain (or along `until`'s own first-parent chain
  when `until` is off the chain). Otherwise every non-merge commit `until` reaches and
  `since` does not, by committer time descending then id ascending; `range.merges` adds
  merges. Cursors: `after` (exclusive) and `at` (inclusive); `cursor_expired` when the
  commit is not in the range.
- `Filter::build`: path (`PathGlob`), symbol (qualified name, inside the path), author
  (person after `.mailmap` at the head by name, email or `Name <email>`; kind; agent;
  model). `accepts_scope_any_parent` keeps a merge only when the path differs from every
  parent (`git log -- <path>`).
- `log(view, query, after)`, `signals(view, query)`, `commit(view, oid, detailed)` (a
  commit without a row is built from git, without `symbols` and `contrib`),
  `to_commit`, `bound_detail` (500 files, 500 symbols), `without_detail`.
- `activity_tallies` / `activity`: groups by `repo`, `path`, `author`, `month`, `kind`;
  commits descending then key ascending. `churn(view, path)`: 90 days up to the head's
  time, first-parent chain. `owners(view)`. `author_keys(view, commits)`.
- `blame::blame(view, query)`, `blame::blame_hunks(source, revision, path, lines,
  limits)`: `exo_diff::blame` over `FileHistory`, which implements `exo_diff::History`
  for any `Source` (so over `exo_git`). Errors worded as `Mirror::blame`.
- `pickaxe::pickaxe(view, query, pattern, from)`, `pickaxe::scan_diffs`: commits whose
  diff against the first parent adds or removes a matching line, with the reference's
  caps (5,000 changed paths, 256 MiB read, 2,000,000 diffed lines), `truncated` and
  `resume`. The pattern is a `LineMatch`; `Needles` (literal, words) is built in, and a
  regular expression is `exo_regex::Regex` behind the same trait (the harness wires it in
  eight lines; this crate does not depend on `exo_regex`).

Different from the reference inside: a range that is not the whole index is computed
from the parents the index stores (`query::reached`), not by a walk in git; so is the
first-parent chain of an `until` that is off the tracked chain. Same answers, no object
reads. The reference keeps a process-wide cache of 32 blame answers; this crate has no
global state, a server can cache `blame_hunks` (a function of commit, path and span).

### Commit-message search

It belongs to the `search` tool (scopes `commits` and `diffs`), not to `history`. What
this crate exposes for it: the documents (`subject_of`, `body_of`, the same split the
reference writes to `commit_text`), the commit numbers to post them under, `Walk` and
`Filter` to visit and narrow, and `pickaxe::scan_diffs` for the `diffs` scope (it returns
the matching lines with their sign). Wiring: the search crate tokenises subject and
body of commits `first_new..` after each `extend` into an `exo_text` index keyed by
commit number, and maps hits back through `Index::commits`.

## What belongs to the tool layer, not here

Argument rules (limit 1..=200, `path` required with `symbol` and for blame, enum values,
`author` not empty), choosing repositories, turning a date that names no commit into "no
lower bound" / "nothing", the opaque cursor, pages (`limit + 1`, then `after` the last
commit; offsets for blame and activity), the repository prefix of `activity` path keys,
and keeping a commit's detail on the first blame span of a page only. The oracle harness
does these in about 300 lines over the functions above.

## Agreement with the reference

Harness: a scratch binary outside the tree that builds the index with `RepoSource` and
`SyntaxExtractor`, dumps every array as TSV and answers `history` calls; Python scripts
compare with the reference's SQLite shard and with `exograph serve` over stdio, following
cursors so that every page is compared. Repositories: a file copy of this repository's
`.git` (11 commits, 7 on the chain, 3 merges, head 77cff9f) and three built with system
git: `merges` (19 commits: two-parent merges, a merge that resolves a conflict, an
octopus merge, committer times that go backwards, a rename, a delete, a mode change, a
symbolic link that becomes a file, a binary file, a 3 MB file, a submodule entry, an
empty commit, an empty message, a tag), `people` (6 commits: `.mailmap`, three trailer
kinds, `CODEOWNERS` in two places) and `notes` (4 commits, 4 git-ai notes).

Tables, every row (reference rows = mine = equal):

| table | this repository | merges | people | notes |
|---|---|---|---|---|
| commits, in id order | 11 | 19 | 6 | 4 |
| chain | 7 | 14 | 6 | 4 |
| change | 786 | 32 | 9 | 5 |
| sym_touch joined with symkey, Go, Python, Rust | 10,518 | 34 | 5 | 6 |
| symkey in id order, Go, Python, Rust | 10,363 | 23 | 5 | 4 |
| contrib | 8 | 0 | 9 | 6 |
| attr | 0 | 0 | 0 | 5 |
| identity | 0 | 0 | 4 | 0 |
| owner | 0 | 0 | 5 | 0 |
| commit_text (contentless FTS: every token of my documents looked up) | 370 of 370 tokens | 50 of 50 | 45 of 45 | 13 of 13 |

Excluded, exactly: the reference's `sym_touch` rows (and their `symkey` rows) in files
whose language `exo_syntax` does not read. In this repository that is 696 of 11,214
rows: javascript 554, c_sharp 26, java 25, cpp 25, typescript 24, c 22, ruby 16, tsx 4.
`exo_syntax::SUPPORTED` was `go, python, rust` when measured; the three languages agree
on every row (rust 8,840, python 1,656, go 22).

`history` calls (log, log by symbol, blame, activity, pickaxe literal and regex; random
paths, globs, bounds as commits, abbreviations, refs and dates, authors, limits,
verbosity; about 30% of them calls the reference refuses), pages and items compared in
full and in order:

| repository | calls | equal | items compared |
|---|---|---|---|
| this repository, 3 seeds | 2,700 | 2,692 | 26,911 |
| merges | 900 | 897 | 1,609 |
| people | 900 | 896 | 921 |
| notes | 900 | 894 | 888 |

One difference class, 21 calls: several arguments are wrong at once and both sides
answer `invalid_argument`, naming different fields (example: `{"op":"activity",
"group_by":"week","limit":0}`: reference `group_by`, harness `limit`; `{"op":"blame",
"lines":[6,0]}`: reference `lines[1]`, harness `lines`). Cause: the order of the tool
layer's argument rules, which the harness imitates loosely and this crate does not hold.

Compared loosely: error messages (code and field must be equal; the text is equal in
about a third of the refused calls, and differs where the tool layer adds the argument
name or its own wording); `symbols` of a detailed commit, where the reference's list is
first cut to supported languages, and where it was cut at 500 across all languages mine
must start with what is left of it.

Against git itself (`tests/git.rs`): chain, commit set, header fields, changed paths with
status and `--numstat` counts, `git log --first-parent -- path`, the all-parents rule,
ranges, `%aN <%aE>` after `.mailmap`, `git shortlog`, `git blame` line by line, `git log
-G`.

## Measured

This repository's history (11 commits, 786 changes, about 500,000 added lines, release
build, Apple silicon, one thread): build 195 ms, of which nearly all is symbol
extraction and reading blobs; encode 0.6 ms; decode with every check 2.7 ms; file
542,546 bytes (strings 9,304); the run with both lookups 717,493 bytes. Debug build, the
test over this repository: about 2 s.

## Differences from the reference, on purpose

- No SQLite, no global state, one index per tracked ref (the reference shares `commits`
  between refs of a repository; a second ref here is a second index).
- `skipped` lists the commits, not their count.
- Symbols come from `exo_syntax`: only its languages have `symkey` and `sym_touch` rows.
- `owners::owners_of` and `owning_rule` exist (the reference stores the rows and never
  matches a path); the matcher follows GitHub's documented rules and is this crate's own.
- Ranges are computed from stored parents (above). In a shallow clone the answer is the
  same: a parent without a row ends history in both.
- A blame that meets a binary version is `internal` with this crate's wording.
- `Error` has the contract's five codes used here; messages of `resolve_when` name the
  repository (the tool layer rewords them for several repositories).

## Rattle

- Checked with cargo only. Every std method the non-test code calls exists by name in
  Rattle's library (`core`, `alloc`, `std` sources searched); `HashMap` and `HashSet` are
  used with `Oid`, `String`, `(u32, u32)`, `SymKey` and `(Oid, String)` keys.
- No recursion, no `dyn`, no `Cell`, no match guards, no labelled breaks in non-test
  code. Closures: comparison closures of `sort_by` and one read-only closure in
  `Lookup::keys_named`. Tests use closures and iterator chains freely.
- `tests/git.rs` starts `git` and writes a temporary directory: cargo only. It is an
  integration test outside `src/`, so Rattle never reads it (until 2026-12-19 it was
  `src/tests_git.rs`).
  `tests_mem.rs` and the unit tests need nothing but memory.
- `testkit.rs` is compiled always (other crates' tests can build a `MemRepo`).
- The queries index arrays of an `Index` directly: they expect one that `build`,
  `extend` or `decode` returned, with the `Lookup` made from it. A hand-made `Index`
  with dangling numbers can panic; `decode` is what makes outside bytes safe.

## Size and where to split

6,963 lines without tests, 2,773 of tests (82 tests). The modules were written to be
crates; the order below has no cycles:

1. `exo_history_parse`: `contrib`, `trailers`, `mailmap`, `owners`, `notes`, `when`,
   `glob` (2,685 lines; depends on `exo_json`, and on `exo_git` only for `Oid` in
   `notes::annotated_commit`). `when` and `glob` are copies of `exo_access::time` and
   `exo_search::glob` and should become one shared crate.
2. `exo_history_source`: `source`, `testkit`, `gitsource` (831 lines; `exo_git`).
3. `exo_history_index`: `model`, `delta`, `ingest`, `lookup`, `postings` (1,620 lines;
   `exo_diff`, `exo_code`, `exo_syntax`, `exo_text`).
4. `exo_history_codec`: `codec` (848 lines; `exo_text` for FNV-1a).
5. `exo_history_query`: `query`, `blame`, `pickaxe` (1,921 lines; `exo_diff`).
   `query.rs` itself splits into `when`-resolution, `walk`, `filter`, `commit`,
   `activity`.

## Properties to prove first

1. `decode(encode(i)) == i` for an index that keeps the stated orders, and
   `encode(decode(b)) == b` whenever `decode(b)` succeeds (one byte string per index).
2. `decode` never reads outside its input and allocates at most a constant times its
   length; every index it returns satisfies the invariants the queries index by
   (`commit < commits.len()`, `key < symkeys.len()`, string ids in range, `chain` entries
   are commits, permutations are permutations).
3. `extend(build(h1), h2) == build(h2)` when `h1` is on the first-parent chain of `h2`,
   from: `ensure` adds exactly the commits `h2` reaches and the index lacks, in an order
   that does not depend on what was there before.
4. The index is closed under ancestry within the repository: every parent that the
   source holds has a row.
5. `Walk` visits each commit of the range once, in the contract's order, and a walk
   resumed `after` the k-th commit yields the rest: pages concatenate to the whole.
6. `symbol_touches` is sorted, has no repeated identity, and depends only on the two
   symbol lists and the hunks; `changes_matching` returns exactly the rows the glob
   matches (the prefix range loses none).
7. `Mailmap::resolve`, `parse_trailers`, `parse_note` and `parse_codeowners` are total:
   no input panics, and their output sizes are bounded by their stated caps.

## Sibling crates

No bug found in a sibling that needed a workaround. Observations:

- `exo_git::Repo::list_files` includes submodule entries (mode 160000) where the
  reference's listing has none; `RepoSource::list_files` leaves them out.
- `exo_git::Repo::resolve_rev` answers `Ambiguous` and `Unsupported` where the reference
  says `not_found`; `RepoSource::resolve_rev` maps both.
- `exo_git` signals the tree budget with `TooLarge` (and `Limit`); `RepoSource` maps both
  to `not_indexed`, which is what makes a "git bomb" a skipped commit.
- `exo_syntax` builds with two dead-code warnings (`brace.rs`: `Kind::Template`,
  `Toks::is_close`, `Toks::opener_of`) at the time of writing, so a workspace build is
  not free of warnings; none is from this crate.
- `exo_access::time` and `exo_search::glob` are copied here (`when.rs`, `glob.rs`)
  because depending on those crates for about 130 lines each would pull in their trees.
