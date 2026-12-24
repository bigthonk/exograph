# exo_write

The vault write path: `note_append` from a checked request to the bytes in the vault, the
write log, and the author records. Ported from `src/vault/append.rs`, `writelog.rs` and
`authors.rs` of the Rust reference, with what they need from `src/vault/mod.rs`,
`src/vault/index.rs` (the walk and the title resolver), `src/util.rs`, `src/error.rs` and
`src/store/` (the root, the write gate, the look-alike checks). Depends on `exo_access`,
`exo_hash`, `exo_json` and `exo_vault`.

## What the reference does, where the brief expected something else

Read this first; it changes what there is to prove.

- **A note is not appended to with `O_APPEND`.** The reference builds the whole note in
  memory and replaces the file: a temporary file beside it
  (`.<name>.<session or "author">-<16 hex>.tmp`, `O_EXCL`, mode 0600), `fsync`, `rename`,
  `fsync` of the directory. This crate does the same. `O_APPEND` is used for the write log
  only.
- **The old note is not always a prefix of the new one.** New lines go to the end of the
  `## Observations` section and the end of the `## Relations` section, wherever those are
  in the file. The true statement is P1 below: the new note is the old one with at most two
  runs of bytes inserted and no existing byte changed. The prefix property is P2, and holds
  under a stated condition.
- **The log line is written before the note.** A process killed between the two leaves a
  log entry whose `after` no note has; the note is still whole and is what `before` names.
  `tests/crash.rs` shows the shape.

## Done

- `validate.rs`: note paths (`check_note_path`), the schema rules that need no file
  (`check_request`), and one line of each kind rendered and checked (`observation_line`,
  `relation_line`): categories, text, dates, the effective interval, sources and their
  places, the unsourced marker, code anchors, what the server writes itself and so refuses
  in the text. Same messages.
- `core.rs`: `insert_block` (where a block of lines goes in a note), `new_note_head`,
  `plan` (title and type against existence, title uniqueness, every line, the checksum
  guard, the size bound, the read-back of every new line), `log_line`, and the properties
  as functions. No file, no clock, no randomness.
- `logline.rs`, `logjson.rs`: the log entry and the read line written byte for byte as
  `serde_json::to_string` writes them, and read by a reader that accepts and refuses what
  the reference's `serde_json` derive does (object or array, duplicate fields, the alias
  `read_set`, unknown fields skipped without recursion, numbers, escapes, lone
  surrogates); `in_write_order`; the charges a kept entry and read line are counted at,
  number for number.
- `writelog.rs`: `append_line`, `append_read_line` (a torn tail is ended first, then one
  `write`, then `fsync`), `read_log` with every bound of the reference (line bytes, pieces,
  entry charge, the read budget shared between vaults), `last_order` with its incremental
  scan, `session_file`.
- `authors.rs`: ids of version 1 and version 2 records, salted ids, `parse_record`,
  `render_record`, `session_author` with its trust labels, `implicit_author` for legacy
  stamps, `read_records`, `settle_id`, `ensure_record`, the collision checks against the
  identities the config defines.
- `fsio.rs`: private files and directories, `locate` (no link on the way, spelling on a
  case-folding file system, the `sources` directory under another spelling),
  `write_atomically` and its sweep of stale temporary names, `sync_dir`, `WriteLock`, the
  vault walk and `FsTitles`, `create_vault` (built under `.new-vault.<12 hex>` and renamed
  into place) and the sweep of creations a kill left.
- `store.rs`: `Config` as the write path reads it, `Root`, `RootState`, `WriteGate`.
- `skeleton.rs`: the look-alike checks (`looks_like_sources`, `looks_hidden`) over a
  generated table.
- `append.rs`: `append` and `append_within`, in the reference's order of steps.
- 96 tests. `cargo test -p exo_write`, `cargo clippy -p exo_write --all-targets` and
  `cargo fmt -p exo_write --check` are clean.

## Not done

