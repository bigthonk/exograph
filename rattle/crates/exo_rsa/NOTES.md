# exo_rsa_rt

RSA signature verification (RFC 8017), RSASSA-PKCS1-v1_5 and RSASSA-PSS with SHA-256,
SHA-384 and SHA-512, in plain Rattle (issue #10). The native twin of
`rust/crates/exo_rsa`: the same public API (but for `Debug` on `PublicKey`, below), the
same accepted inputs, and differential tests that link both.

Bazel: `//rattle/crates/exo_rsa:exo_rsa_rt` (crate `exo_rsa_rt`), tests
`//rattle/crates/exo_rsa:exo_rsa_rt_test`. Dependencies are the proved native crates
`//rattle/crates/exo_bignum:exo_bignum_rt` (RSAVP1), `//rattle/crates/exo_hash:exo_hash_rt` and
`//rattle/crates/exo_sha512:exo_sha512_rt` (the hashes); the tests also link the twin,
`//crates/exo_rsa`.

The first version (PR #26) used the Rust-dialect `//crates/exo_bignum`, `exo_hash`
and `exo_sha512`, which are unconfined, so `verify_*`, `PublicKey::new` and `Hash::digest`
were `#[unconfined]` with no functional contract. This follow-up moves to the native
crates, and every function is now `#[total]` with a contract over their specs.

## Layout

- `src/emsa.rt`: the padding logic of both schemes, on bytes alone. Every function is
  `#[total]` with a contract that says exactly when it accepts.
- `src/lib.rt`: the public API and what calls the other crates: `Hash::digest`,
  `PublicKey::{new, bits, open}`, MGF1, `pss_opened`, `verify_pkcs1v15`, `verify_pss`.
  `PublicKey` carries the ghost invariant `specs.KeyOk`.
- `specs/Lib.antt`: the definitions the contracts use, written after the RFC's steps: the
  EMSA checks, and (new) the hashes as FIPS 180-4 (`hash_of`, from exo_hash_rt's and
  exo_sha512_rt's `*_fips` specs), MGF1 (`mgf1`), keys (`Key`, `KeyOk`, `Acceptable`,
  `IsKeyOf`), RSAVP1 (`rsavp1`, over exo_bignum_rt's `Mod`), and the two verification
  operations (`Pkcs1Verifies`, `EmsaPssVerifies`, `PssVerifies`).
- `proofs/Invariants.antt`: loop invariants and measures. `proofs/Spec.antt` and
  `proofs/Rfc.antt`: lemmas on the specs that cite no goal (`Rfc.antt`: I2OSP's bytes,
  `get_or` through `drop` and `take`, the salt's uniqueness, the stripped exponent's value,
  bit-length bounds, and `pss-iff`, the bridge between EM = I2OSP(m, emLen) and the k-byte
  opened value). `proofs/Lib.antt` (EMSA) and `proofs/Verify.antt` (lib.rt): the answers
  to the goals that the default tactic (`auto`) leaves.
- `src/tests.rt` (`#![dialect(Rust)]`) and `src/tests/vectors.rt`: the twin's 8 tests,
  ported, and 11 more (below). The vectors are the twin's file, copied byte for byte.

## Proved

**Every function of the crate is `#[total]`**: no panic, no overflow, no index out of
bounds, it ends, and it does no IO, on every input. Nothing is `#[unconfined]` but tests
that call the twin, and nothing is trusted, assumed or `proved = False`.

### Verification equals RFC 8017

In terms of `specs/Lib.antt`, where `key.now` is (M, e): M the modulus as exo_bignum_rt's
contracts see it (`Mod`: value, limbs, bits) and e the exponent's bytes, and
`rsavp1 key s = s ^ of_big_endian e % M.value` over ℕ:

| Function | Contract |
|---|---|
| `verify_pkcs1v15(key, hash, m, s)` | `result ≡ Ok tt ↔ Pkcs1Verifies key hash m s`, and every `Err` is `BadSignature`. `Pkcs1Verifies` is RSASSA-PKCS1-V1_5-VERIFY (section 8.2.2) answering "valid signature": S is k = ⌈modBits / 8⌉ octets and s = OS2IP(S) < n (steps 1, 2a, 2b), m = RSAVP1(s) fits in k octets and EM = I2OSP(m, k) (step 2c), and EM is EMSA-PKCS1-v1_5-ENCODE(M, k) (steps 3, 4): M within the hash's input limit (`HashInputOk`: below 2^61 octets for SHA-256) and EM = 00 01 PS 00 T with T = DigestInfo ‖ Hash(M). |
| `verify_pss(key, hash, m, s)` | `result ≡ Ok tt ↔ PssVerifies key hash m s`, and every `Err` is `BadSignature`. `PssVerifies` is RSASSA-PSS-VERIFY (section 8.1.2) with sLen = hLen and MGF1 over the same hash: S in range (steps 1, 2a, 2b), m = RSAVP1(s) fits in emLen = ⌈(modBits - 1) / 8⌉ octets and EM = I2OSP(m, emLen) (step 2c), and `EmsaPssVerifies`, EMSA-PSS-VERIFY(M, EM, modBits - 1) (section 9.1.2), step by step: M within the hash's input limit, emLen ≥ 2 hLen + 2, EM ends in 0xBC, maskedDB = EM's leftmost emLen - hLen - 1 octets and H the next hLen, maskedDB's leftmost 8 emLen - emBits bits zero, DB = maskedDB ⊕ MGF1(H, emLen - hLen - 1) with those bits cleared is PS ‖ 0x01 ‖ salt (PS zeros, salt hLen octets), and H = Hash(0x00⁸ ‖ Hash(M) ‖ salt). |
| `PublicKey::new(n, e)` | `Ok key` → `IsKeyOf (of_big_endian n) e key`: the numbers are `Acceptable` (n odd, at least 3, 2^2047 ≤ n < 2^8192, i.e. 2048 to 8192 bits; e without leading zeros odd, at least 3, and below n), key's modulus is n and its exponent `strip_zeros e`, and the key meets `KeyOk`. `Err x` → `x ≡ BadKey` and the numbers are not `Acceptable`. So it accepts exactly the acceptable keys. |
| `PublicKey` (invariant) | `KeyOk M e`: `IsValid M.value`, `IsBitLength M.value M.bits`, 2048 ≤ bits ≤ 8192, `ExponentShape e`, `of_big_endian e < M.value`. |
| `PublicKey::bits` | `≡ M.bits`. |
| `open(signature)` (private) | `Ok em` → `Opens`: S is in range and `em ≡ big_endian k (rsavp1 key s)`; `Err x` → `x ≡ BadSignature` and S is not in range. |
| `Hash::takes(m)` (private) | `true ↔ HashInputOk hash m`. |
| `Hash::digest(parts)` | `≡ hash_of hash (concat parts)`, with `hash_of` SHA-256, SHA-384 or SHA-512 as FIPS 180-4 writes them (exo_hash_rt's `sha256_fips`, exo_sha512_rt's `sha384_fips` and `sha512_fips`). |
| `mgf1(hash, seed, len)` (private) | for len < 2^31: `≡ mgf1 hash seed len`, the leading len octets of Hash(seed ‖ I2OSP(0, 4)) ‖ Hash(seed ‖ I2OSP(1, 4)) ‖ ... over ⌈len / hLen⌉ counters (appendix B.2.1). |
| `pss_opened(hash, m, opened, bits)` (private) | for bits ≤ 8192: `result ≡ true ↔ PssOpened`: some `start` with `PssFramed opened bits hLen start` and `EmsaPssVerifies` on `drop start opened`. `pss-iff` in `proofs/Rfc.antt` proves that, on opened = I2OSP(m, k), this is the same as "m < 2^(8 emLen) and `EmsaPssVerifies` on I2OSP(m, emLen)". |

RSAVP1 is exo_bignum_rt's `elem`, `pow` and `to_be_bytes`, whose contracts state
s^e mod n over ℕ (`plain`), so the RFC's integer arithmetic is the spec here and not a
model of it.

### The encoding checks

Every function in `emsa.rt` is `#[total]`: no panic, no overflow, no index out of bounds,
it ends, and it does no IO, on every input (any lengths, any `mod_bits`, any `h_len`).
Their `ensures`, in terms of `specs/Lib.antt`:

| Function | Contract |
|---|---|
| `pkcs1v15_encoded(em, prefix, digest)` | `true` ↔ `Pkcs1Encoded em prefix digest`: emLen ≥ tLen + 11 and `em ≡ [0, 1] ++ replicate (emLen - tLen - 3) 255 ++ (0 ∷ prefix ++ digest)` (EMSA-PKCS1-v1_5, section 9.2, and step 4 of 8.2.2). Both directions, so the check accepts exactly the one valid block and nothing else: no parsing, no room for the padding-parsing forgeries of lenient verifiers. |
| `digest_info_prefix(hash)` | `≡ digest_info hash`, the DER headers of section 9.2, note 1. |
| `Hash::output_len` | `≡ hash_len hash` (32, 48, 64). |
| `pss_split(opened, mod_bits, h_len)` | `Some start` → `PssFramed`; `None` → no start is framed. `PssFramed` is steps 3, 4 and 6 of EMSA-PSS-VERIFY (section 9.1.2) on I2OSP(m, emLen): the opened value is k = ⌈modBits / 8⌉ bytes; emLen = ⌈(modBits - 1) / 8⌉, EM starts at 0, or at 1 when the opened value is a byte longer (modBits ≡ 1 mod 8) and that byte is 0; emLen ≥ hLen + sLen + 2 with sLen = hLen; EM ends in 0xBC; maskedDB's leftmost 8 emLen - emBits bits are zero. |
| `pss_salt(masked_db, mask, mod_bits, s_len)` | `Some salt` → `PssSalted (pss_db mod_bits masked_db mask) s_len salt`; `None` → no salt is. `pss_db` is steps 8 and 9 (DB = maskedDB ⊕ mask with the leftmost bits cleared), `PssSalted` steps 10 and 11 (DB = zeros ‖ 0x01 ‖ salt, the salt `s_len` bytes long). |
| `bytes_equal(a, b)` | `true` ↔ `a ≡ b` (step 14, H = H'). |
| `pss_em_len`, `pss_unused_bits` | `≡ pss_em_len mod_bits`, `≡ pss_unused mod_bits` (and `< 8`). |
| `strip_leading_zeros(e)` | `≡ strip_zeros e`. |
| `exponent_shape(e)` | `true` ↔ `ExponentShape e`: not empty, no leading zero byte, last byte odd, and not the single byte 1 or below, so an odd number of at least 3. |

The tests are proved too (memory safety, as every Rattle test is), and every index and
slice in `lib.rt` is proved in bounds from these contracts: for example `pss_opened` slices
maskedDB and H out of the opened value using only what `pss_split` promises.

**Non-vacuity.** Twelve planted bugs in the new code were each refused by
`exo_rsa_rt.dev`, on a fact that no longer holds: SHA-256's input limit at 2^60 octets
(`Hash::takes` refused); MGF1's counter starting at 1, or fixed
at 0; M' with seven zero bytes; H a byte short; maskedDB a byte late; MGF1 cut to an even
length; PKCS #1 v1.5 always with the SHA-256 DigestInfo; SHA-384 computed as SHA-256; `open`
allowing a short signature; `PublicKey::new` allowing 1024-bit moduli (`MIN_BITS = 1024`,
answers renamed to fit: `omega` refuses 2048 ≤ bits); and `new` checking `e[1..]` below n
instead of e (`omega` finds e = n = 3). Each was run with the answers otherwise unchanged,
and the tree restored after.

From the first version, thirteen planted bugs in `emsa.rt` (unchanged here) were each
refused by `exo_rsa_rt.dev`: 0xFE
padding, seven bytes of padding allowed, `bytes_equal` skipping the last byte, no 0xBC
check, no top-bit check, no check of the leading zero byte, no check that the opened value
is k bytes, no PS zero check, 0x02 for 0x01, no top-bit clearing in DB, exponent 1
allowed, an exponent with a leading zero byte allowed, and stripping a leading 0x01. Six
fail on a goal that the tactic can't close; seven on an answer that no longer fits, where
the property is a named part of the spec (`PssFramed`, `PssSalted`, `ExponentShape`,
`strip_zeros`).

## Open goals and what is not claimed

No goal is open, and nothing is `proved = False`, `unproved`, `#[unconfined]` (outside the
tests that call the twin) or an axiom. What the contracts rest on, and leave out:

1. **The other crates' specs.** "Equals RFC 8017" is over exo_bignum_rt's `Modulus` view
   (`Mod`, `plain`), exo_hash_rt's `sha256_fips` and exo_sha512_rt's `sha384_fips` and
   `sha512_fips`. Those crates prove their code against those specs; this crate trusts only
   that the specs are FIPS 180-4 and modular arithmetic, which their NOTES argue.
2. **The RFC transcription.** `Pkcs1Verifies`, `EmsaPssVerifies`, `PssVerifies` and `mgf1`
   are this crate's reading of RFC 8017's steps (each step is cited in `specs/Lib.antt`).
   The hash input limit ("message too long") is checked and in the spec (`HashInputOk`),
   though no message near 2^61 octets can be given; the twin has no such check, which is
   the one difference in behaviour, on inputs that cannot exist. The RFC's error branches
   that cannot happen here are folded in: "mask too long" (maskLen > 2^32 hLen; `mgf1` requires len < 2^31, and
   `pss_opened` passes at most 1024), and "RSA modulus too short" (folded into
   `Pkcs1Encoded`'s emLen ≥ tLen + 11, which a 2048-bit key always meets).
3. **The scheme parameters are fixed**, as in the twin: PSS only with sLen = hLen and MGF1
   over the message hash; PKCS #1 v1.5 only with the three DigestInfo headers.
4. **Not constant-time**, as in the twin and exo_bignum_rt: verification handles no secret.

## Library and language gaps met

- **Confined code can't call a Rust-dialect crate.** This decided the first version's
  shape (everything around RSAVP1 and the hashes `#[unconfined]`); depending on the native
  crates lifts it.
- **Another crate's `proofs/` can't be imported**, only its `specs/`, so list lemmas that
  sibling crates proved (I2OSP lengths, `drop` of `big_endian`) are proved again in
  `proofs/Rfc.antt`.
- **No inline type ascription** in AnTT (`(omega : P)` is a parse error): every typed
  fact is a `let`.
- An `unfoldable` spec (`mgf1_blocks`) needs the line `unfolding mgf1_blocks` under each
  answer that computes it, even for `refl`-shaped steps.
- **`PublicKey` is not `Debug`**, unlike the twin's. In the first version `Modulus`'s
  derived `Debug` was unconfined; nothing formats a key, so the derive stays dropped.
- **No library lemma for an index into `drop`** past 0 (`at_drop` has only index 0), so
  `proofs/Spec.antt` proves `at-drop`. Also proved there: list equality from equal
  lengths and agreement below them (`lists-agree`, over `same_elements`), and the
  push-loop step `pushed-at`, used by both copying loops.
- **`gen` is a reserved word** in plain Rattle, also inside a `#![dialect(Rust)]` `.rt`
  file, so a test variable named `gen` fails to parse.
- In plain Rattle a nested `if`/`else` chain that returns a value gives one fact with
  nested branches; early `return`s give each case its own goal with flat facts, which the
  default tactic closes more often. `pkcs1_byte`, `db_byte` and `exponent_shape` are
  written that way.

## Tests

`bazel test //rattle/crates/exo_rsa:exo_rsa_rt_test` runs 19 tests. The test module is
`#![dialect(Rust)]` (so its indices are checked at run time, not proved) and every test
or helper that calls the twin is `#[unconfined]`.

- The twin's 8 tests, ported: the 24 OpenSSL signatures (2048, 2049, 3072, 4096 bits;
  three hashes; both schemes) verify, and each is refused under the other scheme, another
  hash, another message, flipped bits, cut, lengthened and empty; a signature not below n;
  PSS salts of 0 and 20 bytes; SHA-1; exponent 3; bad keys; the DigestInfo prefixes.
- **Differential**: `mgf1_matches_the_twin_hash` (new) checks the native MGF1 against
  MGF1 built by hand from the twin's `Hash::digest`, for the three hashes, seeds of 0 to
  64 bytes and lengths 0 to 1023 around the block boundaries. Every verification in those tests runs in both crates (`both`), and
  the results must be equal (Ok, BadKey or BadSignature). Also: the digests and lengths
  against `exo_rsa::Hash` over 27 inputs, also with the same three parts, with empty parts
  and with no parts on both sides; keys from 17 exponents and 11 moduli against
  `exo_rsa::PublicKey::new`; 240 random signatures (5 lengths around k, both schemes,
  three hashes, four key sizes, over the vector's message and the empty message); each
  valid signature over the empty message; the constants.
- The total checks on blocks built in the test: every byte of a PKCS #1 block matters,
  seven bytes of padding are refused; PSS framing at 2048 and 2049 bits, emLen bounds and
  the leading zero byte; DB with the top bit cleared at 2048 bits and not at 2049; the
  exponent rules.

## Numbers

| | Lines |
|---|---|
| Code (`lib.rt`, `emsa.rt`) | 589 |
| Specs (`specs/Lib.antt`) | 240 |
| Proofs (`proofs/*.antt`) | 1100 |
| Tests (`tests.rt`, without the copied vectors) | 579 |

With Rattle's std and the three dependencies in the shared disk cache, the proved build
of the crate takes about 9 s, the proved test build and run about 25 s (the tests run in
under a second), and `exo_rsa_rt.dev` about 7 s. The follow-up took about ten `.dev` runs.

## Commands

From `rattle/`:

```
bazel build //rattle/crates/exo_rsa:exo_rsa_rt
bazel test //rattle/crates/exo_rsa:exo_rsa_rt_test
bazel run //rattle/crates/exo_rsa:exo_rsa_rt.dev
```
