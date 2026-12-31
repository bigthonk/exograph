# exo_vault (native): `exo_vault_rt`

`crates/exo_vault` written again in plain Rattle, with contracts, AnTT specs
and proofs (issue #10). The Bazel target and crate are both named `exo_vault_rt`
(`//rattle/crates/exo_vault:exo_vault_rt`), so that the tests can link the Rust twin
`//crates/exo_vault` beside it. The modules, public names and behaviour match the
twin's. The differences are listed below.

SHA-256, line ids and hex come from the native `exo_hash_rt`
(`//rattle/crates/exo_hash:exo_hash_rt`), whose functions are total and carry contracts.
So every function of this crate is `#[total]`, `parse_note` included, and the checksum
contract is a statement about FIPS 180-4 SHA-256.

| Module | Holds | Contracts |
|---|---|---|
| `model.rt` | `Provenance`, `Layer`, `Fragment`, `Anchor`, `CodeLoc`, `Stamp`, `Pointer`, `Observation`, `ParsedNote` | none (data) |
| `date.rt` | `NoteDate`, the civil-day arithmetic | `NoteDate::parse` equals its spec `parse_date` and returns real dates; `days_from_civil` equals its spec; `civil_from_days` round-trips through it both ways; `text` and `first_day` equal their specs `date_text` and `first_day_text`; ranges |
| `ids.rt` | `Oid` | `from_hex` then `to_hex` gives the text back; `from_bytes`, `as_bytes`, `to_hex` equal their specs |
| `text.rt` | line counting and splitting, character helpers | `count_lines` equals its spec; `split_lines` gives `count_lines` lines, and they are its spec `text_lines` of the text; `push_padded` writes `specs.padded`; `has_at` and `find_bytes` against `MarkerAt`; `space_end` against `specs.upto specs.is_space`; bounds of `next_char` |
| `word.rt` | the `\w` table, as two arrays of range ends | `is_word_char` equals `specs.is_word` (ASCII, then membership in the table) |
| `scan.rt` | the hand-written token matchers | DATE, `\b`, the wiki-link, the stamp, `@effective`, the unsourced marker, the citation tail and the closing date match their pattern specs; every returned offset is inside the text and moves forward |
| `frontmatter.rt` | the YAML subset | `write_scalar` writes a value as itself only when `specs.PlainOk` allows, else as `specs.quoted`, and never a line break; `parse` reads a block of written fields back as their keys and values, the last of a repeated key winning (`fields`); `parse` uses at most the lines it gets; the quoted-scalar readers stay inside their text and move forward |
| `anchor.rt` | `code://` reader and writer, `LineAnchors` | `parse` equals its spec `parse_anchor`, and so do its parts (`decode`, `place_of`, `fragment_of`, `commit_marker`); the commit is 7 to 64 lowercase hex digits, a fragment comes with a non-empty path, a line span has `1 ≤ first ≤ last`; `LineAnchors::at(pos)` equals `parse_anchor` of the line from `pos`, in any order of calls; `Fragment::as_text` equals `fragment_text`, and `from_text` gives a stored fragment back from it; `encode_into`, `write_fragment` and `format_parts` write exactly their specs, and what `format_parts`, `format_code`, `format_commit`, `format_loc` and `format_anchor` write, `parse` reads back as their parts whenever they can be read back (`specs.Readable`) |
| `parse.rt` | lines, notes, rendering | the checksum is SHA-256 of the bytes; every line id has 12 characters; `lines` is `count_lines` |
| `path.rt` | which paths and names inside a vault are a note's | `is_note_path`, `is_file_name` and `is_folder_name` equal their specs (`specs/Path.antt`: `note_path`, `folder_name`) |
| `lib.rt` | the crate root: re-exports, `parse_anchor`, `parse_note` | `parse_anchor` carries `anchor::parse`'s clauses (`exact` included); `parse_note`'s checksum and line ids are the ones above |
| `differential.rt`, `*/tests.rt`, `*_tests.rt`, `testkit.rt` | tests (Rust dialect, `#![dialect(Rust)]`) | none |

## What is proved

`bazel build //rattle/crates/exo_vault:exo_vault_rt` proves every function `#[total]`: no
panic, no overflow, no index out of bounds, no division by zero, and it ends. There is
no exception: the three `#[unconfined]` wrappers of the first version are gone. That
includes the `Display` and `Debug` impls of `Provenance`, `NoteDate` and `Oid`. With
`#![total(derives)]` the derived `Clone`, `PartialEq`, `Eq`, `PartialOrd`, `Ord` and
`Debug` impls are total as well, so a crate that compares this crate's types (such as
`exo_write_rt`, with `Layer` and `Provenance`) can use `==` in total code. The one
exception is `Frontmatter`'s `Debug`, written out by hand as `#[partial]`, since
`BTreeMap`'s `Debug` is not total. It also
proves the contracts listed in this section. The crate uses no `proved = False`, no
`unproved` module and no axiom.

1. **Totality of the whole reader.** Every `while` and `loop` has an invariant and a
   measure in `proofs/Invariants.antt`. A `for` loop over a range or a slice ends
   because its iterator is finite, and it has an invariant there when a goal inside it
   needs one. So every scanner, the frontmatter reader, the anchor reader
   (`parse`, `LineAnchors`, `Fragments`), `parse_line`, `parse_text` and `parse_note`
   end on any input and never index out of bounds. That holds for arbitrary bytes,
   which `from_utf8_lossy` turns into text.
