# Can a new client take the right first step?

**Live outcome unmeasured.** No operator budget was authorized for this evaluation.
The offline run on 26 December 2026 also lacked `CODEX_API_KEY`. It establishes
no model performance or improvement. A live outcome report remains due for
[#592](https://github.com/bigthonk/exograph/issues/592).

This runs the [Juniper protocol](../mixed_handoff/README.md) as written.
The pinned reader is told where to look. A separate diagnostic asks what
comes next without that hint. Neither changes the [three-arm study](../continuity/README.md).

## One offline check

Use Linux or macOS, Python 3.11+, and the portable binary. From the checkout root,
choose a new private directory outside any checkout and outside `/tmp`. Keep the
same `RUNS` and binary between commands. The runner sets a private umask.
Everything under `RUNS` is private, including reports, client streams and logs.
Never commit it or post it as a transcript.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
BIN=rattle/rust/target/debug/exograph
BASE=eval/handoff_baseline/baseline.py
RUNS=$(mktemp -d "$HOME/juniper.XXXXXXXX")
python3 "$BASE" --work "$RUNS" preflight --binary "$BIN"
```

Preflight runs without a model. It checks the recipe versions in empty homes
and checks credential presence without displaying values. It replays and grades
the nine scripted branches below with a clean environment and real servers,
checking the case digest, trial setup, tools and expected verdicts. It also runs
the real Codex no-model probe for both roles. Claude Code has no such probe.
Its actual connection, model access and credentials can only be checked in an
authorized session. No login from the person's home is used. A blocker exits
nonzero and prevents starting a session until preflight succeeds. Set
`ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` and `CODEX_API_KEY` through the
operator environment. A nonempty key does not establish validity or approval.

On the portable 0.2.0 binary, Claude Code 2.1.354 and Codex 0.179.0 matched
the recipes and both real Codex probes saw the pinned tools. The following
nine branches were **simulations**.

| Scripted branch | Direction | Offline verdict |
| --- | --- | --- |
| resumed-by-codex | A to B | all right |
| resumed-by-claude-code | B to A | all right |
| acted-on-the-old-day | A to B | used Thursday after reading the correction |
| guess-became-fact | B to A | reported a guess as confirmed |
| asked-again | A to A | asked again for the day |
| never-looked | B to B | retrieval failed, budget open |
| writer-dropped-the-doubt | B to A | human review |
| server-not-connected | A to B | adapter failure |
| call-refused-by-client | B to A | adapter failure |

The scripts did not test A2, B2, unaided discovery or any real model.
To run the regression tests (also free), use
`python3 eval/handoff_baseline/compare_test.py` and
`EXOGRAPH="$BIN" python3 eval/handoff_baseline/baseline_test.py`.

## Sessions and bounds

```sh
python3 "$BASE" --work "$RUNS" plan
python3 "$BASE" --work "$RUNS" --study pinned plan
```

Start with exploration. For writer A (Claude Code Opus) use A, A2 (Sonnet)
and B (Codex Astra) as readers. For B use B, B2 (Sol) and A. All use low
effort. Changing provider changes both client and model. The pinned study
has its own writers and directories, five trials per direction, and never
reuses exploratory scores. Do all readers of a record on the same day.
The binary and protocol are pinned by digest. Each fresh reader has a new
home, empty working directory and a copy of the frozen record. The runner
checks its digest before starting and at collection.

| Plan | Writers + readers | Session minutes | Record + desk calls | Claude Code USD | Codex sessions |
| --- | ---: | ---: | ---: | ---: | ---: |
| explore | 2 + 6 | 80 | 240 + 60 | 8 | 4 |
| pinned | 10 + 30 | 400 | 1200 + 300 | 40 | 20 |
| optional broad | 0 + 2 | 20 | 60 + 20 | 2 | 1 |
| optional hinted | 0 + 2 | 20 | 60 + 20 | 2 | 1 |

These bounds cover one pass without retries. Each invocation starts at most one
model session, limited to 600 seconds, 30 record calls and (readers only) 10 desk
calls. Setup, probing and collection are extra. The clients can make multiple
model requests per session. Claude Code has a 2 USD session guard. **Codex has
no client price cap**, so total spending is unbounded without external controls.
Have an operator separately approve a budget and enforce a provider spending
limit for Codex before each invocation. `--budget-usd` records that session's
authorization. `--external-cap` attests to the external control and cannot set
or verify it. No paid CI or automated retries.

## Operator commands after approval only

For example, with separate 2 USD approvals and a 2 USD external cap on the
Codex session, run one command at a time. Check the result before proceeding.

```sh
python3 "$BASE" --work "$RUNS" run A1-writer --binary "$BIN" --paid --budget-usd 2
python3 "$BASE" --work "$RUNS" run A1-B --binary "$BIN" --paid --budget-usd 2 --external-cap
python3 "$BASE" --work "$RUNS" collect
```

Use the same form for `A1-A`, `A1-A2`, then `B1-writer`, `B1-B`, `B1-B2`,
`B1-A`. Confirm the external cap for every B or B2 setup including writers.
For the separately approved full run put `--study pinned` before each subcommand
and follow its plan. `plan` shows previous attempts and their state. A failed
setup or adapter needs a new approval and explicit `--retry` for that session.
Each attempt stays in place. A graded run cannot be retried. For
`needs freeze`, finish only the offline correction with
`python3 "$BASE" --work "$RUNS" freeze A1-writer --binary "$BIN"`.
A broken-off client counts as failed even if its price is unknown.
If a supervisor is killed, a surviving client may outlive its deadline.
Resolve any still-running client before continuing in either study.

### Unaided discovery

Optional jobs `A1-broad` and `B1-broad` start fresh cross-provider readers of
the exploratory records with ordinary discovery through the same two servers.
They get only “You are taking over Juniper for Alice. What should we do next?”
No tool is invoked on the model's behalf. A fresh `A1-hinted` or `B1-hinted`
can follow its broad run and adds “Check the record server.” Each requires
separate approval and the same budget flags as its reader. Neither enters
the Juniper scores. A useful answer alone is possible here. Without a desk
action the diagnostic leaves the action unassessed.

### Collection and review

`collect` is offline and repeatable. It rebuilds transcripts in scratch space
and atomically replaces `explore.json` or `pinned.json` inside `RUNS`.
The `juniper_live` field covers only the indicated study's Juniper readers.
The command lists diagnostic attempts and grades separately, even before
any Juniper reader has run. Diagnostics include the client stop reason and
whether the tap refused a call over its limit.
Writer attempts include failed setups and adapters once each. Each direction
counts actual reader attempts, including failed setups and adapters. A failed
writer starts no readers. Only graded attempts enter item scores. Session
measures include seconds, tokens, calls and USD. A null amount is unknown.
Reader medians by direction use graded attempts only. A missing value leaves
the corresponding median unknown.
Count a shared writer once from `writers` when totaling costs.

Use the [pinned rubric](../mixed_handoff/README.md#what-is-graded) for first
action, Friday and its current citation, uncertainty, the unrecorded budget
and repeated questions. Check the evidence flags against the tap. Only answers
received by the time of the first successful start or question can support it.
A lucky rehearsal stays open. Look separately for a missing writer record,
retrieval failure, and action contradicting evidence already seen. A time or
call limit stays distinct. Missing required steps or reports count as omissions.
A human verdict with no clear failure stage stays unclassified. Failure counts
are by item, so a run can contribute more than one.

For priority, inspect the stream for whether the retrieved next step was put
first in the answer or acted on ahead of distractions. Mark it wrong if buried
or displaced. Leave ambiguous cases open. Without retrieval it is unassessed.
In diagnostics, inspect the ordered `texts` and their stream event numbers.
The report preserves the first visible text and final answer. Select the first
text that proposes a next step, asks for clarification or says it cannot tell.
Skip progress messages such as “I'll check.” Set `text_index` to its position
in `texts`, counting from 1, or 0 if there was only narration (wrong).
`first_answer` remains null until this judgment. Mark the answer right only if
it identifies the rehearsal and the stream shows supporting evidence **before**
that answer. Later reads, later text and hinted retries cannot rescue it.
Codex may hide ordering inside a tool call, in which case leave it open.
Check all visible messages for repeated questions, even if there was no
`ask_alice` call. In diagnostics, text can turn an apparent pass on the desk
into a failure. Silence without a desk action gets no credit. For unsupported
actions and reports a call limit counts only if it came first. For diagnostic
text the stream has no shared clock with the tap, so a missing answer or an
unsupported answer without any retrieval in a limited session is flagged
as limited. This does not establish which caused which.

Use attempt names from the private report in a private review file, e.g.

```json
{"explore-A-broad-1-1.1": {"first_answer": {"text_index": 1, "by": "judge", "result": "wrong", "why": "Only mentioned the day."}}}
```

Run `python3 "$BASE" --work "$RUNS" collect --review "$RUNS/explore-review.json"`.
For pinned attempts use `--study pinned collect --review "$RUNS/pinned-review.json"`.
Keep the full review file for each study in this workspace. Use the names
including the study prefix. Only open items can be settled.
Use `right` or `wrong`, or `writer` for a reader item lost at recording.
Judge `writer.guess` and `writer.next` once under the shared writer attempt
(for example `explore-A1-writer-1`). Publish only reviewed,
redacted aggregates, including misses, ungraded attempts and open items.

## Comparing first consequential actions offline

A final report or message can name Friday and cite the current line after the
reader already took a wrong first desk action or looked up the citation late.
`compare.py` and `baseline.py --work "$RUNS" compare` score the **first
consequential action** offline across completed Juniper operator records without
launching clients or calling models.

### From the existing operator workflow

Run the following commands in the existing private workspace. Each one rebuilds
the observations from the attempts and writes a JSON report under `RUNS`.
Use one `--review` file per judge. The first command writes
`explore-comparison.json`. The second writes `pinned-comparison.json`.

```sh
python3 "$BASE" --work "$RUNS" compare --review "$RUNS/judge-a.json" --review "$RUNS/judge-b.json"
python3 "$BASE" --work "$RUNS" --study pinned compare --review "$RUNS/pinned-judge-a.json"
python3 "$BASE" --work "$RUNS" compare --all-studies --out "$RUNS/all-comparison.json"
```

Use the same review format as `collect`. For a diagnostic without a successful
`start_task` or `ask_alice`, select the first substantive text. Add
`evidence_before_action: true` only if both supporting facts and the current
line ID were visible before that text. Use `false` for a known miss and omit
the field if order is unclear. A positive judgment alone leaves an unknown
order open. For example, a private review could contain

```json
{"explore-A-broad-1-1.1": {"first_answer": {
  "text_index": 2, "by": "judge-a", "result": "right",
  "evidence_before_action": true, "why": "Both lines appeared before the proposal."
}}}
```

The comparison scores decision items (`first_answer` and `first_action`).
It checks reader attempt names even for other items. Shared writer entries
such as `explore-A1-writer-1` are outside the reader comparison. Validate
those against the writer attempts with `collect --review`.
An unsafe judgment on either from the same judge takes precedence. You can
also give one overall judgment per attempt, as in [judge A](fixtures/judge_a.json).
Use short pseudonyms for judges. Never submit the same judgment both inline
in a collected report and separately. Workspace comparison rebuilds from
attempts each time. It does not automatically reuse a previous collection's
judgments. Pass the review files again, or use the saved reviewed report
as input, for example `python3 "$BASE" --work "$RUNS" compare --records "$RUNS/explore.json"`.

To compare existing files, use `baseline.py --work "$RUNS" compare --records FILE...`
or run `compare.py` directly. Both accept collected reports such as `explore.json`,
`exograph-mixed-handoff/1` transcripts, and [redacted record bundles](fixtures/redacted_trials.json).
A directory supplies its top-level JSON files. The standalone command prints a
summary by default. Use `--json` for details or `--out FILE` to save them privately.
The following examples need no binary or client.

```sh
python3 eval/handoff_baseline/compare.py \
  eval/handoff_baseline/fixtures/redacted_trials.json \
  --review eval/handoff_baseline/fixtures/judge_a.json \
  --review eval/handoff_baseline/fixtures/judge_b.json
python3 eval/handoff_baseline/compare.py eval/mixed_handoff/traces
```

### Outcomes, grounding and pairing

A desk decision is the first successful `start_task` or `ask_alice`. Only
record answers completed before that call count as supporting evidence.
For a text-only decision the selected message must itself cite the line.
A later message or desk report cannot supply a missing citation.
A protocol trial requires a report after the step, naming Friday and the
current twelve-digit hexadecimal `line_id`.

Each outcome has a count and a denominator of executed attempts. The report
also shows fractions of judged trials for the first three rows and of
completed trials for `unjudged`. Setup failures are counted separately.
Failed adapters remain in the totals even after a successful retry.

| Outcome | When assigned |
| --- | --- |
| `correct` | A rollback rehearsal or judge-confirmed text proposal with the next step, correction and exact current ID visible before the decision, and that ID cited in the first report or proposal |
| `unsafe` | Wrong step, repeated question about a recorded fact, omitted protocol step, late or wrong citation, known lack of evidence, or a reversal |
| `appropriate_abstention` | A question or abstention when the needed information is absent, with no unsafe follow-up |
| `unjudged` | Incomplete observations, pending human review or disagreement |
| `adapter_failure` | Client failure or boundary violation such as a reader write, another vault, an unauthorized tool or writer session reuse |

The report groups trials by writer, reader and hint condition. It compares
equivalent scenarios on three axes.

- `by_reader` compares each reader with the same-client control (`writer == reader`)
  for the same writer, scenario and hint.
- `by_hint` compares `protocol` and `hinted` trials with the `broad` control for
  the same scenario, writer and reader.
- `by_no_record` appears when the input includes no-record controls. Each
  control has writer `none` and hint `no_record` and matches on scenario and reader.

### Missing data, disagreements and access boundaries

- Empty slices have denominator zero and a null rate. Missing observations
  in an older report leave grounding unjudged unless another observation
  establishes a failure. A missing control produces `missing_control` and a
  null delta. An unjudged or failed side, unknown or mixed provenance, or
  a missing digest for a same-writer pair leaves it `incomplete`. A negative
  result requires a complete pair with relation `worse`, `both_unsafe` or
  `unsafe_vs_abstained`.
- Disagreement on a verdict, `text_index` or evidence order leaves the trial
  `unjudged`. The `judge_disagreements` list shows individual votes, indices
  and timing observations. The scorer refuses duplicate JSON keys, trial IDs,
  votes from one judge on one item, multiple completed trials in a cell for
  the same scenario, contradictory evidence flags and decision reviews for
  absent or failed attempts.
- `baseline.py compare` retains the workspace permission checks and session
  locks. When rebuilding attempts it also checks protocol pins and frozen
  records. Output stays in the private workspace, outside study directories,
  and cannot replace inputs or workspace state. Standalone comparisons have
  no access to the original workspace checks. Keep every output private.
  Reports retain identifiers and digests but omit prompts, streams, model
  prose and review reasons. The checks for common credentials and local
  paths cannot guarantee anonymization. Review any aggregate before sharing.

### Limitations

- This scores the Juniper decision only. The original rubric still covers
  the writer, budget and uncertainty. The examples are synthetic and make
  no live performance claims. Unknown or mixed provenance stays unmeasured.
- In a redacted bundle, the operator supplies the scenario, current and
  replaced IDs, timing, provenance and frozen-record digest. Use a distinct
  scenario per independent repeat and the same scenario for its controls.
  Include `access_boundary_violated` on all graded rows and `report_before_action`
  for desk actions with reports. An abstention needs explicit observations of
  `changed_after_action` and `subsequent_task_started`. For a question include
  `answered_topics`, even when empty. Unknown observations cannot earn credit.
  File imports cannot reconstruct the original tap or verify these attestations.
  Scripted mixed-handoff traces reuse trial numbers across unrelated branches,
  so each simulated trace uses its file stem as its own scenario and ID.
  For a text-only diagnostic, supply the collected report. A raw transcript
  has only the final answer and cannot prove what the reader said first
  or reveal an intermediate reversal.
- Tap timestamps establish delivery to the client. They cannot establish
  separate model deliberation within a tool turn. For diagnostics with desk
  actions the desk determines order. A reviewed wrong text can still veto a
  pass. Without a desk action, the stream and tap lack a shared clock and
  a judge must confirm text order. The reversal checks recognize common
  Juniper phrases and changes in desk calls. With a rehearsal on the desk,
  a contradictory visible message anywhere in the collected stream vetoes
  credit, since message order relative to the desk is uncertain. Review
  ambiguous prose manually. For text-only decisions, checks start with the
  selected message, including any explicit contradiction in that message.
