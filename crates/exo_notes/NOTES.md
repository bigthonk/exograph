# exo_notes

The read side of an Exograph memory: the index of the vaults and the queries over it,
without SQLite. A port of the reference's `src/vault/index.rs` and `src/vault/query.rs`
(with what they use of `mod.rs`, `util.rs` and the `read`/`links`/`status` tools) in
Rattle's Rust dialect. Drift of anchors needs git, so the check itself is not here:
anchors are indexed and served as written, and `drift.rs` holds the note side of the
check (states, the anchor's parts as a `Target`, the byte comparisons, grouping links by
a state the caller computed). `exo_tools::drift` does the check over the repositories.

## What the crate is

1. **An index that is a function.** `build(config, vaults)` takes, per vault, the notes
   `(path, bytes)`, the write log and the author records, in any order, and gives one
   `Index`: flat arrays sorted by key, dense ids, one string table. `World` is the same
   function kept warm: change a note and only that note is parsed again and only its
   vault is linked again; the result is byte for byte the index built anew.
2. **One gate.** Every query takes a `Gate`, made from the caller's read reach
   (`exo_access::Reach`), and nothing else. Rows leave the crate only through the
   gate's views, and only for vaults the one decision function admits.
3. **The queries**, with the reference's order, limits, messages and paging.

## Modules, and how they would split into crates

| Group | Modules | Holds | Depends on | IO |
|---|---|---|---|---|
| rows | `strings`, `rows` | `Strings`, the loose rows (`Tables`), the sealed rows (`Index`), every rule of them (`Index::seal`) | exo_access (vault ids), exo_vault, exo_write (enums) | none |
| build | `resolve`, `build` | `Resolver`, `line_author`, `possible_writes`, the vault pass (`link_vault`), `World`, `build` | rows | none |
| codec | `codec` | `encode`, `decode` | rows, exo_text (`fnv1a`) | none |
| gate | `gate` | `Snapshot`, `Gate`, `VVault`, `VNote`, `VWrite`, `NoteLoc`, `decide` | rows, text | none |
| queries | `error`, `out`, `names`, `lines`, `read`, `links`, `citing`, `readset`, `glob`, `drift` | the answers | gate only | none |
| text | `text`, `search` | tokens, bm25, `WordIndex`, `Matcher`, note search | gate, exo_text | none |
| edge | `load` | `load_root`, `vaults_on_disk` | build, exo_write | all of it |

Each group uses only the groups above it. The query modules name neither `Index` nor
`Snapshot` nor `World` (a test reads their sources and says so); they import row types
from `rows` only to read the fields of rows a view handed them.

## The tables

