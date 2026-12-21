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
- `x25519` and `public_key` also carry `specs.is_mul_result`: the decoded result is the u-coordinate of scalar multiplication by the clamped scalar, [k] (u, v), for every v with (u, v) on Curve25519 (B = 1) or on its quadratic twist (B = 2). This is RFC 7748 section 5's claim that the ladder computes scalar multiplication. It also says u lifts to the curve or to the twist, so it is never empty. It has no hypotheses: `Inverts` (Fermat's little theorem for p) and `Assoc` (the group law is associative) are both proved. The sections below say how.
- `shared_secret` returns `Ok` only for the X25519 output, canonical and not all zeros. It returns `Err` only when that output is the residue 0. The zero scan reads every byte.

The ladder is scalar multiplication (`specs/Curve.antt`, `proofs/Scalar.antt`):

- The spec is the affine group law of B v^2 = u^3 + A u^2 + u (chord, tangent, the point at infinity, negation), and `scalar_mul`, double-and-add over bits 254 down to 0. The theorem `ladder-mul` holds for every scalar bit list, every nonzero residue B, and every (u, v) on that curve, so it covers both the curve and the twist. `x25519-is-mul` specializes it to `x25519_value` with B = 1 and B = 2.
- Proved from the formulas, not assumed: the group law is closed on the curve, for the tangent (`Close.antt`) and the chord (`ChordOn.antt`); it is commutative, infinity is its identity, and -Q is the inverse of Q (`Group.antt`); and it is associative, for the curve and the twist (`Phi.antt`, below). The ladder proof uses associativity in four lemmas: two ladder identities, m + (m + P) = 2m + P and 2(m + P) = (2m + P) + P (`step-add`, `step-dbl` in `Group.antt`), and two refutations inside the differential-addition cases (`cancel-r`, `solve-neg`).
- Montgomery doubling (X : Z) stands for 2Q whenever (X : Z) stands for Q, including Q at infinity and Q of order 2 (`DblRep.antt`, `Ord2.antt`). "Stands for" (`specs.Rep`) is: both coordinates are residues, and either Q is infinity, Z = 0 and X is not 0, or Q = (u, v) is on the curve, Z is not 0 and X = u Z.
- Differential addition stands for A + B whenever its inputs stand for A and B = A + P, where u(P) = x1 is not 0 (`AddRep.antt`). Every case is covered: A at infinity, B at infinity, B = -A (then u(A)^2 is not 1, so X stays nonzero), and the chord, where u(B - A) = u(P) (`Diff.antt`) and the product identity u(A + B) u(A - B) (u(A) - u(B))^2 = (u(A) u(B) - 1)^2 (`ChordEq.antt`) give X = u(A + B) Z.
- The loop invariant: after s steps, the pair the deferred swap selects stands for ([n] P, [n] P + P), where [n] P is `mul_steps` after s bits. After 255 steps the output X / Z is u([k] P), and 0 when [k] P is infinity, as RFC 7748 writes it.
- u = 0 is handled apart. Then (0, v) on the curve forces v = 0, every multiple is (0, 0) or infinity, every ladder pair has X Z = 0, and both sides are 0.
- The base point 9 lifts to the curve: `base-on-curve` checks RFC 7748's v for it.

p is prime, and Fermat holds for it (`proofs/PH.antt`, `Pratt.antt`, `Cert.antt`, `Primes.antt`, `Fermat.antt`):

- Lehmer's theorem (`lehmer`): if g^(n-1) ≡ 1 (mod n), n - 1 is the product of a list of primes, and g^((n-1)/q) ≢ 1 for each q in the list, then the powers g^0 .. g^(n-2) are distinct and nonzero (the order of g is n - 1), so by pigeonhole (`PH.antt`) they reach every nonzero residue. From that, n has no factor (`Prime n`: 2 ≤ n and nothing from 2 to n - 1 divides it), and x^(n-1) ≡ 1 for every x that n does not divide.
- The certificate (`Primes.antt`) is a Pratt tree of 53 nodes, from 2 up to p, generated by a script (factoring with GNU `factor`) and checked by computation: `pw` is square-and-multiply over 256 bits, proved equal to `a ^ e % m` (`pw-pow`), and the kernel evaluates it for each node. The generator for p is 2.
- Trust: the certificate is checked by the kernel's native evaluation of numbers (the `nat` extension: `*`, `%`, `/`, `^` and comparison, here on numbers up to about 514 bits). The rest of the crate already relies on it (the literal p, `omega` modulo p), but here one arithmetic bug at that size could let a false `refl` check pass.
- `inverts`: a^(p-2) inverts every nonzero residue (`Inverts`), so the ladder theorem no longer takes it as a hypothesis.
- `lifts`: every reduced u lifts to the curve or to the twist. 2 generates the nonzero residues, so w = u^3 + A u^2 + u is 0 (take v = 0 on the curve), 2^(2h) (v = 2^h on the curve), or 2^(2h+1) (v = 2^h on the twist).
- A bad generator for p (4, a square) and an odd power placed on the curve are each rejected by the proved build.
- The body of `Primes.antt` (every node; `pub` on `p25519` and the header were added by hand) was generated by this script (Python 3 and GNU coreutils `factor`, which factors the 171-bit part of q - 1 for the 236-bit factor q of p - 1 in seconds):

