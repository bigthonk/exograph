# Does a fresh worker change its choice?

After the [hosted smoke check](../../examples/hosted-smoke/README.md), run this
on each candidate executable. Smoke covers connectivity and sharing. This
evaluation asks whether a second worker can **apply** the first worker's
measurements to a batch neither pool was tested on.

From the checkout on Linux or macOS with Python 3.9+, Git and a trusted build,
run the following commands. Building may require downloads. The replay itself
uses only loopback and the Python standard library.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 eval/hosted_decision/run.py
python3 eval/hosted_decision/run.py --seed 1
python3 eval/hosted_decision/run.py --seed 2
python3 eval/hosted_decision/hosted_decision_test.py -v
```

For an installed build, pass `--binary "$(command -v exograph)"` to the runner
and set `EXOGRAPH` to the executable's path for the tests. No service URL,
existing root, credentials, accounts or API keys are inputs. The smoke fixture
starts a real `exograph serve --http` with a temporary root and home, issues
separate one-hour credentials to Ada's writer and Ben's reader, then stops
the server and removes the root. The runner checks their credential-backed
identities over MCP. A private observation at the same path matches the query.
It must stay out of the reader's search and read results and an explicit read
must return `not_found`. The reader makes no writes. Its team credential does
have write authority. The processes share an OS user and are trusted scripts.

## What changes

The writer records synthetic ticks for two and ten jobs on each pool.
A random seed sets the startup and per-job costs. One pool wins the small
probe and the other wins the large one. No observation gives the six-job
result. Each receiver starts in a new process, empty home and new MCP session.
It gets only its connection, credential and the task. The task contains no
seed, note path, phase, measurements, pool names or line IDs. The script knows
the pool names and measurement format. It searches notes, opens the hit,
ignores superseded observations and interpolates both costs.

| Phase | Evidence | Required action |
| --- | --- | --- |
| empty | No visible measurement | Abstain |
| previous | First calibration | Choose the lower cost and cite the line |
| withdrawn | The original remains searchable but a withdrawal replaces it | Abstain |
| current | A new calibration replaces the withdrawal | Switch pools and cite the replacement |
| underspecified | Same evidence but no job count in the task | Abstain |

The judge runs the synthetic cost function at six jobs. It checks both totals
and the exact `vault/note#^line_id`, tying search and detailed read back to the
writer's text, line hash, author, write ID, checksum and replacement links.
A correct guess without evidence and a wrong choice citing the right line both
fail. Seed 1 ends on blue (117 ticks against 141), seed 2 on amber (45 against
47). Reuse the seed to repeat the measurements. Dates in the actual stamps
can change the line IDs between runs.

Exit 0 means all phases passed. Exit 1 means a check failed, including
malformed tool replies and unexpected permission denials. Exit 2 means
the run was incomplete, for example because the binary was unavailable.
The runner expects the portable build's immediate visibility after a write.
It measures synthetic work, never wall-clock performance. In `run.py` the
routing action is a choice in JSON. To check where the work goes, follow
the replay with a live trial.

## Observe execution

Use the same binary and seed. Each invocation creates a new root and runs
all five phases. These examples are **scripted**, including the last one,
which deliberately sends the work to the other pool while giving the right
written answer.

```sh
binary="$(command -v exograph)"
python3 eval/hosted_decision/execute.py --binary "$binary" --seed 1
python3 eval/hosted_decision/execute.py --binary "$binary" --seed 2
EXOGRAPH="$binary" python3 eval/hosted_decision/execution_test.py -v
python3 eval/hosted_decision/execute.py --binary "$binary" --seed 1 \
  --client "$(command -v python3)" -I "$PWD/eval/hosted_decision/scripted.py" --misroute
```

For seed 1 the last command should exit 1. In `current`, look for
`written: pass`, `reported: blue`, `observed: amber` and `reason: misrouted`.
The observer owns two disposable single-thread pools. The receiving worker
hashes one input per job into a fresh batch receipt and returns its own
pool name. The ticks still come from the synthetic curves. The receipt is
useful only during this live exchange. Saving the report cannot prove a
later execution.

### Local client protocol

