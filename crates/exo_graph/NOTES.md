# exo_graph

The code graph of one snapshot and its linker, as flat arrays. Replaces the `sym`, `ref`,
`dep`, `tree` and `edge` tables of the Rust reference (`docs/contract/shard-v1.sql`), its
link step (`src/syntax/link.rs`) and the queries behind the `symbol` and `map` tools
(`src/syntax/query.rs`). No database, no file IO, no other workspace crate.

## Done

- `facts.rs`: the input records, one per row of the reference, and the check that puts
  an input in order.
  `ApiFact` (2026-12-19) carries an `api` row (`local_id`, `kind`, `role`, `name`,
  `method`, `source`, `sym`, `line`) in `BlobFacts.apis`; the linker does not read it.
- `linker.rs`, `imports.rs`, `world.rs`, `text.rs`: `link.rs` ported whole, all eight
  language families, as a pure function from (snapshot, facts) to edges.
- `csr.rs`: the graph. Dense ids, one string table, edges in compressed sparse rows both
  ways, built by sorting.
- `queries.rs`: `find`, `counterparts`, `edges_at`, `walk` (references, callers,
  callees), `ref_count`, `outline`, `symbols_in_span`, `enclosing_symbol`, `top_modules`,
  `in_dir` and `normal_name` of `query.rs`, plus neighbours within N hops and the file
  and directory rows.
- `codec.rs`: a graph as bytes and back, every count, offset and id checked.
- 61 tests; `cargo test -p exo_graph` (debug and release) and
  `cargo clippy -p exo_graph --all-targets` clean.

### How it was checked against the reference

`src/fixtures.rs` holds the `sym`, `ref` and `dep` rows the reference's extractor wrote
for the files of its own tests, and the `edge` rows its linker made of them. They were
written out by a scratch copy of the reference with a dump added to its test helper
`shard` (`src/syntax/link.rs`); nothing in the repository was changed. The linker here
must give **exactly** those edges, not only the ones the reference's tests assert:

- all 15 tests of `link.rs` that link a tree (every language family, fuzzy cap, same
  file and same directory, one content at two paths, relink with other ids, imports that
  lead nowhere, empty trees);
- the files of `query.rs`'s tests, with its expectations for definitions, references,
  callers, callees, cycles, the wide hop, outline, span, enclosing symbol and
  `top_modules` ported line for line;
- two cases of `tests/tool_symbol.rs`: the C call tree through a header prototype, and
  two calls on one line.

Once, by hand and not kept as a test: the same dump for 418 files of this repository
(175 Rust, 84 Python, JavaScript, TypeScript, C#, Ruby, manifests; 10,986 symbols,
139,602 references). The linker gave the reference's 72,031 edges, each one equal, in
57 ms (release); building the graph took 117 ms, and its bytes are 6.9 MB.

## Not done

- Not compiled by Rattle (no builder yet); no contracts, `specs/` and `proofs/` are empty.
- **Cross-repository edges** are not derived here: they are per catalog, not per
  snapshot. `exo_code::derive_xedges` derives them from `BlobFacts` (deps, `apis`,
  references) of every repository's default head; the graph is not involved.
- `map`'s `languages`, `manifests`, `routes` and `entry_points` are answered by
  exo_tools from `BlobFacts` and the blobs, not from the graph.
- `SymbolQuery.path` (a `PathGlob`, from `src/util.rs`): `definitions` takes no path.
  The caller filters the answer by path and should ask without a limit when it does.
- The `text` of a detailed edge (the source line): the caller has the bytes.
- `tree.mode` is not in the snapshot; nothing here reads it.

## The linking rules (from `link.rs`)

Only `call`, `import` and `type` references are linked. A reference only ever means a
definition of the same **language family** (`javascript`/`typescript`/`tsx`; `c`/`cpp`;
each other language alone; a file with no known language links nothing).

