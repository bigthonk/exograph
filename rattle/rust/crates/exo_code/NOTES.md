# exo_code

The code-indexing pipeline: the files of one commit become the linked graph of
`exo_graph`. It joins `exo_git` (files and contents), `exo_syntax` (rows of a content) and
`exo_graph` (facts, linker, graph), and replaces the part of the reference's
`src/store/indexer.rs` (`index_new_blobs`, `update_tree`, the call to `link`) and
`src/syntax/{detect,index}.rs` that turns a tree into `blob`, `sym`, `ref`, `dep`, `tree`
and `edge` rows. Std only, no `unsafe`, no recursion, no panics on input.

Status: the first end-to-end milestone. Rust, Python and `Cargo.toml` are extracted; the
other nine languages and nine manifest formats are detected, listed and counted without
rows. Checked with cargo only (`cargo test -p exo_code`: 22 tests, no warnings); not built
with Rattle, `specs/` and `proofs/` are empty.

## Layout: a pure core and a thin IO edge

| File | Holds | IO |
|---|---|---|
| `detect.rs` | `Lang`, `ManifestKind`, the reference's `detect_lang` (extension, well-known names, `#!` line), `recipe` | none |
| `record.rs` | `Record` (meta facts and rows of one content), `classify`, `count_lines`, `analyze`, the adapters to `exo_graph`'s fact types | none |
| `codec.rs` | `encode_record` / `decode_record`: the facts cache as bytes | none |
| `index.rs` | `update` (file list + known records to graph inputs), `snapshot`, `build`, `MemCache`, the two traits | through `BlobSource` and `RecordCache` |
| `report.rs` | `summary`: files per language, skips by reason, partial and failed extractions | none |
| `store.rs` | `CacheDir`: the cache's files | files |
| `repo.rs` | `listing_of` (pure), `index_commit`, `index_repo`, `update_repo` | git objects, read only |

Everything but `store.rs` and the three functions of `repo.rs` that take a `Repo` or a
path runs on values: the tests drive the whole pipeline from contents held in memory.

## The pipeline

1. **List.** `Repo::list_files(commit)`; `listing_of` drops submodule entries and paths
   that are not UTF-8 and counts both, as the reference's `Mirror::tree` does. Symbolic
   links stay (their content is the target path), as there.