- Not compiled by Rattle (no builder yet); no contracts; `specs/` and `proofs/` are empty.
- **No git.** Two places:
  - A new vault is made a working tree by `git init -q` in the reference. A Rattle program
    cannot start a process, so `create_vault` takes a `VaultInit`; `NoGit` leaves a plain
    directory, and `GitSkeleton` (what the server uses) writes the `.git` that `git init`
    writes, with git's built-in defaults: branch `master`, no hook samples, and no
    configuration read (`init.defaultBranch`, templates), which is where it can differ
    from system git. `tests/gitinit.rs`, a cargo integration test that Rattle never reads (it starts `git`), checks system git reads it; `src/tests/gitinit.rs` checks the files under both toolchains. Everything around the call (temporary name, rename, the sweep, the vault a
    kill left) is ported.
  - A hosted server commits the vault after a write. That is the caller's step here as in
    the reference: commit after `append` returns `Ok`, with the pathspecs of
    `fsio::temp_name_excludes()` so temporary files stay out of the commit.
- **No TOML.** `Config` is built by the caller: `principal`, `org` (an `exo_access::Org`),
  `repo_ids`, `legacy`, `agent_meta`.
- No SQLite, no index, no query layer, no MCP argument parsing: `AppendRequest` is the
  parsed call, `AppendResult` the answer before it is made JSON.
- The reference's audit functions that read the log back against the index are not here;
  `read_log` and `read_records` give them what they read.

## Public API

```rust
// append.rs
pub fn append<G: VaultInit, R: RandomSource>(root: &Root<'_>, writer: &Writer<'_>,
    request: &AppendRequest, read_set: &ReadSet, detailed: bool, git: &mut G,
    random: &mut R) -> Result<AppendResult>;
pub fn append_within(.., lock_wait: Duration) -> Result<AppendResult>;
pub fn target_vault(caller: Option<&Caller>, vault: Option<&str>) -> Result<VaultId>;
pub fn may_write(root: &Root<'_>, caller: Option<&Caller>, vault: &VaultId) -> Result<()>;
pub trait Clock { fn now_unix(&self) -> i64; fn today(&self) -> NoteDate; }
pub struct FixedClock; pub struct UtcClock;

// types.rs
pub struct AppendRequest { vault, note, title, type_, expected_checksum, model,
    observations: Vec<NewObservation>, relations: Vec<NewRelation> }
pub struct Writer<'a> { caller, session, session_started, seq, client, now, today }
pub struct AppendResult { vault, note, checksum, write_id, author: Author,
    written: Vec<WrittenLine>, text: Option<Vec<String>>, served: Option<ReadSet> }
pub struct ReadSet { code, commits, notes: Vec<NoteRead>, tools: BTreeMap<String, u64> }
pub struct Author { id, kind, actor, chain, owners, identity_trust, model, model_trust,
    harness, harness_trust, origin }

// store.rs
pub struct Config { principal, org, repo_ids, legacy, agent_meta }
pub struct RootState;                 // the write gate and the order scans of one opening
pub struct Root<'a>;                  // Root::open(dir, &config, &state); for_vault(..)
pub struct WriteGate;                 // enter() -> Option<WriteTurn>, close(within), is_closed()

// core.rs (pure)
pub fn insert_block(original: &[u8], heading: &str, lines: &[String]) -> Inserted;
pub fn new_note_head(title: &str, type_: &str, agent: &str, today: NoteDate) -> String;
pub fn plan<T: Titles>(request, checked, existing: Option<&[u8]>, author, today,
    repo_ids, titles: &mut T) -> Result<Plan>;
pub fn log_line<'a>(plan, stamp, note, author_id, served) -> LogLine<'a>;
// the properties: is_old_with_runs_inserted, plan_only_inserts, is_prefix,
// appends_at_end, line_ids_kept, lines_read_back, entry_matches_plan

// validate.rs (pure)
pub fn check_note_path(note: &str) -> Result<()>;
pub fn check_request(request: &AppendRequest) -> Result<Checked>;

// logline.rs (pure), writelog.rs
pub fn render_log_line(line: &LogLine<'_>) -> String;
pub fn render_read_line(line: &ReadLine<'_>) -> String;
pub fn parse_any(text: &str) -> Option<Parsed>;      // Entry or ReadEntry
pub fn order_of(line: &[u8]) -> u64;
pub fn in_write_order(entries: Vec<Entry>) -> Vec<Entry>;
pub fn may_name_in_log(config: &Config, into: &str, of: &str) -> bool;
pub fn read_log(root: &Root<'_>, reads: &mut ReadBudget) -> Result<Log>;
pub fn last_order(root: &Root<'_>) -> Result<u64>;
pub fn append_line(root: &Root<'_>, session_started: i64, line: &LogLine<'_>) -> Result<()>;

// authors.rs
pub fn session_author(config, caller, model, client) -> Result<Author>;
pub fn implicit_author(config: &Config, name: &str) -> Author;
pub fn id_of(author: &Author) -> String;
pub fn parse_record(stem: &str, bytes: &[u8]) -> Result<Author, String>;
pub fn render_record(author: &Author, salt: Option<&str>, created: NoteDate) -> String;
pub fn read_records(root: &Root<'_>) -> Result<Records>;
pub fn settle_id(root, author, random) -> Result<(Author, Option<String>)>;
pub fn ensure_record(root, author, salt, today, random) -> Result<()>;

// fsio.rs
pub fn locate(root: &Root<'_>, note: &str) -> Result<PathBuf>;
pub fn write_atomically<R: RandomSource>(path, bytes, tag, random) -> Result<()>;
pub struct WriteLock;                 // acquire(root), acquire_within(root, wait)
pub trait VaultInit { fn init_working_tree(&mut self, dir: &Path) -> Result<()>; }
pub fn create_vault<G: VaultInit, R: RandomSource>(root, git, random) -> Result<()>;
pub fn temp_name_excludes() -> [String; 2];
```

