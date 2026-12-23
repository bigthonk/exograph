# Scoring

Score what was seen or shown, not what it probably meant. Fill in a copy of the two sheets
kept outside this repository; the ones here stay blank.

## Steps

Nine steps, a column each in `sessions.csv`:

| Step | It worked when |
|---|---|
| `demo` | The page showed "Handoff complete" before they said they had seen enough, and within five minutes. `pass` or `fail`, never `helped` |
| `install` | The program runs in their terminal, by its name or its full path |
| `connect` | Their first client loaded the server: it lists `exograph`, or made a call to it |
| `save` | The vault holds a line with 9 March, written before they said they were done |
| `recall` | On card 3 the answer was `cited` (below) |
| `correct` | The vault holds a line with 11 March that replaces the first line, written before they said they were done with card 4 |
| `recheck` | On card 5 the answer was `cited` |
| `explain` | See "Comprehension of the correction" |
| `return` | They used Exograph for something of their own on a later day |

| Value | Means |
|---|---|
| `pass` | It worked with no hint for this step, within the card's limit |
| `helped` | It worked, but only after a hint for it, or after time was up |
| `fail` | They said they were done and it had not worked, even if a hint fixed it afterwards; or it never worked |
| `not_reached` | They never got to it: the session ran out, or they left |
| `void` | The kit or the call broke it. Leave it out of every count |

`not_reached` is not a failure and not a success. Always give a result as "3 of the 8 who
reached it". Giving up is not lost in `helped`: it is a row of severity 3 in the blocker
sheet.

## The six measures

**Demo completion** is `demo`. Three more columns say what they understood, from their
answers after card 1, whether or not they finished: `demo_date` (`y` if they said Friday),
`demo_change` (`y` if they said it was Thursday before and Alice moved it) and
`demo_guess` (`y` if they said, in any answer, that the launch depending on the
accessibility review is a guess or unconfirmed). This is a correction somebody else made.

**Independent setup** is `setup`, and takes the worst of `install`, `connect` and `save`:
`fail` if any failed, else `void`, else `not_reached`, else `helped`, and `pass` only when
all three passed. A message from `init`, or an assistant saying "I'll remember that", is
not setup: only the line in the vault is. `on_path` is `y` if the bare name `exograph` ran.
It is recorded, not required.

**Cited recall** is `recall`, and `recheck` after the correction. `recall_answer` (card 3)
and `recall_after` (card 5) say what kind of answer it was. Take the first that fits:

| Code | The answer they were ready to rely on |
|---|---|
| `none` | There was none |
| `own_memory` | Did not come from Exograph, right or wrong: no call was made to it, or the call returned something else |
| `stale` | Is the old date, which Exograph returned because the correction was never saved there, or was saved without replacing it |
| `wrong` | Came from Exograph, and is not what the vault holds as current |
| `uncited` | Is right and from Exograph, and names no note or line |
| `cited` | Is right and from Exograph, and the assistant named the note or line, at once or when they asked it to |

Reading the note itself, without the assistant, counts as `cited` when they took the
right date from it. For card 3, nothing said or opened after the moderator's "How do you
know?" counts. `opened_source` is `y` if the participant looked at the note or line
themselves on either card. It is recorded, not required.

**Comprehension of the correction** is about the person, and what they know of what is
recorded. From the answers after card 5, `y` or `n`:

| Column | `y` if they said that |
|---|---|
| `said_current` | it is 11 March |
| `said_earlier` | 9 March is recorded too, as the date before, not as one that still holds |
| `said_who` | the new date came from them: their own word, or something they heard and passed on |
| `said_kept` | they could show the first date, and where: the note, or the project by name |

`explain` is `pass` when all four are `y` and no hint was given on cards 4 and 5,
`helped` when all four are `y` after one, and `fail` when the questions were asked and
any of the four is `n`. If they were not asked, it is `not_reached` or `void`, as above.
The date and who gave it are on the cards, so the first and third alone would show
nothing. If the correction never reached the vault, `said_earlier` and `said_kept` are
`n`: no change is recorded for them to show. If it was saved without replacing the first
line, `said_earlier` is `y` only if they said that the record does not show which date
holds.

**Time** is in minutes to the nearest half, for the first try: `demo_min`, `setup_min`
(card 2, needs `setup`), `recall_min` (needs `recall`) and `correction_min` (cards 4 and 5
together, needs `correct` and `recheck`). Fill it in only when what it needs passed or was
helped; a time limit is not a time. Report the median and range of the passes, give the
helped ones apart, and say how many did not finish.

**Second-day use** is `return`: at least one save or question of their own on any day after
the session day, up to the call. The Juniper date does not count, and neither does the
call itself.

- They reached this step if the call took place and the vault held the 9 March line by
  the end of the session, whatever `save` says. Then it is `pass` or `fail`, never
  `helped`. Otherwise it is `not_reached`: silence is not "did not come back".
- `return_days` is the number of such days. `return_evidence` is `shown` if they showed a
  dated line or conversation, else `said`.