2. **One record per distinct content.** Contents are taken in id order; each is read
   once, however many paths hold it. The path that decides how a content is read is its
   smallest path in the list (the reference's rule for `blob.lang`).
3. **`analyze(path, bytes)`**, pure: `classify` (over `max_text_bytes`, default 2 MiB:
   oversize; a NUL in the first 8000 bytes: binary; not UTF-8), then for text the
   parser (`recipe`: extension, else well-known name, else `#!` line) and the manifest
   reader (by file name), then `exo_syntax::extract` and `exo_syntax::manifest`, adapted
   to `SymFact`/`RefFact`/`DepFact`. A content over the limit is never loaded: its size
   comes from the object header.
4. **`build`**: `snapshot` gives every file its content's number and parser, and
   `Graph::build` links.

Nothing about a single file fails a run. An unreadable object is listed without parser
or rows and reported in `RunStats::errors`; a language or manifest format without a
reader is recorded as such (`Parse::Unsupported`, `manifest_read == false`) and counted
by `summary`. Only a repository, revision or tree that cannot be read is an `Err`.

### Adapting `exo_syntax` to `exo_graph`

As `exo_syntax/NOTES.md` lists: kinds become their text (`as_str`), `doc` becomes
`doc_start`/`doc_end`, and `Extracted` plus the manifest's `Vec<Dep>` become one
`BlobFacts` with the content's number. `local_id`s are copied.

`exo_graph::BlobId` is a `u64`; here it is the first eight bytes of the object id, so it
is a function of the content and the same in every run. Two contents of one file list
that share those eight bytes cannot both be in the graph: the smaller id stays, the
files of the other are left out and reported (`RunStats::id_collisions`). The cache is
keyed by the whole id.

## The facts cache

**Modes.** The cache is part of a root's index, which is open to the server's user
only (`docs/CONTRACT.md`, section 1): `CacheDir::save` makes its directories 0700 and
its records 0600, and no umask makes them wider. A record is written under
`<name>.tmp` with `O_EXCL`, after what a stopped run left there is removed, so it never
takes an older file's mode; `save` removes that file afterwards only when it made it.
Directories that exist are left as they are. The two calls that set a
mode are under `cfg(unix)`, as the reference's are, so the crate compiles where there
are no modes; Rattle's dialect takes `unix` as true.

**Bytes** (`codec.rs`, format in its header comment): a 32-byte header (magic, format
version, `RULES_VERSION`, payload length, FNV-1a 64 of the payload), then the content's
id as text, the meta facts (one byte for `reading`, at most `READS_DEV_REQUIREMENTS`)
and the row lists as LEB128 varints and length-prefixed
UTF-8. `decode_record` checks the length against the header, then the checksum, then
every value: codes in range, varints in shortest form and within `u32` where the field
is one, text UTF-8, no bytes left over. It never reserves memory for a stated count (a
row takes at least a byte, so a false count ends at the end of the payload). The
encoding is canonical: bytes that decode encode to themselves (tested under 36,000
mutations behind a true checksum).

`RULES_VERSION` names what decides the rows: `exo_syntax`'s scanners and manifest
readers, the detection and classification here. **Raise it whenever `exo_syntax` learns
a language or a manifest format or changes a rule**; records of another version are
refused (and live in another directory).

**Files** (`store.rs`): one file per content, `<root>/r<RULES_VERSION>/<2 hex>/<38 hex>`,
written to `<name>.tmp` and renamed. A file that does not decode or holds another id is
a miss and is written again.

Why not `exo_text`'s sorted run: a run maps a key to an ascending list of document ids
and shadows whole documents between runs; it has no place for a value of bytes per key.
Using it would mean a second format inside its postings, and a cache needs none of what
it is good at (prefix-ordered keys, merging, tombstones). One file per content needs no
compaction and no index, a crash loses at most the record being written, two processes
can share a directory, and garbage collection is deleting files. Its cost is one small
file per content (on this repository 692 files, 3.6 MB): fine to
some hundred thousand contents. Past that, the same `RecordCache` trait takes a packed
store (an append-only file of these same records with a sorted id table) without any
change to the core.

**What makes a record reusable** (`index::fits`): a record made for one path is used at
another when reading it there would give the same record: same parser, same manifest
reader, and the same `path_reading`. The path gives all three, except the `#!` line of a
file without an extension, which the record remembers (`BlobMeta::shebang`), so the check
needs no bytes. `path_reading` (`detect.rs`) names the two other ways `exo_syntax` reads
the path: the interface reader picked by the extension (`.proto`; `.yaml` and `.yml`;
`.json` except a file named `package.json`, case ignored) and the dependency scope of a
requirements file, "dev" when its lowercased name contains `dev`, `test`, `lint` or
`doc`. Until FORMAT_VERSION 2 the record did not keep it, and a content first seen at
`api/pricing.proto` was reused with its `api` rows at `notes/pricing.txt` (and the other
way, without them), and `requirements.txt`'s record kept scope `runtime` at
`requirements-dev.txt`: a run on an earlier one then differed from a fresh run. Records of
contents that are not text fit every path; all are checked against the current
`max_text_bytes`. An unreadable content has no record and is tried again.

## Incremental update

`update(previous, files, source, cache, options)` is the one entry: `previous` is the
inputs of any other commit (`Inputs::default()` for a first index). For each distinct
content of `files`: `previous`'s record (moved, not copied), else the cache's, else
read and extract. Contents `files` no longer holds are dropped. The result is a function
of `files` and the contents, not of `previous` or the cache, so the graph of commit B
reached from commit A is byte-identical to B indexed from nothing: tested on the
embedded trees (changed, added, deleted, moved, re-read under another parser, a changed
size limit, both directions) and on this repository (`HEAD~1` to `HEAD`, through
`previous` and through the cache alone), comparing `Inputs` and `exo_graph::encode`.

The relink is full, as in the reference: `Graph::build` links every reference again.

## Agreement with the reference

Measured with the reference binary (`target/release/exograph`, built from the same
`src` as `HEAD`) indexing a copy of the repository's git directory, its shard read with
`sqlite3`, against a harness outside the tree that prints this crate's rows in the same
form. Every column of every row is compared: `sym`, `ref`, `dep`, and `edge` joined to
paths, for files whose language is Rust or Python and for `Cargo.toml`.

**This repository at `HEAD` (77cff9f):** 732 files, 692 distinct contents.

| | reference | exo_code | identical |
|---|---|---|---|
| files: path, language, text or skipped, bytes, lines | 732 | 732 | 732 |
| symbols (175 Rust files 8,702; 87 Python files 1,674) | 10,376 | 10,376 | 10,376 |
| references (Rust 119,417; Python 14,218) | 133,635 | 133,635 | 133,635 |
| dep rows (3 `Cargo.toml`) | 40 | 40 | 40 |
| edges from Rust and Python files | 70,563 | 70,563 | 70,563 |
| parse status of Rust and Python contents | 262 ok | 262 ok | 262 |

No difference. Skipped: 2 oversize, 2 binary, 0 not UTF-8, as the reference counts. Not
compared, because `exo_syntax` has no reader: the 19 files of the other nine languages
(734 symbols, 6,782 references and 2,493 edges in the reference), which are in the
snapshot with their language and no rows; and the reference's 16 `api` rows (7 of them
from routes in Rust and Python files), which nothing here produced at the time (they
are produced since `RULES_VERSION` 6; see "Differences").