```python
import subprocess
def factor(n):
    if n == 1: return []
    out = subprocess.run(['factor', str(n)], capture_output=True, text=True).stdout
    return sorted(int(x) for x in out.split(':')[1].split())
nodes = {}
def cert(n):
    if n in nodes: return
    fs = factor(n - 1)
    g = 1 if n == 2 else next(g for g in range(2, n) if pow(g, n - 1, n) == 1
                              and all(pow(g, (n - 1) // q, n) != 1 for q in set(fs)))
    nodes[n] = (g, fs)
    for q in set(fs): cert(q)
P = 2**255 - 19
cert(P)
def nest(fs): return f"((c{fs[0]}.0, refl), {nest(fs[1:])})" if fs else "z0"
for n in sorted(nodes):
    g, fs = nodes[n]
    name = "p25519" if n == P else f"c{n}"
    qs = "".join(f"{q} ∷ " for q in fs) + "[]"
    print(f"{name} : Cert {n} {g}\n{name} = node {n} {g} ({qs}) omega omega refl refl {nest(fs)}\n")
```

The group law is associative (`proofs/Ring.antt`, `Euler.antt`, `EdwId.antt`, `Edwards.antt`, `MontId.antt`, `Phi.antt`):

- The route is a complete twisted Edwards model. The Montgomery curve B v^2 = u^3 + A u^2 + u maps into a x^2 + y^2 = 1 + d x^2 y^2, where B a = A + 2c, B d = A - 2c and c^2 = 1, by phi(infinity) = (0, 1) and phi(u, v) = (B v / (u^2 + A u + 1), (u - c) / (u + c)). For u ≠ 0 the first coordinate is the textbook u / v, and (0, 0) maps to (0, -1).
  - The curve takes c = 1, a = A + 2, d = A - 2.
  - The twist takes c = -1, a = (A - 2) / 2, d = (A + 2) / 2.
  - In both, a is a square (`Phi.antt` writes its square root, checked by `refl`) and d is not.
- Edwards (`Edwards.antt`): with a a square and d not, the denominators 1 ± d x1 x2 y1 y2 never vanish on the curve (`dx-nz`, `dy-nz`).
  - The argument is Bernstein and Lange's: if d x1 x2 y1 y2 = e with e^2 = 1 and s^2 = a, then (s x1 + e y1)^2 = d (x1 y1 (s x2 + y2))^2.
  - Using s and -s, d is a square unless y2 = 0, and y2 = 0 contradicts e ≠ 0.
  - The sum is associative (`e-assoc`).
- phi (`Phi.antt`):
  - It lands on the Edwards curve (`on-edwards`).
  - It never divides by 0. u^2 + A u + 1 ≠ 0 because A^2 - 4 is not a square. u + c ≠ 0 on the curve because B (A - 2c) is not a square.
  - It is injective on the curve (`inj`).
  - It maps every case of `add` to the Edwards sum (`hom`): infinity on either side, opposite points, the point (0, 0) doubled, the tangent, and the chord.
- So (q + r) + s and q + (r + s) have the same image, and are equal. This gives `assoc-of` for any curve with such a model, and `assoc-curve` and `assoc-twist` for B = 1 and B = 2. `x25519-is-mul` passes them to `ladder-mul`, so `is_mul_result` (`specs/Curve.antt`) no longer takes `Assoc`.
- Nonsquares (`Euler.antt`) use Euler's criterion. The kernel computes w^((p-1)/2) ≡ -1 with `pw`, and Fermat gives t^(p-1) ≡ 1, so no t has t^2 ≡ w. The criterion is applied to A - 2, A^2 - 4, (A + 2) / 2 and 2 (A + 2).
- The polynomial identities (`EdwId.antt`, `MontId.antt`, 0.76 MB: 23 public lemmas, plus 11 `-raw` ones) are generated by the script below and checked by `check` in `Ring.antt`, a reflective normalizer:
  - `norm` puts an expression over numbered variables into a sorted list of monomials with coefficients modulo p, and `norm-ok` proves the list congruent to the expression.
  - `check` proves L ≡ R from hypotheses hl ≡ hr with cofactors c, when L + Σ c·hr and R + Σ c·hl have the same normal form. The kernel decides that by `refl`.
  - The script finds the cofactors by pseudo-division: each defined variable (a sum coordinate, a slope, a u3) is eliminated by its defining relation. Each identity therefore holds times a product of denominators, and the wrapper divides those out with `cancel-l`, given that they are nonzero.
  - The completeness identity and five small ones take cofactors written by hand, and the script checks them.
  - The largest identity, the chord's x-coordinate, has about 3,000 terms after expansion. Every identity checks in a few seconds.
- Trust: this is the same as for the certificate, the kernel's native evaluation of numbers. Here it computes normal forms whose coefficients are below p, with products up to about 510 bits before reduction. A wrong normalizer could not make a false identity pass, because `norm-ok` is proved, but an arithmetic bug in the evaluator could.
- Each of these planted errors is rejected by the proved build:
  - one cofactor coefficient changed;
  - a square (A + 2) passed as a nonsquare;
  - a square d in the curve's model;
  - the contract claiming the unclamped scalar.
