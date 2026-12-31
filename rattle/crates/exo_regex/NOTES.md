# exo_regex_rt

The native Rattle rewrite of `rust/crates/exo_regex` (issue #10): the same regular
expressions, the same matches, the same error text, built only by Rattle. The Bazel
target and crate name are `exo_regex_rt`, so that the differential tests can link the
Rust-dialect twin `//crates/exo_regex` beside it.

The twin's `NOTES.md` describes the syntax, the differences from the `regex` crate, the
limits and the speed; all of it holds here unchanged. This file says what is different:
which parts are plain Rattle with contracts, what is proved, and what is not.

## Layout

The crate mixes the two dialects, as Rattle allows (`tests/dialect/README.md`). Its root,
`src/lib.rt`, is plain Rattle, so the crate is confined: no function in it does IO, and
confined callers (such as `exo_mcp_rt`) can call it. The parser, the lowering, the
compiler and the matcher are plain Rattle with contracts, and everything they call is
plain Rattle too: the class sets, the Unicode lookups, the syntax tree's helpers and the
error constructors are `#[total]`, with no contract beyond that but for the word
characters (property 20). Every function from
the text of a pattern to its matches is `#[total]`, `Regex::new` included. The error
type is plain Rattle too, and its text (`Error::text`, what `Display` writes) is
`#[total]`; the constant tables and `Debug` for the trees (`show.rt`) are plain Rattle
too, and so is `==` on the trees (`equal.rt`): `#[total]`, with a spec of `eq` and the
proof that it is an equivalence. Only the tests are in the Rust dialect
(`#![dialect(Rust)]`: proved free of undefined behaviour and of IO, no contracts), since
they call the twin.

| File | Dialect | What |
|---|---|---|
| `src/lib.rt` | plain, contracts on the search methods, `Match`, `find_iter` | the public API, as in the twin |
| `src/compile.rt` | plain, contracts | the Thompson construction, the checker that reads the code back, `first_bytes`, the ASCII table |
| `src/vm.rt` | plain, contracts | the Pike VM: `search`, `search_counted`, `add_thread`, the thread sets, assertions, class lookup |
| `src/utf8.rt` | plain, contracts | `decode`, `char_before`, `is_continuation`, `next_boundary` |
| `src/ranges.rt` | plain, contracts | binary searches over range tables, a table kept as two arrays (`in_split_ranges`) and `(start, id)` partitions, a scan of a range table that finds every range (`in_ranges_scan`), and a check that a table is sorted (`ranges_sorted`) |
| `src/word.rt` | plain, contracts | `is_word`, `is_word_ascii`, the general-category bits, from the tables |
| `src/parse.rt` | plain, contracts | the parser: `Config`, `parse_with`, `Parser` |
| `src/hir.rt` | plain, contracts | the lowering: `Hir`, `Look`, `Lowering`, `lower_with` |
| `src/class.rt` | plain, `#[total]` | `ClassSet`: canonical ranges, the set operations, case folding |
| `src/unicode.rt` | plain, `#[total]`, a contract on `perl_word` | property names and values, the Perl classes, from the tables |
| `src/ast.rt` | plain, `#[total]` | the syntax tree's types and helpers |
| `src/raise.rt` | plain, `#[total]` | `Error::new`, `with_aux`, `limit`, so that total code can build an error |
| `src/error.rt` | plain, `#[total]` | `Error`, `ErrorKind`, the message, `Error::text` (what `Display` writes) |
| `src/tables.rt` | plain | the twin's Unicode tables and regex-syntax's `PERL_WORD`, constant data |
| `src/show.rt` | plain | `Debug` for `Hir`, `Look` and the syntax tree's node types, written out as the derives would |
| `src/equal.rt` | plain, contracts | `PartialEq` and `Eq` for `Hir`, `Lowered` and the syntax tree's node types: `same_hir`, `same_ast` and their parts, each ensuring its spec |
| `src/tests.rt`, `src/tests/*.rt` | Rust | the twin's tests, `differential.rt` and `words.rt` |
| `specs/Lib.antt` | | `unmarked`, `AllIn`, `Fits`, `Fitted` (the matcher); `ContextOk`, `LookHolds`, `InClass`, `MovesBy`, `Reaches`, `Accepts`, `ThreadsReach`, `AddsReached` (what a program accepts); `HirMatches`, `InTurn`, `OneOf`, `Times`, `PatternMatches` (what a pattern means); `hir_size`, `Step`, `Closed`, `Compiled` (the compiler); `RunsIn`, `Confined`, `TablesOk`, `Frag`, `Frag2`, `forks`, `Means`, `InTurnL`, `OneOfL`, `RepeatMeans`, `Copies`, `CopiesBetween`, `CharInst`, `ClassInst`, `LookInst`, `MatchInst`, `ReadsBack`, `AsciiOk`, `CompiledFrom` (the compiled code against the pattern); `TablesHave`, `Covers`, `Covers2`, `AsciiFull`, `AsciiFullTo` (the pattern against the compiled code); `SortedRanges`, `ClassesSorted` (sorted classes); `matches_left` (`find_iter`); `ast_size`, `bracketed_size`, `ClassesBelow` (the lowering); `Moved`, `Advances`, `left` (the parser); `lead_width`, `AllBoundaries` (boundaries); `hir_eq`, `hirs_eq`, `lowered_eq`, `ast_eq`, `bracketed_eq`, `node_eq`, `item_eq` and their leaves (`==` on the trees); `Marked`, `Listed`, `FirstBytesOk`, `AnchoredOk`, `AsciiWords`, `AsciiLooks`, `Searchable`, `LiveIn`, `DeadFrom`, `NoneBefore`, `NoneFrom`, `Covered`, `Stepped`, `Moving` (the search's completeness); `HeldIn`, `Held`, `Ascending`, `ClosedFrom`, `bound`, `Leftmost` (the leftmost start) |
| `specs/Words.antt` | | the word characters with Unicode on: `perl_word` (regex-syntax's table), `unicode_word`, and the checks that the code's table is it and is sorted |
| `proofs/Invariants.antt` | | every loop invariant and measure, and the recursion's sizes |
| `proofs/Lib.antt` | | the tactic's rule set, the matcher's lemmas, the answers for the matcher's loops |
| `proofs/Compile.antt` | | the compiler's lemmas (sizes, `Step` is a preorder, patching) and one answer |
| `proofs/Classes.antt` | | `ClassesBelow` only grows with the count, and holds of collected parts |
| `proofs/Utf8.antt` | | in UTF-8 text a character that starts at a boundary ends at one; two answers |
| `proofs/Work.antt` | | the work bound's arithmetic: `unmarked ≤ length`, a step's room, `resize`'s length |
| `proofs/Pattern.antt` | | checks of what a pattern means on small cases, and how repetitions add up |
| `proofs/Match.antt` | | runs of the program: a run moves on, the context and the assertions against their specs, the character read at `at` ends where the next one starts |
| `proofs/Fragments.antt` | | fragments of a program (`Frag`, `Frag2`) and how they compose: one instruction, in turn, a split that leaves, a branch, a loop, a split back |
| `proofs/Checker.antt` | | the checker's answers and lemmas (leaves, sequences, choices, repetitions, the ASCII table, `reads_back`), `compiled-sound`, and the answers for `Regex`'s clone, `find_at_with` and `is_match_with` |
| `proofs/Covers.antt` | | fragments the other way (`Covers`, `Covers2`): runs put together, lists and repetitions taken apart, and a lemma for each shape of code the checker accepts |
| `proofs/Complete.antt` | | the checker's `covers` answers, and `compiled-complete` |
| `proofs/Sorted.antt` | | sorted tables (`sorted-lt`), the binary search's invariant, the checks that tables are sorted, and the class lookup's `every` |
| `proofs/Words.antt` | | the binary search over the two halves of the word table, `is_word` and `is_word_char` against `specs.word_at`, and the ranges of `\w` |
| `proofs/Search.antt` | | the pieces of the search's completeness: marks below the generation (`Threads`' invariant), and the closure's walk listing every instruction it marks (`closing-mark`) |
| `proofs/Order.antt` | | the closure start by start: its walk keeps the starts in order and adds, for every instruction it must, a thread no younger (`earliest-pop`, `earliest-mark`, `earliest-done`) |
| `proofs/Searched.antt` | | the search's completeness: runs move forwards and stay on boundaries, the context is unique, a run passes every boundary on its way (`runs-through`), a set closed start by start absorbs the moves that read nothing (`absorb`), the stop of the loop over the threads (`after-loop`), the search loop's answers (`Covered`, `Moving`), `ascii_words` and `ascii_looks`, and the `None`, `false` and `leftmost` answers of `find_at_with` and `is_match_with` |
| `proofs/First.antt` | | `mark_range` and the walk of `first_bytes`, every match starting with a byte it marks (`first-run`), an anchored program matching only at 0 (`anchored-zero`), and `compile`'s `prove!` of both |
| `proofs/Same.antt` | | a slice of nodes compares as the list the tree holds (`hir_list_eq-back` and the like) |
| `proofs/Impls.antt`, `proofs/Impls/Equal.antt` | | `==` on the trees is an equivalence: refl, symm and trans by induction, exported as the impls' laws |

Changes from the twin's code, none of them visible from outside:

- `vm.rs` became `vm.rt` in plain Rattle. The thread set marks an instruction with the
  current generation, where the twin keeps a sparse set (`slots`); clearing moves to the
  next generation, and a wrap past `u32::MAX` resets every mark. Both answer
  `contains` and `insert` the same way. The generation mark only ever goes from absent to
  present within one closure, which gives the closure its measure. No mark is ahead of
  the generation (a type invariant of `Threads`), so the test's stale scratch is built
  by `Threads::stale`, which requires it.
- `compile.rs` became `compile.rt` in plain Rattle. `compile` takes the tree by
  reference and the classes by value, and returns `Err(TooBig)`, which
  `Regex::with_config` turns into the twin's `ProgramTooBig` error (when `compile.rt`
  became plain, the `Error` constructors were dialect code, which total code can't
  call; they are plain now, in `raise.rt`, but the compiler's error stays its own). `Concat` is emitted by its own method,
  `emit_concat`, as `Alt` already was; loops over parts index them; `first_bytes` reads a
  class's ranges with an index; `Look`'s `pc + 1` is checked; the ASCII table is
  built in an index loop with `ranges::in_ranges_scan`, a scan of the whole range
  table, where the twin calls `ClassSet::contains_code`, a binary search: the scan is
  proved to find every range that holds a character on any table (property 15), and
  gives the same table on the sorted ranges a `ClassSet` keeps. `Inst` and `Program` no longer derive `PartialEq`,
  which nothing used. `compile` also reads its program back against the tree
  (`check_hir`), and checks that the ranges of every class are sorted
  (`classes_sorted`), which the twin does not, and `Regex` keeps the tree. It also
  checks that the code has an assertion that takes word characters to be Unicode's
  only if the tree has one (`ascii_words`, `ascii_looks`), for the search's
  completeness (property 18); this never refuses (tested on every table pattern).
  `lead_byte` computes with `+` and `/` where the twin uses `|`, `>>` and `&`: the same
  byte for every code point up to U+1FFFFF (tested on every character), and growing
  past it, where no character is.
- Reads that the twin knows are in range (`pcs[i]`, `starts[i]`, `bytes[at]` after a
  check) are `get`s with a fallback that never runs, and `index * 128 + code` in the class
  lookup is checked, so that no fact about the compiled program is needed for totality.
- `is_word` searches regex-syntax's `PERL_WORD` where the twin computes the same set from
  the general categories, Other_Alphabetic and the join controls, and `perl_word` (`\w`)
  is built from that table: one table that a spec can state (property 20). The answers and
  the lowered classes are the same (tested on every character).
- `class_contains` moved from `compile.rs` to `vm.rt`, and `is_word` (`compile.rs`) and
  `in_ranges`, `partition_id`, `gc_bit`, `is_word`, `is_word_ascii` (`unicode.rs`) moved
  to `ranges.rt` and `word.rt`, so that the matcher only calls total functions.
  `ClassSet::contains_code` calls `ranges::in_ranges`. `is_word_ascii` compares code
  points instead of calling `char::is_ascii_alphanumeric`.
- `next_boundary` (`lib.rs`) moved to `utf8.rt`, and takes the bytes.
- `is_continuation` is `0x80 ≤ byte < 0xC0` where the twin writes `byte & 0xC0 == 0x80`
  (the same set), so that the proofs can compare it with `specs.IsBoundary`. The
  matcher's step decodes through `decode_next`, which is `decode` with the boundary
  clause, and `search` first calls `text_is_utf8`, which does nothing but state that
  a `&str` is UTF-8 (it calls `str::chars`, which says so).
- `hir.rt`, `class.rt`, `unicode.rt` and `ast.rt` became plain Rattle, with
  `#[total]` on every function, and the types that total code drops derive `Drop`. Loops over tables, over
  `ClassSet` ranges and over syntax nodes index them (`for i in 0..xs.len()`);
  `for item in items` stays where it raised no goal (`Flags::apply`, `ast.rt`); `Vec::with_capacity`
  and `vec![..]` became `Vec::new` and `push`; additions that could pass `u32::MAX` in
  `fold_run` and `case_fold_partners` are checked (they never do: code points end at
  `0x10FFFF`). Derived `==` on `Flag` and `LiteralKind` became `flag_number` and
  `is_hex_byte` (a `match`), the comparison of two `ClassSet`s became `same_set` (the
  ranges, one by one), and `Hir::Empty` is matched rather than compared.
- `Hir` and `Look` are `#[total]` types, so that total code can drop and clone them, and
  compare `Look`s. A type with a derived `Debug` can't be one, so `show.rt` writes
  `Debug` out for both, in plain code. A derived `==` on `Hir` can't be total (see the
  library gaps), so `equal.rt` writes `PartialEq` out for `Hir` and for `Lowered`,
  which holds one, in plain code (`Look` still derives `PartialEq`, `Lowered` still
  derives `Debug`). Each compares field by field as the derive does (see `==` below);
  the differential tests compare the `Debug` text with the twin's.
- `parse.rt` became plain Rattle, with `#[total]` on every function. `Parser` holds
  `pos ≤ length chars` as a ghost field (its invariant). `parse_decimal` takes the
  error kind to give when there is no digit, where the twin's `parse_repetition_count`
  compared the kind of the error it got (`ErrorKind`'s `==` was dialect code then) and
  rebuilt it with another kind; the error is the same. Flag items are compared with
  `same_flag_item` (a `match`). The heights (`height + 1`), span ends (`open + 1`),
  digit counts and the byte offset of each character are `saturating_add`s where the
  twin adds; none can reach the maximum (a height or a position is at most the length
  of the pattern, which is far below `u32::MAX` under any pattern limit that memory
  allows), so the results are the same.
- The syntax tree's node types (`Ast`, `Repetition`, `Group`, `ClassBracketed`,
  `ClassSetNode`, `ClassSetItem`) are `#[total]` types, so that the parser can drop and
  clone them; as for `Hir`, `show.rt` writes their `Debug` out and `equal.rt` their
  `PartialEq`, field by field, and the differential tests compare the `Debug` text of
  every table pattern's tree with the twin's.
- `==` on the trees is a `#[total]` recursion (`same_hir`, `same_ast`, `same_bracketed`
  and their parts) where the twin derives it. The leaves that the twin compares with a
  derived `==` are compared by number: each unit variant of `Look`, `LiteralKind`,
  `AssertionKind`, `ClassPerlKind`, `ClassAsciiKind`, `ClassSetOpKind`, `Flag` and
  `FlagItem` has its own code (`look_code` and the like), a `Span` by its two ends,
  texts by their bytes. Lists are compared element by element with `split_first`, a
  different length being unequal, and `Lowered`'s classes by their ranges, one by one,
  as `ClassSet`'s derived `==` compares them. The answers are the derive's; a test
  compares them with the twin's over every pair of about 400 patterns.
- `Error::new`, `with_aux` and `limit` moved from `error.rt` to `raise.rt`, plain and
  `#[total]`, so that the lowering and `with_config` can build errors; `ErrorInner` is
  `pub(crate)` for it. The error text is unchanged.
- `error.rt` and `tables.rt` became plain Rattle. `Display` for `Error` writes
  `Error::text`, a new `#[total]` method that builds the same text in a `String`: the
  numbers are written by `decimal` where the twin uses `format!` and `to_string`, the
  one or two spans are put in order by `before` where the twin sorts a vector, the
  spaces before a caret are pushed in one go where the twin loops, and the line and
  column counts are `saturating_add`s. `Error`, `ErrorInner` and `ErrorKind` derive
  `Drop`, and `kind`, `span` and `message` are `#[total]`. `tables.rt` is the twin's
  generated `tables.rs` as it is, constant data that plain code reads, and
  regex-syntax's `PERL_WORD` after it (see "The word table").
- `search` is `search_counted` without the count: `search_counted` adds up the turns of
  every loop of the search (a `saturating_add` per turn), and `add_thread` returns its
  own turns for it. The matches are the same. `reset` now gives a list exactly one mark
  per instruction of the program, where it only ever grew the marks (a scratch that
  served a larger program kept its longer marks); a mark past the program goes with an
  instruction index past it, which `insts.get` refuses anyway, so only memory differs.
- `decode` reads the character with the library's `std::str::first_char`, which says
  which character it is (`IsFirst`), where the twin decodes the bytes by hand; the
  character before a position is `text.get(..at)` and `chars().next_back()`
  (`char_before`, which says `IsLast`), where the twin stepped back over continuation
  bytes (`decode_before`). Both give the same character on UTF-8 text, which a `&str`
  is. `look_holds` combines its booleans with `|` and `&` rather than `||` and `&&`
  (the same values; one expression for the proof instead of nested branches), and the
  thread loop asks `steps_over` whether a thread moves over the character, where the
  twin matched on the instruction inline.
- `Match` holds `start ≤ end` as a ghost field, which is what lets `len` subtract.
- `count_matches` is new: the number of matches of `find_iter`, as a total function.
- Tests that call the twin (an unconfined crate) or read the clock are `#[unconfined]`.

## What is proved

`bazel build //rattle/crates/exo_regex:all` proves all of the following, with no axiom, no
`proved = False`, no `unproved` module and no weakened contract.

1. **Termination and no panic in the matcher.** Every function of `vm.rt`, `utf8.rt`,
   `ranges.rt` and `word.rt` is `#[total]`: on any compiled program (well-formed or not)
   and any text, no index is out of range, no arithmetic overflows, and every loop ends.
   `Regex::is_match`, `is_match_with`, `find`, `find_at`, `find_at_with`, `find_iter`,
   `Matches::next`, `count_matches`, `Match::as_str`, `start`, `end`, `len`, `is_empty`,
   `range`, `escape` and `is_meta_character` are `#[total]` too, and so are
   `Regex::new`, `with_config`, `as_str`, `program_len`, every method of
   `RegexBuilder`, `parse`, `parse_with`, `lower` and `lower_with`. Neither building a
   regex nor searching with it can hang or abort, whatever the pattern and the text.
2. **Linear time: the work of a search is a number, and it is bounded.**
   `vm::search_counted` returns, beside the match, the number of turns that every loop
   of the search took, those of every `add_thread` closure included (a `saturating_add`
   per turn, so the count stops at `usize::MAX`, which it can reach only where the bound
   is past it), and ensures
   `work ≤ (length text + 1) × (6 × length program.insts + 3)`. There is no
   backtracking: each byte the search moves over costs at most `6 × instructions + 3`
   turns. The parts:
   - **One thread per instruction.** `specs.Fits t` is
     `length t.pcs + unmarked t.generation t.marks ≤ length t.marks`: a thread is only
     added when its instruction is marked, which lowers `unmarked` by one. `reset` and
     `clear` ensure it (with an empty list) and that the list has one mark per
     instruction; `add_thread` keeps it and the number of marks. So a list never holds
     more threads than the program has instructions. This needs no fact about stale
     marks: a mark that wrongly equalled the new generation would only stop a thread
     from being added.
   - **A closure's turns.** `add_thread` ensures
     `turns + 2 × unmarked new ≤ 2 × unmarked old + length stack + 1` (and an empty
     stack after): each turn pops the stack, and either finds the instruction present or
     marks it and pushes at most two. Its measure is `2 × unmarked + length stack`.
   - **A step's turns.** One turn of the outer loop, one of the skip loop where it stops
     (a skipped byte costs one more, which that byte's room covers), at most `2 × instructions + 1` for
     the new attempt, and for the threads at most one turn each plus their closures,
     which together mark at most every instruction of the next list once: at most
     `4 × instructions`. The loop over the threads carries
     `work + 2 × unmarked next ≤ at × K + 4 × instructions + 3 + 2 × i` (with
     `K = 6 × instructions + 3`); the outer loop carries `work ≤ at × K`, and a move by at
     least one byte leaves room for the next step (`mul-step`).
   - The binary searches: `hi - lo`.

   The number counts loop turns. Each turn does a bounded amount of work (decoding a
   character, an assertion, a class lookup by binary search), which is argued and not
   counted; so is `reset`, which sizes the marks once per search, and a wrap of the
   generation counter, which clears them once every `2^32` steps. A test runs
   `search_counted` on pathological patterns and finds the work within the bound, and
   about a third of it for `(?:a?){30}a{30}` on 29 bytes and `(a|aa)*b` on 300.
3. **Match offsets.** `vm::search` ensures that a result `(s, e)` has
   `start ≤ s ≤ e ≤ length text`; `find_at` and `find_at_with` ensure the same of the
   returned `Match`, and `find` that `start ≤ end ≤ length text`. The proof carries `AllIn start at` over both
   thread lists through the outer loop and `AllIn start next_at` through the inner one.
   `add_thread` ensures that every start in the list after the call lies in any range
   that held every start before the call and its own `start`, and that it only appends
   (the old list is a prefix of the new one). `reset` and `clear` ensure both lists are
   empty. Every `Match` holds `start ≤ end` (a ghost field), and `end()` ensures it.
4. **Matches start and end on character boundaries.** `vm::search`, `find`, `find_at`
   and `find_at_with` ensure `specs.IsBoundary text s` and `specs.IsBoundary text e`
   (the library's: within the text, and not before a byte `10xx_xxxx`), so slicing
   the text at a match never splits a character. A search starts at a boundary (it
   returns `None` otherwise), the skip loop stops at one, and the step moves by
   `decode`'s width, which is the width the first byte announces (`decode`'s `lead`
   clause, `specs.lead_width`). In UTF-8 text the character that starts at a boundary
   ends at one: `boundary-after` in `proofs/Utf8.antt` cuts the text there
   (`test_cut`), takes its first character from the library's `IsUtf8`, shows that its
   first byte announces the length of its encoding (`lead-encode`), and finds the rest
   UTF-8 again (`before_suffix`). Every thread starts at a boundary: `add_thread`
   ensures that every start of the list after the call is one if those before were and
   its own `start` is (`specs.AllBoundaries`), and the outer loop carries that over
   both lists with the boundary of `at` and the UTF-8 of the text.
5. **UTF-8 bounds.** `decode` ensures a width of 1 to 4 that stays inside the bytes;
   `next_boundary` ensures it moves forward and stays within the text.
6. **The compiler terminates, never panics, and builds a well-formed program.** Every
   function of `compile.rt` is `#[total]`. The recursion over the tree (`emit_hir`,
   `emit_concat`, `emit_alt`, `emit_repeat`, `emit_at_least`, `emit_plus`, and
   `nullable`) has the size `4 × hir_size` (`proofs/Invariants.antt`), where
   `specs.hir_size` counts the nodes of the tree; the methods that pass the same node on
   add 1 to 3, so that each call is to a smaller size. `first_bytes`'s walk has the
   measure `2 × unseen + length stack`, as the matcher's closure does. `compile` ensures
   `specs.Compiled limit p.insts`: the program has at most `limit` instructions, at least
   one, the last is `Match`, and every `Split` and `Jump` goes to an instruction of the
   program (so a `Look`, which is never last, also has a next instruction). The
   emitting methods each ensure `specs.Step self.old self.new`: the program only grows
   (the old one is a prefix of the new: what a method patches, it appended itself), and,
   if every jump of the old program stayed at or before its end and its length was
   within the limit, the same holds of the new one. `compile` starts from the empty
   program, for which both hold. `emit_repeat`'s truncation of an empty body is covered by the same relation.
7. **Lowering terminates, never panics, and refers only to classes it made.** Every
   function of `hir.rt`, `class.rt` and `unicode.rt` is `#[total]`. The recursion over
   the syntax tree has the sizes `2 × ast_size + 1` (`Lowering::lower`),
   `2 × repetition_size + 2`, `2 × group_size + 2` and `2 × ast_sizes + 2` (the methods
   that pass a node's children on to `lower`); over bracketed classes,
   `2 × bracketed_size + 1` (`bracketed`), `2 × node_size` (`class_set`) and
   `2 × item_size` (`class_item`). Each call is so to a smaller size. The methods that make nodes each ensure that
   the list of classes only grows and that every `Hir::Class(i)` of an `Ok` result has
   `i` below its length (`specs.ClassesBelow`); `lower_with` ensures the same of the
   `Lowered` it returns, so every class index of a lowered pattern is in range. The
   loops in `concat` and `alternation` keep it for the parts collected so far
   (`specs.ListBelow`), which stays true as later parts add classes. `ast_size` counts
   the nodes of bracketed classes too, and is also the size by which a syntax tree is
   dropped and cloned.
8. **The parser terminates and never panics.** Every function of `parse.rt` is
   `#[total]`. Nothing recurses: open groups and classes are on explicit stacks. Every
   method that takes the parser by `&mut` ensures `specs.Moved` (the characters stay,
   and the position never moves back), and the methods that read an item (`bump`,
   `parse_primitive`, `parse_escape`, `parse_group_open`, `parse_class`, the
   repetitions, a class item or range) ensure `specs.Advances`: if there was a
   character to read, an `Ok` result has moved past it. So every turn of a loop that
   moves the position (the main loops of `parse_pattern` and `parse_class`, spaces and
   comments, digits, names, hyphens) reads at least one character, and `specs.left`
   (`length chars - pos`) is its measure, the parser's invariant `pos ≤ length chars`
   keeping it honest. The two loops that look ahead without moving (`peek_space`,
   `maybe_parse_ascii_class`) have the measure `length chars - index`, and the `for`
   loops end with their range or iterator.
   `parse_with` ensures that it accepts no pattern longer than `pattern_limit`.
9. **`find_iter` ends.** `Matches` gives `Iterator`'s `next_gives` and `remaining`
   (`specs.matches_gives`, `specs.matches_remaining`): each match that `next` returns
   lowers `matches_left = 2 × (length text + 1 - at) + (0 if the last match ended at
   at, else 1)`. A match either moves `at` forward, or is the one empty match allowed
   where the last match did not end; after an empty match where the last one ended,
   `next` moves on by `next_boundary`, which moves forward. So a `for` loop over
   `find_iter` is total: `count_matches` is one.
10. **Memory safety and no IO in the tests.** The tests, the only dialect code, are
   proved free of undefined behaviour, as in the twin, and, under the plain root, of
   IO; their checked operations abort rather than corrupt.
11. **Soundness: every match reported is a run of the compiled program over the text.**
   `vm::search`, `search_counted`, `find`, `find_at` and `find_at_with` ensure
   `specs.Accepts program text s e` of a match `(s, e)`: some run of the program from
   instruction 0 at byte `s` reaches a `Match` instruction at byte `e`. A run
   (`specs.Runs`) is a chain of moves (`specs.MovesBy`), each one what the instruction
   allows at that byte: `Jump` and `Split` go to their targets; `Look` goes on only if
   `specs.LookHolds` of the characters on either side; `Char c` only over the character
   `c`, which must be the first one of the rest of the text (the library's `IsFirst`);
   `Class i` only over a character in class `i` (`specs.InClass`: the program's ASCII
   table below 128, its ranges above, which `in_ranges` is shown to have found). The
   parts:
   - **The text around a position.** `decode` ensures that the character it gives
     is the text's first at `at` (`first`), and `None` only at the end (`end`);
     `char_before` that its character is the last of the text before `at`, and `None`
     only at 0. So `context_at` builds a `specs.ContextOk` context, and so does the
     step's next context, by `first-last`: the character read at `at` is the last one
     before `at + its width`.
   - **The assertions.** `look_holds` ensures `specs.LookHolds`, which mirrors it with
     the word characters on either side; `is_word_char` ensures `specs.WordIs`, which
     says exactly which characters those are (property 20).
   - **The closure.** `add_thread` ensures `specs.AddsReached`: of any program with
     these instructions, on any text that the context is of, if every thread in the list
     before was reached by a run from its start, and `pc` is too, then so is every
     thread after. Its walk invariant (`Walked`) adds that every instruction on the
     stack is reached; each pop moves by one instruction, whose move is the one the
     code takes (`reaches-step`).
   - **The step.** The outer loop carries `specs.ThreadsReach` of the current list at
     `at`, an empty next list, a `ContextOk` context, and `Accepts` of the match so
     far; the thread loop the same of the next list at `next_at`. A new attempt is a
     run that has not moved (`reaches-start`); a thread that `steps_over` the
     character read moves by `consumes-moves`; the skip loop only moves an empty list
     (`threads-reach-moved`); a thread at `Match` is a run that is accepted.
12. **A semantics of patterns (stated).** `specs.HirMatches classes text hir s e` says
   which spans of a text a lowered pattern matches, as a relation with no order among
   the matches; `specs.PatternMatches lowered text s e` is the same for a
   `hir::Lowered`, on a span of the text between character boundaries (`HirMatches`
   alone also relates empty spans past the end or inside a character, which no search
   reports). `Empty` matches the empty span; `Char c` the character `c` where it
   is the text's first at `s` (`CharAt`, the library's `IsFirst`); `Class i` a
   character in the ranges of `classes[i]`; `Look` the empty span where `LookHolds` of
   the characters on either side (the matcher's own spec, `ContextAt`; which characters
   are word characters is property 20); `Capture` what its part matches; `Concat` its
   parts in turn (`InTurn`); `Alt` any one branch
   (`OneOf`); `Repeat min max` its part `n` times in a row (`Times`) for some
   `min ≤ n`, and `n ≤ max` when there is a bound. Greediness only orders matches, so it
   does not appear. `proofs/Pattern.antt` checks it on small cases (`a` matches "a" and
   not "b", a choice of no branch matches nothing, `sub*` matches the empty span) and
   proves how repetitions add up (`times-append`, `times-snoc`), which the compiler's
   proof uses (property 13). Two shapes of tree that the lowering never builds mean
   something else to the compiler: an `Alt` with no branch matches nothing here, and
   compiles to no code, which matches the empty span; and a `Repeat` with `min > max`
   matches nothing here, and compiles to `max` copies. The lowering builds an `Alt` only
   from two or more branches, and the parser refuses `{m,n}` with `m > n`, but no
   contract says so; the checker of property 13 refuses both shapes wherever they would
   be compiled, rather than assume they never come (under `{0}` nothing is compiled, and
   the empty span is what the node means there).
13. **What a search reports, the pattern matches.** `Regex` keeps the lowered tree it
   was compiled from (`hir`), with the ghost invariant `specs.CompiledFrom hir program`.
   `find`, `find_at` and `find_at_with` ensure `specs.HirMatches program.classes text
   hir m.start m.end` of a match (`pattern`); with their `offsets` and `boundaries`
   clauses, that is `specs.PatternMatches` of the lowered pattern made of `self.hir` and
   `self.program.classes`. `is_match` and `is_match_with` ensure that when they answer
   `true` the pattern matches some span of the text (`result ≡ true → (s : ℕ) × (e : ℕ)
   × HirMatches …`), from the match `vm::search` found. `compile` ensures that it keeps the classes it is given
   (`classes`); that `with_config` gives it the tree and classes of `lower_with` is the
   code, not a clause, since no contract says which tree a pattern lowers to. The
   parts:
   - **Fragments.** `specs.Frag insts a b M` says that the instructions `a..b` go
     nowhere outside `a..=b` and none is `Match` (`Confined`), and that every run of a
     program with these instructions that enters at `a` at byte `i` and stays inside
     until it reaches `b` at byte `j` is a pair of `M`, for any classes that the
     program's tables respect (`TablesOk`). `specs.Frag2` is the same with a second
     exit `e`, for the splits of a choice and of the optional copies of a repetition,
     which may leave early. `proofs/Fragments.antt` proves how they compose, each by an
     invariant of the run (`runs-keep`): one instruction (`frag-one`), two fragments in
     turn (`frag-seq`, `frag2-seq`), a split that leaves (`frag2-exit`), a branch that
     jumps to the end (`frag2-branch`), a loop (`frag-star`), a split back to the start
     (`frag-plus`), and two exits that meet (`frag2-close`).
   - **The checker.** `compile` reads its program back against the tree
     (`reads_back`) and refuses it (as too big) if it is not the code of the tree.
     `check_hir` walks the tree as `emit_hir` did and returns where the code of a node
     ends only if the instructions there are that code, and ensures
     `specs.Frag insts at b (specs.Means hir)`. Its parts, `check_concat`, `check_alt`,
     `check_repeat` and `check_at_least`, follow `emit_concat`, `emit_alt`,
     `emit_repeat`, `emit_at_least` and `emit_plus`, with the same recursion and sizes;
     their loop invariants are in `proofs/Invariants.antt` (the parts so far in turn;
     the branches so far, with the next split reached without moving; the copies so
     far, with the exits taken after between `min` and `i - 1` of them) and the answers
     and lemmas in `proofs/Checker.antt`. The checker does not trust the emitting code,
     so the compiler's own proof stays about well-formedness (property 6): a bug in
     `emit_*` that made code meaning something else would make `compile` refuse the
     pattern, not report wrong matches. That it accepts the code that `emit_hir` makes is
     tested, not proved (see the open goals); the differential tests compile every
     pattern they use.
   - **The tables.** `ascii_table` builds the ASCII table in an index loop and ensures
     `specs.AsciiOk`: an entry is true only for a member of its class, so a character
     that the matcher's lookup (`InClass`) puts in a class is in its ranges
     (`tables-ok`). (It also ensures the converse, `specs.AsciiFull`, for property 15.)
   - **The theorem.** `compiled-sound`: if `CompiledFrom hir p` and
     `Accepts p text s e` (property 11), then `HirMatches p.classes text hir s e`. A run
     from instruction 0 stays in the code of the tree, `0..b`, until it reaches the
     `Match` at `b`, which has no move (`runs-in-code`); so the accepting run is a run
     through the fragment of the whole tree.
   - **Clones.** A clone of a `Regex` keeps the invariant: the derived `Clone`s of `Hir`
     and `Program` give back equal values when the clones of their fields' types do,
     which the library's `exact` laws of those impls give (`law_from`).
14. **`==` on the trees is an equivalence, and computes its spec.** Each `PartialEq`
   impl of `equal.rt` (`Hir`, `Lowered`, `Ast`, `Repetition`, `Group`,
   `ClassBracketed`, `ClassSetNode`, `ClassSetItem`) gives its `eq` as a spec
   (`specs.hir_eq`, `specs.lowered_eq`, `specs.ast_eq`, ...): two trees are equal when
   they are the same node with equal fields and equal parts in the same order. The code
   (`same_hir` and the like) is `#[total]` and ensures `result ≡` that spec; its
   recursion falls on the sizes the lowering already uses (`hir_size`, `ast_size`,
   `bracketed_size`, ...), and its slice loops keep "the whole compares as what is left"
   with what is left no bigger. `proofs/Impls/Equal.antt` proves each spec reflexive,
   symmetric and transitive, by induction over the trees (one recursion for the classes,
   one for the tree around them, as for the sizes), from the same laws of numbers, truth
   values and texts; these are the `PartialEq` and `Eq` laws the impls owe.

15. **Every match of the pattern, the compiled program accepts.** The converse of
   `compiled-sound` (property 13): `compiled-complete` says that if
   `CompiledFrom hir p` and `HirMatches p.classes text hir s e`, then
   `Accepts p text s e`, a run of the program from instruction 0 at `s` reaches its
   `Match` at `e`. This is about the program; that `vm::search` finds such a run is
   property 18, for patterns without Unicode word assertions. The parts:
   - **Fragments, the other way.** `specs.Covers insts a b M` says that every pair
     `(i, j)` of `M` is a run of the instructions `a..b`, entered at `a` at byte `i`,
     staying inside, and leaving at `b` at byte `j`, of any program with these
     instructions whose class tables hold the pattern's classes (`TablesHave`, the
     converse of `TablesOk`). `specs.Covers2` is the same with the early exit `e` of a
     choice or a bounded repetition. Every checker function ensures `covers` beside
     `frag`, with the same arguments, and the loop invariants of `check_concat`,
     `check_alt`, `check_repeat` and `check_at_least` are pairs of the two. Where
     soundness follows every run through the code by an invariant, completeness builds
     one run from the match, by induction on the match (`proofs/Covers.antt`): a run
     through the parts in turn (`covers-concat-step`), the split into a branch and the
     jump to the end (`covers-alt-step`, `covers-alt-last`), the copies of a bounded
     repetition with their exits (`covers-repeat-*`), and the loops of `sub*`, `sub+`
     and `(sub+)?` (`star-run`, `plus-run`, `opt-plus-run`) by induction on the count.
     A body with no code matches only the empty span (`covers-null`), so its
     repetitions do too.
   - **The checker, read back.** `specs.ReadsBack` now also holds `Covers insts 0 b
     (Means hir)`, which `reads_back` gets from `check_hir`'s `covers`.
   - **The tables.** `ascii_table` fills its entries with `ranges::in_ranges_scan`, a
     scan of the whole range table that ensures both `found` and `every` (it answers
     `true` whenever a range holds the character), so the table is full
     (`specs.AsciiFull`, carried through the loops as `AsciiFullTo` of the entries so
     far). The binary search, `in_ranges`, is complete only on a sorted table
     (property 16); the scan is complete on any, and costs `128 × ranges` comparisons
     per class, once per compile. `CompiledFrom` holds `AsciiFull` beside `AsciiOk`, which
     with the classes' own ranges above 128 gives `TablesHave` (`tables-have`).
16. **The matcher's class lookup finds every member.** `vm::class_contains`, which
   decides whether a `Class` instruction moves over a character, ensures `every`: when
   the program's classes are sorted (`specs.ClassesSorted`), every character that
   `specs.InClass` puts in the class is found, from the ASCII table below 128 (full,
   by property 15) and by the binary search `in_ranges` above. The parts:
   - **Sorted tables.** `specs.SortedRanges table` says that every range is non-empty
     and lies wholly below the next; `sorted-lt` gives that it lies below every later
     one.
   - **The binary search.** `in_ranges` ensures `every`: on a sorted table, it answers
     `true` when a range holds `c`. Its loop invariant adds that any range holding `c`
     has its index between the bounds `lo..hi`: a range below the middle one ends
     before it starts, and one above starts after it ends.
   - **The check.** `ClassSet` keeps its ranges sorted, disjoint and not touching
     (`canonicalize`), but no contract says so (see the open goals). So `compile`
     checks it (`classes_sorted`, from `ranges::ranges_sorted`, each with a `sorted`
     clause) and refuses the pattern as too big if a class is not sorted, as it does
     code that does not read back; `CompiledFrom` holds `ClassesSorted p.classes`. No
     class is refused in the tests.

17. **The pieces of the search's completeness.** That a search which finds nothing
   means the program accepts no match (step 11c) rests on these, each a clause here; the
   search's own loop is property 18. The parts:
   - **The thread sets as sets.** `specs.Marked t pc` (the mark of `pc` is the
     generation) is membership. `Threads` keeps `specs.MarksBelow` as a type invariant: no
     mark is ahead of the generation, whatever scratch a caller passes in; `reset`,
     `advance`, `Threads::stale` and `add_thread` keep it. With it, `advance` (and so
     `clear` and `reset`) ensures `fresh`: afterwards no instruction is in the set, the
     next generation being above every mark, or every mark 0 and the generation 1 after
     a wrap.
   - **The closure adds everything.** `add_thread` ensures `listed`: it keeps every
     instruction in the set listed among the threads (`specs.Listed`). And it ensures
     `earliest`: on an empty stack and marks for every instruction, given a list whose
     starts are in order and at most the closure's, it keeps the starts in order
     (`specs.Ascending`), keeps every thread, holds a thread at `pc` no younger than the
     closure's start (`specs.Held`), and keeps the set closed start by start
     (`specs.ClosedFrom`) under the moves that read nothing (`specs.Skips`: a jump,
     either branch of a split, and an assertion that holds at the context, when it takes
     word characters to be ASCII): where such a move goes from a thread, the list holds
     a thread that started no later. The walk's invariant (`Earliest` in
     `proofs/Order.antt`) says that each instruction it must add has such a thread or is
     still on the stack.
   - **Moves are taken.** `look_holds` ensures `complete`: it says yes to every
     assertion that holds (`specs.LookHolds`). And `steps_over` ensures `every` on
     sorted classes (from property 16).
   - **Decoding stops only at the end.** `decode_next` ensures `end`: at a boundary of
     UTF-8 text, no character only past its end.
   - **The skip and the stop.** `first_bytes` ensures `starts`: when the table is not
     empty, every match of a program with that code and those classes starts with a
     byte it holds (`specs.FirstIn`). Its walk keeps `specs.FirstWalk`: every instruction
     seen is not `Match` and has the first bytes of its characters marked
     (`specs.lead_of`, which `lead_byte` computes and which grows with the code point,
     so a range's bytes lie between its ends'), and where a seen one leads is seen or on
     the stack; a run from the start then either has read nothing and sits on a seen
     instruction, or read first a character whose first byte is marked (`first-run`). An
     anchored program (`^` first) matches only at 0 (`anchored-zero`). `compile` proves
     both (`specs.FirstBytesOk`, `specs.AnchoredOk`), and `CompiledFrom` holds them.
18. **A search that finds nothing means there is no match.** `vm::search` and
   `search_counted` ensure `complete`: from a boundary `start`, when the program is
   `specs.Searchable` (sorted classes, assertions that take word characters to be
   ASCII, and the skip and stop sound) and the search returns `None`, no run of the
   program from instruction 0 at a boundary at or after `start` reaches `Match`
   (`specs.NoneFrom`). With `compiled-complete` (property 15), `Regex::find_at_with` and
   `find_at` ensure `complete`: a `None` from a boundary `start`, for a pattern without
   Unicode word assertions (`specs.AsciiWords`: `\b` and the like with Unicode off
   qualify, as does every class, `\w` included), means the pattern matches no span from
   a boundary at or after `start`; `find`, `is_match_with` and `is_match` say the same of
   a `None` or a `false` from the start of the text. `compile` checks that the code's
   assertions take word characters to be ASCII when the tree's do (`ascii_words`,
   `ascii_looks`), and `CompiledFrom` holds `AsciiWords hir → AsciiLooks p.insts`. The
   parts:
   - **The loop's invariant.** At each position `at`, `specs.Covered` up to a bound
     (`specs.bound`: `at`, or where the match found so far starts): some `lo` with no
     match from a boundary in `start..lo` (`DeadFrom`: the attempts the skip passed,
     and those that died out), for every instruction that a run from an attempt in
     `lo..bound` is at, at `at`, the current set holds a thread no younger (`LiveIn`),
     no match from before the bound ended before `at` (`NoneBefore`), the set lists what
     it marks, is closed at the context start by start, and has its starts in order and
     at or before the bound, and the next set is empty. `prove!` checkpoints state it before
     the loop, after the new attempt is added (then for the attempts up to `at` itself),
     and at the end of each turn; the loop's own invariants carry it with no answer
     beyond those checkpoints, but for the end of a turn, whose parts the default
     tactic proves one by one (`step-preserved`).
   - **The threads.** The loop over the threads keeps `specs.Moving`: the threads
     before `i` are not at `Match` (the search would have stopped), and each that reads
     the character has moved on into the next set as a thread no younger
     (`specs.Stepped`); the next set stays listed, closed at the next position's context
     start by start and in order of start, and holds no thread younger than those still
     to move. After the loop (`after-loop`): it went through every thread, or stopped
     at one at `Match`, and then, the starts being in order, every thread that started
     earlier came before it.
   - **Runs.** A move stays where it is or reads one character (`move-cases`); a run
     from a boundary of UTF-8 text is at boundaries (`runs-boundary`), and no boundary
     lies inside a character (`inside-char`), so a run passes every boundary on its way
     (`runs-through`) and the character read at `at` is the one the search decoded
     (`first_once`). The characters around a position are unique (`context-same`), so a
     move that stays is one `add_thread` follows (`move-skips`), and a set closed at a
     position holds every instruction a run gets to there from one it holds (`absorb`).
   - **The exits.** With no thread left, an anchored program past 0 has no match left
     (`AnchoredOk`); a skip to the end leaves none (`FirstBytesOk`: a match starts with
     a byte of the table, so not at a byte skipped nor at the end); and at the end of the
     text, every match would have ended by now.