**A second corpus** (held out: 65 registry crates, 500 files of the Python standard
library, and 30 files made to be awkward): 1,653 files, 1,648 contents.

| | reference | exo_code | same | only reference | only exo_code |
|---|---|---|---|---|---|
| files: path, language, text, bytes, lines | 1,653 | 1,653 | 1,653 | 0 | 0 |
| symbols | 52,940 | 52,941 | 52,939 | 1 | 2 |
| references | 226,532 | 226,542 | 226,503 | 29 | 39 |
| dep rows (67 `Cargo.toml`) | 461 | 461 | 461 | 0 | 0 |
| edges | 282,934 | 282,944 | 282,843 | 91 | 101 |

(Rows compared without `local_id`, which shifts for every later row of a file once one
row differs; with it, 1,909 and 2,603 rows differ.) Twelve files differ, every one in
the extractor; every edge that differs starts or ends in one of them. Detection,
classification, the adapter and the linker show no difference. The awkward files agree:
`#!` scripts with `env -S`, assignments and versions; one content at `a.py` and `b.rs`;
an empty `.rs` and `.py` (one content); upper-case extension; binary and Latin-1 under
`.rs`/`.py`; 2.5 MB of Rust; long and long-on-average lines; 6,000 nested brackets;
CRLF; a BOM; a symbolic link; `Cargo.toml.orig`; a workspace member linked by package
name.

Difference classes, all `exo_syntax` (see "Bugs found in sibling crates"):

