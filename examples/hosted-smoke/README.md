# Is this hosted service ready for our builds?

Run this before you send builds to a [self-hosted Exograph](../../docs/GUIDE.md#self-hosted-quickstart).
Two MCP clients, each with a credential of its own, open sessions over Streamable HTTP. A
writes a decision, B finds and reads it, and one JSON verdict says what works. It needs
Python 3.9 or later and nothing else. No model takes part.

## Try it on a local root

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 examples/hosted-smoke/smoke.py
```

This makes a root in a temporary folder, serves it on loopback, runs every phase and removes
the folder. `--binary <exograph>` takes another build. The server needs `git`.

## Check your service

Issue two credentials for two different identities, on the service's host:

```sh
exograph credential issue --root <root> --as agent:<one> --for person:<one> --expires 1h
exograph credential issue --root <root> --as agent:<two> --for person:<two> --expires 1h
```

Give the script a reference to each token, never the token: `env:NAME`, or `file:PATH` for a
file that only its owner can read (`chmod 600`).

```sh
python3 examples/hosted-smoke/smoke.py --url https://memory.example.org/mcp \
  --token-a env:SMOKE_A --token-b file:/run/secrets/smoke-b
```

**This only reads.** A successful run returns `pass_read_only`. By default the search uses
a random word. An empty result tells you nothing about access to a particular note.

### Check a known note from the client

After connecting the two clients in the [self-hosted quickstart](../../docs/GUIDE.md#self-hosted-quickstart),
run the same command from the machine that will use the service. Choose a small existing
note that B should be able to read. For example, if B is `agent:two` and a trusted earlier
`read` gave you the expected `loc.checksum` in `EXPECTED_CHECKSUM`, run

```sh
python3 examples/hosted-smoke/smoke.py --url https://memory.example.org/mcp \
  --token-a env:SMOKE_A --token-b file:/run/secrets/smoke-b \
  --expect-version 0.2.0 --expect-actor agent:two \
  --reference team/platform decisions/rota.md --expect-checksum "$EXPECTED_CHECKSUM"
```

These four options work only with read-only `--url`. Each is optional, except that
`--expect-checksum` needs `--reference`. Use `--expect-b` as well to pin the entire chain
when it matters whom the agent acts for. Keep token files private. The reference
and expectations are command arguments visible to the shell and process listing.

Read-only verdicts include `layers`. Each value is `pass`, `fail` or `unknown`.

| Layer | What a pass verifies |
|---|---|
| `transport` | The initial probe reached an HTTPS endpoint with a trusted certificate. Even an HTML page can pass this step. |
| `protocol` | Both Exograph MCP sessions opened, answered pings and enforced session binding. |
| `credential` | Authenticated `status` gave two distinct credential chains that met the identity checks. |
| `actor` | B's last identity matches `--expect-actor`. This checks who is reading the note. |
| `version` | B's authenticated `status.server.version` exactly matches `--expect-version`. The local CLI version says nothing about the endpoint. |
| `visibility` | B read the exact vault and path. The complete UTF-8 text hashes to the returned checksum. |
| `revision` | That checksum matches `--expect-checksum` (`sha256:` and 64 lowercase hex digits). |
| `decision` (only with `--decision`) | B sees the required active endorsement pointing to the selected active decision line. |

An omitted or unverified check stays `unknown`. A requested check that cannot be verified
still gives a nonzero exit. See the failed phase for the reason. For example, a revoked
credential can prevent a handshake. A vault outside B's reported access fails visibility
without sending the note path. A `not_found` answer leaves visibility unknown because missing
and inaccessible notes can look alike. The script never retries as A or in another vault.
Use a lowercase vault id as required by `read`, an exact printable relative `.md` path
outside hidden directories, and a note short enough to fit one uncut response.
A different checksum fails revision even when visibility passes. It cannot tell you which
copy is newer, whether search has caught up or whether a new write would work.

### Do fresh sessions see the same evidence?

For a load-balanced endpoint, repeat the known-note check with an explicit baseline.
Pin B's actor, negotiated MCP protocol, authenticated server version and note checksum
from trusted information. Use the same credentials and reference throughout.

```sh
python3 examples/hosted-smoke/smoke.py --url https://memory.example.org/mcp \
  --token-a env:SMOKE_A --token-b file:/run/secrets/smoke-b \
  --repeat 5 --expect-actor agent:two --expect-protocol 2025-11-25 \
  --expect-version 0.2.0 --reference team/platform decisions/rota.md \
  --expect-checksum "$EXPECTED_CHECKSUM"
```

Choose 2 to 8 observations. Each opens fresh A and B sessions, runs the read-only
checks and closes the sessions before the next observation. Only B can send the
reference, after the host, session, status, tool and vault checks. Each observation
makes at most 30 HTTP requests including cleanup, with two searches and one reference
read at most. There are no search retries, even with `--lag-wait`. Run `--decision`
or a write separately. Without `--repeat`, the single check works as before.

The `exograph-hosted-smoke-repeat/1` JSON verdict lists `observations` in order.
Each has its layers, failures, exit code, number of closed sessions and a `view`.
For each field, equal labels within this run mean equal verified values. Labels are
`expected`, optionally `previous`, or numbered alternatives such as `other_1`.
A null means there was no verified value. For example, a failed login leaves the
revision unknown. The `comparison` summarizes each field independently.

| Result | What the observations show |
|---|---|
| `stable` | Every observation matched the baseline for this field. |
| `persistent_mismatch` | All gave the same unexpected value. |
| `monotonic_update` | The declared previous checksum gave way to the expected one, with no gaps or reversals. |
| `changing` | At least two different values were verified, even if both missed the baseline or a later observation matched. This includes a return to the previous checksum. |
| `unknown` | Evidence was incomplete and no change could be established. |

During a planned update, add `--previous-checksum "$OLD_CHECKSUM"` only if you know
the order independently. Checksums alone cannot establish it. The exit code still
reports the first failed phase, even for a planned update. Rerun after convergence
to check for a clean pass. A change describes the sampled answers. Routing affinity
can hide differences, legitimate edits can change a view, and these requests neither
identify a replica nor establish a consistent snapshot.

### Does the endorsement cover this decision?

A search can answer and the rule file can have the expected checksum while the approval
still points to yesterday's line. For one **public** decision, add `--decision` to the
read-only reference check. From trusted detailed reads, take the decision's
`lines[].loc.line_id`, the review note's relative path in the same vault and the required
`[endorsed]` line's ID, in that order. Both IDs are 12 lowercase hex digits. For example,
with the two IDs in shell variables and the expected reader chain pinned, run

```sh
python3 examples/hosted-smoke/smoke.py --url https://memory.example.org/mcp \
  --token-a env:SMOKE_A --token-b file:/run/secrets/smoke-b \
  --expect-b 'person:ben > agent:two' --reference team/platform decisions/rota.md \
  --decision "$RULE_ID" reviews/rota.md "$ENDORSEMENT_ID"
```

The usual random search still tests whether search answers. B reads both selected notes,
checks the file and line hashes and asks `links` for the endorsement's outgoing relations.
A matching line ID alone can occur in two files. The resolved edge must join the exact
locations, including vault, paths, spans and checksums. `--expect-checksum` still pins
only the decision file. Neither output stream includes the selected paths, IDs or text.
Use public examples because command arguments and service logs may be visible to others.

Only this option adds `layers.decision`. If the earlier phases passed, either a failure
or an unknown result here exits 19, even when `transport` and `visibility` passed.

| Result | Meaning |
|---|---|
| `pass` | B saw the specified endorsement of this active decision line. |
| `fail` | The endorsement points elsewhere (`different_target`), a line is inactive, or a category is wrong. |
| `unknown` | B could not verify the pair. Check the failed phase for access, a missing note, incomplete evidence or an unresolved pointer. Missing evidence says nothing about approval. |

Use small notes with unique, dated lines and a single literal `[[Title#^id]]` pointer
on each `[endorsed]` or `[supersedes]` line being checked. The endorsement's outgoing
relations must fit one default page of `links` (20 edges) or the result is `unknown`.
Supply a `[decision]` or its explicit `[supersedes]` replacement. Both selected lines must
be unsuperseded and valid today in UTC (start inclusive, end exclusive). The probe takes
your choice of replacement as given. It checks no other decisions, reviewer authority,
disputes or policy. Calls are separate observations and cannot establish an atomic
snapshot or authorize an action.

### Test a new write

To see whether one client sees what another just wrote, make a team for this check alone,
with both identities in it, and permit the write.

```sh
python3 examples/hosted-smoke/smoke.py --url https://memory.example.org/mcp \
  --token-a env:SMOKE_A --token-b file:/run/secrets/smoke-b \
  --allow-writes --disposable-vault team/smoke
```

A then writes one new note, `hosted-smoke/<run>.md`. The script first looks through the vault
and writes nothing if it finds a note outside `hosted-smoke/`.

| Option | |
|---|---|
| `--expect-a`, `--expect-b` | The identity each credential must have, such as `'person:ada > agent:one'` |
| `--ca-file` | A PEM file of the authorities to trust instead of the system's |
| `--timeout` | Seconds for one request, 10 by default. A write gets at least 40, since it may wait for a lock |
| `--lag-wait` | Seconds the index may take to show the note, 30 by default |

The script connects directly: it follows no redirect and ignores proxy variables such as `HTTPS_PROXY`.

## The verdict

Standard output has one JSON object, and standard error a line for each phase. The exit
status is 0, or the code of the first phase that failed. Each phase has its `result` (`pass`,
`fail`, `skipped` when it was not asked for, `not_run` when one it needs failed) and its
`exit_code`, which is null if it did not run.

| Phase | Code | What passes |
|---|---|---|
| `setup` | 10 | The local root is served. Nothing to do for `--url` |
| `endpoint` | 11 | A request without a token gets Exograph's own 401. No token is sent before that |
| `hosts` | 12 | The service's name is accepted. Another `Host` is refused, by the service (`403`) or by a proxy that keeps it away |
| `sessions` | 13 | Two sessions open, both go on over several connections, and B's token is refused in A's |
| `streaming` | 14 | Answers are event streams, and the standing stream gives its first event while it stays open |
| `status` | 15 | The server takes two different identities from the credentials. With writes, A writes the vault and B reads it |
| `tools` | 16 | The eight tools are there, only `note_append` writes, and a search answers |
| `write` | 17 | A's note is written to the vault, with A as its author |
| `search` | 18 | B finds that one line, in its vault, with its line id and A as its author |
| `read` | 19 | In read-only mode B verifies the reference and any requested decision and endorsement. After a write B checks A's line id, author, checksum and text |
| `cleanup` | 20 | Both sessions are closed and stay closed. The local server stops and its folder is gone |

Code 1 is a fault outside the phases, 2 a wrong option or credential reference, and 130 a
signal. A failure has a `kind`, a finer `reason` and a sentence of advice in `detail`:

| Kind | Means |
|---|---|
| `transport` | No whole answer: the name, the connection, TLS, a timeout, a cut stream, a redirect |
| `permission` | A token, a `Host`, an identity or a vault is refused |
| `stale_index` | The service answers, and its index did not show the note within `--lag-wait` |
| `unavailable` | The service, or a proxy for it, answers that it cannot serve now: `5xx`, `429` or an internal error |
| `wrong_answer` | An answer that the [contract](../../docs/CONTRACT.md#74-credentials-and-transports) does not allow |
| `decision` | The selected lines fail the requested decision check |
| `configuration`, `interrupted`, `internal` | An option or credential, a signal, or a fault of this script |

`repositories_behind` and `max_lag_seconds` in the evidence of `status` are for you to judge.
They fail nothing.

**What it does not print:** tokens, session ids, the URL, identities, vault names from the
service, or text it sent. All it repeats is numbers, a protocol and a server version that
look like one, the disposable vault you named, and the path and checksum of its own note.
The selected reference and its checksum stay out of both output streams.

## Cleaning up

The script never removes anything on a service. A closed session writes nothing more, and
`cleanup` in the verdict lists what is left and the steps to remove it. The removal is one
command for one file, and it does nothing if the note changed since the run. Real notes are
never named in it. Leaving the note is fine too: the next run accepts it. Vaults are git
repositories, so their history keeps the text either way. If the answer to a write is lost,
the script does not write again, and the plan says that the outcome is unknown.

The service records tool calls and search words for a while, as for any client
([contract](../../docs/CONTRACT.md), row 100).

## Tests

```sh
python3 examples/hosted-smoke/test_smoke.py
```

They run the script against the same build, straight and through an HTTPS proxy on loopback
that delays, cuts and changes answers. They also need `git`, `sha256sum` and `openssl`.
