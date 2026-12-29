# Can a returning worker still cite the decision?

Run this alongside the [hosted smoke check](../../examples/hosted-smoke/README.md)
when testing a portable build. Smoke checks a service while it stays up. This
evaluation stops servers it starts itself. It takes no service address, root or
credentials. From the repository root on Linux or macOS, with Git and Python 3.9+
installed, run

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 examples/hosted-smoke/smoke.py
python3 eval/hosted_restart/run.py
python3 eval/hosted_restart/run_test.py
# Optional relay check
python3 eval/hosted_restart/duplicate.py
python3 eval/hosted_restart/duplicate_test.py
```

For another portable build, give the runner `--binary PATH` and set
`EXOGRAPH_BINARY` to the same path for the tests. The runner prints phases per
case and exits nonzero if any case fails. Use `--case` to repeat one.

| Case | What the worker sees |
| --- | --- |
| `orderly` | The reader's standing MCP event stream ends when the server stops on SIGTERM. |
| `interrupted-read` | The server stops while the reader awaits the rest of a detailed read. Only half of the event's `data:` line arrives. The read is incomplete. |
| `incomplete-stream` | A single append reaches the server. The writer gets the complete JSON data line, but neither the event ID nor the final blank line. The outcome is unknown. A separate authorized reader checks what landed. |

Each case uses its own temporary home and root, two fresh server processes
on loopback and two synthetic credentials. The writer first opens the source
and saves a decision citing its first message. The reader searches, reads the
decision and checks its citation against the source. The writer can open a
second, private source. The reader must get `not_found` for that source on both
sides of the restart. The harness checks the private file directly in its
temporary root to confirm that it survived. The writer's credential is revoked
before shutdown. Both its open session and an attempt to initialize again must
get 401 before and after restart.

## Returning to a handoff

1. Discard the old session and its verification. This test probes it for a 404.
   Reinitialize using the reader's credential and require a different session
   ID. Check `status` in that session for the expected chain, credential trust
   and vault access before trusting any answers. The test observes the requests
   so a cached status cannot satisfy this step.
2. Search again and open the detailed note. Compare the entire visible author,
   vault, path, checksum, line ID, write ID and resolved source reference. Open
   the cited source again. Only a complete matching read verifies the handoff.
3. Treat a cut stream, missing hit, unreadable note or incomplete page as
   unknown. An empty search may reflect index lag. The evaluation waits up
   to 30 seconds for a hit, including when the notes index is still starting.
   A hidden note can look absent. Neither proves a failed write. Never append
   automatically to settle an ambiguous reply. The test counts requests,
   including refused attempts.

## When a relay forwards an approved append twice

The optional `duplicate.py` and `duplicate_test.py` commands above use the
same build and the same `--binary` and `EXOGRAPH_BINARY` overrides as the
restart cases. Use `--case before-ack`, `--case after-ack` or `--case reconnect` to run a
single timing with both targets. The writer makes one call. A relay on a
private socket pair captures the HTTP POST and sends it over two successive
loopback connections to the same hosted process. The first upstream reply
is complete before the second delivery. Acknowledgement here means the
writer received and parsed the first success.

| Case | When the relay sends the second POST | What the writer sees |
| --- | --- | --- |
| `before-ack` | While withholding the first reply | Only the second refusal. Earlier outcome unknown. |
| `after-ack` | After the writer accepted the first receipt | Only the first success. |
| `reconnect` | After dropping the first reply, closing the writer's session and verifying a new session for the same credential | A disconnect. Outcome unknown. |

The relay repeats the exact request bytes, changing only the MCP session
header for `reconnect`. Even the JSON-RPC ID stays the same. These are the
observed portable server responses for all three timings.

| Approved operation | First delivery | Second delivery | Decision copies and write-log entries, live and rebuilt |
| --- | --- | --- | --- |
| Existing note, original `expected_checksum` | Success | `stale_checksum` with the current checksum | 1 each |
| New note, original `title` and no checksum | Success | `invalid_argument` on `title` | 1 each |

For a counterexample, `--case already-stale` uses the same approved checksum
on a fixture that changed before either delivery. Both responses are
`stale_checksum`. The writer sees the same refusal code as in
`before-ack` on the existing note, yet the authorized reader verifies the
unchanged fixture and both counts are zero.

The relay keeps the upstream results separate from the writer's view.
The harness counts copies in the Markdown and records in the vault's write
log. A second credential checks the shared note and private-source denial.
For a successful write, the harness compares the reader's cited line, author,
checksum and write ID with the first receipt and the log. It stops the server,
deletes the disposable index, runs `sync --no-fetch`, starts a new server and
repeats the checks in a fresh reader session. Missing, incomplete or
conflicting evidence fails the case. If the note, the write log, one of its
month folders or one of its files cannot be listed or read, the harness
prints `physical count unknown` in place of the counts and the case fails.
Only a log that is not there at all counts as zero entries. Only the known,
fully readable changed fixture supports the zero result. A refusal alone
cannot settle a lost reply.

This tests sequential session-based MCP over HTTP with SSE responses.
It does not cover TLS, deployed intermediaries, power loss, overlapping
requests, a server restart between deliveries, or a client that reads a
fresh checksum and approves another append. The
[lost-reply investigation](../../examples/investigations/README.md) exercises
client recovery. These observations give no general exactly-once guarantee.

## Limits of the original restart cases

The fault cases forward a real MCP request through a private socket pair and
cut the answer **after the server has answered**. These exercise delivery to
the reader and writer. They do not simulate a crash inside a tool, a power
loss, proxy retries, TLS, or a production deployment. The sessions follow the
[hosted contract](../../docs/CONTRACT.md#74-credentials-and-transports).
The server can finish a call after a disconnect. See also
[interrupted writes](../interrupted_writes/README.md) for storage faults and
[hosted writers](../hosted_writers/README.md) for concurrent delivery.
