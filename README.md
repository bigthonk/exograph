# Exograph

[![crates.io](https://img.shields.io/crates/v/exograph.svg)](https://crates.io/crates/exograph)
[![CI](https://github.com/bigthonk/exograph/actions/workflows/ci.yml/badge.svg)](https://github.com/bigthonk/exograph/actions/workflows/ci.yml)

**Switch AI assistants, or just start a new session. Keep the thread.**

Exograph is a memory for people who work with AI assistants, kept as Markdown files on
your own disk. When a fact changes, the next session gets the new one, who said it, and
what it replaced.

**[Install it](#install)** ·
[Try a handoff without installing](#try-a-handoff-without-installing) ·
[Compare 11 systems](#does-it-work) ·
[See the limits](#limits) (pre-alpha: 0.1.0, macOS and Linux)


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

- **Your data stays on your disk,** in `~/exograph` unless you chose another folder, as
  Markdown in git repositories. There is no account, no hosted service and no model inside.
  The search index is a cache you can delete and rebuild.
- **Your assistant sees what it reads.** What Exograph returns goes to that assistant's
  model provider, like the rest of your conversation.
- **Commits are yours to make.** Set up by `init`, the server writes the files and
  never commits them. Only [hosted mode](docs/GUIDE.md#the-eight-tools) commits.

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
  Hosted mode checks credentials; it is a preview and has not run in a real deployment.
- **Write through your assistant, not by hand.** A hand edit is not attributed to whoever
  made it, and prose in a note is not searched
  ([details](docs/GUIDE.md#writing-as-a-person)).
- **Tested at small scale:** at most eight public repositories. Symbols in code are matched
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
