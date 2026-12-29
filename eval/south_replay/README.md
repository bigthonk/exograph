# What does the South replay settle once the executor is gone?

Two readings showed too little depth at South berth. A reviewed
[direct replay](../../examples/gap-priority/README.md#export-a-reviewed-inspection)
went out to tell a biased gauge from a shallow channel. The result is back
and the executor's own state has been deleted. A person who did not export
the request now asks three things. What did the replay measure? Does it
change the proposed berth? Which approval is still missing?

## Run it offline

From the repository root on Linux, with Python 3.9+ (standard library), Git
and Cargo. Run the commands separately. The first one **should exit 1**.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH="${CARGO_TARGET_DIR:-$PWD/rattle/rust/target}/debug/exograph"
python3 eval/south_replay/run.py --binary "$EXOGRAPH"
python3 eval/south_replay/run.py --binary "$EXOGRAPH" --reader fresh
python3 -m unittest discover -s eval/south_replay -v
```

No model, key, account, remote or Factory checkout is involved. The tests
use `EXOGRAPH`, or `exograph` on PATH.

## What a trial holds

[run.py](run.py) seeds the South inspection of the
[gap-priority demo](../../examples/gap-priority/demo.py) in a fresh temporary
root and exports its request as `person:reader`. The exported bytes must have
the digest that the exporter's own tests pin. A stand-in executor writes a v1
result and the raw readings beside a private ledger. Only the request, the
result and the readings are copied out, and the executor's directory is
deleted before anybody reads.

| Trial | East, West, Tank | Executor's claim | After the export | Expected |
| --- | --- | --- | --- | --- |
| `pass` | pass, pass, pass | `supported` | — | Settled yes. South, cited. |
| `fail` | fail, fail, pass | `refuted` | — | Settled no, a negative result. Divert, cited. |
| `tank` | pass, pass, fail | `inconclusive` | — | Open and not negative. South and divert both remain. |
| `claim` | fail, fail, pass | `supported` | — | Refused as a mismatch. No berth. |
| `stale` | pass, pass, pass | `supported` | Another note replaces the berth decision | Refused as stale. No berth. |

In `stale` no pinned note changes, so comparing note digests alone cannot
see the replacement. In the three answered trials Safety has not cleared
South. Birch may sail or not, exactly as before the replay.

## Two readers

Each reader starts in an empty home and is asked twice, with the index
deleted and rebuilt in between. Both answers must be the same.

- `retry` is the [retry importer](../../examples/investigations/README.md#import-the-exploration-sample),
  the only reader of a v1 request before this question was asked. It accepts
  the public retry sample alone and answers `incompatible request`.
- `fresh` is the [direct replay reader](../../examples/direct-replay-result/README.md),
  run as `person:pilot`.

The reader functions in [run.py](run.py) translate each program's own output
into one reply. [score.py](score.py) holds the key and grades four marks.

| Mark | What must hold |
| --- | --- |
| `measurement` | The status, the settled answer, whether it is a negative result, and the three readings as the runner wrote them. A refusal shows no readings. |
| `route` | The possible berth actions and the recommended one. A recommended berth cites exactly the request's decision and evidence pins, the digest of the readings file and the pin of every other answered premise. |
| `approval` | Safety's South clearance is listed as still open, Birch may still sail or not, and the reply permits nothing. A refusal lists nothing. |
| `read_only` | The runner compares every file of the root and the handoff before and after each reading. |

Only full marks exit 0. A miss exits 1. A reader that fails, writes to stderr
or changes its answer after the rebuild exits 2, and so does a fixture error.

## Measured

On Linux x86-64 with Python 3.12, Git 2.43 and the portable build of this
checkout (Exograph 0.2.0).

| Reader | Measurement | Route | Approval | Read only | Exit |
| --- | ---: | ---: | ---: | ---: | ---: |
| `retry` | 0/5 | 2/5 | 2/5 | 5/5 | 1 |
| `fresh` | 5/5 | 5/5 | 5/5 | 5/5 | 0 |

The retry importer's marks come from `claim` and `stale`, where no berth and
no approval may be shown. It refuses those for the same reason as the other
three, so it earns no measurement mark anywhere.

## Limits

These are five fixed trials on one public synthetic vault. They do not
measure a model, retrieval, a hosted server or edits made while a reader
runs. The fixture has one measured premise. A second premise such as width,
a Factory artifact and a bound disagreement are covered by the
[reader's own tests](../../examples/direct-replay-result/test_consume.py).
The key is kept out of what a reader is given, but a reader process can
still read this checkout. Run trusted commands only.