- The bodies of `EdwId.antt` and `MontId.antt` are the output of this script (Python 3, standard library only; run it as `python3 gen_ids.py proofs`). It asserts every identity before it prints it:

```python
# Writes proofs/EdwId.antt and proofs/MontId.antt: python3 gen_ids.py <proofs dir>
import sys
P = 2**255 - 19

# Polynomials over F_p: dicts from exponent tuples to nonzero coefficients.
class Ring:
    def __init__(s, names): s.n = len(names); s.idx = {v: i for i, v in enumerate(names)}
    def var(s, v): m = [0]*s.n; m[s.idx[v]] = 1; return {tuple(m): 1}
    def const(s, c): return {tuple([0]*s.n): c % P} if c % P else {}
def add(a, b):
    r = dict(a)
    for m, c in b.items():
        v = (r.get(m, 0) + c) % P
        if v: r[m] = v
        else: r.pop(m, None)
    return r
def sub(a, b): return add(a, {m: (-c) % P for m, c in b.items()})
def mul(a, b):
    r = {}
    for m1, c1 in a.items():
        for m2, c2 in b.items():
            m = tuple(x + y for x, y in zip(m1, m2)); r[m] = (r.get(m, 0) + c1*c2) % P
    return {m: c for m, c in r.items() if c}
def tpow(R, i, k): m = [0]*R.n; m[i] = k; return {tuple(m): 1}
def eliminate(R, L, Rt, rels):
    """rels: (name, t, e, q, r) meaning t^e q = r, applied once each, in order. Returns
    factors, cofactors and the remainder D with prod q^k (L - Rt) = D + sum c (t^e q - r)."""
    one = R.const(1); D = sub(L, Rt); factors = []; cofs = {}
    for (name, t, e, q, r) in rels:
        i = R.idx[t]; parts = {}
        for m, c in D.items():
            mm = list(m); n = mm[i]; mm[i] = 0; parts.setdefault(n, {})[tuple(mm)] = c
        k = max(n // e for n in parts) if parts else 0
        if k == 0: continue
        lhs = mul(tpow(R, i, e), q); newD = {}; c = {}
        qp = [one]; rp = [one]; lp = [one]
        for _ in range(k):
            qp.append(mul(qp[-1], q)); rp.append(mul(rp[-1], r)); lp.append(mul(lp[-1], lhs))
        for n, Dn in parts.items():
            j, s = divmod(n, e); base = mul(Dn, tpow(R, i, s))
            newD = add(newD, mul(mul(base, rp[j]), qp[k - j]))
            if j > 0:
                S = {}
                for ii in range(j): S = add(S, mul(lp[ii], rp[j - 1 - ii]))
                c = add(c, mul(mul(base, qp[k - j]), S))
        cofs = {nm: mul(cc, qp[k]) for nm, cc in cofs.items()}
        cofs[name] = add(cofs.get(name, {}), c); factors.append((name, k)); D = newD
    return factors, cofs, D

# Expressions, printed as AnTT terms and as Ring.antt `Ex` values.
class X:
    def __init__(s, kind, *a): s.kind = kind; s.a = a
    def __add__(s, o): return X('add', s, lift(o))
    def __radd__(s, o): return X('add', lift(o), s)
    def __mul__(s, o): return X('mul', s, lift(o))
    def __rmul__(s, o): return X('mul', lift(o), s)
def lift(o): return o if isinstance(o, X) else K(o)
def V(n): return X('var', n)
def K(c, txt=None): return X('const', c % P, txt if txt else str(c % P))
def NEG(c): return K(P - c, '(p - %d)' % c)
def poly(e, R):
    if e.kind == 'var': return R.var(e.a[0])
    if e.kind == 'const': return R.const(e.a[0])
    f = add if e.kind == 'add' else mul
    return f(poly(e.a[0], R), poly(e.a[1], R))
def text(e):
    if e.kind == 'var': return e.a[0]
    if e.kind == 'const': return e.a[1]
    return '(%s %s %s)' % (text(e.a[0]), '+' if e.kind == 'add' else '*', text(e.a[1]))
def extext(e, idx):
    if e.kind == 'var': return '(ev %d)' % idx[e.a[0]]
    if e.kind == 'const': return '(ek %s)' % e.a[1]
    return '(%s %s %s)' % ('ea' if e.kind == 'add' else 'em', extext(e.a[0], idx), extext(e.a[1], idx))
def ptext(pl):
    terms = []
    for m, c in sorted(pl.items()):
        m = list(m)
        while m and m[-1] == 0: m.pop()
        cf = str(c) if c < P//2 else '(p - %d)' % (P - c)
        terms.append('tm %s (%s[])' % (cf, ''.join('%d ∷ ' % x for x in m)))
    return '(eP (%s[]))' % ''.join(t + ' ∷ ' for t in terms)
def body(name, vars, hyps, L, R, cofs, idx):
    hn = ['h%d' % i for i in range(len(hyps))]
    hys = '(%s[])' % ''.join('hy %s %s %s ∷ ' % (ptext(cofs.get(h[0], {})), extext(h[1], idx), extext(h[2], idx)) for h in hyps)
    holds = ''.join('(%s, ' % h for h in hn) + 'z0' + ')'*len(hn)
    return '%s %s %s =\n  check (%s[])\n    %s\n    %s\n    %s\n    %s refl\n' % (
        name, ' '.join(vars), ' '.join(hn), ''.join(v + ' ∷ ' for v in vars), extext(L, idx), extext(R, idx), hys, holds)
def hsig(hyps): return ''.join('    C p %s %s →\n' % (text(h[1]), text(h[2])) for h in hyps)

def lemma(name, vars, hyps, L, R, order, doc=''):
    """hyps: (name, hl, hr) for hl = hr. order: rules (name, t, e, q, r) with t^e q - r = hl - hr.
    Emits `name-raw`: hyps -> M L = M R, and `name`: hyps -> nonzero factors of M -> L = R."""
    Rg = Ring(vars); idx = {v: i for i, v in enumerate(vars)}; hmap = {h[0]: h for h in hyps}; rels = []
    for (hn, t, e, q, r) in order:
        assert sub(mul(tpow(Rg, idx[t], e), poly(q, Rg)), poly(r, Rg)) == sub(poly(hmap[hn][1], Rg), poly(hmap[hn][2], Rg))
        rels.append((hn, t, e, poly(q, Rg), poly(r, Rg)))
    factors, cofs, D = eliminate(Rg, poly(L, Rg), poly(R, Rg), rels)
    assert D == {}, name
    qx = {o[0]: o[3] for o in order}; fl = []
    for (hn, k) in factors:
        if not (qx[hn].kind == 'const' and qx[hn].a[0] == 1): fl += [hn]*k
    ML, MR = L, R
    for hn in reversed(fl): ML = X('mul', qx[hn], ML); MR = X('mul', qx[hn], MR)
    seentxt = []
    for hn in fl:
        if qx[hn].kind != 'const' and text(qx[hn]) not in seentxt: seentxt.append(text(qx[hn]))
    nzn = ['n%d' % i for i in range(len(seentxt))]
    raw = '%s-raw : (%s : ℕ) →\n%s    C p %s %s\n' % (name, ' '.join(vars), hsig(hyps), text(ML), text(MR))
    raw += body(name + '-raw', vars, hyps, ML, MR, cofs, idx)
    sig = 'pub %s : (%s : ℕ) →\n%s' % (name, ' '.join(vars), hsig(hyps))
    for t in seentxt: sig += '    ¬ (%s %% p ≡ 0) →\n' % t
    sig += '    C p %s %s\n' % (text(L), text(R))
    term = '%s-raw %s %s' % (name, ' '.join(vars), ' '.join('h%d' % i for i in range(len(hyps))))
    for hn in fl:
        q = qx[hn]; nz = 'omega' if q.kind == 'const' else nzn[seentxt.index(text(q))]
        term = 'cancel-l %s %s\n    (%s)' % (text(q), nz, term)
    wrap = sig + '%s %s %s %s =\n  %s\n' % (name, ' '.join(vars), ' '.join('h%d' % i for i in range(len(hyps))), ' '.join(nzn), term)
    return [('-- ' + doc + '\n' if doc else '') + raw, wrap]

def lemma_cof(name, vars, hyps, L, R, cofx, doc=''):
    """Explicit cofactors: L - R = sum c (hl - hr)."""
    Rg = Ring(vars); idx = {v: i for i, v in enumerate(vars)}; S = {}; cofs = {}
    for (hn, hl, hr) in hyps:
        if hn in cofx:
            cofs[hn] = poly(cofx[hn], Rg); S = add(S, mul(cofs[hn], sub(poly(hl, Rg), poly(hr, Rg))))
    assert sub(sub(poly(L, Rg), poly(R, Rg)), S) == {}, name
    out = ('-- ' + doc + '\n' if doc else '') + 'pub %s : (%s : ℕ) →\n%s    C p %s %s\n' % (name, ' '.join(vars), hsig(hyps), text(L), text(R))
    return out + body(name, vars, hyps, L, R, cofs, idx)

# The Edwards law a x^2 + y^2 = 1 + d x^2 y^2.
a, d = V('a'), V('d')
def curveE(x, y): return (a*(x*x) + y*y, 1 + d*((x*x)*(y*y)))
def ednx(x1, y1, x2, y2): return x1*y2 + y1*x2
def eddx(x1, y1, x2, y2): return 1 + d*((x1*x2)*(y1*y2))
def edny(x1, y1, x2, y2): return y1*y2 + NEG(1)*(a*(x1*x2))
def eddy(x1, y1, x2, y2): return 1 + NEG(1)*(d*((x1*x2)*(y1*y2)))
def crule(hn, x, y): return (hn, y.a[0], 2, 1 + NEG(1)*(d*(x*x)), 1 + NEG(1)*(a*(x*x)))
def e_assoc(coord):
    names = 'x1 y1 x2 y2 x3 y3 X12 Y12 XL YL X23 Y23 XR YR'.split()
    x1, y1, x2, y2, x3, y3, X12, Y12, XL, YL, X23, Y23, XR, YR = [V(n) for n in names]
    def defs(X, Y, xa, ya, xb, yb, nm):
        return [(nm + 'x', X*eddx(xa, ya, xb, yb), ednx(xa, ya, xb, yb)), (nm + 'y', Y*eddy(xa, ya, xb, yb), edny(xa, ya, xb, yb))]
    def rules(X, Y, xa, ya, xb, yb, nm):
        return [(nm + 'x', X.a[0], 1, eddx(xa, ya, xb, yb), ednx(xa, ya, xb, yb)), (nm + 'y', Y.a[0], 1, eddy(xa, ya, xb, yb), edny(xa, ya, xb, yb))]
    hyps = [('c1',) + curveE(x1, y1), ('c2',) + curveE(x2, y2), ('c3',) + curveE(x3, y3)]
    spec = [(X12, Y12, x1, y1, x2, y2, 'A'), (XL, YL, X12, Y12, x3, y3, 'L'), (X23, Y23, x2, y2, x3, y3, 'B'), (XR, YR, x1, y1, X23, Y23, 'R')]
    for s in spec: hyps += defs(*s)
    order = rules(*spec[1]) + rules(*spec[3]) + rules(*spec[0]) + rules(*spec[2]) + [crule('c1', x1, y1), crule('c2', x2, y2), crule('c3', x3, y3)]
    L, R = (XL, XR) if coord == 'x' else (YL, YR)
    return lemma('e-assoc-' + coord, ['a', 'd'] + names, hyps, L, R, order, 'Associativity of the Edwards sum, coordinate ' + coord + '.')
def edw():
    out = e_assoc('x') + e_assoc('y')
    names = ['a', 'd', 's', 'e', 'x1', 'y1', 'x2', 'y2']
    s, e, x1, y1, x2, y2 = [V(n) for n in names[2:]]
    hyps = [('c1',) + curveE(x1, y1), ('c2',) + curveE(x2, y2), ('sa', s*s, a), ('ee', e*e, K(1)), ('de', d*((x1*x2)*(y1*y2)), e)]
    for sg in [1, -1]:
        ss = s if sg > 0 else NEG(1)*s
        w = (x1*y1)*(ss*x2 + y2); m = d*((x1*x2)*(y1*y2))
        cof = {'c1': K(1), 'c2': NEG(1)*(d*((x1*x1)*(y1*y1))), 'sa': x1*x1 + NEG(1)*(d*((x1*x1)*((y1*y1)*(x2*x2)))),
               'ee': y1*y1 + NEG(1), 'de': NEG(1)*(e + m) + K(2*sg % P)*NEG(1)*(s*(x1*y1))}
        out.append(lemma_cof('e-complete-' + ('p' if sg > 0 else 'm'), names, hyps, (ss*x1 + e*y1)*(ss*x1 + e*y1), d*(w*w), cof,
            'Completeness: if d x1 x2 y1 y2 = e, e^2 = 1 and s^2 = a, then (%ss x1 + e y1)^2 = d (x1 y1 (%ss x2 + y2))^2.' % (('', '') if sg > 0 else ('-', '-'))))
    X_, Y_ = V('X'), V('Y')
    out.append(lemma_cof('e-on-id', ['a', 'd'], [], *curveE(K(0), K(1)), {}, '(0, 1) is on the curve.'))
    for nm, ((xa, ya), (xb, yb)) in [('l', ((K(0), K(1)), (X_, Y_))), ('r', ((X_, Y_), (K(0), K(1))))]:
        out.append(lemma_cof('e-id-%s-x' % nm, ['a', 'd', 'X', 'Y'], [], X_*eddx(xa, ya, xb, yb), ednx(xa, ya, xb, yb), {},
            '(0, 1) is the identity, coordinate x.' if nm == 'l' else ''))
        out.append(lemma_cof('e-id-%s-y' % nm, ['a', 'd', 'X', 'Y'], [], Y_*eddy(xa, ya, xb, yb), edny(xa, ya, xb, yb), {},
            '(0, 1) is the identity, coordinate y.' if nm == 'l' else ''))
    return out

# The Montgomery curve B v^2 = u^3 + A u^2 + u and the map to the Edwards curve.
A, B, c = V('A'), V('B'), V('c'); GV = ['A', 'B', 'c', 'a', 'd']
def fq(u): return u*u + A*u + 1
def xh(nm, x, u, v): return (nm, x*fq(u), B*v)
def yh(nm, y, u): return (nm, y*(u + c), u + NEG(1)*c)
def xr(nm, x, u, v): return (nm, x.a[0], 1, fq(u), B*v)
def yr(nm, y, u): return (nm, y.a[0], 1, u + c, u + NEG(1)*c)
def mh(nm, u, v): return (nm, B*(v*v), u*fq(u))
def mr(nm, u, v): return (nm, v.a[0], 2, B, u*fq(u))
HA = ('ha', B*a, A + 2*c); RA = ('ha', 'a', 1, B, A + 2*c)
HD = ('hd', B*d, A + NEG(2)*c); RD = ('hd', 'd', 1, B, A + NEG(2)*c)
HC = ('cc', c*c, K(1)); RC = ('cc', 'c', 2, K(1), K(1))
u1, v1, u2, v2, u3, v3, x1, y1, x2, y2, x3, y3, l, t, s, y, u, v = [V(n) for n in 'u1 v1 u2 v2 u3 v3 x1 y1 x2 y2 x3 y3 l t s y u v'.split()]
def target(coord, xa, ya, xb, yb):
    if coord == 'x': return x3*eddx(xa, ya, xb, yb), ednx(xa, ya, xb, yb)
    return y3*eddy(xa, ya, xb, yb), edny(xa, ya, xb, yb)
def third(coord):
    return (xh('h3', x3, u3, v3), xr('h3', x3, u3, v3)) if coord == 'x' else (yh('h3', y3, u3), yr('h3', y3, u3))
def chord(coord):
    o3, r3 = third(coord)
    hyps = [mh('m1', u1, v1), mh('m2', u2, v2), HC, HA, HD, xh('hx1', x1, u1, v1), yh('hy1', y1, u1), xh('hx2', x2, u2, v2), yh('hy2', y2, u2),
            ('tt', t + u1, u2), ('ll', l*t + v1, v2), ('uu', u3 + (A + (u1 + u2)), B*(l*l)), ('ss', s + u3, u1), ('vv', v3 + v1, l*s), o3]
    order = [r3, ('vv', 'v3', 1, K(1), l*s + NEG(1)*v1), ('ss', 's', 1, K(1), u1 + NEG(1)*u3), ('uu', 'u3', 1, K(1), B*(l*l) + NEG(1)*(A + (u1 + u2))),
             xr('hx1', x1, u1, v1), yr('hy1', y1, u1), xr('hx2', x2, u2, v2), yr('hy2', y2, u2), RA, RD,
             ('ll', 'l', 1, t, v2 + NEG(1)*v1), ('tt', 't', 1, K(1), u2 + NEG(1)*u1), RC, mr('m1', u1, v1), mr('m2', u2, v2)]
    return lemma('hom-chord-' + coord, GV + 'u1 v1 u2 v2 x1 y1 x2 y2 l t s u3 v3'.split() + [coord + '3'], hyps, *target(coord, x1, y1, x2, y2), order,
                 'phi maps the chord sum to the Edwards sum, coordinate ' + coord + '.')
def dbl(coord):
    o3, r3 = third(coord)
    hyps = [mh('m1', u1, v1), HC, HA, HD, xh('hx1', x1, u1, v1), yh('hy1', y1, u1),
            ('ll', 2*B*v1*l, 3*(u1*u1) + 2*A*u1 + 1), ('uu', B*(l*l), u3 + A + 2*u1), ('ss', s + u3, u1), ('vv', v3 + v1, l*s), o3]
    order = [r3, ('vv', 'v3', 1, K(1), l*s + NEG(1)*v1), ('ss', 's', 1, K(1), u1 + NEG(1)*u3), ('uu', 'u3', 1, NEG(1), NEG(1)*(B*(l*l)) + A + 2*u1),
             xr('hx1', x1, u1, v1), yr('hy1', y1, u1), RA, RD, ('ll', 'l', 1, 2*B*v1, 3*(u1*u1) + 2*A*u1 + 1), RC, mr('m1', u1, v1)]
    return lemma('hom-dbl-' + coord, GV + 'u1 v1 x1 y1 l s u3 v3'.split() + [coord + '3'], hyps, *target(coord, x1, y1, x1, y1), order,
                 'phi maps the tangent double to the Edwards double, coordinate ' + coord + '.')
def mont():
    out = chord('x') + chord('y') + dbl('x') + dbl('y')
    out += lemma('phi-on', GV + ['u1', 'v1', 'x1', 'y1'], [mh('m1', u1, v1), HC, HA, HD, xh('hx1', x1, u1, v1), yh('hy1', y1, u1)], *curveE(x1, y1),
                 [xr('hx1', x1, u1, v1), yr('hy1', y1, u1), RA, RD, RC, mr('m1', u1, v1)], 'phi maps a point of the Montgomery curve onto the Edwards curve.')
    for co in 'xy':
        L, R = (K(0)*eddx(x1, y1, x1, y1), ednx(x1, y1, x1, y1)) if co == 'x' else (K(1)*eddy(x1, y1, x1, y1), edny(x1, y1, x1, y1))
        out += lemma('ord2-' + co, GV + ['u1', 'v1', 'x1', 'y1'], [HC, xh('hx1', x1, u1, v1), yh('hy1', y1, u1), ('v0', v1, K(0)), ('u0', u1, K(0))], L, R,
                     [xr('hx1', x1, u1, v1), yr('hy1', y1, u1), ('v0', 'v1', 1, K(1), K(0)), ('u0', 'u1', 1, K(1), K(0)), RC], 'phi (0, 0) doubled is (0, 1), coordinate ' + co + '.')
    for co in 'xy':
        L, R = (K(0)*eddx(x1, y1, x2, y2), ednx(x1, y1, x2, y2)) if co == 'x' else (K(1)*eddy(x1, y1, x2, y2), edny(x1, y1, x2, y2))
        hyps = [mh('m1', u1, v1), HC, HA, HD, xh('hx1', x1, u1, v1), yh('hy1', y1, u1), xh('hx2', x2, u1, v2), yh('hy2', y2, u1), ('nv', v1 + v2, K(0))]
        order = [xr('hx1', x1, u1, v1), yr('hy1', y1, u1), xr('hx2', x2, u1, v2), yr('hy2', y2, u1), ('nv', 'v2', 1, K(1), NEG(1)*v1), RA, RD, RC, mr('m1', u1, v1)]
        out += lemma('opp-' + co, GV + ['u1', 'v1', 'v2', 'x1', 'y1', 'x2', 'y2'], hyps, L, R, order, 'phi of opposite points add to (0, 1), coordinate ' + co + '.')
    out.append(lemma_cof('opp-v', ['A', 'B', 'u1', 'v1', 'v2'], [mh('m1', u1, v1), mh('m2', u1, v2)], B*((v1 + NEG(1)*v2)*(v1 + v2)), B*((v1 + NEG(1)*v2)*K(0)),
                         {'m1': K(1), 'm2': NEG(1)}, 'Two points with the same u have v2 = v1 or v2 = -v1.'))
    out.append(lemma_cof('u0-of', ['A', 'B', 'u1', 'v1'], [mh('m1', u1, v1), ('v0', v1, K(0))], fq(u1)*u1, fq(u1)*K(0), {'m1': NEG(1), 'v0': B*v1},
                         'A point with v = 0 has u (u^2 + A u + 1) = 0.'))
    out.append(lemma_cof('inj-u', ['c', 'u1', 'u2', 'y'], [yh('hy1', y, u1), yh('hy2', y, u2)], (y + NEG(1))*u1, (y + NEG(1))*u2, {'hy1': K(1), 'hy2': NEG(1)},
                         'The same y gives (y - 1) u1 = (y - 1) u2.'))
    out.append(lemma_cof('fq-sq', ['A', 'u'], [('f0', fq(u), K(0))], (2*u + A)*(2*u + A), A*A + NEG(4), {'f0': K(4)}, 'u^2 + A u + 1 = 0 makes A^2 - 4 a square.'))
    g = u*u + (A + NEG(1)*c)*u + (1 + NEG(1)*(A*c) + c*c)
    out.append(lemma_cof('yden', ['A', 'B', 'c', 'u', 'v'], [mh('m1', u, v), ('z', u + c, K(0)), HC], (B*v)*(B*v), B*(A + NEG(2)*c),
                         {'m1': B, 'z': B*g, 'cc': B*(A + NEG(1)*c)}, 'u = -c on the curve makes B (A - 2 c) a square.'))
    return out

def header(doc):
    pf = 'Rattle.exo_x25519_rt.crate.proofs.'
    return doc + ('\n\nfrom Prim.Native.Nat use ℕ, ◌%◌, ◌*◌, ◌+◌, ◌-◌, ◌≤◌\nfrom PFCert use z0\nfrom PFCong use C\n'
                  'from PFRing use Hy, cancel-l, check, eP, ea, ek, em, ev, hy, tm\nfrom Rattle.exo_x25519_rt.specs.Field use p\n'
                  'from std.List use [], ◌∷◌\nfrom std.Path use refl, ◌≡◌\n').replace('PF', pf)
out = sys.argv[1]
open(out + '/EdwId.antt', 'w').write(header('''-- Polynomial identities for the Edwards addition law, generated by the script in NOTES.md
-- and checked by computation with the normalizer in proofs/Ring.antt. Each `-raw` lemma
-- is the identity times a product of denominators; the wrapper cancels them.''') + '\n' + '\n'.join(edw()))
open(out + '/MontId.antt', 'w').write(header('''-- Polynomial identities for the map from the Montgomery curve B v^2 = u^3 + A u^2 + u to
-- the Edwards curve a x^2 + y^2 = 1 + d x^2 y^2, with B a = A + 2 c, B d = A - 2 c and
-- c^2 = 1: x = B v / (u^2 + A u + 1), y = (u - c) / (u + c). Generated by the script in
-- NOTES.md and checked by computation with proofs/Ring.antt.''') + '\n' + '\n'.join(mont()))
```

