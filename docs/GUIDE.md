# Guide

How to install Exograph, set it up for one person or a team, write to it, and bring notes
in. The current release is [0.2.0](https://github.com/bigthonk/exograph/releases/tag/v0.2.0),
the first full release built from the portable Rust rewrite. The one before it,
[0.1.0](https://github.com/bigthonk/exograph/releases/tag/v0.1.0), is the original Rust
program.

- [Install](#install)
- [Set up for one person](#set-up-for-one-person)
- [Read a line](#read-a-line)
- [Self-hosted quickstart](#self-hosted-quickstart)
- [Teams and access, by hand](#teams-and-access-by-hand)
- [Writing as a person](#writing-as-a-person)
- [Bringing existing notes in](#bringing-existing-notes-in)
- [The eight tools](#the-eight-tools)
- [Browse your memory](#browse-your-memory)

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
[install.sh](../install.sh) lists its settings. Exograph runs `git`, so that must be
installed. Windows is not supported yet.

To try 0.2.0 before setup, run `exograph demo` (or
`~/.local/bin/exograph demo` if you used the installer). Two simulated assistants
share a temporary memory offline. The second finds Alice’s Friday launch date
and shows Thursday as history. The demo needs no account, registers no clients
and removes its temporary files. [Try the other demo options](../demo/README.md#try-a-handoff-offline).

With Rust 1.100 or later and a C compiler, `cargo install exograph` builds 0.1.0 instead,
and `cargo binstall exograph` fetches its prebuilt binary. crates.io has no other version
yet. The `init` of 0.1.0 replaces a server named `exograph` that Codex already has, so
[check for one](#check-the-clients) before you run it.

### Build from a checkout

Release 0.2.0 uses the portable Rust implementation with the
[web UI](#browse-your-memory) included. To build that program
from a checkout, you need Rust 1.100 or later, a linker (such as the one that
comes with a C compiler) and Node 22.12 or later.

```sh
packaging/build-ui.sh --release
```

The binary is `target/release/exograph`, and it runs without the checkout or
Node. To do without Node and the UI, run
`cargo build --release --locked --manifest-path Cargo.toml -p exograph`
instead.

### Coming from 0.1.0

Copy your memory first, as the
[release notes](https://github.com/bigthonk/exograph/releases/tag/v0.2.0) show. Then
install 0.2.0 over 0.1.0 with the release installer or Homebrew, and restart your
clients. If you installed 0.1.0 with cargo, use one of those two instead, because
`cargo install exograph` still builds 0.1.0; then point each client at the new
program if its path changed. Check that `exograph --version` says
`exograph 0.2.0` or later before you restart them. The rewrite uses the same memory and keeps its own index.
It finds notes at once and repositories once the server indexes them or you run
`exograph sync`. The old index stays, so 0.1.0 still works if you go back.

Before installing, try the [simulated replay](https://exograph.ai/demo/) or
[trace a decision](https://exograph.ai/scenarios/). To use either offline, open
`site/demo/index.html` or `site/scenarios/index.html` in a checkout.

## Set up for one person

If the installer said `~/.local/bin` is not on your `PATH`, run the line it printed. A line
that writes to a file, such as `~/.zshrc`, takes effect in a new terminal; a bare `export`
lasts only for the current one, so add it to your shell's startup file too. Every
`exograph` command below needs it.

```sh
exograph init
```

That is the whole setup for one person. `init` makes your memory in `~/exograph`: an
`exograph.toml` with you as its one person (named after your login name; `--name`
chooses another) and an agent for each AI client. Then it registers the server with
Claude Code, Claude Desktop, Cursor and Codex, whichever are installed, each as its own
agent acting for you. Restart the client and name Exograph when you ask it to remember
something ("Remember in Exograph: ..."): some clients have a memory of their own and may
use that instead. The line is stamped with the client's agent and with you.

### Codex CLI

Registration alone adds no instructions to search or save.
Run `codex mcp get exograph` and check the executable, root and caller.
Use the absolute command path from that entry below, quoting it if needed.

```sh
/path/to/exograph codex-workflow --help
```

On Linux x86-64 the published 0.2.0 archive reported `unknown command`
even with working registration. The checkout's Cargo debug build on the same
platform reported the same version and had the command. Check your own
build on every platform.

- **Unknown command?** [Remove any old managed instructions](../examples/memory-workflow/clients/codex.md#remove-managed-instructions)
  before switching policies. Keep the connection or
  [add instructions to one project by hand](../examples/memory-workflow/clients/codex.md#manual-project-instructions).
- **Workflow help lists the modes?** You can also
  [opt into ask-before-saving or private project capture](../examples/memory-workflow/clients/codex.md#managed-instructions).
- **Other errors?** Stop and [check the registration](../examples/memory-workflow/clients/codex.md#connect-with-the-release-or-a-checkout)
  before proceeding.

To test recall, [set up a disposable profile and test memory](../examples/memory-workflow/clients/codex.md#connect-with-the-release-or-a-checkout),
then [check a fresh session](../examples/memory-workflow/clients/codex.md#check-a-fresh-session)
in that same project with an invented decision.

### Add your code

The first time you run `init`, give the repositories with it: `exograph init --repo .`
inside one, or `--repo` with a clone URL. On a memory that exists, `init` refuses `--repo`.
From 0.2.0, a command adds one to a memory that exists:

```sh
cd my-project && exograph repo add .              # or a clone URL
exograph repo add https://github.com/BurntSushi/memchr.git --ref HEAD --ref 2.7.4
exograph repo list
exograph repo remove github.com/BurntSushi/memchr
```

- **Nothing needs a restart.** Running servers take the change up within seconds; one that is
  busy with other repositories finishes those first. With no server running, `exograph sync`
  indexes it, or the next server that starts does. `status`, asked through your assistant,
  says how far each repository is, and for one that cannot be cloned or fetched, why
  (`sync_error`).
- **A local path stands for its origin** when that is a remote that answers, so what is
  pushed there is indexed. Otherwise the local repository itself is followed, unpushed
  commits included. The command says which it chose and why; `file://` before an absolute
  path always means the local one (not for a path with `%` and two hex digits in it, which
  git would decode).
- **A URL that may hold a secret is refused:** one with a password, or an http(s) one with a
  `?`. That goes for a checkout's origin with a `?` as well: give a clean URL, or `file://`
  for the local repository. A password in the origin is left out.
- **Without `--ref`** it follows the default branch, and the branch your checkout is on when
  the origin has it.
- **An id that is there already is refused.** `--id` gives the repository another one.
- **A shallow clone cannot be indexed:** use a full clone or its URL.

Release 0.1.0 does not have the command and does not follow the file. There, add a table to
`exograph.toml`, in the folder `init` printed (`~/exograph` by default), and restart every
client: one server indexes for all of them.

```toml
[[repo]]
url = "https://github.com/BurntSushi/memchr.git"   # or the path of a local repository
```

When some clients run 0.2.0 and any runs 0.1.0, restart them all as well.

### Check the clients

`init` prints what it did for each client. One that already has a server named `exograph`
is left as it is, so it may point at another memory: to connect it to this one, remove that
server in the client and run `init` again. Codex is the exception in 0.1.0: that `init`
replaces the entry without asking (seen with Codex 0.179.0), so run
`codex mcp get exograph` first. From 0.2.0, `init` leaves Codex's entry too, and says
for each client what the server that is there runs and how to replace it. Running `init` again only registers clients: it never
rewrites `exograph.toml`. `exograph init --help` lists the options.

What an assistant should do with the memory when a task starts and ends is one page of
instructions for any client, with steps for registering by hand:
[examples/memory-workflow](../examples/memory-workflow/README.md).

**Which memory a command uses:** the folder given with `--root`, else the one
`EXOGRAPH_ROOT` names, else `~/exograph`. If yours is in another folder, give the same
`--root` to every command in this guide, `init` and `ui` included.

## Read a line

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

## Self-hosted quickstart

**Preview in 0.1.0 and the portable Rust build.** You run the server and provide
HTTPS. The public website serves examples only. Start with invented data and
review the [open audit findings](../README.md#limits) before sharing real notes.
To add the web UI with `serve --http <addr> --ui`, you need
[0.2.0 or a build with the UI](#browse-your-memory).

**1. Create a private root.** On the server, [install Exograph](#install) and Git.
Use a dedicated account. Follow the installer's `PATH` instructions for that
account and check `exograph --version` works in the shell you'll use. Run
`mkdir -m 700 shared` in a private directory.
Save this as `shared/exograph.toml` (skip `init`, which sets up local clients).

```toml
schema = 2
organisation = "acme"

[people.alice]
teams = ["platform"]

[people.bob]
```

Alice can use the platform team's vault. Bob cannot. These rules protect **notes**.
Every authenticated caller can read all indexed code, commits and diffs in this
root. Use separate roots for repositories with different audiences. Keep the
files private too, since local file access bypasses HTTP credentials.

**2. Issue a separate credential for each client.** Run these commands on the
server in a private terminal. Each prints a JSON object with a one-time display
of the `token` value. Give each person only their own token via a secret manager.
Keep it out of logs, URLs and chat. These credentials expire after one hour.
Without `--expires`, they last until revoked.

```sh
exograph credential issue --root shared --as person:alice --expires 1h
exograph credential issue --root shared --as person:bob --expires 1h
```

These test clients act as the people themselves. For an assistant with its own
attribution, configure an [agent](#teams-and-access-by-hand) and issue its
credential with `--as agent:alice-assistant --for person:alice`.

**3. Start the server behind a TLS proxy.** Replace `memory.example.org` with
your own DNS name here and on the clients.

```sh
exograph serve --root shared --http localhost:8080 --allowed-host memory.example.org
```

Keep this process running. Terminate HTTPS at a reverse proxy on the same
machine with a valid certificate for that name. Forward `/mcp` to
`http://localhost:8080/mcp` over loopback. Preserve the public `Host`,
`Authorization` and MCP headers in transit, including `Mcp-Session-Id` on
responses and requests. Allow streaming responses. Exograph serves plain HTTP.
Keep its port private and leave `--allow-remote` off. Repeat `--allowed-host` for
additional names. A name alone accepts any port, while `name:port` requires
that explicit port. With a valid token, an unlisted external host or any
`Origin` on `/mcp` gets HTTP 403.

**4. Connect two clients.** In separate client profiles, choose Streamable HTTP
at `https://memory.example.org/mcp`. Send `Authorization: Bearer <token>` on
every request. For example, in each [Codex configuration](https://developers.openai.com/codex/mcp/),
add this table and start the client with its token in `EXOGRAPH_TOKEN`.

```toml
[mcp_servers.exograph_shared]
url = "https://memory.example.org/mcp"
bearer_token_env_var = "EXOGRAPH_TOKEN"
```

**5. Check both sides of the boundary.** Use the hosted tools in separate
sessions. Call `status` with `{}` in each. Check `server.identity_trust` is
`credential` and `server.chain` names the expected person. In Alice's session,
call `note_append` once with these arguments.

```json
{
  "vault": "team/platform", "note": "rota.md", "title": "Rota",
  "observations": [{"category": "fact", "text": "Handoff is Monday",
                    "provenance": "stated", "unsourced": "smoke test"}]
}
```

Call `read` with `{"vault":"team/platform","note":"rota.md"}` in both sessions.
Alice should see “Handoff is Monday”. Bob should get `not_found`, so the answer
doesn't disclose whether the note exists. A missing or revoked token normally
gets HTTP 401. Repeated failures can trigger rate limiting (HTTP 429).
The server commits writes to each vault's Git history. To
retire a test credential, find its ID with `exograph credential list --root shared`
and run `exograph credential revoke --root shared <id>`. See the
[transport contract](CONTRACT.md#74-credentials-and-transports) for details.

## Teams and access, by hand

`exograph init` makes a root for one person. The steps below build one by hand, with two
people, a team and an agent, to show what the access rules do.
[examples/team](../examples/team/README.md) is a script that adds a person and a team to
one person's memory, lets one of them leave, and checks what each identity sees; it also
says what to add to a memory that `init` made. To build the portable CLI from
a checkout, use the pinned Rust toolchain, a linker and Git.

```sh
cargo build --release --locked --manifest-path Cargo.toml -p exograph
export PATH="$PWD/target/release:$PATH"
```

`demo/` and `eval/` also need Python 3.9 or later, and the optional check of the
visualization uses Chrome. The demo scripts need a Unix shell.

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

**2. Index it.** The first sync clones memchr and indexes it. The original Rust
implementation took 14 s on 2026-12-11 on an Apple M4 Max, 52 s on an earlier day.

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

These examples use the root and the person of [Teams and access](#teams-and-access-by-hand).
With a memory that `exograph init` made, write your own name for `alice` and that memory's
folder for `myroot`: `init` printed both.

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
If the reply disappears, pause writes and
[check whether the append landed](guides/append-recovery.md).
The local check needs a baseline from **before** the write. Hosted writers
can check the note through the same service.

**Editing a note by hand is not supported.** The server cannot tell who typed a line.
A line with no stamp is given to the author in the note's frontmatter: in a note an
assistant created it is reported as that assistant's, and in a note a person created
as that person's with kind `unknown`. `sync` counts a line with no provenance tag or no
evidence as a defect. Paragraphs and plain bullets outside `sources/` are stored and
`read` returns them, but `search` finds only a note's title and its `- [category]`
lines.

On the portable source build an administrator can
[capture correction cases](guides/revision-cases.md) for a vault. This is off by default.

## Bringing existing notes in

As above, for a memory that `exograph init` made, use the folder and the name it printed for
`myroot` and `alice`. The default folder is `~/exograph`.

There is no import command. What works today is to copy a folder of Markdown into
`sources/` of a vault and run a sync:

```sh
mkdir -p myroot/vaults/person/alice/sources
cp -R /path/to/your/notes myroot/vaults/person/alice/sources/notes
exograph sync --root myroot --no-fetch
```

`search` then finds every line of every `.md` file there and `read` returns the files.
The lines have no author, the server never writes under `sources/`, and a new line can
cite a file by title as its source (`"sources": [{"title": "Exograph builds"}]`). Other
file types, and directories whose names start with a dot, are not indexed. A folder
copied anywhere else in a vault falls under the hand-edit rules above.

Exograph refuses a vault directory that is itself a symbolic link. Inside a vault,
it does not follow symbolic links to files or folders. To bring in linked notes,
copy the actual files or folders into `sources/`. In the [rewrite](RATTLE.md),
Status counts each symbolic link it encounters once under **Left out**, even if
the link is broken or points to something other than a note.

If the vault did not exist, run `git init` in it: the server does that only for a vault
it creates.

If the notes are already in another Exograph root, first
[compare the two roots](../scripts/compare-roots/README.md): it shows which decisions and
sources both hold, and changes neither.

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

To use these tools over HTTPS, follow the
[self-hosted quickstart](#self-hosted-quickstart).

## Browse your memory

The Brain Inspector is a web UI for your own memory. It is a preview, and it is in
**0.2.0**, but **not in 0.1.0**. With 0.2.0 installed, run
`exograph ui --open` (`~/.local/bin/exograph ui --open` if `~/.local/bin` is not on
your `PATH`). To build it from a checkout instead, with Node 22.12
or later (`ui/README.md`):

```sh
packaging/build-ui.sh --release
target/release/exograph ui --root ~/exograph --open   # or the folder `init` printed
```

It serves on `127.0.0.1` to you alone and prints a link to open (`--open` opens it). It
shows what you may read and nothing more, through the same checks as every MCP client. A
shared server adds the same UI, where each person signs in with their own credential:
`target/release/exograph serve --root <folder> --http <addr> --ui`.

In 0.3.0, Atlas opens in **Constellation** when you have notes. Search for a
title or path, choose a point and follow its connections. **Replay** shows how
those points connect. Use **As of** to see what held on a particular date.
Select **Classic** for the folder tree, filters, code explorer and Live firing.
The browser remembers your choice on this site.

To compare notes in the local inspector, Ctrl-click (Command-click on a Mac) or
middle-click a note result or sidebar link. The new tab opens signed in.
If a tab asks you to sign in, paste the whole link from the current run of
`exograph ui` into **Token** to continue on that page. On a shared server, sign
in separately in each tab with your own credential token.