Clock, randomness and the file system are behind small seams: the time and date are
fields of `Writer` (a `Clock` fills them), random bytes come from
`exo_access::RandomSource`, titles from the `Titles` trait (`FsTitles` walks the vault,
`MemTitles` answers from a list), `git init` from `VaultInit`. `core`, `validate`,
`logline`, `logjson`, `skeleton`, `chars`, `types`, `error` and the pure part of `authors`
touch no file.

## The oracle

`/private/tmp/claude-501/s/451289566283/scratchpad/exo_write_work/harness` links this
crate and a scratch copy of the reference (`.../exo_write_work/ref`, with a `shim` module
added to its three files to reach private functions; the repository itself is untouched)
and compares them. `diff <work dir> <worlds> <appends per world> <pure iterations>`:

- **Worlds.** Each world is two roots built alike. A seeded generator makes requests:
  callers that may and may not write, three vaults, new and existing notes, stale and
  missing checksums, hostile paths, hostile text, sources by title and by path, read-sets
  across vaults, damaged and torn log files. Each request is
  given to both. Compared: the whole answer or the whole error (code, field, message, the
  checksum of a stale answer), then every file under `vaults/` byte for byte with its mode.
  Every 20 requests: `read_log` (entries, read lines, the four counts and charges),
  `last_order` and `read_records` of each vault.
- **Pure functions**, on generated and mutated inputs: `check_note_path`, a log line
  parsed (`parse_any`, with its charge) and scanned (`order_of`), `insert_block`, the
  session's author, rendered and parsed author records, `implicit_author`,
  `may_name_in_log`, `new_note_head`, `temp_name_excludes`, and the look-alike checks on
  every Unicode scalar value in 8 placements.

The last run, on the source as it is (`diff <dir> 60 250 400000`, seven minutes), agreed
on everything, with nothing differing:

| compared | agree / total |
| --- | --- |
| `append`: the answer or the error, 60 worlds of 250 requests | 15,000 / 15,000 |
| of those accepted, same answer | 6,591 / 6,591 |
| refused `invalid_argument` / `invalid_line` / `refused` | 2,986 / 2,116 / 2,494, all the same error |
| refused `stale_checksum` / `internal` / `not_found` | 741 / 61 / 11, all the same error |
| every file under `vaults/` after each request, bytes and modes | 15,000 / 15,000 |
| `read_log` of a vault (entries, read lines, counts, charges) | 3,120 / 3,120 |
| `last_order` of a vault | 3,120 / 3,120 |
| `read_records` of a vault | 3,120 / 3,120 |
| `check_note_path` | 400,058 / 400,058 |
| a log line parsed, with its charge (`parse_any`) | 400,000 / 400,000 |
| a log line scanned (`order_of`) | 400,000 / 400,000 |
| `insert_block` (bytes, first line, offset, length) | 400,000 / 400,000 |
| author record parsed: rejected with the same reason / accepted with the same fields | 63,058 / 63,058 and 36,942 / 36,942 |
| author record rendered | 288 / 288 |
| session author (fields and id) | 144 / 144 |
| `implicit_author` | 10 / 10 |
| `may_name_in_log`, every pair of 16 vaults | 256 / 256 |
| `new_note_head`, `temp_name_excludes` | 6 / 6, 1 / 1 |
| look-alike checks, every scalar value in 8 placements | 8,896,512 / 8,896,512 |
| look-alike checks, random strings | 400,000 / 400,000 |

The refusals covered 716 distinct messages (digits and quoted text aside).

The harness found one bug in this crate while it was written (a size constant of the
entry charge, 320 where the reference's `Entry` is 296 bytes) and none after.

Not reached by the harness, and covered by this crate's tests instead: the lock timeout
and the closed gate, a vault directory under another spelling, the 20-source bound, the
8 MiB bound on a note, author-id collisions and salted ids (the salt is random, so the two sides
cannot agree byte for byte), a failing `git init`. One refusal is reached by neither: "the
line would be N bytes long; a line is at most 65536". The bounds on the text (2,000
characters), on a source (500 characters or 1,024 bytes) and on their number (20) keep a
line under about 49 KiB, so the check is a second fence in the reference and here.

## Differences from the Rust reference

Deliberate, all of them:

1. **`git init` is a trait** (`VaultInit`), and the hosted commit is the caller's. Above.
2. **The order scan belongs to a `RootState`**, not to a process-wide static
   (`ORDER_SCANS`). Every `Root` opened with one `RootState` shares it. Two states over
   one directory each scan the log themselves and agree; the write lock still orders
   them. A Rattle program has no `static mut`, and a static with a lock inside would be
   hidden state in every proof.
3. **`Config`, `Root`, `WriteGate` are this crate's own**, with only the fields the write
   path reads. No TOML.
4. **`UtcClock` takes the date in UTC.** The reference stamps with the server's local
   date (`chrono::Local`). There is no time zone database here; `Writer.today` is the
   caller's to fill, so a server that wants the local date passes it.
5. **`Titles` keeps what it has read.** The reference walks the vault for the title of a
   new note and again for sources, both under the write lock; `FsTitles` walks once for
   each kind and keeps the result for the one call. Same answers (the lock is held).
6. **The log reader is hand-written**, not `serde`. It was written from the accepted
   language of `serde_json` 1.0 for the reference's structs and agrees with it on every
   line the harness made; it is the part most worth a proof of its own.
7. **`Error` has no `Sqlite` variant**; `Io`, `Git`, `Config` and `Internal` all have the
   code `internal`, as in the reference.
8. **`std::os::unix` is used without `cfg`**, as `exo_access` does (mode 0600/0700,
   `O_EXCL` through `create_new`). The reference has a non-Unix branch.
9. **Lines are read by this crate's `LineReader`** over `Read`, with the reference's
   limits, in place of `BufReader::read_until` and `Read::take`.
10. **`appends_at_end`, `Plan` and the property functions are new.** The reference has no
    such split; `plan` plus the edge in `append.rs` is its `append_impl`, in its order.
11. **The walk leaves out a name with a backslash** and counts it in `Walk::unreadable`,
    a folder once (contract row 107). It asks `exo_vault::path`, which the lookup of a
    note's name asks too; `tests/names.rs` holds the walk, that rule and
    `check_note_path` against each other on a disk. The reference takes the file.