19. **The match found starts at the leftmost boundary any match starts at.**
   `vm::search` and `search_counted` ensure `leftmost`: with `earliest` false and a
   `specs.Searchable` program, a match `(s, e)` that the search reports has no match of
   the program from a boundary between `start` and `s` (`specs.Leftmost`). With
   `compiled-complete` (property 15), `Regex::find_at_with`, `find_at` and `find`
   ensure `leftmost`: for a pattern without Unicode word assertions, the pattern
   matches no span from a boundary between `start` and the start of the match found.
   The same invariant as property 18's, with `specs.Covered` up to the start of the
   match found once there is one: the set's threads are in order of start, and for
   every instruction a live attempt is at, the set holds a thread whose attempt started
   no later (property 17's `earliest`). When a thread at `Match` stops the loop over the
   threads, a run of an earlier attempt to `Match` would be at a thread before it,
   which is not at `Match`; and the threads before it, which hold every live earlier
   attempt, move on, so a later match that one of them finds starts no later.
   `is_match` searches with `earliest`, which stops at any match, and has no such
   clause. Which match from that start is reported (the leftmost-first one, by the
   priority of the threads) is open (step 11d2).
20. **The word characters are regex-syntax's.** `specs.perl_word` (`specs/Words.antt`)
   is the table `PERL_WORD` of regex-syntax 0.8.12 (Unicode 16; the script is in "The
   word table"), 796 inclusive ranges, and `specs.unicode_word c` says whether one of
   them holds `c`. `is_word` ensures `word`: its answer is `specs.unicode_word c`, on
   every character. `is_word_char` ensures `specs.WordIs`: its answer is
   `specs.word_at`, which is `unicode_word` with Unicode on, `ascii_word`
   (`[0-9A-Za-z_]`) with Unicode off, and no at an end of the text. So `LookHolds` has
   one answer for each assertion and context, and `look_holds` gives it (`holds` and
   `complete`): `\b` and `\B` never both hold, which follows but is not stated as a
   lemma. `unicode::perl_word`, the class `\w`, ensures `exact`: its ranges are
   `specs.perl_word`. That `\w` holds what `is_word` accepts follows too, and is tested.
   The parts:
   - **The table.** The code keeps it as two arrays of numbers, `PERL_WORD_LO` and
     `PERL_WORD_HI`, whose values the specs can name; `code-is-perl-word` checks by
     computation that they are `specs.perl_word`, and `perl-word-sorted` that its
     ranges are in order. That no two touch, as a `ClassSet` keeps its ranges, is
     tested, not proved.
   - **The search.** `in_split_ranges` ensures of the two arrays what `in_ranges` does
     of a table of ranges (property 16): what it finds is there, and on a sorted table
     it finds every range that holds the character.
   - **The fast path.** `is_word` answers for ASCII with `is_word_ascii`. The table's
     first four ranges are `[0-9A-Z_a-z]` and the others start at 0x80 or above, so
     the two agree there (`ascii-is-unicode-word`).

Each claim was checked against planted bugs: claiming `m.end ≤ m.start` in `find`,
swapping the pair in `matched = Some((thread_start, at))`, and a loop that never ends in
`escape`, all fail the build at the expected goals. So do a `Split`
in `emit_alt` that jumps one past its target (`next + 1`), a limit check in `emit` that
lets the program grow one past its limit (`>` for `>=`), a `next` that forgets where
the last match ended (`last_end = None`), which could return the same empty match
forever, and leaving out `remaining`, after which the loop in `count_matches` is
refused. A `Hir::Class` one past the last class in `Lowering::class`, and a
`lower_with` that returns no classes, fail the build at `ClassesBelow`. A `|` that does
not move past itself fails at the parser loop's measure (`items-smaller`), a `bump` that
does not move fails at `Advances`, and a `parse_with` without its limit check fails at
its `limit` clause. A search that does not check that it starts at a boundary, and a
`decode` that gives a two-byte character a width of 3, fail at the boundary answer and at
`decode`'s `lead` clause. A planted change of behaviour (`$` under `m` before `\r` instead of `\n`)
fails the differential tests. So does a wrap of the generation counter that skips
resetting the marks. For the work bound, a thread loop that counts two turns for one
fails at the thread loop's invariant (`threads-preserved-4`), an `add_thread` that
counts two turns for one fails at its walk invariant, and an `add_thread` that adds each
thread twice fails at `Fits`. For soundness, a match reported at `next_at` instead of
`at` fails at the `Accepts` checkpoint of the thread loop, a new attempt from
instruction 1 instead of 0 fails at `threads-init` (`reaches-start`), a `Char` that also
moves at the end of the text fails at `steps_over`'s clause, `$` under `m` that looks
at the character before instead of after fails at `look_holds`'s clause, a proof that
uses the boundary of `at` where that of `next_at` is needed fails in `prove-6`, and
`find` claiming `Accepts` from `start + 1` fails at `find`'s clause. For property 13, a
checker of a choice that lets a branch jump anywhere before the end (`target > end` for
`target != end`) fails at its loop invariant, one of `sub{n,}` that takes the split
back to the start of the whole repetition instead of the last copy fails at its answer,
one of a choice that accepts a single branch as the empty span (`Some(at)`) fails at its
`frag` clause, a `compile` that does not read its code back fails at `compiled`, and
swapping two parts of a fragment lemma's run invariant fails in `proofs/Fragments.antt`.
For property 15, `compiled-complete` reading the `Frag` where the `Match` instruction is
fails the build, and a scan that skips the first range (`1..table.len()`), which keeps
its `found` clause, fails at its loop invariant. For property 16, a binary search that
moves past one range too many (`lo = mid + 2`) fails at its loop invariant, and a
`ranges_sorted` that lets a range end where the next starts (`>` for `>=`) fails at
its answer. For property 17, an `add_thread` that pushes a split's first branch for
its second fails at the closure's walk (and at the soundness walk), a `first_bytes` that
follows a jump to one past its target fails at its walk invariant, and a program
anchored when it starts with `$` fails at `anchored-zero`. For property 18, a skip
that passes every `a` byte even where a match can start fails at the skip loop's
invariant, an anchored stop that fires at 0 too fails at its answer, a loop over only
the first half of the threads fails at the answers at the end of the text and of a
turn, and an `ascii_looks` that starts at the second instruction fails at its loop's
invariant. For property 14, a `same_span` that
compares one span's start with the other's end fails at its clause, and giving `\>` the code of `\<` in both the spec and the code (so that
the proof still holds) fails the differential test of `==`; so does a `\B` code that
ignores the Unicode bit, which also fails the test of values that differ in one leaf.
For property 19, a search that returns at the first match when `earliest` is false
fails at its `leftmost` clause, and a `specs.Leftmost` that also rules out a match from
the start of the one found fails at the answers that give it. For property 20, a last
code point one too low in `PERL_WORD_HI` fails at `code-is-perl-word`, a search that
moves past one range too many (`a = mid + 2`) fails at its loop invariant, a fast path
that takes in Latin-1 (`code < 0x100`) fails at `is_word`'s clause, and a `\w` built from
the second range on fails at its loop's invariant.

## Agreement with the Rust twin

`src/tests/differential.rt` runs this crate and `//crates/exo_regex` on the same
inputs (`test_deps` in `BUILD.bazel`). Compiling must agree (both accept, or both refuse
with the same message, kind, span and text, and both programs have the same number of
instructions), and every match must be the same: `find_iter`, `count_matches`,
`is_match`, `is_match_with`, and `find_at` / `find_at_with` at every offset of every
text, including offsets inside a character and past the end. One `Scratch` is
reused across all the patterns of a test, large and small, as the server reuses it.

- every distinct pattern of the generated table (`cases.rs`, computed by the `regex`
  crate) under all four combinations of `i` and `m`, on all 26 table texts;
- every error pattern of the table, under two flag sets, and a dozen more for the error
  text's rarer layouts (several lines, ten or more, `\r\n`, a span across lines, a
  second span before the error's own), where `Error::text` itself must also be what
  the twin's `Display` writes;
- 1,500 random expressions from the syntax's pieces (groups, flags, classes, Unicode
  properties, assertions, repetitions) on random texts;
- 2,500 random expressions under random builder options (`unicode`, `crlf`,
  `dot_matches_new_line`, `swap_greed`, `ignore_whitespace`, `i`, `m`) and, for half of
  them, small nest, pattern and program limits;
- 4,000 random strings of syntax characters;
- every table pattern on every table text with a scratch started a few steps short of
  the wrap of its generation counter, so that the searches cross the wrap;
- the syntax tree (`parse`) and lowered form (`lower`) of every table pattern, compared
  by their `Debug` text; `escape`, and that an escaped text matches itself whole;
- `==` on the syntax tree, on `Hir` and on `Lowered` over every pair of about 110
  patterns that differ in one place and 290 table patterns (and on the `Repetition`,
  `Group`, `ClassBracketed`, `ClassSetNode` or `ClassSetItem` at the top of two
  trees): the two crates say "equal" for the same pairs, and every tree equals itself
  and its clone. A second test builds values that differ in one leaf only, which
  patterns can't always reach (every variant of every leaf type, a `Look` with and
  without Unicode, class indices, ranges, parts deep in a list or a class), and checks
  that each type's `==` holds only between a value and itself;
