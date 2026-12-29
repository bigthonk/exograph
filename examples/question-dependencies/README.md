# Which questions should be looked at again?

The footbridge has seven open questions. Do the railings fit? May cyclists
cross? Both make sense only if the deck holds the test load. Then the
load test gets its answer. Which questions can go ahead now, which have
lost their point, and which are still waiting for something else?
The [gap ranking](../gap-priority/) alone keeps recommending the railing
check after the deck has failed.

## Try both answers

From the checkout on Linux with Python 3.9+, Git and Cargo, run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH="${CARGO_TARGET_DIR:-$PWD/rattle/rust/target}/debug/exograph"
python3 -IB examples/question-dependencies/demo.py --binary "$EXOGRAPH"
python3 -B -m unittest discover -s examples/question-dependencies -v
```

The [demo](demo.py) writes synthetic notes to a temporary home, runs
`sync --no-fetch` and rechecks twice. First the deck held. Then a
correction says it failed. No account, remote or model is needed.

| Question | Depends on | After yes | After the reversal to no |
| --- | --- | --- | --- |
| Do the railings fit? | Load test | answerable by measurement | invalidated |
| May cyclists cross? | Load test, with an objection to that line | answerable by a decision | awaiting, objection cited |
| Do the ramps line up? | Railings and cyclists | awaiting both | invalidated through the railings |
| Order the signs? | Cyclists and the route | awaiting both | unchanged |
| Is the route confirmed? | Signs, which need the route | awaiting | unchanged |
| Is the car park on budget? | Nothing here | independent | unchanged |

The tests compare the two reports entry by entry. Only the load test,
railings, cyclists and ramps differ. They also repeat the read as another
reader and after deleting and rebuilding the index.

They also mark the command with the held-out key of the
[Kestrel evaluation](../../eval/reasoning_gate/README.md). The test
translates the fixed sentences of the official Dispatch and Safety logs
of all seven snapshots into questions, answers and dependencies. It
never translates the rumour. The recheck then gives the keyed plan in
4 of 4 snapshots, waits in 3 of 3 where a record is missing and names
the missing authority in 7 of 7. The first-proposal baseline there gets
1 of 4, 0 of 3 and 4 of 7. The absent and restricted snapshots give
identical reports. The command itself extracts nothing from prose, and
the evaluation's evidence mark is not attempted.

## Use it between tasks

1. Follow the [memory workflow](../memory-workflow/WORKFLOW.md) to check
   identity, scope, current lines and sources. Its approval and correction
   steps record the adopted answer. This command reads and never writes.
2. Collect the open questions that are being recommended in one vault.
   For example, take each `ranked[].ref` from the
   [gap ranking](../gap-priority/README.md#use-it-between-tasks). Use
   the full path and 12-digit line ID of the adopted answer from detailed
   `read`. On the same stable, synced local root use the caller's `--as`
   and repeat `--for` in chain order for acting parents. On a root with
   the demo notes, run

```sh
python3 -IB examples/question-dependencies/recheck.py --binary "$EXOGRAPH" \
  --root "$ROOT" --as person:reader \
  --adopted 'org:checks.md#^46aa4438a3c3' \
  --question 'org:checks.md#^fe86888de708' --question 'org:checks.md#^f7ed4c26072d'
