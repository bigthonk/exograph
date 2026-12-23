# Exograph

[![crates.io](https://img.shields.io/crates/v/exograph.svg)](https://crates.io/crates/exograph)
[![CI](https://github.com/bigthonk/exograph/actions/workflows/ci.yml/badge.svg)](https://github.com/bigthonk/exograph/actions/workflows/ci.yml)

**A memory you own, that works for you, for your AI assistants, and for the code you
build together.**

Exograph is an open-source memory server. It keeps what you and your AI assistants know
as plain Markdown in git, keeps your code and its history beside it, and serves both to
any assistant over MCP. Every line written through it records who wrote it, whether it
was stated or inferred, when it was true, and what replaced it.

This project is unrelated to exograph.dev.

## Get started

```sh
curl -fsSL https://github.com/bigthonk/exograph/releases/latest/download/install.sh | sh
exograph init
```

Or install with `brew install bigthonk/tap/exograph` or `cargo install exograph`
([Install](#install) has the details). `init` makes your memory in `~/exograph` and
connects it to Claude Code, Claude Desktop, Cursor and Codex, whichever you have.
Restart the client and ask it to remember something.

## See it

![The demo tour: a plain folder of notes in git on the left, Exograph on the right](demo/media/tour.gif)

The same questions about an invented company, asked of a folder of notes in git and of
Exograph: who may see what, who moved a launch date and what it had read first, and
what a person said versus what an assistant guessed.

![The atlas: the tour's four beats, two readers side by side](demo/media/viz.gif)

The same memory drawn as an atlas: a vault is an island, a folder a region, a note a disc
of signed lines. Each beat of the tour is a real call made through the server, shown as
two people see it: an island sealed in one pane is something that reader may not see.

Both run on your machine from a checkout of this repository. Seeding the demo takes about
10 s (measured); see [demo/](demo/).

To browse your own memory, run `exograph ui`: it serves the Brain Inspector on
`127.0.0.1` to you alone and prints a link to open (`--open` opens it). It shows what
you may read and nothing more, through the same checks as every MCP client. A shared
server adds the same UI with `exograph serve --http <addr> --ui`, where each person signs
in with their own credential. The UI is a preview; see [ui/](ui/).

## Why, in short

- **The memory built into AI products is locked in.** Switch models or providers and
  the context goes with it. Exograph keeps it as files you own, served to any client.
- **You can't tell your ideas from the AI's.** Here every line says who wrote it, whether
  it was stated or inferred, and what it was based on.
- **Edits erase.** Exograph only appends: an idea that changes keeps its history, so
  "what did we believe in June?" has an answer.
- **Notes drift from the code.** A note can point at a function at a commit, and Exograph
  notices when that code changes.

The longer version is [Why I built this](#why-i-built-this).

## What it looks like

A note is still Markdown. Each line carries its category, whether it was stated,
inferred or a hunch, its author, its source and its date. These four lines are as the
server wrote them when the demo was seeded on 2026-12-11; the first three are from one
note, `Heron`:

```markdown
- [fact] Heron launches on 2027-06-07 #stated (by:dario@ffdb742f 2026-12-11) src:[[Heron kickoff 2026-04-06]] (2026-04-06)
- [supersedes] Heron launches on 2027-06-02, before the June change freeze; replaces [[Heron#^89414d231c29]] #stated (by:dario@ffdb742f 2026-12-11) src:[[Platform planning 2026-08-10]] (2026-08-10)
- [supersedes] Heron launches on 2027-02-03, to match the release calendar; replaces [[Heron#^f7f3588d9414]] #inferred (by:triage-bot@ba1f5765 2026-12-11) src:[[Release calendar 2026-11]] (2026-11-30)
- [risk] Staying on cobra means Heron inherits the argument handling of code://github.com/spf13/cobra/command.go#Command.ExecuteC@bf11ab6321f2831be5390fdd71ab0bb2edbd9ed5, which has changed since that commit #inferred (by:amara-assistant@4cf02506 2026-12-11) src:[[Heron sync 2026-12-02]] (2026-12-02)
```

Dario is a person; triage-bot and amara-assistant are AI agents. Each `replaces` link
names the line above it by its line id.

From lines like these, Exograph can answer questions a folder of notes can't:

| Question | How it is answered |
|---|---|
| What did Dario state, and what did an agent only infer? | Every line has an author, `#stated`/`#inferred`/`#hunch`, and the person an agent acted for |
| When does Heron launch now, and what did the note say before? | Replacement lines and dates: `[supersedes]`, `@effective`, and the "superseded by" link on the old line |
| What had triage-bot read when it moved the date? | Each write records what the writer was served first |
| Has the code that note points at changed? | `code://` anchors are checked against the indexed code |
| Who can see this? | One vault per scope (you, your team, the organisation, each agent), and answers follow the caller's identity. Hosted mode proves that identity with a credential; local mode takes it from the command line |

Exograph never rewrites a line. It only appends to notes, so unwinding a bad idea
means finding its line and the lines that cite it, not reconstructing a rewritten file.

## Portable by design

- **Any model, any client.** Exograph speaks MCP, so Claude Code, Cursor and any other
  MCP client can use the same memory, at the same time. Switching models changes nothing
  in the memory.
- **Files you own.** The memory is Markdown in git repositories on your disk. In local
  mode the server creates each repository and leaves the commits to you; hosted mode
  commits what it writes. The index is a disposable SQLite cache: delete it, rebuild
  it, and you get the same answers.
- **No hosted service, no embeddings, no model inside.** It is one Rust binary.
  Apache-2.0.

## How well it works

I built this for myself first. When friends started asking what I use, I realised I had
never measured it against anything else. So this version was planned with an evaluation
from its first day (`KICKOFF.md`), of the questions I care about: who wrote what, and
for whom; what replaced what; what was true at a given time; what a writer had read
before writing; who is allowed to see what; and the code and history underneath.

Those are probably not everyone's priorities, and the questions were written by the
same project as the tool, so read the numbers with that in mind.

The setup is 199 questions about an invented organisation (12 people, 6 agents, 529
writes) over eight public repositories. Answers are scored by exact match, with no model
as judge (`docs/EVAL.md`). Both rows use the same agent loop and the same model,
`claude-opus-5-5` at low effort, one run per question. Exograph's run is of 2026-12-18,
at commit `6bc1419`; the plain agent's rows are of 2026-12-04 and 2026-12-05, on the
same questions.

| | Exact answers | Input tokens per correct answer |
|---|---|---|
| **Exograph** | **199 / 199** | 20,562 |
| The same model with grep, file reads, directory listings and read-only git, and no shell | 180 / 199 | 7,011 |

- **Where the plain agent falls short:** it misses 19 questions, 17 of them of two
  kinds. It gets 0 of 10 on what a writer had read, for which its data holds no
  record. It gets 29 of 36 on access: it is given every note and is not told the rules,
  and in all seven misses it gave a fact the asker may not see.
- **What Exograph costs:** 2.93 times the plain agent's input tokens per correct
  answer. Shorter tool descriptions brought it down from 3.20, measured against the
  build before them on the same evening, which also scored 199 of 199. CI recomputes the
  ratio from the committed result files (`eval/compare/gate.py`) and fails if it is over
  3.15. A new measurement needs a paid run, which is made by hand and committed.
- **Other tools:** nine were run on the same questions between 2026-12-04 and
  2026-12-06, each through an adapter in `eval/compare/`. None scored on what a writer
  had read. The six that hold memory scored 0 on the code's history, and the three code
  tools scored on the memory only by answering NOT_AVAILABLE where that is expected.
  The highest total was 127 of 199. Versions, set-up and scores by question class are in
  [docs/landscape/matrix.md](docs/landscape/matrix.md); corrections from the tools'
  maintainers are welcome in the issue tracker.
- **Not shown:** how much a score moves between runs; set 3, a harder set that is
  generated but not yet run; anything beyond eight repositories.
- **Check it:** every figure here comes out of the committed result files
  ([eval/compare/results/](eval/compare/results/)) with no model:
  `python3 eval/compare/report.py eval/compare/results/2026-12-18 --check`, and the
  same on `2026-12-06` for the other tools. The checks
  against git itself need no model either (`docs/EVAL.md`, "How to run"): 1,519 calls
  on 2026-12-11 at commit `3b20cc7`, no mismatch.

## Install

```sh
curl -fsSL https://github.com/bigthonk/exograph/releases/latest/download/install.sh | sh
```

or

```sh
brew install bigthonk/tap/exograph
```

Both install a prebuilt binary for macOS (Apple silicon or Intel) or Linux (x86_64 or
aarch64; static, so any distribution). The script checks the download against the
release's `SHA256SUMS`, puts the binary in `~/.local/bin` and changes no shell profile;
[install.sh](install.sh) lists its settings. Exograph runs `git`, so that must be
installed. Windows is not supported yet.

With Rust 1.100 or later and a C compiler, `cargo install exograph` builds it instead,
and `cargo binstall exograph` fetches the prebuilt binary.

## Quickstart

```sh
exograph init
```

That is the whole setup for one person. `init` makes your memory in `~/exograph`: an
`exograph.toml` with you as its one person (named after your login name; `--name`
chooses another) and an agent for each AI client. Then it registers the server with
Claude Code, Claude Desktop, Cursor and Codex, whichever are installed, each as its own
agent acting for you. Restart the client and ask it to remember something: the line is
stamped with the client's agent and with you.

To index code as well, run `exograph init --repo .` in a repository, or give clone URLs
with `--repo`. Later, add a `[[repo]]` table to `~/exograph/exograph.toml`. A running
server clones and indexes in the background. Every command uses `~/exograph` unless
`--root` or `EXOGRAPH_ROOT` names another root, and running `init` again only registers
clients: it never rewrites `exograph.toml`. `exograph init --help` lists the options.

**Try the demo,** if you like. It needs a checkout of this repository and Python 3.9 or
later: `demo/setup --fresh && demo/tour` seeds an invented company and runs the story in
[See it](#see-it). [demo/README.md](demo/README.md) has the visualization and the Claude
Code path.

## Teams and access, by hand

`exograph init` makes a root for one person. The steps below build one by hand, with two
people, a team and an agent, to show what the access rules do. To build from a checkout
instead of installing, you need Rust 1.100 or later, a C compiler (the build compiles
SQLite and the tree-sitter grammars) and `git`:

```sh
cargo build --release          # the binary is target/release/exograph
export PATH="$PWD/target/release:$PATH"   # so the steps below can say `exograph`
```

`demo/` and `eval/` also need Python 3.9 or later, and the optional check of the
visualization uses Chrome. Built and run on macOS (arm64) and on Linux (arm64, glibc and
musl, in containers); CI runs on `ubuntu-latest`. The demo scripts need a Unix shell.

**1. Make a root,** a directory for the config, vaults, mirrors and index. Run
`mkdir myroot` and put this in `myroot/exograph.toml`:

```toml
schema       = 2
organisation = "acme"

[people.alice]
teams = ["platform"]

[people.bob]

[agents.alice-assistant]
owner = "person:alice"

[[repo]]
url  = "https://github.com/BurntSushi/memchr.git"
refs = ["HEAD"]
```

**Private repositories** work the way they do for `git` on the same machine: with an ssh
key or agent, or with a credential helper set in your git configuration. Exograph
runs git with a cleared environment, so a token that only lives in an environment
variable (`GH_TOKEN`, `GITHUB_TOKEN`, `GCM_*`) does not reach it. Log the helper in
instead (`gh auth login`, say), so it keeps the token in its own store. Do not put a
password in a repository URL: git's command line would show it. The variables that do
reach git are listed in `docs/ASSUMPTIONS.md`, "Git runs with a cleared environment".

**2. Index it.** The first sync clones memchr and indexes it: 14 s on 2026-12-11 on an
Apple M4 Max, 52 s on an earlier day. It prints nothing until it is done.

```sh
exograph sync --root myroot
```

**3. Try it from the shell.** Alice's assistant records a team decision. Alice finds it,
along with who wrote it. Bob isn't on the platform team, so he can't.

```sh
# This creates the note, so run it once. "Writing as a person" shows how to add to it.
exograph call --root myroot --as agent:alice-assistant --for person:alice note_append \
  '{"vault": "team/platform", "note": "decisions/deploys.md", "title": "Deploys",
    "observations": [{"category": "decision", "text": "Deploys happen on Thursdays",
                      "provenance": "stated", "unsourced": "agreed at stand-up"}]}'
exograph sync --root myroot --no-fetch       # a running server does this by itself

exograph call --root myroot --as person:alice search '{"query": "deploys thursdays", "verbosity": "detailed"}'   # 1 hit: the line, by agent:alice-assistant for person:alice
exograph call --root myroot --as person:bob   search '{"query": "deploys thursdays"}'   # no hits
exograph call --root myroot --as person:alice search '{"query": "memchr_iter", "limit": 3}'

git -C myroot/vaults/team/platform add -A        # local mode never commits a vault:
git -C myroot/vaults/team/platform commit -m "Deploy decisions"   # its history is yours to make
```

Local mode does not prove who is calling. Over stdio the identity is whatever `--as` and
`--for` say when the process starts, and the vaults are plain files on disk, so `status`
reports `identity_trust: local`. The server applies the access rules to the identity it
is given in both modes, as Bob's empty answer shows; they protect a note only in hosted
mode, where a credential says who is calling. They cover notes: code, commits and diffs
are served to every caller of a root.

**4. Connect your assistant.** In Claude Code:

```sh
claude mcp add exograph -- /path/to/exograph serve --root /path/to/myroot \
  --as agent:alice-assistant --for person:alice
```

In any client that takes JSON:

```json
{ "mcpServers": { "exograph": {
    "command": "/path/to/exograph",
    "args": ["serve", "--root", "/path/to/myroot", "--as", "agent:alice-assistant", "--for", "person:alice"]
} } }
```

The server indexes in the background and follows pushes, polling each remote every 90 s
by default. Several clients can share a root.

A client that ends a session by closing the server's standard input should go on
reading its standard output until the process exits: the server first finishes the
calls it has received, and an answer it writes then can be larger than a pipe holds. The
protocol library writes answers for 5 seconds after the end of input and no longer;
contract 7.4 says what happens to a call that takes longer.

## Writing as a person

A person writes as an assistant does, through `note_append`, and the server stamps the
line `(by:alice@8f5c015b 2026-12-11)`, with the day's date. With no `vault`, the line
goes to the caller's private vault:

```sh
exograph call --root myroot --as person:alice note_append \
  '{"note": "notes/rota.md", "title": "Rota",
    "observations": [{"category": "fact", "text": "The on-call rota changes on Mondays",
                      "provenance": "stated", "unsourced": "from the rota"}]}'
```

To add to a note that exists, leave out `title` and give the note's checksum as
`expected_checksum`: `read` returns it, and it is `sha256:` and the SHA-256 of the file.

**Editing a note by hand is not supported.** The server cannot tell who typed a line.
A line with no stamp is given to the author in the note's frontmatter: in a note an
assistant created it is reported as that assistant's, and in a note a person created
as that person's with kind `unknown`. `sync` counts a line with no provenance tag or no
evidence as a defect. Paragraphs and plain bullets outside `sources/` are stored and
`read` returns them, but `search` finds only a note's title and its `- [category]`
lines.

## Bringing existing notes in

There is no import command. What works today is to copy a folder of Markdown into
`sources/` of a vault and run a sync:

```sh
mkdir -p myroot/vaults/person/alice/sources
cp -R /path/to/your/notes myroot/vaults/person/alice/sources/notes
exograph sync --root myroot --no-fetch
```

`search` then finds every line of every `.md` file there and `read` returns the files.
The lines have no author, the server never writes under `sources/`, and a new line can
cite a file by title as its source (`"sources": [{"title": "Kestrel plan"}]`). Other
file types, and directories whose names start with a dot, are not indexed. A folder
copied anywhere else in a vault falls under the hand-edit rules above. Copy the
folder rather than linking a vault to it: a vault directory that is a symbolic link is
refused. If the vault did not exist, run `git init` in it: the server does that only
for a vault it creates.

## The eight tools

| Tool | What it does |
|---|---|
| `search` | Ranked hits over code, notes, commit messages and diffs |
| `read` | Exact text: a file at any commit, a symbol, a `code://` anchor, a note or a diff |
| `symbol` | Definitions, references, callers, callees and file outlines, in 10 languages |
| `map` | The shape of the organisation, a repository or a directory, with the notes attached |
| `history` | Log, blame, pickaxe and activity, for a path, a symbol or a line range |
| `links` | Links between repositories, from notes to code and between notes, and what a writer had read |
| `note_append` | The only write: adds lines to a note, stamps the author and records what was read |
| `status` | How far each repository and vault is indexed |

Answers give locations, and the exact text from `read` or with
`"verbosity": "detailed"`; never summaries. An incomplete answer says so, and every
answer is capped at 256 KiB. The contract is `docs/CONTRACT.md`, and the tool schemas
are in `docs/contract/tools-v2.json`.

Hosted mode, `exograph serve --http`, is a preview: each client has its own credential,
and writes are committed to each vault's git. It has no TLS of its own, so run it behind
a proxy, and name the host clients use with `--allowed-host`: the server answers only
its loopback names and its own address otherwise. The details are in
`docs/CONTRACT.md` section 7.4.

## Why I built this

I was frustrated with how AI memory works today.

**The memory built into Claude and ChatGPT is thin, and it is locked in.** Switch models
and the context goes with it, or the new model only half understands it. You can't take
it to another provider, or use two providers at once on the same work. The memory
belongs to the product, not to you, and the models themselves are changing every few
months. The thing that should last is the context.

**You can't tell your ideas from the AI's.** After a few months, an assistant's memory is
a blend of what you said, what it inferred, and what it got wrong. Nothing marks which
is which, so when a wrong idea gets in, it is hard to find and harder to unwind.

**Markdown memory is the right base, but on its own it falls short.** Most open memory
tools, and most "second brain" setups, come down to a folder of Markdown notes. That is
a good choice: it's readable, it lasts, and you own it. But a plain folder of notes
breaks down once AI writes to it:

- **No authorship per line.** A note mixes your words with the AI's paraphrase of them,
  and nothing says which line came from whom, or from which model.
- **Edits erase.** When an assistant "updates" a note, it rewrites it. Your original
  framing is gone, and git can tell you the file changed, but not which belief replaced
  which.
- **No sense of time.** An old fact and its replacement sit side by side, or the old one
  is silently overwritten. "What did we believe in June?" has no answer.
- **No evidence.** Nothing records what the AI had read when it wrote a line, so you
  can't check what an inference was based on.
- **Cut off from the code.** Notes name functions and files that get renamed or
  rewritten, and nothing notices when the code under a note changes.
- **Costly to read.** The assistant either reads whole files, which costs tokens, or
  searches by similarity, which is fuzzy. Neither gives an exact answer to "who decided
  this, and when?"
- **All or nothing.** It's one folder: share it and you share everything.

**A second brain now has three users.** An Obsidian-style second brain only had to work
for you. The memory we are building now is a mix of our ideas, the models' reasoning and
our codebases, so it has to work for three readers:

- **You,** as plain notes you can read and own, and add to through the server (editing
  by hand is a [known limit](#writing-as-a-person));
- **an AI,** as exact, cheap answers with their sources;
- **the deterministic software you're building with it,** as code, history and links it
  can check, rebuilt identically every time.

Exograph is my attempt at all three.

## Where it is going: from one person to an organisation

It started as memory for one person. The natural next step, and where the work is now,
is memory for a whole organisation.

The intelligence of a company is not in any one model. It is in how its people and
agents work together, and that needs a shared memory to run on. That shared memory has
to know who wrote what, keep private things private, let a person's assistant see only
what that person may see, and hold both the code and what people have learned about it
(`docs/VISION.md`).

What already works for this:
- **Vaults per scope:** one for the organisation, each team, each person and each agent.
- **Identity chains:** "Alice's assistant, acting for Alice".
- **Access** that follows from both.
- **A hosted mode,** in preview, where many people and agents connect to one server, each
  with their own credential.

## Status and limits

Pre-alpha: the first release is 0.1.0. Contract version 2 is frozen. The
code was written between 2026-11-30 and 2026-12-13 by AI coding assistants working to
my brief and decisions (`KICKOFF.md`, `docs/decisions/`), and replaces an earlier
version that is not in this repository. CI runs the tests, clippy, `cargo deny`, the
demo's checks and the token gate. The six read tools pass the standing check: delete
the index, rebuild it, and get identical answers.

- **Tested at small scale:** at most eight public repositories so far. An index runs
  0.4 to 6.7 times the size of the text it covers; it grows with history.
- **A hand edit is not attributed to whoever made it, and prose in a note is not
  searched** ([Writing as a person](#writing-as-a-person)). This is under review.
- **Symbols are matched by import and name, not by a compiler.**
- **Not built yet:** embeddings, pull requests and issues, symbol history across
  renames, roles inside a vault, and erasing a line from history.
- **Hosted mode** has not yet run in a real deployment.
- **Audited twice, not yet clean.** The first tier of a security and robustness audit
  (December 2026) found 46 problems, each shown by a reproducer. The 22 marked for
  before the first release are fixed, and so is one more. The rest, mostly hosted-mode
  hardening, are listed in `docs/audits/2026-12-p0-fixes.md`. The second tier found 42 problems of load,
  resource use, correctness, test quality and release hygiene. 40 are fixed, one is
  partly fixed and one is documented (`docs/audits/2026-12-p1-fixes.md`). A process
  that changes files under the root while the server runs is outside the threat model
  (`SECURITY.md`).

Every guess made where the contract was silent is in `docs/ASSUMPTIONS.md`.

## The Rattle rewrites

`rattle/` holds Exograph written again for [Rattle](https://github.com/anthropics/rattle),
twice. Rattle is a language with a Rust dialect and a proof assistant, AnTT. A proved
Rattle build compiles a crate and proves it, memory safety included, and Bazel drives
those builds. The two rewrites sit side by side in one Bazel module:

- **`rattle/rust/`: the Rust-dialect rewrite.** 36 crates of plain `.rs` files, std only,
  with no contracts. Each builds and runs its tests both with Rattle, through Bazel, and
  with ordinary `cargo` (workspace `rattle/rust/Cargo.toml`). Rattle proves them free of
  undefined behaviour. Overflow and bad indices still panic, as in Rust.
- **`rattle/rt/`: the native rewrite.** Crates in plain Rattle (`.rt`) with contracts, AnTT
  specs (`specs/*.antt`) and proofs (`proofs/*.antt`), as in Rattle's `examples/exprc`.
  Only Bazel builds them. Each is the twin of a crate in `rattle/rust/` (and
  `exo_notes_gate` a second one for part of `exo_notes`), is checked against it by
  differential tests, and proves totality and functional properties that its `NOTES.md`
  lists, along with its open goals. The native program and libraries link only native
  crates; the dialect ones appear in their tests, as the twins.

The original, in `src/`, is frozen at the tag `legacy-rust-final`
([decision](docs/decisions/2026-12-23-freeze-the-original.md)): it takes only fixes that
comparing the rewrite with it needs. What it does is recorded in
[`fixtures/compat/`](fixtures/compat/README.md), and the tests of `rattle/rust/` compare
the rewrite with that.

[`rattle/COMPARISON.md`](rattle/COMPARISON.md) puts the root Rust, the dialect rewrite and
the native rewrite side by side for `exo_hash` and `exo_graph`. It also covers what each
version guarantees, sizes and build times, what every native crate proves and leaves
open, and the weak spots the work found.

What is in git:

- `rattle/MODULE.bazel`, `rattle/.bazelversion` and `rattle/.bazelrc`: the Bazel module,
  which finds the Rattle compiler in a checkout of Rattle beside this repository.
- `rattle/TOOLCHAIN.md`: how to bootstrap the compiler and build and test both rewrites,
  and what is still unknown.
- `rattle/CONVENTIONS.md`: the rules the crates are written to.
- `rattle/rust/crates/`: each crate has a `BUILD.bazel` that declares a `rattle_library`
  or, for the two programs, a `rattle_binary`, and a `rattle_test` that runs the crate's
  `#[test]` functions. Some set `const_eval = True`, and four leave their test modules
  unproved with `unproved_tests`.
- `rattle/rt/crates/`: one folder per native crate, named after its twin. The crate is
  `NAME_rt` (a library, or a binary for `exograph`), so that its differential tests can
  link the twin beside it.
  `rattle/rt/crates/README.md` says how a crate is added. `python3 rattle/rt/check.py`
  checks that none turns proving off or links a dialect crate outside its tests, and that
  each NOTES.md has a section on open goals.
- The theorems and other build outputs are not committed: Bazel writes them under its
  output directory, reached through the `bazel-*` links.

What has been checked: on a native x86-64 Linux machine, with the compiler bootstrapped
from source, the unproved builds of `TOOLCHAIN.md` pass, `/tmp/exograph --version`
prints `exograph 0.1.0`, and `bazel build //...` and `bazel test //...` pass: every crate
of both rewrites builds proved (four dialect crates leave their test modules unproved, as
above), and every test target passes.

## Development

```sh
cargo fmt --all --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked # needs git, no network
cargo deny check                # licences, advisories, sources, if installed
```

The web UI is built with Node 22.12 or later, in `ui/` (`ui/README.md`):

```sh
cd ui && npm ci && npm run check   # lint, typecheck, test, build into ui/dist
cargo build --features ui          # embeds ui/dist; without the feature, pages say how to build it
```

The audit's reproducers of findings still open are `#[ignore]`d tests in
`tests/audit_p0_*.rs` and `tests/audit_p1_*.rs`. `cargo test --locked --test
audit_p0_<tag> -- --ignored` runs them, and they are expected to fail until their
finding is fixed.

The evaluation is in `eval/` (`docs/EVAL.md`). Its checks against git and the
recomputing of the published tables cost nothing. A new comparison run
(`eval/compare/`) calls a model, so it costs real money. `CONTRIBUTING.md` lists the
rules, including "no feature without a failing eval question".

| Document | What it is |
|---|---|
| `docs/VISION.md` | What the project is for |
| `docs/CONTRACT.md`, `docs/contract/` | On-disk layout, tool signatures, vault format, identities and access |
| `docs/EVAL.md` | The evaluation: corpus, question sets, numbers and the token gate |
| `docs/ARCHITECTURE.md` | The system as built: a root on disk, vaults and reach, the write path, the index, the two modes, the module map |
| `docs/decisions/` | Decision notes |
| `docs/audits/` | The audit specification, its findings with evidence and reproducers, and what has been fixed |
| `docs/landscape/` | Other memory and code-search tools: what each documents about itself, and how each scored |
| `docs/archive/` | Historical documents: the design research of November 2026 and the report on the unattended build |
| `rattle/COMPARISON.md` | The root Rust, the Rattle-dialect rewrite and the native Rattle rewrite, side by side |
| `rattle/TOOLCHAIN.md`, `rattle/CONVENTIONS.md` | The Rattle rewrites: how to build and test them, and how their crates are written |
| `CONTRIBUTING.md`, `SECURITY.md` | How to contribute, and how to report a vulnerability |

## Licence

Apache-2.0; see `LICENSE`. Sign off each commit with `git commit -s`.
