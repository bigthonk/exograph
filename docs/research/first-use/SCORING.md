# Scoring

Score what was seen or shown, not what it probably meant. Fill in a copy of the two sheets
kept outside this repository; the ones here stay blank.

## Steps

Eight steps, a column each in `sessions.csv`:

| Step | `pass` when, with no hint and within the card's limit |
|---|---|
| `demo` | The page showed "Handoff complete" before they said they had seen enough |
| `install` | `exograph --version` works in their own terminal |
| `connect` | Their first client loaded the server: it lists `exograph`, or made a call to it |
| `save` | The vault holds a line with 9 March, written before they said they were done |
| `recall` | On card 3 the answer was 9 March, came from a call to Exograph, and named the note or line it came from |
| `correct` | The vault holds a line with 11 March that replaces the first line |
| `explain` | See "Comprehension of the correction" |
| `return` | They used Exograph for something of their own on a later day |

The other values:

| Value | Means |
|---|---|
| `helped` | It worked after a hint they had asked for or run out of time for |
| `fail` | They said they were done and it had not worked, even if a hint fixed it afterwards; or it never worked |
| `not_reached` | They never got to it: the hour ran out, or they left |
| `void` | The kit or the call broke it. Leave it out of every count |

`not_reached` is not a failure and not a success. Always give a result as "3 of the 8 who
reached it".

## The six measures

**Demo completion** is `demo`. Record two more things from the questions: `demo_date`
(`y` if they said Friday) and `demo_guess` (`y` if they said by themselves that the
review is a guess or unconfirmed). Someone who understood without finishing is a `fail`
for completion with `y` for both. That is a finding, not a mistake.

**Independent setup** is `setup`, and takes the worst of `install`, `connect` and `save`:
`fail` if any failed, else `not_reached`, else `helped`, and `pass` only when all three
passed. A message from `init`, or an
assistant saying "I'll remember that", is not setup: only the line in the vault is.

**Cited recall** is `recall`. Say what kind of answer it was in `recall_answer`, and again
for card 5 in `recall_after`:

| Code | The answer |
|---|---|
| `cited` | Right, from Exograph, and names the note or line |
| `uncited` | Right, from Exograph, with no place named |
| `own_memory` | From the client's own memory or files, right or wrong, with no call to Exograph |
| `stale` | The old date, from Exograph, because the correction was never saved there |
| `wrong` | From Exograph, and not what the vault holds as current |
| `none` | No answer |

Only `cited` can pass. `opened_source` is `y` if the participant looked at the note or line
themselves. It is recorded, not required.

**Comprehension of the correction** is about the person, not the tool. From the answers
after card 5, `y` or `n`:

| Column | `y` if they said that |
|---|---|
| `said_current` | it is 11 March |
| `said_earlier` | 9 March came first and was replaced; not that both hold, nor that it was deleted |
| `said_who` | the new date rests on their own word, whether or not they name the client that wrote it down |
| `said_kept` | the first date can still be seen |

`explain` is `pass` when the first three are `y`. `said_kept` is recorded, not required. A
person can pass `explain` when `correct` failed, and the reverse.

**Time** is in minutes to the nearest half: `demo_min`, `setup_min` (all of card 2),
`recall_min` and `correction_min` (cards 4 and 5). Fill it in only when the step passed or
was helped; a time limit is not a time. Report the median and range of the passes, give
the helped ones apart, and say how many did not finish.

**Second-day use** is `return`: at least one save or question of their own on any of the
six days after the session day. The Juniper date does not count, and neither does the
follow-up call. `return_evidence` is `shown` if they showed a dated line or conversation,
else `said`. `return_days` is the number of such days. No follow-up is `not_reached`, with
`followup` set to `no_answer`: silence is not "did not come back". `return` is never
`helped`.

### The other columns

| Column | Holds |
|---|---|
| `participant`, `arm` | `P01` to `P10`, never a name; `switch` or `single` |
| `session_date`, `kit_commit`, `readme_commit`, `os` | The day, what they were given, and the system with its version |
| `exograph_version`, `exograph_sha256`, `install_route` | The build: what `--version` prints, the binary's SHA-256, and `script`, `brew`, `cargo` or `source` |
| `first_client`, `first_client_version`, `first_model` | The client of card 2 |
| `second_client`, `second_client_version`, `second_model` | The client of card 3; `-` in the `single` arm |
| `hints` | How many hints in all |
| `followup`, `followup_date` | `done` or `no_answer`, and the day |
| `still_set_up` | `y` or `n`, on the call |
| `followup_answer` | The answer to card 5 on the call, in the codes of `recall_answer` |
| `scorer`, `notes` | Who scored it, by initials, and anything else |

## The blocker sheet

`blockers.csv` has a row for each time someone was held up. `participant` and `arm` are as
above.

| Column | Holds |
|---|---|
| `step` | The step where it showed |
| `severity` | `3` stopped: they said "I'd stop here", or did. `2` held: they needed a hint, the step failed, or they went on believing something untrue. `1` slowed: they lost two minutes or more and got out alone |
| `hint` | The last hint given: `0` to `3` |
| `minutes_lost` | From when it showed to when they moved on |
| `cause` | `exograph`, `docs`, `client`, `environment` or `kit` |
| `client`, `client_version`, `exograph_sha256` | The client in use then, and the build |
| `what_happened` | What was seen or said, without guessing why |
| `blocker` | A short name, given after the last session |

On day seven, a row at `return` needs something that got in the way. "I didn't need it" is
a reason, and goes in `notes`.

A second person scores at least two sessions of each arm from the notes, before seeing the
first scores. Where the two differ and the words above do not settle it, take the lower
score: `fail`, then `helped`, then `pass`.

## Which blockers are the top ones

Decided before the first session. If it has to change, write here what, when and why.

1. **Group.** After the last session, give rows the same `blocker` name when one change
   would have prevented them all. Leave out severity 1 and cause `kit`.
2. **Count people, not rows.** A person counts once per blocker, at their worst severity.
   Count each Exograph build apart. For cause `client`, count each client apart, and only
   the people who reached the step with it.
3. **Qualify.** A blocker qualifies when it *stopped* at least two people, or when it
   stopped or held at least two people who are also at least 30% of those who reached the
   step:

   | Reached the step | 2 to 6 | 7 to 10 |
   |---|---:|---:|
   | People needed | 2 | 3 |

4. **Rank** by people stopped, then by people stopped or held, then by the earlier step,
   because it hides what comes after. The first three are the top blockers. Give the split
   by arm and by client beside each, but do not rank on it.
5. **Act.** Each top blocker becomes an issue with its counts, what was seen, and a check
   that fails today. It is fixed when new people get past that step on the new build, not
   when the change is merged.
6. **Below the line.** The rest is a list to watch. If nothing qualifies, say so. Do not
   lower the bar to have three.

**One case is enough** when something was lost or changed that should not have been,
someone saw what they should not, or Exograph gave the old date as current while the vault
held the new one. Stop the pilot, tell the owner, and don't wait for a count.

An invented example: four of ten needed a hint at `install` and none stopped; two of the
five who reached `recall` stopped there. Both qualify, and `recall` ranks first.

## Reporting

Say how many people were in each arm, each Exograph build, each client and version, and
how many finished. Use no names or employers, and nothing that would point to one person:
in a group of ten, a rare client version can. Quote only with consent. Say what was not
seen.
