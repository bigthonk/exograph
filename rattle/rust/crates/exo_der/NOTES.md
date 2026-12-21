# exo_der

A strict DER reader (ITU-T X.690) for the certificate checks of the in-process git
transport (issue #7). `exo_x509` is its only user.

## Done

- `Reader` over a byte slice: `read` (one TLV), `expect(tag)`, `optional(tag)`,
  `peek_tag`, `is_empty`, `finish` (nothing may be left). A `Tlv` keeps its tag, its
  contents and its whole encoding (`raw`), which signatures are checked over.
- Strict DER: definite lengths in the shortest form (no 0x80, no long form under 128, no
  leading zero length byte), lengths of at most 4 bytes, single-byte tags only, every
  length checked against what is left (`checked_add`).
- `unsigned_integer` (no empty, negative or padded INTEGER), `small_unsigned` (fits in a
  u64), `boolean` (00 or FF), `bit_string_bytes` (no unused bits), `bit_string_flags`
  (unused bits zero), `oid` (well formed arcs).
- `time`: UTCTime `YYMMDDHHMMSSZ` (50 to 99 are 19xx) and GeneralizedTime
  `YYYYMMDDHHMMSSZ`, as RFC 5280 section 4.1.2.5 allows, to Unix seconds; month, day
  (leap years included), hour, minute and second checked; no fractions or offsets.
- Nothing recurses: nested values are read with a new `Reader` over the contents.
- 10 tests (`cargo test -p exo_der`): lengths at each boundary, five non-DER lengths,
  lengths near `usize::MAX`, `expect`/`optional`/`finish`, INTEGER and BOOLEAN forms,
  BIT STRINGs with unused bits, times (leap days, both centuries, the GeneralizedTime
  form) and nine refused time forms, OIDs.

## Not done

- No contracts; `specs/` and `proofs/` are empty.
- No writer: the TLS client sends no DER.
- Tags of 31 and up, and lengths over 4 bytes, are refused; X.509 uses neither.

## Public API

```
pub mod tag { BOOLEAN .. SET; context_constructed(n), context_primitive(n) }
pub struct DerError;
pub struct Tlv<'a> { tag, value, raw }
pub struct Reader<'a>;  new, read, expect, optional, peek_tag, is_empty, finish
pub fn unsigned_integer, small_unsigned, boolean, bit_string_bytes, bit_string_flags,
       time(tag, value) -> i64, oid
```
