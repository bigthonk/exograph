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

## Before promotion to core

A ninth default tool would require a contract decision, versioned schemas and
agreement on wording, date semantics, evidence and response limits. Implement
the resolver in both rewrites, enforce caller scope on every read and link,
and test parity over stdio and authenticated HTTP. Include the dated and
disagreement evaluations, partial reads, concurrent edits and access changes.
Measure latency and answer size before choosing pagination and cancellation rules.
