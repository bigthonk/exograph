# exo_syntax_rt

The native Rattle port of `exo_syntax` (`../../../rust/crates/exo_syntax`, the
Rust-dialect twin): `.rt` sources with contracts, AnTT twins in `specs/`, invariants
and answers in `proofs/`. Issue #10, the exo_syntax stream. The Bazel target and crate
name is `exo_syntax_rt`, so that its tests link the twin `//rust/crates/exo_syntax`
beside it.

Status (2026-12-21): the crate's pure core is ported and proved; the language scanners
and the manifest readers are not (see "Not ported"). `bazel build
//rt/crates/exo_syntax:exo_syntax_rt` proves every function, with no `proved = False`,
no `unproved` module and no axiom, and `bazel test
//rt/crates/exo_syntax:exo_syntax_rt_test` passes 15 tests, 5 of them differential.

## Public API

```rust
pub fn nests_too_deep(src: &[u8]) -> bool;
pub fn has_very_long_lines(src: &[u8]) -> bool;
pub fn signature_text(raw: &str) -> String;
pub fn normalized_route(raw: &str) -> Option<String>;
pub fn route_is_specific(route: &str) -> bool;
pub fn routes_match(a: &str, b: &str) -> bool;
pub fn grpc_method(literal: &str) -> bool;
pub fn manifest_kind(path: &str) -> Option<&'static str>;
pub enum SymKind { .. }   // as_str, is_container
pub enum RefKind { .. }   // as_str
pub const MAX_PARSE_BYTES, MAX_NESTING, MAX_LINE_BYTES, MAX_MEAN_LINE_BYTES,
          MEAN_LINE_MIN_BYTES, MAX_SIGNATURE_BYTES;
```

Each has the twin's name, signature and behaviour. Crate-internal helpers ported with
them: `text.rt` (`at`, `sub`, `char_len`, `ws_len`, `lower`, `eq_ignore_case`,
`is_name_byte`, `is_name_start`, `count_le`, `trim`) and `route.rt` (`http_method`,
`normalize_route`, `is_grpc_method`).

| File | Holds | Twin |
|---|---|---|
| `src/lib.rt` | the limits, `nests_too_deep`, `has_very_long_lines` | `lib.rs` |
| `src/text.rt` | bytes, white space, case, names, binary search, `trim` | `text.rs` |
| `src/signature.rt` | `signature_text` | `text.rs` (`signature_of`) |
| `src/route.rt` | routes, HTTP methods, gRPC names | `route.rs` |
| `src/model.rt` | `SymKind`, `RefKind` | `model.rs` |
| `src/manifest.rt` | `manifest_kind` | `manifest.rs` |
| `src/tests.rt` | the twin's cases, and differential tests | `src/tests/*.rs` |
| `specs/*.antt` | the twins that contracts name, one file per source file | |
| `proofs/Invariants.antt` | 22 loop invariants, with their measures, for 19 functions | |
| `proofs/Lib.antt` | the default tactic, 7 lemmas, 4 answers | |

## What is proved

Every function in `src/` but the tests is `#[total]`: it ends and never panics, so
every index is in bounds, no arithmetic overflows and every cast fits, for any input.
On top of that, these contracts state exactly what a function returns, as an AnTT
twin of the twin's algorithm:

- `nests_too_deep`: `result ≡ specs.nests 0 0 src` (`specs/Limits.antt`), the bracket
  and angle counts with ℕ's `-` for `saturating_sub`. The specs name the crate's
  constants (`types.MAX_NESTING` and the others), so a changed limit changes the spec. Both counts stay at most
  `MAX_NESTING` before each step, which the loop invariant carries, so `+ 1` needs no
  saturation; the twin's `saturating_add` never saturates either.
- `has_very_long_lines`: `result ≡ specs.long_lines src`: the scan of line lengths,
  the last line without `\n`, and the mean test written as the twin writes it.
- `routes_match` and `route_is_specific`: in terms of `specs.segments`, which is
  `str::split('/')` as a recursive definition (`specs/Route.antt`, `split_from`):
  `result ≡ all_match (segments a) (segments b)` and
  `result ≡ any_specific (segments route)`. The code splits as the twin does and
  compares the lists.
- `manifest_kind`: `specs.manifest_kind path`, the twin's ten rules over
  `base_name path` and `dir_name path`, each defined from the index after the last `/`
  (`specs/Manifest.antt`).
- `SymKind::as_str`, `SymKind::is_container`, `RefKind::as_str`: one clause per
  variant (`specs/SymKinds.antt`, `specs/RefKinds.antt`).
- `grpc_method` and `is_grpc_method`: `result ≡ specs.is_grpc_method literal`, the
  twin's steps as a chain of definitions: a leading `/`, the first `/` after it
  (`find2`), the last `.` of the service (`last_from`), every part of
  `split_from '.' package` an identifier (`is_ident`), and a capital first letter on
  the service and the method.
- `http_method`: the first of the eight methods that `eq_ignore_case` matches, in the
  twin's order.
