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

- **Every function is `#[total]`.** `src/lib.rt` has `#![total]`, so each function in the
  library (printers, `get`/`insert`/`remove`, the pointer walk, the decode helpers) is
  proved to end without a panic. There is no `#[unconfined]` in the library. The tree
  walkers are recursive and measured by `specs.size`, as `Drop` and `Clone` are:
  `write_value`/`write_items`/`write_fields` (`print.rt`), `Value::equals`/`items_equal`
  and `Map::equals`, and `sort_all_keys`. The parser bounds the depth, so the recursion is
  as deep as the derived `Drop`'s.
- **The accessors have functional contracts over the value spec** (`specs/Lib.antt`:
  a map is `make keys values`, read with `keys_of`/`values_of`; a value is `Null`,
  `Flag b`, `Numeric n`, `Text s`, `Array items` or `Object map`).
  - `Map`: `new` (empty, unique), `len`, `is_empty`, `get` (`seen result ≡ lookup map key`,
    the value at the first `text_eq` match), `get_mut` (`LendsValue`: the reference is that
    value, and the map after is the map with that slot set to what the reference ends as),
    `contains_key`, `keys`, `values`, `values_mut` (keys kept), `entry`, `insert`
    (`self.new ≡ inserted self.old k v` and `result ≡ displaced …`, for the key and value
    that `Into` gives), `remove` (`removed`/`taken`), `equals`
    (`result ≡ same_map self other`, keys in any order), `unknown_key`
    (`seen result ≡ first_unknown keys known`), `iter`/`entries`/`&Map::into_iter`
    (`result ≡ entries_of map`) and `Map::into_iter`.
  - `MapIter` and `MapIntoIter` are iterators whose model is the list of pairs that is
    left: `next_gives` is `YieldsFirstBy pair_view` / `YieldsFirst`, and `remaining` is
    `from_first`, so a `for` loop over a map can be `#[total]` downstream.
  - `Value`: `type_name`, `is_*`, `as_bool`, `as_number`, `as_i64`, `as_u64`, `as_f64`,
    `as_str`, `as_array`, `as_object` (`seen result ≡ string_of v` and so on; `as_f64`
    gives `AsF64` of the number),
    `as_array_mut`/`as_object_mut`/`get_mut`/`at_mut` (`Lends*`: the reference and the
    value after), `get` (`member`), `at` (`element`), `take` (returns the old value and
    leaves `Null`), `equals` (`same_value`: integers by value, floats by `==`, never an
    integer and a float, arrays in order, objects by `same_map`).
  - `Number`: `from_f64` (`Some` holds exactly that float, `None` only for a non-finite
    one), `is_i64`/`is_u64`/`is_f64`, `as_i64`/`as_u64`, `as_f64` (`AsF64`: exact for a
    float, the nearest float for a negative integer and for a positive one below 2^63),
    `same`.
  - Every `From` impl has a `from_gives`: `Value::from(b) ≡ Flag b`, `from(()) ≡ Null`,
    `from(n: Number) ≡ Numeric n`, `from(s) ≡ Text s` for `String`, `&str` and `&String`,
    `from(m) ≡ Object m`, `value_u64 (from(n)) ≡ Some n` for `u64`/`u32`/`usize` and
    `value_i64 (from(n)) ≡ Some n` for `i64`/`i32`, `IsFloatValue` for `f64` (`Null` exactly
    when not finite, else the number holding that float), `OptionGives` for `Option<T>`
    (`Null` for `None`, else what `T::into` gives), and "an array" for `Vec<T>`.
    `Number::from` gives `Pos n` for unsigned and `i64_of repr ≡ Some n` for signed.
  - `ObjectBuilder`: `new` (empty), `field`, `field_opt`, `field_if` (each is
    `inserted` on the inner map, or the map unchanged), `build` (`Object map`),
    `into_map`.
  - Decoding: every `Map::opt_*` and `Map::req_*`
    (`Optional`/`Required`: what each returns for a missing key, a `null`, a value of the
    right type and one of the wrong type, with the error's field, expected and found
    names), and `req`, with the private helpers `wrong`, `present` and `missing`.
    `opt_f64`/`req_f64` also ensure that the float returned is what `as_f64` reads from
    the number found (`ReadsF64`).
- **Map keys stay unique** (`specs.Unique map = Distinct (keys_of map)`, where `Distinct`
  says each key is missing from the keys after it). `Map::new` and `ObjectBuilder::new`
  ensure it; `insert`, `put`, `remove`, `values_mut`, `field`, `field_opt`, `field_if`
  and `into_map` ensure `Unique old → Unique new`. `proofs/Unique.antt` proves that
  `inserted` adds a key only where `index_of` found none and that `removed` keeps the
  rest distinct.

