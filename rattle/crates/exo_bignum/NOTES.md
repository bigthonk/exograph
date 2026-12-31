# exo_bignum_rt

Arithmetic modulo an odd number, in Montgomery form, for checking RSA and ECDSA
signatures, in plain Rattle (issue #10). The native twin of `rust/crates/exo_bignum`:
the same public API (`Modulus::{new, bits, byte_len, elem, elem_reduced, small,
to_be_bytes, mul, add, sub, is_zero, pow, inverse_prime}`, `Elem`, `BigError`,
`MAX_BITS`), the same accepted inputs and the same bytes out, with differential tests
that link both.

Bazel: `//rattle/crates/exo_bignum:exo_bignum_rt` (crate `exo_bignum_rt`), tests
`//rattle/crates/exo_bignum:exo_bignum_rt_test`. The only dependency is `@rattle//library/std`;
the tests also link `//crates/exo_bignum`.

**Public values only.** Like the twin, nothing here is constant-time: comparisons,
the final subtraction of Montgomery multiplication and the exponent's bits in `pow` all
branch on the values. That is the twin's documented scope (signature checks handle no
secret), so there is no constant-time property to keep. Do not use it with private keys.

## Layout

- `src/limbs.rt`: helpers on little-endian 64-bit limbs: `limbs_of` (big-endian bytes
  to limbs), `bit_length`, `compare`, `below`, `sub_in_place`, `add_in_place`.
- `src/modulus.rt`: `Elem`, `Modulus` and the arithmetic. The CIOS rows (`mul_add_row`,
  `reduce_row`), `neg_inverse` (Newton), `r_squared` (by doubling), `double`, `pad`.
- `specs/Lib.antt`: what the contracts mean: `IsLimbsOf`, `IsBitLength`, `order_of`,
  the model `Mod` of a modulus, `IsValid`, `IsModulus` (the invariant of a `Modulus`'s
  fields), `IsModulusOf`, `R`, `rinv`, `plain`, `Fits`, `IsMontProduct`, `Reduces`.
- `proofs/Invariants.antt`: loop invariants and measures; `proofs/Invariants/*.antt`:
  the lemmas they and the answers use, none of which cites a goal (`Values` limbs and
  their values, `Bytes`/`Reading` big-endian bytes, `Steps` one step of each loop,
  `Newton`, `Math` modular arithmetic, `Facts`, `Elems`, `Loops` the loop predicates).
- `proofs/{Limbs,Modulus,Mont,Square,New,Forms,Horner,Bytes,Elems,Power}.antt`: the
  answers to the goals that the default tactic leaves, re-exported by `proofs/Lib.antt`.
- `src/tests.rt` (`#![dialect(Rust)]`) and `src/tests/vectors.rt`: the twin's 7 tests,
  ported, and 3 differential tests (below). The vectors are the twin's file, copied byte
  for byte under a header.

## Proved

Every function in `src/limbs.rt` and `src/modulus.rt`, which is all of the crate's
arithmetic and public API, is `#[total]`: no panic, no overflow, no index out of bounds,
it ends, and it does no IO, on every input. Nothing there is `#[unconfined]`, trusted or
assumed, and no goal is answered by `proved = False`. The rest is plain Rattle with
memory safety only: `BigError`'s `Display` and `Error` impls in `src/lib.rt` (text, as in
the twin), and the tests, which are `#[unconfined]` where they call the twin. The contracts, in terms of `specs/Lib.antt`
(`md` is the modulus's model, `M = md.value`, `plain md e = number e × R⁻¹ mod M` with
`R = 2^(64 × limbs)`):

