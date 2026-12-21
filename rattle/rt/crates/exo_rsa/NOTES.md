# exo_rsa_rt

RSA signature verification (RFC 8017), RSASSA-PKCS1-v1_5 and RSASSA-PSS with SHA-256,
SHA-384 and SHA-512, in plain Rattle (issue #10). The native twin of
`rust/crates/exo_rsa`: the same public API (but for `Debug` on `PublicKey`, below), the
same accepted inputs, and differential tests that link both.

Bazel: `//rt/crates/exo_rsa:exo_rsa_rt` (crate `exo_rsa_rt`), tests
`//rt/crates/exo_rsa:exo_rsa_rt_test`. Dependencies are the Rust-dialect crates
`//rust/crates/exo_bignum` (RSAVP1), `//rust/crates/exo_hash` and
`//rust/crates/exo_sha512` (the hashes); the tests also link `//rust/crates/exo_rsa`.

## Layout

- `src/emsa.rt`: the padding logic of both schemes, on bytes alone. Every function is
  `#[total]` with a contract that says exactly when it accepts.
- `src/lib.rt`: the public API. `PublicKey::new`, `PublicKey::bits`, `Hash::digest`,
  MGF1, `verify_pkcs1v15` and `verify_pss` call `exo_bignum` and the hashes, and are
  `#[unconfined]` (see "Open goals").
- `specs/Lib.antt`: the definitions the contracts use, written after the RFC's steps.
- `proofs/Invariants.antt`: loop invariants and measures. `proofs/Spec.antt`: lemmas on
  the specs that cite no goal. `proofs/Lib.antt`: the answers to the goals that the default
  tactic (`auto`) leaves.
- `src/tests.rt` (`#![dialect(Rust)]`) and `src/tests/vectors.rt`: the twin's 8 tests,
  ported, and 10 more (below). The vectors are the twin's file, copied byte for byte.

## Proved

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
| `mgf1` (`#[unconfined]`) | `length result ≡ len`, if it returns. |

The tests are proved too (memory safety, as every Rattle test is), and every index and
slice in the `#[unconfined]` wrappers is proved in bounds from these contracts: for
example `verify_pss` slices maskedDB and H out of the opened value using only what
`pss_split` promises.

**Non-vacuity.** Thirteen planted bugs were each refused by `exo_rsa_rt.dev`: 0xFE
padding, seven bytes of padding allowed, `bytes_equal` skipping the last byte, no 0xBC
check, no top-bit check, no check of the leading zero byte, no check that the opened value
is k bytes, no PS zero check, 0x02 for 0x01, no top-bit clearing in DB, exponent 1
allowed, an exponent with a leading zero byte allowed, and stripping a leading 0x01. Six
fail on a goal that the tactic can't close; seven on an answer that no longer fits, where
the property is a named part of the spec (`PssFramed`, `PssSalted`, `ExponentShape`,
`strip_zeros`).

## Open goals and why

No goal is open, and nothing is `proved = False`, `unproved` or an axiom. What is not
claimed:

1. **`verify_pkcs1v15`, `verify_pss`, `PublicKey::new` and `Hash::digest` are not
   `#[total]`, and have no functional contract.** They call `exo_bignum`, `exo_hash` and
   `exo_sha512`, whose roots are `.rs` files. Rattle makes such a crate *unconfined*
   (`docs/REFERENCE.md`, "Contracts": "any function there with no clause about IO is
   unconfined ... so confined code can't call those functions"), and a `.rs` file can't
   carry `#[total]` or an `ensures` (`tests/dialect/README.md`). So every caller of them
   must be `#[unconfined]`, and none can be total. The task said to use
   `//rust/crates/exo_bignum`, and another stream's rt crate may not be used, so this
   crate proves totality and padding-correctness for EMSA, the part that is all of the
   padding logic, and keeps RSAVP1 and the hashes trusted.
2. **The composition is tested, not proved.** That `verify_pss` passes MGF1(H) as the
   mask and compares Hash(0⁸ ‖ mHash ‖ salt) with H, and that `verify_pkcs1v15` passes
   the DigestInfo header and the message's digest, is plain code read against the twin,
   and checked by the differential tests. A contract on `verify_*` could only speak of
   values that come out of the unspecified Rust-dialect functions.
3. To lift (1) and (2): give `exo_bignum`, `exo_hash` and `exo_sha512` plain `.rt` roots
   (REFERENCE.md: `mod all; pub use all::*;` with `#![dialect(Rust)]` in `all`), which
   makes them confined but still not total; or depend on the native `exo_bignum_rt`,
   `exo_hash_rt` and `exo_sha512_rt` once they are merged with `#[total]` contracts, and
   state `verify_*`'s contract over their specs. Either is a change outside this folder.

## Library and language gaps met

- **Confined code can't call a Rust-dialect crate** (above). This is the gap that decides
  the shape of the crate.
- **`PublicKey` is not `Debug`.** `Modulus`'s derived `Debug` is unconfined, so deriving
  `Debug` on a struct holding one needs `#[unconfined]` on the derive, which
  `#[derive(Clone, Debug, Drop)] #[unconfined]` did not give ("the function around this
  uses `exo_bignum::impl-crate-fmt-Debug-for-Modulus::fmt`, which may do any IO"). Nothing
  formats a key, so it was dropped.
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

`bazel test //rt/crates/exo_rsa:exo_rsa_rt_test` runs 18 tests. The test module is
`#![dialect(Rust)]` (so its indices are checked at run time, not proved) and every test
that reaches a Rust-dialect crate is `#[unconfined]`.

- The twin's 8 tests, ported: the 24 OpenSSL signatures (2048, 2049, 3072, 4096 bits;
  three hashes; both schemes) verify, and each is refused under the other scheme, another
  hash, another message, flipped bits, cut, lengthened and empty; a signature not below n;
  PSS salts of 0 and 20 bytes; SHA-1; exponent 3; bad keys; the DigestInfo prefixes.
- **Differential**: every verification in those tests runs in both crates (`both`), and
  the results must be equal (Ok, BadKey or BadSignature). Also: the digests and lengths
  against `exo_rsa::Hash` over 27 inputs; keys from 17 exponents and 11 moduli against
  `exo_rsa::PublicKey::new`; 120 random signatures (5 lengths around k, both schemes,
  three hashes, four key sizes); the constants.
- The total checks on blocks built in the test: every byte of a PKCS #1 block matters,
  seven bytes of padding are refused; PSS framing at 2048 and 2049 bits, emLen bounds and
  the leading zero byte; DB with the top bit cleared at 2048 bits and not at 2049; the
  exponent rules.

## Numbers

| | Lines |
|---|---|
| Code (`lib.rt`, `emsa.rt`) | 512 |
| Specs (`specs/Lib.antt`) | 110 |
| Proofs (`proofs/*.antt`) | 591 |
| Tests (`tests.rt`, without the copied vectors) | 542 |

The proved build of the crate and its tests takes about 20 s once Rattle's std is cached
(`exo_rsa_rt.dev` about 16 s), and the tests run in under a second. The proofs took about
a dozen `.dev` runs.

## Commands

From `rattle/`:

```
bazel build //rt/crates/exo_rsa:exo_rsa_rt
bazel test //rt/crates/exo_rsa:exo_rsa_rt_test
bazel run //rt/crates/exo_rsa:exo_rsa_rt.dev
```
