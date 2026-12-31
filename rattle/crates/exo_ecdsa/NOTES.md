# exo_ecdsa_rt

The native Rattle port of [`rust/crates/exo_ecdsa`](../../../rust/crates/exo_ecdsa):
ECDSA verification on P-256 and P-384 (FIPS 186-5, SEC 1), in plain Rattle (`.rt`) with
contracts, AnTT specs and proofs (issue #10). Bazel target `//rattle/crates/exo_ecdsa`, crate
`exo_ecdsa_rt`, so that its tests can link the Rust twin beside it.

## Proved (by `bazel build //rattle/crates/exo_ecdsa`)

The headline: **`verify_raw` refuses a signature exactly when the spec's `verifies`
(FIPS 186-5, 6.4.2, in affine coordinates, `specs/Ecdsa.antt`) is false of the key's
point, and `from_sec1` accepts exactly the keys of SEC 1's `key_of` and holds the point
that `key_of` gives**, with no hypothesis: the curves' p and n are proved prime by
Pocklington certificates that the prover checks, and Fermat's little theorem is proved,
so `specs.Inverts c` (a^(p-2) inverts every nonzero a modulo p), which the group-law
proofs take, holds of both curves (`proofs/Curves.antt`, `inverts`). Together:
`from_sec1(curve, key)` then `verify_raw(.., digest, r, s)` returns `Ok` exactly when
`specs.verifies_raw c key digest r s` is true. And the group law is proved associative on
the curves' points, so the spec's double-and-add `mul` is repeated addition, and the
verdict is FIPS 186-5's with u1 G and u2 Q as sums for every key's point (`repeated`).
G has prime order n: n is prime, n G = O, and no k G with 0 < k < n is O
(`proofs/Order.antt`, `prime-order`). The contracts:

```
PublicKey::from_sec1   ensures ok  { result ≡ Ok k → k's curve is `curve` × KeyAt c k.ctx.p k.q bytes }
                       ensures err { result ≡ Err e → e ≡ BadKey × key_of c bytes ≡ None }
verify_raw             ensures verdict { Rep c (key's Jacobian point) P
                                         → (result ≡ Err BadSignature ↔ verifies c P digest (be r) (be s) ≡ false) }
                       ensures sec1    { the same, with a hypothesis Inverts c (kept for callers) }
                       ensures repeated { the same for verifies_rep, given Good c P (P is on the curve) }
verify                 ensures verdict { der_signature sig ≡ Some (r, s) → the same, for r and s }
                       ensures sec1    { the same, with a hypothesis Inverts c (kept for callers) }
                       ensures repeated { der_signature sig ≡ Some (r, s) → Rep c (key's point) P → Good c P
                                          → (result ≡ Err BadSignature ↔ verifies_rep c P digest (be r) (be s) ≡ false) }
```

`sec1` is the contract before this change. exo_x509_rt applied it until #193 and now
applies `verdict`, which is `sec1` with `inverts` (`proofs/Verdict.antt`). `verifies_rep` (`specs/Multiples.antt`) is
`verifies` with `rep c k P = P + ... + P` (k times) for `mul`. `Good c P` (same file) says
that P is the point at infinity or has coordinates below p that satisfy the curve's
equation; `key-good` there proves that `key_of` gives only such points, so the point of
every key that `from_sec1` accepts is one (its `KeyAt`). Until this change `repeated` took,
in place of `Good c P`, the hypotheses `AssocOn c (base c)` and `AssocOn c P`
(iP + (jP + P) = (iP + jP) + P for all i and j), which are now proved (`assoc-on`).

(`KeyAt c p x y z bytes`: `key_of c bytes ≡ some P` and the Jacobian (x, y, z) represents P,
`specs/Verify.antt`.) What that rests on, each proved:

- **p and n are prime** (`proofs/Primes.antt`, `Fermat.antt`, `Pocklington.antt`,
  `Certs.antt`, `Curves.antt`; `specs/Primality.antt` says what a prime is: at least 2,
  and no number from 2 to below it divides it). Fermat's little theorem
  (a^(p-1) ≡ 1 modulo a prime p that does not divide a) is proved by the binomial
  theorem: p divides C(p, k) for 0 < k < p, so (x + 1)^p ≡ x^p + 1, so a^p ≡ a.
  Pocklington's criterion is proved: n is prime if n - 1 has a factor F = q1^k1 ... qj^kj
  with primes q1 < ... < qj and n < (F + 1)^2, and some a has a^(n-1) ≡ 1 and
  gcd(a^((n-1)/qi) - 1, n) = 1 for each i (modulo n). Then every prime r dividing n has
  qi^ki dividing r - 1 (by Fermat for r, a gcd of exponents, and the divisors of a prime
  power), so F divides r - 1, and n's least prime factor is too large to be below its
  root. `certifies n a fs` is that check as a `Bool` (with the spec's `pow_mod` and
  `gcd`), and `pocklington` its soundness: `certifies n a fs ≡ true` and the primes of
  `fs` proved prime give `Prime n`. `Certs.antt` (generated, see below) proves 110 primes
  so, each by `refl`, from 2 up to the four moduli; the whole file checks in about a
  second. `Curves.antt` concludes `prime-p`, `prime-n`, `inverts` (the `Inverts`
  hypothesis for both curves) and `inverts-n` (likewise modulo n: the spec's u1 and u2
  divide by s).
- **Double-and-add is repeated addition** (`proofs/Multiples.antt`, `Assoc.antt`). Under
  `AssocOn c P`, iP + jP = (i + j)P (`hom`), so each ladder step keeps a + k p, and
  `mul c k P ≡ rep c k P` for every k below 2^400 (`mul-rep`); so `verifies ≡ verifies_rep`
  under `AssocOn` for G and Q (`verifies-rep`). `AssocOn c P` holds of every `Good` point
  (`assoc-on`: its multiples are `Good`, and the law is associative on them), and G is
  `Good` (by computation), so `verifies ≡ verifies_rep` for every `Good` key point
  (`verifies-good`).
- **The group law is associative** (`proofs/Assoc.antt`, with `Fp.antt`, `Slopes.antt`,
  `AssocIds.antt` and a copy of AnTT's `solver` library in `proofs/Solver/`):
  `assoc c inv P Q R` is P + (Q + R) = (P + Q) + R for `Good` P, Q and R under the spec's
  `add`, in every case, with no hypothesis beyond `Inverts c` (proved). The proof works in
  the integers modulo p as a ring for the solver: `Fp.antt` makes the numbers below p
  (`Fin p`) a `Ring`, its laws by congruences, and `E-add`, `E-mul` and `E-sub`
  (`Assoc.antt`) take the spec's `+`, `*` and `sub_mod` to the ring's. A slope s through
  (x1, y1) and (x2, y2) satisfies R1, s (x2 - x1) = y2 - y1, and R2,
  s (y1 + y2) = x1^2 + x1 x2 + x2^2 - 3: the chord's slope by the curve's equations, the
  tangent's by its definition. `add-is` says that the spec's sum of two points on the
  curve is the point at infinity when they are opposite (x2 = x1, y2 = -y1), and
  otherwise the point (s^2 - x1 - x2, s (x1 - x3) - y1) of a slope that satisfies R1 and
  R2 with an inverse of x2 - x1 or of y1 + y2, and `add-by` that every such slope gives
  the spec's sum. From these: sums are on the curve (`good-add`), P + Q = Q + P
  (`comm`), -(P + Q) = -P + -Q (`neg-add`), P + (-P) = O, and (P + Q) + (-Q) = P
  (`cancel-r`). The last needs P + Q ≠ Q, which holds because b^2 is not 4 modulo p, so
  the curve is not singular (`nonsingular`, by computation). Then
  associativity: where P + Q, Q + R, (P + Q) + R or P + (Q + R) is the point at infinity,
  it follows from those laws; otherwise it is a polynomial identity. With y2 and y3 given
  by R1 of the slopes l (of P + Q) and n (of Q + R), R2 of l and of n are quadratics
  monic in x2 and in x3, so one identity serves chords and tangents for the inner sums.
  The outer slopes m (of (P + Q) + R) and r (of P + (Q + R)) are each given by R1 or by
  R2 with an inverse of its denominator (whichever exists): four identities, each for x
  and for y (`AssocIds.antt`). Each is a combination of R2 of l and of n, with
  denominators cleared, whose factors a script computes (python-flint, below; 6,474
  terms in all) and the solver's `combination` checks; the small identities of
  `Slopes.antt` are found by the solver's `ideal` (a Gröbner basis search) or written
  out. The associativity modules check in about 5 s (`antt check --no-cache`, with the
  solver's copy).
- **G has prime order n** (`proofs/Order.antt`; `HasOrder` in `specs/Multiples.antt`).
  `prime-order c` is `Prime (order c) × HasOrder c (base c) (order c)`: n is prime
  (`prime-n`, the certificates above), n G = O (`order-rep`: `order-of-p256` and
  `order-of-p384` of `Kat.antt`, the spec's ladder computed by the build, with `mul-rep`),
  and k G ≠ O for 0 < k < n (`order-least`). For the last: multiples of G add as their
  counts do (`hom`), so k G = O gives (v k) G = O for v = k^(n-2) mod n, the inverse of k
  modulo n (`inverts-n`), and v k = q n + 1, so O = (v k) G = (q n) G + G = G, which it
  is not. So the n multiples 0 G, ..., (n - 1) G are distinct (`multiples-distinct`, by
  cancellation). This is the property of the domain parameters that ECDSA's correctness
  uses; that the curve has no other points is not proved (below).
- **Totality of the library.** The crate is `#![total]`: every library function is
  proved not to panic, overflow, divide by zero, shift too far, index or slice out of
  bounds, or run forever, on every input. (The test modules, `tests.rt`,
  `differential.rt` and `vectors.rt`, are in the Rust dialect and `#[partial]`.)
- **Arithmetic: exo_bignum_rt's contracts.** Every field operation is exo_bignum_rt's
  `Modulus` (Montgomery multiplication, addition, subtraction, inverse by Fermat), whose
  contracts give each result's plain value modulo p or n; `src/field.rt` is gone.
- **Jacobian point arithmetic is the affine group law** (`proofs/Group.antt`, with
  `Dbl.antt`, `Add.antt`, `Field.antt`, `Cong.antt`). `specs/Jacobian.antt` defines
  `jdbl` (dbl-2001-b for a = -3) and `jadd` (add-2007-bl, with the cases at infinity, a = b
  and a = -b) on plain numbers, and `Rep c J P`: J = (X, Y, Z) with Z = 0 for infinity, or
  X = x Z^2 and Y = y Z^3 modulo p. `dbl-rep` and `add-rep` prove that if J represents P
  and K represents Q, then `jdbl J` represents P + P and `jadd J K` represents P + Q under
  the spec's `add`, in every case (the polynomial identities by `omega` on monomials,
  modulo p by congruence lemmas). `point::double` and `point::add` are proved to compute
  `jdbl` and `jadd` (their contracts; the default tactic proves the chains of
  exo_bignum_rt calls).
- **Scalar multiplication is the spec's `mul`.** `point::scalar_mul` runs the spec's
  right-to-left double-and-add ladder over the scalar's bytes; its loop invariants
  (`proofs/Invariants/Loops.antt`, `proofs/ScalarLoop.antt`, `proofs/Scalar.antt`) say
  that after each bit the accumulator and the doubled point represent the ladder state
  of the spec after as many steps, so the result represents `mul c k P`. The code
  computes u1 G and u2 Q separately and adds them, as the spec does, in place of the
  twin's Shamir trick (which would need associativity, now proved, and a proof of the
  Shamir ladder against `mul`).
- **Keys.** `decode` computes `key_of`: length and tag 04, both coordinates below p
  (exo_bignum_rt's `elem`), and the curve equation (`on_curve`, proved to compute the
  spec's `on_curve` from the Montgomery products, `on-curve-is`).
- **The check of x.** `x_matches` computes X / Z^2 by `inverse_prime`, which is the
  affine x under `Inverts` (`affine-x`), takes it to bytes and modulo n, and compares it
  with r: it is the spec's `x_is`. The spec's `pow_mod` is proved to be b^e mod m
  (`pow-mod-is`), so the code's inverses modulo n are the spec's without any hypothesis.
- **The constants are SEC 2's.** `Ctx::new` loads p and n as exo_bignum_rt moduli, and
  b and G, from big-endian bytes that `specs.ParamsAre` proves are the spec's numbers;
  the `Ctx` invariant (`specs.CtxOf`) says so, and that both moduli have 8 × size bits. It
  is proved never to return `None`.
- **Strict DER, exactly.** `parse_signature` is proved to compute `specs.der_signature`
  (`specs/Der.antt`): one SEQUENCE (tag 30, short-form length equal to the rest) of two
  INTEGERs (tag 02, 1 to 49 bytes) and nothing after. Each INTEGER's content is read by
  exo_der_rt's `unsigned_integer` (not empty, not negative, no needless leading zero),
  whose contract gives exo_der_rt's spec, which `specs/Der.antt` uses.
- **The spec gives OpenSSL's answers on the known-answer tests** (`proofs/Kat.antt`, by
  computation, 145 theorems): each of the 12 OpenSSL signatures (6 per curve, SHA-256,
  SHA-384 and SHA-512) verifies under `specs.verifies_raw`, and fails for a changed digest
  (and, on P-256, with r and s swapped); each key decodes to its point; k G for k = 1, 2,
  3, 0xdeadbeef and n - 1 is OpenSSL's point on both curves; G is on both curves and n G
  is the point at infinity. One P-384 multiplication by a full-size scalar takes more than
  the 50,000,000 steps that AnTT allows a declaration, so `Kat.antt` proves those in parts
  of 200 ladder steps, each part its own declaration, and joins them with the lemmas of
  `proofs/Ladder.antt` (`run-add`, `run-part`, `verifies-by`).

The proofs are not vacuous: one changed coefficient in a factor of `AssocIds.antt`
(`y-tangent-tangent`) is refused by the build, as is `assoc` given the wrong point's
`Good`; during development a spec whose chord gave x3 = s^2 - 2 x1 (for s^2 - x1 - x2)
was refused at `add-is`, and the solver refuses an identity that does not follow (an
extra 1 in the curve equation of a sum). A certificate with a wrong witness (a = 4 for
P-256's p, whose (p - 1) / 2 power is 1) is refused by the build, as is a certificate for
91; a false `verdict` clause (`≡ true` for `≡ false`) is refused at every return point of
`verify_raw`. Earlier, with a planted bug (on_curve computing 2x + y for 3x, or
verify_raw multiplying G by u2 and Q by u1) the build refuses the proof at the step where
the arithmetic no longer matches; so did a wrong `double` (g8 = g4 + g2) and false
probe clauses during development. The pure-mathematics modules (`Cong`, `Field`, `Dbl`,
`Add`, `Group`, `Scalar`, `Bits`, `Accept`) import only AnTT's libraries and the specs,
and were also checked alone with `antt check --no-cache`.

## Checked by tests (`bazel test //rattle/crates/exo_ecdsa:exo_ecdsa_rt_test`)

- `src/tests.rt`: the twin's 8 tests, ported (the same 12 OpenSSL signatures verify; each
  refused for another digest, another key and flipped bits; truncation; (r, n - s);
  r and s out of range; bad keys; eight DER malformations; k G against OpenSSL; the
  special cases of addition), plus the constants and exo_bignum_rt's arithmetic by hand
  modulo both curves' p and n, and associativity of the code's addition on 11 points
  per curve (the point at infinity, G, 2G, 3G, 0xdeadbeef G, a test key's point and the
  negations of the last five: all 1,331 triples, so that sums meet equal and opposite
  points).
- `src/differential.rt`: the same inputs give the same answers as the Rust twin
  (`//crates/exo_ecdsa`): `verify` on every vector with each signature byte's
  bit 0 or bit 7 flipped, each digest byte's bit 6 flipped, and the digest at every
  length up to its own plus 8 bytes; `from_sec1` on every one-bit change and every
  length of each key, `verify_raw` on r and s at the edges of [1, n - 1], with leading
  zeros, too long and random, and `parse_signature` on 3,500 random and mutated
  encodings. exo_bignum_rt, as this crate uses it, gives the same numbers as
  `//crates/exo_bignum` modulo both curves' p and n: products, sums, differences,
  inverses, powers, reductions, and which inputs are accepted.

All 17 tests pass; the test binary runs in about 15 s (14.7 s; the six-limb version on
main before this change took 10.6 s on the same machine: exo_bignum_rt's arithmetic is
generic over the limb count, and u1 G and u2 Q are two ladders in place of one Shamir pass).

## Open goals: what is not proved, and why

- **#E = n (cofactor 1).** G has prime order n (proved, `prime-order`), so the curve has
  at least the n points G generates; that it has no others (SEC 2's point count, cofactor
  1) is not proved. Nothing depends on it: no contract or proof uses the point count.

## Differences from the twin

- **One multiplication per scalar.** The twin computes u1 G + u2 Q with Shamir's trick;
  this crate computes u1 G and u2 Q by the spec's ladder and adds them, so that the code
  matches the spec step for step (Shamir's ladder would want a proof of its own against
  `mul`, by associativity, now proved). The results are the same points (the
  differential tests compare every answer).
- **`PublicKey` keeps the curve's context and the decoded point** in place of the
  encoding, so `verify_raw` has no `BadKey` case left (the twin decodes again and could,
  in principle, refuse there). It is `Clone`, not `Copy` (it holds exo_bignum_rt values).
- `parse_signature` reads INTEGERs with exo_der_rt; its answers are the twin's (the
  number 0, `02 01 00`, gives an empty magnitude, as in the twin).

## Public API

```
pub enum Curve { P256, P384 }       // size(), ensures result ≡ specs.size (specs.which self)
pub enum EcdsaError { BadKey, BadSignature }
pub struct PublicKey;  PublicKey::from_sec1(Curve, bytes), curve()   // Clone, Debug
pub fn verify(key, digest, signature_der) -> Result<(), EcdsaError>;
pub fn verify_raw(key, digest, r_be, s_be) -> Result<(), EcdsaError>;
pub fn parse_signature(der) -> Option<(&[u8], &[u8])>;   // ensures: computes specs.der_signature
```

## Rattle library gaps

- **No ring or field solver for crates.** AnTT's `solver` library (`antt/lib/solver`)
  has no target in `@rattle//antt`, so a crate's proofs cannot import it.
  `proofs/Solver/` is a copy of the 19 of its modules that `ring`, `ideal` and
  `combination` need (2,822 lines, Apache-2.0, unchanged but for their module paths;
  `Poly.antt` is Mathlib's, modified by Anthropic, as its header says); the polynomial
  identities of the Jacobian formulas were done before it, by `omega` (which multiplies
  products out into at most 64 monomials) in steps, with congruences modulo p by hand
  (`proofs/Cong.antt`). The copy would go if the library were importable.
- **No Fermat's little theorem, primality certificates or elliptic-curve lemmas** in a
  library that crates can import (`grep -RnliE 'montgomery|elliptic|jacobian|fermat|pratt'`
  over Rattle's `library/*/specs`, `library/*/proofs` and `antt/lib`: two hits, neither
  applies). AnTT's `solver` library has trial-division primality (`NormNum/Prime.antt`),
  which reaches about 10^15 and is not importable; this crate proves Fermat and
  Pocklington itself (about 570 lines) and would move them to a shared library.
- **Another crate's proofs are not importable**, only its specs: the byte lemmas of
  exo_bignum_rt (`proofs/Bytes.antt`) are copied, with attribution.
- AnTT's step limit (50,000,000 a declaration, fixed in a crate) is below one P-384
  multiplication of the spec, hence the parts in `proofs/Kat.antt`.

## Size

The library is about 680 lines of code (`lib.rt`, `der.rt`, `point.rt`), under the
thousand that `rattle/CONVENTIONS.md` asks for; tests and vectors are about 1,000 lines.
Specs are about 510 lines, proofs about 7,900 (of which `Kat.antt`, `Certs.antt` and
`AssocIds.antt`, generated, are 920, 450 and 2,950; primality and Fermat are about 570,
the reduction of `mul` to repeated addition 85, associativity 820 besides its generated
identities, the order of G 90, the hypothesis-free clauses 80), and the solver's copy
2,840 (with its index).

## Files

| File | What |
|---|---|
| `src/lib.rt` | The API: `Curve`, `EcdsaError`, `PublicKey`, `verify`, `verify_raw` |
| `src/der.rt` | Strict DER, with contracts against `specs/Der.antt` |
| `src/point.rt` | The curves' constants and context, Jacobian points, `scalar_mul`, `decode`, `x_matches` |
| `src/tests.rt`, `src/vectors.rt` | The twin's tests and vectors, in the Rust dialect |
| `src/differential.rt` | Against `exo_ecdsa` and `exo_bignum` |
| `specs/Der.antt` | Strict DER over lists of bytes |
| `specs/Ecdsa.antt` | ECDSA on P-256 and P-384 as mathematics |
| `specs/Jacobian.antt` | `jdbl`, `jadd` and `Rep`: Jacobian coordinates against affine points |
| `specs/Verify.antt` | `ParamsAre`, `CtxOf`, `KeyAt`: what the contracts say about constants and keys |
| `specs/Primality.antt` | `Prime` |
| `specs/Multiples.antt` | `rep` (k P as k additions), `AssocOn`, `verifies_rep`, `HasOrder`, `Good` and `key-good` |
| `proofs/Cong.antt`, `Field.antt` | Congruences modulo p, and facts about the curves' p |
| `proofs/Dbl.antt`, `Add.antt`, `Group.antt` | The Jacobian formulas compute the group law |
| `proofs/Scalar.antt`, `Bits.antt`, `ScalarLoop.antt`, `Invariants*` | `scalar_mul` computes `mul` |
| `proofs/Accept.antt`, `Bytes.antt`, `Elems.antt`, `Verify.antt` | Powers, keys, the check of x, `verify_raw` |
| `proofs/Ladder.antt` | Lemmas that join a multiplication computed in parts |
| `proofs/Kat.antt` | The spec on the known-answer vectors, by computation |
| `proofs/Primes.antt`, `Fermat.antt` | Euclid's lemma, a least prime factor; binomial theorem, Fermat's little theorem |
| `proofs/Pocklington.antt`, `Certs.antt` | Pocklington's criterion and its checker; the certificates (generated) |
| `proofs/Curves.antt` | p and n are prime; `inverts` (the `Inverts` hypothesis, discharged) |
| `proofs/Multiples.antt` | `mul` is repeated addition under `AssocOn`; so is `verifies` |
| `proofs/Fp.antt` | The integers modulo p as a ring for the solver |
| `proofs/Slopes.antt` | The group law's small identities, in any commutative ring |
| `proofs/AssocIds.antt` | The identities of associativity (generated) |
| `proofs/Assoc.antt` | The spec's `add` in the ring; commutativity, negation, associativity; `assoc-on` |
| `proofs/Order.antt` | G has prime order n; its multiples below n are distinct |
| `proofs/Solver.antt`, `Solver/` | A copy of 19 modules of AnTT's `solver` library (`ring`, `ideal`, `combination`) |
| `proofs/Verdict.antt` | The `verdict` and `repeated` clauses of `verify` and `verify_raw` |

## Regenerating `proofs/Certs.antt`

`proofs/Certs.antt` is written by the Python script below (`python3 -I gen_certs.py
$(cat known.txt) > body`, then the body replaces everything after the file's imports).
For each prime N from the four moduli down, it factors N - 1 (trial division, Pollard rho
and the known factors on its command line), takes the smallest factors until
(F + 1)^2 > N, certifies each of those primes first, and finds the least witness a. The
prover checks every certificate, so a wrong factor or witness fails the build. Pollard
rho does not split the large cofactors of P-384's n - 1 and of the 332-bit factor of
P-384's p - 1 (and so on, below them); their factors were taken from factordb.com
(status "fully factored"), and the script checks every product and primality itself
before printing. The known factors:

```
1124679999981664229965379347
3055465788140352002733946906144561090641249606160407884365391979704929268480326390471
312289 1357291859799823621 529709925838459440593
12397338596863679689524759770405177749801411
1436833069313 1059392654943455286185473617842338478315215895509773412096307
55942463741690639 17942392077136950785977011829
```

```python
# Pocklington certificates for the curve primes, as AnTT declarations (proofs/Certs.antt).
# Run: python3 -I gen_certs.py $(cat known.txt) > body
import math, random, sys, time
random.seed(1)
def is_probable_prime(n):
    if n < 2: return False
    for p in [2,3,5,7,11,13,17,19,23,29,31,37]:
        if n % p == 0: return n == p
    d, s = n-1, 0
    while d % 2 == 0: d//=2; s+=1
    for a in [2,3,5,7,11,13,17,19,23,29,31,37,41,43,47,53]:
        if a % n == 0: continue
        x = pow(a,d,n)
        if x in (1,n-1): continue
        for _ in range(s-1):
            x = x*x % n
            if x == n-1: break
        else: return False
    return True
def rho(n, limit=20):
    if n % 2 == 0: return 2
    t0 = time.time()
    while time.time() - t0 < limit:
        y, c, m = random.randrange(1,n), random.randrange(1,n), 128
        g = r = q = 1
        while g == 1:
            x = y
            for _ in range(r): y = (y*y+c) % n
            k = 0
            while k < r and g == 1:
                ys = y
                for _ in range(min(m, r-k)):
                    y = (y*y+c) % n; q = q*abs(x-y) % n
                g = math.gcd(q, n); k += m
            r *= 2
            if time.time() - t0 > limit: return None
        if g == n:
            g = 1
            while g == 1:
                ys = (ys*ys+c) % n; g = math.gcd(abs(x-ys), n)
        if g != n: return g
# Known prime factors (factordb.com) that rho does not find in time; checked here.
KNOWN = [int(x, 0) for x in sys.argv[1:]]
assert all(is_probable_prime(p) for p in KNOWN)
def factor(n):
    fs = {}
    for p in KNOWN:
        while n % p == 0: fs[p] = fs.get(p,0)+1; n //= p
    for p in range(2, 10000):
        while n % p == 0: fs[p]=fs.get(p,0)+1; n//=p
    todo = [n] if n > 1 else []
    while todo:
        m = todo.pop()
        if is_probable_prime(m): fs[m]=fs.get(m,0)+1; continue
        if (F_known(fs))**2 > N_cur[0]: continue
        g = rho(m)
        if g is None: print("unfactored", m.bit_length(), "bits of", N_cur[0], file=sys.stderr); continue
        todo += [g, m//g]
    return fs
def F_known(fs):
    F = 1
    for q, k in fs.items(): F *= q**k
    return F
N_cur = [0]
done = {}
out = []
def cert(N):
    if N in done: return
    assert is_probable_prime(N), N
    if N == 2:
        a, chosen = 1, []
    else:
        N_cur[0] = N; fs = factor(N-1)
        chosen, F = [], 1
        for q in sorted(fs):
            if (F+1)**2 > N: break
            chosen.append((q, fs[q])); F *= q**fs[q]
        assert (F+1)**2 > N
        for q, _ in chosen: cert(q)
        a = 2
        while not (pow(a, N-1, N) == 1 and all(math.gcd((pow(a, (N-1)//q, N) + N - 1) % N, N) == 1 for q, _ in chosen)):
            a += 1
    done[N] = (a, chosen)
    fl = ", ".join(f"factor {q} {k}" for q, k in chosen)
    ps = "tt"
    for q, _ in reversed(chosen): ps = f"(prime-{q}, {ps})"
    out.append(f"pub prime-{N} : Prime {N}\nunfolding gcd\nprime-{N} = pocklington {N} {a} [ {fl} ] {ps} refl\n" if chosen else
               f"pub prime-{N} : Prime {N}\nunfolding gcd\nprime-{N} = pocklington {N} {a} [] tt refl\n")
TOP = [0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff,
       0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551,
       0xfffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffeffffffff0000000000000000ffffffff,
       0xffffffffffffffffffffffffffffffffffffffffffffffffc7634d81f4372ddf581a0db248b0a77aecec196accc52973]
for N in TOP: cert(N)
print("\n".join(out))
```

## Regenerating `proofs/AssocIds.antt`

`proofs/AssocIds.antt` is written by the Python script below
(`pip install python-flint==0.9.0`, then `python3 -I gen_assoc.py > proofs/AssocIds.antt`).
For each identity it divides the difference of the two sides by R2 of n (in x3) and then
by R2 of l (in x2), both monic, asserts that nothing is left, and prints the quotients
as the factors of `combination`. The prover checks each combination, so a wrong factor
fails the build.

```python
# Writes proofs/AssocIds.antt: the polynomial identities of associativity. Needs python-flint.
import itertools, sys
import flint

NAMES = ['x3', 'x2', 'n', 'l', 'y1', 'x1']
CTX = flint.fmpz_mpoly_ctx.get(tuple(NAMES), 'lex')

class E:
    # An expression: its AnTT text and its polynomial. prec: 9 atom, 7 power, 6 product, 5 sum.
    def __init__(self, text, poly, prec): self.text, self.poly, self.prec = text, poly, prec
    def wrap(self, need): return self.text if self.prec >= need else f'({self.text})'
    def __add__(self, o): o = lift(o); return E(f'{self.wrap(5)} + {o.wrap(6)}', self.poly + o.poly, 5)
    def __sub__(self, o): o = lift(o); return E(f'{self.wrap(5)} - {o.wrap(6)}', self.poly - o.poly, 5)
    def __mul__(self, o): o = lift(o); return E(f'{self.wrap(6)} * {o.wrap(7)}', self.poly * o.poly, 6)
    def __pow__(self, k): return E(f'{self.wrap(8)} ^ {k}', self.poly ** k, 7)

def lift(o): return o if isinstance(o, E) else E(f'nat {o}', CTX.from_dict({}) + o, 9)

def join(terms, width=96, indent='          '):
    # the terms of a sum, a line at a time
    lines, line = [], ''
    for t in terms:
        if line and len(line) + len(t) + 3 > width:
            lines.append(line + ' +')
            line = t
        else:
            line = f'{line} + {t}' if line else t
    if line: lines.append(line)
    return f'\n{indent}'.join(lines)

def poly_text(p):
    def mono(m, c):
        parts = [n if e == 1 else f'{n} ^ {e}' for n, e in zip(NAMES, m) if e]
        if c != 1 or not parts: parts.insert(0, f'nat {c}')
        return ' * '.join(parts)
    pos = [mono(m, int(c)) for m, c in zip(p.monoms(), p.coeffs()) if int(c) > 0]
    neg = [mono(m, -int(c)) for m, c in zip(p.monoms(), p.coeffs()) if int(c) < 0]
    P, N = join(pos), join(neg)
    if not neg: return f'({P})' if pos else '𝟘'
    return f'(𝟘 - ({N}))' if not pos else f'(({P}) - ({N}))'

x3, x2, n, l, y1, x1 = [E(k, g, 9) for k, g in zip(NAMES, CTX.gens())]
# P1 = (x1, y1); the slope l through P1 and P2 and n through P2 and P3 give y2 and y3;
# R2 of l and n are the relations of x2 and x3, monic in them.
y2 = y1 + l * (x2 - x1)
y3 = y2 + n * (x3 - x2)
x4 = l ** 2 - x1 - x2      # P1 + P2
y4 = l * (x1 - x4) - y1
x5 = n ** 2 - x2 - x3      # P2 + P3
y5 = n * (x2 - x5) - y2
G12 = (l * (y1 + y2), x1 ** 2 + x1 * x2 + x2 ** 2 - 3)
G23 = (n * (y2 + y3), x2 ** 2 + x2 * x3 + x3 ** 2 - 3)

def slope(xa, ya, xb, yb, kind):
    # numerator and denominator: the chord's (R1), or the tangent's (R2)
    if kind == 'chord': return yb - ya, xb - xa
    return xa ** 2 + xa * xb + xb ** 2 - 3, ya + yb

def identity(coord, km, kr):
    Nm, Dm = slope(x4, y4, x3, y3, km)
    Nr, Dr = slope(x1, y1, x5, y5, kr)
    if coord == 'x':
        a = (Nm ** 2 - x4 * Dm ** 2 - x3 * Dm ** 2) * Dr ** 2
        b = (Nr ** 2 - x1 * Dr ** 2 - x5 * Dr ** 2) * Dm ** 2
    else:
        a = (Nm * (x4 * Dm ** 2 - (Nm ** 2 - x4 * Dm ** 2 - x3 * Dm ** 2)) - y4 * Dm ** 3) * Dr ** 3
        b = (Nr * (x1 * Dr ** 2 - (Nr ** 2 - x1 * Dr ** 2 - x5 * Dr ** 2)) - y1 * Dr ** 3) * Dm ** 3
    f12 = G12[0].poly - G12[1].poly
    f23 = G23[0].poly - G23[1].poly
    q23, rest = divmod(a.poly - b.poly, f23)
    q12, rest = divmod(rest, f12)
    assert rest == 0 and q23 * f23 + q12 * f12 == a.poly - b.poly
    name = f'{coord}-{km}-{kr}'
    return (f'''  pub {name} : (x1 y1 x2 x3 l n : R)
      → {G12[0].text} ≡ {G12[1].text}
      → {G23[0].text} ≡ {G23[1].text}
      → {a.text}
        ≡ {b.text}
  {name} x1 y1 x2 x3 l n h12 h23 =
    combination
      (ap₂ ◌+◌ (ap (λ z. {poly_text(q12)} * z) h12)
        (ap (λ z. {poly_text(q23)} * z) h23))
      (reify atoms) tt
''', len(q12.monoms()) + len(q23.monoms()))

def wrapper(km, kr):
    Nm, Dm = slope(x4, y4, x3, y3, km)
    Nr, Dr = slope(x1, y1, x5, y5, kr)
    ndm = 'i * (x3 - x4) ≡ 𝟙' if km == 'chord' else 'i * (y4 + y3) ≡ 𝟙'
    ndr = 'j * (x5 - x1) ≡ 𝟙' if kr == 'chord' else 'j * (y1 + y5) ≡ 𝟙'
    rm = 'rm1' if km == 'chord' else 'rm2'
    rr = 'rr1' if kr == 'chord' else 'rr2'
    nm = f'{km}-{kr}'
    return f'''  -- P1 + (P2 + P3) = (P1 + P2) + P3 with the slope of (P1 + P2) + P3 a {km} and that of
  -- P1 + (P2 + P3) a {kr}: (xu, yu) and (xv, yv) are one point.
  pub assoc-{nm} : (x1 y1 x2 y2 x3 y3 l n m r x4 y4 x5 y5 xu yu xv yv i j : R)
      → l * (x2 - x1) ≡ y2 - y1 → l * (y1 + y2) ≡ x1 * x1 + x1 * x2 + x2 * x2 - nat 3
      → x4 ≡ l * l - (x1 + x2) → y4 ≡ l * (x1 - x4) - y1
      → n * (x3 - x2) ≡ y3 - y2 → n * (y2 + y3) ≡ x2 * x2 + x2 * x3 + x3 * x3 - nat 3
      → x5 ≡ n * n - (x2 + x3) → y5 ≡ n * (x2 - x5) - y2
      → m * (x3 - x4) ≡ y3 - y4 → m * (y4 + y3) ≡ x4 * x4 + x4 * x3 + x3 * x3 - nat 3
      → xu ≡ m * m - (x4 + x3) → yu ≡ m * (x4 - xu) - y4
      → r * (x5 - x1) ≡ y5 - y1 → r * (y1 + y5) ≡ x1 * x1 + x1 * x5 + x5 * x5 - nat 3
      → xv ≡ r * r - (x1 + x5) → yv ≡ r * (x1 - xv) - y1
      → {ndm} → {ndr}
      → (xu ≡ xv) × (yu ≡ yv)
  assoc-{nm} x1 y1 x2 y2 x3 y3 l n m r x4 y4 x5 y5 xu yu xv yv i j
      rl1 rl2 hx4 hy4 rn1 rn2 hx5 hy5 rm1 rm2 hxu hyu rr1 rr2 hxv hyv ndm ndr =
    let h12 : {G12[0].text} ≡ {G12[1].text} =
      ideal (given R & rl1 & rl2) (reify atoms) found tt in
    let h23 : {G23[0].text} ≡ {G23[1].text} =
      ideal (given R & rl1 & rn1 & rn2) (reify atoms) found tt in
    let em : m * ({Dm.text}) ≡ {Nm.text} =
      ideal (given R & rl1 & rn1 & hx4 & hy4 & {rm}) (reify atoms) found tt in
    let im : i * ({Dm.text}) ≡ 𝟙 =
      ideal (given R & rl1 & rn1 & hx4 & hy4 & ndm) (reify atoms) found tt in
    let er : r * ({Dr.text}) ≡ {Nr.text} =
      ideal (given R & rl1 & rn1 & hx5 & hy5 & {rr}) (reify atoms) found tt in
    let ir : j * ({Dr.text}) ≡ 𝟙 =
      ideal (given R & rl1 & rn1 & hx5 & hy5 & ndr) (reify atoms) found tt in
    let ex = cancel-x A m r i j ({Nm.text}) ({Dm.text}) ({Nr.text}) ({Dr.text}) x1 x3 ({x4.text}) ({x5.text})
      em im er ir (x-{nm} x1 y1 x2 x3 l n h12 h23) in
    let ey = cancel-y A m r i j ({Nm.text}) ({Dm.text}) ({Nr.text}) ({Dr.text}) x1 y1 x3 ({x4.text}) ({y4.text}) ({x5.text})
      em im er ir (y-{nm} x1 y1 x2 x3 l n h12 h23) in
    let ux : xu ≡ xv = ideal (given R & hx4 & hx5 & hxu & hxv & ex) (reify atoms) found tt in
    (ux, ideal (given R & rl1 & hx4 & hy4 & hx5 & hy5 & hxu & hyu & hxv & hyv & ux & ey) (reify atoms) found tt)
'''

HEAD = '''-- The polynomial identities of associativity (proofs/Assoc.antt), in any commutative
-- ring. Generated by the script in NOTES.md; do not edit by hand.
--
-- P1 = (x1, y1); l is the slope through P1 and P2, n through P2 and P3. Both chords and
-- tangents satisfy R1 and R2 (proofs/Slopes.antt); R1 gives y2 and y3, and R2 of l and of
-- n are relations of x2 and of x3 that are monic in them, so that one identity serves
-- chords and tangents alike. The slope m of (P1 + P2) + P3 is its R1 or R2 with an
-- inverse of the denominator, and so is r of P1 + (P2 + P3): four cases. For each, with
-- the denominators cleared, `x-…` and `y-…` say that the two sums have one x and one y,
-- each a combination of R2 of l and of n whose factors the script computes
-- (`combination` checks them); `assoc-…` restates them for points and slopes.

from Rattle.exo_ecdsa_rt.crate.proofs.Slopes use cancel-x, cancel-y
from Rattle.exo_ecdsa_rt.crate.proofs.Solver.Algebra use Ring
from Rattle.exo_ecdsa_rt.crate.proofs.Solver.Facts use found, ◌&◌
from Rattle.exo_ecdsa_rt.crate.proofs.Solver.Ideal use Ideals, combination, given, ideal, of_ring
from Rattle.exo_ecdsa_rt.crate.proofs.Solver.Ring use atoms
from std.Path use ap, ap₂, ◌≡◌

mod _ {ℓ} {R : Type ℓ} (A : Ring R) where
  infixl 65 ◌+◌ ◌-◌
  infixl 70 ◌*◌
  infixr 75 ◌^◌
  open A use neg, ◌-◌
  open A.semiring use 𝟘, 𝟙, ◌+◌, ◌*◌, ◌^◌, nat

  instance abbrev of_a_ring : Ideals R
  of_a_ring = of_ring A

'''

if __name__ == '__main__':
    out, total = HEAD, 0
    cases = list(itertools.product(['chord', 'tangent'], repeat=2))
    for km, kr in cases:
        for coord in 'xy':
            text, size = identity(coord, km, kr)
            out += text + '\n'
            total += size
    for km, kr in cases:
        out += wrapper(km, kr) + '\n'
    sys.stdout.write(out.rstrip('\n') + '\n')
    print(f'{total} terms', file=sys.stderr)
```

## Regenerating `proofs/Kat.antt`

It is written from `src/vectors.rt` by the Python script below (only `.rt`, `.antt`,
`BUILD.bazel` and this file belong in the crate, so it is kept here). The script parses
the twin's vectors, mirrors the spec's ladder (`step`, the affine group law, Fermat
inverses) to compute the states between the 200-step parts of each P-384
multiplication, and prints one theorem per fact, each proved by `refl` or by joining its
parts. It checks every expected answer against its own arithmetic before printing it,
and a state that it got wrong would fail the build, since the spec computes every part
again. If a new vector's part ever exceeds the step limit, a smaller part (128 steps
also checks) fixes it: `python3 gen_kat.py src/vectors.rt proofs/Kat.antt 128`.

<details><summary><code>gen_kat.py</code></summary>

```python
"""Writes proofs/Kat.antt from the vectors of src/vectors.rt (the Rust twin's record).

Usage: python3 gen_kat.py src/vectors.rt proofs/Kat.antt [STEPS_PER_PART]

P-256 facts are proved by one `refl` each. A P-384 multiplication by a full-size scalar
takes more than AnTT's 50,000,000 steps for one declaration, so it is proved in parts of
200 ladder steps (proofs/Ladder.antt), with the states between the parts computed here by
the same arithmetic as specs/Ecdsa.antt."""
import re, sys
src = open(sys.argv[1]).read()
head, tail_ = src.split('pub const MULTIPLES')
pat = r'\(\s*"(P256|P384)",\s*"([0-9a-f]+)",\s*"([0-9a-f]+)",\s*"([0-9a-f]+)",\s*\)'
valid = re.findall(pat, head)
mults = re.findall(pat, tail_)
C = {
 'p256': dict(p=0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff,
   n=0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551,
   gx=0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,
   gy=0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5, size=32),
 'p384': dict(p=0xfffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffeffffffff0000000000000000ffffffff,
   n=0xffffffffffffffffffffffffffffffffffffffffffffffffc7634d81f4372ddf581a0db248b0a77aecec196accc52973,
   gx=0xaa87ca22be8b05378eb1c71ef320ad746e1d3b628ba79b9859f741e082542a385502f25dbf55296c3a545e3872760ab7,
   gy=0x3617de4a96262c6f5d9e98bf9292dc29f8f41dbd289a147ce9da3113b5f0b8c00a60b1ce1d7e819d7a431d7c90ea0e5f, size=48),
}
W = {'P256': 'p256', 'P384': 'p384'}

def inv(m, a): return pow(a % m, m - 2, m)
def through(p, s, x1, y1, x2):
    x3 = (s * s - (x1 + x2)) % p
    return (x3, (s * (x1 - x3) - y1) % p)
def add(c, P, Q):
    p = C[c]['p']
    if P is None: return Q
    if Q is None: return P
    (x1, y1), (x2, y2) = P, Q
    if x1 == x2:
        if y1 != y2: return None
        if y1 % p == 0: return None
        return through(p, (3 * x1 * x1 - 3) * inv(p, 2 * y1) % p, x1, y1, x1)
    return through(p, (y2 - y1) * inv(p, x2 - x1) % p, x1, y1, x2)
def step(c, st):
    k, P, A = st
    if k == 0: return st
    if k % 2 == 1: return (k // 2, add(c, P, P), add(c, A, P))
    return (k // 2, add(c, P, P), A)
def mul(c, k, P):
    st = (k, P, None)
    for _ in range(400): st = step(c, st)
    return st[2]

def pt(P, base_of=None):
    if base_of is not None: return f'(base {base_of})'
    if P is None: return 'infinity'
    return f'(affine 0x{P[0]:x} 0x{P[1]:x})'
def lad(st, base_of=None):
    k, P, A = st
    return f'(ladder 0x{k:x} {pt(P, base_of)} {pt(A)})'
def lst(b): return '[ ' + ', '.join('0x%02x' % x for x in b) + ' ]'

o = []
def thm(name, stmt, proof='refl'):
    o.append(f'pub {name} : {stmt}\n{name} = {proof}\n')

CH = int(sys.argv[3]) if len(sys.argv) > 3 else 200
def chunked(name, c, k, P, base=False):
    """mul c k P ≡ result, in parts of CH steps; returns the result."""
    sizes = []
    left = 400
    while left > 0:
        sizes.append(min(CH, left)); left -= sizes[-1]
    st = (k, P, None)
    states = [st]
    for sz in sizes:
        for _ in range(sz): st = step(c, st)
        states.append(st)
    assert st[0] == 0 and st[2] == mul(c, k, P)
    b0 = c if base else None
    names = []
    for i, stt in enumerate(states):
        nm = f'{name}-state-{i}'
        names.append(nm)
        if i == 0 and base:
            o.append(f'abbrev {nm} : Ladder\n{nm} = ladder 0x{stt[0]:x} (base {c}) infinity\n')
        else:
            o.append(f'abbrev {nm} : Ladder\n{nm} = {lad(stt)}\n')
    for i, sz in enumerate(sizes):
        thm(f'{name}-part-{i}', f'run {c} {sz} {names[i]} ≡ {names[i + 1]}')
    chain = []
    left = 400
    for i, sz in enumerate(sizes[:-1]):
        left -= sz
        chain.append(f'run-part {c} {sz} {left} {names[i]} {names[i + 1]} {name}-part-{i}')
    chain.append(f'{name}-part-{len(sizes) - 1}')
    proof = 'ap result (\n    ' + '\n    ∙ '.join(chain) + ')'
    thm(name, f'mul {c} 0x{k:x} {pt(P, b0)} ≡ {pt(st[2])}', proof)
    return st[2]

def der(sig):
    b = bytes.fromhex(sig); assert b[0] == 0x30 and b[1] == len(b) - 2
    i = 2; out = []
    for _ in range(2):
        assert b[i] == 2; l = b[i + 1]; body = b[i + 2:i + 2 + l]; i += 2 + l
        out.append(body[1:] if body[0] == 0 else body)
    assert i == len(b)
    return out

o.append('''-- Known answers: the spec of specs/Ecdsa.antt, computed on the vectors of src/vectors.rt
-- (OpenSSL's signatures and multiples of G, the Rust twin's record), gives OpenSSL's
-- answers. Each fact is proved by computation (`refl`); a P-384 multiplication by a
-- full-size scalar is too long for one declaration, so it is computed in parts of 200
-- ladder steps, joined by proofs/Ladder.antt. The code gives the same answers on the same
-- vectors at run time (src/tests.rt, src/differential.rt). Written from src/vectors.rt
-- by the script that NOTES.md describes.

from Rattle.exo_ecdsa_rt.crate.proofs.Ladder use run-part, verifies-by
from Rattle.exo_ecdsa_rt.specs.Ecdsa use
    Ladder, accepts, add, affine, base, base_x, base_y, be, infinity, key_of, ladder, mul,
    on_curve, order, p256, p384, result, run, u1, u2, verifies_key, verifies_raw
from Prim.Native.Nat use ℕ
from std.Bool use false, true
from std.List use List, [], ◌∷◌
from std.Option use some
from std.Path use ap, refl, ◌∙◌, ◌≡◌

-- ---- The curves: each base point is on its curve, and n G is the point at infinity.
''')
for c in ('p256', 'p384'):
    thm(f'base-on-{c}', f'on_curve {c} (base_x {c}) (base_y {c}) ≡ true')
thm('order-of-p256', 'mul p256 (order p256) (base p256) ≡ infinity')
r = chunked('order-of-p384-parts', 'p384', C['p384']['n'], (C['p384']['gx'], C['p384']['gy']), base=True)
assert r is None
thm('order-of-p384', 'mul p384 (order p384) (base p384) ≡ infinity', 'order-of-p384-parts')

o.append('-- ---- k G against OpenSSL, for k = 1, 2, 3, 0xdeadbeef and n - 1.\n')
for cc, k, x, y in mults:
    c = W[cc]; kk = int(k, 16)
    G = (C[c]['gx'], C[c]['gy'])
    assert mul(c, kk, G) == (int(x, 16), int(y, 16))
    name = f'multiple-{c}-{"n-1" if kk == C[c]["n"] - 1 else k}'
    if c == 'p384' and kk.bit_length() > 64:
        chunked(name, c, kk, G, base=True)
    else:
        thm(name, f'mul {c} 0x{k} (base {c}) ≡ affine 0x{x} 0x{y}')

o.append('''-- ---- Each of OpenSSL's signatures verifies, and fails for another digest (its first
-- byte changed), and on P-256 also with r and s swapped. Each key decodes to its point.
''')
for i, (cc, pk, dg, sig) in enumerate(valid):
    c = W[cc]; n = C[c]['n']; size = C[c]['size']
    r, s = der(sig); key = bytes.fromhex(pk); d = bytes.fromhex(dg)
    Q = (int(pk[2:2 + 2 * size], 16), int(pk[2 + 2 * size:], 16))
    G = (C[c]['gx'], C[c]['gy'])
    d2 = bytes([d[0] ^ 1]) + d[1:]
    o.append(f'-- {cc}, a digest of {len(d)} bytes.')
    for nm, val in (('key', key), ('digest', d), ('other-digest', d2), ('r', r), ('s', s)):
        o.append(f'abbrev {nm}-{i} : List ℕ\n{nm}-{i} = {lst(val)}\n')
    thm(f'signature-{i}-key', f'key_of {c} key-{i} ≡ some {pt(Q)}')
    cases = [('', 'digest', d, 'r', r, 's', s, 'true'), ('-other-digest', 'other-digest', d2, 'r', r, 's', s, 'false')]
    if c == 'p256':
        cases.append(('-swapped', 'digest', d, 's', s, 'r', r, 'false'))
    u2_done = {}
    for suffix, dn, dd, rname, rr, sname, ss, want in cases:
        name = f'signature-{i}{suffix}'
        dd_, rr_, ss_ = f'{dn}-{i}', f'{rname}-{i}', f'{sname}-{i}'
        stmt = f'verifies_raw {c} key-{i} {dd_} {rr_} {ss_} ≡ {want}'
        if c == 'p256':
            thm(name, stmt)
            continue
        rn, sn = int.from_bytes(rr, 'big'), int.from_bytes(ss, 'big')
        e = int.from_bytes(dd[:size], 'big')
        U1 = e * inv(n, sn) % n; U2 = rn * inv(n, sn) % n
        P1 = chunked(f'{name}-u1', c, U1, G, base=True)
        if (rr_, ss_) in u2_done:
            u2name, P2 = u2_done[(rr_, ss_)]
        else:
            u2name = f'{name}-u2'
            P2 = chunked(u2name, c, U2, Q)
            u2_done[(rr_, ss_)] = (u2name, P2)
            thm(f'{u2name}-is', f'u2 {c} (be {rr_}) (be {ss_}) ≡ 0x{U2:x}')
        R = add(c, P1, P2)
        ok = 0 < rn < n and 0 < sn < n and R is not None and R[0] % n == rn
        assert ok == (want == 'true'), name
        thm(f'{name}-u1-is', f'u1 {c} {dd_} (be {ss_}) ≡ 0x{U1:x}')
        thm(f'{name}-last', f'accepts {c} (be {rr_}) (be {ss_}) (add {c} {pt(P1)} {pt(P2)}) ≡ {want}')
        proof = (f'ap (λ o. verifies_key {c} o {dd_} {rr_} {ss_}) signature-{i}-key\n'
                 f'    ∙ verifies-by {c} {pt(Q)} {dd_} (be {rr_}) (be {ss_}) {pt(P1)} {pt(P2)}\n'
                 f'        (ap (λ k. mul {c} k (base {c})) {name}-u1-is ∙ {name}-u1)\n'
                 f'        (ap (λ k. mul {c} k {pt(Q)}) {u2name}-is ∙ {u2name})\n'
                 f'    ∙ {name}-last')
        thm(name, stmt, proof)
open(sys.argv[2], 'w').write('\n'.join(o))
print(len(valid), len(mults), sum(1 for l in o if l.startswith('pub ')))
```

</details>
