# Reproduce the seven-edge failure

*Builder notes for [the Rattle article](rattle.md) · Draft for owner review*

Use a full Exograph clone containing the
[graph example as tested](https://github.com/bigthonk/exograph/tree/283dd4c9a873cd6c1f512c0ab0315f929b54f5a9/rattle/examples/graph-proof)
and its pinned base, [`503fe14b3`](https://github.com/bigthonk/exograph/tree/503fe14b301b7fe91df2e027bd8007d42bdcda8f).
The native build needs x86-64 Linux with AVX2, Bazelisk (Bazel 9.3.1)
and a [bootstrapped compiler](../../rattle/TOOLCHAIN.md) from
[Rattle `3237c1496`](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56).
Allow 16 GiB of memory for proofs and 32 GiB for a fresh bootstrap.
From the Exograph root, set `RATTLE_CHECKOUT` to the clean compiler checkout
containing both `antt/` and `rattle/`. Stay on the revision with the script.

```sh
bash rattle/examples/graph-proof/reproduce.sh "$RATTLE_CHECKOUT"
```

The script checks the compiler checkout’s revision and tracked changes.
It cannot tell which sources produced an existing compiler binary.
It creates a temporary worktree and builds `//rt/crates/exo_graph:exo_graph_rt` three times.
It removes the worktree and its private Bazel output on exit.
The run below used a shared disk cache and two Bazel jobs. We did
not time a cold build.

| Decoder | Observed on the builder |
| --- | --- |
| Clean | Build passed. |
| With the three-line rejection | Bazel exited 1 at `goal returns-then-n_edges-eq7-clause-complete, line 395`. |
| Patch reversed | Build passed again. |

A missing compiler, a failed download or a syntax error does **not**
reproduce this result. Look for the named goal and a successful recovery.

## Read the failure

The [graph invariant](https://github.com/bigthonk/exograph/blob/503fe14b301b7fe91df2e027bd8007d42bdcda8f/rattle/rt/crates/exo_graph/src/csr.rt#L139-L206)
allows seven edges. Take a graph with one site and at least seven
symbols. Let the site point to symbols 0 through 6 in order, each at
tier 2. The offsets are `[0, 7]` and there is one tier entry per target.
With otherwise valid tables, this satisfies
[the edge rules in `Valid`](https://github.com/bigthonk/exograph/blob/503fe14b301b7fe91df2e027bd8007d42bdcda8f/rattle/rt/crates/exo_graph/specs/Csr.antt#L277-L297).

[`decodable`](https://github.com/bigthonk/exograph/blob/503fe14b301b7fe91df2e027bd8007d42bdcda8f/rattle/rt/crates/exo_graph/src/csr.rt#L917-L930)
establishes `Valid` for a graph’s ten defining arrays. In
[the proof of completeness](https://github.com/bigthonk/exograph/blob/503fe14b301b7fe91df2e027bd8007d42bdcda8f/rattle/rt/crates/exo_graph/proofs/Complete.antt),
each early error has to be impossible on their encoded bytes. The new
return would refuse those seven targets. The build stops at that return
without needing a test fixture that happens to hit seven.
On success, [`derived_free`](https://github.com/bigthonk/exograph/blob/503fe14b301b7fe91df2e027bd8007d42bdcda8f/rattle/rt/crates/exo_graph/src/csr.rt#L895-L915)
establishes that equal defining arrays determine the rest of the graph.

## Owner review

Before publishing in the first person, rerun the example and confirm
the wording against the [earlier table of memory guarantees](https://github.com/bigthonk/exograph/blob/3ae795bfe6be4694cd0e89d692dff12ed1e2fbc5/rattle/assurance/README.md)
and the article’s later listing and seal contracts at `e8d359922`.
The graph source at the script’s base matches the article’s
[`49129306a` snapshot](https://github.com/bigthonk/exograph/tree/49129306ac77f2f51ff7157567289a31d88d95c6).
The [comparison table](../../rattle/COMPARISON.md#the-three-at-a-glance)
lists the compiler, proof assistant, library contracts, tests and
specifications under “What stays trusted”.
The codec proof cannot say whether the linker chose the right edges. The
[fictional handoff](README.md) exercises a separate Cargo build.
