# Measures

Two things are measured: whether members go on using Exograph when nobody asks them to,
and how often a line carries the wrong name. Both are decided here, before the first
session. If a rule has to change, write below what, when and why.

Score what was seen, counted or shown, not what it probably meant. Fill in copies of the
sheets kept outside this repository ([`field/README.md`](field/README.md)); the ones here
stay blank.

## Where the numbers come from

The pilot adds nothing to Exograph. A hosted server already keeps, in each vault, a log
of every write: who it was for, when, and what the session had been shown before
([contract 5.2 and 7.5](../../CONTRACT.md#52-write-log)). [`measure.py`](measure.py) reads
those logs on the host and prints counts. It needs no server and changes no file.

```sh
python3 measure.py use    --root "$ROOT" --start <day 1> --codes codes.csv --session-day <day>...
python3 measure.py census --root "$ROOT"
python3 measure.py sample --root "$ROOT" --start <day 1> --week <n> --seed <series> --session-day <day>... > team-week-<n>.csv
python3 measure.py strip  team-week-<n>.csv > week-<n>.csv
python3 measure.py rate   week-1.csv week-2.csv week-3.csv week-4.csv
```

The host runs it at the end of each of weeks 1 to 4 and at the end of week 8, on the
stopped root or on that day's backup. `use` with `--codes`, `census` without `--list`,
`strip` and `rate` print no name, and never a note's path or text; their output goes to
the supervisor. `sample` prints lines of the team's vault with their text: that file
stays with the team.

- **Days and weeks** are UTC, as the log's times are. Week 1 starts on the day of the
  kick-off, `--start`. A team far from UTC has its evening or morning writes on the
  neighbouring day; that moves a write between days, not in or out of the count.
- **Codes.** `codes.csv` has a row `identity,code` for every person in the config, such
  as `person:mina,M01`. Their agents need none: a write counts for the person it was
  made *for*, the first identity of its chain. An agent that also acts alone, as a team
  agent can, gets a code of its own (`agent:harbour-bot,A01`). With `--codes`, every
  coded identity has a row for every week, zeros included, and an identity without a
  code stops the script. The supervisor holds the list of names and codes, apart from
  the sheets.
- **Session days.** Every day with a supervised session is passed as `--session-day`.
  Writes of those days are left out of every count of use and out of the sample: people
  wrote then because they were asked. A member who also used Exograph for their own work
  on such a day loses that day, and this is accepted.
- **What a count leaves out.** A log entry whose lines are not in the note never landed
  and is not counted, nor is one repeated by an identical retry. The output says how
  many of each it skipped.

## Repeat use

The unit is one member in one week. For each, `measure.py use` gives:

| Column of `field/weeks.csv` | Holds |
|---|---|
| `write_days` | Days of the week, session days apart, with at least one write made for the member, in any vault |
| `writes`, `shared_writes` | Those writes, and how many went to the team's or the organisation's vault |
| `colleague_reads` | How many of those writes came from a session that had been shown a shared note holding a line made for someone else. The note is taken as it was when shown |

and the weekly ten minutes add:

| Column | Holds |
|---|---|
| `read` | `shown` if the member showed a conversation of that week, on a day that was no session day, in which their assistant called Exograph for their own work; `said` if they only said so; `none` |
| `active` | `y` when `write_days` is 1 or more, or `read` is `shown`. Otherwise `n`. What is only said does not make a week active |
| `reason` | For a week that is not active, the first they gave: `no_need`, `forgot`, `used_other` (the assistant's own memory, notes, asking the colleague), `got_in_way`, `did_not_trust`, `away` |
| `checkin` | `done` or `no_answer` |

A week with `away` or `no_answer` and no write is left out of that member's weeks: it is
neither active nor inactive.

**Looking something up leaves no trace on disk.** `write_days` therefore undercounts
use, and by an unknown amount for a member who mostly reads. `read` is there for that,
and is weaker evidence: say which a count rests on.

**`colleague_reads` is what a session was shown, not what it used.** In the rehearsal a
member's private note counted, because the same session had read the team's decision
first. Report it as "wrote after being shown a colleague's line", never as "used".

### The four counts that are reported

Each is "k of the n who joined", and for the first two also of those with enough weeks
that count.

1. **Came back.** Active in at least two of weeks 2, 3 and 4.
2. **Kept.** Active in at least two of weeks 5 to 8, when nobody asked. This is the
   answer to the pilot's question, more than any other number.
3. **Chose.** The answers to the private choice at the end of week 4, as counts of
   `keep`, `stop` and `not_sure`, and whether the team kept the server running.
4. **Read each other.** Members with at least one `colleague_reads` in weeks 2 to 8,
   and how many of the possible reader-and-author pairs occurred (`pairs` in the
   script's output; a team of n has n × (n − 1)).

Beside them, give the reasons of the weeks that were not active, as counts, and how
many members left and when. If most inactive weeks are `no_need`, that is the main
finding, and no fault explains it.

A member who leaves or withdraws stays in n. Their weeks after leaving are not weeks
that count. If the team stops the server, every later week is inactive for everyone,
with the reason the team gave.

## Attribution errors

A line of the team's vault says who wrote it, for whom, through which agents, who owned
those agents, and whether the content was stated, inferred or a hunch. An *attribution
error* is a line where any of that is untrue. Three checks, from the cheapest to the one
that needs people.

### 1. The census: what the files alone show

Every week `measure.py census` reads every observation line of the shared vaults and
counts those whose stamp, author record or log entry is missing or inconsistent. The
counts go in `field/census.csv`.

| Count | A line that |
|---|---|
| `unstamped` | has no `(by:…)` stamp: typed into the file by hand |
| `no_author_id` | has a stamp with no author id |
| `unknown_author` | names an author id the vault has no record for |
| `stamp_mismatch` | is stamped with another name than its author record's actor |
| `unlogged` | is in no landed entry of the vault's write log |
| `local_identity` | was written through a local server: the identity was claimed, not proven |
| `no_provenance` | has no `#stated`, `#inferred` or `#hunch` |

On a hosted root that only the server writes, every count but `lines` and `clean` should
be 0. Anything else is an incident: find out how the line got there before the next
session. `--list` names the vault and line id of each, for the host.

The census cannot see a record that is well formed and wrong. The rehearsal's line
written with a colleague's token passed it.

### 2. The sample: what only people can say

Every week of weeks 1 to 4 the host draws 15 lines written to the shared vaults that
week, at random, with the series' name as the seed, so the draw can be repeated and
cannot be chosen. If fewer than 15 were written, all of them are drawn. Session days are
left out.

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
the server was given) or `unknown`. `judged_by` is `self` or `other`, never a name: the
script refuses any other word in the three columns.

`measure.py strip` then makes the sheet for the supervisor: the codes, and for each line
only the kind of vault, whether a person or an agent wrote it, the length of the chain,
the trust label and the tag. No name, path, line id or text, and the team's free-text
notes are dropped. Those rows go in `field/attribution.csv`.

**The rate** is errors over lines judged `ok` or as an error, from `measure.py rate`,
with its exact 95% interval and the counts by code and by cause. `cannot_tell` and lines
nobody judged are given beside it and are not in the rate.

- Report "2 of 57 lines judged", then the interval, then the causes. Never the rate
  alone.
- Sixty lines bound the rate; they do not find rare errors. No error in 60 fits a true
  rate up to 6%; one in 60 fits 0.04% to 9%.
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
| `own_memory` | Did not come from Exograph: no call was made to it |
| `stale` | Is the date that has been replaced, given as current |
| `wrong_person` | Has the right date, and names someone else as its author, or names the agent as if no person were behind it |
| `no_person` | Has the right date and names nobody, also when asked |
| `right` | Has the right date and the right person, from Exograph |

Report the probes as counts by code, of the probes made. `stale` when the vault holds the
replacing line is an incident.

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
the census, the rate with its interval and causes, the probes. Then the exercises, step
by step, as "worked for k of the n who reached it", and every incident of severity 2
or 3.

Say which series the numbers belong to: the team's size, the build and its hash, the
clients and their versions, how many joined and how many were left at week 8. Use no
name and no employer. In a team of six, a role or a client version can point to one
person: leave out any split that would. Quote only with consent. Say what was not seen.

Nothing from the [rehearsal](rehearsal/README.md) is added to, averaged with, or printed
in the same table as a number from a team.
