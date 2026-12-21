# exo_ecdsa_rt

The native Rattle port of [`rust/crates/exo_ecdsa`](../../../rust/crates/exo_ecdsa):
ECDSA verification on P-256 and P-384 (FIPS 186-5, SEC 1), in plain Rattle (`.rt`) with
contracts, AnTT specs and proofs (issue #10). Bazel target `//rt/crates/exo_ecdsa`, crate
`exo_ecdsa_rt`, so that its tests can link the Rust twin beside it.

## Proved (by `bazel build //rt/crates/exo_ecdsa`)

- **Totality of the library.** The crate is `#![total]`: every library function,
  `verify`, `verify_raw`, `PublicKey::from_sec1` and `parse_signature` included, is proved
  not to panic, overflow, divide by zero, shift too far, index or slice out of bounds, or
  run forever, on every input. (The test modules, `tests.rt`, `differential.rt` and
  `vectors.rt`, are in the Rust dialect and `#[partial]`: a failing test panics.) There is no run-time check behind any of it: an operator that
  could go wrong would be a goal that the build refuses.
- **Strict DER, exactly.** `parse_signature` (and the INTEGER reader under it) is proved
  to compute `specs.der_signature` (`specs/Der.antt`): it returns r and s exactly when the
  input is one SEQUENCE (tag 30, short-form length equal to the rest) of two strict
  INTEGERs (tag 02, 1 to 49 bytes, sign bit clear, no needless leading zero) and nothing
  after, and then r and s are the spec's magnitudes.
- **`verify` refuses what is not strict DER**: if `specs.der_signature` of the input is
  `None`, the result is `Err(BadSignature)`. And neither `verify` nor `verify_raw` ever
  returns `BadKey`: a key is checked once, when it is made.
- **The constants are SEC 2's.** `point::params` is proved to return limbs whose numbers
  are the spec's p, n, b, G_x and G_y (`specs/Ecdsa.antt`, `ParamsAre`), and
  `Curve::size` the spec's sizes.
- **The spec gives OpenSSL's answers on the known-answer tests** (`proofs/Kat.antt`, by
  computation, 145 theorems): each of the 12 OpenSSL signatures (6 per curve, SHA-256,
  SHA-384 and SHA-512) verifies under `specs.verifies_raw`, and fails for a changed digest
  (and, on P-256, with r and s swapped); each key decodes to its point; k G for k = 1, 2,
  3, 0xdeadbeef and n - 1 is OpenSSL's point on both curves; G is on both curves and n G
  is the point at infinity. One P-384 multiplication by a full-size scalar takes more than
  the 50,000,000 steps that AnTT allows a declaration, so `Kat.antt` proves those in parts
  of 200 ladder steps, each part its own declaration, and joins them with the lemmas of
  `proofs/Ladder.antt` (`run-add`, `run-part`, `verifies-by`).

## Checked by tests (`bazel test //rt/crates/exo_ecdsa:exo_ecdsa_rt_test`)

- `src/tests.rt`: the twin's 8 tests, ported (the same 12 OpenSSL signatures verify; each
  refused for another digest, another key and flipped bits; truncation; (r, n - s);
  r and s out of range; bad keys; eight DER malformations; k G against OpenSSL; the
  special cases of addition), plus the constants and the field arithmetic by hand.
- `src/differential.rt`: the same inputs give the same answers as the Rust twin
  (`//rust/crates/exo_ecdsa`): `verify` on every vector with each signature byte's
  bit 0 or bit 7 flipped, each digest byte's bit 6 flipped, and the digest at every
  length up to its own plus 8 bytes; `from_sec1` on every one-bit change and every
  length of each key, `verify_raw` on r and s
  at the edges of [1, n - 1], with leading zeros, too long and random, and
  `parse_signature` on 3,500 random and mutated encodings. The field arithmetic gives
  the same numbers as `//rust/crates/exo_bignum` modulo both curves' p and n: products,
  sums, differences, inverses, powers, reductions, and which inputs are accepted.

So the code matches the spec on the known-answer tests in this sense: the spec is proved
to accept and refuse them as OpenSSL does, and the code is tested to give the same
answers on the same inputs, and to agree with the twin around them.

## Open goals: what is not proved, and why

- **The code computes the spec, in general.** No contract says that `verify_raw` returns
  `Ok` exactly when `specs.verifies_raw` is true. That would need the value of six limbs
  in Montgomery form tied to the spec's numbers through every step: `carrying_mul_add`
  chains (CIOS) as a statement about `limbs`, the final subtraction, Jacobian
  coordinates against affine ones (the formulas dbl-2001-b and add-2007-bl), and Shamir's
  trick against `mul`. The building blocks exist: the library's `carrying_add`,
  `borrowing_sub` and `carrying_mul_add` state their exact results, and Rattle's library
  has a spec of numbers as limb lists (`library/core/specs/Numbers/Limbs.antt`:
  `value_below`, `number`, `AreLimbs`) with lemmas for one step of a limb chain
  (`mul_add_step`, `value_fits` in `library/core/proofs/Numbers/Floats/Limbs.antt`;
  `adds_on`, `multiplies_on` in `library/core/proofs/Numbers/Elementary/Nearest/Limbs.antt`).
  What is missing is this crate's own proofs on top of them: CIOS Montgomery
  multiplication with its final subtraction, field results below the modulus, the
  Jacobian formulas against the affine spec, and Shamir's trick against `mul`.
