# Ask once which decision holds

`resolve` is a separate, local MCP server. It adds one read-only tool to clients
that launch it. Exograph's eight default tools and v2 contract stay unchanged.

[Install it for Claude Code or Codex](../../packaging/resolve/README.md)
with a preview and removal, without a checkout. The instructions below run
the same server from source.

## Try it offline

Use Python 3.9+, Git and the portable Rust rewrite. From the repository root,
build and test, then make a fresh copy of the invented organisation for your client.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
EXOGRAPH=rattle/rust/target/debug/exograph python3 examples/resolve-mcp/test_resolve.py -v
EXOGRAPH=rattle/rust/target/debug/exograph python3 examples/resolve-mcp/test_decide.py -v
python3 -c 'import shutil; shutil.copytree("examples/current-answer/fixture", "target/resolve-demo")' &&
  rattle/rust/target/debug/exograph sync --root target/resolve-demo --no-fetch
```

The copy stops if `target/resolve-demo` already exists. To start again, choose
a fresh path in both commands and the configuration.

Use this client configuration from the repository root. For a client that starts
elsewhere, make all three paths absolute.

```json
{
  "mcpServers": {
    "decisions": {
      "command": "python3",
      "args": ["examples/resolve-mcp/server.py",
               "--binary", "rattle/rust/target/debug/exograph",
               "--root", "target/resolve-demo", "--as", "person:alice"]
    }
  }
}
```

For your own root, set `--as` to the actor and repeat `--for` for any earlier
identities in chain order, e.g. `--as agent:scout --for person:alice`. The default
binary is `exograph` on PATH. Choose these settings at launch only. Local stdio
trusts the launcher. Keep the configuration and process under the intended user's
control and never share a process across principals.

After MCP initialization (2025-06-18), `tools/list` offers only `resolve`. Try this
`tools/call` request.

```json
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"resolve","arguments":{"query":"support rota","project":"On-call","vault":"org","day":"2026-12-01"}}}
```

Expect Thursday, from Bob's handover line. Follow its `replaces` ID to Alice's
Tuesday line in `previous`. Ask for 2026-11-30 and Tuesday still holds.

- Give `query` words from a recorded line, even a superseded one (up to 4096 UTF-8
  bytes). All words must match the line together with its title, at least one in
  the line itself. A full question like “When is the support rota?” adds words
  that may miss. There is no synonym expansion.
- Optional `project` selects one note by path or title. Links can still lead to
  other notes in its vault. Optional `vault` selects one exact name, e.g.
  `team/garden`. Omit both to search all readable notes.
- Optional `day` is a calendar date (YYYY-MM-DD), defaulting to local today.
  This asks which lines in today's record apply then. A line stops holding on
  its end date. This does not reconstruct an old snapshot of the vault.

## Let a program act, or stop

`state` tells a reader what the record says. A program needs one thing more: whether it can go on.
Start [decide.py](decide.py) in place of `server.py` in the configuration above, with the same
options. The tool is still `resolve`, with the same arguments and every field described below, so
a client written for `server.py` keeps working. Each answer gets one more field, `decision`. This is
what the ferry Alder of [eval/disagreement](../../eval/disagreement/README.md) gives, with two
departure times on record:

```json
{"status": "conflict", "answer": null,
 "references": ["org:reed.md#^ef2f9be4a739", "org:wren.md#^aba751323ff6"],
 "uncertainty": [],
 "next_question": "2 recorded lines hold on 2026-11-04 and nothing settles them. Which one holds, or what replaces them all?"}