- `is_word`, `is_word_ascii`, `is_alphabetic`, `is_alphanumeric`, `is_whitespace`,
  `general_category`, `is_meta_character`, `is_escapeable_character` on every code
  point, and `case_fold_partners` on every 61st;
- pathological patterns (`(a+)+b`, `(a*)*b`, `(?:a?){30}a{30}`, ...) on a 3,001-byte text,
  with `find_iter`, `is_match` and `find_at_with` at every 37th offset and the last 40.

The twin's own tests (`tests/{cases,engine,syntax,unicode}.rt`) run here unchanged;
`engine.rt` adds five: the work bound's (property 2); one that the ASCII table
`compile` builds with `in_ranges_scan` holds what the binary search `in_ranges` finds,
for every class of the table patterns (under their flags) and a few more (`\w`, `\p{L}`, `[^\x00-\x7f]`,
...), and that the two agree on 2,000 random sorted tables (property 15); and one that
the matcher's class lookup finds what the scan finds, on every character below U+0800
and every 61st above (the binary search above 128), for those classes, that every class
the lowering builds for them is sorted and `compile` refuses none of them, and that
`ranges_sorted` accepts 2,000 random sorted tables and refuses each of them that has
two ranges or more once two of its ranges are swapped (property 16); and one that
`lead_byte` gives the first byte of every character, and that every match that a
search without the skip and the stop (the program with an empty `first_bytes` and
`anchored_start` false) finds from every boundary of the table's texts, for the table
patterns and a few more (`^a`, `\Ax`, `a|^b`, ...), starts with a byte of `first_bytes`
when it is not empty and at 0 when the program is anchored, and is the match that the
search with them finds (property 17). A `first_bytes` that follows a jump to one past
its target fails it. The fifth checks that `compile`'s new check never refuses: every
table pattern and a dozen more (`\bfoo`, `(?-u)\bfoo`, `\w+`, ...) that lowers
compiles, and the code has
an assertion that takes word characters to be Unicode's only if the pattern has one, and
both kinds occur, as does a pattern whose Unicode assertion has no code (`(?:\b){0}x`)
(property 18).
Its test of leftmost-first order (`leftmost_first_not_leftmost_longest`) has four
cases where a match from a later start is seen first while an earlier attempt is still
alive, one with a two-byte character (`abc|b` on `abc` is `(0, 3)`; property 19).