- **Field operations stay below the modulus.** Not stated: it is part of the same proof,
  and totality does not depend on it (every step wraps or carries by contract).
- **The spec's curves are groups of prime order.** `specs/Ecdsa.antt` takes p and n from
  SEC 2. That p and n are prime is not proved (a Pratt certificate would do it, at a large
  cost in computation); the KAT proofs only check G on the curve and n G = O.

## Differences from the twin

- **Own arithmetic, no `exo_bignum` in the library.** `exo_bignum` is a Rust-dialect
  crate (a `.rs` root), so it is unconfined and its functions have no contract: they may
  panic, and a `#[total]` function can't call them. `src/field.rt` is a fixed six-limb
  Montgomery field (R = 2^384 for both curves) over the library's carrying and borrowing
  steps. `exo_bignum` is a `test_dep`, the oracle for this arithmetic.
- **`PublicKey` keeps the decoded point** in place of the encoding, so `verify_raw` has
  no `BadKey` case left (the twin decodes again and could, in principle, refuse there).
- The scalars of `double_scalar_mul` are six limbs, 384 bits, top first: for P-256 the
  top 128 bits are zero and only double the point at infinity.

## Public API

```
pub enum Curve { P256, P384 }       // size(), ensures result ≡ specs.size (specs.which self)
pub enum EcdsaError { BadKey, BadSignature }
pub struct PublicKey;  PublicKey::from_sec1(Curve, bytes), curve()
pub fn verify(key, digest, signature_der) -> Result<(), EcdsaError>;
pub fn verify_raw(key, digest, r_be, s_be) -> Result<(), EcdsaError>;
pub fn parse_signature(der) -> Option<(&[u8], &[u8])>;   // ensures: computes specs.der_signature
```

## Rattle library gaps

- No Montgomery multiplication or elliptic-curve lemmas: Rattle's library
  states numbers as limb lists and proves single steps of limb chains (see the open goals
  above), but nothing about Montgomery form (CIOS), reduction modulo a limb-list modulus,
  or point arithmetic, which a functional proof of this crate would need. Searched with
  `grep -RnliE 'montgomery|cios|elliptic|jacobian'` (no hits) and
  `grep -RnE 'carrying_mul_add|borrowing_sub|value_below'` over `library/*/specs` and
  `library/*/proofs` in Rattle's checkout; the limb hits are the files named above, used
  for floating-point and decimal conversion.
- Every std API used exists and is total: `u64::carrying_add`, `borrowing_sub`,
  `carrying_mul_add`, `wrapping_mul`, `wrapping_neg`, `wrapping_sub`, `wrapping_add`,
  `to_be_bytes`, slice `split_at`, and `Display`/`Error` for the error type
  (`grep -RnE 'fn (carrying_add|borrowing_sub|carrying_mul_add|wrapping_mul|wrapping_neg|wrapping_sub|wrapping_add|to_be_bytes|split_at)\b'`
  and `grep -RnE 'trait (Display|Error)\b'` over `library/{core,alloc,std}/src` and
  `library/third_party`: `library/core/src/num/unsigned/{carrying,arithmetic}.rt`,
  `library/core/src/slice.rt`, `library/std/src/{fmt,error}.rt`).
- AnTT's step limit (50,000,000 a declaration, fixed in a crate) is below one P-384
  multiplication of the spec, hence the parts in `proofs/Kat.antt`.

## Size

The library is about 550 lines of code (`lib.rt`, `der.rt`, `field.rt`, `point.rt`),
under the thousand that `rattle/CONVENTIONS.md` asks for; the rest of `src/` is tests and
vectors (about 900 lines). If it grows, `field.rt` is the clean split: a crate of its
own, with the twin of `exo_bignum`'s tests.

## Files

| File | What |
|---|---|
| `src/lib.rt` | The API: `Curve`, `EcdsaError`, `PublicKey`, `verify`, `verify_raw` |
| `src/der.rt` | Strict DER, with contracts against `specs/Der.antt` |
| `src/field.rt` | Six-limb Montgomery arithmetic modulo p or n |
| `src/point.rt` | The curves' constants (`params`, against the spec) and Jacobian points |
| `src/tests.rt`, `src/vectors.rt` | The twin's tests and vectors, in the Rust dialect |
| `src/differential.rt` | Against `exo_ecdsa` and `exo_bignum` |
| `specs/Der.antt` | Strict DER over lists of bytes |
| `specs/Ecdsa.antt` | ECDSA on P-256 and P-384 as mathematics |
| `proofs/Ladder.antt` | Lemmas that join a multiplication computed in parts |
| `proofs/Kat.antt` | The spec on the known-answer vectors, by computation |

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