2. **Checksum and line ids** (`parse.rt`, `lib.rt`). `parse_text` and `parse_note`
   promise `checksum ≡ sha256 bytes`, with `sha256` the spec of `exo_hash_rt`
   (`Rattle.exo_hash_rt.specs.Sha256`), which that crate proves equal to FIPS 180-4.
   Every observation's `line_id` has 12 characters (`specs.Ids12`), and `parse_line`
   promises that for the observation it reads, with `line ≡ line_no`. `parse_text`'s
   `lines` is `count_lines bytes` whenever that fits a `u32`.
3. **Lines.** `count_lines(bytes) ≡ specs.count_lines bytes`, and it is at most the
   number of bytes. The spec gives one line per `\n` plus one for a last line that no
   `\n` ends, and none for empty content. `split_lines(text).len() ≡ count_lines(text)`
   (`proofs/Lines.antt`: the lines of a non-empty text are the line feeds of its body
   plus one), which was the twin's property 9 and an open goal. And the lines
   themselves: `map (λ l. l.now) (split_lines(text)) ≡ specs.text_lines text`, which
   is none for empty text, and otherwise the `pieces` between line feeds of the text up
   to `body_end` (before the `\n` it ends with, if it does), each without one last `\r`
   (`strip_cr`, the contract of `without_cr`). The loop carries the lines pushed so far
   followed by the pieces still to come, with the bytes since the last `\n` put in front
   of the first of them (`prepend`); each cut is at a `\n`, so `get` always succeeds.
