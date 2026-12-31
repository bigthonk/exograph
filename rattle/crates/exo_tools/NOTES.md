# exo_tools_rt

Native Rattle rewrite of `//crates/exo_tools` (issue #10), the handlers of the
eight MCP tools: `search`, `read`, `symbol`, `map`, `history`, `links`, `note_append`
and `status`. The crate is named `exo_tools_rt` so the differential tests can link
the Rust-dialect twin beside it.

## What is native

Everything the library runs. The helpers the tools share (`shared/`), `sync` and the
indexer (`indexing/`) and the eight tools (`tools/`) stand on the native crates, and the
Rust-dialect crates are `test_deps`: the twin (16,272 lines) is only what the tests
compare with. A few modules are still written in Rattle's Rust dialect
(`#![dialect(Rust)]`), over native types: see "Proved".

The rest of this section is the part of every handler that touches no IO. A call
goes through three stages (`src/lib.rt`):

1. `handle` (total and confined). It runs the tool's input schema (`schema.rt`, over
   the contract's schemas in `catalog.rt`), then the rules a schema cannot state
   (`rules.rt`), then the checks each tool makes on its arguments alone (`request.rt`).
   It returns a typed `Request` or the twin's error, with the same code, message and
   field.
2. `Executor::execute`. This reads the index: the IO shell. It takes and returns
   `exo_json_rt` values and returns `exo_mcp_rt::error::ToolError`. The trait method
   has no annotation; an impl that does IO marks its method `#[unconfined]` and
   `#[partial]`. In the tests the impl wraps the twin's `Tools::run`.
3. `fit::finish` (total). It cuts the answer to the contract's cap and prints it.

Also native, because they are pure and shared by the tools:

- cursors and base64url (`cursor.rt`),
- pages (`page.rt`),
- the plan of a search: which scopes a filter rules out (`plan.rt`),
- the error answer (`error.rt`).

`Source` (`source.rt`, Rust dialect) puts the tools behind `exo_cli_rt`'s tool seam,
which is written in the native types; `exograph_rt` runs with it. Its calls go through
the native dispatch (`tools.rt`), one module per tool under `tools/`. See "The tools
behind exo_cli_rt's seam" and "The native dispatch".

The helpers the tool modules share are in `shared/` (see "The shared helpers").

JSON is held in an arena, `doc::Doc`: a `Vec` of nodes that refer to their children
by index. It is not a recursive type, so it is `Drop` and every walk over it is a
depth-bounded recursion with a size. The end of `lib.rt` converts between the arena
and `exo_json_rt` values (`from_value`, `from_map`, `to_value`), and reads a cursor
with `exo_json_rt::parse_bytes` and `exo_hash_rt::sha256_hex_prefix`. These are total
too.

## Dependencies

The three stages, the cursor, page and plan helpers and `call.rt` use only the native
`exo_json_rt`, `exo_hash_rt` and `exo_mcp_rt`, all plain `#![total]` crates.
(`exo_mcp_rt` stands on `exo_http_rt`, `exo_access_rt`, `exo_config_rt`, `exo_json_rt`
and `exo_regex_rt`.)

The native dispatch's helpers also need, all native: `exo_cli_rt` for its answer cut
(`fit::fit_or_size`, in `answer.rt`), and `exo_write_rt` (the `ReadSet` a session
keeps), `exo_git_rt` (object ids) and `exo_vault_rt` (anchors) for `readset.rt`. The
session id (`tools.rt`) takes `exo_write_rt`'s `random_hex` over `exo_access_rt`'s
`OsRandom`, or `exo_hash_rt`'s digest.

`source.rt`, the IO shell, also needs `exo_cli_rt` (the seam), `exo_config_rt` and
`exo_access_rt` (its types). Of `exo_cli_rt` the crate uses the seam, the answer cut, the
helpers in its `status` module, `status_plan::repo_glob_match` and `tools::tool_error`.

The shared helpers (`shared/`) and the tool modules take the
native crates the twin's tools take the dialect ones of: `exo_code_rt` (the facts of
blobs, and its record cache), `exo_graph_rt` (the call graph), `exo_history_rt`,
`exo_text_rt` (trigram indexes), `exo_search_rt` (a commit's code index and the
queries over it), `exo_notes_rt` (the vault index) and `exo_notes_gate_rt` (the gate
over it), `exo_syntax_rt` (symbol spans), `exo_regex_rt` (`search`'s patterns),
and `exo_diff_rt` (`read`'s diffs). `indexing/` writes the
indexes with the same crates, and clones, fetches and asks remotes with `exo_smart_rt`,
`exo_fetch_rt` and `exo_trust_rt`.

The library names no Rust-dialect crate. The tests use these as the twins they compare
with, all `test_deps`: `exo_tools`, and `exo_access`, `exo_cli`, `exo_config`, `exo_git`,
`exo_history`, `exo_json`, `exo_mcp`, `exo_notes`, `exo_search`, `exo_smart`, `exo_text`
and `exo_write`.

## The tools behind exo_cli_rt's seam

`exo_cli_rt`'s `ToolSet` and `ToolSource` take native values. `source::Source` holds the
background work of the server it runs, if one runs, and the `Set` it opens holds the
native dispatch's session state and that background work:

- `call` gives the client as its harness string and runs the native dispatch
  (`tools::run`, below), which does what the twin's `Tools::run` does.
- `role` is `indexer` while the server the session is of holds the indexer lease, else
  `reader`.
- `sync`, `start_serving` and `stop_serving` are native (see "sync and the indexer").
  `sync` runs on the config it is handed. A server's indexer starts from the config it
  is handed and follows the `[[repo]]` list of `exograph.toml` from then on, through
  the `exo_cli_rt::Follow` that `start_serving` is given.
- A session runs on the config each call is handed: it is `exo_cli_rt`'s `SessionTools`
  that follows the file and hands the list in force. `SessionInfo::config_error` goes
  to `status`, which shows it as `server.config_error`.

The three stages above are the native port of the stages of a call, tested against
the same twin. They are not yet what `Source` runs: the tool modules below are.

## The native dispatch

`tools::run` (`tools.rt`) is the twin's `Tools::run` over native values:

1. the tool's module, `tools/<tool>.rt`, with a `run(ctx, call)` over the native
   `tools::Ctx` and `call::Call`;
2. `answer::finish`: the keys sorted (`exo_json_rt`'s `sort_all_keys`) and the answer
   cut with `exo_cli_rt`'s `fit::fit_or_size`; one that does not fit even cut is the
   twin's `invalid_argument` on `arguments`;
3. the session's read set (`readset::SessionReads`, a port of the twin's
   `readset.rs` into `exo_write_rt`'s `ReadSet`), which records what was served
   after the cut.

A session's `tools::State` holds the read set, the session id (twelve random hex
digits, as the twin's), when it opened and its write count, all native; the native
per-session state of the tools (`shared::store::Views`, `shared::notes::NotesState`,
`shared::drift::DriftCache` and `exo_write_rt`'s `RootState`). `Ctx` carries the root,
the config, the caller, the client, the role and that state.
Its methods are the twin's `Ctx`'s: `repo(id)`, `reach()`, `readable_vaults()` and
`repo_ids()`, plus `gate(snapshot)` and `drift_engine()`. `reach()` is `None` where
the twin's is `Reach::default()` (no caller, or a chain the organisation refuses),
because `exo_access_rt`'s `Reach` has no public empty value; `gate` then builds
`exo_notes_gate_rt`'s `Gate::refused`, which shows no vault, as the twin's gate of an
empty reach does.

## The shared helpers

`shared/` ports the twin's helpers that more than one tool uses, over the native
crates:

- `store.rt`: the read side of the twin's `store.rs`. The paths of the index, the
  state file of a repository (`decode_state`, `read_state`, with integers read as
  Rust's `str::parse` reads them), `find_head`, a repository opened for reading
  (`RepoView`: its mirror as `exo_search_rt`'s `RepoSource`, its heads, and per head
  the code index and the history index, loaded on first use) and the repositories a
  session keeps open (`Views`, at most 32, opened again when the state file or the
  mirror changes). The write side (`write_state`, the sync lease) is in
  `indexing/files.rt`.
- `notes.rt`: the notes of a session (`NotesState`): the vault index `sync` wrote
  while the vault files are as it saw them, else an index built in memory, and the
  bytes of every note. `exo_notes_rt`'s `Index` has no `Clone` and
  `Snapshot::bind` takes one by value, so the state keeps the index encoded and each
  `snapshot` decodes it; the twin binds a borrow. The session reuses settled
  bytes after an append under the same checks and bound as the
  [portable reader](../../../rust/crates/exo_tools/NOTES.md#the-index-on-disk).
  The `same_stamp` tests cover an in-memory refresh, a new stored index and deletion.
- `drift.rt`: drift of `code://` anchors (`DriftEngine`, with the session's
  `DriftCache`), with the twin's `Target` and `Drift` of the dialect
  `exo_notes::drift` ported here. Symbol spans are cached by the blob's id in bytes,
  since `exo_git_rt::Oid` has no `Ord`.
- `support.rt`: repository selection, the `resolved` list, revisions, the `when`
  arguments (`since`, `until`, `as_of`) through `exo_history_rt`'s `resolve_when`, and
  pages.
- `out.rt` and `noteline.rt`: the JSON of locations and of observation lines.
- `err.rt`: the error constructors, and the native crates' errors as tool errors.
- `cursor.rt`: `CursorScope` and `Position` over `exo_json_rt` values, on the crate's
  own cursor code (`cursor.rt` at the crate root).

What reads the disk, git or the clock is `#[unconfined]` and `#[partial]`, and so are
`err::access`, `support::expand_repos` and `Views::clear`. Some functions that word an
error or read an argument are `#[partial]` alone (`err::git`, `err::io`,
`support::found_nothing_yet`, `WhenArg::check`, `RepoView::head` and the like), and the
rest is total.

## sync and the indexer

`indexing/` ports the twin's `sync.rs`, `indexer.rs`, the write side of `store.rs` and
that of `remote.rs`:

- `files.rt`: files replaced whole by rename, the indexer lease (`sync.lock`), the state
  file and the set of contents as text, and the sweep of files no head names.
- `report.rt`: what a sync did, and its JSON.
- `remote.rt`: the write side of a repository's `remote` file, over the format and
  read side in `tools/status/remote.rt`; asking a remote for its refs (`Lister`), and the
  decision whether a repository is behind.
- `sync.rt`: one run over the repositories and the vaults, with clones and fetches.
- `indexer.rt`: the background work of a server, one tick at a time.
- `background.rt`: the thread that ticks the indexer, and how a server stops it. It is
  in the Rust dialect because it waits on a condition variable with a time limit, and
  native std's `Condvar` has no `wait_timeout`.

**Following the config** (issue #329) is the twin's, function for function; its NOTES.md
("The indexer", and difference 12) has the account. Here it is in these places:

- `indexer.rt`: `follow_config` at the head of every tick, with the three lines it
  logs; `confirm_lease` (`confirm_first`, the pause, `confirm_second`), without which a
  process that has the lease is not the indexer; `sync_changed`; `sync`, which ends
  with `remove_unlisted`; a poll whose pass fails leaves a full pass owed
  (`poll_remotes`); and `backoff_seconds` with `LONGEST_POLL_SECONDS`. The
  repositories the file added or changed are kept in a `Vec`, each once, where the
  twin has a `BTreeSet`: they are synced in config order either way. `Indexer::new` is
  handed the `Follow` and is total; the pause between the two looks is a field
  (`between_looks`, `None` for the sleep of `CONFIG_SETTLE`) that a test sets to an
  edit of the file, as the twin's tests do.
- `sync.rt`: `remove_unlisted` and `remove_unlisted_while` (the lease asked through the
  trait `Holding` before each file and directory that goes; `Held` is the lease as
  one, where the twin implements the trait for `&Lease`), `is_repo_file` (the
  names an index is made of), `holds_an_index` (`facts` and `refs` are an index's
  only in a directory that holds one of those files as a regular file; elsewhere they
  are segments of an id, as in `a/refs/x`; what `listed_by_name` finds is a
  directory, a regular file or anything else, `DIR`, `FILE` and `OTHER` for the
  twin's `Kind`, and only a regular file of those names is deleted), `state_first`
  (the order of a deletion: the state file, the
  directories, the other files, by which the next pass knows a deletion that was cut
  short; a state file with no other file of an index beside it goes after the
  directories), `is_link` (`repos` as a symbolic link is not gone through), `lease_held`
  (what `exograph sync` says beside a lease holder; the lease comes before the lookup
  of `--repo`) and `catalog_error` of the report (`report.rt`). Nothing is deleted in
  a pass whose vaults could not be indexed, by `sync` or by the indexer
  (`Indexer::sync` ends there, and the pass stays owed). And an index of another `max_text_bytes` is replaced also
  when no tracked ref is left to index (`changed` starts from `rebuilt`).
- `files.rt`: `Lease::check`.
- `tools/status/remote.rt` and `remote.rt`: the `source` line of the remote file
  (`url_mark`, `is_mark`, `RemoteState::is_of_another`, `moved`; written with the rest
  of the record by `record_sync` and `poll`), `RemoteState::of_url`, by which a writer
  keeps of the record on disk only what is of the URL it asked (the refs of a record
  of another URL or of none are dropped, also when it is read again after the remote
  was listed; a failure is the repository's and stays until a fetch works, a remote
  answers a poll, or a sync indexes the mirror of a URL this build cannot fetch
  from), and `record_sync`'s `asked_at`. `poll` has one parameter more than the
  twin's: the server whose indexer asks (`stopping`), see below.
- `shared/store.rt`: `Views::keep_listed`, a repository hidden as soon as it is not
  listed, `Views::repo`, which opens a repository anew when its heads changed under
  the same stamp, and `RepoView::is_current`, which `shared/support.rt`'s
  `tracked_ref_reaching` asks before and after it reads what is on disk.
- `tools/status.rt`: a moved repository is behind, shows nothing of what its refs
  were seen at and keeps its failure (`repo_entries` is handed a remote state with
  the failure alone), and `with_note`. It reads the record of the remote before the
  heads, as the twin does. That order has a test in the twin alone, through its
  binary with a named pipe in the place of the record
  (`crates/exograph/tests/follow.rs`, Cargo only): a Rattle test can neither start a
  program nor make a pipe, and the comparisons here hold their files still, so the
  native order is checked by reading the two lines.

Nothing of it is left out: the native indexer has a thread and waits as the twin's
does (`background.rt`), and `Follow::refresh` sleeps on the thread that asked. One
difference is older than this and stays: the native fetcher has no stop state, so a
listing or a fetch that is under way when a server stops is not cut short, where the
twin's is (`Fetcher::stopped()`, which it hands to the transfer as a signal). What
follows from a listing that failed then is the same in both since this change: the
twin's `poll` asks its lister's fetcher whether the server stops, and the native
`poll` is handed the server's `Background` for the same question (`stopping`; `None`
from `exograph sync` and from tests) and asks it only of a lister that has a fetcher:
a lister with none has nothing a stop could have cancelled, and its failures are
recorded in both builds. When the lister has a fetcher and the server is stopping,
either build records nothing of that remote, asks no other, and the thread ends at
the next tick. A sync that fails then is not recorded either (`sync_one`, which is
handed the same `stopping` and heeds it only when it was given a fetcher): a server's
first pass syncs every repository, and a session closed during it left the cancelled
listing on record as a failure for the next session's `status`
(`a_poll_that_fails_while_the_server_stops_records_nothing` and
`a_sync_that_fails_while_the_server_stops_records_nothing` here and in the twin:
the stop state of the twin's fetcher can be set inside its crate only, so each build
has its own test of the stopping case, and the cases that record are compared).

`exo_config_rt`'s `Config` has no `Clone`, so `indexer::copy_config` builds the thread's
copy, with the organisation built again from the same people and agents. Should that
fail, `start` logs why and the process serves as a reader; the config it was given
parsed, so it built the same organisation before.

What reads or writes files, git or the network is `#[unconfined]` and `#[partial]`. The
texts, the decisions on refs and remotes, the counts and the waits are total. None of
it has a contract; it is tested against the twin (see "Tests").

The modes are the twin's (its NOTES.md, "The index on disk", has the whole account and
what differs from the reference): every directory made under `index/` is made 0700
and every file 0600, and no umask makes them wider, as `docs/CONTRACT.md` section 1
and row 88 say. `files.rt` makes them so from the start (`write_replacing`, the
lease's lock file, `copy_flat_dir` through `copy_private`), over `exo_write_rt`'s
`create_private_dir_all` and `new_private_file`. The mode of nothing that is there
already is changed: an index made by an earlier, unreleased build keeps its old modes,
and the files written into it are 0600. With no server running, remove `index/`: it
is rebuilt private.

## search

`tools/search.rt` (Rust dialect) only builds `run::Env` from `Ctx`: the root, the
native config, the session's views, notes and drift cache, the readable vaults, the
reach and the configured repository ids. The rest is native, in `tools/search/`, one
file per part of the twin's `search.rs`:

- `plan.rt`: the scopes, `group_by`, the `when` arguments of notes, the author filter
  and which scopes a filter rules out (`skipped`), and the vaults selected.
- `code.rt`: the code scope. A tracked head's code index from the session's view
  (for `ref`, and for an `as_of` commit that is a tracked head), or, for an `as_of`
  commit that is no tracked head, a commit's index built in memory from its facts
  (`exo_code_rt::index_commit`, `exo_search_rt::text_batch`, a trigram index); then
  `exo_search_rt`'s search, the filters and the hits' JSON.
- `commits.rt`: the commits and diffs scopes. Messages are matched by the query's
  needles or regexes, ranked by BM25 over the message corpus (the twin's formula,
  with `f64::ln`), and diffs through `exo_history_rt::pickaxe::scan_diffs`; the walk
  is `exo_history_rt::query`'s, bounded by the number of commits indexed.
- `notes.rt`: the notes scope through `exo_notes_gate_rt`: the query as the gate's
  `Matcher`, the author filter (`exo_write_rt`'s author kinds mapped to
  `exo_notes_rt`'s), the gate's ranking passes, and the hits' JSON.
- `run.rt`: the order of the twin's `search::run`: the plan, the repositories, the
  cursor's offset, the notes, then the merge of every scope's entries, the sort, the
  groups, the page and the envelope (`skipped`, `partial`, `cursor`).

The twin sorts with stable sorts and insertion sorts. Each is a `sort_unstable` here
on a key that ends in the entry's position, so ties keep the twin's order, and float
scores are keyed through `exo_search_rt::total_key`. What reads the disk or git is
`#[unconfined]` and `#[partial]`. These are `#[partial]` alone (pure, not proved to
end): the sorts, the BM25 sums, the hits' JSON, the reading of the call into a `Plan`,
`run::count`, `commits::Terms::of`, `commits::git_oid`, `code::git_error`, and in
`notes.rt` `expressions`, `rank`, `groups` and `Ranking::build`. The scope tables, the phrase splitting, the message match, the vault
selection and the envelope are total.

`catalog.rt` is generated from `docs/contract/tools-v2.json`, with its `$ref`s
inlined. Each regex `pattern` of the contract is matched by hand in
`schema::matches`, and `schema::pattern_text` holds its source text. The test
`the_catalog_is_the_contract` prints the native catalog back as JSON Schema and
compares it, tool by tool, with `exo_mcp::Catalog::contract()`, annotations removed.
That test fails if the contract file changes without the catalog.

## Proved

`bazel build //rattle/crates/exo_tools:exo_tools_rt` checks every contract. The crate is
`#![total]`, and nothing uses `proved = False`. Outside the Rust-dialect modules
(`source.rt`, `tools.rt`, `tools/*.rt` and `indexing/background.rt`) and the
`#[unconfined]` or `#[partial]` functions of `indexing/`, `shared/` and `tools/*/` (the
sections on them say which, and why), there is no `#[unconfined]` or `#[partial]` in the
library: that covers the three stages, the
read set (`readset.rt`, whose walk has its size in `proofs/Invariants.antt`), the
cut (`answer.rt`) and the call's accessors (`call.rt`). The checker shows every
function there to end, never panic
and do no IO, with every index, cast and arithmetic step in range. That holds for
`run` too, but only relative to the `Executor::execute` signature, which carries no
effect. An impl that reads the index marks its own method `#[unconfined]` and
`#[partial]`. A `run` over such an impl can only be called from unconfined code, and
it does IO and may not return, as that impl does. `run` adds no IO or partiality of
its own.

### Every tool handler is total

`handle` and everything it calls are total and confined: `schema::walk`,
`rules::check`, `request::request`, and the per-tool builders `read`, `symbol`, `map`,
`history`, `links`, `search` and `note_append`. On every input they end, do not
panic, and do no IO. The same holds for `fit::finish`, the cursor encoder and checker,
`page`, `plan`, and `ToolError::to_text`.

The recursions have sizes in `proofs/Invariants.antt`:

- the schema walk is mutually recursive, with measure `2*(33-depth)+1` for `walk`
  and `2*(33-depth)` for `walk_array` and `walk_object`. The helpers have
  `requires { depth ≤ 32 }`. `walk` returns an `internal` error past depth 32,
  because a helper at depth 32 calls it at 33;
- the arena walks (`write_at`, `len_at`, `copy_at`, `sort_all`, and the cut's
  `longest_list`, `string_lens` and `shorten`) stop at `MAX_DEPTH` = 128.

### Validation rejects malformed arguments before any side effect

- `handle` is confined, so it cannot do IO. An argument is refused before anything
  has been read or written.
- `run` reaches `Executor::execute` only with the `Request` that `handle` returned.
- Request types hold their argument ranges as struct invariants (`ghost` fields), so
  no request outside these ranges can be built, even inside this crate:
  - `Page`: `1 ≤ limit ≤ 200`
  - `Span`: `1 ≤ first ≤ last`
  - `ReadRequest`: `1 ≤ max_lines ≤ 2000`
  - `SymbolRequest` and `LinksRequest`: `1 ≤ depth ≤ 5`
  - `MapRequest`: `200 ≤ budget_tokens ≤ 20000`

  A planted bug (a limit of 201 allowed) failed the contract check.
- The executor still gets the validated arguments as an `exo_json_rt::Map`, because
  the twin's executor reads them. Only the typed `Request` carries the proved ranges.

### Output size is bounded

- `fit::finish`:
  `ensures bounded { (text : List ℕ) → result ≡ Ok text → length text ≤ 262144 }`.
  An answer that leaves stage 3 is at most `ANSWER_MAX_BYTES` bytes of JSON. One that
  cannot be cut that far is the twin's `invalid_argument` on `arguments`.
- `ToolError::to_text`: `ensures bounded { length result ≤ 262144 }`. This is the
  error answer, cut as `exo_mcp::ToolError::to_json` cuts it.
- `error::capped`: `ensures bounded { length result ≤ 262144 }`. It passes an error
  answer through, or swaps one over the cap for a fixed `internal` error.
- `run`, which is what leaves the crate, returns JSON text and not a value:
  `ensures answer { (text : List ℕ) → result ≡ Some (Ok text) → length text ≤ 262144 }`
  and the same for `Some (Err text)`. An answer is `finish`'s text. A refusal is
  `to_text`'s. An executor error is `exo_mcp_rt`'s `to_json`, printed, through
  `error::executor_text`, which ensures the same bound.
- `error::executor_text`: `ensures bounded { length result ≤ 262144 }`.

### Smaller contracts

- `page`: `result.0 ≡ take limit (drop offset items)` and
  `result.1 ≡ ltb (offset + limit) (length items)`.
- `base64url_decode`: `None` for empty input, and for input whose length is 1 mod 4.
- `sextet_of`: `Some s` only for `s < 64`.
- `pow10`: `1 ≤ result`.
- `schema::walk_array` and `walk_object` require `depth ≤ 32`. Every call
  establishes this.

## Tests

`bazel test //rattle/crates/exo_tools:exo_tools_rt_test` runs 192 tests.

Unit tests (`src/tests.rt`):

- doc printing against `exo_json`;
- float integers and rounding;
- base64url against the twin's encoder;
- a cursor the reference made;
- cursor scope checks;
- the heads digest against the twin's;
- pages against the twin's `support::page`;
- schema defaults and messages;
- the request each tool builds, including `links` trimming `/` from `path` as the
  twin does;
- search plans;
- the answer cut.

Differential tests (`src/differential.rt`), against the dialect crates that
"Dependencies" lists. The corpus is held in the twin's `exo_json` values. `src/tests.rt` moves
values and errors across the executor seam to and from `exo_json_rt` and `exo_mcp_rt`
through their JSON text, which both JSON crates print alike. `src/twin.rt`, a module of
the tests, converts answers and read sets where a test compares those themselves. The
tests are:

- **Corpus.** It starts from 19 valid calls across the eight tools. For 48 member
  names (the schema's names and others), each member of each call is removed, then
  set to each of 84 hostile or borderline values and to 40 values at and just past
  the contract's limits. The limit values are:
  - path globs of 64 and 65 segments, some padded with empty and `.` segments;
  - strings at and past each `maxLength`;
  - arrays at and past each `maxItems`, including 51 observations, 51 relations,
    21 sources, and an observation text of 2,001 characters;
  - queries of 64 and 65 words, 65 case spellings of one word, and short Unicode
    and control strings.

  Nine more calls cover the `links` symbol refusals, `links` paths, and search plans
  with non-date `When` arguments. Another 28 try the word rules by mode, by case,
  and in history pickaxe. Then 6,000 random two-member changes are added. That makes
  about 119,000 calls.
- **`validation_agrees_with_exo_mcp_on_the_corpus`.** The native schema walk and rules
  against `exo_mcp`'s `validate_arguments` and `rules::check`. It compares the
  validated arguments or the error JSON, and requires more than 1,000 calls accepted
  and more than 1,000 refused. It also requires each of these refusals at least once:
  the 65-segment path glob, `maxLength`, `maxItems`, a repeated item, an enum, and a
  pattern.
- **`every_call_answers_as_the_twin_answers`.** It compares `crate::run`, whose executor
  is the twin, with the twin's pipeline (`exo_mcp` validation, then `Tools::run`) on
  a root on disk with two configured, unfetched repositories. Answers or errors must
  print alike. `status` answers name the session, so they are compared by their keys.
  `note_append` calls that pass validation are skipped, because they write and their
  answer holds a random id. The twin's executor reads each request again, so `run`
  alone would hide a refusal that `handle` missed. The test therefore also compares
  `handle`'s own verdict with the twin's. A refusal must print as the twin's. If
  `handle` accepts a call, the twin's executor may refuse an argument only with one
  of the checks listed under Open as executor-side (`EXECUTOR_CHECKS`). For each
  `search` call the twin answers, the native
  `plan::plan` is run, with dates judged by `exo_history`'s `WhenDate::parse` as the
  twin judges them. Its skipped scopes must equal the `skipped` list of the twin's
  answer. The test requires:
  - more than 5,000 calls compared;
  - more than 300 calls for each of the eight tools;
  - more than 150 plans compared (198 now);
  - at least 3 refusals by `handle` of repository kinds for a symbol subject;
  - more than 50 request-stage refusals by `handle`;
  - at least one executor-side argument refusal;
  - at least one word-rule refusal (too many words, or an empty query) by `handle`.
- **`note_append_refuses_as_the_twin_refuses`.** It covers those refusals.
- **`the_answer_cut_agrees_with_exo_cli`.** `fit::fit_or_size` against `exo_cli`'s
  fit, and `fit::finish` against what the twin's `Tools::run` makes of the same
  answer. That is either the cut text or the twin's refusal of an answer that cannot
  be cut far enough, and one case must be refused.
- **`an_executor_error_prints_as_exo_mcp_prints_it`.** `error::executor_text` (over
  `exo_mcp_rt`) against the twin's `ToolError::to_json` on executor-style errors:
  - `checksum` and `index`;
  - `candidates` and `reason` past the cap, where the cut shortens texts and drops
    candidates from the end;
  - message, field and reason texts where byte 4096 falls inside a three-byte or a
    four-byte character.
- **`an_error_answer_prints_as_exo_mcp_prints_it`.** `ToolError::to_text` against
  `exo_mcp`'s `to_json`. It runs on every native refusal in the corpus, and on
  messages and fields past the cap with escapes and with `é`, `€` and `😀` (two,
  three and four bytes) at the cut. It also checks `capped` leaves each answer as it
  is.
- **`the_word_rules_agree_with_exo_text_at_their_bounds`.** It compares `handle`'s
  query verdict with `exo_text`'s `Pattern::expressions` in all three modes. Each
  query sits at a bound, so its verdict turns on one character:
  - 63 words plus two spellings that Rust folds together or apart, such as final
    sigma, `İ`, `ǅ`/`Ǆ`/`ǆ`, the Ohm and Kelvin signs, and `ẞ`;
  - 65 words joined by one candidate break, either C0, DEL, C1, U+0085, U+00A0,
    U+1680, U+2028, U+3000 or tab, or by a non-break (U+200B, U+FEFF, U+00AD);
  - a query made only of breaks.

  The test also asserts the verdict Rust gives for each case, so it cannot pass if
  both sides are wrong in the same way. Dropping C1 from the native word breaks
  failed it.
- **`the_catalog_is_the_contract`.** See above.
- **`the_source_answers_through_the_native_seam_as_the_twin`.** Every corpus call the
  twin's validation accepts (but `note_append`, whose answer holds a random id) goes
  through `Source`'s `Set` behind `exo_cli_rt`'s seam, with no caller, a local one and
  a credential's two-step chain (each built on both sides by hand), and must print as
  the twin's `Tools::run` prints on the same root. After the corpus, the session's
  read set must equal the twin session's.
- **`the_read_set_takes_what_the_twin_takes`.** `readset::collect` and
  `SessionReads::record` against the twin's on answers with locations at every
  granularity and near misses: extra keys, upper-case and SHA-256 commits, line
  ranges that are not ranges or do not fit `u32`, empty symbols, notes without a
  vault, anchor and evidence edges (whose `to` is not served) and other edges, names
  the anchor encoding escapes, and a location buried at and past the depth bound.
  The read set must equal the twin's after every answer.
- **`the_answer_is_sorted_and_cut_as_the_twin_does`.** `answer::finish` against the
  twin's sort and `exo_cli::fit::fit_or_size`: an answer that fits, two that are cut,
  and one that cannot fit, whose error must print as the twin's.
- **`a_session_carries_its_writes_and_reads_as_the_twin`.** One session through
  `Source`'s `Set` and one through the twin's `Tools`, each on a root of its own, with
  a local caller: a read, then a `note_append` citing the checksum read, twice. The
  writes must be numbered 1 and 2 in both (the write count and the twin's write-log
  state carry from call to call), and each write's note, vault, author, number of
  lines and recorded read set (`served`) must match. That is the read set reaching
  `note_append`.
- **`the_call_reads_its_arguments_as_the_twin_does`.** Every accessor of `call::Call`
  against the twin's `Call` on the same arguments, including values past `u32`,
  negative numbers, non-strings in a string list, and absent keys.
- **`the_twins_values_convert_to_the_same_json`.** `twin.rt`'s values print as the twin's:
  numbers at the ends of `u64` and `i64`, floats, `null`, an empty object and keys out of
  order.

Planted in `source.rt`: dropping the caller failed
`the_source_answers_through_the_native_seam_as_the_twin`. In `twin.rt`, a `map_to_rt`
that reversed the keys failed
`the_twins_values_convert_to_the_same_json`.

Planted in the native dispatch: a read set that also took the restated `to` of an
anchor edge failed `the_read_set_takes_what_the_twin_takes`; a `finish` that did not
sort failed `the_answer_is_sorted_and_cut_as_the_twin_does`; a `tools::run` that did
not record the answer failed `the_source_answers_through_the_native_seam_as_the_twin`
(the session read sets differed); and a `Call::detailed` that read `concise` failed
`the_call_reads_its_arguments_as_the_twin_does`.

A one-character change to one rules message failed both corpus tests, so the corpus
reaches the rules.

The shared helpers (`src/shared/tests.rt`) are compared with the twin's on a root the
twin's `sync` indexed: a mirror written object by object (a port of the twin's
private `testkit`: two commits on `main` and one more on `feature`), a configured
repository without a mirror, and a vault with a note that pins an anchor of every
drift state and basis. Each outcome, value or error, must print alike:

- **`the_state_file_reads_as_the_twin_reads_it`.** `read_state` of each repository;
  `decode_state` of the stored file with each line dropped, doubled and with its last
  word replaced (signs, leading zeros, overflow, other rules versions); `find_head` for
  12 ways to name a ref; the integer parsers against Rust's `str::parse`.
- **`a_view_opens_and_loads_as_the_twin`.** `Views::repo` of each repository, twice,
  on the synced root and on one never synced; then per view its heads, `head` for the
  same 12 names, the code, graph and history of each head, `commit_indexed` and
  `commit_time` of commits and non-commits, and `read_blob` at four caps.
- **`a_session_follows_a_sync_that_moved_a_head`.** One session's views, notes and
  drift cache, before and after a new commit on `main` and a second `sync`: both
  sides open the repository again, read the new head (asserted, so the check is not
  two equally stale answers) and check every anchor against it, not from the cache.
  The eviction past `MAX_OPEN` is not tested: which view it drops changes no answer.
- **`a_damaged_index_is_reported_as_the_twin_reports_it`.** In 20 roots, one file of
  the index damaged at one head: the graph cut, changed, replaced or gone, the
  history gone or cut, the text index gone or its files cut, the facts gone, the
  state file of other rules. Opening the repository and loading each head must fail
  or succeed alike.
- **`the_notes_load_as_the_twin_loads_them`.** The stamp, and `NotesState` after sync,
  after a note changed, after a new note and one past `MAX_NOTE_BYTES`, and fresh:
  whether the index is sync's, every document, and the snapshot's counts.
- **`indexing/tests/same_stamp.rt`**, twelve tests that ask both builds the same: a note
  edited in place and one renamed over, each with its length and time kept, and no file
  read again while nothing changes; a second write within one tick to a note, an author
  record and the write log; writes in quick succession; a session that starts on a stored
  stamp that fits an edited note; which files get a digest in the stored stamp, how far a
  file that grew is read, one that cannot be read, and that no other digest is taken from
  it; a note put back while it is indexed, or gone, closed or there only then; each file
  read again until its own times are old, or `OWN_WAIT_SECONDS` have passed; and a view
  whose state file kept its length and time.
- **`drift_and_note_lines_print_as_the_twin_prints_them`.** Every anchor's `Target`,
  its drift checked twice (the second time from the cache) and its `drift_json`, the
  count `drifted` gives, every observation line as `obs_line_json` prints it, and
  `note_locs`.
- **`revisions_and_dates_resolve_as_the_twin_resolves_them`.** 30 inputs (refs,
  short, long and uppercase ids, ids of non-commits, dates and times) at each head
  through `resolved_rev`, `resolved_ref`, `history_resolve_when` both ways and
  `can_name_a_ref`; `tracked_ref_reaching`; `WhenArg` for `since`, `until` and `as_of`
  with its `check` and the `resolved` list; `expand_repos`; `found_nothing_yet`.
- **`cursors_and_locations_print_as_the_twin_prints_them`.** Cursors encoded at four
  offsets and four states, then decoded, cut and extended, in their scope and in
  scopes with other arguments, a moved head and another tool; `page` and `json_len`;
  the JSON of locations; the error constructors.
- **`the_crates_errors_convert_as_the_twin_converts_them`.** Every variant of
  `exo_git_rt`'s, `exo_history_rt`'s, `exo_notes_gate_rt`'s (an ambiguity with real
  candidates) and `exo_access_rt`'s errors, and `exo_search_rt`'s `SearchError` with
  and without a field, through `err.rt` against the twin's `err.rs`.

Planted in `shared/`, each failed the test named: a line comparison that took lines
of different counts as equal, and a drift basis of `symbol` for a line span
(`drift_and_note_lines_print_as_the_twin_prints_them`); `read_blob` refusing a blob
exactly at the cap (`a_view_opens_and_loads_as_the_twin`); `resolved_rev` calling a
commit a ref and a ref a commit
(`revisions_and_dates_resolve_as_the_twin_resolves_them`); a sync-written vault index
not called so (`the_notes_load_as_the_twin_loads_them`); `find_head` without the
`refs/heads/` prefix (`the_state_file_reads_as_the_twin_reads_it` and two more); a
page one item too long, and a decoded cursor one past its offset
(`cursors_and_locations_print_as_the_twin_prints_them`); an author of unknown kind
named `mixed` (`drift_and_note_lines_print_as_the_twin_prints_them`).

`search` (`src/tools/search/tests.rt`) is compared with the twin's on the same root:
each call of a corpus goes through the native dispatch (`tools::run`, so the sort, the
cut and the read set too) and through the twin's `Tools::run`, after the twin's
validation, and the answer or error must print alike, byte for byte, with keys in
the order each dispatch sorts them to (so the order the tool builds an object in is
not compared; the answer never shows it).
When the twin's answer holds a cursor, the call is made again with it, up to four
pages. The corpus is 24 queries (words, a words query only partly matched, words of
one commit's message beside words of two, literal, case-sensitive literal, regex, a
bad regex, and seven with the punctuation of a question) in 6 scope lists, and 4 queries
in all scopes and in the default scopes with each of 45 filters: `path`, `lang`, `kind`, `author` (person, kind, id, agent),
`since`, `until` and `as_of` (dates, times, refs, short and long ids, a bad date),
`ref`, `repo` (a repository, one without a mirror, a glob, an unknown one), `vault`
(one vault, none, two of three, all three), every `group_by`, and `group_by` `path`
within a `path` filter; each call also with `verbosity` `detailed` and with `limit`
2. Besides the shared root's vault, the
caller reads notes in `org` and `agent/claude-code`, written before the twin's
`sync` on the synced root, so a `vault` filter of two runs a ranking per vault and
merges them.

The harness gives each test a process and a minute, so the corpus is split over tests
that a busy machine still finishes:

- **`search_answers_as_the_twin_on_a_synced_root`.** The 24 queries, and two past the limits on a query, with a local caller
  `person:alex`. It asserts that hits of each of the four scopes and a partial match
  were among the answers compared, and that both commits holding `pear` and `plum`
  were ranked.
- **`filtered_searches_answer_as_the_twin_on_a_synced_root_1`** and **`_2`.** The
  filters, with two of the 4 queries each, and the same caller. Each asserts that
  groups were among the answers compared, and the first that a merge of two vaults that
  put `person/alex`'s line before `org`'s was (only `ledger` gives one).
- **`search_answers_as_the_twin_without_an_index`.** The corpus on a root never synced.
- **`search_answers_as_the_twin_without_a_caller`.** The corpus on a synced root with
  no caller (no vault readable).
- **`search_answers_as_the_twin_past_its_caps`.** A root with 20,005 more commits on
  `main`, each changing `src/lib.rs` (past the 20,000 messages a commit scan reads and
  the 5,000 changes a diff scan examines), and 101 notes of 1,000 lines (past the
  gate's 100,000 ranked lines). Eight calls, each also with `limit` 2, through four
  pages: cut commit and diff scans (`partial` with and without `stopped_at`), a cut
  scan that found nothing (`partial`, not `not_indexed`), the notes' `{}`, and the
  words fallback over notes that stops.

Planted in `tools/search/`, each failed the corpus on a synced root when it was one
test (and the ones marked * also the corpus without a caller or an index): a `lang` filter
not reported as skipped for notes* (it also failed
`the_source_answers_through_the_native_seam_as_the_twin`); scores not normalised to
the best one in the merge*; the author filter's `agent` dropped for commits*; code hits
built without `detailed`*; every word's idf taken as 1 in the BM25 of commit
messages; a share of each vault's notes not taken against the best of all vaults*.
An idf of `ln((N - n + 0.5) / (n + 1.5))` in place of `n + 0.5` failed it too
(`ORCHARD`'s commits make the scores of commit hits turn on idf). A merge of the vaults' notes sorted by vault, note and line but not by share
failed no test, and changes no answer: `run.rt` sorts every entry again by share and
place.

The merge of code hits across repositories is compared on a root of its own
(`src/tools/search/tests/repos.rt`): `tiny`, and `ant` and `bolt`, which hold one file
in common and are configured in the other order than the answer's; `absent` is not
indexed. The answers must print alike, each side with its own JSON crate. In the first
two tests each call is made with `limit` 200, 7, 3 and 2 and with one that changes at
every page, each is followed to its last page, and the pages must add up to the answer
of 200:

- **`code_hits_of_several_repositories_merge_as_the_twins`.** 10 queries in scope `code`,
  the default scopes and all four, concise and detailed. It asserts that the answers held
  pages with hits of two repositories, cursors between hits of two, answers that go back
  to a repository after another's hit, equal scores in two repositories next to each
  other, and answers with hits of all three; and that the common file's lines alternate
  between `ant` and `bolt`, and that a path and line both hold with other text give the
  text of each.
- **`filtered_code_hits_of_several_repositories_merge_as_the_twins`.** Three queries with
  each of 26 filters: `repo`, `ref` and `as_of` (a ref only some repositories track, first
  commits indexed in memory for the call, a commit of one repository), `path`, `lang`,
  `kind`, and `group_by`, whose counts add up over the repositories.
- **`a_cursor_over_several_repositories_is_refused_as_the_twins`.** A cursor given to a
  call over other repositories, and after the head of the second repository, which has
  no hit on the first page, moved.

Planted in `run.rt`, each failed at least one of these three and none of the tests of
`search` on one indexed repository: ties ordered by path before repository; scores taken
as shares of each repository's best hit; scores from each repository's own line counts;
a page's hits put in the answer repository by repository; a cursor bound to the first
repository's head only; the first repository's `as_of` commit used for the rest; groups
counted over the last repository only; a cursor's offset rounded down to a multiple of
the page's `limit`; the text of a detailed hit taken from another repository's hit at the
same path and line.

`sync` and the indexer (`src/indexing/tests.rt`) are compared with the twin's on two
roots that take the same changes. The reports must be the same, and every file of the
two indexes byte for byte (times of the run, modification times and the roots' own
paths aside):

- **`sync_writes_the_index_the_twin_writes_1`** to **`_3`.** 21 steps, among them a head
  that moved, a ref that went and came back, missing and damaged index files, two changes
  of `max_text_bytes`, notes with defects, other tracked refs, stale files, and a mirror
  gone and back. The two sides swap roots at every step, so each also goes on from an
  index the other wrote.
- **`sync_options_and_urls_are_taken_as_the_twin_takes_them`**,
  **`limits_and_trust_stores_are_the_twins`**: one repository, an unknown one, URLs this
  build cannot fetch from and one where nothing answers; the transfer limit's setting,
  and a missing trust store.
- **`the_lease_excludes_the_twin_and_is_excluded_by_it`**: held by either side, lost with
  its file, and not to be had.
- **`a_poll_asks_records_and_decides_as_the_twin`**,
  **`a_sync_is_recorded_as_the_twin_records_it`**,
  **`names_and_listings_are_the_twins`**, **`the_state_file_is_written_as_the_twin_writes_it`**:
  the remote file, what a remote is asked, and the texts.
- **`a_failure_is_recorded_without_the_roots_place_as_the_twin_records_it`**: a sync
  and a poll that fail with a message naming the root record `<root>` there in both
  builds (`placeless`, `forget_place`, issue #555), while the poll's caller is told
  the message as it was. The root is given through a link, so it has two names and
  the messages use each; then it has a name of two lines, of which no half is
  recorded (the place goes out of the whole message, before its first line is
  kept). A record that has the root's present place in it loses it at the next sync,
  whose own outcome leaves the failure where it was; one that names a place the root
  has left keeps it through such a sync, until a later failure replaces the message
  (a sync that fetched and then failed is one) or a fetch that worked ends the
  failure. The `error` lines of the two roots are the same. Planted one at a time,
  each failed it: `record_sync`, and then `poll`, taking another directory's place
  out; and each of the two keeping the first line before the place is taken out.
- **`a_sync_of_another_url_is_recorded_as_the_twin_records_it`** and
  **`a_poll_of_a_record_of_another_url_or_of_none_is_the_twins`**: the `source` line.
  Nine syncs from two URLs in turn: the record says the digest of the URL (never the
  URL, which holds a password there), once, in a file of mode 0600 with no file
  beside it; what it held of the other URL is gone; and a fetch that worked is
  checked when the remote answered, not when the sync ended. Ten polls over records
  of the config's URL, of another and of none: which are asked, that a record that
  was not asked is left byte for byte, and how many refs the record says afterwards
  (none after a poll that failed on a record without a mark, both after one that
  failed on a record of its own URL).
- **`a_writer_keeps_of_a_record_only_what_is_of_the_url_it_asked_as_the_twin`**: a
  record that some remote answered long ago (another commit than is indexed, behind
  since then, a failure), marked with no URL, another URL and the config's. A sync
  that fails, one that fetched and one that did not fetch on each; and a poll that
  fails and one that is answered on each, while a second writer puts each of the
  three in its place as the remote is asked (`Swapped`, a lister of both builds). The
  record that the second writer puts there says another failure than the first
  (since 2200 where the first says 1100), or none. The
  two trees are the same after each of the 39 steps. The remote that answers has the
  branch where the old record saw it, so since when it is ahead is the record's word
  alone: what the record said of the refs survives in exactly the eight cases where the
  record that counts (the one on disk when the remote has answered) is of the
  config's URL, and is dropped in the eighteen where it is not. The failure is kept in
  all of them until a remote answers or a fetch works, with the time it began: also
  by the sync that did not fetch, of a record of another URL. After a poll that
  failed it is the failure of the record that counts: since 2200 where that one says
  so, and since the poll where it says none.
- **`an_index_of_another_limit_goes_also_when_no_tracked_ref_is_left_as_in_the_twin`**:
  a config with another `max_text_bytes`, another URL and a ref the mirror lacks; both
  syncs report the same and leave a state file of the new limit with no head, and no
  ref in the record.
- **`the_files_of_an_index_are_the_twins`**: `is_repo_file` of both on some 600 names
  (twelve are files of an index: the three, each with three process ids).
- **`a_pass_that_loses_the_lease_deletes_what_the_twins_deletes`**: the deletion of an
  index with a scripted lease that is lost after 0, 1, 2, ... checks, until the pass
  ends: both ask as often, each check more deletes at most one thing more, the two
  trees are the same after every run, and nothing of an index goes before its state
  file (in six runs or more the state file is gone and more of the index is left).
  While `facts` or `refs` is left, so are `blobs` and `remote`; and a whole pass
  after each run that was cut short leaves only what was not of the index, in both.
- **`an_index_under_a_segment_named_refs_or_facts_is_deleted_as_the_twin_deletes_it`**:
  real indexes under `example.test/refs/service` and `example.test/facts/tool`, where
  no repository `example.test` was indexed, and a file beside the state of the
  first. The same scripted lease: both builds ask as often and leave the same tree
  after every run, nothing of either index goes before its state file, the file
  beside it and the listed repository stay, and the next whole pass finishes each
  run. Then the other way round: `example.test` was indexed and only the repository
  inside its `refs` is listed.
- **`a_link_named_as_a_file_of_an_index_says_nothing_in_either_build`**: a symbolic
  link named `state`, `remote` or `blobs` (dangling, or to a file elsewhere) in a
  directory `other.test` that was never an index, with a real index and a file
  beside it under `other.test/refs/service`. Both builds delete that index as the
  index of its own id and nothing else: the file beside it, the link and what the
  link leads to stay. With a regular file of the name the directory is an index.
- **`an_index_with_nothing_but_its_state_is_deleted_whole_also_when_cut_short_in_either_build`**:
  a state file with `facts` and `refs` beside it and neither `blobs` nor `remote`.
  The scripted lease again: both builds ask as often and leave the same tree, the
  state file is there while a directory is, and the next whole pass finishes each
  run that was cut short.
- **`nothing_is_deleted_through_a_link_in_the_place_of_the_repositories_directory_in_either_build`**:
  `repos` as a symbolic link to an index kept elsewhere and to the mirrors; both
  builds delete nothing and say 0, and go through the directory itself as ever.
- **`a_pass_whose_vaults_fail_deletes_no_index_in_either_build`**: a file where the
  vaults' directory of the index is. A `sync` and the ticks of an indexer over a list
  that dropped a repository: the reports, the lines logged and the trees are the
  same, the index of the dropped repository is whole, it is there when the
  repository is listed again, and the pass that works deletes it.
- **`a_failing_repository_is_tried_when_its_entry_changes_as_in_the_twin`**: eight
  ticks of both indexers over a repository without a mirror: listed (it fails and
  waits), its URL changed (tried at that tick; one failure in a row, and the record
  is of the new URL), its refs changed (tried at that tick), nothing changed (it
  waits, also once its mirror is there), its refs changed again (indexed at that
  tick). The lines logged, the trees and who waits are the same at each tick.
- **`a_failing_repository_whose_refs_change_is_tried_by_the_pass_that_is_owed_as_in_the_twin`**:
  eight ticks of both indexers with no wait between them and the poll minutes away. A
  repository without a mirror fails and waits; another repository changes while the
  vaults cannot be indexed, so a pass is owed; without an edit the failing one waits
  through the ticks of the owed pass; its refs alone change and the vaults can be
  indexed again, and the pass that is owed tries it at that tick (it fails anew, one
  failure in a row); the same once more with its mirror in place, and it is indexed.
  The lines logged, the trees, who waits and what is owed are the same at each tick.
- **`an_indexer_goes_on_indexing_while_the_config_is_bad_as_the_twins_does`**: both
  indexers over a file that goes bad after the first pass. The mirror moves twice
  under the bad file and each poll indexes the new head, with the lease kept and
  nothing owed, while the list the sessions share says why the file is not in force;
  the good file again ends the note. The lines logged and the trees are the same.
- **`a_poll_that_fails_while_the_server_stops_records_nothing`** (this build alone
  for the stopping case, see "the native fetcher has no stop state" above): two
  repositories that can be asked; a listing that fails once the server was told to
  stop leaves the tree as it was, reports no failure, and the second remote is not
  asked. With a lister that has no fetcher while the server stops, with a server that
  goes on, and with none, the native poll and the twin's ask both remotes and record
  the same two failures, in words that differ from case to case, so that each
  record shows which poll wrote it.
- **`a_sync_that_fails_while_the_server_stops_records_nothing`** (this build alone for
  the stopping case, as above): a sync whose fetch fails once the server was told to
  stop leaves the tree as it was. With a server that goes on, with none, and without a
  fetcher while the server stops, the native sync and the twin's fail in the same words
  and leave the same record.
- **`a_record_that_could_not_be_written_stays_of_its_own_url_in_both_builds`**: the
  remote at one URL answers; the config moves to another, the mirror has a new
  commit, and the temporary file of the record cannot be made. Both syncs report
  the same and leave the same tree, with the new heads and the old record. `status`
  of both shows nothing of the old answers under the new URL, and the old answer
  beside the new heads, behind, once the config is back at the old URL.
- **`a_confirmation_waits_between_its_two_looks_in_both_builds`**: `confirm_lease`
  of an indexer as a server makes it takes `CONFIG_SETTLE` (50 ms in both builds)
  or longer, twice in a row.
- **`a_sync_reports_an_index_it_could_not_delete_as_the_twin_does`** (`catalog_error`,
  a directory that cannot be written to) and
  **`a_poll_pass_that_fails_leaves_a_full_pass_owed_as_in_the_twin`** (the same
  directory at a poll: the repository that was behind is synced, the pass is owed, and
  the next tick makes it). Where the user may delete from a read-only directory (root)
  these parts cannot be run: each then writes `SKIPPED, not run: ...` to standard
  error and into its kept report, and the rest of the test runs. The gates of this
  repository run without that right, and the parts ran there.
- **`a_tick_takes_the_lease_only_when_both_looks_agree`** (this build alone, not a
  comparison: the twin's setter of the pause is for its own tests, which have the
  same scenario): the two looks one by one over a file that changes, breaks and is
  put back; then ticks over the index of a repository that the first look does not
  list, with an edit between the looks (no lease is kept) and with the lock file
  deleted between them (the process is no indexer after that tick, has no lease and
  made no vault pass), where every file under `repos/` is as it was after each; the
  next tick over a file that holds still indexes.
  **`a_tick_indexes_nothing_before_both_looks_agree`** has the same ticks on a root
  with no index, where a sync that came too early would leave files.
- **`the_sessions_and_the_indexer_of_a_server_follow_one_list`**: a server of each
  build whose indexer took a repository from the file; a session that looks for the
  first time when the file is no config has that list, and both say the same.
- **`a_stdio_session_follows_the_config_as_the_twins_does`**: `serve_stdio` of both
  builds with the tools of each, over an input that edits `exograph.toml` between the
  requests (a repository added, half a table, another list, no file, the first file
  again). The eleven answers and the log are the same, and `status` has
  `server.config_error` exactly while the file cannot be used. It runs twice: after
  the other list and after the first file again the first call is a search in one
  run (every call follows the file, not `status` alone) and a `status` in the other
  (one that comes first says nothing of a file that is in force again). Another
  process holds the lease there. The repository that has no mirror says why and since
  when in `sync_error` (issue #555), in the answer's object and in its text; the two
  roots were synced at different moments, so `without_since` puts `<when>` for the
  time after each key `since`, as `without_times` does for `indexed_at`.
- **`the_session_of_a_stdio_server_that_indexes_has_what_its_indexer_took`**: the same
  two `serve_stdio` with nobody else on the root, so each server indexes. The file
  gains a repository, the input waits until the server's own indexer has indexed it,
  and makes the file half a table; only then comes the session's first call. Its
  `status` lists the repository, says `indexer` and has `config_error`, a search
  finds the repository's code, and the five answers are the same in both builds. So
  is what each session logs: `serving <root> as indexer`, and nothing else.
- In `shared/tests.rt`, **`a_view_is_opened_anew_when_the_heads_changed_under_the_same_stamp`**:
  a state file rewritten with its two heads in the other order and its time put back;
  the sessions of both builds answer with the new heads. In `tools/status/answers.rt`,
  a `status` that really fails (a root that is the empty path) is answered by both
  with the same error, with and without a reason of the config, and each is noted.
- **`the_indexer_follows_the_config_as_the_twin_does`**: ten ticks of both indexers over
  the same changes of `exograph.toml`, with the lines logged, the role and every file
  of the two indexes compared after each: a file that is no config (logged once), the
  file put back, a repository added (synced at that tick, the poll being minutes away),
  refs changed, a URL changed, a repository removed (its index goes, its mirror stays),
  and `index/` deleted while the file is no config (no lease, no index, until the file
  is one again).
- **`the_index_of_an_unlisted_repository_is_removed_as_the_twin_removes_it`**:
  `remove_unlisted` of both under four configs on roots with an index nested in
  another's directory, temporary files, files and a directory that are nobody's index
  (a `source` file and temporary files whose middle is no process id among them)
  and a link out of `index/`; then a `sync` that removes; then both leases lost with
  `index/`, where neither deletes anything of the next holder's.
- **`a_server_follows_the_config_on_disk_as_the_twin_does`**: a native server on one
  root and the twin's on another, started with a config while `exograph.toml` names
  another repository (that one is indexed, the one handed over is not) or is no config
  (a reader that indexes nothing, until the file is a config again). The two indexes
  must be the same.
- **`the_indexer_syncs_follows_its_mirrors_and_the_vault_and_takes_the_lease_back`**,
  **`the_indexer_logs_the_lines_the_twin_logs`**, **`the_waits_are_the_twins`**,
  **`a_failing_repository_is_counted_and_not_polled`**,
  **`servers_of_both_builds_hand_the_lease_over`**: the indexer's ticks, each line it
  logs, its waits, a repository that keeps failing, and servers of both builds taking
  over from each other and from a second start. The first also puts two other indexes
  beside the stamp of the current one, and neither side uses them. The next tick replaces
  the one of another length. It leaves the one of the same length, since a tick compares
  no digest: sessions then build theirs in memory until the vaults are next indexed.
- **`everything_made_under_the_index_is_its_owners_alone`**,
  **`an_index_of_an_earlier_build_keeps_its_modes_and_what_is_written_is_private`**:
  the modes of everything under `index/` after a first sync and after a head moved,
  with the bytes of the copied runs; an index set to 0755 and 0644 with a temporary
  file left in it, then a sync (the directories keep their modes, what is written is
  0600, what is made 0700); an `index/` the owner made at 0750; and the owner's vault,
  mirror and root unchanged. They check what the test's own umask gives, as the twin's
  tests of the same names do: under 077 a build that leaves the modes to the umask
  passes them, but for the temporary file left behind and the copies of 0644 runs.
  **`a_copy_is_private_and_replaces_nothing`**: `copy_private` from a 0644 file, onto
  a file that is there and onto a link, and a copy that fails part way. The programs
  themselves run under umask 022 in the `sync` and `sync-open-index` cases of
  `//rattle/crates/exograph:exograph_rt_vs_rust`, on roots without a repository.
- **`a_session_runs_on_the_config_a_call_is_handed`**,
  **`a_sync_runs_on_the_config_it_is_handed`**:
  `exograph.toml` changed after the config was read, once to another repository and once
  to text that does not parse. The repositories in the answer, the report (compared with
  the twin's) and the index are those of the config that was handed over; a session's
  are those of each call's config, not of the one it was opened with or called with before.
  (Until issue #329 a third test said the same of a server. A server follows the file
  now: `a_server_follows_the_config_on_disk_as_the_twin_does`.)
- **`a_sync_clones_and_fetches_over_http_as_the_twin`**: a clone, a fetch that has nothing
  to do and one that moves a head, from a git server on the loopback interface. (The
  test target is tagged `needs_loopback` for it.)

Planted in `indexing/`, each failed the test named: a kept head's time set to now and an
index of another `max_text_bytes` gone on from (`sync_writes_..._1` and `_2`), ref
directories nobody names left behind (`_3`), another wording of the unfetched note
(`sync_options_...`), a limit of 0 taken (`limits_...`), a lease that outlives its lock
file (`the_lease_...`), `behind_since` started again at every check (`a_poll_...`), a
failure kept after an unfetched sync (`a_sync_is_recorded_...`), `refs/tags/` not tried
for a short name (`names_and_listings_...`), the first backoff doubled (`the_waits_...`),
the unfetched note logged every time (`the_indexer_logs_...`), a clone not reported
(`a_sync_clones_...`), a failing repository polled (`a_failing_repository_...`), names
that are not UTF-8 left out of the counts (`_3`), and a first server not stopped by a
second start (`servers_of_both_builds_...`). And in `source.rt`: a session and a `sync`
that read `exograph.toml` again and take it when it parses (each caught by its
own `..._handed` test); an `open` that refuses when the file names other repositories, and
a session that keeps its first call's config (`a_session_runs_on_the_config_...`).

Planted for following the config (issue #329), each failed the test named. In the
indexer: a removal not noted, a changed list left to the poll, a lost lease that keeps
its failures (`the_indexer_follows_...`, `the_indexer_syncs_...`), a lease confirmed
without a look at the file (`the_indexer_follows_...` and `a_server_follows_...`), a
second look that decides nothing (`a_tick_takes_...`), a poll whose failed pass owes
nothing (`a_poll_pass_that_fails_...`), and no longest poll (`the_waits_...`). In
`sync.rt`: a file, and a directory, of a deleted tree that goes without the lease
being asked (`a_pass_that_loses_...`), a temporary file taken for nobody's and any
middle taken for a process id (`the_files_of_an_index_...`,
`the_index_of_an_unlisted_...`), an index that could not be deleted left out of the
report (`a_sync_reports_...`), the repository looked up before the lease, and the
refusal in other words (`the_lease_excludes_...`). Of the `source` line: a record that
is never of another URL (`the_indexer_follows_...`, `status_answers_...` and the two
tests of the line), a sync that keeps what the record held of the other URL and a
fetch checked when the sync ended (`a_sync_of_another_url_...`), a poll that does not
write the mark when it asked, or when it failed, and one that asks the remote of a
moved repository (`a_poll_of_a_record_...`), and a mark in capitals read
(`remote_files_decode_...`, `status_answers_...`). In the views: an unlisted
repository that stays open or is not closed, a state file that cannot be read taken
for the view's own, a view that is never asked whether it is current
(`a_view_that_outlived_...`), and a view kept under the same stamp whatever its heads
(`a_view_is_opened_anew_...`). In `status`: every error noted (`status_answers_...`),
and the reason not handed on or not shown (that test and `a_stdio_session_...`).
Planted after the second review, each failed the test named: a writer that keeps a
record without a mark (`a_writer_keeps_...` and `a_poll_of_a_record_...`), a poll
that keeps the record as it reads it again, after the remote answered
(`a_writer_keeps_...`) and after it failed (both), a moved repository shown without
its failure (`status_answers_...`), a deletion in the order of the listing
(`a_pass_that_loses_...`), and an index of another limit kept when no tracked ref is
left (`an_index_of_another_limit_...`). In `exo_cli_rt`: a server that keeps no
starting text (`differential_two_reads_...`) and HTTP sessions that do not follow
(`an_open_http_session_...`). The first seven were planted in the twin as well, and
each failed the twin's own test of it (`a_writer_keeps_...`,
`a_moved_repository_still_says_since_when_it_fails`,
`a_pass_that_loses_the_lease_deletes_nothing_more`,
`an_index_of_another_limit_...`, `a_server_knows_the_text_it_started_from`).
One plant changed no answer: `tracked_ref_reaching` that asks a view only after the
lookup, not before, says the same, because the first question only spares reading
files that may be gone. And the second question guards an interleaving no test makes.

## Open

- **Not proved: that the executor's answer is correct.** The executor of the three
  stages is the twin's IO layer, so the answers to calls past validation are only
  tested, through the twin. The root of those tests has unfetched repositories, so the
  answers come mostly from the twin's handling of a repository with no index. The
  native tools' answers are compared with the twin's on synced roots, in each tool's
  tests.
- **The executor is the only code of the stages that may do IO, panic or loop.** An
  impl that reads the index marks its method `#[unconfined]` and `#[partial]`.
  Whenever `run` returns, its text is bounded. `source.rt`, `tools.rt`, the tool modules
  under `tools/`, `shared/` and `indexing/` are the other code that does IO. It is
  tested against the twin, not proved.
- **The search plan has no functional contract.** It is compared with the twin only
  on the 198 corpus calls that the twin answers, because the twin's `Plan` is
  private.
- **Left to the executor, as in the twin's call order:**
  - checks that need a regex engine, an anchor or vault parser, or a date
    classifier: the validity of a `regex` query, the parse of an anchor string, and
    the parse of the dates `since`, `until` and `as_of`, which requests carry as text;
  - argument checks that the twin makes only after reading the config or the index,
    or that need a regex engine. The corpus reaches these argument refusals of the
    executor:
    - a cursor, checked against the heads;
    - `symbol` outline's path (glob or directory), checked after the config expands
      `repo`;
    - `map`'s `ref` without one repository, checked after the config parses `node`;
    - a query's regex, which `exo_search` compiles.

    Moving one of these into `handle` would change which error wins when a call has
    two faults.
  - every check that needs the index.

  The twin's query rules come from `exo_text`'s `Pattern::expressions`, applied
  before anything is opened. They are pure, so `handle` applies them in the same
  order, for `search` and for `history` op pickaxe:
  1. at most 4,096 bytes;
  2. in `words` mode, at most 64 different words, folded to lower case unless the
     search is case-sensitive;
  3. not empty.

  Word breaks and case folding use Rattle std's `char::is_whitespace` and
  `str::to_lowercase`. The tests compare them with Rust's at the characters
  listed under `the_word_rules_agree_with_exo_text_at_their_bounds`. Agreement on
  every other character depends on Rattle's Unicode tables. It is not proved here,
  and it is tested only where a verdict depends on it.

  `handle` compiles no regex: the executor does, after the checks it makes first. So do
  the native tools, through `exo_regex_rt`.
- **`to_text` difference from the twin.** If a body is still over the cap after its
  message and field are cut, `to_text` returns a fixed `internal` error. Only a code
  of about 256 KiB could cause that, and every code is a constant. The twin would
  return the oversized body.
- **No functional contracts** for:
  - the schema walk against the JSON Schema semantics;
  - the rules;
  - the plan;
  - the base64url round trip, which is a test.

  These have totality proofs plus the differential tests.

## Library gaps

Found while writing the crate, by searching Rattle's guide, `errors.md` and the std
sources for each failing goal:

- A trait method cannot be `#[partial]` unless it is `final`. The `Executor` method has
  no annotation, and each impl that does IO marks its own method `#[unconfined]` and
  `#[partial]`.
- The trait method `Executor::execute` has no effect annotation, and an impl may still
  mark its method `#[unconfined] #[partial]`. The checker then proves `run` against
  the signature, and the effect shows up only at the unconfined call site. This crate
  relies on that, as stated under Proved.
- `for (k, v) in map.iter()` over an `exo_json_rt::Map` leaves a `loop-key-finite`
  goal (`MapIter`'s `remaining.at_most`). An index loop over `Map::entry(i)` does
  not, so the conversions use that.
- A hand-written loop over `char::escape_debug` leaves a `loop-c-finite` goal.
  `format!("{:?}", s)` passes, so the `symbol` kind message uses it.
- `while` loops need a hand-written invariant and measure. Every loop here is a `for`
  over a range or an iterator, with runtime guards, `get` in place of indexing, and
  saturating arithmetic. Sorting uses std's `sort_unstable`, and pages use
  `Vec::split_off` and `truncate`, whose take/drop contracts prove `page`.
- This crate has its own arena, printer and escaper, and hand matchers for the
  contract's 11 patterns. They were written when `exo_json` and `exo_regex` were
  Rust-dialect only. Moving stages 1 and 3 onto `exo_json_rt` values and
  `exo_regex_rt` is possible now, but it is not done here: this change moves only the
  dependencies at the crate's edges.

## G3a: history

`history` (the twin's `history.rs`) runs natively. `tools/history.rt` (Rust dialect)
only builds `run::Env` from `Ctx`: the root, the native config and the session's views.
The rest is native, in `tools/history/`:

- `request.rt`: the call read once (`Request`), its refusals in the twin's order, and
  the pickaxe pattern (`Lines`: `exo_history_rt`'s `Needles`, or `exo_search_rt`'s
  `Matcher` line by line).
- `place.rt`: a repository's range (`Plan`), what a cursor of `log` and `pickaxe` holds
  (`Place`, read from and written to the cursor's state), and where a scan that was cut
  goes on (`started_at`, `after_cut`).
- `groups.rt`: the groups of `activity`, summed over the repositories. The twin keeps a
  `BTreeMap` of sets; here the tallies are sorted by key and equal neighbours summed.
- `json.rt`: the JSON of commits, spans and groups.
- `run.rt`: the order of the twin's `history::run`: the plans, the queries of
  `exo_history_rt` over each, the page and the cursor, up to three times when an
  indexed head moves meanwhile.

**Proved.** Every function that does not read the disk is total: no panic, no loop
without end, no IO. That is everything in `request.rt`, `place.rt`, `groups.rt` and
`json.rt`, and the helpers of `run.rt`. The functions of `run.rt` that read a view are
`#[unconfined]` and `#[partial]`. There are no functional contracts: that the answers
are the twin's is tested, not proved.

**Tests.** `src/tools/history/tests.rt` (13 tests) runs calls through the native dispatch and the
twin's `Tools::run` and compares each answer or error byte for byte, following cursors.
Its root is the shared fixture with two repositories more: `more` (two merges, one of
which takes a parent's tree whole; attribution trailers, git-ai notes and a `.mailmap`;
commits in four months; a commit of 520 files and symbols, past the detail caps of 500;
a file with `*` in its name; a second tracked ref) and `wide` (in the test of the caps, a
commit of 5,010 paths, past the 5,000 one pickaxe scan reads), and with six configured
ones that have no mirror.

- **`a_log_of_a_range_answers_as_the_twin`**, **`a_log_of_an_author_answers_as_the_twin`**,
  **`a_log_of_a_path_or_symbol_answers_as_the_twin`**, **`blame_answers_as_the_twin`**,
  **`activity_answers_as_the_twin`**, **`a_pickaxe_answers_as_the_twin`** and
  **`a_pickaxe_of_a_range_or_an_author_answers_as_the_twin`**: repositories named or
  matched by a glob, refs, `since` and `until` (dates, refs, ids short, long and in
  capitals, ends on the other ref), authors by every member, paths, symbols, lines,
  queries in both modes and every `group_by`. Each call is made as given, `detailed`
  with `limit` 3, and with `limit` 1, for up to four pages. The tests assert that cut
  details, both sources of attribution, signals, spans and groups were among the
  answers. A test is a process with a minute to run, hence the split.
- **`a_root_without_an_index_answers_as_the_twin`** and
  **`a_session_without_a_caller_answers_as_the_twin`**: a root never synced, and a
  synced one without a caller, with no, one and several repositories without an index.
- **`a_call_the_seam_did_not_check_is_refused_as_the_twin_refuses_it`**: arguments the
  seam's validation refuses, handed to the tool all the same.
- **`a_forged_cursor_is_read_as_the_twin_reads_it`**: a real cursor of `log` and
  of `pickaxe` with 25 other states and with other counts, and one of `blame` and of
  `activity`, which keep no state, with other counts.
- **`a_cursor_expires_with_its_head_as_the_twin_expires_it`**: cursors from before a
  head moved, and one of another call.
- **`a_cut_scan_goes_on_as_the_twin_goes_on`**: 5,100 more commits on `main` that
  each change one file: a scan cut inside the range and followed to its end; and `wide`,
  where a scan cannot get past one commit, alone, on every parent, and after another
  repository's commits were served.

Planted, each caught by the test named: a commit's detail given with every span of a
blame (`blame_answers`); an author counted twice in a group (`activity_answers`); a cut
scan called stuck when it is not (`a_cut_scan_goes_on`); `first_parent` left at true for a
log of a path (`a_log_of_a_path_or_symbol`); a regular expression that matches no line
(`a_pickaxe_answers`); a range that ends on the other ref read from the wrong index
(`a_log_of_a_range`); a contributor's tool given as its model (`a_log_of_an_author`); a
float taken for a count in a cursor (`a_forged_cursor`); a wrong number of unnamed
repositories in an error (`a_session_without_a_caller`); one letter of a refusal of `op`
(`a_call_the_seam_did_not_check`).

**Open.**

- The start over when a head moves during a call is not tested: nothing in a test can
  move one between a call's plan and its queries. A blame cut at its limit on work
  (`cut` on a span) is not reached either.

## G2: read

`read` runs natively: `tools/read.rt` (Rust dialect) only builds `run::Env` from `Ctx`,
and the rest is plain Rattle in `tools/read/`, one file per part of the twin's `read.rs`
and `read/diff.rs`:

- `run.rt`: which target a call names, how `ref`, `commit` and `as_of` resolve, then
  `cited_by`, `vaults` and `resolved` on the answer.
- `lines.rt`: the lines of a text, `cut` (the span asked for, cut at `max_lines`, and
  `next`) and `cut_diff` (the same for a diff that stopped at its own limit).
- `code.rt`: a file or a symbol at a commit, its text from git, its symbols from the
  graph of a head at that commit or from parsing the text, `outline`, and the
  observation lines whose anchors point into what was served.
- `commit.rt`: a commit's diff as text, and the commit in full at `detailed`.
- `diff.rt`: the unified diff against the first parent, over `exo_history_rt`'s
  `Repository` trait and `Contents`, with `exo_diff_rt`'s hunks.
- `note.rt`: a note through `exo_notes_gate_rt`'s gate, with the drift of its anchors.

**What is total.** Everything but the functions that read the disk or git, which are
`#[unconfined]` and `#[partial]`: `run`, `Env::gate`, `resolve_point`, `at_anchor`,
`in_repo`, `read_code`, `indexed_symbols`, `file_symbols`, `read_diff` and `read_note`.
`diff_text_limited` is total over any `Repository`, `serve` (the whole answer of a file
read, given the file's text and symbols) is total, and so are the anchor's reading, the
symbol search, `points_into`, `cited_by` and the JSON. Messages are built with `joined`.

The proved build checks memory safety throughout and totality of the functions above. No
function of `read` states a contract of its own, and none needed a hand proof.

**Tests** (`tools/read/tests.rt`). Each call goes through the native dispatch and the
twin's `Tools::run` in one session a side, and the answer or error must print alike.
Every base call is made as given, `detailed`, with `max_lines` 1 and 3, and with four
`lines`; a cut answer is called again with `lines` set to its `next`, up to four calls.
The mirror and the vault are written by the tests.

- **`files_read_as_the_twin_reads_them`**, **`anchors_read_as_the_twin_reads_them`**,
  **`diffs_read_as_the_twin_reads_them`**, **`notes_read_as_the_twin_reads_them`**: the
  four targets on a synced root. The files are binary, not UTF-8 (from the first line
  and from a later one), empty, one blank line, past `max_text_bytes`, a symbolic link, a
  submodule, broken source, source no parser reads, and one whose content is missing
  from the mirror; the commits change modes, types, a missing last newline and all of
  the above, merge, are reached by no tracked ref, or were fetched after the index was
  made. The notes cite the code from three vaults (one the caller may not read), and
  include part of the reference's fixture vault for `superseded` and `write_id`. Each
  test asserts that the outcomes it is there for were among those compared.
- **`reads_without_a_caller_or_an_index_are_the_twins`**: no caller, an agent's chain,
  unknown people, and a root never synced.
- **`calls_the_seam_refuses_are_answered_alike`**: 20 calls the schema or the rules
  refuse, given to both tools anyway.
- **`random_diffs_are_the_twins`**: 160 commits of random edits to three files.
- **`diffs_past_the_caps_are_the_twins`**: a diff of exactly 200,000 lines, alone and
  with a file to come, one past it, 2,000,000 lines of work reached after eleven files,
  513 files and 501 symbols.
- **`files_at_the_size_limit_are_the_twins`**: a file of 64 MiB and one a byte longer.
- The twin's unit cases (`diff_work`'s are `exo_diff_rt`'s), and `dotted` and `octal`
  against `str::replace` and `{:o}`.

Seven planted bugs were each caught, then taken out: an outline that drops a symbol
starting before the span, and `ref` recorded as `as_of`, which reorders `resolved`
(`files_read_...`); hunks six lines apart not joined (`diffs_read_...`,
`random_diffs_...`); a capped diff read to its end by `lines` and called whole, and a
commit's lists not cut at 500 (`diffs_past_the_caps_...`); anchors without drift listed (`notes_read_...`); and a line
that cites a file twice listed twice (`files_read_...`, `anchors_read_...`).

**Open.** The answers have no functional contract: that the text is the file's, that
`loc` names what was served, and that the diff applies are tested against the twin, not
proved. No caller needs them, and this port was held to the twin's behaviour first;
`lines::cut` and `lines::cut_diff`, pure and small, are the ones to state first.

## G5: note_append and status

Group 5 of the tool port: `note_append` (the twin's `note_append.rs`, with its clock,
`localtime.rs`) and `status` (the twin's `status.rs`, with the read side of its mirror
state, `remote.rs`).

- `src/tools/note_append.rt`: `run` reads the request (`read_request`), opens the root
  with the session's `RootState` (`ctx.root_state`), stamps the write with `LocalClock`,
  and calls `exo_write_rt::append`. As in the twin, the write number (`writes + 1`) is
  kept when the write lands, or when an `internal` error came after a log line might
  have been written (`number_is_free` reads each vault's write logs for
  `<session>.<seq>`). The one error rewritten for the caller is `for_the_caller`'s.
  `write_error` takes the message from `exo_write_rt::Error::text` (the same text as
  `Display`), because a `format!` over a `Display` leaves a goal.
  `config.write_config()` fails only for tables `Config::parse` refuses. The twin's
  cannot fail at all; here such an error would be an `internal` one, worded as
  `shared::notes` words it. `run`, `number_is_free` and `number_is_free_in` are IO
  (`#[unconfined]`) and `#[partial]`: `read_dir`, `vaults_on_disk` and `LocalClock`,
  which they call, are not total. The request, the errors and the answer's JSON
  (`result_json`, `author_json`, `read_set_json`, `logs_id`) are total.
  After a write with a `supersedes`, `endorsed` or `contradiction` line, `unresolved`
  reads the notes again and lists the pointers that find no line (issue #663, contract
  row 109), with the notes that hold it from `Gate::holders_of`, whose contract is in
  exo_notes_gate_rt. It is IO as `run` is; what makes the entries (`entries`,
  `places_of`) is total, and both are compared with the twin.
  `exo_write_rt::append` can refuse a note after its log line is written (its first
  directory turns out to be `sources` on a file system that folds names), and the number
  is then given again; so does the twin.
- `src/tools/status.rt`: `run` gets the base object from `exo_cli_rt::status::run`,
  the repositories from `shared::support::expand_repos`, and each repository's state
  file (`shared::store::read_state`) and remote file (`remote::read`). The entries,
  whether a repository is behind, and its largest lag come from `repo_entries`, which
  is total. A repository whose record holds a failure says why and since when on every
  entry, `sync_error` (issue #555, contract row 106): `repo_entries` puts
  `remote::sync_error` there, whatever the verbosity, with the texts the root is known
  by (`exo_cli_rt::tools::root_texts`, looked up by `run` when the first failure is
  shown) taken out of the message. The vault block is the session's notes (`ctx.notes.refresh` and
  `snapshot`), the caller's gate (`ctx.gate`), its counts, and the drift of its
  anchors (`shared::drift::drifted` over `ctx.drift_engine()`).

**Open:** no function of the two modules has a functional contract. `repo_entries`,
`read_request`, `write_error`, `for_the_caller`, `logs_id` and the answer's JSON are
proved total, and what they return is tested against the twin, not proved. So are
`remote::shown_message` and `remote::sync_error`: that a shown message has at most 500
characters and no control character is tested, over the twin's texts, and not stated
as a contract.

The twin's clock and remote file came first, as their own modules:

- `src/tools/note_append/localtime.rt`: the server's local date for a line's stamp.
  TZif (versions 1 to 4) and the POSIX TZ rule of its footer, the zone lookup (`TZ`,
  `$TZDIR`, the zoneinfo directories, `/etc/localtime`) and `LocalClock`, which
  implements `exo_write_rt::Clock`. All of it is total except what reads files, the
  environment or the clock (`read_zone_file`, `zone_of`, `env_text`, `local_offset`,
  the two `LocalClock` methods), which are `#[unconfined]` and `#[partial]`. The
  twin's arithmetic is plain; here it saturates. The twin saturates too where an
  instant near the ends of `i64` reaches them (`Posix::offset_at`), and its other
  values stay far from the ends (an instant's day count is under 2^47), so the values
  are the same. The twin's `while` loops are `for` loops over a range: the week step
  of `rule_day` runs `w + 1` guarded rounds (the twin takes at most `w` steps), a name
  or a number stops at the end of its text, and the bytes of a TZif footer are scanned
  once. One difference that cannot be seen: the twin reserves `typecnt` offsets before
  reading one, so a damaged count near `u32::MAX` asks for about 32 GiB; here the
  reservation is capped at 256 (`capped`, `MAX_TYPES_RESERVED`), as the twin caps
  transitions at 4096.
- `src/tools/status/remote.rt`: what `status` reads of `<index>/repos/<id>/remote`,
  namely `RemoteState`, `decode`, `read`, `lag_seconds` and `seconds_since`, plus
  `encode`, and what it says of a failure the record holds: `shown_message` (the
  message without the root's place, cut at `SYNC_ERROR_MAX_CHARS`, a space for a
  control character) and `sync_error` (the member). Only `read` is IO. The writers (`record_sync`, `poll`) belong to the
  indexer and are in `indexing/remote.rt`; they write a failure's message with
  `<root>` for the root's directory (`placeless`, `forget_place`), since the record
  outlives a move of the root and `shown_message` knows only the texts of its own
  day. The path is the twin's
  `store::repo_dir(root, id).join("remote")`, written out here.

Differential tests (`src/tools/note_append/differential.rt`,
`src/tools/status/differential.rt`) compare these with the twin's
`exo_tools::localtime` and `exo_tools::remote`:

- about 6,500 TZ rules (real ones, the twin's refusals, one-character changes, cuts
  and random text) by `Debug` text, and the offset of every one that parses at about
  13,000 instants (the ends of `i64`; 00:00, 00:00:01, 01:00, 01:59:59, 02:00, 03:00
  UTC and the second before each midnight, on the 1st, 7th, 8th, 14th, 15th, 21st,
  22nd, 25th and 28th to 31st of every month of 11 years from 1600 to 2400; random
  times), and at the second each of its daylight-saving periods starts and ends in
  those years and the seconds either side;
- about 2,000 TZif files: made ones of every version with random transitions (one in
  ten with up to 300, in or out of order), types and footers, every cut of four files,
  damaged bytes, a footer that is not UTF-8 or not closed, and counts that run far
  past the end of the file. Offsets are compared at every transition and next to it,
  and at the changes of the footer's rule;
- `zone_of` over about 40 `TZ` values (names, paths, rules, `..`, files of exactly the
  size limit and one byte over it, junk, and `"\0"`, which is what `env_text` gives
  for a value that is not UTF-8) and four `TZDIR` values. Real `zic` output (the
  system's zoneinfo) is compared only where the host has tzdata. `local_offset` and
  `LocalClock`'s date are compared only under the test machine's own `TZ`: Rattle's
  std has no `env::set_var`, so the tests cannot change it, and `env_text`'s non-UTF-8
  branch is not run. On the build host (`TZ` unset, `/etc/localtime` UTC) that
  comparison is 0 against 0, so it would not catch `local_offset` passing the wrong
  variable to `zone_of`; the lookup itself is what the `zone_of` comparison covers. A
  huge type count is checked on the native side only (the file is refused, and
  `capped` gives 256), since the twin reserves that many offsets before it reads one;
- remote files: the twin's good and refused files, signs and zeros in the numbers,
  every cut of each file, and 200 damaged copies of each (each `decode` printed back
  by its own crate's `encode`); `encode` round trips; `lag_seconds` and
  `seconds_since` at the ends of `i64`; and `read` of files the twin's `write` put on
  disk, each holding a state of its own, under good and bad repository ids.

A bug planted in each module (a daylight-saving start one second late; an empty ref
name let through) failed three of these tests.

The tools themselves are compared end to end, through the native seam
(`exo_cli_rt::ToolSource`) and the twin's `Tools::run`:

- `src/tools/status/answers.rt`: `status` on a root whose state and remote files the
  twin's indexer functions wrote (`store::write_state`, `remote::write`). The root has a
  repository never indexed, one behind its remote, one whose fetch failed, one at its
  remote with a ref never checked and skipped commits, one seen elsewhere with no time
  it moved, and configured refs not indexed. The one whose fetch failed has
  `sync_error` on its entry in every answer that lists it, at `concise` and at
  `detailed`, also while its record is of another URL, and no other entry has one; a
  record whose message names the root, holds a tab and is 600 characters too long is
  shown as `<root>`, a space and 500 characters by both, on an indexed entry and on
  the entry of a ref that is not indexed; and `shown_message` and `sync_error` are
  compared with the twin's text by text. Planted one at a time, each failed it: the
  member under another name on the entry of a ref that is not indexed (which
  `a_stdio_session_follows_the_config_as_the_twins_does` caught as well), and a
  message cut one character late.
  `status_of_a_failing_repository_is_the_twins_on_every_entry_and_at_the_cap`, on a
  root of its own, gives the repository with two indexed heads a failure and a third
  ref that is not indexed: all three entries have the member in every answer that
  lists the repository, at both verbosities. Then 400 refs that are not indexed, of a
  repository whose record holds a message as long as is shown, fill the answer past
  the cap: as a session serves it (`exo_cli_rt::tools::served`; the twin's
  `Tools::run` cuts by itself) both give the same text, in which the `repos` list
  lost entries from its end, every entry that stays has the member whole, and one
  entry more would not have fit. Its vault has two notes with lines that are
  defects and five `code://` anchors, of which one is unchanged at the head of a mirror
  the test writes object by object; an oversize note, unreadable ones, and author
  records that are not records. Each count of the vault block is thus a number no other
  count has, and the test expects the block whole. Eleven argument sets (patterns,
  `detailed`, unknown repositories) are run under no caller and three callers. Each
  answer is compared with the twin's just before and just after it, because a lag counts
  seconds, and again when two seconds turned. The test checks that the detailed members
  were reached. The round is run twice: first with no stored notes index, then with the
  index and its stamp written (the native codec over the loaded notes). Both sides are
  checked to read that index (`from_disk`), and the second round must give the same
  vault blocks as the first. The agent's calls come from a client that names itself.
- `src/tools/note_append/answers.rt`: one session of calls on two copies of a root, one
  for each side, each with an expected outcome (an error code, an answer, or the write's
  number). It covers a stale checksum, a missing note with and without a checksum, three
  `invalid_line` cases (a bad date, a line break, an empty effective range), a source
  that names no note, writes refused for another person's vault and for a vault that
  does not exist, and a path that leaves the vault. Then a `read`, which the writes
  cite, and writes: with relations, at `detailed`, an append to a written note (each
  side cites its own last checksum), and one to a second vault (`org`). Three `internal`
  failures follow. In the first, the session's log is made a directory, so the log line
  cannot be appended and the number is kept (5; the next write is 6). In the second, a
  note is made unreadable, which is found before the log is written, so the number is
  freed (the next write is 7), though a stray file lies among the log's months. The
  third is the same failure with a line for write 8 put in the session's log in `org`,
  so the number is kept (the next write is 9). A refusal comes between the last two. Two
  writes are by a person's agent under a client that names itself, one naming
  its model, so the author has owners, a harness, a model and the trust of each. Then
  come corrections that point at no line: written without the vault of the line they
  replace, with a wrong id, a wrong note, a cut id or no pointer, beside ones that find
  their line, and one at a line that only another person's vault holds. An
  error is compared whole, with each side's root and the log's random name masked. Any
  other answer is compared whole with only the session's id masked: line ids and
  checksums are digests of text both sides share. At the end every file under the two
  `vaults/` is compared (notes, author records, write logs), with the session's id and
  the times of the log lines masked. Each time must lie within the test, and each log in
  the month the test began in; the test does not start in the last 30 seconds of a
  quarter of an hour, so no day ends while it runs, as long as it takes less than that.
  Both tests make files unreadable by their mode, so they fail when run as root. The
  same file compares `read_request` over 23 argument shapes, `write_error` over every
  error, `read_set_json`, and the twin's own cases of `for_the_caller` and `logs_id`.

The tests that already ran each tool through the native seam (`src/differential.rt`)
now reach the native `status` too, and the session test there reaches the native
`note_append`. A bug planted in each body (the skipped-commits member printed when
zero; an `invalid_line` error's `reason` member renamed) failed three tests. Three
more in `note_append` (a failed write that always keeps its number, a free number looked
for in every vault but `org`, a written line answered with the note's checksum as its
id) and two in `status` (every anchor counted as drifted, the client left out) failed
the test of their own tool.

## G4a: map

`map` (the twin's `map.rs` and `map/`) is native: `src/tools/map.rt` builds `run::Env`
from `Ctx`. In `src/tools/map/`:

- `node.rt`: what `node` names (`Node::parse`), the repositories below a node, the
  children of the root and of a group.
- `head.rt`: the lists of one loaded head: `children`, `languages`, `manifests`,
  `routes`, `top_modules`, `churn` and `owners` as JSON, and the totals.
- `entry.rt`: `entry_points`, and what a `package.json` names.
- `owners.rt`: which `CODEOWNERS` rules can apply at or below a directory.
- `budget.rt`: the whole answer and its cut to `budget_tokens`.
- `run.rt`: the order of a call, the repositories, the notes through the gate.

What opens a repository, its history or the vaults, or reads a `package.json`, is
`#[unconfined]` and `#[partial]`: `run.rt`'s `run`, `notes_of`, `add_repository`,
`above_repositories`, `churn_and_owners` and `in_repository`, `entry.rt`'s
`entry_points`, and `map.rt`'s `run`. Everything else is total and does no IO.
There are no functional contracts: the lists, the reach of a `CODEOWNERS` rule and the
cut being the largest that fits are tested against the twin, not proved.

Written differently from the twin, with the same answers:

- The twin gathers children, languages and entry points in `BTreeMap`s and a
  `BTreeSet`. Ported that way, those functions did not check as total, so these are
  `Vec`s. Children are sorted by
  name and then place, and equal neighbours added up, so the first of equals decides a
  child's kind as in the twin. Entry points are sorted and repeats left out. Languages
  (at most 11) are added up by a linear search and then sorted.
- `routes` are sorted by `local_id` and then place, for the twin's stable sort.
- `owners::segment_match` keeps, for each byte of the text, which starts of the pattern
  match so far. The twin goes back to the last `*`. The relation is the same, without
  a loop that needs a measure.
- The searches (`largest_fitting`, `has_file`) and the cut inside a character
  (`shown`) are `for` loops over a fixed number of rounds: 64 halvings of a `usize`,
  and 4 bytes back, since no character is longer.

### Tests

`src/tools/map/tests.rt`, on a root of its own: four mirrors (`app` with a second
tracked ref, `app/plugin` whose id continues `app`'s, `beta/lib` and the one-segment
`solo`), three configured repositories without one, and notes in three vaults. `app` has
entry points of every kind, manifests, routes from five kinds of file (JavaScript,
Rust, Python, `.proto` and OpenAPI), 24 `CODEOWNERS` lines, 400 files in one directory,
25 files that others depend on (`top_modules` lists 20), three languages of equal size,
one content at two paths, and names that sort differently as names and as paths. The
config lists the repositories out of id order.

- **`map_answers_as_the_twin_on_a_synced_root`.** 72 nodes (the root, groups,
  repositories, directories, files, what is none of these, and texts an error cuts at
  200 bytes) by 5 refs, both verbosities and 6 budgets, through the native dispatch and
  through the twin's `Tools::run`: answers and errors must print alike. The test also
  asserts that each list was reached and not empty, that budgets cut children and
  detail, and that the churn window holds a commit on its first second and not the one
  before. Then budgets and members the seam refuses, given to the tool directly, and
  two other callers. `map` has no cursor, so there are no pages to follow.
- **`map_answers_as_the_twin_without_a_caller_or_an_index`.** The corpus on a root never
  synced, and a third of it (no budget, and the largest) on a synced root with no caller.
- **`map_fails_as_the_twin_on_a_damaged_repository`.** One after the other: the content of
  a `package.json` gone, which then names no entry point (one over 16 MiB takes the same
  way and is not tested); a history gone; the graphs gone; a mirror that is no
  repository: `brief` above a broken repository
  counts nothing for it, `detailed` fails with its error, the first by id. That an error
  of the notes comes before the repositories' above them, and after a repository's own
  inside it, is the twin's order but not tested: loading the notes counts what it cannot
  read and goes on, and no files were found that make it fail.
- **`a_segment_matches_as_the_twin_matches_it`.** `segment_match` against a copy of the
  twin's (private to it) on every pattern over `a b * ?` and every text over `a b *` of
  up to 5 bytes.
- **`the_cut_is_the_largest_that_fits`**, and the twin's unit tests of `map` and `map/`.

## G3b: symbol

`tools/symbol.rt` (Rust dialect) only builds `run::Env` from `Ctx`: the root, the native
config and the session's views. The rest is native, in `tools/symbol/`, one file per part
of the twin's `symbol.rs`:

- `request.rt`: the call read once (`Request`), its `op` and `kind` checks, and the one
  file an outline reads (`one_file`).
- `rows.rt`: what one repository's graph gives, over `exo_graph_rt`'s queries: the
  definitions a name means under `kind` and `path` (`find`), the edges of a walk, the
  refusal of a name with more definitions than a walk starts from, the JSON of symbols
  and edges, and the lines of a file. It takes the graph and does no IO.
- `run.rt`: the order of the twin's `run`, `by_name` and `outline`: the repositories, the
  cursor's offset, the merge by depth, the page, the second look at the repositories
  on the page for `detailed`, and the envelope. A call whose index moved under it
  starts over, three times at most.

Total and confined: all of `request.rt` and `rows.rt`, and in `run.rt` the merge, the
page, the comparison of the two looks and the envelope. `#[unconfined]` and `#[partial]`:
`run`, `by_name`, `outline`, `revisit`, `view_items` and `detail_items`, which open a
repository, load a head's index or read a file from the mirror.

The twin's stable sort of the merge is std's stable `sort_by` here too, and the page is
the crate's own `page::page`, whose contract says it is `take limit (drop offset items)`.
There are no other functional contracts: that the answers are the twin's is tested, not
proved.

The tests (`src/tools/symbol/tests.rt`) are the twin's five unit tests and four
differential ones, which run each call through the native dispatch (`tools::run`, so the
sort, the cut and the read set too) and through the twin's `Tools::run`, and compare the
answers, cursors included, or the errors byte for byte. Arguments go through the twin's
validation first; those it refuses are given to both tools as they are, so the tool's
own checks are compared too. The root is written by the test: `core` (Rust with a chain
of calls six deep, a recursive function, a trait and its impl, a module, a macro and
`\r\n` lines; Python; TypeScript; a C header and its source; a branch `feature`),
`alpha` (names `core` has too), `wide` (1,025 Python classes) and `absent`, which has no
mirror.

- **`symbol_answers_as_the_twin_on_a_synced_root`.** About 7,400 comparisons: 30 names
  (qualified, ambiguous between repositories, unknown, empty) under each of four ops
  with 25 filters (`path`, `kind`, `repo`, `ref`, alone and together), and with `depth`,
  `limit` and `verbosity` varied; a `path` whose match comes after more definitions than
  the limit asks for; outlines of 26 paths under 15 selections; 32 calls most of which
  the schema refuses or whose names and paths hold characters a message escapes; and
  cursors that are damaged or belong to another call. Cursors are followed for up to
  four pages (two or three for the refused calls and the damaged cursors). The test
  asserts that every op answered with items, and that the optional members, all three
  resolvers, an edge five calls deep and the refusals it lists were among the answers
  compared.
- **`symbol_answers_as_the_twin_at_its_caps`.** Pages of 200, a walk from 1,024
  definitions, the refusal at 1,025, `depth` 5, and detailed pages of 3,000-character
  lines, which the answer's cut shortens (asserted, as `"cut":true`).
- **`symbol_answers_as_the_twin_without_a_caller_or_an_index`.** A root never synced, then
  the same root synced, with no caller.
- **`symbol_follows_an_index_that_moves_as_the_twin`.** One session before and after a
  commit and a second `sync`: a cursor of the old head has expired, and the new head
  answers. Then a file's text is gone from the mirror, and its edges come without
  `text`. Then the graphs are cut short: the open session still answers from memory
  and a new one says the index cannot be read.

Planted in `tools/symbol/`, each failed the differential tests: the merge not sorted by
depth; the refusal of a broad name one definition early; a `\r` left on a line's text; an
edge of tier 2 counted as exact; a glob in `repo` taken as naming a repository outright; a
name defined only outside the filters called unknown; the detailed page's reach one item
short; an outline's cursor without its head; and the limit applied before `path`, which
no call caught until the corpus had `price` under `tools/**`.

Not reached by a test: a call that starts over because the index moved while it ran
(the three attempts, and `detailed_page` finding another list). `exhaustive` is always
false on a real graph, on both sides, since it takes an edge of tier 1 and the linker
gives tiers 2 to 4.

## G4b: links

`links` runs natively. `src/tools/links.rt` (Rust dialect) only builds `run::Env` from
`Ctx`; the rest is plain Rattle in `src/tools/links/`, one file per part of the twin's
`links.rs`.

- `request.rt`: the call read once (`Request`), with the twin's checks, order and
  messages. The twin's set of kind names is a struct of six flags.
- `walk.rt`: the walk (`depth` hops, breadth first), what tells two edges apart
  (`Identity`), and the answer's order (`SortKey`, whose last keys are the `Debug` text
  of the reference's `LinkEnd` and the anchor as written). The edges at a note or at code come from
  `exo_notes_gate_rt::links`, one subject and one hop at a time, through the gate.
- `repos.rt`: the edges between repositories (`exo_code_rt::derive_xedges`, kept in the
  session's `Views` until a default head moves), and the consumer's line that states
  one, read from its mirror.
- `run.rt`: the order of the twin's `links::run`, the heads and the vault digest a
  cursor is bound to, the groups, the page and the JSON.

Outside the tests everything is total but what reads the disk, git or the drift engine,
which is `#[unconfined]` and `#[partial]`: `links::run`, `run::run`,
`run::indexed_heads`, `run::groups_by_drift`, `run::edges_json`, `walk::run`,
`walk::vault_edges`, `repos::repository_edges`, `SourceReader::line` and
`repos::read_file`. What an edge adds to the walk, the sorts, the groups, the digest and
the JSON are total.

Text is bytes, as the gate gives it; bytes sort as the twin's strings do. The digest
takes a note's checksum from its location (`sha256:` and hex), since the gate shows no
row; the digest is of the same bytes as the twin's.

### Tests

`src/tools/links/tests.rt` runs each call through the native dispatch (`tools::run`) and
the twin's `Tools::run`; the answers or errors, each printed by its own JSON crate, must
be the same text, every call of the corpus is followed to its last page on both sides,
and the two sessions' read sets must be equal at the end. That the native tool ran is
seen in its session, which holds the derived edges. The root has four configured
repositories, one without a mirror, whose manifests, routes and protos name each other
in a circle, and notes in four vaults, one closed to the caller. The notes hold anchors
of every drift state and basis with whole, abbreviated and unknown commits, several on
one line; relations, wiki links and pointers to lines; and two writes, one by an agent
in `org`, whose read-sets name a note deleted since and a private one. A file's path and
a note's title have quotes and `é`, for the `Debug` text.

- **`links_of_code_answer_as_the_twin`** and **`links_of_notes_answer_as_the_twin`**.
  Every subject (each repository, files, directories, symbols; each note by path, by
  title and by each of its lines, an ambiguous title, a closed note, none) with 13
  shapes of `direction`, `kind`, `depth`, `group_by`, `limit` and `verbosity`, and code
  with 9 more that name the repository kinds. The tests assert that every kind of edge,
  every drift state and basis, every resolver and hops 3 and 4 were among the answers.
- **`links_answer_other_callers_as_the_twin`**. A caller who reads other vaults (and
  not that a write in `org` read a private note), one the organisation does not know, and
  none.
- **`links_answer_without_an_index_as_the_twin`**. A root never synced; a mirror that
  goes away before and after the session derived the edges; an index without its graph.
- **`a_session_of_links_follows_the_root_as_the_twin`**. Cursors and derived edges over
  a changed note, a changed closed note (which expires nothing) and a head that moved;
  a cursor of another call.
- **`links_of_a_broken_mirror_fail_as_the_twin`**. A file that states an edge gone from
  its mirror, which fails only the page that shows its line, and a mirror that is no
  repository: errors, where a missing one is passed over, and a bad cursor is told first.
- **`links_refuse_as_the_twin`**. Arguments the schema would refuse, given to the tool
  as they are, its own refusals, cut cursors, and cursors past the end.
- **`links_at_the_caps_answer_as_the_twin`**. A note of 460 edges in pages of 200, a
  detailed page cut to the contract's size, and a text limit at and one byte under the
  size of a file that states an edge.

The twin's unit tests of `links.rs` are ported beside them, with one of `line_at`.

Planted, one at a time, and caught: the tool handed back to the twin; lines of a visited
note passed over always; the sort without the far end's `Debug` text; the identity
without the anchor; the call ended by a note that a later hop meets and that is not
there; an anchor's commit left abbreviated; a path that only starts like a file's taken
as above it; a changed byte in the vault digest; a line's `\r` kept; the derived edges
never derived again. Two changes no test can catch, since what they skip only finds
edges already reported: a line of a visited note expanded, and the subject's own place
expanded again.

### Open

- Nothing under `src/tools/links/` has a functional contract: outside the tests it is
  total where it does no IO, and tested against the twin.
- That an edge keeps the checksum its note was read at when it is told from another
  (two entries of one read-set for one note, at two checksums) is not tested.
