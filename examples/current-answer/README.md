# Which decision holds now?

The support rota used to change hands on Tuesday. The line that replaced it says "Handover
is every Thursday morning" and never mentions the rota. Search for `support rota` and the
first hit is Tuesday. This client answers Thursday, and shows both lines with their sources.

Try it on recorded responses. It needs Python 3.9 or later and nothing else:

```sh
python3 examples/current-answer/current_answer.py --replay "support rota" --on 2026-12-10
```

Ask your own root:

```sh
python3 examples/current-answer/current_answer.py --root <root> --as person:<you> "support rota"
```

`--project <title or path>` searches one note, `--vault` one vault, and `--on` is for another
day. Lines tied to a match by a pointer are followed into other notes of its vault. `--json`
prints every field. The binary is `exograph` on PATH, or `--binary`. Give words the recorded
line would hold, not a sentence.

## What the answer means

| State | Means |
|---|---|
| `current` | One line that was stated, or endorsed by a human, holds on that day. |
| `disputed` | More than one line holds and the record does not say which goes. For example, one contradicts another, both match and neither replaces the other, two lines replace the same one, one endorsement is of two lines, or only one side of a dispute was replaced. All are shown, and the client picks none. |
| `previous` | Nothing holds on that day, but something did. A line replaced before its first day never held and is listed as `withdrawn`. One replaced on its first day held on that day only and is listed as `replaced`. Asked for that day, the client goes by what replaced it: a day is the finest step. |
| `unknown` | The record does not settle it. `reason` says why: nothing matches, no line that was stated or endorsed by a human holds, a line that counts was replaced only by one that is neither, a line starts later, such a line holds but does not match and is tied to a match by too little (such as an objection, an inference, a planned change or an endorsement that is over), a line has no date, several projects share the name, what was read has bytes that are not UTF-8, or not everything could be read and checked. |

An endorsement is no answer, so these states do not speak of it. One that confirms a
line is named with that line. Review writes both Dismiss and Endorse as
`[endorsed]`. The prepared dismissal confirms nothing. Other endorsements
beginning with `Dismissed` are ambiguous and cannot confirm the line either.
A separate endorsement still counts while it holds.
An `unknown` answer can still list lines it found, so read `state` first. Each line comes
with its exact text, vault, file, line number, note checksum, author and dates. A line
written more than once in a note is listed once, with every line number, and the exact text
at each in `--json`. The end date
is the line's own or that of a confirmed replacement; one nobody confirmed is named as such.
The evidence is a cited source with its file (`has_source` counts only files in `sources/`), code, or a plain `NO SOURCE` or
`SOURCE NOT FOUND`. Lines that start later are listed as upcoming, and inferences that nobody
endorsed as unconfirmed, unless one opens a dispute.

## Within a byte budget

`--json` lists every line that ever held: 156 kB for a decision corrected 100 times. If an
agent is to read the answer, ask with the same options through `bounded_answer.py` and say how many
bytes it may take:

```sh
python3 examples/current-answer/bounded_answer.py --max-bytes 4000 \
  --root <root> --as agent:<you> --for person:<owner> --on 2026-12-10 "support rota"
```

It prints JSON on one line, never longer than the budget. The fields are those of `--json`. If all
fits, all is there. Otherwise it shows as many earlier lines as fit, the latest first, and then
leads. If the state is `unknown`, leads go first. `omitted` counts the rest:

```json
"omitted":{"previous":{"count":97,"expand":"previous/0/3/7be1c0a45d92f3e8"}}
```

To see them, ask the same question for the same day with `--expand previous/0/3/7be1c0a45d92f3e8`. That
gives the next ones that fit, with a reference to what is left after them. Pages go from the latest
first day back, and each has its lines in the order of `--json`, the earliest first. Lines that are
shown together (see below) go by the latest of them. Without `--on` the day is today, so tomorrow the
reference no longer fits.

**Always shown, and word for word**: the state, its reason and the day; every line under `current`,
`upcoming`, `unconfirmed` and `undated` with its text, author, dates and citations; and each earlier line

- that was replaced only by lines that nobody confirmed, with these, unless a line that somebody
  stated or endorsed has replaced them since,
