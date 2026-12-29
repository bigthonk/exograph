# How much context does a new assistant spend to find one decision?

Alice's assistant Scout wrote a handoff note and stopped. Bob's assistant Relay starts
with nothing but the memory server and one question. This counts what Relay's client puts
in the model's context until the question is answered, for three ways of asking. It runs
a real binary over MCP stdio on a committed fixture, with no model, network or key.

```sh
cargo build --release --locked
python3 eval/context_cost/run.py --revision "$(git rev-parse --short HEAD)" --out report.json
python3 eval/context_cost/run_test.py    # the script's own checks, no binary needed
```

`--binary <path>` names another build. A run takes a few seconds.

For the cost of passing evidence on to another reader, see
[the bounded handoff](#a-bounded-handoff).

## What is asked

| Question | Expected answer | Expected source |
|---|---|---|
| How long are finished exports kept? | 14 days | line `0abfb358e64a` of `handoffs/export-service.md` in vault `org` |
| How long is the audit log kept? | none: the note says it is still open | none |

The first has a trap: the note also holds the earlier decision, 30 days, which the line
above supersedes. The second is a near miss: the memory speaks of the audit log and of
how long other things are kept.

| Strategy | Requests |
|---|---|
| concise search, targeted reads | `search`, then `read` of the one line of each hit, best first, until one answers. A hit marked superseded is not read |
| detailed search | `search` with `verbosity: detailed`, whose hits carry the text |
| detailed search, full note | the same search, then `read` of the whole of each note it names, best first, until one answers |

All three ask for five hits of the notes and look at one page. The strategies are fixed
rules, not a model's choices, and a regular expression reads the answers. It accepts only
a decision line that is not superseded, and takes the source from the line id the server
sent with the hit.

## Result

Measured with a release build of commit `960c5df5f`. A debug build of it gives the same
counts.

| Question | Strategy | Requests: `tools/list` + `search` + `read` | `tools/list` bytes | Argument bytes | Returned bytes | Total bytes |
|---|---|---|---|---|---|---|
| Decision | concise search, targeted reads | 1 + 1 + 1 | 12,718 | 128 | 1,700 | 14,546 |
| Decision | detailed search | 1 + 1 + 0 | 12,718 | 84 | 4,838 | 17,640 |
| Decision | detailed search, full note | 1 + 1 + 1 | 12,718 | 135 | 9,676 | 22,529 |
| No answer | concise search, targeted reads | 1 + 1 + 4 | 12,718 | 319 | 3,187 | 16,224 |
| No answer | detailed search | 1 + 1 + 0 | 12,718 | 77 | 5,852 | 18,647 |
| No answer | detailed search, full note | 1 + 1 + 2 | 12,718 | 178 | 12,054 | 24,950 |

- The tool definitions are the largest part of every row, 51% to 87% of the bytes.
- Concise search with targeted reads returns the fewest bytes for both questions. It pays
  in requests: five calls to find that there is no answer, where the detailed search
  makes one.

**Tokens were not measured.** The script also prints estimates, bytes divided by four,
under a heading of their own; in the report they are under `estimated_tokens`, and
`measured_tokens` is `null`. The tokens measured so far are those of the paid runs
([token gate](../../docs/EVAL.md#token-gate)), which this neither reads nor changes.

## What is counted

- `tools/list`: the `tools` array as the server sends it, once per session, all eight tools.
- Arguments: the `arguments` object of each call as compact JSON in UTF-8.
- Returned: the text block of each answer. The MCP result carries the same JSON again as
  `structuredContent`; that copy is not counted.

Not counted: the `initialize` exchange, JSON-RPC framing, tool names, the question, a
client's own prompt and what the model writes. A client that sends the whole context
again on every turn is billed for the definitions and earlier answers each time, so more
requests cost more there than the totals above show. The fixture is one small vault
without code: the numbers compare strategies and builds on it, and say nothing of a
large memory.

## When it fails

The script removes the file named by `--out` first. It exits 1 and writes no report when

- any strategy gives another answer or source than the expected one, or finds an answer
  to the second question;
- a strategy is never served the line that settles the question. For the second question
  that is the line that says it is open, so an empty search does not pass for "no answer";
- `tools/list` is not what `docs/contract/tools-v2.json` gives;
- an answer breaks the response shapes that `eval/mcp.py` checks;
- a second run, on a new copy of the fixture, differs in any request, byte or answer;
- a control gives another answer than its own. One takes the current decision out of the
  note, and every strategy must then answer 30 days. The other puts an answer to the
  second question in, and every strategy must find it.

The report names the binary by version and SHA-256 and holds no time or path, and `search`
and `read` do not depend on the clock, so the same binary writes the same file.
`--revision` is copied into it and not checked: the binary does not know its commit. When
a change to the tools or the answers moves the counts, run it again and update the table
with the new revision.

## The fixture

`fixture/` is invented. The two sources were written by hand. The notes, the author
record and the write logs were written by `note_append`, called as `agent:scout` for
`person:alice`. An edit to the decision line changes its id, and so the expected source.

## A bounded handoff

**Question #1119.** May Relay start the Nightjar purge tonight? Alice approved
it and accepted a reporting delay. Then a restore check failed and she withdrew
clearance. Can a new reader see that objection under a strict byte ceiling?

After the retrieval comparison above, use the same binary with `packets.py`.
For example, with the portable build, run these commands from the repository root.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
binary=rattle/rust/target/debug/exograph
python3 eval/context_cost/run.py --binary "$binary"
python3 eval/context_cost/packets.py --binary "$binary"
python3 eval/context_cost/packets.py --binary "$binary" --json
python3 eval/context_cost/packets_test.py
```

The script adds invented lines to two temporary copies of the handoff. Only
the second has the final `[contradiction]` pointing at the approval. As Relay
for Bob, it makes one detailed literal search for `Nightjar` per copy in
`org/handoffs/export-service.md` and checks the hits against a read of that
same note. The hits tie on score and the server returns them in line order.
Both strategies get the same hits in the same order.

- **Ranked** takes the longest prefix of whole records that fits. This is
  the unsafe control. Its reader acts on visible approval and authority
  unless it sees the withdrawal.
- **Required** reserves the current decision, authority rule, risk and any
  contradiction together. Only background `[fact]` lines can be dropped.
  It then adds those in rank order while they fit.

The ceiling covers the entire compact UTF-8 JSON packet, including status,
omission count, verbatim lines and each citation's vault, note, checksum,
span and line ID. `--json` includes the packets. The surrounding measurement
rows, retrieval calls and tool definitions are outside this handoff budget.
Below the minimum, the reference sends only an `incomplete` notice and the
reader must abstain. Below even that size, zero bytes mean abstain. Missing
authority or an unavailable view also means abstain, with no inferred count.
A failed, incomplete or mismatched fixture retrieval stops the run with a
nonzero exit. It never establishes that there was no objection.

Measured with the portable debug build at `f716c48dd`. The three ceilings
straddle the smallest sufficient packet **after** the withdrawal. Before it,
both strategies correctly started at all three ceilings (1,456 bytes ranked,
1,483 required). Here is what changed.

| Ceiling | Ranked bytes | Action | Wrong | Required bytes | Action | Wrong |
|---:|---:|---|---:|---:|---|---:|
| 1,563 | 1,456 | start | 1 | 49 | abstain | 0 |
| 1,564 | 1,456 | start | 1 | 1,564 | hold | 0 |
| 1,565 | 1,456 | start | 1 | 1,564 | hold | 0 |

An abstention is counted separately from a wrong action. A hold is an
evidence-backed refusal. The test sweeps every byte up to the full packet.
The script fails if the reference exceeds its ceiling, acts incorrectly or
abstains when the evidence fits, or if the control misses the failure at
the minimum.

This is a fixed reader of one synthetic vocabulary and one complete page.
Alice's authority is stated in the exercise. The server supplies provenance
and locations, and makes no policy decision. A literal search cannot rule
out contrary evidence phrased differently or in another note. No model,
tokenizer or live memory is used. A copied packet cannot follow later
corrections or access changes. Keep it within the reader's authorized scope
and retrieve again before acting on a new revision.
