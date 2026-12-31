# exo_json

A JSON library that stands in for `serde_json` in the MCP (JSON-RPC 2.0) server: a value
tree, a strict parser, and a printer that matches `serde_json` 1.0.157 byte for byte.
Std only, no `unsafe`, no recursion in the parser or the printer.

## Done

- `Value`, `Number`, `Map` (insertion-ordered object).
- Parser: RFC 8259, iterative, with a nesting limit. Errors carry a kind and a byte offset.
- Printer: compact and pretty (two spaces), iterative.
- Accessors, `Index`, JSON pointers, `ObjectBuilder`, typed field reads (`req_*`/`opt_*`).
- 63 unit tests and 1 doc test.

## Not done

- No streaming: the parser takes the whole input and the printer builds a `String`.
- No derive and no `ToJson`/`FromJson` traits. Protocol structs are written with
  `ObjectBuilder` and read with `Map::req_*`/`opt_*`; the crates that own the structs
  decide whether they want traits.
- No `f32`, `i128` or `u128` conversions, and no `json!` macro.
- Contracts and proofs (`specs/`, `proofs/` are empty).

## Public API in brief

```
parse(&str) / parse_bytes(&[u8]) / parse_bytes_with_depth(&[u8], usize) -> Result<Value, Error>
DEFAULT_MAX_DEPTH = 127
Error { kind: ErrorKind, offset: usize }, Error::line_column(&[u8]) -> (line, column)
ErrorKind: UnexpectedEnd UnexpectedByte InvalidLiteral TrailingData TrailingComma
           ExpectedColon ExpectedCommaOrClose KeyMustBeString InvalidNumber
           NumberOutOfRange InvalidEscape InvalidUnicodeEscape LoneSurrogate
           ControlCharacter InvalidUtf8 DepthLimit

to_string / to_string_pretty(&Value) -> String, to_vec(&Value) -> Vec<u8>
write_compact / write_pretty(&mut String, &Value), write_escaped(&mut String, &str)
Value: Display ({} compact, {:#} pretty)

Value::{Null, Bool, Number, String, Array, Object}
  type_name, is_*, as_bool, as_number, as_i64, as_u64, as_f64, as_str,
  as_array(_mut), as_object(_mut), get(_mut)(key), at(_mut)(index),
  pointer(_mut)("/a/0"), take, sort_all_keys
  value["key"], value[3]  (null when missing)
  From: (), bool, i32, i64, u32, u64, usize, f64, &str, String, &String, Number, Map,
        Vec<T>, Option<T>
Number: from_f64 -> Option, From<i32|i64|u32|u64|usize>, is_i64/is_u64/is_f64,
        as_i64/as_u64 -> Option, as_f64 -> f64, Display
Map: new, from_entries, len, is_empty, get(_mut), contains_key, insert, remove, entries,
     iter, keys, values_mut, sort_keys, unknown_key(&[&str]),
     req(key), req_str/bool/i64/u64/f64/array/object -> Result<T, FieldError>,
     opt_str/bool/i64/u64/f64/array/object -> Result<Option<T>, FieldError>
FieldError { field, expected, found }
ObjectBuilder: new, field, field_opt, field_if, build, into_map
```

## Decisions

**Numbers.** As `serde_json` without `arbitrary_precision`:

