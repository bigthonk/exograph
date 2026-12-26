# Exograph

[![crates.io](https://img.shields.io/crates/v/exograph.svg)](https://crates.io/crates/exograph)
[![CI](https://github.com/bigthonk/exograph/actions/workflows/ci.yml/badge.svg)](https://github.com/bigthonk/exograph/actions/workflows/ci.yml)

**Exograph gives people and AI agents a shared memory they can check.** Save a
decision in Claude Code, change it in Cursor, and ask Codex what changed and why.
You choose what to record. The notes live in Markdown files on your machine.

[Exograph](https://exograph.ai/) · [Explore Atlas](https://exograph.ai/atlas/) ·
[Decision stories](https://exograph.ai/scenarios/) · [Try a handoff (simulated replay)](https://exograph.ai/demo/) ·
[Self-hosted preview](docs/GUIDE.md#self-hosted-quickstart)

**[Install](#install)** · [Agent guide](#for-ai-agents) · [Build choices](#why-rust-and-rattle) ·
[Research](#does-it-work) · [Limits](#limits)

Pre-alpha · macOS and Linux · Apache-2.0

> [!WARNING]
> **Apple Silicon** — Use the macOS arm64 release or build the portable Rust workspace
> in [rattle/rust](rattle/rust/). Skip the native Rattle toolchain and `rattle/rt`.
> They require x86-64 Linux with AVX2. I had poor results trying to run that toolchain
> in a VM on Apple Silicon. You don't need it to run Exograph.

## The mission

I started Exograph because I kept carrying context from one assistant to the next.
Copying a summary was easy. Knowing whether I could still trust it was harder.

When Exograph's [release candidate passed on four platforms](https://github.com/bigthonk/exograph/pull/852),
the main branch had already moved on. “All checks passed” was true of one build.
If my next assistant applied it to a different build, the summary would have done
more harm than good.

I think a team can reason better with the same people and the same models if it
keeps the connections between a claim, its source and the decisions that depend
on it. [Why I'm building Exograph](docs/WHY.md) explains the idea.

## Install

```sh
curl -fsSL https://github.com/bigthonk/exograph/releases/latest/download/install.sh | sh
```

Then make your memory, if the program that is installed now is 0.2.0:

```sh
~/.local/bin/exograph --version | grep -Fx 'exograph 0.2.0' && ~/.local/bin/exograph init
```

If it doesn't print `exograph 0.2.0`, the download failed or gave you another release. Don't
run `init` on its own then, though the installer suggests it: 0.1.0 replaces a server named
`exograph` that Codex already has ([what to do](docs/GUIDE.md#set-up-for-one-person)).

You need macOS or Linux on a 64-bit Intel, AMD or Arm machine, `curl` and `git`. `init`
makes your memory, in `~/exograph` by default, connects it to whichever of Claude Code,
Claude Desktop, Cursor and Codex you have, and prints the result for each. One that
already has a server named `exograph` is left as it is, and `init` says how to replace it
([more](docs/GUIDE.md#check-the-clients)). If the installer says `~/.local/bin` is not on
your `PATH`, add it as shown there. Homebrew is covered in the [guide](docs/GUIDE.md#install).
`cargo install exograph` still builds 0.1.0.

**Coming from 0.1.0?** Quit the assistants that use Exograph and copy your memory as the
[release notes](https://github.com/bigthonk/exograph/releases/tag/v0.2.0) show. Run the `curl`
line above, or with Homebrew `brew update && brew upgrade bigthonk/tap/exograph`, then start
the assistants again. The notes also say what changed and how to go back.

### Your first prompt

Restart an assistant that `init` listed as registered, then tell it something:

> Remember in Exograph: Kestrel launches on Thursday 2027-06-03.

Say "Exograph": asked only to "remember", Claude Code used its own built-in memory in an early test. Your assistant may ask you to allow the tool. Then pick either route:

- **One assistant:** start a new session and ask *When does Kestrel launch? Check
  Exograph.*
- **Several:** restart another registered one, and ask it the same thing.

### See your memory

```sh
~/.local/bin/exograph ui --open
```

This opens a map of your notes in the browser, with search, recent activity, a review queue
and a briefing on what changed while you were away. In a new memory it shows how to save
your first note. It listens on your own machine only, needs 0.2.0 and is a
[preview](docs/GUIDE.md#browse-your-memory-source-build).

### Add your code

Exograph can also index your repositories, so that a note can point at the code it is about
and any assistant can search both. From 0.2.0:

```sh
cd my-project && exograph repo add .
```

Running servers take it up without a restart: within seconds, or once the repositories they
are busy with are done. For what is indexed, and for 0.1.0, which does not have the
command, see the [guide](docs/GUIDE.md#add-your-code).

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

I expect individual Exograph nodes to grow enormously and eventually connect into
a distributed knowledge graph of the world. A correction at one node could affect
decisions at thousands of others. Rust gives me control over memory layout, I/O
and concurrency as I work toward that scale.

The harder problem is knowing whether the system still behaves as intended as
agents write more of it. [Why Rust and Rattle](https://exograph.ai/engineering/)
explains what a proof can catch and how a useless function can still pass one.

The [portable Rust workspace](rattle/rust/) builds Exograph 0.2.0 for macOS and
Linux with Cargo. The original 0.1.0 code in `src/` stays frozen for comparison.

I keep a [native Rattle implementation](rattle/rt/) to ask precise questions about
the code. For example, can a listing return a note from a vault outside the
caller's allowed set? AnTT checks proofs against written specifications. Those
[proofs](rattle/assurance/README.md) cover specific properties of the native
implementation. [Comparing outputs](rattle/COMPARISON.md) helps find disagreements
with the portable binary but doesn't prove the two equivalent.

Use [native Rattle](rattle/TOOLCHAIN.md) only on x86-64 Linux with AVX2.
On Apple Silicon use the portable build, even if you have a VM.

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

In the [simulated replay](https://exograph.ai/demo/), move a launch from Thursday
to Friday, switch assistants and check who changed the date. The page replays a
[public sample](demo/memory/replay-v1.json) in your browser. It calls no model
and saves nothing. [How the replay works](site/demo/README.md).

The [decision stories](https://exograph.ai/scenarios/) let you trace three changes
back to their evidence. One date moves, another contradicts the calendar the AI
cites, and a retry rule no longer matches the code.
[See the samples](site/scenarios/README.md).

To use either page offline, [download the ZIP](https://github.com/bigthonk/exograph/archive/refs/heads/main.zip),
unpack it and open `site/demo/index.html` or `site/scenarios/index.html` in a browser.
Both work without a server or build.

## The Larkspur demo

This separate tour runs Exograph on your machine. Larkspur is an invented company
whose launch date moves twice. You need Exograph on your `PATH`, Git and Python
3.9 or later. The tour uses its own memory in `demo/.root`.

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
- **Check your version.** `exograph ui`, `demo` and `repo` need 0.2.0, the first full
  release built from the portable Rust rewrite. The crate on crates.io is still 0.1.0. None
  of the native proofs applies to a release binary.
- **Audited twice, not yet clean.** Both audits read the original implementation. The
  findings still open are listed in
  [docs/audits/2026-12-p0-fixes.md](docs/audits/2026-12-p0-fixes.md) and
  [2026-12-p1-fixes.md](docs/audits/2026-12-p1-fixes.md). The rewrite that releases are
  built from has not had an audit of its own. AI coding assistants wrote the
  code, to the owner's brief ([KICKOFF.md](KICKOFF.md)).

## Does it work?

Can one agent catch a mistake that another has passed along? That's the
[research question](https://exograph.ai/research/) I care about most.

The first comparison measured retrieval. It used 199 questions about a fictional
organization and eight public repositories.
The **plain agent** with grep, file reads, directory listings and read-only git was
the strongest alternative overall. It used the fewest input tokens per exact answer.

Exograph's row is a December 18, 2026 source build of the original Rust implementation
(`6bc1419`), with shorter tool descriptions than release 0.1.0. The comparison predates both releases and excludes the [rewrites](docs/RATTLE.md).
The other rows come from December 4–6.
**Tokens** are the asking agent's input tokens per exact answer.

<details>
<summary>See all 11 systems</summary>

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

</details>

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
