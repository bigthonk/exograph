# Who reaches what on a hosted server, and until when?

A builder, a reviewer, a person, their assistant and a stranger each hold a credential of
one hosted Exograph. This evaluation starts that service, lets each of them try everything,
and ends their credentials while they work. Its data is invented. It needs no model, no key,
no account and no network but the loopback address.

## Run it

From the repository root, on Linux or macOS, with Python 3.9 or later, git and a limit of at
least 1,024 open files:

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 eval/hosted_identity/run.py --binary rattle/rust/target/debug/exograph
python3 eval/hosted_identity/hosted_identity_test.py    # the rules themselves, no server
```

It takes about 20 seconds. It prints the matrix as it was observed, the times it measured
and `PASS` or `FAIL`, and exits 0 for a pass alone. `--out report.json` writes all of it,
`--rounds 30` times more revocations, and `--keep DIR` leaves the roots and the servers'
logs for you to look at, unless a token is found in them. CI does not run it.

## The access matrix

`rw` reads and writes, `r` only reads, and `-` gets the answer of a vault that does not exist.

| Credential | `org` | `team/platform` | `team/review` | `team/research` | `person/alice` | `person/dana` | `agent/builder` | `agent/reviewer` | `agent/assistant` | `agent/relay` |
|---|---|---|---|---|---|---|---|---|---|---|
| builder | rw | rw | - | - | - | - | rw | - | - | - |
| reviewer | rw | rw | rw | - | - | - | - | rw | - | - |
| alice | rw | rw | - | - | rw | - | r | r | r | r |
| assistant for alice | rw | rw | - | - | rw | - | - | - | - | - |
| relay for alice | - | rw | - | - | - | - | - | - | - | - |
| builder for alice | rw | rw | - | - | rw | - | - | - | - | - |
| assistant | rw | - | rw | - | - | - | - | - | rw | - |
| relay | rw | - | - | - | - | - | - | - | - | rw |
| dana | rw | - | - | rw | - | rw | - | - | - | - |

Every cell is tried: a `read` of the note there and a `note_append` to the vault. What
`status` and `/api/session` report has to agree. The table is written out by hand in
`fixture.py`, from [contract](../../docs/CONTRACT.md) 7.1 and 7.3. Rows worth a second look:

- **builder** and **reviewer** belong to one team. Only the reviewer is also in `review`,
  and neither reads the other's own vault.
- **alice** reads the vaults of agents that she or her team owns, and cannot write to them.
  So what an agent keeps to itself is open to every person of the team that owns it.
- **assistant for alice** has a `ceiling` without `agent`, so it reaches less than she does.
  It hands on to two others. **relay for alice** has a ceiling of `team`. **builder for
  alice** has none of its own, and the assistant's still holds for it.
- **assistant** acts as itself, in a team that Alice is not in. She owns it and sees that it
  made calls, but not where in that team's vault.
- **dana** is the stranger: `org`, her own team and herself.

**Code is no part of this.** Whoever holds any working credential reads all indexed code,
commits and diffs of the root. The run finds the same file, commit and diff with all nine,
Dana's included. Repositories for different audiences need different roots.

## What is checked

- **Restricted notes stay out of sight.** Each vault holds one note with a word of its own,
  and all of them cite the same line of code. `search`, `links`, `read`, `map`, `symbol`,
  `history`, `status` and the UI's activity, graph, review, trace and event routes are asked open
  questions. No answer may hold the word or the name of a vault out of reach, and those
  that name notes must name every vault within it. Lists are read page by page as well.
- **Nor does anything show that they are there.** A new note goes into each vault in turn.
  Whoever cannot read that vault must get the same answers as before, with the same counts,
  pages and `more`. For its readers they must change.
- **All that is sent counts.** Every answer in the run, with its headers, errors and
  stream events, may hold no word and no name out of the caller's reach but those the
  question itself held. For a refused token everything is out of reach. A tool's answer is
  one message, its text is the same JSON as its `structuredContent`, and no header may
  appear that is not on a short list. Two answers of one route and status must have the same
  headers, but for `Connection`, `Content-Length`, `Date`, `Mcp-Session-Id` and `Retry-After`:
  whether one of these is there, and what it says, is not compared. A page of `/api/trace`
  may have no member that the contract does not name.
- **Calls of others.** Alice sees the calls of her assistant that the server recorded, as the
  assistant itself sees them. A call that is in neither view goes unnoticed. Each event must be the
  whole one less the places she cannot read, their counts and the words of the question about
  them. So must the reviewer's own earlier calls once it has left a team.
- **Leaving a team.** The reviewer is taken out of `review` in `exograph.toml` while it is
  connected. From its next request on, the session that was open and a new one get `not_found`
  for the note there and `refused` for a write, and no file changes. In the trace and in the
  live stream, its calls about that note must look like the same calls about none.
- **Continuing a walk.** The assistant for Alice and the builder each save a cursor
  before a permission change. See [the second page](#the-second-page) below.
- **Writes land where they may.** After every caller has tried every vault, and once without
  naming one, the notes on disk must be the ones allowed, with their text. No other file may
  be new or changed anywhere below `vaults`, but for git's own and the records of the vaults
  that were written to.
- **Asking by name tells nothing.** The answer about a restricted note must equal the answer
  about a note that does not exist, but for the names in the question, and that answer is
  `not_found` or no hits. A refused write and a correction that points at a restricted line
  are held to the same. For a caller who may read the note the answers must differ, or the
  question could not have shown a leak.
- **Authors.** The note of each vault in the matrix and each note of the write test has its
  writer's whole chain, owners and `identity_trust: credential`, for every reader. Who wrote
  the other notes, such as the assistant's handoff in `org`, is not checked. An `author`,
  `agent`, `chain` or `principal` argument is refused.
- **Credentials end.** Expiry, revocation and replacement, for the credential itself and
  for those exchanged from it, two links down as well: in an open session, on an open
  connection, after a reconnect, asking for the last answer again, opening a session,
  exchanging and at `/api`.
- **Live streams end** in three cases: the credential itself expires, it is revoked, or the
  one two links above it is revoked. Until it says `denied`, the stream may not be sent a
  call that was made after that. No stream is open while a credential is replaced, nor for
  an exchanged one that expires with its parent.
- **Sessions.** One outlives a dropped connection. It does not outlive `DELETE` or a restart
  of the server, and another credential cannot use it, even one for the same agent. The
  answer is that of a session that never was.
- **Bad tokens** all get one answer, no sooner than 100 ms, with and without an open session.
  The eleventh wrong try for an id within a minute gets `429`. The right token still works
  beside it, and clears the count.
- **Tokens stay secret.** The run looks for every token it was given, whole or half of its
  secret, in every answer, header and stream, the servers' logs, the root with the unpacked
  history of its vaults and the names of its files, the list of processes, the servers'
  environment (on Linux) and its own report. A new token may be in the one member that
  hands it over, and nowhere else.

## The second page

The command above runs this check on a disposable service of its own. Look for
`seen: pagination` in the output, or the keys starting with `pagination ` under
`seen` in the `--out` report. Numbers count entries **after** the first page.

The assistant acting for Alice reads six notes with distinct words and writes a
handoff in `org`. Both readers search for the shared word and follow the handoff's
`evidence` edges. The first page holds the one organization note. Alice can also
read two personal notes and three platform notes. The builder can read the three
platform notes. The run checks those lists before each change, takes fresh one-entry
pages, changes access, then tries the saved cursors in the open session and a new one.
It restores the original permissions between changes.

| Change | Assistant's `search` | Assistant's `links` | Builder's `search` and `links` |
|---|---|---|---|
| Remove Alice from platform | 2 personal hits | `cursor_expired` | 3 each |
| Narrow the assistant's ceiling to `org` | empty page | `cursor_expired` | 3 each |
| Revoke the assistant's credential | HTTP 401 | HTTP 401 | 3 each |

`search` resumes at the saved offset in the list the caller can read now.
`links` ties its cursor to the visible index. An empty page must contain an
empty list and `more: false`. A cursor error must say `cursor_expired`. Neither
substitutes for the other. The run checks every page and error for restricted words
and vault names, line IDs and checksums, then starts over without a cursor to
check the remaining entries.
Missing evidence, an absent cursor or an unsupported tool fails the check.

`symbol` (outline) and `history` (log) each have one more entry for both readers
until revocation. A revoked credential must get HTTP 401 on all four continuations
and on initialization, so there is no new session to continue in. This checks MCP
tool calls with the first entry still readable and no intervening writes. It does
not test concurrent edits, other sort orders or policy changes between pages of
the UI's HTTP routes.

## When a credential stops working

Measured on one Linux machine with a debug build, in two runs of 30 revocations of a
credential in use. What must hold is in the last column. The times are only what this
machine did.

| Event | Observed | Judged |
|---|---|---|
| `credential revoke`, start to end | 7 to 39 ms | |
| Requests after the command has ended | none served | none may be |
| Requests while it runs | the last one served began 33 ms after the start | either answer, and never served again after a refusal |
| Requests after `expires` | none served | none may be, and none refused before |
| Exchanged credentials | end with their parent, at once | the same |
| Open `/api/events` stream | `denied` within 1.1 s, or 0.03 s once somebody makes another call it shows, then closed | within 20 s, nothing after it, and no call made after the end |
| Open MCP event stream (`GET /mcp`) | still open a second later, with nothing sent | nothing may be sent |
| A write whose head came before the revocation and whose body came 2 s after | served, and the note was written | written down, not judged |

The last row is worth knowing. The server looks at a credential when it has a request's
head, and it sets no time limit on the body (`body_timeout` in
[exo_http](../../rattle/rust/crates/exo_http/src/server.rs) is `None`). Contract 7.4 promises
a refusal from the *next* request on, so a request already begun can still land. A proxy that
takes in whole requests, with a time limit, before it passes them on closes that window.

## Replacing a worker's credential

The order the run checks, with no gap in service:

1. `exograph credential issue` for the same chain. Both credentials work.
2. Move the worker over. It has to open a new session: the old one answers `404` to the new
   token.
3. `exograph credential revoke` the old one. Whatever was exchanged from it ends as well.

Lines written before and after have the same author. The write log tells the credentials
apart by their `ref`, as `exograph credential list` prints it.

A worker that reconnects without ending its sessions can use up its places: 32 for a
credential and those exchanged from it together. A new credential has places of its own.

## Check your own server

`exograph credential list --root <root>` says who holds what and until when, without tokens.
To see what one credential reaches, ask as its holder. This needs `--ui`; without it, call
the `status` tool. In Bash or zsh the token goes in unseen and is in no command line. The
first line turns tracing off, which would print it, and `-q` keeps curl from reading a
`.curlrc`, which could:

```sh
set +x
read -rs TOKEN      # paste the token, then Enter
printf 'Authorization: Bearer %s' "$TOKEN" | curl -q -s -H @- https://memory.example.org/api/session
unset TOKEN
```

`vaults.read` and `vaults.write` are that credential's row of your matrix. After a
revocation the same command has to say `unauthorized`.

## What it does not show

It tries examples, and is no proof: a fault that shows only in a call the run does not make
stays unseen. Beyond that, it leaves out:

- TLS, a proxy, and callers from several addresses.
- Whether the time an answer takes tells a restricted note from none.
- Tokens in process arguments between the looks. The run lists the processes once for each
  of its five servers, and checks every command that it starts itself.
- Several writers at once, or a server that is killed.
- The pages of the UI. Only the routes they call are asked.
