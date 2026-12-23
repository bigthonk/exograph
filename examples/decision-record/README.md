# A decision record that survives a handoff

A team picks one option over others, and says why. Months later the assistant is another
vendor's, the chat is gone, and somebody asks what was decided and on what grounds. How
does the team still have the question, the options, the choice and the reason, and not a
reason somebody made up since?

[CONVENTION.md](CONVENTION.md) is the answer as one page: a decision record is ordinary
Exograph lines tied by ordinary pointers. It adds no category the server must know, no
tool and no index. This folder reads such records, previews a draft of one without
writing, and plays one through two assistants and a correction.

## Run it

```sh
cargo build --release
python3 examples/decision-record/run.py         # about two seconds; ends in PASS
python3 examples/decision-record/run_test.py    # checks the run, and breaks its rules one by one
```

Python 3.9 and Git 2.29 or later (run so far on Python 3.12). No model, no network, no account. The roots are
temporary, and the people, the company and the sources are invented. `--binary PATH` or
`EXOGRAPH_BINARY` names another binary.

## The convention in brief

| Part | Line | Tied by |
|---|---|---|
| Question | `[question]` | the decision points at it |
| Option, rejected alternative | `[alternative]`, `[rejected]` | the decision points at it |
| Decision | `[decision]` | it holds the pointers |
| Reason | `[reason]`, labelled `stated` | it points at what it explains |
| Guess at a motive | `[reason]`, labelled `inferred` or `hunch` | as a reason |
| Follow-up | `[next]` | it points at the decision |
| Correction | `[supersedes]` | it points at the line it replaces |
| Evidence | each line's `src:` citation and `code://` pin | |

All of these categories were in use in this repository's fixtures before. The server
treats `supersedes` as it always has, and the others as words.

## What the run plays