## Open goals

- **Unique keys for maps built by `Map::from_entries` / `Map::from_lists` and kept by
  `sort_keys`.** These are the paths the parser takes, so `Unique` of a parsed object is
  not proved, only tested (`tests/contracts.rt`). A ghost field on `Map` isn't possible:
  `Map` and `Value` form a recursive group, and a type in such a group can't have a ghost
  field (Rattle's `compiler/proving/statements/README.md`, "Recursive types"), so
  uniqueness is a contract on each constructor and mutator instead.
  - `Map::from_lists` sorts positions by key with `sort_by` and looks for equal
    neighbours (`has_repeat`, `without_repeats`, `gather`). `sort_by` ensures
    `Permutes` and `Sorts` (`library/std/src/slice/sort.rt`); the missing proof goes from
    those, with `compare_keys`, to "sorted with no equal neighbours, so distinct", and
    then through the `source` table that `without_repeats` builds.
  - `sort_keys` rebuilds the map through `Option` slots in sorted order; it needs the
    same permutation argument. It has no functional contract yet (sorted keys, same
    entries).
- **Pointers.** `pointer` and `pointer_mut` are total but have no functional contract:
  that needs a spec of RFC 6901 token splitting and `~0`/`~1` unescaping.
- **`From<Vec<T>> for Value`** only ensures that the result is an array. The pointwise
  statement (each element is what `T::into` gives) needs a loop invariant over the
  generic `vec::IntoIter<T>`, whose measure must be shown not to depend on ends
  (`loop-item-settled`); it wasn't done.
- **`ErrorKind::as_str`, `Error::line_column`** have no functional contract.
- **`Number::as_f64` for integers from 2^63 to `u64::MAX`.** `unsigned_to_f64` halves the
  value with a sticky bit, rounds that from an `i64` and doubles it by adding one to the
  exponent field. The contract doesn't cover this path; proving it needs IEEE lemmas about
  sticky-bit rounding and exact doubling. The differential suite (`tests/differential.rt`)
  compares it with the twin's `as f64` on edge cases and random values.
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
- `Map` keeps its keys and values in two lists rather than one list of pairs. So
  `entries()` can't return `&[(String, Value)]`: it returns the same iterator as `iter()`,
  `MapIter`, which yields `(&str, &Value)` (the twin's `entries()` yields
  `&(String, Value)`). `IntoIterator for Map` yields `(String, Value)` through
  `MapIntoIter` (the twin's is `vec::IntoIter<(String, Value)>`). The accessors return
  slices rather than iterators: `keys()` is `&[String]` (the twin's yields `&str`),
  `values_mut()` is `&mut [Value]`, and the new `values()` is `&[Value]`. `entry(i)` gives
  the pair at an index.
- The printer, `equals` and `sort_all_keys` recurse (measured by `specs.size`) where the
  previous version used explicit stacks, so that their contracts are structural.
  `sort_all_keys` sorts the children before their parent's keys; the result is the same.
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

`bazel test //rt/crates/exo_json:exo_json_rt_test` runs 78 tests: the twin's parsing,
printing, value and hostile-input tests, `tests/contracts.rt` and `tests/differential.rt`. That suite calls
`exo_json` (Rust dialect, a `test_deps` dependency) and checks that both crates give the
same result for each input. Either both accept it, print the same compact and pretty
text, and this crate's text parses back to an equal value, or both refuse it with the
same error kind, offset, `Display` and line/column. It also covers depth limits, number
printing, `Number::as_f64`, map edits (`insert`, `remove`, `sort_keys`) and JSON
pointers.
`tests/contracts.rt` checks the new contracts at run time: iteration order (borrowed,
owned and cloned iterators), unique keys after 2,000 random edits (`insert`, `remove`,
`values_mut`, `field`, `field_opt`, `field_if`), and what each `From` conversion gives.
The differential functions are `#[unconfined]`, because the Rust-dialect crate's functions
are. Test functions are `#[partial]`, since the library is `#![total]`.

## Where to split

The code is about 2,400 lines without its tests, past the size at which
`rattle/CONVENTIONS.md` asks for a split. The twin's split applies here too: `exo_json`
(value, map, number, parse, print) and a crate for `decode.rt` and `builder.rt`. Another
option is to move the float layout (`write_f64`, `even_neighbour`, `is_half`) into its own
crate, since the round trip's open goal sits there.
