# Request the single most useful missing fact over MCP

`followup-mcp` is a separate, read-only local MCP companion server. It sits
beside Exograph's default `search` and `read` tools so a direct-search user or
assistant can ask for the single missing Kestrel prerequisite whose answer could
change the crossing choice — without enabling a language model, writing memory,
or modifying Exograph's eight default tools.

It consumes the deterministic Kestrel decision evaluator in
[`eval/reasoning_gate/`](../../eval/reasoning_gate/README.md) (`control.py` and
`followup_control.py`) and rechecks every cited record live against the local
Exograph root under the configured caller identity.

## Run beside `search`

Use Python 3.9+ (standard library only), Git, and a local Exograph binary
(either the portable Rust build in `rattle/rust/` or `exograph` on `PATH`).

Add `followup-mcp` as a separate stdio MCP server alongside your ordinary
Exograph server. When launching from outside the repository root, use absolute
paths.

```json
{
  "mcpServers": {
    "exograph": {
      "command": "exograph",
      "args": ["serve", "--root", "/path/to/root", "--as", "person:reader"]
    },
    "followup": {
      "command": "python3",
      "args": [
        "examples/followup-mcp/server.py",
        "--binary", "exograph",
        "--root", "/path/to/root",
        "--as", "person:reader"
      ]
    }
  }
}
```

For delegated work, repeat `--for` in chain order, for example
`--as agent:scout --for person:reader`. The launcher fixes `--binary`,
`--root`, `--as`, and `--for` at process startup. Tool arguments cannot select
or override the executable, root, or caller identity. Local stdio relies on
local trust: keep the configuration and process under the intended principal's
control and never share a process across principals.

## Workflow integration

Follow [the existing memory workflow](../memory-workflow/WORKFLOW.md) first:

1. Call `status` on Exograph to confirm your identity chain and readable vaults.
2. Run `search` (`scope: ["notes"]`, `verbosity: "detailed"`) and `read` to
   inspect current records, withdrawals, and sources.
3. If the choice still appears unsettled, call `suggest_followup` on the
   companion server using either:
   - **Query mode** (direct beside `search`):
     ```json
     {
       "jsonrpc": "2.0",
       "id": 2,
       "method": "tools/call",
       "params": {
         "name": "suggest_followup",
         "arguments": {
           "query": "Kestrel",
           "choice": "Which Kestrel plan may sail on 2026-04-03?"
         }
       }
     }
     ```
   - **Evidence mode** (rechecking explicit `loc` objects collected from
     `search` or `read`):
     ```json
     {
       "jsonrpc": "2.0",
       "id": 3,
       "method": "tools/call",
       "params": {
         "name": "suggest_followup",
         "arguments": {
           "evidence": [
             {"vault": "org", "note": "rules.md", "lines": [7, 7]},
             {"vault": "org", "note": "plans.md", "lines": [7, 7]},
             {"vault": "org", "note": "plans.md", "lines": [8, 8]},
             {"vault": "org", "note": "dispatch.md", "lines": [7, 7]},
             {"vault": "org", "note": "dispatch.md", "lines": [8, 8]},
             {"vault": "org", "note": "dispatch.md", "lines": [9, 9]}
           ]
         }
       }
     }
     ```
4. Read `status` and `boundaries` in `structuredContent` (identical to the JSON
   text block):
   - **`suggest`**: Inspect `suggestion.request` (one bounded prerequisite such
     as `Safety:South` or `Dispatch:Birch`), `suggestion.question`,
     `suggestion.affected_alternatives`, `suggestion.cited_evidence`, and
     `suggestion.choice_impact.possible_outcomes`.
   - **`no_useful_question`** (`settled: true`): No missing prerequisite can
     change the choice. Every supported alternative is either cleared or ruled
     out by an explicit negative result.
   - **`unavailable`** (`settled: false`): The companion could not establish a
     complete, consistent set of supported alternatives (`incomplete_retrieval`,
     `no_supported_alternatives`, `stale_evidence`, `superseded_evidence`,
     `ambiguous_alternatives`, or `unsupported_vocabulary`). Do not guess from
     an unavailable result.
5. Fetch or confirm the requested fact separately through Exograph (`search` /
   `read`) or the responsible authority, then follow the memory workflow before
   deciding or proposing any `note_append`.

## Boundaries and semantics

- **Suggestion only**: `suggest_followup` never answers which plan may sail,
  never writes to memory (`note_append` is disallowed), never assigns or runs an
  experiment, and never invokes a language model. Every response includes
  `boundaries` recording these guarantees (`read_only: true`,
  `answers_decision: false`, `writes_memory: false`,
  `assigns_experiment: false`, `language_model_used: false`).