[scenario.json](scenario.json) is the launch-day handoff of
[eval/handoff](../../eval/handoff/README.md) (issue #379), told as a decision record.

1. **Alice's assistant previews its draft.** The preview lists the nine lines and the
   message each one cites, and says that no reason is recorded for the decision, or for
   turning down Wednesday. Nothing is written: the session that previews cannot send
   `note_append`, and the files are compared before and after.
2. **Thirteen spoiled drafts are refused**, each for one thing, with what to do instead.
3. **Alice gives the reason for the decision**, as input of her own, and the assistant
   writes. She says nothing about Wednesday, so that stays unknown. The assistant's own
   idea about Wednesday goes in as a hunch.
4. **Bob's assistant finds the record.** It is another identity, another client name and
   model, in another process, with only the memory. It reads the record back, and gets it
   as a draft that says what the first draft said.
5. **Alice changes her mind, and Bob's assistant edits the record.** It changes the
   decision's words in that draft. The preview plans one `[supersedes]` line. Three more
   spoiled drafts are refused.
6. **A later session reads what holds now**: Friday, replacing Thursday. Thursday's
   reason stays with Thursday. Friday's is not recorded. The draft made before the
   correction is refused now, with the line that holds instead. Then `index/` is deleted
   and rebuilt, and another session must read the same, ids and line numbers included.

Then it reads two memories that were written before this convention, as they are:

- **The handoff evaluation's own memory** ([case.json](../../eval/handoff/case.json), issue
  #379). Its note holds two decisions and no pointer but the correction's. The reader
  finds both decisions and the correction, and lists the rejected alternative, the hunch
  and the next task as tied to no decision. It does not guess which they belong to.
- **The pinned decision of [demo/decision](../../demo/decision/README.md)** (issue #398),
  with its mirror at the revision where the code goes against it. That decision already
  points at its alternative, so the record reads whole, each pin with its drift. Theo then
  corrects it by editing the record. The drift did not replace the decision. His line does.

## What is checked

Everything read is compared with [expected.json](expected.json), which was written by hand
from the scenario and not from a run.

| Acceptance of issue #413 | Where the run checks it |
|---|---|
| A decision goes through a second agent and a later correction | Steps 4 to 6. The note's file is compared line by line, each pointer with the id that `run.py` works out from the file by the hash of contract 4.4. The draft the second assistant gets back must say what the first one put in |
| Unstated motives stay unknown | The reason for Wednesday is never written, and reads as not recorded. The hunch about it reads as a guess. After the correction the new decision has no reason, and Thursday's is not offered as its reason |
| Source evidence stays apart from session context | The first assistant's session also read a note about another project, and the calendar its hunch cites. Each line reports what it cites, with the words at that place, and separately what else the session had been served. The draft handed on cites only the former |
| Unsupported references are refused, with a correction | Nineteen spoiled drafts: a misspelt source, a message the source does not have, words that are at another message or nowhere, a source of another vault, a derived note offered as a source, a line that is not in the note or was replaced since, a pin to a commit the mirror does not have, and so on. Each is refused for that alone, and the correction names what is there |
| No new required category or indexing model | Nothing in `src/`, `rattle/` or `docs/contract/` changes. The two earlier memories read without being rewritten |

`run_test.py` then turns the rules off one at a time, in the reader or in the check, and
the run must fail on what the rule protects: a guess taken for the reason, the old
reason taken for the new decision's, session context taken for evidence, a correction
that is not followed, a check that does not look at sources, a check that lets the
assistant supply the reason, a preview that writes.

## On a memory of your own: reading and previewing

```sh
python3 examples/decision-record/decision_record.py show --root ~/exograph --as person:alice \
    --find "launch day"                       # or --note decisions/launch.md
python3 examples/decision-record/decision_record.py show --root ~/exograph --as person:alice \
    --note decisions/launch.md --draft > record.json
python3 examples/decision-record/decision_record.py draft --root ~/exograph --as person:alice record.json
```

`show` prints each record of a note: every part, who wrote it and how it is labelled, the
message it cites, what replaced what, and the lines and pointers tied to nothing.
`--draft` prints one record as JSON to edit. `draft` checks a draft against the memory and
prints the lines it would add, or what it refuses and why. Neither writes.

A draft is one record. Each part has `text`, `sources` (a title and a place) and a `date`,
and may have a `quote`, the words to look for at the place cited:

```json
{"vault": "team/juniper", "note": "decisions/juniper-launch.md", "title": "Juniper launch",
 "question": {"text": "Which day does Juniper go out?",
              "sources": [{"title": "Juniper sync 2026-12-01", "at": "m1"}], "date": "2026-12-01"},
 "options": [{"key": "option-1", "rejected": true, "text": "Juniper goes out on Wednesday",
              "sources": [{"title": "Juniper sync 2026-12-01", "at": "m3"}], "date": "2026-12-01"}],
 "decision": {"text": "Juniper goes out on Thursday", "quote": "Juniper goes out on Thursday",
              "sources": [{"title": "Juniper sync 2026-12-01", "at": "m2"}], "date": "2026-12-01"},
 "guesses": [{"about": "option-1", "provenance": "hunch", "text": "The certificates renew on Wednesdays",
              "sources": [{"title": "Certificate calendar", "at": "m1"}], "date": "2026-12-02"}],
 "next": [{"text": "Rehearse the rollback with whoever is on call",
           "sources": [{"title": "Juniper sync 2026-12-01", "at": "m5"}], "date": "2026-12-01"}]}
```

- **Editing.** A part that is in the memory carries `"line": "^<id>"`, as `--draft` writes
  it. Change its words and the preview plans a `[supersedes]` line. Add a part without
  `line` and the preview plans a new line that points at the decision. Nothing is edited
  or removed.
- **The reason is the user's to give.** A reason in a draft must quote a source
  (`"reasons": [{"about": "option-1", "text": ..., "quote": ..., "sources": [...]}]`).
  One that no source gives is not taken from the draft at all. The user passes it:
  `--reason decision="Thursday is the first day the support lead is back" --said "call
  with Alice, 2026-12-02"`. With neither, the preview says that no reason is recorded,
  and that is what a reader is told later.
- **`--write` is for the scenario only.** It sends the lines, on a root that `run.py
  --seed <new folder>` made. On any other root it is refused and the preview still
  prints. Writing to a root of your own waits for a review of the convention (issue
  #413).

## What the server checks, and what only this example does

| | Who refuses it |
|---|---|
| A source that does not exist, or is a derived note; a line with no evidence at all | the server (`invalid_line`), and the preview before it, with a correction |
| A place the source does not have; words the place does not say | the preview only. The server does not open the source |
| A pointer to a line that is not in the note | the preview only. The server writes the pointer and serves no link for it; `show` lists it as naming no line |
| A line that was replaced since the draft was made | the preview only |
| A reason that is nobody's stated words; a guess labelled `stated` | the preview only. The server takes any label |
| An anchor that does not resolve | the preview only, by asking `read` |

## Limits

- **The assistants are simulated.** They follow fixed steps with no model. This shows what
  the convention and the server do with those steps. It does not measure how well a model
  follows CONVENTION.md, picks the question, or asks for the reason.
- **The check matches words, it does not understand them.** A quote must be at the place
  cited. Whether those words are a reason for this decision is for the person who reads the
  preview, which prints the message beside the line for that purpose.
- **"The user's own input" is a separate argument, not proof of a person.** A caller that
  types a reason into `--reason` itself has lied in the place the convention gives it to
  lie. The line then says where the user is supposed to have said it, and who wrote it.
- **Places are numbered messages** (`m4`), a line of the source that starts with `m4 `. A
  citation by date or page is passed on and listed as not looked up.
- **A record is read from one `[decision]` line.** Two lines that replace the same line
  both show as holding now, and such a record is not offered as a draft until one line
  replaces both.
- **Several writes, not one.** A record takes up to three `note_append` calls, because a
  pointer needs the id of a line that exists. If one fails, the lines before it stay. The
  next preview finds them and plans only the rest.
- **What a reader is shown as session context is what the server serves that reader**
  (contract 7.5): a note of a vault the reader does not reach is not listed.
- **CI does not run this.** Run the two commands above.

## Files

| File | What it is |
|---|---|
| [CONVENTION.md](CONVENTION.md) | The convention: the lines, and what to do when reading and writing them. Copy it into a project's `AGENTS.md` |
| [record.py](record.py) | Reads the records of a note with `read` and `links`; prints one; hands one back as a draft |
| [draft.py](draft.py) | Checks a draft, plans and previews its lines, and writes them when asked |
| [decision_record.py](decision_record.py) | The command line: `show` and `draft` |
| [scenario.json](scenario.json), [expected.json](expected.json) | The story, and its answer key |
| [run.py](run.py), [run_test.py](run_test.py) | The run, and the checks on the run |
