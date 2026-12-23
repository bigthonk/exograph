# Why I made a graph decoder reject seven edges

*First-person draft for owner review · Native Rattle experiment*

I wanted to know if I could make a decoder reject a perfectly good file
and still keep its promise. The answer depended on which end of the
round trip I started from.

Take Exograph’s code graph. An edge can connect a reference in a file to
the symbol it names. I want to save that graph as bytes and read it back.
In [Rattle](../RATTLE.md) I can write a promise into a function’s contract
and ask the proof assistant, AnTT, to check it during the build. Here’s
[the first promise](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_graph/src/codec.rt#L332-L342)
the decoder makes.

> If I accept these bytes, writing the graph I return will give you those
> same bytes.

I tried to break it. In a disposable copy of the native Rattle rewrite, I
added one line just after the decoder reads the edge count.

```rust
if n_edges == 7 { return Err(DecodeError::Edges); }
```

Seven was arbitrary. I could hand this decoder a perfectly good graph
with seven edges and it would refuse to read it. Yet the promise above
would still hold. It only says something about the bytes I accept.
I could reject **everything** and keep it.

## The promise that caught me

I need to start with a graph. If I write it out and read it back, I must
get that graph back. For every native `Graph`, the
[round trip](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_graph/src/codec.rt#L510-L526)
has to return `Ok(graph)`.

The proved build failed at my new return. The name of the open goal
tells me which promise I broke.

```text
returns-then-n_edges-eq7-clause-complete
```

The [decoder’s second clause](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_graph/src/codec.rt#L343-L358),
`complete`, says that given the encoded bytes of valid arrays, I have to
succeed and recover all ten arrays. Seven is a legal count. I have no
way to justify returning an error just for that count.

I removed the line. The build passed again. [Repeat the experiment](seven-edges.md)
to see the failing proof before running a single test.

## What I’d ask about a memory

Suppose I ask for Alice’s notes. “Every note I got was mine to read”
and “I got every note I was allowed to read” sound almost the same until
I get an empty list.

At the [revision I checked](seven-edges.md), the native
[visibility gate](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_notes_gate/src/gate.rt#L461-L478)
promises that each note returned by `Gate::notes` belongs to the requested
vault and [the caller may read that vault](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_notes_gate/specs/Lib.antt#L86-L103).
The gate relies on the caller’s read list and a sealed index.
**That clause leaves room for omissions.**
[Tests compare the listing with the Rust twin](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_notes_gate/src/tests.rt#L547),
while [completeness remains open](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_notes_gate/NOTES.md#open-goals-and-what-is-not-claimed).

Even within storage I have to be precise. If I take a note index apart
and seal its tables again, do I get the same parts back?
[Tests check examples](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_notes/src/differential.rt#L2078).
[The general guarantee is open](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_notes/NOTES.md#open-goals).
The graph proof covers a different data structure.

The [three builds](../RATTLE.md) matter here. The v0.1.0 archives and
the walkthrough’s Cargo build use the original Rust implementation.
The portable Rust rewrite has its own tests. I ran the proof on the
separate native Rattle library. None of these checks can turn an
assistant’s hunch into a person’s stated reason.

[Run the offline demo](../../demo/README.md#try-a-handoff-offline) or
[watch it with captions](README.md). In this fictional handoff, find
Alice’s correction, then open the checklist that Scout cited. Would
you put the review down as Alice’s reason for changing the date?