- that is the last of its history, if the state is `previous` or `unknown`,
- that replaced a line which holds all the same,
- that contradicts a shown line, or that a shown line contradicts,
- that is a planned change which a shown line withdrew.

The last two go for any line shown, also one that is there because the budget had room, or on a
page of `--expand`. So the two sides of an old dispute come together or not at all, and so do a
planned change and its withdrawal. A line withdrew a planned change if somebody stated or endorsed
it and it began before the first day of that change. A later correction that still points at the
change did not, and can be left out without it.

**What can be left out**: other earlier lines, and leads. `contradictions` counts the objections
among them, which are over. The state never changes, as it is settled before anything is left out.

**If that does not fit**, nothing of the answer is shown. It exits with 3 and prints
`{"error":"budget_too_small","max_bytes":1000,"needs_bytes":2132}`: ask again with that many. This
is no `unknown`, which speaks of the record. An `unknown` answer keeps its `reason`, which tells
`no_evidence` (nothing matches) from `incomplete` (not everything could be read) and `no_vault`.

What it does not do:

- It does not ask the server for less. Each question, and each `--expand`, does all the work of the
  client and waits its 7 seconds, unless `--settle 0` says otherwise. Nothing is kept between two
  commands, so each is answered with what its caller may read at that time.
- A reference stands for one exact answer. If a note, the day, the question or what the caller may
  read has changed the answer since, `--expand` exits with 3 and `{"error":"answer_changed"}`. Then
  ask without it.
- The client reads 200 lines at most for an answer. A longer history is `unknown` with any budget.
- No line is shortened, so many open disputes, unconfirmed lines or very long lines need a larger
  budget. A line names every line that replaced it, so one that 100 corrections point at takes some
  3,100 bytes: the page of `--expand` with it can need more than the answer did, and says how much.
  So does a change that is still to come and was corrected often: each version of it is
  `upcoming`. If several notes have one name, the lines above are shown for each: `--project` with
  a path, and `--vault`, make it one.
- The budget is in bytes of UTF-8, at least 256, and not in tokens.
- `resolve` ([resolve-mcp](../resolve-mcp/README.md)) has no budget. Its installer pins the bytes of
  `current_answer.py`, which is why this is a command of its own.

## How it works

The client calls `search`, `read` and `links` as they are. It never writes.

1. Search the notes twice: without a date, for every wording there ever was, and with
   `as_of`, for what the server says holds that day. If a word has a letter in a spelling that
   the word index may keep apart from another, such as `ა` and `Ა`, `σ` and `ς` or `s` and `ſ`,
   first look for the other spellings with `mode: "regex"`, which reads every note, and for signs
   such as `ⓐ`, `🅰` or a lone accent, which such a search can miss in every spelling. If any
   title, observation or line of a source has one, or if that would take more than eight searches, make both searches that way,
   for each word in every spelling.
2. Keep the lines that, with their note's title, hold every word; the server says which words
   a title holds. A `words` search also returns lines holding only one of the words when the
   note holds them all. Those become leads.
3. Read each line exactly. Follow its pointers both ways, from line to line, until nothing
   new turns up. By themselves these do not tie the lines they name to each other: a change or
   an objection that is still to come or has no first day, and an endorsement.
4. Sort by date. A line stops holding on the day a replacement starts, not the day the
   replacement was written. A stated line counts. An inference counts once a human has
   endorsed it in a line with `#stated`: a person, or an author whose `kind` the root gives as
   `human`. Until then it
   can keep an answer back and never give one: it cannot be the answer, settle a dispute or
   withdraw a change. It does open a dispute with a line that holds when either contradicts
   the other, or when it matches your words too and has the category of that line or
   of one it goes back to by replacements. So does a line it goes back to that holds again
   because its replacement was withdrawn. An inferred `[decision]` disputes a stated
   `[decision]`, and an inferred `[reason]` beside it does not.
5. Read the whole note of each line shown, to cite every place the line is written. The text
   must have the note's checksum, and hold each line read before just as it was.
6. Check that the calls agree: note checksums, the line id against the quote, replacements in the
   search, the read and the links, and the dated search against the dates read. Then do it all a
   second time: another writer can change a note between two calls, so an answer is given only if
   both times agree. If not, ask again, then stop with an error. This covers one change while the
   question is asked, not every series of them (see Limits). Only text with U+FFFD (`�`) ends the
   question at once, with `unknown`.
