# What happens if the decoder rejects seven edges?

Save a graph and read it back. You should get the same graph, even if it
has exactly seven edges. The [three-line patch](reject-seven.patch) makes
`decode` return `Err(DecodeError::Edges)` as soon as it reads that count.
The native Rattle build fails while proving the decoder, before anyone runs
a test or supplies a graph.

## Run it

Use **x86-64 Linux with AVX2** and a full Git clone of Exograph containing
`503fe14b301b7fe91df2e027bd8007d42bdcda8f`. Stay on the revision with this
example. The script checks out that older commit separately.

You need Bazelisk as `bazel` (the module pins Bazel 9.3.1) and a compiler
bootstrapped from [Rattle's source at the tested revision][bootstrap].
Allow 16 GiB of memory for proofs and 32 GiB and several hours for the
one-time bootstrap. See [TOOLCHAIN.md](../../TOOLCHAIN.md) for setup.
From the Exograph root, if you need a fresh toolchain, run

```sh
(
  set -e
  git clone https://github.com/anthropics/rattle.git ../rattle-toolchain
  cd ../rattle-toolchain
  git checkout --detach 3237c1496bb7566637d2bacf51c67d8c984d4e56
  (cd antt && rustup target add x86_64-unknown-linux-musl)
  cd rattle
  ./bootstrap.sh
)
```

Pass the Rattle **checkout root** (the directory containing `antt/` and
`rattle/`) to the [recipe](reproduce.sh). Use a clean checkout and a compiler
bootstrapped from that revision. The script checks HEAD and tracked changes
but can't tell which sources produced an existing compiler binary.

```sh
bash rattle/examples/graph-proof/reproduce.sh ../rattle-toolchain
```

The script creates a detached Git worktree and a private Bazel output
directory under `$TMPDIR` (default `/tmp`). It builds
`//rattle/crates/exo_graph:exo_graph_rt` three times from the worktree's
`rattle/` directory, applying and reversing the patch only there. It checks
for a clean tracked tree before the last build and removes the temporary
checkout and outputs on exit.

## What to look for

Observed on 2026-12-23 with the revisions above and a warm Bazel cache.

| Decoder | Bazel exit | Evidence |
| --- | --- | --- |
| Clean | 0 | `Build completed successfully` |
| Patched | 1 | `goal returns-then-n_edges-eq7-clause-complete, line 395` |
| Restored | 0 | `Build completed successfully` |

The script succeeds only after recovery. The middle build must exit 1 with
that named goal at line 395. A missing compiler, a failed dependency download or a
failure of the first build means the experiment hasn't run successfully.
Check setup before interpreting any failure. A `.dev` run gives no proof
verdict.

## Why this return fails

1. The [graph invariant][graph] bounds the edge count (`length fwd_dst`)
   below 2³². [`decodable`][decodable] uses the invariant and UTF-8 text to
   establish [`specs.Valid`][valid] for the ten stored arrays. Forward rows
   must have increasing targets in range and one tier per edge. Seven is
   allowed. For example, one site can point to symbols 0 through 6 in order,
   all at tier 2.
2. [`decode`'s `ensures complete`][complete] says that given those valid
   arrays and their exact encoded bytes (including the checksum), the result
   must be `Ok(h)` with the same ten arrays. Every early error return has to
   rule out that input. The sixth header count being seven doesn't rule
   out a valid encoding, and `Err` can't be `Ok(h)`. That's the open goal at
   the new return.
3. [`round_trip`][roundtrip] uses completeness and [`derived_free`][derived]
   (the stored arrays determine the rest) to prove
   `decode(encode(g)) = Ok(g)` for every native `Graph`.

This checks the codec's promise. It says nothing about whether the linker
chose the right edges. The proof applies to this native library target.
Exograph's [release workflow][release] builds with Cargo. Those binaries
and the Rust-dialect twin don't carry this proof.

[bootstrap]: https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/README.md#building-from-source
[graph]: https://github.com/bigthonk/exograph/blob/503fe14b301b7fe91df2e027bd8007d42bdcda8f/rattle/rt/crates/exo_graph/src/csr.rt#L139-L196
[decodable]: https://github.com/bigthonk/exograph/blob/503fe14b301b7fe91df2e027bd8007d42bdcda8f/rattle/rt/crates/exo_graph/src/csr.rt#L917-L928
[valid]: https://github.com/bigthonk/exograph/blob/503fe14b301b7fe91df2e027bd8007d42bdcda8f/rattle/rt/crates/exo_graph/specs/Csr.antt#L277-L297
[complete]: https://github.com/bigthonk/exograph/blob/503fe14b301b7fe91df2e027bd8007d42bdcda8f/rattle/rt/crates/exo_graph/src/codec.rt#L343-L359
[roundtrip]: https://github.com/bigthonk/exograph/blob/503fe14b301b7fe91df2e027bd8007d42bdcda8f/rattle/rt/crates/exo_graph/src/codec.rt#L510-L527
[derived]: https://github.com/bigthonk/exograph/blob/503fe14b301b7fe91df2e027bd8007d42bdcda8f/rattle/rt/crates/exo_graph/src/csr.rt#L901-L915
[release]: https://github.com/bigthonk/exograph/blob/503fe14b301b7fe91df2e027bd8007d42bdcda8f/.github/workflows/release.yml#L100
