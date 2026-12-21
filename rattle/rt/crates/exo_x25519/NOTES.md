# exo_x25519_rt

Native Rattle rewrite of `//rust/crates/exo_x25519` (issue #10). X25519 (RFC 7748).

The crate is `#![total]`. Every function below is proved to terminate and not to panic.
No goal is closed with `proved = False`.

## Proved

Field arithmetic, modulo `p = 2^255 - 19`:

- `from_bytes` returns the RFC 7748 limb decoding, with every limb below `2^51`, and ignores the top bit of the last byte.
- `carry_wide` returns limbs below `2^52`, keeps the represented integer modulo `p`, and equals `carried_limbs`.
- `add`, `mul`, `square` and `mul_small` take limbs below `2^54` and return limbs below `2^52` whose value is the sum or product modulo `p`.
- `sub` takes limbs below `2^52` and returns limbs below `2^52` whose value is `a + 4p - b` modulo `p`.
- `invert` returns `a^(p-2) mod p`, including `0` for `0`. The exponent is the public constant `p - 2`.
- `to_bytes` takes limbs below `2^54` and returns the 32-byte little-endian encoding of the value modulo `p`, and that integer is below `p`.
- `cswap` swaps the two elements exactly when `swap % 2` is 1, and otherwise leaves them. The result limbs stay below `2^54`.

Ladder and API:

- `clamp` equals the RFC 7748 `decodeScalar25519` masks.
- `x25519` returns the canonical encoding of `specs.x25519_value`: the Montgomery ladder of RFC 7748 section 5, on the clamped scalar and the decoded u-coordinate, reduced modulo `p`. The spec is `specs/Ladder.antt`. The loop invariant says that after `step` turns, the four coordinates are congruent to that ladder state, and `swap` is the last scalar bit.
- `public_key` is that same value on the base point 9.
- `x25519` and `public_key` also carry `specs.is_mul_result`: the decoded result is the u-coordinate of scalar multiplication by the clamped scalar, [k] (u, v), for every v with (u, v) on Curve25519 (B = 1) or on its quadratic twist (B = 2). This is RFC 7748 section 5's claim that the ladder computes scalar multiplication. It holds under two hypotheses that the clause states, `Inverts` and `Assoc` (see Open goals). The section below says what is proved.
- `shared_secret` returns `Ok` only for the X25519 output, canonical and not all zeros. It returns `Err` only when that output is the residue 0. The zero scan reads every byte.

The ladder is scalar multiplication (`specs/Curve.antt`, `proofs/Scalar.antt`):

- The spec is the affine group law of B v^2 = u^3 + A u^2 + u (chord, tangent, the point at infinity, negation), and `scalar_mul`, double-and-add over bits 254 down to 0. The theorem `ladder-mul` holds for every scalar bit list, every nonzero residue B, and every (u, v) on that curve, so it covers both the curve and the twist. `x25519-is-mul` specializes it to `x25519_value` with B = 1 and B = 2.
- Proved from the formulas, not assumed: the group law is closed on the curve, for the tangent (`Close.antt`) and the chord (`ChordOn.antt`); it is commutative, infinity is its identity, and -Q is the inverse of Q (`Group.antt`).
- Montgomery doubling (X : Z) stands for 2Q whenever (X : Z) stands for Q, including Q at infinity and Q of order 2 (`DblRep.antt`, `Ord2.antt`). "Stands for" (`specs.Rep`) is: both coordinates are residues, and either Q is infinity, Z = 0 and X is not 0, or Q = (u, v) is on the curve, Z is not 0 and X = u Z.
- Differential addition stands for A + B whenever its inputs stand for A and B = A + P, where u(P) = x1 is not 0 (`AddRep.antt`). Every case is covered: A at infinity, B at infinity, B = -A (then u(A)^2 is not 1, so X stays nonzero), and the chord, where u(B - A) = u(P) (`Diff.antt`) and the product identity u(A + B) u(A - B) (u(A) - u(B))^2 = (u(A) u(B) - 1)^2 (`ChordEq.antt`) give X = u(A + B) Z.
- The loop invariant: after s steps, the pair the deferred swap selects stands for ([n] P, [n] P + P), where [n] P is `mul_steps` after s bits. After 255 steps the output X / Z is u([k] P), and 0 when [k] P is infinity, as RFC 7748 writes it.
- u = 0 is handled apart. Then (0, v) on the curve forces v = 0, every multiple is (0, 0) or infinity, every ladder pair has X Z = 0, and both sides are 0.
- The base point 9 lifts to the curve: `base-on-curve` checks RFC 7748's v for it.

Checked by running, in `src/tests.rt` and `src/differential.rt`:

- RFC 7748 section 5.2, both vectors, and the 1-step and 1,000-step iteration.
- RFC 7748 section 6.1 Diffie-Hellman, including `shared_secret`.
- The top bit of `u` is ignored, `p + 9` matches the base point, and clamping ignores the bits RFC 7748 clears or sets.
- Six small-order points are refused.
- Field round trips and inversion.
- The same inputs given to `//rust/crates/exo_x25519` produce the same outputs, including the six small-order points, non-canonical u-coordinates at and above `p`, and the 1,000-step iteration.

## Open goals

- Constant-time behaviour cannot be proved in Rattle: it has no relational constant-time or noninterference judgment. The source keeps a branch-free shape: the ladder always runs 255 steps, `cswap` is a mask, `invert` branches only on the public bits of `p - 2`, and the zero scan reads every byte. Those are facts about the code. The contracts prove the functional result, the limb bounds, and termination. They do not prove that two executions with the same public inputs take the same time.
- `Inverts`: a^(p-2) is the inverse of every nonzero residue modulo p. That is Fermat's little theorem, which holds because p = 2^255 - 19 is prime. The library has no primality proof of p and no Fermat theorem, and `pow_mod` recurses once per unit of the exponent, so the inverse can't be checked by computation either. A proof needs Fermat's little theorem for a prime modulus, a Pratt certificate for p (with certificates for the prime factors of p - 1), and a fast modular power with a correctness lemma.
- `Assoc b`: the chord-tangent law on B v^2 = u^3 + A u^2 + u is associative. It is a classical theorem, but its proof (case analysis plus large rational-function identities, or the Picard group) is not in the library and is larger than this crate. It is used in four lemmas: two ladder identities, m + (m + P) = 2m + P and 2(m + P) = (2m + P) + P (`step-add`, `step-dbl` in `Group.antt`), and two refutations inside the differential-addition cases (`cancel-r`, `solve-neg`).
- Every u lifts to the curve or to the twist, since 2 is not a square modulo p (Euler's criterion). That is not proved, so `is_mul_result` is stated for each v that makes (u, v) a point. The base point does lift (`base-on-curve`).

## Library gaps

- No finite-field or elliptic-curve library: the congruence calculus (`Cong.antt`, `Mod.antt`), the group law and its closure are written here. `omega` combines congruences modulo the literal p linearly over monomials, so most identities are a list of products of earlier congruences (`cmul`, `cmul-l`, `cmul-r`) closed by one `omega`. It does not multiply a congruence by a term itself, and it uses every hypothesis in scope, so the arithmetic is kept in small lemmas over plain numbers.

Search run, following symbolic links, under `/home/ubuntu/rattle/rattle/library`:

```
grep -RnE 'fn wrapping_sub' library/core/src/num
grep -RnE 'fn from_le_bytes' library/core/src/num
grep -RnE 'fn black_box' library/core/src
grep -RnE 'fn as_bytes' library/core/src/str library/std/src
grep -RnE 'fn fmt' library/std/src
```

- `u64::wrapping_sub`, `u64::from_le_bytes`, `std::hint::black_box`, `str::as_bytes` and `u128` are in the library, and this crate uses them.
- `LowOrderPoint` derives `Clone`, `Copy`, `Debug`, `Drop`, `PartialEq` and `Eq`. The twin also implements `Display` and `Error`. `fmt` exists in the library (`library/std/src/sync/mutex/condvar.rt` and other `fmt` impls). Those traits need `fmt`, which is IO, and this crate is `#![total]`, so they are left out.
- The Rust-dialect twin is not `#![total]` and its functions may do IO. The differential tests are therefore `#[unconfined]` and `#[partial]`. They still compare the two crates on the same inputs. The native functions they call stay total.
- The twin's `field` module is private, so the differential tests call the public API only.

## Proof layout

`Cong`, `Mod`: congruence modulo p, residues, `Inverts`. `Poly`, `Form`: identities and the curve equation. `Dbl`, `DblU`, `Close`, `Ord2`, `DblRep`: doubling. `Add`, `AddU`, `Chord`, `ChordU`, `ChordId`, `ChordEq`, `AddSq`, `ChordOn`, `Diff`, `AddRep`: differential addition and the chord. `Group`: the group law. `Scalar`: the ladder invariant and the theorem. `Lib`, `Lemmas`, `Invariants`: the code's contracts.

Where to split: the code is about 830 lines, but the proofs are about 6,900 and are reproved after any edit. The curve and group-law theory (`specs/Curve.antt` and the proofs `Cong` through `Group`, everything except `Scalar`, `Lib`, `Lemmas` and `Invariants`) does not depend on the code and is the clean piece to move into its own spec-only crate or a field/curve library once Rattle has a home for one.

## Public API

```
pub const X25519_LEN: usize = 32;
pub const BASE_POINT: [u8; 32];
pub fn x25519(scalar: &[u8; 32], u: &[u8; 32]) -> [u8; 32];
pub fn public_key(scalar: &[u8; 32]) -> [u8; 32];
pub fn shared_secret(scalar: &[u8; 32], peer: &[u8; 32]) -> Result<[u8; 32], LowOrderPoint>;
```