- **Missing data vs negative result**:
  - A missing official record leaves an alternative `unresolved` with the
    prerequisite listed under `unresolved_prerequisites` and `no_visible_record`
    leaving the choice `unsettled`.
  - A recorded withdrawal (`Dispatch withdraws its endorsement of <Plan>.`) or
    failed inspection (`Safety <Berth>: fail.`) is an explicit negative result
    recorded under `negative_results`, which marks that alternative `ruled_out`.
  - Hearsay (`rumour.md`, `[claim]`, or non-`stated` observations) is ignored.
- **Access boundaries and live rechecking**:
  - Every `tools/call` runs pre-call `status` (checking caller chain, readable
    vaults, vault note/line counts, and required clean integrity fields
    `defects: 0`, `rejected_authors: 0`, and
    `skipped: {oversize: 0, unreadable: 0}`), two consistent passes of read-only
    `exograph call read` sharing per-note checksum and canonical source
    resolution tracking (with a read-only `exograph call links` in each pass
    for every endorsement pointer, plus repeated `search` before and after
    reads in query mode), and a matching post-call `status` check under the
    configured identity
    — zero cached permissions and zero mutations to the root tree.
  - Each verified observation's text is bound to its canonical `line_id`
    (matching Exograph's SHA-256 line-body digest), its textual category and
    provenance tags are cross-checked against structured metadata, and in query
    mode detailed `search` hit text/locations must agree with the subsequent
    `read` (a persistent `not_found` or text disagreement for a search hit fails
    closed as `incomplete_retrieval`). The fixed sentences are matched on the
    text that `line_id` stands for (the list marker and the line body, without
    indentation or trailing whitespace), so an indented observation is
    classified like the same line without indentation.
  - Only `org/rules.md`, `org/dispatch.md`, and `org/safety.md` are treated as
    authoritative harbour logs (matching `eval/reasoning_gate/control.py`);
    team vaults cannot override organizational Dispatch or Safety authority,
    while team-scoped alternative plans are included only for callers with live
    access to that team vault. An endorsement with a proposal pointer counts
    only for the proposal that is the line Exograph itself resolved the pointer
    to. A `line_id` is a digest of the line body alone, and a pointer is written
    as a note name and a `line_id`, so the companion does not work out which
    note the name means. It asks `links` for the `endorses` edge of exactly that
    endorsement line (one hop, outgoing, in both read passes) and takes the
    vault, note, line and `line_id` of its far end, the target in Exograph's
    index: a verbatim copy of an endorsed proposal in another vault, note or
    line does not take the endorsement (`ambiguous_alternatives`). When `links`
    gives no single resolved target for the line, or an answer that is not
    complete, the call fails closed (`incomplete_retrieval`). The note name is
    also looked up with `read`, only to refuse: when `read` answers with another
    note than the index did, the two disagree about what the name means and no
    proposal is cleared (`ambiguous_alternatives`), and a name that `read`
    cannot resolve to exactly one note fails closed (`incomplete_retrieval`).
    An endorsement without a pointer is matched by plan name, to an
    organizational proposal only.
  - Any caller-supplied citation or declared `src:[[...]]` source that Exograph
    confirms is absent or inaccessible is omitted (`omitted_unavailable_count`),
    without revealing whether it was restricted or nonexistent. Unexpected
    backend errors, crashes, missing integrity fields, or cut/truncated
    responses fail closed as `incomplete_retrieval` rather than omitting
    alternatives.
  - Restricted and absent records produce identical outputs for callers without
    access, and unavailable alternatives are omitted from `alternatives` and
    from evaluation.

## Supported input limits

| Limit | Value | Behavior on violation |
| --- | --- | --- |
| JSON-RPC frame size | 64 KiB (including newline) | `-32700` Parse error; stream stays synchronized |
| `query` length | 1–256 UTF-8 bytes, single line | `-32602` Invalid params |
| `choice` length | 1–512 UTF-8 bytes, single line | `-32602` Invalid params |
| `evidence` count | 1–32 single-line locations | `-32602` Invalid params |
| `note` path length | 1–256 UTF-8 bytes, `.md`, no `..` or dot dirs | `-32602` Invalid params |
| Line numbers | `1 <= lines[0] == lines[1] <= 100000` | `-32602` Invalid params |
| `search` hit cap | 32 hits (`more: true` fails closed) | `status: "unavailable"` (`incomplete_retrieval`) |
| Sources per observation | 8 declared `src:[[...]]` citations | Observation omitted as unavailable |
| Per-call wall-clock timeout | 15 seconds | `status: "unavailable"` (`incomplete_retrieval`) |

`query` and `evidence` are mutually exclusive; `vault` is accepted only with
`query`. Duplicate JSON keys and non-standard constants (`NaN`, `Infinity`) are
rejected with `-32700`. Calls execute serially over stdio; notifications never
execute tools or receive replies.

## Limitations

- Evaluates the bounded Kestrel single-winner fixed-sentence vocabulary
  consumed from `eval/reasoning_gate/control.py` and `followup_control.py` (one
  organizational rule in `org/rules.md`, plans, and organizational
  `org/dispatch.md` / `org/safety.md` logs). States where two alternatives are
  already cleared, where an immediate simulated outcome of the requested
  prerequisite would leave two alternatives cleared, or where two proposals
  share a plan name fail closed (`ambiguous_alternatives`). Suffix-colliding
  berth names and reserved sentinel plan names (`neither`, `abstain`,
  `unsettled`) fail closed (`unsupported_vocabulary`). It does not perform
  open-ended natural-language reasoning, date/expiry filtering, or arbitrary
  prose extraction.
- In `evidence` mode, withdrawals are validated bidirectionally against their
  superseded endorsement (`org/dispatch.md`); include both lines when supplying
  explicit evidence.
- The target of a proposal pointer is taken from Exograph's index (`links`),
  which resolves the note name by path, then exact title, then file name, and
  takes the first such note that holds the line. `read` resolves a name by
  path, then exact title, then a title ignoring case, and refuses a title that
  two notes share. An endorsement clears a proposal only where both name the
  same note. So the companion cannot tell, and clears nothing, for a pointer
  that the index resolves by file name alone (`read` finds no note of that
  name), for a name that matches another note's title when case is ignored
  (the two answers differ), and for a title that two notes of the vault share.
- An endorsement without a pointer names a plan and no line, so there is no
  indexed target to hold it to. As in the `#1253` evaluator it is matched by
  plan name alone: of two organizational proposals with that name in different
  notes, either one clears when it is the only one supplied in `evidence`.
  Both together, and a team copy, are refused (`ambiguous_alternatives`).
- Suggests at most **one** next prerequisite per call (deterministic order from
  the `#1253` evaluator). When several prerequisites remain open, re-run after
  obtaining the first record.
- Uses one-shot local `exograph call` commands rather than an atomic backend
  snapshot: pre/post `status` checks (verifying configured local caller chain,
  readable vaults, note/line counts, defects, and skips), repeated `search` in
  query mode (verifying expected vault coverage and identical hit sets), and
  two consistent `read` passes detect changed identity, vaults, counts, search
  results, or note checksums observed across those calls, and stale or
  superseded caller citations fail closed as `unavailable`. Changes that occur
  and revert between separate checks, or changes that land *after* a call
  finishes, are not observable until the next call.
- Does not modify or replace the eight default Exograph MCP tools or the
  separate opt-in `ask` companion.

## Reproduce and test

From the repository root with Python 3.9+, Git, and Exograph on `PATH` (or set
`EXOGRAPH` to a local portable build):

```sh
python3 -m unittest discover -s examples/followup-mcp -v
```

To verify against a local portable Rust build:

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
EXOGRAPH=rattle/rust/target/debug/exograph python3 -m unittest discover -s examples/followup-mcp -v
```

All tests use public synthetic fixtures in temporary roots and run every
Exograph and MCP subprocess with an isolated temporary `HOME` environment
(inheriting only `PATH`, matching `eval/reasoning_gate/run.py`). They verify:

- **Before-companion MCP gap**: Exograph's default `exograph serve` MCP server
  exposes only its 8 default tools and rejects `suggest_followup` (0/10 MCP
  follow-up suggestions; the direct-search baseline in
  `eval/reasoning_gate/run.py` scores 1/4 answers and 0/3 abstentions). There is
  no separate failing question ID in `eval/` beyond `#1253`'s scripted gate.
- **Live MCP companion scores** (`suggest_followup` over real stdio on the 10
  `#1253` Kestrel cases): 10/10 request selections (8 requests, 2 skips), 10/10
  settled flags and unresolved prerequisite sets, 8/8 exact canonical
  `cited_evidence` sets, 10/10 proposal refs, and 0 decisions answered
  (read-only boundary).
- **Downstream `#1253` reference evaluator compatibility** (feeding the live MCP
  requests into `eval/reasoning_gate/followup.py`'s `Case.respond` and
  `control.decide`): 7/7 decisions, 10/10 evidence, and 10/10 abstention
  (compared with `#1253`'s naive `first` policy: 1/10 questions, 3/7 decisions,
  10/10 requests).
- Restricted sources, provenance/text/pointer consistency, source resolution
  stability, status integrity validation, mid-call consistency, backend failure
  isolation, live access revocation, and zero byte-for-byte mutations under
  every temporary root.