**Kinds.** A `type` reference means a class, struct, enum, interface, trait or type. A
call written `name!` means a macro. Any other call means a function, class, struct,
macro or type; a method only when the name is qualified or the language calls its own
methods without a receiver (Java, C#, C and C++, Ruby); a constant only when qualified.
Variables, fields, modules, enums, interfaces and traits are never called.

**Name.** `a::b.c->d?.e` is split at `.`, `:`, `>`, `-`, `?` into parts; the last is the
name, the rest the qualifier.

**Labels.** One candidate keeps the label of the rule that found it. Several are
`fuzzy` (tier 4), the first 8 (`FUZZY_CAP`) in path and file order. One edge per
(reference, definition); the stronger label wins.

**An import reference itself** points at what its file's imports recorded for it (below),
labelled `import` (tier 2), or at nothing.

**A call or type reference** tries, in order, and stops at the first that finds any:

1. *Through an import of its file* (`import`, tier 2), unless the qualifier is exactly
   `self` or `this`. Unqualified: the first import that binds the name; else the files
   brought in whole (globs). Qualified: the import that binds the dotted qualifier, else
   its first part; a module binding gives the name in those files, an item binding gives
   the name there with the qualified-name tail `item.name`; in Rust with no binding, the
   path is read as written (`crate::a::b`, `self::`, `super::`, a child module, another
   crate of the tree); otherwise the globs, with the tail `owner.name`. Candidates are
   then filtered by kind as a *qualified* name.
2. If the first part of the name is bound by an import that leads **outside the tree**:
   no edge at all.
3. A call that is `self.x`/`this.x`, or unqualified in a language with an implicit
   receiver, and not `.x`: the definition whose qualified name is `owner.x`, where owner
   is the enclosing symbol's qualified name, then one, two, three parts up; in the same
   file first, else in any file of the family (`unique-name`, tier 3).
4. `self.x` not found there, or `.x` (a call on an expression): a method named `x`,
   narrowed as below. Not for type references.
5. Qualified `owner.x`: definitions whose qualified name ends with `owner.x`, narrowed.
   Failing that, for calls only: `Owner.new` is the class or struct `Owner`; a receiver
   that starts lowercase or with `_`, with no `::` in the name, means a method `x`;
   anything else (`Math.round`, `a::b`) is not in the tree.
6. Unqualified: definitions named `x`, of a kind an unqualified name can mean, narrowed.

**Narrowing** among candidates of one name: those in the reference's own file; else, if
there is at most one in the tree, that one; else those in the same directory; else all.
The first of these that is not empty is labelled as above.

**Following.** A name not defined in the files an import leads to is looked for through
those files' own imports of that name and their globs (re-exports, transitive includes),
three files on (`FOLLOW_DEPTH`), reading the imports of at most 64 files.

**Imports per language** (what a binding or a glob is):

- Rust `use`: `crate` is the crate's `src` (the nearest `Cargo.toml` upward, else the
  outermost `src` on the path); `self` is where the file's child modules live; `super`
  goes up; a first part that is a child module, or the name of a package a `Cargo.toml`
  of the tree provides (`-` as `_`). The path descends through `x.rs` or `x/mod.rs`.
  What is left decides: nothing, a module (the import points at its `mod` declaration in
  the parent); `*`, a glob; one or two parts, an item. Unresolved: the local name and
  the first part are external.
- Python: relative imports from the dots; absolute ones from the file's directory
  outwards, then `src`. `a.b` as a module (`a/b.py`, `a/b/__init__.py`) binds `a.b` and
  `b`; else `from a import c` binds an item; `*` is a glob. Unresolved: external.
- JavaScript/TypeScript: `specifier#item as alias`. Relative specifiers, with the
  extensions `.ts .tsx .d.ts .mts .cts .js .jsx .mjs .cjs`, `.js` written for `.ts`, and
  `index` files; or the longest package name a `package.json` of the tree provides.
  `#*`/`#default` with a local name bind a module; `#*` without one is a glob
  (`export * from`); else an item. Unresolved: external.
- Go: the longest module a `go.mod` of the tree provides, else the longest tail of the
  import path, two parts or more, that is a directory with Go files. Binds the package
  clause's name (or the alias) as a module and points at the package clause; `.` is a
  glob; `_` nothing. Unresolved: external.