Checked by running, in `src/tests.rt` and `src/differential.rt`:

- RFC 7748 section 5.2, both vectors, and the 1-step and 1,000-step iteration.
- RFC 7748 section 6.1 Diffie-Hellman, including `shared_secret`.
- The top bit of `u` is ignored, `p + 9` matches the base point, and clamping ignores the bits RFC 7748 clears or sets.
- Six small-order points are refused.
- Field round trips and inversion.
- The same inputs given to `//rust/crates/exo_x25519` produce the same outputs, including the six small-order points, non-canonical u-coordinates at and above `p`, and the 1,000-step iteration.

## Open goals

Every mathematical hypothesis is now discharged: `Inverts`, `Lifts` and `Assoc` are proved, and the contracts have no premises.

The one open goal is constant time. Rattle has no relational constant-time or noninterference judgment, so "two runs on inputs of the same length take the same time" cannot be stated. What is and is not claimed:

- Proved:
  - The functional result, the limb bounds, termination, and the absence of panics.
  - The ladder loop ends with the same counter for every input. Its invariant (the `loop-step` invariant of `x25519` in `proofs/Invariants.antt`) has `step ≤ 255`, and the measure 255 - step decreases on every pass. On exit, step = 255 for every scalar and u, and the state is `ladder_after … 255`, which is 255 ladder steps. That the loop makes exactly 255 passes also needs `step` to start at 0 and rise by 1 on each pass, which is read from the source.
  - The loop counters of `invert` (255 squarings), `cswap` (5 limbs), the field operations (5 or 8 passes) and the zero scan (32 bytes) are bounded the same way, by constants.
