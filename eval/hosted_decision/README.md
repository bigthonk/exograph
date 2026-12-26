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
It measures synthetic work, never wall-clock performance. The routing action
is a choice in JSON. No jobs are submitted.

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