- `find_byte` (`find2`, the first index of either byte) and `last_index_of`
  (`last_from`, the last index), `split` (`split_from`), `after_scheme` (what follows
  `http://` or `https://` in either case) and `has_blank_or_control` (`any_blank`: some
  index starts white space, a C0 control, DEL or a C1 control).
- `eq_ignore_case`, `ws_len` (Unicode `White_Space` by its UTF-8 bytes), `char_len`,
  `lower`, `is_name_byte`, `is_name_start`, `at`, `sub`: exact twins in
  `specs/Text.antt`.
- `count_le`: given `Sorted values`, the result `r` is at most `length values`, every
  value before `r` is at most `x`, and every value from `r` on is above `x`. That is
  the whole specification of a binary search; its invariant's preservation is the one
  goal answered by hand at length (`proofs/Lib.antt`).
- `signature_text`: at most 403 bytes (400, then `…`).
- `normalize_route`: a returned route starts with `/` (so it is not empty).

Each exact contract was checked against a planted bug: changing `"pom"` in
`manifest_kind`, a byte in `next_angles`, one disjunct of `segments_match`, a kind's
text, a kind's `is_container`, one byte of `find_byte` and the method's capital in
`is_grpc_method`, the C1 range of `blank_at` and the scheme of `after_scheme` each
made the build refuse that function. A planted bug in
`normalize_segment`, which has no exact contract, failed `same_texts_as_the_twin`.

## Open goals and properties not stated

No goal is open: the build proves every contract that is written. What follows is not
claimed:

- `normalized_route`, `normalize_route`: only totality and the leading `/`; its steps
  `after_scheme`, `find_byte` and `has_blank_or_control` have exact contracts, but
  `trim` and `normalize_segment` do not. The rest of the twin's doc comment (no query
  or fragment, every parameter written `{}`, no empty segment, no trailing slash) is
  not stated. An exact twin of `normalize_segment` needs fuel, since its inner loop
  skips a bracketed group, so the next turn's input is no sub-term of the list.
- `signature_text`: the length bound only. That the text has no white space but single
  spaces and no line end holds only for UTF-8 input, and the proof needs UTF-8 lemmas
  that relate a lead byte to its continuation bytes; not attempted.
- `trim`: totality only.
- `normalized_route` and `signature_text` turn bytes into a `String` with
  `String::from_utf8`, falling back to empty text as the twin's `string_of` does. That
  the fallback never happens for `&str` input is true but not proved.

## Deliberate differences from the twin

None in behaviour; the differential tests check it. In the code:

- `nests_too_deep` uses `+ 1` and an explicit `if depth > 0` instead of
  `saturating_add`/`saturating_sub` (see above). `normalize_segment` writes the
  twin's `saturating_add` on its `u32` depth as `if depth < u32::MAX`.
- `last_index_of` walks forward and keeps the last match; the twin walks back. The
  package's dotted parts are split first and then checked, where the twin checks each
  as it finds it; both stop at the first part that is no identifier.
- `route_is_specific` and `routes_match` build `Vec<Vec<u8>>` segments instead of
  `Vec<&[u8]>`, so the loop invariant of `split` is one list equation.
- `signature_text` checks that the separating space and the next character fit
  before pushing the space; the twin pushes the space, checks, and drops trailing
  spaces when cut. Both give the same bytes, since a space is only ever followed by a
  character or by the cut.
- `manifest_kind` finds the last `/` walking forward and keeping the last one; the twin
  walks back from the end. Its `ends_with`/`starts_with` are small functions over
  `same_bytes`, so their contracts are this crate's own.
- `trim` writes the twin's `for len in 1..=3` as three `if`s.

## Not ported

About 31,000 of the twin's 32,600 library lines: the eleven language scanners
(`rust_*`, `py_*`, `go_*`, `js_*`, `ts_scan`, `java_*`, `cs_*`, `c_*`, `cpp_scan`,
`rb_*`, `brace.rs`), `out.rs` (scopes, caps, row order), `iface.rs` (`.proto` and
OpenAPI), the manifest readers (`manifest.rs` with its TOML reader, `npm.rs`,
`gomod.rs`, `pypi.rs`, `xmlman.rs`, `gem.rs`), the rows of `model.rs` (`Sym`, `Ref`,
`Dep`, `Api`, `Extracted`, `Error`), and so `extract`, `extract_capped`, `manifest` and
`iface`. Also the route helpers that only scanners call (`is_client_call`,
`is_router_name`) and the text helpers that only those call (`string_literal`,
`replace_interpolations`, `push_compact`, `string_of`, `push_bytes`).

The twin's own NOTES.md ("Where to split") gives the order: `exo_syntax_core`
(`model`, `text`, `route`, `out`; this crate is most of it, without `out.rs`), then one
crate per language with its lexer first, then `exo_manifest`. Each should be its own
native crate near a thousand lines, as the conventions ask: one crate of 30,000 lines
would be reproved whole after any edit and may meet AnTT's step limit
(`rattle/TOOLCHAIN.md`). The lexers are the next good target: "every token span is in
bounds, non-empty and ascending, and each loop consumes a byte" is the same kind of
claim as `nests_too_deep`'s, which the default tactic proved with an invariant alone.
A lexer can only be compared with the twin through `extract`, since the twin's lexers
are private, so its differential tests need its scanner too.