| Class | Files | Example |
|---|---|---|
| `try!(expr)` | 4 (reference: partial) | `autocfg-1.5.0/src/lib.rs:189` `try!(rustc.version())`: reference `call rustc.version`; here `call try!` and `call .version` |
| `#[expect(..)]` on an expression | 3 (partial) | `zerovec-0.11.8/src/hashmap/mod.rs:141`: reference has a `call expect`; here none |
| block as a const generic default | 1 (ok) | `time-0.3.47/.../iso8601.rs:32` `<const CONFIG: EncodedConfig = { Config::DEFAULT.encode() }>`: reference `call .encode`; here none |
| `if { x } != a::B::C {` | 1 (ok) | `eazip-0.2.6/src/read/mod.rs:252`: here an extra `type types::LocalFileHeader::SIGNATURE` (known difference 4 of `exo_syntax`) |
| `safe fn` in `unsafe extern` | 1 (partial) | `getrandom-0.4.4/.../wasi_p2_3.rs:28`: the symbol starts at `safe` here (byte 1002), at `fn` in the reference (1007) |
| Python `type(x).attr = y` | 1 (ok) | `unittest/mock.py:121`: reference reads a `type` statement (`type (mock)._mock_check_sig`, `type checksig`); here `call type` |
| broken Python | 1 (partial) | `def broken(:` then `x = (`: here a symbol `broken` and a `type x`; the reference drops both (known difference 1) |

Parse status: 16 Rust contents the reference calls `partial` are `ok` here (known
difference 2 of `exo_syntax`); all others agree, the three `failed` included.

## Differences from the Rust reference

- **No database and no blob table across refs.** The reference keeps one `blob` row per
  content for all tracked refs and never re-reads it, so a content's language is decided
  by the smallest path in the first tree that held it. Here it is decided by the
  smallest path of the commit being indexed, which is the same for a first index and
  makes the result independent of history.
- **`Parse::Unsupported`** and `manifest_read == false` have no counterpart; where the
  reference has rows for another language or manifest, there are none here.
- **`api` rows** (2026-12-19, `RULES_VERSION` 6): `analyze` keeps `Extracted.apis` and
  then, for a text content of at most 4 MiB, appends the rows and `import` references
  of `exo_syntax::iface` (by extension: `.proto`, `.yaml`, `.yml`, `.json` but not
  `package.json`), renumbering their `local_id`s after the walk's, as the reference's
  `index.rs` does. The codec has an `apis` section. Measured row for row against the
  reference: see exo_syntax's NOTES ("Agreement"): 4,775 + 141 + 106 `api` rows, all
  identical after one fix.
- **Errors per file do not fail the run.** The reference fails the sync when an object
  cannot be read.
- **A duplicate path** in a file list is dropped here too (`exo_git` already drops
  them and counts them as malformed).
- **Not here**: the text index, history, several refs per repository, the catalog, the
  sweep of orphaned contents (the cache is never pruned).

## Cross-repository edges (`xedge.rs`)