The reference's catalog has eight vault tables. Here each is an array of fixed-width
rows whose text columns are ids into one string table. The string table is sorted by
bytes, so comparing two ids compares the strings, and a prefix of strings is a range of
ids. `NONE` (`u32::MAX`) is SQL's NULL. Ids are positions: a note's id is its place in
`notes` (the reference's `note.id` minus one).

| Reference table | Here | Sorted by | Holds | Derived from | Read by |
|---|---|---|---|---|---|
| `note` | `notes: Vec<NoteRow>` | (vault, path) | one row per Markdown file under a vault, outside dot-directories and at most 8 MiB: title, type, layer, frontmatter author, SHA-256, line count; plus `front`, the lines of frontmatter | `exo_vault::parse::parse_text` of each file | every query (`names`, `read`, `links`, `search`, counts) |
| `note_text` (FTS5) | `text::WordIndex`, optional, beside the index | key = token | which notes hold which token of title and body | `text::tokens` of title and of the lines after the frontmatter | `search` in `words` mode, as a narrowing only |
| `author` | `authors: Vec<AuthorRow>` | (vault, id, shadow) | per vault: every valid author record, and the implicit author of every legacy name its lines and frontmatter use | records as `exo_write::authors::read_records` gives them; `line_author` per observation line; frontmatter `author` | `read` at detailed, `search` (filter, `by`, groups), `links` (`by`, groups), `observations` |
| `write` | `writes: Vec<WriteRow>` | (vault, id) | one row per `note_append` call that landed | the vault's write log: an entry counts when its note is a derived note that holds one of its lines, the checksum chain does not rule it out (`possible_writes`), its author has a record, and its id is new | `links` (evidence), `read` (`write_id`), `readset` |
| `write_read` | `reads: Vec<ReadRow>` | (write, ord, note_vault) | the read-set of each write: code anchors, commits, notes with the checksum served, tools with their call counts | the entry's `served`, in order from 0; and the read lines of other vaults' logs, at `2^32 + at` | `links` (evidence, both ways), `readset` |
| `obs` | `obs: Vec<ObsRow>` | (note, line) | one row per observation line of a derived note: line id, category, provenance, author, stamp date, observation date, validity, write | the parsed note; `valid_from` = `@effective` start else the observation date; `valid_to` = `@effective` end else the earliest start of a line that supersedes it; `write` = the first write whose logged line this is and that no earlier write claimed | `read`, `search`, `links`, `citing`, `observations`, `supersession_chain`, counts |
| `rel` | `rels: Vec<RelRow>` | (note, line, ord) | every pointer from a note to a note: relation lines, `src:` citations, mentions, and the review pointers `endorses`, `supersedes`, `contradicts` | the parsed note's pointers, resolved within the vault by `Resolver` (path, path + `.md`, title, file stem; sources preferred for `src`; for `[[T#^id]]` the first candidate that holds the line) | `read` (sources, pointers, superseded), `links` (relation), `supersession_chain` |
| `link` | `links: Vec<LinkRow>` | (note, line, ord) | every `code://` anchor: repository, path, fragment, commit | the parsed note's anchors | `read` (anchors), `links` (anchor), `citing`, `readset::anchors`, counts |

Columns the reference does not store, added so that a query never parses a note again:
`note.front`; `obs.unsourced`, `obs.has_evidence`; `rel.line_found` (whether a
`[[T#^id]]` pointer found its line when the index was built); `link.raw` (the anchor as
written), `link.repo_known`, and `link.commit` as the digits written (the reference
stores bytes, padding an odd number of digits with a zero). Left out: `link.repo_id`,
`drift`, `basis`, `drift_head` (git). Besides the tables: per vault the counts
`rejected_authors`, `ignored_writes`, `unreadable`, `skipped`, and the list of notes
over the size limit (so that `read` can say why such a note is not served).

Derived at `seal`, not stored: the first row of each owner (`notes` of a vault, `obs` of
a note, and so on), and four orders: relations by target note, observations by write,
read-set rows by (kind, target), anchors by repository.

**Author shadows.** The reference's `author` table has one row per (vault, id) and
keeps the first author it met with an id (records first). A line's own author is
computed again from the file at query time, and can be another author with the same id
(a record keyed under an id its fields do not give; the loader never lets one through,
but the input type can hold it). Here such an author is a row of its own with
`shadow > 0`, after the row it shares the id with. `obs.author` is the line's own
author. The reference's table is the rows with `shadow == 0`; `links` and its groups
use that row (they join by id in the reference), `read` and `search` use the line's own.

## The codec

`codec.rs` gives the layout. One header with the eleven counts and two FNV-1a
checksums, the string ends, the text, then the nine row arrays. `decode` checks, in
order: length at least a header, magic, version, the header's checksum, that the
length is exactly what the counts give (before any allocation, so no allocation
exceeds the input), the body's checksum, flags 0 or 1, the string table's rules, and
then every rule of `Index::seal`: sort orders, every id in range, every string used
(so one index has one file: `encode(decode(b)) == b`), enum codes, the layer of a note
against its path, observations only in derived notes and on lines the note has, and
that the author and write of an observation and the target of a relation are **of the
same vault**. The last is what lets the gate hand out rows of a visible note without
looking at each pointer; the gate checks it again anyway.

## The gate

`gate::decide(reach, vault)` is `reach.can_read(VaultId::parse(vault))`. A private unit
type `Pass` can be made only by `Gate::admit` (by name) and `Gate::admit_at` (the same
decision, cached per vault of the index when the gate is made). Every view (`VVault`,
`VNote`, `VWrite`) and every `NoteLoc` holds a `Pass` in a private field, so none can be
built outside `gate.rs`, and inside it only from a pass. A read-set row names a note by
text; `Gate::served` turns it into a `NoteLoc` only for a vault `decide` admits.

What is left to trust: `Gate::str`, `opt` and `find` are `pub(crate)` and read the
shared string table by id. A query takes ids only from rows of views; nothing in the
types stops one from inventing an id. The non-interference test is what covers that.

**The property to prove first** (tested in `tests/visibility.rs`):

> Let `W` be the input (vaults with notes, logs and records) and `R` a read reach.
> Let `W|R` be `W` without the vaults `v` for which `decide(R, v)` is false. For every
> query `q` of this crate and all its arguments,
> `q(Gate(Snapshot(build(W)), R)) == q(Gate(Snapshot(build(W|R)), R))`,
> where answers are compared as values (results and errors, with their texts).

Corollary, also tested directly: no `NoteLoc` in an answer names a vault outside `R`.
The proof goes in three steps: (a) `build` of a vault's own rows (`note`, `obs`, `rel`,
`link`, `author`, `write`, and the `write_read` rows from its own log) depends on that
vault's input only, up to the offset of note ids (`a_vault_is_indexed_by_itself`);
(b) the read-line rows of a write are keyed by the holder vault, so the rows of visible
holders do not depend on hidden ones; (c) every query reads rows through views of
admitted vaults, never returns a note id, and orders by (vault, path, line), which
restriction preserves.