## Differential tests

`BUILD.bazel` gives the library `test_deps = ["//rust/crates/exo_syntax"]`, and
`src/tests.rt` calls the twin as `exo_syntax::…`. The twin's root is a `.rs` file, so
its functions are unconfined and the tests that call them are `#[unconfined]`.

- `same_limits_as_the_twin`: 3,000 pseudo-random byte strings of up to 64 bytes over 48
  bytes that the functions treat specially (brackets, `/`, `{`, `}`, `%`, white space,
  bytes of two- and three-byte white space, `0x7F`), plus contents of up to 90,000
  bytes (up to 9,000 repetitions of a piece) made to sit at the nesting and line
  limits, and contents of 4,095 to 4,097 bytes with lines of 199 to 201 bytes, for the
  mean.
- `same_limits_as_the_twin` also compares one line of 4,095 to 4,097 bytes with no
  line end, `\n`, `\r\n` and `\n\n` after it (alone and after a `\r\n` line), and 20
  or 21 lines of 199 to 201 bytes with and without a trailing line end.
- `same_texts_as_the_twin`: every pair of 40 hand-picked texts (1,600 pairs), 4,000
  random byte pairs (those that are UTF-8), 4,000 pairs of texts made of whole
  characters and words (`/`, `{}`, `%`, `?`, `#`, two-, three- and four-byte
  characters, `http://`, ...), so that every pair is compared, and 2,000 routes built
  from segments so that pairs often match; each pair through `normalized_route`,
  `route_is_specific`, `routes_match`, `grpc_method`, `signature_text` and
  `manifest_kind`.
- `same_manifest_kinds_as_the_twin`: 34 paths (each rule, upper case, empty parts,
  trailing `/`, a `requirements` directory higher up) and 4,000 paths joined from
  manifest words, `/`, `-`, `_` and `.txt`.
- `same_long_signatures_as_the_twin`: texts of 99 to 402 repetitions of seven pieces
  (ASCII, two-byte, three-byte white space, line ends, `…`, a four-byte character,
  and one between ASCII), around the 400-byte cut.
- `same_kinds_as_the_twin`: every `SymKind` and `RefKind` (text, `is_container`), every
  limit constant, and the derived orders: `RefKind`'s against the byte order of the
  twin's texts, `SymKind`'s against the order of declaration. The twin's own `Ord` and
  `PartialEq` are impls of the Rust dialect, which a plain test cannot call.

The root Rust has counterparts of most of these functions (`src/syntax/walk.rs`:
`nests_too_deep`, `has_very_long_lines`, the signature text; `src/syntax/iface.rs`:
the route functions and the gRPC test; `src/syntax/manifest.rs`: the manifest kind).
The tests here compare only the dialect twin: the root crate is built by cargo alone,
so a `rattle_test` cannot link it. The twin's own tests carry the root's cases and the
rows the root stored for its fixtures, so the chain is root, then twin, then this
crate.

## Library gaps and Rattle notes

The functions use only `String::from_utf8`, `String::new`, `push_str`, `as_bytes`,
`as_str`, `Vec::new`, `push`, `pop`, `last`, `len`, `is_empty`, `as_slice`, slice
indexing and range slicing, each of which has a contract that the default tactic
reads. Nothing needed was missing (searched with `grep -RnE 'fn NAME\b'` over
`library/{core,alloc,std}/src` with links followed). Notes for the other streams:

- A variant named `Type` (in both `SymKind` and `RefKind`) is a reserved word in
  AnTT: a spec writes it `«Type»`, in the import and in each clause. So is
  `package`, which is why `is_grpc_method`'s local is `pkg`.
- The default tactic `(with_elements, elements, lengths, drop_next,
  drop_of_length-le, append-nil, append_assoc)`, with three one-line lemmas on
  `opt_add` for `find_byte`, proved every loop over `for &x in xs`
  from an invariant on `x-iterator`, and every index loop whose invariant is stated on
  `drop i xs`. Hand answers were only needed where a quantified fact has to be
  instantiated (`Sorted` in `count_le`) or a lemma needs induction (a length mismatch
  makes `eq_ignore_case`, `same_bytes` and `all_match` false).
- A range slice `&xs[a..b]` is specified as `drop a (take b xs)` (core's
  `specs.slice.between`); a twin written as `take (b - a) (drop a xs)` does not close
  by the default tactic, so `specs.sub` uses the library's form.
- In a loop's measure a `&mut v` is just `now.v`; in its invariant, `now.v.old`.

## Sizes

| | Lines |
|---|---|
| Code (`src/*.rt` but tests) | 1,041 |
| Tests (`src/tests.rt`) | 557 |
| Specs (`specs/*.antt`) | 372 |
| Proofs (`proofs/*.antt`) | 292 |

A proved build of the crate takes about 10 s once the Rattle standard library is
in the cache, and `exo_syntax_rt.dev` about 5 s.