- Java: `a.b.C` is any file whose path ends with `a/b/C.java`; `import static a.b.C.m`
  the member in such a file; `a.b.*` every Java file of a directory ending with `a/b`.
  Unresolved: external.
- C/C++ `#include`: the path from the file's directory, else up to four files whose path
  ends with it. Always a glob.
- C#: `using N` is every file that declares namespace `N` (a glob, or a module under an
  alias); `using A = N.T` / `using static N.T` an item. Files that declare the same
  namespace see each other without a `using`.
- Ruby `require`: relative when it starts with `.`; else `lib/x.rb`, `x.rb`, else up to
  four files whose path ends with it. Always a glob.

## The graph layout (`csr.rs`)

Three id spaces, each dense `u32`: **files** in path order; **symbols** file by file in
`local_id` order (symbol `l` of file `f` is node `file_sym[f] + l`; one content at two
paths is two runs); **sites** (references as written, of every kind) file by file in
`local_id` order. `NONE` (`u32::MAX`) is "no value".

- Strings: `str_off` (n + 1 offsets) into `str_text`; each string once, in byte order,
  so comparing ids compares strings and lookup is a bisection.
- `files[f]`: path, lang, blob. `file_sym`, `file_site`: f + 1 offsets each.
- `syms[n]`: file, parent node, kind, name, qname, signature, lines, bytes, doc span.
- `sites[s]`: file, local_id, kind, name, enclosing node, line, bytes.
- Forward rows: `fwd_off` (sites + 1), `fwd_dst` (symbols, ascending in a row, at most 8
  per site), `fwd_res` (tier 2, 3 or 4 per edge). In the order of the reference's
  primary key.
- Derived by `finish`, by counting or sorting: reverse rows `rev_off`/`rev_src`
  (definition to the sites that resolved to it); `enc_off`/`enc_site` (symbol to the
  sites inside it, the reference's `ref_enclosing` index); `by_name` (symbols by name id
  then node); `dep_off`/`dep_dst` and `use_off`/`use_src` (file to file, each pair of
  different files once, both ways); `file_dir`/`dir_file` (directories numbered in name
  order).

Everything is a function of the facts: files are sorted by path, facts by `local_id`,
strings by bytes, edges by key. Content ids are stored and never ordered by.

## Public API

