# exo_json_rt

`rust/crates/exo_json` written again in plain Rattle (`.rt`) with contracts, specs and
proofs. It has the same API, except for the differences listed below. Its tests are the
twin's tests, plus a differential suite that runs both crates on the same input.

## What is proved

`bazel build //rt/crates/exo_json:exo_json_rt` proves all of this. No goal is closed
with `proved = False` or by weakening a contract.

- **The parser never panics and always ends.** `parse`, `parse_bytes` and
  `parse_bytes_with_depth` are `#[total]` for every byte slice, as is every scanner they
  call (`skip_whitespace`, `string`, `escape`, `unicode`, `number`, `digits`, `literal`
  and the rest). Each scanner's contract keeps the position in `pos ..= bytes.len()` and
  moves it forward on success. The main loop's measures are `len - pos` for both
  `'parse` and `'close` (`proofs/Invariants.antt`).
- **Dropping or cloning a value ends.** `Value` and `Map` are `#[total]`, with derived
  `Drop` and `Clone`. The recursion steps from a value to a smaller one, measured by
  `specs.size` (the number of arrays and objects in it). `proofs/Sizes.antt` proves that
  each element of a `Vec<Value>` is smaller than the array or object that holds it.
  `Map::from_entries` and `Map::from_lists` are `#[total]` too, and so is the
  sort-based removal of repeated keys behind them.