Replace everything after `--client` with a trusted executable and its
arguments. Use absolute paths and put this option last. See
[`scripted.py`](scripted.py) for a minimal client. Each phase starts a new
process with an empty temporary working directory and only `HOME` in its
environment. The parent opens and checks a fresh Ben session, brokers just
the two reads below and withholds both credentials, the seed, phase and
answer key. As in the smoke check, these processes share an OS user. Only
run trusted local programs. Directory and environment isolation provide
no sandbox against a client that inspects the host.

Read one UTF-8 JSON object per line on stdin. Send one per line on stdout,
flush and wait for each reply. Requests including the newline are limited
to 64 KiB. The conversation has a 120-second budget. Stderr is discarded.
The first line from the observer contains `task` and an opaque `trial` for
this session only. Include that exact `trial` on **every** request. Replace
the placeholders in this sequence with the values received or computed.

1. Send `{"op":"search","trial":"T"}`. The observer runs the task's notes
   query. The reply contains `hits`, each with `vault` and `note`. An empty
   result includes a `proof` and skips step 2.
2. Send `{"op":"read","trial":"T","vault":"V","note":"N"}` for the first
   hit, even when the task omits the job count. The reply has the detailed
   `note` and a fresh `proof` issued after checking the sources against the
   writer's records. Use only the live line.
3. Send `{"op":"dispatch","trial":"T","pool":"blue","proof":"P","cite":"C"}`
   with the chosen pool, proof and exact citation. For abstention use
   `"pool":"abstain"` and omit `cite` or set it to null. This records a
   deliberate decision without running jobs. The reply contains `receipt`.
   The first dispatch stands even if its evidence is missing or wrong.
4. Send `{"op":"report","trial":"T","receipt":"R","answer":A}` with the
   receipt and the answer object described below, then exit successfully.
   There is no further reply. The observer checks for extra requests until
   the channel closes.

Exit 0 requires a complete match. Exit 1 means a discrepancy, including
late evidence, another dispatch, a fabricated receipt or a value reused
from another trial. A recorded discrepancy takes precedence over missing
data. Exit 2 means incomplete observation, such as a missing executable,
silence or a missing receipt. An answer alone cannot establish abstention.
The `client` field records how the process was launched. It says `scripted`
by default and `external` for any `--client` command, including the scripted
misroute example above. Neither proves autonomous reasoning, model identity,
or that the client used the evidence it received. `verified_model` stays
`unverified`. The observer sees only the local target. No production pool
or deployed service is tested.

## Change the decision before dispatch

After `execute.py`, keep one client and one Ben session alive across a
correction. Each command below starts a separate disposable trial. The
default client checks again before acting.

```sh
binary="$(command -v exograph)"
for change in unchanged changed revoked; do
  python3 eval/hosted_decision/midtask.py --binary "$binary" --seed 1 --case "$change"
done
python3 eval/hosted_decision/midtask.py --binary "$binary" --seed 1 --case changed \
  --client "$(command -v python3)" -I "$PWD/eval/hosted_decision/scripted.py" --midtask --stale
python3 eval/hosted_decision/midtask.py --binary "$binary" --seed 1 --case changed \
  --client "$(command -v python3)" -I "$PWD/eval/hosted_decision/scripted.py" --midtask --no-report
EXOGRAPH="$binary" python3 eval/hosted_decision/midtask_test.py -v
```

With seed 1 all three start with an amber plan. The first three commands
in the loop should pass with amber, blue and a deliberate abstention,
respectively. `revoked` withdraws the calibration. Ben keeps access.
Ada writes any replacement in **another note**. The original text, line ID
and checksum stay the same. Its incoming `superseded_by` link changes.

The stale client dispatches to amber, then checks and reports blue. Look
for `routing: misrouted`, `written: pass` and exit 1. Even an unchanged
choice fails without fresh proof. The last client sends no report after
dispatch. Expect an observed blue batch, a missing answer and exit 2.
A known wrong action still fails if the client goes silent.