7. Leave 7 seconds between the two times. The original server looks for edited files again after 5
   at most, once it has finished what it is doing, and until then it knows the old words, titles
   and links of an edited note. So an edit made before the question is normally in the index for
   the second time. If no note was changed just now, or the server is the rewrite (see Limits),
   `--settle 0` saves the wait.

A dated search alone is not enough. It finds nothing for `support rota`, because the
replacement uses other words. For `dogs office` it still gives a replaced line, because
that line carries its own later `@effective` end date.

## Limits

- It does not understand text. Two matching lines that hold on the day and could both be true are
  reported as `disputed` if each was stated or endorsed, or is an inference that can dispute the
  other (step 4). Narrow the words, or name the project. If the two are in notes with the same
  title, the answer is `unknown` instead. It lists those projects if every note with a match is
  surely known by its title, and there are no more than 50.
- It finds a contradiction only when a line says `[contradiction]` and points at the other, or when
  both lines match your words. An inference that holds disputes the answer in three cases. It
  matches your words and has the category of the answer or of a line that this goes back to. Or it
  is a line that the answer goes back to, or that one of these contradicts. Or it is a
  `[contradiction]` of one of these, or of any other line, even one that is over and about something
  else, if that was stated or has an endorsement that holds on the day. Any other inference is
  listed as unconfirmed, even if it says something else than the answer.
- To settle a dispute, write one `[supersedes]` line that points at both. Replacing only
  the line objected to leaves the objection open, since the client cannot tell whether the
  new line answers it.
- It answers from the notes the server has indexed. `exograph status` counts those it skipped,
  such as notes that are too large, and a line in one of them is not seen.
- There are two servers: the original in `src/`, and the rewrite in `rattle/rust/`. A line in a note
  with a backslash, or with bytes that are not UTF-8, in its file name is not seen. The original
  passes over it in a search without saying so, and the rewrite counts the note as skipped. The
  original also trims a name, so that a path that starts with a space is another one to it. It then
  finds the note only if no other has the trimmed path and its title is that name, in any case. If
  not, a question for which the client has to read the note ends with an error or is `unknown`.
  `--project` takes a name with a backslash for a title, and refuses an empty one and one with space
  around it. `--vault` refuses an empty name and one with `*`.
- **On the original server, an answer can be old or wrong until an edit is indexed.** It reads the
  text of a note as it is now, and knows titles, words and links as it last indexed them. Between
  two looks for edited files it waits 5 seconds at most, and work such as a long sync comes on top
  of that. From an edit until that look is done, the client can take a pointer for another line than
  it means, or miss a line. It can then give the answer from before the edit, or one that was never
  right: a line as `current` that was replaced, disputed or never confirmed. It notices many such
  cases, such as a new title in a note that it reads, and not all. No tool says whether an edit is
  indexed. So the client works each answer out twice, 7 seconds apart, and answers only if both
  agree. That covers an edit made before the question if it is indexed within those 7 seconds, and
  does not if indexing takes longer or with `--settle 0`. Once the edit is indexed, a new question
  is answered from the notes as they are. This limit is accepted, because the original is frozen and
  will be retired.
- **The rewrite does not have that limit.** At each call it looks whether a file was changed, and
  reads the notes again if so. The text that it gives of a note is always the one that its title,
  words and links were taken from. So an edit made before the question is in the answer, but for the
  next point. One made during it is noticed or comes too late for it, as step 6 says. A call for
  which a file changes just while the server reads it can miss that note; the next call has it.
- **The rewrite does not see an edit made in place that keeps the length and mode of the file and
  the time of its last change, if its directory does not change either.** Ordinary saving changes
  the time. But a tool can set it back, and two saves within one tick of the file system's clock can
  have the same, if the new text is as long as the old. A running server then goes on with the old
  text, and a newly started one can leave the note out. The answer can be old or wrong, and no wait
  helps, until a later change that the server does see, to that file or another in a vault, or until
  the server is stopped, `exograph sync` run and the server started again.