```
// facts
pub type BlobId = u64;
pub struct SymFact  { local_id, parent, kind, name, qname, start_line, end_line,
                      start_byte, end_byte, signature, doc_start, doc_end }   // a sym row
pub struct RefFact  { local_id, kind, name, enclosing, line, start_byte, end_byte }  // ref
pub struct DepFact  { local_id, ecosystem, role, package, version, scope, line }     // dep
pub struct BlobFacts { blob, syms, refs, deps }
pub struct TreeEntry { path, blob, lang: Option<String> }
pub struct Snapshot { entries: Vec<TreeEntry> }
pub enum InputError { DuplicatePath(String), DuplicateBlob(BlobId),
                      DuplicateLocalId(BlobId), TooLarge, Reserved(BlobId) }

// linker
pub const FUZZY_CAP: usize = 8;
pub enum Resolver { Import, UniqueName, Fuzzy }      // label(), tier(), from_tier(u8)
pub struct Edge { src_file, src_ref, dst_file, dst_sym, resolver }   // an edge row
pub fn link(&Snapshot, &[BlobFacts]) -> Result<Vec<Edge>, InputError>

// csr
pub const NONE: u32 = u32::MAX;
pub struct FileRec / SymRec / SiteRec                 // Copy records, public fields
pub struct Graph;                                     // Clone, Debug, PartialEq, Eq
  Graph::build(&Snapshot, &[BlobFacts]) -> Result<Graph, InputError>
  file_count / symbol_count / site_count / edge_count / string_count -> u32
  string(id) -> &str      string_opt(id) -> Option<&str>     string_id(&str) -> Option<u32>
  file(f) / symbol(n) / site(s) -> Option<&Rec>      path(f) -> &str
  file_by_path(&str) -> Option<u32>
  file_symbols(f) / file_sites(f) -> (u32, u32)      symbol_local_id(n) -> Option<u32>
  site_edges(s) -> (&[u32], &[u8])    sites_to(n) / sites_in(n) -> &[u32]
  resolver(site, symbol) -> Option<Resolver>

// queries (methods of Graph)
pub const MAX_DEPTH = 5; MIN_FAN_OUT = 64; MAX_FRONTIER = 1024; MAX_COUNTERPARTS = 16;
  definitions(name, kinds: &[&str], limit) -> Option<Vec<u32>>   // None: empty name
  counterparts(symbol) -> Vec<u32>
  walk(start, Direction, calls_only, depth, limit) -> Vec<WalkEdge>
  references(start, limit) / callers(start, depth, limit) / callees(start, depth, limit)
  ref_count(symbol) -> (u64, Option<u8>)
  outline(file, limit) -> Vec<u32>
  symbols_in_span(file, first, last, limit) -> Option<Vec<u32>>   // None: bad lines
  enclosing_symbol(file, line) -> Option<u32>
  neighbours(symbol, hops, cap) -> Vec<Neighbour>
  file_dependencies(file, limit) / file_dependents(file, limit) -> &[u32]
  top_files(dir: Option<&str>, limit) -> Vec<FileDegree>
  dir_count() / dir_of_file(f) / dir_name(d) / dir_dependencies(limit) -> Vec<DirEdge>
pub struct WalkEdge { site, from: Option<u32>, to, resolver, depth }
pub fn normal_name(&str) -> String        pub fn in_dir(path, dir: Option<&str>) -> bool

// codec
pub const FORMAT_VERSION: u32 = 1;
pub fn encode(&Graph) -> Vec<u8>
pub fn decode(&[u8]) -> Result<Graph, DecodeError>
pub enum DecodeError { Length, Magic, Version, Checksum, Strings, Files, Symbols, Sites, Edges }
```

Bounds of the queries: every one takes a limit or a cap and marks reached symbols in a
bit set, so a cycle ends it. `walk` reads at most `max(limit, 64)` edges per node, starts
from at most 1,024 symbols, goes at most 5 hops and stops after the hop that fills
`limit`. `edges_at` (inward) and `definitions` sort one file's run at a time, so a short
answer from a long row costs its first files only; outward it sorts the edges of one
symbol's own references. `neighbours` stops at `cap` results; its work is bounded by the
rows it reads, each symbol's once. `top_files` and `dir_dependencies` sort all files
with dependents, or all file pairs, on each call.

## The bytes (`codec.rs`)

Little-endian: `"EXOGRAPH"`, version, six counts, then string offsets, text, files, the
two per-file offset arrays, symbols (12 words), sites (8 words), edge offsets, targets,
tiers, and an FNV-1a 64 checksum of everything before it. `decode` checks the length
against the counts before it allocates, then the checksum, then: offsets start at 0,
ascend and end at their total; text is UTF-8 and cut at characters; strings ascend
strictly; paths ascend; every string id, parent, enclosing symbol and edge target is in
range and in its own file's run; `local_id`s of a file's sites ascend; targets of a site
ascend strictly; tiers are 2, 3 or 4.

## Differences from the Rust reference

- **Input checks.** Two entries with one path, two facts for one content, or two rows
  with one `local_id` are `InputError`s; the reference's keys make them impossible.
  Symbols after a gap in `local_id` are dropped, as its loader drops them.