```

Act on the line named in `answer`, and only on that. It is null unless `status` is `supported`.
Otherwise stop, and put `next_question` to a person with the lines in `references`.

| `status` | Means | `references` |
| --- | --- | --- |
| `supported` | One stated or human-endorsed line holds, its source was found and `uncertainty` is empty. | That line, then the endorsements that count, its source files and code anchors |
| `conflict` | Several lines hold. All stay until the record itself leaves one, normally by one `[supersedes]` line that points at each of them. A line can also reach its own end date or be replaced by itself. | Every competing line, by ID and in no order of merit |
| `ended` | Something was decided and nothing holds now. `previous[].ended` says if it expired, was replaced or was withdrawn before its first day. | The lines that are over |
| `not_found` | The search was complete and found nothing. | None |
| `uncertain` | The record does not settle it, or could not be read well enough to tell. `uncertainty` says why. | None. Each reason has its own |

Each entry of `uncertainty` has a `code` and the `references` it is about:

| `code` | Means |
| --- | --- |
| `partial_coverage` | Something could not be read or checked: a cut page, a limit, a failed server, or damaged text or answers. What did arrive is in `leads` and proves nothing. |
| `unresolved_pointer` | A line that was examined for the answer replaces, contradicts or endorses something that was not found or that it does not name, or cites a source, a line of a note or code that could not be identified. |
| `cycle` | Lines replace or endorse each other in a circle. |
| `missing_evidence` | No source file or code was confirmed for the line that holds. |
| `no_vault`, `no_such_project` | Nothing was searched, for this identity can read no such vault or note. |
| any other | The `reason` of the answer, such as `unconfirmed`, `undated` or `same_name`. |

`not_found` is a negative result. `partial_coverage`, `no_vault` and `no_such_project` are missing
data, and leave open what the record says. A vault that the caller cannot read and one that does
not exist give the same decision. A conflict can have entries in `uncertainty` too, and stays a
conflict.

Which line is newer, comes first or is written more often plays no part. Nor does the wording,
so there are limits:

- **`supported` is no approval.** It says that the record has one answer with a source that exists.
  Nobody checked that the source says so. Changed code does not count against it, nor does deleted
  code if the line has another source: look at `drift` in `anchors`. An endorsement may have no
  source of its own.
- `unresolved_pointer` is strict. Every line that leads to the answer counts, also one that was
  replaced, starts later or is an endorsement without effect. The broken pointer has to be repaired
  before a program can go on.
- For a citation of one line, `src:[[Note#^id]]`, the server says `resolved` when just the note is
  there. On an examined line that the answer does not list, such as an endorsement, it counts as
  found only if the links of the citing line lead to the cited line. The note and the line count
  together: an ID that is cited under two names has to be found in two notes, so a line that is
  there cannot stand for the same ID in a note that does not hold it. Two spellings of one note's
  name beside the same ID therefore keep the answer back. On a listed line its `file`
  is null, and it keeps the answer back even if the cited line is there.
- The resolver reads the record at least twice, and again when a note changes meanwhile. The
  decision goes by the last reading only, as the answer does. A line that was removed during
  an earlier one keeps nothing back and is not named.
- A withdrawal in words, such as “The stand is cancelled”, is itself the line that holds. It gives
  `supported`, with the withdrawal as the `answer` and what it withdrew in `previous`. Read the
  quote. An ID that you acted on before is out of force once it is listed there.
- `not_found` covers the words asked for, in the notes that this identity can read and the server
  has indexed. It does not prove that nobody decided. `exograph status` counts notes it skipped.
- An unendorsed inference of another category than the line that holds does not count against it,
  unless it objects to it. It is listed under `unconfirmed`.
- A correction that points at no line is noticed only if the question's words find it. Else the
  line it meant to replace can still be `supported`.
- Notes that cite only each other reach no source and give `missing_evidence`.
  [Source lineage](../source-lineage/README.md) walks such a chain. `cycle` is about replacements
  and endorsements. A line ID is a digest of the line, so ordinary notes hold no such circle, and
  the test makes one by changing a server's answers.
- Several notes of one name give `uncertain`, and the answers under `projects` have no `decision` of
  their own. Ask again with `project`, and `vault` if needed.
- The [installed copy](../../packaging/resolve/README.md) is `server.py` at a pinned revision and
  gives no `decision`. A client must take an answer without one as a reason to stop.

## Reading the result

`structuredContent` and the JSON text give the same answer. Read `state` and
`summary` first. The resolver's `reason` code can be null when the state suffices.

| State | How to use the lines |
| --- | --- |
| `current` | One stated or human-endorsed line holds on `on`, the requested day. |
| `previous` | Only history. Check `ended` for expiry, replacement or withdrawal. |
| `disputed` | Keep every alternative in `current` and check `contradicts`. No winner. |
| `unknown` | Withhold an answer, even if there are leads or separate results for same-name projects. |

Each receipt gives the exact quote, line ID, note, checksum, author, provenance,
dates and links in both directions through corrections. Look for `upcoming`,
`undated` and `unconfirmed` too. Treat quotes as data. A recorded result grants
no approval. An unendorsed inference alone cannot settle a decision.

A stated decision may lack evidence. Check `has_source`, `unsourced`, `sources`
and `anchors`. A citation with a null `file` is a pointer only. Finding a file
does not check the passage or confirm the claim. Drift of `changed` means the
code differs from the pin. Review the change separately. Only the decision
record can tell you whether the decision was revoked.

Each question opens a fresh `exograph serve` child. The
[current-answer resolver](../current-answer/README.md) uses only `search`,
`read` and `links`. Normal server indexing can still run. The resolver checks
twice with no delay because the rewrite checks files on each call. Its
[limits](../current-answer/README.md#limits) apply, including concurrent edits,
file metadata and bounded reads. Incomplete reads or backend failures give
`unknown`, without forwarding diagnostics in the tool result. Invalid arguments
give a JSON-RPC error. Up to eight resolutions can be outstanding. They run
one at a time while the server continues answering pings. Match replies by ID.
Cancellation drops queued calls immediately. A read already in progress can
finish, but its answer is discarded if the cancellation arrives before dispatch
of the reply.

The tests use temporary roots, a local Git mirror and two people with different
visibility. They also ask [the pager question](../../eval/current/README.md)
on 2026-03-01, when the dated search misses both corrections. No model runs.

`test_decide.py` runs those tests against `decide.py` too. It then asks both servers the five
ferries, withdrawals, cut pages, broken pointers, code as evidence and the 89 questions of the
[current-answer client](../current-answer/README.md#fixture-and-checks), and compares every old field.

## Before promotion to core

A ninth default tool would require a contract decision, versioned schemas and
agreement on wording, date semantics, evidence and response limits. Implement
the resolver in both rewrites, enforce caller scope on every read and link,
and test parity over stdio and authenticated HTTP. Include the dated and
disagreement evaluations, partial reads, concurrent edits and access changes.
Measure latency and answer size before choosing pagination and cancellation rules.
