# Reproduce the seven-edge failure

*Builder notes for [the Rattle article](rattle.md) · Draft for owner review*

Checked on x86-64 Linux with AVX2, Bazel 9.3.1,
[Exograph `49129306a`](https://github.com/bigthonk/exograph/tree/49129306ac77f2f51ff7157567289a31d88d95c6)
and [Rattle `3237c1496`](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56).
The native library built, the deliberate change failed at
`returns-then-n_edges-eq7-clause-complete` on line 394, and the restored
build and graph tests passed. A failed download, missing compiler or
syntax error does **not** reproduce this result.

Use a [bootstrapped compiler](../../rattle/TOOLCHAIN.md) at that revision.
Set `RATTLE` to the absolute path of the compiler checkout’s inner
`rattle` directory containing `build/rattle`. Run this Bash block from the
Exograph repository root with Git, GNU sed and Bazelisk as `bazel`.
It edits only a temporary export of the pinned source.

```bash
(
  set -eu
  test -x "${RATTLE:?Set RATTLE to the compiler directory}/build/rattle"
  revision=49129306ac77f2f51ff7157567289a31d88d95c6
  scratch=$(mktemp -d "$PWD/graph-proof.XXXXXXXX")
  trap 'rm -rf -- "$scratch"' EXIT
  git archive -o "$scratch/source.tar" "$revision" rattle
  tar -xf "$scratch/source.tar" -C "$scratch"
  cd "$scratch/rattle"
  graph=//rt/crates/exo_graph:exo_graph_rt
  codec=rt/crates/exo_graph/src/codec.rt
  prove_graph() { bazel build --override_module=rattle="$RATTLE" "$graph"; }

  prove_graph
  cp "$codec" ../codec.clean
  sed -i '/^    let n_edges = counts\[5\];$/a\    if n_edges == 7 { return Err(DecodeError::Edges); }' "$codec"
  if prove_graph >../failure.log 2>&1; then
    echo "Unexpected success with the deliberate change" >&2
    exit 1
  fi
  grep -Fo 'goal returns-then-n_edges-eq7-clause-complete' ../failure.log ||
    { cat ../failure.log >&2; exit 1; }

  cp ../codec.clean "$codec"
  prove_graph
  bazel test --override_module=rattle="$RATTLE" "${graph}_test"
)
```

## Read the failure

The [graph invariant](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_graph/src/csr.rt#L139-L206)
allows seven edges. For example, one site can point to symbols 0 through
6 in order, each at tier 2. The offsets are `[0, 7]` and there is one
tier entry per target. With otherwise valid tables, this satisfies
[the edge rules in `Valid`](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_graph/specs/Csr.antt#L277-L297).

[`decodable`](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_graph/src/csr.rt#L917-L930)
establishes `Valid` for a graph’s ten defining arrays. In
[the proof of completeness](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_graph/proofs/Complete.antt),
each early error has to be impossible on their encoded bytes. The new
return would refuse those seven targets. The build stops at that return
without needing a test fixture that happens to hit seven.
On success, [`derived_free`](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_graph/src/csr.rt#L896-L915)
establishes that equal defining arrays determine the rest of the graph.

## Owner review

Cross-check the [graph example](https://github.com/bigthonk/exograph/issues/431)
and [memory guarantees](https://github.com/bigthonk/exograph/issues/434)
before publication. The results here apply to the pinned code and its
contracts. They assume the specifications capture the intended properties
and rely on the [Rattle toolchain](../../rattle/COMPARISON.md#the-three-at-a-glance).
The [fictional handoff](README.md) exercises a separate Cargo build.