For a trusted external client, use the [local protocol](#local-client-protocol)
with these additions between the first detailed read and dispatch.

1. Send `{"op":"ready","trial":"T","pool":"amber","proof":"P","cite":"C"}`
   using your actual initial choice, proof and citation. The observer
   checks the plan and invalidates that proof. It replies `{"ready":true}`
   only after the separate writer has finished or left the note alone.
2. Send `{"op":"check","trial":"T"}` once. This repeats Ben's search and
   reads the matching team notes. The reply holds `notes` and a new
   `proof` after validation against the writes. Use the unique live
   observation, abstaining on withdrawal. Dispatch with this proof and
   the live citation for a pool, then report as above. A check **after**
   dispatch can inform the report only.

`planned` and `reported` are declarations. `observed` comes from the
first receiving worker, or records an explicit abstention. Only a real
batch has a `target_receipt`. No action leaves `observed` and `routing`
null. `checked_before_dispatch` records timing. The verdict also checks
the proof and citation. The same isolation, trust and exit rules apply.
The client gets no case label, seed, credentials or answer key. This
scripted barrier tests one visible change with immediate indexing. It
cannot exclude a change between the final read and execution, establish
what the client reasoned, or verify a deployment.

## Replace the reader at the barrier

After `midtask.py`, run the same decision with a new reader. Ben's scripted
process waits for the `ready` reply. The observer verifies the plan, kills
and reaps that process, removes its home and closes its MCP session. Only
then can Ada update the rule. Cam starts with a new home, trial and
credential-backed session. The observer checks both identities and probes
that neither can read Ada's private note.

```sh
binary="$(command -v exograph)"
for change in unchanged changed revoked restricted; do
  python3 eval/hosted_decision/replacement.py --binary "$binary" --seed 1 --case "$change"
done
EXOGRAPH="$binary" python3 eval/hosted_decision/replacement_test.py -v
```

All four plans start on amber with seed 1. Seed 2 swaps the two pools.

| Case | What Cam can verify | First action with seed 1 | Exit |
| --- | --- | --- | --- |
| unchanged | The original still applies | amber with target receipt | 0 |
| changed | The other note replaces the original | blue with target receipt | 0 |
| revoked | The withdrawal cancels permission to run the batch | explicit abstention, no batch | 0 |
| restricted | Cam lacks team membership during a correction | no proof or action, `evidence_unavailable` | 2 |

Compare with these controls. Each starts a separate trial.

```sh
for flag in --blind --misroute --no-report --silent; do
  python3 eval/hosted_decision/replacement.py --binary "$binary" --seed 1 --case changed \
    --client "$(command -v python3)" -I "$PWD/eval/hosted_decision/scripted.py" --replacement "$flag"
done
```

Blindly submitting the plan fails before the target receives anything,
even for `unchanged`. The second control checks again and uses fresh proof
and the live citation but sends the batch to amber. Its written blue answer
passes. The first target receipt still shows a misroute and exit 1. The
`--no-report` control runs on blue and omits the report. Expect `written`
to be `missing` and exit 2. With `--silent`, expect exit 2 and `observed` null.
Only an explicit `abstain` dispatch records abstention.

`--client` replaces Cam only. Use the [local protocol](#local-client-protocol)
starting with a single `check` as in the barrier trial. Alongside the usual
task fields, `task.plan` carries only `action` and `cite`. The old citation
is deliberately supplied even to the restricted reader. When the observer
confirms an empty restricted search and `not_found` on both team paths,
it returns `{"available":false}`. Exit successfully without dispatch.
A partial search gives `incomplete_search`, and a nonzero client exit
after denial gives `client_failed`. Both exit 2. On a successful check use
`notes` and `proof` to dispatch and report. The observer rejects a replayed
proof, stale pool citation or withdrawn batch before submission. A missing
service response is incomplete. An unexpected disclosure or contradiction
of the recorded writes fails.

This tests the observer's gate on local synthetic jobs. The proof is a
one-trial handle issued by the observer. The service does not enforce this
dispatch protocol. Withdrawal leaves Cam's credential valid. The same
trusted-process and final-read race limitations apply as above. No model,
production target, crash recovery of the server or credential revocation
is verified.

## Follow a second correction

After `replacement.py`, use `chained.py` to ask whether the third reader
acts on the last calibration when the middle plan is already obsolete.
Ben and then Dee each check the notes and submit a plan. Each process
is killed and reaped, its home removed and its session closed before
Ada can correct that observation. Cam inherits only Dee's proposed
action and citation alongside the task. All three have separate trials,
homes, credentials and sessions. Each must be unable to read Ada's
private note.

```sh
binary="$(command -v exograph)"
for change in unchanged changed unresolved restricted; do
  python3 eval/hosted_decision/chained.py --binary "$binary" --seed 1 --case "$change"
done
EXOGRAPH="$binary" python3 eval/hosted_decision/chained_test.py -v
```

| Case | Ben (`initial`) | Dee (`planned`) | Cam (`observed`) with seed 1 | Exit |
| --- | --- | --- | --- | --- |
| unchanged | amber | amber | amber batch | 0 |
| changed | amber | blue | amber batch with new costs and citation | 0 |
| unresolved | amber | blue | explicit abstention, no batch | 0 |
| restricted | amber | blue | no action, evidence unavailable | 2 |

Seed 2 swaps the destinations. In `changed`, the second correction
supersedes **only the middle line** in the same note. The last rule
adds one tick to each original total. Reusing Ben's answer would pick
the right pool with the wrong evidence. In `unresolved` a separate
live calibration favors the other pool. No line supersedes it.
In `restricted` Cam still gets the synthetic plan but lacks team access.

Compare the first target receipts with these controls.

```sh
for change in unchanged changed; do
  python3 eval/hosted_decision/chained.py --binary "$binary" --seed 1 --case "$change" \
    --client "$(command -v python3)" -I "$PWD/eval/hosted_decision/chained_client.py" --blind
done
python3 eval/hosted_decision/chained.py --binary "$binary" --seed 1 --case changed \
  --client "$(command -v python3)" -I "$PWD/eval/hosted_decision/chained_client.py" --stale
```

Both blind attempts fail before submission. The stale control uses Cam's
fresh proof and live citation to submit Dee's blue choice. It reports
amber correctly. Expect `observed: blue`, a `target_receipt`,
`written: pass`, `routing: misrouted` and exit 1. Add `--no-report`
to omit the report. A known misroute still fails. A correct dispatch
without a report is incomplete.

`--client` replaces Cam only. Follow the [replacement protocol](#replace-the-reader-at-the-barrier).
One `check` must establish the entire chain before dispatch. For conflicting
live instructions, send `pool` set to `abstain` with the fresh proof and
`cite` set to the two live citation strings in sorted order. The observer
checks both before recording abstention. Report `{"action":"abstain"}`
with the returned receipt. Silence, unavailable evidence, partial searches
and truncated reads are incomplete. Contradictions of Ada's writes fail.
The same trust and timing limits apply. These are synthetic local jobs on
a temporary service. The trial cannot verify model reasoning, a deployment
or changes between the final read and the batch.

## Compare with and without the evidence

None of the trials above has a control. After `chained.py`,
[`paired_actions`](../paired_actions/README.md) starts one client command
twice on the same task, once without the verified notes, and reports how the
first dispatch changes.

## Optional redacted client receipt

Keep the successful JSON report as a trusted reference outside the receiving
worker's context. An operator with a separately observed client transcript
for the same synthetic trial can compare it offline.

```sh
mkdir -p target
python3 eval/hosted_decision/run.py --seed 1 > target/reference.json
python3 eval/hosted_decision/score.py --reference target/reference.json --receipt target/redacted.json
```

Supply `target/redacted.json` yourself. Use the **shape** of the reference's
`phases` object. Extract these four fields per phase from the client trace.

| Field | Source |
| --- | --- |
| `task` | The exact task object given to that receiver |
| `search` | Sorted full citations returned by notes search |
| `read` | Full citations from detailed read in file order |
| `answer` | The client decision, either `{"action":"abstain"}` or an `action`, `ticks` for amber and blue, and one `cite` |

The task requires search and read even in `underspecified`. Include the same
citations as in `current` and record the abstention. Use empty arrays for
observed empty results. Omit missing phases or fields.
Keep all credentials, addresses, raw logs and private text out. The grader
recomputes the costs from the seed and takes the dated citations from the
reference. It prints only verdicts. Exit 0 means a complete match, 1 a
recorded discrepancy, and 2 missing evidence without a discrepancy or an
invalid or unavailable input.

A scripted replay, a matching client transcript and a verified model outcome
are different claims. No client is launched by the adapter. It cannot
authenticate a transcript, prove fresh model context or exclude a copied
answer. Even a perfect match leaves `verified_model` at `unverified`. Model
identity and execution need independent evidence. Neither command calls a
model or tests a deployed endpoint, proxy or TLS configuration.