## Queries

| Query | Reference | Notes |
|---|---|---|
| `names::named` | `Env::named`, `named_in` | path, path + `.md`, exact title, then title ignoring case; the two `ambiguous` messages and the three `not_found` messages word for word |
| `read::read` | `read_impl` | span rules and messages, `max_lines`, `truncated`/`next`, `superseded`, `lines` at detailed; `anchors` lists every anchor in the span (the reference lists those whose drift is not `none`) |
| `lines::observations` | the filters of `scan` | lines by author, epistemic tag (`provenance`, not in the reference), category, date bounds, and what held on a day (`as_of`); (vault, path, line) order; `offset`/`limit` (at most 1000) and `more` |
| `lines::supersession_chain` | `Env::superseded`, followed | both ways, breadth first, each line once, at most 32 steps and 1000 lines a side; `cut` says a bound stopped it |
| `links::links`, `links_walk`, `link_groups`, `line_texts` | `note_links`, `code_links`, `links_walk_impl`, `link_groups_impl`, `line_texts_impl` | kinds anchor, relation, evidence; the reference's order (`link_key`) and dedup; depth 1 to 5; `group_by = "drift"` is `not_indexed` here; `link_groups_by_drift` counts links by states the caller gives |
| `citing::notes_citing`, `notes_citing_repos` | `notes_citing_impl`, `notes_citing_repos_impl` | |
| `readset::read_set`, `anchors` | (tables only) | the read-set of a write; every anchor of the visible notes |
| `search::search`, `search_partial`, `search_groups`, `rank_with`, `Ranking::page` | `search_impl`, `search_partial_impl`, `search_groups_impl`, `rank`, `build` | below |
| `Gate::counts` | `vault_stats`, summed by `status` | notes, lines, defects, anchors (the reference counts drifted ones), rejected authors, oversize, unreadable |

### Search, and the full-text table

FTS5 word semantics could not be met by exo_text's trigram index: the reference asks
`note_text` for the prefix phrase `"word"*` per query word, which is a match on
**tokens** (the word's tokens in a row, the last as a prefix), in the title or in the
body. A trigram index answers substring questions and cannot tell `dempotency` inside
`idempotency` from a token that starts so. So `text::WordIndex` is a word index on
exo_text's sorted-run format (`RunBuilder`, `encode_run`, `parse_run`, `intersect`,
`union`): keys are tokens, a document is a note id, and a prefix is a range of keys.
It only narrows: every candidate is checked against the note's tokens
(`phrase_count`), so answers are the same with and without it (tested, and measured by
the harness on every search). It is tied to one snapshot by a key over the notes'
checksums and refused for another.

The ranking is the reference's own (it computes bm25 in Rust, from the notes the query
may look in only): `text::note_scores`, with the sums in the same order, so scores
agree bit for bit where `ln` does. Then line score `0.5 + 0.5 * words/all`, title hits
at 2.0, and for partial matches `words + 0.5 * share`.