The reference's `src/syntax/xedge.rs`, ported whole: `RepoFacts::from_inputs(name,
&Inputs)` takes what one repository's default head offers (deps with path and line,
`provides` api rows, `client_url` references, `.proto` paths and their imports, gRPC
method strings), and `derive_xedges(&[RepoFacts]) -> Vec<XEdge>` is the pure function
from all repositories to `xedge` rows: `package` (tier 1, resolver `manifest`, by
`package_key`), `schema` (tier 2, `proto`: gRPC method literals and proto imports),
`route` (tier 4, `route-literal`, at most `ROUTE_PROVIDER_CAP` = 8 providers a route,
none to the consumer itself), first value per key kept, sorted by the reference's key.
It lives here rather than in a new crate because it reads `Inputs`; it has no IO. The
reference's own `xedge` tests are ported in `tests.rs`. exo_tools caches the result per
session, keyed by every repository's default head.

Against the reference on a root of eight repositories made to depend on each other
(cargo, npm, PyPI, Maven, NuGet, Go and gem packages; a shared `.proto` imported by
path and by base name; gRPC method strings; route calls in Rust, Python, Go,
TypeScript and Java against routes in axum, Flask, actix attributes, Spring, Sinatra,
Express and OpenAPI): the reference's 35 `xedge` rows, and every `links` answer over
them (2,500 differential calls), identical on the first run.

## Bugs found in sibling crates

None in `exo_git`, `exo_graph`, `exo_hash` or `exo_inflate`: on both corpora every
object was read, and the linker gave the reference's edges exactly wherever the facts
agreed (353,406 edges). In `exo_syntax`, on the second corpus; each line is input,
expected (reference), actual:

1. `fn f() { let v = try!(a.b()); }`: expected `call a.b` and no row for `try` (the
   grammar reads the 2015 `try!` as an expression of its own; the file is `partial`);
   actual `call try!` and `call .b`, as for any macro. Inside it,
   `try!(fs::metadata(&dir))` gives `call fs::metadata` in both, spanning `fs::metadata`
   in the reference and only `metadata` here, and `try!(str::from_utf8(x))` gives
   `call str::from_utf8` in the reference and `call from_utf8` here.
2. `(#[expect(clippy::unwrap_used)] a.b(),)`: expected an extra `call expect` (the
   grammar's recovery; file `partial`); actual none. Arguably the reference's bug.
3. `struct S<const C: T = { A::B.encode() }>;`: expected `call .encode`; actual none.
   Clean code, a real miss.
4. `if { h.sig } != a::B::C { .. }`: expected no `type` row; actual `type a::B::C`
   (already its known difference 4).
5. `unsafe extern "C" { safe fn f() -> u64; }`: expected the symbol from `fn`
   (signature `fn f() -> u64;`); actual from `safe` (`safe fn f() -> u64;`).
6. Python `type(mock).attr = value`: expected two `type` rows (`(mock).attr`, `value`;
   the grammar reads a `type` alias statement); actual `call type`. The reference is
   wrong about the meaning; the rows differ all the same.
7. `partial` is reported for fewer files than the reference (its known difference 2).

One limit of `exo_git` that costs time, not correctness: `blob_size` of a loose object
inflates the whole object (its NOTES say so), and this crate asks the size before every
read, so a loose content is inflated twice.

## Performance

This repository at `HEAD` (732 files, 692 contents, 20.9 MB of content read), release
build with overflow checks, one core of an Apple M4 Max, the repository's objects in
packs:

| Run | index | build (link + graph) | encode | wall clock | peak RSS |
|---|---|---|---|---|---|
| no cache | 185 ms | 102 ms | 8 ms | 0.30 s | 62 MB |
| cache empty (692 records written) | 263 ms | 102 ms | 8 ms | 0.38 s | 57 MB |
| cache full | 20 ms | 101 ms | 8 ms | 0.13 s | 46 to 57 MB |
| cache from `HEAD~3` (15 new contents) | 30 ms | 101 ms | 8 ms | 0.14 s | |

Encoded graph: 6,651,375 bytes (732 files, 10,376 symbols, 133,635 sites, 70,563 edges,
31,172 strings). Cache: 692 records, 3,645,209 bytes (5.7 MB on disk in 4 kB blocks).
The second corpus (1,653 files, 24 MB): 0.78 s, graph 17.1 MB. With a full cache the
link is four fifths of the time; it is not incremental.

## Public API

```rust
// detect
pub struct Lang;            // from_name, from_code, code, name     (the reference's 11 parser names)
pub struct ManifestKind;    // from_name, from_code, code, name, of_path
pub struct Recipe { lang: Option<Lang>, manifest: Option<ManifestKind>, reading: u8 }
pub fn basename(&str) -> &str
pub fn extension_lang(path) -> Option<Option<Lang>>   // None: only the content can say
pub fn shebang_lang(bytes) -> Option<Lang>
pub fn detect_lang(path, bytes) -> Option<Lang>       // the reference's
pub fn recipe(path, shebang: Option<Lang>) -> Recipe
pub fn path_reading(path) -> u8   // READS_NOTHING_MORE, READS_PROTO, READS_OPENAPI_YAML,
                                  // READS_OPENAPI_JSON, READS_DEV_REQUIREMENTS

// record
pub const DEFAULT_MAX_TEXT_BYTES: u64 = 2_097_152;
pub struct Options { max_text_bytes }                 // Options::DEFAULT
pub enum TextClass { Text, Oversize, Binary, NotUtf8, Unreadable }
pub enum Parse { None, Ok, Partial, Unsupported, FailedTooLarge, FailedNesting,
                 FailedLongLines, FailedNotUtf8 }     // reference_text() -> blob.parse
pub struct BlobMeta { size, lines, class, shebang, lang, manifest, parse, manifest_read,
                      reading }                   // path_reading(path), 0 when not text
pub struct Record { meta, syms: Vec<SymFact>, refs: Vec<RefFact>, deps: Vec<DepFact>,
                   apis: Vec<ApiFact> }
pub fn is_binary(&[u8]) -> bool     pub fn classify(&[u8], max) -> TextClass
pub fn count_lines(&[u8]) -> u64    pub fn analyze(path, bytes, &Options) -> Record

// codec
pub const FORMAT_VERSION: u32 = 2;  pub const RULES_VERSION: u32 = 6;
pub fn encode_record(key: &str, &Record) -> Vec<u8>
pub fn decode_record(&[u8]) -> Result<(String, Record), CacheError>
pub enum CacheError { Length, Magic, Version, Rules, Checksum, Truncated, Value }

// index
pub struct Listed { path: String, oid: exo_git::Oid }
pub trait BlobSource  { fn size(&mut self, &Oid) -> Result<u64, String>;
                        fn read(&mut self, &Oid) -> Result<Vec<u8>, String>; }
pub trait RecordCache { fn load(&mut self, &Oid) -> Option<Record>;
                        fn save(&mut self, &Oid, &Record); }
pub struct NoCache;   pub struct MemCache { entries }   // encoded records in memory
pub struct Inputs { files, oids, metas, facts }         // blob_index(&Oid)
pub struct RunStats { extracted, reused_previous, reused_cache, bytes_read,
                      duplicate_paths, id_collisions, errors: Vec<RunError> }
pub struct Indexed { inputs, run }
pub fn blob_id(&Oid) -> exo_graph::BlobId
pub fn update<S: BlobSource, C: RecordCache>(previous: Inputs, files: &[Listed],
              source: &mut S, cache: &mut C, &Options) -> Indexed
pub fn snapshot(&Inputs) -> exo_graph::Snapshot
pub fn build(&Inputs) -> Result<exo_graph::Graph, exo_graph::InputError>

// report
pub struct Summary { files, contents, files_without_language, langs: Vec<LangCount>,
                     manifests: Vec<ManifestCount>, skipped_oversize, skipped_binary,
                     skipped_not_utf8, unreadable, failed_too_large, failed_nesting,
                     failed_long_lines, syms, refs, deps, file_syms, file_refs }
pub struct LangCount { lang, files, contents, ok, partial, unsupported, failed, syms, refs }
pub struct ManifestCount { kind, files, read, deps }
pub fn summary(&Inputs) -> Summary

// xedge
pub struct RepoFacts;  RepoFacts::from_inputs(name: &str, &Inputs) -> RepoFacts
pub struct XEdge { src, dst, kind: &str, name, src_path, src_line: u32, dst_path,
                   dst_line: u32, resolver: &str, tier: u8 }
pub fn derive_xedges(&[RepoFacts]) -> Vec<XEdge>      pub fn package_key(&str) -> String
pub const ROUTE_PROVIDER_CAP: usize = 8;

// store, repo (the IO edge)
pub struct CacheDir { hits, misses, rejected, written, bytes_written, write_errors }
    CacheDir::new(root: &Path)      disk_usage() -> (records, bytes)
pub struct Listing { files, skipped_non_utf8, submodules, skipped_malformed }
pub fn listing_of(&exo_git::TreeListing) -> Listing
pub struct RepoIndex { commit, skipped_non_utf8, submodules, skipped_malformed, indexed }
pub fn index_commit<C: RecordCache>(&mut Repo, &Oid, previous, &mut C, &Options) -> Result<RepoIndex, Error>
pub fn index_repo(path, rev, cache_dir: Option<&Path>, &Options) -> Result<RepoIndex, Error>
pub fn update_repo(previous, path, rev, cache_dir, &Options) -> Result<RepoIndex, Error>
pub enum Error { Git(exo_git::Error) }
```

## Tests

33 tests, 1,532 lines.

- `tests.rs` (32), no repository: the reference's detection cases and 40,000 generated
  `#!` lines against the reference's reader written out with std; classification and
  line counts; the reference's `index.rs` rows for a small Rust file and a manifest;
  the codec (round trip, canonical bytes, every truncation, every single-bit flip,
  36,000 mutations behind a true checksum, counts of 2^64 - 1, bad varints); the
  pipeline over a 13-file tree in memory (languages, report, graph queries through a
  `use` and a Python `from` import); order independence; update against first index;
  the cache serving a second run and a new commit, with damaged and misfiled records;
  records reused only where the path asks for the same reading, including the interface
  reader and the requirements scope (`path_reading` over the extensions and names, and 11
  moves of a proto, an OpenAPI YAML and JSON and a requirements file through `previous`
  and through the cache, each equal to a fresh run); unreadable and missing
  objects; a duplicate path; two ids with one 64-bit prefix; the empty list; the listing
  filter; the cache directory (layout, rename, a damaged file, another id's record, a
  directory that cannot be made).
- `tests/repo.rs` (1), **cargo only**, an integration test outside `src/` that Rattle
  never reads (`env!("CARGO_MANIFEST_DIR")`): this repository at
  `HEAD`, read-only: invariants of every record (dense ids, spans inside the content,
  lines inside the file, parents and enclosing symbols that exist), the report's sums,
  the graph's counts, `decode(encode(g)) == g`, a definition and a use while the
  reference is in the tree; then `HEAD~1` to `HEAD` through `previous` and through the
  cache, equal to the first index in inputs and in graph bytes. Skips with a message
  when there is no `.git` directory, `HEAD` does not resolve, or objects are missing.

The comparison harness and the reference dumps are not in the tree.

## std APIs and Rattle

Searched by name in `rattle/library/{core,alloc,std}/src`. Used and found:
`fs::{read, write, rename, create_dir_all, remove_file, read_dir}`,
`DirEntry::{path, metadata}`, `Metadata::{is_file, len}`, `Path::join`,
`PathBuf::{from, into_os_string}`, `OsString::push`, `format!`, `Vec::{push, insert,
with_capacity, extend_from_slice, last, get, get_mut, is_empty}`,
`slice::{sort_unstable, binary_search, get(range), first, last, eq_ignore_ascii_case}`,
`str::{as_bytes, get(range), is_ascii, len}`, `core::str::from_utf8`,
`core::mem::take`, `u32::try_from`, `to_le_bytes`/`from_le_bytes`, `wrapping_mul`,
`u8::is_ascii_digit`, `String::{from, push_str}`, `Display::to_string`.

Avoided: `str::split_whitespace`, `rsplit`, `trim_end_matches`, `to_ascii_lowercase`,
`char` methods (the `#!` reader works on bytes with its own `White_Space` table, tested
against `split_whitespace`); `slice::to_vec`, `copy_from_slice`; `HashMap`/`BTreeMap`
(sorted vectors and bisection); closures, `dyn`, `RefCell`, recursion, match guards:
none in non-test code. `?` and `let .. else` are used, as in `exo_git`.

To check when first built with Rattle: generic functions bounded by a local trait
(`update<S: BlobSource, C: RecordCache>`), `impl<'a> Trait for Struct<'a>`,
`sort_unstable` on a struct with derived `Ord` and on tuples that hold an `Oid`,
`const` arrays of tuples, an associated `const` of a struct type (`Options::DEFAULT`),
and `#![allow(clippy::..)]`. The test over this repository (`env!`, git metadata) is
`tests/repo.rs`, a cargo integration test that Rattle never reads.
A temporary file's name has no process id in it (two writers of one record write the
same bytes; a torn file fails its checksum and is written again).