```

3. Read `adopted.state` first. Only `current` means the line is today's
   answer and counts. `replaced` names the line that holds now under
   `current`. `disputed` lists the objections. `outdated` means a
   decision older than an answer it depends on. `invalidated` means its
   own question has lost its point. `awaiting` means that question still
   waits on a premise of its own. The questions are always judged from
   the records as they stand today.
4. Read each entry of `questions`. It lists the adopted question, every
   question that depends on it, nearest first, and the questions you
   asked about. `was` is the status the same records would give with the
   adopted question still open. Open each reference under `reasons` with
   detailed `read`. Every other question that a reason can cite is judged
   the same way under `premises`, so each finding can be checked there.
   A question you asked about that is only such a premise is in both
   lists. It is `independent` of the adoption and has its own status
   under `premises`.

   | `status` | Meaning | `reasons` |
   | --- | --- | --- |
   | `answerable` | Every dependency is met and no answer of its own counts yet | Each dependency and the answer that meets it |
   | `invalidated` | A dependency found the opposite answer | One shortest chain, ending at that answer |
   | `awaiting` | Something it needs is still unsettled | Each dependency that is not met |
   | `independent` | No dependency leads here from the adopted question | None |
   | `answered` | Its own answer counts | Each dependency and the answer that meets it |

5. Take the entries to the people who own the work. Whether to start,
   hold or stop an investigation is theirs to decide. Run again after an
   answer, objection or dependency changes. For a measurable `answerable`
   question, [review one test](../gap-priority/README.md#review-a-blocking-inspection).
   To trace a finished result into policies, use the
   [impact reader](../result-impact/).

Each step under `reasons` names the dependency, its premise, the answer
it `needs` and what was `found`. It carries the premise's latest `answer`
line with its `day`, any `disputes` of that answer and any objection to
the dependency under `contested`. An entry also lists every disputed
dependency of its own under `contested`, whatever its status.

`objections` at the top lists every objection the read met, with the
lines it points at under `against` and any lines that replaced it under
`replaced_by`. An objection to another objection is there too. It
settles nothing and changes no status.

A recorded answer counts only while every dependency of its question is
met by answers that count. `found` is then `yes` or `no`. Otherwise it
says why not. `open` has no answer. `awaiting` has one that waits on a
premise of its own. `disputed`, `outdated` and `invalidated` are as
above. A waiting or invalidated question keeps its recorded `state`,
`answer` and `day` in the entry.

`needs` says what could settle an answerable question. `measurement` is
for a question with the literal prefix `measurable: `. `decision` is for
every other question. A permission or a judgment needs a current decision
by a person, whatever was measured. `dispute review` means its own answer
has an objection.

A recorded yes or no on an unmarked question is a current decision
only if it is dated no earlier than the latest answer to each question
it depends on. Otherwise it does not count. The entry keeps `state`,
`answer` and `day` and shows each newer answer as a step under
`outdated_by`. Once its dependencies are met it is `answerable` and
needs a decision again. Whatever rests on it waits and finds it
`outdated`. An objection changes no date, so doubting the newer answer
brings no old decision back. A measurement is never out of date.

## Local note convention

Questions and answers follow the
[gap ranking's convention](../gap-priority/README.md#local-note-convention-and-limits).
Use dated, `#stated` observations with ordinary [line pointers](../../docs/CONTRACT.md#44-line-ids-and-pointers).
A dependency is a line of its own, in any note of the same vault.

```md
- [question] measurable: Does the deck hold the test load? #stated (unsourced - owner fiat, bridge log) (2026-04-01)
- [supersedes] yes [[Checks#^1bd1041bc784]] #stated (unsourced - owner fiat, bridge log) (2026-04-02)
- [dependency] [[Checks#^fe86888de708]] needs yes [[Checks#^1bd1041bc784]] #stated (unsourced - owner fiat, bridge log) (2026-04-01)
- [contradiction] Riders may walk their bikes whatever the test says [[Depends#^d87db0a9302d]] #stated (unsourced - owner fiat, bridge log) (2026-04-01)
```

- A `[dependency]` says exactly `[[dependent]] needs yes [[premise]]` or
  `needs no`. Both pointers name `[question]` lines. The dependent is
  worth asking only while the premise has that answer.
- A `[contradiction]` that points at a dependency keeps it in doubt.
  A disputed dependency can hold a question back. It can never
  invalidate one. The objection is cited under `contested`.
- To withdraw a dependency, add a `[supersedes]` line that points at it
  and begins `Withdrawn:` ahead of every pointer on the line, as in the
  [decision watch](../decision-watch/README.md). The report lists it
  under `retired`, with any earlier objections to it, and no longer
  follows it.
