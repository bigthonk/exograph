# Exograph

[![crates.io](https://img.shields.io/crates/v/exograph.svg)](https://crates.io/crates/exograph)
[![CI](https://github.com/bigthonk/exograph/actions/workflows/ci.yml/badge.svg)](https://github.com/bigthonk/exograph/actions/workflows/ci.yml)

**The model is one node.**

What would happen if we put as much thought into the way people, software and AI
learn from one another as we put into making a single model smarter?

Exograph is an open-source memory system for people and AI agents. It connects
decisions to their authors, supporting evidence and the code they concern. You
can run it locally or [host it yourself](docs/GUIDE.md#the-eight-tools) in preview.

**[Install](#install)** · [The mission](docs/WHY.md) ·
[Building Exograph with Exograph](#building-exograph-with-exograph) · [Why Rust and Rattle](#why-rust-and-rattle) ·
[For AI agents](#for-ai-agents) · [Example](#try-a-handoff-without-installing) ·
[Compare 11 systems](#does-it-work) · [Limits](#limits)

Pre-alpha · macOS and Linux · Apache-2.0

## The mission

**Build a shared memory that helps people, deterministic software and AI agents
think together, while leaving people in control of what they share.**

A team knows things no single member knows. Ask whether a release can go out.
An engineer remembers why it was held. A test suite can tell you which build
passed. An agent can find the original decision and compare it with the result.

Suppose the decision was *“Wait for the upgrade test, then ask me for approval.”*
The test passes. What should the agent do?

Ask for approval. A green test changed what the team knew. Only the engineer
could change what the agent was authorized to do.

I want to design the connections that let a group make distinctions like that,
even as its members, models and software change. [Why I'm building Exograph](docs/WHY.md)
explains the larger experiment.

## Building Exograph with Exograph

Here's a real mistake from this repository, with its sources.

1. **The claim.** The review record of [pull request 497](https://github.com/bigthonk/exograph/pull/497)
   says that no round was clean, and that rounds 36 to 48 had no blockers.
2. **The question.** A second AI agent read a summary of that review as a contradiction.
   Its own words aren't public, so this is retold.
   [Issue 591](https://github.com/bigthonk/exograph/issues/591) names the review, and
   [a draft of our mission essay](https://github.com/bigthonk/exograph/blob/e91a856eaad37faf3fd31110b0cad1e451332466/docs/WHY.md?plain=1#L14-L16)
   took the agent's side.
3. **The source.** [Round 47](https://github.com/bigthonk/exograph/commit/035f178e0b91f4c6bc33305910c8c5f959c9f254) had
   problems to fix and no blocker. Both statements were true.
4. **The correction.** [One commit](https://github.com/bigthonk/exograph/commit/f47ab336bc52090a0a9853b0dd2b0bc744f8cd0c)
   rewrote that passage before the draft was merged. CI passed on it. No CI job judges whether an essay is right.

The full story is a page, `site/building/index.html` ([about it](site/building/README.md)).
It says who did what, what the automated checks covered and what the public record can't
show. It needs no install: open it from [a copy of this repository](#try-a-handoff-without-installing).

## What works today

Connect several tools to the same memory through the [Model Context Protocol](docs/GUIDE.md#the-eight-tools).
A new agent can look up a decision without seeing the conversation that produced it.

- **Follow a claim.** See who recorded it, who they acted for, whether it was
  stated or inferred, and what sources the author cited.
- **Follow a correction.** Keep the earlier statement, the line that replaced it
  and the dates that tell you which applied when.
- **Check the code.** Link a note to a function at a specific commit and check
  whether the indexed code has changed since.
- **Choose where memory lives.** Keep portable Markdown files on your computer
  or run a server with credentials and separate vaults for people, teams and agents.
  The self-hosted preview requires you to provide transport security.

Exograph only knows what participants record or index. It can't see your other
chats, establish that an observation is true or determine who in the world has
the answer. Those boundaries matter to the [design](docs/ARCHITECTURE.md).

## Why Rust and Rattle

I expect the working memories of busy teams to grow by several orders of magnitude
over the next year. That's a design bet. We don't have a representative survey
of what teams store today.

Here's why I'm betting on it. One decision might occupy a sentence. Keeping
enough context to check it can mean retaining hundreds of observations, revisions,
test results, code references and records of what different agents saw. They
keep arriving while other agents are reading.

**The operation I care about is the first read after a correction.** In a
[portable Rust experiment](eval/memory_scale/results.md) with 100,000 notes and
two connected readers, a repeated search took 0.95 seconds at the median.
The first search after one append, before background sync, took 3.72 seconds at the median. Both readers saw the new line every time,
but each reloaded the vault. That's too much work for one changed note.

Rust gives us control over how much we read, allocate and copy. We can measure
those costs directly. The hard part is making updates cheaper while preserving
what each reader is entitled to see.

**AI agents write much of this code.** I want to be able to challenge their work
with something stronger than another agent's opinion. Take a simple requirement
like “list the notes in this vault.” A function that always returns an empty list
never leaks a note. It also fails its job. I want us to state and check both halves
of that requirement.

[Rattle](docs/RATTLE.md) is a programming language with a Rust dialect and
a proof assistant called AnTT. In native Rattle we write down what a function
must do, state the assumptions it relies on and have AnTT check a proof against
the code. That leaves a very human job. Did we ask it to prove the right thing?

Our first vault listing proof established that
every returned note belonged to the visible vault. The empty list would have
passed. [A second proof](rattle/assurance/README.md) established that every
matching row was returned for that vault in the sealed snapshot. Search still
has its own open questions about completeness.

We develop two implementations side by side.

| Implementation | What it gives us |
| --- | --- |
| [Portable Rust](rattle/rust/) | Ordinary Cargo builds for macOS and Linux. The shared Rust dialect also builds under Rattle, which can check it for undefined behavior. |
| [Native Rattle](rattle/rt/) | Explicit contracts and machine-checked proofs about selected behaviors. Each component documents its assumptions and remaining proof goals. |

**Why keep Rust?** The [Rattle toolchain we use](rattle/TOOLCHAIN.md) needs
x86-64 Linux with AVX2. People should be able to run Exograph on an Apple silicon
laptop without a proof environment. Keeping both implementations also lets us
feed them the same inputs and investigate any disagreement.

**What can you trust?** A proof applies to the implementation, assumptions and
property it covers. Differential tests can find discrepancies between the two
implementations. Agreement on test cases does not transfer a proof to the Cargo
binary. And a proof about listing notes says nothing about whether the author of
a note was right.

The original Rust implementation shipped in 0.1.0 and remains in `src/` as a
compatibility reference during the transition. Its release binaries carry none
of the native proofs. See the [proofs and open questions](rattle/assurance/README.md),
[implementation comparison](rattle/COMPARISON.md) and [compatibility fixtures](fixtures/compat/README.md).


## For AI agents

Before asking your user to repeat a decision, check the history they chose to share.

1. Call `status` to check your identity, accessible vaults and indexed repositories.
2. Use `search` to find the decision and `read` to check the original lines, their
   authors and any corrections. If the evidence conflicts, say so.
3. Follow `links` to supporting notes or code. For a claim about an implementation,
   verify the pinned revision and check whether it still applies.
4. When authorized, use `note_append` to record a durable finding in the intended
   vault. Attribute the user's decision separately from your inference. Cite what
   supports each claim, leave out secrets and read back the result.

A note provides context. It cannot grant permission to take an action.
See the [tool schemas](docs/contract/tools-v2.json) and [access rules](docs/CONTRACT.md).

## Install

```sh
curl -fsSL https://github.com/bigthonk/exograph/releases/latest/download/install.sh | sh
~/.local/bin/exograph init
```

You need macOS or Linux on a 64-bit Intel, AMD or Arm machine, `curl` and `git`. `init`
makes your memory, in `~/exograph` by default, connects it to whichever of Claude Code,
Claude Desktop, Cursor and Codex you have, and prints the result for each. One that
already has a server named `exograph` is left as it is, except that 0.1.0 replaces Codex's
([what to do](docs/GUIDE.md#set-up-for-one-person)). If the installer says `~/.local/bin` is not on
your `PATH`, add it as shown there. Homebrew and cargo are covered in the
[guide](docs/GUIDE.md#install).

### Your first prompt

Restart an assistant that `init` listed as registered, then tell it something:

> Remember in Exograph: Kestrel launches on Thursday 2027-06-03.

Say "Exograph": asked only to "remember", Claude Code used its own built-in memory when we
tried it. Your assistant may ask you to allow the tool. Then pick either route:

- **One assistant:** start a new session and ask *When does Kestrel launch? Check
  Exograph.*
- **Several:** restart another registered one, and ask it the same thing.

### Add your code

Exograph can also index your repositories, so that a note can point at the code it is about
and any assistant can search both. In a source build:

```sh
cd my-project && exograph repo add .
```

Running servers take it up without a restart: within seconds, or once the repositories they
are busy with are done. For 0.1.0, which does not have
the command, and for what is indexed, see the [guide](docs/GUIDE.md#add-your-code).

## The handoff

> **You, in Claude Code:** Remember in Exograph: Kestrel launches on Thursday 2027-06-03.
>
> **You, in a second session:** Update Exograph: Kestrel now launches on Friday
> 2027-06-04, not Thursday.
>
> **You, in Codex, which saw neither:** When does Kestrel launch, who said so, and did it
> change? Check Exograph.
>
> **Codex:** Kestrel launches **Friday, June 4, 2027**.
> - **Who said so?** Alice, according to a user statement recorded by Claude Code on
>   December 23, 2026.
> - **Did it change?** Yes. The original date was Thursday, June 3, 2027. It was
>   explicitly superseded that same day, moving launch back one day.
>
> **Source:** Exograph `person/alice/kestrel.md`, lines 12–13. Both entries are marked as
> user-stated, without independent supporting sources.

*A real run of 0.1.0 on 2026-12-23, with an invented person and project. A new Claude Code
session, asked the same question, also gave Friday, the user's statement and the replaced
date.*

## What is on your disk

This is the note behind the handoff, `~/exograph/vaults/person/alice/kestrel.md`:

```markdown
- [decision] Kestrel launches on Thursday 2027-06-03. #stated (by:claude-code@a13f49c0 2026-12-23) (unsourced - owner fiat, Said by the user in a Claude Code session on 2026-12-23) (2026-12-23)
- [supersedes] @effective:2026-12-23 Kestrel launches on Friday 2027-06-04, not Thursday 2027-06-03. Replaces [[Kestrel#^ba042e904758]] #stated (by:claude-code@a13f49c0 2026-12-23) (unsourced - owner fiat, Said by the user in a Claude Code session on 2026-12-23) (2026-12-23)
```

The correction points at the line it replaces, and the old line stays. Each line says who
wrote it (here Claude Code, for Alice), whether it was stated, inferred or a hunch, and
what it rests on: a source, or, as here, a plain note that there is none beyond Alice's
word. [How to read a line](docs/GUIDE.md#read-a-line) has examples with sources and code.

- **You choose where the files live.** A local install defaults to `~/exograph`. In
  self-hosted mode the vaults live on the server. Both use Markdown in Git repositories.
  The search index is a cache you can delete and rebuild.
- **Your assistant sees what it reads.** What Exograph returns goes to that assistant's
  model provider, like the rest of your conversation.
- **Local users manage their own commits.** In hosted mode the server commits
  writes to each vault's Git repository.

## Try a handoff without installing

A handoff like the one above is a page you can click through, `site/demo/index.html`
([about it](site/demo/README.md)). You move a launch from Thursday to Friday, switch to an
assistant that saw none of it, and look at what its answer rests on. The page is not
hosted anywhere yet, so you need a copy of this repository, and nothing else: no Exograph,
no server and no build. Once you have the copy, the page uses no network.

```sh
git clone https://github.com/bigthonk/exograph exograph-demo
```

Then open `exograph-demo/site/demo/index.html` in a browser. Without `git`,
[download the ZIP](https://github.com/bigthonk/exograph/archive/refs/heads/main.zip),
unpack it and open `site/demo/index.html` in the folder it makes. The two assistants on
the page are simulated: it replays a [public sample](demo/memory/replay-v1.json), calls
no model and saves nothing.

The same copy holds three decision stories, `site/scenarios/index.html`
([about them](site/scenarios/README.md)): a launch date that moves, an AI's date that its
own citation contradicts, and a retry rule that the code no longer follows. Each replays a
public sample in three steps and leads on to the handoff page.

## The Larkspur demo

The larger demo is not hosted either. Larkspur is an invented company whose launch date
moves twice, and the demo runs a real Exograph on your machine: it needs Exograph on your
`PATH`, `git` and Python 3.9 or later. It has its own memory and does not touch
`~/exograph`. If you cloned the repository above, leave out the first line.

```sh
git clone https://github.com/bigthonk/exograph exograph-demo
cd exograph-demo && demo/setup --fresh && demo/viz/run --open
```

`--open` opens the page it serves, at an address on your own machine. Add `?tour=1` to
that address for the guided tour.

[![A still from the tour, titled "Who moved the launch, having read what". Two readers, Dario and Elif, side by side. Both see that Heron's launch moved to 2027-02-03, which source the line rests on, and that its writer had read the Osprey note. Only Dario also sees that it had read the platform team's internal target.](demo/media/viz-still.png)](demo/media/viz.gif)

*Who moved the launch, and what had they read? Dario, left, also sees the platform team's
internal note. Elif, right, may not, and is not told it exists. Select the picture for the
55-second recording, or watch the [terminal version](demo/media/tour.gif);
[demo/](demo/README.md) describes both in words.*

## Limits

Exograph is pre-alpha. Before you rely on it:

- **Local access rules are not a lock.** On your machine the files are open to anything
  that can read your disk, and the server believes the identity it is started with.
  Self-hosted mode checks credentials and remains a preview.
- **Write through your assistant, not by hand.** A hand edit is not attributed to whoever
  made it, and prose in a note is not searched
  ([details](docs/GUIDE.md#writing-as-a-person)).
- **The comparison benchmark covers eight public repositories.** Symbols in code are matched
  by import and name, not by a compiler.
- **Not built yet:** embeddings, pull requests and issues, symbol history across renames,
  roles inside a vault, erasing a line from history, and Windows support.
- **Source builds have more than 0.1.0.** The [web UI for your own
  memory](docs/GUIDE.md#browse-your-memory-source-build), `exograph ui`, is not in that
  release. Later ones are built from the rewrite in [rattle/rust/](docs/RATTLE.md), with
  the UI inside.
- **Audited twice, not yet clean.** The findings still open are listed in
  [docs/audits/2026-12-p0-fixes.md](docs/audits/2026-12-p0-fixes.md) and
  [2026-12-p1-fixes.md](docs/audits/2026-12-p1-fixes.md). AI coding assistants wrote the
  code, to the owner's brief ([KICKOFF.md](KICKOFF.md)).

## Does it work?

We wrote 199 questions about an invented organisation and eight public repositories.
The **plain agent** with grep, file reads, directory listings and read-only git was
the strongest alternative overall. It used the fewest input tokens per exact answer.

Exograph's row is a December 18, 2026 source build of the original Rust implementation
(`6bc1419`), with shorter tool descriptions than release 0.1.0. We didn't measure
0.1.0 itself or either [Rattle rewrite](docs/RATTLE.md) here.
The other rows come from December 4–6.
**Tokens** are the asking agent's input tokens per exact answer.

<!-- Generated by eval/compare/publish.py -->

| System | Exact | Tokens |
| --- | ---: | ---: |
| Exograph | 199/199 | 20,562 |
| Plain agent | 180/199 | 7,011 |
| Cognee | 127/199 | 42,590 |
| Basic Memory | 115/199 | 62,328 |
| PipesHub | 115/199 | 115,146 |
| Krimto | 83/199 | 21,465 |
| mcp-memory-service | 83/199 | 98,108 |
| Sourcebot | 75/199 | 51,061 |
| Graphiti | 51/199 | 200,275 |
| codebase-memory-mcp | 47/199 | 101,004 |
| Zoekt | 42/199 | 12,818 |

The final December 6 Exograph run scored 198/199. Its build commit was not recorded.
Basic Memory matched 44/44 answers on changes over time. Sourcebot matched 34/34 on git history.

<!-- End comparison -->

Totals include correct refusals and questions outside a specialist's scope. Token
counts exclude models inside the tools. See the [full comparison by category, run
settings, raw answers and offline checks](docs/BENCHMARKS.md).

## Go further

| | |
|---|---|
| [Guide](docs/GUIDE.md) | Index code, set up a team, write from the command line, bring notes in, the eight tools |
| [Why I built this](docs/WHY.md) | What is wrong with AI memory today, and where this is going |
| [Architecture](docs/ARCHITECTURE.md) | The system as built |
| [Contract](docs/CONTRACT.md) | File layout, tool signatures, identities and access. Version 2 is frozen |
| [Evaluation](docs/EVAL.md) | The questions, the scoring and the token gate |
| [Other tools](docs/landscape/matrix.md) | Nine memory and code-search tools on the same questions |
| [Rattle rewrites](docs/RATTLE.md) | Exograph again, in a language with a proof assistant |
| [Decisions](docs/decisions/), [assumptions](docs/ASSUMPTIONS.md) | What was decided, and what was guessed |
| [Contributing](CONTRIBUTING.md), [security](SECURITY.md) | How to build and test, and how to report a vulnerability |

Licensed under [Apache-2.0](LICENSE).
