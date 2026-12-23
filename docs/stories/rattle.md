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
added a check just after the decoder reads the edge count.

```rust
if n_edges == 7 {
    return Err(DecodeError::Edges);
}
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

That round trip relies on a second promise in the decoder. When I built
the library, the prover stopped at my new return with this open goal.

```text
returns-then-n_edges-eq7-clause-complete
```

The [decoder’s second clause](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_graph/src/codec.rt#L343-L359),
`complete`, says that given the encoded bytes of valid arrays, I have to
succeed and recover all ten arrays. An open goal can mean I owe the
prover a better argument. Here I can [give a counterexample](seven-edges.md#read-the-failure).
One site can legitimately point to seven different symbols. My new
check would turn its valid encoding away.

I removed the check. The build passed again. [Repeat the experiment](seven-edges.md)
to see the failing proof before running a single test.

## What I’d ask about a memory

Suppose I ask for Alice’s notes. “Every note I got was mine to read”
and “I got every note I was allowed to read” sound almost the same until
I get an empty list.

At [Exograph `49129306a`](https://github.com/bigthonk/exograph/tree/49129306ac77f2f51ff7157567289a31d88d95c6), the native
[visibility gate](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_notes_gate/src/gate.rt#L461-L478)
promises that each note returned by `Gate::notes` belongs to the requested
vault and [the caller may read that vault](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_notes_gate/specs/Lib.antt#L86-L103).
The gate reads a sealed index and checks visibility against the caller’s
read list. It [rechecks each row reference it follows](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_notes_gate/NOTES.md#open-goals-and-what-is-not-claimed)
for bounds and vault membership.
**The visibility clause alone leaves room for omissions.**
[Tests compare the listing with the Rust twin](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_notes_gate/src/tests.rt#L547),
but [that version had no completeness clause](https://github.com/bigthonk/exograph/blob/49129306ac77f2f51ff7157567289a31d88d95c6/rattle/rt/crates/exo_notes_gate/NOTES.md#open-goals-and-what-is-not-claimed).

I checked again at `e8d359922`. Now [a second clause](https://github.com/bigthonk/exograph/blob/e8d359922f4ccc53cc096173fd6c3f7d9e9857d1/rattle/rt/crates/exo_notes_gate/src/gate.rt#L463-L471)
requires the whole list of matching rows for one visible vault in that
snapshot. Returning an empty list when Alice has a note there would
break the contract.

I still have to ask how the rows got there. A successful
[`Index::seal`](https://github.com/bigthonk/exograph/blob/e8d359922f4ccc53cc096173fd6c3f7d9e9857d1/rattle/rt/crates/exo_notes/src/rows.rt#L356-L359)
keeps the parts it receives. If I take an existing index apart into
tables and seal those tables again, do I get the original parts back?
[Tests check examples](https://github.com/bigthonk/exograph/blob/e8d359922f4ccc53cc096173fd6c3f7d9e9857d1/rattle/rt/crates/exo_notes/src/differential.rt#L2078).
[The general guarantee is still open at that revision](https://github.com/bigthonk/exograph/blob/e8d359922f4ccc53cc096173fd6c3f7d9e9857d1/rattle/rt/crates/exo_notes/NOTES.md#L598-L601).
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