- Each such line withdraws the line it points at. So a withdrawn
  withdrawal puts the dependency back in force, and the report lists it
  under `restored`. Any other replacement of a dependency or of a
  withdrawal needs review first and gives exit 1. To change a
  dependency, withdraw it and write a new line.
- An objection to any line of that chain keeps the dependency in doubt,
  whatever the chain says. It is then cited beside every earlier
  objection.
- A `[contradiction]` on a question or on any answer in its chain makes
  its state `disputed`, even if the objection was later withdrawn. Its
  dependents wait, answered or not. Neither side wins here.
- A question's chain holds only `yes` and `no` lines. An answer cannot
  be withdrawn to leave the question open. Answer it again or object
  to it.
- An objection never moves another question forward. It can hold one
  back or keep one from being invalidated. By putting a withdrawn
  dependency back it can also leave a decision out of date.

## Limits

- Exit 0 means the whole walk was read twice with the same result.
  `independent` is then a finding about the dependencies in that vault.
  Exit 1 prints only `coverage: incomplete` with null `adopted` and
  `questions`. That means missing data and never a negative result.
  A vault the caller cannot read, an absent line, a cut or changed
  answer, an unsupported record and an exhausted limit all look the
  same. Usage errors exit 2.
- All references share one vault, where pointers resolve. The report
  names only lines that this caller's `read` or `links` returned. Keep
  it within that audience. A dependency recorded in another vault is
  invisible.
- Dependencies are human assertions, and so is the `measurable: `
  marker. The command cannot tell a measured answer from a stated one,
  authenticate an author or find a dependency nobody wrote down.
  Ordinary mentions, pointers in the prose of a note, keywords and
  citations supply no dependency.
- A pointer that no longer resolves gives no relation, for example
  after its target's note was renamed. In the notes the walk has read, a
  dependency, objection or replacement that names a line of the walk by
  ID and did not reach it gives exit 1. So does one that names an
  identical line of another note. In a note the walk never read, such a
  line is not found at all. The report cannot show what it leaves out.
- Dates have day precision. A decision dated the same day as the answer
  it rests on counts as current. A future answer or withdrawal waits
  until its date.
- In a cycle each member is judged once. The members count together
  once every one has a current, undisputed answer that the others need.
  Decisions that need each other must therefore carry the same date.
  Until then the members wait on each other, whatever is recorded. To
  end such a wait, record the answers they need or withdraw one of the
  dependencies. A member is still invalidated when an undisputed
  dependency finds the opposite answer, and the others then follow.
- Sourced or anchored lines, `@effective` periods, aliases, links to
  whole notes, repeated lines, branching replacements, unresolved
  pointers, future-dated questions, dependencies or objections and a
  dependency that names anything but two questions need review first.
  Each gives exit 1. This holds for every question, answer, dependency,
  replacement and objection the walk reads. Two ends that disagree
  about a dependency also give exit 1.
- Two kinds of line are named and not read in full. A question at the
  far end of a dependency that is not judged here is checked as a
  stated, current `[question]` line and not followed further. Another
  line that an objection also points at is listed and not read.
- The command uses one-shot `status`, detailed `read` and `links` calls
  through the [decision watch helpers](../decision-watch/watch.py) under
  one asserted local identity. Use a trusted machine. Separate calls
  have no atomic snapshot. The principal, caller chain and readable
  vaults must be the same at the start and end of both passes. Each
  pass allows `--limit` distinct lines (1–256, default 128) for
  questions, answers, dependencies, objections, their replacements and
  the lines an objection points at. It also allows 1,024 returned
  relations, eight pages of 100 relations per line and 2,000 lines per
  note. Each call has a ten-second timeout.
- Nothing is scheduled, commissioned, cancelled, approved or written.
  A status is a proposal for review and never permission.
