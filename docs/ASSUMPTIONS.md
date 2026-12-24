# Assumptions made while the owner was away

Each entry is a place where the contract or KICKOFF.md did not settle a question and the
build needed an answer. Every one is a guess to review, not a decision. The contract files
were not changed.

Note of 2026-12-11: the entries describe a root as it was when they were written: one
principal and one vault (config `schema = 1`), sessions started with `--agent <name>`,
and the tool file `docs/contract/tools-v1.json`. That schema and that file were withdrawn
before the first release (`docs/decisions/2026-12-11-schema-1-withdrawn.md`), and the entries
are left as written. Where one names `tools-v1.json`, the file is now
`docs/contract/tools-v2.json`. What one says of the vault was written of that one vault;
a root now keeps one vault per scope under `<root>/vaults/` (contract 7.2). An entry
that the withdrawal makes wrong about what the binary does carries a line dated
2026-12-11.

## Error code for failures inside the server

- Where: `src/error.rs`, `Error::code`
- Question: Contract 3.3 lists eight error codes, all about the caller's request. What code does a disk, SQLite, git or config failure report?
- Guess made: `internal`, with the same `{ "error": { "code", "message" } }` body.
- Why: A ninth code keeps the eight contract codes meaning what the table says.
- How to change it: Edit `Error::code`; if the contract should name the code, add it to section 3.3 by decision note.
- Settled 2026-12-05: `internal` is in contract 3.3 (`docs/decisions/2026-12-05-contract-v2-frozen.md`).

## Repository id of a local path or `file://` URL

- Where: `src/store/config.rs`, `repo_id_from_url`
- Question: The id is "host and path of the clone URL". A local path has no host.
- Guess made: `localhost/<path>`, with `.` and `..` segments dropped. The host of every other URL is lowercased; user, password and port are dropped; a trailing `.git` or `/` is dropped.
- Why: It keeps the host-and-path shape. The contract already offers the `id` key for local fixtures, and tests use it.
- How to change it: `repo_id_from_url`, and its table of cases in the tests below it.

## A repository id's slashes become directories

- Where: `src/store/mod.rs`, `Root::mirror_path` and `Root::shard_path`
- Question: The layout shows `mirrors/<repository id>.git/` and `shards/<repository id>-v1.sqlite`, and ids contain `/`.
- Guess made: Nested directories: `mirrors/github.com/acme/payments.git`, `index/shards/github.com/acme/payments-v1.sqlite`.
- Why: It is the literal reading, and it needs no escaping rule. `validate_repo_id` rejects ids that could leave the directory.
- How to change it: Those two functions; nothing else builds these paths.

## Unknown keys in `exograph.toml` are errors

- Where: `src/store/config.rs`, the `Raw*` structs (`deny_unknown_fields`)
- Question: Should a key the binary does not know be ignored?
- Guess made: No. The config fails to load and the message names the key.
- Why: Contract rule 5, nothing is dropped silently. A misspelt `max_text_bytes` should not quietly fall back to the default.
- How to change it: Remove `deny_unknown_fields` from the struct concerned.

## Agent names may hold uppercase letters after the first character

- Where: `src/store/config.rs`, `is_agent_name`
- Question: Contract 4.2 says a name is a "lowercase letter or digit, then letters, digits or `-`". Are the later letters lowercase only?
- Guess made: Any ASCII letter is accepted after the first character.
- Why: The literal reading of the grammar line.
- How to change it: `is_agent_name`.

## Extra `meta` rows, and what `parser_set` holds

- Where: `src/store/db.rs` (`META_*` constants), `src/store/indexer.rs` (`shard_parser_set`, `catalog_parser_set`)
- Question: The shard's `meta` comment names four keys. Where do the tracked-ref order and the skip counts live, and how does a shard know it was built by older history rules?
- Guess made: The shard also gets `tracked_refs` (full ref names in config order, one per line), `skipped_binary`, `skipped_oversize`, `skipped_not_utf8` and `skipped_paths`. `parser_set` holds the syntax and the history rule versions together (`syntax=...;history=...`). The catalog gets `schema` and a `parser_set` that also names the vault reader. A file whose `parser_set` or `text_index` differs from the binary's is deleted and rebuilt.
- Why: `meta` is a key and value table of "settings of this file", so new keys change no table shape. One rebuild trigger per file covers every module whose rules shape its rows.
- How to change it: The constants in `db.rs` and the two functions in `indexer.rs`. A separate key per module would need a contract note.

## A file content leaves the shard with its last tree, and the skip counts follow

- Where: `src/store/indexer.rs`, `sync_repo` and `sweep_blobs`
- Question: `status` reports `skipped { binary, oversize, not_utf8 }`, but `blob` has no column for the reason. Are `blob` rows that no tracked tree points at any more deleted?
- Guess made: Yes (changed in the verification pass; the first guess kept them for good). At the end of a sync that changed any tree, every `blob` row no `tree` row points at is deleted with its `blob_text`, `sym`, `ref`, `dep` and `api` rows. The three skip counts live in `meta`; they grow as contents are indexed and shrink as contents are swept, the reason being worked out again from the size or from the content in the mirror. `skipped_paths` is the number of files at the default ref's head left out for their path: not UTF-8, or in a malformed tree (a bad name or a path listed twice). It is rewritten on each sync.
- Why: Contract rule 2 says every index row is a function of truth at the indexed heads. Contents left over from earlier pushes made an old shard differ from a rebuilt one: other `blob` rows, other ranking statistics in `blob_text`, and old trees searchable in one and not the other. The contract declares `blob_text` with `contentless_delete=1`, which is what makes the delete possible. A content that comes back is parsed again.
- How to change it: Remove the `sweep_blobs` call in `sync_repo`. The test `delete_and_rebuild_gives_the_same_rows` then fails, because it compares every `blob` and `meta` row.

## Non-UTF-8 paths have no field of their own in `status`

- Where: `src/store/db.rs`, `META_SKIPPED_PATHS`; consumed by the future `status` tool
- Question: Contract section 0 says such paths are "skipped and counted in `status`", but `RepoStatus.skipped` has only `binary`, `oversize` and `not_utf8`.
- Guess made: The count is stored on its own, and the `status` tool is expected to add it to `not_utf8`.
- Why: It is the only field whose name fits.
- How to change it: Whoever writes `status` decides; the stored number does not need to change.
- Status (2026-12-05, stale-entry pass): the `status` tool now exists and does what was expected: `src/mcp/tools/status.rs` adds the stored count to `skipped.not_utf8`. "The future `status` tool" above is out of date; the guess itself stands.

## A file content's facts come from the first path it is seen at

- Where: `src/store/indexer.rs`, `index_new_blobs`; `src/syntax/mod.rs`, `index_blob`; pinned by `tests/syntax.rs`, `a_moved_content_keeps_the_rows_of_its_first_path`
- Question: `blob.lang` and the `sym`, `ref`, `dep` and `api` rows are stored per content, but reading a content needs a path, and one content can sit at several paths. The path decides four things: the language (by extension, by a whole name such as `Gemfile`, or else the `#!` line), the manifest format (by file name, and for requirements files also a `requirements/` directory), the interface reader (`.proto`; `.yaml` and `.yml`; `.json` other than `package.json`), and the scope of a requirements file's dependencies (`dev` when its lowercased name contains `dev`, `test`, `lint` or `doc`).
- Guess made: The smallest path, bytewise, in the tree being indexed when the content is first seen. A content already in `blob` is not read again.
- Why: Deterministic for a rebuild. It can differ from an incremental index only when the same bytes appear, at different times, at two paths that read them differently. For example, a proto moved to `.txt` keeps its `api` rows, `requirements.txt` moved to `requirements-dev.txt` keeps scope `runtime`, and `package.json` moved to `api.json` keeps its npm `dep` rows, which a rebuild would not give. Rebuilding the index gives the rows of the current paths.
- How to change it: Pass every path to `syntax::index_blob`, or move `lang` and the path-read rows to `tree`, which is a contract change. A smaller step: store in `blob` how the path read it, as `rattle/rust/crates/exo_code` does (`path_reading`), and read a known content again when its smallest current path reads it differently. That is a schema version change, and one `blob` row is still shared by every ref of the shard.
- Status (2026-12-21): widened from `lang` to every fact the path decides, and pinned by a test. The behaviour is unchanged. `rattle/rust/crates/exo_code` and its Rattle port no longer differ this way (#291).

## Foreign keys are enforced, and checked at commit

- Where: `src/store/db.rs`, `open_writable` and `begin_write`
- Question: The DDL declares `REFERENCES`, and the bundled SQLite enforces them by default. The pipeline writes `tree` rows before the `head` row they point at.
- Guess made: Enforcement stays on, with `PRAGMA defer_foreign_keys = ON` in every ingest transaction, so a dangling reference fails the commit and not the row.
- Why: It keeps the integrity check and lets the head row be written last, as the contract asks.
- How to change it: `begin_write`.

## SHA-256 repositories are not readable in this build

- Where: `Cargo.toml` (gix features), `src/git/mirror.rs`, `object_format`
- Question: The contract allows 20- or 32-byte object ids.
- Guess made: gix is built with `sha1` only. `Oid` and the schema carry both sizes, but opening a SHA-256 repository fails.
- Why: Nothing in the planned corpus uses SHA-256, and the feature adds code paths nothing tests.
- How to change it: Add `"sha256"` to the gix features and a fixture built with `git init --object-format=sha256`.

## gix is built with `parallel`

- Where: `Cargo.toml`
- Question: The task named the gix features to enable; `parallel` was not among them.
- Guess made: Enabled. It adds `crossbeam-deque` and `crossbeam-epoch` (MIT OR Apache-2.0).
- Why: Without it `gix::Repository` holds `Rc` and is not `Send`, so a mirror could not be given to an indexer thread or used from the server's runtime. A test asserts `Mirror: Send`.
- How to change it: Remove the feature and that test; every use of a mirror then stays on one thread.

## The tree diff is written in this crate

- Where: `src/git/mirror.rs`, `diff_tree_ids`
- Question: Use gix's tree-diff API, or system git as a fallback?
- Guess made: Neither. The two trees are read with gix and compared entry by entry, descending only into directories that differ. No fallback to system git was needed anywhere in the module.
- Why: The contract wants no rename detection and four statuses, which is about forty lines; the gix API is built around rename tracking and is still changing.
- How to change it: Replace the body of `diff_tree_ids`; the tests in the same file pin the behaviour.

## Submodules and non-UTF-8 paths are left out of diffs

- Where: `src/git/mirror.rs`, `changes` and `diff_commits`
- Question: `Mirror::tree` skips both. What do `change` rows do?
- Guess made: A submodule entry is treated as absent, and a changed path that is not UTF-8 produces no row.
- Why: Consistent with the tree listing. The listing counts both; the diff has nowhere to count them.
- How to change it: `diff_tree_ids`.

## Fetch names the URL and the refspec itself

- Where: `src/git/mirror.rs`, `Mirror::fetch`
- Question: "`fetch --prune`" from which remote?
- Guess made: `git fetch --prune <url> +refs/*:refs/*`, with the URL from the config on every call.
- Why: A changed URL in `exograph.toml` takes effect without editing the mirror's own config.
- How to change it: `Mirror::fetch`.

## A mirror's `HEAD` follows the remote's default branch

- Where: `src/git/mirror.rs`, `Mirror::fetch`, `Mirror::point_head_at` and `Mirror::resolve_ref`; `src/git/mod.rs`, `ls_remote_with_default`; `src/store/indexer.rs`, `poll_one`
- Question: `"HEAD"` means the remote's default branch. What if the remote later changes it?
- Guess made: Followed (changed in the review pass; the first guess kept the branch the mirror was cloned with). After each fetch the remote is asked which branch its `HEAD` names (`git ls-remote --symref <url> HEAD`), and when that is another branch than the mirror's `HEAD` names and the mirror has it, the mirror's `HEAD` is pointed at it with `git symbolic-ref`. The poller asks the same question when a repository tracks `"HEAD"`, and a different answer makes the repository behind. A remote that does not say which branch its `HEAD` is (an empty repository, a very old server) leaves the mirror's `HEAD` alone.
- Why: The first guess had a worse consequence than it recorded. The fetch prunes the old branch, so after a `master` to `main` rename `HEAD` resolved to nothing, every row of the repository was dropped, the sync still reported `ok: true`, and only deleting the mirror by hand brought it back. Contract section 1 says `"HEAD"` is the remote's default branch.
- How to change it: Remove the `remote_default_branch` step from `Mirror::fetch` and the `default_branch` check from `poll_one`. Tests: `a_default_branch_renamed_on_the_remote_is_followed_by_the_next_fetch` in `src/git/mirror.rs`, `a_renamed_default_branch_is_followed_and_the_repository_stays_indexed` in `tests/robustness.rs`.

## `ls-remote` also asks for the peeled name of each ref

- Where: `src/git/mod.rs`, `ls_remote`
- Question: For an annotated tag, `git ls-remote <url> refs/tags/v1` returns the tag object, not the commit.
- Guess made: Each pattern is sent a second time with `^{}` appended, and the commit replaces the tag object in the answer.
- Why: The index stores commits, so a tracked tag would otherwise look behind for ever.
- How to change it: `ls_remote`.

## Short hex and partial dates in a `When` or revision

- Where: `src/git/mirror.rs`, `resolve_rev`; `src/util.rs`, `WhenDate::parse`
- Question: The schema says a commit id is 7 to 64 hex digits and a date is `2026-09-30` or an RFC 3339 time. What about `abc12` or `2026-09`?
- Guess made: Fewer than 7 hex digits is `not_found` unless a ref has that name. Only a full `YYYY-MM-DD` or an RFC 3339 time is a date; `2026` and `2026-09` are tried as refs. An RFC 3339 time may carry an offset, which is converted to UTC.
- Why: The schema's wording, and tags such as `2026` exist.
- How to change it: Those two functions.

## `PathGlob` matches a leading run of segments

- Where: `src/util.rs`, `path_glob_match`
- Question: "A directory path matches everything under it", combined with `*` and `**`.
- Guess made: A pattern matches when it matches the whole path or its first segments, so `src` and `src/*` both match `src/a/b.rs`. `*.rs` matches only at the top level; `**/*.rs` matches at any depth. Matching is case-sensitive and `?` is not special.
- Why: The three sentences of the definition, applied literally.
- How to change it: `path_glob_match` and the cases in its test.

## The local date comes from gix's date code

- Where: `src/util.rs`, `today_local`
- Question: The stamp uses the server's local date, and chrono is not a dependency.
- Guess made: `gix::date::Time::now_local_or_utc()` supplies the zone offset; UTC when the zone cannot be read.
- Why: gix already links a time zone database, and reading the zone by hand needs `unsafe`.
- How to change it: `today_local`.

## How an unfinished module is switched off

- Where: `TEXT_INDEX` in `src/text/mod.rs`; `PARSER_SET` in `src/syntax/mod.rs`, `src/history/mod.rs` and `src/vault/mod.rs`; `is_ready` and the `STUB` comments in `src/store/indexer.rs`
- Question: The pipeline calls four modules that are not written yet, and `sync` must still work.
- Guess made: While a module's version constant starts with `none/`, its steps are skipped. Without the text stage every `blob` row has `text = 0` and `lines = 0`. The sync report lists the skipped stages. Changing the constant both turns the stage on and makes existing index files rebuild.
- Why: One switch per module, and no index file is left half-filled by an older binary.
- How to change it: Set each constant when its module is implemented, then delete the `STUB` branches.
- Now: Done in the integration of the five modules. All four constants are set, the `STUB` branches, `is_ready` and the report's `skipped_stages` are deleted, and every stage always runs. The constants remain what they also were: the versions recorded in each index file's `meta`, which make a file built under other rules rebuild. See "Every stage always runs" below.

## The command line and the lease

- Where: `src/main.rs`; `src/mcp/mod.rs`, `Ctx::open`
- Question: Which commands take the indexer lease, and what do they print?
- Guess made: `sync` takes it and fails if another process holds it. `serve` tries to take it and reads if it cannot. `call` never takes it. `sync` prints a JSON report and exits 0 when every repository synced, 1 otherwise; a usage error exits 2. A failed `call` prints the contract's error body.
- Why: A one-shot command must not take the lease away from a running server.
- How to change it: `run` in `main.rs`.

## tokio features

- Where: `Cargo.toml`
- Question: Which tokio features does the stdio server need?
- Guess made: `rt`, `io-std` and `io-util`, with a current-thread runtime built by hand. rmcp turns on what it needs for itself.
- Why: The smallest set that compiles today. No server exists yet to prove it is enough.
- How to change it: Add features in `Cargo.toml` when the server is written (`rt-multi-thread`, `time` and `sync` are the likely ones).
- Status (2026-12-05, stale-entry pass): out of date. The server exists; `Cargo.toml` now enables `rt`, `io-std`, `io-util`, `net` and `time` (the last two for hosted mode, docs/DEPENDENCIES.md), and both runtimes are still current-thread, built by hand (`src/mcp/server.rs`, `src/mcp/http.rs`). `rt-multi-thread` and `sync` were never needed.

## `deny.toml` did not need a new licence

- Where: `deny.toml`, `docs/DEPENDENCIES.md`
- Question: Do the dependencies added in this run need a licence beyond Apache-2.0, MIT, Unicode-3.0 and Zlib?
- Guess made: No. All 216 resolved packages pass the four-entry allowlist as read from registry metadata, so the file was left as it is. `cargo deny` itself was not run: it is not installed on this machine.
- Why: Measured with `cargo metadata`; see `docs/DEPENDENCIES.md`.
- How to change it: Run `cargo deny check` and treat its answer as the authority. CI is configured to run it, but no CI run has covered this branch yet (see `docs/DEPENDENCIES.md`): the workflow starts on a pull request or a push to `main`.

## A shard is rebuilt when `max_text_bytes` changes

- Where: `src/store/db.rs`, `Shard::open_rw` and `META_MAX_TEXT_BYTES`
- Question: `[index] max_text_bytes` decides which contents are text-indexed. What happens to an existing shard when the owner changes it?
- Guess made: The shard records the value it was built with in `meta`. The indexer deletes and rebuilds a shard whose value differs from the config. Readers do not check it.
- Why: Contract rule 2 names the config as an input of every row. Without this an old shard kept the old classification for ever.
- How to change it: Drop the `META_MAX_TEXT_BYTES` entry from the expected rows in `Shard::open_rw`.

## The vault counts of `status` are stored in the catalog's `meta`

- Where: `src/store/db.rs`, `vault_stats` and `set_vault_stats`; `src/store/indexer.rs`, `index_vault_in`
- Question: `status` reports `vault { notes, lines, defects, drifted }` from any process, but a defect can be "no evidence", and the unsourced marker that counts as evidence has no column in `obs`.
- Guess made: After each vault pass the indexer writes the four counts to `meta` (`vault_notes`, `vault_lines`, `vault_defects`, `vault_drifted`). `status` reads them with `store::vault_stats`.
- Why: The counts cannot all be recomputed from the tables, and a reader process does not run the vault pass.
- How to change it: Count from the tables in `status` instead, once the contract gives `obs` an evidence column.

## The poller asks for exact ref names

- Where: `src/store/indexer.rs`, `poll_remotes` and `names_ref`
- Question: `git ls-remote <url> HEAD` also lists `refs/remotes/origin/HEAD`, and `main` also lists a tag or a remote-tracking ref of that name. Which answers say a repository is behind?
- Guess made: Each tracked ref is asked for by the full name the mirror resolves it to (`HEAD` becomes the mirror's default branch, such as `refs/heads/main`), and only a line with exactly that name counts. A tracked ref the mirror lacks triggers a sync once the remote has a ref it names; a tracked ref the remote deleted triggers one sync, which drops it.
- Why: With suffix matching, a remote that was itself a clone looked behind on every poll. Measured with a fixture that has `refs/remotes/origin/HEAD`.
- How to change it: `poll_one` (called by `poll_remotes`). See "A mirror's `HEAD` follows the remote's default branch" for what happens when the remote renames it.

## Blame spans are checked against the file

- Where: `src/git/mirror.rs`, `Mirror::blame`
- Question: gix 0.91 panics ("hunks are never empty") on a span whose first line is after its last or past the end of the file. What should a caller get?
- Guess made: `invalid_argument` on `lines` for a first line of 0, a first line after the last, or a first line past the end of the file. A span that starts inside the file and runs past its end is cut at the last line. An empty file blames to an empty list.
- Why: A tool argument must never take the server down, and `lines` comes straight from the caller.
- How to change it: The checks at the top of `Mirror::blame`.

## The id of an annotated tag names its commit

- Where: `src/git/mirror.rs`, `Mirror::resolve_rev`
- Question: A `When` or `commit` argument may be the full id of a tag object. Its abbreviation resolved to the tagged commit, and the full id was `not_found`.
- Guess made: Both resolve to the tagged commit. The id of a tree or a blob stays `not_found`.
- Why: The two spellings of one id should not give different answers.
- How to change it: The full-id branch at the top of `resolve_rev`.

## History is told the text size limit, and when to sweep

- Where: `src/history/mod.rs`, `index_ref`, `RefStats::rewritten` and `sweep` (all still stubs); called from `src/store/indexer.rs`, `sync_repo`
- Question: `change.added` and `change.deleted` are `NULL` "for binary files". What about a 500 MB text file? And what happens to commit rows that a forced push or a dropped ref left unreachable?
- Guess made: `index_ref` receives `[index] max_text_bytes` and is to store `NULL` for content larger than it, as for binary content. `index_ref` reports whether history was rewritten; after a rewrite or a dropped ref the indexer calls `history::sweep`, which is to delete commits no tracked head reaches, with their dependent rows.
- Why: A line diff of a huge file is the same cost the text index refuses. Unreachable commits would make an old shard differ from a rebuilt one (contract rule 2), the same reason file contents are swept.
- How to change it: The parameter and the `sweep` call in `sync_repo`; the wording of the two doc comments in `src/history/mod.rs`.
- Status (2026-12-05, stale-entry pass): no longer stubs. `history::index_ref` stores `NULL` counts for content over `max_text_bytes`, reports `rewritten`, and `sync_repo` calls `history::sweep` after a rewrite or a dropped ref (`src/history/mod.rs`, `src/store/indexer.rs`). The guess was built as described.

## System git is not allowed to follow `GIT_DIR` from the environment

- Where: `src/git/mod.rs`, `isolate_git_location`; used by `run_git` and by the test kit
- Question: A process started from a git hook inherits `GIT_DIR`, `GIT_INDEX_FILE` and similar variables. Should the mirrors' git commands honour them?
- Guess made: No. Eight such variables are removed from the environment of every git command exograph starts. Credentials and the user's git config are untouched.
- Why: With them set, `git -C <mirror> fetch` and the test fixtures' `git add` act on the repository the hook runs in.
- How to change it: The `GIT_LOCATION_ENV` list.
- 2026-12-13: superseded for the server's own git commands by "Git runs with a cleared environment" below: they start from an empty environment, so these variables never reach them. The test kit still removes them from its fixture commands.

## Git runs with a cleared environment

- Where: `src/git/mod.rs`, `PASSED_ENV` and `git_command`, which `run_git` and every other git subprocess of the server go through
- Question: The owner decided on 2026-12-13 (audit P0, finding G-2) that git subprocesses run with a cleared environment plus a documented allow-list, instead of inheriting the caller's. Which variables are on the list?
- Guess made: These, when set, and nothing else:
  - `PATH`, `HOME`, `XDG_CONFIG_HOME`, `TMPDIR`: where programs are, where the user's git configuration (`~/.gitconfig`, `$XDG_CONFIG_HOME/git/config`) and ssh files are, where temporary files go. The user's and the system's git configuration files are still read, so credential helpers, `url.*.insteadOf`, `http.proxy` and `core.sshCommand` set there keep working.
  - `SSH_AUTH_SOCK`, `GIT_SSH`, `GIT_SSH_COMMAND`, `GIT_SSH_VARIANT`: the ssh agent and an ssh program the operator chose. Without `GIT_SSH`, `GIT_SSH_COMMAND` or a configured `core.sshCommand`, exograph still gives its own batch-mode ssh command.
  - `http_proxy`, `https_proxy`, `all_proxy`, `no_proxy`, each in lower and upper case: proxies.
  - `SSL_CERT_FILE`, `SSL_CERT_DIR`, `GIT_SSL_CAINFO`, `GIT_SSL_CAPATH`: extra certificate authorities.
  - `DBUS_SESSION_BUS_ADDRESS`, `XDG_RUNTIME_DIR`: the session bus a keyring credential helper (`libsecret`) talks to; libdbus finds it through `XDG_RUNTIME_DIR` when the first is not set, as under systemd, and some credential managers keep their sockets there.
  - `KRB5CCNAME`: the Kerberos ticket cache, for an https remote that takes Kerberos (GSSAPI, with `http.emptyAuth`).
  - `GIT_TEST_ASSUME_DIFFERENT_OWNER`: git's own switch that treats every repository as another user's. It can only make git refuse more; the audit test `gits_ownership_check_is_left_on` uses it to show that the server never tells git to trust a repository it does not own.
  - `SYSTEMROOT`, `USERPROFILE`, `HOMEDRIVE`, `HOMEPATH`, `APPDATA`, `LOCALAPPDATA`, `PROGRAMDATA`, `TEMP`, `TMP`, `PATHEXT`, `COMSPEC`: what git for Windows needs to find its home, its configuration and its network stack.
- Left out on purpose: every variable that points git at another repository (`GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`, `GIT_COMMON_DIR`, `GIT_OBJECT_DIRECTORY`, `GIT_ALTERNATE_OBJECT_DIRECTORIES`, `GIT_NAMESPACE`, `GIT_PREFIX`); `GIT_CONFIG*` (`GIT_CONFIG_COUNT` and its keys, `GIT_CONFIG_PARAMETERS`, `GIT_CONFIG_GLOBAL`, `GIT_CONFIG_SYSTEM`, `GIT_CONFIG_NOSYSTEM`), so configuration cannot arrive through the environment; `GIT_EXEC_PATH`; `GIT_TRACE*`; `GIT_DEFAULT_HASH`; `GIT_EDITOR`, `GIT_PAGER` and `GIT_EXTERNAL_DIFF`; `GIT_SSL_NO_VERIFY` (turning certificate checks off is a setting of a git configuration file, `http.sslVerify`). `GIT_ASKPASS` and `SSH_ASKPASS` are not passed either: a command that talks to a remote has them set empty, as before, so nothing waits for a person. The locale variables are not passed: every command gets `LC_ALL=C`. Every command also gets `GIT_TERMINAL_PROMPT=0`.
- Why: The audit found that a hook named through `GIT_CONFIG_COUNT` ran during every clone and fetch, and a caller's environment can equally redirect, trace or reconfigure git. The list keeps what an operator's fetch credentials and proxies need. A credential helper that reads a variable of its own no longer sees it: configure it through a git configuration file, or let the helper keep the credential in its own store under the home directory, instead. For example `gh auth git-credential` does not see `GH_TOKEN` or `GITHUB_TOKEN`, but does read the token `gh auth login` stored; a Git Credential Manager setting made through a `GCM_*` variable has to be made in git configuration (`credential.*`) instead.
- Choices for the owner to confirm (2026-12-13, second review of the G-2 fix), each made on purpose:
  - `GIT_TEST_ASSUME_DIFFERENT_OWNER` is passed although it is a switch of git's own test suite, not a setting for operators. It is kept because it can only make git refuse more (every repository then looks like another user's), and because the audit test `gits_ownership_check_is_left_on` depends on it reaching git. Dropping it means changing that test to rely on `safe.directory` and an ownership change instead.
  - `GIT_ASKPASS` and `SSH_ASKPASS` are not passed from the caller. A command that talks to a remote sets both to the empty string (with `SSH_ASKPASS_REQUIRE=never`, `GCM_INTERACTIVE=never`, an empty `core.askPass` and `credential.interactive=never`), so no askpass program runs and nothing waits for a person. A command that talks to no remote has neither.
  - The locale variables (`LANG`, `LANGUAGE`, `LC_*`) are not passed. Every command gets `LC_ALL=C`, so git's messages, which the server passes on in its errors, are in English whatever the machine's language.
  - Token variables are not passed: `GH_TOKEN`, `GITHUB_TOKEN`, `GCM_*` and any other variable a credential helper reads for itself. A helper that takes its credential from one of them stops finding it; the credential has to be in git configuration or in the helper's own store under the home directory (see Why above). `docs/CONTRACT.md` says fetching uses whatever credentials system git already has; that holds for credentials kept in git configuration files, helpers' stores, ssh keys and agents and Kerberos, and not for these variables.
- How to change it: The `PASSED_ENV` constant. Test: `git_is_given_only_the_passed_environment` and `the_callers_environment_does_not_reach_git` in `src/git/mod.rs`.

## No git command looks for a repository above the directory it runs in

- Where: `src/git/mod.rs`, `git_command`, `ceiling_above` and `neutral_dir`; `src/git/mirror.rs`, `check_layout`, `is_git_directory` and `find_link`
- Question: `git -C <dir>` takes `<dir>` for the repository only when git accepts it as one. When it does not (a mirror whose `HEAD` says `ref: main`, which gix reads and git does not; a missing `objects`; a vault without its `.git`), git walks up and acts on the first repository above, such as one the root sits in: the second review of the G-2 fix showed a fetch into such a mirror read the outer repository's configuration and overwrote and pruned its branches, and reported success. And a command given no directory (`ls-remote`, `git config --get core.sshCommand`, `clone`, `init`) read the configuration of whatever repository the server was started in. How is git kept to the directory it is given?
- Guess made: Three defences.
  - Every git command gets `GIT_CEILING_DIRECTORIES` set to the directory above the one it runs in, resolved, so git takes that directory for the repository or finds none, and fails. A command given no directory runs in `/` (on Windows, the temporary directory) instead of the server's working directory, so it finds no repository and reads only the user's and the system's git configuration; its path arguments are made absolute first (`init_working_tree`, `Mirror::ensure`). The directory is not named to git with `--git-dir` or `GIT_DIR`, which would skip the search altogether, because an explicit git directory also turns off git's check that the repository belongs to the user the server runs as (`safe.directory`); the ceiling leaves that check on.
  - A mirror is refused, when it is opened and before it is fetched into, unless it passes git's own test for a repository (`is_git_directory` in git's `setup.c`), made a little stricter: `HEAD` is a regular file holding `ref: refs/...` or a whole hex object id, and `objects` and `refs` are directories, not links. Every mirror git clones passes. The error says to remove the mirror so that the next sync clones it again; it is not repaired in place, as a read must not change the mirror.
  - git follows links inside a repository, so a link one level down sends its writes out of the mirror just as a linked `refs` would: the third review of the G-2 fix showed a fetch into a mirror whose `refs/heads` linked to another repository's prune that repository's branches and move its `main` to a commit it did not have, and report success. A mirror is refused the same way, at the same two points, when any of these is a link: the mirror's own directory, `<root>/mirrors/<id>.git` (only that last component: a `mirrors` directory that is a link, to another disk say, is allowed); any entry under `refs`, at any depth, a linked directory included; any entry directly in `objects` (`info`, `pack` and the two-hex directories loose objects go in); and `config`, `HEAD`, `packed-refs`, `FETCH_HEAD` (every fetch rewrites it through whatever is at its name) and `objects/info/alternates`. `git clone --bare` makes none of these links. The check stays cheap: it reads the directories under `refs` and the `objects` directory itself, and learns what each entry is from the listing; no loose object and no ref file is opened or looked at on its own.
- Why: G-2's threat model includes anything planted inside `<root>/mirrors/<id>.git` before the server starts, and a `HEAD` git does not accept is enough to send git out of the mirror. The ceiling also covers the commands that do not check the layout (`for-each-ref`, `update-ref`, `symbolic-ref`, the vault's commits).
- Limit: `GIT_CEILING_DIRECTORIES` is a list separated by `:` (`;` on Windows). When the directory above the one a command runs in holds that character, the command is refused with an error that says so, rather than run without the ceiling. That directory is `<root>/mirrors` for a mirror command and the vault's parent for a vault command, so a root whose path holds the separator anywhere has every mirror and vault git command refused, where before they ran; the error says to move the root. The owner is to confirm this choice.
- Known and left open, each on purpose:
  - The content of `objects/info/alternates` is still honoured, read-only: git and gix may read objects from the object store it names, so a mirror can serve objects that are not its own. Nothing is written there, and nothing executes: the third review's probe pointed an alternate at a repository whose configuration set `core.fsmonitor`, `core.hooksPath`, `core.pager`, `core.alternateRefsCommand` and `uploadpack.packObjectsHook` to a program, and none ran, although git runs `git --git-dir=<alternate> for-each-ref` there without the `-c` settings of `NO_HOOKS` and without the ownership check. Only a link at `objects/info/alternates` is refused.
  - An operator whose own git configuration sets `safe.bareRepository = explicit`, a common hardening setting, has every mirror command refused by git (`cannot use bare repository`), as before this change: the mirror is found implicitly, through `-C`. `-C` is kept, rather than `--git-dir`, which that setting accepts, because an explicit `--git-dir` skips git's check that the repository belongs to the user the server runs as. The setting has no per-directory exceptions, so such an operator has to leave it at `all` for the user the server runs as.
- How to change it: `git_command`, `ceiling_above`, `neutral_dir`, `is_git_directory`. Tests: `git_does_not_look_for_a_repository_above_the_directory_it_is_given` and `a_command_given_no_directory_runs_where_there_is_no_repository` in `src/git/mod.rs`; `a_mirror_git_does_not_take_for_a_repository_never_reaches_the_repository_above`, `a_mirror_with_a_link_inside_its_refs_or_objects_is_refused` and `a_mirror_with_many_refs_passes_the_layout_check` in `src/git/mirror.rs`.

## No git command runs a hook or a file-system monitor

- Where: `src/git/mod.rs`, `NO_HOOKS` in `git_command`
- Question: Hooks and the file-system monitor were switched off in the vault commands only (contract 7.7). Should the mirror commands (`clone`, `fetch`, `for-each-ref`, `update-ref`, `symbolic-ref`) and `git config` run them?
- Guess made: No (audit P0, finding G-2, option A of check 0.3). Every git command the server starts is given `-c core.hooksPath=/dev/null -c core.fsmonitor=false` before its own arguments, so a hook file in a mirror, a `core.hooksPath` in the user's global configuration and one injected through the environment do not run. The branch the remote names as its `HEAD` follows `--end-of-options` in `git symbolic-ref`.
- Why: A mirror is a copy the server keeps; nothing should run in it. The user's own global hooks also ran during every sync.
- How to change it: `NO_HOOKS` and `git_command`. Tests: `every_git_command_runs_without_hooks_or_fsmonitor` in `src/git/mod.rs`; `a_hook_in_a_mirror_does_not_run_when_the_mirror_is_fetched` in `tests/audit_p0_03a.rs`; `p0_03b_3_mirror_commands_run_no_hook` in `tests/audit_p0_03b.rs`.

## A mirror's own git configuration is replaced before each fetch

- Where: `src/git/mirror.rs`, `Mirror::reset_config`, called first by `Mirror::fetch_tracking`
- Question: `git fetch -- <url>` in a mirror reads the mirror's `config`, where a `url.*.insteadOf` sends the fetch to another repository and a `credential.helper` or `core.sshCommand` runs a program. git has no switch that skips a repository's own configuration. How does the fetch use the URL of `exograph.toml` and nothing the mirror says?
- Guess made: Before each fetch the mirror's `config` is replaced, through a temporary file and a rename, by one the server writes: `core.repositoryformatversion`, `core.bare = true`, and `extensions.objectformat` and `extensions.refstorage` carried over when set. Every other setting is dropped, `remote.origin` included (the fetch names its URL and refspecs itself, see "Fetch names the URL and the refspec itself"). An extension value that is not a plain word stops the fetch with an error instead of being written. The file is not written when it already holds exactly that. The temporary file is created new (`create_new`), so a link planted at its name is removed rather than written through, and it takes the old `config`'s permissions (0600 when there was no regular file).
- Why: The mirror is the server's (`<root>/mirrors/`), and nothing in its configuration is the operator's to set: fetch credentials and proxies belong in the user's or the system's git configuration, which is still read. Someone who edits a mirror's `config` by hand sees the edit undone at the next fetch.
- How to change it: `Mirror::reset_config` and `write_new_file`. Tests: `a_fetch_replaces_the_mirrors_own_config`, `a_mirrors_storage_extensions_are_kept` and `a_link_at_the_temporary_name_of_the_config_is_not_followed` in `src/git/mirror.rs`; `a_fetch_reads_the_configured_url_whatever_the_mirrors_config_says` in `tests/audit_p0_03a.rs`.
- Other files: git also takes a repository from somewhere else than the mirror's own directory when the mirror holds a `commondir` file (its configuration, refs and objects are then read from the directory it names, by git and by gix alike), a `.git` file or directory (`git -C <mirror>` finds that repository before the mirror) or a `gitdir` file (a linked worktree's). A mirror the server cloned never has any of them. A mirror that holds one, of whatever file type, is refused: it is not opened for reading and not fetched into, and the error says to remove the mirror so that the next sync clones it again. It is not repaired in place, as a read must not change the mirror. The mirror is not named to git with `--git-dir`, which would stop the `.git` lookup too, because an explicit `--git-dir` also turns off git's check that the repository belongs to the user the server runs as (`safe.directory`). A mirror git would not take for a repository at all, and one with a link where git reads or writes, are refused too: see "No git command looks for a repository above the directory it runs in". Where: `FOREIGN_ENTRIES` and `check_layout` in `src/git/mirror.rs`, run by `Mirror::open` and first in `Mirror::fetch_tracking`. Test: `a_mirror_that_names_another_repository_is_refused`.

## An oversize file content is never read

- Where: `src/store/indexer.rs`, `index_new_blobs`
- Question: `text::index_blob` takes the content's bytes. Must a 2 GB file be loaded to learn that it is over `max_text_bytes`?
- Guess made: No. The indexer reads the size from the object's header (`Mirror::blob_size`) and, for a content over the limit, writes the `blob` row itself (`text = 0`, `lines = 0`, `parse = 'none'`) without calling `text::index_blob` or `syntax::index_blob`.
- Why: Memory. The row is the one `text::index_blob` is specified to write for a skipped content, so a rebuild gives the same row.
- How to change it: The first branch of the loop in `index_new_blobs`.

## Integration pass

This was the foundation's own integration pass, made while `text`, `syntax`, `history`,
`vault` and `mcp` were still stubs. The entries below come from the end-to-end tests in
`tests/pipeline.rs`. The guesses of the five modules, and those of the pass that brought
them together, are in the sections at the end of this file.

## A repository that leaves the config takes its shard with it

- Where: `src/store/db.rs`, `remove_unlisted_shards`; called at the end of `sync_catalog` in `src/store/indexer.rs`
- Question: When the owner removes a `[[repo]]` from `exograph.toml`, its catalog rows were deleted but `index/shards/<id>-v1.sqlite` stayed on disk for good. Is that file part of the index?
- Guess made: Yes. After the catalog transaction commits, every shard file named for this schema version whose repository id the config does not list is deleted, with its `-wal` and `-shm` files and any directory left empty. Files of another schema version and files that are not shards are left alone. The mirror under `mirrors/` is not touched.
- Why: Contract rule 2 names the config as an input of the index, and the incremental test found the difference: an index that followed the edit held a shard that one built from scratch did not. Deleting under `index/` is always safe (contract section 1). Mirrors are truth, and exograph changes them only by cloning and fetching.
- How to change it: Remove the call in `sync_catalog`. The last step of `an_incremental_index_equals_one_built_from_scratch` then fails.

## `skipped_paths` follows the default ref

- Where: `src/store/indexer.rs`, `sync_repo`
- Question: The count of non-UTF-8 paths is taken at the head of the first tracked ref, and was written only when that ref's head moved. What if the config makes another ref the first one, or no tracked ref is left?
- Guess made: When the first tracked ref is not the one the shard described before (the first line of `meta.tracked_refs`) and its head did not move, its tree is listed once more and the count rewritten. When no tracked ref resolves, the row is written as `0`, so a shard always has it.
- Why: The incremental test found both differences against a shard built from scratch: a stale count after `refs` was reordered, and a row that a fresh shard with no refs did not have.
- How to change it: The two blocks in `sync_repo` that mention `META_SKIPPED_PATHS` outside the moved-ref path.

## What the pipeline test asks of a stage once it is switched on

- Where: `tests/pipeline.rs`, `SHARD_TABLES` and `CATALOG_TABLES`
- Question: "Rows exist in every non-reserved table that should have them": which tables should have rows for the fixture, and from when?
- Guess made: A table must be empty while any stage that fills it is off (its version constant starts with `none/`), and must have rows once all of them are on. `sym`, `ref`, `dep`, `api`, `edge` and `xedge` need `text` and `syntax` together, because the indexer parses only contents it text-indexed. `symkey` and `sym_touch` need `history` and `syntax`. `attr` may stay empty: the contract does not fix the format of `refs/notes/ai`, so the fixture cannot promise a line-level record. `lineage`, `validity` and `vec` are reserved and must stay empty. The fixture supplies the input for everything else: manifests that depend on each other across repositories (cargo, npm, pypi), a proto service and an OpenAPI file, a `.mailmap`, a `.github/CODEOWNERS`, `Co-Authored-By` and `Assisted-by` trailers, and a vault.
- Why: It makes the test true for today's stubs and strict the moment a constant changes, with no edit to the test. None of these expectations has been met by a real stage yet, so each is a reading of the contract and may be wrong for a reason only the implementation shows.
- How to change it: The second word of the table's line in the two lists.
- Now: Every stage is built, so the test no longer has an "off" case: every table that is not reserved must have rows after one sync of the fixture, `attr` included (the fixture carries two authorship notes in the form the history module reads). The second word of a line is now the module the contract names as filling the table. Beyond "not empty", the test names the rows it expects in `sym`, `dep`, `api`, `edge`, `xedge`, `contrib`, `attr`, `sym_touch`, `identity`, `owner` and `link`.

## The fixture vault is written by the test

- Where: `tests/pipeline.rs`, `write_vault`
- Question: The task named `fixtures/vault`; the directory does not exist.
- Guess made: The test writes a small invented vault in the format of contract sections 4 and 5: one source note, two derived notes, the author record of the contract's own example (id `015ee0e9`), and one write-log entry whose lines are in the note. Its `code://` anchors pin the fixture repositories' real commits: a symbol, a line span, a whole file, a whole commit, and a repository that is not mirrored.
- Why: The rebuild and incremental tests need vault input whose anchors resolve. No vault reader exists yet, so nothing has parsed these notes: they follow the contract's examples, and a line the reader rejects is a question about one of the two.
- How to change it: `write_vault`, or replace it by a copy of `fixtures/vault` once that exists.
- Now: `fixtures/vault` exists (the vault module generates it), and the test's vault is both: a copy of it with its anchors rewritten to a real commit, plus the notes written here. See "The pipeline test's copy of `fixtures/vault`" below.

## What "the same index" means for a full-text table

- Where: `tests/pipeline.rs`, `dump_conn`
- Question: `blob_text`, `commit_text` and `note_text` store no text, and their internal segments depend on the order of inserts and deletes. What is compared between an index that followed pushes and a rebuilt one?
- Guess made: What a query can see: for each document, the terms it holds (with column and position where the table keeps them, read through `fts5vocab`) and its length (`<table>_docsize`), keyed by the object id or note path the rowid stands for. The layout of the segments and the delete markers of a contentless-delete table are not compared. A test shows that a deleted document leaves this dump and that the result equals the dump of a table that never held it.
- Why: Segment layout is inherent to how FTS5 merges and is not an answer. Document counts and lengths are what ranking reads, so they are compared.
- How to change it: The full-text branch of `dump_conn`.

# Text module

Guesses made while this module was written, folded in from `docs/assumptions/`.

## The text module folds case itself, before SQLite does

- Where: `src/text/fold.rs`, `fold_char`; used by `Fts5Trigram::add` and `TrigramQuery::literal` in `src/text/trigram.rs`
- Question: `blob_text` is "case-folded", and a search can be case-insensitive. Whose idea of case counts: the trigram tokenizer's inside SQLite, or the regex engine's that verifies the matches?
- Guess made: The regex engine's. Text is folded by `fold_char` before it goes into `blob_text`, and so is every trigram of a query. SQLite then folds again, which changes nothing between the two sides. `fold_char` is ASCII lower case, NUL to space, and for everything else upper case then lower case with the standard library's tables, plus three pairs those tables do not connect. Pure-ASCII text is passed through without a copy.
- Why: SQLite's fold table comes from an old Unicode version. Letters given case since (Cherokee lower case, Georgian Mtavruli, the rounded Cyrillic ve) are not folded there, so a case-insensitive search missed files that the regex engine accepts. Measured: with the fold removed, `tests/text.rs` fails on `(?i)вода` against `ᲀода`. A unit test checks, against the regex crate itself and for every character, that two characters it treats as equal share a fold key.
- How to change it: `fold_char`. The fold uses the Unicode tables of the Rust toolchain that built the binary: after a toolchain upgrade that brings a new Unicode version, raise the number in `TEXT_INDEX` so that shards are rebuilt (existing letters never change case pairs, so only newly encoded letters are affected).

## A NUL character is indexed as a space

- Where: `src/text/fold.rs`, `fold_char`
- Question: A file is text when it has no NUL in its first 8000 bytes, so a NUL can sit further in. SQLite's tokenizer drops NUL characters and its query parser stops at one.
- Guess made: NUL folds to a space, in the text and in queries alike. The file stays searchable, including across the NUL.
- Why: Dropping the character on one side only would make the index disagree with the verifier.
- How to change it: `fold_char`.

## What a line is, and that a match never spans two

- Where: `src/text/verify.rs`, `Matcher`; the same rule in `src/text/oracle.rs`
- Question: The schema says a regular expression is "matched line by line". Where do lines end, and what about `\r\n`, `\s`, `\A`?
- Guess made: Lines are what `str::lines` gives: cut at `\n`, a `\r` before it is not part of the line, a last line without a line feed counts. The count equals `blob.lines`. Every expression is run on each line by itself, in all three modes. So `^`, `$`, `\A` and `\z` mean the ends of the line, `\s` and `[^x]` cannot reach into the next line, and a literal that contains a line break matches nothing. `Hit.text` is the line without its line end.
- Why: It is the literal reading of "line by line", it makes `foo$` work on files with Windows line ends, and it gives every hit exactly one line number.
- How to change it: `Matcher::match_by_line` and `oracle` together; the tests compare the two.

## A hit is one matching line

- Where: `src/text/rank.rs`, `rank` and `hits`
- Question: Is a code hit a file, a line, or a group of lines? `Hit.text` is a list, `loc.lines` is one span, and the order of hits ends in "line".
- Guess made: One hit per matching line, with `lines: [n, n]` and one string in `text`. The stub's doc comment already said "a hit is a matching line".
- Why: A line is what an agent reads next, and the enclosing symbol, `refs` and `tier` belong to one line.
- How to change it: `rank` (what it emits) and `hits` (what it builds). Grouping adjacent lines into one hit would be done there.

## `words` mode: which files, which lines, in what order

- Where: `src/text/verify.rs`; `src/text/rank.rs`
- Question: "Ranked match on all the words": must all the words be on one line? In what order are a file's lines returned?
- Guess made: Every word must occur somewhere in the file, as a substring, case-insensitively unless `case_sensitive`. The hit lines are the lines that contain any of the words. Within a file the best line comes first (most different words on it, then a definition, then line number), not line order.
- Why: Requiring one line loses files that use the words near each other. Best line first puts the line that explains the match on the first page.
- How to change it: `Matcher` for the first two; `Corpus::line_weight` and the sort in `rank` for the order.

## The score

- Where: `src/text/rank.rs` (the formula is at the top of the file)
- Question: The task asks for a BM25-like score computed from verified matches. Which statistics, which constants?
- Guess made: Per file, BM25 over the query's expressions with term frequency counted in matching lines (not occurrences) and length in lines, `K1 = 1.2`, `B = 0.5`. Rarity (`idf`) is measured at line level over the matched files: an expression that matches few of their lines counts for more. A file whose name matches gets up to +50%, one whose directory path matches up to +20%. A line's weight grows with the number of different words on it, is multiplied by 5 when it defines a symbol whose name the pattern matches, and falls with its place among the file's lines (`1 / (1 + 0.5 * place)`), so the first page is spread over files. Scores are rounded to four decimals. Ties go by repository, path and line.
- Why: Everything in it is a function of the searched tree and the query, so a rebuilt index, another trigram index, or an `as_of` scan gives the same scores. True document frequency over the whole tree would need every word verified in every file. `B` is lower than the usual 0.75 because definitions sit in long files; with 0.75 a mention in a three-line note outranked the definition in the fixture. None of the constants has been tuned on an evaluation set: there is none yet.
- How to change it: The constants at the top of `rank.rs`; `Corpus::of`, `file_weight` and `line_weight` for the shape. `the_formula_by_hand` pins the arithmetic.

## Scores of several repositories

- Where: `src/text/rank.rs`, `rank`; `src/text/mod.rs`, `search`
- Question: `search` is called per repository and the tool merges by score. Are scores from two repositories comparable?
- Guess made: `text::search(view, head, query)` scores from that repository's matches alone. `text::rank(&[..])` accepts the matches of several repositories and then computes the statistics over all of them, which makes the scores comparable. The tool layer should use `collect` per repository and one `rank` call.
- Why: The stub signature is kept, and the better path is one call away.
- How to change it: Nothing to change in the text module; it is a choice for the `search` tool.

## Paging and grouping are offered, the cursor is not built here

- Where: `src/text/rank.rs`, `page`, `groups`, `GroupBy`
- Question: What does the text module give the tool for `cursor` and `group_by`?
- Guess made: `rank` returns every hit in one total order; `page(ranked, offset, limit)` cuts a page and says whether more follow. An offset is stable while the searched commits and the query are the same, so a cursor can be the offset plus the head commits. `groups` counts hits (lines) by `repo`, `path`, `lang` or `kind` over everything found, not over a page. A file with no language is counted under the key `none`, a line that defines nothing under kind `none`, and a path key is the path without the repository.
- Why: The cursor's encoding and expiry belong to the tool layer. The counts must be of all hits, so they are computed where all hits are known.
- How to change it: `groups` and `NO_GROUP`.

## `as_of` at a commit that is not an indexed head is searched from git

- Where: `src/text/search.rs`, `collect_planned`
- Question: The shard only holds the contents of the tracked heads. Search an older tree anyway, or answer `not_indexed`?
- Guess made: Search it. The commit's tree is listed from git. A content the shard holds goes through the trigram index; a content it does not hold is read from git, classified as the indexer would (size, binary, UTF-8, with the shard's `max_text_bytes`) and searched directly. The matches are the same either way, and `SearchStats` counts the contents read directly and those skipped. An `as_of` that is the head of a tracked ref uses that ref's rows. A commit the mirror does not have is `not_found`.
- Why: "What did this look like at v3.2" is a question the tool exists for, and most contents of an old tree are still in the index. The cost is one read per changed file, with no cap.
- How to change it: The `None` branch of `ref_id` in `collect_planned`; returning `Error::not_indexed` there is the other choice.

## Symbols for hits come from the shard, through a hook

- Where: `src/text/search.rs`, `SyntaxHook`, `IndexSyntax`, `annotate`, `definition_line`
- Question: The definition boost, `loc.symbol`, `signature`, the `kind` filter and the language of a file all need the syntax stage, which is written in parallel.
- Guess made: Search asks a `SyntaxHook`. The default one reads the `sym` rows of the content (contract tables, empty until the syntax stage fills them). For a content outside the index (an `as_of` tree) it calls `syntax::extract` and `syntax::detect_lang`. A line "defines" a symbol when it is the first of the symbol's first six lines that contains its name, else its first line, so an attribute or a doc comment above the name does not take the boost. The enclosing symbol of a line is the innermost one around it. With `kind` set, only lines that define a symbol of one of those kinds are hits.
- Why: It kept the text module testable before the syntax stage existed, and needed no change when it landed. Since the integration the tests in `tests/text.rs` read the rows the real syntax stage writes: the definition-line rule holds for a Rust function under a doc comment and an attribute, and a test checks that the hand-written hook and the real parser give the same matches.
- How to change it: Pass another hook to `collect_with`; `DEFINITION_SCAN_LINES` and `definition_line` for the rule.

## `refs` and `tier` of a hit

- Where: `src/text/rank.rs`, `hits`
- Question: Where do "references to the enclosing symbol, and their best tier" come from, and when are they absent?
- Guess made: From the `edge` rows that point at the hit's symbol at the searched ref: their count and their smallest tier. Both are absent when the line has no symbol, when no edge points at it, or when the search ran through `as_of` at a commit that is not an indexed head (edges exist for heads only).
- Why: The stub's doc comment says "when edges exist".
- How to change it: The `edge` query in `hits`.

## Regular expressions are read conservatively, without a parser dependency

- Where: `src/text/plan.rs`, `regex_query`
- Question: Which trigrams does a regular expression require? The crate that parses the regex syntax (`regex-syntax`) is not a direct dependency.
- Guess made: A small reader of its own takes literal runs out of the pattern text, AND along a concatenation and OR across an alternation. It handles the common constructs and gives up on anything else, in which case every text file is scanned: `\x..` and `\u..` escapes, the `x` flag, nested or POSIX classes, `\b{start}`, groups nested deeper than 32. Bracketed classes are never expanded, so `[Pp]rice` requires only `ric`, `ice`. At most 48 trigrams are sent per query.
- Why: A wrong requirement hides matches; a missing one costs time. A test generates thousands of expressions and checks that no matching line is ever rejected. No new dependency was added.
- How to change it: Add `regex-syntax` as a direct dependency (it is already in `Cargo.lock`) and build the query from its `Hir`; `MAX_TERMS` in `trigram.rs`.

## A query the index cannot narrow scans everything, with no limit

- Where: `src/text/search.rs`; `SearchStats::fallback`
- Question: A query shorter than three characters, or a regular expression with no literal run, has no trigram. Refuse it, cap it, or scan?
- Guess made: Every text file of the tree is read from git and checked, however many there are. `SearchStats.fallback` is true and `verified` says how many contents were read. The tool response has no field for this yet.
- Why: The answer must still be right. Measured on the synthetic repository (4000 files, 46 MiB), a scan takes about 250 ms; on a large repository it will take seconds.
- How to change it: Return an error or stop after a budget in `collect_planned` when `candidates` is `None`; contract rule 5 then needs the truncation flagged.

## `lang` and `path` filters

- Where: `src/text/search.rs`, `lang_passes`, `path_passes`
- Question: What does `lang` compare with, and when?
- Guess made: `lang` is compared exactly with `blob.lang` (the parser name the syntax stage stores). A file with no recognised language matches no `lang` filter. Until the syntax stage runs, every `blob.lang` is NULL and a `lang` filter matches nothing. `path` is `util::path_glob_match` on the repository path.
- Why: The column is the only language attribute there is.
- How to change it: `lang_passes`.
- Status (2026-12-05, stale-entry pass): the sentence about the syntax stage is out of date: the syntax stage has run on every sync since integration, so `blob.lang` is set for every file in a recognised language. The rest stands (`lang_passes` in `src/text/search.rs`).

## A missing object stops the search

- Where: `src/text/search.rs`, `collect_planned`
- Question: The index names a content and the mirror does not have it. Skip it or fail?
- Guess made: The call fails with the git error. A content the index calls text that turns out not to be UTF-8 is skipped and counted under `skipped_not_utf8`.
- Why: A mirror that lacks an indexed object is broken, and a quietly shorter answer would hide it (contract rule 5).
- How to change it: The two `view.mirror.blob(oid)?` calls.

## Measurements are on synthetic content

- Where: `tests/text_bench.rs` (ignored by default)
- Question: KICKOFF.md's session 3 gates (index at most 3x the text, selective p95 under 200 ms across all shards, rebuild under 30 minutes) are to be measured on the real corpus, which does not exist yet.
- Guess made: A generated repository of 4000 source-like files stands in (862,822 lines, 46.2 MiB of text). One run on an Apple M4 Max, optimised build, measured and not repeated:
  - Shard file 12.0 MiB, which is 0.26x the text; `blob_text` alone 10.6 MiB.
  - First sync (clone, read from git, index, commit) 3.79 s: 12.2 MiB/s, 1056 files/s. `index_blob` alone, in memory: 1.62 s, 28.6 MiB/s.
  - `search` with `limit` 20, p50 / p95 over 30 runs: a literal in 1 file 0.31 / 0.32 ms; in 20 files 0.52 / 0.56 ms; in 800 files 9.6 / 10.0 ms; in no file 0.25 / 0.26 ms; a regular expression with literal runs 0.79 / 0.83 ms; two words in 800 files 11.5 / 11.8 ms.
  - A literal in 3962 of the 4000 files: 250 / 256 ms. Scans (two characters, or a regular expression with no literal run; 5 runs): 246 / 269 ms and 250 / 255 ms. The brute-force oracle takes 365 to 408 ms per query.
  - Reproduce with `cargo test --release --test text_bench -- --ignored --nocapture`.
- Why: It shows the order of magnitude and catches a regression. The generated text draws on 40 syllables, so it has far fewer distinct trigrams than real code: the 0.26x size ratio is not a prediction for real repositories, where it will be higher. Query time is dominated by reading contents from git (about 60 microseconds each), so it grows with the number of candidate files, not with the size of the index.
- How to change it: Point the same measurement at the corpus mirrors in session 3.

# Syntax module

Guesses made while this module was written, folded in from `docs/assumptions/`.

## `extract` takes a path and bytes, not a language

- Where: `src/syntax/mod.rs`, `extract`
- Question: The task text for this stage writes `extract(lang, path, bytes)`; the stub the other stages were coded against is `extract(path, bytes)`.
- Guess made: The stub's signature stays. The language is `detect_lang(path, bytes)`.
- Why: History and vault call the stub. A caller that knows the language has the path it came from anyway.
- How to change it: Add a second entry point that takes the language; `extract` would call it.

## A manifest or an interface file has rows and no language

- Where: `src/syntax/mod.rs`, `extract`; `src/syntax/index.rs`
- Question: `blob.lang` is "parser name such as 'rust'". What is it for `Cargo.toml`, `openapi.yaml` or `pricing.proto`, which are read by hand?
- Guess made: `NULL`, with `parse = 'none'`. Only the ten grammars are languages. Such a file still gets `dep`, `api` and (for proto imports) `ref` rows. A `Gemfile` and a `.gemspec` are Ruby and manifests at once.
- Why: A language named only for the handful of TOML, JSON and YAML files that happen to be manifests would make `languages by bytes` and a `lang` filter misleading. A malformed manifest gives no rows and no error.
- How to change it: Give `detect_lang` names for the data formats and set `parse` from the hand parsers.

## `.h` is C, and a shebang decides only without an extension

- Where: `src/syntax/detect.rs`
- Question: A header may be C or C++. A script may carry both an extension and a `#!` line.
- Guess made: `.h` is `c`; `.hpp`, `.hh`, `.hxx`, `.ipp`, `.tpp` and `.inl` are `cpp`. Extensions are compared in lower case. A file with any extension is what the extension says, or text. Without one, `Gemfile`, `Rakefile`, `Guardfile` and `Vagrantfile` are Ruby, and a `#!` line naming `python*`, `pypy*`, `node`, `nodejs` or `ruby*` decides.
- Why: The C grammar reads most C++ headers well enough for prototypes and types; the reverse choice mislabels every C project.
- How to change it: The two tables in `detect.rs`.

## The parse limit is counted in parser operations, not seconds

- Where: `src/syntax/walk.rs`, `parse`, `PARSE_TICKS_BASE`, `PARSE_BYTES_PER_TICK`, `MAX_PARSE_BYTES`
- Question: A pathological file must not stall an ingest, but a wall-clock timeout would make a row depend on the machine (contract rule 2).
- Guess made: A parse may use 10,000 progress ticks plus one per four input bytes; tree-sitter makes one tick per hundred parse operations. Past that, and for content over 4 MiB, the parse is `failed` and the file has no symbol rows. Content that is not UTF-8 is `failed` too.
- Why: Measured: ordinary source needs about 0.01 ticks per byte, the worst input tried (30,000 nested C++ template brackets) 0.1. The budget is 0.25. Error recovery is slower per tick, so the bound in seconds is loose: a hostile 2 MiB file could take tens of seconds (estimate from 86 µs per tick measured on 620 KB of garbage Rust).
- How to change it: The three constants. Lower `PARSE_BYTES_PER_TICK`'s divisor to allow more work.

## Caps on what one file may produce

- Where: `src/syntax/walk.rs` (`MAX_NAME_BYTES`, `MAX_QNAME_BYTES`, `MAX_SIGNATURE_BYTES`, `MAX_SYMS_PER_FILE`, `MAX_REFS_PER_FILE`); `src/syntax/manifest.rs` (`MAX_DEPS_PER_FILE`, `MAX_FIELD_BYTES`, `MAX_NESTING`)
- Question: The contract sets no limits on names, signatures or row counts.
- Guess made: A name or reference text over 200 bytes is not a row. A symbol whose qualified name would pass 1000 bytes is not a row. A signature is cut at 400 bytes and then ends in `…`. A file gives at most 50,000 symbols and 200,000 references; one that hits a cap is `partial`. A manifest gives at most 20,000 packages, fields over 200 bytes are dropped, and a TOML manifest with brackets nested more than 64 deep is not parsed.
- Why: Generated and minified files exist. Without the qualified-name cap, 50,000 nested scopes would make names grow quadratically.
- How to change it: The constants.

## Which declarations are symbols, and of which kind

- Where: `src/syntax/lang_*.rs`
- Question: The contract lists thirteen kinds and no mapping from each language's declarations.
- Guess made:
  - Enum variants and enum members are `const`. A Rust `static` is `var`; a `union` is `struct`.
  - C and C++ prototypes are `function` (or `method`) symbols like definitions; `#define` is `macro`.
  - A struct, union, class or enum in C or C++ is a symbol where it has a body and a type reference where it does not.
  - C# properties and events are `field`. A namespace (C#, C++, TypeScript) and a Ruby or Rust module are `module` and prefix the qualified names inside. A file-scoped C# namespace covers the rest of the file.
  - The Go `package` clause is a `module` symbol that encloses nothing, so Go qualified names stay `Type.Method`.
  - A constructor is a `method` named as the language names it (`QuoteController`, `constructor`, `new`, `__init__`).
  - Overloads and overload signatures are separate symbols with the same qualified name.
  - Module-level and class-level variables are `var`, `const` or `field`; variables inside a function are not symbols. Functions nested in functions are symbols.
  - A JavaScript `const f = () => ...` is a `function`; `exports.f = function` is a `function`; `T.prototype.m = function` is the method `T.m`.
- Why: The smallest mapping that lets `Type.method` anchors and name lookups work in every language.
- How to change it: Each rule is one `match` arm in the language's file. Raise `PARSER_SET`'s number.

## Methods defined outside their type

- Where: `src/syntax/walk.rs`, `push_virtual_scope` and `finish`
- Question: A Rust `impl`, a Go method, a C++ `Type::method` definition and `T.prototype.m` are not nested in their type. What are `qname` and `parent`?
- Guess made: `qname` is `Type.method`. `parent` is the first type-like symbol with that qualified name in the same file, in file order, else `NULL`. `impl Trait for Type` gives `Type.method` as well.
- Why: The contract's own example is `PricingClient.price`. `sym.parent` is a `local_id`, so it cannot point at another file.
- How to change it: `Walker::finish`.

## Spans, signatures and doc comments

- Where: `src/syntax/walk.rs`, `add_sym`, `see_comment`; the `decl_span` helpers
- Question: What does a symbol's span cover, where does its signature stop, and which comment is its doc?
- Guess made: The span is the declaration with its decorators (Python), its `export` or `declare` keyword (JS, TS) and its `template <...>` line (C++); Rust attributes stand outside it. The signature is the text from the declaration's start to its body, whitespace collapsed, with a trailing `:`, `{` or `=` dropped; a declaration with no body is its whole text. Java and C# annotations are part of the signature. The doc is the block of comments that ends on the line before the declaration (attributes may stand between); any comment style counts, a comment at the end of a code line does not, and Rust `//!` comments do not. A Python docstring wins over a comment above.
- Why: Go, C, Ruby and shell-style comments have no separate doc syntax.
- How to change it: `see_comment` for the doc rule; each language's `add_sym` call for the span.

## What a reference's name holds

- Where: `src/syntax/mod.rs`, `Ref::name`; `src/syntax/lang_*.rs`
- Question: `ref.name` is "the name or literal as written". The link step reads only shard rows, so the name must carry what linking needs.
- Guess made:
  - A call is the callee as written when it is a plain path of up to four parts, without whitespace or generic arguments: `round`, `util::round`, `self.price`, `Client::new`, `fmt.Println`, `cb->run`. A method called on any other expression is `.name`. A Rust macro call is `name!`.
  - An import is one row per imported name, with ` as alias` when renamed. Rust: `a::b::c`, `a::b::*`. Python: `a.b.c`, `.sibling`, `a.*`. JavaScript and TypeScript: `./module#name`, `./module#default as x`, `./module#* as ns`, or the bare specifier. Go: the import path. Java: the dotted path, `.*` for on-demand. C: `fast.h`, `<stdio.h>`. C#: the namespace or type. Ruby: the argument, with `./` put in front for `require_relative`.
  - Calls inside Rust macro arguments (`println!("{}", total(x))`) are found by shape: an identifier directly followed by a parenthesised group.
  - A JSX tag that starts with a capital is a call of the component.
  - Type references include uses of generic parameters and of names no file defines. Go's predeclared types and each grammar's primitive types are not references.
- Why: Without the qualifier a call to `new` or `get` cannot be told from any other. The `#` and ` as ` forms are this stage's own encoding, since JavaScript has no spelling for "name from module".
- How to change it: The `import` and `call` functions of each language file, and the parsing of those names in `src/syntax/link.rs` (`import_*`, `name_parts`).

## Routes and client URLs

- Where: `src/syntax/iface.rs` (`normalize_route`, `is_client_call`, `is_router_name`, `is_grpc_method`); `Walker::add_route`; the `call` functions of the language files
- Question: Which calls and annotations declare a route, which calls are HTTP clients, and how are paths written?
- Guess made:
  - `api.name` is the path only, parameters written `{}` whatever the framework's spelling, no trailing slash. `api.method` is upper case. The `route` reference beside it holds the literal as written.
  - Provided routes: Flask and FastAPI decorators (`@x.route` defaults to GET), Express-style `router.get("/p", ..., handler)` where the receiver is named like a router, Spring `@GetMapping` and friends with the class-level `@RequestMapping` path in front, axum `.route("/p", get(h).post(g))`, actix and rocket `#[get("/p")]`, Go `HandleFunc`, `Handle` and gin-style `r.GET` (a Go 1.22 pattern may start with the method), and Sinatra or Rails `get "/p"`. C# attributes are not read.
  - A client URL is the first string argument of a call named like a request verb when it is an absolute `http(s)` URL, or a path when the receiver is named like a client (`axios`, `client`, `http`, `requests`, `session`, `fetch`, ...). Interpolations are written `{}`.
  - A string of the form `/pkg.Service/Method` with capitalised service and method is a client URL wherever it stands: a gRPC method name.
- Why: Cheap, and each edge built on them is labelled tier 4 or tier 2 accordingly. The receiver-name lists are heuristics.
- How to change it: The word lists in `iface.rs`.

## The OpenAPI and proto subsets

- Where: `src/syntax/iface.rs`
- Question: How much of OpenAPI and proto is read, without a YAML dependency?
- Guess made: A YAML or JSON file with a top-level `openapi` or `swagger` key. In YAML only block style: every key one level under the top-level `paths:` that starts with `/` is a path, every HTTP-method key one level under it an operation; the row's line is the method's line. A path with no operation gets one row without a method. `servers`, `basePath` and `$ref` are not followed. In proto, each `rpc` of each `service` is `package.Service/Method`, and each `import` is an import reference; messages are not symbols.
- Why: The subset the `api` table holds.
- How to change it: `openapi_yaml`, `openapi_json`, `proto`.

## Manifest details

- Where: `src/syntax/manifest.rs`
- Question: Scopes, versions and edge cases the contract's one-line comments leave open.
- Guess made:
  - `version` is the constraint as written; `NULL` when the manifest gives none (a path, git or workspace dependency).
  - npm `peerDependencies` are `runtime`; Maven `test` is `dev`, any other Maven scope `runtime`; `optional` wins where a manifest marks it. Cargo `[workspace.dependencies]` and `[target.*.dependencies]` are read like `[dependencies]`; a renamed Cargo dependency is recorded under its real package name.
  - `pyproject.toml`: `[project]`, `[build-system]` (`build`), `[dependency-groups]` (`dev`), `[project.optional-dependencies]` (`optional`) and `[tool.poetry]`. Requirements files are `requirements*.txt`, `*-requirements.txt`, `*_requirements.txt` and any `.txt` in a directory named `requirements`; a file name containing `dev`, `test`, `lint` or `doc` is `dev`.
  - `pom.xml`: the project's own coordinates (group and version inherited from `<parent>`) and `project/dependencies` only; dependency management, profiles and plugins are not read. Packages are `group:artifact`.
  - `*.csproj`: `PackageReference` items; the project provides a package only when it states a `PackageId`.
  - `Gemfile`: `gem` lines; a `group :development` or `:test` block, or `group:` on the line, is `dev`. `*.gemspec`: name, a literal version, and `add_*dependency` calls.
  - `go.mod`: `module` and `require`; `replace` and `exclude` are not read.
- Why: Enough for the package edges; nothing is resolved or downloaded.
- How to change it: One function per format.

## How references are linked

- Where: `src/syntax/link.rs`
- Question: The contract names the resolvers and tiers and leaves the rules to this stage.
- Guess made:
  - The relink is full: all edges of a ref are rebuilt from rows each time its head moves (the indexer deletes them first). Measured below.
  - `import` (tier 2): the name is bound by an import of the same file that resolves to a file in the tree, and exactly one definition of a compatible kind is found there. A path written out in full (`crate::a::b()`, `super::T`) counts as an import. Re-exports and transitive includes are followed three files deep. Resolution per language: Rust `use` paths from the crate root (nearest `Cargo.toml`), `self`, `super`, child modules and other crates of the same tree; Python absolute imports from the file's directory outwards and `src/`, and relative imports; JavaScript and TypeScript relative specifiers with the usual extensions and `index` files, and packages the tree's own `package.json` files name; Go import paths under a `go.mod` of the tree; Java imports by path suffix `a/b/C.java`, static and on-demand imports; C and C++ includes relative to the file or by path suffix; C# `using` by the namespaces files declare, and files of the same namespace; Ruby `require_relative` and `require` by path suffix.
  - A name bound by an import that leads outside the tree gets no edge at all, even if a definition of that name exists in the tree (`fmt.Println`, `requests.get`, `HashMap::new`).
  - `unique-name` (tier 3), tried in this order: the method of the same class for `self.x()`, `this.x()` and, in Java, C#, C++ and Ruby, a bare `x()`; the definition whose qualified name ends in `Owner.name` for `Owner::name` and `Owner.name`; else by bare name: the one in the reference's own file, else the only one in the repository, else the one in the same directory.
  - `fuzzy` (tier 4): where the narrowest of those scopes that has any candidate has several, an edge goes to each of the first eight in path order (`FUZZY_CAP`). Several candidates behind one import are fuzzy too.
  - Kinds: a call can mean a function, class, struct, macro or type alias; a method only when qualified or in a language with an implicit receiver; a `name!` call only a macro. A type reference can mean a class, struct, enum, interface, trait or type alias.
  - A method called on an unknown receiver (`client.price()`, `expr.price()`) is linked by name to methods only, and only when the receiver reads like a variable; `Math.round()` and `a::b()` that match nothing get no edge. `Type::new()` with no `new` written out links to the type.
  - References are linked only to definitions of the same language family (JavaScript with TypeScript, C with C++).
- Why: Each rule either follows the file system or is labelled as a name match. Name matches are wrong in known ways: a method name shared by two types links to the one in the same file.
- How to change it: `World::resolve` for the order of the rules, the `import_*` functions for a language's import resolution, `FUZZY_CAP` for the cap.

## The link step adds an index to the shard

- Where: `src/syntax/link.rs`, `link`
- Question: The cross-repository pass reads every shard's client URL literals whenever a default head moves. The contract's indexes do not cover `ref.kind`.
- Guess made: `link` creates the partial index `ref_client_url ON ref(blob_id) WHERE kind = 'client_url'` if it is missing.
- Why: Without it the pass scans each shard's whole `ref` table. Contract section 2 says adding an index is not a contract change. It was not measured at scale.
- How to change it: Remove the `CREATE INDEX` in `link`, or move it to the store module.

## Cross-repository edges

- Where: `src/syntax/xedge.rs`
- Question: Which evidence makes a package, schema or route edge, and what happens with several providers?
- Guess made:
  - `package` (`manifest`, tier 1): same ecosystem and same package name, compared as the ecosystem compares names (PyPI case and separators, Cargo `-` and `_`, NuGet case). The edge's name is the provider's spelling. A repository that provides the package itself gets no edge.
  - `schema` (`proto`, tier 2): a `.proto` file imports a `.proto` path that another repository holds and this one does not (one edge per service the file declares, or the file path when it declares none); or code names `/pkg.Service/Method` and another repository's proto declares that rpc.
  - `route` (`route-literal`, tier 4): a client URL's path matches a provided route segment by segment, `{}` matching anything. Paths with no fixed segment (`/`, `/{}`) never match. A repository that provides a matching route itself gets no edge. With more than eight providing repositories, only the first eight in repository-id order get an edge (`ROUTE_PROVIDER_CAP`). The HTTP method is not compared: `ref` has no column for it.
  - Not built: the `openapi` and `generated-client` resolvers. A consumer of an OpenAPI document shows up as tier-4 route edges; a generated client is not told apart from any other class of that name.
  - `src_line` is 0 when the manifest row has no line. When one consumer row matches several rows of one provider under the same key, the first location in path order is kept.
- Why: Each kind needs a signal that is in the rows. The two unbuilt resolvers would need name guesses presented as tier 2.
- How to change it: `derive` in `xedge.rs`, one block per kind.
- Settled 2026-12-05: `openapi`, `generated-client` and `agent-trace` are removed from the contract (`docs/decisions/2026-12-05-contract-v2-frozen.md`).

## What the query functions answer

- Where: `src/syntax/query.rs`
- Question: Matching, order, bounds and the `map` descriptors.
- Guess made:
  - A name matches a symbol's `name`, its whole `qname`, or the tail of its `qname`; `::` and `->` are read as `.`.
  - Lists are in contract order with further keys to make it total: path, line, byte offset, then the target's path, line and name.
  - `callers` and `callees` follow `call` edges only, at most 5 hops, reading at most `max(limit, 64)` edges per node, starting from at most 1024 definitions and expanding at most `max(limit, 1024)` nodes on each later hop (the `symbol` tool's stage raised the later hops from 1024; see "Edits to the syntax module" under that tool), and stop after the hop that fills `limit`. `callees` are the calls directly inside the symbol, not inside symbols nested in it.
  - `exhaustive` is false for an empty list as well as for any edge above tier 1; no resolver in this build is tier 1.
  - `refs` counts resolved edges of every kind into the symbol; the tier beside it is the best among them.
  - In-degree of a file is the number of other files with at least one resolved reference into it.
  - Entry points are top-level `main` functions (a static `main` or `Main` method in Java and C#), `__main__.py` files, and the files a `package.json` names under `main` and `bin` when they exist in the tree. Cargo `[[bin]]` paths and Python script tables are not read.
  - `routes` lists every provided `api` row, rpcs included, in path and file order.
- Why: The smallest reading of section 3.2 that gives a rebuilt index the same answers.
- How to change it: The functions of the same names; the three bounds are constants.

## A repository without any indexed ref keeps nothing derived

- Where: `src/store/indexer.rs`, `sync_catalog` (a shared file, changed by this stage)
- Question: `tests/pipeline.rs` failed as soon as the syntax stage was switched on: a repository whose only tracked ref the remote had dropped kept its `derived_head`, so an index that followed the change differed from one built from scratch.
- Guess made: When a configured repository has no head row, the catalog pass sets its `derived_head` to `NULL`, deletes its `identity` and `owner` rows, and runs the cross-repository pass again.
- Why: Contract rule 2. The test is the foundation's own.
- How to change it: The `else` branch after `if let Some(default_head) = heads.first()`.
- Status (2026-12-05, stale-entry pass): the same change is recorded again, from the history stage's side, in "Edits outside `src/history/`" (its first bullet). This entry is the one to keep; the two do not disagree.

## Measured

- Where: `tests/syntax.rs`, `measure_parse_and_relink_of_three_thousand_files` (ignored by default; `cargo test --release --test syntax -- --ignored --nocapture`)
- Question: What do parsing and a full relink cost on a few thousand files?
- Guess made: None; these are measurements on the owner's machine, release build, in-memory shard, one run of three for the relink. A synthetic repository of 3,062 Rust files (1.88 MB, 27,060 symbols, 36,000 references): parse and store 0.33 s (about 9,300 files per second); full relink 0.125 s for 33,000 edges (12,000 `import`, 21,000 `unique-name`). Not measured: a real repository, an on-disk shard, other languages, or the cross-repository pass at scale.
- Why: KICKOFF.md asks for the relink cost per push.
- How to change it: Run the test again after changing the link step.

# History module

Guesses made while this module was written, folded in from `docs/assumptions/`.

## Which commits get rows, and in what order

- Where: `src/history/index.rs`, `Ingest::ensure` and `index_ref_with`
- Question: `chain` is the first-parent history, but `first_parent: false` must list commits that came in through merges. Which commits does `commits` hold, and in what order are they inserted?
- Guess made: Every commit a tracked head reaches. The chain is walked oldest first; a chain commit the table lacks is inserted after every ancestor the table lacks (found by walking all its parents and stopping at commits already there), those ancestors ordered by committer time and then object id. The table is therefore always closed under ancestry, and "does this commit have a row" answers "does everything it reaches have rows".
- Why: Work stays proportional to the push, and a second tracked ref costs only its own commits. For one ref that only moves forward, the row ids of an index built push by push equal those of one built at once (a test checks it); with several refs or a forced push they need not, which contract rule 3 allows.
- How to change it: `Ingest::ensure`. To keep only chain commits, drop the parent walk; `first_parent: false` would then have to read the mirror.

## Where a ref stood is read from its `chain` rows

- Where: `src/history/mod.rs`, `index_ref`; `src/history/index.rs`, `chain_tip`
- Question: `index_ref` is handed `old_head`. Is that the starting point?
- Guess made: No. The newest `chain` row of the ref is. `old_head` and `ref_name` are accepted and not used. `rewritten` is reported when that row's commit is not on the first-parent chain of the new head; the chain is then cut back to the newest commit both histories share and extended from there.
- Why: The rows are what has to be continued, so they are the safer source: a repeated call, or a call after the stage was switched on for an existing `head` row, still does the right thing.
- How to change it: `index_ref_with`, the `match chain_tip(...)`.

## A ref that moves to a descendant through a side branch counts as rewritten

- Where: `src/history/index.rs`, `index_ref_with`
- Question: `main` is fast-forwarded to a merge whose first parent is another branch, so the old head is reachable but not on the new first-parent chain. Is that a forced push?
- Guess made: It is treated like one: `rewritten: true`, the chain is rebuilt from the fork point, and the indexer sweeps (which removes nothing, since every old commit is still reachable).
- Why: `chain` must be exactly the first-parent history of the new head, and that did change. The stub's definition of `rewritten` is the same.
- How to change it: Nothing to change unless the sweep after such a push proves too costly on a large repository; then test reachability before reporting `rewritten`.

## Line counts of the `change` rows

- Where: `src/history/delta.rs`, `Contents::delta` and `line_hunks`
- Question: What are `added` and `deleted` for a mode change, a type change, an empty file, a file whose content is missing from the mirror, and a file that is over `max_text_bytes` on one side only?
- Guess made: A change of the mode alone is 0 and 0. A type change (file to symbolic link or back) deletes every old line and adds every new one, the link's target counting as one line. An added or deleted file counts all its lines. `NULL` and `NULL` when either side is binary (a NUL in the first 8000 bytes), larger than `max_text_bytes` (decided from the object header; the content is never read), or not in the mirror. Content that is not UTF-8 and has no NUL is diffed as bytes. When more than 200,000 lines (both sides together) lie between the common start and the common end of a modified file, they are counted as one stretch replaced whole instead of being diffed (GC-3, `diff_lines`), so the counts are an upper bound, as `git diff --break-rewrites` counts a rewrite.
- Why: It matches `git diff --numstat` with the histogram algorithm wherever git counts lines (tests compare them on scripted fixtures), and the contract's "NULL for binary files" extended to what cannot be diffed at all. The counts are those of `git::diff_lines`, not of git: on very repetitive content the two histogram implementations can settle on different, equally valid diffs (seen once in a randomly scripted history: 3 and 3 lines here, 4 and 4 in git).
- How to change it: `Contents::get` (what is opaque) and `line_hunks`.

## What a symbol is across commits, and when it was touched

- Where: `src/history/delta.rs`, `symbol_touches`; `src/history/index.rs`, `default_extractor`
- Question: `symkey` is (path, qname, kind). What if a file has two definitions with the same qname and kind, what counts as an overlap, and what happens while the syntax stage is off?
- Guess made: Definitions that share (qname, kind) in one file are one symbol. `A`: the key is only in the new content. `D`: only in the old. `M`: in both, and a changed stretch overlaps one of its spans in the old content (lines removed) or in the new (lines added); an enclosing symbol is therefore `M` together with its member. A pure insertion between two symbols touches neither. No row when either side is binary, oversize or missing. An added file gives `A` for all its symbols, a deleted one `D`, and a moved file both (no rename detection). The extractor is a parameter (`index_ref_with`); `index_ref` passes `syntax::extract` (through `syntax_symbols`).
- Why: The DDL comment says "written when a changed hunk overlaps a symbol's span". The parameter exists so that the module's own tests can fix what a symbol is; `tests/pipeline.rs` checks the rows the real parser gives for a push.
- How to change it: `symbol_touches` for the rules, `default_extractor` for the parser.

## Which lines of a commit message are trailers

- Where: `src/history/trailers.rs`, `parse_trailers`
- Question: Git reads trailers from the last paragraph only. Messages in the wild put `Co-authored-by` before a blank line and a sign-off.
- Guess made: Only the trailer block is read: after the subject, the last run of paragraphs in which every line is shaped like a trailer (`Token: value`, the token letters, digits and `-`), continues the trailer above it (starts with white space) or is `(cherry picked from commit ...)`. A line in it that starts with `Co-authored-by:`, `Assisted-by:` or `ai-assisted-by:`, in any letter case, is a signal. Exact repeats are dropped, and at most 1,000 distinct signals are read from one message (`MAX_TRAILERS`, GC-4). `contrib.ord` is the order written, from 0.
- Why: Owner decision (wave 3, D16, away report 4A-4): until then a matching line anywhere after the subject counted, so a trailer quoted in the body of a revert or squash labelled the commit. Taking every trailer-only paragraph at the end, not only the last, keeps the common `Co-authored-by` paragraph followed by a blank line and a sign-off.
- How to change it: `trailer_block`. Test: `only_the_trailer_block_at_the_end_is_read`.

## How a trailer is labelled human, ai or unknown

- Where: `src/history/trailers.rs`, `names_an_ai`, `co_authored`, `assisted` and the lists above them
- Question: The contract gives the four kinds and three tiers, not the rules.
- Guess made:
  - `Co-authored-by` is tier 3. It is `ai` when the name holds a word that only ever names an AI tool (`copilot`, `codex`, `cursor`, `gemini`, `aider`, `chatgpt`, `openai`, `anthropic`, `windsurf`, `codeium`, `cline`, `opencode`, `tabnine`, `codewhisperer`, `gpt`), or `claude`, `devin` or `jules` standing alone or beside `code`, `ai`, `bot`, `agent`, a model family name or a number, or when the address is one a tool signs with (`noreply@anthropic.com`, `cursoragent@cursor.com`, ...) or its part before the `@` names a tool. An account marked as a bot that is not a known AI (`dependabot[bot]`, `Example Bot`) is `unknown`. Anyone else is `human`. For an `ai` row `tool` is the name as written.
  - `Assisted-by: AGENT:MODEL [tools]` is `ai`, tier 2, with `tool` and `model` as written; the analysis tools after the model are not stored (there is no column). `Assisted-by: Name <email>` follows the co-author rules. Any other `Assisted-by` text is `ai`, tier 3, with the text as `tool`.
  - `ai-assisted-by` is always `ai`: tier 2 in the `AGENT:MODEL` form, else tier 3.
  - `Claude Monet <claude@example.test>`, `Devin Smith` and `jane@anthropic.example` stay `human`.
- Why: Conservative in both directions: a person is not called a tool because of a first name or an employer, and a bot is not called a person. The `Assisted-by` trailer is the convention for AI assistance, so free text under it is read as a tool.
- How to change it: The three lists and `tokens_name_an_ai`. `Generated-by` and Agent Trace records are not read; the contract lists the signal `agent-trace`, and nothing writes it yet.

## The kind of a whole commit

- Where: `src/history/trailers.rs`, `combine_kinds`; used by `author.kind` and `group_by: kind`
- Question: `contrib` rows have a kind each. What is the kind of a commit with several rows, or none?
- Guess made: `mixed` when a row says `mixed` or when both an `ai` and a `human` row exist; else `ai` if any row is; else `human` if any row is; else `unknown`, which is also the answer for a commit with no rows and for one whose only signal is a bot.
- Why: Contract rule 6: no signal is `unknown`, never `human`. A human co-author beside an AI tool is the plain meaning of `mixed`.
- How to change it: `combine_kinds`.

## The format read from `refs/notes/ai`

- Where: `src/history/notes.rs`
- Question: The contract names the notes ref and not the format.
- Guess made: The Git AI standard, version 3 (`authorship/3.0.0`), as its published specification describes it (read on 2026-11-30 through a page summary, not line by line; no code was copied): attestation lines `path` / two spaces, key, ranges; a `---` line; JSON with `sessions`, `humans` and `prompts`. Keys starting `s_` are sessions (the part before `::`), `h_` known humans, anything else the older `prompts` records.
  - One `contrib` row per distinct contributor (kind, name, email, tool, model), sorted, after the commit's trailer rows; signal `git-ai-note`, tier 2 (`NOTE_TIER`; tier 1 until the owner's wave 3 decision D16, away report 4A-5: the format was read from a summary and no real note has been parsed, so the rows are not trusted at the top tier). A session or prompt is `ai` with `agent_id.tool` and `agent_id.model` as written (the standard uses bare model names, so `model` is not `provider/model` here). A known human is `human` with the name and email. A record no line names is still a contributor.
  - `attr` rows from the line ranges, pointing at the contributor's `ord`. Two ranges of one file that start at the same line: the first in sorted order is kept, because of the table's key. At most 100,000 distinct ranges are read from one note (`NOTE_MAX_RANGES`) and a path line over 4 KiB is skipped with its entries (`NOTE_MAX_PATH_BYTES`); lines past the cap are untracked (GC-2).
  - A session's `human_author` is not stored. Lines no entry covers are untracked and get nothing. A recognised note with no record gives no row.
  - A note that is not in this format, is over 4 MiB or cannot be read gives one row: kind `unknown`, signal `git-ai-note`, tier 3.
- Why: It is the one line-level convention the architecture names. A note in another format still proves that something recorded attribution for the commit, which is worth one honest row and no more.
- How to change it: `parse_note`; `NOTE_TIER` once notes written by a real tool have been checked. The spec's licence was not confirmed (the design research, `docs/archive/2026-11-design-research.md`, says the same); the parser is written from the description of the format only.

## Notes are followed even when no tracked head moves

- Where: `src/history/index.rs`, `sync_notes` and `META_NOTES_HEAD`; `src/history/mod.rs`, `refresh_notes`; `src/store/indexer.rs`, `sync_repo`
- Question: A note can be added, rewritten or removed long after its commit was indexed. A rebuilt index would have it; how does an old one get it?
- Guess made: The shard's `meta` gets a row `history_notes_head`: the commit of `refs/notes/ai` the note rows describe (present exactly when the ref exists and `commits` is not empty). When the ref has moved, the notes that differ between the two commits are read again; all of them when the old commit is gone. `index_ref` does this whenever it runs, and the indexer now also calls `history::refresh_notes` once per repository sync, so a fetch that brought only notes is indexed.
- Why: Contract rule 2: the rows are a function of the mirror, and the notes ref is part of it. An extra `meta` key follows the precedent of `docs/ASSUMPTIONS.md` ("Extra `meta` rows").
- How to change it: Remove the call in `sync_repo` to follow notes only when a head moves. Known gap: the poller compares tracked refs only, so a notes-only push is picked up at the next full sync or the next push, not within the poll interval.

## The sweep never removes a commit a chain still names

- Where: `src/history/index.rs`, `sweep`
- Question: What if `heads` does not match the `chain` rows the shard holds?
- Guess made: A commit that any `chain` row points at is kept even if `heads` does not reach it.
- Why: With the indexer as it is this changes nothing. If a caller ever passed other heads, deleting such a commit would leave a dangling reference and fail the whole transaction on every later sync.
- How to change it: The `on_a_chain` set in `sweep`.

## What `.mailmap` becomes in `identity`

- Where: `src/history/mailmap.rs`, `Mailmap::identities`
- Question: `identity` is keyed by email with a `NOT NULL` name and email. A mailmap line can leave the name alone (form 2), leave the email alone (form 1), or apply to one commit name only (form 4).
- Guess made: Form 2 stores `canonical_name = ''`, meaning the commit's own name stands. Form 1 stores the commit email as the canonical email. Form 4 lines give a row only when the email has no line of its own and all of them agree; an address two people share has no row. Matching is case-insensitive, later lines replace the parts they state (as in git), `#` lines are comments. The file is read at the root of the default head, up to 4 MiB, and not through a symbolic link.
- Why: The table cannot hold a mapping that depends on the name. The queries do not use the table: they read `.mailmap` from the mirror with the same parser and apply all four forms exactly.
- How to change it: `Mailmap::identities`. A faithful table needs the commit name in its key, which is a contract change.

## What `CODEOWNERS` becomes in `owner`

- Where: `src/history/mailmap.rs`, `parse_codeowners` and `derive_identity_and_owners`
- Question: Which file, what is `ord`, and what about a line with a pattern and no owner?
- Guess made: The first that exists of `.github/CODEOWNERS`, `CODEOWNERS`, `docs/CODEOWNERS` (GitHub's order). `ord` is the rule's 1-based line number. A line without owners (which in CODEOWNERS removes the owners of what it matches) is stored as one row with `owner = ''`. Repeated owners on a line are stored once. Comments, blank lines and GitLab section headers (`[Section]`, `^[Section]`) are skipped. A pattern keeps its backslash before an escaped space.
- Why: "The last matching pattern wins" only works if the no-owner lines are in the table.
- How to change it: `parse_codeowners`; the `''` row is written in `derive_identity_and_owners`.

## What a `When` resolves to

- Where: `src/history/query.rs`, `resolve_when`
- Question: Several details the `When` definition leaves open.
- Guess made:
  - Committer times need not rise along a chain. "Nearest the head" is by position: the highest `chain.ord` whose time qualifies.
  - A date as a lower bound with no commit older than it is `not_found`, like a date before the oldest commit as an upper bound. The caller can read the lower-bound case as "from the beginning".
  - A name that is a tracked ref (`main`, `refs/heads/main`, `HEAD`) means that ref's indexed head, even if the mirror has already fetched past it, and `Resolved.ref` is that ref. Anything else goes to `Mirror::resolve_rev`, with `Resolved.ref` the ref the call was about.
  - `as` is `commit` when the input is 7 or more hex digits and a prefix of the commit it resolved to, else `ref`.
  - A commit that exists and that the index does not describe is `not_indexed`. The callers in `src/mcp` turn that into `not_found` when no tracked ref reaches the commit (GC-6, contract decision 92).
- Why: Each is the reading under which a rebuilt index gives the same answer.
- How to change it: `resolve_when`.
- Status (2026-12-05, stale-entry pass): this is what `history::resolve_when` does; `read` and `WhenArg::resolve` call it. The tools that cover many repositories (`search`, and `history`'s bounds) go through `WhenArg::resolve` in `src/mcp/support.rs`, which overrides two of these rules: a date never fails there, and `as_of` at a commit the index does not describe yet, but a tracked ref's mirror tip reaches, is searched from git instead of `not_indexed`; one no tracked ref reaches is `not_found` (GC-6). See "A `When` that does not resolve in a repository".

## What a range means

- Where: `src/history/query.rs`, `walk` and `since_ord`
- Question: `since` is "commits after this point" and `until` an inclusive upper bound. What if either is not on the ref's first-parent chain?
- Guess made: `since` leaves out everything it reaches, as `git log since..until` does. With `first_parent: true` and `until` on the chain, that is a range of positions; when `since` is off the chain, the positions up to the newest chain commit it reaches are left out. When `until` is indexed and off the chain (a merged branch, a commit of another tracked ref), its own first-parent chain is read from the mirror. With `first_parent: false` the commits are the non-merge commits `until` reaches and `since` does not, by committer time descending and then commit id ascending; `log` given `path` also lists a merge whose path differs from every parent (not TREESAME to any, as `git log -- <path>` shows it), and leaves out a merge that has the path as one of its parents had it. `pickaxe` lists no merge, as `git log -S` does not. `until` without a row is `not_indexed`; a bound the mirror lacks is `not_found`.
- Why: The contract's order table and the wording of `first_parent`.
- How to change it: `walk`.

## The filters of `log`

- Where: `src/history/query.rs`, `Filter`
- Question: How do `path`, `symbol` and the `AuthorFilter` fields apply to commits?
- Guess made:
  - `path`: the commit has a `change` row the glob matches.
  - `symbol`: the commit has a `sym_touch` row for a `symkey` with that qname, under `path` when one is given. Without a path, any file. An unknown symbol gives an empty list; `not_indexed` only when the index holds no symbol at all and the syntax stage is off.
  - `author.person`: equal, without regard to case, to the author's name, email or `Name <email>` after mailmap (so a key from `activity` can be pasted back).
  - `author.kind`: the commit's kind (above). `author.agent`: a `contrib.tool` equal to it or holding it as whole words (`claude` matches `Claude Code`). `author.model`: equal, or a prefix with a trailing `*`; when only one side names a provider it is ignored. Agent and model must be on one row.
  - `author.id` and `author.principal` describe note authors: `invalid_argument` on that field from `log`, `pickaxe`, `activity` and `signals`; `search` returns no hits and the caller should list the filter under `skipped` (`history::author_filter_unsupported` says which field).
  - `limit: 0` returns nothing.
- Why: Rule 5: a filter that cannot apply is reported, not dropped.
- How to change it: `Filter::build`, and `tool_matches` and `model_matches` in `trailers.rs`.
- Status (2026-12-05, stale-entry pass): the clause "and the syntax stage is off" is out of date: the stage is always on, so an unknown symbol gives an empty list and never `not_indexed` (`Filter::build` in `src/history/query.rs`). The rest stands.

## Paging

- Where: `src/history/mod.rs`, `log_after`, `pickaxe_scan_after`; `src/history/query.rs`, `walk`
- Question: The query structs carry a `limit` and no cursor, and the MCP layer pages. What can a cursor hold so that a later page costs no more than the first?
- Guess made: `log` and `pickaxe_scan` return the first `limit` items in contract order. `log_after` and `pickaxe_scan_after` (new functions; the stubs had none) return the items that follow a given commit in the same order: the last commit of the page before. On the indexed chain that is a jump to a position; elsewhere the walk passes over commits until that one has gone by. A commit that is not in the range is `cursor_expired`. `activity`, `blame` and `search` have no such function: their lists are ranked or short, and the caller asks for `offset + limit` items and drops the first ones.
- Why: A commit id is stable across a rebuild, an offset into a list is not once a head moves.
- How to change it: `Range::after` and the three places in `walk` that read it.

## Symbols are extracted for the whole history on the first sync

- Where: `src/history/index.rs`, `Ingest::insert_commit`
- Question: The architecture suggests symbol-level history "exact from the day indexing starts and backfilled on demand per path". The stage's task says to write `sym_touch` for every commit inserted.
- Guess made: Every commit inserted gets its `sym_touch` rows at once, so the first sync of a repository runs the extractor on the old and the new content of every changed path of every commit (each distinct content once per path while it stays in a small cache).
- Why: It keeps the rows a function of the heads alone; rows that depend on which paths someone asked about would differ between an old index and a rebuilt one.
- How to change it: Not measured with the real extractor. If the first sync of a large repository is too slow, cap the depth at which symbols are extracted (a config key and a `meta` row, so that a rebuild does the same) rather than backfilling on demand.

## `signals`

- Where: `src/history/query.rs`, `signals` and `activity`
- Question: "Set when author or kind was used." What do the two numbers count, and how does `log` return them when its signature returns only commits?
- Guess made: `commits` is the number of commits in range that pass the path and symbol filters, before the author filter; `with_signal` is how many of those have any `contrib` row. `activity` returns them when `author` was given or the grouping is `kind`. For `log` and `pickaxe` the caller asks `history::signals` with the same query.
- Why: The point of the field is "of everything you asked about, this little carries any signal".
- How to change it: Both functions.

## `activity` groups

- Where: `src/history/query.rs`, `activity`
- Question: What is a group key, and what do the counts hold?
- Guess made: `repo`: the repository id. `path`: each changed file (a commit counts once per file it changed, with that file's lines). `author`: `Name <email>` after mailmap. `month`: `YYYY-MM` of the committer time in UTC. `kind`: the commit's kind. `added` and `deleted` sum the `change` rows the path filter matches; a row without counts adds 0. `authors` is the number of distinct author emails after mailmap, lowercased. With `first_parent: true` a merge counts once with everything it brought in; with `false` merges are left out and the branch's own commits count.
- Why: The `first_parent` description in tools-v1.json, and the fact table of the architecture (commit, author, time, path, lines).
- How to change it: The `key` match in `activity`. Grouping `path` by directory instead of file is a one-line change there.

## Churn

- Where: `src/history/query.rs`, `churn` (a function the stub did not have)
- Question: "Counted back from the head commit's time": over which commits?
- Guess made: Commits on the first-parent chain of the head whose committer time is within the 90 days up to and including the head commit's time, optionally only those that changed something under a path; authors are distinct emails after mailmap.
- Why: The same chain every other default uses.
- How to change it: `churn`.

## What a detailed commit carries

- Where: `src/history/query.rs`, `to_commit` and `commit`
- Question: Details of `Commit` at `detailed`.
- Guess made: `author` is as the commit wrote it, not after mailmap. `body` is read from git. `files` come from `change` rows. `symbols` is left out when the index holds no symbol row for the commit and the syntax stage is off, because an empty list would claim that nothing was touched. `contrib` is the rows in `ord` order and `[]` for none. A commit with no row (fetched on a tracked ref but not indexed yet; one no tracked ref reaches is `not_found`, GC-6) is built from git, with `files` computed on the spot and `symbols` and `contrib` left out.
- Why: The stub's contract, and rule 6.
- How to change it: `to_commit`.
- Status (2026-12-05, stale-entry pass): the rule about the syntax stage being off is out of date: the indexer always looks for symbols, so `symbols` is an empty list when none was touched and is left out only for a commit with no row (`src/history/query.rs`). Since then a `detailed` commit is also capped at 500 files and 500 symbols (`DETAIL_MAX_FILES`, `DETAIL_MAX_SYMBOLS`).

## Blame

- Where: `src/history/diff.rs`, `blame` and `BLAME_CACHE`
- Question: The contract has no blame table.
- Guess made: Nothing is stored. The last 32 answers of `Mirror::blame` are kept in memory per process, keyed by mirror path, commit, path and span; an answer never goes stale because all four are immutable. `limit` keeps the first spans in line order.
- Why: The contract defers the blame cache to a decision note.
- How to change it: `BLAME_CACHE_ENTRIES`, or remove `cached_blame`.

## Pickaxe, its cap, and how a cut is reported

- Where: `src/history/diff.rs`, `scan_diffs`, `pickaxe_scan`; `src/history/mod.rs`, `pickaxe`, `Scan`
- Question: There is no index over diff text. How much work may one call do, and where does "truncated" go when the stub returns `Vec<Commit>`?
- Guess made: Candidates are narrowed by range, path and author from index rows; then both contents of each changed path are read from git and diffed again. A commit matches when every expression matches some added or removed line (one expression for a literal or a regex). Binary and oversize contents are not looked at. One call examines at most 5,000 changed paths, reads at most 256 MiB and hands at most 2,000,000 lines to the line diff (`SCAN_MAX_DIFF_LINES`, counted between the common ends of each modified pair, GC-3; a commit diff for `read` is cut at the same budget); the caps are counts, never a clock, so the same call always stops at the same place. `pickaxe_scan` returns `Scan { items, truncated, resume }`, where `resume` is the commit to pass as `until` to continue a first-parent scan. The stub-shaped `pickaxe` returns `not_indexed` when the scan was cut short, instead of a list that looks complete; reaching `limit` is not a cut.
- Why: Rule 5. The MCP layer should call `pickaxe_scan` and turn `truncated` into `more: true` with a cursor built from `resume`.
- How to change it: `SCAN_MAX_CHANGES`, `SCAN_MAX_BYTES`; the wrapper in `mod.rs`.

## Search over commit messages

- Where: `src/history/search.rs`
- Question: How do the three modes use `commit_text`, how are hits scored, and what is searched?
- Guess made: Hits are commits on the first-parent chain of the ref, within `since` and `until`.
  - `words`: the index gives candidates and their rank (`bm25`, the subject weighted double); each word is a whole word, as the tokenizer sees it. Every candidate is then checked against the message read from git.
  - `literal`: an exact substring. The index narrows only by the parts of the literal that are pinned as whole words or word starts by a separator inside it; otherwise every message in range is read. `regex`: every message in range is read. Both are checked line by line (an expression cannot match across lines), and the score is the number of matching lines plus one when the subject is among them.
  - At most 20,000 messages are read per call; beyond that the result is flagged (`search_scan`), and the stub-shaped `search` returns `not_indexed`.
  - Equal scores stay newest first. For a word that most messages hold, SQLite's `bm25` gives nearly equal, tiny scores.
  - `diffs` uses the pickaxe scan; the score is the number of matching changed lines and `text` shows each with its `+` or `-`. With both scopes, each is cut to `limit` and then the two are merged by score, although the two scales are not comparable.
- Why: The index decides nothing on its own: the message in git does.
- How to change it: `search_scan`, `words_query`, `literal_query`, `SCAN_MAX_MESSAGES`.

## The unified diff of a commit

- Where: `src/history/diff.rs`, `write_file_diff`, `write_hunks`, `diff_text_limited`
- Question: What exactly is "the unified diff, verbatim"?
- Guess made: Git's layout with three lines of context, the histogram algorithm, no rename detection and no function names after `@@`: `diff --git`, mode lines, `index` with 7 hex digits, `---`/`+++`, hunks, `\ No newline at end of file`. A type change is a deletion followed by an addition, as git prints it. A binary file is `Binary files a/x and b/x differ`; a file over `max_text_bytes` is `Files a/x and b/x differ (not shown: larger than max_text_bytes)`. The `path` argument is a `PathGlob`; nothing matching gives an empty text. `diff_text` stops after 200,000 lines and then ends with a line saying so; `diff_text_limited` takes the limit and returns the flag instead. Paths with unusual characters are not quoted.
- Why: A test compares it byte for byte with `git diff --no-renames --diff-algorithm=histogram` on a fixture with every kind of change.
- How to change it: `CONTEXT_LINES`, `DIFF_TEXT_MAX_LINES`, `write_file_diff`.

## Edits outside `src/history/`

- Where: `src/store/indexer.rs`, `sync_catalog` and `sync_repo`
- Question: Two things the history stage needed from the pipeline.
- Guess made:
  - `sync_catalog`: a configured repository with no indexed ref left (its tracked refs are gone from the mirror) now loses `repo.derived_head` and its `identity` and `owner` rows, and the cross-repository edges are derived again. Before, those stayed, and `tests/pipeline.rs` failed at its last step as soon as any stage that derives catalog rows was switched on.
  - `sync_repo`: one call to `history::refresh_notes` after the sweep (see "Notes are followed even when no tracked head moves").
- Why: Both are needed for an old index to equal a rebuilt one.
- How to change it: Both are small and marked with comments in that file.
- Status (2026-12-05, stale-entry pass): the first bullet duplicates "A repository without any indexed ref keeps nothing derived", which is the entry to read. The second bullet stands.

## Measured speed

- Where: `tests/history_perf.rs` (ignored by default; `cargo test --release --test history_perf -- --ignored --nocapture`)
- Question: How fast is indexing?
- Guess made: Not a guess, a measurement, on one Apple laptop, of a synthetic repository written with `git fast-import`: 3,298 commits (3,000 on the chain, 149 merges of two-commit branches), 50 files of about 160 lines, 6,355 change rows. `index_ref` took 0.46 s on the first pass (7,100 commits/s, mirror read for the first time), 0.17 s with a warm object cache and no symbols (19,500 commits/s) and 0.24 s with a line-based stand-in for the symbol extractor (13,700 commits/s). The shard was 1.6 to 2.0 MiB.
- Why: The numbers describe small diffs on small files, and say nothing about tree-sitter, which will dominate once the real extractor is on. Nothing was measured on a real repository.
- How to change it: Edit the constants at the top of the test for another shape.

# Vault module

Guesses made while this module was written, folded in from `docs/assumptions/`.

## What counts as an observation line

- Where: `src/vault/parse.rs`, `observation_head`
- Question: The grammar is `"- [" category "] " text`. What about `- [X] done`, `- [link](url)`, a category of spaces, or a category with nothing after it?
- Guess made: A line is an observation when, after any indentation, it starts with `- [`, the category is not blank and is not `x`, `X` or `-`, a space follows the `]`, and some text follows. `[X]` is read as a checkbox like `[x]`. The category is kept as written, without trimming. Anything else is plain text.
- Why: The space after `]` is what tells an observation from a Markdown link in a list item. A capital `X` is how some editors tick a box, and no one means a category by it.
- How to change it: `observation_head`.

## A relation line may carry text after its link

- Where: `src/vault/parse.rs`, `RELATION` and `parse_line`
- Question: The grammar is `"- " rel-type " [[" target "]]"`. Is `- supersedes [[Old Plan]] (see also [[Older]])` a relation?
- Guess made: Yes. The first link takes the relation type; text after it is allowed, and further links on the line are `mentions`.
- Why: "The reader accepts the vault as it is written today", and the convention the format comes from allows a trailing note on a relation line.
- How to change it: Anchor `RELATION` at the end of the line.

## Links and anchors outside observation lines

- Where: `src/vault/parse.rs`, `parse_line`
- Question: Do wiki-links and `code://` anchors in prose, headings and checkbox lines of a derived note produce rows?
- Guess made: Yes. Every wiki-link outside frontmatter and fenced code gives a `rel` row (`mentions` unless it is a relation, a citation or a review pointer), and every anchor gives a `link` row. A `[[Title#^id]]` pointer in a line whose category is not `endorsed`, `superseded` or `contradiction` is a `mentions` row that keeps its `to_line_id`.
- Why: The catalog DDL says `rel` is "every pointer from a note to a note" and `link` is "every `code://` anchor in a note".
- How to change it: The loop in `parse_text` that calls `parse_line` for every text line.

## Aliases and headings in a link target

- Where: `src/vault/parse.rs`, `parse_line`; `src/vault/index.rs`, `Resolver::resolve`
- Question: How are `[[Title|shown text]]` and `[[Title#Heading]]` read?
- Guess made: The target is the part before `|`. A `#^` followed by exactly 12 lowercase hex digits is a line id; any other `#...` stays in the target as written, and when the whole target names no note it is tried again without it.
- Why: Both forms are common in existing vaults and neither should break resolution.
- How to change it: The two places named above.

## How a link target resolves to a note

- Where: `src/vault/index.rs`, `Resolver`
- Question: The contract says a target is "a note title, or a path relative to the vault". What when several notes share a title, or the target is a file name?
- Guess made: In this order: the vault path; the path without `.md`; the title; the file name without `.md`. Where several notes share a title or a file name, the first in path order is meant, with one exception added in the review pass: a pointer at one line, `[[Title#^<line id>]]`, means the first of those notes that holds a line with that id (see "A pointer at a line means the note that holds the line"). Matching is exact and case-sensitive. A `src:` citation prefers a note under `sources/` at every step, and only falls back to a derived note when no source matches.
- Why: A total, deterministic rule is needed for `rel.to_note`. The preference for sources keeps a citation pointing at the transcript when a summary note has the same title, which is common.
- How to change it: `Resolver::find` and `Resolver::resolve`.
- Status (2026-12-05, stale-entry pass): a link and a `read` resolve a shared title differently, on purpose: a link (a stored row that must rebuild the same) takes the first note in path order, while `read` (a caller asking for one note) answers `ambiguous` with the candidates ("Reading a note"). Both still stand; neither is a bug. The owner may want one rule.

## Fenced code blocks

- Where: `src/vault/parse.rs`, `fence_of` and `classify`
- Question: Which lines are "inside fenced code blocks"?
- Guess made: A fence is three or more backticks or tildes at any indentation. It closes at a fence of the same character, at least as long, with nothing after it. An unclosed fence runs to the end of the note. Indented code blocks are not recognised.
- Why: CommonMark's rule, loosened on indentation so that a fence inside a list item counts.
- How to change it: `fence_of`.

## The frontmatter subset

- Where: `src/vault/frontmatter.rs`
- Question: Which YAML does the reader accept without a YAML dependency?
- Guess made: Top-level keys with plain, single-quoted and double-quoted scalars (also wrapped onto indented lines), block scalars (`|`, `>`), flow lists and block lists. Nested mappings, anchors and tags are skipped without disturbing later keys. A plain `null`, `~` or empty value is absent. A repeated key takes its last value. A block that is never closed is body text. When writing, a scalar is plain unless a YAML reader could misread it, and double-quoted then.
- Why: Contract 4.1 names exactly these forms. Only `title`, `type` and `author` are used.
- How to change it: `frontmatter::parse` and `write_scalar`.

## Odd anchors

- Where: `src/vault/anchor.rs`, `parse` and `Fragment::from_text`; `src/vault/parse.rs`, `parse_line` for where an anchor may start
- Question: What about `#L0`, `#L5-L2`, an empty fragment, a fragment on a whole-commit anchor, a commit longer than 64 digits, or `barcode://`?
- Guess made: A fragment with no path, an empty fragment, an empty path segment, a hex run over 64 digits, or a fragment that has the form of a line span with numbers no span can have (`#L0`, `#L5-L2`) makes the text not an anchor. `code://` glued to a letter or digit before it is not an anchor. A repository that is not configured and has fewer than three segments takes the segments there are.
- Why: The grammar does not cover these; each choice keeps a malformed anchor from turning into a wrong location.
- How to change it: `parse` in `src/vault/anchor.rs`.
- Changed in the integration: this module first read `#L0` and `#L5-L2` as symbol names, an empty fragment as the whole file, and bytes that are not UTF-8 once decoded with replacement characters. The server's anchor code read all three as "not an anchor". There is now one implementation, and it takes the stricter reading; see "One implementation of the anchor rule" below.

## The stored commit of an anchor written with a short id

- Where: `src/vault/index.rs`, `commit_bytes`; `src/vault/query.rs`, `anchor_end`
- Question: `link.commit_oid` is `BLOB NOT NULL`, and reading accepts 7 or more digits. What is stored when the mirror cannot resolve the abbreviation?
- Guess made: The full id when the anchor has one or the mirror resolves it. Otherwise the digits as written, padded with one zero to whole bytes: a blob of 4 to 32 bytes that is a prefix of the id. A link whose commit is not a full id has no code location in tool answers, only `{ repo }`; the anchor text is still in `drift.anchor`.
- Why: A `CodeLoc` needs a full id and none exists. Padding the id to full length would invent one.
- How to change it: `commit_bytes` and `anchor_end`.

## `link.repo_id` for a configured repository that is not fetched

- Where: `src/vault/index.rs`, the `link` rows
- Question: The DDL says `repo_id` is "NULL when that repository is not mirrored". A configured repository has a `repo` row before its first fetch.
- Guess made: `repo_id` is set whenever the catalog has a `repo` row with the anchor's repository id, fetched or not. The drift is `unresolved` in that case.
- Why: The row is a function of the config, not of whether a fetch has happened yet.
- How to change it: Look the mirror up instead of the `repo` row.

## What drift means in the cases the table does not list

- Where: `src/vault/drift.rs`, `DriftEngine::compare`
- Question: The table in contract 4.3 covers the usual cases. What about a whole-commit anchor, a path or symbol that did not exist at the pinned commit, and a file too large to index?
- Guess made:
  - A whole-commit anchor compares the tree of the pinned commit with the tree at the head: `none` when they are the same tree, else `changed`, basis `blob`.
  - Missing at the head is `gone`, whatever was there at the pinned commit.
  - Missing at the pinned commit and present at the head is `changed`.
  - A symbol anchor is compared as a whole file (basis `blob`) when either version has no parser, fails to parse, or is over `max_text_bytes`. A partly parsed version counts as parsed.
  - A line-span anchor into a content over `max_text_bytes` is `changed` on basis `blob` when the contents differ, without reading them.
  - Lines of a span are compared without their line ends; lines past the end of the file are not there.
  - `drift_head` is the head whenever the repository has one, also for `unresolved` because the commit is missing.
  - A mirror or shard that cannot be opened or read leaves the anchor `unresolved` instead of failing the vault pass.
- Why: Each is the nearest reading of "the target's bytes are identical / differ / no longer exists".
- How to change it: `DriftEngine::compare`.

## The pinned commit only has to be in the mirror, not reachable

- Where: `src/vault/drift.rs`, `resolve_commit`
- Question: After a forced push a mirror still holds the old commits until git prunes them; a fresh mirror never had them. Contract 4.3 says `unresolved` is "the pinned commit is not in the mirror".
- Guess made: The contract's wording is followed: the commit resolves when the mirror holds the object. So an anchor that pins a commit rewritten away is resolved in a root that saw it and `unresolved` in a root built later.
- Why: Checking reachability from every ref costs a walk of the whole history per anchor. This is a known gap in rebuild equality; the pipeline fixture does not pin such a commit.
- How to change it: Check reachability from the tracked heads in `resolve_commit` (the shard's `commits` table lists them once the history stage is on).

## The symbol parser is passed in

- Where: `src/vault/mod.rs`, `index_vault_with`, `drift_with`, `default_extract`
- Question: Drift on basis `symbol` needs `syntax::extract`, which another engineer is writing.
- Guess made: The functions take the extractor as a parameter. `index_vault` and `drift` pass `default_extract`, which is `syntax::extract`. The catalog's `parser_set` names the syntax version, so the rows are rebuilt when it changes.
- Why: The vault stage can be tested alone. Since the integration the drift test in `tests/vault.rs` also checks the rows the real parser gives, and `tests/pipeline.rs` checks drift on basis `symbol` through a full sync: a method that moved and kept its bytes is `none`, one that changed is `changed`.
- How to change it: `default_extract`.

## Implicit authors

- Where: `src/vault/authors.rs`, `implicit_author`; `src/vault/index.rs`, `line_author`
- Question: What is the id of an implicit author, when does the index hold one, and who is the author of a line whose stamp names an id with no valid record?
- Guess made:
  - The id is the same hash as for a record, over the name as agent, the root's principal, the kind from `[legacy]` (else from the name's `[agents]` table, `ai` when it names none; else `unknown`) and nothing else.
  - When a record has exactly those fields, and so that id, the record is the author (`origin: record`). In the fixture `(by:alex ...)` and the record `alex@2911fed2` are one author.
  - A stamp whose id has no valid record is read as a legacy stamp of its name.
  - A stamp's id names a record only when that record's agent is the name written beside it; otherwise the stamp is read as a legacy stamp of that name (changed in the review pass; the first guess let the id decide whatever name stood beside it. See "An author record that only shares an id is not that author").
  - The index holds an implicit row for every legacy stamp name, for the frontmatter `author` of every note (sources included), and for `unknown` only when a line resolves to it.
  - `[legacy]` decides a name it lists; otherwise `[agents.<name>]` gives the kind. So the frontmatter author `claude-code` of a note that `note_append` created is an implicit author of kind `ai` (owner decision, wave 3, D16, away report 4A-6; until then it was `unknown` unless `[legacy]` listed it).
- Why: Contract 5.1, as amended by decision row 72.
- How to change it: `implicit_author` and `line_author`. Test: `implicit_authors_take_their_kind_from_the_agents_table`.
- Status (2026-12-11): config schema 1 is withdrawn (`docs/decisions/2026-12-11-schema-1-withdrawn.md`). The hash and the ids are unchanged; the principal in the hash is the config's `organisation`, and an implicit author has no owner (contract 7.5).

## Validity of a line

- Where: `src/vault/index.rs`, `valid_from`, `effective_end`, `supersedes_from`, and the `closes` map
- Question: What exactly closes a line's validity, and what date does a partial date stand for?
- Guess made: `valid_from` is the first day of the `@effective` start, else of the observation date. An `@effective` end is exclusive and is stored as its first day. Without one, `valid_to` is the earliest start among the lines that supersede this one, where a superseding line's start is its own `valid_from`, else the first day of its stamp date. A superseding line with neither closes nothing. A pointer supersedes every line of the target note with that line id.
- Why: "The start of the first line that supersedes this one" needs a rule when several do, and when the superseding line carries no date of its own.
- How to change it: The four places named above.

## Which write-log entries are writes

- Where: `src/vault/index.rs`, the loop over `log.entries`; `src/vault/writelog.rs`, `parse_line`
- Question: "A log entry whose lines are not in the note is an abandoned write and is ignored." All of its lines, or any?
- Guess made: An entry is a write when at least one of its lines is still in its note. A write lands whole or not at all, so an entry with no line in the note is an abandoned write. An entry some of whose lines were later edited by hand is still a write; the edited lines are no longer its lines (`obs.write_id` NULL). Also ignored, and counted: a line that is not valid JSON or not version 1, an entry whose author has no valid record (the `write` row needs one), and a second entry with an id already seen. Where a line's text is in the note several times, each write claims the first copy no earlier write claimed, in write order (`order`; for lines without it, time and then session).
  - Entries with the same note and the same `before` checksum found the note in one state, and a write is logged only after the note was found at its `before` under the write lock, so at most one of them landed from it. The checksum chain says which (audit P0-12b-1, recommendation 0.12): an entry whose `after` the note was found in later, as its checksum now or as the `before` of any entry of the note, landed, and when one of the group is so witnessed the others are abandoned whatever their lines. Of the entries left, one followed in log order by another with the same `after` and the same lines is abandoned: the later one is a retry that found the note unchanged and gets the credit (owner decision, wave 3, D16, away report 4A-10; until then the earlier, abandoned entry was credited). Until the audit, every entry but the last of the group was abandoned; the log orders two entries of one second from two sessions by session id, a random string, so a failed write could take a landed one's credit and read-set away.
  - The order of the log (audit P1 finding C-3, owner decision 2026-12-14): each entry records `order`, its place in its vault's write order, and the index takes entries in that order. Until then the log ordered two entries of one second from two sessions by session id, a random string, so a retry from another session in the same second could lose its credit to the abandoned entry, and two identical lines of one second from two sessions could swap writes. The number is one more than the highest `order` of an entry in the vault's log, read under the write lock; nothing else is stored, so it survives restarts and is never given twice in a vault while only the server appends to the log. Only lines the log reads as entries count, and an `order` above 2^53 (the largest integer every JSON reader holds exactly) makes a line damaged, so a damaged line cannot use the order up and block the vault's writes; an entry planted at exactly 2^53 can, and then every write to the vault answers `internal` until the line is removed, rather than repeat a number. Each process remembers how far it has read each log file, so a write reads only lines added since it last looked; a line longer than 16 MiB is skipped there. A whole entry as the last line of a file with no line end (an append cut off just before it, or a clone that wrote it so) is an entry to the vault pass, so it counts for the next order too, and is read again once the file grows; before 2026-12-15 it did not, and the next write could repeat its order (from the credit review). The owner's decision named a root-wide counter. It is per vault instead, because a vault's log, and in hosted mode its git history, is open to every reader of that vault: a root-wide number would show them how many writes went to vaults they cannot read, between and around their own (the P0 test `a_write_that_cites_an_unreachable_note_reveals_nothing_about_it` compares two roots' logs and caught it). The index compares entries of one vault's log only, so a per-vault order credits as exactly. Entries without `order` (written by older servers) are taken by time, then session and number; within one second they come before numbered entries.
  - Left open: when no entry of the group is witnessed (the note was edited by hand since, and nothing was logged after), none is ruled out by the chain and the lines decide, so an abandoned entry whose lines are also in the note can claim a copy of them. Entries written before `order` was recorded keep the old order, so two identical writes of one second from two sessions among them can still swap credit; they wrote the same note, so only which id and read-set get the credit can be wrong. The same holds for two clones of a vault written apart and merged in git: each numbers its own writes from the same log, so their numbers repeat and interleave, and the index still takes the entries in `order` (then session id), not by time. A note put back by hand in a state it had before can make two entries of one group both writes, which is what happened.
- Why: With "all lines", one hand edit of one line would remove the whole write and its read-set from the index.
- How to change it: `possible_writes` and `landed` in `index_vault_impl`; the order in `writelog::in_write_order` and `writelog::last_order`. Tests: `the_checksum_chain_says_which_of_two_entries_from_one_state_landed`, `a_write_whose_note_never_landed_is_an_abandoned_log_line`, `a_failed_write_does_not_erase_a_landed_write_from_the_index`, `entries_are_in_write_order_where_the_log_records_it`, `the_last_order_of_a_log_counts_what_was_appended_since`, `an_entry_without_a_line_end_counts_for_the_next_order`, and the audit reproducers in `tests/audit_p1_09.rs` and `tests/audit_p1_03b.rs`.

## Counts the contract has no field for

- Where: `src/vault/index.rs`, `META_REJECTED_AUTHORS`, `META_IGNORED_WRITES`, `META_SKIPPED_FILES`, `index_report`
- Question: Contract 5.1 says a rejected author record is "reported in `status`", and `StatusResult` has no field for it. The same holds for ignored log entries and skipped files.
- Guess made: The vault pass writes three more catalog `meta` rows: `vault_rejected_authors`, `vault_ignored_writes`, `vault_skipped_files`. `vault::index_report` reads them. They are deterministic, so rebuild equality holds. Nothing reports them to a client yet.
- Why: "Nothing is dropped silently" needs the numbers to exist somewhere. Adding a field to `StatusResult` is a contract change.
- How to change it: Remove the three `meta_set` calls, or add the fields to `status` by decision note.
- Settled 2026-12-05 for rejected author records only: `status` reports them (`docs/decisions/2026-12-05-contract-v2-frozen.md`). Ignored writes and skipped files are still not served.
- Changed 2026-12-14 (audit P1, C-5, S-6): `status` reports the notes the index left out, per vault the caller reads, under `vault.skipped`: `oversize` (notes over 8 MiB) and `unreadable` (notes, folders and write-log files the server could not read). Each vault's pass stores them as two more numbers of its `vault_stats:<id>` row, and the root's totals as `vault_oversize` and `vault_unreadable`; `exograph sync` prints them under `vault.skipped`. A row of four or five numbers, written before, counts none until the next vault pass. Symbolic links and names that are not UTF-8 stay in `vault_skipped_files` only, and ignored writes in `vault_ignored_writes`.
- Changed 2026-12-24 in the rewrites: symbolic links and non-UTF-8 note and folder names contribute to `vault.skipped.unreadable` in readable vaults ([decision](decisions/2026-12-24-vault-skipped-counts.md)). The frozen original still keeps the count to itself.

## Files the vault pass does not read

- Where: `src/vault/index.rs`, `walk_from` and `MAX_NOTE_BYTES`
- Question: What about symbolic links, huge files, names that are not UTF-8, and `.MD`?
- Guess made: Symbolic links are never followed, to files or to directories, so nothing outside the vault is read; they are counted. A note over 8 MiB is not read and is counted. A name that is not UTF-8 is counted and skipped. Only names ending in exactly `.md` are notes. A file whose name starts with a dot is a note; a directory whose name starts with a dot is skipped with everything under it. Bytes that are not UTF-8 are read lossily, as the stub's contract says.
- Why: "Never read outside the vault" and "never panic or run out of memory on odd input". The 8 MiB limit is separate from `max_text_bytes`, which is about repository files.
- How to change it: `walk_from`, `MAX_NOTE_BYTES`.
- Changed 2026-12-14 (audit P1, S-6): a note the server cannot read, a directory it cannot list, a write-log file or month directory it cannot read, and a vault's `.exograph` or `.exograph/authors` it cannot list are left out and counted (`status` `vault.skipped.unreadable`), and the pass goes on. A `.exograph` that cannot be listed is one folder, counted once, and that vault is indexed as if it had no write log and no author records; an authors directory that cannot be listed leaves only the records out. A vault directory that cannot be listed is one folder too, counted once (the walk of its notes counts it, and its `.exograph` is not counted again). A directory that can be listed but not entered (mode 644: its names can be read, but nothing in it looked at or opened) counts as one that cannot be listed, wherever it is (`util::read_dir_entered`); before 2026-12-15 such a vault directory was counted once for each note, folder and `.exograph` in it, and such a kind's directory hid its vaults without a count. A kind's directory that cannot be listed (`vaults/person`, `vaults/team`, `vaults/agent`) hides every vault in it: it is counted once in the pass's total (`exograph sync`), and once for each vault of that kind some identity of the config reads, whose `vault_stats:<id>` row then holds no notes and one unreadable folder, so each reader of such a vault sees it in `status`; a vault of that kind no identity reads has no reader to tell. Before, one of them failed the vault pass of every vault, at every tick, while the vault summary skipped unreadable directories without a word. The write path's walk of the notes of a vault (`walk_notes`, in `src/vault/append.rs`: the layer of the note a `src:` citation of a written line resolves to, and the check that a new note's title is not taken) leaves out a folder it cannot list in the same way, without a count, so it sees the notes the index sees: a title held only by a note in such a folder does not stop a new note. The write itself does not leave anything out: while a folder or file of its vault's write log cannot be read, a write to that vault answers `internal` and writes nothing, because the `order` it would record (5.2) could repeat one in what it did not read (`writelog::last_order`). The note or folder comes back at the first tick after it is readable again: making it readable changes its change time, which the vault summary holds. Tests: `unreadable_and_oversize_notes_are_left_out_and_counted`, `an_unreadable_log_file_is_counted_and_the_rest_read`, `an_unreadable_internal_folder_is_left_out_and_counted`, `an_unreadable_vault_or_kind_folder_is_counted_once`, `unreadable_month_folders_are_counted_and_the_next_order_is_refused`, and the audit reproducers `one_unreadable_note_does_not_freeze_the_vault_index` and `one_unreadable_directory_does_not_freeze_the_vault_index`.

## The vault pass is a full rebuild

- Where: `src/vault/index.rs`, `index_vault_impl`
- Question: Incremental or full?
- Guess made: Every pass deletes the vault tables (the full-text table with `delete-all`) and writes them again in path order, with note ids from 1. `note_text.body` is the note without its frontmatter.
- Why: It makes the rows a function of the files by construction. Measured on a synthetic vault of 3,000 notes (32,400 observation lines, 8.4 MB of text) in a release build on the development machine: 0.29 to 0.49 s per pass in 26 of 27 passes over four runs, and one pass of 2.2 s that did not recur. The catalog was 14.6 MB. On the same vault a literal search that reads every note took 0.05 s, a words search 3 ms, and an append that resolves one source 0.02 s (`cargo test --release --test vault measure -- --ignored --nocapture`).
- How to change it: Compare `note.checksum` with the file and skip unchanged notes; `rel.to_note`, `obs.valid_to` and `obs.write_id` depend on other notes and would still need a second step.

## What `words` means for notes

- Where: `src/vault/query.rs`, `fts_query` and `search_found`
- Question: `words` is "ranked match on all the words". `note_text` holds words, while `Pattern::regexes` matches substrings.
- Guess made: A note is a candidate when the full-text table says every word is in its title or body as a word or the start of one (a quoted prefix query per word, joined by AND), and every word's expression also matches somewhere in the title or text (which enforces `case_sensitive`). A word with no letter or digit is not in the word index and is only looked for in the text. `literal` and `regex` skip the word index and are looked for in every note the path filter lets through.
- Why: The task says "words via note_text FTS; literal/regex verified against file text".
- How to change it: `fts_query`; drop the `*` for whole words only.

## What a note hit is, and its score

- Where: `src/vault/query.rs`, `search_found`
- Question: Which lines of a matching note are hits, and how are they ranked?
- Guess made:
  - In a derived note the hits are observation lines on which at least one expression matches. Prose and relation lines are not hits.
  - In a source every matching line is a hit.
  - When every expression matches the title, the note itself is one more hit, with a `NoteLoc` that has no `lines`.
  - With any of `kind`, `author`, `since`, `until` or `as_of` set, only observation lines can be hits.
  - Score: in `words` mode the note's BM25 (title weighted 4, body 1), times 2 for the title hit, times `0.5 + 0.5 * matched / words` for a line. In the other modes the base is 1.
  - Order: score descending, then path and line.
  - `limit: 0` means every hit.
  - A note that is in the vault and not yet in the catalog is not searched.
- Why: The task's wording for hits; a title hit lets a note be found by name.
- How to change it: `search_found`.

## The line filters

- Where: `src/vault/query.rs`, `search_found`, `own_date`, `author_matches`
- Question: What is "the line's own date", and which lines are "valid on" a date?
- Guess made: A line's own date is its observation date, else its stamp date; a line with neither never passes `since` or `until`. A partial date is its whole span, and both bounds are inclusive. `as_of` keeps lines with `valid_from <= day < valid_to`; a line with no `valid_from` is not valid on any day. `author.person` matches no note line. `author.model` with a trailing `*` matches a prefix, and without it the whole name.
- Why: The filter table in contract section 3.
- How to change it: The three functions named above.

## Group keys

- Where: `src/vault/mod.rs`, `search_groups` and `link_groups`
- Question: What is the key of an author group, and where do hits and links without the attribute go?
- Guess made: An author's key is `agent@id`, as a stamp writes it. A hit or link without the attribute (a source line has no category; a relation line has no author; a note-to-note link has no repository) is counted under the empty key. Search groups count every hit, not only the first `limit`.
- Why: Nothing is dropped silently, and the empty string cannot collide with a category or an author.
- How to change it: `search_groups_impl`, `link_groups_impl`.

## Reading a note

- Where: `src/vault/query.rs`, `read_impl`, `Env::named`, `Env::obs_line`
- Question: What does `read` do when the catalog is behind the file, and what are the edges of a span?
- Guess made:
  - The name is tried as a vault path, then as a path without `.md`, then as a title. Several notes with the title is `ambiguous`, with the candidates in path order. File names are not tried.
  - Text, line numbers, checksum and the parsed lines always come from the file as it is now. A file the catalog has never seen is read by its path.
  - From the catalog come only: which write a line came from, where a superseding line closes its validity, whether sources and pointers resolve, and, when the catalog was built from these very bytes, the drift flags. For a note that changed since, drift is computed at once and a line that changed has no `write_id`.
  - `drift` is present for a derived note, possibly empty, and absent for a source. `lines` likewise at `detailed`.
  - A span whose first line is 0, after its last, or past the end is `invalid_argument`. A span that runs past the end is cut. `loc.lines` is absent for an empty file.
  - A path into a dot-directory, through a symbolic link, or to a note over 8 MiB is `not_found`. For a note over 8 MiB the message says that the note is larger than the server reads and that `status` counts it under `vault.skipped.oversize` (audit P1, C-5, owner decision 2026-12-14: the code stays `not_found`, and contract 3.3 says so). `links` answers the same.
- Why: The stub asks `read` to return the file's current checksum so that an append straight after a read works.
- How to change it: The three functions named above.
- Status (2026-12-05, stale-entry pass): on a title that several notes share, `read` answers `ambiguous`, while a link to that title resolves to the first in path order ("How a link target resolves to a note"). The difference is deliberate and still in the code.

## Notes that cite a span of a file

- Where: `src/vault/query.rs`, `notes_citing_impl`
- Question: With `lines` given, does a symbol anchor into the file overlap?
- Guess made: Yes, always, like an anchor to the whole file. Only line-span anchors are narrowed by `lines`. Anchors in lines that are not observations are not listed.
- Why: The catalog holds no line span for a symbol anchor. Looking the symbol up needs the shard, which this function is not given.
- How to change it: Give the function the repository view and intersect with `sym` rows.

## Links

- Where: `src/vault/query.rs`, `note_links`, `code_links`, `links_walk_impl`, `link_key`
- Question: What are the edges of each kind, and in what order?
- Guess made:
  - A relation whose target names no note is not an edge, because an edge needs a location. `read` shows such a target with `resolved: false`. The same holds, since the review pass, for a pointer whose note exists and whose line id no line of that note has: it is not an edge, and `read` shows it with `resolved: false`.
  - An evidence edge runs from each observation line of a write to each code anchor, commit and note in the write's read-set. Tool counts are not edges. The note end carries the checksum as served.
  - Into a note: relations that point at it, and lines whose author was served it. With a `line_id`, only pointers to that line.
  - Into code: anchors at or below the path (and with that symbol), and lines whose author was served such an anchor.
  - A note end carries the catalog's checksum, not the file's.
  - `drift.anchor` is the anchor as written when the file is unchanged since indexing, else rebuilt from its parts.
  - Order: depth, then the `from` end by repository, path and line, then kind, then the `to` end, then name.
  - `links_walk` follows the notes at both ends breadth first for up to 5 hops, reports each link once at the depth it was first reached, and expands each note once. There is no cap besides the depth.
- Why: Contract section 3 names the kinds and leaves the shape of each to the implementation.
- How to change it: The functions named above.

## Where a write is refused, and where it is an error

- Where: `src/vault/append.rs`, `check_note_path`, `locate`, `append_impl`
- Question: Which failures are `refused`, `invalid_argument`, `not_found` or `stale_checksum`?
- Guess made:
  - `refused`: no agent or an unlisted one (checked first); a path that is empty, absolute, not clean (`..`, `.`, empty segment, backslash, control character), not ending in `.md`, under a dot-directory, or under `sources/` in any letter case; any part of the path being a symbolic link, also one that points inside the vault; a file where a directory is needed; a note over 8 MiB.
  - `invalid_argument`: no observation and no relation; more than 50 of either; a malformed `expected_checksum`; `title` or `type` on an existing note; no `title` for a new one; a `title`, `type` or `model` that is not one clean line; and, on a file system that ignores case, a path spelled otherwise than the vault spells it (`field: "note"`).
  - `not_found`: `expected_checksum` given for a note that does not exist.
  - `stale_checksum`, with the current checksum: a checksum that does not match, or none for a note that exists.
  - `internal`: an author record that exists and does not validate or belongs to other fields (an id collision); the lock not obtained in 30 seconds; a file-system failure.
- Why: Contract 3.3 and the stub's ordered list. `type` on an existing note is rejected and not ignored, because nothing is dropped silently.
- How to change it: The three functions named above.
- Status (2026-12-05, stale-entry pass): the `not_found` bullet describes what the caller sees, but not what `vault::append` does: the vault answers `invalid_argument` on `title`, and the `note_append` tool rewrites that one answer to `not_found` (`for_the_caller` in `src/mcp/tools/note_append.rs`; see "`expected_checksum` for a note that does not exist is `not_found`"). Still true on 2026-12-05.

## What makes a line invalid

- Where: `src/vault/append.rs`, `observation_line`, `relation_line`
- Question: Beyond the schema, what does the server check before it writes a line?
- Guess made:
  - Category `x` is refused: it would read back as a checkbox.
  - The text is trimmed; it may not be empty, hold a control character, or exceed 2,000 characters.
  - The text may not hold a provenance tag, `(by:`, `src:[[`, a closing `(date)`, an unsourced marker or `@effective`.
  - Every `code://` in the text must be a well-formed anchor that pins a full commit id of 40 or 64 digits.
  - `sources` and `unsourced` together are refused. `unsourced` is one line without brackets.
  - Every source must resolve to a note under `sources/`, not only one of them. One that resolves to a derived note, or to nothing, fails the line.
  - `effective_to` needs `effective_from` and must be later.
  - The rendered line is parsed again and must read back as exactly what was asked for.
  - The observation date defaults to the writer's `today`.
- Why: The schema's descriptions, plus the rule that what the server writes must be what the reader reads.
- How to change it: `observation_line`.

## Where new lines go in a note

- Where: `src/vault/append.rs`, `insert_block`
- Question: What is "the end of the section", and what is added around the new lines?
- Guess made: The section is the first level-2 heading with exactly that text, outside frontmatter and fenced code, up to the next heading of level 1 or 2. New lines go after its last line that is not blank, whatever that line is (a fenced block inside the section stays above them). A blank line is added before them when the section is empty, and after them when the next line is not blank. A missing section is created at the end of the file, after a blank line; with both missing, Observations comes first. A last line with no line end gets one. A note that uses CRLF gets CRLF. Nothing existing is changed: the result is the original with bytes inserted.
- Why: Contract 4.1, and the note the pipeline fixture shows `note_append` leaving.
- How to change it: `insert_block`.

## One lock per root, at `<root>/.lock`

- Where: `src/vault/append.rs`, `WriteLock`; `src/store/mod.rs`, `Root::write_lock_path`
- Question: How do two writers that expect the same checksum get exactly one success?
- Guess made: Every write holds an exclusive lock on `<root>/.lock` from before it reads the note until the note is renamed into place. The lock is taken as the indexer lease is, and the operating system releases it when the process ends. The file is at the root, outside the vault, so nothing shows up in the owner's git status (unless the vault is configured as the root itself), and outside `index/`, so `rm -rf index/` during a write cannot let a second writer in. A write waits up to 30 seconds for the lock.
- Why: A lock file that is released by the operating system cannot go stale. Decided by the owner (wave 3, D3): until then the file was `index/vault-write.lock`, and deleting `index/` while a write was in flight let a second writer in.
- How to change it: `WriteLock::acquire`. Test: `deleting_the_index_during_a_write_does_not_admit_a_second_writer`.

## How the note lands

- Where: `src/vault/append.rs`, `write_atomically`, `append_impl`
- Question: What makes a write land "whole or not at all"?
- Guess made: Order: author record (if new), log line (flushed to disk), then the note through a temporary file in the same directory (`.<stem>.<session>-<16 random hex digits>.tmp`, an author record's tagged `author` in place of the session, flushed) renamed over it, and then the directory is flushed, so a crash after the call returns cannot bring back the old note (owner decision, wave 3, D3; on Windows, where a directory cannot be opened, the flush is skipped). The log directory is not flushed when a new log file is created in it. A failure after the log line leaves an abandoned log entry and no temporary file. A writer that is killed between creating the temporary file and renaming it does leave the file; the next write to the same note removes it (review pass, `write_atomically`: such a file beside the note is stale, because writers of a root take turns). Only names of that exact shape are removed: the note's own stem, a session of 12 lowercase hex digits or `author`, and 16 lowercase hex digits (audit P0, D-1); a file of any other name, such as `.<name>.draft.tmp`, is not the server's and is kept. The stem is the note's file name, or, when that would make the temporary name longer than 255 bytes, `exograph-` and the first 16 hex digits of the SHA-256 of the file name, so a note whose name is up to 255 bytes long can be written (audit P0, H-21); every file the server writes ends in `.md`, so such a stem is never another file's name. A hosted commit leaves every name of this shape out of what it stages (audit P0, D-9; see "Hosted commits leave out temporary files"). The log directory's month is the UTC month the session started in.
- Why: Contract 5.2. A name that starts with a dot and does not end in `.md` is never taken for a note.
- How to change it: `write_atomically`, `temp_stem`, `is_temp_name_of`, `sync_dir`. Tests: `a_note_written_atomically_has_its_directory_flushed_after_the_rename`, `a_write_removes_only_the_exact_temporary_names_of_its_own_file`, `a_file_with_the_longest_name_is_written_and_its_leftovers_found`.

## Hosted commits leave out temporary files

- Where: `src/mcp/commits.rs`, `commit_vault`; `src/vault/append.rs`, `temp_name_excludes`
- Question: Contract 7.7 stages the whole vault with `git add -A`. A writer killed before its rename leaves its temporary file beside the note until the next write to that note. Is that file committed?
- Guess made: No. The hosted commit runs `git add -A -- .` with two exclude pathspecs, `:(exclude,glob)**/.*.<12 hex>-<16 hex>.tmp` and `:(exclude,glob)**/.*.author-<16 hex>.tmp` (each hex digit a `[0-9a-f]` class), in every directory, whatever the stem. The exclusion is on the command line, never in the vault's git configuration or `.gitignore`. A file of this shape that is already tracked stays as it is: neither a change to it nor its removal is staged. A file of any other name ending in `.tmp` is committed as before (audit P0, D-9).
- Why: A temporary file holds the start of a write that never landed; in the vault's history it would stay for good (7.7). The commit cannot tell which stems are notes, and a name of this exact shape is the server's.
- How to change it: `temp_name_excludes`. Test: `a_commit_leaves_out_the_temporary_files_of_writes`.

## The index after a write

- Where: `src/vault/mod.rs`, `append_and_index`
- Question: The task asks that the catalog reflect the note after a successful append, and a reader process cannot write the catalog.
- Guess made: `append` itself never touches the index. `append_and_index` runs `append` and then, when the caller holds the indexer lease, one vault pass. Without the lease nothing is indexed: `read` serves the file with its current checksum at once, and search and links show the new lines after the indexer process's next vault pass. A failure of the pass is not reported: the write has landed, and failing the call would invite a retry that then meets `stale_checksum`.
- Why: Only the lease holder may write the catalog. The server's indexer should also run `sync_vault` on its poll loop, as the foundation summary already says.
- How to change it: Call `sync_vault` elsewhere, or return the pass's error beside the result.

## The harness string and the model argument

- Where: `src/vault/authors.rs`, `session_author_impl`, `one_line`; `src/vault/append.rs`, `valid_model`
- Question: The client reports its own name and version, and they go into a record that is never rewritten.
- Guess made: Control characters in the client's string become spaces and runs of whitespace collapse; an empty result is absent. `model` must match the schema's pattern or the call is `invalid_argument`. An agent of kind `human` is recorded with a model or harness if one is reported, as the table in 5.1 reads.
- Why: A line break in a client's name must not be able to add a line to a record's frontmatter.
- How to change it: `one_line`, `valid_model`.

## The fixture vault is generated

- Where: `fixtures/vault/`, `tests/vault_fixture/mod.rs`
- Question: How is a fixture with author ids, checksums and line ids kept consistent with the code?
- Guess made: The hand-written half (four sources, four legacy notes, one tampered author record, one abandoned log entry) is text in the test support file. The other half is written by `vault::append` with fixed sessions, times and dates. A test compares `fixtures/vault/` with what the generator writes, and `EXOGRAPH_WRITE_FIXTURE=1 cargo test --test vault the_committed_fixture` rewrites the directory. Its anchors point into `example.test/acme/payments` at an invented commit, so all of them are `unresolved`; drift is tested against a repository the test builds.
- Why: Ids in a hand-edited fixture drift from the code that computes them.
- How to change it: Edit the generator and regenerate.

## Human curation writes and the review inbox

- Where: `src/vault/curation.rs`
- Question: Issue 34 asks for human `#stated` writes, Correct/Supersede drafts, and a review inbox with accept, correct and dismiss. The contract has `note_append`, `[endorsed]` and `[supersedes]`, and no dismiss category.
- Guess made: Every curation write is `mcp::call_tool` of `note_append` with `provenance: stated`, and only a person chain of one may make it. Accept, correct, endorse and triage take the checksum the person was shown; the library does not substitute a fresh read. Accept endorses the line. Correct appends a `[supersedes]` draft. Dismiss endorses the line and the written text begins with `Dismissed`, because the contract has no dismiss category. `append_stated` refuses the categories `endorsed`, `supersedes` and `superseded`, so a review line cannot skip the pointer and drift checks of `endorse` and `apply_correction`. A default accept or dismiss is refused when the line has a drifted anchor. Accept, dismiss or a direct endorse of a drifted line succeeds only when the endorsement text carries a current anchor for every drifted target; otherwise the line is corrected. The inbox is read from the vault files and `vault::drift`, filtered to vaults the caller reads. Review pointers resolve as the index resolves them.
- Why: The inspector must not add a second write path, and a rebuilt index must not revive a cleared item.
- How to change it: The functions of `vault::curation`.

# MCP server

Guesses made while this module was written, folded in from `docs/assumptions/`.

## A call to a tool that does not exist is a tool error, not a protocol error

- Where: `src/mcp/mod.rs`, `call_with`; `src/mcp/server.rs`, `Handler::call_tool`
- Question: The MCP specification suggests a JSON-RPC error for an unknown tool. Contract 3.3 says a failed call returns `isError: true` with an error body. Which one does `tools/call` with an unknown name get?
- Guess made: A result with `isError: true` and `invalid_argument` on the field `tool`, whose message lists the eight tools. `exograph call` prints the same body.
- Why: Clients show a protocol error to the model as an opaque failure. The model made the mistake and is the one who can correct it, so it should read the message. A method the server does not have (`resources/list`) is still a protocol error, `-32601`.
- How to change it: Return `ErrorData::invalid_params` from `Handler::call_tool` when `ToolName::parse` fails.

## How `field` names a missing "one of"

- Where: `src/mcp/rules.rs` (the file header states the rule)
- Question: `invalid_argument` carries one `field`. Which field is wrong when `read` got no target at all, or two?
- Guess made: When one of several arguments must be given and none was, the names joined with `|`: `anchor|repo|note`, `path|commit`, `repo|note`, `observations|relations`. When two exclude each other, the second one in the schema's order (`note` for `repo` with `note`). An argument that does not belong is named itself.
- Why: No single argument is the missing one, and a made-up name such as `target` is not a parameter. The joined form is unambiguous to a program and readable to a model.
- How to change it: The `Error::invalid` calls in `rules.rs`; the tests beside them list every case.

## An argument that does not apply is accepted when it carries its default

- Where: `src/mcp/rules.rs`, `only_default`
- Question: Contract 3.3 makes "an argument that does not apply to the chosen `op`" an `invalid_argument`. A client that writes every parameter out sends `depth: 1` with `op: definitions` and `mode: "literal"` with `op: log`. Is that an error?
- Guess made: No. `depth` (default 1) and `mode` of `history` (default `literal`) are refused outside their `op` only when they differ from the default. Arguments without a default (`symbol`, `lines`, `query`, `group_by`, `name` for `outline`) are refused whenever they are given outside their `op`.
- Why: A default asks for nothing, so there is nothing the server fails to honour (contract rule 5). Refusing it would fail calls that are harmless.
- How to change it: Replace `only_default` by `none_of` in `symbol` and `history`.

## Which arguments go with which `read` target

- Where: `src/mcp/rules.rs`, `read`
- Question: The schema says "exactly one target: anchor; repo with path; repo with commit; or note" and describes `symbol` as "with repo and path". What about `ref`, `as_of`, `lines`, and `path` beside `commit`?
- Guess made: `repo` needs `path` or `commit`; both together are the diff of `commit` limited to `path`, as the description of `path` says. With `anchor` or `note`, `path`, `symbol`, `commit`, `ref` and `as_of` are refused. With `commit`, `symbol`, `ref` and `as_of` are refused. `lines` is allowed with every target.
- Why: An anchor names its own file, span and commit; the vault has no revisions exograph can read; a commit is already one revision. `lines` must work everywhere because `ReadResult.next` is how a caller continues after `truncated`, for a symbol, an anchor or a diff alike.
- How to change it: The three `none_of` calls in `read`.

## `outline` and `blame` take exactly one repository id

- Where: `src/mcp/rules.rs`, `one_repo`, `symbol`, `history`
- Question: `repo` is a list of globs for `symbol` and `history`, but `outline` "lists the symbols of one file, given by one repo and its path" and `blame` reads "one file".
- Guess made: For `op: outline` and `op: blame`, `repo` must hold exactly one entry with no `*`, and `path` must be given. `name` is refused for `outline`. For `op: log`, `symbol` needs `path` ("qualified name inside path"). Whether `path` is a file and not a glob is left to the tool.
- Why: The wording of the descriptions. A glob that happens to match one repository would make the same call valid or not depending on the config.
- How to change it: `one_repo` and its two callers.

## `title` and `type` of `note_append` are checked against `expected_checksum`, not the file

- Where: `src/mcp/rules.rs`, `note_append`
- Question: `title` is "required when creating a note; not allowed otherwise". Creating means the file does not exist, which the validation layer cannot know without reading the vault, and `vault::append` checks `refused` targets before anything else.
- Guess made: This layer refuses `title` and `type` together with `expected_checksum` (the caller says the note exists), refuses a call with no observation and no relation, and refuses `effective_to` without `effective_from`. A call with neither `title` nor `expected_checksum` passes: `vault::append` answers `stale_checksum` when the note exists and `invalid_argument` on `title` when it does not.
- Why: Looking at the file here would report a missing title for a path under `sources/` before the vault could refuse the path, and would send a caller who omitted both in a circle (add a title, be told it is not allowed).
- How to change it: Add the lookup to `note_append` in `rules.rs`, or keep it in `vault::append`, whose doc comment already lists it as step 2.

## How strict the schema validator is

- Where: `src/mcp/schema.rs`, `walk` and `lint`
- Question: The contract names JSON Schema 2020-12. Which reading applies where the letter and client practice differ?
- Guess made: `null` is a value of the wrong type, not an absent argument. A number with no fraction (`20.0`) is an integer and reaches the tool as one. `minLength` and `maxLength` count characters, not bytes. `pattern` is a search with the `regex` crate, anchored only where the pattern says so. `uniqueItems` compares by value, whatever the key order of an object. The first violation found is reported; objects are checked in key order so the answer does not depend on the order a client wrote the keys in. A schema keyword the validator does not know makes loading the definitions fail; it is never skipped.
- Why: JSON Schema's own rules, except that a schema with an unknown keyword is refused outright because a silently ignored constraint breaks contract rule 5. All patterns in `tools-v1.json` mean the same in the `regex` crate as in ECMA-262.
- How to change it: `walk` for the value rules; the `CHECKED` and `ANNOTATIONS` lists in `schema.rs` for the keywords.

## What the read-set records

- Where: `src/mcp/readset.rs`; `src/mcp/mod.rs`, `call_with` and `Ctx::record_served`
- Question: Contract 5.2: "everything the server served to this session before the write ... recorded by the server from its own responses". Which parts of a response are "served", which calls count, and in what order?
- Guess made: Every location anywhere in a successful response, found by shape (with one exception since the review pass: the `to` end of an `anchor` or `evidence` edge of `links`, see "The far end of an anchor or evidence edge is not served"): an object with exactly `repo`, `path`, `commit` (and optionally `lines`, `symbol`) is code; exactly `repo`, `commit` is a commit; `note`, `checksum` (and optionally `lines`, `line_id`) is a note. Code is recorded at the symbol when the location names one, else the line span, else the file. A `resolved` entry, a `Drift.anchor` string and a `status` entry are not locations. Only calls that succeed are counted in `tools`, and all eight tools are counted, `status` and `note_append` included; a write is counted after it returns, so its own log line does not count it. Entries keep the order they were first served in, call by call, and the new entries of one call are added sorted. A note is recorded once per checksum.
- Why: A location in a concise hit is what the session saw, with or without text. Walking the JSON covers every response type, present and future, without one collector per tool. Sorting within a call makes the log independent of field layout.
- How to change it: `take_loc` decides what a location is; `record` decides order and counting; to leave a tool out of `tools`, skip it in `Ctx::record_served`.

## The canonical form of a `code://` anchor

- Where: `src/vault/anchor.rs` (written as `src/mcp/anchor.rs`; moved in the integration, and still reachable as `mcp::anchor`)
- Question: Contract 4.3 says whitespace and `%` are percent-encoded everywhere and `#` inside the path, and nothing else. It does not say what whitespace is, how a character is encoded, what a broken escape means, or how a symbol named `L10` differs from line 10.
- Guess made: Whitespace is Unicode whitespace (`char::is_whitespace`). A character is encoded as its UTF-8 bytes, each `%` and two uppercase hex digits; lowercase is accepted when reading. `#` is encoded in the repository id as well as the path. A `%` not followed by two hex digits stands for itself. A fragment is a line span when its raw text is `L<n>` or `L<n>-L<m>`; a symbol whose name has that form is written with its `L` as `%4C`, which a reader decodes after deciding that the fragment is not a span. A single line is written `#L7`. Not an anchor: no commit of 7 to 64 lowercase hex digits, a fragment without a path, an empty fragment, a span whose first line is 0 or after its last, or bytes that are not UTF-8 once decoded. An unknown repository with fewer than three segments takes all of them.
- Why: Each is the smallest rule that makes writing and reading round-trip for every repository id, path and symbol name (a test runs the product of awkward cases). The read-set and `read`'s `anchor` argument need the rule now; the vault needs the same one.
- How to change it: `src/vault/anchor.rs` only. The vault's note reader, its queries, the read-set and `read`'s `anchor` argument all call it. In the integration it gained one rule from the vault's reader: an empty segment in the repository id or the path (`a//b`, or a `/` with nothing after it) makes the text not an anchor.

## A cursor holds a digest of the heads, and belongs to one call

- Where: `src/mcp/cursor.rs`
- Question: A cursor "expires when an indexed head moves". What is in it, and what if it is presented to another call?
- Guess made: Base64url of a small JSON object: format version, tool name, a 64-bit digest of the call's arguments (all but `cursor`, `limit` and `verbosity`), a 64-bit digest of the indexed heads the call read, an offset, and optional state of the tool's own. A different head digest is `cursor_expired`. A different tool or different arguments, or text that is not a cursor, is `invalid_argument` on `cursor`.
- Why: A list of heads would make a cursor tens of kilobytes at hundreds of repositories. Changing `limit` or `verbosity` between pages is harmless; changing a filter is another call, and paging it from the old offset would silently skip or repeat results.
- How to change it: `FREE_ARGUMENTS` for what may change between pages; `CursorScope::decode` for the answers.

## A repository id that is not configured is `not_found`; a glob may match nothing

- Where: `src/mcp/support.rs`, `expand_repos`
- Question: `repo: ["github.com/acme/paymnets"]` matches no repository. Empty result, or error?
- Guess made: An entry without `*` that matches no configured repository is `not_found`. An entry with `*` that matches nothing selects nothing. The selected ids come back sorted and without duplicates.
- Why: A typing mistake must not look like "no hits" (contract rule 5), while a glob is a filter whose honest answer can be empty.
- How to change it: `expand_repos`.

## What `status` reports as behind, and where its numbers come from

- Where: `src/mcp/tools/status.rs` (the file header has the table)
- Question: Contract 3.2 gives `lag_seconds: number | null` ("0 when up to date; null before the first remote check"), `totals.behind`, and "concise: only repositories that are behind or were named". It does not say how lag is measured, what a repository that was never indexed is, what `totals` cover when `repo` is given, or which ref carries the per-repository counts.
- Guess made:
  - The indexed head is read from each shard's `head` table, the remote's from `repo_ref` in the catalog. A missing or unreadable shard is "not indexed yet", never an error of `status`. A catalog that is not built yet (no file, or an empty database whose schema is still being written) gives no ref states and a `vault` of zeros.
  - Since the P0 audit (H-18), a catalog that is there and cannot be used makes `status` fail, because its `vault` counts are not known and zeros would say the vault is empty: `internal` when it cannot be opened or read (a disk or SQLite error), `not_indexed` when it is damaged or was built by another version and waits to be rebuilt. The contract has no field for "counts unknown", so an error is the honest answer.
  - `lag_seconds` is `null` until the remote was checked, 0 when the remote's head is the indexed one, and otherwise the seconds since the difference was first seen (`behind_since`), at least 1.
  - A configured ref with no indexed head gets an entry under the name the config gives it (`HEAD`), with no `indexed` and a `null` lag, and makes its repository behind.
  - `totals` always cover every configured repository; `repo` only chooses which are listed. `detailed` lists every selected repository.
  - Entries are ordered by repository id, then tracked order. `blobs`, `text_bytes`, `symbols`, `commits` and `skipped` describe the whole shard and stand once, on the entry of the repository's first tracked ref. `skipped.not_utf8` includes paths that are not UTF-8.
  - `author` is what `vault::session_author` returns for a write without a `model` argument, and is absent when the session may not write.
- Why: During a first sync of many repositories the catalog does not exist until the end, and the shards are already there. A lag that is 0 must mean "up to date" and nothing else. Counts per ref would need a reason column the shard does not have. The vault owns author ids, so `status` asks it and computes nothing itself.
- How to change it: `lag_seconds`, `repo_report` and `status` in that file; each rule has a test beside it.

## `status` has no place for a rejected author record

- Where: `src/mcp/tools/status.rs`
- Question: Contract 5.1 says a record whose id does not match its fields "is rejected and reported in `status`". `StatusResult` has no field for it.
- Guess made: Not reported. `vault.defects` counts observation lines only, as its comment in the contract says.
- Why: Any place would be a new field, which is a contract change.
- How to change it: A decision note adding a count to `StatusResult.vault`, then one line in `status`.
- Settled 2026-12-05: `status` reports `vault.rejected_authors`, per vault the caller reads (`docs/decisions/2026-12-05-contract-v2-frozen.md`).

## Tool calls of one session run one at a time

- Where: `src/mcp/server.rs`, `Handler::run`, `SessionCalls`, `CallSlots`
- Question: A client may send several `tools/call` requests at once.
- Guess made: Calls sent at once in one session queue: they wait their turn behind the running call, in the order they came, and are all answered. A hosted session has at most 32 calls waiting; a call sent while 32 wait is answered at once with `refused` (contract 7.4). Over stdio the one client's calls all wait their turn without a bound, as they did before: the client pays alone for what it sends, and clients that send several calls at once (a burst of pipelined requests) are served in full. A waiting call waits on the runtime (a tokio semaphore awaited, not a lock), so it holds no thread; only once it has its session's turn does it ask for one of the process's places, so a call that waits for its session holds no place another session could use. The session's lock is taken only on the blocking thread that runs a call, never on the runtime thread, so `ping`, `tools/list` and every other session are answered while a call waits (audit P1, S-1). Over all the sessions of a process, at most 28 calls other than writes, and 4 writes, hold a blocking thread at once; a call beyond that waits for a place without a thread, and gives its place back only when its thread has ended, so a client that hangs up frees nothing early (audit P1, S-5). A call that is still waiting, for its turn or for a place, gives both up when the client cancels it with `notifications/cancelled`, and the client sees no answer to it at all, as MCP asks of a cancelled request: rmcp drops the answer of a request it saw cancelled, over stdio and HTTP alike, and over HTTP it also unregisters the request's stream when the cancel arrives, so the `POST` stream ends after its priming event with no message. A call that runs is not stopped. A connection that closes is not a cancel: MCP 2025-06-18 says a dropped connection SHOULD NOT be read as one, and rmcp's sessions let a client resume a stream with `GET` and `Last-Event-ID`, which the priming event of each `POST` stream invites. So over HTTP a waiting call whose client hangs up keeps its place in the queue and runs in its turn, and a client that resumes reads its answer; one that never resumes leaves a call that still runs, which the bound of 32 waiting calls per session keeps in proportion. (From 2026-12-15; the fix of S-5 first had a hang-up cancel a waiting call, and a client that resumed read `refused`.) `initialize` neither waits for the session nor takes a thread: it leaves the client's name and version in a slot of its own, and the session's next call records them on its own thread before it runs, so a flood of `initialize` requests in a busy session costs nothing but the slot (audit P1, S-1 and S-5). A client a call names in its `_meta` (protocol `2026-07-28`) wins over what `initialize` said before it.
- Why: A session's read-set and open index files are one state, and a `RepoView` cannot be shared between threads. MCP clients send parallel tool calls (Claude Code does), so refusing a session's second or third call would break them; 32 waiting calls is far more than a client sends at once, and keeps what one session can hold bounded: a waiting call is a small future, and with the caps on sessions a server holds at most 128 times 32 of them. 28 and 4 make 32, the top of the 16 to 32 the audit suggested and far under tokio's 512 threads. Writes run one at a time behind the write lock anyway: four places let the next ones be ready, and the rest wait without a thread, so waiting writes never take the places of reads.
- How to change it: `MAX_WAITING_CALLS`, `MAX_RUNNING_READS` and `MAX_RUNNING_WRITES` in `src/mcp/server.rs`. Giving each call its own `Views` and locking the session only to record the read-set would let a session's calls run side by side. Tests: `parallel_calls_of_a_session_are_queued_without_a_thread_and_all_answered`, `a_waiting_call_that_is_cancelled_or_dropped_gives_up_its_place`, `a_flood_of_initialize_in_a_busy_session_takes_no_thread`, `waiting_writes_take_no_place_of_a_read`, and in `tests/mcp_http.rs` `parallel_calls_in_a_busy_session_all_wait_and_initialize_takes_no_thread` and `a_waiting_call_whose_client_hangs_up_keeps_its_place_and_is_answered_on_resume`.

## Hosted sessions and exchanges have caps

- Where: `src/mcp/http.rs`, `MAX_SESSIONS_PER_LINE`, `MAX_SESSIONS`, `SessionCaps`, `free_descriptors`, `no_room_for_session`, `MAX_LIVE_EXCHANGED`, `Lines`, `Reserved`, `PRUNE_EVERY`
- Question: Contract 7.4 gives the caps on sessions and exchanges. How are they counted, and why these numbers?
- Guess made: Sessions are counted by line, the issued credential at the top of the line of parents, as exchanges are: counted per credential id, each exchanged credential would bring places of its own, and one token holder whose config lets agents act for them could take every place. 32 sessions per line: a client keeps one session, and 32 leave room for a person who runs several agents, for clients that reconnect without ending their old session, which then lives five more minutes, and for the audit's own load tests, which open 25 sessions with one credential. 128 sessions in all: a session that has run a tool holds two file descriptors for its catalog connection, so 128 sessions hold 256, beside at most 128 connections; that fits the common limit of 1,024 descriptors with room for the index and git. The caps also fit the process: at start, before the indexer or anything else opens a file, the server counts the descriptors it has free by opening `/dev/null` until it is refused or has 512 open, then closes them. Sessions may hold half of those, two each, and one line half of the sessions, at least two and one. Under a limit of 256 (the default for a macOS service, and in many macOS shells) that is about 60 sessions and 30 per line, and the server says on standard error how far to raise the limit; the other half is left for connections, the files requests read, and the index and git. That half is not a guarantee: 128 connections each reading a credential file would need it all, so a busy server wants a limit of 1,024 or more. A `POST` without a session id, which may open one, is refused before rmcp sees it when there is no room; so is a request on protocol `2026-07-28`, which opens none, from a line that has its sessions open. A session opened meanwhile by the same line that took the last place is closed again at once. A line's 32 sessions are more than the 28 places for reads (`src/mcp/server.rs`): one token holder running slow searches in all of them keeps every read place busy, and others' reads then wait their turn, without a thread; a cap of read places per line would stop that, and is not made. Each check of the token runs on a blocking thread once it has one of 16 places (`MAX_TOKEN_CHECKS`); a request beyond them waits for a place without a thread. A check normally takes a moment, so 16 are plenty; a credential file that cannot be read (a stuck disk) holds its place until it can, and enough of them hold up every request's check, which the same disk would hold up anyway. The `429` and `503` of a session carry no `Retry-After`, since a place frees whenever a session ends. Exchanges are counted by the issued credential at the top of the exchanged credential's line, which the token check finds anyway. The live exchanged credentials of each line are counted by the server process, from the files when it starts and from its own exchanges since, and again from the files after each prune, so a revoked credential, and those exchanged from it, stop counting within 10 minutes; a place held for an exchange whose client hung up is given back at once. Their `429` says to come back when the soonest of them expires. Expired files are pruned once at start and then every 10 minutes on a blocking thread, never on the path of a request.
- Why: Audit P1, S-2 to S-4: one credential could open sessions until the server ran out of descriptors and refused every good token, and exchanged credentials could exchange again, so one credential fanned out to over a thousand files, each of which every exchange then read on the runtime thread. At 10 exchanges a minute a line reaches 64 live credentials in about six minutes; without the cap an hour's worth would be 600.
- How to change it: the constants. A second hosted server on the same root counts its own exchanges; counting from `credentials/` at each exchange would be exact across processes, at the cost of a directory read. Tests: `sessions_are_capped_per_line_and_in_all`, `sessions_hold_at_most_half_the_free_descriptors_and_a_line_half_the_sessions`, `a_line_has_at_most_so_many_live_exchanged_credentials`, `the_exchanges_of_a_line_of_credentials_share_one_count`, `a_line_of_credentials_may_keep_only_so_many_sessions_open`, `writes_that_wait_hold_no_thread_and_do_not_hold_up_reads`, `a_slow_credential_file_holds_up_no_other_session`, `token_checks_that_wait_hold_a_bounded_number_of_threads`.

## A reader takes the lease over when its holder goes away

- Where: `src/mcp/server.rs`, `Indexer::tick`; `src/mcp/mod.rs`, `Ctx::adopt_lease`
- Question: The process that gets the lease indexes; the rest read. When the indexing process exits, who indexes?
- Guess made: Every reader asks for the lease again at each tick (at most every 5 seconds). The first to get it becomes the indexer: `status` then reports `role: indexer`, and it runs the full first pass before polling.
- Why: Several assistants share a root, and the one that started first is not the one that stays longest. Without this, freshness would end with the first session.
- How to change it: Return early from `Indexer::tick` when the process started without the lease.

## How often the vault is looked at, and what counts as a change

- Where: `src/mcp/server.rs`, `VAULT_CHECK_SECONDS`, `Indexer::check_vault`, `vault_is_current`; `src/vault/summary.rs`, `vault_summary`, `META_VAULT_SUMMARY`; `src/store/indexer.rs`, `index_vault_in`
- Question: The vault is indexed "when its files change (cheap check)". How cheap, and how often?
- Guess made: Every tick, which is `[fetch] poll_seconds` capped at 5 seconds, the indexer lists the path, size and modification time of every `.md` file outside directories whose name starts with a dot, and of every file under `vault/.exograph/`. When the list differs from the last one indexed it runs `sync_vault`. A successful `note_append` in the same process wakes the indexer at once. File contents are not read by the check.
- Why: A reader process can append to the vault and cannot index it, so the indexer has to notice by itself. An append always changes the size. An edit that keeps the size within the same clock tick of the file system would be missed until the next change.
- How to change it: `VAULT_CHECK_SECONDS` for the pace; `vault_summary` for what is compared.
- Changed 2026-12-14 (audit P1, C-7, C-8): the list also holds each file's change time and inode number (on Unix), so a rewrite that keeps the size and puts the old modification time back (`cp -p`, `tar -x`, a restore) is seen, and so is a note made readable again. The summary a vault pass started from is stored in the catalog, in the same transaction as the rows (`meta` key `indexed_vault_summary`; it holds times, so it is state, not part of rebuild equality), and the indexer compares the files with that, not with a copy in its memory. A catalog deleted under a running server has no summary, so the next tick fills it again, also in a root without repositories; `exograph sync` stores it too, so a server started after it does not index the vault again. Tests: `a_deleted_catalog_is_filled_again_and_a_same_size_rewrite_is_seen`, `a_same_size_rewrite_that_keeps_the_mtime_changes_the_summary`, and the audit reproducers `a_deleted_catalog_is_refilled` and `a_same_size_edit_that_keeps_the_mtime_is_reindexed` in `tests/audit_p1_06.rs`.

## What happens to index work when the client disconnects

- Where: `src/mcp/server.rs`, `serve`, `close_running`, `close`, `SHUTDOWN_GRACE`, `CALLS_GRACE`, `WRITE_GRACE`, `Indexer::sync`
- Question: "Clean shutdown when stdin closes", and the first sync of a large root can take many minutes.
- Guess made: First the tool calls still running, or still waiting their turn, are waited for, up to `CALLS_GRACE` (35 seconds: a write's 30-second wait for the write lock and a margin). Each is counted from when it arrives until its blocking thread is done, after rmcp has stopped waiting for it, and the runtime goes on running during the wait, so a call that waits its turn gets it and runs (`close_running`). The cancel rmcp gives every unanswered request after the end of input is not the client's, so it takes no waiting call out of its queue; a hosted server answers any further request on a connection it had with `503`. Then the root's writes are closed (`store::WriteGate`): a write that takes the lock later refuses before its first byte, and one under way is waited for up to `WRITE_GRACE` (10 seconds). Then the indexer is told to stop, checks for that before each repository, and is waited for up to 3 seconds; git it runs is killed. Then the process exits with status 0, whatever the indexer is doing. SIGTERM and SIGINT run the same steps (audit P1, C-1 and C-10; the owner allowed tokio's `signal` feature on 2026-12-14), and the hosted server then commits once more. A second signal during the wait does not cut it short; SIGKILL does. A client that closes its side before `initialize` is not an error either. A first pass that failed is tried again at the pace of the poll, not at every tick.
- Why: Clients kill a server that outlives its pipes, and service managers send SIGKILL some seconds after SIGTERM, so the waits are bounded. Every index write is one SQLite transaction and `rm -rf index/` is always safe, so an interrupted pass costs only its own repetition. A write is the one thing that must not be cut in two. rmcp writes the answers of calls that end within its fixed 5 seconds after the end of input and no later, so a write that ends later is made but not answered; wrapping the transport to hold the end of input back (audit P1, 1.3 option C) was not done.
- How to change it: `CALLS_GRACE`, `WRITE_GRACE`, `SHUTDOWN_GRACE`; to wait without limit, join the indexer thread. Tests: in `tests/mcp_stdio.rs` `a_write_running_at_the_end_of_input_is_finished_before_the_process_exits` and `a_write_waiting_its_turn_at_the_end_of_input_is_made_before_the_process_exits`, in `tests/mcp_http.rs` `a_write_waiting_its_turn_at_a_signal_is_made_and_committed_before_the_exit`.

## Open index files are kept, at most 32 repositories at a time

- Where: `src/mcp/views.rs`
- Question: A reader "reopens/reattaches as index files change". When does a session look, and how many files does it keep open?
- Guess made: A repository's shard and mirror stay open between calls. Before each use the shard file's size, modification time, device and inode, the mirror's `HEAD` file, and the shard's head table are compared with what the view was opened with; any difference reopens it. The same goes for the catalog. The 32 most recently used repositories stay open.
- Why: Opening hundreds of SQLite files and git repositories per call is the slow part of a narrow query, and a deleted index would otherwise be read from its unlinked file for ever. The default limit of open files is 256 on macOS, and each open repository holds several.
- How to change it: `MAX_OPEN`; `stamp` for what identifies a file.

## A panic inside a tool is an `internal` error

- Where: `src/mcp/mod.rs`, `call_with`; `src/mcp/server.rs`, `run_tool` and `Indexer::run`
- Question: gix can panic on odd input. What does the caller get, and does the server survive?
- Guess made: The call fails with `internal` and the panic's message, the session's open index files are closed so the next call opens them again, and nothing is added to the read-set. A panic during an index pass is logged and the next tick runs. The panic message itself is also printed to standard error by Rust's default hook.
- Why: One odd file must not end the session of a client that did nothing wrong.
- How to change it: Remove the `catch_unwind` in `call_with`.

## What the server says about itself, and what it logs

- Where: `src/mcp/server.rs`, `Handler::get_info`, `log`
- Question: Which capabilities, protocol versions and instructions does `initialize` return, and what goes to standard error?
- Guess made: Server name `exograph`, the crate's version, the `tools` capability without `listChanged`, no `instructions`, and every protocol version rmcp 3.12 knows (2024-11-05 to 2026-07-28; the last has no `initialize` and names the client in each request's `_meta`, which is read on every `tools/call`). Standard error gets one line per event, prefixed `exograph: `: the role at start, each repository indexed, each failure. There is no log level.
- Why: The tool list never changes while a process runs. The contract forbids the server to write prose, so it sends no instructions of its own.
- How to change it: `get_info`; override `supported_protocol_versions` to narrow the versions.

## No tool is a placeholder any more

- Where: `src/mcp/tools/mod.rs`; `src/mcp/mod.rs`, test `every_tool_answers_for_itself_on_an_empty_root`
- Question: What did a tool answer before its stage was built, and what is left of that?
- Guess made: Nothing is left. While seven tool files were placeholders they answered `not_indexed` with the message `tool <name> is not implemented yet`. All eight are implemented now, `not_implemented` is deleted, and the test that accepted that message asks every tool on an empty root and accepts only an answer or `not_found`, `not_indexed` or `refused` from the tool itself.
- Why: A message that no code path can produce should not be something a test tolerates.
- How to change it: Not applicable.
- Status (2026-12-05, stale-entry pass): not a guess; kept as a record of a change.

## `mcp` has no version constant

- Where: `src/mcp/`
- Question: The other modules switch their indexing on by changing a constant that starts with `none/`.
- Guess made: Nothing to change. `mcp` writes no index rows; `status` is on as soon as the binary is built.
- Why: The constants exist to rebuild index files when a parser changes.
- How to change it: Not applicable.
- Status (2026-12-05, stale-entry pass): not a guess; kept as a record. Still true: `mcp` writes no index rows.

## Host and Origin are checked after the token, and rmcp checks them again

- Where: `src/mcp/http.rs`, `refused_host_or_origin`, `hosts_served`, `serve_http`
- Question: Contract 7.4 (audit P1, C-11 to C-13) has every route check `Host` and `Origin` before any path. Does that come before or after the token, and does rmcp's own check on `/mcp` stay?
- Guess made: After the token and its chain are checked, before the path is looked at. A request without a good token gets the one `401` whatever its `Host` or `Origin`, so a CORS preflight from a page still gets `401` without CORS headers, and the failed-attempt counts do not depend on `Host`. The `Host` value must be a name (letters, digits, `-` and `.`), an IPv4 address or a bracketed IPv6 address, with at most a numeric port; anything else, two `Host` headers or none is `403`. The `403` does not repeat the `Host` it refused, and nothing is logged for it. rmcp keeps its check on `/mcp` and is given the same names (`with_allowed_hosts`) and an Origin check that refuses every value (`enforce_origin_validation`); exograph's check is as strict or stricter, so rmcp never refuses what exograph let through.
- Why: The token is the first barrier and its answer must stay the same for every bad token; the `Host` and `Origin` check is the second line of defence. Keeping rmcp's check costs nothing and still holds if a future change routes a request to rmcp another way.
- How to change it: Move the call to `refused_host_or_origin` in `Hosted::route` above the token check; drop the two calls on `StreamableHttpServerConfig` in `serve_http` to leave the check to exograph alone.

## The last guard of the answer cap

- Where: `src/mcp/support.rs`, `fit_answer`, `LOCATION_KEYS`; `src/mcp/mod.rs`, `call_with`; `src/error.rs`, `Error::to_json`
- Question: Contract 3.2 cut content strings and then the longest top-level list, keeping one item. One observation line with a long unsourced marker or thousands of sources was never shortened, and `read` at `detailed` answered 300,942 bytes with `cut: true` (audit P1, C-2). Which strings may a last step shorten, what if nothing is left to cut, and does the cap cover errors?
- Guess made: After the two steps of 3.2, every string is shortened by the same rule except those under the keys a client passes back: `repo`, `path`, `commit`, `symbol`, `note`, `checksum`, `line_id`, `vault`, `cursor`, `id`, `write_id`, `anchor`, `head`, `ref`, `parents`, `stopped_at`, `key` (a group key) and `node`. Then the longest list anywhere with two items or more loses its tail, up to 64 times. An answer still over the cap is refused with `invalid_argument` on `arguments`, and nothing is served. The owner decided on 2026-12-14 that the cap covers error answers: in an error answer over the cap, a message, field or reason over 4 KiB keeps its first 4 KiB (less up to three bytes, to end on a character boundary) and `...`, and `candidates` lose their tail. An error answer within the cap is left whole, however long its message.
- Why: The earlier steps keep their order, so an answer they could fit is cut as before. A shortened location would send the client to the wrong place; a refusal says what to do.
- How to change it: `LOCATION_KEYS`, `LIST_ROUNDS`, `ERROR_TEXT_KEEPS`. Tests: `strings_and_lists_below_one_item_are_cut_too`, `an_answer_that_cannot_be_cut_to_the_cap_is_refused`, `an_error_answer_is_bounded`.

# Bringing the five modules together

Guesses made in the pass that merged `text`, `syntax`, `history`, `vault` and `mcp` and
wired them to each other. The per-module files under `docs/assumptions/` were folded into
the sections above this one and deleted; where this pass changed what an entry says, the
entry says so.

## Every stage always runs

- Where: `src/store/indexer.rs`; `SyncReport` in the same file; `report_json` in `src/main.rs`
- Question: Each module was switched on by a version constant that no longer starts with `none/`. With all four set, what becomes of the switch?
- Guess made: It is deleted. `is_ready`, the `STUB` branches and `SyncReport.skipped_stages` are gone; the indexer calls text, syntax, link, history, the cross-repository pass, identities and owners, and the vault pass unconditionally. `sync_catalog`, `sync_vault` and `SyncReport.vault` give `VaultStats`, not an `Option`. The `sync` command's JSON loses `skipped_stages` and its `vault` is never `null`. The injected defaults follow: `history::default_extractor` and `vault::default_extract` are `syntax::extract`, `text::IndexSyntax` calls the syntax module for a content outside the index, and `status` asks the vault for the session's author.
- Why: The foundation's own entry says to delete the branches once the constants are set. A switch that nothing tests in its "off" position would rot, and a report that could say "skipped" about a stage that ran would be wrong.
- How to change it: To build without a stage again, its calls in `sync_repo` and `sync_catalog` are the places; nothing else knows.

## One implementation of the anchor rule

- Where: `src/vault/anchor.rs`; `pub use crate::vault::anchor` in `src/mcp/mod.rs`
- Question: The vault read `code://` anchors with its own parser and the server wrote and read them with another. They agreed on the contract's examples and differed on the edges. Which reading wins?
- Guess made: The server's implementation, moved beside `vault::Anchor` and `vault::Fragment`, plus the vault's rejection of empty segments. In particular:
  - The repository id is percent-decoded before it is matched against the configured ids, and percent-encoded when written. (The vault matched it raw and never encoded it.)
  - A fragment that has the form of a line span is one. `#L0` and `#L5-L2` are therefore not anchors. A symbol named like a span is written with its first letter encoded (`#%4C10`) and read back as a symbol. (The vault read the odd spans as symbol names, and decoded before deciding, so `%4C10` was line 10.)
  - An empty fragment (`a.rs#@<commit>`) is not an anchor. (The vault read it as the whole file.)
  - Bytes that are not UTF-8 once decoded make the text not an anchor. (The vault replaced them.)
  - An empty segment (`a//b`, `repo/@<commit>`) makes the text not an anchor. (The server accepted both.)
- Why: Writing and reading must round-trip, because the read-set written by the server is read back by the vault from the write log; the server's rule was built and tested for that. Where the grammar of contract 4.3 is not met, "not an anchor" is the answer that cannot point at a wrong location: the line then counts as having no evidence, which `status` reports as a defect.
- How to change it: `parse` in `src/vault/anchor.rs`; the cases are named one by one in its tests.
- Known gap: `link.fragment` stores a symbol's qualified name as it is, so a symbol that is really named `L10` reads back from the catalog as line 10 (`Fragment::from_text`). The anchor text in the note and in every tool answer built from the note is right; only an anchor rebuilt from the catalog row alone is not.

## The pipeline test's copy of `fixtures/vault`

- Where: `tests/pipeline.rs`, `rewritten_fixture_vault` and `write_vault`
- Question: The anchors of `fixtures/vault` pin a commit that exists nowhere, so every one of them is `unresolved`. The end-to-end test needs them to resolve.
- Guess made: The test copies the committed fixture into its root's vault with the fictional commit replaced by the first head of the fixture repository `payments`, which now holds the files those anchors name. An anchor is part of its line, so the line's id changes; pointers at such a line are rewritten to the new id, repeatedly until nothing changes, in the notes and in the write log alike. The `before` and `after` checksums in the log, and the checksums in its read-sets, are left as the fixture has them. The notes the test already wrote are added on top; the two share the author record `015ee0e9` and a source note title.
- Why: A write counts when its lines are still in the note, and the index never compares the log's checksums with a file, so the copy keeps exactly the fixture's writes: the test asserts one rejected author record, one abandoned write and no pointer that resolves to no line.
- How to change it: `rewritten_fixture_vault`.

## The answers compared are the modules' and the tools'

- Where: `tests/pipeline.rs`, `module_answers` and `tool_answers`
- Question: KICKOFF rule 8 asks for identical answers after a rebuild. While seven of the eight tools were placeholders their answers compared equal and proved nothing.
- Guess made: The rebuild and incremental tests compare the answers of the modules' own query functions, as JSON: code search with its symbol decoration, definitions, references, callers, callees, outlines, the descriptors `map` is made of, log, activity, blame, churn, commit search and diffs, and for the vault search, read, links and reverse citations. About 230 questions on the fixture. Since the tools exist the same tests also compare the tools' own answers; see "What the pipeline test asks of the tools" under the integration pass.
- Why: These functions are what the tools serve, and they are asked with larger limits than a tool allows.
- How to change it: The list in `module_answers`.

## A pinned commit that only an old mirror still holds

- Where: `src/vault/drift.rs`; see "The pinned commit only has to be in the mirror, not reachable" in the vault section
- Question: After a forced push, a mirror that saw the old commit still holds it until git prunes it; a mirror cloned afterwards never had it. An anchor that pins such a commit resolves in the first root and is `unresolved` in the second. Is that a difference the rebuild rule forbids?
- Guess made: No, and it is left as it is. Mirrors are truth (contract rule 1), and the two roots hold different truth; deleting `index/` and rebuilding from the same mirror gives the same rows. The fixture of `tests/pipeline.rs` pins no rewritten commit, so the test that compares a followed index with a fresh root does not meet the case.
- Why: Making the answer independent of unreachable objects needs a reachability walk from every ref of the mirror on each vault pass.
- How to change it: Resolve a pinned commit only when the shard's `commits` table has it, or a walk from the mirror's other refs reaches it.

## Edge lookups by destination name their index

- Where: `src/syntax/query.rs`, `ref_count` and the incoming side of `edges_at`; `src/text/rank.rs`, `hits`
- Question: On the first real repository (memchr: 43,896 edges on one ref) the outline of every file took 4.3 s and a code search with 20 hits 19 ms. SQLite answered "edges that point at this symbol" by walking every edge of the ref through the primary key, although the contract's `edge_dst` index covers the three columns asked for.
- Guess made: The three queries say `FROM edge INDEXED BY edge_dst`. Measured after the change, same machine and index: the outlines 26 ms, the search 5.5 ms.
- Why: The planner has no statistics for a shard, and running `ANALYZE` would add tables the rebuild comparison would have to explain. `edge_dst` is in the contract DDL, so the name can be relied on; a shard without it fails these queries loudly instead of slowly.
- How to change it: Drop the hint if shards are ever analyzed. `tests/real_root.rs` (ignored; needs `EXOGRAPH_REAL_ROOT`) prints the timings.

# The `search` tool

Guesses made while `src/mcp/tools/search.rs` was written, folded in from `docs/assumptions/tool-search.md`. Where the pass that merged the seven tools changed what an entry says, the entry says so.

## Scores of different scopes are made comparable by dividing by the best of each scope

- Where: `src/mcp/tools/search.rs`, `normalise` and the sort in `attempt`
- Question: The four scopes score in different units (code: a BM25 over lines with boosts; notes: SQLite's `bm25` in `words` mode and 1 otherwise; commits: `bm25` or a count of matching lines; diffs: a count of changed lines). The contract wants one list ordered by score.
- Guess made: The score in the response is the hit's raw score divided by the best raw score of its scope in this call (over every repository and before paging), rounded to four decimals. So 1 is the best hit of each scope, and 0.25 a hit a quarter as strong as the best of its own scope. This is done always, also for a call with one scope. A scope whose best raw score is not positive has every hit at 1. Within a scope the order of the module is kept, except that hits whose rounded scores are equal go by repository, path and line.
- Why: It needs no constant that relates the units, it keeps the gaps inside a scope (a definition far ahead of mentions stays far ahead), and it is a function of the hits alone, so a rebuilt index gives the same numbers. Reciprocal-rank fusion was the other candidate; it throws the gaps away and turns the first page into a strict round robin.
- How to change it: `normalise` for the formula. For rank fusion, replace the score by `1 / (k + seq)` there; `Entry.seq` is already the place in the scope's own order.

## What the merged score does not fix

- Where: `src/mcp/tools/search.rs`, `attempt`
- Question: What stays uneven after the division?
- Guess made: Nothing more is done. Three things are known: (1) the best hit of every scope ties at 1, so the first page starts with one hit of each scope (and with every line that ties with it); (2) the vault module gives every matching line of one note the same score for a one-word query, so the lines of the best note all score 1 and come before the second-best code hit; (3) commit messages are ranked by each shard's own `bm25`, whose scale depends on how common the word is in that repository, and the division is by the best of all repositories together.
- Why: Each would need a ranking rule of its own (a per-note decay like the text module's per-file one, or shared statistics for commits), and there is no evaluation set yet to tune one against.
- How to change it: (2) a decay per note in `ready`, by the hit's place among the hits of its note; (3) divide per repository instead of per scope by calling `normalise` on each repository's hits.

## Where a note and a commit stand among equal scores

- Where: `src/mcp/tools/search.rs`, `Entry::place` and the sort in `attempt`
- Question: The order is "score descending, then repository, path and line ascending". A note has no repository, a commit no path and no line.
- Guess made: A missing part sorts as empty, before any value. Among equal scores: notes first (by vault path, the note as a whole before its lines), then by repository, and inside one repository commits before code. What is still equal goes by scope in the order `code`, `notes`, `commits`, `diffs`, and then by the order the scope's module gave, which for commits is newest first.
- Why: The contract's sentence read literally, with a total order behind it.
- How to change it: `Entry::place`; returning `"\u{10ffff}"` as the repository of a note puts notes last.

## The whole list is computed on every call, and a cursor is an offset

- Where: `src/mcp/tools/search.rs`, `attempt`
- Question: How does a later page continue a list that is merged from four sources?
- Guess made: Every call searches every selected scope and repository in full, sorts, and cuts the page at the cursor's offset. The cursor is `mcp::cursor`'s: it belongs to the call's arguments (all but `cursor`, `limit` and `verbosity`) and to the heads of the repositories the call read, at the ref it read them at. A search that reads no repository (`scope: ["notes"]`) has a cursor that never expires. A note edited between two pages does not expire a cursor either: the vault has no head, and the hit's `checksum` shows the change.
- Why: A ranked list has no natural key to continue from, and the history module's own note on paging says the caller asks again and drops the first items. The cost of a page is the cost of the first.
- How to change it: Keep the ranked list in the session between pages, or add a digest of the vault to the heads given to `CursorScope::new`.

## Detailed fields of notes and commits are built for every hit, not only for the page

- Where: `src/mcp/tools/search.rs`, the `NoteQuery` and `CommitQuery` in `attempt`
- Question: `vault::search` and `history::search_scan` build `line` and `commit` inside the search. The page is only known after the merge.
- Guess made: At `detailed` both modules are asked for detail on all their hits, and the page is cut afterwards. Code is different: `text::hits` is called for the lines of the page only.
- Why: No second query is needed and the two modules stay unchanged. Measured only on the fixtures; on a query with thousands of note or commit hits a detailed call will be slower than a concise one.
- How to change it: Search concise, then ask the module again for the hits of the page (for a note: the same query with `path` set to the note).

## A skipped scope is not searched, and how `skipped` names a filter

- Where: `src/mcp/tools/search.rs`, `Plan::unmatched`
- Question: What exactly goes under `skipped`, and in what order?
- Guess made: One entry for every pair of a scope the call asked for and a given filter that the table of contract section 3 marks with a dash. A scope with at least one entry is not searched. `filter` is the argument's name. Three refinements of the table: an `author` filter with `person` cannot match a note line (`author.person`); one with `id` or `principal` cannot match a commit (`author.id`, `author.principal`, the first that applies); `since`, `until` or `as_of` given as a commit or a ref cannot match a note line. Entries are ordered by scope (`code`, `notes`, `commits`, `diffs`) and then by the table's order of filters, with `group_by` last. The field is absent when nothing was skipped. With the default scope, `repo` or `ref` therefore always skips `notes`.
- Why: "Nothing in that scope can match, and the response names the scope and the filter."
- How to change it: `Plan::unmatched`.

## `kind` is one list read by two scopes

- Where: `src/mcp/tools/search.rs`, `attempt`
- Question: `kind` is symbol kinds for code and categories for notes. Does `kind: ["function"]` skip notes?
- Guess made: No. The same list goes to both scopes; notes have no line of category `function`, so they give no hit, and nothing is reported.
- Why: The table gives both scopes the attribute, and the tool cannot tell a symbol kind from a category.
- How to change it: Split the list in `Plan::of` by the known symbol kinds.

## A `When` as notes read it

- Where: `src/mcp/tools/search.rs`, `NoteWhen`
- Question: For notes, `since`, `until` and `as_of` compare dates. A `When` may also be an RFC 3339 time, a commit or a ref.
- Guess made: A date is that day. A time is the day it falls on in UTC. A commit id or a ref name says nothing about a note line: the scope is skipped for that filter (above). A partial date (`2026`, `2026-09`) is not a date here, as everywhere else for a `When`. Notes add nothing to `resolved`, which has no shape for a date without a commit.
- Why: A commit belongs to one repository and a search may span many, so "the date of that commit" has no single answer.
- How to change it: `NoteWhen::of`.

## A `When` that does not resolve in a repository

- Where: `src/mcp/support.rs`, `WhenArg::resolve`, `WhenArg::check`, `resolved_rev` (moved there from the tool in the integration pass, so that `history` reads its bounds the same way)
- Question: A call covers many repositories. A date may be older than a repository; a commit id belongs to one of them.
- Guess made:
  - A date never fails. Where no commit is old enough: as `until` or `as_of` the repository has nothing in range and gives no hits; as `since` the range starts at the beginning. Either way the repository has no `resolved` entry for that argument.
  - A commit or a ref that a repository does not have: that repository gives no hits in the scopes that use the argument. If no selected repository has it, the call is `not_found`.
  - `since` or `until` at a commit the mirror has and the index does not describe is `not_indexed` when a tracked ref's mirror tip reaches it, and gives that repository nothing in range when none does (so the call is `not_found` if no repository has it, GC-6).
  - `as_of` at a commit a tracked ref's mirror tip reaches but the index does not describe is searched from git, and its `resolved` entry carries a tracked ref that reaches it, the call's own first (`tracked_ref_reaching`). One no tracked ref reaches is treated as absent (GC-6).
  - An argument no searched scope uses is not looked up, so it cannot fail and has no `resolved` entry (`since` with `scope: ["code"]`).
- Why: "Before this repository existed" is an empty answer, a mistyped ref must not look like one, and the text module already searches any commit a mirror has.
- How to change it: The match in `WhenArg::resolve`. `history` goes through it too.
- Status (2026-12-05, stale-entry pass): where this entry and "What a `When` resolves to" differ, this one is what a tool call does: the tools go through `WhenArg::resolve`, which wraps `history::resolve_when` and changes its answer in the cases listed above.

## `ref` is a condition on hits

- Where: `src/mcp/tools/search.rs`, the repository loop in `attempt`
- Question: `ref: "release"` over many repositories, some of which do not track it.
- Guess made: A repository that a glob or the default selected and that does not track the ref is left out. A repository named outright in `repo` that does not track it is `not_found`, and so is a ref none of the selected, indexed repositories tracks. `resolved` has one `ref` entry per repository that answered, after the `When` entries. Without `ref`, each repository is searched at its first tracked ref and nothing is listed.
- Why: The contract calls a search filter a condition on hits; an error would make `ref` unusable across repositories with different branch names. The `not_found` for a named repository and the `ref` entries were added in the integration pass: `symbol` already did both, and with the entries a caller sees which repositories the answer covers.
- How to change it: The `find_head` in the loop, and the `resolved_ref` call below it.

## What is not indexed yet

- Where: `src/mcp/tools/search.rs`, `attempt`
- Question: A repository that has not been fetched or indexed; a vault before the first sync.
- Guess made: What the caller names must be answerable: a repository named in `repo` without `*` that has no index is `not_indexed`, and so is `scope` written out with `notes` while there is no catalog. What is selected by default is searched where an index exists: other repositories without an index are left out, and the default scope on a root without a catalog gives no note hits. A call that then finds nothing at all is `not_indexed`, naming what was left out (changed in the acceptance pass; see "Nothing found is not an answer while something is unindexed"). `status` is where the missing index is reported.
- Why: One unfetched repository among hundreds must not fail every search. `history` decides the other way; see "A repository that is not indexed" under the integration pass.
- How to change it: The two `Err(Error::NotIndexed(_)) if ...` arms, and the two `found_nothing_yet` calls.

## A scan of commits or diffs that reaches its cap is an error

- Where: `src/mcp/tools/search.rs`, after `history::search_scan`
- Question: The history module stops after 20,000 messages, 5,000 changed paths or 256 MiB and says `truncated`. `SearchResult` has no field for it.
- Guess made: The call fails with `not_indexed` and a message that names the repository and asks for `repo`, `path`, `since` or `until`. No partial list is returned.
- Why: A ranked list over part of the range looks complete (rule 5). `more: true` without an end would make a client page for ever. `scope: ["diffs"]` over a whole large repository will therefore usually need a range.
- How to change it: Return the partial list there once the contract has a flag for it.
- Status (2026-12-05, stale-entry pass): still the behaviour of `search` (`scan_was_cut` in `src/mcp/tools/search.rs`). `history`'s `pickaxe` reports the same kind of cut the other way, as `more: true` with a cursor ("A pickaxe scan that was cut has no field of its own"). The two are reconciled as follows: a `search` page is ranked across the whole range, so part of the range would rank wrongly and look complete, while `pickaxe` pages in commit order, so a cursor that resumes where the scan stopped is an honest page. The "`more: true` without an end" objection above does not apply to `pickaxe`, whose cursor always moves on.

## `group_by`

- Where: `src/mcp/tools/search.rs`, `Grouping` and the grouping branches of `attempt`
- Question: What is a group for each scope, what is its key, and what happens to a scope without the attribute?
- Guess made:
  - The key is the value the filter of the same name compares: `repo` the repository id; `path` the repository path, the vault path, or a changed path, without a repository in front; `lang` `blob.lang`; `kind` the kind of the symbol the line defines, or the category of the note line; `author` `agent@id` for a note line and `Name <email>` after mailmap for a commit, which `author.person` accepts back.
  - A scope without the attribute (`repo` and `lang` for notes; `lang` and `kind` for commits and diffs; `author` for code) is named under `skipped` with the filter `group_by`, is not searched, and adds to no group.
  - A hit that lacks the attribute inside a scope that has it is counted under the empty key: a file with no language, a line that defines nothing, a note hit that is not an observation line, a commit that changed no path. The text module's key `none` for these is mapped to the empty key.
  - A commit hit counts once under each path it changed (that the `path` filter matches), so the counts of `path` groups can add up to more than the number of hits. A commit that is a hit in both `commits` and `diffs` counts twice, as it is two hits.
  - Counts of the same key from different scopes and repositories are added. Groups are paged with `limit` and `cursor` like hits.
- Why: One rule for filters and groups, and no key that could be a real category (`none` can be one).
- How to change it: `Grouping::applies` for the table, `NO_KEY` for the empty key, the `Grouping::Path` arm for how a commit is counted.

## An index that changes during a call

- Where: `src/mcp/tools/search.rs`, `run`, and the head check before `text::hits`
- Question: The indexer writes on its own thread. A head can move between the search of a repository and the reading of its page of hits, which uses row ids of the first.
- Guess made: Before the hits of a repository are read, its head row is compared with the one it was searched at. If it differs the whole call starts over, at most three times, and then answers `not_indexed`.
- Why: Row ids of one version of a shard mean nothing in the next.
- How to change it: `ATTEMPTS`.

## A notes search ranks hits in a few bytes each, and at most 100,000 of them

- Where: `src/vault/query.rs`, `scan`, `rank`, `build`, `MAX_RANKED_HITS`, `NoteRanking`; `src/vault/mod.rs`, `search_ranking`, `search_build`; `src/mcp/tools/search.rs`, `attempt`
- Question: The notes search built a full hit (locations, the author, at `detailed` the parsed line) for every matching line, and kept every note it parsed, before it sorted and cut to the page: 2,000 ordinary notes (23 MB) peaked at 858 MB for one hit (audit P1, U-2). The score of a hit depends on every note found (the full-text rank of its note, and with partial matches the best score), so a fixed top list cannot be kept while the notes are read.
- Guess made: The scan keeps each hit as a score, a note number, a line and a word count (24 bytes), and lets each note go once it is looked through. When the scan is over the hits are scored, put in the order of the answer (each score its share of the best, rounded as `normalise` does, then vault, path and line). The search tool merges them, still in that compact form, with the hits of the other scopes, cuts the page, and builds only the notes hits that land on it (at most `limit`, whatever the offset), from their notes read again; a note whose checksum changed meanwhile makes the call start over, like a moved head. The rest are counted for `more`. A scan that meets more than 100,000 hits stops there, ranks what it met, and the answer adds `partial: [{vault, note}]` naming the note it stopped in (contract 3.2, rule 75). The order and pages of an answer under that bound are what they were. Grouping counts as the scan goes and has no such bound.
- Why: 100,000 hits take about 2.4 MB in the ranking and about 6.4 MB as entries of the merged list (64 bytes each); a page builds at most `limit` hits, so a deep cursor costs no more than the first page; a query that matches more lines than that is not a question a person or an agent reads to the end, and the answer says so instead of swapping. A two-pass scan (rank the notes, then read their lines) would keep the top list exact without a bound but read every note twice.
- How to change it: `MAX_RANKED_HITS`. Tests: `search_ranking_tests` in `src/vault/query.rs`; `a_note_search_does_not_hold_every_matching_line` in `tests/audit_p1_07b.rs` measures the memory of the built binary.

## Edits outside the tool's own files

- Where: `src/history/search.rs`, `author_keys`; `src/history/mod.rs`, `author_keys`
- Question: Grouping commit hits by author needs the author after mailmap, which no public function of the history module gave for a list of commits.
- Guess made: One new function, `history::author_keys(view, head, commits)`, returning `Name <email>` per commit through the `.mailmap` at the head, with a unit test. Nothing existing was changed.
- Why: The mailmap reader and the key format are private to the module, and copying them would make two rules.
- How to change it: Remove it together with the `Grouping::Author` arm for commits.

## Control characters separate the words of a `words` query

- Where: `src/text/mod.rs`, `query_words`, used by every scope (`Pattern::regexes`, the trigram plan, the notes and commit full-text queries)
- Question: A `words` query is split into words, and the contract does not say on what. A NUL inside a word reached SQLite inside a full-text phrase, whose parser stops at the NUL, and the call failed as `internal` (audit P1, C-4).
- Guess made: Words are the runs between whitespace and control characters (`char::is_control`), so `wid\u0000get` searches for `wid` and `get`, in every scope. A query of control characters only is empty, `invalid_argument` on `query`. `literal` and `regex` queries are matched as given; their full-text narrowing never puts a control character in a phrase.
- Why: No line of a note, file or message holds a control character inside a word, and refusing the query would fail a whole search over a character a client may pass through by accident.
- How to change it: `query_words`.
- Since: Row 108 of the contract settles what a word is in notes: `docs/decisions/2026-12-24-words-of-a-question.md`. The original in `src/` stays as described here.

# The `read` tool

Guesses made while `src/mcp/tools/read.rs` was written, folded in from `docs/assumptions/tool-read.md`. Where the pass that merged the seven tools changed what an entry says, the entry says so.

## Where the text and the symbols of a file come from

- Where: `src/mcp/tools/read.rs`, `read_code`, `file_symbols`
- Question: "A span of a file at any commit". The index describes the heads of the tracked refs only. What answers for another commit?
- Guess made: The text always comes from git (`Mirror::entry_at`, `Mirror::blob`), at the commit `loc.commit` names, whether or not the index has a row for that commit. Symbols (for the `symbol` argument, an anchor's symbol and `outline`) come from the shard when the commit is the indexed head of a tracked ref and the shard holds symbols for the file, and otherwise from `syntax::extract` run on the content just read. That covers every other commit, and at a head a file larger than `max_text_bytes`, which the indexer does not parse. The two give the same symbols at the same lines; only the shard knows `SymbolInfo.refs`, so `refs` is absent in an outline at a commit that is not an indexed head.
- Why: The index needs no row to return bytes that git holds, and `syntax::extract` is the function the indexer itself runs. A test compares the two outlines of one unchanged file.
- How to change it: `file_symbols`. To always parse on the spot, drop its first branch; `refs` then disappears everywhere.

## What `loc` says was served

- Where: `src/mcp/tools/read.rs`, `read_code` ("What was served"); `read_note` for a note
- Question: The read-set is recorded from `loc` "at the granularity served (a symbol, a line span or a file)". What is the granularity of a symbol that `max_lines` cut in half, or of a file read with no `lines`?
- Guess made: `loc` carries `symbol` (with the symbol's `lines`) only when the whole symbol's span is in `text`. A file read with no `lines`, no symbol and no cut has neither `lines` nor `symbol`: the file. Everything else carries the `lines` actually returned and no `symbol`, including a symbol cut by `max_lines` or continued with `lines`, and an anchor's line span (cut to the file's end). An empty file has no `lines`. A note follows the same rule since the integration pass: read whole it is `{note, checksum}`, and it carries `lines` when a span was asked for or `max_lines` cut it (the vault module's own answer always carries them).
- Why: A write that follows should not log "read symbol X" when 20 of its 400 lines were served. The caller knows which symbol it asked for.
- How to change it: The `match (span, symbol)` in `read_code`.

## `lines` beside a symbol or an anchor's span

- Where: `src/mcp/tools/read.rs`, `cut`
- Question: `lines` is allowed with every target because `next` is how a caller continues. What does it count from when the target is a symbol or an anchor's span, and what if it misses the target?
- Guess made: `lines` and `next` always count lines of the whole file (or of the whole diff). With a symbol or an anchor's span the call returns the part of that span inside `lines`. A `lines` that does not touch the span is `invalid_argument` on `lines`, naming the span.
- Why: `loc.lines` and `next` are file line numbers everywhere else; a second numbering inside a symbol would make `next` mean two things.
- How to change it: `cut`.

## The edges of a span

- Where: `src/mcp/tools/read.rs`, `cut`, `read_code`
- Question: A span that starts or ends past the end of the file; an empty file; whether reaching the end of the caller's own `lines` is a truncation.
- Guess made: As `vault::read` and blame do it: `lines` starting past the end is `invalid_argument` on `lines`; a span that runs past the end is cut to the file without a flag. `truncated` is set only when `max_lines` returned less than was wanted, and `next` is then the rest of what was wanted. An empty file is an empty `text`; any `lines` on it is `invalid_argument`. An anchor whose own span starts past the end of the file at its pinned commit is `not_found`: the anchor names something that is not there.
- Why: One rule for notes, files and diffs.
- How to change it: `cut`, and the `Want::Lines` arm of `read_code`.

## Binary, non-UTF-8 and very large files

- Where: `src/mcp/tools/read.rs`, `as_text`, `check_size`, `MAX_FILE_BYTES`
- Question: `text` is a JSON string of "verbatim source text". What is the answer for a file that is binary or not UTF-8?
- Guess made: An error, not a lossy or encoded text: `not_indexed`, with a message that says which it is (a NUL in the first 8000 bytes is binary, as git and the indexer decide; otherwise the offset of the first byte that is not UTF-8). A content over 64 MiB is `not_indexed` too and is never loaded. A file over `max_text_bytes` but under 64 MiB is served: that limit is about indexing. A symbolic link is served as git stores it, the link's target as one line.
- Why: Replacing bytes would return text that is not verbatim without saying so, and base64 is not text. `not_indexed` ("it exists, but the index cannot answer for that scope") is the closest of the eight codes; `not_found` would be false. `status` counts the same files as skipped.
- How to change it: `as_text`. To serve lossily, use `String::from_utf8_lossy` there and add a flag to the response by decision note.

## What the `symbol` argument matches

- Where: `src/mcp/tools/read.rs`, `find_symbol`
- Question: "With repo and path: read this symbol's span." Is `symbol` a qualified name only, and what if several symbols match? Contract 4.3 says an anchor's symbol "means the first in file order".
- Guess made: The argument is tried as a whole qualified name (`Client.price`; `::` and `->` are read as `.`, as the `symbol` tool reads them). If no symbol has that qualified name, it is tried as the end of one (`price`). Exactly one match is read. Several, including several symbols that share one qualified name such as overloads, is `ambiguous` with one `CodeLoc` per candidate, each with its lines, so the caller can read one by `lines`. An anchor is different: its fragment must be a whole qualified name and means the first in file order, as the contract says. No match is `not_found`; the message says so when the file has no symbols at all.
- Why: The placeholder's header asked for `ambiguous` on several matches; the contract fixes the anchor rule. An argument is typed by a caller who can be asked to choose; an anchor is already written in a note.
- How to change it: `find_symbol`.

## What `resolved` lists

- Where: `src/mcp/tools/read.rs`, `run` and `resolve_point`; `src/mcp/support.rs`, `resolved_ref` and `resolved_rev`
- Question: `resolved` has "one entry per When argument and repository". `read` has one `When` (`as_of`), but `ref` and `commit` also name a commit by something other than its id.
- Guess made: One entry for each of `as_of`, `ref` and `commit` that was given, in that order. `ref` resolves to the indexed head of the tracked ref (`as: "ref"`). `commit` is `as: "commit"` when it is 7 or more hex digits that prefix the id, else `as: "ref"`. `Resolved.ref` is the tracked ref when the input named one, and otherwise the ref the call was about (the default ref for `commit`), as `history::resolve_when` does it. An anchor and a note give no entry.
- Why: The rule behind `resolved` is that an agent can always say which commit it is describing; `commit: "main"` needs that as much as `as_of: "main"`.
- How to change it: The three `resolved.add` calls in `run`. Their order is `WHEN_AS_OF`, `WHEN_REF`, `WHEN_COMMIT` (`src/mcp/support.rs`).

## `as_of` and `commit` at a commit no tracked ref reaches

- Where: `src/mcp/tools/read.rs`, `resolve_point`; `src/mcp/support.rs`, `resolved_rev`
- Question: `history::resolve_when` answers `not_indexed` for a commit that exists and that no tracked ref reaches. Is that right for `read`?
- Guess made: No. `read` falls back to the mirror: a full or abbreviated id, a branch that is not tracked or a tag is resolved with `Mirror::resolve_rev`, and the file or the diff is read from git. A tracked ref's name still means its indexed head, not where the mirror has moved to. A date resolves on the first-parent chain of `ref` (the default ref without one), by `history::resolve_when`. `commit` is "a commit id or ref", not a `When`: a date there is `not_found`.
- Why: The text of a file and a diff need no index row. The commit read is stated in `loc` and in `resolved`.
- How to change it: `resolve_point`. To refuse unindexed commits, return what `history::resolve_when` returns.

## The `anchor` argument

- Where: `src/mcp/tools/read.rs`, `anchor_target`
- Question: The anchor parser reads one anchor from the start of a line and ignores what follows. Is `anchor: "code://...@abc1234)."` an anchor?
- Guess made: The whole argument (trimmed) must be the anchor; anything after the commit is `invalid_argument` on `anchor`, as is text the one parser (`vault::anchor::parse`) does not accept. A repository the config does not list is `not_found`. The pinned commit may be abbreviated (7 or more digits) and only has to be in the mirror. A whole-commit anchor reads that commit's diff, exactly as `repo` with `commit` does.
- Why: Dropping the tail would read something other than what was passed, silently.
- How to change it: `anchor_target`.

## A commit's diff: lines, the limit, and `path`

- Where: `src/mcp/tools/read.rs`, `read_diff`, `cut_diff`
- Question: How do `lines` and `max_lines` apply to a diff, what is `loc`, and what if the diff is enormous?
- Guess made: `lines` and `next` count lines of the diff text (`history::diff_text_limited`: git's layout, against the first parent, a root commit against the empty tree). `loc` is the `CommitLoc`, with or without `path`, so the read-set records the commit. `path` is a `PathGlob`; a path the commit did not change gives an empty `text`, not an error. The diff is computed again for every page. Past `history::DIFF_TEXT_MAX_LINES` (200,000 lines) nothing is served: the call that reaches the limit has `truncated: true` and no `next`, and `lines` starting past it is `not_indexed` with the advice to narrow with `path`. At `detailed`, `commit` is `history::commit` at `detailed`.
- Why: A flag without a `next` is the honest form of "there is more and it cannot be paged". The limit keeps one call from holding an unbounded text.
- How to change it: `cut_diff`; the limit is `DIFF_TEXT_MAX_LINES` in `src/history/mod.rs`.

## Which lines cite a span (`cited_by`)

- Where: `src/mcp/tools/read.rs`, `cited_by`, `points_into`
- Question: "Observation lines whose anchors point into the span." An anchor pins its own commit, and the catalog holds a symbol anchor's name but not its lines.
- Guess made: The rows of the catalog's `link` table for this repository and exactly this path, joined to `obs` (anchors on lines that are not observations are not listed), in note path and line order, each line once. When the whole file was served, all of them. For a span: an anchor to the file always counts; a line-span anchor counts when its line numbers overlap the span, whatever commit it pins; a symbol anchor is looked up by qualified name among the symbols of the file as it was read, and counts when that symbol overlaps the span. A symbol anchor whose symbol is not in this version is left out, unless the file has no symbols at all (no parser), in which case it counts, as a file anchor does. Anchors to a directory above the file and whole-commit anchors are not listed.
- Why: `vault::notes_citing` counts every symbol anchor for every span (its entry in `docs/ASSUMPTIONS.md` says why: it has no symbols). `read` has the symbols in hand, so it can answer the question as asked. The query is written in the tool file against the frozen catalog DDL instead of as a new `vault` function, to keep this stage's edits out of files other stages are changing.
- How to change it: `points_into`. To move the query into the vault module, make `cited_by` a `vault` function that takes the symbol list.

## `outline` lists every symbol that overlaps

- Where: `src/mcp/tools/read.rs`, `read_code`
- Question: "Symbols overlapping the span": the innermost one, or all?
- Guess made: All of them, in file order, including a class that encloses the span and a symbol that only starts or ends inside it. A file with no parser has an empty list. Both `outline` and `cited_by` are present at `detailed` for code, possibly empty, and absent at `concise`.
- Why: The contract's wording; an empty list says "none", an absent field says "not asked".
- How to change it: The filter that builds `outline`.

## Reading before the catalog exists

- Where: `src/mcp/tools/read.rs`, `read_note`, and the `cited_by` step of `run`
- Question: `vault::read` needs the catalog. Before the first sync, or after `rm -rf index/`, there is none.
- Guess made: A note is still read by its vault path at `concise`: the text, the checksum and the drift flags come from the files and from git, and an empty in-memory catalog stands in. Drift is then computed on the spot (`unresolved` for a repository that is not indexed yet). What only the catalog knows is not guessed: `detailed` is `not_indexed`, and a name that is not a path of an existing file and does not end in `.md` is `not_indexed` ("a title cannot be looked up yet") instead of `not_found`. For code, `detailed` without a catalog is `not_indexed` and says that `concise` works; `concise` needs only the shard.
- Why: The vault is truth, and a `note_append` straight after a read needs the file's checksum, index or no index. Returning `sources[].resolved: false` for every source because the catalog is missing would be a wrong answer, not a degraded one.
- How to change it: `read_note`. To require the catalog always, return its `not_indexed` there.

## No cursor: what happens when a head moves between two pages

- Where: `src/mcp/tools/read.rs`, `run`
- Question: `cursor_expired` is "an indexed head moved since the cursor was issued". `read` has no cursor; a cut answer carries `next`, a span of lines.
- Guess made: `read` never returns `cursor_expired`. A call without `as_of` reads the indexed head as it is at that moment, so the page after a push comes from the new head, and `loc.commit` says so. A caller that must finish one version passes the first page's `loc.commit` as `as_of`, or reads through an anchor.
- Why: The schema gives `read` no cursor to carry the head in. The commit is in every answer, which is the same protection stated instead of enforced.
- How to change it: Adding a cursor to `read` is a contract change (tools-v1.json).

# The `symbol` tool

Guesses made while `src/mcp/tools/symbol.rs` was written, folded in from `docs/assumptions/tool-symbol.md`. Where the pass that merged the seven tools changed what an entry says, the entry says so.

## `resolved` says what `ref` resolved to

- Where: `src/mcp/tools/symbol.rs`, `by_name` and `outline`; `src/mcp/support.rs`, `resolved_ref` (the one implementation every tool uses)
- Question: `resolved` holds "one entry per When argument and repository". `symbol` has no `When` argument, only `ref`, which is a `Ref`. Does it report anything?
- Guess made: When `ref` is given, `resolved` has one entry per repository that answered: `input` as the caller wrote it, `as: "ref"`, the full ref name, the indexed head and its committer time. When `ref` is not given there is no entry. Only a tracked ref is accepted; a commit id or a date is `not_found`, because `ref` is not a `When`.
- Why: A short name such as `main` means a different full ref and commit in each repository, and with a glob or the default selection the caller cannot otherwise see which repositories answered. The entry has the same shape `history` gives a tracked ref.
- How to change it: Remove the two calls of `resolved_ref` to leave `resolved` out, or call it with `head.ref_name` when `ref` is absent to report always.

## A repository that cannot answer is an error only when it was named outright

- Where: `src/mcp/tools/symbol.rs`, `run` (`named`) and `by_name`
- Question: `repo` may be ids, globs, or absent. What if a selected repository is not indexed yet, or does not track `ref`?
- Guess made: A repository named by an entry without `*` must answer: `not_indexed` when it has no index, `not_found` when it does not track `ref`. A repository brought in by a glob or by the default is left out in both cases. If that leaves none, the call fails: `not_found` when the globs matched nothing or no selected repository tracks `ref`, `not_indexed` when none is indexed. A repository left out for want of an index makes `exhaustive` false, and turns "no symbol of that name" from `not_found` into `not_indexed` (changed in the acceptance pass; see "Nothing found is not an answer while something is unindexed").
- Why: Failing every default-scope call while one of hundreds of repositories is being fetched, or because one URL in the config is wrong, would make the tool useless during a first sync. `SymbolResult` has no field to list what was left out; `status` lists unindexed repositories, and `resolved` lists the ones that answered when `ref` is given.
- How to change it: In `by_name`, drop the `if !named` guards to make every such repository an error.

## An unknown name is `not_found`; filters that match nothing give an empty list

- Where: `src/mcp/tools/symbol.rs`, `by_name`
- Question: "Unknown symbol" is `not_found`. Is a name that is defined, but not under `path` or with `kind`, unknown?
- Guess made: No. `not_found` means that no selected repository defines the name at the ref read, with `path` and `kind` ignored. A name that is defined somewhere in the selection and that the filters exclude gives an empty list. A symbol that exists and has no edges gives an empty list too. `symbols` or `edges` is always present for its ops, as `[]` when empty.
- Why: A filter is a condition whose honest answer can be empty; a misspelled name must not look like "no callers" (contract rule 5). The extra lookup without the filters runs only when the filtered answer is empty.
- How to change it: The block that starts `if !found.iter().any(|f| f.defined)`.

## `path` and `kind` narrow the definitions, for edges as well

- Where: `src/mcp/tools/symbol.rs`, `Request::query`; `src/syntax/query.rs`, `find`
- Question: For `references`, `callers` and `callees`, do `path` and `kind` filter the symbol that is named, the other end of the edge, or the kind of edge?
- Guess made: The symbol that is named, as the syntax module already read them: `references` with `path: "src"` lists the references to the definitions under `src`, wherever they are made, and `kind` is a symbol kind, never `call`, `import` or `type`. For `outline`, `kind` filters the listed symbols and `path` is the file.
- Why: It is the reading under which `name`, `path` and `kind` together pick one definition out of several of the same name, which is what an agent needs before asking who calls it. The contract's filter table gives `kind` the meaning "definitions of that symbol kind".
- How to change it: Filter the edges in `by_name` after the merge to apply `path` to the `from` end instead.

## A `kind` that is not a symbol kind is refused

- Where: `src/mcp/tools/symbol.rs`, `KINDS`, `Request::read`
- Question: `kind` is a list of free strings in the schema. What about `"fn"` or `"Method"`?
- Guess made: `invalid_argument` on `kind`, with the thirteen kinds of the contract DDL in the message (function, method, class, struct, enum, interface, trait, module, type, const, var, field, macro). Matching is exact and case-sensitive.
- Why: Such a value can never match, and an empty answer would read as "no such symbol" (contract rule 5). A unit test checks the list against the comment on `sym.kind` in `shard-v1.sql`.
- How to change it: `KINDS`.

## A name with more than 1,024 definitions in one repository is `ambiguous` for edges

- Where: `src/mcp/tools/symbol.rs`, `Item for SymbolEdge`, `find`; `CANDIDATES`
- Question: The syntax module starts a walk from at most 1,024 definitions (`MAX_FRONTIER`), the first in path order. A name with more than that in one repository would be answered from a part of its definitions with no sign of it.
- Guess made: `references`, `callers` and `callees` fail with `ambiguous` for such a name, listing the first 20 definitions as `candidates` and asking for a qualified name, a `path` or a `kind`. `definitions` is not affected and pages through all of them. A name with several definitions below that number is not ambiguous: the edges of all of them are listed, and each edge names the definition it belongs to in `to` or `from`.
- Why: The edges are ordered by where the reference is, not by definition, so leaving definitions out could drop the first edge of the first page. An error that says how to narrow the call is the only way to say so; the response has no field for it.
- How to change it: Remove the check in `find` to accept the bound silently, or raise `syntax::MAX_FRONTIER`.

## What `exhaustive` means across pages

- Where: `src/mcp/tools/symbol.rs`, `by_name` and `outline`
- Question: "True only if every edge is tier 1; otherwise more may exist." Of the page, or of the whole list? And for `definitions` and `outline`, which have no edges?
- Guess made: Of the whole list. It is true only on the last page of an edge op, when the list has at least one edge, every edge on every page is tier 1, and no selected repository was left out for want of an index. On an earlier page it is false, because the rest has not been looked at. It is always false for `definitions` and `outline`. No resolver in this build is tier 1, so it is false in practice; the tests relabel edges in a shard to see it turn true.
- Why: The flag tells an agent whether it may stop looking. Saying so on a page whose successors hold a name-matched edge would be wrong, and a list of definitions found by a parser is never proof that there are no others. It agrees with `syntax::exhaustive`, which is false for an empty list.
- How to change it: The expression `all_tier_one && !more && not_indexed == 0`.

## Lists of several repositories are merged by depth, then repository

- Where: `src/mcp/tools/symbol.rs`, `by_name`
- Question: Contract 3.2 orders symbols and edges by "depth, then repository, path and line". Which path and line does an edge have, and what breaks ties?
- Guess made: Repositories are visited in id order and each gives its list in the syntax module's order (depth; the path, line and byte offset of the reference; then the definition's path, line and name). The merge is a stable sort by depth, so the order is depth, repository id, then that order. Symbols have no depth and come by repository, path, line. An edge never crosses repositories, so `from` and `to` agree on the repository.
- Why: The contract's order, with the keys the syntax module already added to make it total.
- How to change it: The sort key in `by_name`.

## The cursor is an offset, and a later page costs more

- Where: `src/mcp/tools/symbol.rs`, `by_name` and `outline`
- Question: How does the tool page a list merged from many repositories, whose per-repository queries take a `limit` and no cursor?
- Guess made: The cursor holds the number of items already served, with the digests `mcp::cursor` adds (the arguments, and the heads of the repositories that answered). For a page at offset `o` every repository is asked for its first `o + limit + 1` items in concise form; the merge is cut to the page; with `verbosity: detailed`, only the repositories with an item on the page are asked again, for exactly as many items as the page reaches into their list, and each detailed item is checked against the concise one it replaces. Without a cursor a repository is visited once; with one it is visited twice, because every head must be known before the cursor can be read. A cursor from a call that read other repositories, or the same ones at other heads, is `cursor_expired`; a repository that became indexed since counts as a moved head.
- Why: The syntax walks return the first `limit` items of a list that is the same for any `limit` (checked on memchr: 42,450 items paged at two page sizes were equal), so an offset is stable while the heads stand, which is exactly as long as a cursor lives. Detail is the expensive part (git reads, two queries per symbol) and is spent on the page only. The cost of the concise pass grows with the offset: on memchr the first page of 200 detailed references to `len` took 11 ms and the thirtieth 22 ms.
- How to change it: Give the syntax walks a "start after" argument, as `history::log_after` has, and put the last item's key in `Position::state`.

## A head that moves while a call runs

- Where: `src/mcp/tools/symbol.rs`, `run` (`ATTEMPTS`), `Target::still_at`
- Question: A call visits a repository up to three times (heads, items, detail), and the indexer runs beside the session. What if a head moves in between?
- Guess made: Every later visit checks that the repository still stands at the head chosen in the first one. If not, the whole call starts again, up to three times; after that it fails with `not_indexed` and a message to try again. A cursor presented to the restarted call then fails as `cursor_expired`, as it should.
- Why: Rows read under the old head's `ref_id` after a move describe the new commit, so going on would label new rows with the old commit.
- How to change it: `ATTEMPTS`.

## What the path of an outline may be

- Where: `src/mcp/tools/symbol.rs`, `one_file`, `is_directory`, `outline`
- Question: The header of the placeholder left this to the tool: a glob or a directory is `invalid_argument` on `path`, a missing file is `not_found`.
- Guess made: A path with `*` in it, a path ending in `/`, and a path of no segments (`/`, `.`) are `invalid_argument` without looking at the tree. Empty and `.` segments are dropped (`./src//a.rs` is `src/a.rs`). A path that is not a file of the tree is `invalid_argument` when the tree has files under it and `not_found` otherwise. A file with no symbols, or of no known language, is an empty outline. The outline pages like any other list, in file order; at `detailed` the whole file's symbols are detailed before the page is cut (5 microseconds a symbol on memchr).
- Why: A file whose name holds a literal `*` cannot be asked for; such names are rare, and telling a glob from a name needs the tree.
- How to change it: `one_file`.

## Edits to the syntax module

- Where: `src/syntax/query.rs` (`out_edges_sql`, `FileLines`, `walk`), `src/syntax/link.rs` (`link`)
- Question: The integrator measured `callees` at depth 2 at p95 436 ms on memchr. Where does the time go, and what else in the walks does the tool need?
- Guess made: Three changes, none to a public signature.
  1. The query for the edges out of a definition began at `edge` with only the ref and the source file bound, reading every edge of the file for every symbol walked (35,853 edges per symbol in `benchmarks/haystacks/code/rust-library.rs`). It now begins at the references whose enclosing symbol it is (`CROSS JOIN` fixes the order) and looks each edge up by its whole key. The link step creates the index `ref_enclosing ON ref(blob_id, enclosing, line, start_byte)`, which holds every column the query reads from `ref`, so the planner picks it unprompted; a unit test checks the plan. A shard linked before this change has no such index until one of its heads moves, or until `index/` is deleted: the same statement then reads the file's references through the primary key and gives the same rows (measured with the other two changes in place: p50 13 ms, p95 41 ms).
  2. The `text` of a detailed edge was found by counting lines from the top of the file once per edge. Each file's line starts are now found once per call. This was most of what remained, and it was the cost of detailed `references` and `callers` as well.
  3. A hop after the first was cut to 1,024 symbols. A hop is only followed while fewer than `limit` edges were found, so the cut did nothing for a `limit` up to 1,024 and silently lost symbols for a larger one, which is what paging deep into a list asks for. A later hop now goes on from `max(limit, 1024)` symbols. The entry "What the query functions answer" in `docs/ASSUMPTIONS.md` still says "expanding at most 1024 nodes per hop": that now holds for the definitions a walk starts from, and for a later hop only when `limit` is 1,024 or less.
- Why: Measured on github.com/BurntSushi/memchr at `bd6068c3` (184 files, 4,939 symbols, 43,896 edges), release build, `tests/real_root.rs`, the 30 most referenced names, depth 2, limit 200, detailed, three runs each. `callees`: p50 156 to 161 ms, p95 436 to 449 ms before; p50 1.7 to 1.9 ms, p95 3.3 to 3.9 ms after. `references`: p95 89 ms before, 4.5 ms after. `callers`: p95 74 ms before, 4.5 ms after. The answers of 1,080 calls (30 names, three depths, four limits, three ops; 105 MB of JSON) were byte-identical before and after the first two changes; the third changes nothing for the limits those calls used. The shard grew from 8,785,920 to 9,449,472 bytes (7.6%) with the index.
- How to change it: Drop the `CREATE INDEX` in `link` and the query still answers, slower. `hop_cap` in `walk` is the bound of a later hop.

## Measured through the tool

- Where: `tests/tool_symbol.rs`, `measure_on_a_real_root` (ignored; `EXOGRAPH_REAL_ROOT=<dir> cargo test --release --test tool_symbol -- --ignored --nocapture`)
- Question: What does a `symbol` call cost end to end?
- Guess made: None; these are measurements on the owner's machine, release build, one repository (memchr as above), the 30 most referenced names, through `mcp::call_tool`, two runs. At the default limit of 20, concise: `definitions` p50 0.3 ms, p95 0.4 ms; `references` p50 1.5 ms, p95 3.2 to 4.6 ms; `callers` at depth 2 p50 1.3 ms, p95 3.3 ms; `callees` at depth 2 p50 0.9 ms, p95 2.7 ms. At limit 200, detailed: `references` p50 4.0 ms, p95 8.9 ms; `callers` at depth 2 p50 3.9 ms, p95 9.0 ms; `callees` at depth 2 p50 3.4 ms, p95 6.9 ms; `callees` at depth 5 p50 5.2 ms, p95 8.3 ms. The outline of each of the 184 files, detailed: 30 ms in all. Not measured: a root with many repositories, where each call opens every selected shard (at most 32 stay open), or a repository larger than memchr.
- Why: KICKOFF.md asks for numbers as measured.
- How to change it: Run the test again.

# The `map` tool

Guesses made while `src/mcp/tools/map.rs` was written, folded in from `docs/assumptions/tool-map.md`. Where the pass that merged the seven tools changed what an entry says, the entry says so.

## How a node string is split into repository id and directory

- Where: `src/mcp/tools/map/node.rs`, `Node::parse`
- Question: `node` is "a repository id followed by a directory path". Repository ids have any number of segments, so where does the id end?
- Guess made: Slashes at either end of `node` are dropped. The repository is the longest configured id that is the node or that the node continues after a `/`; the rest is the directory, taken as written (no percent-decoding, no `.` or `..`). When no id fits and the node is a leading run of whole segments of at least one id, it is a group. Anything else is `not_found`. The response's `node` is the string without the outer slashes.
- Why: It is the rule contract 4.3 gives for anchors, so a path taken from an anchor names the same place in `map`. Whole segments only, because `example.test/ac` is not a place.
- How to change it: `Node::parse`.

## The nodes above the repositories

- Where: `src/mcp/tools/map/node.rs`, `group_children`
- Question: "hosts/organisations as group nodes or repos": what exactly is a group, and what are its children?
- Guess made: Every leading run of segments of a configured repository id that is not itself an id is a group: `github.com`, `github.com/acme`, and for a GitLab subgroup `gitlab.com/a/b`. Its children are the next segment below it: a `repo` when that completes an id, else a `group`. The root's children are the first segments, so a repository whose id has one segment is a `repo` child of the root.
- Why: The config is the only list of what the root holds, and an id is `host/path`.
- How to change it: `group_children`.

## A repository whose id continues another's

- Where: `src/mcp/tools/map/node.rs`, `group_children`; `Node::parse`
- Question: The config allows `acme/tools` and `acme/tools/lint` side by side. The node `acme/tools/lint` is then both a directory of the first and the second repository.
- Guess made: The longest id wins, so the node is the inner repository, and `acme/tools/lint/src` is a directory of it. The inner repository is listed as a `repo` child of the group `acme`, beside the outer one, since it cannot be reached through the outer repository's node. A directory of the outer repository with the inner one's name still shows in the outer repository's children (kind `dir`, counted in its totals), but asking for it answers the inner repository.
- Why: One rule for the split, and no configured repository is missing from the map. The shadowed directory cannot be named under any rule that keeps the split unambiguous.
- How to change it: `Node::parse` for the split; the `config.repo(&step)` branch of `group_children` for where the inner one is listed.

## What `files` and `bytes` of a child count

- Where: `src/mcp/tools/map/tree.rs`, `children` and `repo_totals`
- Question: The contract gives `files: number; bytes: number` for every child.
- Guess made: A file child is `files: 1` and its size. A directory child counts every file anywhere below it and the sum of their sizes. A `repo` child counts the whole tree of its default head, and a `group` child adds up its repositories. Sizes are `blob.bytes`, so binary and oversize files count in full, and a symbolic link is a file whose size is its target's length. Submodules and paths that are not UTF-8 have no `tree` row and are not listed or counted (`status` counts the paths). A repository that is configured and not indexed yet is listed with `files: 0, bytes: 0`.
- Why: A count of everything below is what tells a caller whether a child is worth opening. A root must be mappable while some repositories are still being fetched, and `status` is the tool that says which.
- How to change it: `children` and `repo_totals`. To make an unindexed repository an error at group level, propagate the error of `Shard::open_ro` in `repo_totals`.

## The order of children

- Where: `src/mcp/tools/map/tree.rs`, `children`; `node.rs`, `group_children`
- Question: Contract 3.2 says children are "by name". Which comparison, and are directories kept apart from files?
- Guess made: By the child's `node` string, bytewise, which within one parent is by name. Directories and files are one list (`.github`, `Cargo.toml`, `README.md`, `assets`, ...). Each child's `node` is the full string to pass as `node` next, also for a file, which `map` itself refuses.
- Why: One comparison that needs no locale and is the same after a rebuild.
- How to change it: Both functions collect into a `BTreeMap` keyed by the name; sort differently there.

## A node that names a file

- Where: `src/mcp/tools/map/tree.rs`, `children`
- Question: `kind` is `root`, `group`, `repo` or `dir`. What is the answer for `repo/src/price.rs`?
- Guess made: `invalid_argument` on `node`, with a message that names `read` and `symbol`. A path that is not in the tree at all is `not_found`.
- Why: The file exists, so `not_found` would be untrue; the header of `symbol` makes the mirror-image choice (a directory given to `outline` is `invalid_argument` on `path`).
- How to change it: The `is_file` branch of `children`.

## `ref`, and what `resolved` holds

- Where: `src/mcp/tools/map.rs`, `run` and `in_repository`; `src/mcp/support.rs`, `resolved_ref`
- Question: `map` has `ref` and no `When` argument. `Base.resolved` is "one entry per When argument and repository". Does `map` return it?
- Guess made: For a `repo` or `dir` node the response always has one `resolved` entry: the ref the call used (`ref`, or the repository's first tracked ref), its indexed head and that commit's time, with `as: "ref"`. `input` is the `ref` argument as written, or `HEAD` when it was left out (`HEAD` as a `ref` argument means the first tracked ref in every tool). `map` is the only tool that lists an argument the caller did not write. A ref the repository does not track is `not_found`. For the root and for a group there is no entry, and giving `ref` there is `invalid_argument` on `ref`.
- Why: A concise answer for a repository holds no location, so without the entry a caller could not say which commit the children and counts describe, which is what `resolved` is for. Above the repositories one entry per repository would be hundreds of entries that the budget could not cut.
- How to change it: Drop the entry when `given_ref` is `None` in `in_repository`, or build one per repository in `above_repositories`.

## Which note lines are "anchored at or below" a node

- Where: `src/mcp/tools/map.rs`; `vault::notes_citing`, `vault::notes_citing_repos`
- Question: What counts for a directory, for a repository, and above the repositories? Does `ref` matter?
- Guess made: For a directory, the observation lines with an anchor whose path is the directory or lies under it, whatever its fragment and whatever commit it pins. For a repository, every line with an anchor into it, including whole-commit anchors (`code://repo@commit`), which are at the repository and below no directory. For the root or a group, the lines anchored in any configured repository below it; an anchor into a repository the config does not list is on no node and is listed nowhere by `map` (`links` and `search` find it). The notes do not depend on `ref`: an anchor pins its own commit. Lines are in note path and line order, each once.
- Why: The node is a place, and an anchor names a place. Filtering by the pinned commit would hide exactly the notes that drifted.
- How to change it: The two vault functions; the list of repositories passed in `above_repositories`.

## Without a catalog the answer is `not_indexed`, not an empty `notes`

- Where: `src/mcp/tools/map.rs`, `catalog`
- Question: Before the first sync has finished there is no catalog, though shards may already exist. `notes` cannot be answered then.
- Guess made: The whole call is `not_indexed`, for every kind of node.
- Why: Contract rule 5: `notes: []` would say there are none, and the response has no field to say "unknown". The cost is that `map` answers nothing during the first sync of a root.
- How to change it: Return an empty list from `catalog` on `Error::NotIndexed`.

## How the budget cuts

- Where: `src/mcp/tools/map.rs`, `cut_to_budget`
- Question: "Lists were cut to fit `budget_tokens`": which lists, and how much of each?
- Guess made: Every list (`children`, `notes`, `languages`, `manifests`, `entry_points`, `routes`, `top_modules`, `owners`) is cut to its first `n` items, for the largest `n` at which the whole response is within the budget; a list shorter than `n` is whole. `truncated` is true when any item was left out. `resolved`, `churn`, `node` and `kind` are never cut: if they alone are over the budget (a very long `node`) the response is returned with every list empty and is over the budget. The size is `support::json_tokens`: bytes of the compact JSON, divided by 4, rounded up.
- Why: One number decides the cut, so it is the same after a rebuild and a caller can see what it got: the head of every list. Giving one list more room than another would need a ranking the contract does not have.
- How to change it: `cut` decides what a cut of `n` is; `cut_to_budget` finds `n`.

## `map` has no cursor

- Where: `docs/contract/tools-v1.json` (the tool has no `cursor`); `src/mcp/tools/map.rs`
- Question: How does a caller see the rest of a list that was cut?
- Guess made: It asks again with a larger `budget_tokens`, or for a child node. At the maximum of 20000 tokens a directory shows roughly 900 children (an estimate, at about 90 bytes a child); a directory with more entries directly inside it cannot be listed in full by `map`, and `search` with a `path` filter is the way to its files.
- Why: The schema is frozen. The limit is stated here instead of being worked around.
- How to change it: A `cursor` on `map` is a contract change.

## `top_modules` lists twenty files

- Where: `src/mcp/tools/map.rs`, `TOP_MODULES`
- Question: How many is "top"?
- Guess made: At most 20 files, by in-degree and then path. Stopping at 20 is not reported as `truncated`.
- Why: A "top" list is short by definition; `truncated` is kept for what the budget cut.
- How to change it: `TOP_MODULES`.

## `detailed` above the repositories

- Where: `src/mcp/tools/map.rs`, `above_repositories`
- Question: Do the detailed descriptors apply to the root and to a group?
- Guess made: `languages` is summed over the default heads of the repositories below the node; `manifests`, `entry_points` and `routes` are the lists of every repository below it, by repository id and then in each repository's own order. `top_modules`, `churn` and `owners` are absent. A repository that is not indexed yet contributes nothing.
- Why: A location carries its repository and commit, so the first four stay meaningful when several repositories are joined. A module path, a churn count and an owner pattern do not say which repository or head they belong to.
- How to change it: The `if detailed` block of `above_repositories`. It opens every repository below the node on each call (the session keeps 32 open), which was not measured on a large root.

## `owners` is read from git at the head asked for

- Where: `src/history/mod.rs`, `owners` (new); `src/mcp/tools/map.rs`, `in_repository`
- Question: The catalog's `owner` table describes the default head only, and `map` takes `ref`.
- Guess made: `owners` reads `CODEOWNERS` from the mirror at the head's commit with the parser that fills the table (the first of `.github/CODEOWNERS`, `CODEOWNERS`, `docs/CODEOWNERS`). Rules are in file order; a rule that names no owner has `owners: []`; a repository without the file has `owners: []`.
- Why: The history queries already read `.mailmap` this way for the same reason. For the default head the answer equals the table (a unit test compares them).
- How to change it: Read the table in `in_repository` when the head is the default one.

## Which `CODEOWNERS` rules a directory lists

- Where: `src/mcp/tools/map/owners.rs`
- Question: For a directory node, all rules of the file, or the ones about the directory?
- Guess made: The rules whose pattern can match a path at or below the directory, in file order, so "the last matching pattern wins" can be applied to what is listed. The check reads the pattern only: a pattern with no `/` before its last character can match anywhere and is always kept; any other is anchored at the top and compared with the directory segment by segment (`*` and `?` inside a segment, `**` for any run of segments, a backslash escapes); a pattern ending in `/*` covers the files directly inside its directory and nothing deeper, as GitHub documents. A rule is kept when in doubt. Whether a rule is the effective owner of any file is not worked out.
- Why: A deep directory should not carry the rules of unrelated directories, and matching every file against every rule on each call was not worth its cost.
- How to change it: `can_apply_under`. To list every rule everywhere, make `rules_under` return its input.

## `churn` of a directory

- Where: `src/mcp/tools/map.rs`, `in_repository`; `history::churn`
- Question: `history::churn` takes a `PathGlob`. A directory path is passed as it is.
- Guess made: The directory path is the glob. A directory whose name contains `*` is therefore read as a wildcard and may count commits of sibling directories as well.
- Why: `PathGlob` has no escape, and such names are rare.
- How to change it: Give `history::churn` a literal-prefix variant.

## Edits outside the tool's own files

- Where: `src/history/mod.rs` and `src/history/mailmap.rs` (`owners`, with a unit test); `src/vault/mod.rs` and `src/vault/query.rs` (`notes_citing_repos`, with a unit test); `src/mcp/mod.rs` (one line of a test)
- Question: What did the tool need that the modules did not have?
- Guess made: Two additive query functions, described above and under "Which note lines". In `src/mcp/mod.rs` the line `("map", json!({}))` was removed from the test `placeholder_tools_answer_not_indexed`: on that test's empty root `map` answers `not_indexed` for its own reason (no catalog), which the test read as "still a placeholder". The integration pass replaced that test by `every_tool_answers_for_itself_on_an_empty_root`, which asks `map` again and accepts its `not_indexed`.
- Why: The test's own comment says each assertion goes when its tool is filled in.
- How to change it: Nothing existing was changed in behaviour or signature.

## Measured

- Where: `tests/tool_map.rs`, fixture of four repositories (about 320 files) and 47 anchored note lines, debug build, on the machine that ran the tests
- Question: What do the numbers say?
- Guess made: 17 calls covering every node kind and both verbosity levels took 36 ms in total in one run. That is a fixture, not a root of hundreds of repositories: the root listing opens one shard per configured repository on every call, and a detailed call above the repositories opens each repository. Neither was measured at scale.
- Why: KICKOFF rule 7.
- How to change it: Run `tests/real_root.rs`-style measurements against a real root once the tools are merged.

# The `history` tool

Guesses made while `src/mcp/tools/history.rs` was written, folded in from `docs/assumptions/tool-history.md`. Where the pass that merged the seven tools changed what an entry says, the entry says so.

## The order of commits from several repositories

- Where: `src/mcp/tools/history.rs`, `commits`
- Question: Contract 3.2 orders commits "head first along the first-parent chain; with `first_parent: false`, committer time descending, then commit id ascending". Both are orders inside one repository. What is the order when `repo` selects several?
- Guess made: Repository id ascending, and inside each repository the contract's order. A page is filled from the first repository until it has no more commits, then from the next. This holds for `log` and `pickaxe` and for both values of `first_parent`.
- Why: A first-parent chain is not sorted by time, so "newest first across repositories" has no single meaning there, and a merge of the per-repository lists by time would need a cursor that remembers a commit for every repository (tens of kilobytes at hundreds of repositories, which `cursor.rs` was built to avoid). Repository first is the order the contract already uses for hits, symbols and links, and it lets a cursor hold one repository and one commit.
- How to change it: The loop in `commits`. For a list merged by time, ask every repository for `limit + 1` commits, merge by `Commit.time`, and keep one commit per repository in the cursor state (`Place`).

## A pickaxe scan that was cut has no field of its own

- Where: `src/mcp/tools/history.rs`, `commits` and `stuck`
- Question: The scan behind `pickaxe` stops after 5,000 changed paths or 256 MiB per repository (`history::SCAN_MAX_CHANGES`, `SCAN_MAX_BYTES`). `HistoryResult` has `more` and `cursor` and no `truncated`. How is a cut reported?
- Guess made: As `more: true` with a cursor that goes on from the commit the scan stopped at, on a page that may hold fewer commits than `limit`, or none. The next call starts there with the cap counted anew. When a scan is cut in the commit it started at with nothing found (one commit changes more matching paths than a scan may read), no cursor would get past it, and the call answers `not_indexed` with the commit and the advice to narrow with `path`, `since` or `until`. If commits of earlier repositories are already on the page, they are served with a cursor and the next call gives the error.
- Why: Rule 5: every truncation is flagged, and `more` is the only flag the response has. A short page with `more: true` cannot be mistaken for the end. An error for the scan that cannot move is better than a cursor that returns itself forever.
- How to change it: The `batch.cut` branch of `commits`. If the contract gains a `truncated` field for `history`, set it there and keep the cursor.
- Status (2026-12-05, stale-entry pass): consistent with "A scan of commits or diffs that reaches its cap is an error" for the reason given there: `search` ranks, `pickaxe` pages in order. Both still stand.

## A selected repository that is not indexed fails the call

- Where: `src/mcp/tools/history.rs`, `plan`
- Question: `repo` defaults to every repository, and a glob can select many. One of them has no mirror or no indexed ref yet. Skip it, or fail?
- Guess made: Fail with `not_indexed`. One such repository gives the store's own message; several give their number and up to five ids. This holds whether the repository was named, matched by a glob or selected by default.
- Why: `HistoryResult` has no `skipped` field, so leaving a repository out would be silent (rule 5), and contract 3.3 defines `not_indexed` as "the index cannot answer for that revision or scope". The cost is real: while any configured repository is unindexed (the first sync is still running, or an upstream cannot be fetched), a call over all repositories fails until `repo` names the indexed ones, and a glob cannot exclude one repository.
- How to change it: In `plan`, drop the `unindexed` list and `continue`. That should come with a place in the response to name what was left out, which needs a contract change. `search`, `symbol` and `map` leave such a repository out instead; see "A repository that is not indexed" under the integration pass.

## A ref, commit or name that one selected repository lacks

- Where: `src/mcp/tools/history.rs`, `plan`; `src/mcp/support.rs`, `WhenArg`
- Question: `ref`, and a `since` or `until` that is a commit id or a ref name, belong to one repository. What happens in a call over several when one of them does not track the ref or does not have the commit?
- Guess made: That repository has nothing in range and the others answer. `resolved` names the repositories that answered: one `ref` entry each, and one entry per `since` and `until` that resolved there. It is an error only when nothing can answer: `not_found` for a repository named outright in `repo` that does not track the ref, for a ref no selected repository tracks, and for a commit or ref name no selected repository has; `not_indexed` for a commit no tracked ref reaches. Dates work in every repository.
- Why: This entry was changed in the integration pass. The tool first failed the whole call from the first repository that lacked the ref or the commit, because nothing in the response could say which repositories were left out; a commit id exists in one repository by nature, so `history {op: log, until: <commit>}` over every repository could never succeed. With `ref` listed under `resolved` the response does say who answered, and the rule is now the one `search` and `symbol` follow.
- How to change it: The `find_head` match in `plan` for the ref; `WhenArg::resolve` for a commit or ref name.

## A date that no commit of a repository satisfies

- Where: `src/mcp/tools/history.rs`, `plan`; `src/mcp/support.rs`, `WhenArg::resolve`
- Question: `history::resolve_when` answers `not_found` when `since` is a date and no commit on the chain is older, and when `until` is a date before the oldest commit. What does the tool answer?
- Guess made: `since`: the range starts at the beginning in that repository. `until`: that repository has no commit in range and contributes nothing (for `activity` too). In both cases `resolved` has no entry for that argument and repository, because there is no commit to name. `blame` with such an `until` is `not_found`: it needs a revision to read. A `since` or `until` that is not a date is covered by the entry above.
- Why: "What changed last quarter" over every repository must not fail because one repository was created this month, or is older than every commit in range. The history module's own note says the lower-bound case can be read as "from the beginning".
- How to change it: The `Err(Error::NotFound(_)) if self.is_date` arm of `WhenArg::resolve`, which `search` shares; the check for `blame` is in `plan`.

## `resolved` lists the arguments that were given

- Where: `src/mcp/tools/history.rs`, `plan`
- Question: `until` defaults to the indexed head. Is that default listed under `resolved`?
- Guess made: No. `resolved` has an entry for `since`, for `until` and for `ref` only when the caller gave them: one per repository, in that order of arguments, each by repository id (`ResolvedSet`). It is the same on every page of a call. The `ref` field of every entry names the tracked ref the call was about.
- Why: Contract 3: "one entry per When argument and repository". Without `until`, the first commit of each repository in a `log` is its indexed head. The `ref` entry was added in the integration pass, as in `search`: `ref` is not a `When`, but it names a commit by something other than its id, and `read`, `symbol` and `map` already listed it.
- How to change it: Add an entry for the head in `plan` when `request.until` is `None`; drop the `resolved_ref` call to leave `ref` out.

## Arguments that do not apply to `blame`

- Where: `src/mcp/tools/history.rs`, `Request::read` and `blame`
- Question: `rules.rs` refuses `symbol`, `lines`, `query`, `mode` and `group_by` outside their `op`. `blame` reads one file at one revision: what about `since`, `author` and `first_parent`? And what is a `path` with a `*`?
- Guess made: `since` and `author` with `blame` are `invalid_argument` on that field. `first_parent: false` is too; `first_parent: true` is its default and is accepted, the way `rules.rs` accepts `mode: "literal"`. `ref`, `until`, `limit` and `cursor` apply. The path is tried as a file name first; when no such file exists and the path holds a `*`, the answer is `invalid_argument` on `path` instead of `not_found`. A directory, or a file that does not exist at the revision, is `not_found`. The checks are in the tool file, not in `rules.rs`, so the shared file stayed untouched.
- Why: Contract 3.3 makes an argument that does not apply to the `op` an error, and none of the three can change what `blame` returns. A file name may contain `*`, so the glob test comes second.
- How to change it: `Request::read`; to accept them silently, remove the `Op::Blame` block. Moving the checks into `rules.rs` is a few lines in its `history` function.

## Pickaxe tells case apart

- Where: `src/mcp/tools/history.rs`, `Request::read`
- Question: `search` has `case_sensitive`; `history` has no such argument. Does `pickaxe` fold case?
- Guess made: No. `query` is matched as written, in both modes. In `regex` mode `(?i)` at the start of the expression folds case.
- Why: `git log -S` and `-G` are case-sensitive by default, and an exact answer is the safer one for "which commit removed this line".
- How to change it: `case_sensitive: true` in `Request::read`.

## Group keys of `activity`, and groups from several repositories

- Where: `src/mcp/tools/history.rs`, `activity`
- Question: A group key is a string. What is it for `path` when several repositories are selected, and how do groups of several repositories combine?
- Guess made: `path`: `<repository id>/<path>`, always, also when one repository is selected; that is the form `map` takes as `node`. The other keys are the history module's: the repository id, `Name <email>` after mailmap, `YYYY-MM` of the committer time in UTC, the attribution kind. Groups with the same key in several repositories become one group: `commits`, `added` and `deleted` are summed, and `authors` counts the distinct author emails (after each repository's own mailmap, lowercased) across them. Order: `commits` descending, then key ascending.
- Why: `src/main.rs` exists in most repositories, and adding their counts would mean nothing. The same month, kind or person across repositories is what a caller asking about several repositories wants in one row. Distinct authors cannot be summed, which is why `history::activity_tallies` was added.
- How to change it: The `key` match in `activity`. For plain paths when one repository is selected, test `plans.len() == 1` there.

## `signals`

- Where: `src/mcp/tools/history.rs`, `Request::wants_signals`, `commit_signals`, `activity`
- Question: When is `signals` set, and over what, in a call that covers several repositories and several pages?
- Guess made: Set for `log`, `pickaxe` and `activity` whenever `author` was given (any of its fields), and for `activity` with `group_by: kind`. The two numbers are the history module's, summed over the selected repositories: commits in range that pass the path and symbol filters before the author filter, and how many of those have any attribution signal. For `log` and `pickaxe` they are counted on the first page and carried in the cursor, so every page shows the same numbers without walking the range again. For `pickaxe` the count is of commits in range, not of commits whose diff matches. `blame` never has it.
- Why: The contract's comment: "set when author or kind was used: AI counts are a lower bound". A reader of any page needs the denominator.
- How to change it: `wants_signals` for when; `commit_signals` for what; drop `"g"` from the cursor state to recount on every page.

## What a cursor holds, and what a later page costs

- Where: `src/mcp/tools/history.rs`, `Place`, `offset_of`
- Question: `limit` and `cursor` apply to every `op`. What does a cursor remember?
- Guess made: `log` and `pickaxe`: the repository, where to go on inside it (at its start, after a commit, or at the commit a scan was cut at), the number of commits served so far and the `signals`. A later page costs what the first one did. Each page asks for one commit more than it needs, so `more` is exact for `log`; for `pickaxe` that extra question can itself reach the cap, and then the page ends with `more: true`. `blame` and `activity`: an offset. Their whole list is computed again on every page (the blame of a file is kept in memory by the history module; activity walks the range again). A cursor is checked against the call's arguments and against the indexed head of the ref the call reads in each selected repository; a push to a repository the call does not select leaves it valid.
- Why: A commit id survives a rebuild, and the two lists that page by offset are short or ranked by count, where no key marks a position.
- How to change it: `Place::read` and `Place::write` for the state; `blame` and `activity` for the offset.

## A head that moves while a call runs

- Where: `src/mcp/tools/history.rs`, `run`, `attempt`, `open`
- Question: A call first resolves heads and bounds in every repository and then queries them one by one, while the indexer may commit a new head in between. What then?
- Guess made: Before each query the tool checks that the repository is still at the head it planned with. If not, the call starts over, at most three times; after that it answers `not_indexed` and asks for the call to be made again.
- Why: An answer whose `resolved` entries, cursor and commits come from two different heads would not be reproducible.
- How to change it: `ATTEMPTS`, or the check in `open`.

## The list of the chosen `op` is always present

- Where: `src/mcp/tools/history.rs`, `attempt`
- Question: `commits`, `blame` and `groups` are optional in `HistoryResult`. Is an empty list left out?
- Guess made: No. The list that belongs to the `op` is present and may be `[]`; the other two are absent. A `repo` glob that matches nothing gives `{"more": false, "commits": []}`.
- Why: A caller can tell "nothing matched" from "this op does not return that list" without knowing the op.
- How to change it: The three `Some(paged.items)` assignments in `attempt`.

## Work per call is bounded per repository, not per call

- Where: `src/mcp/tools/history.rs`, `plan`, `commits`, `activity`
- Question: How much may one call do when `repo` selects hundreds of repositories?
- Guess made: Every call opens every selected repository once to find its head and to resolve `since` and `until` (the session keeps 32 open, so the rest are opened and closed). `log` then reads repositories in id order until the page is full. `pickaxe` scans one repository after another, each up to its own cap, until the page is full or a scan is cut. `activity` walks the range in every repository on every page. Nothing limits the total.
- Why: The module caps are per repository, and the tool cannot see how much of a cap a scan used. Not measured: only two small repositories were run.
- How to change it: Measure on the corpus first. A cap across repositories would go into the loop in `commits`, reported like a cut scan.

## Edits outside the tool file

- Where: `src/history/mod.rs`, `src/history/query.rs`, `src/history/diff.rs`, `src/history/search.rs`
- Question: Which query functions did the tool need that the history module did not have?
- Guess made: Two, both additive.
  - `history::activity_tallies` and `ActivityTally`: the groups of `activity` with the set of author emails behind each count, in key order and without `limit`. `history::activity` is now that list counted, ordered and cut; its answers did not change.
  - `history::pickaxe_scan_from` and `ScanFrom`: a pickaxe scan that begins at the start of the range, after a commit or at a commit, and that names the commit a cut scan stopped at with `first_parent: false` too. For it `Range` gained the field `at` beside `after` and `walk` reads both (`query.rs`); `pickaxe_scan` keeps hiding the commit off the chain, as before (`diff.rs`); the one place that builds a `Range` by hand sets `at: None` (`search.rs`).
- Why: Distinct authors cannot be merged from counts. Without a place to begin at, a scan with `first_parent: false` that was cut could never be continued: starting after the last commit found stops at the same place again.
- How to change it: Both functions have a unit test beside them (`query.rs`, `diff.rs`); the cut and continued scan is in `tests/tool_history.rs`, which needs about 10,000 files for it.

# The `links` tool

Guesses made while `src/mcp/tools/links.rs` was written, folded in from `docs/assumptions/tool-links.md`. Where the pass that merged the seven tools changed what an entry says, the entry says so.

## The ends of a repository edge are locations

- Where: `src/mcp/tools/links.rs`, `xedge_end`
- Question: Contract 3.2 types an end as `Loc | { repo }`. For `package`, `schema` and `route`, which is it? The `xedge` row holds the consumer's file and line and, when known, the provider's.
- Guess made: A code location, `{repo, path, commit, lines: [n, n]}`, at each end that the row names a file for. `lines` is left out when the row's line is 0 or absent. The bare `{repo}` is used only when the row names no file, or the repository has no `derived_head`. `commit` is `repo.derived_head`: the head of the first tracked ref, which is the commit the row was derived from.
- Why: "Locations, not prose". With bare repositories, two rows that differ only in the file that states the dependency would be the same edge twice, and nothing in the response would say where a dependency is declared. A location is also what the read-set can record.
- How to change it: `xedge_end` returns the `LinkEnd`; make it always return `LinkEnd::Repo`.

## `text` of a repository edge is the consumer's line

- Where: `src/mcp/tools/links.rs`, `SourceReader`, `read_file`
- Question: At `detailed`, `text` is "the source line that states the link". For an edge between repositories, which line, and what if it cannot be read?
- Guess made: The line at the `from` end: the manifest line or the call site in the consumer, read from its mirror at the commit of the location, without its line break. It is left out when the edge has no line, the file is over `[index] max_text_bytes`, or the repository, commit or file is not in the mirror. Any other failure of the mirror fails the call. Only the edges on the page are read, each file once.
- Why: `text` is optional in the contract, and the line is truth that can be re-read, so its absence loses nothing that the location does not still give.
- How to change it: `SourceReader::line`.

## `resolved` is never present

- Where: `src/mcp/tools/links.rs`, `answer`
- Question: Every response has `resolved`, "one entry per When argument and repository". `links` takes no `When` argument.
- Guess made: The field is always absent. The commits an answer speaks about are on its locations: the pinned commit on an anchor's code end, the head it was compared with in `drift.head`, the derived commit on both ends of a repository edge.
- Why: There is nothing a caller wrote that was resolved.
- How to change it: Fill `LinksResult.resolved` in `answer`.

## What a hop is

- Where: `src/mcp/tools/links.rs`, `Walk::run`, `Walk::landing`, `Node`
- Question: `depth` is 1 to 5. The edges join notes, lines of notes, places in code and repositories. Which of them does the next hop start from, and with which edges?
- Guess made:
  - Hop 1 is the subject's own edges. Each later hop takes the edges of every place the hop before reached that was not expanded before. `direction` applies at every place: `out` takes the edges that start there, `in` those that end there.
  - A repository reached through a package, schema or route edge is expanded as a `repo` subject would be: its repository edges, and the note lines that cite code in it or whose author was served code in it.
  - A note reached through an edge that names the note (a relation line, `src`, a mention, a read-set entry) is expanded whole: every line of it.
  - A pointer `[[Note#^line-id]]` followed outwards lands on that line only, so the next hop is what that one claim rests on.
  - An edge followed inwards starts at a line; the walk lands on the whole note that holds the line, because what points at a claim mostly names its note (a mention, a citation, a read-set entry) and not the line.
  - A file or symbol that an anchor or a read-set entry names is expanded only when edges in are taken (`both`): to the other note lines that cite it. Code has no edges out in the vault tables.
  - A whole commit, and a repository an anchor names without a usable commit, are ends and are not expanded. A repository reached through an anchor is not walked along its package edges: the anchor names a place in it, not the repository.
  - A place an edge names and the index does not hold (a note that a read-set lists and that was deleted since) has no edges and is passed over.
- Why: These are the readings under which "how many hops from this claim to code or to someone's words" has one answer, and under which the reverse walk (who rests on this) is not cut off at hop 2. `vault::links_walk` expands whole notes only; the tool differs from it in following a pointer to its line and in going through code with `both`.
- How to change it: `Walk::landing` decides where an edge leads; `Walk::repo_edges` and `Walk::vault_edges` decide what a place's edges are.

## `kind` narrows what is followed, not only what is listed

- Where: `src/mcp/tools/links.rs`, `Walk::vault_edges`, `Walk::repo_edges`
- Question: With `kind: ["evidence"]` and `depth: 3`, may the walk pass through a relation to reach an evidence edge?
- Guess made: No. Edges of other kinds are neither reported nor followed, as in `vault::links_walk`.
- Why: A hop count is only meaningful along edges of the kinds asked for: "three evidence hops from a source" must not include a hop nobody asked about.
- How to change it: Move the kind test in both functions to after the far end is added to `next`.

## An edge is reported once, at the first depth it is met

- Where: `src/mcp/tools/links.rs`, `identity`, `Walk::report`
- Question: "No duplicates": what makes two edges the same?
- Guess made: Everything but `depth` and `text`: kind, both ends in full, name, label and drift. The depth reported is the hop the edge was first found at.
- Why: The same row can be met from either of its ends, and in a later hop from a place reached another way.
- How to change it: `identity`.

## Order of edges

- Where: `src/mcp/tools/links.rs`, `Walk::run`, `end_key`
- Question: Contract 3.2: "depth, then repository, path and line ascending". Of which end, and what breaks ties?
- Guess made: Depth; then the `from` end by repository, path and first line (a note has no repository, so notes sort before code; a symbol or file location without lines counts as line 0); then the kind as a string; then the `to` end by the same three; then the name; then the rest of the edge. It is the order `vault::links` uses, extended to repository edges.
- Why: Total, and the same after a rebuild.
- How to change it: The sort key at the end of `Walk::run`.

## `path` with repository edges

- Where: `src/mcp/tools/links.rs`, `Walk::repo_edges`, `Request::read`
- Question: A `repo` subject may carry `path`. What does it mean for package, schema and route edges, and is the path checked?
- Guess made: An edge out is kept when the consumer's file (`src_path`) is the path or lies under it; an edge in when the provider's file (`dst_path`) does, and never when the row has no provider file. Leading and trailing slashes are dropped, and `/` alone is the whole repository. The path is not checked against the tree: a path that never existed gives an empty list, the same as one that has no links. Only the subject is narrowed; a repository reached at a later hop is taken whole.
- Why: The same "at or below" rule the vault uses for anchors. A file that is gone at the head can still be cited by a note, so "not in the tree" cannot be an error.
- How to change it: The `at_or_below` test in `Walk::repo_edges`.

## A kind the subject cannot have is an error when named

- Where: `src/mcp/tools/links.rs`, `Request::read`
- Question: `xedge` rows name files and lines, never symbols, and none starts or ends at a note. What does `kind: ["package"]` mean with `symbol`, or with a `note` subject? And what does leaving `kind` out mean there?
- Guess made: Naming `package`, `schema` or `route` with a `note` subject, or with `symbol`, is `invalid_argument` on `kind`, with a message that says what to ask instead. With `kind` left out, the default is every kind the subject can have, so those three are simply not part of the walk. Other combinations that happen to be empty (an anchor `out` of code, a relation at a repository) are empty lists, because the kind can appear later in the same walk.
- Why: Rule 5. `LinksResult` has no `skipped` field to report it in, so the only way to say "this filter cannot match" is an error; an empty list would read as "this code has no dependencies".
- How to change it: The `no_repo_edges` block in `Request::read`.

## A repository without an indexed head has no known repository edges

- Where: `src/mcp/tools/links.rs`, `answer`, `derived_head`
- Question: The subject is a configured repository that was never fetched, or has no indexed ref. The vault can still hold anchors into it.
- Guess made: When the walk includes `package`, `schema` or `route` (also by leaving `kind` out), the call fails with `not_indexed` and a message that says to ask for `anchor` and `evidence`. With only vault kinds it is answered.
- Why: An empty list of dependencies for a repository nobody has read would be a wrong answer that looks right. The cost is one more call on a root that is still being fetched.
- How to change it: The first branch of `answer`.

## A subject that does not exist is an error, whatever is asked about it

- Where: `src/mcp/tools/links.rs`, `run`, `answer`
- Question: When is a `repo` or `note` checked?
- Guess made: Before anything else. A `repo` that is not a configured id is `not_found`; it is one id, so a `*` in it matches nothing. A `note` goes through `vault::links`, which answers `not_found`, `ambiguous` (with the candidates) or `not_indexed` (the file is there and the catalog has not read it), and `not_found` for a `line_id` no line of the note has. This happens even when the direction and kinds asked for could not return anything.
- Why: A typing mistake must not look like an empty result.
- How to change it: The `match` at the top of `answer`.

## One line of a note, inwards

- Where: `src/vault/query.rs`, `note_links` (not changed here); `src/mcp/tools/links.rs` passes `line_id` through
- Question: With `line_id` and `direction: in`, which edges end at the line?
- Guess made: Only pointers that name the line (`endorses`, `supersedes`, `contradicts`, and mentions written with `#^id`). Mentions of the note, citations of it and read-set entries are about the note as a whole and are listed only without `line_id`. This is the vault module's guess; the tool keeps it.
- Why: A read-set records the note, not a line of it.
- How to change it: `note_links` in the vault module.

## Group keys

- Where: `src/mcp/tools/links.rs`, `answer`, `Found::far_repo`; `vault::link_groups`
- Question: What is the key of each `group_by`, and what is counted?
- Guess made:
  - Every edge of the whole walk is counted once, not the edges of one page. Groups are then paged by `limit` and `cursor` like edges. An edge without the attribute is counted under the empty key.
  - `kind`, `tier`, `drift`, `author`: as `vault::link_groups` gives them. `author` is the author of the note line the edge starts at, as `agent@id`; a repository edge and a relation line have none.
  - `repo`: the repository at the end of the edge away from the place the walk stood at when it found it; when that end is a note, the repository at the near end; else empty. So "who depends on this repository" (`direction: in`) is counted by consumer, and a note's anchors by the repository they point into. With `both`, an edge that two places of the same hop both see is keyed from the one the walk came to first, in the fixed order of places.
- Why: Keyed by the `to` end, as the vault module does, every edge into a repository would fall under that one repository, which answers nothing.
- How to change it: `far_repo` is set in `Walk::repo_edges` and `Walk::vault_edges`; to use the vault's rule, pass `"repo"` to `vault::link_groups`.

## What a cursor is valid for, and what a page costs

- Where: `src/mcp/tools/links.rs`, `index_state`, `answer`
- Question: A cursor "expires when an indexed head moves". Which heads does a `links` call read, and is the vault one of them?
- Guess made: The cursor's scope is the indexed head of every tracked ref in the catalog (`repo_ref`), the commit each repository's edges were derived from (`repo.derived_head`), and one more entry that stands for the indexed vault: a digest of every note's path and checksum. So a vault pass that changed any note also answers `cursor_expired`. The position is an offset into the ordered list. Every page walks the whole graph again to the asked depth and then cuts; there is no cap on the size of a walk besides `depth`, and so nothing is truncated except by paging.
- Why: Anchor, relation and evidence edges come from notes, and an offset into a list that changed would skip or repeat edges without saying so. A cap would need a flag the response shape does not have.
- How to change it: `index_state` for what expires a cursor; `answer` for the paging.

## One addition to the vault module

- Where: `src/vault/mod.rs`, `links_each`; `src/vault/query.rs`, `links_each_impl`
- Question: `vault::links` reads the catalog's note table on every call. A walk asks about hundreds of notes.
- Guess made: Added `vault::links_each`: `vault::links` for a list of subjects that share what one call looks up. The tool calls it at most twice per hop. Nothing existing was changed.
- Why: One read of the note table per hop instead of one per note.
- How to change it: The tool's `Walk::vault_edges` is the only caller.

## What `links` can and cannot say about claims that rest only on AI-written notes

- Where: `tests/tool_links.rs`, `which_claims_rest_only_on_other_notes`, `a_chain_of_ai_written_notes_three_hops_deep_is_walked`
- Question: The tool is meant to let an agent count hops from a claim back to code or to a person's words. How far does it get by itself?
- Guess made: It answers this much:
  - For a line written through `note_append`, `kind: ["evidence"], direction: "out", depth: 5` lists what its author was served (hop 1), what the authors of those notes were served (hop 2), and so on. The first hop whose `to` end is code or a commit is the distance to code; the first whose `to` end is a note under `sources/` is the distance to what someone said. A line whose hop 1 reaches neither was written from derived notes alone. On the fixture vault that is line 12 of `projects/q1-plan.md` (three hops from a source, two from code), line 14 of `decisions/refund-window.md`, and the three lines of the review.
  - `kind: ["relation", "anchor"]` gives the same walk along what the lines cite instead of what was served. The two can disagree, and the difference is itself a finding: the plan's line cites a meeting its author was never served.
  - `group_by: "author"` says whose lines a walk is made of, as `agent@id`.
- And it cannot say:
  - whether a line was written by a model or a person. An edge carries no author, and `agent@id` is a name. The kind is in the author record, which `read` (each line's `author.kind`) and `search` (`author: {kind}`) serve. Three of the five lines above are the owner's own.
  - that a line rests on the owner's word. `(unsourced - owner fiat, ...)` is not an edge.
  - anything about a line that was not written through `note_append`: it has no write-log entry, so no evidence edges, which is not the same as resting on nothing.
  - what an author used, as opposed to what it was served. A read-set is recorded per write and shared by every line of that write, and it names whole notes.
  - whether a note is a source or derived, other than by its path starting with `sources/`.
- Why: The response shape of contract 3.2 has no author on a `Link` and no layer on a `NoteLoc`, and it is frozen.
- How to change it: A decision note adding `author` (or its kind) to `Link` ends would let one call answer the question outright.
- Settled 2026-12-05: a `Link` from an observation line carries `by: { actor, kind }` (`docs/decisions/2026-12-05-contract-v2-frozen.md`), so the first "cannot say" above no longer holds.

## Measured

- Where: `tests/tool_links.rs`, `measure_links_on_a_synthetic_vault` (ignored by default; `cargo test --release --test tool_links measure -- --ignored --nocapture`)
- Question: What does a call cost?
- Guess made: Nothing was tuned beyond `links_each`. Measured, not estimated, on a synthetic vault: 2,000 derived notes and 20 sources, each note with an anchor into one of 50 files of one repository, a citation, two mentions and a relation line, and 200 lines written through `vault::append` with a read-set of five notes and three anchors each. Release build, three runs on the development machine while it was busy with other builds (load average about 22), so the spread is wide; fastest and slowest of the three:

  | Call | Edges in the walk | Fastest | Slowest |
  |---|---|---|---|
  | one note, depth 1, both directions | 19 | 4 ms | 14 ms |
  | one note, `out`, depth 3 | 321 | 9 ms | 75 ms |
  | one note, `out`, depth 5 | 2,277 | 42 ms | 408 ms |
  | one note, `in`, depth 5 | 1,750 | 75 ms | 309 ms |
  | one note, `both`, depth 3 | 3,251 | 113 ms | 652 ms |
  | one note, `both`, depth 5 (reaches the whole vault) | 11,597 | 828 ms | 4.5 s |
  | the same, first page of 20 edges | 11,597 | 897 ms | 2.7 s |
  | the repository, anchors and evidence, depth 1, page of 200 | more than 200 | 68 ms | 128 ms |
  | one file of it | 52 | 3 ms | 4 ms |

  A page costs the whole walk, as the table shows. No repository edges are in the measurement (the repository is not fetched), and no real vault was measured.
- Why: Honest numbers; a walk over the whole graph on every page is the obvious cost to watch.
- How to change it: If deep `both` walks matter, keep the last walk of a session keyed by its cursor scope, or page by a position inside the walk. Most of the time of a `both` walk goes to `vault::links` for the places in code it passes through, each of which reads every anchor into the repository.

# The `note_append` tool

Guesses made while `src/mcp/tools/note_append.rs` was written, folded in from `docs/assumptions/tool-note_append.md`. Where the pass that merged the seven tools changed what an entry says, the entry says so.

## The index after a write, in the process that holds the lease

- Where: `src/mcp/tools/note_append.rs`, `run_at`; `src/vault/mod.rs`, `append_and_index`
- Question: The new lines must be there for the next `search`, `read` or `links` call of the same session. Who indexes them, and when?
- Guess made: The tool calls `vault::append_and_index` with the session's lease. With the lease, one pass over the whole vault (`store::sync_vault`) runs before the call returns, so the answer comes back only after the catalog has the lines, the write and its read-set. The pass is the full rebuild of the vault tables that the indexer runs anyway. If the pass fails (for example the indexer thread holds the catalog for longer than SQLite's 5-second wait) the call still succeeds: the lines are in the vault, and the server wakes its indexer after every successful write, which runs the pass again.
- Why: A write that landed must not be reported as failed, because a retry would meet `stale_checksum`. A pass per write keeps the same-session guarantee without a second, incremental code path into the vault tables.
- How to change it: Pass `None` instead of `ctx.lease()` to leave every pass to the indexer thread, or return the pass's error beside the result from `append_and_index`.

## A write by a process that does not hold the lease

- Where: `src/mcp/tools/note_append.rs`, `run_at`; tests `a_reader_writes_and_the_lease_holder_indexes` and `a_client_writes_through_the_binary_over_stdio` in `tests/tool_note_append.rs`
- Question: Only the lease holder may write the catalog. What does a reader's write look like, to itself and to the others?
- Guess made: The write lands and is answered exactly as in the lease holder: same checks, same lock, same log, same response. The reader does not touch the index. Until the lease holder's next pass over the vault:
  - a `read` of the note serves the file as it now is, with its new checksum and the new lines parsed, so read, append, read, append works without waiting; the lines carry no `write_id` yet, because that comes from the index;
  - a `literal` or `regex` search finds the lines if the catalog already knows the note, because those modes read the files; a `words` search, any search in a note the write created, `links` (relations, anchors, evidence edges) and the counts of `status` do not show them;
  - the lease holder's server looks at the vault every tick (at most 5 seconds, less with a shorter `[fetch] poll_seconds`), sees the changed files and runs the pass. The reader's open catalog then shows the lines without being reopened.
  A reader that takes the lease over (its holder went away) indexes its own writes in the call from then on, earlier ones included, since the pass covers the whole vault.
- Why: One writer of the catalog is the rule the lease exists for. Waiting in the tool call for another process's pass would make a write as slow as that process's tick, and would never return if it had gone.
- How to change it: To make a reader wait, poll the catalog for the write id in `run_at` with a deadline, and say in the response whether it was indexed; that needs a field the contract does not have.

## The order of `written` and `text`

- Where: `src/mcp/tools/note_append.rs` (module documentation); produced by `vault::append`
- Question: Contract 3.2 gives every list a total order and names none for `written`. File order, or the order of the call?
- Guess made: The order of the call: observations as given, then relations as given. Entry `i` of `written`, entry `i` of `text` and entry `i` of the log's `lines` are the same line, and `i` is the index `invalid_line` uses. In a note whose Relations section comes before its Observations section the line numbers in `written` are therefore not ascending; each still names its own line.
- Why: The caller needs to know which of its lines got which line id. The order depends on the call alone, so it is the same after a rebuild.
- How to change it: Sort `written` (and `text` with it) by `line` in `run_at`.

## No page, no cursor, no `resolved`

- Where: `src/mcp/tools/note_append.rs`; `docs/contract/tools-v1.json`
- Question: The tool rules ask for paging with cursors, `cursor_expired` and `resolved` entries. What do they mean for the one write?
- Guess made: Nothing. The schema gives the tool no `cursor`, no `limit` and no `When` argument (each is `invalid_argument` on its name), and `AppendResult` has no `more`, `cursor` or `resolved`. The response is never cut: at most 100 lines per call. The tool cannot answer `cursor_expired` or `ambiguous`. A head that moves between two writes changes nothing; the guard of a write is `expected_checksum`.
- Why: Contract 3.2 writes `AppendResult` without `Base` and `Page`.
- How to change it: A contract change.

## `expected_checksum` for a note that does not exist is `not_found`

- Where: `src/mcp/tools/note_append.rs`, `for_the_caller`
- Question: `vault::append` answers a call with `expected_checksum`, no `title` and a missing note with `invalid_argument` on `title` ("give a title to create it"), because it looks for the title before it compares checksums. A caller who adds the title is then refused by the rules layer: `title` does not go with `expected_checksum`.
- Guess made: The tool turns exactly that answer (field `title`, no `title` in the call, `expected_checksum` in the call) into `not_found`, with a message that says to leave out `expected_checksum` and give a title. Every other error passes through unchanged. A call with neither `title` nor `expected_checksum` on a missing note stays `invalid_argument` on `title`.
- Why: `docs/ASSUMPTIONS.md` ("Where a write is refused") already lists this case as `not_found`; the check order in `append_impl` makes it unreachable without a title. The tool may not change the vault module's behaviour, so it corrects the answer on the way out.
- How to change it: Move the checksum guard of `append_impl` above its title check and delete `for_the_caller`.
- Status (2026-12-05, stale-entry pass): still in place. This entry is the accurate account; "Where a write is refused, and where it is an error" lists the outcome only.

## A write number is spent once its log line is written

- Where: `src/mcp/tools/note_append.rs`, `run_at` and `number_is_free`
- Question: The log line is written before the note. When the note then cannot be put in place, the entry is an abandoned write. Does the next write reuse its number?
- Guess made: No. After a failure that carries no contract code (a file-system or internal failure, the only kind that can come after the log line), the tool looks in the session's log file for the id it just used. If it is there, or the log cannot be read, `ctx.writes` goes up anyway. A failure with a contract code (`refused`, `invalid_argument`, `invalid_line`, `stale_checksum`, `not_found`) is raised before anything is written and spends nothing, so `n` still counts the writes of the session whenever nothing went wrong on disk.
- Why: The index keeps the first log entry of an id and ignores a second one, so a reused id would lose the write that did land. Known edge, inherited from the vault pass: a retry with exactly the same lines leaves two entries naming the same line, and the index credits the line to the earlier, abandoned one.
- How to change it: `number_is_free`; or number writes in `vault::append` from the log itself.

## Where the agent, the harness and the model come from

- Where: `src/mcp/tools/note_append.rs`, `run_at`; `Ctx::writer`; `vault::session_author`
- Question: Which of the three can a call influence?
- Guess made: Only the model, and only when the config does not pin one. The agent is `ctx.agent`, set when the process starts; a session without one, or with one that has no `[agents.<name>]` table, is `refused` before anything else in the call is looked at (after the schema and the rules, which need no file). An argument named `agent`, `author`, `principal`, `harness`, `session` or `kind` is `invalid_argument` on that name, like any unknown key. The harness is the client's `clientInfo` name and version as the server captured it, unless pinned. A `model` argument for an agent with a pinned model is ignored without an error, as the schema's description says, but must still have the form `provider/model`.
- Why: Contract sections 1 and 5.1.
- How to change it: `vault::session_author` for the precedence; the schema for what a call may carry.
- Status (2026-12-11): config schema 1 is withdrawn (`docs/decisions/2026-12-11-schema-1-withdrawn.md`). The writer is the chain the session was started with (`--as` and `--for`; `--agent <name>` is `--as agent:<name>`), a session without a chain is `refused` when it writes, and a chain that names an agent the config does not list does not start.

## The write does not read itself

- Where: `src/mcp/tools/note_append.rs`; `src/mcp/readset.rs`
- Question: Is the note a write names "served" to the session?
- Guess made: No. `AppendResult` has other keys beside `note` and `checksum`, so the collector does not take it for a location; the lines at `detailed` are the caller's own. The read-set a write logs is the session's as it stood when the call arrived, and the write is counted under `tools.note_append` only afterwards, so the second write of a session logs `"note_append": 1`. A failed write is not counted.
- Why: `docs/ASSUMPTIONS.md`, "What the read-set records". A note the session only wrote to is not evidence for what it wrote.
- How to change it: Record `{note, checksum}` in `Ctx::record_served` for `ToolName::NoteAppend`.

## One reading of the clock per call

- Where: `src/mcp/tools/note_append.rs`, `run` and `run_at`
- Question: The stamp needs the server's local date and the log an exact time.
- Guess made: `run` reads `util::today_local()` and `util::now_unix()` once and hands both to `run_at`, which tests call with fixed values. The stamp date, the `created` date of a new note and of a new author record are that one local date; the log's `time` is that instant in UTC. Around midnight the local date and the UTC date of `time` differ, which is what the contract describes.
- Why: Contract 4.2 ("today is the server's local date; the exact time is in the write log").
- How to change it: `run`.

## Two sessions creating the same note

- Where: `vault::append` (observed, not decided here); test `of_two_sessions_with_the_same_checksum_exactly_one_wins`
- Question: Two calls without `expected_checksum` create the same note at the same moment. What does the loser get?
- Guess made: Exactly one creates the note. The other finds that the note exists and has a `title` in its call, and is answered `invalid_argument` on `title` ("title is only for creating a note"), not `stale_checksum`. Two calls that expect the same checksum of an existing note: one succeeds, the other gets `stale_checksum` with the checksum the winner left.
- Why: The order of checks in `append_impl`, which this tool passes on.
- How to change it: Answer `stale_checksum` with the current checksum when a note that was to be created exists; in `append_impl`.
- Status (2026-12-12): that test was removed when the `note_append` tests were thinned (`docs/decisions/2026-12-11-schema-1-withdrawn.md`). Both races are tested in `tests/vault_append.rs`: `of_concurrent_creators_of_one_note_exactly_one_succeeds` (the loser is `invalid_argument` on `title`) and `of_concurrent_writers_with_one_checksum_exactly_one_succeeds` (the loser is told the winner's checksum).

## How the read-set is tested

- Where: `src/mcp/tools/note_append/tests.rs`, `a_write_logs_what_the_session_was_served_before_it`; `tests/tool_note_append.rs`, `the_log_holds_what_the_session_was_served`; `tests/pipeline.rs`, `write_through_the_tool`
- Question: The sequence to verify is search, read, symbol and history calls and then a write. The tool was written while the files of those tools still answered `not_indexed`.
- Guess made: Two tests, and since the integration pass a third. Inside the crate, the modules' own answers (`text::search`, `vault::search`, `vault::read`, `syntax::definitions`, `history::log`) are served to the session through `call_with`, the same validation and recording step `call_tool` uses, and the log line is compared with those answers. From outside, the same calls go through `call_tool`; what the log must hold is worked out from whatever each call answered, with the collector's public walk. That test let a placeholder pass; it now requires every call to succeed, checks the count per tool exactly, and requires `search`, `read` and `links` to show the written line. The pipeline test writes through the tool after real searches and reads and compares what the other tools serve of it before and after a rebuild. Two other tests still put read-set entries into `ctx.read_set` by hand, to have evidence edges to look at.
- Why: Six tool files were written at the same time; none could be called from the tool's own branch.
- How to change it: The lists of calls in the three tests.
- Status (2026-12-12): the test inside the crate, `a_write_logs_what_the_session_was_served_before_it`, was removed when the `note_append` tests were thinned (`docs/decisions/2026-12-11-schema-1-withdrawn.md`). Two tests are left: `the_log_holds_what_the_session_was_served` and `write_through_the_tool`.

# Bringing the eight tools together

Guesses made in the pass that merged the seven tool branches (`search`, `read`, `symbol`,
`map`, `history`, `links`, `note_append`) beside `status`. The per-tool files under
`docs/assumptions/` were folded into the seven sections above this one and deleted. The
branches merged without a textual conflict; what follows is where the tools disagreed
with each other once they ran side by side.

## `resolved` lists every `When` and every `ref` that was given

- Where: `src/mcp/support.rs`, `resolved_ref`, `resolved_rev`, `ResolvedSet`, `WHEN_REF`, `WHEN_COMMIT`; the callers in `search.rs`, `read.rs`, `symbol.rs`, `map.rs` and `history.rs`
- Question: Contract 3.2 says `resolved` holds "one entry per When argument and repository". `read`, `symbol` and `map` also listed their `ref` argument (and `read` its `commit`); `search` and `history` did not. Three tools each built the entry with a copy of the same function.
- Guess made: One rule and one implementation. Every tool lists each `since`, `until` and `as_of` it resolved and each `ref` the caller gave, per repository that answered, in the order `since`, `until`, `as_of`, `ref`, `commit`, then by repository id. The entry of a ref is always `as: "ref"`, the full ref name, the indexed head and its committer time. `map` alone also lists the default ref, as `HEAD`, because nothing else in its concise answer names a commit. `links`, `note_append` and `status` take neither and never return the field. A test asks the five tools for the same ref and compares the entries as JSON.
- Why: A short ref name means a different commit in every repository, and with a glob or the default selection the entries are the only place a caller sees which repositories an answer covers. Leaving `ref` out of `read`, `symbol` and `map` would have been the smaller reading of the contract, and would have left `map` without any commit.
- How to change it: To list `When` arguments only, remove the `resolved_ref` calls; each is one line. The contract's comment on `Base` should then say so, or say the opposite, by decision note.

## A repository that does not track the ref, or does not have the commit

- Where: `src/mcp/support.rs`, `WhenArg`; `search.rs`, `symbol.rs` and `history.rs`, each at its `find_head`
- Question: The three tools that fan out over repositories each had a rule for a selected repository that does not track `ref`: `symbol` failed for one named outright and left the others out, `search` always left it out, `history` always failed. `history` also failed when one repository lacked the commit a `since` or `until` named.
- Guess made: `symbol`'s rule everywhere. Named outright in `repo`, the repository must answer and is `not_found`; selected by a glob or by default it is left out, and `resolved` lists those that answered; a ref no selected repository tracks is `not_found`. A commit id or ref name given as `since`, `until` or `as_of` belongs to the repositories that have it, and is `not_found` when none does. `search` and `history` now read their bounds through the same `WhenArg`.
- Why: One call over hundreds of repositories with different branch names has to be possible, and a commit id is in one repository by nature. The answer is not silent about it, because `resolved` names who answered.
- How to change it: The `is_named` branch at each `find_head`; `WhenArg::resolve` and `WhenArg::check`.

## A repository that is not indexed: the tools still differ

- Where: `search.rs` and `symbol.rs` (left out unless named), `map.rs` (counted as nothing above a repository), `history.rs` (the call fails), `links.rs` (the call fails when repository edges are in play)
- Question: A configured repository has no index yet: the first sync is still running, or its upstream cannot be fetched. What does a call that selects it by default answer?
- Guess made: Nothing was changed in this pass. `search`, `symbol` and `map` answer from the repositories that are indexed and say nothing about the rest; `history` fails with `not_indexed`, naming up to five. Each is recorded under its tool. The acceptance pass later closed the worst case, an empty answer, for `search` and `symbol`; an answer that has hits is still silent about the repositories it left out.
- Why: Both readings break something. Leaving a repository out without a word is against contract rule 5; failing makes every default call unusable for the length of a first sync and for as long as one upstream is broken. Saying which repositories were left out needs a field no response has, which is a contract change and so the owner's decision.
- How to change it: Add a field to `Base` (for example `unindexed: string[]`) by decision note, fill it in the four tools, and make `history` leave such repositories out like the others. Until then `status` is the only place that lists them.

## A whole note is named without lines

- Where: `src/mcp/tools/read.rs`, `read_note`
- Question: `read` named a file read whole as `{repo, path, commit}` and a note read whole as `{note, checksum, lines: [1, n]}`, while `links`, `map` and the read-set name a whole note by path and checksum.
- Guess made: `read` drops `lines` from the location of a note it returned whole. A span that was asked for, and a note cut by `max_lines`, keep theirs.
- Why: The same thing is then the same JSON from every tool, which a test compares.
- How to change it: The `whole` closure in `read_note`.

## What the pipeline test asks of the tools

- Where: `tests/pipeline.rs`, `tool_calls`, `tool_answers`, `assert_contract_shape`, `write_through_the_tool`, `the_tools_agree_with_each_other`
- Question: "Delete the index, rebuild, and get identical answers", for eight tools of which one writes and one reports state.
- Guess made:
  - 111 distinct calls are asked on the full fixture: every tool, every `op`, both verbosity levels, each kind of target, filter, grouping and paging, each paged answer followed to its second page. 109 succeed; the other two are writes that must be refused. The answers are compared as JSON, cursors included, across a rebuild and against a root built from nothing at the same heads.
  - The fixture's story takes things away (a branch is deleted, a repository leaves the config, a default ref changes). Each call says what it needs; where the root no longer has it the call may fail with `not_found` or `not_indexed`, and that error is then the answer compared. After the config edit 63 of 106 calls succeed (67 before the acceptance pass: four searches that find nothing while `payments` has no index are now `not_indexed`).
  - `status` is called at both levels and must succeed. Only what it says about content is compared (indexed commits, counts, the vault, the author); lag, times and the role are `state`.
  - `note_append` succeeds twice per root, once at each level, through the tool, after real searches and reads. The note, the author record and the log entry are truth from then on; a root built from nothing for comparison is given the same files. What the writes answered must be what `read`, `links` and `status` serve from every index.
  - Every answer is checked against the contract whatever tool gave it: it round-trips through its response type, has no detailed field at `concise`, a cursor exactly when `more` is true, and locations and `resolved` entries written one way.
- Why: A write cannot be repeated for a comparison, and its `write_id` holds a random session; what can be compared is what the index serves of it. No difference between a rebuilt, a followed and a fresh index was found.
- How to change it: The list in `tool_calls`; the floors on the number of successful calls are in `tool_answers`.

## `exograph call` already exited non-zero on a tool error

- Where: `src/main.rs`, `main`; `tests/pipeline.rs`, `the_tools_agree_with_each_other`; `tests/foundation.rs`, `the_binary_syncs_a_root`
- Question: It was reported that `exograph call` exits 0 when the tool returns an error.
- Guess made: Not reproduced, and no code was changed. The binary prints the error body on standard output, the message on standard error, and exits 1; it did so before this pass for an unknown tool (tested in `tests/foundation.rs`). A test now runs a failing call of each of the eight tools through the binary and checks the exit status, the body, and that the body is the one the library gives.
- Why: The likeliest source of the report is a pipeline such as `exograph call ... | head`, whose status is that of the last command.
- How to change it: Not applicable.
- Status (2026-12-05, stale-entry pass): not a guess; a report that was checked and not reproduced. Kept as a record.

## A command whose output cannot be written exits 1

- Where: `src/main.rs`, `print_out`, `print_err`, `utf8_args` and `main`; `tests/audit_p0_08.rs`, `a_command_whose_reader_has_gone_fails_without_a_panic`; `tests/robustness.rs`, `a_command_whose_message_reader_has_gone_keeps_its_exit_status` and `an_argument_that_is_not_utf8_is_a_usage_error`
- Question: What does the command line do when standard output cannot be written, for one when whatever read it has gone (`exograph call ... | head -c 1`)? And when standard error cannot be written (`exograph ... 2>&1 | head -c 1`)? Both used to panic and exit 101 (audit finding H-17).
- Guess made: When standard output cannot be written, it writes `exograph: could not write the output: <reason>` on standard error, if it can, and exits 1. What the command did before it printed stays done: a `note_append` is written, a credential is issued (and its token, shown only once, is lost). A message on standard error that cannot be written is dropped and changes nothing: the command exits with the status it would have had (0, 1, or 2 for a usage error). An argument that is not valid UTF-8 is a usage error (exit 2), not a panic.
- Why: A closed reader is a failure of the command's purpose, not a bug in the program; exit 1 is the status of every other failure. Standard error carries only messages about the result, so losing one does not make the result fail.
- How to change it: The `Failure::Output` arm of `main` for standard output; `print_err` for standard error.

## A detailed answer is bounded per commit, not per call

- Where: `src/history/query.rs`, `DETAIL_MAX_FILES`, `DETAIL_MAX_SYMBOLS`, `bound_detail`, `without_detail`; called in `src/mcp/tools/history.rs` (`log`, `pickaxe`, `blame`), `src/mcp/tools/search.rs` (commit and diff hits) and `src/mcp/tools/read.rs` (the commit of a diff)
- Question: `verbosity: detailed` adds `files` and `symbols` to every `Commit`. How large may an answer get? Measured before the review pass on `github.com/BurntSushi/memchr` at `bd6068c3`, release build: `history {op: blame, path: src/memchr.rs, limit: 200, verbosity: detailed}` returned 31 spans in 20.8 MB of JSON, because one commit that touched 241 files and 8,130 symbols was repeated on every span it last changed.
- Guess made (changed in the review pass; the first guess changed nothing and recorded the size):
  - A `detailed` commit carries at most 500 `files` and at most 500 `symbols`, the first in the order the lists are in (path, then name). **`Commit` has no field that says a list was cut. This is a gap in the contract, and a silent truncation under rule 5 until it is closed:** a list of exactly 500 entries may be a part of the whole. The whole list of files is in the diff (`read` with the commit) and in `history {op: log, path: ...}`.
  - In a `blame`, the detail of a commit stands on the first span of the page that names it. Later spans of the same commit carry the commit as `concise` does: its location, time and subject. Every field that `detailed` adds is optional in the contract, so this needs no new field; a client finds the detail by the commit id on an earlier span of the same page.
  - Counts made over the whole lists (`search` with `group_by: path`) are made before the cut.
- Why: An answer of tens of megabytes defeats a token budget and can end an MCP session. The two cuts are deterministic, so a rebuilt index gives the same bytes. What remains: `limit` is at most 200, so a `detailed` log is at most 200 commits of 1,000 list entries each; `Hit.text` of a diff hit holds every matching line; `body` is the whole message.
- How to change it: By decision note, add a "cut" flag (or the full counts) to `Commit` and fill it in `bound_detail`. The caps are the two constants. Test: `detail_is_bounded_per_commit_and_not_repeated_across_blame_spans` in `tests/tool_history.rs`.

## Checked on one real repository

- Where: the scratch root this pass built from the public mirror of `github.com/BurntSushi/memchr` (184 files, 287 commits reachable from `master`), with a two-note synthetic vault; `tests/real_root.rs` and `tests/tool_symbol.rs` (both ignored by default)
- Question: Does the merged binary do on real data what the fixtures say?
- Guess made: None; this is what was run, once, on the owner's machine with a release build.
  - `exograph sync --no-fetch` from an empty `index/`: 1.7 s.
  - `exograph serve` was driven over stdio by a hand-written client: `initialize`, `tools/list` (eight tools), `status`, `search`, `read`, a `note_append` that created a note with an anchor, `links` on that note, and a failing `read`. All answered as the contract says; the write was visible to `links` in the same session.
  - 26 calls of the seven read tools through `exograph call` (24.5 MB of JSON, see the entry above), then `rm -rf index/`, `sync --no-fetch`, and the same 26 calls: byte-identical.
  - The two ignored measurements pass on the merged build. `symbol` through the tool, limit 20, concise: `definitions` p50 0.37 ms, `references` p50 1.4 ms and p95 3.7 ms, `callers` and `callees` at depth 2 p50 1.4 and 0.9 ms. Module queries: a diff search for "fix" 51 ms, a pickaxe scan for "unsafe" 59 ms, 200 detailed commits 8.6 ms.
- Why: KICKOFF rule 7. One small repository says nothing about hundreds of them: nothing was run with more than one real repository, and the gates of session 3 (index size, p95 across all shards, full rebuild time) are unmeasured.
- How to change it: `EXOGRAPH_REAL_ROOT=<a synced root> cargo test --release --test real_root --test tool_symbol -- --ignored --nocapture`.
- Status (2026-12-05, stale-entry pass): superseded. The session-3 gates were measured afterwards on eight public repositories in the acceptance pass (`docs/EVAL.md`, and "Acceptance pass on real repositories" below): the text index is 0.18 times the text, and six of the eight index files as a whole are over three times the text they index. The target of hundreds of repositories is still unmeasured.

# Acceptance pass on real repositories

Guesses made while the merged build was driven over MCP stdio against eight public
repositories (`docs/EVAL.md`). The oracle checks found no wrong answer on an indexed root;
the one change below came from using the server while it was still indexing.

## Nothing found is not an answer while something is unindexed

- Where: `src/mcp/support.rs`, `found_nothing_yet`; `src/mcp/tools/search.rs`, `attempt`; `src/mcp/tools/symbol.rs`, `by_name`
- Question: A server started on a new root takes the lease and indexes in the background (28.6 s for the eight repositories). During that time `search {"query": "cJSON_Parse"}` answered `{"hits": [], "more": false}`, and once one repository of eight was indexed `symbol {"op": "definitions", "name": "cJSON_Parse"}` answered `not_found`, "no symbol named cJSON_Parse in the 1 selected repository". Both are false: the name is defined in a repository that was not indexed yet. An assistant that asks first and checks `status` never is told the code base does not hold it.
- Guess made: A call that found nothing, while a repository that a glob or the default selected has no index (or, for `search` with the default scope, the vault has none), fails with `not_indexed` and names up to five of the repositories left out. A call that found something is still answered from what is indexed, as before, and still does not say what it left out. A repository named outright already had to answer. Nothing changes on a fully indexed root.
- Why: Contract rule 5, and 3.3: `not_found` means there is no such thing, `not_indexed` that the index cannot answer for the scope. "No hits" over repositories nobody searched is the same claim as the capped scan of commits that `search` already refuses to pass off as complete. The price is that a root with one repository that can never be fetched gets an error for every search without a hit, until the caller names the repositories that are indexed in `repo`; the message says so. The partial answer with hits needs a field the contract does not have and stays with the owner.
- How to change it: Remove the `found_nothing_yet` calls (two in `search.rs`, one in `symbol.rs`); the tests are `nothing_found_while_a_repository_is_unindexed_is_not_an_empty_answer` and `before_anything_is_indexed` in `tests/tool_search.rs`, and `a_repository_that_is_not_indexed` in `tests/tool_symbol.rs`.

## The evaluation harness is Python scripts, and what counts as agreeing with git

- Where: `eval/` (`mcp.py`, `setup_root.py`, `session.py`, `oracle.py`, `measure.py`); `docs/EVAL.md`
- Question: KICKOFF session 2 asks for `eval/` in four tiers on 20 to 50 approved repositories. The acceptance pass was asked for tier 1 only, small. In what is it written, and when does an answer that differs from git's still pass?
- Guess made:
  - Python 3 standard library scripts that drive the release binary over MCP stdio, so the oracle shares no code with the server and adds no dependency. They are not run by `cargo test` or by CI: they need the network and a root outside the working tree. The corpus is eight repositories nobody approved.
  - `search` and `log` must match exactly. `blame` is compared with `git blame` line by line, and a differing line is "explained" only when `git diff-tree --no-renames` shows that the commit exograph names added a line with that text at that path: git follows renames and diffs with another algorithm. `pickaxe` is compared with `git log -G --no-renames`, and a commit only one side lists is explained only when git's histogram patch of it agrees with exograph. Explained answers are counted apart from exact ones.
  - The generated queries are capped at 4,000 matching lines each, and the session's own writes are part of what a replay compares: every read call is asked again after the last write, and those are the answers a rebuilt index must repeat.
- Why: An oracle that calls a difference in diff alignment a failure would be wrong about git, and one that waves every difference through would check nothing; the rule used can itself be checked with git.
- How to change it: `added_lines` and `histogram_touches` in `eval/oracle.py`. To run the checks in CI, give `setup_root.py` pinned commits instead of heads and cache the mirrors.

# Fixes after the review pass

Guesses made while fixing what an adversarial review of the build confirmed. The contract
files were not changed. What was not fixed is under "Known defects left for the owner" at
the end of this file.

## A git command that talks to a remote has a time limit

- Where: `src/git/mod.rs`, `run_git`, `LS_REMOTE_LIMIT`, `TRANSFER_LIMIT`, `transfer_limit`, `STALL_CONFIG`, `SSH_COMMAND`, `cancel_when`
- Question: `git clone`, `git fetch` and `git ls-remote` were run with no deadline. A remote that accepted the connection and never answered held the one indexer thread for good: no other repository and no note was indexed again, `status` showed nothing, and the `git` child outlived the server. How long may git take, and who stops it?
- Guess made:
  - `ls-remote` is killed after 120 seconds, a clone or a fetch after one hour. `EXOGRAPH_GIT_TIMEOUT_SECONDS` in the server's environment replaces the hour with another whole number of seconds. The config has no key for it, because the keys of `exograph.toml` are the contract's.
  - Every command that talks to a remote also gets `-c http.lowSpeedLimit=1 -c http.lowSpeedTime=30`, so an HTTP remote that sends nothing for half a minute ends the command by itself. These override the same two settings in the user's git configuration.
  - For an ssh URL, `GIT_SSH_COMMAND` is set to `ssh -oBatchMode=yes -oConnectTimeout=20 -oServerAliveInterval=15 -oServerAliveCountMax=4`, but only when neither `GIT_SSH_COMMAND` nor `GIT_SSH` is in the environment and `git config --get core.sshCommand` finds nothing, so a user's own ssh command is never replaced. The check costs one more `git config` process per command to an ssh remote.
  - Only `git` itself is killed. The transport helper it started (`git-remote-http`, `ssh`) is left to end on the closed pipe or on the stall settings above; no process group is used, so Ctrl-C on `exograph sync` still reaches git.
  - A closing server ends the git commands of its indexer (`cancel_when`), so no clone is left running.
- Why: KICKOFF asks for "fresh within minutes of a push" over hundreds of repositories; one hung remote must cost a bounded time. A limit of one byte a second was chosen over the 1,000 the review suggested because a server that is still counting objects sends only keep-alive packets, and a lower bound that cut those off would break large clones.
- How to change it: The constants named above. Tests: `a_remote_that_accepts_and_never_answers_does_not_hold_git_for_ever` and `a_thread_can_have_its_git_commands_stopped` in `src/git/mod.rs`; `a_remote_that_never_answers_fails_alone_and_the_others_are_indexed` in `tests/robustness.rs`.

## A repository that fails is recorded, shown as behind, and tried less often

- Where: `src/store/db.rs` (`META_SYNC_ERROR_PREFIX`, `record_sync_error`, `clear_sync_error`, `sync_errors`); `src/store/indexer.rs` (`sync_catalog`, `poll_remotes_except`, `poll_one`); `src/mcp/tools/status.rs` (`repo_report`); `src/mcp/server.rs` (`Indexer::note_outcome`, `Indexer::start_retry`, `Indexer::collect_retry`)
- Question: A repository whose clone, fetch or remote check failed left no trace but a line on standard error, and `status` kept saying lag 0. `RepoStatus` has no field for an error. What does `status` say, and how often is a failing remote tried?
- Guess made:
  - The catalog gets a `meta` row `sync_error:<repository id>` holding the time the failure was first seen and the latest message. It is `state`: written by a failed sync or remote check, removed by the next one that reaches the remote. It is not part of rebuild equality.
  - `status` counts such a repository as behind and lists it at `concise`. For each of its indexed refs `lag_seconds` is at least the seconds since the failure was first seen (at least 1): the index may be that far behind a remote nobody could ask. A ref that was never indexed keeps `null`. The message itself is not in the answer.
  - In the server, a repository that failed is no longer asked or fetched in the ordinary pass at all. It is tried again on a thread of its own, one such repository at a time, after `poll_seconds` times two to the number of failures in a row (at most 15 minutes); when a try succeeds it returns to the ordinary pass. So a remote that stalls on every try holds up the other repositories once, in the pass that first meets it (at most the stall limit above), and never again. `exograph sync` always tries everything, in order.
  - One remote that cannot be asked no longer ends the poll for all of them.
- Why: Contract rule 5: the server must not report "up to date" for a repository it could not check. Reusing `lag_seconds` keeps the answer inside the contract's shape; the reason needs a field. Backing off keeps a remote that stalls on every try from taking a minute of every pass.
- Since contract row 106 (issue #555, `docs/decisions/2026-12-23-status-says-why-a-repository-fails.md`) the rewrite gives the message: every entry of such a repository has `sync_error`, with the message and the time the failure was first seen. The original, which is frozen, still leaves it out.
- How to change it: By decision note, add an `error` field to `RepoStatus` and fill it from `sync_errors`. The back-off is `LONGEST_BACKOFF` and `note_outcome`; the separate thread is `Indexer::start_retry` and `Indexer::collect_retry`. Test: `a_remote_that_cannot_be_asked_is_behind_in_status_and_tried_less_often` in `src/mcp/server.rs`. Checked by hand with the review's own scenario (two local repositories and one remote that accepts and never answers, `poll_seconds = 2`): see the numbers in `docs/EVAL.md`.

## The vault is looked after while repositories are synced

- Where: `src/mcp/server.rs`, `Indexer::beside_the_vault`, `Indexer::sync`, `Indexer::poll`, `Indexer::tick`
- Question: One thread fetched, indexed, polled and then looked at the vault, in that order, so a note written during a long fetch or a large first index was not searchable until the whole pass ended, and never when the first pass kept failing. Should the vault wait?
- Guess made: No. The repository pass (and the poll of the remotes) runs on a worker thread; the indexer thread keeps checking the vault at its usual pace until the worker is done, and it checks the vault after a first pass that failed. Repositories are still synced one after another, so a repository that is slow to index still delays the ones behind it in the same pass.
- Why: A shard and the catalog are separate files, so the two kinds of work do not write the same database, except for the short catalog transactions of the poll, which wait for each other.
- How to change it: Call the work directly instead of through `beside_the_vault`. Syncing repositories in parallel is the next step and was not taken: it multiplies peak memory by the number of workers. Test: `the_vault_is_indexed_while_a_repository_pass_is_still_running`.

## `Hit.text` of a commit or diff hit holds every matching line

- Where: `src/history/diff.rs` (`search_diffs`), `src/history/search.rs` (`message_match`)
- Question: The contract defines `Hit.text` as "the matching lines, verbatim" and rule 5 says every truncation is flagged. The build kept the first 20 matching lines of a commit message or a diff and flagged nothing; `Hit` has no field to flag it with.
- Guess made: All matching lines are returned. The cap is gone.
- Why: It is the contract's wording, and the work is already bounded: the scan reads at most `SCAN_MAX_CHANGES` changed paths, `SCAN_MAX_BYTES` of content and `SCAN_MAX_MESSAGES` messages per call. The price is size: a `detailed` diff hit of a commit that adds a large matching file carries every such line (see "A detailed answer is bounded per commit, not per call").
- How to change it: By decision note, add a "text was cut" field to `Hit` and cap the lists again. Test: `a_commit_or_diff_hit_carries_every_matching_line` in `tests/tool_search.rs`.

## A group is a key with at least one hit

- Where: `src/mcp/tools/search.rs`, `count`
- Question: `search` with `group_by: "repo"` over `commits` or `diffs` listed every selected repository, with count 0 where nothing matched. Is a zero a group?
- Guess made: No. A key is listed only with a count above zero, as the other scopes and groupings already did.
- Why: The zero groups padded pages (`more: true` to page through zeros) and, worse, made "nothing found" look like an answer, which switched off the `not_indexed` check for a selected repository without an index.
- How to change it: `count`. Test: `a_repository_without_a_matching_commit_is_not_a_group` in `tests/tool_search.rs`.

## A call walk steps between a C prototype and its definition

- Where: `src/syntax/query.rs`, `At::counterparts`, `At::walk`, `MAX_COUNTERPARTS`
- Question: A C or C++ call is bound to the prototype in the included header (the import rule), and a prototype is a symbol of its own with no body. `callees` with `depth` above 1 therefore ended at the first public function, and `callers` missed every caller whose edge pointed at the prototype, both with `more: false`. What does a hop do at a prototype?
- Guess made: `callers` and `callees` treat a prototype and the definitions of the same qualified name and kind, in C and C++ files at the same head, as one node. Reaching one adds the other to the next hop; a walk that starts at one (for example with `path`) also starts at the other. A prototype is recognised by its signature ending in `;`. When a prototype has a definition in its own file only that one is used; otherwise every definition of the name in the repository, at most 16. Each edge still names the symbol the resolver bound it to, so the `to` of a depth-1 edge is still the header line.
- Why: `depth` is "how many hops to follow" (tools-v1.json); a walk that stops at every header is not that. Stepping to every definition of the name can over-reach where two translation units define the same name with a shared prototype, which the tier (2) and `exhaustive: false` already say. C++ overloads share a qualified name and are stepped between as well.
- How to change it: `counterparts`. Binding the call to the definition instead of the prototype would be a change to `syntax::link` and to `syntax::PARSER_SET`. Test: `a_call_tree_in_c_does_not_end_at_a_header_prototype` in `tests/tool_symbol.rs`. Checked on `github.com/DaveGamble/cJSON`: `callees cJSON_Parse depth 5` went from 1 edge to the whole chain.

## Two references on one line are one edge

- Where: `src/syntax/query.rs`, `Found::identity`, `At::walk`
- Question: `one() + one()` gave `symbol` two edges that were the same JSON: an edge names a line, not a column.
- Guess made: One edge. Edges of one walk that agree in `from`, `to`, `kind`, `resolver` and `tier` are listed once, at the first depth they are met.
- Why: A caller cannot tell the two apart or use the second. `SymbolInfo.refs` still counts references, so it can be larger than the number of edges `references` lists.
- How to change it: Remove the `listed` set in `walk`. Test: `two_calls_on_one_line_are_one_edge` in `tests/tool_symbol.rs`.

## A pointer at a line means the note that holds the line, and a new note cannot take a name in use

- Where: `src/vault/index.rs`, `Resolver::candidates` and `Resolver::resolve_line`; `src/vault/query.rs`, `obs_line`; `src/vault/append.rs`, `append_impl` (the title check)
- Question: Two notes with one title were settled by path order. A new note with an existing note's title at an earlier path therefore took every `[[Title#^id]]` pointer: supersessions stopped closing validity, and a superseded decision was answered as current. Who does a pointer mean, and may such a note be created?
- Guess made:
  - A pointer with a line id means the first note of that title (or file name) that holds a line with the id. Only when none does is it the first in path order, and it then does not resolve.
  - `note_append` refuses to create a note whose `title` already resolves to another note by any of the four ways a link target does (path, path without `.md`, title, file name): `invalid_argument` on `title`, naming the note that has the name. Reading every note's title costs one pass over the vault per created note.
  - A link without a line id (`[[Title]]`, a relation target) is still settled by path order, and a note made by hand can still share a title. A new note whose file name equals another note's file name is still accepted: `index.md` and `README.md` are ordinary.
- Why: The owner's existing lines must not change what they point at because somebody added a note. The vault reader's rule version went from `vault/1` to `vault/2`, so a catalog built before is rebuilt.
- How to change it: `resolve_line`; the title check in `append_impl`. Test: `a_note_with_the_title_of_another_does_not_take_its_pointers_and_cannot_be_created` in `tests/tool_note_append.rs`.

## A pointer that does not resolve is not an edge

- Where: `src/vault/query.rs`, `note_links`
- Question: `links` returned an `endorses`, `supersedes` or `contradicts` edge for a pointer whose line id no line of the target note has, with a `to` that no tool can read, and counted it under `group_by`. `read` showed the same pointer as `resolved: false`.
- Guess made: No edge, in either direction and in no count, as for a relation whose target names no note.
- Why: A count of endorsements that includes reviews of lines that were since edited away says more than is true. What is lost: `links` cannot list the stale reviews of a note; `read` of the reviewing note still shows them.
- How to change it: The two `to.lines.is_none()` checks in `note_links`. To list them instead, a field that marks an edge as unresolved needs a decision note. Test: `a_pointer_at_a_line_that_is_not_there_is_not_an_edge`.

## Bounds on what one `note_append` may add

- Where: `src/vault/append.rs`, `MAX_FIELD_CHARS`, `MAX_PATH_BYTES`, `one_line_argument`, `observation_line`, `relation_line`, and the size check in `append_impl`
- Question: The schema bounds only the text of an observation (2,000 characters). A relation target of 8 MiB was written, the call succeeded, and the note was then too large for the reader: gone from `read`, `search`, `links` and `status`, and closed to further writes.
- Guess made: `title`, `type`, a relation `target`, a source `title` and `unsourced` are at most 500 characters each; a note path at most 1,024 bytes. Whatever the arguments, a call whose result would be larger than the 8 MiB the reader takes is `refused` before anything is written. An error message repeats at most the first 80 characters of a refused value.
- Why: The server must not make a note that it will not read. 500 characters is far above any title and far below harm; the schema file is the contract's and was not changed, so the bounds are the server's.
- How to change it: The two constants. Test: `an_argument_cannot_grow_a_note_past_what_is_read`.
- Added after audit P1 (U-5): the number of sources was unbounded and one source could be cited 8,000 times in one 96 KB line, which the write log stored again. Contract 3.1 and the schema now say that an observation cites at most 20 sources (`MAX_SOURCES`), none twice at the same place (the same source note, whether named by title, path or file name, with the same `at`; a duplicate is refused, not dropped, so the line reads back as asked), and that no written line is longer than 65,536 bytes (`MAX_LINE_BYTES`). The field caps already bound a line to about 50 KiB; the byte cap covers what they leave open, a category, relation type or `at` of any length. One call is then at most 100 lines of 64 KiB. Test: `an_observation_cites_each_source_once_and_a_line_is_bounded`.

## Characters a written line and a note path may not hold

- Where: `src/util.rs`, `unsafe_in_a_line` and `unsafe_in_a_path`; used in `src/vault/append.rs` for `title`, `type`, the text, `unsourced`, a source title, a relation target and the note path
- Question: Only control characters (category Cc) were refused. U+2028 in a title put a complete, owner-stamped observation line into the file for any reader that takes U+2028 as a line break; zero-width characters made directories that display as `sources/` and `.exograph/`.
- Guess made: A line the server writes may not hold a control character, U+2028, U+2029, a text-direction control (U+200E, U+200F, U+202A to U+202E, U+2066 to U+2069), or U+200B, U+2060, U+FEFF. The joiners U+200C and U+200D stay allowed in text, because Persian, Indic scripts and emoji need them. A note path is stricter: it also may not hold those joiners, a no-break or other odd space, a soft hyphen or a variation selector.
- Why: What the server writes must be what every reader reads. Refusing all of category Cf in text would refuse ordinary writing in several languages.
- How to change it: The two functions. Test: `separators_and_invisible_characters_are_refused`.

## A line is written only where it will be read

- Where: `src/vault/append.rs`, `append_impl` (the check after the note is built)
- Question: New lines go after the last non-blank line of their section. When that section ends inside a code block that is never closed, the line landed inside the block: the call returned a line number and a line id, and the line was never parsed or indexed.
- Guess made: After the new content is built and before anything is written, the whole note is read as the indexer reads it. A new observation that is not an observation with its id at its line, or a new relation that is not a pointer at its line, fails the call with `invalid_line` (its index, and a reason that names the open code block).
- Why: A write that is acknowledged must be addressable. `invalid_line` is the contract's code for "a line failed validation" and carries the index; the cause is in the note, which the reason says.
- How to change it: Remove the check to get the old behaviour. Closing the block for the caller would change bytes the caller did not ask to change. Test: `a_line_that_would_land_inside_an_open_code_block_is_refused`.

## Author records and the write log stay inside the vault

- Where: `src/vault/authors.rs`, `internal_dir`, `internal_dir_in`, `is_link`, `read_record_file`, `settle_id`, `ensure_record`, `read_records`; `src/vault/query.rs`, `author`; `src/vault/writelog.rs`, `append_line`, `log_files`
- Question: A note path refuses every symbolic link, but `.exograph`, `.exograph/authors`, `.exograph/writes` and a month directory were followed when writing, so a link there (which a `git pull` of the vault can deliver) made the server write outside the vault, and a linked month hid those writes from the index.
- Guess made: Writing: a symbolic link at any of those four places, or at the record or log file itself, fails the call with `refused` before anything is written. Reading: a link at `.exograph`, `authors` or `writes` is treated as an empty directory, as a linked month already was. The vault directory itself could then be a link; that was the owner's `[vault] path` (see Status; since 2026-12-13 a vault directory that is a link is no vault, see "A vault directory that is a symbolic link is no vault").
- Why: Contract 3.3: a write target outside the vault is `refused`. Reader and writer now agree, so no write can land where the index does not look.
- How to change it: `internal_dir`. Test: `a_link_under_dot_exograph_is_never_written_through`.
- Changed 2026-12-13 (audit P0, R-1, U-1, U-2): every reader of one author record (the indexer, a query that shows the author of a line whose record the index does not hold yet, and a write by that author) goes through `read_record_file`, and a query reaches the directory through `internal_dir_in`, the check `internal_dir` makes for the others. A link at the record is not followed: a query does not take the line's author from it, and a write refuses it without opening it (before, a write opened it first, and a link to a named pipe blocked the write while it held the root's write lock). A dangling link at the writer's own record still holds the name, and the writer takes a salted id beside it, as before. A link that points at another author's valid record is now refused rather than read and answered with a salted id. A name that is not a regular file (a named pipe, a device, a directory) is not opened, and a file over 64 KiB is not read: both are a record that does not validate, so the indexer rejects it, a query ignores it, and a write by that author fails with `internal`, as for any record that does not validate. Tests: `a_record_file_that_is_a_link_or_a_pipe_is_not_opened`, `a_link_at_the_writers_record_is_refused_unless_it_dangles`, `a_write_does_not_open_a_pipe_or_read_a_large_file_at_its_record`, and the audit reproducers `an_author_record_that_is_a_link_is_not_read`, `a_link_at_the_writers_own_author_record_is_not_opened`, `finding_2_an_author_record_behind_a_link_is_not_served`. A file swapped for a link or a pipe between the look and the open is outside the threat model of the first release (owner decision, 2026-12-13); a regular file that grows meanwhile is still read no further than 64 KiB.
- Status (2026-12-11): `[vault] path` went with config schema 1 (`docs/decisions/2026-12-11-schema-1-withdrawn.md`). A vault is the directory `<root>/vaults/<id>`. In the run that note records, a link put at `vaults/person/alex` was not indexed, and a write to it was `refused`.

## A write-log line cut short

- Where: `src/vault/writelog.rs`, `append_json`, `ends_in_a_torn_line`, `read_log`
- Question: An append cut short (a full disk) fails its call and leaves the start of a line with no line end. The log is append-only (contract 1, 5.2), so the fragment cannot be removed. What happens to the next entry of that file?
- Guess made: Before appending, the server reads the last byte of the file; when the file is not empty and that byte is not a line end, the entry is written after a line end, so it is a line of its own. Nothing already in the file is changed. Readers count the fragment as a damaged line and skip it, as any line that is not JSON. A fragment stays at the end of its file when no later write of that session comes: the log of a session that ended on a failed append ends without a line end.
- Why: Audit P0 finding D-3 (P0-05a-1): the next entry was joined to the fragment, and the write it recorded lost its log entry although the note had its line.
- How to change it: `append_json`. Tests: `a_line_cut_short_is_ended_before_the_next_entry_and_counted_as_damaged`, and `finding_1_a_cut_short_log_line_must_not_swallow_the_entry_of_the_next_write` in `tests/audit_p0_05a.rs`.

## How much of the write log a vault pass reads

- Where: `src/vault/writelog.rs`, `MAX_LOG_LINE_BYTES`, `MAX_LOG_LINE_PIECES`, `MAX_LOG_ENTRY_CHARGE`, `MAX_LOG_READ_CHARGE`, `MAX_LINE_PARSE`, `MAX_LOG_MEMORY`, `entry_charge`, `read_charge`, `ReadBudget`, `next_line`, `read_log`; `src/vault/index.rs`, `index_one`
- Question: Notes are not read past 8 MiB and author records past 64 KiB, but every line of every `.exograph/writes/` file was read into memory whole, on every vault pass (audit P1, U-4: one sparse file of 1 GiB with no line end took `sync` to 1,544 MB), and every entry of the log was kept. A first cap on the bytes of the lines kept did not bound memory: an empty string is 3 bytes of a line and a slot of 24 bytes or more once parsed, so a log of 64 MiB took `sync` to 722 MB.
- Guess made:
  - A line longer than 16 MiB (twice the largest note, so every line a write can log fits) is read past a block at a time, never held whole, and counted with the damaged lines (`vault_ignored_writes`).
  - A line with more than 262,144 pieces (`MAX_LOG_LINE_PIECES`; a piece is a quote, a comma or an opening bracket or brace, so every string and every element of an array or map takes one) is not parsed, and is counted the same way. A write logs at most 50 lines; a read-set of tens of thousands of entries fits.
  - Each entry kept is charged an estimate of the heap it takes: the capacities of its strings and vectors, 16 bytes for each heap block, a map's nodes, its slot three times over (the vector of entries grows by doubling and is sorted), and 64 bytes for each of its lines and 128 for itself for the maps the vault pass builds from it. The entries of one read of a vault's log are charged at most 512 MiB (`MAX_LOG_ENTRY_CHARGE`); a typical entry is charged a few KiB to a few tens of KiB, so tens of thousands of writes fit in one vault. The pass holds one vault's entries at a time.
  - Read lines are kept until every vault's log is read, so all of them, over every vault, share one charge of 128 MiB (`MAX_LOG_READ_CHARGE`, `ReadBudget`), counted the same way.
  - Entries and read lines past their charge are counted with the damaged lines and not credited.
  - So one vault pass spends on the write log at most 729 MiB in all (`MAX_LOG_MEMORY`): 512 MiB of one vault's entries, 128 MiB of every vault's read lines, the 16 MiB line being read, and at most 73 MiB that parsing it takes before it is charged or dropped (`MAX_LINE_PARSE`: its bytes twice, as strings and as the parser's scratch space, and for each piece the largest element's slot, doubled, and a heap block). The figure is the sum of the charges, which are estimates from capacities, not a measure of the process; measured against `exograph sync` on macOS, a log charged 512 MiB peaked under 400 MB.
  - A log that large is far past what this release indexes well: the vault pass is a full rebuild. Lines dropped for length, for their pieces or past a charge are counted in `vault_ignored_writes`, which `status` does not show (as before for damaged lines): the contract's `StatusResult` has no field for it, and adding one is a contract change left to the owner. The count is the catalog's `meta` row `vault_ignored_writes`, and the library's `vault::index_report` reads it.
- Why: The log is vault content: a `git pull` of a shared vault, or a sparse file, can put anything there, and git compresses a log of empty strings to almost nothing. A cap per line alone leaves the total unbounded (the refuter's point), and a cap on bytes alone leaves the parsed size unbounded (the second review's point), so the parse of one line, the entries of one vault and the read lines of all are each capped by what they take in memory.
- How to change it: the constants. Tests: `a_line_over_the_limit_is_read_past_and_dropped`, `a_log_line_over_the_limit_is_counted_and_the_next_one_read`, `entries_are_charged_what_they_take_once_parsed_and_kept_within_the_charge`, `a_line_of_too_many_pieces_is_not_parsed_and_one_within_takes_less_than_the_bound`, `read_lines_of_every_vault_share_one_charge`, `the_documented_bound_on_the_log_is_the_one_kept` (which holds this entry to `MAX_LOG_MEMORY` and the two charges), and the audit reproducer `a_write_log_line_is_not_read_whole_whatever_its_length` in `tests/audit_p1_07b.rs`.

## An index file deleted or made under a running server

- Where: `src/store/db.rs`, `open_or_create`, `creating_path`, `creation_owner`, `stale_creation`, `make_whole`, `remove_stale_creations`, `remove_unlisted_shards`; `src/store/indexer.rs`, `poll_one`
- Question: `index/` is derived and safe to delete, but a reader beside the process that first made the index, or made it again after `index/` was deleted, was answered `internal: no such table: meta` (audit P0 H-20, P0-06b-1), and one shard deleted under a running server was never built again (audit P1, C-6).
- Guess made: An index file is made whole under a name of its own beside it (`<name>.creating-<process id>-<digits>-<n>`, where `<digits>` are random hex digits drawn once per process and `n` counts the creations of that process), with its tables and `meta` rows, and then hard-linked into place, which never replaces a file; a reader finds no file (and reads notes from the files, as before the first sync) or a finished one. Two threads of the lease holder (the indexer and a write's own vault pass) may make the file at once: the first link wins and the other thread opens that file. On a file system without hard links the file is renamed into place instead. The file is switched to WAL mode before it is linked, so a reader that opens it first and holds a long read cannot make the writer's switch fail. The random digits keep the name unique across process lifetimes: a process id comes back after a restart (a server that is the first process of its container is always 1), and a killed predecessor's leftover would otherwise stand on the name of the next creation and stop it on every start. What an interrupted creation left is never opened, and goes when the file is next made or, under `index/shards`, when the sync removes the shards of unlisted repositories, so the leftover of a repository that has since left the config goes too. A leftover is every creation file that does not carry this process's id and digits, whatever process id it names: only the lease holder makes index files, and the process cleaning up holds the lease, so whoever made it is dead or never held the lease. A creation this process is making on another thread is left alone. A repository whose shard file is missing counts as behind at the next poll, though its remote did not move, and the sync builds the shard again from the mirror. That is the next poll of the remotes, which comes every `[fetch] poll_seconds` (90 by default), not the next tick of the indexer, since the check sits beside the poll (`poll_one`); until then a read of that repository answers `not_indexed`, as an index file that does not exist does.
- Why: Contract section 1 and `docs/ARCHITECTURE.md`: the index can be deleted and rebuilt, whole or a file at a time.
- How to change it: `open_or_create`, `poll_one`. Tests: `an_index_file_is_linked_into_place_whole`, `a_leftover_creation_with_this_process_id_does_not_stop_the_next`, `a_deleted_shard_is_behind_and_built_again`, and the audit reproducers `a_reader_is_not_answered_internal_while_the_first_index_is_created`, `a_reader_is_not_answered_internal_while_a_deleted_index_is_rebuilt` (`tests/audit_p1_02b.rs`) and `a_deleted_repository_shard_is_rebuilt` (`tests/audit_p1_06.rs`).

## A vault directory that is a symbolic link is no vault

- Where: `src/store/mod.rs`, `is_plain_dir`, `Root::checked_vault_dir`, `Root::vaults_on_disk`
- Question: The indexer skipped a vault directory under `vaults/` that is a symbolic link and `note_append` refused it, but `read` followed it, and the read line a write leaves in another vault's log was written through it (audit P0 findings R-3 and W-3). What do the three do with such a link?
- Guess made: A vault's directory (`vaults/org`, `vaults/<kind>/<name>`) must be a directory of its own: not a symbolic link, not a file. All three code paths take one test, `is_plain_dir`. `Root::checked_vault_dir`, which every read and write uses to find a vault's directory, answers `refused` when it exists and fails that test; so `read` answers `not_found` for a note there, `note_append` to that vault is `refused`, and no read line is written into it. The indexer leaves the vault out and counts the entry as skipped, as before. A link above the vault directory (the root, `vaults/`, a kind's directory such as `vaults/person`) is still followed by all three: where the root and its top directories live is the owner's choice, as `a_linked_root_or_vaults_directory_is_followed_and_writes_land_in_its_target` records.
- Why: The three paths must see the same vaults, and a link can take a vault id to another scope's vault or out of the root. The party who can place the link already has the root, so this is about agreement, not a new boundary.
- How to change it: `is_plain_dir` and the two functions. Tests: `a_linked_vault_directory_is_no_vault_for_reads_writes_or_the_indexer` (unit), `a_vault_directory_that_is_a_link_is_not_read` (`tests/audit_p0_02a.rs`), `finding_1_no_log_is_written_through_a_linked_vault_directory` and `finding_3_read_serves_nothing_through_a_linked_vault_directory` (`tests/audit_p0_02b.rs`).

## A note path may not hold a name that starts with `-`

- Where: `src/vault/append.rs`, `check_note_path`
- Question: The audit's path check asks that a path starting with `-` is refused (finding H-22). No git command of the server takes a note path, so the risk is to a person who later runs `rm *` or `git add *` in the vault without `--`. Is only the first segment refused, or any?
- Guess made: `note_append` refuses, with `refused`, a note path any of whose segments (a directory or the file name) starts with the ASCII `-`. Look-alike dashes (U+2010 and others) are allowed: a shell does not take them for an option. `read` and the other tools that only look up a note still find a note named so, which can arrive by a `git pull`: the reader accepts the vault as it is (contract 4).
- Why: A glob run inside a directory puts that directory's own entries first, so a `-` name is an option to whoever runs a command there, at any depth. Repository ids already follow the same rule (`config::validate_repo_id`). The cost is a name nobody needs.
- How to change it: The check in `check_note_path`. Tests: `note_paths` (unit), `a_note_path_that_starts_with_a_dash_is_refused` (`tests/audit_p0_02a.rs`).

## The far end of an anchor or evidence edge is not served

- Where: `src/mcp/readset.rs`, `restates_its_far_end`, `walk`
- Question: Contract 5.2: the read-set is what the server served, and "a client cannot add to it". The collector took every location in every response, and the `to` end of an `anchor` edge of `links` is built from the text of a note. A client could write any `code://` anchor into a note (an unconfigured repository, a commit that does not exist), ask for the note's links, and have that location logged as served and shown as evidence of its next write.
- Guess made: The `to` end of an edge of kind `anchor` or `evidence` is not recorded. An anchor restates a note's text and an evidence edge restates the log of an earlier write; neither is code or a note the server read for this call. The `from` end, a line of a note the server did read, is recorded, and so are both ends of every other kind of edge.
- Why: The log is truth and is never rewritten; it must not say the server served what does not exist. A session that wants code in its read-set reads it with `read` or finds it with `search`.
- How to change it: `restates_its_far_end`. Test: `an_anchor_written_into_a_note_does_not_enter_the_read_set_through_links`.

## An author record that only shares an id is not that author

- Where: `src/vault/authors.rs`, `same_fields`, `config_identities`, `collision`, `read_records`, `ensure_record`; `src/vault/index.rs`, `line_author`, `implicit_or_record`
- Question: An author id is eight hex digits (contract 5.1), and a client chooses its own model string. A search of a few minutes finds a model string whose record gets the id of the owner's implicit author; the owner's lines were then attributed to the AI record (kind `ai`) and the owner could no longer write.
- Guess made:
  - A record whose id is also the id of an author the config defines (each `[legacy]` name, each `[agents]` name as an implicit author and as it writes with no reported model or harness), with other fields, is not created (`internal`, nothing written) and, if it is already in the vault, is rejected like a record whose id does not match its fields.
  - The id on a stamp names a record only when the record's agent is the name on the stamp. Otherwise the stamp is read as a legacy stamp of that name. This changes an earlier guess ("the id decides, whatever name is written beside it").
  - A name's implicit author is replaced by a record only when all hashed fields are equal, not only the id.
  - An owner who is already locked out by such a record is told which file to delete; records are never rewritten by the server.
- Why: Contract rule: the author kind is a trust-bearing field. The id's width is the contract's and stays. Two authors that the config does not define and that collide by chance (about 2^-32 per pair) still share one row of `author`.
- How to change it: To close it at the root, lengthen the id by decision note, or accept client-reported models only from a configured list. Test: `a_record_that_only_shares_an_id_does_not_take_the_lines_of_another_author` in `src/vault/index.rs`; no test creates a real collision, which takes minutes to find.

## A damaged index file is a missing index file

- Where: `src/error.rs`, `Error::is_damaged_index`; `src/store/db.rs`, `open_or_create`, `open_read_only`, `is_sound`, `remove_damaged`; `src/store/indexer.rs`, `sync_repo`, `sync_catalog`, `sync_vault`, `poll_remotes_except`, `sync_all`; `src/mcp/server.rs`, `Indexer::repair`, `Signal::report_damage`
- Question: An index file was rebuilt only when it was missing or its `meta` rows named another version. A shard or catalog that SQLite reported as malformed, or that was not a database at all, stayed for good: every search over all repositories failed, `exograph sync` failed without a report, and the server stopped polling and indexing notes.
- Guess made: SQLite's `SQLITE_CORRUPT` and `SQLITE_NOTADB` mean "not indexed".
  - Opened for writing, such a file is deleted with its `-wal` and `-shm` and created again. A sync that meets the error inside a shard deletes that shard and indexes the repository again in the same call. A catalog pass that meets it checks the catalog with `PRAGMA quick_check`, and deletes and rewrites it.
  - `exograph sync` that meets the error in the catalog pass checks every index file, deletes the damaged ones, indexes those repositories again and writes the catalog again, in the same run.
  - In the server, a tool call or an index pass that meets the error tells the indexer, which checks every index file at its next tick, deletes the damaged ones and runs a full pass. The call that met the error is still answered with `internal`; the message now says that the file is damaged and what rebuilds it.
  - Opened read-only, a file that fails at its first page is `not_indexed` ("is damaged and is waiting to be rebuilt"). Damage further inside a file is found only by the query that reads the bad page, and that query still fails with `internal`.
  - `quick_check` reads a whole file, so it runs only after an error, never on an ordinary open.
- Why: Contract section 1: `index/` is derived and deleting it is always safe; a damaged file deserves the same treatment as a deleted one.
- How to change it: `is_damaged_index` decides which errors count. Tests: `a_damaged_shard_or_catalog_is_rebuilt_by_the_next_sync` in `tests/robustness.rs`, `a_file_that_is_not_a_database_is_replaced_when_opened_for_writing` in `src/store/db.rs`.

## A failed shard transaction gives its disk space back, and `sync` always reports

- Where: `src/store/indexer.rs`, `release_after_failure`, `SyncReport::catalog_error`; `src/store/db.rs`, `JOURNAL_LIMIT_BYTES`; `src/main.rs`, `report_json`
- Question: On a full disk the first repository that did not fit left its rolled-back transaction in the shard's write-ahead log (tens of megabytes beside a 4 KB shard). Nothing truncated it, so every later repository failed too, on every run, and `exograph sync` exited without printing a report because the catalog could not be opened.
- Guess made: After a shard transaction fails, the log is truncated (`PRAGMA wal_checkpoint(TRUNCATE)`), and a shard that describes no ref yet is deleted with its log. Every writable connection sets `journal_size_limit` to 16 MiB. `sync_all` returns its report when the catalog pass fails, with the failure in a new `catalog_error` field of the printed JSON and `ok: false`; the exit status is 1 as before.
- Why: One repository that does not fit should fail alone. Not done: no free-space check before a first index, no back-off for the repository that does not fit in `exograph sync` (the server backs off, see above), and a root whose `index/` is read-only still cannot be served.
- How to change it: `release_after_failure`. Tests: `a_failed_first_index_leaves_no_shard_files_and_a_failed_later_one_keeps_the_shard` in `src/store/indexer.rs`, `sync_prints_its_report_when_the_catalog_cannot_be_written` in `tests/robustness.rs`. A full disk itself was not simulated in a test.

## SQLite keeps its temporary data in memory

- Where: `src/store/db.rs`, `open_writable`, `open_read_only`
- Question: With SQLite's default, sort runs and temporary indexes of a large statement are files in the system's temporary directory. A first sync wrote derived index data there, outside the root, and failed with "disk I/O error" where that directory could not be written.
- Guess made: `PRAGMA temp_store = MEMORY` on every connection.
- Why: Nothing the indexer writes should depend on, or land in, a directory outside the root. The review saw temporary files of 180 KB to 1 MB during a sync of eight repositories; the memory this costs on a very large first sync was not measured.
- How to change it: The pragma. The alternative, a temporary directory under `index/`, needs the `SQLITE_TMPDIR` environment variable, which a library should not set for its process. Test: `a_writable_connection_keeps_temporary_data_in_memory`.

## The lease holder checks that its lock file is still there

- Where: `src/store/mod.rs`, `Lease::still_held`; `src/mcp/server.rs`, `Indexer::tick`; `src/mcp/mod.rs`, `Ctx::give_up_lease`
- Question: The contract puts `lease.lock` inside `index/` and says `rm -rf index/` is always safe. After that command the holder keeps a lock on a file nobody can find, and the next server locks a new file: two indexers.
- Guess made: At every tick the holder compares the file it locked with the file `index/lease.lock` now names (device and inode; on a system without those, only that the file exists). When they differ it gives the lease up, becomes a reader, and asks for the lease like any other process, so exactly one process holds the lock on the file that is there. Between the deletion and the next tick (at most five seconds) two processes can still index at once; SQLite's own locking kept the files whole when that was tried.
- Why: Moving the lock out of `index/` would contradict the contract's layout.
- How to change it: `still_held`. The vault write lock had the same property and has since moved to `<root>/.lock` ("One lock per root, at `<root>/.lock`"). Tests: `a_lease_knows_when_its_lock_file_was_deleted_under_it`, `an_indexer_whose_lock_file_was_deleted_asks_for_the_lease_again`.

## An error shown to a client does not say where the root is

- Where: `src/error.rs`, `Error::without_paths`; `src/mcp/mod.rs`, `without_root_paths`; called in `src/mcp/server.rs` (`Handler::call_tool`) and `src/main.rs` (`call`)
- Question: Messages of failures inside the server carried absolute paths (`open /Users/.../root/index/...`), which tell a model, and whatever logs its transcript, where on the owner's machine the root lies.
- Guess made: In the answer to a tool call, the root's directory is written `<root>` and a vault outside the root `<vault>`, in both the path as configured and its canonical form. The rest of the path stays, so the message still says which file. `exograph sync` and the server's standard error are for the operator and keep full paths. Messages of git about a remote's URL or a temporary directory outside the root are not changed.
- Why: The path under the root is what a caller can act on; the location of the root is not theirs to know.
- How to change it: `without_root_paths`. Test: `an_error_shown_to_a_client_does_not_say_where_the_root_is`.
- Status (2026-12-11): a vault outside the root went with config schema 1 (`docs/decisions/2026-12-11-schema-1-withdrawn.md`), and the `<vault>` placeholder with it. Every vault lies under the root and is written `<root>/vaults/<id>`.

## `links` reads the text of an edge only for the page it serves

- Where: `src/mcp/tools/links.rs`, `answer`; `src/vault/mod.rs`, `line_texts`
- Question: At `detailed` every vault edge carries the note line it starts at. The walk attached that text to every edge it found before the page was cut, so a note line with 12,000 anchors (914 KB) cost 11 GB of memory for a page of 20 edges, and a 4.5 MB line ended the process.
- Guess made: The walk carries no text. After the page is cut, the text is read for the edges of the page, as was already done for repository edges.
- Why: The answer is the same bytes; only the work is bounded by the page. An edge still repeats its whole source line, so 20 edges of one 914 KB line are still an 18 MB answer: see "Known defects left for the owner", sizes in bytes.
- How to change it: `Walk::vault_edges` passes `false` for `detailed`; `line_texts` reads the page. Test: `a_line_with_thousands_of_anchors_costs_its_text_once_per_served_edge` in `tests/tool_links.rs`.

## A search of diffs that was cut says where it stopped

- Where: `src/mcp/tools/search.rs`, `scan_was_cut`; `src/history/search.rs`, `search_scan` (`Scan::resume`)
- Question: `search` with scope `diffs` (or `commits`) reads at most 5,000 changed files, 256 MiB or 20,000 messages per repository and call. Over a range that needs more it fails with `not_indexed`, because a ranked list over part of the range would look complete and `SearchResult` has no field to say otherwise. The message only said "narrow it".
- Guess made: Still an error, and the message now names the limits, the commit the scan stopped inside with its date, and the two calls that cover the range: `since: "<that commit>"` for everything after it, which is within the limit by construction, and `until: "<that commit>"` with a `path` for the rest.
- Why: A bounded newest-first answer would be the better behaviour and needs a flag on `SearchResult` that the contract does not have (`skipped` means a filter that a scope cannot match, `more` means another page of the same list). The `history` tool's `pickaxe` already continues a cut scan with a cursor.
- How to change it: By decision note, a `partial` field on `SearchResult`; then return `scan.items` instead of the error. Test: `a_scan_that_reaches_its_cap_is_not_indexed` in `tests/tool_search.rs`.

## `map` keeps children before the detailed lists

- Where: `src/mcp/tools/map.rs`, `cut_to_budget`, `cut`
- Question: When an answer is over `budget_tokens`, every list was cut to one length `n`. At `detailed` with a small budget one item of each of eight lists was already too much, so `n` was 0 and the answer had no children at all.
- Guess made: `children` and `notes` are cut first, to the largest length that fits with the detailed lists empty; then the detailed lists are cut to the largest common length that still fits beside them. `truncated` is true when any list lost an item.
- Why: The children are what `map` is asked for; languages and manifests are the extra.
- How to change it: `cut_to_budget`. Tests: `a_small_budget_at_detailed_still_lists_children` in `src/mcp/tools/map.rs`, `the_budget_cuts_the_lists_children_first_and_says_so` in `tests/tool_map.rs`.

## A note is named by its title with case ignored when no title matches exactly

- Where: `src/vault/query.rs`, `Env::named`; `src/vault/index.rs`, `Resolver::titled_ignoring_case`
- Question: `read {note: "pricing review"}` answered `not_found` for the note titled "Pricing Review". Should the `note` argument of `read` and `links` match a title in another case, or a frontmatter alias?
- Guess made: A path first, then the exact title, as before. When no title matches exactly, titles are compared with case ignored: one such note is the note, several are `ambiguous` with the candidates. A part of a title names nothing. Frontmatter `aliases` are not looked at: the catalog has no column for them. A wiki-link inside a note is still resolved exactly and case-sensitively ("How a link target resolves to a note"); only the argument a caller types is treated this way.
- Why: A caller that types a title means the note, and the exact match still wins, so no call that worked before changes its answer.
- How to change it: `Env::named`. Aliases would need a table or a reading of every note's frontmatter per call. Test: `a_title_in_another_case_names_the_note_when_no_title_matches_exactly` in `tests/vault.rs`.

## A path glob is matched in time linear in its length

- Where: `src/util.rs`, `path_glob_match`
- Question: `**` was matched by trying every split of the path, recursively, for each `**` in the pattern. A pattern of 20 `**/` took 17 s in a `search` and 499 s in a `history` call on eight small repositories, and the session waited.
- Guess made: Consecutive `**` are one, and the match is computed segment by segment over the set of pattern positions reached so far: work is pattern segments times path segments. The answers are the same; the tests compare the new matcher with the old one over every pattern and path of a few segments. No pattern is refused.
- Why: The contract's `PathGlob` has no limit on `**`, and none is needed once the blow-up is gone.
- How to change it: `path_glob_match`. Test: `a_glob_of_many_double_stars_is_matched_in_no_time_and_as_before`.

## A query has at most 4,096 bytes and 64 different words

- Where: `src/text/mod.rs`, `Pattern::regexes`, `MAX_QUERY_BYTES`, `MAX_QUERY_WORDS`
- Question: The schema gives `query` a minimum length and no maximum. A `words` query built one regular expression per word, repeated or not: 2,000 times the word `e` took 38 s and 3 GB. A literal of 4 MB was handed to the regular expression compiler, which refused it only after the server had grown to 1.5 GB.
- Guess made: In `words` mode a word that repeats an earlier one (in any case, unless the search is case-sensitive) is dropped. A query of more than 64 different words, or of more than 4,096 bytes in any mode, is `invalid_argument` on `query`, before anything is compiled or read.
- Why: A query is matched within single lines, so nothing useful is longer than a long line; 300 ordinary words took 0.09 s, so 64 is a bound on harm, not on use. The schema file was not changed: these are the server's bounds.
- How to change it: The two constants. Test: `patterns_compile_per_mode` in `src/text/mod.rs` (the cases added to it).

## Content that nests deeper than 5,000 brackets is not parsed

- Where: `src/syntax/walk.rs`, `MAX_NESTING`, `nests_too_deep`, `parse`
- Question: The parse budget counts parser operations and so bounds time, loosely; nothing bounded memory. A 2 MB file of 690,000 nested C++ template brackets took 14 s and 3.5 GB to parse, once per version in history and again on every `read` or `search` at a commit outside the index; a million nested JavaScript brackets took 1.3 GB.
- Guess made: Before parsing, the content is read once and its bracket depth counted: `(`, `[`, `{` against their closers, and `<` against `>` within one statement (the count of angle brackets starts again at `;`, `{` and `}`, because `<` is also "less than"). Deeper than 5,000, the content is not parsed: `parse` is `failed`, the file keeps its text index and has no symbols. Brackets in strings and comments count too.
- Why: Parser memory grows with nesting depth (about 1 to 8 KB per level in the cases measured), so a bound on depth bounds it at tens of megabytes, and the check costs milliseconds, so a refused content is cheap to refuse again. No source that people or generators write for use nests that deep. The syntax rule version went from `tree-sitter-0.27.2/1` to `/2`, so shards are rebuilt.
- How to change it: `MAX_NESTING`. Not done: a process limit on memory for the parser, and remembering a failed content by id. Test: `content_that_nests_too_deep_is_not_parsed` in `src/syntax/extract_tests.rs`.

## Content with very long lines is not parsed

- Where: `src/syntax/walk.rs`, `MAX_LINE_BYTES`, `MAX_MEAN_LINE_BYTES`, `MEAN_LINE_MIN_BYTES`, `has_very_long_lines`, `parse`
- Question: A minified or generated bundle is source to the parser: every identifier in it is a reference row, every function a symbol, and a rebuilt bundle touches all of them in every commit. A synthetic repository with 40 builds of a 180 KB bundle had a shard 7.6 times its text. Decision D12: skip symbol extraction for such files, and keep rebuild equality.
- Guess made: A content with a line over 4,096 bytes, or of at least 4,096 bytes whose bytes per line average more than 200, is not parsed: `parse` is `failed`, the file keeps its text index and has no symbols or references, in any version. The test reads the bytes alone, so a rebuild skips what the first build skipped. The syntax rule version went from `tree-sitter-0.27.2/2` to `/3`, so shards are rebuilt.
- Why: In the evaluation corpus (15,343 versions of source files) the longest line is 1,201 bytes and the highest mean, from 4 KiB, 132 bytes, so nothing there is skipped. A one-line bundle passes the first test, one wrapped at a few hundred columns the second. The same synthetic shard became 2.8 times its text (`docs/EVAL.md`, "Sizes"). A hand-written file with one huge literal loses its symbols too; that is the price.
- How to change it: The three constants. Not done: a path rule (`dist/`, `*.min.js`) or a `linguist-generated` attribute, which would make the result depend on more than the content. Tests: `content_with_very_long_lines_is_not_parsed` in `src/syntax/extract_tests.rs`, `files_with_very_long_lines_have_no_symbols_in_any_version` in `tests/syntax.rs`.

## The lines of JSON keys are found in one pass

- Where: `src/syntax/iface.rs`, `JsonKeys`; used by `npm` in `src/syntax/manifest.rs` and by `openapi_json`
- Question: For each dependency of a `package.json` the text was searched again from the start of its section and the lines counted again from the top: 120,000 dependencies took 57 s, four times longer for each doubling, and again for each commit that changed the file.
- Guess made: One pass over the text records where each string that is followed by a colon starts, and where each line starts; a key's line is then a lookup. The same lines as before for ordinary files. One difference: the old search could take the tail of a key that holds an escaped quote (`"a\"b":`) for the key `b`; the new one reads whole strings.
- Why: Linear instead of quadratic, with no change to what a manifest yields.
- How to change it: `JsonKeys`. Tests: `a_package_json_with_very_many_dependencies_is_read_in_linear_time`, `json_keys_are_found_where_a_search_from_the_top_finds_them`.

## A malformed `tools/call` is a failed tool call

- Where: `src/mcp/server.rs`, `Handler::on_custom_request`, `malformed_call`
- Question: A `tools/call` whose `arguments` is not an object, or whose `name` is missing or not a string, cannot be read by the protocol library and was answered with JSON-RPC error -32601, "method not found", as if the server had no `tools/call`.
- Guess made: Such a request is answered as contract 3.3 says a failed call is: a result with `isError: true` and `invalid_argument`, on field `arguments` or, when the name is the problem, on `tool` (the field an unknown tool name already uses). A method the server really lacks is still -32601.
- Why: The model that made the call can read what was wrong with it.
- How to change it: `on_custom_request`. Test: `a_malformed_tools_call_is_an_invalid_argument_and_not_a_missing_method` in `tests/mcp_stdio.rs`.

## What the test kit and CI pin

- Where: `src/git/testkit.rs` (`TestRepo::init`, `TestRepo::run`); `src/git/mirror.rs` (`Mirror::open`, `Mirror::fetch`); `.github/workflows/ci.yml`; `Cargo.toml` (`rust-version`)
- Question: The fixtures depended on git's default object format (200 of 717 tests failed with `GIT_DEFAULT_HASH=sha256`, which git 3 makes the default), each fixture commit started a detached `git maintenance` process on git 2.47 and later, and CI installed whatever "stable" was that day while running clippy with `-D warnings`.
- Guess made:
  - Fixtures are created with `--object-format=sha1`, without `GIT_DEFAULT_HASH`, and with `maintenance.auto=false` and `gc.auto=0`.
  - A fetch into a mirror runs with `gc.autoDetach=false` and `maintenance.autoDetach=false`: maintenance still happens, inside the fetch, and never in a process that repacks the mirror while it is being read.
  - Opening a SHA-256 repository says "SHA-256" in its error.
  - CI installs Rust 1.100.1 by number, and `Cargo.toml` states `rust-version = "1.100"`. No `rust-toolchain.toml` was added: it makes rustup download that toolchain on every developer machine that has the same release under the name `stable`.
  - CI also has a `workflow_dispatch` trigger, usable once the file is on the default branch.
- Why: A green suite should not depend on the machine's git defaults or on the date.
- How to change it: Raise `RUST_RELEASE` in the workflow and `rust-version` together.

## A tracked ref is dropped only when the remote no longer lists it

- Where: `src/git/mirror.rs`, `Mirror::fetch_tracking`
- Question: A tracked ref outside branches, tags and notes is fetched on its own, and git's fetch of it fails both when the remote does not have the ref and when the transfer fails (a dropped connection, an object the remote cannot send). Contract rule 85 says such a ref is mirrored and does not say what a failed fetch means. Before audit finding H-6, any failure was taken for a deleted ref: the mirror's copy was deleted and `sync` answered `ok`.
- Guess made: When that fetch fails, the remote is asked with `git ls-remote <url> <ref>`. Only an answer that succeeds and lists no ref of exactly that name drops it. Any other outcome (the remote still lists it, or `ls-remote` fails too) is an error for the repository: `sync` reports it and exits non-zero, the mirror keeps the ref at the commit it last fetched, and the shard is left as it was.
- Why: A deletion is the one outcome that destroys the mirror's copy and the index rows; it should rest on the remote saying so, not on a guess from an exit status.
- How to change it: The `Err` arm of the per-ref fetch in `Mirror::fetch_tracking`.

## A vault is renamed into place with its repository

- Where: `src/vault/append.rs` (`create_vault`, `left_by_a_killed_creation`, `remove_unfinished_vaults`)
- Question: Contract 7.2 says a vault is created with `git init` the first time something is written to it. A writer killed between making the directory and `git init` left a vault that never became a repository (audit P0, D-2). How is a vault made so that no kill leaves one without a repository, and what happens to a vault an older version left so?
- Guess made:
  - A new vault is built under `.new-vault.<12 hex digits>` in the directory it goes to (made private, then `git init`), and renamed to its name. The vault's name is not in the temporary name, so a vault name as long as a file name may be still works. A name that begins with a dot is never taken for a vault. The next creation of a vault in the same directory removes every directory of exactly that shape that holds nothing but a `.git`, or nothing; anything else, and a link, is left alone. Every creation holds `<root>/.lock`, so none of those is another writer's vault in the making.
  - What an older version killed before its `git init` finished left is a private directory (mode 0700 on Unix, which is how the server makes its directories) that is empty or holds only a `.git` directory with no `HEAD`. Nothing was ever written to it, so the next write runs `git init` in it in place, which only adds what is missing. Any other vault without `.git`, such as one made by hand that holds files, or an empty one with the usual mode, is left as it is, as before. An empty vault made by hand under umask 077 is also private, and so becomes a repository on its first write, as a new vault does. The test kit makes its vaults with mode 0755, so the suite does not depend on the umask.
- Why: A rename is the only step that makes the directory and its repository appear together. Running `git init` in a vault that holds the owner's files would change what the owner made.
- How to change it: To repair every vault without `.git`, including one an older version left and then wrote notes into, widen `left_by_a_killed_creation` to vaults that hold files; tests that list a test root's vault (`tests/audit_p0_05a.rs`) then see a `.git`.

# Known defects left for the owner

Confirmed by the review pass and not fixed, or fixed only in part, each with how to see
it. `<root>` is a synced root; `call` is `target/release/exograph call --root <root>
--agent claude-code`. Most of them need a field or a rule the contract does not have.

Note of 2026-12-11: these were seen on a root of config `schema = 1`, which is withdrawn
(`docs/decisions/2026-12-11-schema-1-withdrawn.md`). On a schema-2 root
`--agent claude-code` is the agent alone; a session for a person is started with
`--as agent:claude-code --for person:<name>`.

## Sizes are bounded in lines and items, not in bytes

- **A line is returned whole, however long.** `call read '{"repo":"<id>","path":"<a one-line 60 MB JSON file>"}'` with every default returns the file in one answer of 120 MB (the result is sent as `structuredContent` and again as text, which contract section 3 requires). `call search '{"query":"var","scope":["code"],"verbosity":"detailed","limit":200}'` over 120 minified 2 MiB bundles returned 453 MB. `read` serves a file up to 64 MiB; `max_lines` counts lines only.
- **`links` at `detailed` repeats the source line on every edge of the page**: a note line of 914 KB with 12,000 anchors gives 18 MB for 20 edges. (The 11 GB of memory this used to cost is fixed.)
- **A `detailed` diff hit holds every matching line**, since the cap of 20 was a silent truncation.
- What it needs: a decision note that adds a "cut" marker for a line (or a byte range) to `Hit`, `ReadResult` and `Link`, and then a byte cap per line and per page. Until then: `concise`, small `limit`, and `lines` on `read`.

## `Commit.files` and `Commit.symbols` are cut at 500 without a flag

- See "A detailed answer is bounded per commit, not per call". A list of exactly 500 entries may be a part. The contract has no field for it; the cut is a known breach of rule 5 chosen over 20 MB answers.

## A tool call cannot be cancelled and has no deadline

- `notifications/cancelled` is ignored, and the calls of a session run one at a time, so a slow call holds the session until it ends. The exponential path glob that showed this is fixed; a slow call is still possible (a scan the index cannot narrow, a large `detailed` answer).
- See it: start `exograph serve`, send a slow `search`, then `notifications/cancelled` for it and a `status`: `ping` answers at once, `status` only after the search.
- What it needs: a flag per call that the scan loops check, set by cancellation. A wall-clock deadline would make an answer depend on the machine and needs its own decision.

## A request frame of 16 MB or more gets no reply

- A `tools/call` line of 16 MB or more is dropped by the transport without an answer and without a line on standard error; the server stays up. A client waits for ever. Not looked into further.

## One repository at a time

- Repositories are fetched and indexed one after another by one thread. The vault no longer waits (see "The vault is looked after while repositories are synced"), and a repository that failed is tried again on a thread of its own, but two things still hold the others up. A remote that stalls costs them one stall period (30 s over HTTP) in the pass that first meets it: with the review's scenario, a push to a healthy repository made while the server's first pass was stuck on the stalled one became searchable after 32 s, and after 2 s from then on. And a repository that is slow to index delays every repository behind it in the same pass: a 5.7 MB repository with a pathological manifest delayed the others by 135 s before the manifest reader was fixed. Nothing was measured with more than eight repositories.
- A git remote reached over the `git://` protocol, or one that keeps sending a trickle, is only stopped by the one-hour limit.

## An index can be several times the size of what it indexes

- `ref` rows are capped per file (200,000) and not per repository. 120 generated one-line `.min.js` files of 2 MiB each (2.2 MB as a packed mirror, 227 MB of text) gave a shard of 1.58 GB in 145 s with 2.5 GB of memory: about 7 times the text, where `KICKOFF.md` session 3 asks for 3. `docs/EVAL.md` records 3.08 to 6.66 for six of the eight real repositories.
- What it needs: a decision on generated files (skip symbol extraction when lines are very long, or a lower cap), and a per-repository budget with a `partial` state in `status`.

## Parsing still has no memory limit of its own

- Deep nesting is refused before parsing ("Content that nests deeper than 5,000 brackets is not parsed"). Other hostile content of 2 MiB still costs what the parser takes (measured: 2.7 s and 271 MB for garbage Rust), once per distinct version in history, and again for each `read` at `detailed` or `search` with `as_of` at a commit outside the index: nothing remembers a failed parse by content id.

## Things only the owner can do

- **CI has not run on this branch.** `gh run list` shows two runs, both for session 1. The workflow starts on a pull request or a push to `main`. The review ran the same steps in a Linux container (fmt, clippy, build, 717 tests, `cargo-deny` 0.22.2: all passed) and that is a report, not a CI run. Open a draft pull request from `away-build`.
- **Licences of 16 dependencies were not verified from their repositories at the release tags** (KICKOFF rule 4): see `docs/DEPENDENCIES.md`.
- **`.claude/settings.json` allows `Bash(git push *)`** and asks only for `--force` and `-f`. `git push origin +away-build:main`, `git push origin :main`, `git push origin --delete main` and `git push --mirror` match the allow rule and none of the ask patterns, although `docs/decisions/2026-11-30-commit-and-push.md` says force-pushing and rewriting history need asking. Nothing of the kind was run. The file is the owner's permission configuration and was not changed here: narrow the allow rule to the forms in use, or add ask patterns for `git push * +*`, `git push * :*`, `git push *--delete*`, `git push * -d*`, `git push *--mirror*` and `git push *--prune*`.
- **The author id is eight hex digits** (contract 5.1). The server now refuses a record that takes the id of an author the config defines, but a client can still search for a model string that collides with any other record, and two authors the config does not define can share an id. Lengthening the id is a contract change.

## Smaller things

- A first index is not preceded by a free-space check, and a root whose `index/` cannot be written cannot be served at all (`serve` exits, `call` fails), also for reading.
- A note made by hand with the title of another still decides plain `[[Title]]` links and relation targets by path order; only pointers at a line and notes made by `note_append` are protected.
- One note line may hold any number of anchors and makes that many `link` rows; the vault pass has no per-line cap and counts no defect for it.
- `status` shows that a repository is failing (behind, with a growing lag) and not why; the reason is on the server's standard error and in the catalog's `meta` table.
