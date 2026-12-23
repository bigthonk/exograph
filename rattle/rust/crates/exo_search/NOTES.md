# exo_search

The code path of the `search` tool, end to end: a query is planned into a trigram
requirement (`exo_text`), the trigram index nominates contents, each nominated content
is read (`exo_git`, through `exo_code`'s `BlobSource`) and checked line by line
(`exo_regex`, or a substring search for literals), the matching lines are tied to
symbols (`exo_code`'s facts, `exo_graph`'s reference counts), and the result is
ordered, scored and paged as the Rust reference does (`src/text/*`,
`src/mcp/tools/search.rs`).

Std only, no `unsafe`, no panic on input. Nothing here writes outside the index
directory it is given.

## Layout

| File | Lines | Holds | IO |
|---|---|---|---|
| `glob.rs` | 253 | `PathGlob`, the `path` filter (the reference's `util.rs`) | none |
| `needle.rs` | 255 | `Needle`: substring search with simple case folding | none |
| `matcher.rs` | 578 | `Matcher`: the compiled pattern, `exo_text`'s `LineMatcher`; `regex_literal`, `required_literals` | none |
| `index.rs` | 119 | `text_batch`, `memory_index`, `CodeIndex` | through `BlobSource` |
| `collect.rs` | 391 | `collect`: candidates, verification, `annotate`, `definition_line` | through `BlobSource` |
| `hits.rs` | 368 | `search`: `validate`, `order`, `page`, `hits`, `group_counts` | through `BlobSource` |
| `repo.rs` | 181 | `open_search`, `sync_text_dir`, `RepoSource` (git objects, kept in memory once read) | git objects, index files |

About 2,200 lines without tests, 2,230 lines of tests. That is twice the size the
conventions ask for. The clean cut: `glob.rs`, `needle.rs` and `matcher.rs` (1,086
lines, pure, depending only on `exo_regex` and `exo_text`) become `exo_match`; the
notes and commit-message paths of `search` will want the same matcher and glob and not
the code index. `repo.rs` belongs with whatever owns the root directory later.

## What a query does

1. `validate`: the argument rules that need no index (limit 1 to 200, path glob at most
   1,024 characters and 64 segments). Messages are the reference's, with its
   `field: ` prefix.
2. `Matcher::new`: each expression of `Pattern::expressions` compiled as the reference
   compiles it (`escape` for a literal, case-insensitive unless asked otherwise,
   multi-line on). Errors come back as `invalid_argument` on `query` with the
   reference's words; `exo_regex` reproduces the parse error text, caret line included.
3. `collect`: `plan` gives the trigram requirement, `TrigramIndex::candidates` the
   contents (or none: every text content is read). Files are narrowed by the path
   glob, contents by language; each distinct content in scope is read once and matched;
   `annotate` ties lines to the symbol defined on the line and the innermost symbol
   around it, and applies the `kind` filter; one `FileMatch` per path.
4. `order`: `exo_text::rank::rank`, each score replaced by its share of the best
   (`score_share`, four decimals), then sorted by share descending, repository, path,
   line. This is the order the reference serves, which is not the raw rank order: two
   hits whose shares round alike are in path order.
5. `page` and `hits` (qualified symbol name, `refs` and `tier` from
   `Graph::ref_count`, and when detailed the line's text and the symbol's signature),
   or `group_counts` for `group_by`.

### The literal fast path

A `literal` or `words` expression, and a regular expression that is a plain run of
characters after parsing (`regex_literal`), is searched for with `Needle` over the
whole text instead of through the VM. `Needle` compares bytes: for each character of
the literal, the UTF-8 spellings of the character and of its simple case folding
partners (`exo_regex::case_fold_partners`) when the search folds case. UTF-8 is
prefix-free, so no backtracking is needed; the scan is anchored on the rarest position
that sits at a fixed byte offset.

Any other regular expression is asked for literals one of which every match must hold
(`required_literals`: read off the case-sensitive lowering; a run in a concatenation,
all branches of an alternation, at most 8). When there are some, only lines holding
one go to the VM. `[A-Z][a-z]+Error` over this repository: 292 ms through the VM
alone, 46 ms with the pass for `Error` first.

`Matcher::with_options(pattern, false)` and `Request::literal_fast_path = false` turn
both off; every test of results runs both ways and demands the same answer.

### The text index of a commit

`text_batch(present, inputs, source)` makes one `exo_text` batch: every content
`exo_code` classed as text that the index lacks is read and added under
`exo_code::blob_id`; documents no file of the commit has are removed. `sync_text_dir`
commits it to a `TrigramDir` and merges once more than `max_runs` runs have gathered.
The directory, and those above it that are missing, are made open to their owner only
(0700), however open the umask: the index of a root is its user's alone (`docs/CONTRACT.md`,
section 1). `exo_text` makes the files in it 0600. The call that sets the mode is
under `cfg(unix)`.

**Duplicated read, to fold together later.** `exo_code::index_commit` reads every
blob to classify and parse it, and `text_batch` reads every text blob again to
tokenise it. `exo_code` has no hook for a second consumer of the bytes; with one
(`update` calling back with `(oid, class, bytes)`), the second read (about a third of
the text index's build time here) goes away. Until then the cost is bounded: only
contents the index lacks are read, so a second build of the same commit reads nothing.

## Agreement with the reference

Measured against `target/release/exograph serve` over 996 queries in 35 classes
(503 literal, 274 regex, 219 words; 780 case-insensitive; 94 with no hit, 316 with a
thousand hits or more, 18 refused; path, language and kind filters; `group_by`), on
this repository at commit `77cff9f` (732 files, 692 distinct contents). For each
query the full ordered list was compared through real pages of 200, detailed: path,
line, symbol, score, refs, tier, text, signature, commit, repository, `more`; plus the
per-path counts of every hit, group pages for `group_by`, and error code, field and
message. Queries with more than 20,000 hits were compared on per-path counts and on
sampled pages (50 queries).

**Control: the commit without the 18 files in languages `exo_code` has no symbols
for.** 996 of 996 identical: 9,171 pages, 1,667,634 hits, every field.

**The commit as it is.** 615 of 996 identical (9,216 pages, 1,677,030 hits compared).
All 381 differences have one cause: `exo_code` extracts symbols for Rust and Python
only, and the reference also does for JavaScript, TypeScript, TSX, Ruby, Java, Go, C,
C++ and C# (18 files here). Checked directly: over the 896 queries listed in full on
both sides (1,531,476 hits) no hit outside those files differs in symbol, signature,
refs, tier or text, and no line's text differs anywhere. How the one cause shows:

| Class | Queries | Example |
|---|---|---|
| A hit inside such a file has no `symbol`, `signature`, `refs`, `tier`; same lines, order and scores | 232 | `json` (literal): `src/syntax/fixtures/sample.js:34` is in `showQuote` in the reference, in no symbol here |
| A definition line in such a file is not boosted, so it ranks lower; when it was the best hit every score of the call shifts, being a share of the best | 135 | `with` (literal): the reference has `demo/viz/static/search.js:25` (`withFacet`, 0.9293) at place 92, where this crate has `src/text/trigram.rs:461` |
| `kind` filter: definitions in such files are absent | 10 | `a`, kind `class`: 79 hits against 63; the reference's `src/syntax/fixtures/Sample.java:48` (`QuoteController.Cache`) is not found |
| `group_by: kind`: those definitions are counted under no kind | 4 | `fn`: `function` 3,835 against 3,833, the empty key 1,204 against 1,206 |

Nothing to fix in this crate; the classes close when `exo_code` covers those
languages.

## Deliberate differences from the reference

- **One repository, one commit.** `search` here takes one `CodeIndex`. The
  reference searches every repository in scope and merges; `order` and `group_counts`
  already take a slice of `CodeSearch` for that, the tool layer above must do the
  rest. `as_of` and other commits: open another index.
- **No cursor.** The reference's cursor is base64url JSON carrying an offset and a
  hash of the arguments; this crate takes `Request::offset` and returns `next_offset`.
  The codec belongs with the tool layer (it needs JSON).
- **No answer size cut.** The reference cuts an answer at 256 KiB and reports
  `truncated`; a page here is whatever `limit` says.
- **Scope `code` only.** No notes, no commit messages, no diff search, no merge of
  scopes.
- **`exo_text::rank::FileMatch` has no content id**, so `Found` carries a parallel
  `blobs` list for `hits` to read lines from.
- **Contents once read are kept in memory** (`RepoSource`, 256 MiB by default,
  nothing kept past the budget). The reference relies on its git library's object
  cache (16 MiB) and a faster inflate.
- A content the index calls text that turns out not to be UTF-8 when read is skipped
  and counted (`SearchStats::skipped_not_utf8`); the reference would fail the call.
  It cannot happen while index and repository agree.

## Bugs and gaps found in sibling crates

No wrong answer was found in a sibling crate. Gaps that cost something here:

- `exo_code`: symbols for Rust and Python only (the 381 differences above).
- `exo_code`: no hook for a second reader of blob bytes (the duplicated read above).
- `exo_text::index::IndexError` has no `Display`; `RepoError` prints it with `{:?}`.
- `exo_text`: the trigram index of this commit is 15.8 MB on disk; the reference's
  FTS5 trigram table is 2.7 MB (its whole shard, symbols and edges included, 22.8 MB).
- `exo_regex`: slower than the reference's engine on counted repetition and Unicode
  classes over every line: `^.{200,}$` takes 370 ms here, 55 ms in the reference.
- `exo_git::Repo` has no `Debug`, so neither do `RepoSource` and `RepoSearch`.

## Performance

This repository at `77cff9f`, release build, one thread, Apple silicon laptop.

Index build (`open_search` on an empty directory): `exo_code` inputs 221 ms, graph
129 ms, text index 497 ms (688 contents, 19.7 MB read, 4 not text), merge 80 ms. Text
index on disk: 2 files, 15,830,397 bytes. Opening again with the index present: text
index 3 ms (nothing read), the rest as before. For scale only, since it does much
more (fetch, symbols for eleven languages): the reference's `sync` of the same commit
takes 4.0 s.

Query latency, the default call (first page of 20, concise), median of repeated
runs per query, 996 queries. The reference's figure includes its JSON-RPC round trip
over stdio; this crate is called in process.

| | median | p90 | p99 | worst |
|---|---|---|---|---|
| reference | 10.9 ms | 51.6 ms | 136.1 ms | 155.6 ms |
| exo_search, fast path | 9.0 ms | 35.7 ms | 112.3 ms | 370.5 ms |
| exo_search, VM only | 15.6 ms | 61.4 ms | 176.4 ms | 362.6 ms |
| exo_search, fast path, no content cache | 48.2 ms | 93.4 ms | 176.7 ms | 429.3 ms |
| exo_search, VM only, no content cache | 57.8 ms | 116.4 ms | 231.2 ms | 430.4 ms |

By mode, median (reference / fast path / VM only): literal 7.7 / 7.4 / 10.1 ms, words
3.8 / 5.8 / 7.8 ms, regex 17.2 / 15.5 / 29.9 ms. Totals over the 996: 19.2 s, 16.3 s,
26.5 s. The fast path is faster than the reference on 597 queries, the VM alone on 386.

Where the time goes: without the cache, inflating the nominated contents (about 3 ms
per MB through `exo_git`) is most of a query. With it, matching is; on queries with
hundreds of thousands of hits, ordering them is (43 ms for 295,000 hits). The worst
case, `^.{200,}$`, is the VM on every line with nothing to look for first.

## Public API

```
// matcher.rs, needle.rs, glob.rs
SearchError { code, field, message }          invalid(field, msg), internal(msg), Display
engine_config(case_sensitive) -> exo_regex::Config
Matcher::new(&Pattern) / with_options(&Pattern, literal_fast_path) -> Result<Matcher, SearchError>
Matcher::{terms, literal_terms, terms_matching(&str), match_text(&str) -> Option<TextMatch>}
impl exo_text::verify::LineMatcher for Matcher
regex_literal(source, case_sensitive) -> Option<String>
required_literals(source) -> Vec<String>
Needle::new(literal, case_sensitive); find(&[u8], from), is_match(&str), len, is_empty, has_line_break
PathGlob::new(pattern).matches(path); path_glob_match, path_glob_segments, segment_match, segments
PATH_GLOB_MAX_CHARS, PATH_GLOB_MAX_SEGMENTS

// index.rs
BuildStats { added, bytes, removed, not_text, failed }
text_batch(present: &[u64], &Inputs, &mut impl BlobSource) -> (Batch, BuildStats)
memory_index(&Inputs, &mut impl BlobSource) -> Result<(TrigramIndex<MemSource>, BuildStats), IndexError>
CodeIndex<S: Source> { repo, commit, inputs, graph: Option<Graph>, text: TrigramIndex<S> }

// collect.rs
CodeQuery { pattern, path, langs, kinds }
SearchStats { fallback, candidates, verified, verified_bytes, skipped_not_utf8, matched_files, matched_lines }
Found { search: CodeSearch, blobs, commit, stats }
collect(&mut CodeIndex<S>, &mut impl BlobSource, &CodeQuery, &Matcher) -> Result<Found, SearchError>
annotate(found, symbols, text, kinds, &Matcher) -> (Vec<FileLine>, Vec<SymSpan>)
definition_line(&SymSpan, lines) -> u32

// hits.rs
Request { query, group_by, limit, offset, detailed, literal_fast_path }   Request::new(pattern)
SearchResult { hits, groups, more, next_offset, total, stats }
Hit { repo, path, commit, line, symbol, score, refs, tier, text, signature }
search(&mut CodeIndex<S>, &mut impl BlobSource, &Request) -> Result<SearchResult, SearchError>
validate, order, page, hits, group_counts, score_share; DEFAULT_LIMIT = 20, MAX_LIMIT = 200

// repo.rs
RepoSource::new(repo, cache_budget); cached_bytes, clear_cache; impl BlobSource; DEFAULT_CACHE_BYTES
open_repo(path, rev) -> (RepoSource, Oid); commit_inputs(&mut RepoSource, &Oid)
sync_text_dir(dir, &Inputs, &mut impl BlobSource, max_runs) -> (TrigramDir, BuildStats)
open_search(path, rev, repo_id, text_dir) -> RepoSearch { source, index, built }
RepoError { Git, Io, Index }
```

## Tests

34, all `#[test]` in the crate (`cargo test -p exo_search`, about 20 s in a debug
build).

- `tests_owed.rs` (4): the reference tests `exo_text` could not carry without a regex
  engine: a planned requirement never rejects a matching line; noise is planned
  without panic and without a wrong requirement; characters the engine equates share
  a fold key; no case pair reaches outside the checked set (`case_fold_partners` in
  place of `\p{Changes_When_Casemapped}`).
- `tests_matcher.rs` (13): the reference's `verify.rs` tests; compile errors per mode
  with exact messages; the whole-text pass, the needle and the required-literal pass
  each against the line-by-line definition; hostile input.
- `tests_fixture.rs` (13): **the index equals brute force through the full path**
  (the reference's corpus and 300 queries; `collect` and paged `search`, fast path and
  VM, against a scan with the regex engine alone); unsearchable contents; the index
  following a commit equals a fresh one byte for byte; unreadable contents; the code
  fixture (definition first, refs and tier, detailed text); filters and refusals;
  groups; the served order and pages; `annotate`; the index directory across commits.
- `tests/repo.rs` (1), cargo only, an integration test outside `src/` that Rattle never
  reads: this repository's `HEAD`, found from `CARGO_MANIFEST_DIR`,
  against a scan of every text file with the standard library; skips when there is no
  `.git` or an object is missing.
- `glob.rs` (3): the reference's `PathGlob` tests.

## std APIs and Rattle

Everything used was found in Rattle's library (`library/{core,alloc,std}` and
`library/third_party/rust`, searched in the `.rt` files): `Vec`, `String`, `BTreeMap`
(`get`, `get_mut`, `insert`, `contains_key`, `clear`), `BTreeSet`, slices (`get`,
`first`, `last_mut`, `binary_search`, `sort_unstable`, `sort_by`, `dedup`, `contains`,
`from_ref`), `str` (`get`, `rfind`, `as_bytes`, `chars`, `from_utf8`), `char::encode_utf8`,
`core::mem::{take, swap}`, `checked_add`, `saturating_add`, `u32::try_from`,
`f64::{round, is_finite, total_cmp}`, `core::fmt::Display`, `std::path::Path`,
`std::fs::create_dir_all`. Nothing is missing. Tests also use `std::env::temp_dir`,
`std::fs::{canonicalize, remove_dir_all, write}` and closures, which stay in tests.

Style: `for` loops and plain `match`; no trait objects, no interior mutability, no
match guards. The one recursion, `required_in`, stops 32 levels down.

## Properties worth proving first

1. `Needle::find` on a literal equals the first match of `escape(literal)` under the
   same case flag (tested on random input; it is what makes the fast path invisible).
2. `required_literals` is necessary: a line the expression matches holds one of them.
3. `whole_pass` and `required_pass` give exactly `line_pass`'s lines.
4. `page`: no index out of range for any `offset` and `limit`, and consecutive pages
   join into the whole list.
5. `order` is a total order (ties broken by repository, path, line), so paging is
   stable.

## Not done, for the `search` tool

- Notes search and commit-message search (scopes `notes` and `history`), diff search,
  and merging scopes into one ranked list.
- Several repositories in one call; `as_of`.
- The cursor codec and the 256 KiB answer cut.
- JSON in and out (the argument parser and the hit serialiser).
- Folding the text index's read into `exo_code`'s (see above).