- **Parsed values nest at most `max_depth` deep.**
  `parse_bytes_with_depth(bytes, max_depth)` ensures
  `result ≡ Ok value → specs.depth value ≤ max_depth`, where `depth` is 0 for a scalar
  and 1 for `[]` or `[1]`. `parse` and `parse_bytes` ensure the same with
  `DEFAULT_MAX_DEPTH` (127, spelled out, since a clause can't name the constant). The loop invariant
  `specs.Nested` says that at most `max_depth` containers are open, and that the values
  gathered by the one at index `i` nest at most `max_depth - i - 1` deep.
  `proofs/Depth.antt` proves it with lemmas for pushing a frame, popping one and pushing
  a value. Objects close through `Map::from_lists`, whose contract says that the map's
  values are no deeper than the values it was given. That holds for both paths, the one
  that has no repeated keys and the one that removes them (`gather` moves each value it
  keeps out of the pool and leaves `null` in its place).
- **Number invariants.** `Number` has the ghost field `valid : specs.ReprIsValid repr`:
  `Neg` holds only values below zero and `Float` only finite values. Every constructor
  (`from_f64`, `from_parts`, the `From` impls, the parser) proves it. `from_f64`
  returns `None` for NaN and infinities, and `from_parts` refuses a negative magnitude
  above 2^63.
- **No overflow, out-of-bounds index or bad cast anywhere in the crate.** Rattle proves
  this for every function. `#[total]` adds the absence of panics and loops.

## Open goals

- **Map keys are unique.** The parser and the tests show it, but it isn't proved. The
  natural statement is a ghost field on `Map` (`Nodup keys`). `Map` and `Value` form a
  recursive group, and a type in such a group can't have a ghost field (Rattle's
  `compiler/proving/statements/README.md`, "Recursive types": "only a type that recurs
  just as a `Box` of itself may have a ghost field"). The fallback is a contract on each
  constructor and mutator (`Nodup old → Nodup new`). The library has what that needs:
  `PartialEq::eq` ensures `result ≡ eq self other` (`library/core/src/cmp.rt`), `&str`
  and `String` equality is `cmp.text_eq` (`library/core/specs/Impls/Containers.antt`,
  `library/std/specs/Impls/Owners.antt`), and `&str` order is the total order
  `cmp.text_cmp`. What is missing is the proof itself, and this stream didn't attempt it:
  - `Map::from_lists`, the path the parser takes, sorts positions by key with `sort_by`
    and looks for equal neighbours (`has_repeat`, `without_repeats`, `gather`). The
    proof would go from `sort_by`'s contract with `compare_keys` to "sorted, with no
    equal neighbours, so distinct", and then through the `source` table that
    `without_repeats` builds.
  - `insert` needs `position`'s scan to ensure that `None` means the key is absent.
    `remove` needs `Nodup` kept by `Vec::remove`, and `sort_keys` needs it kept by the
    permutation that it rebuilds through `Option` slots.
- **`parse(to_string(v)) == Ok(v)`.** This isn't proved. Two gaps block it:
  - Floats print through `format!("{:e}", f)`. Its contract (`library/std/src/fmt/float.rt`,
    `show`) is `WritesSome … (λ _. ⊤)`, which says nothing about the digits. The way back
    has a spec (`FromStr for f64`, `ParsesFloat`), but the way out doesn't.
  - Strings: `write_escaped` and the parser's `string`/`escape`/`unicode` would need specs
    for UTF-8 decoding of escaped text (`\uD83D\uDE00` pairs included), and a lemma that
    unescaping inverts escaping. No such specs exist in `library/core/specs/Text`, and
    writing them is a project of its own.

  Tests check the property at run time instead. In `tests/differential.rt`, `agree`
  re-parses this crate's compact and pretty text for every value that both crates
  accept (the corpus, every cut of every seed, 40,000 mutated documents) and compares it
  with `Value::equals`. `tests/printing.rt` has `round_trips` and
  `floats_read_back_as_the_same_bits` (200,000 random finite `f64`s, as in the twin), and
  `tests/hostile.rt` re-parses the survivors of its mutations.

## Differences from `rust/crates/exo_json`

- `Value`, `Map` and `Number` don't implement `PartialEq` or `Debug`, so neither does
  `ObjectBuilder` (the twin derives `Debug` on it). `f64` equality isn't
  reflexive, and a derived `PartialEq` on `Map` would compare key order, which the twin's
  hand-written one ignores. Use `Value::equals` / `Map::equals` (keys in any order, as in
  the twin) and `Number::same`. Tests compare printed text, or use these methods.
- `Map` keeps its keys and values in two lists rather than one list of pairs. So there is
  no `entries()`, `iter()` or `IntoIterator`, and the accessors return slices rather than
  iterators: `keys()` is `&[String]` (the twin's yields `&str`), `values_mut()` is
  `&mut [Value]`, and the new `values()` is `&[Value]`. `entry(i)` gives the pair at an
  index.
- `From<Vec<T>> for Value` and `ObjectBuilder::field_if` also ask for `T: Drop` /
  `V: Drop`. Plain Rattle types are linear unless they derive `Drop`, and both may drop a
  value they were given.
- `Map::from_entries` behaves as the twin's: it sorts an index once (O(n log n)), and a
  repeated key keeps its first position and its last value. It splits the entries into
  two lists and calls `Map::from_lists` (crate-private), which the parser also uses to
  close objects.
- The parser's private types renamed their variants (`Frame::Items`/`Fields`,
  `Begun::Whole`/`Opened`/`Keyed`), so that the names their specs see don't clash with
  `Value::Array`/`Object`.
- `int → f64` conversions go through `f64::rounded_from`, because a plain `as` is allowed
  only where the conversion is exact.

## Tests

`bazel test //rt/crates/exo_json:exo_json_rt_test` runs 74 tests: the twin's parsing,
printing, value and hostile-input tests, and `tests/differential.rt`. That suite calls
`exo_json` (Rust dialect, a `test_deps` dependency) and checks that both crates give the
same result for each input. Either both accept it, print the same compact and pretty
text, and this crate's text parses back to an equal value, or both refuse it with the
same error kind, offset, `Display` and line/column. It also covers depth limits, number
printing, `Number::as_f64`, map edits (`insert`, `remove`, `sort_keys`) and JSON
pointers.
The functions there are `#[unconfined]`, because the Rust-dialect crate's functions are.

## Where to split

The code is about 2,400 lines without its tests, past the size at which
`rattle/CONVENTIONS.md` asks for a split. The twin's split applies here too: `exo_json`
(value, map, number, parse, print) and a crate for `decode.rt` and `builder.rt`. Another
option is to move the float layout (`write_f64`, `even_neighbour`, `is_half`) into its own
crate, since the round trip's open goal sits there.
