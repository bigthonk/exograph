# A 30-day launch scorecard that tracks nobody

After a launch, how many people reach the end of the demo, install Exograph, and still use
it a week later? This is the kit for counting each of these, from counts that already exist
and from what people choose to say.

**Status: nothing has been collected.** Nobody has been contacted, no launch day is set and
no source is approved. The only numbers here are in [`fixture/`](fixture), and they are
invented.

| File | For |
|---|---|
| [`PROTOCOL.md`](PROTOCOL.md) | Optional: how to ask people by hand, with the exact words |
| [`DECISION.md`](DECISION.md) | The weekly template: continue, change or pause |
| [`blank/`](blank) | Empty sheets to copy to a folder **outside** any repository |
| [`scorecard.py`](scorecard.py) | Turns the sheets into a report |
| [`fixture/`](fixture), [`fixture/report.md`](fixture/report.md) | Invented sheets with every awkward case, and their report on day 30 |
| [`recall_check.py`](recall_check.py) | Plays the recall question on a real binary |

## Run it

From the repository root, with Python 3.9 or later and nothing else:

```sh
python3 eval/launch_metrics/scorecard.py eval/launch_metrics/fixture --as-of 2027-03-30
python3 eval/launch_metrics/scorecard_test.py
```

The first prints `fixture/report.md`. The script reads four files, prints, and does nothing
else. It uses no network and writes no file. `--as-of` is the last whole day to count:
anything received or read after it stays out.