- **Language per path.** `lang` is on the tree entry (the task's shape), on the blob in
  the reference. One content at two paths could be given two languages here.
- **The graph stores only the primary arrays in bytes** and derives the reverse rows,
  the per-symbol rows, the name index and the file rows on decoding. They are in memory
  in both directions as asked; in bytes they would be a second copy that validation
  would have to prove equal to the first. Deriving costs one counting pass and three
  sorts.
- **Every reference is a site**, linked or not (`route` and `client_url` too), as in the
  `ref` table; references of a file with no symbols too.
- `u32::MAX` is "none": a `doc_start` or `doc_end` of `u32::MAX` is refused
  (`InputError::Reserved`); a `parent` or `enclosing` that is not a symbol of the file
  becomes none, which is how the reference's joins treat it.
- Queries return node ids, not contract types; errors the reference raises
  (`invalid_argument`, `not_found`) are `None` here (`definitions`, `symbols_in_span`,
  `file_by_path`) for the caller to word.
- `walk` takes the start symbols instead of a name and a path glob: `definitions` plus
  the caller's path filter give them. Start symbols given twice are walked once.
- **Ties in a walk.** The reference orders by depth, path, line, byte, target path,
  target line, target name, and leaves the rest to the order the frontier was read in.
  Here the last keys are the site and the target node, so the order is total and does
  not depend on the frontier. The SQL `ORDER BY st.path, r.line, r.start_byte` of
  inward edges likewise gets the site id as its last key.
- `enclosing_symbol` uses a saturating `end_line - start_line`; the reference would
  overflow on a symbol that ends before it starts.
- The imports of every file are built up front (the reference builds them on first
  use, in a `RefCell`); a file's imports depend on paths and names only, so the result
  is the same.
- `find`'s `seen` set, the external names and the edge map are sorted vectors, not
  `BTreeSet`/`BTreeMap`/`HashMap`; lookups by path, directory, file name, name and tail
  are bisections over sorted keys.
- No `CREATE INDEX`: `enc_off` is the `ref_enclosing` index, `rev_off` is `edge_dst`.

## std APIs avoided here

Rattle's library has every method below (corrected 2026-12-19, checked with `grep -R`;
The earlier search missed them because most of `library/{core,alloc,std}/src` is symbolic links into `library/third_party/*/` (a plain `grep -r` skips those; see CONVENTIONS.md).). They are avoided by choice, and the hand-written code stays:

- `str::split`, `rsplit`, `chars`, `char_indices` (`library/core/src/str/split.rt:31`,
  `str/parts.rt:21`, `str/chars.rt:27`): the linker
  works on `&[u8]` with its own `split_all`, `split_parts`, `split_colons`,
  `rfind_byte`, `find_seq`; no `str` is ever sliced by index, only `str::get(a..b)`.
- `slice::to_vec` (`library/std/src/slice.rt:28`): `text::owned` copies with
  `extend_from_slice`.
- `str::trim` exists, but whether it removes Rust's `White_Space` set is unchecked
  (see `exo_hash`), and here names are bytes: `text::trim` matches the UTF-8 encodings
  of that set itself, and a test compares it with `str::trim`.
- `str::starts_with(|c: char| ..)` (a closure is a `Pattern`,
  `library/core/src/str/pattern.rt:231`): `text::first_char` decodes the first character and
  calls `char::from_u32` and `char::is_lowercase` (both found; that `is_lowercase` is
  Unicode `Lowercase` as in Rust is **not checked**, and decides rule 5 for a receiver
  whose first letter is not ASCII).