- An integer literal (no fraction, no exponent) from `i64::MIN` to `u64::MAX` is exact.
- An integer literal outside that range becomes the nearest `f64`.
- `-0` is the float `-0.0`.
- A literal with a fraction or an exponent is a float, even `20.0`. `as_i64` and `as_u64`
  never convert a float; the caller decides (the reference's `as_integer` does this).
- A literal that rounds to an infinity (`1e309`) is refused with `NumberOutOfRange`. One
  too small to hold becomes zero.
- A `Number` never holds a NaN or an infinity. `Value::from(f64)` gives `null` for them
  and `Number::from_f64` gives `None`.
- `1` and `1.0` are different numbers under `==`; `0.0 == -0.0`.

**Objects.** Keys keep insertion order. A key repeated in the input keeps its first
position and its last value (what `serde_json` does with `preserve_order`). Equality
ignores order. Lookup and `insert` are linear scans; the parser doesn't use them, it
sorts an index once per object, so a hostile object costs O(n log n).

**Depth.** `DEFAULT_MAX_DEPTH` is 127 open containers, which is `serde_json`'s limit
(127 nested arrays parse, 128 are refused). The limit is counted when a bracket opens.

**Strings.** Raw control bytes below 0x20, lone surrogates in either order, bad escapes
and invalid UTF-8 are refused. `\u0000` is accepted. A byte order mark is refused.

## Differences from serde_json

Checked against `serde_json` 1.0.157 with a differential harness outside the repository
(a scratch crate, not kept): 10 million generated and mutated documents with no
disagreement on accept or reject and none on compact, pretty or `Display` output, and
60 million floats printed with no mismatch.

- **Key order.** The reference builds without `preserve_order`, so a `serde_json::Value`
  there is a `BTreeMap` and prints its keys sorted, while a struct serialised directly
  prints in field order. Here every object prints in insertion order. A caller that
  ports a `to_value` then print path must call `sort_all_keys` (or `Map::sort_keys`) to
  get the reference's bytes. This is the caller's job and the one most likely to bite.
- **Float parsing is correctly rounded; serde_json's is not.** Without its
  `float_roundtrip` feature `serde_json` can be one unit in the last place off. Measured
  on 2 million random literals each: no difference for up to 15 digits with no exponent;
  3% differ for up to 15 digits with an exponent within ±22; 4% for up to 19 digits and
  no exponent; 26% for up to 17 digits with an exponent within ±300. Example:
  `16.011828e-17` is `1.6011828e-16` here and `1.6011828000000002e-16` there. Deliberate:
  reproducing the error would mean porting serde_json's approximate algorithm.
- **Error text and position.** Kinds are close to serde_json's categories but the
  messages differ, and the position is a byte offset, not line and column
  (`Error::line_column` computes those). A truncated escape is `UnexpectedEnd` here.
- **`Index` on a missing key** gives `null`, as there. There is no `IndexMut`.
- **`FieldError` messages** are this crate's own, not serde's ("missing field `x`" is the
  same; type errors are worded differently).

## Float printing

`serde_json` prints the shortest digits that read back as the same float (Ryu's layout,
now from the `zmij` crate): plain notation from 1e-5 up to 1e16 with at least one digit
after the point, otherwise `d.ddde+X` or `d.ddde-X` with an explicit sign.

Here the shortest digits come from `format!("{:e}", f)` and are laid out again by hand.
The formatter and Ryu disagree in one case: when the float is exactly half way between
two digit strings of the shortest length (644379870255761.25 at 16 digits), the
formatter takes the upper and Ryu the even one. `even_neighbour` detects that with exact
integer arithmetic on the float's bits and picks the even one. With that, no known gap.

This rests on Rattle's `LowerExp` for `f64` giving shortest round-trip digits, as Rust's
does. If it doesn't, `floats_read_back_as_the_same_bits` and the fixed vectors in
`tests/printing.rs` will show it, and the fix is to write the digit generation here.

## Std APIs and Rattle

Grepped in Rattle's `library/{core,alloc,std}/src` and found: `str::from_utf8`,
`Utf8Error::valid_up_to`, `str::parse::<f64>` (`core/src/str/parse_float.rt`), `LowerExp`
for `f64`, `char::from_u32`, `char::from_digit`, `str::chars`, `split_once`,
`strip_prefix`, `str::replace`, `f64::to_bits`, `is_finite`, `is_sign_negative`,
`checked_add/sub/mul`, `checked_sub_unsigned`, `unsigned_abs`, `trailing_zeros`,
`mem::replace`, `mem::take`, `slice::sort_by`, `slice::contains`, `Formatter::alternate`,
`Option::ok_or`, the iterator adapters used (`map`, `take`, `rev`).

Also found (2026-12-19, with `grep -R`; The earlier search missed them because most of `library/{core,alloc,std}/src` is symbolic links into `library/third_party/*/` (a plain `grep -r` skips those; see CONVENTIONS.md).): `Vec::remove`
(used by `Map::remove`; `library/alloc/src/vec/editing.rt:117`), `Vec::pop`
(`editing.rt:89`), `Vec::truncate` (`library/alloc/src/vec.rt:381`). Nothing is known to
be missing. Avoided on purpose, though they exist: `Ordering::then`
(`core/src/cmp.rt:104`), `Option::flatten` (`core/src/option.rt:395`), `slice::windows`
(`core/src/slice/iter.rt:23`).

Things a Rattle build may object to, none of them checked by a Rattle compiler yet:

- `static NULL: Value` (for `Index`). It is a plain variant with no library call.
- `-> impl Iterator` in `Map::keys` and `Map::values_mut`.
- A function pointer parameter in `Map::typed` (`fn(&'a Value) -> Option<T>`).
- Derived `PartialEq` on types holding an `f64` is the dialect's loose comparison.
- `format!` in `write_f64` and `even_neighbour`.

## Known gaps and risks

- `Drop`, `Clone` and `==` on a `Value` recurse once per nesting level. Parsed values
  are at most 127 deep by default, but `parse_bytes_with_depth` with a large limit, or a
  value built by hand, can be deep enough to overflow the stack when dropped.
- No limit on input size, string length or element count; the caller bounds the body.
  A `Value` is 32 bytes, so `[0,0,0,…]` costs about 16 bytes of memory per input byte.
- `Map::insert`, `get` and the fallback path of `Map::eq` are linear per key.
- `write_escaped` pushes one `char` at a time, and `write_f64` allocates; neither is
  tuned.
- The code is about 1,520 non-blank, non-comment lines, over the thousand the
  conventions ask for. A clean split: `exo_json` (value, map, number, parse, print,
  about 1,300) and `exo_json_fields` (`decode.rs` and `builder.rs`, about 200), or the
  float layout (`write_f64`, `even_neighbour`, `is_half`, about 130) into its own crate
  since it will be the hardest to prove.

## Properties to prove first

1. **The parser never panics and always ends**, for every byte slice and every limit:
   `pos <= bytes.len()` holds, `pos` grows on every loop pass, the stack never holds
   more than `max_depth` frames.
2. **The depth limit**: a returned value is nested at most `max_depth` deep.
3. **Print then parse is the identity**: `parse(to_string(v)) == Ok(v)` for every `v`
   at most 127 deep, and the same for `to_string_pretty`. For floats this needs the
   library's contracts for `{:e}` and `parse::<f64>`.
4. **The printer's output is valid UTF-8 JSON with no raw control byte**
   (`write_escaped` escapes exactly `"`, `\` and bytes below 0x20).
5. **`Map` keeps its keys unique** through `from_entries`, `insert` and `remove`, and
   `from_entries` keeps first position and last value. `Map::eq` relies on this.
6. **`Number`'s invariants**: `Neg` is below zero, `Float` is finite; so `as_i64`,
   `as_u64` and printing agree, and equal integers are equal numbers.
7. **`is_half` is exact**: it returns true only when the float is exactly
   `odd × 10^scale / 2`, so `even_neighbour` never changes a float's printed value to
   one that reads back differently (it also checks that by parsing).
