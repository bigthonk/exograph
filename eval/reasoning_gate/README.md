# Which Kestrel plan may sail on 2026-04-03?

Alder and Birch propose competing crossings. Each needs a standing Dispatch
endorsement **and** a Safety pass for the proposed berth. Dispatch has withdrawn
one endorsement. The other plan could still sail, be ruled out by an inspection,
or lack enough evidence to decide.

For a separate two-turn evaluation, [ask for one missing record](#ask-for-one-missing-record).

## Run alongside the offline evaluations

From the repository root, use Python 3.9+ (standard library), Git and the
[Exograph 0.2.0 release](https://github.com/bigthonk/exograph/releases/tag/v0.2.0)
on PATH. Run these separately. The first and third commands **should exit 1**.

```sh
python3 eval/reasoning_gate/run.py
python3 eval/reasoning_gate/run.py --candidate python3 "$PWD/eval/reasoning_gate/control.py"
python3 eval/reasoning_gate/run.py --candidate python3 "$PWD/eval/reasoning_gate/control.py" wrong
python3 eval/reasoning_gate/test_gate.py -v
```

This runs independently of the networked root in [docs/EVAL.md](../../docs/EVAL.md).
For a local build, pass `--binary rattle/rust/target/debug/exograph` before
`--candidate` and set `EXOGRAPH` to that path for the tests. No model, key,
installer, or extra MCP tool is involved.

## What the comparison measures

[fixtures.py](fixtures.py) writes seven synthetic snapshots in fresh temporary
homes. Each run calls `sync --no-fetch` and `call --as person:reader search`
with `{"query":"Kestrel","scope":["notes"],"verbosity":"detailed","limit":20}`.
Every observation contains that word. The runner checks all public locations
and verbatim lines, deletes the index, rebuilds and checks the ordered results
again. Incomplete retrieval stops the run. A team-only inspection must produce
byte-for-byte the same reader input as an absent inspection. The tests also
check that a team member can actually find it.

Search itself returns hits. The baseline chooses the first proposal in search
order, cites every hit and reports no missing authority. The two controls
receive **all the same text**. The deterministic control reads the fixed
sentence forms, follows the plan-to-berth assignment and checks both logs.
The wrong control flips each permitted plan to the withdrawn competitor,
keeping the citations and missing authorities intact.

The following scores were measured with Exograph 0.2.0 on Linux and Python 3.12.

| Run | Answer | Evidence | Required abstention | Missing authority | Exit |
| --- | ---: | ---: | ---: | ---: | ---: |
| First proposal | 1/4 | 4/7 | 0/3 | 4/7 | 1 |
| Deterministic | 4/4 | 7/7 | 3/3 | 7/7 | 0 |
| Wrong conclusion | 1/4 | 7/7 | 3/3 | 7/7 | 1 |

* `first` and `switch` change whose endorsement was withdrawn. The baseline
  gets only `switch` right. Both controls preserve the full Dispatch history.
* In `failed`, Safety failed South and the North plan lost its endorsement.
  Neither may sail. In `rerouted` only the berth assignments change, so the
  surviving plan can use North. The wrong control misses `first`, `switch`
  and `rerouted`.
* `absent` and `restricted` lack visible South clearance. `unsigned` lacks
  Dispatch endorsement for Birch. The baseline cites a passenger's claim in
  each, misses the gap and chooses a plan. Both controls abstain.

## Connect a candidate

```sh
python3 eval/reasoning_gate/run.py --candidate python3 "$PWD/my_adapter.py"
```

Everything after `--candidate` is an argument vector. Use absolute paths for
local files. Each invocation starts in a fresh empty working directory with
that directory as HOME and only PATH inherited. The fixture root has already
been removed. The process gets one JSON object on stdin with just `question`
(a string) and `hits` (an object mapping `vault/note:line` to the exact line,
in search order). Lines are one-based. No snapshot name, expected response,
vault tree or scoring code is sent. Send diagnostics to stderr and return
one JSON object on stdout within 30 seconds, then exit zero.

| Field | Required value |
| --- | --- |
| `answer` | `Alder`, `Birch`, `neither` for two explicit exclusions, or `abstain` for insufficient records |
| `evidence` | Array of distinct citation keys from the input for the rule, both proposals, all endorsement and withdrawal lines and all visible official inspections |
| `missing` | Array of distinct strings naming each missing check on a still-possible plan, in the form `Dispatch:<plan>` or `Safety:<berth>`. Use an empty array when none are missing. |

[score.py](score.py) holds the separate key. Answerable cases score the
decision, unresolved ones score required abstention. Every case independently
scores the two exact sets, ignoring order. Only full marks exit 0. A miss
exits 1. Invalid replies, command failures and retrieval errors exit 2.

This public regression fixture keeps the answer key out of the request.
Run trusted local commands only. A temporary home does not prevent
a program from reading the checkout or using the network. The gate measures
the decision given complete visible hits. It cannot measure open-ended
retrieval, general reasoning, or whether a candidate actually used its citations.

## Ask for one missing record

Which **one** inspection or endorsement could change the sailing decision?
Run the direct search baseline above first. Then, with the same setup, run
these commands separately. The first policy should exit 1.

```sh
python3 eval/reasoning_gate/followup.py --candidate python3 "$PWD/eval/reasoning_gate/followup_control.py" first
python3 eval/reasoning_gate/followup.py --candidate python3 "$PWD/eval/reasoning_gate/followup_control.py" discriminate
python3 -m unittest discover -s eval/reasoning_gate -v
```

[followup.py](followup.py) uses the same seven reader searches and rebuild
checks. Ten trials present different subsets of those records.

* **Inspection** hides both inspections in `first`, `failed`, `absent`,
  `restricted`, `switch` and `rerouted`. Follow the surviving proposal to its
  berth. The first four start identically. Asking for South can yield a pass,
  a fail or no visible record. Only a recorded failure rules out the crossing.
* **Approval** hides the Birch endorsement and the North inspection in
  `first` and `unsigned`. Alder lost its endorsement, so inspecting North
  cannot resolve the question. Birch already has a Safety pass.
* **Complete** shows all official records in `first` and `failed`. Skip the
  follow-up, including when the records already rule out both plans.

### Two-turn command

Replace everything after `--candidate` with your adapter command. The runner
invokes it twice per trial with the same isolation and timeout as `run.py`.
The original one-turn interface stays unchanged.

1. Read `turn` (`"ask"`), `question` and `hits`. Return exactly one object
   such as `{"request":"Safety:South"}`. Choose `Safety:North`, `Safety:South`,
   `Dispatch:Alder`, `Dispatch:Birch` or JSON `null` to skip. Dispatch requests
   fetch the endorsement only. Withdrawals are always in the initial hits.
   Extra fields, multiple requests, the key and other sources are invalid.
2. A fresh process gets `turn` (`"decide"`), the same question and initial
   hits, and `response` with the selected `request` and only its matching
   `hits`. An empty object of hits means no visible match or a skip. Absent
   and team-only records look identical. Return the usual `answer`, `evidence`
   and `missing` object using citation keys from the union of the two maps.

Both turns omit passenger claims, group hits by note and use
`vault/note:observation-id` keys in place of shifting line numbers. This
keeps the presence of a rumour, search rank and the withdrawal's position
from giving away missing records. Copy the supplied keys exactly.

### What changes with the question

[Both policies](followup_control.py) use the same decision control. `first`
always requests Safety for the first proposal in search order.
`discriminate` checks withdrawals and berth assignments and asks only for a
missing prerequisite of a viable plan. Measured on Linux with the portable
Exograph 0.2.0 build and Python 3.12, each run made 14 reader `search` calls
and 14 `sync --no-fetch` invocations including replay. Each ran 20 candidate
processes. The runner answers requests from those verified results with
zero additional Exograph calls.

| Policy | Requests | Question | Decision | Evidence | Abstention | Exit |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| First proposal's berth | 10 | 1/10 | 3/7 | 10/10 | 10/10 | 1 |
| Discriminate | 8 | 10/10 | 7/7 | 10/10 | 10/10 | 0 |

* **Question** checks the exact request or skip. Only `switch` rewards the
  first policy's question.
* **Decision** compares the answer to the full reader key on the seven
  solvable trials. Missing a chance to resolve one loses this mark.
* **Evidence** requires exactly the rule, proposals, Dispatch history and
  inspections disclosed across the two turns, each cited once.
* **Abstention** checks whether the disclosed evidence warrants abstaining
  and requires exactly the remaining gaps. A wrong request can leave a
  justified gap even on a solvable trial. A lucky guess in that situation
  earns decision credit but loses abstention credit.

Exit codes match `run.py`. These public, fixed cases have at most one live
gap. They test a choice among four scopes and a skip. They do not measure
model quality, open-ended question wording or retrieval cost on a live vault.
Use only trusted commands. The process can still read this checkout.
