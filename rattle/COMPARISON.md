# Rust, Rattle's Rust dialect, and native Rattle, side by side

Exograph exists in three versions, and this file compares them for a reader who knows Rust
and wants to see what [Rattle](https://github.com/anthropics/rattle) changes:

1. **The original Rust**, at the repository root (`src/`). Cargo builds it anywhere. Tests
   carry its correctness.
2. **The Rattle-dialect rewrite**, `rattle/rust/crates/` (issue #10's "pure Rust rewrite").
   The files are plain `.rs`, std only. Cargo builds them, and so does Rattle through Bazel,
   which proves them free of undefined behaviour. In this dialect, overflow and bad indices
   panic as they do in Rust, and no contract can be written.
3. **The native rewrite**, `rattle/rt/crates/` (issue #10, phases 2 and 3). The files are
   `.rt` in plain Rattle, with contracts, AnTT specs (`specs/*.antt`) and proofs
   (`proofs/*.antt`). Only Rattle builds them, and each one is checked against its dialect
   twin by differential tests.

Two modules are shown in all three versions: `exo_hash` (hex, SHA-256) and `exo_graph`
(the compressed sparse rows and the codec). After them come the topics issue #10 asks
about, the sizes and build times, a table of every native crate with its open goals, and
the bugs and weak spots that the work exposed.

Paths are from the repository root. Line numbers are for the commit that last changed this
file.

## The three at a glance

| | Root Rust | Rattle dialect (`rattle/rust/`) | Native Rattle (`rattle/rt/`) |
|---|---|---|---|
| Files | `.rs` | `.rs` (or `.rt` with `#![dialect(Rust)]`) | `.rt`, plus `specs/*.antt` and `proofs/*.antt` |
| Dependencies | crates.io (`sha2`, `rusqlite`, `tree-sitter`, ...) | std only (`rattle/CONVENTIONS.md`) | Rattle's std and the other native crates; the dialect twins only in tests |
| Overflow, `a[i]`, `/`, `as` | overflow, a bad index and a zero divisor panic, in release too (`overflow-checks = true`); `as` truncates | the same (Rattle aborts on panic) | a proof obligation for each; nothing is checked at run time |
| Contracts | none | none possible | `requires`, `ensures`, `#[total]`, ghost fields, `impl Model` |
| What is guaranteed | the tests pass | the tests pass, and no undefined behaviour (proved) | the tests pass, no undefined behaviour, no panic or endless loop where `#[total]`, and the functional contracts |
| What stays trusted | rustc, the crates, the tests | Rattle's compiler, AnTT, the library's contracts, the tests | the same, plus the specs: a proof shows that the code meets the spec, not that the spec is right |
| Build | `cargo` anywhere | `cargo` anywhere; Bazel and Rattle on x86-64 Linux with AVX2 | Bazel and Rattle on x86-64 Linux with AVX2 only |

## `exo_hash`: hex

### 1. Root Rust: `src/util.rs:16-49`

```rust
const HEX: &[u8; 16] = b"0123456789abcdef";

pub fn hex_encode(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        out.push(HEX[(b >> 4) as usize] as char);
        out.push(HEX[(b & 0x0f) as usize] as char);
    }
    out
}

pub fn hex_decode(hex: &str) -> Option<Vec<u8>> {
    let h = hex.as_bytes();
    let (pairs, rest) = h.as_chunks::<2>();
    if !rest.is_empty() {
        return None;
    }
    let mut out = Vec::with_capacity(pairs.len());
    for [high, low] in pairs {
        out.push((hex_val(*high)? << 4) | hex_val(*low)?);
    }
    Some(out)
}
```

### 2. Rattle dialect: `rattle/rust/crates/exo_hash/src/hex.rs:6-41`

```rust
pub fn hex_encode(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len().saturating_mul(2));
    for b in bytes {
        out.push(HEX[(*b >> 4) as usize] as char);
        out.push(HEX[(*b & 0x0f) as usize] as char);
    }
    out
}

pub fn hex_decode(hex: &str) -> Option<Vec<u8>> {
    let h = hex.as_bytes();
    if h.len() & 1 != 0 {
        return None;
    }
    let mut out = Vec::with_capacity(h.len() / 2);
    let mut i = 0;
    while i < h.len() / 2 {
        let high = hex_val(h[i * 2])?;
        let low = hex_val(h[i * 2 + 1])?;
        out.push((high << 4) | low);
        i += 1;
    }
    Some(out)
}
```

### 3. Native Rattle: `rattle/rt/crates/exo_hash/src/hex.rt:3-66`

```rust
#[total]
fn digit(n: u8) -> u8
    requires { n < 16 }
    ensures { result ≡ specs.digit n }
{
    if n < 10 { n + 48 } else { n + 87 }
}

#[total]
pub fn hex_encode(bytes: &[u8]) -> String
    ensures { result ≡ specs.hex bytes.now }
    ensures round_trip { specs.unhex result ≡ Some bytes.now }
{
    let mut out = String::with_capacity(bytes.len().saturating_mul(2));
    for &b in bytes {
        out.push(digit(b / 16) as char);
        out.push(digit(b % 16) as char);
    }
    out
}

#[total]
pub fn hex_decode(hex: &str) -> Option<Vec<u8>>
    ensures { result ≡ specs.unhex hex.now }
    ensures round_trip { (bytes : List ℕ) → result ≡ Some bytes → specs.hex bytes ≡ hex.now }
{
    // the same loop as the dialect's, with `match` for `?` and `h[2 * i]` proved in bounds
}
```

The spec it is proved against, `rattle/rt/crates/exo_hash/specs/Hex.antt:15-35`:

```
abbrev pub hex : List ℕ → List ℕ
hex [] = []
hex (b ∷ rest) = digit (b / 16) ∷ digit (b % 16) ∷ hex rest

abbrev pub unhex : List ℕ → Option (List ℕ)
unhex [] = Some []
unhex (_ ∷ []) = None
unhex (high ∷ low ∷ rest) = cons_byte (val high) (val low) (unhex rest)
```

The decoding loop's invariant, `rattle/rt/crates/exo_hash/proofs/Invariants.antt:30-37`:
the bytes decoded so far, followed by `unhex` of the rest of the text, are `unhex` of the
whole text, and the measure is `length h / 2 - i`. The round trip in both directions is
proved by induction in `rattle/rt/crates/exo_hash/proofs/Hex.antt:33-53`
(`unhex-hex`, `hex-unhex`).

### What changed between the three

- **Indexing.** The root and the dialect index a 16-byte table with a run-time bounds
  check (`src/util.rs:22`, `hex.rs:9`). Native code has no such check, so `HEX[...]`
  would be a proof obligation. The port computes the digit instead: `digit` with
  `requires { n < 16 }` (`hex.rt:5-10`). The callers' `b / 16` and `b % 16` discharge
  that `requires`.
- **Overflow.** The root writes `bytes.len() * 2`, which cannot overflow, since a slice holds
  at most `isize::MAX` bytes; the code does not say so. The dialect and the port write `saturating_mul(2)`. In the port, `n + 48` and `high * 16 + low`
  are proved to fit in a `u8`.
- **Iteration.** The root uses `as_chunks::<2>()` (`src/util.rs:32`), which the dialect
  avoids because Rattle's library is checked API by API (`rattle/CONVENTIONS.md`, "Check
  each std API you use exists in Rattle"). The dialect indexes `h[i * 2]` and
  `h[i * 2 + 1]` (`hex.rs:34-35`); the port indexes `h[2 * i]` and `h[2 * i + 1]`
  (`hex.rt:54-58`). In the dialect each index is checked at run time. In the port, each
  is proved in bounds from the loop's condition `i < length h / 2`.
- **A contract covers what tests sample.** The root tests `hex_round_trip`
  (`src/util.rs:1079`), and the dialect adds `every_byte_round_trips` (`hex.rs:79`,
  `hex.rs:98`). The port keeps those tests and states both directions as contracts, so they hold for
  every input: `hex-unhex` also says that only canonical lowercase text decodes.

## `exo_hash`: SHA-256

### 1. Root Rust: `src/util.rs:475-479`

```rust
pub fn sha256(bytes: &[u8]) -> [u8; 32] {
    let mut out = [0u8; 32];
    out.copy_from_slice(&Sha256::digest(bytes));
    out
}
```

The root has no SHA-256 of its own. It calls the `sha2` crate (`Cargo.toml:127`), which is
trusted, and is tested only through the digests it produces.

### 2. Rattle dialect: `rattle/rust/crates/exo_hash/src/sha256.rs:61-107`

```rust
pub fn finalize(mut self) -> [u8; SHA256_LEN] {
    let bits = self.total.wrapping_mul(8);
    self.push_byte(0x80);
    while self.filled != BLOCK - 8 {
        self.push_byte(0);
    }
    // ... the length, then the words big-endian
}

fn push_byte(&mut self, b: u8) {
    if self.filled < BLOCK {
        self.buf[self.filled] = b;
        self.filled += 1;
    }
    if self.filled >= BLOCK {
        compress(&mut self.state, &self.buf);
        self.filled = 0;
    }
}

pub fn sha256(bytes: &[u8]) -> [u8; SHA256_LEN] {
    let mut h = Sha256::new();
    h.update(bytes);
    h.finalize()
}
```

### 3. Native Rattle: `rattle/rt/crates/exo_hash/src/sha256.rt:27-135, 221-260`

```rust
pub struct Sha256 {
    state: [u32; 8],
    buf: [u8; 64],
    filled: usize,
    total: u64,
    ghost within: { filled < 64 },
}

impl Model for Sha256 {
    ghost Value = { List ℕ × List ℕ × ℕ };
    ghost Sha256 = { λ state buf filled total. (state, take filled buf, total) };
}

#[total]
pub fn update(&mut self, data: &[u8])
    ensures { self.new ≡ specs.absorb specs.sha256_compress self.old data.now }
    ensures streaming {
        (rest : List ℕ) →
            specs.absorb specs.sha256_compress self.new rest
                ≡ specs.absorb specs.sha256_compress self.old (data.now ++ rest)
    }

#[total]
pub fn finalize(mut self) -> [u8; 32]
    ensures { result ≡ specs.finish specs.sha256_compress self }
{
    let bits = self.total.wrapping_mul(8);
    let zeros = if self.filled < 56 { 55 - self.filled } else { 119 - self.filled };
    self.push_byte(0x80);
    let mut j = 0;
    while j < zeros { self.push_byte(0); j += 1; }
    // ... the length, then digest(&self.state)
}

#[total]
fn push_byte(&mut self, b: u8)
    ensures { self.new ≡ specs.step specs.sha256_compress self.old b }
{
    let i = self.filled;
    self.buf[i] = b;
    if i + 1 == 64 { compress(&mut self.state, &self.buf); self.filled = 0; } else { self.filled = i + 1; }
}

#[total]
fn compress(state: &mut [u32; 8], block: &[u8; 64])
    ensures { state.new ≡ specs.sha256_compress state.old block.now }

#[total]
pub fn sha256(bytes: &[u8]) -> [u8; 32]
    ensures { result ≡ specs.sha256 bytes.now }
    ensures fips { result ≡ specs.sha256_fips bytes.now }
{
    // the same three lines as the dialect's
}
```

The specs and proofs behind them:

- `specs/Sha256.antt` is FIPS 180-4 sections 4.1, 5.3 and 6.2: the functions, the
  schedule, the 64 rounds and the compression, over `ℕ` words. Its constants come from
  `specs/Constants.antt`, typed as the standard writes them, and `specs/Code.antt` proves
  by computation that the code's arrays equal them, so a mistyped constant fails the
  build (since PR #196; before, the spec read the code's own arrays).
- `specs/Stream.antt:64-74` holds the padding and the standard's block loop:
  `pad msg = msg ++ (128 ∷ replicate (zeros (length msg % 64)) 0) ++ big_endian 8 (8 · length msg mod 2^64)`,
  and `fips` compresses each 64-byte block of `pad msg`.
- `proofs/Fips.antt:71` proves `pad-whole-blocks` (the padded length is a multiple of 64),
  and `proofs/Fips.antt:82` proves `stream-is-fips`: the streaming machine computes exactly
  the FIPS loop.
- `proofs/Invariants.antt:52-90` has the loop invariants: the schedule's two loops, the
  rounds (`(a, ..., h) ≡ sha256_rounds w t (sha256_start state.old)`, measure `64 - t`),
  `update`'s loop, and `finalize`'s two loops.

### What changed between the three

- **A defensive branch became a type invariant.** The dialect's `push_byte` checks
  `self.filled < BLOCK` before it writes (`sha256.rs:91`), because nothing in a `.rs` file
  can say that `filled` stays below 64. The port states it once, as the ghost field
  `within` (`sha256.rt:35`). Every method must keep it, and `self.buf[i]` is proved in
  bounds without a branch (`sha256.rt:115`).
- **A loop was rewritten to have a measure.** The dialect pads with
  `while self.filled != BLOCK - 8` (`sha256.rs:65`). That it ends depends on modular
  arithmetic that the loop does not show. The port computes the number of zeros first
  (`sha256.rt:92`) and counts up to it, so the measure is `zeros - j`
  (`proofs/Invariants.antt:84`). The same rewrite is in the spec (`specs/Stream.antt:44`),
  so the code and the spec pad the same way by construction.
- **Labels for invariants.** Native loops carry names (`'words`, `'expand`, `'rounds` in
  `sha256.rt:206, 210, 235`), and `proofs/Invariants.antt` gives each name its invariant and
  measure.
- **`impl Model`.** The contracts talk about the hasher's model, the triple (state, bytes of
  the block, count), and not about its fields (`sha256.rt:38-41`). The spare bytes of `buf`
  past `filled` are not part of the model, so `Clone` is proved exact
  (`is_clone = λ original copy. copy ≡ original`).
- **What the tests still do.** The dialect and the port test the FIPS vectors (empty,
  `abc`, 448 and 896 bits, a million `a`: `sha256.rs:209-257`,
  `rattle/rt/crates/exo_hash/src/tests/sha256.rt:14-62`). The root's one vector
  for a whole digest is the empty text's (`src/util.rs:1349-1356`), and it trusts `sha2`. In the port, the proofs show that the
  code equals the spec, and the vectors show that the spec is SHA-256.

## `exo_graph`: the compressed sparse rows

### 1. Root Rust: SQLite rows and an index

The root keeps no graph in memory: the linker collects the edges in a map and writes them
out. Edges are rows of the `edge` table
(`docs/contract/shard-v1.sql:107-118`), written by `src/syntax/link.rs:246-260` and read
back through a second index, `edge_dst`, for the reverse direction (`src/syntax/query.rs:474-482`):

```sql
CREATE TABLE edge (
  ref_id INTEGER NOT NULL, src_tree INTEGER NOT NULL, src_ref INTEGER NOT NULL,
  dst_tree INTEGER NOT NULL, dst_sym INTEGER NOT NULL, kind TEXT NOT NULL,
  resolver TEXT NOT NULL, tier INTEGER NOT NULL,
  PRIMARY KEY (ref_id, src_tree, src_ref, dst_tree, dst_sym)
) STRICT, WITHOUT ROWID;
CREATE INDEX edge_dst ON edge(ref_id, dst_tree, dst_sym);
```

That forward and reverse lookups agree is SQLite's job.

### 2. Rattle dialect: `rattle/rust/crates/exo_graph/src/csr.rs:387-420`

The reverse rows come from a counting sort over the forward rows:

```rust
let rev_off = offsets(&p.fwd_dst, sym_count);
let mut fill: Vec<u32> = /* a copy of rev_off's starts */;
let mut rev_src: Vec<u32> = /* one 0 per edge */;
let mut site = 0;
while site < p.sites.len() {
    let mut at = p.fwd_off[site] as usize;
    let end = p.fwd_off[site + 1] as usize;
    while at < end {
        let dst = p.fwd_dst[at] as usize;
        rev_src[fill[dst] as usize] = site as u32;
        fill[dst] += 1;
        // ...
        at += 1;
    }
    site += 1;
}
```

Each index is checked at run time. The function's comment says that the arrays are
well formed ("the builder made them, or the decoder checked them"). The decoder does check
them, at run time; that the builder's are is left to the tests.

### 3. Native Rattle: `rattle/rt/crates/exo_graph/src/csr.rt:115-207, 256-264, 941-959`

The invariant is part of the type:

```rust
#[derive(Drop)]
pub struct Graph {
    pub fwd_off: Vec<u32>,
    pub fwd_dst: Vec<u32>,
    pub rev_off: Vec<u32>,
    pub rev_src: Vec<u32>,
    // ... the other arrays
    ghost forward: {
        specs.Ascends fwd_off (length fwd_dst) × (length fwd_off ≡ length sites + 1) × specs.AllBelow fwd_dst (length syms)
      × (length fwd_res ≡ length fwd_dst)
    },
    ghost reverse: {
        specs.Ascends rev_off (length rev_src) × (length rev_off ≡ length syms + 1) × (length rev_src ≡ length fwd_dst)
    },
    ghost transposed: { specs.Transposed fwd_off fwd_dst rev_off rev_src },
    // ... and the ghost fields `tables`, `ids`, `enclosing`, `names`, `files`, `dirs`, `checked`,
    // `counts` and `pinned`
}

#[total]
fn reverse_rows(fwd_off: &[u32], fwd_dst: &[u32], sym_count: usize) -> (Vec<u32>, Vec<u32>)
    requires { specs.Ascends fwd_off.now (length fwd_dst.now) }
    requires { specs.AllBelow fwd_dst.now sym_count }
    // ... and size bounds
    ensures { length result.0 ≡ sym_count + 1 }
    ensures { specs.Ascends result.0 (length result.1) }
    ensures { (s d : ℕ) → specs.InRow fwd_off.now fwd_dst.now s d → specs.InRow result.0 result.1 d s }
    ensures { (s d : ℕ) → specs.InRow result.0 result.1 d s → specs.InRow fwd_off.now fwd_dst.now s d }
    ensures { length result.1 ≡ length fwd_dst.now }
    ensures { specs.RowsAscend fwd_off.now fwd_dst.now → specs.RowsAscend result.0 result.1 }
{
    let pairs = sorted(edge_pairs(fwd_off, fwd_dst, sym_count));
    (split_rows(&pairs, sym_count), values_of(&pairs))
}
```

The specs, `rattle/rt/crates/exo_graph/specs/Csr.antt:12-89`, define `Ascends` (the offsets
start at 0, never descend and end at the total), `InRow off vals k v` (`v` is in row `k`)
and `Transposed`. The proof is split over these files:

- `proofs/Pairs.antt`: `edge_pairs` packs each edge as `target · 2^32 + site`;
- the library's `sort_unstable` contract: `sorted` is `Nondecreasing` and a `Perm`
  (`csr.rt:256-264`);
- `proofs/Rows.antt`: `split_rows` cuts rows where the target changes, and `values_of`
  takes the sites;
- `proofs/Transpose.antt:24-27`: `has_perm` and `has_perm_back` carry membership across
  the permutation, in both directions.

### What changed between the three

- **The algorithm changed so that it could be proved.** The dialect's counting sort writes
  through two levels of indices (`rev_src[fill[dst]]`), and its correctness depends on how
  `fill` advances. The port sorts packed pairs and cuts rows instead. Sorting
  the E edges costs O(E log E), where the counting sort is linear, but every step has a contract that the
  library or a short lemma supplies. `exo_graph`'s NOTES.md records that swapping target
  and site in `edge_pairs` makes the build fail, so the proof is not vacuous.
- **The "well formed" comment became ghost fields.** Both `Primary` and `Graph` carry the
  invariant (`csr.rt:81-111`, `csr.rt:139-206`). Every function that builds one (`assemble`,
  `decode` through `primary()`, `finish`) has to prove it, and every reader may assume it.
  Both also say that every id in a record is in range, and `Graph`'s ghost fields state the
  derived rows: the enclosing rows by their meaning, `by_name` as a permutation of the
  symbols, the file rows as exactly the pairs of distinct files that an edge joins, each once,
  with their transpose, and the directory tables as the paths' directories numbered in name
  order.
- **Linear types.** Plain Rattle types cannot be dropped unless they derive `Drop`
  (Rattle's `docs/GUIDE.md`, "Types are linear unless they implement `Drop`"), so both
  structs say `#[derive(Drop)]` (`csr.rt:69`, `csr.rt:115`).
- **Totality.** Every function outside the tests is `#[total]`, including `decode` on any
  `&[u8]`. In the dialect, the same code is proved free of undefined behaviour but may
  still panic.

## `exo_graph`: the codec, one word

### 1. Root Rust

No codec: SQLite stores the rows.

### 2. Rattle dialect: `rattle/rust/crates/exo_graph/src/codec.rs:57-59, 159-171`

```rust
fn put_u32(out: &mut Vec<u8>, value: u32) {
    out.extend_from_slice(&value.to_le_bytes());
}

fn u32(&mut self) -> Result<u32, DecodeError> {
    let part = self.take(4)?;
    let mut four = [0u8; 4];
    // ... copy with part.get(k)
    Ok(u32::from_le_bytes(four))
}
```

### 3. Native Rattle: `rattle/rt/crates/exo_graph/src/codec.rt:48-56, 196-213`

```rust
#[total]
fn put_u32(out: &mut Vec<u8>, value: u32)
    ensures { out.new ≡ out.old ++ specs.le32 value }
{
    out.push((value % 256) as u8);
    out.push((value / 256 % 256) as u8);
    out.push((value / 65536 % 256) as u8);
    out.push((value / 16777216) as u8);
}

#[total]
fn read_u32(bytes: &[u8], at: &mut usize) -> Result<u32, DecodeError>
    ensures read { (v : ℕ) → result ≡ Ok v → (at.new ≡ at.old + 4) × specs.Le32At bytes.now at.old v }
    ensures complete { at.old + 4 ≤ length bytes.now → (v : ℕ) × (result ≡ Ok v) }
    ensures written { (v : ℕ) → v < 2 ^ 32 → specs.Le32At bytes.now at.old v → result ≡ Ok v }
    ensures took { (v : ℕ) → result ≡ Ok v → take at.new bytes.now ≡ specs.put32 (take at.old bytes.now) v }
{
    let start = *at;
    if start > bytes.len() || bytes.len() - start < 4 {
        return Err(DecodeError::Length);
    }
    let value = bytes[start] as u32
        + 256 * (bytes[start + 1] as u32)
        + 65536 * (bytes[start + 2] as u32)
        + 16777216 * (bytes[start + 3] as u32);
    *at = start + 4;
    Ok(value)
}
```

`specs/Lib.antt:12-19` defines `le32 v` and `Le32At bytes i v`. `proofs/Words.antt:15`
proves `word_at`: the four bytes `put_u32` appends after any prefix are where `read_u32`
reads them back.

### What changed between the three

- **Byte arithmetic in place of `to_le_bytes`.** The `as u8` casts are proof obligations,
  discharged by `% 256` for three of them and by the bound of a `u32` for the last. The multiply-and-add in `read_u32` is proved not to
  overflow a `u32`. The spec `le32` is the same arithmetic, so the round trip for one word
  is a short proof.
- **Scope of the proof.** The word-level round trip is proved, and `read_u32`'s `took`
  and `complete` clauses lift it to whole graphs in both directions. `specs.layout` spells
  out the format, `encode(g)` returns `sealed (layout …)` of `g`, and bytes that `decode`
  accepts are `sealed (layout …)` of the graph it returns, so each graph has one encoding.
  Since PR #177, `decode(encode(g)) ≡ Ok g` holds for every graph (`round_trip`,
  `codec.rt:513-526`). For that, `Graph` gained the ghost fields `checked` and `counts`,
  which hold everything `decode` checks beyond the CSR invariant (strings ascending and cut
  on character boundaries, paths ascending, each file's blocks of symbols and sites, the
  tiers). `decode` and `primary()` call the same check functions, and
  `proofs/Complete.antt` shows that no early return of `decode` fires on the bytes of such
  a graph. Of its 1,866 lines, about 1,550 are answers that a script wrote, one per return.
  The dialect has only tests of the round trip; the port keeps them as differential tests,
  and runs `round_trip` on every graph they build.

## The topics, across all native crates

- **Syntax and dialect.** A `.rs` file, or an `.rt` file with `#![dialect(Rust)]`, is
  Rust: overflow panics, every type drops, and no contract can be written. A plain `.rt`
  file is Rattle. `mod name;` finds either, so a crate may mix them. Apart from tests,
  two native crates still hold dialect modules, over native types: `exo_tools` nine (the
  seam, the dispatch, six tools' entry points and the indexer's thread, 886 lines) and
  `exo_mcp` one (hand-written `Debug` and `PartialEq`, 200 lines). Every native crate says `#![targets("x86_64-linux")]`, which makes `usize` 64
  bits wide, so casts between `usize` and `u64` need no proof (Rattle's `docs/GUIDE.md`,
  "Operators need proofs").
- **Overflow, bounds and casts.** In the root and the dialect, overflow and bounds are
  checked at run time, and a cast truncates silently. In plain Rattle, each `+`, `-`, `*`, `/`, `<<`, `a[i]`, `&a[i..j]` and `as` is a
  proof obligation. The ports met those obligations in three ways: `wrapping_*` where the
  algorithm wraps (SHA-256), a `requires` that callers discharge (`digit`), or a ghost
  invariant (`Sha256::within`, the CSR fields).
- **Contracts.** `requires`, `ensures` (with named clauses such as `round_trip` and
  `streaming`), `#[total]` and crate-wide `#![total]` (`exo_der`, `exo_ecdsa`,
  `exo_inflate`, `exo_trust`, `exo_x25519`, `exo_x509`; in `exo_trust` the functions that
  read files or the environment opt out with `#[unconfined]` and `#[partial]`), ghost
  fields, `impl Model` and the `Clone` model `is_clone`.
- **Specs.** A contract cannot call a Rattle function (Rattle's `docs/GUIDE.md`: "Clauses
  can't call Rattle functions"). So every function that a contract names has an AnTT twin
  in `specs/`: `specs.hex` for `hex_encode`, `specs.sha256_compress` for `compress`,
  `specs.InRow` for a CSR row. Writing a twin is the same work as writing the function
  again in a total functional language. Where the twin is short (hex, SHA-256), it is a
  faithful reading of the standard. Where it is long, it becomes the part that has to be
  trusted.
- **Proofs.** `proofs/Invariants.antt` gives a loop its invariant and, where the function is
  `#[total]`, its measure, addressed by the loop's label. (A loop of a `#[partial]` function
  takes no measure, and many `for` loops need none written.) The answers to open goals go in `proofs/*.antt` modules
  (`Hex`, `Fips`, `Transpose`). `bazel run //rt/crates/NAME:NAME_rt.dev` rechecks only what
  changed, in seconds after a one-line edit (below), and gives no verdict. The streams did not record how
  many runs each proof took. `exo_graph`'s worker kept seven full proved builds and several
  `.dev` logs; `exo_hash` landed in two commits.
- **What each version guarantees.** The root is tested. The dialect is tested and proved
  free of undefined behaviour. The native crates are tested, proved free of undefined
  behaviour, proved not to panic or loop wherever they are `#[total]`, and proved to meet
  their contracts. Still trusted: Rattle's compiler and AnTT, the contracts of Rattle's
  library, and every spec in `specs/`. No native library or program depends on a dialect
  crate any more (`check.py` refuses it; only the tests link the twins). The dialect modules
  that `exo_tools` and `exo_mcp` hold themselves (above) do run, with the dialect's
  guarantees.
- **Ergonomics.** See the sizes and times below. A native module is longer than its dialect
  twin (hex: 110 lines against 72). Over all crates, specs and proofs come to about as many
  lines as the code (180,880 against 184,073), but unevenly: 1.9 times the code in
  `exo_hash` and 1.3 in `exo_graph`, about 23 in `exo_x25519` and 17 in `exo_ecdsa`, where
  the mathematics is, and about a tenth in `exo_syntax` and next to nothing in `exo_tools`.
- **Toolchain and platform.** The root and the dialect build with `cargo` anywhere. Proved
  builds need Bazel, a bootstrapped Rattle compiler, and x86-64 Linux with AVX2
  (`rattle/TOOLCHAIN.md`). The first proved build of Rattle's standard library took about
  755 s in a fresh output base (from the `exo_hash` stream).
- **Library gaps found while porting** (each in its crate's NOTES.md):
  - no lemma that two sorted permutations are equal; `exo_graph` proves one for `ℕ`
    (`proofs/Order.antt`, after `exo_search`'s) and one for any strict order
    (`strict_unique`, `proofs/Normal.antt`), which give the order independence of its rows
    and of `normalise`;
  - `format!("{:e}", f)` has no contract on its digits, which blocks `exo_json`'s
    `parse(to_string(v)) ≡ Ok(v)` for floats;
  - a type in a recursive group cannot carry a ghost field, so `exo_json`'s `Map` cannot
    hold unique keys as an invariant, and each mutator carries the contract instead (but
    `sort_keys` and the constructors from lists, which the parser uses, have none yet);
  - `Permᴰ.length-eq` states `std.List.length` where goals use the native `length`;
  - a confined crate cannot call a crate whose root is a `.rs` file (Rattle's
    `docs/REFERENCE.md`, "Contracts"), so a native crate on a dialect one needs
    `#[unconfined]`, non-total callers. None is left on one but in its tests;
  - no relational judgment for constant time (`exo_hash`'s `ct_eq`, `exo_x25519`'s ladder);
  - a generic `Read`'s `read_gives` and `Write`'s `write_all_gives` default to `⊤`, so
    `exo_smart` can state the calls its stream reader and its sink make but not the bytes,
    except for streams that define them, such as `Vec<u8>`;
  - `Debug` on `TcpListener` and `AtomicBool` is `#[partial]`, so `exo_http`'s
    `Server` and `Stopper` do not derive it;
  - a derived `Ord` or `PartialEq` of a recursive enum cannot be proved total (`Vec`'s
    comparisons are total only when the element's are, on every pair), and no lemma says a
    derived `Ord` is `Equal` only on equal values, so `exo_text` writes `TrigramQuery`'s
    four impls out and proves them a total order, and `exo_regex` writes `==` out for its
    trees and proves it an equivalence;
  - a derived `Debug` is total only when every field's is, so types that hold a `Regex` or
    a `Config`, for example, go without one or write it out (`exo_search`, `exo_cli`);
  - `format!` of most values is not accepted in a `#[total]` function, so `exo_cli` builds
    its messages with `push_str` (`{:?}` of a string is accepted, `exo_tools`);
  - a trait impl cannot add `ensures` (`exo_tls`); `exo_sha512` states its `Clone` and
    `Default` through the traits' own `is_clone` and `is_default` instead;
  - `Ordering`'s `PartialEq` is opaque to proofs, and the prelude has no injectivity
    lemmas for `Ok` and `Err` (`exo_bignum`);
  - `std::fs` has no contracts on its effects (`exo_fetch`, `exo_write`);
  - a Rattle program cannot start another, so `exograph`'s test of the two binaries on
    the same command lines is a `genrule` and a `file_test`, outside Rattle;
  - a string constant longer than 65,536 scalars has no proof, so `exo_config` stores
    its test corpus in four pieces, and `BTreeMap::clone` cannot be used for a
    recursive entry under `#![total]`;
  - the library's sorts have contracts (`sort_unstable_by`: sorted and a permutation),
    but using them needs the comparison's laws stated through `GoesBy`, so `exo_git` and
    `exo_history` sort by insertion, whose proofs need only neighbours (`exo_history`'s
    notes call this "no verified sort");
  - a `for` loop over `str::lines` needs a measure that no library lemma gives, so
    `exo_history` splits lines by bytes;
  - a derived `PartialEq` does not promise to end (`eq-ends` goals) unless the type
    is marked `#[total]` or its crate says `#![total(derives)]`, so total code cannot compare other
    values with `==` (`exo_write` on `exo_vault`'s types, until `exo_vault` opted in with
    PR #176; `exo_code`);
  - Rattle has no ghost local variables, so `exo_regex` counts the work of a search in a
    real counter (`search_counted`);
  - a dialect module's `BTreeMap` and derives are other types than the plain ones, so a
    module goes plain alone only where no map or derived trait crosses the boundary
    (`exo_write`);
  - `==` on `&str` says what std's `text_eq` says, not that the texts are equal, so
    `exo_graph` compares `as_bytes()`, whose contract does, and `exo_access` goes through
    the lemma `text_eq-eq`;
  - a trait method cannot be `#[partial]` unless it is `final` (`exo_tools`);
  - no finite-field or elliptic-curve library, no primality proof and no Fermat theorem, so
    `exo_x25519` writes its congruences and group law itself, and proves the law
    associative through a twisted Edwards model with generated polynomial identities
    checked by a reflective normalizer (PR #216), and `exo_ecdsa` proves its law
    associative with a copy of AnTT's ring solver (PR #239); `exo_x25519` proves p prime through
    Lehmer's theorem and a Pratt certificate, and `exo_ecdsa` through Fermat's little
    theorem and Pocklington's criterion (about 570 lines), each inside its own crate,
    with generated certificates;
  - `Vec::retain` needs an `Unconditional` closure and promises only `Retains`, so
    `exo_mcp`'s limits filter into a new vector, with a loop invariant bounding its length;
  - the plain `Condvar` has no timed wait, so `exo_write`'s `WriteGate::close` polls
    every 5 ms, `exo_mcp`'s event streams look at an atomic every 10 ms, and `exo_cli`'s
    HTTP prune timer polls a `Mutex<bool>` every 50 ms, where the twins wait with a
    timeout, and `exo_tools` keeps the thread of its indexer in the dialect, whose
    `Condvar` has one;
  - `String::from_utf8_lossy` has no contract, so `exo_notes` states its
    observation, write and read rows, and its count of ignored writes, only for a vault
    where every line of the derived notes that the log names is UTF-8;
  - in plain Rattle a type parameter held in a struct needs a `Drop` bound, and a struct
    that holds `Hosted<T>` must repeat `where T: Host` (`exo_cli`, PR #240);
  - a plain `Mutex::lock` may wait forever, so no total function can take one:
    `exo_write`'s write gate became two atomics, and its scan cache a `Mutex` with a
    level, whose users are total when the caller may take that lock (`total_if {
    MayLock }`, PR #227).

## Sizes and build times

### `exo_hash` and `exo_graph`, module by module

Lines of code without tests. The root column counts the code that does the same job.

| Module | Root Rust | Dialect | Native code | Native specs | Native proofs |
|---|---:|---:|---:|---:|---:|
| `exo_hash` hex | 34 (`src/util.rs:16-49`) | 72 (`hex.rs`) | 110 (`hex.rt`) | 80 (`Hex.antt`) | 70 + 205 (`Hex.antt`, `Decode.antt`) |
| `exo_hash` SHA-256 | 5, plus the `sha2` crate | 194 (`sha256.rs`) | 262 (`sha256.rt`) | 78 + 74 + 30 + 29 + 17 (`Sha256`, `Stream`, `Words`, `Constants`, `Code`) | 101 + 168 + 56 + 108 + 23 (`Fips`, `Hasher`, `Rounds`, `Schedule`, `Stream`) |
| `exo_hash` crate | — | 542 | 729 | 384 | 1,002 |
| `exo_graph` csr | SQLite: `shard-v1.sql` edge table and index | 717 (`csr.rs`) | 1,480 (`csr.rt`) | 297 (`Csr.antt`) | 184 + 152 + 636 + 530 + 230 + 26 + 45 + 118 + 247 + 166 + 186 + 122 + 131 + 210 (`Checks`, `Derived`, `Dirs`, `Files`, `Free`, `Ids`, `Offsets`, `Order`, `Packed`, `Pairs`, `Pinned`, `Rows`, `Transpose`, `Unique`) |
| `exo_graph` codec | none | 444 (`codec.rs`) | 631 (`codec.rt`) | 64 (`Lib.antt`) | 28 + 492 + 1,866 (`Words.antt`, `Codec.antt`, `Complete.antt`) |
| `exo_graph` crate | — | 5,019 | 6,160 | 361 | 7,375 |

Both crates also have loop invariants in `proofs/Invariants.antt` (131 and 740 lines),
counted in the crate rows.

### Build times

Measured on 2026-12-21 on the shared Rattle builder (x86-64 Linux with AVX2), with
`--local_resources=cpu=4`, `--disk_cache` holding Rattle's proved standard library, and
each crate copied under a new package name so that none of its own actions hit a cache.
The four Bazel builds and the two tests ran one after another in one run, so they share
the builder's load. Other builds were running at the same time, and an earlier run under a
heavier load took two to three and a half times as long, so compare within a column rather
than with other machines.

| Step | `exo_hash` | `exo_graph` |
|---|---:|---:|
| `cargo build --tests` of the dialect crate, cold | 0.7 s | 2.3 s |
| `cargo test` of the dialect crate | 0.4 s | 1.9 s |
| proved Bazel build of the dialect crate (memory safety) | 9.9 s | 9.5 s |
| proved Bazel build of the native crate (contracts, library and tests) | 6.2 s | 14.2 s |
| `bazel test` of the native crate, after its build | 12.5 s | 21.7 s |
| `bazel run ...:exo_hash_rt.dev` after a one-line edit (earlier run) | 8 s wall, 1.2 s of it Bazel's build step | — |

The native `exo_hash` built faster than its dialect crate, and the native `exo_graph`
slower (14.2 s against 9.5 s): its contracts and the 1,913 lines of proofs it had then are
checked on every build. Each build proves the crate's tests as well, but for the dialect `exo_graph`, whose
BUILD file leaves its tests unproved. These numbers were not profiled further.

### Every native crate

`python3 rattle/rt/check.py --table` prints this table from the tree. Tests count
the modules under `#[cfg(test)]` (in the file, or in their own files and folders), files under
`src/tests/`, files whose names start with `test` or end in `_test` or `_tests`, and
files whose names contain `differential`, `fixtures` or `vectors`. The "Rust dialect"
column counts the other `.rt` modules that say `#![dialect(Rust)]`. No library calls a
dialect crate, so the last column lists native ones only, as named in `deps`. Each folder
is the native crate of the dialect crate of the same name, except `exo_notes_gate`, a second
native crate for part of `exo_notes`. Some `NOTES.md` files give sizes from an earlier
state of their crate; this table is counted on the current tree.

| Crate | Plain Rattle | Rust dialect | Tests | Specs | Proofs | Library calls native crates |
|---|---:|---:|---:|---:|---:|---|
| `exo_access` | 4,258 | 0 | 3,328 | 855 | 2,249 | `exo_hash`, `exo_json` |
| `exo_bignum` | 638 | 0 | 496 | 105 | 3,280 | none |
| `exo_chacha` | 702 | 0 | 441 | 299 | 6,645 | none |
| `exo_cli` | 5,700 | 0 | 3,441 | 2,110 | 10,999 | `exo_access`, `exo_config`, `exo_http`, `exo_json`, `exo_mcp`, `exo_write` |
| `exo_code` | 5,314 | 0 | 3,417 | 880 | 2,526 | `exo_git`, `exo_graph`, `exo_syntax` |
| `exo_config` | 6,473 | 0 | 3,752 | 832 | 5,552 | `exo_access`, `exo_write` |
| `exo_der` | 551 | 0 | 651 | 301 | 954 | none |
| `exo_diff` | 3,825 | 0 | 1,680 | 526 | 9,994 | none |
| `exo_ecdsa` | 683 | 0 | 995 | 514 | 10,766 | `exo_bignum`, `exo_der` |
| `exo_fetch` | 2,170 | 0 | 2,392 | 375 | 1,135 | `exo_git`, `exo_hash`, `exo_pack`, `exo_smart` |
| `exo_git` | 5,137 | 0 | 3,297 | 258 | 1,562 | `exo_hash`, `exo_inflate` |
| `exo_graph` | 6,160 | 0 | 3,451 | 361 | 7,375 | none |
| `exo_hash` | 729 | 0 | 725 | 384 | 1,002 | none |
| `exo_history` | 9,572 | 0 | 6,717 | 177 | 1,100 | `exo_code`, `exo_diff`, `exo_git`, `exo_json`, `exo_syntax`, `exo_text` |
| `exo_hkdf` | 233 | 0 | 460 | 104 | 926 | `exo_hash` |
| `exo_http` | 3,645 | 0 | 3,147 | 1,711 | 12,988 | none |
| `exo_inflate` | 1,889 | 0 | 1,543 | 773 | 6,857 | none |
| `exo_json` | 2,964 | 0 | 1,985 | 1,117 | 6,460 | none |
| `exo_mcp` | 7,229 | 200 | 5,896 | 363 | 304 | `exo_access`, `exo_http`, `exo_json`, `exo_regex` |
| `exo_notes` | 8,595 | 0 | 4,720 | 1,497 | 5,453 | `exo_access`, `exo_hash`, `exo_vault`, `exo_write` |
| `exo_notes_gate` | 6,314 | 0 | 3,687 | 612 | 1,251 | `exo_access`, `exo_hash`, `exo_notes`, `exo_text`, `exo_vault` |
| `exo_pack` | 1,641 | 0 | 1,225 | 369 | 5,486 | `exo_hash`, `exo_inflate` |
| `exo_regex` | 8,208 | 0 | 4,441 | 1,303 | 7,207 | none |
| `exo_rsa` | 589 | 0 | 825 | 240 | 1,100 | `exo_bignum`, `exo_hash`, `exo_sha512` |
| `exo_search` | 3,348 | 0 | 3,980 | 581 | 6,233 | `exo_code`, `exo_git`, `exo_graph`, `exo_regex`, `exo_text` |
| `exo_sha512` | 555 | 0 | 550 | 317 | 943 | none |
| `exo_smart` | 2,943 | 0 | 2,493 | 1,058 | 1,296 | `exo_tls` |
| `exo_syntax` | 36,267 | 0 | 9,418 | 372 | 3,749 | none |
| `exo_text` | 4,916 | 0 | 4,445 | 2,049 | 8,648 | none |
| `exo_tls` | 2,970 | 0 | 1,786 | 562 | 2,184 | `exo_chacha`, `exo_hash`, `exo_hkdf`, `exo_trust`, `exo_x25519`, `exo_x509` |
| `exo_tools` | 21,095 | 886 | 12,900 | 2 | 57 | `exo_access`, `exo_cli`, `exo_code`, `exo_config`, `exo_diff`, `exo_fetch`, `exo_git`, `exo_graph`, `exo_hash`, `exo_history`, `exo_json`, `exo_mcp`, `exo_notes`, `exo_notes_gate`, `exo_regex`, `exo_search`, `exo_smart`, `exo_syntax`, `exo_text`, `exo_trust`, `exo_vault`, `exo_write` |
| `exo_trust` | 1,071 | 0 | 1,355 | 415 | 1,361 | `exo_x509` |
| `exo_vault` | 4,983 | 0 | 4,650 | 1,410 | 5,597 | `exo_hash` |
| `exo_write` | 9,435 | 0 | 6,197 | 1,414 | 1,866 | `exo_access`, `exo_hash`, `exo_json`, `exo_vault` |
| `exo_x25519` | 421 | 0 | 411 | 439 | 9,168 | none |
| `exo_x509` | 1,371 | 0 | 1,317 | 692 | 1,059 | `exo_der`, `exo_ecdsa`, `exo_rsa` |
| `exograph` | 393 | 0 | 489 | 134 | 37 | `exo_cli`, `exo_config`, `exo_tools` |
| **total** | **182,987** | **1,086** | **112,703** | **25,511** | **155,369** | |

## What each native crate proves, and its open goals

Every crate below builds proved, with no `proved = False` and no `unproved` on any rule
(`python3 rattle/rt/check.py` checks both). Each crate's NOTES.md has the full list, and the open goals
here are summarized from it.

| Crate | Proved, in brief | Open goals (from NOTES.md) |
|---|---|---|
| `exo_access` | On the native `exo_hash` (PR #275) and `exo_json` (PR #303). `#![total]`, parsers included (generic code is total when its store and its random source are); `reach`, `may_read` and `may_write` are exactly contract 7.3's table; write within read as a ghost field; a reach never grows along a delegation chain; chains well formed; the credential rules of contract 7.4 (expiry, issue, exchange never outliving its parent, revoke, authenticate, line liveness, pruning) over any store; only `DirStore` and `OsRandom` do IO; the texts read back: `Identity::parse`, `Chain::parse` and `VaultId::parse` give back every well-formed identity, chain and vault id from the text the crate writes, and `IdentityTrust::parse(as_str t) ≡ Some t` (PR #225); every identity keeps the name rule as a ghost field, so the chain round trip has no hypothesis on names (PR #247); `Reach`'s lists sorted with no vault twice, `token_hash` SHA-256 by `exo_hash`'s contract, new credential ids well formed, and the confidentiality bounds of contracts 7.1 and 7.3 (`first_bounds`) (PR #275); a credential file reads back: `from_json(file_text(c)) ≡ Ok c` for every credential with well-formed ids and times in the years 0 to 9999, on `exo_json`'s contracts (PR #303) | None open. Not claimed: that `Reach`'s order is the reference's sets' (tested); what the parsers make of other texts, `from_json` included (tested); that `DirStore` and `OsRandom` end; what `log_ref` is; that `authenticate_line` walks the whole line of parents live; the order of a `Listing` and what `prune` removes. |
| `exo_bignum` | All arithmetic and the public API `#[total]`; `elem`, `mul`, `add`, `sub`, `pow`, `inverse_prime` and `to_be_bytes` are exactly modular arithmetic on numbers (Montgomery form) | None open. Not claimed: that an `Elem` belongs to the `Modulus` it is used with (the contracts assume `Fits`); constant time (public values only, as in the twin). |
| `exo_chacha` | ChaCha20, Poly1305 and the AEAD's `tag`, `seal` and `open` equal RFC 8439; `open` leaves the buffer unchanged on a bad tag; `ct_eq` is exactly equality | None. Not claimed: constant time, which Rattle cannot state. |
| `exo_cli` | Argument parsing total; `parse_args` equals a reference parser (`specs/Parse.antt`), the unknown-flag rule included; `quote_debug` and `debug_escaped` equal their specs (Rust's `Debug` escapes, checked on every scalar); `looks_like_option` and `kept_as_positional` equal their specs; `add_server` (on the native `exo_json`) and its `serde_json` error words total; `fit_answer` and its cut total, the walks stopping at depth 128; the exit code is 0, 1 or 2, and 2 exactly when the command line could not be read; `init`'s decisions total, writing a config only under a root that has none, where a config that cannot be looked at counts as none, choosing the person as specified, and the clients for `--no-clients` and for no `--client`, and reporting failure exactly when a registration failed or a client named with `--client` is not installed; `status`'s repository matching, ordering and answer total; the texts of the tool seam and the servers (root hiding, the log line buffer, the server refusals) total; which flags name the caller decided in one total function, `--as` winning; the credential JSON and `run`'s lines total; every message the commands give built by a total function, with no `format!` outside the tests, and the client launch lines and `serve` arguments total (PR #210); the tool seam written in the native types of `exo_json`, `exo_access`, `exo_config` and `exo_mcp`, so a native tools crate implements it (PR #219); the command modules plain Rattle on the native `exo_access`, `exo_config`, `exo_http`, `exo_json`, `exo_mcp` and `exo_write` (PR #240), and since PR #253 no Rust-dialect crate outside the tests; since PR #263 every message, the `init` report and the credential JSON equal specs written from the twin's format strings, the `--for` chain is `join(" > ")`, and a session's answer without floats is printed in at most 256 KiB, as a contract | That a usage error writes nothing to standard output and touches no file (`run_main` is unconfined; tested); that `add_server` only adds keys (needs `exo_json`'s print-parse round trip); what `fit_answer`'s cut keeps (tested); the 256 KiB for an answer with floats, whose printed digits std does not state (the code measures the real text); which clients `--client` selects (tested); that `init`'s IO follows those decisions (it is unconfined; tested on an existing root); what `status` answers and which repositories a glob matches (tested; `exo_search` proves the same matcher against a spec); that the specs of the texts are the twin's format strings, and `without_root`'s text (tested; a root named like its own mark, such as `root`, is still named, as in the twin); the `shell_quote` round trip; that the reference parser is the twin's (tested); that the seam's conversions keep every field (tested). `run_main` and the functions of the command modules that do IO are `#[unconfined]`, with no contract on what they print or write. |
| `exo_code` | On the native `exo_git`, `exo_graph` and `exo_syntax`, with no Rust twin outside the tests: every module plain, `xlink.rt`'s cross-repository join `derive` included since PR #230, 180 functions `#[total]` (PR #237) and only the 10 IO edges `#[unconfined]`; `analyze` and the generic pipeline `update` total on the native `extract` (PR #237); since PR #264 detection and the recipe equal a model of the twin's tables, `analyze` is stated per class, `fits` is exactly its spec, and every record `update` keeps is `Unreadable` or fits the path of a file that holds it, with the route cap at most 8 repositories; since PR #291 a record keeps how its path is read (`path_reading`: the interface reader and a requirements file's scope), and `fits` compares it; 222 functions are `#[total]` now; the interface and manifest rows read with the native `exo_syntax`, and `manifest_name` is its `manifest_kind`; language detection and `classify` fully characterized (`is_binary` is exactly a NUL in the first 8000 bytes), `count_lines` and `package_key_bytes` equal their specs; since PR #311 `xlink::derive` exactly a spec of its own code, up to the order of equal keys: which rows join, the rule that a repository's own provider wins, a row kept only when no earlier row has its key, the route cap's choice of repositories, and the sort; `decode_record` total, each row advancing the reader; the index build, `listing_of` (each tree entry in one place), `summary`, and the lookups in range | That `update` equals `analyze` of the changed tree (tested), which rests on `path_reading` naming exactly what `exo_syntax`'s readers do (tested on 130 paths, not proved); the rows of a record (`exo_syntax`'s readers have no functional contracts); `xlink::derive` against its twin (tested), and the plain reading of its spec (an edge exists exactly when one repository uses what another provides and does not provide it itself, and for a route the provider is among the first 8), with the sorted rows being the only ones and no two with one key; the IO edges in `repo.rt` and `store.rt` (no contract); `unique_paths`, `colliding` and `without_losers` beyond totality, never growing the list, and `without_losers` giving the list back when nothing lost. |
| `exo_config` | On the native `exo_access` and `exo_write`, `#![total]` with 233 of its 239 functions total, the typed config and `Debug` included: `parse_toml`, the lexer, the event parser, the string, scalar and datetime decoders end and stay in bounds; a parsed table is at most 6,640 levels deep, proved in the builder; the defaults are exactly their specs, and `Config::from_table` applies them when a table is missing or empty; `Config::parse` gives a one-line principal and unique repository ids; the events nest at most 80 deep (`parse_events` ensures `EventsNest`), so the builder has no depth guard; `Config::parse` keeps the table it read (a ghost `document`), and of it the depth bound, the defaults of an unset `[index]`, `[fetch]` or `[hosted]`, and the principal as the `organisation` string (PR #221); each setting's value, set or not, as the last entry's number read digit by digit (`natural_of`), or the default (PR #246); the keys' shape from the parser to the builder, so `on_key`'s other arms are proved unreachable, and the `organisation` key present (PR #262); for text of lines `key = 'text'` (a bare key, printable ASCII without `'`, spaced just so, each ended by a line feed), an `Ok` table from `parse_tokens` holds each key's last string, given the lexer's tokens of those lines (PR #290), and since PR #305 the lexer gives those tokens, so `parse_toml` states it with no premise; since PR #309 such lines give `Ok` exactly when their keys are distinct | Which table a text outside that subset parses to (tested); that `natural_of` is `from_str_radix` (no library contract; tested), and that a file with good settings is accepted; the six functions that read the file, the environment or the disk, or write the config (`#[unconfined]`); that `Config::read` does not wait at a named pipe (tested by running the program, `exograph_rt_vs_rust`); that no message `Config::parse` makes about the id or the refs of a `[[repo]]` table holds its URL (tested; an id the owner wrote is shown as written when it is usable, also an scp-like URL written there; a message that begins `exograph.toml: TOML parse error` shows the line it is about, as in the twin, for a fault of syntax and for a key or a value the tables do not take). |
| `exo_der` | `#![total]`; `Reader` keeps `pos ≤ length bytes`; `read` is exactly `specs.read`; where the reader stands after an error; `time` is exactly `specs.time` (RFC 5280's UTCTime and GeneralizedTime, Hinnant's `days_from_civil`), pinned to Unix seconds worked out separately; the day count is the Gregorian calendar's for every date (next day, month and year rollovers, the leap rule with its century exception, PR #199, and the closed form: `unix_seconds` is the days since 0000-01-01 counted year by year and month by month, times 86400, plus the time of day, less 62167219200, PR #222; `proofs/Calendar.antt`) | None open. Not claimed: RFC 5280's choice of form by year, a certificate rule (`exo_x509`'s); year `0000` is accepted, as by the twin. |
| `exo_diff` | `#![total]`: every loop ends by a budget or index measure, and the loop checks the first total port added in `process_changes`, `hunks_of`, `Post::run`, `Post::next_hunk` and Myers `step` are proved unreachable and gone (the last since PR #236, by proving the histogram and Myers marks pair up); `diff_lines`'s hunks rebuild the new lines from the old (`specs.reconstructs`, with the hunks in order, non-empty and apart), proved from the passes' marks since PR #283 (the marks pair up by content, and the histogram's common stretch lies in its region), so `checked_diff`'s run-time check, its whole-file fallback and the histogram's stretch check are gone, and since PR #299 the histogram's, `raw_diff`'s, the line hunks', `diff_work`'s, `map_line`'s and `intern_fits`' index and arithmetic fallbacks too (they index and add plainly, as the twin does), since PR #308 the post-processing pass's, and since PR #310 interning's, the ordered map's and the blame heap's, but for the twin's own checks; applying them to the old lines gives the new (`applies`, PR #236); equal contents give no hunks, when their lines together number below 2^31 - 1; `count_lines` equals its spec; the work count is at most `max_work`, a `Cut::Work` result spent all of it, and a `Cut::Lines` result is over the line limit, and without a `Cut::Lines` or `Cut::Internal` the lines left between some common ends are within it (PR #236); `blame` answers a span only with `0 < first ≤ last`. The diff functions require each input to be shorter than 2^32 - 1 bytes | That the hunks are the twin's choice among those that apply (histogram, slider, indent heuristic; tested); that the fallbacks left (the Myers helpers and `intern_sorted`'s sort comparator) never fire; `line_counts` saturates where the twin's sum overflows; `blame_since` stops at 2^64 commits where the twin overflows; blame's rows (they depend on the caller's `History`). |
| `exo_ecdsa` | `#![total]`, on the native `exo_bignum` and `exo_der`. `verify_raw` refuses exactly when FIPS 186-5's affine `verifies` is false, and `from_sec1` accepts exactly the uncompressed P-256 and P-384 points of SEC 1; Jacobian doubling and addition are the affine group law; scalar multiplication is the spec's ladder; strict DER signature parsing; with no hypothesis: p and n are proved prime by Pocklington certificates the prover checks, and Fermat's little theorem is proved; the group law is associative on the curves' points (with AnTT's ring solver, PR #239), so `mul` is repeated addition for G and every key's point, for scalars below 2^400, and the verdict is FIPS 186-5's with u1 G and u2 Q as sums; G has prime order n, so its multiples below n are distinct (PR #252) | None open. Not claimed: that the curves have no points beyond the n that G generates (cofactor 1; not needed by any contract). |
| `exo_git` | `#![total]`: every parser in bounds, with output bounded by its input, the pack index and pack parsers included; `hash_object` and `inflate_loose` total on the native `exo_hash` and `exo_inflate`; `by_name` sorted and unique; `compare_names` and `is_safe_ref_name` equal their specs; a safe ref name stays under the git directory; file reads bounded; since PR #301, stated against git's formats, both ways: ids from raw bytes and from hex (the hex of an id's bytes reads back as that id), object kinds and loose object headers | Equality with the twin field by field for commits, tags, signatures and trees (tested); `apply_delta`'s exact size and copies; what `Index::find`, `find_prefix` and `sorted_offsets` return; `by_name` keeps the last entry of each name; `to_hex` and abbreviated ids (tested); the object database, the repository, refs on disk, revisions and the walks are memory safe only (they do IO). Every module of the twin is ported. |
| `exo_fetch` | On the native `exo_git`, `exo_hash`, `exo_pack` and `exo_smart` (no dialect library dependency left): the refs a mirror takes are a permutation of exactly the wanted listed refs (none lost or invented) with all names distinct, and a `Twice` refusal means they were not; `head_for` and `packed_refs_text` equal their specs; the pure helpers total, but for those that build an error's text from a path or an IO error; pack writes are bounded; a pack is written only when its trailer is the SHA-1 of its contents (`write_pack` requires `Sealed`, checked against the native `exo_hash`'s SHA-1 contract); the connectivity walk's bookkeeping (every queued entry marked done before `Connected`), and `position` finds only the entry with those bytes; refs are written only with a private `Connected` token, which the connectivity check gives, or a function that requires that no object was wanted (PR #178); since PR #250 the listing `update` goes on with has well-formed ids and a bound (from `exo_smart`'s `ls_refs` contracts), `position` is complete on a sorted pack, which `check` tests at run time, and `names_object` answers true only for an object that hashes to the id | Which refs `exo_smart`'s `ls_refs` returns; that an entry marked done was read, and that `check` refuses an object `names_object` does not accept (by reading the code; tested); that the walk resolves every link (tested) and that the links are the objects' real ones (`exo_git`'s parsers have bound-only contracts); `head_is_sound` beyond totality; the ids of blobs the walk does not read; the effects of file IO (tested). |
| `exo_graph` | Every library function total, the linker, import rules, queries and `decode` included; the CSR invariant as ghost fields, every id in a record in range included; forward and reverse rows are transposes; the enclosing rows by their meaning; `by_name` a permutation of the symbols; the file rows exactly the pairs of distinct files an edge joins, each once, with their transpose; the directories numbered in name order; the order inside every derived row, so the ten primary arrays fix all 21 fields (`derived_free`); the rows do not depend on the order of their pairs, and `normalise`'s accepted lists do not depend on the order of the input, so neither does the `Normal` the build reads; word-level codec round trip, and `encode` writes, and `decode` accepts only, the spelled-out layout of the graph, so each graph has one encoding; `decode(encode(g)) ≡ Ok g` for every graph | The last step of order independence (equal `Normal`s give equal graphs, argued: calls are opaque to proofs); that one order of an input is accepted exactly when another is; which error an input gets can depend on its order, as in the twin; that `decode`'s last check (`primary()`) never fails on bytes that passed its own checks, beyond the encodings of graphs (argued). |
| `exo_hash` | Total; SHA-256 and SHA-1 equal FIPS 180-4, with the constants as the standard writes them, proved equal to the code's; streaming equals one-shot; exact padding; hex round trip both ways; `ct_eq` | None. |
| `exo_hkdf` | HMAC-SHA256 and HKDF-SHA256 equal RFC 2104 and RFC 5869 over the SHA-256 spec of the native `exo_hash` (extract, expand with its length bound, verify), the inner state starting from that spec's FIPS 180-4 initial value rather than the code's array (PR #208) | None. |
| `exo_history` | `#![total]`: every walk ends on any input, cycles included; the orders are total with no ties; `by_oid` and `by_time` sorted with each commit once, so fixed by the rows; `Source::find` sound; the text parsers (dates, globs, attribution signals, trailers, `.mailmap`, `CODEOWNERS`) total on any text, with code round trips, `combine_kinds` as a spec, bounded trailer rows and sound `.mailmap` lookups; the index's rows, codec and postings total, `decode` on any bytes, with FNV-1a and the word writes equal to their specs and one `People` row per commit; git-ai notes parsed on any bytes, every range naming a path and a contributor of its note, at most 100,000 ranges, each piece read with `1 ≤ first ≤ last` (JSON from the native `exo_json`); the queries (`log`, `commit`, `signals`, `activity`, `churn`, `owners`, `resolve_when`), `load_through`, `load_new` and `refresh_notes` total over any `Repository` whose own methods end, every query's walk bounded by the graph; the whole ingest ported (`rows.rt`: `build` and `extend` fill every row, PR #215); the deltas, the ingest and `query::commit` total too, on the same condition (and, for the ingest, that the `Extractor`'s methods end), on the total `exo_diff` (PR #226); `blame` and `pickaxe` ported and total over any `Repository` and `LineMatch` whose own methods end (PR #276); the symbol extractor (`SyntaxExtractor`, eleven languages) ported and total on the native `exo_code` and `exo_syntax`, (PR #296); `reachable` and `encoded_len` ported (PR #312), so every public function of the twin has a counterpart | That a note's ranges keep the `1 ≤ first ≤ last` of their pieces; an ingest from a repository whose answers change or fail between reads, which can differ from the twin's; the walks' results (no spec of reachability or numbering); `extend` equals `build`; `find` finds every id; walks need not yield distinct commits; the parsers' outputs beyond those clauses (tested); the codec round trip and the orders `decode` checks (tested); `gitload::load` and `load_from` (on the native `exo_git`, whose `Repo` reads are unconfined) memory safe only; which contributors and ranges a note gives (tested); the queries' answers (no functional spec; tested against the twin, in memory and on disk); the rows `build` and `extend` write, and what `blame` and `pickaxe` answer, symbol rows included (no functional spec; tested). |
| `exo_http` | `parse`, `policy`, the `response` encoders and `NoStream::next` total; the parser cursor stays in the buffer; `parse_request` equals a whole-request spec built from RFC 9112 twins of each line and field rule (`specs/Rfc9112.antt`, `specs/Message.antt`): the same refusal, "not yet", request and `used` count, for every input; `poll_head` and `poll_body` follow that spec, a resumed line scan included, and a pipelined request is parsed as if it came alone; the response encoders and `encode_event` equal their twins; the header accessors that decide keep-alive and `100-continue`, and the port and host checks, equal RFC twins; round trips check the parse twins against the serialize twins apart from the code (`request (request_wire …)` gives back a well-formed request within the limits whose field names are lowercase and values trimmed), chunked bodies included; each error has its status (414, 431, 413, 400); since PR #231: the DNS-rebinding check (an accepted `Host`, and an absolute-form target's authority, name an allowed host), `bearer` (RFC 6750's scheme, with any nonempty text of printable ASCII, spaces and tabs that does not begin or end with a space or tab for a token, as in the twin), `http_date` (RFC 9110's IMF-fixdate, Hinnant's `civil_from_days` proved against the calendar to 9999-12-31) and `source_of` equal their specs; since PR #257 `hosts_served`, `AllowedHost`'s `parse`, `ip` and `authority` (with round trips), the target's parts, `asks_close`, the server's room and wake address, and the small accessors equal their specs too | Which answer, "not yet" or which error, a request outside RFC 9112's grammar gets (the twin's state machine; tested against RFC 9112): an independent grammar pins down which requests are accepted and what is read from them, both ways (the leaf rules since PR #274, every request of the rule read since PR #280, and only those since PR #285); `forget_closed` and the stopper, which depend on other threads; the host reading is the twin's, narrower and looser than RFC 3986's grammar in places, and the absolute-form check is stricter than RFC 9112's; where the twins are looser than RFC 9112 (listed in its NOTES.md, pinned by tests); totality of the server's IO. |
| `exo_inflate` | `#![total]`; buffer bounds; `inflate` agrees with a functional spec of RFC 1951 (stored, fixed and dynamic blocks, canonical Huffman), and the zlib wrappers with RFC 1950; prefix independence; no fuel: every loop ends by a measure, so every stream the spec accepts, with room, is decoded; Adler-32 and CRC-32 equal their definitions; `deflate`'s output decodes to the data at every level, stored blocks (PR #232) or the fixed-code block (PRs #242, #258), and it returns a nonzero length exactly when given the room; since PR #266 the zlib round trip: what `compress` and `compress_to_vec` write, `decompress` and its prefix and `_to_vec` forms give back as the data, given the room; since PR #297 the encoder writes only stored blocks or one fixed-code block, every match within the 32 KiB window and length 258 never as symbol 284 | Which error a stream that the spec rejects gets: `TooSmall` is allowed there too (tested); that the encoder's bytes are the twin's (tested); equality with Rattle's verified `examples/zlib` decoder itself; where the spec follows zlib over the RFC text (HDIST, length code 284, incomplete codes, FDICT, and a match that reaches back past the window the header declares). |
| `exo_json` | Every library function `#[total]`, the parser on any bytes included, with no `#[unconfined]`; drop and clone end; a depth bound; functional contracts for the `Map`, `Value`, `Number`, `From`, builder and decoding accessors, but for those listed as open; compact printing writes the value's spec text byte for byte (only a float's digits left open), with its length bounded by a function of the value, and equal to it without floats; `pointer` follows RFC 6901 as leniently as the twin; map iterators with a model, so a `for` over a map can be total; every mutator but `sort_keys` keeps map keys unique; since PR #233 the parser returns only what a spec of RFC 8259's grammar parses (`specs.Parses`, which says nothing of an object's members when a key repeats), and since PR #260 accepts every text that spec allows (its numbers are finite) within the nesting limit, so `parse(to_string(v)) ≡ Ok(v)` for a value with no float, distinct keys, UTF-8 strings and at most 127 levels | Unique keys of a parsed map and of `from_entries`, `from_lists` and `sort_keys` (tested); functional contracts of `pointer_mut`, pretty printing, `ErrorKind::as_str` and `line_column`; pointwise `From<Vec<T>>`; `Number::as_f64` from 2^63 up (tested); `parse(to_string(v)) ≡ Ok(v)` for floats (no spec of their printed digits; tested); objects with a repeated key do not round trip, here or in the twin. |
| `exo_mcp` | On the native `exo_access`, `exo_http`, `exo_json` and `exo_regex`, with a plain `#![total]` root: the JSON layer total (schema, `$ref` inlining, lint, validator, rules, error bodies and their cut, `negotiate`), the schema recursions bounded by depth; `decode` and the opening decision total; the opening decision equals a spec of the twin's `start`, over `exo_json`'s model of a map, version from `_meta` included; `handle` opens the session on exactly the requests that spec names, gives exactly one answer per request unless the session failed, and never a fatal error for a request; framing scanners total and bounded; the line limit is the spec; over stdio a request to a session that has not failed gets exactly one line and anything else at most one; `LineReader::next` gives a `Whole` line within `max` that ends at its only newline; the HTTP limits total: the lockout table stays within capacity, a line place is granted only within the limit, a refusal names a wait of at least a second, the session caps within bounds; the parse-error words total; over HTTP a request to a session that has not failed gets its one answer (so the `500`s for a missing answer are never sent), a body that is no message gets a 400 with -32700 or -32600, and the header checks, base64, lossy UTF-8 and the exchange body are total | That the spec matches the twin (tested); the answer's id and body; what the JSON layer and the parse-error words compute (no functional contract); that `LineReader::next` gives every line in order, and `serve`; that the lockout and line tables count as the twin does (tested; the decisions are proved); `http.rt`'s glue (sessions, event streams, replay; tested against the reference binary); a byte bound on a response body; running a tool is `#[unconfined]`. |
| `exo_notes` | Every plain function `#[total]`, the index lookups and the loose `Tables` form included; codes and their inverses; `put`/`get` byte round trips; the string table invariant as a ghost field; the header round trip; `symbol_bytes` equals its spec, and `line_span` gives as many lines as its spec; every `Resolver` function; the text functions (tokens, phrases, lines, bm25 scores, the score share); the word index and its run codec (a copy of `exo_text`'s, since a stream could not depend on another stream's native crate), varint reads in bounds; every module plain, on the native `exo_access`, `exo_hash`, `exo_vault` and `exo_write`: `build`, `World` and the vault pass `#[total]`, and loading total but for the five functions that touch the file system, with the rows sealed by the total `Tables::seal`; the vault pass's note, oversize, link, observation and pointer rows equal their specs (`specs/Build.antt`); no counter saturates, each a proved bound, an `Overflow`/`Rows` error where the twin panics or refuses, or (shadow numbers) the twin's own check; `build` calls `exo_write`'s total helpers (PR #213); since PR #248 which writes land and `ignored_writes` exactly, each observation's `write_id`, every pointer row with its resolution, and `Resolver`'s `resolve` and `candidates` exactly their models (with no premise on trimming since PR #313); since PR #269 the write and read rows exactly, and the vaults listed sorted by id; since PR #286 the link rows exactly, fragment text included, and each observation row's dates and validity window; since PR #302 the author rows and each observation's author and shadow, so every row of the vault pass is stated exactly. The observation, write and read rows and `ignored_writes` are stated only when every line of the derived notes that the log names is UTF-8 | The index codec's round trip, `decode (encode i) ≡ Ok i` (see "The main open goals"; tested on the twin's indexes); `seal`'s row rules; the string-section and tables round trips (tested); `line_span`'s line bytes; non-ASCII names in one error text; the scores' bits (tested against the twin); a note whose title and body overflow a `usize`; the word index and run round trips (tested); `build`, `World` and `load_root` against the twin, and the rest of what the vault pass computes (rows from lines that are not UTF-8, and when it returns `Ok`; tested); what the file-system edge reads (`#[unconfined]`; a bound on its reports and the sorted listing only). The gate, the queries and search are in `exo_notes_gate`. |
| `exo_notes_gate` | A second native crate for `exo_notes`'s visibility gate, `#![total]`, on the native `exo_access`, `exo_hash`, `exo_notes`, `exo_text` and `exo_vault` (its own copy of the index codec is gone, so a gate shows only sealed indexes). `decide` is contract 7.3's admission; the gate's views and lookups (`links_into`, `code_reads`, `served_to`, `counts`) return only rows, strings and places of vaults the reach reads, and say which rows; a bound note's bytes hash to its checksum; `word_candidates` returns only notes the reader sees, and `build_words` hands the index only bound notes, each with its own id, title and frontmatter; no way to take the snapshot back out of a gate; the queries `named`, `notes_citing`, `read_set`, `anchors`, `observations` and `supersession_chain` read only through the gate, and every place they return is a shown note or a served place, each string a named column of a visible row or, for an author's chain and owners, a run of one; every observation line answered is of rows the gate shows (its place, author, sources, pointers, anchors and write); `read` answers an admitted place of a note the gate sees, its text a run of that note's bound bytes when they are UTF-8, every anchor a link row of a note at that place, every superseding place shown and every detailed line of a note at that place (PR #179; that a vault has one note per place is `Index::seal`'s rule, not in the contract); every link `links` and `links_walk` answer with starts at a shown note's place, ends at a shown note, a served place or in code at its anchor's columns, and is named, anchored, authored and, in detail, worded from visible rows (PR #229); every search hit is at a shown note's place, authored and worded from visible rows, with its superseding lines shown, and every group key is of a visible row (PR #249, on the native `exo_text`); every query module of the twin is ported; an author's kind, trusts and origin are the row's codes as the twin reads them, and a link's or hit's author is the actor and kind of one visible author row (PR #270); an evidence link's code end is in the repository and at the path that `exo_vault`'s proved `anchor::parse` reads from its read-set row's target (PR #282); since PR #293 every link starts from its line's rows of its kind, and a code end is exactly where its row names (repository, path, lines and symbol, and an anchor link's commit); a name in an error is quoted as the twin built by Rattle quotes it, past ASCII too (PR #323, tested; a newer rustc's Unicode tables print more characters unescaped) | None open. Not claimed: that a view lists everything of its vault; where `bind`'s bytes come from; order; the codec round trip (now `exo_notes`'s open goal); `Index::seal`'s rules; what the word index holds (`exo_notes`'s `WordIndex` has no contracts; tested); the queries' answers beyond their clauses and error messages (tested), such as which lines a filter passes and a chain's order and depths; that `read`'s text is the lines its span names, and the text that `read`, a detailed link or a search hit gives for a note that is not UTF-8 (lossy, no contract; tested); a link's depth and order, when an evidence end's commit is whole, a pinned link's end, and which links a walk finds (tested); a hit's score, order and match, that a search finds every match, and the groups' counts (tested). |
| `exo_pack` | On the native `exo_hash` and `exo_inflate`, indexing, concatenation and inflation are total (the delta walk bounded by fuel); what the pack-header and delta-size parsers accept, they read as their specs do, and the entry-header parser stays in its input; `apply_delta` stays in bounds and gives the declared size; object counts bounded; the index tables' encode/decode round trip (within the format's limits), and `idx::write` is the tables then their SHA-1 | What the entry-header parser reads (tested); that the parsers accept everything the specs do; the full index round trip through the SHA-1 check; agreement with git's formats beyond the bounds (tested). |
| `exo_regex` | Every function from the text of a pattern to its matches `#[total]`, `Regex::new` included: the parser (no recursion; every reading step advances, so each loop has a measure; the pattern limit), the lowering with every class index in range, the compiler building a well-formed program of bounded size, and the matcher in linear time, as a number: `search_counted`'s loop turns are at most `(length text + 1) × (6 × instructions + 3)`, with one thread per instruction; match offsets in range and on character boundaries; soundness: every match reported is a run of the compiled program over the text (`specs.Accepts`); a semantics of patterns (`specs.HirMatches`, `specs.PatternMatches`), and every match reported is one the pattern has: `Regex` keeps its lowered tree, and `compile` reads its program back against it with a proved checker; conversely the compiled program accepts every match of the pattern (`compiled-complete`, PR #235), and the matcher's class lookup finds every member of a class, given sorted ranges, which `compile` checks (PR #251); the pieces of the search's completeness (thread sets as sets, a complete closure, the first-byte skip and anchoring) are clauses (PR #273), and since PR #292 a search that finds nothing from a character boundary means the pattern has no match from there on, for patterns without Unicode word assertions (`compile` checks that the code's assertions follow the tree's), so `is_match`'s `false` means no match; since PR #307 the match found starts at the leftmost boundary any match starts at, for the same patterns; since PR #315 the word characters are pinned to regex-syntax's table (796 ranges, checked by computation), so `\b`, `\B` and the other word assertions are answered exactly; the error type and its text (`Error::text`) plain and total, and the tables and `Debug` impls plain; `==` on the trees (`equal.rt`) plain and total, equal to its spec and proved an equivalence (reflexive, symmetric, transitive, by induction over the trees; PR #211), so only the tests are dialect | That, from its start, the match found ends where the leftmost-first priority of branches and repetitions says; the search's completeness and leftmost start for patterns with Unicode word assertions; that the checker accepts every program the compiler emits (tested; a failure would refuse a pattern, not match wrongly); that regex-syntax's word table is what Unicode 16 says (tested against the twin's, computed from the categories); which tree a pattern parses to (tested); the cost of one loop turn, `reset` and the generation wrap (argued); boundaries restated for `find_iter`; class indices carried into the compiled program; the lowered sets and the Unicode tables against the twin (tested), and the compiled program's instructions and first-byte table (not compared; only its length and its matches are); saturating additions that never saturate (argued); `ClassSet`'s invariant. |
| `exo_rsa` | Every function `#[total]`: `verify_pkcs1v15` and `verify_pss` succeed exactly when RFC 8017's verification says the signature is valid, for SHA-256, SHA-384 and SHA-512, and for PSS with a salt as long as the hash and MGF1 over the same hash; `PublicKey::new` accepts exactly the acceptable keys; the padding checks equal RFC 8017's encodings. It depends on the native `exo_bignum`, `exo_hash` and `exo_sha512` and their specs | None open. Not claimed: that those crates' specs are FIPS 180-4 and modular arithmetic (their own proofs); the reading of the RFC's steps; constant time. |
| `exo_search` | On the native `exo_code`, `exo_git`, `exo_graph`, `exo_regex` and `exo_text`, no Rust twin left outside the tests, and every module plain (only the tests are dialect). `#![total]`: query parsing and text lookups in bounds; `page` equals its spec; `sort_keys` gives the only sorted permutation of the keys, so ranking is deterministic; glob matching equals a recursive spec; the required-literal choice equals its spec; matching total (`match_text`, the passes, `Needle::new`), each expression of a match finding a line; every pass reports only lines the term accepts (`whole_pass` where a match of the compiled program starts, `line_pass` and `required_pass` on a line the program accepts, cut as `next_line` cuts lines), with the line number exact up to `u32::MAX`, where it stays, and `match_text`'s merged lines rise and were reported; ordering, paging, hits, group counts and `score_share` total; compiling (`Matcher::new`, `with_options`, through `exo_regex`'s total `Error::text`) and the in-memory indexing (`text_batch`, `memory_index`) total (PR #217), `CodeIndex`'s hand-written `Debug` too when its source's is (PR #228); `collect` and `search` total over any confined source (PR #255); the needle finds exactly the occurrences of its spellings, the first one from a position, and `None` only when there is none (PR #245); for literal terms every pass is complete, so `match_text` reports exactly the lines a literal occurs in (PR #268); a regular expression run line by line is complete too, for patterns with ASCII word assertions, from `exo_regex`'s completeness (PR #300), and the whole-text pass reports the line of every match start, for the same patterns (PR #314) | That a reported line's match is what the expression means (`exo_regex` proves it of the tree it lowers the pattern to, since PR #175, and not that the tree is the pattern's meaning; this crate's clauses stop at the program); that every line a regular expression matches is reported for the required-literal pass, and for Unicode word assertions; that the whole-text pass gives the lines the line pass would; which terms a merged line names; that a needle's spellings are the case-folding partners (tested); a spec of word breaks; that the repository reads end (plain but `#[partial]`: they call `exo_git` and `exo_code` functions not marked total), and no contract says what a search returns; `group_order` sorted. |
| `exo_sha512` | Total; SHA-512 and SHA-384 equal FIPS 180-4 for every message shorter than 2^125 octets, one-shot and streaming; the byte count is a `u128` wrapping as FIPS 180-4's length field does (the twin's wraps at 2^64 bytes; the two agree below that); `clone` and `default` stated through the traits' `is_clone` and `is_default` | `finalize` is stated by the streaming model, which does not keep the bytes already hashed; streams of 2^125 octets or more are outside FIPS 180-4. |
| `exo_smart` | On the native `exo_tls`: every function `#[total]` but those that use the network, the clock or `TlsError`'s formatting, the stream readers included, for a stream whose own reads end (each retry loop bounded by `MAX_INTERRUPTS`); pkt-line heads, `split_pkt`, `pkt`, `band_of` and the requests equal their specs; `PktReader` keeps each line's framing; `write_request` and `fetch_response`'s sink are one `write_all` per chunk, exact bytes for a `Vec<u8>`; an accepted URL has the text's scheme, a nonempty lowercase host, a port other than 0 and a repository path; percent-decoding equals its spec when it succeeds, and refuses only a bad escape or bytes that are not UTF-8; `redact`, `remove_dot_segments` (RFC 3986 5.2.4) and `resolve_location` equal their specs; the redirect credential rules; `Demux::step` each case in both directions; `demux` gives exactly the band-1 payloads; packs within the limit; `ls_refs` returns at most `MAX_REFS` refs, each with a listable name and, where it has them, ids of 40 lowercase hex digits, and some states of the stream are joined by one successful `write_all` of exactly `request_of` (PR #224), which checks this code but tells a caller nothing of what was sent; each `ls-refs` line it accepts reads exactly as a spec of `split(' ')` and the attributes says (PR #261); `PktReader` states which bytes its reads gave, in std's own `Received` relation, so a `&[u8]` stream's bytes are named (PR #278); the refs `ls_refs_response` returns are, in order, one per data line of the response its reads gave, each as `ref_line_of` reads it (PR #287), and given bytes list at most one list of refs, so for a `&[u8]` body the refs depend only on the body (PR #298) | The bytes a generic stream gives or takes (`⊤` defaults; a `&[u8]` is covered); that the sink gets exactly `pack_of`; that a response `ls_refs_response` refuses is one the spec refuses (the spec lacks the limits and UTF-8); that a parsed URL's host, port and path are the text's (tested); that `ls_refs` writes its request once and nothing else, sent it on, and read its response from, the connection; what `capabilities` returns beyond its clauses; the network, clock and formatting functions stay `#[unconfined]`. |
| `exo_syntax` | Total, every scanner of the twin (Python, Go, Java, C#, C, C++, Ruby, Rust, and JavaScript, TypeScript and TSX since PR #186, the TypeScript type reader's seventeen-function recursion bounded by a depth argument), `iface` (OpenAPI and `.proto`), the manifest readers (`Cargo.toml` with a TOML reader, npm, Go modules, PyPI, XML manifests, gems) and `brace.rt` included (every loop has a measure, every recursion a bound); exact contracts for the nesting limits, routes, manifest kinds, gRPC and HTTP methods and the byte scanners | None open. Not claimed: which rows a scanner emits (tested); a linear bound; `normalized_route` and `signature_text` beyond their bounds; `trim`. |
| `exo_text` | Every module plain Rattle; round trips of ascending id lists, varints (canonical), run files and `CURRENT` files whose numbers are in order, byte for byte, and `CURRENT` canonical; run file names sort as numbers; the set operations equal their twins; paging, digits and the `found` combinators; `rank` total with no NaN precondition on the scores; every function of `plan`, `trigram`, `Batch`, `TrigramIndex` and the store total but the file system's (generic code over `Source` stays confined); `TrigramQuery`'s order written out and proved a total order, equal only on equal queries; in literal and words mode a plan never demands a trigram that a matching text lacks (`accepts_at`, `and`, `or`, `literal`, `limited` and `plan` keep what holds; `query_words` exactly); the query evaluation never drops a document whose postings cover it, and the written-out `Hash` and `Debug` and the derives `exo_search` uses are total (PR #223); a stack of in-memory runs is what its model says (`Run::open` round trip, `Table::find`, `Stack::lookup`, `docs`), so `candidates` is complete for a document the stack's lookups find (PR #256); `RunBuilder` and `Batch` match a batch model, `text_keys` gives the window keys of the folded characters, and a stack of batch runs covers each document whose last word is an `add`, composed by hand for files of at most 2^30 bytes (PR #279); since PR #316 a regex-mode plan never drops a text that matches this crate's own reading of the pattern (`specs/Regex.antt`) | That regex mode's reading of a pattern covers what `exo_regex` matches (argued and tested); `needs_query`; the fold beyond ASCII, so a non-ASCII query's plan is proved for some fold and not named as `fold_str`'s; `accepts` on unfolded text; that `Batch::encode` never fails; anything of an index read from files (`FileSource`'s `holds` is `⊥`); merges; `rank`'s order; `store`'s shadowing and rename protocol; `merge_runs`'s meaning; `verify`. |
| `exo_tls` | No dialect dependency left. The handshake state machine total and equal to its spec; it fails closed and reaches `Connected` only with three passing verdicts; the key schedule equals RFC 8446 over the native `exo_hkdf`; records are sealed and opened as RFC 8439 says, over the native `exo_chacha`; the Finished MAC is checked; the ALPN choice was offered; record and handshake parsing bounded; every function total but the OS edge (entropy, the clock, `connect`); on success the server is authenticated as RFC 8446 sections 4.4.2 and 4.4.3 say, from the Certificate and CertificateVerify bytes (a chain `exo_trust` trusts for the host and `now`, a leaf whose key fits the scheme, its signature over the transcript `exo_x509` verifies), and the key share is the ServerHello's; since PR #218 the ServerHello is a TLS 1.3 one (no repeated extension, supported_versions 1.3, not a HelloRetryRequest), each logged message is a whole handshake message of the type the state machine took, the client's Finished is the RFC's HMAC over the transcript, and the record keys always follow the traffic secrets; since PR #265 the ClientHello body and server name as sent, the bytes recorded as written, the empty certificate context echoed, and KeyUpdates counted (each a `next_traffic_secret` step, then sequence 0) | Constant time; the failure trace on `Err`; that a received KeyUpdate always moves the read side, and the write side exactly when asked (tested); that the bytes recorded as written are those handed to `write_all` (by reading the code), and that they reach the stream; a host of two or more dots only and an empty ALPN name give an empty HostName or ProtocolName, which RFC 6066 and RFC 7301 forbid, as in the twin. |
| `exo_tools` | On 22 native crates, with no dialect crate outside the tests (PR #327). All eight tools run natively, with the helpers they share and the dispatch that cuts and records an answer (PRs #254, #281, #288, #306, #317 to #321 and #326), and so do `sync`, the indexer and the remote polls (PR #322). Total and confined, outside the nine dialect modules: everything in them that does not read the disk, git, the network, the environment or the clock, apart from some pure functions in `shared/` and `search` marked `#[partial]`. Beside them stand the three stages of an earlier port, compared with the twin's on their own, total and confined: `handle` does no IO, request types hold their ranges as ghost fields, and every answer and error text is at most 256 KiB; `run` is total relative to `Executor::execute`. `page` equals its spec. Differential tests run each tool through the native dispatch and the twin's on roots built for them and compare the answers' text, following cursors, with session ids and random names masked; `sync` is compared file by file | No tool's answer has a functional contract, nor does `sync`: that they are the twin's is tested, not proved. The three stages are not what the program runs (`Source` runs the native tools), and their executor in the tests is the twin; between their edges they keep their own JSON arena, printer and schema-pattern matchers; the search plan; that `handle` refuses every argument the schemas and rules refuse (tested). Not reached by a test: a call that starts over because a head moved while it ran, a blame cut at its limit on work, and a merge of code hits across repositories. |
| `exo_trust` | On the native `exo_x509`: `from_pem`, `check_leaf`, `may_issue` and `verify_server` total (the path search has a proved measure); `Ok` from `verify_server` is stated from the bytes: certificates that the server's and the store's DER encode, among them a path of distinct certificates from the leaf to a kept anchor, each named and signed by the one above (RFC 8017 or FIPS 186-5 through `exo_x509`), each below the anchor within the validity window its DER states at `now`, the leaf naming the host exactly as `check_leaf` matches it (`parse_host` equals a spec of dotted IPv4, RFC 4291 IPv6 text and DNS names) | `Err` reasons; `from_file` and `system`, which read the disk (`#[unconfined]`). The anchor's own validity and signature are not checked: an anchor is its subject and key, as in the twin. |
| `exo_vault` | Every function `#[total]`, `parse_note` included, but `Frontmatter`'s `Debug`, with no `#[unconfined]`; the checksum is SHA-256 of the bytes (native `exo_hash`); line ids have 12 characters; every scanner but the relation head matches its pattern spec (DATE, `\b` over a spec of Unicode `\w`, the wiki-link, the stamp, `@effective`, the unsourced marker, the citation tail, the closing date), the `last_*` scanners keeping what `captures_iter` keeps; `NoteDate::parse` equals its spec and returns real dates; `days_from_civil` equals its spec and `civil_from_days` round-trips through it both ways (day counts within 2^47 of 1970, and real dates of years within 2^20 of 0); derived impls total (`#![total(derives)]`); `anchor::parse` equals its spec `parse_anchor` (the token, the commit marker, percent-decoding, the repository id, the fragment; PR #209), with a commit of lowercase hex and line spans of `1 ≤ first ≤ last`; `from_hex` then `to_hex` gives the text back; `split_lines` gives `count_lines` lines, and since PR #243 exactly the spec's lines; `LineAnchors::at(pos)`, at a character boundary, equals `parse` of the rest of the line, whatever was asked before (a ghost invariant on the reader's cache); since PR #271 `NoteDate::text`, `first_day` and `Fragment::as_text` equal specs, through a decimal writer proved to write what `format!` writes; since PR #277 the anchor writers write exactly their specs, and `parse` reads back what the `format_*` functions write whenever the parts can be read back (`Readable`), as `Fragment::from_text` does for a stored fragment's text; since PR #294 `write_scalar` writes a value plain only when it reads back plain, else quoted, on one line, and `parse` reads a block of written `key: value` lines back as the keys' last values, for keys of visible ASCII without `:` that do not start with `#`, `-`, `.` or a quote | `LineAnchors`' cost in increasing order (tested); that `split_lines` of a rendered frontmatter block gives those lines (the parts are stated, the composition is the caller's), and lists, block scalars and comments (tested); that `format_anchor` of a parsed anchor reads back without assuming `Readable`; the relation head's pattern; line ids beyond their length; that the `\w` table is Unicode's (tested at every code point). |
| `exo_x25519` | Field arithmetic modulo 2^255 - 19 with limb bounds; the RFC 7748 ladder; the ladder is scalar multiplication by the clamped scalar on Curve25519 or its twist (`is_mul_result`), the group law's closure, identity, inverses and associativity proved from the formulas (associativity through a complete twisted Edwards model, PR #216); p proved prime by a Pratt certificate through Lehmer's theorem, so `Inverts` holds and every u lifts to the curve or the twist | Constant time (no hypothesis left in the contracts); the certificate check and the polynomial identities' reflective normalizer trust the kernel's native arithmetic on numbers of about 514 bits. |
| `exo_x509` | Every function `#[total]`, with no `#[unconfined]`, on the native `exo_der`, `exo_rsa` and `exo_ecdsa`; `parse` returns what the DER says (version, serial, names, validity times as Unix seconds, key, algorithm, the four decoded extensions) and fails closed; `verify_signature` is RFC 8017 and FIPS 186-5 verification, with no hypothesis left (`exo_ecdsa`'s `verdict` clause); host-name matching equals a byte-level RFC 6125 spec | Completeness of parsing and which error it gives; which algorithms give `None`; that `Verified` and `Refused` exclude each other; policy fields (tested). |
| `exo_write` | A plain root on the native `exo_access`, `exo_hash`, `exo_json` and `exo_vault`, all porting steps done: every library module plain, with the IO in `#[unconfined]` functions; `#[total]`: `chars`, `skeleton`, the path rules, `core` (`plan` included), `insert`, `types`, `resolver`, `logjson`'s reader (every loop measured by what is left to read), `logline`, `authors` (`parse_record` and `render_record` included, PR #227), `observation_line`, `writelog`'s `LineReader`, and every non-IO function of `store` (a write gate of two atomics instead of a waiting lock), `fsio`, `writelog` and `append` (three of them for a caller that may take the scan cache's lock); author records read back what they write, field by field; `author_id`, `implicit_author`, `owners_line`, `Author::actor_name`, `Config::agent` and `Config::legacy_kind` equal their specs, for `exo_notes` (PR #244), and so do `same_author` and `same_fields`, field by field (PR #284); an author record read back is the author, given a well-formed chain and owners, text fields of one line each, no model or harness that is there but empty, a salt of 16 lowercase hex digits or none, and the id of contract 7.5, on `exo_access`'s round trips (PR #267, all but one hypothesis discharged); `skel_of`, `looks_hidden` and `looks_like_sources` equal their specs; an accepted `check_note_path` meets the path rules (safe characters, no empty, `.`, `..` or `-` segment, a `.md` file, no hidden directory, and no `sources` as the first) and is a confined, relative `.md` path; `insert_block` puts in exactly the rendered heading and lines and keeps the bytes around them, and since PR #304 where it puts them and with which flags and line end (`specs.Placed`: frontmatter, fences, the level-2 section, its last non-blank line), through proved copies of `exo_vault`'s line readers and `from_utf8_lossy` (their agreement with the originals tested); `locate` joins the note as given under its base (`inside`): a path that `resolve` proves absolute with no empty, `.` or `..` segment, or the vault's directory as the root names it when nothing is there yet | The IO functions (not total, and with no contract but `locate`'s, `resolve`'s and `entry_at`'s); the author record round trip's text layer (one hypothesis, on `exo_vault`'s frontmatter and line readers, which that crate states in parts since PR #294); that `locate`'s base is the vault and no link leads out (assumed of the OS's `lstat` and `readlink`, and that nothing but exo's writers changes the vault's tree meanwhile; tested); atomic and durable note writes (the library's `rename` and `sync_all` have no such contracts); that the skeleton specs equal the twin's code (tested). |
| `exograph` | A `rattle_binary`. Startup and dispatch total: `program_args` is `drop 1 argv`, `text_args` and `route` equal their specs, dispatch reads at most two words; the exit code is 2 for a usage error it finds itself and for arguments that are not UTF-8, and 0 or 1 for help and the version | None open. Not claimed: the commands and their exit codes, which run in the native `exo_cli` (plain since PR #240, its IO unconfined) with `exo_tools`' `Source` and native tools behind its seam (no crate the program links is a dialect one, PR #327); that 1 means help could not be written; what `main` and `shell` print (compared with the twin, also binary against binary). |

## The main open goals

The table above summarizes them, and each `NOTES.md` has its crate's in full. None is closed
by weakening a contract. Tests against the twin cover much of what is open, not all of it:
none can show constant time, and the notes name the paths and error texts no test reaches.

- **The notes index's codec round trip** (`exo_notes`, open goal 2) is the one property on
  issue #10's list for the notes gate that is not proved: there is no contract
  `decode (encode i) ≡ Ok i`. PR #56 proved a round trip up to the rows for the gate's own
  copy of the codec, and that copy was deleted when the gate moved to `exo_notes`. The
  proof does not carry over, for two reasons that `NOTES.md` sets out: `decode` here ends
  in `Index::seal`, which can refuse and which derives offsets and orders, so the theorem
  needs a model of all of `seal`; and `encode` and `decode` are not tied to a spec of the
  bytes. Proved are the pieces: a `u32` and a `u64` read back, a header reads back when its
  counts give the body's length, and the string table accepts its own parts. Tested: four
  indexes that the twin builds (one empty, one with all nine row types) decode to the
  twin's rows and encode to the same bytes. No test makes indexes at random.
- **The tools' answers** (`exo_tools`): no functional contract says what a tool or `sync`
  returns. The code is total wherever it does no IO, but for the functions its notes list.
- **What reads the disk, git, the network or the clock** is, for the most part, proved free
  of undefined behaviour and no more: it is `#[unconfined]`, often `#[partial]`, and few
  of those functions have a functional contract (`exo_smart`'s requests are among them).
- **`exo_json`**: that a parsed object's keys are unique (`Map::from_entries`, `from_lists`
  and `sort_keys` have no such clause), and `parse(to_string(v)) ≡ Ok(v)`
  for floats, whose printed digits have no contract in Rattle's std.
- **`exo_graph`**: that `build` does not depend on the order of its input is proved up to
  the normalised input, and the last step is argued; which error a refused input gets can
  depend on the order, as in the twin.
- **`exo_git` and `exo_history`**: functional specs of commits, tags, trees, deltas and
  pack lookups, and of the walks and the history queries.
- **`exo_regex`, `exo_search` and `exo_text`**: which end the leftmost-first match has;
  completeness for patterns with Unicode word assertions and for the required-literal
  pass; what a search as a whole returns; that the planner's reading of a pattern covers
  what the engine matches.
- **`exo_syntax` and `exo_code`**: which rows a scanner emits, so also that an incremental
  `update` equals a fresh run.
- **`exo_diff`**: that the hunks are the twin's choice among those that apply.

## Bugs and weak spots that the work exposed

Writing the specs found behavioural defects in two dialect twins. First, `exo_code`'s
incremental `update` reused a record whenever it fit the new path's language and
manifest kind, but the interface and `requirements` readers look at more of the path, so
a later run could keep proto or OpenAPI rows, or `runtime` dependency scopes, where a
fresh run gives none or `dev` (PR #264). PR #291 fixed it in the twin and the port
alike: a record keeps how its path is read (cache format 2), and `fits` compares it. The
root Rust indexer keeps the old behaviour, now pinned by a test and listed in the
repository's `docs/ASSUMPTIONS.md` (PR #295). Second, `exo_tls` sends an empty HostName
for a host of dots only (such as `..`, which `exo_trust` accepts) and an empty
ProtocolName for an empty ALPN name, both of which RFC 6066 and RFC 7301 forbid; the
port keeps both (PR #265). The ports also refuse a few inputs that make a twin panic:
an offset-delta distance that reaches 2^64 - 1 and goes on (`exo_git`, `exo_pack`), a
hand-built integer with a radix outside 2 to 36 (`exo_config`), and counts that
overflow (`exo_notes`; `exo_diff`'s `blame_since` stops with a cut). And one comment is wrong: `exo_vault`'s
twin says an escape that ends the text stands for itself, and its code decodes it (PR #209).

The differential tests agree with the twins on what they compare. They set some things
aside: `exo_pack` compares error variants and not their text, `exo_fetch` drops a doubled
`corrupt: ` that only the twin prints, `exo_mcp`'s error for a schema pattern that does not
compile leaves out the regex error, and `exo_tools` masks session ids, times and random
names. An input that aborts the twin can be tested on the
port alone, as `exo_git` does with the offset-delta distance; some overflows need more
memory than a test has, and no test reaches them. Each `NOTES.md` lists its
crate's deliberate differences. The tests, or a spec, also found defects in the ports, all
fixed: for example in `exo_syntax`'s Ruby scanner and `exo_cli`'s `--for` join (below), in
how `exo_notes` matched a stamp's author, and in how `exo_notes_gate` read a commit of an
odd number of digits.

The work also exposed these weak spots:

- **Run-time guards that only a proof can remove.** The dialect's `push_byte` guard
  (`rattle/rust/crates/exo_hash/src/sha256.rs:91`) and `exo_graph`'s "well formed" comment
  (`csr.rs:384-386`) are both claims that a `.rs` file cannot state. The ports state them as
  ghost fields, proved wherever a value is built. `push_byte` then needs no guard. For the
  graph, `primary()` establishes the fields by checking the arrays at run time, in `build`
  and `decode` alike; that the check never fails on what `build` hands it is argued, not
  proved.
- **A spec can be weaker than the standard and still prove.** In the first
  `exo_rsa` stream, a review of the specs alone found two that were weaker than RFC 8017,
  although the code already behaved as the twin did, and both were strengthened (PR #26,
  "Grok review"). The review of its follow-up found that the spec left out the RFC's limit
  on the hash's input (PR #62). A proof is only as good as its spec. That is why the short
  specs (hex, SHA-256) are written to follow the standard line by line, and are pinned by
  test vectors.
  `exo_http`'s RFC 9112 twins state what both crates accept, and its notes list where
  that is looser than the RFC (asterisk-form with any method, an empty host in
  absolute-form, 400 where 501 is advised for an unknown transfer coding); differential
  tests pin each one.
- **A measure can add behaviour.** `exo_inflate` first stopped with `Invalid` when a
  fuel counter ran out, which gave its loops a decreasing measure the twin does not
  have, and no proof showed that a stream the twin accepts never ran out. Its follow-up
  (PR #119) removed the counter: every loop now ends by a measure of unread bits or
  output room, and `inflate` is proved to agree with a spec of RFC 1951. `exo_pack`'s
  delta walk is still bounded by fuel, and `exo_smart`, `exo_tls` and
  `exo_write` retry an interrupted read at most 2^20 times where the twins retry without
  end. `exo_tls` also fails a connection for good after 4,096 records in a row without
  application data, where the twin has no limit, and after a failed write, where the twin's
  connection stays usable. `exo_diff` became `#![total]` in
  its follow-up (PR #91) by stopping with `Stop::Internal` where the twin would loop
  forever, overflow or panic; its next follow-ups proved the loop checks unreachable and
  removed them (PR #181, and PR #236 for the last, in `Post::next_hunk`, by proving that
  the marks pair up). Two checks stay where the twin overflows: `blame_since` stops at
  2^64 commits, and `line_counts` saturates a sum the twin adds plainly (PR #299 proved
  most of its index and arithmetic fallbacks unreachable).
- **Calling a dialect crate costs totality.** The first streams depended on the dialect
  crates (`//rust/crates/...`), so their callers had to be `#[unconfined]` and not total.
  Follow-ups moved every library to the native crates (the last, `exo_tools`, with PR
  #327), and gained totality or contracts over those crates' specs:
  - `exo_hkdf` proves HMAC and HKDF equal to their RFCs over the native `exo_hash`;
  - `exo_rsa` depends on the native `exo_bignum`, `exo_hash` and `exo_sha512`, so every
    function is now `#[total]`, and verification is proved equal to RFC 8017's for the
    hashes and PSS parameters it takes;
  - `exo_tls` depends on native crates only (`exo_chacha`, `exo_hash`, `exo_hkdf`,
    `exo_trust`, `exo_x25519`, `exo_x509`): its key schedule is proved equal to RFC 8446,
    and its records to RFC 8439;
  - `exo_x509` moved to the native `exo_der`, `exo_rsa` and `exo_ecdsa`, so every function
    is `#[total]`, `parse` is proved to return what the DER says, and `verify_signature`
    is proved equal to RFC 8017 and FIPS 186-5;
  - `exo_trust` moved to the native `exo_x509`, and `verify_server` is total: its `Ok` means
    a path from the leaf to an anchor, read from the DER bytes, with every signature on it
    verified and the leaf naming the host;
  - `exo_pack` moved to the native `exo_hash` and `exo_inflate`, so indexing a pack is
    total, and writing an index is proved to append the tables' SHA-1;
  - `exo_git` moved to the same two, so hashing and inflating a loose object are total;
  - `exo_ecdsa` moved to the native `exo_bignum` and `exo_der`, and verification is proved
    equal to FIPS 186-5, with p and n proved prime (PR #182);
  - `exo_vault` moved to the native `exo_hash`, so `parse_note` is total, and its checksum
    is proved to be the SHA-256 of the note's bytes;
  - `exo_write` moved to the native `exo_access`, `exo_hash`, `exo_json` and `exo_vault`
    under a plain root, so its path rules are total and proved against their specs;
  - `exo_history` reads git through the native `exo_git`, diffs with the native
    `exo_diff` and reads symbols with the native `exo_code` and `exo_syntax`, so only
    its repository reads stay unconfined;
  - `exo_smart` moved to the native `exo_tls`, so its stream readers and `parse_url` are
    total;
  - `exo_mcp` moved to the native `exo_access`, `exo_http`, `exo_json` and `exo_regex`
    under a plain `#![total]` root, so its JSON layer and HTTP checks are total;
  - `exo_code` moved to the native `exo_git`, `exo_graph` and `exo_syntax`, so all but
    its IO edges are total;
  - `exo_fetch` moved to the native `exo_git`, `exo_hash`, `exo_pack` and `exo_smart`,
    so only its network and file functions stay `#[unconfined]`;
  - `exo_search` moved to the native `exo_code`, `exo_git`, `exo_graph`, `exo_regex` and
    `exo_text`, so its matching is total and proved sound against `exo_regex`'s programs;
  - `exo_config` moved to the native `exo_access` and `exo_write`, so all but its five IO
    functions are total;
  - `exo_cli` moved to the native `exo_access`, `exo_config`, `exo_http`, `exo_json`,
    `exo_mcp` and `exo_write`, so its command modules are plain Rattle, and only its
    tests name a dialect crate;
  - `exograph` hands its commands to the native `exo_cli` and takes its default root
    from the native `exo_config`, with the native `exo_tools`' `Source` behind
    `exo_cli`'s seam, which is written in native types, so it links no dialect
    crate, itself or through a library;
  - `exo_notes` moved to the native `exo_access`, `exo_hash`, `exo_vault` and `exo_write`,
    so its index build is total and only its file-system reads stay unconfined;
  - `exo_tools` came last: its three stages moved first, with no `#[unconfined]` or
    `#[partial]` (the executor that reads the index is an impl the caller plugs in, and
    marks its own IO: an impl may carry effects its trait method does not, which shows at
    the call, as with `exo_http`'s `Handler`); then the helpers its tools share, the eight
    tools one by one, and `sync` with the indexer, so that only the tests link the twin;
  - `exo_notes_gate` builds on the native `exo_access`, `exo_hash`, `exo_notes`,
    `exo_text` and `exo_vault`, and its `decide` rests on `exo_access`'s contract.
- **A port function can make what its own reader refuses.** `exo_graph`'s
  `build_with_edges`, which the port adds for callers that link edges themselves, built a
  graph that `decode` refuses when the handed edges repeated a target within a site or
  had a tier outside 2 to 4. Proving `decode(encode(g)) ≡ Ok g` (PR #177) needed that
  check in the type, and the function now returns `TooLarge` there.
- **A port can differ from its twin where no test looked.** `exo_syntax`'s Ruby scanner
  passed its own differential tests, but when the JavaScript and TypeScript port (PR
  #186) read its token soups as Ruby too, the Ruby port's rows differed
  from the twin's on `await \u{2028} ?.foo.bar(baz)`, where a Unicode space comes before the
  `?` (cut down: `..\u{2028} ?.f`). Totality says nothing about
  which rows a scanner emits, so only a differential test on new inputs found it. The
  fix (PR #238) treats a receiver that compacts to `?` as too long, as the twin does,
  and the soup test reads every input as Ruby again. A spec found another:
  `exo_cli`'s `joined_for` wrote ` > ` only after a non-empty part, so `--for "" --for
  x` gave `x` where the twin gives ` > x`; stating it as `join(" > ")` (PR #263) failed
  on that code, and the fix proves.
- **A run-time check can stand in for a proof.** `exo_diff` first proved that its hunks
  rebuild the new text because `checked_diff` ran the proved checker `hunks_apply` and
  fell back to one whole-file hunk; its follow-up proved that the passes' hunks pass,
  and removed the check (PR #283). `exo_config` first proved its depth bound by walking
  the finished table and refusing a deeper one (its follow-ups proved the bound in the
  builder, PR #202, and then that the builder needs no guard at all, PR #221).
  `exo_regex` does the same for its compiler: `compile` reads its program back against
  the pattern's tree with a proved checker, so every match reported is one the pattern
  has, and that the checker never refuses the compiler's code is tested.
- **A port in the dialect proves little.** `exo_write` started as the twin's files renamed
  to `.rt` with `#![dialect(Rust)]`, plus two contracts. Overflow and bad indices stayed
  run-time panics, and its differential tests compared two builds of the same code. Its
  follow-ups (PRs #114, #137, #156 and #165) gave it a plain root and ported every
  module, with the IO left in `#[unconfined]` functions; only its tests, which call the
  twin, stay dialect code.
- **Totality does not cover the stack.** A review of the `exo_json` stream found a
  3000-deep test value that was dropped through recursive `Drop`. The drop is proved to
  end, but deep recursion can still overflow the stack, which kills the process (Rattle's
  `docs/GUIDE.md`). Since PR #93 the printer, `equals` and `sort_all_keys` recurse as
  well. The parser's depth limit bounds that for a parsed value; a value that code builds
  has no such bound.
- **Found while splitting the tree** (phase 1, PR #20): `exo_mcp`'s contract check passed
  silently when its file was missing, and is now a cargo test that fails instead.
  `exo_search`'s repository test skips in a git worktree, so nobody saw that it failed on
  a full clone, where the dialect port's `fold_char` tied with the root's at score 1.0
  and came first. The test now allows that one file before the reference (PR #325).
