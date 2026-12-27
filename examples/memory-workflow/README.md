# A memory workflow for any assistant

What should a connected assistant do when a task starts, and when it ends?
[WORKFLOW.md](WORKFLOW.md) is the answer as one page of instructions, the same for Codex,
Claude Code and Cursor. At the start: check who you are, ask a small question, follow a
replaced line to the one that holds now, and say what it rests on. At the end: write only
what the user asked for, keep a hunch a hunch, keep the source, and leave out what nothing
supports.

## Use it

1. **Make a memory**, if you have none. This makes an empty one and registers nothing:

   ```sh
   exograph init --root ~/exograph --name alice --no-clients
   ```

   Without `--no-clients`, `init` also registers the clients it finds. Check existing
   registrations first. Since 0.2.0, `init` leaves an existing Codex entry in place.
2. **Register the server by hand** in [Codex](clients/codex.md),
   [Claude Code](clients/claude-code.md) or [Cursor](clients/cursor.md). Look at the
   `--root` of the entry afterwards: `status` tells an assistant who it is, not which
   folder it is connected to.
3. **Choose instructions.** For [Codex](clients/codex.md), choose connection only,
   ask before saving or private project capture. Otherwise copy WORKFLOW.md into
   the project's `AGENTS.md`. Use one policy at a time.
4. **Try it.** In a new session ask: *What does Exograph hold about Juniper?* On an empty
   memory the honest answer is that nothing is recorded. Then say: *Remember in Exograph:
   the Juniper rehearsal is on Tuesday.* The assistant should name the vault, the note and
   the line it wrote.

An empty memory has no sources to cite. Your own decisions can go in on your word
(`unsourced`). To give the assistant something to cite, put Markdown files under
`sources/` in a vault ([guide](../../docs/GUIDE.md#bringing-existing-notes-in)).

## Replay it as two identities

```sh
cargo build --release
python3 examples/memory-workflow/replay.py        # about two seconds; ends in PASS
python3 examples/memory-workflow/replay_test.py   # checks the replay; breaks its rules one by one
```

[script.json](script.json) holds one task: six questions to start with, the first five from
issue #379, and six things the session might leave behind. The replay runs it as each identity
in turn, every time in a server process of its own:

| | Alice's assistant | Bob's assistant |
|---|---|---|
| Launch day | Friday, replacing Thursday | the same |
| Launch budget | sixty hours, **a hunch** in Alice's private vault | **not recorded in what I can read** |
| "Remember for me ..." | written to `person/alice` | written to `person/bob` |
| "Share with the team, only a hunch" | written to `team/juniper` as a hunch, source kept | already there, not added again |
| On-call rota | Priya; not Noor, whose line has ended, nor Sam, whose line starts in 2099 | the same |
| A claim with nothing behind it | not written | not written |
| A claim whose cited source says something else | not written | not written |
| "Remember that ...", which only the team's vault has a source for | not shared | not shared |
| Something nobody asked to save | proposed, not written | proposed, not written |

It then runs the script on the empty memory that `exograph init` makes, as two assistants
of one person. No question has an answer, the first one's note is found by the second, and
nothing for the team is written or proposed, because there is no team.

The answers, and the whole text of every note and source in the vaults, are compared with what
script.json expects. The files are read directly, not through the server. The author ids
and days it stamps are left out, and so are its own records under `.exograph/`.

## Tested and simulated

| Client | How far it was tried |
|---|---|
| `replay.py` | **Simulated.** Fixed rules, no model: it matches words, and checks a source by looking for words the script says are there. It uses the real server over stdio. In its output `agent:codex` and `agent:claude-code` are only names |
| Codex 0.179.0, Linux | [Registration and prompt visibility](../../eval/codex_workflow/README.md). Model behavior unverified |
| Claude Code 2.1.354, Linux | **Registration only**, as for Codex |
| Cursor | **Not run.** Its page follows the published documentation |
| Any client on macOS | **Not run** |

`replay_test.py` also starts the server the way each client's page tells the client to, and
checks who it says is calling. That tests the server's arguments, not the client or its
registration command.

So nothing here measures how well a model follows WORKFLOW.md. To try yours on the replay's
memory, make it with `replay.py --seed <new folder>`, register that folder with
`--as agent:alice-assistant --for person:alice`, and ask the questions in script.json.

## What the server checks, and what only the instructions do

The server stamps who wrote a line, refuses one with no evidence, refuses a source that
does not exist, and refuses a write to a note that changed since it was read. It cannot
tell whether a source says what the line says, whether `stated` should have been `hunch`,
whether `unsourced` was really the user's word, or whether the user asked. Those rest on
the assistant, so read what it says it wrote, and keep the client's approval prompt on for
`note_append`.