`words.rt` (property 20) compares `is_word`, and `is_word_char` with Unicode on and off,
with the twin on every character, and counts the word characters (144,667); checks that
`\w` holds exactly those, in 796 ranges in order and apart, and that `\w`, `\W` and
classes made with them lower as the twin's do; and compares every word assertion with the
twin's on texts with letters, marks, digits, connectors and join controls beyond ASCII.

## Open goals and what is not proved

- **The order of matches.** A search finds a match when there is one, for patterns
  without Unicode word assertions (property 18; see "Word characters beyond ASCII"),
  every match it reports is one the pattern has (property 13), and it starts at the
  leftmost boundary any match starts at (property 19). Nothing yet says that, from that
  start, it ends where a backtracking engine's would, by the priority of the branches
  and repetitions (step 11d2). The differential tests stand in for it, as the twin's
  notes already say (property 7 there).
- **The checker accepts the compiler's code.** That `check_hir` accepts the code that
  `emit_hir` makes for every tree the lowering builds, so that `compile` never refuses
  a pattern that fits its limit, is tested (every pattern of the differential tests),
  not proved. If it failed, the pattern would be refused as too big, never matched
  wrongly.
- **Word characters beyond ASCII.** They are pinned (property 20), and `look_holds`
  answers every assertion exactly. The search's completeness and its leftmost start
  (properties 18 and 19) still take the premise `specs.AsciiWords`, a pattern without
  Unicode word assertions. The pinned word characters should let it go; dropping it is
  open (step 11c4).
  That `PERL_WORD` is what Unicode 16 says is not proved: it is regex-syntax's
  generated table, and the test compares it with the twin's `is_word`, computed from
  the general categories and Other_Alphabetic, at every character.