For the recall check, build the portable rewrite first:

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 eval/launch_metrics/recall_check.py --binary rattle/rust/target/debug/exograph
```

It saves an invented line in one server session and looks for it in a new one. Four `ok`
lines mean that a tester can see what the recall and reuse questions ask about: the note an
answer came from, and the day a line was saved.

CI runs none of this yet.

## What each measure means

Each is defined on its own, and none is worked out from another.

| Measure | Counts | Does not mean |
|---|---|---|
| **Visitor** | What an approved source calls a unique visitor in one launch week | A person: one person can be in several weeks, channels and sources, so visitors are never added up |
| **Demo completion** (source) | Times the end of the public demo was reached ("Handoff complete" on [`/demo/`](https://exograph.ai/demo/)) | That anyone understood it, or installed anything |
| **Download** | Times a release file was fetched | An installation or a person: upgrades, scripts, mirrors and repeats all count |
| **Demo completion** (told) | A person says they reached that end | |
| **Confirmed install** | A person says or shows that a client on their machine listed Exograph's tools or called one | That they saved anything |
| **First cross-session recall** | Within seven days of installing (days 0 to 6), they got back in a **new** conversation something saved in an earlier one, and Exograph supplied it | An answer from the assistant's own memory, or the built-in demo |
| **Seven-day reuse** | They saved or looked up something of their **own** on any day from 7 to 13 after installing | Use on day 3, use for the study, or having it still installed |
| **Interview** | An interview was offered and took place | Approval of the product |
| **Hosting interest** | A yes to the one hosting question in the protocol | A signup, a price accepted, or use of the local program |

Stars, forks and followers are not measures here, and `counts.csv` has no name for them. A
star says that someone pressed a button once. It says nothing about whether they came back.

**Shown and said.** For install, recall and reuse the sheet keeps apart what the person
showed and what they only said. Only `shown` is verified.

## Weeks, cohorts and channels

Day 1 is the launch day. Launch weeks start on days 1, 8, 15, 22 and 29, and the fifth has
two days. Use one time zone for every date, UTC unless you have a reason.

| Rows | Belong to the week of |
|---|---|
| Visitor, demo completion, download | the event |
| Demo (told), install, interview, hosting | the person's **first contact** |
| Recall, reuse | the person's **installation** |

A cohort is **mature** three days after the last of its people could have finished: the end
of the week, plus the window (6 days for recall, 13 for reuse, none for the rest), plus 3
days to hear back (the day the question is due, and two more). Until then the report gives
its size and the day it matures, and leaves it out of every total. On day 30, recall can be
read for weeks 1 to 3 and reuse for weeks 1 and 2. **The last reuse cohort matures on day
46**, so run the report once more on day 47, up to day 46.

The channel is what the person says when asked how they heard of Exograph, or the source's
own split. It is one of the words listed in `launch.json`. `unknown` is always one of them,
and is never guessed away. Do not put a tag in a link to learn the channel.

## The sheets

Copy `blank/` to a private folder and fill in `launch.json`: the launch day, the channels
and the approved sources. Set `synthetic` to `true` for invented numbers, and the report
says so at the top.

**`counts.csv`** has a row for each reading of a source.

| Column | Holds |
|---|---|
| `measure` | `visitor`, `demo_completion` or `download` |
| `source`, `channel` | Words from `launch.json`. Use channel `unknown` for what a source does not split |
| `week` | 1 to 5. The count is for that week alone |
| `read_on` | The day it was read. A count read before its week was over is shown as incomplete |
| `count` | A whole number, or `unknown`. Never `0` for something that was not measured |

GitHub's `download_count` is a running total. Read it at each week's end and write down the
difference. Take the first reading just before the launch day. The week's number is what was
fetched between the two readings, so read soon after midnight. If the total went down, a
file was replaced and the week is `unknown`. A missed reading makes **two** weeks `unknown`,
the one it ends and the one it begins.

The channels of one source must not overlap, because its rows are added up. If a source
first gave a total under `unknown` and later splits it, also give `unknown` a new reading
with what the split leaves over, `0` if nothing.

If it is the other way round, and a source no longer splits out a channel, **retire** that
channel in each week that has a reading for it and is now given without it. Add two rows
with the same `read_on`: `0` for the channel, and the new total for `unknown`. A `0` that
follows an earlier reading always retires a named channel. The report then marks its row as
retired, adds nothing for it, and shows visitors beside `unknown` only if both are split the
same way. A report up to an earlier day still shows the old split. In a week that was never
split, write no row for the channel: a `0` that is its first reading is a count.

**`people.csv`** has a row for each person who wrote in.

| Column | Holds |
|---|---|
| `code` | `P` and six digits drawn at random ([how](PROTOCOL.md#what-to-say-first)). Never made from a name, handle or address |
| `channel`, `first_contact` | As above, and the day they first wrote |
| `duplicate_of` | The earlier code, when the same person turns out to have two. Otherwise `-` |

**`answers.csv`** has a row for each answer to one question.

| Column | Holds |
|---|---|
| `id` | `A001`, `A002` and so on |
| `code`, `received` | Who, and the day the answer came |
| `question` | `demo`, `install`, `recall`, `reuse`, `interview` or `hosting` |
| `answer` | `yes`, `no`, or `no_answer` for asked and silent or skipped. Not asked: no row |
| `day` | For a yes to install, recall (the first time), reuse (a day of use) or interview: the day, or `unknown`. Otherwise `-` |
| `evidence` | For a yes to install, recall or reuse: `shown` or `said`. Otherwise `-` |
| `replaces` | The id of an earlier answer that this one corrects. Otherwise `-` |

There is no column for a name, a message, a prompt or a remark. A cell that does not fit its
column stops the run. The message names the line and column and does not repeat the cell.
The form cannot tell what a word means, so do not list a person's name as a channel or
source.

## How the awkward cases are counted

- **Denominators.** People are always "k of n", with n the people in the mature cohorts.
  Downloads are never a denominator for people, nor people for downloads. Demo completions
  stand beside the visitors of the same source, channel and week, or beside `unknown`: also
  when a source split one of the two by channel and not the other.
- **Unknowns.** Silence and a question nobody asked are `unknown`, never `no`. So is a yes
  to recall or reuse without a day, unless it came before the recall window had ended. A
  recall from after the window, told as well, does not settle an undated one: if the person
  now knows the day of the first, put the undated answer's id in `replaces`. A no to
  installing turns `unknown` when a recall or reuse came after it and no new answer about
  installing did. An install without a day is an install, but it has no cohort for recall
  and reuse. Someone who tells of a recall and skipped the question about installing is in
  neither table, and counted in the last one. "At least" is what was shown, and "At most"
  adds what was only said and every unknown. They are bounds for these people if every
  answer is right, and if nobody who said no to installing has done so since without telling.
- **Duplicates.** A count or an answer entered twice counts once. A code entered twice stops
  the run, because two people may have drawn it. A later reading of a source's week takes
  the place of the earlier. Two codes of one person become one with `duplicate_of`: the
  earliest day of installation and of first recall and the strongest evidence stand, as they
  do when one person answers twice. Two codes nobody recognised as one person count as two,
  which the script cannot see.
- **Contradictions** stop the run until an answer with `replaces` settles them. "Not yet"
  and a yes about a later day do not contradict; on the same day they do. For hosting, the
  latest answer stands.
- **Asked too early.** A no or a silence about recall or reuse that came before the person's
  window had ended settles nothing.
- **Wrote in late.** Someone who first writes more than six days after installing is left
  out of recall and reuse. People who stayed are more likely to write late than people who
  left, so counting them would flatter the result.
- **Outside the 30 days.** Someone who wrote, installed or used it before the launch day is
  in no table, also when they do not remember the day they installed. Someone who installed
  after day 30 is not in recall or reuse.

The report's last table says how many of each there were.

## What it cannot say

People who write in chose to. Their results are not a rate for everyone who installed, and
nothing here estimates one. Channels with a few people in them cannot be compared. The
report holds no codes, but a count of one person, or the change between two reports, can
still point at them.

**So the reports stay in the private folder.** If the owner publishes results, do it once,
after day 46, from the "At a glance" table: only rows with at least 10 answers, and none
where all the answers are the same.