## Properties worth proving first

1. **`decode_record` is total** and allocates no more than the input's length times a
   constant; `decode(encode(k, r)) == Ok((k, r))` for an ASCII key of at most 64 bytes;
   `decode(b) == Ok((k, r))` implies `encode(k, r) == b`.
2. **`analyze` is total and deterministic**, given the same of `exo_syntax`; a record
   whose class is not `Text` has no parser and no rows.
3. **`fits` is sound**: `fits(analyze(p, b).meta, q)` implies
   `analyze(q, b) == analyze(p, b)`. This is the whole argument for reuse, and rests on
   `recipe` being a function of the path and `shebang_lang(b)` and on `exo_syntax`
   reading only the language name, the manifest kind and `path_reading` of a path.
4. **`update` does not depend on what was known**: for all `previous` and caches whose
   records satisfy (3), `update(previous, files, ..).inputs == update(default, files,
   NoCache, ..).inputs`, given a source that answers the same. With `Graph::build`
   deterministic (exo_graph's property 5), graph bytes are equal.
5. **`Inputs` invariant** (the tests' `check_inputs`): files ascend strictly by path,
   `oids` ascend strictly, the three content lists have one length, every file's content
   is in `oids` and every content is some file's, `facts[i].blob == blob_id(oids[i])`,
   and `blob_id` is injective on `oids`. `update` establishes it; `snapshot` and `build`
   need only it (so `Graph::build` cannot answer `DuplicatePath` or `DuplicateBlob`).
6. **Detection**: `detect_lang` equals the reference's on every path and content;
   `shebang_lang` reads at most 258 bytes.
7. **`summary`**: the files of all languages and `files_without_language` sum to
   `files`; the four classes and text sum to `contents`.

## Size and where to split

2,188 lines outside the tests (1,763 of code). Over one crate's size; the cut is along
the table at the top, each part depending only on those above:

| Crate | Files | Code lines | Needs |
|---|---|---|---|
| `exo_code_record` | `detect.rs`, `record.rs`, `codec.rs` | 1,050 | `exo_syntax`, `exo_graph` (fact types; `exo_facts` once that is split out) |
| `exo_code` | `index.rs`, `report.rs` | 470 | record, `exo_graph`, `exo_git` (`Oid` only) |
| `exo_code_io` | `store.rs`, `repo.rs` | 220 | both, `exo_git` |

`codec.rs` alone (530) is the first thing worth proving and could stand by itself.

## Next

- **Search over contents.** `update` already reads every new text content once; the
  text index wants the same bytes. Either `BlobSource::read` results are handed to a
  second consumer in the same pass (a `fn seen(&mut self, oid, meta, bytes)` hook next
  to `RecordCache::save`), or `exo_text` reads again from git. The first is one read
  per content. `exo_text` documents are `u64` ids chosen by the caller: `blob_id` here
  is such an id and is stable across commits, which its runs need; the collision rule
  above then has to be shared. `BlobMeta::lines` and `size` are what its line index and
  the `languages` summary need. `exo_regex` verifies candidate lines against the bytes.
- **The remaining languages**: each new scanner in `exo_syntax` needs no change here
  but a raised `RULES_VERSION`; the report's `unsupported` count for the language
  becomes zero and the comparison harness covers it by adding the name to its filter.
  This repository holds 19 such files (fixtures of the reference), enough for a first
  check of each.
- **Several refs and pruning**: a cache shared by refs is already what `CacheDir` is;
  what is missing is the sweep of records no tracked tree holds.
- **Incremental link**: with a warm cache the link is the cost. `exo_graph` would have
  to say which files' edges can change when a set of contents changes.