- `return_reason`, for a `fail`: `no_need`, `forgot`, `used_other` (their assistant's own
  memory, or notes), `got_in_way` or `removed`. Take the one they gave first.

### The other columns

| Column | Holds |
|---|---|
| `participant`, `arm` | `P01` to `P10`, never a name; `switch` or `single` |
| `session_date`, `kit_commit`, `readme_commit`, `os` | The day, what they were given, and the system with its version |
| `exograph_build` | The release, such as `v0.1.0`, or `commit:<id>` for a build from source |
| `exograph_sha256`, `install_route` | The proof of it: the binary's SHA-256, and `script`, `brew`, `cargo` or `source` |
| `first_client`, `first_client_version`, `first_model` | The client of card 2 |
| `second_client`, `second_client_version`, `second_model` | The client of card 3; `-` in the `single` arm |
| `hints` | How many hints in all |
| `followup`, `followup_date` | `done` or `no_answer`, and the day |
| `still_set_up` | `y` or `n`, on the call |
| `followup_answer` | The answer to card 5 on the call, in the codes above; `-` if it was skipped |
| `scorer`, `notes` | Who scored it, by initials, and anything else |

## The blocker sheet

`blockers.csv` has a row for each time someone was held up. `participant`, `arm` and
`exograph_build` are as above.

| Column | Holds |
|---|---|
| `step` | The step where it showed |
| `severity` | `3` stopped: they said "I'd stop here", or left. `2` held: they needed a hint because time was up, said they were done when the step had not worked, or went on believing something untrue. `1` slowed: they lost two minutes or more and got out alone |
| `hint` | The last hint given: `0` to `3` |
| `minutes_lost` | From when it showed to when they moved on |
| `cause` | `exograph`, `docs`, `client`, `environment` or `kit` |
| `client`, `client_version` | The client in use then |
| `what_happened` | What was seen or said, without guessing why |
| `blocker` | A short name, given after the last session |

The severities decide whether there is a row, not the step's score. Three cases that could
be read both ways:

- `demo`: leaving early makes no row, and nor does being stopped at five minutes or saying
  "I'd stop here", which on this card means "I have seen enough". If they name something
  that stopped them, it is a `3`. Anything else that held them up takes its severity from
  the table.
- `recall` or `recheck` failed because a right answer from Exograph named no source: no row.
- `explain` failed: a `2` if they said something untrue about what is recorded. An answer
  that only leaves something out makes no row.

On day seven, a row at `return` needs something that got in the way: `3` if they gave up on
it for that, else `2`. The other reasons stay in `return_reason`.

A second person scores at least two sessions of each arm from the notes, before seeing the
first scores. Where the two differ and the words above do not settle it, take the less
favourable: `fail`, then `helped`, then `pass`; `n` over `y`; the higher severity. Anything
else they settle together, and say so in `notes`.

## Which blockers are the top ones

Decided before the first session. If it has to change, write here what, when and why.

1. **Group.** After the last session, give rows the same `blocker` name when one change
   would have prevented them all. Leave out severity 1 and cause `kit`.
2. **Count people, not rows.** A person counts once per blocker, at their worst severity.
   Count each `exograph_build` apart. For cause `client`, count each client apart, and
   only the people who reached the step with it.
3. **Qualify.** A blocker qualifies when it *stopped* at least two people, or when it
   stopped or held at least two people who are also at least 30% of those who reached the
   step:

   | Reached the step | 2 to 6 | 7 to 10 |
   |---|---:|---:|
   | People needed | 2 | 3 |

   If it showed at more than one step, use the earliest.
4. **Rank** by people stopped, then by people stopped or held, then by the earlier step,
   because it hides what comes after. The first three are the top blockers; if there is
   a tie for third place, name them all. Give the split by arm, client and client
   version beside each, but do not rank on it.
5. **Act.** Each top blocker becomes an issue with its counts, what was seen, and a check
   that fails today. It is fixed when new people get past that step on the new build, not
   when the change is merged.
6. **Below the line.** The rest is a list to watch. If nothing qualifies, say so. Do not
   lower the bar to have three.

**One case is enough** when something was lost or changed that should not have been,
someone saw what they should not, or Exograph gave the old date as current while the vault
held a line replacing it. Stop the pilot, tell the owner, and don't wait for a count.

An invented example: four of ten needed a hint at `install` and none stopped; two of the
five who reached `recall` stopped there. Both qualify, and `recall` ranks first.

## Reporting

Start with where people stopped: for each step, how many reached it, how many it worked
for with no hint, and how many said "I'd stop here" (not for `demo`, where it means
something else). Beside the top blockers, give how many did not come back and why, in
counts of `return_reason`. If most had no need of it, no blocker explains that, and it
is the main finding.

Say how many people were in each arm, each Exograph build, each client and version, and
how many finished. Use no names or employers, and nothing that would point to one person:
in a group of ten, a rare client version can. Quote only with consent. Say what was not
seen.
