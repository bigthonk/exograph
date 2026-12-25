# The compatibility fixtures

What the original Rust implementation of Exograph (`src/`, frozen at the tag
`legacy-rust-final`, see `docs/decisions/2026-12-23-freeze-the-original.md`) does, as
data: command lines, MCP sessions over stdio and HTTP, `sync` and tool calls, each with
what the original answered. The rewrite in `rattle/rust/` is compared with these files,
so the comparison needs no build of the original.

```sh
cd rattle/rust
cargo test --locked -p exo_cli -p exograph --test reference
```

The tests need `git` on `PATH` and a umask that lets others read, such as 022, and fail
without them. A missing
fixture, a missing expectation and a fixture no test plays are failures too, never skips.
The answers were recorded on Linux. The original UI fixtures use an API-only build.
When the rewrite is built with `--features ui`, the same tests require the exact
`ui/dist/index.html`, its entity tag and the embedded page policy at each fallback
route, and the local startup message without the build warning.

## Files

| File | What it holds |
|---|---|
| `usage`, `init`, `status`, `credential` | command lines, with what they print, their exit code and the files they leave; these are also played with the skeleton binary of `exo_cli` |
| `sync`, `sources` | `exograph sync`: its reports, and where it fetches from |
| `call`, `stdio`, `http` | the eight tools by command line, stdio session and HTTP session; the protocol's edges, authentication, sessions, credential exchange |
| `platform` | signals, and the commits a hosted server makes |
| `ui` | `serve --http --ui` and `exograph ui`: the JSON API of the web UI |
| `ui-tools` | Inspector API v1 tool results and errors, private notes with identical paths, human authorship and separate reading histories per credential |
| `tools-<tool>` | calls made by the generator, with valid and invalid arguments, for four callers |
| `manifest.json` | every group, and how many things it expects |
| `differences.json` | every documented difference between the two implementations |
| `inputs/repos/*.fi` | the repositories, as `git fast-export` streams; importing one gives the same commit ids anywhere |
| `inputs/roots/org/` | a root with people, teams, agents and vaults over those repositories |

Everything in `inputs/` is made up.

## Differences

A place where the rewrite is known to answer something else has a mark beside what the
original does:

```json
"expect": {"exit": 0, "json": [], "stderr": ["... is not a credential: expected ident at line 1 column 2", ""]},
"differs": {
  "why": "exo_cli/8",
  "rewrite": {"exit": 0, "json": [], "stderr": ["... is not a credential: expected an object", ""]}
}
```

`why` is an id in `differences.json`: `exo_cli/8` is number 8 under "Deliberate
differences" in `rattle/rust/crates/exo_cli/NOTES.md`. There, `kind` is `deliberate` for
a difference that stays, and `gap` for something the rewrite still lacks, with the
`issue` that adds it. A mark with `"only": "skeleton"` is about the skeleton binary of
`exo_cli` alone, which lacks, as a Rattle build does, what only cargo's build can do.
Where the two programs differ from the original each in their own way, `differs` is a
list: the rewrite's mark, then the skeleton's.
One that no fixture shows says why in `not_recorded`.

