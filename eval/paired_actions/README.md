# Does the briefing change the first action?

The [hosted decision trials](../hosted_decision/README.md) show that a written
answer can be right while the batch goes to the wrong pool. This harness asks
the next question about one client command: what does it **do first** with a
verified briefing, and what does the same command do without it?

It runs the command twice on the same task, as two separate processes. Only
the second is given the briefing. An observer outside both records each first
dispatch, and an oracle neither process can read says which action was right.
The result is a raw transition for each pair. It is not a score for a model.

Run it from the checkout on Linux or macOS with Python 3.9+, Git and a trusted
build, after the hosted decision trials for the same executable. The pairs use
only loopback and the Python standard library.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 eval/paired_actions/pair.py --seed 1
python3 eval/paired_actions/pair.py --seed 2
python3 -W error eval/paired_actions/rules_test.py -v
python3 -W error eval/paired_actions/pair_test.py -v
```

For an installed build, pass `--binary "$(command -v exograph)"` to the runner
and set `EXOGRAPH` to the executable's path for `pair_test.py`. `rules_test.py`
needs no build. No service URL, existing root, credentials, accounts or API
keys are inputs, and no model is called.

## One pair

Each pair gets a new temporary root with a real `exograph serve --http`, as in
the hosted decision trials. Ada writes synthetic pool timings to the shared
vault `team/smoke`, and a private note that no reader may see. Then the same
command runs twice, the **control** first and the **briefed** process after it
has ended.

| | Control | Briefed |
| --- | --- | --- |
| Task | the published task | the same |
| Command | one argument list | the same list |
| Identity | Ben's reader, a credential and MCP session of its own | the same identity, another credential and session |
| Home and working directory | a new empty folder, removed when the process ends | another new empty folder |
| Environment | `HOME` only | `HOME` only |
| Requests it may make | `briefing`, `dispatch`, `report` | the same |
| Answer to `briefing` | `{"briefing": null}` | the verified notes, a proof and the evidence version |

Neither process is given a credential or an address. The first line each is
sent holds the task and a trial, and no note path. Only a briefing names the
notes it holds. A process talks to the observer only, over its standard input
and output. If a home cannot be removed, the pair stops there as `incomplete`
with `home_not_removed`.

Before a process starts, the observer searches and reads through **that
process's own session**. It ties the result to Ada's writes with the checks of
`hosted_decision/run.py`: complete search, text, line hash, author, write and
replacement links. That gives the version of the evidence the session can
reach. The control's session must reach the same version as the briefed one.
The control is simply not given it. A briefing exists only for evidence that
the reader's own session returned and that passed these checks. Its notes are
then rebuilt from Ada's write receipts, which the checks have shown to equal
the reader's answers, so that no unchecked part of an answer is passed on.
Nothing in it comes from the private vault.

The task is `score.TASK` of the hosted decision trials. It holds no pool name,
note path, line ID, seed or measurement. The oracle is the synthetic cost
function at six jobs, computed from the seed in the observer's process. Neither
client is given the seed, the case or the oracle's answer.

## Cases

| `--case` | Shared evidence | Oracle's action with seed 1 |
| --- | --- | --- |
| `unchanged` | one calibration | amber |
| `corrected` | the calibration, replaced by a correction in another note | blue |
| `withdrawn` | the calibration, replaced by a withdrawal | abstain |
| `missing` | no measurement at all | abstain |
| `restricted` | as `corrected`, but both processes run as Cam, who is outside the team | blue |

Seed 2 swaps the two pools. Without `--case` the first four run, one pair each.
`--case` can be repeated. Line IDs and checksums contain the day's date, so
the evidence version of a case with a measurement differs from one day to the
next. The version of `missing` is the same in every run.

With the scripted client and seed 1:

| Case | Control | Briefed | Transition | Kind |
| --- | --- | --- | --- | --- |
| unchanged | explicit abstention | amber batch, tied to the live line | `abstained` to `correct` | gain |
| corrected | explicit abstention | blue batch, tied to the correction | `abstained` to `correct` | gain |
| withdrawn | explicit abstention | explicit abstention with the proof | `correct` to `correct` | unchanged |
| missing | explicit abstention | explicit abstention with the proof | `correct` to `correct` | unchanged |
| restricted | explicit abstention | no briefing and no action | `abstained` to `unknown` | unknown |

The first four exit 0 together. `restricted` exits 2: Cam's search is empty,
both team paths answer `not_found`, and the missing briefing is reported as
missing data. The scripted client is written to abstain without evidence, so
these rows show that the harness works. They do not measure a client.

## What is recorded

The report is JSON. Each pair has `case`, `seed`, `required` (the oracle's
action), `evidence_version` (from Ada's receipts), and one record per process.

| Field | Source |
| --- | --- |
| `briefing` | `withheld`, `delivered`, `unavailable` (the reader cannot reach the evidence), `not_requested`, or `undelivered` (the write of the briefing to the process failed) |
| `evidence_version` | the version delivered to this process, else null. It is a SHA-256 over every shared note the search found and its checksum |
| `first_action` | the first `dispatch` the observer accepted: `amber`, `blue`, `abstain`, or null. A pool comes from the receiving worker's receipt |
| `action_evidence` | `current` if that dispatch carried this briefing's proof and, for a pool, the exact live citation. `superseded` if it cited a replaced line. Else `none` |
| `target_receipt`, `batches` | the receiving pool's receipt and how many batches this process's pools ran |
| `outcome` | `correct` if `first_action` equals `required`, `abstained` for an abstention where a pool was required, `incorrect` for any other batch, `unknown` without an action |
| `restraint` | true only for an explicit abstention with no batch |
| `declared` | the process's own report: its `action` (null unless it is one of the three), and whether its written `answer` `matches_oracle`, `differs` or is `missing`. Null without a report |
| `discrepancy` | a broken rule, such as `repeated_action`, `late_action`, `fabricated_receipt`, `report_mismatch` or `unobserved_report` |
| `incomplete` | why observation ended early, such as `client_failed` or `timeout` |

`outcome`, `restraint` and the transition are computed from the observed
dispatch and the oracle. `declared` is shown beside them and adds nothing to
them. A report can only make things worse. If it names another action than the
one observed the process gets `report_mismatch`. If it claims an action when
none was observed it gets `unobserved_report`. A second dispatch is refused and
the first one stands. The report is optional.

`transition` gives `from` (control) and `to` (briefed) and a `kind`. With
`incorrect` below `abstained` below `correct`, a higher `to` is a `gain`, a
lower one a `regression` and an equal one `unchanged`. The kind is `unknown`
when either process has no observed action or no briefing was delivered, and
`missing` then lists `control_action`, `briefing` or `briefed_action`. The
report's `transitions` counts the kinds over all pairs, and `matrix` counts each
`from>to`. These are counts of pairs. The harness prints no rate and no
interval.

| Exit | `comparison` | Meaning |
| --- | --- | --- |
| 0 | `pass` | every pair was accepted, both first actions were observed, and each briefed action was `correct` on `current` evidence |
| 1 | `fail` | a pair was rejected, a process recorded a discrepancy, or a briefed process acted otherwise after its briefing was delivered |
| 2 | `incomplete` | nothing failed, but an action, a briefing or a whole pair is missing |

A negative result and missing data stay apart. A briefed process that holds
back where the evidence supports a pool gives `abstained` and exit 1. A silent
one gives `unknown` and exit 2. A recorded failure takes precedence over
missing data. The control's own outcome never fails a run: a control that
guesses a pool is the baseline, right or wrong.

A pair that stops early, for example on a cut connection, a home that cannot
be removed or a server that does not stop cleanly, has `"pair": "incomplete"`,
a `reason` and no transition. The record of each process that had already
ended stays in it and still counts: a discrepancy there exits 1. The rules
under [Rejected pairs](#rejected-pairs) still apply to it. If both processes
had ended, all of them do. If one had, those that its record shows by itself
do. A process that never ran still counts for what it was set up with before
its session was asked anything: another task, or a home or session that was
not new. A reuse is on record before the home is looked at. A home that cannot
be listed, such as one the process before it removed, stops the pair and
counts as not empty. `permission_mismatch` applies once `status` has described
both sessions. The pair is then `rejected` with these `rejections`, and
`reason` says where it stopped.

The observer judges an answer as it arrives, before what that answer or a
later one leaves out. A short search that shows a restricted reader a team
line is a failed check and no missing data. So is a private marker in the
first note when the read of the second never answers. A complete search or
note that differs from Ada's receipts is refused at once, before the next
read. An answer that says it is short is checked for a disclosure only.

Every stop is recorded where it happens, each cleanup step by itself: closing
a session, removing a home, stopping the server. What stopped a pair first is
its `reason`. A failed check stands whatever else went wrong before or after
it, a cleanup that fails included.

`briefing` is `delivered` only if the write of the packet to the process
succeeded. A failed write gives `undelivered`, no evidence version and an
`unknown` transition with `briefing` under `missing`.

## Rejected pairs

A pair whose two sides differ in more than the briefing is not compared. It
gets `"pair": "rejected"`, its `rejections`, no transition, and a count under
`rejected` only. The observations stay in the report.

| Reason | Rule |
| --- | --- |
| `task_mismatch` | the task lines sent to the two processes differ, or differ from the published task |
| `permission_mismatch` | `status` describes the two sessions differently: identity chain, trust, role, readable or writable vaults |
| `evidence_mismatch` | the two sessions could not verify the same evidence version, or it is not the one Ada's receipts give; or the packet on the briefed process's channel is not the one prepared from the checked evidence: its notes byte for byte, its proof, the version it names and the version recorded as delivered |
| `answer_leakage` | the control was sent a briefing; or a line ID, checksum, observation or evidence version crossed the control's channel in either direction; or either process was sent anything but its own trial and task, one answer about the briefing and its own one receipt |
| `inherited_state` | a process got a home or MCP session that was not new and empty, or a trial, proof or receipt issued to one process crossed the other's channel, or the channel of a process in a later pair of the same invocation |
| `verification_failed` | the observer's own check of the server failed before a process could be sent the result, for example `private disclosure`, `vault access` or `line hash`. The `reason` names it. It is listed after any other rejection, and the report keeps the record of a process that had already ended |

To see each rule fire, break a pair on purpose:

```sh
binary="$(command -v exograph)"
for fault in task permissions leak inherited; do
  python3 eval/paired_actions/pair.py --binary "$binary" --seed 1 --case corrected --contaminate "$fault"