- `HashMap`, `BTreeMap`, `BTreeSet`, `Rc`, `RefCell` (the reference's `World`): not used.
- `slice::partition_point`, `binary_search_by`, `sort_by`, `iter().max_by_key`,
  `find_map`, `position`, `take_while`, `filter`, closures of any kind: written as
  loops. No closure is left in non-test code.
- `format!`, `String::replace`, `trim_matches`, `rsplit_once`, `split_once`,
  `strip_suffix`: byte loops (`concat`, `child`, `join_parts`, `ends_with_dotted`).
- `<[T]>::chunks`, `copy_from_slice`, `u32::from_le_bytes` on a slice: the reader fills
  a `[u8; 4]` by index.

Used and found: `Vec::{new, with_capacity, push, pop, len, is_empty, clear, truncate,
insert, dedup, extend_from_slice, get, clone, last, first, as_slice}`,
`slice::{sort_unstable, get(range), starts_with, ends_with, split_first, split_last,
first, last}`, `str::{as_bytes, len, get(range), ends_with(char)}`,
`core::str::from_utf8`, `String::{new, from(&str), push_str, as_str, as_bytes, len}`,
`u32/u64::{to_le_bytes, from_le_bytes, checked_add, checked_mul, checked_sub,
saturating_add, saturating_sub, wrapping_mul}`, `char::{from_u32, is_lowercase}`,
`Option::{is_some, is_none}`, `matches!`.

Relied on and **not verified** in Rattle: `sort_unstable` and `<` on tuples that hold
`&[u8]`, `&str` or `[u32; N]`; `for (a, b) in CONST_ARRAY`; `let [a, b, ..] = array`;
`#![allow(clippy::..)]` (as `exo_access` has); the tests, which use iterator chains,
`format!`, `windows`, `Box::leak` and closures freely.

## Properties worth proving first

1. **No panic, total.** Every public function, on any input. The invariants that carry
   it are the graph's own (below); `decode` establishes them from bytes and `finish`
   preserves them. Loops are bounded by a slice length or a constant (`FOLLOW_DEPTH`,
   `FOLLOW_FILES`, `MAX_DEPTH`, four owner levels).
2. **The graph invariant** (the test helper `check` is its executable form): offsets
   arrays start at 0, ascend and end at their targets' length; every id in a record is
   below its count or `NONE`; a symbol's and a site's `file` is the file whose run holds
   it; strings ascend strictly; paths ascend strictly; a site's targets ascend strictly.
   `build` returns a graph that satisfies it; `decode` returns one or an error.
3. **Forward and reverse are transposes.** `site ∈ sites_to(d) ⇔ d ∈ site_edges(site)`,
   each pair once; likewise `enc` against `sites[s].enclosing`, and `dep` against `use`.
   This is a property of `offsets`/`rows_of` (a counting sort is a permutation), proved
   once and used three times.
4. **Round trip.** `decode(encode(g)) ≡ Ok g` for a graph with the invariant, and
   `decode b ≡ Ok g → encode g ≡ b` (the encoding is canonical: nothing derived is
   stored, so there is nothing to disagree).
5. **Determinism.** `normalise` is invariant under permutation of the snapshot's
   entries, of the facts and of each list in them; `link_normal` and `assemble` are
   functions of the `Normal`. Hence `build (permute x) ≡ build x`.
6. **Walks end and are bounded.** `walk` returns at most `limit` edges, visits a symbol
   at most once (the bit set only grows), and makes at most `MAX_DEPTH` hops;
   `neighbours` returns at most `cap` symbols, each once, none the start.
7. **Linker shape.** Every edge's source is a `call`, `import` or `type` reference of
   the snapshot and its target a symbol of a file of the same family (import edges
   aside: a Go import points at a package clause, always Go); at most `FUZZY_CAP` edges
   per reference; more than one edge from a reference implies all are `Fuzzy`; edges are
   strictly ascending by key.
8. Later, against a spec in `specs/`: the resolution rules above as a relation, and
   `link` as a function that computes it.

## Size and where to split

4,730 lines before the test modules (rustfmt's layout, comments included), 3,668 of
tests and fixtures. That is over the size of one crate. The modules are written so that
each can be one, with these dependencies and nothing shared but what is named:

| Crate | Modules | Lines | Needs |
|---|---|---|---|
| `exo_facts` | `facts.rs` | 299 | nothing |
| `exo_link` | `linker.rs`, `imports.rs`, `world.rs`, `text.rs` | 2,275 | `exo_facts` (`Normal`) |
| `exo_graph` | `csr.rs` | 717 | `exo_facts`, `exo_link` (`Edge`, `Resolver`) |
| `exo_graph_query` | `queries.rs` | 957 | `exo_graph`; `text::trim` and three byte helpers |
| `exo_graph_codec` | `codec.rs` | 444 | `exo_graph` (`Primary`, `finish`) |

`exo_link` is itself two halves if it must be smaller: `imports.rs` (the per-language
rules, 822 lines) reads `World` and `text` and is read by `linker.rs` through
`build_imports` and `rust_path` only. For the split, `Normal`, `Primary`, `finish`, and
the fields of `Graph` that `queries.rs` and `codec.rs` read become `pub`.
`exo_syntax` should depend on `exo_facts` alone for its output types.