- Facts about the source, checked by reading and not by the prover:
  - The ladder body has no branch. The scalar bit is taken with a shift and a mask; its byte index `(254 - step) / 8` depends only on the public counter.
  - `cswap` swaps with the mask `0.wrapping_sub(swap & 1)` and xor, with no branch on `swap`.
  - The field operations are straight-line code over fixed limb counts. `invert` branches only on the bits of the public constant p - 2.
  - In `to_bytes`, `acc_bits` and `next` take the same values on every input.
  - The zero scan in `shared_secret` reads all 32 bytes through `black_box`. Its one data-dependent branch is the final `any == 0` test of the output, which decides `Ok` or `Err`.
- Not claimed:
  - That the compiled code runs in time independent of the scalar. That depends on the backend: for example, whether `u128` multiplication or a conditional move compiles to variable-time instructions.
  - Anything about caches or speculation.

## Library gaps

- No finite-field or elliptic-curve library: the congruence calculus (`Cong.antt`, `Mod.antt`), the group law and its closure are written here. `omega` combines congruences modulo the literal p linearly over monomials, so most identities are a list of products of earlier congruences (`cmul`, `cmul-l`, `cmul-r`) closed by one `omega`. It does not multiply a congruence by a term itself, and it uses every hypothesis in scope, so the arithmetic is kept in small lemmas over plain numbers.
- No ring normalizer or polynomial-identity tactic: `omega` is linear, and antt has no `ring` for congruences. `Ring.antt` is one, specialised to p, written here with a generator script. A library version would replace `Ring.antt`, and the generated files would become calls to it.
- No primality or Fermat library: antt's `solver` library has a trial-division `Prime` check (`NormNum.Prime`, to about 10^12), but crate builds do not mount `solver`, and trial division cannot reach 2^255. Lehmer's theorem, pigeonhole and the certificate check are written here, over the native `^`, `∣` and `gcd` lemmas of `native.Nat` and `native.Gcd`. exo_ecdsa_rt proves its P-256 and P-384 primes the same way inside its own crate (`proofs/Fermat.antt`, `proofs/Pocklington.antt`, Pocklington certificates); an rt crate cannot import another crate's proofs, so the two stay separate until a shared number-theory library exists.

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

