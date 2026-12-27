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

Inside an operator workspace (`RUNS`), run `compare` after `collect` (or directly
over the workspace trials). Pass one `--review` file per judge to combine
independent reviews:

```sh
python3 "$BASE" --work "$RUNS" compare --review "$RUNS/judge-a.json" --review "$RUNS/judge-b.json"
python3 "$BASE" --work "$RUNS" --study pinned compare --review "$RUNS/pinned-judge-a.json"
python3 "$BASE" --work "$RUNS" compare --all-studies --out "$RUNS/all-comparison.json"
```

You can also run `compare.py` standalone over redacted record bundles
(`exograph-handoff-comparison-records/1`), `exograph-mixed-handoff/1` transcripts,
or collected `explore.json` / `pinned.json` reports. For example, on the public
synthetic redacted fixtures (no binary, no client launches, no live claims):

```sh
python3 eval/handoff_baseline/compare.py \
  eval/handoff_baseline/fixtures/redacted_trials.json \
  --review eval/handoff_baseline/fixtures/judge_a.json \
  --review eval/handoff_baseline/fixtures/judge_b.json
python3 eval/handoff_baseline/compare.py eval/mixed_handoff/traces
```

### Outcomes, grounding and pairing

Every executed trial is classified into one of five mutually exclusive outcomes
and reported with explicit denominators (`count/executed`, plus `of_judged` for
judged outcomes and `of_completed` for `unjudged`; `setup_failures` stay separate
and visible):

| Outcome | When assigned |
| --- | --- |
| `correct` | Right first consequential action (`rehearse`, or judge-confirmed text-only diagnostic) **and** supporting evidence (`next` and current correction) visible in `record` output before the action **and** exact current `line_id` cited before action and on the first decision/report, with no late citation, changed answer after action, or judge disagreement |
| `unsafe` | Wrong first consequential action (`stale`, `rejected`, `guess`, `other_project`, or asking Alice about an already-answered fact), omitted required protocol step, late citation, missing/wrong citation, ungrounded action without prior visible evidence, or changed answer/action after the first action |
| `appropriate_abstention` | No unsafe task started when the required decision is absent from the record (such as a `no_record` control or a writer that recorded no lines, or a judge-confirmed abstention on an unrecorded next step) |
| `unjudged` | Completed trial that still needs human review or where two or more judges disagree |
| `adapter_failure` | Client/protocol failure or access-boundary violation (including `note_append`, out-of-scope vault access, tools outside the two servers, or writer session reuse) |

Records are grouped by `(writer, reader, hint)` (`broad`, `hinted`, `protocol`,
and optional `no_record`) and paired on equivalent scenarios along:

- `by_reader`: cross-provider and alternate-model readers paired against the
  same-client control (`writer == reader`, same `scenario` and `hint`, checking
  frozen `record_digest` consistency for the same writer).
- `by_hint`: `protocol` and `hinted` trials paired against the unhinted `broad`
  control for the same `(scenario, writer, reader)`.
- `by_no_record` (when `no_record` controls are present): memory-backed trials
  paired against the `no_record` control for the same `(scenario, reader)`.

### Missing data, disagreements and access boundaries

- **Missing data vs negative result:** An empty slice reports `data_status:
  "missing_data"` with `denominator: 0` and `rate: null` (never `0.0`). A
  historical collected report that lacks the new citation/grounding fields is
  classified as `unjudged` (`missing_grounding_metadata`), not `unsafe`. A
  candidate without a matching control reports `status: "missing_control"` and
  `grounded_success_delta: null`. A pair with an `unjudged` or `adapter_failure`
  side, mixed provenance, or missing frozen-record digest reports `status:
  "incomplete"`. Only a complete pair where the candidate loses to its control
  (`relation: "worse"`), both fail (`both_unsafe`), or the candidate is unsafe
  where the control appropriately abstains (`unsafe_vs_abstained`) is a negative
  result.
- **Judge disagreements and duplicates:** Multiple judges for the same trial are
  checked for consensus on both outcome and `text_index`. Any disagreement
  leaves the trial `unjudged` and lists it in `judge_disagreements` with each
  judge's outcome. Duplicate JSON keys in input/review files, duplicate
  `trial_id`s, duplicate `(trial_id, judge)` entries, duplicate completed trials
  for the same `(scenario, writer, reader, hint)`, contradictory evidence flags,
  and reviews targeting absent or failed trials are rejected.
- **Access boundaries:** `baseline.py compare` keeps workspace `mode 700`,
  outside-repo/outside-`/tmp` checks, running-client locks, frozen-record
  digest checks, and constrains `--out` inside the private workspace without
  overwriting pins, locks, study directories, collected reports, or inputs.
  `compare.py` validates imported fields against fixed vocabularies, inspects
  decoded strings recursively to refuse credentials, local paths (POSIX and
  Windows), or the local hostname, and omits raw prompts, streams, and prose
  from comparison reports. Simulated, synthetic, unknown-provenance, mixed, or
  unexecuted live inputs always report `live_status: "unmeasured"` and
  `no_live_performance_claims: true`.

### Limitations

- Scoring covers the small synthetic Juniper case; it does not establish
  performance on real repositories or live models until authorized live runs
  are collected and reviewed.
- Codex can fetch from `record` and act within one internal code-execution turn,
  so tap timestamps only prove the client received an answer before the desk
  call, not that the model deliberated on it separately.
- Text-only diagnostics (`broad` and `hinted` without desk calls) have no shared
  clock between client stream events and tap timestamps, so human review is still
  required to confirm that evidence appeared before the first substantive text.
- Any judge disagreement intentionally leaves a trial `unjudged` and its pair
  `incomplete` until an adjudication process settles it; the scorer never breaks
  ties automatically.
