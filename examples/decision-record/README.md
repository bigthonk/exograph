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
python3 examples/decision-record/run.py         # a few seconds; ends in PASS
python3 examples/decision-record/run_test.py    # checks the run, and breaks its rules one by one
python3 examples/decision-record/alternative_test.py  # asks about proposals in fresh sessions
python3 examples/decision-record/preflight_test.py -v  # checks the reader during joint updates
```

Python 3.9 and Git 2.29 or later (run so far on Python 3.12). No model, no network, no account. The roots are
temporary, and the people, the company and the sources are invented. `--binary PATH` or
`EXOGRAPH_BINARY` names another binary.

## Before acting on a decision and an endorsement

After `decision_record.py show`, look at the current decision and the submitted
`[endorsed]` line. An approval under “Also tied” can belong to an **earlier**
revision. Copy each vault-relative note path and line ID (12 lowercase hex
digits) from the text view or a detailed `read`. Set `ROOT` to your Exograph root.
In this Alder example replace both placeholders with the IDs from your run.
The writer's stamp affects the ID.

```sh
python3 examples/decision-record/preflight.py --root "$ROOT" --as person:pat --vault org \
    --decision 'rule.md#^DECISION_ID' --endorsement 'review.md#^ENDORSEMENT_ID' --on 2026-12-02
```

The companion opens a fresh read-only session with the same `--as`, optional
repeated `--for` and binary options as `show`. Use your own identity chain.
`--on` defaults to today locally. It checks the dates in the evidence visible
now, including future changes and explicit periods (start inclusive, end
exclusive). It cannot reconstruct what a reader saw on a past date.

The JSON answer gives `on`, `status` and `usable`. Only exit 0 passes.
Malformed arguments or failure to start a session (including an invalid
identity chain) give a command-line error (exit 2, no JSON).

| Status | Exit | What the reader established |
|---|---|---|
| `usable` | 0 | Both lines hold on that day and the stated endorsement points to this exact decision revision. |
| `orphaned_endorsement` | 1 | The endorsement is active but names another revision, or the supplied decision is outside its period or superseded. |
| `pending_reapproval` | 1 | The submitted endorsement was superseded or is outside its period. This takes precedence over a known mismatch or an inactive decision. Supply a new endorsement explicitly. |
| `missing_evidence` | 3 | The pair could not be checked. This includes unreadable, missing, incomplete, ambiguous or changing evidence. It says nothing about whether anyone refused approval. |

The check follows one resolved pointer per endorsement or correction, matching
the directed relation at both ends by vault, path, line ID, position and note
checksum. A corrected decision must trace back to a `[decision]`. A direct
correction ends the line it points to when the correction takes effect.
If the correction has no validity date, its stamp can establish when the old
line ends. Both submitted lines still need their own validity dates. Only a
single chain is supported. Unknown dates, duplicate IDs in one note, forks and results that
exceed one detailed read per note or one page of 200 relations per line
yield `missing_evidence`. The reader uses only `read` and `links` in the
requested vault. As with `show`, normal server indexing and logging apply.

The reader checks the notes again for changes. These calls share no atomic
snapshot or lock. Check again after a write. The result covers the submitted
pair only. It cannot establish who may approve, settle objections, or verify
the truth of the decision.

The preflight tests replay both
[Alder update orders](../../eval/freshness/README.md#can-a-worker-act-between-two-writes)
with temporary homes. Only the initial pair and the explicitly re-endorsed
replacement pass at the four steps of each order.

## The convention in brief

| Part | Line | Tied by |
|---|---|---|
| Question | `[question]` | the decision points at it |
| Option, rejected alternative | `[alternative]`, `[rejected]` | the decision points at it |
| Decision | `[decision]` | it holds the pointers |
| Reason | `[reason]`, labelled `stated`, in the words of whoever gave it | it points at the line it explains |
| Guess at a motive | `[reason]`, labelled `inferred` or `hunch` | as a reason |
| Follow-up | `[next]` | it points at the decision |
| Correction | `[supersedes]` | it points at the line it replaces |
| Evidence | each line's `src:` citation and `code://` pin | |

