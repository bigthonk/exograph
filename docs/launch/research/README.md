# First-user study

On day 30, decide whether to spend another month on a managed pilot, improve the
local experience, or pause. This kit contains **fictional data only**. Rehearse
offline. Do no outreach, collect no contacts, publish no results and start no
service, accounts, paid runs or charges.

## Rehearse from the repository root

Use Python 3.9+, Git and the pinned Rust toolchain on Linux or macOS with
dependencies already cached. Build the portable rewrite in its own directory.

```sh
cargo build --offline --locked --manifest-path rattle/rust/Cargo.toml -p exograph --target-dir target/study
export EXOGRAPH_BIN="$PWD/target/study/debug/exograph"
python3 docs/launch/research/test_study.py
python3 docs/launch/research/dry_run.py
```

Expect three passing tests. The CLI test creates a disposable home, checks setup
and replays the [launch fixture](../../../demo/memory/replay-v1.json) in seconds.
It checks the return task's answer key. Only a future study could measure a
person coming back a week later.

```text
Fictional only
segment n setup handoff source repeats commitments
local 5 4 4 3 2 0
hosted 5 4 5 4 3 2
all 10 8 9 7 5 2
Day 30 (local $200, hosted $400): local
```

In [the ten invented rows](dry_run.py), one hosted prospect praised the source
and hesitated over price. Another said yes but missed the return. Neither counts
toward the three commitments. At $50/hour, four hours locally cost $200. Six
hours plus $100 of infrastructure would cost $400 for hosting. Both fit the cap,
but only local work meets the evidence threshold.

Rehearse the paper step too. The first obstacles were setup in rows 2 and 9,
source inspection in rows 4 and 10, and handoff in row 5. Setup wins
the tie by session order. Both setup obstacles were flag usage. The retained
[summary](summary.md) would read **cohort complete, repeat threshold met,
commitment threshold missed, both options affordable, local**. Choose a test of
clearer setup flags. Keep the costs and decision. Discard the detailed tally.

## Run guide for a future approved study

1. On day 1 freeze the [decision rule](#day-30) and build revision. During days
   1–14 take the first five consenting prospects in each segment who handed work
   between coding sessions in the past month and haven't used Exograph. Ask
   “For your next project, who could operate the memory?” Count those who would
   run it themselves or within their team as **local** and those who would
   consider a provider first as **hosted**. If both, ask which they'd try first.
   Leave undecided prospects out. Keep the segment fixed before discussing price.
2. Follow the [script](session.md) twice per person, seven days apart. Use a
   fresh, offline, disposable environment each time with a blank home, Git,
   shell tools and the built binary on the path as `exograph`. Disable shell
   history and recording. Show only the prompts, never the answer key. Destroy
   the environment after each session.
3. Follow the [consent and deletion steps](session.md#consent-and-deletion).
   Keep a private paper tally and a blank [summary](summary.md) copied outside
   the checkout. Keep all study information off GitHub. Never enter real rows in
   these scripts. Keep missed sessions in the denominator. Leave withdrawn
   slots empty and do not replace participants after enrollment. Even one
   withdrawal means pausing at day 30 because the cohort is incomplete.
4. On day 30 tally by segment on scratch paper, apply the rule below and
   record the thresholds, costs and choice in the summary. Ten prospects can guide
   the next experiment. They cannot establish market demand.

## Day 30

These are proposed spending limits and thresholds for this study. For each
option estimate the **full next 30 days** of engineering, support and operations
hours × a rate fixed on day 1, plus infrastructure and other cash costs in USD.
Include shared work in each alternative. Treat unknown costs as over budget.
Credit no hypothetical sales.

- **Repeat** requires independent passes on the corrected handoff and source
  inspection, then an observed independent pass at the week visit. Count each
  person once. Setup friction is reported separately. This measures prompted
  repeat use. Track any reported spontaneous use separately.
- **Commitment** requires a hosted repeat user who accepted the specific $20/month
  pilot step in the script. Count a qualified yes once. Praise, general interest,
  a missing answer or an unobserved return earns no credit.

Apply the first matching row. The $400 cap limits downside, five repeats require
half the cohort to use the tool twice, and three commitments require a majority
of the hosted group to take a concrete step.

| Evidence and cost | Investment for the next month |
| --- | --- |
| Fewer than five retained study rows in either segment, or fewer than five repeats overall | Pause new investment and document the gap |
| At least three commitments and hosted cost ≤ $400 | Plan a bounded managed pilot, subject to separate approval |
| Local cost ≤ $400 | Fund one local improvement and retest |
| Otherwise | Pause new investment and revisit the cost estimate before another study |

For local work, choose the task most often marked as the first obstacle.
Break ties in session order. Target the most common observed cause there.
If causes tie or are unclear, reproduce the difficulty before choosing a fix.
If nobody struggled, use the local budget for a harder unassisted retest.
