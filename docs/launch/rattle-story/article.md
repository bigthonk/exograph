# An empty list passed our proof

*First-person draft for owner review · Not published*

Here is the heart of a function that lists the notes in one vault, a
collection its reader is allowed to see. The real one comes with a
machine-checked proof. In this copy, one line is gone.

```rust
let mut i = 0;
while i < p.notes.len() {
    if p.notes[i].vault == vault.v {
        // deleted: out.push(VNote { id: i as u32 });
    }
    i += 1;
}
out
```

This version walks every note, spots the right ones and does nothing about
them. It always returns an empty list. We ran the proof again, against the
contract this function had before pull request #524. **It passed.**

The proof checker was right. We had asked it the wrong question, or rather
half of the right one. This is a report on the other half, on what it cost
and on what we still can’t claim.

## Does every result belong here?

[Exograph](https://github.com/bigthonk/exograph) is an open-source, pre-alpha
shared memory for people and AI agents. Agents wrote much of its code. They
also ran the experiment in this report and prepared its first draft. I want
to be able to challenge that work with something stronger than another
agent’s opinion.

So we wrote much of Exograph again in
[Rattle](https://github.com/anthropics/rattle), a Rust-like language whose
functions can carry contracts. AnTT, its proof assistant, checks a proof that
the code meets each one. Here is
[the earlier contract](https://github.com/bigthonk/exograph/blob/0daa01b4b08934e288796104a1d8dc4240648cc7/rattle/rt/crates/exo_notes_gate/src/gate.rt#L462-L463)
for the listing.

<!-- excerpt 0daa01b4b08934e288796104a1d8dc4240648cc7 rattle/rt/crates/exo_notes_gate/src/gate.rt 462-463 -->
```rust
pub fn notes(&self, vault: VVault) -> Vec<VNote>
    ensures { specs.all (λ x. specs.NoteOf self.now x.id vault.v) result }
```

In words, every note in the result belongs to this vault, and it is a vault the
caller may read. That’s worth proving. It’s the clause that stops a listing
from leaking somebody else’s note.

But it only speaks about the notes that come back. When none do, it promises
nothing, neither that the vault is empty nor that the caller may read it.

## Did we miss anything?

The second direction starts from the table and asks about the result.
[Pull request #524](https://github.com/bigthonk/exograph/pull/524) added
[two clauses](https://github.com/bigthonk/exograph/blob/c6a0cb7d1b5d4e003fa97a8317cde922213b3c93/rattle/rt/crates/exo_notes_gate/src/gate.rt#L464-L472).

<!-- excerpt c6a0cb7d1b5d4e003fa97a8317cde922213b3c93 rattle/rt/crates/exo_notes_gate/src/gate.rt 464-472 -->
```rust
pub fn notes(&self, vault: VVault) -> Vec<VNote>
    ensures { specs.all (λ x. specs.NoteOf self.now x.id vault.v) result }
    ensures complete {
        specs.Visible self.now vault.v →
        result ≡ specs.notes_from vault.v 0 (specs.parts self.now).notes
    }
    ensures member {
        (id : ℕ) → specs.NoteOf self.now id vault.v → specs.In result (record { id = id })
    }
```

`complete` says that for a vault the caller may read, the result is exactly the
list of matching rows, in table order. `member` is a weaker consequence that
callers can use directly. Any note of a vault you may read is in the result. It
says nothing about order or repeats, which `complete` settles.

[`notes_from`](https://github.com/bigthonk/exograph/blob/c6a0cb7d1b5d4e003fa97a8317cde922213b3c93/rattle/rt/crates/exo_notes_gate/specs/Lib.antt#L107-L112)
is the specification. It is four lines long. A person has to read those four
lines, and the definitions around them, and agree that they mean “the notes of
this vault”.

Delete the same line under the new contract and the build stops.

```text
error: `gate-impl-Gate-notes` has goals that its tactic doesn't prove
    goal loop-i-preserved, line 480 : gate-impl-Gate-notes.loop-i …
```

An open goal can also mean that the code is fine and the proof needs a better
argument. Here there is a counterexample. Take a readable vault with one note.
The contract wants a list of one, and this function returns none.

We tried a sneakier mistake as well, a listing that stops collecting after its
first match.

| Listing | Earlier contract | Current contract |
| --- | --- | --- |
| As written | accepted | accepted |
| Always empty | **accepted** | rejected |
| First match only | **accepted** | rejected |

Ordinary tests did catch the empty list. We compare this listing with a second
implementation, and 13 of the component’s 28 tests at that revision fail when
it returns nothing. Tests try the cases somebody thought of. The new clauses
cover every table the function can be handed.

## Try it without a proof assistant

You can see the gap in [a small Rust program](listing.rs). It checks
both directions on one small table, where vault 7 owns two of four rows. You
need Rust 1.85 or later.

```sh
rustc --edition 2024 listing.rs -o listing && ./listing
```

```text
listing            all_belong  none_missing
every_match        true        true
always_empty       true        false
first_match_only   true        false
ignores_the_vault  false       true
```

This tests one table and proves nothing. It does show how to look for the
gap. If you can write a wrong function that gets `true` in every column you
have, you are missing a column.

## What the listing can’t know

The listing reads a **sealed snapshot**, a fixed index handed to it earlier.
“Every note” means every matching row in that snapshot, for one vault the
caller may read. The proof doesn’t say

- whether a note you edited a moment ago made it into the snapshot;
- whether the caller was offered every vault they may read;
- whether a search finds every relevant note;
- whether the person who wrote a note was right.

Our [notes on what isn’t claimed](https://github.com/bigthonk/exograph/blob/c6a0cb7d1b5d4e003fa97a8317cde922213b3c93/rattle/rt/crates/exo_notes_gate/NOTES.md#open-goals-and-what-is-not-claimed)
for this one component run to about a hundred lines. Read them before the list
of what is proved.

## Three programs share the name

| | What it is | What stands behind its listing |
| --- | --- | --- |
| **Release 0.1.0** | The [original Rust program](https://github.com/bigthonk/exograph/releases/tag/v0.1.0) | Tests |
| **Portable Rust** | A [rewrite in Rattle’s Rust dialect](https://github.com/bigthonk/exograph/tree/c6a0cb7d1b5d4e003fa97a8317cde922213b3c93/rattle/rust), which ordinary Cargo builds | Tests. Rattle can also build it and check it for undefined behavior. The dialect has no contracts |
| **Native Rattle** | A [second rewrite](https://github.com/bigthonk/exograph/tree/c6a0cb7d1b5d4e003fa97a8317cde922213b3c93/rattle/rt) with contracts, checked by AnTT | Tests, and the proof in this report |

**The proof covers the last row and stops there.** It doesn’t carry over to the
binary you can download or to anything Cargo builds. The code isn’t even the
same. Native Rattle scans the note table. The portable version
[builds its result from a precomputed range](https://github.com/bigthonk/exograph/blob/c6a0cb7d1b5d4e003fa97a8317cde922213b3c93/rattle/rust/crates/exo_notes/src/gate.rs#L525-L536).
We give both the same inputs and compare their answers. When they disagree we
have something to investigate. When they agree we have learned about those
inputs.

<!-- SLOT 571-A (optional, one sentence, may stay empty): measured speed of the
packaged portable build against the original, once issue #571 has published it.
Name the revision and the machine. It measures the portable build, so it says
nothing about native Rattle or the proof. -->

## What we pay for this

The trade is portability. Our proved builds need x86-64 Linux with AVX2 and a
compiler that takes hours to bootstrap. I want Exograph to run on an Apple
silicon laptop with nothing more than Cargo. So we keep two implementations,
and the one that is easy to run is the one without the proof.

The second one isn’t cheap. At the revision below the native code is about
187,000 lines without its tests, and its specifications and proofs add another
181,000. Closing the gap in this one listing changed 157 lines across seven
files, and none of them changed what the function does when it runs.

The place I most want a proof is the code that decides who may see what.

## What we ran, and what is still open

We checked Exograph at [`c6a0cb7d1`](https://github.com/bigthonk/exograph/tree/c6a0cb7d1b5d4e003fa97a8317cde922213b3c93)
with Rattle at [`3237c1496`](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56).
All 37 native crates build with their proofs checked, the program that uses this
listing included, and all 74 test targets of the two rewrites pass. The
[recorded run](proof-report.json) names its exceptions, unproved test modules in
four crates of the portable version.

No proof goal is open in the listing’s own component. Plenty is open around it.
No contract says that search finds exactly the right matches or ranks them
well. Nothing yet proves that the [whole note index](https://github.com/bigthonk/exograph/blob/c6a0cb7d1b5d4e003fa97a8317cde922213b3c93/rattle/rt/crates/exo_notes/NOTES.md#open-goals)
survives being saved and read back. The answers our tools finally give are
tested, not proved.

Then there is the ground we stand on. Rattle’s authors call it a
[research preview](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/README.md),
unmaintained and not security audited. Its
[threat model](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/THREAT_MODEL.md)
lists what you have to trust, including AnTT itself and the step that turns
source code into the form the proofs are about. It lists known holes too. Read
it before you rely on any of this. Anthropic publishes Rattle. This is a
user’s report, and it speaks only for Exograph.

## Run it yourself

On x86-64 Linux with a [bootstrapped Rattle checkout](https://github.com/bigthonk/exograph/blob/c6a0cb7d1b5d4e003fa97a8317cde922213b3c93/rattle/TOOLCHAIN.md),
[one script](reproduce.sh) builds all six cells of the table above. Run it from
a full clone of Exograph’s `main` branch. The script is newer than the two
revisions it checks out and tests.

```sh
bash docs/launch/rattle-story/reproduce.sh "$RATTLE_CHECKOUT"
```

You don’t need Rattle to use the idea. Take a property you already test,
something like “no result is forbidden”. Write the laziest function that
satisfies it. **What would your tests say about an empty list?**