All of these categories were in use in this repository's fixtures before. The server
treats `supersedes` as it always has, and the others as words.

## What the run plays

[scenario.json](scenario.json) is the launch-day handoff of
[eval/handoff](../../eval/handoff/README.md) (issue #379), told as a decision record.

1. **Alice's assistant previews its draft.** The preview lists the eight lines and the
   message each one cites, and says that no reason is recorded for the decision, or for
   turning down Wednesday. Nothing is added to the vault: the session that previews
   cannot send `note_append`, and the files are compared before and after.
2. **Twenty-five spoiled drafts are refused**, each for one thing, with what to do instead.
3. **Alice gives the reason for the decision**, as input of her own, and the assistant
   writes nine lines. She says nothing about Wednesday, so that stays unknown. The
   assistant's own idea about Wednesday goes in as a hunch.
4. **Bob's assistant finds the record.** It has another identity, another client name
   and model, and a server process of its own. Of the first assistant's work it is given
   only the words to search for. It reads the record back, and gets it as a draft that
   says what the first draft said.
5. **Alice changes her mind, and Bob's assistant edits the record.** It changes the
   decision's words in that draft. The preview plans one `[supersedes]` line. Twelve more
   spoiled drafts are refused.
6. **A later session reads the latest record**: Friday, replacing Thursday. Thursday's
   reason stays with Thursday. Friday's is not recorded. Three drafts are refused now:
   the first draft, the draft made before the correction, and one that puts Thursday's
   reason under Friday. Then `index/` is deleted and rebuilt, and another session must
   read the same, ids and line numbers included.

The assistants are steps of `run.py`, in one Python process. What is separate for each is
the server it talks to and who it is to that server.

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
| Unstated motives stay unknown | The reason for Wednesday is never written, and reads as not recorded. The hunch about it reads as a guess. After the correction the new decision has no reason, and Thursday's is not offered as its reason. A reason made up and hung on a true quote, a summary in the assistant's words, and the old reason put under the new decision are refused |
| Source evidence stays apart from session context | The first assistant's session also read a note about another project, and the calendar its hunch cites. Each line reports what it cites, with the words at that place, and separately what else the session had been served. The draft handed on cites only the former |
| Unsupported references are refused, with a correction | Forty-four spoiled drafts: a misspelt source, a message the source does not have, words that are at another message or nowhere, a source of another vault, a derived note offered as a source, a line that is not in the note or was replaced since, a pin to a commit the mirror does not have or to part of a commit id, and so on. Each is refused for that alone, and the correction names what is there |
| No new required category or indexing model | Nothing in `src/`, `rattle/` or `docs/contract/` changes. The two earlier memories read without being rewritten |

The text a person is shown is checked as well as what the code holds. The three previews,
the record as it is read back before and after the correction, and the two earlier
memories are compared whole with the text in the answer key, line for line: which
message a line cites, what was only served to the session, which reason is not recorded,
which line is a guess, and under which line each of these stands. A reason shown twice,
or under another line, is a difference. So is an id that is not the id of the line it is
shown for: the key names an id by its note's path under `vaults/` and its line there
(`^team/juniper/decisions/juniper-launch.md:12`), and the run works the ids out from the
files. Every refusal
must be printed with its correction. The corrected record is also handed back as a draft
and compared: Friday with no reason of its own, and nothing left to write.

`run_test.py` then turns the rules off one at a time, in the reader, in the check or in
what is printed, and the run must fail on what the rule protects: a guess taken or shown
for the reason, the old reason taken for the new decision's, a summary taken for the
reason, session context taken or shown for evidence, a correction that is not followed, a
check that does not look at sources, a check that lets the assistant supply the reason, a
preview that leaves out a line, a preview that writes.

## When someone proposes the same option again

Before drafting a proposal, give the reader the project and the option's words. For
example, in a fresh session after the Juniper team wrote its launch record, Bob can run

```sh
python3 examples/decision-record/decision_record.py alternative --root "$ROOT" \
    --for person:bob --as agent:claude-code --vault team/juniper --project decisions \
    "one region after another"
```

In the example this finds the rejection and **"Support covers one region at a time"**
at message `m4` of `Juniper sync 2026-12-01`. The team's question, the choice of
Thursday, its replacement by Friday and the rollback task are under `decisions`.
Use the returned `note` with `show --vault team/juniper --note PATH` for the full record.
To exercise this without a memory of your own, run `alternative_test.py` above. It writes
the scenario in a temporary root and runs the lookup as a new process. `run.py --seed`
alone creates only the sources and configuration.

- A project here is one directory tree in one vault. Keep separate projects in separate
  directories, for example `decisions/juniper` and `decisions/spruce`. Use letters, digits,
  underscores, hyphens and dots in directory names. Dots cannot start a name.
  Use `--project=-name` for a leading hyphen. Omit spaces, globs and
  the trailing slash. For notes at the vault root use `show --find`. The vault
  controls access. The directory narrows the results
  within it. The command calls only `search`, `read` and `links` as the named caller.
  The server still indexes and logs those reads.
- All the words must occur together in one version of an option or decision, in any
  order, ignoring case and sentence punctuation. Record a change with a `[supersedes]`
  pointer to the old version. Either name then finds its history. There is no synonym
  or intent matching.
- `recorded_as` describes the original entry. A stated `[rejected]` is `rejected`,
  other rejections are `unconfirmed`, and an `[alternative]` is only `discussed`.
  A `[decision]` is `decision`. In the Juniper example, searching for either "Thursday"
  or "Friday" returns both versions under `option`, with `latest` true only for Friday.
  The reason stays with Thursday. The rejected option appears under `related_options`.
  Read the later versions too. Record a reopening or changed premise by correcting the
  affected line, or a condition for reconsidering it as a `[next]` pointing at the
  decision. `latest` means nothing replaced that line. Check `valid` for its recorded
  period and `written` for the writer's stamp. A correction with only a stamp can
  end the previous line even when it has no observation date of its own. Before
  acting on an endorsement, use [preflight](#before-acting-on-a-decision-and-an-endorsement).
  A `[contradiction]` pointing at a displayed line appears under `contradictions`,
  including corrections of that objection. It disputes the line without replacing it.
  The lookup stops there, without following objections to objections.
- Only pointers connect the option to a decision. Questions and next steps can also
  point directly to the option. Check `related_options` for a directly linked option,
  such as a later rejection of a proposal that was originally just discussed. The
  lookup follows these links one hop and keeps each option's classification separate.
- A reason must point at the version it explains. A pointer the other way gives
  that version no reason.
  `cited` requires the stated words at every cited message. `direct` gives the owner's
  unsourced statement and where it was given. `guess` and `unverified` withhold the
  explanation, including when a source cannot be read. For other lines, `sources` lists
  readable message references without checking the wording. `unsourced` gives the
  place of a direct statement. `missing_source` flags a citation without a readable,
  unique numbered message (including day or page citations), or a line with neither
  a citation nor a direct statement marker. This view omits code pins, so a pin on
  its own also gets that flag. Older inline explanations stay in the option text.
- Empty lists mean no qualifying item **within this project**. `incomplete_links`
  flags a pointer written on a displayed line that could not be followed inside
  the project. A correction with such a pointer makes its history unavailable.
  Incoming links from other projects are omitted. Use `show` on a note you can
  read to check for broken pointers.
- JSON `found` (exit 0) returns up to five matches, stated rejections first, then in
  path and line order. `more` means narrow the words. `no_match` (exit 1) means no
  single version of a visible option or decision in the project holds all the words.
  Words found only in a reason, question or next step still give `no_match`. Use
  `show --find` for those. `unavailable` (exit 2) covers missing or inaccessible
  records, incomplete searches, ambiguous source titles and exceeded limits. It also
  covers a history in the answer that crosses the project boundary or a correction
  of two distinct parts. Unrelated histories can still be read. The same response
  for hidden and absent data avoids revealing which records exist. Check the
  identity, vault and directory or try a smaller project. The lookup is for small
  projects with up to 200 record search hits, 100 lines shown and 64 KiB of output.
- If a note was written to disk outside the server since the last index run, the
  original 0.1.0 build can miss it on the first lookup and find it on the second,
  while the portable build finds it immediately.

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
prints the lines it would add, or what it refuses and why. Neither adds to a vault. The
server keeps its own log of the tools called on a root, in the root's index, and what
these two read is in it like anything else.

`--json` prints one JSON document, whatever was found.

`--find` asks the server's `search` for lines of the categories a record is made of: a
record may hold a word only in the line that corrects its decision, or in a follow-up.
That search finds a note whose lines hold the words between them, and when nothing holds
them all it answers with what holds some. So `show` then looks itself, in every note the search returned, for the
records whose lines in that note hold every word, says which they are, and says so when
there is none. A line of a record that is in another note, a follow-up filed elsewhere
for one, is shown with the record and is not searched. `--find` with `--draft` needs the
words to name one record.

A draft is one record. Each part has `text`, `sources` (a title and a place) and a `date`,
and may have a `quote`, the words to look for at the place cited. A part whose line holds
for a period of its own (`@effective`) has `effective_from` and, if the period ends,
`effective_to`; the line that replaces it keeps them unless the draft changes them:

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
- **The reason is the user's to give.** A reason in a draft is words of a source:
  `"reasons": [{"about": "option-1", "text": "Support covers one region at a time",
  "sources": [{"title": ..., "at": "m4"}]}]`. Its text must be at the message cited,
  whatever the case and spacing. A summary in the assistant's words is refused as a
  reason: it goes under `guesses`. A reason that no source gives is not taken from the
  draft at all. Words are matched whole and in a row. The user passes it: `--reason decision="Thursday is the first day the
  support lead is back" --said "call with Alice, 2026-12-02"`. With neither, the preview
  says that no reason is recorded, and that is what a reader is told later. A reason the
  user gave is corrected the same way, by the user: a draft cannot put other words in
  its place on the user's word. (Words of a source can replace it in the draft, cited
  like any reason from a source.) Pass the new words in place of it, by the key of that
  reason in the draft:
  `--reason reason-1="..." --said "..."` (`reason-1` is the first of the draft's
  `reasons`). The preview plans a `[supersedes]` line on the user's word that points at
  the reason it replaces, which stays in the record's history. The new line holds for
  the period the first one held for.
- **A reason stays with its line.** A reason is the reason of the line it points at. Change
  a decision's words and its reason stays with the old line. Change both, and the new
  words of the reason are written as the new line's reason. Change the line's words and
  only the date, label or sources of its reason, and the reason is corrected where it
  is: it was given for the old line. Words that differ only by their case or by a stop
  at either end are the same words here, as they are where a quote is looked for. If
  whoever decided gives the same reason for the new line, write it as a part without
  `line`. A draft that puts an old reason under another line is refused.
- **The same words twice.** Identical lines share an id, so a part without `line` whose
  words are in the note already is taken for that line. When that line belongs to
  another record, the draft is refused: say the part in words of its own, or name the
  line to add to its record.
- **`--write` is for the scenario only.** It sends the lines when they can reach nothing
  but the invented scenario: the root holds the scenario's mark, its `exograph.toml` and
  its sources, byte for byte, as `run.py --seed <new folder>` makes them; under `vaults/`
  it holds nothing else but the one note the scenario writes and the server's own
  `.exograph` directory of each vault; neither `vaults/` nor anything under it, that
  directory included, is a link or a directory that cannot be listed; that note, if it is there, is in the form
  `note_append` writes, with the head for the scenario's title and below it only
  observation lines, each with the one stamp of a person or agent of the scenario's
  config and with a source, a pin or the unsourced marker; the draft is for that note, by path and by title; and the note the server
  then serves is the revision that was looked at. Anywhere else it is refused and the
  preview still prints. The check is on what
  the root holds, not on who put it there: the same files copied by hand pass, and they
  are the same invented people and sources. Writing to a root of your own waits for a
  review of the convention (issue #413).

## What the server checks, and what only this example does

| | Who refuses it |
|---|---|
| A source that does not exist, or is a derived note; a line with no evidence at all | the server (`invalid_line`), and the preview before it, with a correction |
| A note under `sources/`, or a name that starts with a dot or a hyphen | the server (`refused`), and the preview before it for the plain spellings. The server also knows look-alikes of `sources` |
| A date, a period or a day cited that is no day of the calendar (`2026-02-29`) | the server (`invalid_line`), and the preview before it, so that no earlier call of the same draft is written first |
| A day or a page cited by a line this draft adds, which nobody could look up; a message number that two messages of the source have | the preview only: it lists the first and `--write` refuses the draft; it refuses the second. The server opens neither |
| A place the source does not have; words the place does not say | the preview only. The server does not open the source |
| A pointer to a line that is not in the note | the preview only. The server writes the pointer and serves no link for it; `show` lists it as naming no line |
| A line that was replaced since the draft was made | the preview only |
| A reason that is nobody's stated words; a guess labelled `stated`; a reason put under a line it does not point at | the preview only. The server takes any label and any pointer |
| A line taken on someone's word (the unsourced marker) and labelled `inferred` or `hunch` | the preview only. The server takes the marker with any label |
| Where a line was said, in more than 500 characters or with round or square brackets; control, invisible and text-direction characters in a text | the server, and the preview before it |
| An anchor that does not resolve, or names part of a commit id | the preview only, by asking `read` |
| Text of more than 2,000 characters with its pointers; a label, stamp, citation or closing date in the text; the word `@effective` anywhere in it or in a pointer it is written with, which names the note by its title | the server, and the preview before it |
| A line of more than 65,536 bytes | the server, and the preview before it, counting the bytes as the server writes them, stamp included |
| `"line"` that is not an id; one line named by two parts of a draft; two parts that would be the same line to the letter; a second question for a decision that has one | the preview only. Each would be written, and leave a record that cannot be handed back as a draft |
| A path that is no file and is the title of another note | the preview only. `read` and `note_append` take a title where no path fits |

**One thing for the review to decide.** A reason the user states directly is written with
the unsourced marker, `(unsourced - owner fiat, <where>)`. The contract words that marker
for "the owner's own rules and decisions" (4.2), and the tool's schema for "a rule or
decision the owner states directly". The convention reads the owner's stated reason for
a decision as part of stating it. The server takes the marker on a line of any category,
and the contract's own example in 4.4 has it on an `[endorsed]` line, so nothing here
changes the frozen contract. If the marker is to be kept to `[decision]` lines, a direct
reason needs another home: the user's words filed under `sources/`, and cited.

## Limits

- **The assistants are simulated.** They follow fixed steps with no model. This shows what
  the convention and the server do with those steps. It does not measure how well a model
  follows CONVENTION.md, picks the question, or asks for the reason.
- **The check matches words, it does not understand them.** A reason must be words of the
  message cited. Whether those words are the reason for this decision, and whether the
  speaker is the one who decided, is for the person who reads the preview, which prints
  the message beside the line for that purpose. For the other parts a quote is optional,
  and a part without one is checked only for its source and place.
- **"The user's own input" is a separate argument, not proof of a person.** A caller that
  types a reason into `--reason` itself has lied in the place the convention gives it to
  lie. The line then says where the user is supposed to have said it, and who wrote it.
- **Places are numbered messages** (`m4`), a line of the source that starts with `m4 `. A
  day or a page cannot be looked up here. The preview lists such a citation, and `--write`
  refuses a draft that brings one: nobody looked at that place. A line that has one
  already keeps it when its words are corrected. A number that two messages of a source
  have names neither: a new citation of it is refused, and one in the note is marked.
- **A record is read from one `[decision]` line.** Two lines that replace the same line
  both show as the latest, and such a record is not offered as a draft until one line
  replaces both. That is asked of what a draft would edit: the latest version of each
  part and its reasons. Two versions of a reason for a line that was itself replaced
  since are both shown, and do not stop the export.
- **The latest line, and the line in effect.** The reader shows the latest version of each
  part: the line nothing has replaced. A line is in effect from its date. When that day
  is still ahead, or a line ended and nothing replaced it, the reader says so, by this
  computer's date. A draft is always an edit of the latest version.
- **A draft holds the lines of one note.** A record with a line in another note, be it a
  part, an earlier version of one, or a reason given for either, is read and shown, and
  is not offered as a draft.
- **A name in a line's text is a mention.** The check looks at a line's sources, at the
  lines it names by id and at its `code://` pins. A plain `[[Title]]` written into the
  text is not looked up by the check or by the server, and is no evidence.
- **The same line twice.** Identical lines share an id, and a pointer names each of them.
  A record shows the first and says where the others are, each with what its own
  writer's session was served.
- **A line that is in the note already is not checked again.** A draft that leaves a line
  as it is plans nothing for it. If a source it cites is gone or is a derived note, if
  the source no longer has the numbered message cited, or a pin cannot be compared
  here, the preview says so under the lines it plans, and the reader marks the citation
  (`NO SUCH SOURCE`, `A DERIVED NOTE, NOT A SOURCE`, `NO SUCH MESSAGE`). Neither refuses
  the rest of the draft. A stated reason is the exception, by the next point: when what
  it cites is gone it is no longer borne out, so a draft that still lists it is refused,
  and the refusal says what is gone. Exported again, the record does not offer it.
- **A stated reason is read as the reason only when it is borne out.** That is what the
  check asks of a new one: the mark of what its owner said directly, or, at every place
  it cites, a message that holds its words, in a note under `sources/` that the
  citation resolves to. A
  `[reason]` line written by hand that says `stated` and cites nothing, a derived note,
  or a source that does not say it, is shown as stated and not borne out, with what it
  lacks, and the reason reads as not recorded. So is such a line that was replaced
  since. A draft cannot list it as a reason. The match is of words, as everywhere here.
- **A line with no label** (the index keeps such lines) is handed back in a draft by its
  id alone. It can be kept and pointed at, and not said again.
- **The preview knows the plain rules of the write, not all of them.** It checks the
  lengths, the places and the note's path as the contract states them. The server's
  look-alike rules for `sources`, and a title that a YAML reader would take differently,
  are left to the server: the preview stops only when the title it read does not lead
  back to the note.
- **Several writes, not one.** A record takes up to three `note_append` calls, because a
  pointer needs the id of a line that exists. If one fails, the lines before it stay. The
  next preview of the same draft finds them, a correction included, and plans only the
  rest.
- **What a reader is shown as session context is what the server serves that reader**
  (contract 7.5): a note of a vault the reader does not reach is not listed.
- **CI does not run this.** Follow [Run it](#run-it) to check the examples locally.

## Files

| File | What it is |
|---|---|
| [CONVENTION.md](CONVENTION.md) | The convention: the lines, and what to do when reading and writing them. Copy it into a project's `AGENTS.md` |
| [record.py](record.py) | Reads the records of a note with `read` and `links`; prints one; hands one back as a draft |
| [draft.py](draft.py) | Checks a draft, plans and previews its lines, and writes them when asked |
| [alternative.py](alternative.py), [alternative_test.py](alternative_test.py) | Finds proposals by their words and checks the answers in fresh sessions |
| [decision_record.py](decision_record.py) | The command line for `show`, `alternative` and `draft` |
| [preflight.py](preflight.py), [preflight_test.py](preflight_test.py) | Check a submitted pair and replay both update orders |
| [scenario.json](scenario.json), [expected.json](expected.json) | The story, and its answer key |
| [run.py](run.py), [run_test.py](run_test.py) | The run, and the checks on the run |
