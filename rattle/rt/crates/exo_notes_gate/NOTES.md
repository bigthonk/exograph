# exo_notes gate (native): `exo_notes_gate_rt`

The visibility gate of `rattle/rust/crates/exo_notes` (its `gate` module), written again
in plain Rattle with contracts, AnTT specs and proofs (issue #10). Bazel target and
crate name `exo_notes_gate_rt` (`//rt/crates/exo_notes_gate:exo_notes_gate_rt`).

It reads a sealed index of `exo_notes_rt` (`exo_notes_rt::rows::Index`, which only
`Index::seal` makes, and which `exo_notes_rt::codec::decode` returns). It depends on
`exo_access_rt` for `Reach` and `VaultId`, on `exo_hash_rt` for the SHA-256 that
binds a note to its bytes, and on `exo_text_rt` for a search's pattern, case folding
and float order. Its tests link the Rust twins `//rust/crates/exo_notes`, `exo_write`,
`exo_access` and `exo_text`, and compare answers with them.

The first version (PR #56) carried its own copy of the index codec (`rows.rt`,
`strings.rt`, `codec.rt`, `fnv.rt`, 869 lines of codec, with its round-trip proof). That
copy is gone: the gate is built on `exo_notes_rt`'s rows, string table and codec, so a
gate now shows only indexes that passed every rule of `Index::seal`.

| Module | Holds | Contracts |
|---|---|---|
| `snapshot.rt` | `Snapshot` (a sealed index, the bytes of its notes, the configured repository ids), `Document`, `bind`, `index`, `bound`, `words_key` | `Snapshot` carries `Bound`: one slot per note, and a slot holds only bytes whose SHA-256 is its note's checksum; `bound` and `words_key` are functional |
| `gate.rt` | `decide`, `Gate` and its views `VVault`, `VNote`, `VWrite`, `NoteLoc` (with `with_lines`, `first_line`); `repo_ids`, `bytes`, `author_by_id`, `loc_with` and the views of PR #56; crate-private `write_row`, `string`, `opt_string` and the `READ_*` kinds for the queries | every method that returns rows, strings, bytes or places |
| `lookups.rt` | `links_into`, `code_reads`, `served_to`, `counts`, `VaultCounts` | each returned row, and every count |
| `words.rt` | the word index: `Snapshot::build_words`, `set_words`, `has_words`, `Gate::word_candidates`, and `lossy` (the twin's `String::from_utf8_lossy`) | each candidate note, each document the index is built from, what `set_words` changes |
| `error.rt` | `Error` (`not_found`, `invalid_argument`, `ambiguous`, `not_indexed`), with `code`, `message`, `candidates`, `field` | none (an `ambiguous` error's places are covered by the query that makes it) |
| `glob.rt` | `PathGlob`, the `path` filters of the queries | none (differential tests) |
| `names.rt` | `named` (the note a call names: path, path without `.md`, title, title ignoring case; the name as given, then without the white space around it). Which paths are a note's is `exo_vault_rt::path` | the note found is `NoteSeen`; every candidate of an ambiguity is `Shown` |
| `citing.rt` | `notes_citing`, `notes_citing_repos` (the lines whose anchors point at code), and `fragment_lines` for `links.rt` | every place returned is `Shown`; `fragment_lines` is `span_text`: `exo_vault_rt`'s `Fragment::from_text` read as lines, for a UTF-8 fragment |
| `readset.rt` | `read_set` (a write's lines and what it read), `anchors`, `AnchorAt`, `ReadSet` | every place is `Shown`; a read-set's ids and reads are the columns of a `Visible` write and its read-set rows (`ReadSetOf`); each anchor is the columns of a link of a `NoteSeen` note (`AnchorOf`) |
| `out.rt` | the answers' types for lines, reads and links: `AuthorOut`, `By`, `Validity`, `SourceRef`, `PointerType`, `PointerOut`, `ObsLine`, `Superseded`, `ReadResult`, `LinkKind`, `CodeLoc`, `LinkEnd`, `Link`, `Group`, `Hit`; `name_of` | `name_of`'s result is a run of the identity (`Within`); otherwise each query's clause covers its answer |
| `lines.rt` | `obs_line`, `superseded_by`, `author_out`, `line_by`, the line filters (`LineFilter`, `AuthorFilter`), `observations` (`LinePage`), `supersession_chain` (`Chain`, `ChainStep`) | every line answered is `LineOf`: its place, the places that supersede it, its anchors, author, sources, pointers and write are of rows the gate shows; every place of a chain is `Shown` |
| `read.rt` | `read` (a note, or a span of it, with its anchors, superseded lines and, at `detailed`, its lines) | the place is admitted and is the note's, the text a run of the note's bound bytes (when they are UTF-8), every anchor a link row of that note (`AnchorIn`), every superseding place `Shown`, every line `LineOf` and in that note |
| `links.rt` | `links` (`LinkSubject`), `links_walk` (`MAX_DEPTH`), `link_groups`, `link_groups_by_drift`, `line_texts`, `abbreviated_anchor`, `pin_anchor` | every link is `LinkOf`: it starts at a line of a note, from that line's rows its kind names (`RowOf`: a link row, a relation row, or an observation row and a read-set row of its write), and a code end is the one its row names (`end_at`: repository, path, lines and symbol exactly; an anchor link's commit exactly, an evidence end's the parsed anchor's when it has one); keys by author are `AuthorKey`; every line text is a `NoteSeen` note's |
| `search.rt` | `search`, `search_partial`, `search_groups`, and with the caller's matchers `search_with`, `search_groups_with` (`Matcher`, `Literal`, `matchers`, `NoteQuery`); `rank_with` and `Ranking` (`sort`, `sort_by_share`, `truncate`, `page`, `Ranked`), `partial_floor`, `MAX_RANKED_HITS` | every hit is `HitOf` and every group key is `SearchKey`. `page` preserves the eligible rows in order (`Projects`) |
| `msg.rt` | the messages' Rust `Debug` quoting and decimals, `str::trim`, place equality | none |
| `tests.rt`, `tests/word_index.rt`, `tests/queries.rt`, `tests/lines.rt`, `tests/read.rt`, `tests/links.rt`, `tests/search.rt` | differential tests (Rust dialect) | proved safe and run by `rattle_test` |

## What is proved

`bazel build //rt/crates/exo_notes_gate:exo_notes_gate_rt` proves the contracts below.
The crate is `#![total]`: every function ends, and no index, slice, cast or arithmetic
step can panic (only the tests are `#[partial]`). No `proved = False`, no `unproved`
module, no axiom.

1. **The decision** (`decide(reach, v)`). `decide(reach, vault)` is
   `specs.admits reach.read vault`: true exactly when some vault id in the reach's read
   list spells `vault` (`org`, or `<kind>/<name>`; spec `vault_text`). The read list is
   `exo_access_rt`'s, whose contract is the twin of contract 7.3 (that crate's NOTES).
2. **Decide on every view.** `Gate::new(snap, reach)` keeps the reach's read list and
   the snapshot (`result.read ≡ reach.read`, `result.snap ≡ snap`); `Gate::refused(snap)`,
   the gate of a refused chain, has an empty read list. There is no way to take the
   snapshot back out of a gate (the twin's gate only borrows it; a public
   `into_snapshot` would hand every vault's rows to the holder of any gate). `Gate`
   carries the ghost field `seen ≡ specs.opens read parts`: the
   decision kept for each vault of the index is `admits read` of that vault's id
   string. Each method that lets anything out says what it returns, and that it
   belongs to a vault the reach reads:
   - `vaults`, `vault`, `vault_of`: every `VVault` returned is `Visible` (its row
     exists, and `admits read` of its id string is true); `vault`'s row has the name
     asked for, and `vault_of`'s is the note's own vault;
   - `notes`, `note_at`: every `VNote` is a note of the vault asked about (`NoteOf`),
     which is `Visible`, and `note_at`'s has the path asked for. For a `Visible` vault
     `v`, `notes` also returns exactly `notes_from v 0 (parts g).notes`. This selects
     every position whose row has vault column `v`, once each in storage order,
     whether or not the snapshot has the note's bytes. The `member` clause gives
     callers the converse of the visibility guarantee directly. For any id that
     satisfies `NoteOf g id v`, the result contains a `VNote` with that id.
   - `target`, `incoming`:
     every `VNote` is `NoteSeen` (its row exists and its vault is `Visible`), and
     `target`'s is in the vault of the note asked about (which is `NoteSeen` too);
   - `obs`, `rels`, `links`, `obs_at`, `incoming`, `authors`, `author`, `reads`: every
     row returned is a row of its table in the index (`In`), and belongs to the
     `NoteSeen` note (`note ≡ note.id`; `incoming`'s point at the note and sit in a
     `NoteSeen` note), the `Visible` vault (`authors`, and `author`'s vault is the
     note's, and it is the row at the line's `author`), or the `WriteSeen` write
     (`reads`);
   - `author_by_id`: the row returned is a row of the authors table with shadow 0, of
     the note's own vault (which is `Visible`), and its id is the id of the row at the
     line's `author`;
   - `write`, `write_at`: every `VWrite` is `WriteSeen`; `write`'s is the line's own
     `write`, of the note's vault; `write_at`'s is of the vault asked about and has the
     id asked for; `is_oversize` is true only for a `Visible` vault, with a row of the
     oversize table of that vault and that path;
   - `vault_name`, `path`, `title`, `write_id`: either the empty string for a view that
     is not shown (`vis_at`, `note_vis`, `write_vis` false), or exactly the string of
     that column of the row (`string parts r.name`, `r.path`, `r.title`, `r.id`), whose
     vault is `Visible`;
   - `bytes`: only for a `NoteSeen` note, the bytes are the note's own slot of the
     snapshot, and their SHA-256 is the note's checksum (`specs.sha256 b ≡ r.checksum`,
     from the snapshot's `Bound`): what a caller reads are the bytes the index was
     built from;
   - `loc`, `loc_with`, `line_loc`: the note is `NoteSeen`, and the place is that
     note's: its vault text is the string of its vault's row (and admitted), its path
     the string of its path, its checksum `sha256:` and the hex of its row's checksum
     (`sum_text`); `loc` has no lines and no line id, `loc_with` the lines and line id
     asked for, `line_loc` the one line asked for and the line id asked for;
   - `served`: the place comes from a row of the index's read-sets (`In`) of a
     `WriteSeen` write, which is the row asked about (equal in each of its six columns)
     and of kind `note`; its vault text is admitted, and its vault, path and checksum
     are the strings of that row's columns (the checksum is empty when the row has no
     pin, whose string is then empty too); it has no lines and no line id;
   - `NoteLoc`'s fields are crate-private, as the twin's are module-private: a place
     is made only by the gate. Its getters return the fields, and `with_lines` changes
     only the lines (vault, path, checksum and line id are kept);
   - `repo_ids` is the snapshot's configured list (`result ≡ snap.repo_ids`);
   - for the queries of this crate only: `write_row` gives the row of a `VWrite` only
     when its vault is `Visible`; `string` and `opt_string` give the string with an id
     (`string parts id`), for any id. The queries' clauses say which row's column each
     place, anchor and read-set string is, so such a string read by a made-up id would
     not prove. Error messages are the exception: no clause covers them (see "What the
     contracts leave unsaid").
3. **The lookups** (`lookups.rt`).
   - `links_into(repo)`: every `(note, link)` has `link` in the links table, `link.note`
     is `note`, which is `NoteSeen`, and the string of `link.repo` is `repo`.
   - `holders_of(line_id, limit)`: every place is one of an observation line whose id is
     `line_id`, in a note that is `NoteSeen`: the vault's name, the note's path and
     checksum, and the line's number (`Holds`); at most `limit` places. That every
     note with such a line is there, once, at its first one and in order, is held by the
     comparison with the twin.
   - `code_reads(repo)` and `served_to(note)`: every `(note, line, read)` has `line` in
     the lines table with `line.note` the note, which is `NoteSeen`; the line's write is
     `WriteSeen`; `read` is in the read-set table and is a row of that same write
     (`read.write ≡ line.write`). For `code_reads`, `read` is of kind `code` or `commit`
     and its target's string sorts from `code://<repo>` up to (not including)
     `code://<repo>` followed by U+10FFFF (`CodeRead`). For `served_to`, `read` is of
     kind `note` and names the note asked about: its target is the note's path and its
     `note_vault` the name of the note's vault (`NamesNote`), which is `Visible`.
   - `counts()`: each field is a function of the index and the decision only
     (`specs.sum_vaults`, `count_oversize`, `count_notes`, `count_links`, `count_obs`,
     `count_defects`): a row is counted exactly when the vault it belongs to (through
     its note, for links and lines) is one the reach reads. So rows of other vaults
     change no count.
4. **The snapshot.** `Snapshot::bind(index, documents, repo_ids)` keeps the index and
   the ids (`result.index ≡ index`, `result.repo_ids ≡ repo_ids`), and every value of
   `Snapshot` carries `Bound`: as many slots as notes, and a slot that holds bytes holds
   bytes whose SHA-256 (`exo_hash_rt`'s `specs.sha256`) is that note's checksum.
   `bound()` is the number of slots that hold bytes (`specs.bound_count`), and
   `words_key()` is FNV-1a (`exo_notes_rt`'s `specs.fnv`) of each note's checksum when
   its text is bound and 32 zero bytes when it is not (`specs.key_bytes`): the twin's
   `documents_key`.
5. **The word index** (`words.rt`, on `exo_notes_rt`'s `WordIndex`).
   - `word_candidates(phrase)`: `None` exactly when the snapshot has no word index
     (`is_some result ≡ is_some snap.words`), and every `VNote` returned is `NoteSeen`.
     The index covers the bound notes of every vault, as the twin's does; what it says
     of a note the caller may not read is dropped before anything is returned.
   - `build_words` builds the index from `word_docs`, whose every document is a note
     whose text is bound: its id is the note's, and its title and lines of frontmatter
     are the row's (`specs.DocOf`). It takes `words_key()` as the index's key.
   - `set_words` changes only the word index (index, texts and repository ids are
     kept), and on `true` the snapshot holds the index given; on `false` it keeps the
     one it had. `has_words` is `is_some words`. `bind` makes a snapshot with none.

6. **The queries** (`names.rt`, `citing.rt`, `readset.rt`; the twin's `names.rs`,
   `citing.rs`, `readset.rs`). Each takes the gate and reads only through it. A place
   is `Shown` (`specs.Shown`) when `admits read` of its vault text is true and it is
   either
   - the place of a `NoteSeen` note (`PlaceOf`): its vault text is the name of that
     note's vault row, its path the note's path, its checksum the note's `sum_text`,
     and its line id none or the line id of an observation row of that same note; or
   - a served place (`ServedAt`): the vault, target and pin of a read-set row of kind
     `note` of a `WriteSeen` write, with no line id.

   Then:
   - `named(gate, vault, name)`: `Ok(n)` only for a `NoteSeen` note, and an
     `ambiguous` error lists only `Shown` places;
   - `notes_citing` and `notes_citing_repos`: every place is `Shown`;
   - `read_set`: every line and every note of the answer is `Shown`, its `write_id`
     is the id asked for, and `ReadSetOf`: its `write_id`, `author_id` and `session` are the strings of the
     columns of a write row whose vault is `Visible`, and each code, commit and tool
     entry is the target (and a tool's pin empty or the pin) of a read-set row of that
     write, of kind 0, 1 or 3;
   - `anchors`: every place is `Shown`, and every `AnchorAt` is the columns of a link
     row of a `NoteSeen` note (`AnchorOf`; its fragment is the string of the link's
     fragment column, and none exactly when the column is `NONE`: `opt_str`).

   The places come from the gate's `loc` and `line_loc` (and `served`), whose clauses
   carry the decision. Planted bugs refused: a place built by hand in `notes_citing`;
   `Shown` asking the title for the path, or a served place's pin for its path; a line
   id read from an observation's category column, or from a link's text, in
   `read_set` and `anchors`; `anchor_at` giving the repository as the path; a
   read-set's `session` taken from `author_id`, a commit's pin for its target, and a
   tool's target for its pin.

7. **Observation lines** (`lines.rt`; the twin's `lines.rs`). `obs_line(gate, note,
   obs)` asks that `obs` be a row of the index's observations of `note`; an `Ok` line
   is `LineOf` (`specs/Lib.antt`):
   - its place is admitted and is `PlaceOf` a note (vault name, path, checksum), and
     its lines and line id are the line and line id of an observation row of a
     `NoteSeen` note, whose columns the line's category, dates, validity and
     `unsourced` are, and whose note's path the place's path is (`ObsCols`; the
     category is the row's or `supersedes`);
   - every place in `superseded_by` is `Shown`;
   - its author is `AuthorOf`: the columns (id, actor, model, harness) of an author
     row whose vault is `Visible`, and each identity of its chain and each agent and
     owner of its owners is a run of that row's chain or owners string (`Within`;
     `split_on`, `split_once` and `sorted` say so of what they give); its kind,
     identity trust, model and harness trusts and origin are the row's codes as the
     twin reads them (`kind_col`, `trust_col`, `code_or`: `exo_notes_rt`'s `kind_of`,
     `trust_of`, `identity_trust_of` and `origin_of`, with the twin's `unknown`,
     none, `local` and `implicit` for a code that names none);
   - each source and pointer is the columns of a relation row of a `NoteSeen` note
     (`RelSeen`) at that observation row's note and line; each anchor is `AnchorOf`;
     its write id is the id of a write row whose vault is `Visible`.

   `observations` answers only `LineOf` lines, and `supersession_chain` only `Shown`
   places (the line asked about, and every step newer and older). Planted bugs
   refused: a line's `written` taken from its observation date, a write id from the
   write's session, a pointer's line id from its target, an author's id from its
   actor, a line's place given the category as its line id, an author's chain split
   from the owners string, sources and pointers taken from every line of the note,
   an identity trust of `credential` for a code that names none, a harness trust
   read from the model trust's column.

   `AuthorOf` is `unfoldable`: the tactic proving `obs_line` sees it whole, and
   `line_author`'s hand answer (`proofs/Lib.antt`) opens it.

8. **Reads** (`read.rt`; the twin's `read.rs`). `read(gate, vault, name, span,
   max_lines, detailed)` has four clauses on an `Ok` answer:
   - `place`: the place's vault text is admitted, and there is a `NoteSeen` note `id`
     whose place it is (`PlaceAt`: the name of its vault row, its path, its
     `sum_text`, no line id) and whose text it gives (`TextOf`: the snapshot's slot for `id` holds
     bytes `b`, and when `b` is UTF-8 the text is a run of `b`, `Within`);
   - `anchors`: there is a `NoteSeen` note `id` whose place it is (`PlaceAt`), and
     every anchor is the columns of a link row of that note (`AnchorIn`);
   - `superseded`: every place that supersedes a line of the span is `Shown`;
   - `lines`: every line given at `detailed` is `LineOf`, and there is a `NoteSeen`
     note `id` whose place it is, and every line's place is in that note (`NoteAt`; `obs_line`'s
     clause `note` says so of the note it is handed).

   The `id` of `anchors` and `lines` is a note with the place's vault name and path,
   as the `id` of `place` is; that a vault holds one note per path is a rule of
   `Index::seal` that its invariant does not record (see below), so the clauses do
   not say the ids are one. Planted bugs refused: the text read lossily when it is
   UTF-8; an anchor whose text is its link's path; anchors of another note; the place
   of another note; the note's path given as its text; a place given a line id.

9. **Links** (`links.rt`; the twin's `links.rs`). Every link `links` and `links_walk`
   answer with is `LinkOf` (`specs/Lib.antt`):
   - it starts at a `Shown` place that is a note's (`NoteAt`): the place of its line,
     from `line_loc`, whose lines are that line alone;
   - a note at its far end is `Shown` (`EndShown`): the place of the note a relation
     points at, with a line id only when that note has an observation row with that
     id, or the place `served` gives for a read-set row; any other end is in code;
   - it starts from the rows of its line (`RowOf`), by its kind, of the note whose
     place its start is (the same `id`):
     - an anchor link from a link row of that line: its anchor is the row's columns
       (`AnchorCols`), it has no name, and it ends exactly where the row names
       (`row_end`, `end_at`): in the row's repository only when the row's commit is
       not written in full (`full_hex`: the digits padded with a `0` to whole bytes,
       40 or 64 of them), the whole commit when the row has no path, else the code at
       the row's path, that commit, and the lines or else the symbol of the row's
       fragment column (`column_span`, `column_symbol`: what `fragment_lines`, that
       is `exo_vault_rt`'s `Fragment::from_text`, reads as lines; any other fragment
       is the symbol; no fragment, neither);
     - a relation link from a relation row of that line: its name is the row's type,
       it has no anchor, and it ends at a place of the note the row points at
       (`NoteAt` of `to_note`) with the row's line id (`opt_str` of `to_line_id`:
       none when the row names no line);
     - an evidence link from an observation row of that line and a row of the
       read-set of that row's write (`r.write ≡ o.write`), which is `WriteSeen`; it
       has no name and no anchor, and its end is either the note a `note` read names,
       as a whole (its vault, path and pin; `NoteReadEnd`), or the end in code of the
       anchor that a `code` or `commit` read's target spells (`CodeReadEnd`,
       `Spells`): what `exo_vault_rt`'s `anchor::parse` gives for the target (it is
       proved equal to its spec `parse_anchor`), handed the configured repository ids
       that are UTF-8, in order (`utf8_from`), ending exactly as `end_at` says at the
       anchor's repository, path, lines and symbol (`frag_span`, `frag_symbol`), and
       at its commit or, when there is none, in the repository only: the commit is
       the anchor's whenever there is one;
   - an anchor link ends in its anchor's repository and, in code, at its path
     (`AnchorEnd`, `EndCols`);
   - its name is the type of a relation row of a `NoteSeen` note (`NameOf`), its
     anchor is `AnchorOf`, and its author is the actor and the kind of one author row
     of a `Visible` vault (`ByOf`; planted bug refused: the kind read from another
     column of the row);
   - its text, at `detailed`, is a run of the bytes bound for a `NoteSeen` note
     (when they are UTF-8, as for `read`) whose place its start is in (`NoteAt`,
     `TextOf`).

   `link_groups` by `author` gives only `AuthorKey` keys: empty, or a run of an author
   row's actor (`name_of`'s clause), `@` and the row's id, of a row of a `Visible`
   vault. `line_texts` gives only texts of `NoteSeen` notes (`TextOf`). The other
   groupings, `link_groups_by_drift`, `abbreviated_anchor` and `pin_anchor` read only
   the links they are handed (`pin_anchor` has no contract: a link it pins ends at the
   commit it is handed, no longer at `row_end`). Planted bugs refused: an anchor built
   from a link row whose text is its path; an anchor link's end with its row's path
   for its repository; a pointer at a line id no line has, given the note's place with
   that id; an author key from the row's harness; a relation named by its line id; a
   line's text read from another note.

   Planted bugs refused for the rows and ends: an evidence end's repository set to its
   path; half of the configured ids skipped, when they are listed or when they are
   handed to the parser; a relation link given the kind `evidence`; a `note` read
   parsed as an anchor, and a `tool` read; a `code` read whose end is the link's own
   note; a full commit of 63 digits, and one padded with `1`; a code end without its
   lines, and without its symbol; an anchor link's symbol dropped; an evidence end's
   commit set to its repository; a parsed span's lines swapped; an evidence link from
   line 1 instead of its line, a served note's link from the served note instead of
   the line's, and a code read's link from another read's row; a relation named by its
   target; an incoming relation that ends at the note it is from; an anchor link from
   line 1; an anchor's fragment dropped; a relation end found by its line id but given
   none.

10. **Search** (`search.rt`; the twin's `search.rs`). Every hit `search`,
   `search_partial`, `search_with` and a ranking's `page` answer with is `HitOf`
   (`specs/Lib.antt`):
   - its place is `Shown` and is a note's (`NoteAt`);
   - its author is the actor and the kind of one author row of a `Visible` vault
     (`ByOf`; planted bugs refused: the kind decoded from the row's origin, and in
     `hit_by`'s own clause, the row `author_by_id` finds for the line's);
   - its text, at `detailed`, is a run of the bytes bound for the `NoteSeen` note at
     its place (the same note `id` as the `NoteAt`), when they are UTF-8 (`TextOf`);
   - its line in full is `LineOf`, and the lines that supersede it are `Shown`.

   Given a fixed ranking, a successful `page` returns one hit per eligible row in
   its clamped slice, in order and with repeats (`Projects` in `specs/Paging.antt`).
   A position must name a visible note with bound bytes. A title or source line
   qualifies directly. A derived line must also have an observation at that line.
   The hit carries the ranked note's place, line range and score, and its word count
   when `any` is set. Skips consume slots. Even an empty page has `more` when
   ranked rows remain beyond the slice. The proof covers successful pages only.
   For a derived line, the line ID must come from a matching observation.
   The seal check in `exo_notes_rt` rejects duplicate (note, line) pairs, so at
   most one can match. The paging proof does not itself establish uniqueness.

   Every key `search_groups` and `search_groups_with` give is a `SearchKey`: an
   `AuthorKey` (empty, or a run of a visible author row's actor, `@` and its id), a
   `PathKey` (the vault name, `:` and the path of a note of a `Visible` vault), or a
   `KindKey` (the category, as answered, of an observation row of a `NoteSeen`
   note). The notes looked in are the gate's (`vaults`, `vault`, `notes`), and every
   row, string and text a hit is built from is read through the gate again. Planted
   bugs refused: a hit's text read from another note; a path key with the title for
   the path; a kind key from the line id; a hit's author named by the row's id; an
   author key from the row's id.

Write ⊆ read, and "a reach never grows along a delegation chain", are proved in
`exo_access_rt` (its NOTES, points 2 and 3); this crate uses only the read list.

Planted bugs were refused, each leaving goals: `notes` without its visibility check,
`author` without its same-vault check, `vaults` testing only the bounds, `path`
returning the title, `served` not checking the write's vault (PR #56); in PR #111
`links_into` without the note's visibility check or without the repository
check, `code_reads` taking `note` reads or with no upper bound, `served_to` without the
vault check, a found line whose write is not the read's, `counts` counting every vault
or counting lines with a tag as defects, `author_by_id` without its id or vault check,
`bind` comparing with another note's checksum, `words_key` writing zeros for a bound
note, `bytes` reading another note's slot, and `served` not comparing the target of
the row asked about; and for the word index, `word_candidates` returning a note
without the visibility check, and `word_docs` giving a document another note's id.

The helpers `admit_v` and `admit_note` (in `gate.rt`) are exact: their result is the
spec `vis_at` / `note_vis`, and true gives `Visible` / `NoteSeen`.

## How the proof is built

- The gate holds a `Snapshot`, which holds `exo_notes_rt`'s `Index`. Each method takes
  `self.snap.index.parts()` (whose contract is `result ≡ index.parts`) and reads the
  tables there. Specs name the parts as `specs.parts g = g.snap.index.parts`.
- `admit_at` proves both directions of the cached decision. A `Visible` vault must
  pass, so `notes` cannot take its early return for one. At row `i`, the output so
  far followed by `notes_from` on the remaining rows equals the selection from the
  whole table. At the end the remaining selection is empty.
- `notes-member` in `proofs/Facts.antt` proves by induction that each matching row
  in a suffix occurs in the selection with its original table id. When the row
  is in the tail, `at_back` shifts its witness past the zero or one entries
  selected from the head.
- Omission check for #429 on x86-64 Linux with Bazel 9.3.1 and Rattle/AnTT
  `3237c1496bb7566637d2bacf51c67d8c984d4e56`. In `Gate::notes`, change the
  push condition to `i != 0 && p.notes[i].vault == vault.v`. From `rattle/`,
  `bazel build //rt/crates/exo_notes_gate:exo_notes_gate_rt` accepted that change
  under the old contract at `0daa01b4b`. It now fails at
  `loop-i-preserved` in `gate-impl-Gate-notes`. Separately, making `admit_at` return
  false when `i == 0` fails `returns-then-i-len-clause-complete`. Restoring the two
  conditions closes all goals.
- The views' loops are index loops (`while i < len`), so each row they return is known
  to be at an index of its table (`In`). The lookups that use the index's sorted orders
  (`incoming` through `rels_to`, `links_into`, `code_reads` and `served_to` through
  `links_into`, `reads_with_target`, `obs_of_write`) take row numbers from them, which
  carry no contract, and read the row at that number with a bounds check; every
  property in a contract is checked again on the row read (`to_note`, the repository's
  string, the kind, the target's order, the note's vault name, the read's write).
- `counts` is specified by left folds that have the shape of its `for` loops, so each
  loop's invariant is "fold of what is left from the running count is the fold of the
  whole table". The default tactic proved them, and `code_reads`, `served_to`,
  `links_into`, `author_by_id` and `bytes`, with no hand answer.
- Hand answers in `proofs/Lib.antt`: `admit_at` (from the ghost field `seen`),
  `served`'s return (the row it found, with `place_of`'s clause), `copy_opt` (a match
  on the line id), `bind`'s loop (a set slot keeps `Bound`: `bound-set`), the empty
  slots of `no_texts` (`none-snoc`), and `words_key`'s loop (`key-step`). The lemmas are
  in `proofs/Facts.antt`, the loop invariants and measures in `proofs/Invariants.antt`.
- `links.rt` sorts links by moving them (`Vec::pop`, `Vec::insert`), not by copying
  them, so `LinkOf` follows each link through `all-take`, `all-insert` and `all-at`
  (`proofs/Facts.antt`, in the tactic's rules); the keys of groups are followed by
  membership (`In`, `all-in-at`). `link_parts`' eight clauses are named (`start`,
  `row`, `end`, `ends`, `name`, `anchor`, `by`, `text`), and `link` puts them together
  as one `LinkOf`, so that the loops that push links meet one fact. `link` and
  `link_parts` require `RowOf` of their arguments, so each call site gives the rows of
  its own line: `anchor_link` its link row (with `row.note ≡ note.id`), the relation
  loops their relation row and `pointed_at`'s `NoteAt`, and `evidence_link` its
  observation row and read-set row. `evidence_link` makes the evidence links of the
  three loops that find them; the loops carry the gate's facts of their observation
  rows and read-set rows (`links_of_note`'s loop over its write's reads carries the
  line's row and `write.w ≡ line.write`), which `evidence_link` requires. `anchor_end`
  is exact (`end_at`), as are `full_commit` (`full_hex`), `fragment_parts`,
  `opt_bytes` and `Gate::opt_string` (`opt_str`, from `exo_notes_rt`'s `opt`).
  An evidence end calls `exo_vault_rt::anchor::parse` itself: the crate root's
  `parse_anchor` had no contract when it was written (PR #277 gave it `anchor::parse`'s
  clauses since). Five hand answers: `link_parts`' `start` (the tactic does not connect
  `indexed_line`'s clause to the field), `link_groups`' clause (a case on the branch by
  author), the step of `repo_strs`' loop (a UTF-8 id moves to the ids handed to the
  parser: `split_first`'s `Gets`, `from_utf8`'s clause, `test_in`/`test_out`, and
  `texts-snoc`), and `fragment_lines`' two returns (`from_utf8`'s clause as a Bool
  `is_utf8`, through `test_in` and `utf8-no`, and `Fragment::from_text`'s).
- `search.rt` builds a hit clause by clause in `hit_parts` (`place`, `note`, `by`,
  `text`, `line`, `superseded`), and `hit_of` puts them together as one `HitOf`. A
  scan's sink keeps `SearchKey`s: `Sink::met` requires that a hit's category is a
  `KindKey` and its author an `AuthorKey`, and `scan` carries "the keys are
  `SearchKey`s if they were" through its loops. The proof of `search_groups_with`
  uses `all-in-at` for the groups' keys. For `page`, the gate lookups' `paging`
  clauses justify misses. The loop proves that any projection of the unvisited
  rows completes the result. Omitting the first row's hit leaves a proof goal.
  The floats are computed with `MaybeNan` in the twin's order, as `exo_notes_rt`'s
  `text.rt` does.
- `read`'s text clause is proved by the tactic through two helpers with contracts:
  `text_of` (the bytes themselves when `from_utf8` takes them) and `piece` (a cut of
  the text is `Within` it). Its four clauses are named (`place`, `anchors`,
  `superseded`, `lines`), so each is its own goal.

## Open goals and what is not claimed

No goal is open. What the contracts leave unsaid:

- **Completeness.** The listing proof covers only `Gate::notes` for a single admitted
  vault in the sealed snapshot. It does not prove that `vaults` or `vault` supplies
  a handle for every admitted vault, or that search or the server as a whole is
  complete. Whether `obs` gives every line and `code_reads` finds every
  line is checked against the twin in tests.
- **Where `bind`'s bytes come from.** `bind`'s contract keeps the index and the ids;
  that each bound slot came from a document of the same vault and path is not claimed.
  What is claimed (`Bound`) is what a reader relies on: a slot's bytes hash to its
  note's checksum. The tests compare `bound` and `words_key` with the twin.
- **Loop invariants with no content.** `served`'s, `author_by_id`'s and `collect`'s
  loops need only their measure: each returns, or pushes, a row only after checking
  every property of its contract on that row.
- **Order.** Apart from `notes`, the views' storage order and the lookups' index
  order are checked against the twin in tests. `code_reads` and `served_to` sort
  as the twin does.
- **The index codec round trip** is no longer proved here. PR #56 proved
  `decode (encode p) ≡ Ok p` for its own copy of the codec; that copy is deleted, and
  `exo_notes_rt` lists the round trip of its codec as its open goal 2 (its differential
  tests check it on the twin's files).
- **The rules of `Index::seal`** are checked by `exo_notes_rt` before any gate exists,
  but its `Index` invariant records only the row counts (`exo_notes_rt` NOTES, open goal
  1), so no contract here relies on them. Every pointer from one row to another that
  the gate follows is checked again for range and for the same vault.
- **What the word index holds.** `exo_notes_rt`'s `WordIndex::build`, `key` and
  `candidates` carry no contracts, so nothing is claimed of the index's tokens, of the
  candidates it gives (only that what leaves the gate is `NoteSeen`), or that an index
  `set_words` takes has the snapshot's key. Nor is it claimed that `word_docs` lists
  every bound note, or that a document's text is `lossy` of the note's bytes (the code
  says so; `lossy` has no contract). The tests compare the index's bytes, ids and key,
  `set_words`, and every chain's candidates with the twin's, and `lossy` with
  `String::from_utf8_lossy` on every one- and two-byte input and on the edges of
  longer ones.
- **The queries' answers beyond what their clauses name.** The clauses say which
  rows the places, anchors and read-set strings are columns of; not that they are the
  rows the twin picks, that `named` finds the note the twin finds (nor, given a vault,
  that the note is of that vault), or that a query lists every line it should. A
  place's lines are not tied to a row (they are the caller's span or the line asked
  for). Nothing is proved of an error's message: it is built from the caller's own
  input, counts, `vault_name`s of `Visible` vaults, and (in `supersession_chain`,
  `read` and `links`) the path of the note `named` found, which is `NoteSeen` (read in review); from no
  other string by id. The differential tests compare all of it.
- **The lines' answers beyond their rows.** Not claimed: that an author's `chain` and
  `owners` are exactly the pieces the twin gives (split, sorted and made unique by
  agent), only that each is a run of the row's string; which lines
  a filter passes, the page's bounds and `more`; the order, depths and `cut` of a
  supersession chain; that `superseded_by` lists every superseding line. The
  differential tests compare all of it.
- **The `resolved` flags** of a source and a pointer are the relation row's
  `to_note != NONE` and `line_found`. No clause covers them; they say nothing of
  another vault because the twin's build resolves a link only within its own vault
  (`build.rs`), which this crate takes from the index as it is.
- **The read's span and text beyond their rows.** Not claimed: that the text is the
  lines the span names (only that it is a run of the note's bytes), nor, for a note
  that is not UTF-8, anything of it but the slot (it is `lossy` of the bytes, as the
  twin's `from_utf8_lossy`; `lossy` has no contract, and one would need a spec of
  UTF-8 decoding with replacement). So for such a note no clause rules out a text
  from elsewhere, another vault's included: that it is the note's own rests on
  reading `text_of` (two lines) and on the differential tests. That `truncated` and `next` are the twin's; that the
  anchors, superseded lines and lines are those of the span, or all of them. The
  differential tests compare all of it.
- **The links beyond their rows.** Not claimed: when a commit an evidence end names
  is whole (the end's commit is the parsed anchor's whenever there is one; whether
  there is one is `exo_vault_rt`'s `Oid::from_hex`, whose contract states only its
  round trip, not when it gives `None`); a pinned link's end (`pin_anchor` has no
  contract); a link's depth; that its author is its line's author (`LinkOf` has only
  the actor and kind of one visible author row; `line_by`, which gives it, also states
  that the row is the one `author_by_id` finds: the note's vault's, with shadow 0 and
  the id of the row at the line's `author`); the lines of a relation's far end (its
  line id is the row's; that its lines are that line's is not claimed); the order, that
  repeats are dropped, that a walk reports each link once at the depth it first reached
  and stops at `MAX_DEPTH`; which links a call finds, or all of them; the groups'
  counts, and their keys by `kind`, `repo` and `tier` (which are of the links handed
  in); that `line_texts`' text is of the place asked for (only of a `NoteSeen` note).
  The differential tests compare all of it.
- **The search beyond its rows.** The paging proof starts with the supplied
  ranking. How `rank_with` chooses and orders rows, computes scores and word
  counts or sets `stopped` remains open. It does not establish that the search
  finds exactly the matches, what `Literal` matches, or that only readable notes
  affect scores, ranking length, `stopped`, `more` and group counts. Those depend
  on `notes_of`, `holders` and `scan`. Group counts and the choice of key by
  `group_by` are also open. `HitOf` only requires an actor and kind from some
  visible author row (`hit_by` itself also ties that row to the line's `author`
  and the note's vault). For a note whose text is invalid UTF-8, `TextOf` leaves
  the hit's text unconstrained. The differential tests compare these fields.
- **How the index came by an author's kind.** An author's kind (as its trusts and
  origin) is the code the index stores, read as the twin reads it. That the code
  is the kind `exo_write_rt`'s `implicit_author`, `Config::legacy_kind` and the
  author records give (now contracts there) is the index builder's to say, not the
  gate's: this crate reads a sealed index and never sees the config.
- **Every query module of the twin is ported.** `exo_notes`' `names.rs`, `citing.rs`,
  `readset.rs`, `lines.rs`, `read.rs`, `links.rs` and `search.rs` all have their
  counterparts here (`gate.rs` is `gate.rt`, `snapshot.rt`, `lookups.rt` and
  `words.rt`; `out.rs` is `out.rt`).
- The twin's `Gate::str`, `opt` and `find` are `string`, `opt_string` and `find` here,
  crate-private and with no decision of their own (see point 2).

## Differences from the Rust twin

- `fragment_lines` reads a link row's fragment column with `exo_vault_rt`'s
  `Fragment::from_text`, as the twin does, after `core::str::from_utf8`: the column is
  bytes here, and a fragment that is not UTF-8 is no span (a span is ASCII), so it is
  the symbol, as its bytes.
- `superseded_by(gate, note, line_id)` looks the superseding lines of one line up in
  the note's incoming relations, where the twin builds a map for every line id of the
  note once (`superseders`) and reads it; the lists are the same.
- `obs_line` and `supersession_chain` answer `not_indexed` ("a line has no place")
  where the gate gives no place for a line of a note it showed, and `walk` skips such
  a line; neither can happen (the note is `NoteSeen`), and the twin's `line_loc`
  cannot fail.
- `canonical_category` is this crate's, on bytes (`exo_vault_rt`'s takes `&str`);
  `REVIEW_CATEGORIES` and `NoteDate` are `exo_vault_rt`'s, and a date column is read
  with `core::str::from_utf8` before `NoteDate::parse`.
- The answer types derive only `Drop` (and `Debug` where their fields have it): the
  enums of `exo_notes_rt::codes` have no `PartialEq` or `Debug`, so a filter compares
  author kinds and tags by their codes. `LineFilter` and `AuthorFilter` have no
  `Default`.
- An author's owners are sorted by insertion, where the twin calls `sort`; of an
  agent's sorted pairs the last is kept, as the twin's map keeps the later.
- `split_on` with an empty separator gives the string whole (`str::split("")` gives
  an empty string, every character, and an empty string); no caller passes one.
- `observations` counts the lines it passes over with a counter that stops at
  `usize::MAX`, where the twin's would overflow; neither is reachable.
- `links` and `links_walk` take a `LinkSubject` of bytes. `link` answers
  `not_indexed` ("a line has no place") where the gate gives no place for a line of
  a note it showed, and `links_walk` ("a note has no vault") where `vault_of` fails
  for the note `named` found; `pointed_at` leaves out a relation to a whole note
  whose place the gate does not give. None of these can happen (the twin's
  `loc_with` cannot fail).
- Links are sorted by insertion, moving each (the twin sorts keyed links and then
  drops repeats); the sort is stable and the keys are the twin's, so the order is
  the same. It, the search of the links a walk reported and the counting of groups
  take time quadratic in the links they handle (the twin's, n log n): all the links
  of a note, of a repository's or file's code across the vaults read, or of a walk,
  which at depth 5 may reach much of the index. This was kept simple to prove; a
  merge sort and a sorted set of reported links are the way to make it n log n. `end_json`'s strings are escaped
  byte by byte: a byte from 0x80 up is
  copied, which for UTF-8 strings is what the twin's loop over characters does.
- `links_walk`'s sets of notes are sorted vectors, not `BTreeSet`s, and the links it
  reported a vector searched by key. `link_groups` groups by sorting keys, not with
  a `BTreeMap`, and counts with a counter that stops at `u64::MAX` (the twin's
  `+= 1` cannot reach it either); the groups and their order are the same.
- An evidence end parses a read-set target with `exo_vault_rt::parse_anchor`, which
  takes `&str`: a target that is not UTF-8 is no anchor, and a configured repository
  id that is not UTF-8 is left out (the twin's strings are all UTF-8).
- `read` counts a note's lines with `exo_vault_rt::text::count_lines` (the twin's
  `split_lines(..).len()`), and takes `u32::MAX` for more, where the twin's `as u32`
  wraps; a note is far smaller (`MAX_NOTE_BYTES`). It cuts the text at the bytes after
  line feeds, which are character boundaries of a UTF-8 text, so the twin's fallback
  to an empty text for a cut inside a character never applies. It looks each line's
  superseding places up with `superseded_by`, where the twin builds the note's map
  once. Where the gate gives no place for the note it found it answers `not_indexed`;
  that cannot happen (the note is `NoteSeen`).

- The queries take and give bytes (`&[u8]`, `Vec<u8>`) where the twin has `&str` and
  `String`, and an `Option<(u32, u32)>` where it has `Option<[u32; 2]>`. Their error
  messages are those of the twin built by Rattle, byte for byte: a name is quoted by
  the standard library's `Debug` of a `String`, as the twin's `{name:?}` is
  (`quoted_names_are_the_twins`). The twin built by cargo has rustc's own tables. A
  list of what each escapes past ASCII, made once by hand and not a test (every scalar
  value after an `x`, through `{:?}` in a program of each), found one kind of
  difference: Rattle's tables are Unicode 17's, so it escapes 12,970 code points that
  rustc 1.100.1, whose tables are Unicode 18's, writes as they are (`TOOLCHAIN.md`). A
  name that is not UTF-8, which the twin cannot be given, is quoted as
  `from_utf8_lossy` reads it.
- `PathGlob` matches a segment against a `*` pattern by a table of prefixes, where the
  twin backtracks to the last star; both accept the same paths (compared on 21
  patterns and 17 paths).
- `notes_citing_repos` looks a repository up in the list given, where the twin builds
  a `BTreeSet`; the answers are the same.

- `word_candidates` takes the phrase as bytes (`&[Vec<u8>]`, as `exo_notes_rt`'s
  `WordIndex::candidates`), not `&[String]`. `exo_notes_rt`'s tokens of bytes that are
  not UTF-8 are none, where the twin reads a note with `from_utf8_lossy`: `word_docs`
  hands the index `lossy` of the bytes, so a note that is not UTF-8 has the twin's
  words.

- Strings are bytes (`&[u8]`), not `&str`: the gate compares them with vault ids byte
  for byte.
- `NoteLoc`'s lines are a pair `(first, last)`, not `[u32; 2]`, and it carries no
  `Pass` token: its fields are `pub(crate)`, so only this crate makes one. It derives
  only `Drop` and `Debug` (the twin's is `Clone`, `Eq` and `Ord`); the queries
  compare places field by field with `msg::same_place`.
- Views are values (`VVault { v }`, `VNote { id }`, `VWrite { w }`) passed to the gate's
  methods, not borrows that carry the gate. Every method checks the decision again.
- `Gate::new` takes the snapshot by value (the twin borrows it), and does not give it
  back. `Snapshot::bind` takes `Document`s with owned bytes and keeps a copy of each
  bound text, where the twin borrows them; `repo_ids` is a `Vec<Vec<u8>>`.
- `served` gives a place only for a row of the index's read-sets, of a write whose vault
  the caller reads. The twin serves any row it is handed. `ReadRow` has public fields,
  so a made-up row could name any string by id. The tests check that on every row of
  the index this gate serves what the twin serves, for the writes it shows.
- The views `notes`, `obs`, `rels`, `links`, `authors`, `reads` and the `counts` are
  scans of the tables, not the twin's offset spans (`notes_of_vault`, `obs_of_note`,
  …): those spans come from `exo_notes_rt` lookups with no contract. They give the same
  rows in the same order on a sealed index; the tests compare them.
- `counts` adds with saturation at `u64::MAX`. Both twins sum `unreadable` and
  `skipped` this way over the readable vaults. The Rust twin still adds the other
  counts with `+=`, so only an overflow of `rejected_authors` can differ (the row
  counts are below 2^32).
- `bound()` saturates at `usize::MAX`, which a list of slots never reaches.
- A search's `Matcher` takes bytes (`&[u8]`), not `&str`; the texts handed to it are
  UTF-8, as the twin's are (a note's text is read with `lossy` when it is not UTF-8,
  and its lines are cut from that). A case-insensitive `Literal` that meets a text
  that is not UTF-8 matches nothing; no text it is handed is such. Substrings are
  found byte by byte, which for UTF-8 is what `str::contains` finds.
- `NoteQuery`'s vault, path and group names are bytes; its pattern is `exo_text_rt`'s
  `Pattern`. `rank_with` returns the `Ranking` itself: the twin's `Result` is never
  an error.
- The scan's sets (the notes that hold each term, the candidates) are vectors of flags
  over the notes looked in, not `BTreeSet`s, and the tokens of each note a vector of
  slots, not a `BTreeMap`; the place of each note id is a vector as long as the
  largest id. The counts per group are a list of keys grouped by `group_keys` (count
  descending, then key), where the twin counts in a `BTreeMap`.
- A `Ranking` holds bare note ids (`VNote`). The twin's notes carry their gate.
  Pass `page` the gate that built the ranking. The ranking supplies the candidate
  positions and scores. The supplied gate determines eligibility and builds the
  hits, so using a different gate can change which candidates produce hits.
- The scan reads a note's observation rows with `gate.obs` (a scan of the table, see
  above) and each hit's superseding lines with `superseded_by` (the note's incoming
  relations, once per hit), where the twin reads spans and builds the superseders
  once per note: a search takes time in the notes times the rows to scan, and in the
  hits times the rows to build a page, not in the rows.
- A hit whose note's place the gate does not give is left out of a page, and a line
  number or a count past `u32::MAX` is cut to it; neither can happen. The hits are
  sorted with `std`'s stable `sort_by`, as the twin's are.

## Listing and differential tests

`notes_returns_every_row_of_the_admitted_vault` in `src/tests.rt` checks row ids
directly on two synthetic snapshots with no text bound. An admitted empty vault
gives no notes. In a mixed table, Alex sees row 0 in `org` and rows 1 and 2 in
`person/alex`. Alex also sees an empty `team/platform` vault. Bob sees
row 3 in `team/ops`, and Alex gets nothing with Bob's handle.

`src/tests.rt` builds an index with the Rust twin (`exo_write` writes the reference's
fixture vaults, and one sparse note over the size limit; `exo_notes` loads, seals and
encodes them), decodes it with `exo_notes_rt`, binds both snapshots to the same
documents (every file of the root but `misc/unbound.md` and the oversize note, a tampered copy, a vault and a path the index does
not hold, and a note's right bytes after wrong ones) and checks:

- `decide` agrees with the twin's for 11 chains (two of them refused) and 14 names;
- the snapshots bind alike: `bound()` (more than 10 notes bound) and `words_key()` with
  the documents and with none (the two keys differ); a tampered document alone binds
  nothing, and the right bytes bind one note, with the same `bound()` and `words_key()`
  as the twin's;
- for each chain, both gates show the same `repo_ids` (the one configured id),
  `counts` (some chain counts notes, lines, anchors and defects, and some the oversize
  note), `links_into` (every
  column) and
  `code_reads` (for the configured repository, a prefix of it, a longer one, another,
  the empty id and two absent ones), vaults (`vault` by name too), notes, `note_at`
  (present and missing paths), paths, titles, note bytes, places (`line_loc` with and
  without a line id; `loc_with` and `with_lines` with no lines, a range and line 0;
  every place's getters and `first_line`), every column of every line, relation, link, author row
  (`author`, `author_by_id`, a vault's `authors`) and read-set row, writes (`write`,
  `write_at` for present and missing ids), `served` places, targets, `incoming`,
  `served_to`, `obs_at` (every line of the note and past them), and `is_oversize`
  (true for the oversize note). Some chains find `served_to`, `code_reads` and
  `links_into` rows;
- each line's author and write, and each relation's target, moved to every row of the
  index (rows of other vaults among them), one past the end, and "none": both gates
  follow the same pointers (`author_by_id` too);
- `author_by_id` on the twin's own case of two authors with one id (a record of
  `claude-code` under `old-bot`'s implicit id, built with `exo_notes::build::build`):
  the lines' author is the shadow and `author_by_id` finds the record, as the twin
  does, also with the line's author moved to every author row; `line_by` gives that
  row's actor and kind, and `author_out` of that row with its five code columns set
  to five consecutive codes (wrapping) from each of 0 to 4, 9 and 253 to 255, so
  that every column sees each of its codes (codes that name no variant, as a corrupt index could hold)
  reads them as the twin's `exo_notes::rows` readers and `unwrap_or` defaults do (the
  twin's `line_by` and `author_out` are crate-private, so the test copies their reads);
- views made for every place of the index, handed to each chain's gate, give nothing
  unless the twin's decision shows the vault: names, notes, paths, places, bytes,
  lines, relations, links, authors (`author_by_id` too), writes, read-sets,
  `served_to`, lookups by path and by write id; and every `links_into` and
  `code_reads` row is of a note the chain shows, and every field of `counts` is
  recomputed from the rows of the vaults the chain shows;
- a made-up read-set row, naming any string and any vault, is not served;
- a refused chain sees nothing (`Gate::refused`; the twin gets `Reach::default()`): no
  vault, no `links_into` or `code_reads` row, zero counts, no `served` place.

In `tests/word_index.rt`:

- `lossy` is `String::from_utf8_lossy` on every input of one and two bytes, on three-
  and four-byte inputs over the edges of each lead and continuation range, and on
  texts with truncated, overlong, surrogate and out-of-range sequences;
- the word index this crate builds has the twin's bytes (`encode`), ids and key, with
  the documents and with none; `set_words` refuses the index of the snapshot with no
  texts and takes its own, and `has_words` follows, as the twin's do;
- for each chain, `word_candidates` gives the twin's notes, by vault and path, for
  phrases taken from the notes (a word, two words, a prefix) and some that match
  nothing; it is `None` without an index; every candidate's vault is one the twin's
  decision shows, and some chains drop candidates of other vaults;
- a note that is not UTF-8 (built with `exo_notes::build::build`) has the twin's index
  bytes and candidates.

In `tests/queries.rt`:

- `PathGlob` matches what the twin's matches; `named` takes the file of a name with
  white space before the trimmed one, as the twin's does; `trim` agrees with `str::trim` on every Unicode scalar value at both ends, alone and
  doubled at the end, and on mixed cases; `fragment_lines` agrees with
  `exo_vault::Fragment::from_text` on 24 fragments (empty numbers, zero, reversed,
  three parts, `u32::MAX` and one past it, in either number of a span, leading zeros,
  lower case, a non-ASCII digit), and gives no span for five byte strings that are not
  UTF-8.

And for every chain:

- `named` with no vault, each of three vaults and a vault that does not exist, for
  each note's path (with and without `.md`), title (exact, in upper case, padded with
  Unicode white space), the oversize note, two titles of one vault that differ only in
  case, names with the ASCII characters `Debug` escapes (`\t`, `\n`, `\r`, `\0`, `"`,
  `\\`, and other controls as `\u{..}`), some it escapes past ASCII, and with `'`, and
  names that mean nothing: the same note, or the same error code, field, message and
  candidates (ambiguities of both kinds, within a vault and across vaults, and oversize
  notes, each counted);
- `notes_citing` for each repository, every anchored path and its directories (also
  with slashes around them), and spans touching, inside and just past each anchored
  line span; `notes_citing_repos` for several repository lists;
- `read_set` for every write id asked in every vault, and missing ones: the same
  answer, every field, or the same error; `anchors` with and without a vault and with
  several globs.

`quoted_names_are_the_twins` asks `named` for names that hold, between them, every
Unicode scalar value, and those below U+0800 each in names of its own, first (where
white space is trimmed) and after a letter: the messages are the twin's. Copying the
bytes past ASCII, as `push_debug` did before, fails it and `named_is_the_twins`.

A planted off-by-one in the span overlap of `notes_citing` was caught.

In `tests/lines.rt`:

- `split_on` agrees with `str::split` (empty pieces, separators at the ends and
  overlapping, an empty string);
- for every chain, `observations` with 4 vault choices, 4 path globs and 34 filters
  (categories, `superseded` for `supersedes`, tags, `since`/`until` bounds, `as_of`,
  and author filters by id, kind, principal, agent, model prefix and person), and 5
  pages of the empty filter: the same lines, every field (author with its chain,
  owners, trusts and origin; sources, pointers, anchors, write id, superseded-by
  places), and the same `more`. Lines with superseding lines, pointers, sources,
  anchors, write ids and an author with three owners occur and are counted;
- `line_by` agrees with the twin's author row (actor and kind) for every line of a
  root with shadowed authors, with the line's author moved to every row and past them
  (in `tests.rt`, beside `author_by_id`);
- for every chain, `supersession_chain` for every line id of the index under 3 vault
  choices, and ids no line has: the same chain (place, steps and depths both ways,
  `cut`) or the same error.

The test root adds, beside the fixture, an author record (written with the twin's
`exo_write::authors`) whose chain has three agents, so that the index holds its
owners out of order, with a line by it (the root's one `mixed` author, and its one
with a `credential` identity trust); a chain of 35 notes, each line superseding the
one before, so that a chain is cut at its depth; and a note of 1,100 lines, so that a
call lists `MAX_LISTED` lines and says there are more (counted). Two branches are
covered by reasoning only: a chain cut at `MAX_CHAIN_LINES` (it needs more than a
thousand lines superseding lines of one chain), and keeping the later owner of an agent
named twice (the twin writes an author's owners from a map, so an index it builds never
names an agent twice). Planted bugs caught:
the owners sorted the wrong way, or not sorted; `as_of` excluding its own day; `walk`
treating a note as seen whatever its line.

In `tests/read.rt`, for every chain, `read` with no vault and two vaults, for every
note of the index and seven other names (titles, a title in another case, missing
and empty names), over 17 spans and caps (none, single lines, a span reversed or from
line 0, past the end, at `u32::MAX`; caps of 0, 1, 2, 3, 1,000 and `u32::MAX`, one of
them saturating past the top of `u32`; with and without `detailed`): the same place,
text, `truncated`, `next`, anchors, superseded lines and lines, or the same error.
The root's extra notes are now bound too, and four more are added: one that is not
UTF-8 with CRLF line ends, an empty one, one whose last line has no line feed, and
one of blank lines; and one note is on disk only, so that its text is not bound (some
reads fail with "cannot be read", counted, and the gate test counts notes with and
without bytes). Over 5,600 reads agree (1,914 cut, 80 with replaced bytes, 32 of
empty notes), with 278 anchors, 1,192 superseded lines and 35,086 detailed lines, and
over 30,000 errors (136 of them "cannot be read"). Planted bugs caught: a text that
is not UTF-8 copied as it is, `truncated` false for a span cut to one line, anchors
past the span's end.

In `tests/links.rt`, for every chain, `links` for 767 subjects: every note by path,
with no vault, in `team/platform` and in `person/alex`, with up to four of its line
ids and a missing one; titles and missing names; and code at 7 repository ids, every anchored path,
directories and none, and every fragment and none. Each is asked in six ways (both
directions in detail, each direction alone with and without detail, neither), for
the same links, every field (kind, start, end, depth, name, anchor, author, text), or
the same error. For each answer it also compares `link_groups` by `kind`, `repo`,
`tier`, `author`, `drift` and two bad names, `link_groups_by_drift` with states of
every kind (one link short, as many and one more), and `abbreviated_anchor` and
`pin_anchor` (at whole ids of 40 and of 64 digits) on each link. Over 30,000 answers
agree, with 1,560 anchor, 5,484 relation and 3,303 evidence links; 6,675 note ends,
2,895 code ends, 582 commit ends and 195 repository ends (abbreviated commits); 6,886
texts and 9,549 authors; author groups with keys and abbreviated anchors are counted.
`links_walk`, for 4 chains, every note subject (with and without line ids) and a
seventh of the code subjects besides the bare ones, and 5 kind filters, is asked at
seven (depth, directions, detail) settings: (0, both), (1, neither), (2, both, in
detail), (3, outgoing), (4, incoming, in detail), (5, both) and (9, incoming), the
odd depths for every second subject. It gives the same links (16,055 walks, 11,542
links past depth 2); `line_texts` of every start and note end of a walk, and of the
start with no lines, line 0 and a line past the end, gives the same texts (over
56,000 texts and 152,000 `None`s). The same places, and the walk's links grouped by
author, are also handed to the gate of `person:bob`, which agrees with the twin's
(4,222 walks where it withholds a text the walk's gate gave). `json_string` agrees
with a copy of the twin's loop over characters (the twin's function is private to
its module) on every ASCII character and on strings past ASCII. The root adds
`misc/ties.md`, so that the order's last keys decide: a line that cites a note and
mentions it (two relation types to one place), one that anchors a line of a file at
two commits, and one whose write read a line of a file at two commits (two evidence
links whose ends differ only in their JSON) and a file at a commit not written in
full (an evidence link that ends in the repository). Evidence ends parse the targets
with the snapshot's configured ids at query time, so a further test binds both
crates' snapshots with other ids: two that prefix each other, in either order, a
shorter one, none, and for this crate two that are not UTF-8 among them (which the
parser is not handed; the twin's are `&str`, so it gets the UTF-8 ones). Every
chain's `links` for every subject agree, with 1,965 note, 2,260 code, 648 commit and
124 repository evidence ends. A link row's commit is stored padded with a `0` to
whole bytes, which no commit of the root needs, so a further test adds a note to a
copy of the root that anchors one file at commits of 38, 39, 40, 41, 62, 63 and 64
digits: every chain's links out of the note and into `src` agree, ending at a commit
32 times (at 39, 40, 63 and 64 digits) and in the repository 24 times (at 38, 41 and
62). Caught there: a spec and code that both leave the digits unpadded, which the proof
allows.
Planted bugs caught: relation names, paths and the last key ordered backwards;
evidence links not ordered by their ends' JSON; a control character left unescaped; a
pointer at a line resolved to the whole note; a walk reporting a link again.

In `tests/search.rt`, for every chain, with and without a word index, 23 patterns
(words in one and several words, in either case and case-sensitive, a repeated word, three words of which the notes with a carriage return or bytes not UTF-8 hold one,
blank and empty queries, words past ASCII; literals, a tag, a category, a character
past ASCII, a replacement character, and a regex) in 7 scopes (no vault, three
vaults one of which is not in the index, path globs), with the line filters of
`tests/lines.rt` in turn, limits 0, 1 and 4, with and without detail: `search`,
`search_partial` and `search_groups` by `path`, `kind`, `author` and a bad name give
the same hits (every field, the score to the bit) or the same error. For a third of
the asks, `rank_with` with budgets of 0 and 3 without partial matches, 7 with, and
100,000 with and without gives the same `stopped` and count. After `sort` and again
after `sort_by_share`, the test compares the sequence of score bits, line numbers
and word counts. It then compares rendered hits and `more` for nine pages with
and without detail, including zero and one-row limits at offsets 0 and 1.
It also checks `more` against the count of
ranked rows remaining at each offset. For a third of the asks, both crates' `matchers` agree, or fail
with the same error. A second test compares `Literal` with the twin's on needles and texts past ASCII
(the long s, the sharp s, the Kelvin sign, accents, a replacement character), in
both cases, and `partial_floor` from 0 to 6. A third hands `search_with` and
`search_groups_with` a matcher of its own (a text ending with a string) for both crates, with and without a
word index, with `regex`, `literal` and `words` patterns (so that the caller's
matchers meet the ranking by terms and the partial rescoring). 546 searches have hits: 11,500 hits (242 on titles, 568 on source lines,
10,690 on observation lines), 11,176 texts, 10,608 lines in full and 10,690 authors;
12,162 partial hits, 462 errors, 6,366 groups, 412 scans stopped at their budget and
7,264 pages with more. The caller's matchers give 812 hits and 892 groups. Planted bugs caught: a line's score with half the weight of its words, lines of
equal score ordered backwards, a partial floor rounded down, the raw-text pre-check
run on a note with carriage returns, or on one that is not UTF-8 (the test root has one
of each, `misc/crlf.md` and `misc/latin-lf.md`, beside `misc/latin.md`, which is both).

A separate paging test supplies a ranking with ties, a repeated note, a missing note
position and an unbound note. It checks empty, short and last pages, zero and maximal
limits, offsets at and beyond the end, and `more` with only an ineligible row left.
Two observations in reverse line order surround a derived note's heading, which
has no observation and must be skipped.

There are 30 tests. The codec tests of PR #56 left with the codec; `exo_notes_rt` tests
its codec against the twin's.

## Library gaps met

- `exo_vault_rt`'s `Oid::from_hex` states its round trip but not when it gives `None`,
  so an evidence end's commit is claimed to be the parsed anchor's, not to be there
  exactly when that commit is 40 or 64 hex digits.
- Ghost fields are not fields of the spec record: a lemma about `Snapshot` takes `Bound`
  as a hypothesis, and a goal finds it in `known.ranges.self-invariant`.
- `open` and `as` are reserved words in AnTT expressions.
- `exo_notes_rt`'s index lookups (`notes_of_vault`, `obs_of_note`, `rels_to`,
  `reads_with_target`, …) have no contracts, so the gate re-checks every row they give,
  and scans tables where the twin reads a span.
- A `[0u8; 32]` in code is a 32-element literal list in a goal, not `replicate 32 0`;
  the spec `zeros` is written as the literal so that `grind` matches it.
- `exo_notes_rt`'s `WordIndex` has no contracts (see open goals), and its `tokens`
  give nothing for bytes that are not UTF-8, so this crate has its own `lossy`.
- There is no `Box::leak` in the Rust dialect's std; the tests hand the twin borrowed
  documents with a named lifetime instead.

## Size and build

| | Lines |
|---|---|
| Code (`src/*.rt` without tests) | 6,361 |
| Tests (`src/tests.rt`, `src/tests/*.rt`) | 3,785 |
| Specs (`specs/*.antt`) | 666 |
| Proofs (`proofs/*.antt`) | 1,323 |

The proved `bazel build` of the crate took 5 to 25 s after an edit, with `exo_notes_rt`,
`exo_access_rt` and `exo_hash_rt` in the shared disk cache; `bazel test
//rt/crates/exo_notes_gate:exo_notes_gate_rt_test` about 20 s; `.dev` checks about 20 s.

The code is past the conventions' thousand lines, in sixteen modules; `links.rt` is
1,349, `search.rt` 1,077, `gate.rt` 1,041 and `lines.rt` 894. If it grows, the clean split is a crate for `snapshot.rt` and `gate.rt` (the
views) and one for the rest: `lookups.rt`, `words.rt` and the query modules (`read.rt`, `links.rt` and `search.rt` among them). That split needs the gate's `pub(crate)` items that `lookups.rt` uses made
public to it: the fields `snap` and `read`, `VNote`'s `id`, and `note`, `row`, `obs_at`,
`write`, `admit_v`, `admit_note`, `admits`, `copy_bytes`, `put_bytes` and the `READ_*` kinds,
and the snapshot's fields `index`, `texts` and `words` for `words.rt`.