- **The cost of a turn.** The work bound counts loop turns; that each turn costs a
  bounded time (property 2) is argued, as are the costs of `reset` and of the wrap.
- **Boundaries from `find_iter`.** `Matches::next` returns the same matches as
  `find_at`, but `Iterator::next`'s clauses are the trait's, so the boundary clause
  is not restated there.
- **Class indices of the compiled program.** The lowering proves that every class
  index is in range (property 7), but `compile` does not take that as a `requires`, and
  `specs.Compiled` covers jump targets, not that every `Class(i)` has
  `i < length classes`. Nothing needs it yet: the matcher reads classes with `get`, and
  property 13 holds whatever the index (a `Class` out of range matches nothing, in the
  program and in `HirMatches`). Completeness may need it, with the class count in the
  compiler's `Step`.
- **The compiled tables against the twin's.** The differential tests compare the
  number of instructions and every match, not the instruction list, `first_bytes`, the
  ASCII table or `anchored_start` (the twin's `Program` is private to it). A table that
  only marked extra first bytes would match the same and only skip less.
- **The compiler against the matcher.** `Compiled` is what the matcher could rely on, but
  `vm::search` is total on any program and does not take it as a `requires`.
- **The parser against the syntax.** No contract says which tree a pattern parses to,
  that every span lies within the pattern, or that the nesting limit is kept (the
  heights are checked as in the twin). The differential tests compare every table
  pattern's tree with the twin's, and 4,000 random strings of syntax characters agree
  on acceptance and on every error.
- **The saturating additions never saturate.** That a height or a position stays far
  below the maximum is argued above, not proved.
- **The lowering against the twin's** is tested (the `Debug` text of every table
  pattern's lowered form), not proved: no contract says which set a class stands for.
- **`ClassSet`'s invariant** (sorted, disjoint, not touching) and the set laws of its
  operations: not stated. `compile` checks that every class is sorted instead
  (property 16); that it never refuses one is tested.
- **Completeness of the searches in the Unicode tables** is not stated; only their
  totality is: `partition_id` (the `(start, id)` partitions), and `in_ranges` on the
  constant tables (`OTHER_ALPHABETIC` in `unicode.rt`, `WHITE_SPACE`), whose `every`
  clause needs `SortedRanges` of the table, which nothing states or checks yet. The word
  table's search is the exception (property 20).

## Plan

The follow-up to the first port (issue #10) moves the rest to plain `#[total]` Rattle in
a series of pull requests, each after the previous one merges:

1. (#87, merged) a plain root, so that the crate is confined; `compile.rt` total with
   `Compiled`; `find_iter` ends.
2. (#102) `hir.rt`, `class.rt`, `unicode.rt`, `ast.rt`: lowering total over the
   syntax tree, with every class index in range.
3. (#107) `parse.rt`: the parser total, and with it `lower_with` and `Regex::new`.
4. (#115) Matches start and end on character boundaries.
5. (#140) The work bound: one thread per instruction (`specs.Fits`), and the total
   work of a search as a number (`search_counted`).
6. (#149) Soundness: every match reported is a run of the compiled program
   (`specs.Accepts`).
7. (#158) A spec of `Hir` matching (`specs.HirMatches`, `specs.PatternMatches`),
   for this crate's next steps and for the crates that search with it to state their
   contracts against.
8. (#175) The compiler against it: a run of the compiled program that is accepted
   is a match of the pattern. `Regex` keeps the lowered tree it was compiled from, and
   `find` ensures `HirMatches` of that tree for what it reports, which is what a crate
   that holds a `Regex` can state its contracts with. Which tree a pattern string
   lowers to stays open (see "The parser against the syntax").
9. (#192) No dialect code outside `equal.rt` and the tests: `error.rt` (with a
   total `Error::text`, so that total callers such as `exo_mcp_rt` can show the
   error), `tables.rt` and the `Debug` impls (`show.rt`) are plain Rattle.
10. (#211) `PartialEq` for the trees in plain Rattle: a spec of `eq` for each tree
   type and the proof that it is an equivalence (by induction over the trees), so
   `==` on the trees stays as in the twin and no dialect code is left outside the
   tests. `is_match` and `is_match_with` say that a `true` is a match of the pattern.
11. Completeness and leftmost-first order, in four steps:
   - 11a (#235): the compiled program accepts every match of its pattern
     (`compiled-complete`, property 15).
   - 11b (#251): the matcher's class lookup is complete (property 16): the classes
     checked sorted, and `in_ranges` complete on a sorted table.
   - 11c: a search finds a match when the program accepts one, and with it the `None`
     and `false` of `find_at_with` and `is_match_with`; first for patterns without
     Unicode word assertions, so that the crates that search with this one can state
     theirs early, and then for all once the word characters beyond ASCII are pinned
     down (see "Word characters beyond ASCII"). In four parts: 11c1 (#273), the
     pieces (property 17); 11c2 (#292), the search loop and the `None` and `false`
     clauses for patterns without Unicode word assertions (property 18). Then 11c3 (#315):
     the word characters pinned (property 20). 11c4, dropping the premise from properties
     18 and 19, is open.
   - 11d: the match found is the leftmost-first one. 11d1 (#307): it starts at the
     leftmost boundary a match starts at (property 19). 11d2: from there, it is the one
     the priority of the threads gives.

## The word table

`PERL_WORD_LO` and `PERL_WORD_HI` in `src/tables.rt`, and `perl_word` in
`specs/Words.antt`, are what this script prints, given the path of
`src/unicode_tables/perl_word.rs` of regex-syntax 0.8.12 (`ucd-generate perl-word
ucd-16.0.0`):

```python
import re, sys

def code_point(x):  # "a", "\\" or "\u{1d7cb}"
    return int(x[3:-1], 16) if x.startswith("\\u{") else ord(x[-1])

def fill(items, indent):
    line, out = indent, []
    for item in items:
        if len(line) + len(item) > 100:
            out.append(line.rstrip())
            line = indent
        line += item + " "
    return "\n".join(out + [line.rstrip(" ,")])

item = r"'(\\u\{[0-9a-f]+\}|\\?.)'"
pairs = re.findall(rf"\({item}, {item}\)", open(sys.argv[1], encoding="utf-8").read())
table = [(code_point(a), code_point(b)) for a, b in pairs]
for k, name in enumerate(("PERL_WORD_LO", "PERL_WORD_HI")):
    print(f"pub(crate) const {name}: [u32; {len(table)}] = [")
    print(fill([f"0x{r[k]:X}," for r in table], "    ") + "\n];")
print("perl_word = [\n" + fill([f"(0x{a:X}, 0x{b:X})," for a, b in table], "    ") + "\n  ]")
```

## Rattle library gaps met

- `Vec::get`'s contract speaks through `specs.slice.Gets`; the tactic set
  `with_elements` bridges it to `get_elem?` for bounds goals, but for facts about the
  element read from a field of a `&mut` struct (`scratch.current.starts`) the answers in
  `proofs/Lib.antt` take the facts by hand, with `prove!` in the body to state them.
- No library lemma says that every element of `xs ++ [x]` is in a range when those of
  `xs` are, nor counts the elements that differ from a value; `all_in-push`,
  `all_in-widen` and `unmarked-set` are proved here. Nor does one give the length of a
  vector after `resize` (`resize-length`, through `AreClones`).
- No library lemma turns the character that `first_char` reads at `at` into the last
  one of the text before `at + its width` (what `chars().next_back()` gives there);
  `first-last` is proved here, from `take-add`.
- Rattle has no ghost local variables, so the work of a search is a real counter
  (`search_counted`'s second result) rather than a ghost one.
- `char::is_ascii_alphanumeric` was not used in plain code (written as comparisons), to
  keep `word.rt` independent of the library's Unicode tables.
- A dialect function, even a constructor such as `Error::limit` was, can't be called
  from total code: `compile` returns its own `TooBig` and its caller builds the `Error`,
  and the constructors moved to a plain module (`raise.rt`) for the lowering.
- `char as u32` on a `char` read out of a slice (`Inst::Char(c)` from `insts[pc]`) leaves
  the goal `c < 2^32`, since an element read from a slice carries no range fact; it is
  done in a small total function (`code_of`) whose parameter does.
- A type that derives `Debug` can't be marked `#[total]` ("a macro derives this"), so
  `show.rt` writes `Debug` out, in plain code. A derived `PartialEq` on a `#[total]`
  recursive type (`Hir`, through `Box` and `Vec`) can't be total: the generic `eq` of
  `Box` and `Vec` asks the element's `eq` to end on every input (its `total_if` is
  `(x y) → size x y < limit`), which no size of the two trees compared bounds. So
  `equal.rt` writes each impl by hand: a `ghost eq` spec, a `#[total]` function with
  its own size, and the laws, which a hand-written impl owes, proved in
  `proofs/Impls/Equal.antt` and exported from `proofs/Impls.antt`.
  A derived `==` on a plain enum, called from total code, leaves goals too; a `match`
  does not.
- When the parser was ported, `ErrorKind`'s derived `==` and `Error::kind` were dialect
  code (loose), which total code can't call; the parser passes the kind it wants
  instead of comparing. `error.rt` is plain now and `Error::kind` is `#[total]`, but a
  derived `==` on an enum still leaves goals in total code (above), so the parser
  keeps passing the kind.
- A derived `Clone`'s contract on a type with fields (`Hir`, `Program`) gives
  `clone ≡ original` only given that the clones of the fields' types are equalities;
  the library has no lemma that bundles them, so the answer for `Regex`'s clone takes
  each law out of the field impl's `exact` (`law_from`) by hand.
- `for x in &vec` over a field of a dialect type (`classes[i].ranges`, while `ClassSet`
  was dialect code) left `remaining` goals of the slice iterator; an index loop has none.

## Size

Counted with `wc -l`, comments included.

| | lines |
|---|---|
| plain Rattle: `parse` 1,576, `tables` 1,379 (generated), `compile` 878, `equal` 727, `vm` 630, `hir` 597, `lib` 523, `error` 435, `ast` 391, `class` 348, `unicode` 245, `show` 146, `utf8` 117, `ranges` 113, `word` 72, `raise` 31 | 8,208 |
| dialect code: the tests, the twin's 3,535 (1,723 generated, 296 added), `differential.rt` 824 and `words.rt` 82 | 4,441 |
| specs (`specs/Lib.antt` 1,072, `specs/Words.antt` 231, mostly the table) | 1,303 |
| proofs (`proofs/Checker.antt` 928, `proofs/Searched.antt` 816, `proofs/Impls/Equal.antt` 725, `proofs/Fragments.antt` 666, `proofs/Lib.antt` 650, `proofs/Invariants.antt` 619, `proofs/Covers.antt` 508, `proofs/First.antt` 426, `proofs/Words.antt` 315, `proofs/Complete.antt` 313, `proofs/Match.antt` 231, `proofs/Sorted.antt` 206, `proofs/Compile.antt` 164, `proofs/Order.antt` 163, `proofs/Search.antt` 152, `proofs/Utf8.antt` 132, `proofs/Pattern.antt` 61, `proofs/Classes.antt` 44, `proofs/Work.antt` 38, `proofs/Same.antt` 30, `proofs/Impls.antt` 20) | 7,207 |

A proved build of the crate and its tests, with Rattle's standard library already built,
takes about 60 to 90 seconds on four cores; a `.dev` recheck about 30 seconds. The tests run
in about four seconds.

## Where to split

Over the thousand-line guide, as the twin is. The cut the twin's notes give fits here
too, and it puts the verified code in the smallest crate: `exo_unicode` (`tables`,
`unicode`, `class`, `ranges`, `word`), `exo_regex_syntax` (`ast`, `parse`, `error`), and
`exo_regex` (`hir`, `compile`, `vm`, `utf8`, `lib`). A split would only shorten
rebuilds, which take under two minutes now.

## Commands

From `rattle/`:

```sh
bazel build //rattle/crates/exo_regex:all                # proves the crate and its tests
bazel test //rattle/crates/exo_regex:exo_regex_rt_test   # runs the tests, differential ones too
bazel run //rattle/crates/exo_regex:exo_regex_rt.dev     # rechecks only what changed
```
