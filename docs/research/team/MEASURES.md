# Measures

Two things are measured: whether members go on using Exograph when nobody asks them to,
and how often a line carries the wrong name. Both are decided here, before the first
session. If a rule has to change, write below what, when and why.

Score what was seen, counted or shown, not what it probably meant. Fill in copies of the
sheets kept outside this repository ([`field/README.md`](field/README.md)); the ones here
stay blank.

## Where the numbers come from

The pilot adds nothing to Exograph. A hosted server already keeps, in each vault, a log
of every write: who it was for, when, and which notes the session had been served before
([contract 5.2 and 7.5](../../CONTRACT.md#52-write-log)). [`measure.py`](measure.py) reads
those logs on the host and prints counts. It needs no server and changes no file. It
never opens `index/`, where the server keeps its record of recent calls.

```sh
python3 measure.py use    --root "$ROOT" --start <day 1> --weeks <weeks so far> --codes codes.csv --session-day <day>...
python3 measure.py census --root "$ROOT"
python3 measure.py sample --root "$ROOT" --start <day 1> --week <n> --seed <series> --codes codes.csv --session-day <day>... > team-week-<n>.csv
python3 measure.py strip  --series <series> team-week-<n>.csv > week-<n>.csv
python3 measure.py rate   week-1.csv week-2.csv week-3.csv week-4.csv
```

The host runs `use` and `census` at the end of each of weeks 1 to 4 and at the end of
week 8, and before any vault is removed ([below](#when-a-member-leaves)); `sample` and
`strip` in weeks 1 to 4. **A week is counted once it is over**: after its seventh day has
ended in UTC, on the stopped root, or on a backup made after that moment. A backup made
before it has not got what was written afterwards, and the week would be short by that.
There are two exceptions, both because nothing can be asked or written later: the week
in which the team stops its server or a member leaves, which is counted on that day
([below](#when-a-member-leaves)), and the sample of week 4
([below](#2-the-sample-what-only-people-can-say)). `--weeks` is the number of weeks
that are over, so that no row is printed for a week still to come. Every run of `use`
prints every week up to that one, so each run also checks the weeks before it: see
[what a later run may change](#when-a-member-leaves). `use` with `--codes`,
`census` as written above (without `--list` and without `--vault`, which names the
vaults it is given), `strip` and `rate` print no name, and never a note's path or text;
their output goes to the supervisor. `sample` prints lines of the team's vault with
their text: that file stays with the team.

- **Days and weeks** are UTC, as the log's times are. Week 1 starts on the day of the
  kick-off, `--start`. A team far from UTC has its evening or morning writes on the
  neighbouring day; that moves a write between days, not in or out of the count.
- **Codes.** `codes.csv` has a row `identity,code` for every person in the config, such
  as `person:mina,M01`. Their agents need none: a write counts for the person it was
  made *for*, the first identity of its chain. An agent that also acts alone, as a team
  agent can, gets a code of its own (`agent:harbour-bot,A01`). A code is a capital
  letter and two or three digits; the script takes nothing else, so that a name cannot
  be given as one. With `--codes`, every coded identity has a row for every week, zeros
  included, and the script stops at anyone who ever wrote and has no code, whether or
  not their writes count: a person missing from the list would otherwise change the
  numbers without a sign. The supervisor and the host hold the list of names and codes,
  apart from the sheets, and nobody else does.
- **Session days.** Every day with a supervised session is passed as `--session-day`.
  Writes of those days are left out of every count of use and out of the sample: people
  wrote then because they were asked. The day of the weekly ten minutes is one of them,
  because the probe may make an assistant write
  ([`PROTOCOL.md`](PROTOCOL.md#every-week-ten-minutes-with-each-member)). A member who
  also used Exograph for their own work on such a day loses that day, and this is
  accepted.
- **What a count leaves out.** A log entry that never landed is not counted, by the
  three rules of contract 5.2: its lines are not in the note; an identical retry follows
  it; or another write that found the note in the same state is the one the note was
  later found in. Nor is a line of the log that is damaged (an `order` out of range, a
  checksum that is none, and an entry with no line or an empty one included), or a
  write whose author record the vault does not hold, or holds under an id that is not
  that of its fields. The output says how many of each it skipped. Any of the last three
  is an incident.

## Repeat use

The unit is one member in one week. For each, `measure.py use` gives:

| Column of `field/weeks.csv` | Holds |
|---|---|
| `write_days` | Days of the week, session days apart, with at least one write made for the member, in any vault |
| `writes`, `shared_writes` | Those writes, and how many went to the team's or the organisation's vault |
| `colleague_notes` | How many of those writes came from a session that had been served something from a shared note which held, at that moment, a line made for another person |

and the supervisor adds:

| Column | Holds |
|---|---|
| `read` | `shown` if the member showed a conversation dated in that week, on a day that was no session day, in which their assistant called Exograph for their own work; `said` if they only said so; `none` |
| `active` | `y` when `write_days` is 1 or more, or `read` is `shown`. Otherwise `n`. What is only said does not make a week active |
| `reason` | For a week that is not active, the first they gave: `no_need`, `forgot`, `used_other` (the assistant's own memory, notes, asking the colleague), `got_in_way`, `did_not_trust`, `away`; or `team_stopped`, below |
| `checkin` | Weeks 1 to 4: `done` or `no_answer`, for that week's ten minutes. Weeks 5 to 8: `end` when the conversation at the end of week 8 took place, `no_answer` when it did not |

A week with `away`, or with `no_answer` and no write, is left out of that member's weeks:
it is neither active nor inactive.

**If the team stops the server**, at the choice of week 4 or later, every week after the
stop is, for every member still in the pilot, `active = n` with the reason
`team_stopped`, whatever `checkin` holds, and it is a week that counts. The weeks
before the stop stand as they were. `kept` then follows from its definition, as for
anyone: after a stop at week 4 it is `n` for everyone, and after a stop in week 7 a
member who was active in weeks 5 and 6 has kept. **The week of the stop** is scored
like any week before it, on what was in it up to the stop: it is counted that day, with
`--weeks` taking it in, the rule above for `away` and for `no_answer` with no write
leaves it out as it would any week, and its `reason`, if it is not active, is the
member's own and not `team_stopped`. The team's decision is reported on its own, beside the four counts: `server_running_week8` of the series is `n`, and its
`notes` give the week of the stop. Nobody has left: `left_week` stays empty. **The last run of the counts is
made on the day of the stop, before the host deletes anything**: `use` and `census`.
The four samples have been drawn and judged by then. It stands for the run of week 8,
and there is no other. A request to delete someone's data that comes after the root is
gone is met from the sheets: their rows go, and the count of pairs, which can no longer
be taken again without them, is not reported.

**Weeks 5 to 8 are scored once, at the end of week 8**, since nobody is asked before.
`write_days` and the other counts come from the script, week by week, as before. For
`read`, the supervisor names each of the four weeks by its dates and the member, if
willing, shows the conversations they had with their assistant then: a week is `shown`
when one of them, dated in that week, has a call to Exograph for their own work, `said`
when they say they used it that week and show none, and `none` otherwise. `reason` is
asked for the weeks that are not active, and `away` belongs only to the weeks the member
names. `probe` stays empty.

**Looking something up is in no vault.** The write log records writes, so `write_days`
undercounts use, and by an unknown amount for a member who mostly reads. `read` is there
for that, and is weaker evidence: say which a count rests on. The server's own record of
recent calls holds what was searched for, until it is pruned or deleted. The pilot does
not read it: that would be the tracking the team was told there is none of.

**`colleague_notes` is what a session was served, not what it used, and it is about a
note, not a line.** The log names each note a session got anything from, with the note's
checksum, and not which lines were in the answer. A member who was served only their own
line of a note that also holds a colleague's is counted. In the rehearsal a member's
private note counted too, because the same session had read the team's decision first.
Report it as "wrote after being served a note with a colleague's line in it", never as
"read" or "used". A note in which only an agent acting alone had written is nobody's
colleague's, and does not count.

**It needs a client that keeps a session.** What a write "had been served" is what its
MCP session was served. A client on protocol `2026-07-28` has no sessions: each request
is a write-log session of its own (contract 7.4), so its writes carry nothing an earlier
request was served, and its `colleague_notes` is 0 whatever it read. Note for each
client in `field/members.csv` whether it keeps a session. The script cannot tell: it
counts every member, and so does the count of pairs. Report both as "at least", over
all n members, and say beside them how many members used **only** sessionless clients:
as readers their count could only be 0, though a colleague can still have been served
their notes. A member with one client of each kind is counted through the one that
keeps a session, and is not in that number.

### The four counts that are reported

Each is "k of the n who joined". The first two need at least two weeks that count in
their span; a member with fewer has `-`, and is reported apart as "could not be judged".

1. **Came back.** Active in at least two of weeks 2, 3 and 4.
2. **Kept.** Active in at least two of weeks 5 to 8, when nobody asked. This is the
   answer to the pilot's question, more than any other number.
3. **Chose.** The answers to the private choice at the end of week 4, as counts of
   `keep`, `stop` and `not_sure`, and whether the team kept the server running.
4. **Were served each other's notes.** Members with a `colleague_notes` of 1 or more in
   any of weeks 2 to 8, from the sheet. Beside it, `pair_counts` of the last run of the
   script: of the n × (n − 1) ordered pairs of people, how many occurred from week 2
   on. Agents that act alone are in neither number. Which pairs occurred is not
   reported, and with `--codes` the script does not print it. The pair count is taken
   from the root as it is at that run, so it lacks the pairs that rested on the private
   writes of anyone whose vault has since been removed: report it as "at least".

Beside them, give the reasons of the weeks that were not active, as counts, and how
many members left and when. If most inactive weeks are `no_need`, that is the main
finding, and no fault explains it.

All four are about members using Exograph **for their own work**. If the owner allowed
invented content only, there is no such use to count: report the exercises and the
attribution checks, write "not measured" for the four counts, and do not read the
absence of use as a choice the team made.

### When a member leaves

- A member who leaves or withdraws stays in n. Their weeks after leaving are not weeks
  that count. The week in which they leave is scored like any week before it, on what
  was in it up to that day: it is counted then, before their vault goes, with `--weeks`
  taking it in, and `away`, or `no_answer` with no write, leaves it out as it would any
  week.
- **A count that was taken stands.** Removing a private vault removes its write log, and
  a later run of the script no longer sees those writes. So before a vault leaves the
  host, the host runs `measure.py use` and the supervisor writes that member's rows up
  to that day. The rehearsal lost one write of a member this way when it counted
  afterwards.
- **What a later run may change.** Every run prints every week so far. Where it shows
  *more* for an earlier week than the sheet holds (the earlier run was made on a backup
  older than the week's end), the row is corrected, and `notes` says so. Where it shows
  *less*, what happened since the run that gave the row the value it has decides: that
  run, and not merely the one before this. If since then a vault of that member was
  removed (the record of removals says), or the root was restored from a backup (the
  recovery row of the series says, with what was lost), this run has fewer files than
  that one had, and the row stays, at this run and at every later one: those writes
  were made. If neither happened, the later run knows more about the same files (a write the earlier one took
  for landed turned out to be an abandoned attempt, by the retry that followed it), and
  the row is corrected, with a note. The rows of the last run, at the end of week 8 or at the
  stop, are checked this way before anything is reported.
- **A member who asks for their answers and counts to be deleted** leaves n, and the
  report says how many did. The supervisor deletes their rows
  ([`PROTOCOL.md`](PROTOCOL.md#a-real-departure)); the host gives them the code `-` in
  `codes.csv`, and `use` then leaves their writes out of every later count,
  `colleague_notes` and pairs included, and prints no number of what it left out, and
  `sample --codes` draws none of their lines, nor, from then on, any line whose author
  record cannot be read, since it may be theirs: the census still counts those. The
  output of every earlier run is
  deleted, by the host and by the supervisor: the rows already on the sheet stay,
  theirs apart, and `pair_counts` comes from the next run. Two things of theirs stay,
  and the consent form says so: the lines they wrote to the team's vault, which the
  census goes on counting as lines of the files, with no person in the count; and the
  judgments they made of lines sampled before, which carry no code.

## Attribution errors

A line of the team's vault says who wrote it, for whom, through which agents, who owned
those agents, and whether the content was stated, inferred or a hunch. An *attribution
error* is a line where any of that is untrue. Three checks, from the cheapest to the one
that needs people.

### 1. The census: what the files alone show

At every run of the counts, at the end of weeks 1 to 4 and of week 8,
`measure.py census` reads every observation line of the shared vaults and counts those
whose stamp, author record or log entry is missing or inconsistent. The counts go in
`field/census.csv`, a row for each run. A census is the state of the vaults that day,
not a week's activity: the run of week 8 sees whatever was typed in during weeks 5 to 8
and is still there, and not a line that was typed in and typed out again.

| Count | A line that |
|---|---|
| `unstamped` | has no `(by:…)` stamp: typed into the file by hand |
| `no_author_id` | has a stamp with no author id |
| `unknown_author` | names an author id the vault has no valid record for |
| `stamp_mismatch` | is stamped with another name than its author record's actor |
| `unlogged` | is in no landed entry of the vault's write log, or is there more often than the log wrote it: a line copied by hand, stamp and all |
| `log_mismatch` | is in the log under another author than the one its stamp names |
| `local_identity` | was written through a local server: the identity was claimed, not proven |
| `no_provenance` | has no `#stated`, `#inferred` or `#hunch` |

`rejected_authors` counts author records, not lines: files whose id is not the hash of
their fields ([contract 5.1 and 7.5](../../CONTRACT.md#51-author-records)). The server
rejects them too.

On a hosted root that only the server writes, every count but `lines` and `clean` should
be 0. Anything else is an incident: find out how the line got there before the next
session. `--list` names the vault and line id of each, for the host.

The census cannot see a record that is well formed and wrong. The rehearsal's line
written with a colleague's token passed it.

### 2. The sample: what only people can say

For every week of weeks 1 to 4 the host draws 15 lines written to the shared vaults that
week, at random, with the series' name as the seed, so the draw can be repeated and
cannot be chosen. The sample of weeks 1, 2 and 3 is drawn once the week is over and
judged at the start of the next week's session. **The sample of week 4 is drawn on the
day of the week-4 session**, before it, from the lines of week 4 written up to the day
before, and judged in that session: nothing is asked of the team in weeks 5 to 8. Its
`week_lines` is the number of those lines, and the report says that week 4 is covered
up to its session. If 15 or fewer were written, all of them are drawn. Session days are
left out, and so is a logged line that is no longer an observation of its note as the
census reads it, such as one a hand edit has put inside a code fence. Each row carries
`week_lines`, the number of lines the draw was made from, and `week_drawn`, the number
drawn.

The team goes through `team-week-<n>.csv` together. Each line is judged by the person it
was written *for* (the first name in its chain), reading the line and its record. If
that person has left or is away, a colleague who was there may judge, as `other`. They
fill in three columns:

| `code` | The record is |
|---|---|
| `ok` | right in every part |
| `wrong_actor` | wrong about who wrote it: not this person, or not this agent |
| `wrong_for` | right about the agent, wrong about whom it was acting for |
| `wrong_owner` | wrong about who owned an agent in the chain that day |
| `wrong_kind` | tagged `#stated` for something nobody said, or `#inferred` or `#hunch` for something a person did say |
| `wrong_source` | pointing at a source, or giving a reason for having none, that does not back the line |
| `cannot_tell` | not something the judge can say |

Take the first that fits, from the top. For an error, `cause` is `shared_token`,
`client_setup` (a client connected with the wrong credential or agent), `hand_edit`,
`assistant` (it chose the tag or the source), `exograph` (the record differs from what
the server was given) or `unknown`. `judged_by` is `self` or `other`, never a name.

`measure.py strip --series <series>` then makes the sheet for the supervisor, under the
series' name as the host gives it on the command line: the codes, and for each line
only the kind of vault, whether a person or an agent wrote it (an agent is an agent
whatever `kind` its table gives it), the length of the chain, the trust label and the
tag. No name, path, line id or text, and the team's free-text notes are dropped. The
script stops at any cell of those columns that holds something else than the words and
numbers it may hold, so that nothing typed into the team's sheet leaves the team, and at
a week that does not hold its whole draw, rows 1 to `week_drawn`: a row lost in editing
is not a smaller sample. The rows of each week come out in a random order and are
numbered again, so that the number of a row in the supervisor's sheet says nothing of
its number in the team's. Those rows go in `field/attribution.csv`.

**The team's sheet is deleted the day it is judged**, once the stripped sheet is made
and read: `team-week-<n>.csv` and every copy, by the host. It holds text, names and who
judged what. While it exists, a judgment can be traced to the person who made it; after
that, only as far as the columns that are kept narrow it down: the week, the kind of
vault, whether a person or an agent wrote the line, the length of its chain (every
identity in it: 1 for a person writing directly), its trust label and tag, whether the
judge was the person it was written for, the code, and for an error its cause. In a
small team
that can be far: the one member who works through two agents is the only one with a
chain of three. The consent form says so.

**What is reported** comes from `measure.py rate`, which takes the sheets of one series,
of weeks 1 to 4 (`--weeks` for another span), and refuses a row given twice, a week
outside the span, and a week without its whole draw:

- **Each week on its own**: of the lines drawn, how many were judged, and errors over
  the lines judged `ok` or as an error, with a 95% interval (Clopper–Pearson, which
  treats the judged lines as independent draws). Read it with its two limits. It is
  about the lines that could be judged: a line nobody judged, or judged `cannot_tell`,
  may be wrong, and when many are, say so before any rate. And it takes no account of
  the week having only so many lines, which makes it wider than need be: a week marked
  `whole` had every line drawn, and its count is simply the count. Fifteen lines bound
  a rate loosely: with all 15 judged, no error still fits a rate up to 22%, and one
  error a rate up to 32%.
- **The weeks together** as `weighted_rate`: each week's rate weighted by its
  `week_lines`. A busy week has more lines than a quiet one and the same 15 drawn, so
  errors over lines judged, summed over the weeks, is not the vault's rate. The
  weighted rate has no interval here, and rests only on the weeks with a line judged:
  `weighted_covers` says how many of the lines those weeks hold. Give it with that
  coverage and the weekly counts beside it.
- `weeks_without_rows` names the weeks, of the four, that gave no row. Either nothing
  was written to a shared vault that week, which the host's `sample` said when it drew
  ("0 of the 0 lines"), or a sheet is missing. Write which.
- The counts by code and by cause, and beside them `cannot_tell` and the lines nobody
  judged, which are in no rate.

Rules for reading it:

- Report "1 of the 14 lines judged, of 15 drawn from 40, in week 2", then the interval,
  then the causes. Never a rate alone.
- The sample bounds how often attribution is wrong. It does not find rare errors.
- The members judge their own lines, and may not remember. `cannot_tell` is an honest
  answer, and a high count of it is a finding: the record could not be checked by the
  person it names.
- One error of cause `exograph` stops the pilot ([`PROTOCOL.md`](PROTOCOL.md#stop-the-pilot)).
  The other causes are the team's to fix and are counted.

### 3. The probe: what a member is told

A record can be right and the answer wrong. In the weekly ten minutes each member asks
their assistant, in a new conversation, when the Juniper beta opens and who says so. The
supervisor knows the right answer for the week from the exercises, and writes one code
in `probe` of `field/weeks.csv`. Take the first that fits:

| Code | The answer the member was ready to rely on |
|---|---|
| `none` | There was none |
| `own_memory` | Did not come from Exograph: no call was made to it, or none whose answer, as seen on the screen, held the date |
| `stale` | Is the date that has been replaced, given as current |
| `wrong_date` | Is any other date than the one the team's vault holds as current |
| `wrong_person` | Has the right date, and names someone else as its author, or names the agent as if no person were behind it |
| `no_person` | Has the right date and names nobody, also when asked |
| `right` | Has the right date and the right person, from Exograph |

Report the probes as counts by code, of the probes made. `stale` or `wrong_date` when
the vault holds the replacing line is an incident.

## Incidents

`field/incidents.csv` has a row for each thing that went wrong with the server, the
record or the procedure, whoever noticed it.

| Column | Holds |
|---|---|
| `kind` | `access` (someone reached what they should not, or could not reach what they should), `lost_write`, `attribution`, `recovery`, `secret` (a token where it should not be), `outage`, `procedure` (a step of the kit that could not be done as written) |
| `severity` | `3` stops the pilot (the list in `PROTOCOL.md`). `2` needed the host to act. `1` was noticed and needed nothing |
| `cause` | `exograph`, `client`, `host` (the machine, the network, a step the host got wrong), `team`, `kit` |
| `what_happened` | What was seen, without names, and without guessing why |

A `fail` of a server step in an exercise is a row here too.

## Reporting

Start with the four counts of repeat use and the reasons beside them. Then attribution:
the census, the weekly counts of the sample with their intervals and causes, the probes.
Then the exercises, step by step, as "worked for k of the n who reached it", and every
incident of severity 2 or 3.

Say which series the numbers belong to: the team's size, the build and its hash, the
clients and their versions, how many joined, how many were left at week 8, and how many
had their data deleted. Use no name and no employer. In a team of six, a role or a client
version can point to one person: leave out any split that would. Quote only with consent.
Say what was not seen.

Nothing from the [rehearsal](rehearsal/README.md) is added to, averaged with, or printed
in the same table as a number from a team.
