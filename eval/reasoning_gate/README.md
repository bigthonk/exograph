# Which Kestrel plan may sail on 2026-04-03?

Alder and Birch propose competing crossings. Each needs a standing Dispatch
endorsement **and** a Safety pass for the proposed berth. Dispatch has withdrawn
one endorsement. The other plan could still sail, be ruled out by an inspection,
or lack enough evidence to decide.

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