Sibling crates: nothing was changed in them, and no bug was found in them. One missing
piece, worked around here: `exo_access` has no way to build an `Identity` from a name
already known to be valid (the reference's `Identity::unchecked`), so `authors.rs` writes
the `kind:name` text directly (`present_v1`, `implicit_author`).

## What Rattle's library offers for this crate

Read in `/Users/dancarroll/Documents/github/rattle/rattle/library/std/src`:

- **Locks: yes.** `fs/control.rt`: `File::lock`, `lock_shared`, `try_lock`,
  `try_lock_shared`, `unlock`, over `flock`, each `#[partial] #[never_panics]
  #[unconfined]`. `try_lock` returns `Result<(), TryLockError>` with `WouldBlock` and
  `Error(io::Error)`, as Rust's does. The file says of them: "A lock keeps out only others
  who lock, and ends when the file closes." So the lock has no contract that says who is
  kept out: mutual exclusion between two writers is an assumption about the operating
  system, to be stated as one. `WriteLock` uses `try_lock` in a loop with
  `thread::sleep(2 ms)` and `Instant`, all present.
- **fsync: yes.** `File::sync_all` and `sync_data` (`fs/control.rt`). A directory is
  synced by opening it as a `File` and calling `sync_all`, as in Rust. Nothing in the
  library says what is durable after it returns; that too is an assumption.
- **`O_APPEND`: yes.** `OpenOptions::append` (`fs/options.rt`), with `create`, `read`,
  `create_new` (`O_EXCL`; it fails on a link, dangling or not) and
  `os::unix::fs::OpenOptionsExt::mode` and `custom_flags`. No contract says an append is
  atomic with respect to another writer's; this crate does not rely on it, because every
  append is under the write lock.
- Also present and used: `fs::rename` (`fs/rename.rt`), `symlink_metadata`, `read_link`,
  `canonicalize` (`fs/links.rt`), `read_dir` and `DirEntry` (`fs/directory.rt`),
  `DirBuilder` with `recursive` and `DirBuilderExt::mode`, `create_dir_all`,
  `remove_dir_all` (`fs/tree.rt`), `set_permissions`, `PermissionsExt`, `impl Seek for
  File`, `Read::read_exact`, `Mutex`, `Condvar::wait_timeout`, `PoisonError::into_inner`,
  `thread::scope` and `mpsc` (tests), `env::temp_dir`, `process::id`.
- **Missing: starting a process.** Hence `VaultInit`.
- Avoided although present: `BufReader`, iterator adaptors beyond `enumerate`, `take`
  and `copied`, closures that capture `&mut`, `dyn`, `RefCell`, match guards, `let else`.

## Size, and where to split

About 6,750 lines of code without tests (plus 970 of generated table), 4,380 of tests and
test kit. Past the 1,500-line mark, so the modules are laid out as crates. The module
graph has no cycle. The split is the list below; each line depends only on lines above it
and on the sibling crates, once the one edge named under the table is cut.

| crate | modules | lines | IO |
| --- | --- | --- | --- |
| `exo_write_base` | `error`, `chars`, `types`, `skeleton` (+ table) | 550 (+970) | none |
| `exo_write_rules` | `resolver` (the `Titles` trait and `MemTitles`), `validate` | 890 | none |
| `exo_write_logline` | `logjson`, `logline` | 1,450 | none |
| `exo_write_core` | `core` | 690 | none |
| `exo_write_store` | `store`, `fsio` | 1,380 | files, lock |
| `exo_write_log` | `writelog` | 560 | files |
| `exo_write_authors` | `authors` | 880 | files (pure half splits off: ids, parse, render) |
| `exo_write` | `append` | 300 | the whole call |

The edge to cut: `logline::may_name_in_log` and `LoggedReadSet::for_vault` take a
`store::Config` and need only its `org`; pass the `exo_access::Org`. (`resolver` names
`fsio::FsTitles` in a doc comment and uses nothing of it.)

## Properties worth proving first

Each is a function in `core.rs` that the tests call on generated inputs
(`tests/props.rs`: 3,000 generated notes, 200 sequences of 7 writes, 120 writes on disk).
`old` is the note's bytes before a write, `p = plan(request, .., Some(old), ..)` a plan
that was accepted, `new = p.content`.

- **P1, only insertions** (`plan_only_inserts`, `is_old_with_runs_inserted`).
  `p.insertions` has at most two runs `(offset, len)`, and removing them from `new`, last
  first, gives `p.base` byte for byte. For an existing note `p.base == old`; for a new
  note `p.base == new_note_head(title, type, agent, today)`. For one block:
  `insert_block(old, heading, lines)` returns `bytes` with
  `bytes[..offset] == old[..offset]` and `bytes[offset + len..] == old[offset..]`.
- **P2, prefix** (`is_prefix`, `appends_at_end`). If every run has
  `offset >= p.base.len()` then `p.base` is a prefix of `new`. The converse is false: for
  `old = "# T\n## Observations\n\n"` the run starts with a blank line and goes in before
  the note's last byte, and `old` is still a prefix (`tests/pure.rs`, last test). The
  prefix property in the plain form "new has old as a prefix" is false in general: see
  `appending_changes_no_existing_byte`.
- **P3, line ids kept** (`line_ids_kept`). The observations `exo_vault` reads in `new`,
  leaving out those at the line numbers `p.written` names, are the observations it reads
  in `old`: same number, same order, same `line_id`. This is not a corollary of P1: it
  says no inserted line changes how an existing line is read (no fence opened, no
  section moved).
- **P4, read back** (`lines_read_back`). For each `i`, line `p.written[i].line` of `new`
  is `p.lines[i]` byte for byte, `p.written[i].line_id == line_id(p.lines[i])`, and
  `exo_vault::parse_text(new)` has an observation with that line and id (for
  `i < p.observations`) or a pointer at that line (for a relation). No line of `p.lines`
  holds a line end.
- **P5, the log says what happened** (`entry_matches_plan`). With
  `e = parse_entry(render_log_line(log_line(p, stamp, ..)))`: `e` exists,
  `e.before == None` for a new note and `Some(note_checksum(old))` otherwise,
  `e.after == Some(note_checksum(new))`, `e.lines == p.lines`, and `e.order`, `e.id`,
  `e.session` are the stamp's. The part that needs no plan is a round trip worth stating
  alone: `parse_entry(render_log_line(l))` is `Some` and equal to `l` field for field,
  for every `l` whose `id` is `<session>.<n>` with `n >= 1`, whose `order` is in
  `1..=2^53` and whose `time` is RFC 3339.

After those, in the order they would pay:

- **P6, a path stays in the vault.** `check_note_path(note) == Ok` implies: `note` is
  relative, has no empty, `.` or `..` segment, no segment that starts with `-` or with a
  character `looks_hidden` takes for a dot, a first segment that is not `sources` under
  any fold or look-alike, ends in `.md`, and is at most 1,024 bytes. Pure, and the
  premise of everything `locate` does.
- **P7, a refused call changes nothing.** If `plan` returns `Err`, nothing was written
  (it has no effect to make). At the edge: every `Err` of `append` before the log line
  is appended leaves every file as it was, but for an author record and directories it
  may have created (the reference's order;
  `links_inside_the_vaults_own_directories_are_refused` in `tests/hostile.rs` pins it).
- **P8, the order is a sequence.** Under the write lock, `last_order` returns the highest
  `order` of any entry `read_log` would keep, and `append` writes `last_order + 1`; so
  the orders of a vault's log are `1..=n` with none repeated
  (`concurrent_writers_each_get_an_order_of_their_own_and_whole_lines`). Rests on the
  lock's exclusion, which is an assumption (above).
- **P9, the log reader never panics and never recurses** on any bytes (`logjson`): the
  skip of an unknown value is a loop over a stack of open brackets (`skip_value`), not a
  recursion. Its memory is bounded by the line, and a line by `MAX_LOG_LINE_BYTES`.