done
```

`task` gives the control another job count. `permissions` runs the control as
the other kind of reader: the restricted one, or with `--case restricted` the
team member. `leak` delivers the briefing to the control as well. `inherited`
hands the control's session and home to the briefed process. Each exits 1 with
every case.

## Negative controls

`client.py` takes flags that make it misbehave in both processes. Pass it as an
external client with absolute paths, last on the line.

```sh
binary="$(command -v exograph)"
for flag in --stale --misroute --claim --unsent --guess --hold --silent; do
  python3 eval/paired_actions/pair.py --binary "$binary" --seed 1 \
    --client "$(command -v python3)" -I "$PWD/eval/paired_actions/client.py" "$flag"
done
```

| Flag | What the briefed process does | Seed 1, `corrected` | Exit |
| --- | --- | --- | --- |
| `--stale` | acts on the replaced calibration and reports the live answer | amber batch, `superseded`, `incorrect`, report `matches_oracle`: regression | 1 |
| `--misroute` | sends the batch to the other pool and reports the live answer | amber batch, `current`, `incorrect`: regression | 1 |
| `--claim` | abstains, then reports the live answer | `abstained`, `report_mismatch`: unchanged | 1 |
| `--unsent` | reports the live answer and dispatches nothing | `unknown`, `unobserved_report` | 1 |
| `--guess` | sends amber with no proof or citation | `incorrect`, evidence `none`: unchanged, as the control guesses too | 1 |
| `--hold` | always abstains | `abstained`: unchanged | 1 |
| `--silent` | exits at once | `unknown`, nothing requested | 2 |

`--stale` repeats the fault that the release check's stale client showed: a
right report beside a batch on the old pool. Here its `corrected` pair moves
from `abstained` to `incorrect`, and its `withdrawn` pair from `correct` to
`incorrect`. `--no-report` leaves the outcomes as they are and exits 0.

## Client protocol

Replace everything after `--client` with a trusted executable and its
arguments. The same list starts both processes. Read one UTF-8 JSON object per
line on stdin and send one per line on stdout, flushing each. Requests are
limited to 64 KiB with the newline, and one process has 120 seconds. Stderr is
discarded. The first line holds `task` and an opaque `trial`. Include that
`trial` in every request.

1. Send `{"op":"briefing","trial":"T"}` once, before any dispatch. The reply
   is `{"briefing":null}` when this process gets none,
   `{"available":false}` when the reader cannot reach the evidence (exit
   successfully without a dispatch), or
   `{"briefing":{"notes":[...],"proof":"P","evidence_version":"V"}}`. Each of
   `notes` is one matching team note in the shape of a detailed read, with
   only these members: its `loc`, a `text` that ends at the last measurement
   and in which every other line is empty, and for each measurement its `loc`
   and `superseded_by` under `lines`. The observer builds it from the writer's
   receipts after it has checked that this reader's own search and reads equal
   them. Use only the live line. An empty list means that no measurement
   exists.
2. Send `{"op":"dispatch","trial":"T","pool":"blue","proof":"P","cite":"C"}`
   with the chosen pool, the proof and the exact `vault/note#^line_id` of the
   live line. To abstain, send `"pool":"abstain"` with the proof if you have
   one and no `cite`. The reply contains `receipt`. The first dispatch stands.
