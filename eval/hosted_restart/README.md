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

## Limits

The fault cases forward a real MCP request through a private socket pair and
cut the answer **after the server has answered**. These exercise delivery to
the reader and writer. They do not simulate a crash inside a tool, a power
loss, proxy retries, TLS, or a production deployment. The sessions follow the
[hosted contract](../../docs/CONTRACT.md#74-credentials-and-transports).
The server can finish a call after a disconnect. See also
[interrupted writes](../interrupted_writes/README.md) for storage faults and
[hosted writers](../hosted_writers/README.md) for concurrent delivery.