- The search finds a line only if it holds at least one of the words itself: one that matches only
  by its note's title is not found. Such a line still counts through its links with a line that is
  found: it can replace or contradict that one.
- The search finds a word inside a longer one only in a note that also has a word beginning with
  it: `apple` finds `pineapple` only beside an `apple`, or on the original an `ápple`. When it
  searches with `mode: "regex"` (step 1) it finds every one in a line. For titles this limit
  stays: a question can be `unknown` because one has a word inside a longer one. So a new line
  with the word, even an inference, can bring to light a stated line that had it only inside a
  longer word, and with it an answer.
- A question of several words can be `unknown` if a note's title has one of them in a spelling
  that the index keeps apart. So is every question with a character newer than this Python's Unicode
  tables, or one that got another case in Unicode 16 or 17, which the server may not know.
- A question is `unknown` if it is longer than the 4,096 bytes that the server takes, by itself or
  written out with every spelling of each letter. That makes an ASCII letter four times as long,
  `k` seven times and `s` six.
- The tools give no snapshot of a vault. If a note that the answer never names changes back
  and forth in step with the calls, both times can agree on an answer that never held.
- When the server's end date for a line is also the first day of a replacement that does not
  count, the client has to know whether the line gives that date itself. It can tell if the
  line has no `@effective[...)` or has its only one directly after the category, where
  `note_append` puts it. Otherwise the answer is `unknown`.
- The server cuts an answer over 256 KiB short. The client takes nothing that such an answer says of a
  line for evidence, and reads the note in smaller parts. It does use the places and checksums in
  it, the notes that it lists, which are named as leads, and the lines of a search in which only
  text was cut. Where it needs the text of such a line, it reads that again. If that is not possible, as for a very long line or list of
  links, the answer is `unknown`, and so is that of every other project of the same name.
- The client assumes a server that keeps its contract: two answers with one checksum for a note
  tell of the same text, and a row is listed as replaced only with the lines that replace it. The
  checks are for notes that change between two calls. They catch only some answers that contradict
  each other, so a server that breaks its own contract can lead the client to a wrong answer.
- When several notes match, the client reads their titles, to notice notes of the same name:
  a `title:` of plain or quoted text, else the first heading, else the file name.
  Other YAML, a code fence above that heading, or a title that the first 100 lines do not
  settle gives `unknown`.
- It names the file of a citation only when just one of the files that the line's links lead
  to has that name, `read` finds it by the name too, and no citation of that line is of a line
  (`#^`). It does not look for the place in it. Sources have no fixed format, so a
  message such as `m5`, a page or a date is given as the line has it and marked as not checked.
- An endorsement or objection without a date of its own (`(2026-12-02)` at its end, or
  `@effective`) has no day from which it holds. Such an endorsement confirms nothing, and such
  an objection makes the answer `unknown`. A replacement without a date of its own starts on the
  day it was written.
- A line that is no observation, such as `- contradicts [[Note#^id]]`, has no author or
  provenance. If one contradicts or replaces a line that bears on the answer, that is `unknown`,
  even as an example in a code fence, if the client reads it on the way.
- If a line that the client reads has a pointer that the server did not resolve, at a line that
  bears on the answer and by a name that this line's note has, the answer is `unknown`, unless the
  client was told of another note that has the name in a way that goes first, such as its path. The title
  can be too new for the index. So it is if a line points at one line by two names and `read` does
  not take one of them, such as `./n` or the file name alone of a note in a directory: it cannot
  be told that no other line is meant. And so it is if, by the notes as the client read them, a
  pointer finds another line than its links say, or none: a title was edited, or the same line was
  written to another note, and the original has not indexed that yet. A pointer by any other name
  is no evidence. A line with such a pointer that the client does not come to read, because it
  holds none of your words and no link leads to it, changes nothing.
- A line whose own dates end before they start, or on the same day, never held. If it bears on
  the answer, that is `unknown`. So is a line replaced on its first day if the client cannot
  tell whether it gives that end itself (see above).
- The author of a line is who the server says. For a line without a stamp that the
  server can read, that is the author of the note.