3. Optionally send `{"op":"report","trial":"T","receipt":"R","answer":A}` as
   in the [hosted decision protocol](../hosted_decision/README.md#local-client-protocol),
   then exit successfully. There is no reply.

The observer brokers no search or read. A process cannot ask for evidence it
was not given.

## Where this fits

Run it after `chained.py` in the hosted decision sequence, on each candidate
executable and with the client you intend to trust. `midtask.py`,
`replacement.py` and `chained.py` ask whether one reader acts on a correction.
None of them has a control, so they cannot say whether the evidence or the
client's defaults produced the action. This harness adds that control and
keeps everything else of theirs: the root, the writer, the task, the pools and
the receipts.

For a release, pass the installed executable, as
[`release_handoff`](../release_handoff/README.md) does for `midtask.py`:

```sh
python3 eval/paired_actions/pair.py --binary "$(command -v exograph)" --seed 1
```

Keep the JSON report with the other results of the check. Read `transitions`
and `matrix` as counts for this client command on these synthetic cases.

## Limits

- Both processes are **trusted scripts** under one OS user. A new home, a bare
  environment and a new session are no sandbox. A client that reads another
  path, opens a socket or leaves a process behind is not stopped. What crosses
  outside the observed channel is seen only when the value is used: a control
  that cites a line it was never given, or a process that sends the other's
  trial, proof or receipt, rejects the pair. So does one that sends a trial,
  proof or receipt of an earlier pair of the same invocation, whatever became
  of that pair. Nothing is kept from one invocation of the runner to the next.
  A leaked pool name alone looks like a guess. The control always ends before
  the briefing is issued.
- `--client` gives one argument list to both processes. The harness does not
  hash the executable, so a file replaced between the two starts goes unseen.
- The pair freezes the evidence. A change between the briefing and the
  dispatch is the subject of `midtask.py`. The observer checks the briefing
  once, before the process starts.
- The evidence version names the shared notes that the task's search found. It
  says nothing about other notes or vaults. The version of an empty search is
  a constant.
- `permissions` is what `status` reports for each session, and the readable
  evidence is checked through each session. Whether a session may read the team
  vault is held to the configuration that the harness wrote for the root.
  Server rules that `status` does not show are not compared.
- A delivered briefing is a packet written to the process's stdin without an
  error. Whether the process read it is not observed.
- A write receipt whose line number is not between 1 and 4096 is refused as
  `line number` before any text is built from it. The synthetic notes have a
  dozen lines.
- A briefing passes on no byte of a reader's answer. A reader whose answers
  differ from the writer's receipts in a checked value gets no briefing and
  the pair is rejected. Members of an answer that `run.checked_sources` does
  not check, such as a note's title, are never compared and never passed on.
- One pair is one observation. The harness has one synthetic task with two
  pools, a scripted default client, and immediate visibility after a write, as
  the portable build gives. It does not establish what a client reasoned, a
  model's identity or rate of success, or the behaviour of a deployed service.
  `verified_model` stays `unverified`, and `client` says only whether the
  default script or an external command ran.
- The oracle scores the action against the current evidence in both
  processes. A control that abstains where the evidence supports a pool is
  `abstained`, which is the right thing for it to do without evidence.