`Cong`, `Mod`: congruence modulo p, residues, `Inverts`. `PH`, `Pratt`, `Cert`, `Primes`, `Fermat`: pigeonhole, Lehmer's theorem, the certificate check, the certificate for p, then `inverts` and `lifts`. `Poly`, `Form`: identities and the curve equation. `Dbl`, `DblU`, `Close`, `Ord2`, `DblRep`: doubling. `Add`, `AddU`, `Chord`, `ChordU`, `ChordId`, `ChordEq`, `AddSq`, `ChordOn`, `Diff`, `AddRep`: differential addition and the chord. `Group`: the group law. `Ring`: the polynomial normalizer and `cancel-l`. `Euler`: nonsquares. `EdwId`, `MontId`: generated identities. `Edwards`: completeness and associativity of the Edwards law. `Phi`: the map to Edwards, `Assoc` for the curve and the twist. `Scalar`: the ladder invariant and the theorem. `Lib`, `Lemmas`, `Invariants`: the code's contracts.

Where to split: the code is about 830 lines, but the hand-written proofs are about 8,400 lines, plus 0.76 MB of generated identities (`EdwId`, `MontId`), and they are reproved after any edit. Three pieces do not depend on the code and are the clean ones to move out. All three sit on the congruence calculus `Cong` (with `Mod` for residues):
- the number theory: `PH`, `Pratt` and `Cert`, which do not mention p, with `Primes` and `Fermat` for p. It belongs in a shared library once Rattle has a home for one; other crates (P-256 in exo_ecdsa) need the same Pratt check;
- the normalizer `Ring`, which uses p as its modulus and `fermat-p` for `cancel-l`;
- the curve and group-law theory: `specs/Curve.antt`, and the proofs `Poly` through `Group`, then `Euler`, `EdwId`, `Edwards`, `MontId` and `Phi`. `Euler`, `EdwId`, `MontId` and `Phi` use the number theory (`Cert`, `Pratt`, `Fermat`). `EdwId`, `Edwards`, `MontId` and `Phi` also use the normalizer `Ring`.

The pieces also use `p_pos` and `residue_lt` from `Lemmas.antt`, which would have to move with them.

## Public API

```
pub const X25519_LEN: usize = 32;
pub const BASE_POINT: [u8; 32];
pub fn x25519(scalar: &[u8; 32], u: &[u8; 32]) -> [u8; 32];
pub fn public_key(scalar: &[u8; 32]) -> [u8; 32];
pub fn shared_secret(scalar: &[u8; 32], peer: &[u8; 32]) -> Result<[u8; 32], LowOrderPoint>;
```