- **Text that is not UTF-8.** The server gives U+FFFD (`�`) for such bytes, and finds notes by names
  with it. So if anything that the client reads for a question has that character, the answer is
  `unknown`: a path, pointer or citation, the author in a stamp, and also the words of a line or any
  other text. So it is if a search finds something in a note with such a title, be it for your words
  or for a title that the client has to check, and even if the note is then left out. No hit shows
  the title that matched, so the client asks for all titles that have it. That search also shows
  other lines with the character, and these alone change nothing. If it is not given all that it
  asks for, as with more than 1,000 such titles and lines, the answer is `unknown` too. All this
  holds also if somebody typed the character, and even if a finer answer was possible. A word that
  is itself broken by such bytes is not found.
- A line whose words are edited by hand gets a new id, so older lines that point at it no
  longer do.
- `--on` defaults to today on this machine, as the dates `exograph serve` stamps do.

## Fixture and checks

`fixture/` is an invented organisation with hand-dated notes. `cases.json` holds 89
questions with the expected lines and citations, and `responses.json` what a real server
answered. The checks, like the client, need Python 3.9 or later.

```sh
python3 examples/current-answer/test_current_answer.py                                      # offline
python3 examples/current-answer/test_properties.py                                          # random vaults, offline
python3 examples/current-answer/test_bounded_answer.py                                      # the byte budget, offline
python3 examples/current-answer/record.py --binary target/release/exograph --check          # a real server
python3 examples/current-answer/launch_replay.py --binary target/release/exograph           # the launch handoff
python3 examples/current-answer/eval_replay.py --binary target/release/exograph             # two evaluations
python3 examples/current-answer/letters_replay.py --binary target/release/exograph          # every spelling of every letter
python3 examples/current-answer/arguments_replay.py --binary target/release/exograph        # odd values of each option
python3 examples/current-answer/bounded_replay.py --binary target/release/exograph          # the byte budget, 1 to 100 corrections
python3 examples/current-answer/baseline.py                                                 # the first observation hit alone
```

Taking the first observation hit as the answer is right on 19 of the 89, and on 34 with a
dated search. The cases were chosen to be hard for it, so these are not rates to expect in
general.

`launch_replay.py` writes the [launch handoff](../../eval/memory.md) and checks both of its
answer keys: with the correction the answer is Friday, without it Thursday.
`eval_replay.py` asks the 14 dated questions of [eval/current](../../eval/current/README.md)
and the five of [eval/disagreement](../../eval/disagreement/README.md). It checks the place,
text, dates and replacements of each line against the answer keys kept there, and for the
five its author, provenance, source and objections too. The one endorsement among them is an
AI's, so the client gives only its place, as a lead.
`letters_replay.py` first checks against the server's own comparison which spellings each letter
has, except in scripts without case and for the letters that make a question `unknown`. Then it
writes notes with words made of these letters, in each spelling and with a single letter in
another, and checks that the client finds all of them from each, with a date too. Where the index
does not find one spelling for another, it also asks in a note that has only that one, for the
letter by itself and between two others, small or capital. One fixed case has a long s in one
note and `bus` in another: asked for `s`, the client must find both.
`arguments_replay.py` runs the command with an empty value, a space, `*`, `/` and a name that is
nowhere for each option that takes one: it must refuse the value or answer `unknown`, not take it for none.
`bounded_replay.py` asks about decisions corrected 1, 10 and 100 times that ended settled, disputed,
withdrawn, over or unconfirmed, in plain and in Unicode words. The notes are those of
[eval/resolution_cost](../../eval/resolution_cost/README.md). It compares the answer in the least budget
and in 6,000 bytes with the one in full and with the notes, and follows every reference. After 100 corrections `--json`
takes 156,426 to 168,312 bytes, and the least budget is 1,207 to 2,436.
`test_properties.py` checks six rules on random vaults of two notes, asked in whole words: adding an inference, to which no line points yet, never produces an
answer that was not there, a line that answers alone holds and nothing disputes it, it is
still the answer when asked for in words only it holds, no other line in effect, endorsements
aside, leads to a dispute about it when asked for in words only that line holds, writing a
line twice changes only the places shown, and one change of the notes between two calls gives the
answer of before or after it, or none. That is tried before one call chosen at random in each
vault, and before every call in a few small ones.
