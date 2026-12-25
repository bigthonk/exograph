# An empty list passed our proof: a field report on Rust and Rattle

I work on [Exograph](https://github.com/bigthonk/exograph), an open-source,
pre-alpha shared memory for people and AI agents. Much of it is written twice,
once in portable Rust and once in [Rattle](https://github.com/anthropics/rattle),
a Rust-like language with contracts and a proof assistant called AnTT.

Our earlier contract for listing a vault said this. Every returned note belongs to
the requested vault, which the caller may read. We deleted the `push` from the
loop, so the function always returned an empty `Vec`. The proof passed, as it
should. When nothing comes back the contract promises nothing, neither that the
vault is empty nor that the caller may read it.

[A later change](https://github.com/bigthonk/exograph/pull/524) added the other
direction. For a vault the caller may read, the result is exactly the matching
rows of the snapshot, in order.

| Listing | Earlier contract | Current contract |
| --- | --- | --- |
| As written | accepted | accepted |
| Always empty | accepted | rejected |
| First match only | accepted | rejected |

**What it doesn’t cover.** The proof is about one function and one sealed
snapshot. Search is a separate question, and still open. It applies to the native
Rattle code only, so neither the 0.1.0 release nor the Cargo-built rewrite
inherits it. Those rely on tests. The native code has tests as well, which
compare it with the portable version, and they did catch the empty list.

**What it costs.** Proved builds need x86-64 Linux with AVX2 and a compiler that
takes hours to bootstrap. We want people to build with plain Cargo on a laptop,
so we maintain two implementations. Rattle itself is a research preview,
unmaintained and not security audited, and its threat model lists known holes.

AI agents write much of this code. They also ran the experiment and prepared the
first draft of the report. The [full report]({{ARTICLE_URL}}) has the
contracts, pinned sources, the six-build reproduction script and a small
`rustc`-only model of the gap.

I’d like to hear how others look for the missing half of a specification. Do you
write deliberately wrong implementations, or is there something better?