| Function | Contract |
|---|---|
| `Modulus::new(be)` | `Ok md` → `IsModulusOf (of_big_endian be) md`: md's value is the number, which is odd, at least 3 and below 2^8192 (`IsValid`); its bit length is `md.bits`; its limbs are as few as hold it. `Err e` → `e ≡ BadModulus` and the number is not `IsValid`. So it accepts exactly the valid moduli. The fields it builds satisfy `IsModulus` (odd, `m_inv · m0 ≡ -1 mod 2^64`, `r2 ≡ R² mod M`, ...), the type's invariant. |
| `bits`, `byte_len` | `md.bits`, `⌈md.bits / 8⌉`. |
| `mont_mul(a, b)` (private) | room: `AreLimbs result`, `length result ≡ md.limbs`; value: for `a` below M and `b` of at most `md.limbs` limbs, `result < M` and `result · R ≡ a · b (mod M)` (`IsMontProduct`). The CIOS loop's invariant is `t < 2M` and `t · 2^(64i) = A · B_i + Q · M` for the first i limbs of b. |
| `elem(be)` | `Ok e` → `Fits md e` and `plain md e ≡ of_big_endian be`; `Err e` → `e ≡ OutOfRange` and `M ≤ of_big_endian be`. |
| `elem_reduced(be)` | `Fits md r` and `plain md r ≡ of_big_endian be mod M`, for bytes of any length (Horner over the bytes). |
| `small(v)` | `Fits md r` and `plain md r ≡ v mod M`. |
| `to_be_bytes(a)` | `length result ≡ byte_len md`, and for `Fits md a`, `result ≡ big_endian (byte_len md) (plain md a)`. |
| `mul(a, b)` | for `Fits md a`, `Fits md b`: `Fits md r` and `plain r ≡ plain a · plain b mod M`. |
| `add(a, b)` | same, `plain r ≡ (plain a + plain b) mod M`. |
| `sub(a, b)` | same, `(plain r + plain b) mod M ≡ plain a` (so `plain r` is `plain a - plain b` modulo M). |
| `is_zero(a)` | for `Fits md a`: `result ≡ true ↔ plain md a ≡ 0`. |
| `pow(base, exp)` | for `Fits md base`: `Fits md r` and `plain r ≡ plain base ^ of_big_endian exp mod M` (square and multiply over exp's bits, from the top). |
| `inverse_prime(a)` | for `Fits md a`: `Fits md r` and `plain r ≡ plain a ^ (M - 2) mod M` (Fermat; the inverse when M is prime, 0 for 0). |
| `limbs_of(be, max)` | `Some out` → `IsLimbsOf (of_big_endian be) max out` (the value, in as few limbs as hold it, at most max); `None` → `limb_weight max ≤ of_big_endian be`. |
| `bit_length`, `compare`, `below` | `IsBitLength (number l) result`; `result ≡ order_of` the two values (compared over the shorter length); `below` is `compare` = Less, as a `Bool`. |
| `sub_in_place`, `add_in_place` | `number a' + value b ≡ number a + borrow · 2^(64n)`, and the carry form of the same. |
| `neg_inverse(m0)` | for odd m0: `(m0 · result + 1) mod 2^64 ≡ 0`. |
| `r_squared(m)` | `number result ≡ 2^(128 · limbs) mod number m`. |

The arithmetic contracts are against the mathematical spec (`number`, `of_big_endian`,
`%`, `^` on ℕ), not against another implementation; the round trip
`to_be_bytes ∘ elem` is the identity on numbers below M, padded to `byte_len`, by the
contracts of `elem` and `to_be_bytes`.

**Non-vacuity.** Seven planted bugs were each refused by `exo_bignum_rt.dev`: dropping
the `!below` check in `mont_mul`'s final subtraction, one doubling too few in `r_squared`,
testing for bit 0 instead of bit 1 in `pow`, multiplying by `acc` instead of `base` in
`pow`, copying `t[k + 1]` for `t[k]` in `mont_mul`, writing bytes in the wrong order in
`to_be_bytes`, and accepting a modulus of fewer than 2 bits in `new`. The three
condition changes fail because the generated goals change shape; the other four fail on
the mathematical facts the answers rely on.

## Tests

`bazel test //rattle/crates/exo_bignum:exo_bignum_rt_test`: 10 tests.

- The twin's 7, ported: the 12 Python-checked vectors (moduli of 2 to 8192 bits:
  product, sum, difference, power and round trip), inverses modulo six primes, refused
  moduli, numbers not below the modulus, `elem_reduced` wrapping, `small` on a one-limb
  modulus, and `pow` edge cases.