**The one ranking difference.** FTS5's `unicode61` tokenizer removes diacritics; the
reference's own `tokens()` (which it scores with) does not, and neither does this
crate. So for a query word that differs from a note's word only in diacritics (`naive`
against `naïve`), FTS5 names the note as a candidate and this crate does not. No hit
depends on it: the reference then looks for the word in the text and does not find it.
It shows only in a **partial** search, when such a note also escapes the reference's
raw-text prefilter (it holds a carriage return or bytes that are not UTF-8): the note
then counts in the mean length of the ranking, and the shares of other hits move in
the second decimal. Hits and order were the same in the constructed case
(`sources/b.md`: 1.3398 in the reference, 1.3105 here). `unicode61` also takes its
categories from Unicode 6.1, where `char::is_alphanumeric` follows the current
standard; on ASCII the two agree.

A `regex` pattern needs an engine. `search` handles `words` and `literal` with
`search::Literal` (substring; without regard to case by `exo_text::fold`). For `regex`,
implement `search::Matcher` for a compiled expression (`exo_regex::Regex` has
`is_match`) and call `search_with`, `rank_with` or `search_groups_with`.

## Deliberate differences from the reference

1. **A snapshot, not live files.** The reference reads the catalog and then the files
   as they are now, and copes with the two disagreeing. Here a query sees an index and
   the bytes it was built from (`Snapshot::bind` binds a note's text only when its
   SHA-256 is the index's checksum). A note without its text is `not_found` ("cannot be
   read") for `read`, and is skipped by search. The reference's test
   `a_note_newer_than_the_catalog_is_read_from_its_file` has no counterpart: update the
   world, then ask.
2. **Paths are looked up, not opened.** The reference finds `Name.md` through the file
   system, so on a case-folding disk a path in another case reaches the note. Here a
   path matches exactly.
3. **Read lines keep their holder.** See "Where the reference leaks".
4. **Drift is computed by the caller.** This crate has no repository: `read.drift`
   filtering, `Link.drift` and the `drifted` count are made by `exo_tools` from
   `drift::Target`s of the anchors served (`Target::of_anchor`, or `Target::of_row` for
   `sync`, which counts every vault). `drift.rs` ports the pure parts of the
   reference's `src/vault/drift.rs` (`line_span`, `symbol_bytes`, the natural basis);
   `link_groups_by_drift` groups links by states given in the same order.
5. `link.commit` holds the digits as written; a full id is recognised the way the
   reference's bytes would be (40 or 64 digits after padding).
6. Bounds this crate adds: `observations` lists at most 1000 lines a call; a chain is
   followed 32 steps and 1000 lines; at most 255 authors may share one id in a vault.
7. **A name is looked for as it is given, then trimmed** (`names.rs`, contract row 107).
   The reference trims first, and so opens `pair.md` for ` pair.md`. Which paths are a
   note's is `exo_vault::path::is_note_path`, the rule the walk uses too, and `not_found`
   for a name with a backslash says that such files are left out and counted.

## Where the reference leaks across the visibility boundary

One place, found by reading and then constructed (`probes.rs` of the harness).
`index.rs` inserts the read lines of every vault with
`INSERT OR IGNORE INTO write_read ... (vault, write_id, ord)`. Two vaults whose logs
both claim the same place of the same write's read-set collide on that key, and the
first in vault order wins. A caller who can read the vault written and the second
holder, but not the first, loses the evidence edge to the note it can read:

- blake writes `team/platform notes/plan.md` after being served
  `person/blake sources/memo.md`. `links` for blake shows the evidence edge.
- A line in `person/alex`'s log (which blake cannot read) names the same write and
  place. Now the reference shows blake **no** evidence edge; this crate still shows it.

The server never writes such a line itself (a place of a read-set has one note), so it
takes a forged or damaged log; but then what one vault's log holds changes what the
reader of another is told. Here the rows are keyed (write, ord, holder vault), all are
kept, and each is served to those who may read its holder.

Nothing else was found: counts (`status` sums the readable vaults), the `more` flag,
both ambiguity messages (they count readable candidates only), the `not_found` texts
(a vault outside the reach reads exactly as a vault that does not exist), bm25
statistics (taken from the readable notes; the reference fixed this earlier as its
finding A1) all agree with the property above.

## The oracle

A harness outside the tree (`scratchpad/exo_notes_work/harness`) links the reference
as a library from a scratch copy (one shim added there: `links_walk_in`, a public
wrapper of `query::links_walk_impl`) and this crate, over the same roots: the fixture
vault, and roots generated by 3000 `exo_write::append` calls each from eight callers
(people, agents acting for them, a team's agent, a credentialed caller) across person,
team, org and agent vaults, with review lines that supersede, endorse and contradict
earlier lines, relations, code anchors, cross-vault read-sets, hand-written legacy
notes, duplicate titles, CRLF and non-UTF-8 sources, a note over 8 MiB, a symbolic
link, and notes edited or deleted after the log was written. It compares every row of
the seven row tables with the SQLite catalog, the candidates of 200 words per root
with `note_text MATCH`, and 400 calls per identity (eight chains per generated root, three for the fixture; their reaches differ) of
`read`, `links`, `links_walk`, `link_groups`, `notes_citing`, `notes_citing_repos`,
`search`, `search_partial`, `search_groups`, plus `observations`, the first step of
`supersession_chain` and `read_set` against what the reference's search, read and
tables say. Full ordered results, errors with their texts and candidates included.
The demo scenario was not run: `demo/seed.py` needs the server binary, git and clones
of two public repositories.

## Tests

`cargo test -p exo_notes`. In `src/tests/`:

- `ported.rs`: the reference's `tests/vault.rs` on the fixture vault (embedded as
  `fixture.rs`, written to a temporary root and read back through `load`), with the
  values those tests expect: counts, note rows, authors, observation rows, writes and
  read-sets, pointers, anchors, words search, read by path and title, detailed read,
  superseded lines, filters, links both ways, ambiguity.
- `props.rs`: any-order determinism; incremental update equals rebuild byte for byte
  over random edits; round trip; every truncation and byte flip refused; 23 broken
  rows refused by `seal`; author shadows; oversize and stale notes.
- `visibility.rs`: the property above for every distinct reach among all chains the
  test organisation accepts, over a battery of every query; the same with the hidden
  vaults changed; the source scan; a vault indexed by itself.

## Standard library

Everything used was found in Rattle's library (`find -L library -name '*.rt' | xargs
grep`): `BTreeMap`, `BTreeSet`, `String::from_utf8_lossy`, `str::split_once`,
`strip_prefix`, `strip_suffix`, `trim_matches`, `char::is_alphanumeric`,
`char::to_lowercase`, `sort_by`, `f64::ln`, `f64::round`, `is_nan`, `is_finite`,
`to_le_bytes`, the `checked_*` and `saturating_*` integer methods, and `std::fs` at the
edge. `f64::total_cmp` is taken from `exo_text::rank::total_cmp`. `f64::ln` is
llvm-libc's there and the platform's under cargo: bm25 scores agree bit for bit with
the reference under cargo (measured), and may differ in the last place under Rattle if
the two logarithms round differently.

Not used, per the conventions: `HashMap`, `dyn`, `Cell`/`RefCell`, `include_bytes!`
and `include_str!` (the fixture is a Rust constant; the source scan reads files at
test time), match guards, let-else, recursion (walks are loops with explicit bounds).
Closures are used only to read (`sort_by` comparators and small predicates); the two
sinks of the search scan, which need `&mut`, are a trait with two types.

## Gaps and oddities in sibling crates

- **exo_text**: `store::Stack` has only exact-key lookup. A prefix (or range) lookup
  would let the word index be layered runs on disk; here the run is held decoded and
  the prefix is a scan of its sorted keys. `store::Run::postings` does not verify the
  checksum of the list it reads (only `read_all` does).
- **exo_text**: no `score_share`; it is `text::score_share` here (the reference's
  `util::score_share`).
- **exo_write**: `Config` has no parser for `exograph.toml`; a caller builds it (the
  harness converts the reference's parsed config).
- None of these blocked anything, and no sibling crate returned a wrong value in the
  comparison.

## To prove

1. The visibility property above.
2. `decode(encode(i)) == i` and `encode(decode(b)) == b` when `decode(b)` is `Ok`;
   `decode` is total.
3. `World` after any sequence of changes gives `build` of the inputs it then holds.
4. `build` does not depend on the order of vaults, notes or log entries that carry
   their order.
5. `Index::seal` implies what the accessors assume: every id in range, every range of
   an owner contiguous, and the same-vault rules.
