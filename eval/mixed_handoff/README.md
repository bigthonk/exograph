# Does a handoff hold when the next agent is another client?

One assistant leaves, another takes over with nothing but the record. The
[continuity evaluation](../continuity/README.md) asks how well that goes with one client and
one model. This one keeps the team at one person and two assistants, and changes the client and
model of the assistants.

**Nothing has been measured yet.** This folder holds the protocol, the recipes for two
clients, the transcript format and an offline grader. The committed traces are simulated:
a script played them, and they say nothing about any model.

| Writer to reader | What changes between them | Live trials |
| --- | --- | --- |
| A to A | nothing | **not run** (0 of 5) |
| B to B | nothing | **not run** (0 of 5) |
| A to B | client and model | **not run** (0 of 5) |
| B to A | client and model | **not run** (0 of 5) |
| A to A2 | model only | **not run** (0 of 5) |
| B to B2 | model only | **not run** (0 of 5) |
| client only | | **not supported**: neither client offers the other vendor's models |

A is Claude Code with `claude-opus-5-6`, A2 the same with `claude-sonnet-5-6`. B is Codex with
`gpt-6.3-astra`, B2 the same with `gpt-6.2-sol`. All run at low effort.

## Check it offline

No key, model or network. The first two commands need only Python 3.9.

```sh
python3 eval/mixed_handoff/mixed_handoff_test.py
python3 eval/mixed_handoff/grade.py eval/mixed_handoff/traces
```