- `vectors_match_the_twin`: every vector through both crates, also `elem_reduced` of
  the two inputs joined, both `sub` orders, `is_zero` and `inverse_prime` (all 12, up to 8192 bits).
- `random_inputs_match_the_twin`: 120 rounds of a seeded xorshift: moduli of 1 to 72
  bytes, and every tenth round of 1 to 1025 bytes, past the largest accepted (some even,
  some with a leading zero byte), numbers below and above them,
  `new`, `bits`, `byte_len`, `elem` (verdict and value), `elem_reduced`, `small`, every
  operation, `pow` with exponents of 0 to 11 bytes, and `inverse_prime` up to 1024 bits.
- `edge_moduli_match_the_twin`: the empty, 0, 1, 2 and 3 moduli, leading zeros, one and
  two limbs of 0xff, 8192 bits and one byte more, an even modulus, and 2^64 + 1, each
  with 0, 1, m - 1 and m: every operation, `inverse_prime`, and `elem_reduced` of each
  and of each twice over.

## Differences from the twin

- `compare(a, b) != Ordering::Less` is written `!below(a, b)`: Rattle's `Ordering` has
  `eq` as an opaque trait method, so a proof cannot see through `!=` on it. `below`
  returns `compare`'s Less as a `Bool`, with its contract.
- `r_squared` has no branch for the twin's `x[0] = 0` case (m = 1): its contract
  requires `2 ≤ number m`, which `new` proves, so it starts from 1 below m and the branch
  could never run. Its inner doubling loop is the function `double`, with
  `(x[i] << 1) + carry` for the twin's `| carry` (the same, as the low bit is 0).
- `is_zero` reads `self.m.len()` once, unused: reading a field is what brings the
  `Modulus` invariant into the proof (see below).
- `Elem` and `Modulus` derive `Drop` (Rattle's convention), and `Elem` carries the
  ghost fact `AreLimbs limbs`.

## Open goals

None: every goal the generator emits is answered and `bazel build` accepts the crate.

What is not stated: the contracts of `mul`, `add`, `sub`, `pow`, `inverse_prime`,
`is_zero` and `to_be_bytes` hold for elements that `Fits` the modulus. Every `Elem` this
crate makes fits the `Modulus` that made it, but the type does not tie an `Elem` to its
modulus (as in the twin, which has the same API), so mixing elements of two moduli is
not ruled out by the types, only left without a promise.

## Rattle library gaps met

- `Ordering`'s `PartialEq` is opaque to proofs (above): no lemma relates `!=` on
  `Ordering` to `order_of`.
- A method's proof sees its `self`'s type invariant only after a field is read; a method
  that reads no field (`is_zero`) needed a dummy read.
- No injectivity lemmas for `Ok`/`Err` in the prelude: the proofs define `unok`/`unerr`
  and use `ap`.
- Missing list and number lemmas, proved here: `take (i + 1) xs ≡ take i xs ++ [xs[i]]`,
  `of_big_endian` of an append, a byte of a number from its limb
  (`Reading.limb-byte`), the values of `replicate`, `set` and one-limb lists.
- Products in `omega` are atoms, so most answers feed it product equations through `ap`;
  `rw` sees through `number` to `value_below xs (length xs)` and rewrites inside it,
  so rewriting a length uses `subst` with an explicit family.

## Commands

From `rattle/`:

```
bazel build //rattle/crates/exo_bignum:exo_bignum_rt
bazel test //rattle/crates/exo_bignum:exo_bignum_rt_test
bazel run //rattle/crates/exo_bignum:exo_bignum_rt.dev
```

The proved build takes about 8 to 15 s once Rattle's std is cached (`.dev` about 20 s),
and the tests about 12 s.

## Line counts

| | lines |
|---|---|
| code (`src/lib.rt`, `limbs.rt`, `modulus.rt`) | 638 |
| tests (`src/tests.rt`, `src/tests/vectors.rt`) | 496 |
| specs (`specs/Lib.antt`) | 105 |
| proofs (`proofs/*.antt`, `proofs/Invariants/*.antt`) | 3280 (of which 1627 invariants and lemmas) |