4. **Dates.** `NoteDate::parse` returns only valid dates: a year below 10,000, a month
   of 1 to 12, a day of 1 to 31, and no day without a month (`specs.valid_date`).
   `days_from_civil` equals `specs.days_from_civil`, the same `i64` arithmetic (division
   toward zero) over integers. `civil_from_days` returns a month of 1 to 12 and a day of
   1 to 31 for any day count within 2^47 of the epoch, and its `round_trip` clause says
   `specs.days_from_civil` of the date it returns is the day count again. It is built
   from three helpers with range contracts: `era_of_days` (floor division by 146,097,
   remainder 0 to 146,096), `year_of_era` (year 0 to 399, day 0 to 365) and `month_day`.
   The default tactic proves the round trip from those, with no hand answer. So the
   twin's `end_unix`, which goes through `civil_from_days(days_from_civil(..) + 1)`,
   gives the same value as this crate's `days_from_civil(..) + 1`.
   The ranges stay: `days_from_civil` stays within 2^29 days for a year within 2^20 of
   0, and `start_unix`, `end_unix`, `day_after` and `from_unix` cannot overflow.
   The other direction holds too (`civil_from_days`'s `inverse` clause): for a real
   date (`specs.real_date`: a month of 1 to 12 and a day the month has, leap years
   included) with a year within 2^20 of 0, `civil_from_days(days_from_civil(y, m, d))`
   is `(y, m, d)`. Each helper carries its own `inverse` clause (`era_of_days` gives the
   era and day of era back, `year_of_era` the year of era and day of year,
   `month_day` the month and day); `proofs/Dates.antt` holds the arithmetic lemmas.
   `NoteDate::parse` (through `parse_bytes`) equals `specs.parse_date`, which reads the
   reference's steps: four, seven or ten bytes, a year of four digits, `-` and a month
   of 1 to 12, `-` and a day the month has (`specs.days_in_month`). So a date it returns
   is a real one (`real` clause), and its width (4, 7 or 10) is the length of its text.
5. **Anchors** (`specs/Anchors.antt`). `anchor::parse(text, repo_ids)` equals
   `specs.parse_anchor (λ s. s.now) repo_ids text`, a function on bytes:
   - `code://`, then the token up to the first whitespace character
     (`specs.space_at` lists the UTF-8 forms of the 25 `char::is_whitespace` code
     points; `differential::anchor_tokens_end_at_whitespace_at_every_code_point`
     checks the list at every code point);
   - the last `@` followed by at least 7 lowercase hex digits (`commit_marker`), and
     `None` past 64 of them;
   - the split at the first `#`; percent-decoding (`decode`, where an escape is `%` and
     two hex digits of either case) and UTF-8 (`decoded`); the empty-segment rule
     (`empty_segment`); the longest configured id that the place starts with on a
     whole segment (`longest_id`, a left fold over `repo_ids` like the code's loop), or
     else the first three segments (`segments_end`); the slashes after either;
   - the fragment: `None` with an empty path, a line span when the raw text has the
     form `L<digits>` or `L<digits>-L<digits>` (`line_span`, `number` with the `u32`
     bound), else a decoded symbol.
   `decode`, `decode_bytes`, `place_of`, `fragment_of`, `line_span`,
   `looks_like_line_span`, `number` and `commit_marker` each carry their own exact
   clause. Every `get` that `parse` makes is shown to succeed: the proofs in
   `proofs/Anchor.antt` find a character boundary at each cut (after `code://`, at
   whitespace, at the `@`, at the `#`, after the last digit). The clauses that came
   before stay: the commit is 7 to 64 bytes, every one a lowercase hex digit
   (`specs.is_lower_hex`, exo_hash_rt's spec); a fragment comes only with a non-empty
   path; and a `Fragment::Lines(first, last)` has `1 ≤ first ≤ last`.

   `LineAnchors::at(pos)` answers the same: at every character boundary `pos` of the
   line, `result ≡ specs.parse_anchor (λ s. s.now) repo_ids (drop pos line)`, whatever
   was asked before. The reader keeps the last token it read (`Token`), under a ghost
   invariant `specs.Cached line token`: `TokenOk` says where the token starts and ends
   (`upto is_space`), that its marker is `commit_marker` of the token, that the cached
   first `#` and `//` (`FirstOk`) are the first ones at or after the offset stored with
   them, and that its `Fragments` describe the fragments that end at the marker
   (`FragmentsOk`): the `#` they start after, a `plain_from` with that `#` or a byte
   outside `[0-9L-]` just before it (the code takes the start of the run of `[0-9L-]`
   before the marker), the `#`s it lists, each with where the decoded bytes after it
   start (`HashesOk`: they are the decoded bytes of the text after it), and which
   suffixes of the decoded bytes are UTF-8 (`SuffixesOk`). A `#` that is not listed
   only sends the reader to `fragment_of`. A cached token is reused only when the
   asked start lies inside it, and a cached `#` or `//` only when the asked offset lies
   between the offset it was searched from and it; otherwise the reader reads again.
   So no order of calls is assumed. In increasing order the cost stays about the length
   of the line, but that is not proved: the specs would also accept a cache that lists
   fewer `#`s or a smaller `plain_from`. The twin's `line_cost_tests` check the cost. `proofs/Reader.antt` shows that a search that starts later finds
   the same `#`, `//` and whitespace, and that the marker of a later part of a token is
   the same marker (`marker-drop`); `proofs/Suffixes.antt` shows that a suffix is UTF-8
   exactly when the character its first byte announces (`announced`) is whole and
   UTF-8 and the rest is too (`utf8-step-good`), that a listed `#` sees the decoded
   bytes of the text after it, and that a text holding a byte outside `[0-9L-]` is no
   line span (`nonplain-span`), which is why a fragment that starts before `plain_from`
   is a symbol.
6. **The scanners against their patterns** (`specs/Patterns.antt`, `specs/Scans.antt`).
   The specs say, by byte position, which spans each regex can match when anchored at
   a position, and for the `last_*` scanners which match `captures_iter` keeps.
   - `DATE` = `[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?` (`specs.DateAt`): `date_len`
     returns a length that DATE matches (`matches`), and no match is longer
     (`longest`). Every DATE in a stamp, an `@effective`, a citation or a closing
     date is read through it.
   - The wiki-link `\[\[([^\[\]]+)\]\]` (`specs.WikiAt`): `wiki_at` returns the end of
     the match at a position (`matches`), and `None` only when there is none
     (`complete`). `next_wiki` returns the leftmost match at or after `from`
     (`matches`, `first`), and `None` only when there is none (`complete`). That is
     what the reference's `captures_iter` gives, since the pattern has at most one
     match per start.
   - `\w` (`specs.is_word`): ASCII letters, digits and `_`, or a code point in one of
     the 792 ranges of `word::WORD_FIRST` / `WORD_LAST`. `is_word_char` equals it. The
     spec names the table, so the proof does not say the table is right: that is
     tested. `differential::word_characters_agree_at_every_code_point` compares it
     with the twin's `WORD_RANGES` (`regex-syntax`'s `PERL_WORD`) at every code point,
     through the `\b` after `@effective:2026`.
   - `\b` after a word character (`specs.WordEnd`): the end of the text, or a first
     character there (`IsFirst` of the UTF-8 decoding) that is not in `\w`.
     `word_ends_at` returns true exactly then (`sound`, `complete`).
   - `(DATE)\b` (`specs.DateEnd`): `date_then_boundary` returns the longest DATE that
     a boundary follows (`matches`, `longest`), and `None` only when there is none
     (`complete`). That is the engine's choice: it gives parts of DATE back until a
     boundary follows.
   - The citation tail `^(?: @(m[0-9]+)\b| @(DATE)\b| (p\.[0-9]+)\b)`
     (`specs.CiteAt`): `citation_at` returns a captured span the pattern allows
     (`matches`) and `None` only when it allows none (`complete`). A date must be a
     real one, as the reference then parses it (`specs.RealDateEnd`).
   - The closing date `\((DATE)\)$` (`specs.ClosingAt`): a date `closing_date` returns
     closes the text in brackets (`matches`), and when the pattern matches the result
     is that date parsed (`value`).
   - The three `last_*` scanners: `last_stamp` (`specs.LastStamp`), `last_effective`
     (`specs.LastEffective`) and `last_unsourced` (`specs.LastUnsourced`). Each pattern
     starts with a fixed marker. `specs.FindLast` walks the text as `captures_iter`
     does: at each start, either no match (no marker, or no match after it), or the
     match there, after whose end the walk goes on. It keeps the value of the last
     match that has one. A match is given as a relation (`Match start end reading`),
     and each pattern here matches at most one way at a start. The stamp
     (`specs.stamp_rest`) and the bracket form of `@effective`
     (`specs.effective_bracket`) are functions of the start, since none of their parts
     gives anything back. The colon form (`specs.EffectiveColon`) is the longest DATE
     that a boundary follows. The unsourced place (`specs.unsourced_rest`) runs to the
     first `)`, and is kept trimmed (`str::trim`'s `Trims`) when that is not empty.
     A stamp's or a period's value is `none` when a date is not real
     (`specs.parse_date`), and the walk then keeps what it had.
   - `text::has_at` and `text::find_bytes` against `specs.MarkerAt`: `find_bytes`
     returns the first occurrence at or after `from` and `None` only when there is
     none.
7. **Ids.** `Oid::from_hex(h)` returning `Some(o)` means `o.to_hex() == h`: `from_hex`
   promises `hex (oid_bytes o) ≡ h` (from `exo_hash_rt::hex_decode`'s `round_trip`
   clause and the copy loop of `from_bytes`), and `to_hex` equals
   `hex (oid_bytes self)`.
8. **Numbers and dates as text** (`specs/Write.antt`). `text::push_padded(out, value,
   width)` appends `specs.padded width value`: `value` in decimal with at least `width`
   digits, zeros in front, which is what `format!("{value:0width$}")` writes, and with
   `width` 0 what `value.to_string()` writes. The spec counts the digits with `width`
   (one for 0) and writes each with `decimal`, from the place of the first one down.
   With it, `NoteDate::text` equals `specs.date_text` (`YYYY`, `YYYY-MM` or
   `YYYY-MM-DD`), `NoteDate::first_day` equals `specs.first_day_text` (a missing month
   or day as 1), and `Fragment::as_text` equals `specs.fragment_text` (`L<first>`,
   `L<first>-L<last>` when the two differ, or the symbol's name). These hold for every
   value of the fields, not only for dates that `parse` returns.
9. **Offsets.** Every scanner in `scan.rt` and `frontmatter.rt` that returns an offset
   into the text it is given is proved to return one inside that text (`key_colon` and
   `trailing_backslashes` got their clauses in this version), and the loops that call
   them always move forward. `frontmatter::least_indent` is not one of them: it returns
   the least indentation over several lines and has no bound clause. Its one use,
   `line.get(indent..)` in `block_scalar` (as in the twin), falls back to `trim_start`
   when the indent is not a character boundary of the line. It never passes the end of
   the non-blank lines it is applied to, since it is at most each one's indentation.
10. **The anchor round trip** (`specs/Format.antt`, `proofs/Format.antt`). The writers
    say exactly what they write, and `parse` reads it back.
    - **What is written.** `encode_into(text, hash, out)` appends `specs.encoded hash
      text`: the characters of the text (`characters_of`, from std), each as its UTF-8
      bytes, escaped as `%` and two uppercase hex digits (`escape_all`, written by
      `push_escaped`) when it is whitespace, `%`, or with `hash` `#` (`escaped`).
      `write_fragment` appends `#` and `specs.fragment_raw` (a line span as
      `lines_text`, a symbol as its encoded name with the `L` of a name that reads as a
      line span written `%4C`, `symbol_raw`). `format_parts` writes `code://`, then
      `specs.body_raw` (the repository id, and with a path `/`, the path and the
      fragment), then `@` and the commit (`written`).
    - **What reads back.** `format_parts`'s `reads_back` clause: for any configured ids
      and parts that `specs.Readable` allows, `specs.parse_anchor` of what it wrote is
      `Some` of an anchor holding those parts, with the whole text as `raw`. Readable
      means: the place (`place_text`: the id, or the id, `/` and the path) has no empty
      segment and `place_in` cuts it into this id and path (with `known` saying whether
      the id is configured); a fragment comes after a path and is a symbol with a name
      or a line span from 1 with its first line at most its last; and the commit is 7
      to 64 lowercase hex digits. `format_code`, `format_commit` and `format_loc` carry
      the same clause with the commit `Oid::to_hex` writes (`specs.PlaceOk`: Readable
      without the commit, since 40 or 64 lowercase hex digits always pass), and
      `format_loc` with the fragment it picks (`specs.loc_fragment`: the symbol when it
      has a name, else the line span). `format_anchor` carries it for an anchor's own
      parts.
    - **The stored form.** `Fragment::from_text` equals `specs.fragment_from` (a usable
      line span, else a symbol), and its `back` clause gives back any fragment `f` that
      is stored (`specs.Stored`: a line span from 1 with its first line at most its
      last, or a symbol whose name is no usable line span) from `fragment_text f`, what
      `as_text` writes (`stored-back`).
    - **Why** (`proofs/Format.antt`, `reads-back`). No encoded character holds
      whitespace or (in the place) `#`: an escaped one is ASCII, and the UTF-8 bytes of a
      character that is not whitespace match no line of `space_at` (`char-space`), so
      the token is the whole text and the first `#` is the fragment's. Decoding undoes
      the encoding (`decode-encoded`). The commit's `@` is the last marker, since only
      hex digits follow it (`marker-commit`). `number` reads back what `padded 0`
      writes (`padded-number`, in `proofs/Write.antt`, through `decimal-snoc`: the
      digits of n are those of n / 10 and then n % 10), so a line span reads back, and
      a symbol's `%4C` decodes to its `L` after the reader has decided that the
      fragment is no line span (`symbol-back`).
    - **What is not stated.** That `format_anchor` of an anchor `parse` returned reads
      back as that anchor without assuming `Readable`; it does (the place `parse`
      decoded is cut the same way again), but the proof that `place_in`'s parts put
      together give the place back is not written. And the clauses take the ids as
      texts (`λ s. s`), where `parse` takes `&[&str]` (`λ s. s.now`); see the library
      gaps.

11. **The frontmatter round trip** (`specs/Frontmatter.antt`, `proofs/Frontmatter.antt`).
    `write_scalar` says how it writes, and `parse` reads a block of written fields back.
    - **What is written.** `write_scalar(value)` returns `w` with `specs.Writes value w`.
      `Writes` is a relation, wider than what `write_scalar` picks (it also quotes some
      values that would read back plain, such as `true`): either `w` is the value
      itself and the value is `PlainOk` (its first byte is none of
      `# [ { | > " ' & * !`, it is non-empty and has no white space at either end,
      holds no ` #` or tab-`#` comment, is no null word (empty, `~`, `null`, `Null`,
      `NULL`) and has no line feed or carriage return), or `w` is
      `specs.quoted value`: `"`, each character as `quote_char` writes it (`\"`, `\\`,
      `\n`, `\t`, `\r`, another control character as `\u` and four lowercase hex
      digits, any other as its UTF-8 bytes), and `"`. Its `one_line` clause says `w`
      has no line feed or carriage return.
    - **What reads back.** `parse`'s `fields` clause: for fields `fs` whose keys are
      `key_ok` (visible ASCII without `:`, not starting with `#`, `-`, `"`, `'` or `.`)
      and whose written values are written as `specs.Writes` allows (as `write_scalar`
      writes them, for one; `specs.FieldsOk`), lines `---`, then `key: written` for
      each field, then `---` and anything give a
      `Frontmatter` whose `lines` is the number of fields plus two and whose `values`
      hold, for every key, the value of the last field with that key, as
      `Value::Scalar` (`specs.last_value`), and nothing for any other key.
    - **Why.** `block_end` finds the closing `---` after the body, since no field line
      starts with `-` or `.`. `read_keys` reads one field a line: `split_key` cuts at
      the first `: ` (a key has no `:`) and trims both sides to what was written
      (`trims_unique`: `str::trim` leaves one text); the next line starts with a
      visible byte, so `continuation_end` takes no continuation line; a plain value is
      its own scalar (`strip_comment` keeps it, it is no null word); and
      `double_quoted` reads `specs.quoted value` back as `value`, one character a
      turn (`quoted-view`, `char-view`: an escape is `\` and one letter that
      `simple_escape` maps back, a control character is `\u` and four digits that
      `numeric_escape` reads back as the code, any other character is itself). Each
      `insert` puts the key's value in the map (`lookup-altered`, from the map's
      `Alters` clause and `text_total`).
    - **What is not stated.** The round trip of the text: that `split_lines` of a
      rendered block gives these lines. The parts are there (`split_lines`'s
      `text_lines` clause, and `write_scalar`'s `one_line`), but their composition is
      left to the caller. Values other than scalars (lists, block scalars), comments,
      and blocks that `write_scalar` did not write are read as the twin reads them and
      checked only by the tests.

The proved contracts are not vacuous. Each one was checked by planting a bug or a false
clause and watching the build fail:

- first version: month 13 in `NoteDate::parse`, `g` in `hex_val` (now exo_hash_rt's),
  the last line dropped in `count_lines`;
- this version: `round_trip` against `days + 1`; a line id of 13; the checksum of the
  text instead of the bytes; the commit taken from the `@`; `fragment_of` without its
  `first > last` check; `date_len` taking `2026-06-1` as ten bytes; `date_len`
  returning 4 where 7 matches; `wiki_at` with an empty inner text; `next_wiki`
  skipping a position; `wiki_at` refusing a position; `split_lines` dropping a last
  byte that is not a line feed; `as_bytes` returning 19 bytes; `from_bytes` copying
  zeros;
- the scanner version: `specs.real_date` allowing a day one past the month's end;
  `march_year_days` of 366 for every year; `parse_date` allowing day 31 in every
  month; `parse_date` dropping the year's last two digits; the stamp name without
  `-`; the stamp's closing `)` as `(`; `[^)]` as `[^(]`; the closing `)` of the
  bracket form of `@effective` as `(`; the colon form taking the shortest date; an
  open period read as closed at its start; the citation's `p` as `q`; `\b` before a
  word character; `ascii_text` reading one byte too many; `keep` forgetting what was
  found;
- the anchor version: a whitespace byte of `space_at` off by one; the fragment read
  from the `#` instead of after it; `hash_at` looking for `@`; 64 commit digits
  refused; the commit taken from the `@`; a path of one byte refused instead of an
  empty one; `space_end` stopping one byte early; the token cut at the length of the
  whole text;
- the line-reader version: a cached token reused for a start before it; a cached `#`
  reused for an offset before the one it was searched from; the cached fragments
  trusted at `plain_from` itself; the empty suffix of the decoded bytes marked as not
  UTF-8; a `#` listed one decoded byte late; `is_utf8_after` reading the suffix at the
  `#` instead of after it; `without_cr` looking at the first byte; `split_lines`
  starting the next line at the `\n`; `specs.body_end` keeping a last `\n`;
- the writer version: `specs.padded` padding with spaces; `specs.width_n` counting 9
  as two digits; `push_padded` writing one zero too few, and missing a digit at each
  power of ten; `NoteDate::text` writing `/` before the day; `first_day` writing the day
  plus one; `write_lines` writing `L5-L3` as `L5`;
- the round-trip version, each in the code and its spec together where both say it: `%`
  left plain; a symbol's `L` written `%4D`; the hex digit A written as `@`; `#` left
  plain in the path; and in the clauses alone, a line span from 0, an empty segment or
  a commit of 6 digits allowed; `format_loc` preferring an empty symbol; a stored line
  span from 0; `from_text` refusing a one-line span;
- the frontmatter version: a tab quoted as `\v` and a carriage return left raw in
  quotes (each in `push_quoted` and `quote_char` together); `parse` counting one line
  too many; `numeric_escape` reading hex digits in base 10; `one_line` missing a
  carriage return; and in the spec alone, the first of a repeated key winning. Each
  made the build fail. One more,
  for the test: a `\w` range ending one code point early made
  `word_characters_agree_at_every_code_point` fail.

## Deliberate differences from the twin

Each one is behaviour-preserving, and the differential tests check that.

- **`exo_hash_rt`** instead of `exo_hash`: the same functions, total and with
  contracts. The tests still check checksums and line ids against the Rust-dialect
  `exo_hash` (`test_deps`).
- **`parse_text`** builds the observation, pointer and anchor lists as locals and moves
  them into the note at the end, where the twin builds the note first and pushes into
  it. The note is the same. The loop invariant then needs to speak only of the list.
- **`civil_from_days`** is split into `era_of_days`, `year_of_era` and `month_day`,
  with the twin's arithmetic in each.
- **`NoteDate::end_unix`** computes `days_from_civil(y, m, d) + 1` instead of going
  through `civil_from_days`. The `round_trip` clause makes the two equal.
- **`scan::next_wiki`** tries `wiki_at` at every position from `from`, where the twin
  first looks for `[[`. `wiki_at` gives up at once without `[[`, so the matches and the
  cost are the same. `wiki_at` checks `[[` and `]]` with `byte_at` instead of
  `has_at`.
- **`text::split_lines`** reads the bytes by index and stops before a last `\n`, where
  the twin calls `strip_suffix('\n')`. The lines are the same.
- **`Oid::from_bytes`** copies with a `while` loop.
- **`text::next_char`** returns a character and the offset after it, and refuses an
  offset that would not move forward or would leave the text. Neither refusal can
  happen, because a character is one to four bytes. The quoted-scalar readers use it
  so their loops can be shown to move forward. `numeric_escape` steps by it, which is
  the twin's `at + 1` since a hex digit is one byte.
- **`frontmatter::flow_list`** ends each item with `if pos <= item_start { pos =
  item_start + 1 }`. This never changes anything, because every item reads at least
  one byte, but the proof cannot see that without a contract tying `body.get(pos..)`
  to character boundaries.
- **Saturating and checked arithmetic** stands in where the twin relied on lengths
  being small: `scan::byte_at` uses `saturating_add`, `anchor::number` uses checked
  arithmetic, and `text::indent_of` uses `saturating_sub`. On every input these give
  the twin's values.
- **`NoteDate::text`, `NoteDate::first_day` and `anchor::write_lines`** write their
  numbers with `text::push_padded`, where the twin writes them with `{:04}` and `{:02}`
  (`write!` in its `Display`, `format!` in `first_day`) and `u32::to_string`. The text
  is the same (`push_padded_writes_what_format_writes` compares `push_padded` with
  `format!`), and `first_day` reads the month and day itself instead of through
  `first`.
- **The anchor writers** are split so that their contracts can be stated and used:
  `encode_into` escapes a character's bytes with `push_escaped`, an index loop, where
  the twin loops over the bytes inline; `format_parts` calls `write_parts`, which holds
  the twin's body, so that its `reads_back` clause can use `write_parts`'s clauses; and
  `Fragment::from_text` calls `read_fragment` the same way. The text written is the
  same.
- **No `.to_string()` on `&str`**: it uses `String::from`. Rattle's blanket
  `ToString` goes through `Display`, whose totality is a goal of its own (see the
  library gaps).
- **`Frontmatter`'s `Debug`** is written out (`debug_struct` with the two fields)
  instead of derived, so that it can be `#[partial]` under `#![total(derives)]`. The
  text is the derived one; the differential tests compare it with the twin's.
- **`text::find_whitespace`** goes through `text::space_end`, which looks the bytes up
  in a table of the whitespace characters' UTF-8 forms (`space_at`), where the twin
  loops over `char_indices` and asks `char::is_whitespace`. Only its tests call it
  now: `parse` and `LineAnchors` call `space_end` themselves.
- **`anchor::parse`** reads bytes where the twin calls `str` methods:
  `starts_with_bytes` and `get(7..)` for `strip_prefix(SCHEME)`, `space_end` for
  `find_whitespace`, `hash_at` for `split_once('#')`, and `get(..end)` then
  `get(at + 1..)` for the raw text and the commit. `place_of` finds the id with
  `longest_id`, an index loop with `starts_with_bytes`, and trims slashes with
  `slashes_end`, where the twin uses `strip_prefix` and `trim_start_matches('/')`. The
  fragment readers (`all_digits`, `number`, `line_span`, `dash_l`) work on bytes.
- **`LineAnchors`** keeps one `Token` (start, end, marker, the first `#` and `//` with
  the offset each was searched from, and the `Fragments`) where the twin keeps the
  fields loose (`token_end`, `marker`, `hash`, `slashes`, `fragments`) and trusts its
  caller to ask in increasing order. A cached token, `#` or `//` is reused only when
  the asked offset lies where the cached search covers it, so an out-of-order call is
  answered as `parse` answers, not from stale fields. `at` answers through
  `Token::answer`, which follows `parse`'s steps on offsets in the line;
  `read_after_scheme` is `parse` after `code://`, and the `get`s of
  `Token::answer` and of the cache fall back to it instead of `?`, which keeps the
  proof free of boundary arguments there (`at`'s `get(7..)` after `code://` keeps
  its `?`). `is_utf8_after` uses `checked_add` where the twin adds 1, and
  `utf8_suffixes` asks `utf8_bytes`, a `match` on `str::from_utf8`, instead of
  `from_utf8(..).is_ok()`. `Fragments` also records the `#` it was read after
  (`base`).
- **`text::without_cr`** checks the last byte and cuts with `get(..n - 1)`, where the
  twin calls `strip_suffix('\r')`. The line is the same.
- **The twin's comment on `escape_at` is wrong**: it says an escape that ends the text
  stands for itself, but its code, like this crate's, checks only `i + 2 < len` and
  decodes it (`%41` is `A`). This crate's comment says what the code does.
- **`reads_as_another_type`** compares words with `eq_ignore_ascii_case` instead of
  allocating `to_ascii_lowercase()`.
- **`word::WORD_RANGES`**, a table of pairs, became two arrays, `WORD_FIRST` and
  `WORD_LAST`, so that a spec can name them (an array of tuples cannot be imported into
  a spec). `is_word_char` tries the ranges one by one instead of by halves, so that it
  equals the table's membership whatever the order. `is_word_char` is asked only of
  the character after a date or a number, and it tries the table only when that
  character is not ASCII.
- **`scan::word_ends_at`** reads the character at `at` with `text.get(at..)` and
  `chars().next()`, and returns false when `at` is inside a character or past the end, where the
  engine never looks (a date or a number ends with an ASCII digit inside the
  text).
- **`text::has_at`** compares byte by byte in a loop instead of `get` and `==` on
  slices, which carries `MarkerAt` across the loop.
- **`scan::citation_at`** checks its bytes with `byte_at`, and its two forms go through
  `number_then_boundary` and `real_date_then_boundary`.
- **`scan::stamp_at`** is split into `stamp_at` and `stamp_date`, with the runs read by
  `name_end_from` and `hex_end_from`, and the name and id copied by `ascii_text`.
  `last_unsourced` finds the `)` with `close_from`; `blanks_end` is a `while` loop over
  `is_blank`.
- **Dates inside a text** are parsed with `scan::date_in(bytes, from, to)`, which calls
  `NoteDate::parse_bytes` on `bytes[from..to]`, instead of `NoteDate::parse` on a
  `&str` part. `parse` itself calls `parse_bytes` on its bytes.
- **`==` on enums** (`LineKind`, `Layer`) became `match`. Derived `PartialEq` leaves
  `eq-ends` / `eq-allowed` goals in total code.
- **`Frontmatter::empty()`** and **`ParsedLine::empty()`** stand in for the twin's
  `Default`, with the contracts `lines ≡ 0` and `observation ≡ None`.
- **The frontmatter reader and writer** carry byte-level fast paths and a few checks
  that cannot fail, so that their proofs need no UTF-8 reasoning:
  - `is_blank` returns false at once when the first byte is visible ASCII;
    `starts_with_space_or_tab` and `strip_comment` look at the first byte;
    `closes_the_block` returns true for `---` and false when the first byte is not
    `-` or `.`; `opens_the_block` returns true for `---`. Each gives what the full
    test gives.
  - `parse` is split into `block_end` (the closing line) and `read_keys` (the loop
    over the body), with the twin's code in each. `split_key` trims with
    `trim_exact`, which is `str::trim` with a contract on its result.
  - `plain_scalar` and `join_folded` return at once when there is no continuation
    line, and `plain_scalar` ends in `plain_value` (the null-word test). The value is
    the same.
  - `numeric_escape` computes `code * 16 + digit` with `wrapping_mul` and
    `wrapping_add`, where the twin writes `(code << 4) | digit`. With at most eight hex
    digits neither wraps, and the value is the same.
  - `write_scalar` asks `plain_safe`, which is the twin's test with four more that the
    twin's tests imply: `starts_plain`, no tab-`#`, no null word, and `one_line` (a
    tab, a line feed and a carriage return are control characters, which the twin's
    test refuses; a null word reads as another type, starts with `~` or is empty).
    `quote` writes each character with `push_quoted`, and `push_code` writes the four
    hex digits with `lower_digit` where the twin uses `format!("{:04x}")`; it is asked
    only of control characters, which are below U+00A0, so it writes the same four
    digits.
- **Test helpers** carry `#[unconfined]` because they call the Rust-dialect twin. The
  two loops over day counts in the date tests first assert the contracts' input
  ranges. Every value in those tests is well inside them.

## Open goals

These are not stated as contracts. The differential tests check each one against the
twin.

1. **The rest of the YAML subset.** `parse` has a functional contract only for blocks
   of `write_scalar` fields (`fields`). Lists, block scalars, continuation lines,
   comments and single-quoted scalars are checked by the tests and the differential
   tests only.
2. **The relation head** `^([a-z][A-Za-z0-9_]*) \[\[[^\[\]]+\]\]`
   (`scan::relation_type`) has no pattern spec yet. It is one anchored match, so it
   should take a clause like `wiki_at`'s.
3. **Line ids beyond their length.** That a line id is the first 12 hex digits of the
   SHA-256 of the line's body holds by construction (`exo_hash_rt::line_id`), but
   `exo_hash_rt::line_body` has no `ensures` and `line_id` promises only its length, so
   no clause here can say more than `length ≡ 12` (see exo_hash_rt's NOTES, "Not
   specified").

## Library gaps met

- **`ToString` for `&str` goes through `Display`.** That leaves `fmt-total_if` goals
  in total code. `String::from(&str)` has no such goal.
  (Search: `rg "fn to_string" library/std/src/string.rt`.)
- **`get_elem?` is not in scope in a clause.** `specs/Patterns.antt` names it `byte`
  so that `scan::byte_at` can promise `result ≡ specs.byte bytes.now (at + k)`.
- **`exo_hash_rt::line_body` has no contract** (another stream's crate), which caps
  open goal 3.
- **An array of tuples cannot be imported into a spec**, only arrays of integers, so
  the `\w` table became two arrays (see the differences).
- **`grind` unfolds `ranges_below 792`** and runs out of steps, so the `\w` proofs move
  facts across it with `subst` (`proofs/Word.antt`).
- **`specs.slice` and `specs.str` in a clause resolve to this crate's specs**, not
  std's, so `specs/Patterns.antt` re-exports std's `IsRange` and `between` as
  `TextRange` and `bytes_in`.
- **`String::from_utf8_lossy` returns `CowStr`**, so `parse_note` calls `.as_ref()`.
- **A clause cannot quantify over a type** (`(S : Type 0) → …`) without the function
  taking a level parameter, so the `reads_back` clauses take the configured ids as
  texts (`ids : List (List ℕ)`, read with `λ s. s`), where `parse`'s spec takes them
  as `&str` values (`λ s. s.now`). `proofs/Format.antt`'s `reads-back` is stated for
  any type and reading function.
- **`body.get(pos..)` and character boundaries.** The `str` contracts say what `get`
  gives, but a loop cannot easily carry "this offset is a character boundary". That is
  why `next_char` re-checks its result and `flow_list` has its guard.

## Tests

`bazel test //rattle/crates/exo_vault:exo_vault_rt_test` runs 120 tests:

- **The twin's 103 tests**, ported. Each `#[test]` also carries `#[unconfined]`.
  `parse_note_impl` becomes `parse_note`, and `Default` becomes `empty()`. Checksums
  and line ids are compared with the Rust-dialect `exo_hash`.
- **2 pattern tests** (`src/scan/tests.rt`) check `date_len` and `next_wiki` /
  `wiki_at` against the two patterns written out by brute force (every start, every
  end), on every text of up to 10 bytes over `1`, `-`, `x` and of up to 8 bytes over
  `[`, `]`, `a`, at every position up to one past the end. The twin's `scan` module is
  private, so these compare with the regexes' definitions rather than with the twin.
- **1 writer test**: `push_padded` against `format!("{value:0width$}")` for every
  power of ten below `u32::MAX` and its neighbours, and other values, at every width
  up to twelve (`src/text/tests.rt`).
- **1 round-trip test**: `format_code`, `format_anchor` and `format_commit` then
  `parse`, with each of the 25 whitespace code points, `%`, `#`, `@`, `/`, `L`, `-` and
  a two-, three- and four-byte character inside the path, inside a symbol and as its
  first letter, and two line spans, under a configured and an unknown repository
  (`src/anchor/tests.rt`).
- **1 frontmatter round-trip test**: every value of up to three characters over
  `a`, space, `"`, `\`, line feed, tab, carriage return, U+0001, U+0085, `#`, `:`,
  `-`, `é`, `'` and `~` (3,616 values), written with `write_scalar` under a repeated
  key and another key, reads back with `parse` as written, the last of the repeated
  key winning, in five lines (`src/frontmatter/tests.rt`).
- **2 reader tests**: `LineAnchors::at` against `parse` at every offset of five lines
  of many anchors and fragments, asked in increasing, decreasing and shuffled order
  (`src/anchor/tests.rt`); and `split_lines` against the reference split (without
  one last `\n`, at `\n`, without one last `\r`) on every text of up to six
  characters over `a`, `\n`, `\r` and `é` (`src/text/tests.rt`).
- **10 differential tests** (`src/differential.rt`) compare the `Debug` output of this
  crate and of the twin `exo_vault::` on the same inputs:
  - the fixture vault, as notes and as lines, under four repository sets;
  - 1,500 generated lines per repository set, built from 64 pieces;
  - 300 generated notes, under the same four repository sets;
  - mutated fixture bytes, under the same four repository sets;
  - an anchor grid with `LineAnchors` at every offset, plus the anchor writers;
  - 1,000 random frontmatter blocks, plus `write_scalar`;
  - dates (parse, text, `first_day`/`day_after`/`start_unix`/`end_unix`, odd field
    values, the civil round trip, `from_unix`);
  - ids, `count_lines`, `split_lines`, `file_stem`, `Layer::of_path`, and observation
    and relation rendering;
  - `\w` at every code point (U+0000 to U+10FFFF), as the `\b` after
    `@effective:2026` decides it. It makes the tests take about 4 s instead of 2 s;
  - the end of an anchor's token at every code point: `code://r/a/b/p{c}q@4f2a9c0d`
    is an anchor exactly when `c` is not whitespace.

## Size and build

| | Lines |
|---|---|
| Code (`src/*.rt` without the tests; it includes the 792-range `\w` table) | 4,983 |
| Contract clauses (`requires` / `ensures`) in that code | 322 |
| Specs (`specs/*.antt`: anchors 356, scans 219, frontmatter 190, anchor writers 172, patterns 163, dates 149, numbers and fragments as text 65, the rest 96) | 1,410 |
| Proofs (`proofs/*.antt`: hand answers and ruleset 2,443, the frontmatter round trip 683, the anchor round trip 667, invariants 501, anchors 357, the line reader 241, UTF-8 suffixes and spans 228, the `FindLast` walk and runs 146, numbers 122, lines 90, dates 58, words 51, line ids 10) | 5,597 |
| Tests (ported tests, the pattern, reader, writer and round-trip tests, and `differential.rt`) | 4,650 |

With Rattle std, `exo_hash_rt` and the twins in the shared disk cache, from `rattle/`:

- `bazel build //rattle/crates/exo_vault:exo_vault_rt` takes about 15 to 30 s once its
  dependencies are cached; checking the crate's theorem is one action of about 10 s.
- `bazel test //rattle/crates/exo_vault:exo_vault_rt_test` takes about 40 s, with about 4 s
  running the tests.
