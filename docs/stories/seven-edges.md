# Reproduce the seven-edge failure

*Builder notes for [the Rattle article](rattle.md) · Draft for owner review*

Use a full Exograph clone containing the
[graph example](https://github.com/bigthonk/exograph/tree/6bcee0ffe04b2d771a7d8c995c89e587a8c49ba7/rattle/examples/graph-proof)
and its pinned base, [`503fe14b3`](https://github.com/bigthonk/exograph/tree/503fe14b301b7fe91df2e027bd8007d42bdcda8f).
The native build needs x86-64 Linux with AVX2, Bazelisk (Bazel 9.3.1)
and a [bootstrapped compiler](../../rattle/TOOLCHAIN.md) from
[Rattle `3237c1496`](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56).
From the Exograph root, set `RATTLE_CHECKOUT` to the checkout containing
both `antt/` and `rattle/`. Stay on the revision with the script.

```sh
bash rattle/examples/graph-proof/reproduce.sh "$RATTLE_CHECKOUT"
```

The script checks the compiler checkout revision, creates a temporary
worktree and builds `//rt/crates/exo_graph:exo_graph_rt` three times.
It removes the worktree and its private Bazel output on exit.

| Decoder | Observed on the builder |
| --- | --- |
| Clean | Build passed. |
| With the three-line rejection | Build failed at `goal returns-then-n_edges-eq7-clause-complete, line 395`. |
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
the wording against the [memory guarantees](https://github.com/bigthonk/exograph/pull/528).
The graph source at the script’s base matches the article’s
[`49129306a` snapshot](https://github.com/bigthonk/exograph/tree/49129306ac77f2f51ff7157567289a31d88d95c6).
The proof relies on the [compiler, proof assistant and specifications](../../rattle/COMPARISON.md#the-three-at-a-glance).
It cannot say whether the linker chose the right edges. The
[fictional handoff](README.md) exercises a separate Cargo build.
