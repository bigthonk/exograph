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

## Check a private project after a switch

An old instruction and a fresh server can agree on the caller and every grant
while referring to different memories. Follow the [project check](WORKFLOW.md#check-private-project-memory-including-after-a-switch)
even if registration appears unchanged. For [managed Codex instructions](clients/codex.md)
keep using the installed `verify` command and the check of the live session.
If you cannot establish the root behind the instruction, stop.

For the Python replay client, pass `Project` explicitly. Supply the visible
policy separately from the user's intended destination. Never fill missing
policy fields from the launch. In a real session the binary and caller flags
come from the trusted launch. To try the check with invented data, run this
in Python from `examples/memory-workflow` after the build above. The example
sets up a disposable root and uses an alias in the instruction.

```python
import json, os, tempfile
from pathlib import Path
from replay import Client, Project, find_binary, seed

binary = find_binary(os.environ.get("EXOGRAPH_BINARY"))
script = json.loads(Path("script.json").read_text())
with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp).resolve()
    seed(binary, home / "current", script["memory"])
    (home / "alias").symlink_to(home / "current", target_is_directory=True)
    policy = dict(mode="ask", root=home / "alias",
                  chain=["person:alice", "agent:alice-assistant"],
                  vault="person/alice", note="projects/juniper-tasks.md")
    project = Project(policy, home / "current", "person/alice", "projects/juniper-tasks.md")
    chain = ["person:alice", "agent:alice-assistant"]
    with Client(binary, home / "current", chain, project=project) as client:
        client.identify(chain)
        answer = client.answer("Juniper rollback rehearsal")
        draft = dict(script["remember"][0], vault="person/alice", asked=False)
        print(client.remember(draft)["outcome"])  # proposed
```

`connection-only` skips automated project lookup and capture. An explicitly
requested manual lookup remains available through the ordinary workflow.
Both `ask` and `private` require an explicit vault and note on the draft.
The manual replay still requires `asked=True` for an
approved draft. It never infers approval from a policy name. Keep the normal
approval and evidence checks. A `Stop` means skip the operation. Only an empty
answer with `complete=True` supports saying nothing was found in that vault.

This checks supplied values in a local session the replay starts itself. It
does not parse prose, inspect a running editor, edit settings or enable CLI
fallback. Starting the server may update its index. The filesystem limits
below apply, including changes made before launch that leave no evidence.
Omit `project` only for the ordinary manual workflow without a project policy.

Run `python3 examples/memory-workflow/replay_test.py -k test_project` with the
binary built above. Disposable homes exercise stale roots, an alias, a changed
private target and fresh recall after explicit correction.

## Recover a closed local connection

Use the [interruption steps](WORKFLOW.md#if-the-connection-closes-mid-task) with the
manual workflow. Decide before the task whether to allow local fallback. Verify the
actual running registration first. If you only know what a new session would launch,
reconnect and start over. Keep approvals on. If the CLI cannot honor them, stop.

For example, the equivalent status check for the Codex registration is

```sh
/path/to/exograph call --root /path/to/root --as agent:codex --for person:alice status
```

Use your verified paths and caller. Keep the same flags for each call. Replace
`status` with the tool name followed by its JSON arguments. Arguments can be visible
to other processes and shell history. Use only in a trusted local environment where
that is acceptable. Never paste tokens, private data or configuration into a report.

The replay knows the launch because it starts the process. Its task opts in with
`Client(binary, root, chain, fallback_root=root)` and calls `identify(chain)` before
any work. Omitting `fallback_root` disables recovery. It compares canonical paths and
device and inode numbers, then checks local status before each fallback operation.
This assumes a trusted executable and stable local filesystem and configuration.
It cannot detect every in-place change or protect against concurrent path swaps.
The one-shot CLI needs a usable index. If the first server closed before it created
one, report that the memory is unavailable and restart the verified server.
The replay does not inspect a live editor, change registration or switch from
hosted credentials to local access. Only the optional check below can resume
a single save across sessions.

Run the in-session fallback tests with the command below. The separate
[single-save tests](#prepare-one-save-for-recovery) also cover a restart.

```sh
python3 examples/memory-workflow/replay_test.py -k recovery
```

They use disposable homes and two roots with identical grants, placing the decoy
in `EXOGRAPH_ROOT`. One test kills stdio before search. Another discards a successful
append reply and checks the line ID from a fresh process, one copy on disk and no
change to the decoy's notes. A missing or ambiguous save gets no automatic retry.
The simulation covers the synthetic single-observation writes in `script.json`.
A real client or model following these instructions remains unverified.

## Prepare one save for recovery

With permission for local recovery, use the **actual writer** for both
[`reconcile-append` commands](../../rattle/rust/crates/exograph/cargo/reconcile.md).
Two builds with the same version can differ. Check `reconcile-append --help`
on that executable. After approval and the duplicate check, capture the exact
request with the checksum of the existing note. For stdio, keep the original
harness from detailed `status.author`. The replay passes a client-reported
harness explicitly. A configured harness takes precedence. Only send once
after a successful capture. A definite refusal ends this attempt.
If the reply disappears, check the original request before considering another
save. The linked command guide gives the shell commands and input format.

From the repository root, build the portable writer, select it explicitly
and run the synthetic restart, conflict and unsupported-writer tests.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH_BINARY="$PWD/rattle/rust/target/debug/exograph"
python3 -B examples/memory-workflow/recovery_test.py
```

In the same shell, start the [private project example](#check-a-private-project-after-a-switch)
from `examples/memory-workflow`. Use `binary = find_binary(os.environ["EXOGRAPH_BINARY"])`
before seeding. Inside the temporary home, after defining `policy` and `chain`,
replace the client block with the following.
Assume approval for this observation on the existing estimate note. Choose a
new directory in a private location outside the root for each save.

```python
pending = home / "one-save"
policy["note"] = "projects/juniper-estimate.md"
project = Project(policy, home / "current", "person/alice", "projects/juniper-estimate.md")
item = dict(script["remember"][0], note=policy["note"], vault=policy["vault"])
with Client(binary, home / "current", chain, fallback_root=home / "current", project=project) as client:
    client.identify(chain)
    result = client.remember(item, recovery=pending)
    print(result)
```

The snippet normally receives a reply. If the connection drops during the
append, the client checks the uncertain save automatically. The tests below
simulate that interruption. **If the client itself stopped**
after sending, start a fresh session with the same verified settings, exact
approved item and saved directory. Run only this read-only check for the save.

```python
from replay import place

with Client(binary, home / "current", chain, fallback_root=home / "current", project=project) as fresh:
    fresh.identify(chain)
    result = fresh.recover(item, pending)
    print(place(result["loc"]), "write", result["write_id"])
```

Keep the root and directory through recovery. The earlier example uses a
temporary home that disappears when its context ends. The directory contains
the CLI baseline and `pending.json` with the checksum, writer attribution and
a digest tying the request to the launch, grants and project mode. Keep the
approved item separately. Remove the private directory when finished.

Only a unique new occurrence verified by a detailed read counts. A line ID
can repeat. A write ID distinguishes the occurrence. This cannot prove which
session sent it or whether the decision still holds. A `Stop` means follow
the [manual inspection steps](WORKFLOW.md#if-the-connection-closes-mid-task).
Even `unchanged` leaves open a write in flight. Missing access or evidence
leaves the outcome unknown. Never resend on that basis. This option requires
one observation, an existing note, append-only history and an uncut read
within 2,000 lines and the tool size limit. It excludes relations and per-call
models. Without `recovery`, the existing in-session presence check still applies.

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
