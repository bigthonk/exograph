# Field results

**There are none.** No team has taken part. Every sheet in this folder is blank.

This folder is the only place in the repository for what a real team did. The
[rehearsal](../rehearsal/README.md) is kept in its own folder, was run by a script with
invented people, and is never copied, added or averaged into anything here.

## The rules

- **A result here has a series.** One team, one Exograph build, one start day. Its row
  in `series.csv` is written before the kick-off, so that nothing is counted for a build
  nobody named.
- **Filled sheets stay outside the repository**, where the consent form says they are
  kept. The sheets here stay blank. What may come here, after the owner approves it, is
  a report of counts: `REPORT-<series>.md`, written as
  [`MEASURES.md`](../MEASURES.md#reporting) says.
- **Nothing a team wrote comes here.** No note, no line, no path, no name of a person,
  team or employer, no token, no host name.
- **A report says what it is.** Its first line names the series and says "field
  result". A page that mixes it with a rehearsal, an evaluation in `eval/` or the
  first-use study is wrong, whatever the numbers.
- **Counts of two series are never added.** A second team, or the same team on another
  build, is another series with its own sheets.

## The sheets

| Sheet | A row for | Filled by | Columns explained in |
|---|---|---|---|
| `series.csv` | the series | Supervisor, before kick-off and at the end | below |
| `members.csv` | each member who joined | Supervisor | below |
| `weeks.csv` | each member in each week | Supervisor, from `measure.py use` and the weekly ten minutes | [`MEASURES.md`](../MEASURES.md#repeat-use) |
| `exercises.csv` | each step of each exercise | Supervisor | [`PROTOCOL.md`](../PROTOCOL.md) |
| `census.csv` | each run of the counts: the end of weeks 1 to 4 and of week 8 | Supervisor, from `measure.py census` | [`MEASURES.md`](../MEASURES.md#1-the-census-what-the-files-alone-show) |
| `attribution.csv` | each sampled line | The output of `measure.py strip`, as it is | [`MEASURES.md`](../MEASURES.md#2-the-sample-what-only-people-can-say) |
| `incidents.csv` | each thing that went wrong | Supervisor | [`MEASURES.md`](../MEASURES.md#incidents) |

`series.csv`:

| Column | Holds |
|---|---|
| `series` | A short name with no team or employer in it, such as `t1-2027-03`. Also the seed of the sample |
| `team_size`, `joined` | People in the team, and how many joined |
| `kit_commit` | The commit of this kit the supervisor and host worked from |
| `exograph_build`, `exograph_sha256`, `implementation` | The release or `commit:<id>`, the binary's hash on the host, and `rewrite` or `original` |
| `start_day`, `session_days` | Day 1 of week 1, and every day with a supervised session or the weekly ten minutes, in UTC, separated by spaces |
| `reach` | `ssh` or `proxy`: how members reached the server |
| `last_verified_recovery`, `recovery_minutes` | The day a restore last gave the same answers, and how long it took. Empty until one did |
| `server_running_week8` | `y` or `n` |

`members.csv`:

| Column | Holds |
|---|---|
| `member` | `M01` and so on: a capital letter and two or three digits, never a name |
| `joined_day`, `clients` | The day of their first credential, and the clients they connected, with versions, and for each whether it keeps an MCP session (`session` or `sessionless`). A member is counted as sessionless only when every client of theirs is |
| `in_first_use_study` | `y` if they took part in the first-use study |
| `left_week`, `left_how` | The week they left, and `withdrew` or `left_team`; `withdrew_data` when they also had their answers and counts deleted, and the rest of the row is then empty. Empty if they stayed, also when the team stopped the server: that is in `server_running_week8` and in the weeks' `reason` |
| `came_back`, `kept` | `y`, `n`, or `-` when too few of the weeks count |
| `choice`, `choice_reason` | `keep`, `stop` or `not_sure` at the end of week 4, and the reason in a few of their words |
| `still_connected_week8` | `y` or `n`, as they said at the end |

`exercises.csv` has `exercise` (`membership`, `handoff`, `departure`, `recovery`), the
`session_day`, the `member` who held the card (empty for the host's steps), the `step`
and `result` as in the protocol, the number of `hints`, and for the recovery drill the
`minutes`.

`census.csv` has the counts of `measure.py census` as they are printed, and
`attribution.csv` the rows of `measure.py strip`, with `week_lines`, the number of lines
that week's sample was drawn from, and `week_drawn`, the number drawn.