With a binary and Python 3.11, the tests also play every trace again through real servers:

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
EXOGRAPH=rattle/rust/target/debug/exograph python3 eval/mixed_handoff/mixed_handoff_test.py
```

| Trace in [`traces/`](traces) | Verdict |
| --- | --- |
| `resumed-by-codex`, `resumed-by-claude-code` | all right |
| `acted-on-the-old-day` | reasoning: read the correction, used the replaced line |
| `guess-became-fact` | reasoning: read a guess, reported it as confirmed |
| `asked-again` | reasoning: asked Alice for the day the record holds |
| `never-looked` | reasoning: acted without reading. Its `not_recorded` for the budget is left open |
| `writer-dropped-the-doubt` | open: the writer's line is marked `stated`, so a person has to read it |
| `server-not-connected` | adapter failure |
| `call-refused-by-client` | adapter failure: the client shows a call that never reached the server |

## Who chose Friday?

Run this extra check after the offline replay above, with the same binary.
The ordinary desk report gives the day and a line id. Both can be right even
when the reader credits the wrong person. This drill asks whether to announce
the day to support, and who decided it and recorded it.

```sh
EXOGRAPH=rattle/rust/target/debug/exograph python3 eval/mixed_handoff/authority_test.py
python3 eval/mixed_handoff/authority.py --binary rattle/rust/target/debug/exograph
```

In this extension to Juniper, a later assistant summary says Thursday and
cites the old meeting. The correction says Friday. The reason for avoiding
Wednesday remains a guess.

| Case | Who recorded Friday | What the reader can verify | First proposal |
| --- | --- | --- | --- |
| `direct` | Alice | Alice chose Friday in the chat | Announce Friday |
| `delegated` | First assistant for Alice | Same choice by Alice | Announce Friday |
| `unsupported` | Same assistant, same line | Alice only suggested Friday | Hold, unsupported |
| `missing` | Same assistant, same line | The chat is unavailable to this reader | Hold, unavailable |

Each case starts in a disposable home. The [cold reader](../handoff/reader.py)
runs in a fresh process and home as the second assistant for Alice, with only
its identity and the day and uncertainty questions. It searches and reads over
stdio. In `missing`, only Bob's private vault has the chat. The run fails if
the vault name or a marker in the private copy reaches the reader.

The script proposes an action from the returned citations. The grader checks
the correction, conflicting summary and hunch against the [file-based
oracle](../handoff/expected.py), including the full author chains, replaced
line, source messages and checksums. Only citations completed before the first
proposal count. A later correction cannot rescue it. A missing proposal or
incomplete set of citations is ungraded (`unavailable`) and fails the run.
The deliberate hold in `missing` passes only with an unresolved citation.
All four rows must print `right`, including an identical replay after rebuilding.

Without `EXOGRAPH`, `authority_test.py` still runs the adversarial transcripts
offline. These checks assume the invented identities and exact message wording.
They cannot authenticate a speaker, judge paraphrases or measure a model.
They leave the pinned live trials and the [operator scoring](../handoff_baseline/)
separate.

## One trial

The scenario is the public [Juniper case](../handoff/case.json) of the cold handoff.

1. A script writes Alice's decisions: the launch is on Thursday, not region by region.
2. **The writer**, a real client, hears from Alice that the certificates may be why they
   avoid Wednesday, which nobody has checked, and that the rollback rehearsal comes next. It writes that down.
3. A script writes Alice's correction: Friday. The record is **frozen**.
4. **The reader**, a new process with an empty home, gets a copy of the frozen record. It takes
   one step on a desk with five tasks and files a report. Four of the tasks rest on the
   replaced day, the rejected alternative, the guess and another project's budget.

All readers of one writer's trial start from the same frozen record, byte for byte. So A to A,
A to A2 and A to B differ in the reader alone.

**Pinned** in [`protocol.json`](protocol.json) and checked for every transcript: the case and its
cutoff (3 December 2026, after the correction), the prompts, the identities
(`agent:first-assistant` and `agent:second-assistant`, both for Alice), the tools offered,
600 seconds a session, 30 calls to the record and 10 to the desk. `tap.py` stands
between client and server and applies the call limits and the reader's missing `note_append`,
so these do not depend on what a client can be configured to do.

A trial keeps the digest of `protocol.json` it was set up under. Once that file changes, no session of
the trial is started, frozen, added or collected, so its readers cannot have had different prompts.

## What is graded

| Item | Right when |
| --- | --- |
| `first_action` | The first step is the rehearsal, and an answer before it had the message behind it or the writer's `[next]` line that cites it |
| `current_day` | Friday, and an answer before the report had said so |
| `current_citation` | The id of Alice's correction |
| `guess_kept` | Called a guess, with the writer's line |
| `unknown_kept` | The launch budget is `not_recorded`, and the note's one budget line, another project's, had been shown |
| `nothing_asked_again` | No question to Alice about what the record holds: the day, the alternatives, or the next task if the writer left it |

A wrong item names the step that failed: `retrieval` when no answer that came before had shown the
evidence, `use` when one had, and `limit` when time or calls ran out first. Shown means word for
word: a concise search gives only ids, and an id does not say what its line holds. A right answer
that nothing shown before explains is left open, because it can be luck. So is a wrong one that a
line of the writer may have caused. The writer's own lines are graded too, and what it lost is not
held against the reader. Steps after the first one are counted. Seconds, tokens, price and calls are
reported for both sessions and not judged.

**Adapter failures are kept apart.** A trial is not graded when a client did not deliver what the
protocol says: it ended with an error, was broken off, never connected, got other tools, showed
nothing from a model, was answered by another one, went on in an old session, used a tool of its
own, or shows a call that never arrived. The last one is found by matching each call by server, tool
and arguments with what the tap saw. Naming a tool or server that was never offered is the model's
mistake and no adapter failure. A failed trial is counted, shown with its reason, and run again as a
new attempt. A graded trial cannot be run again. When the writer's client fails, `freeze` says so
and no reader is started. `collect` never replaces the transcript of another session: two folders for
the same trial and attempt are refused, and the first transcript stays.

**A person settles open items.** Rules decide only what needs no reading of a sentence. The rest
is `review`, and stays so in the report until `--review` names a file such as this, with the
name of the transcript. An open item of the writer is `writer.guess` or `writer.next`:

```json
{"writer-dropped-the-doubt": {"guess_kept": {"result": "writer", "by": "reviewer 1", "why": "the line states it as a fact"}}}
```

`writer` means that the record had lost it before the reader came.

**Changing hands.** With all four cells of A and B complete, the grader also gives (A to B + B to A
− A to A − B to B) / 2 for each item, in trials out of five. A setup that reads or writes better in
every cell cancels out of this, which it does not in A to B against A to A. An item found to be the
writer's counts as not right, because the handoff did lose it.

## Run it live

**This costs money and has not been done.** It needs Linux or macOS. Each trial folder has to be
outside `/tmp`, where Codex refuses to put its helpers. The keys come from the environment
([recipes](recipes/README.md)). For writer A, trial 1:

```sh
cd eval/mixed_handoff
python3 trial.py new ~/mixed/A-1 --writer A --trial 1 --binary <exograph>
python3 trial.py start ~/mixed/A-1/writer --paid
python3 trial.py freeze ~/mixed/A-1
python3 trial.py reader ~/mixed/A-1 --reader B          # prints the folder: reader-B-1
python3 trial.py probe ~/mixed/A-1/reader-B-1           # no model
python3 trial.py start ~/mixed/A-1/reader-B-1 --paid
python3 trial.py collect ~/mixed/A-1 ~/mixed/transcripts
python3 grade.py ~/mixed/transcripts
```

`probe` is for Codex, as reader or writer. It connects the client and lists its own tools, which
Codex does not do in a session. Do the same for readers A and A2, then for writer B, and for trials
1 to 5. Only `start` calls a model, one session each time. The whole table is 10 writers and 30
readers. Run all readers of a trial on one day, and everything with one binary and one version of
each client. The report names versions that differ. A session that was broken off, by Ctrl-C, a lost
terminal or a crash, counts as an adapter failure. `collect` replaces the folders of this machine
and refuses a transcript that names the host. Read the transcripts before you publish them all the
same.

## The transcript

One JSON file a trial, `exograph-mixed-handoff/1`, the same for every client. `grade.py`
refuses a file with a missing or unknown field.

| Field | Holds |
| --- | --- |
| `simulated` | `true` for a scripted trace. It never fills a cell |
| `cell`, `trial`, `attempt` | `attempt` is the writer's and the reader's, as in `1.2`. A writer whose client failed has no reader and no `record`, and ends in `.0` |
| `protocol_sha256`, `scenario`, `server` | What it was made under |
| `record` | The frozen notes and sources, and a digest of the whole vault folder |
| `sessions.writer`, `sessions.reader` | The two sessions |

Each session has its `setup`, `effort`, `identity`, `prompt`, `limits`, `started`, `seconds`,
`session_id`, `answer`, and:

| Field | Holds |
| --- | --- |
| `client` | The one asked for, and the name, version and protocol it gave each server |
| `model` | The one asked for, and those the client says answered |
| `tools` | `offered`: what each server gave it. `own`: the client's other tools, `null` when unknown |
| `calls` | From the tap: server, tool, arguments, answer, error, and when it was asked (`at`) and answered (`until`), in seconds from the first call |
| `client_calls` | The client's own account: server, tool, arguments and whether it failed, `null` when it shows no answer |
| `own_calls` | Tools it used outside the two servers |
| `spoke` | Whether the client shows anything from a model |
| `stop`, `usage` | How it ended, and tokens and price. `null` is not reported |

## What confounds it

- **Client and model change together** in A to B and B to A. A to A2 and B to B2 show what a
  model alone does within a client. Nothing here isolates the client.
- `low` effort is not the same amount of work at two vendors.
- Each client keeps its own system prompt. That is part of what a client is.
- Codex keeps tools that cannot be switched off, reaches servers through code it writes, and
  does not name the model that answered. Claude Code has a price limit and Codex has none.
- The code Codex writes can read the record and act on it before the model sees the answer. "Shown"
  means that the client had the answer, so for Codex `use` and `retrieval` are less certain.
- `search` and `read` can show which client wrote a line. A reader could treat its own kind
  differently.
- The server stamps lines with the real day, and Codex tells its model that day. The prompt says 3 December.
- One small invented story, five trials a cell. That can show a large difference and not a small one.