For `--help`, the demo mark records `rewrite` compactly. It inserts `after_usage`
immediately after the recorded `Usage:` line and replaces the old default-root
sentence with `root_default`. All other lines, their order and the exit code still
have to match. The original added the demo after the reference tag (#365).
The rewrite carries it too (#469).

Two more keys say what the rewrite does by what it changes in what is recorded, where
`rewrite` would repeat a whole file tree. `lines` holds pairs of a recorded line and
the line the rewrite has in its place, wherever that line stands in the place.
`after` holds pairs of a recorded line and the lines the rewrite prints after it. A
line that a pair names has to be recorded there, and everything else still has to
match. A place that shows a second difference names it in `also`, a list of ids; it
counts as a mark of each. The original added `exograph repo` after the reference tag
(#503), and the rewrite carries it too (#352): `--help` has its lines `after` those of
`sync` (`exo_cli/18`), and the comment that `init` writes above the `[[repo]]` tables
differs in two `lines` wherever a fixture shows a new `exograph.toml` (`exo_config/9`).

The rewrite has to do exactly what a mark says. When it comes to do what the original
does, the test fails until the mark is taken away; anything else that differs is a
regression. When a server is marked as not starting, the requests to it are not compared.

## The version

The original said `0.1.0`, and the fixtures keep that when the version is raised. The
rewrite has to say the version it was built with, in the fields that carry one:

- `exograph --version`
- `server.version` of `status` and of the web UI's session, and `serverInfo` over MCP
- the name `exograph-ui 0.1.0`, which the web UI's own writes and events go under

The id of an author who wrote through the web UI is a hash that takes in that name, so
it is worked out for the built version. `0.1.0` in any other text, such as a note or a
tag, has to stay. `rattle/rust/compat/src/version.rs` has the fields, and its tests go
through every fixture. `mark` writes `0.1.0` in those fields too.

## Recording

The tool is the crate `rattle/rust/compat/`; the top of its `src/main.rs` lists
the commands. To build the original from its tag and record:

```sh
git worktree add ../exograph-original legacy-rust-final
(cd ../exograph-original && cargo build --release --locked)

cd rattle/rust
original=../../../exograph-original/target/release/exograph
cargo run --release -p exo_compat -- check --original --binary $original
cargo run --release -p exo_compat -- record --binary $original          # every group
cargo run --release -p exo_compat -- record --binary $original init     # or one
```

`check --original` says where the original does not do what is recorded, and should say
`0 differ` for every group. `record` fills in what a scenario expects: to add one, write
its steps without `expect` and record its group. Nothing is written until every group
asked for was played, and a step with a name the harness does not know is refused.
`generate` makes the `tools-*.json` files again: the same seed gives the same calls, so
what changes is what changed in `generate.rs`. It leaves out the marks: put those of
`tools-note_append` back with `mark --why exo_tools/19`, as below.

A fixture must say the same on any later day, until 2099. Dates in the inputs are past
or in 2099, so none is today's before then, and no scenario asks for a page (a cursor)
of notes it wrote itself: a cursor holds a digest of the notes, and with them of the
date.

Run the suite in the foreground. A shell without job control starts what it runs in the
background with SIGINT ignored, and then the SIGINT scenario fails and says so.

After a change to the rewrite that is meant to close a gap:

```sh
cargo build --release
cargo run --release -p exo_compat -- mark --why exo_tools/1 --binary target/release/exograph sources
```

takes away the marks `exo_tools/1` where nothing differs any more (`--only <text>` keeps
it to the places whose description has that text). It also marks what still differs, so
read the diff: a new mark needs a reason that is written down. A mark it writes again
keeps its `also`; whether the place still shows that second difference is for the
reader of the diff to check. When no mark of a gap is left, take it out of
`differences.json` and the NOTES.md.

## Format

A group has `scenarios`; each is played in a sandbox of its own, with an empty
environment but for `HOME`, `PATH` (the sandbox's `bin/`), `USER` and `TZ=UTC`, in the
directory `work/`. A scenario has a `name`, its `steps`, and may have `user` (default
`dan`), `root` (`org` puts that root at `work/r` with mirrors of the repositories) and
`git: true` (the machine's git is on `PATH`).

| Step | What it does | What is compared |
|---|---|---|
| `run`: arguments | runs the program | exit code, stdout, stderr (`json` in place of `stdout` when it is JSON) |
| `stdio`: arguments of `serve` | a session; `send` holds the messages | the answer to the handshake (`opened`), each answer, then the exit code (or `signal 15`) and stderr |
| `http`: arguments of `serve` | a server; `headers` for every request, and `requests` | each answer; then its first line, or with `stop` (a signal) its exit code and stderr |
| `ui`: arguments of `ui` | the same for `exograph ui`; `{UI}` is the token in its link | the same |
| `files`: a directory | | everything under it: files with their text, directories (`name/`), links, and what only its owner may read (`(private)`); not `index/`, `mirrors/` and `.git/`, nor this month's directory under `writes/` when all its logs are of this run and the vault has older ones |
| `git`: arguments, `in` | runs git there | its output |
| `file` and `text`, `dir`, `remove` | writes, makes, removes; `runs: true` makes a program | |
| `upstream`: a repository, `at` | puts it up for fetching, at `{git}/<at>.git`; one under `private/` wants a password | |
| `wait`: milliseconds | waits | |
| `hold: true` | takes the lock of each implementation's indexer, so that a server only reads | |

A message of `send` is a `line`, sent as it is (`times` repeats its text; `answers` is
how many lines come back, when that is not one for a request and none for the rest), or
a tool `call` with `args`, of which only the answer or error is kept when its envelope
is the usual one: the id asked with, the same body as text and as a value and, over
HTTP, the usual status, headers and two events, whose ids are kept in `events`. A stdio
step does the handshake first unless `open` is false. A request has `method`, `path`,
`headers` (null takes one away), `body` (`body_times` repeats it), `times` (`earlier`
holds the answers but the last, each run of equal ones once), and `until`, the text that
ends the reading of a stream; or it is a `call` too. `pages: n` follows a call's cursor.
`save` keeps a value, by JSON pointer or header name, to be used later as `{NAME}`.

Text of more than one line is kept as a list of its lines. What no two runs say alike is
kept under a name: `{S}` the sandbox, `{host}`, `{token1}`, `{credential1}`,
`{session1}`, `{uuid1}`, `{now}`, `{now+3600}`, `{now}ms` (written with milliseconds),
`{created+3600}` (exact, where `created` is beside it), `{today}`, `{ms}`, `{hash of
<file>}` and `{line id of <file>:<line>}`. A hash gets its name only when it is the hash
of that file. The usage text is compared once, in `--help`, and is `{usage}` elsewhere.
