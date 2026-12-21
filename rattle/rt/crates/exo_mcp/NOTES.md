# exo_mcp_rt

Native Rattle port of `rattle/rust/crates/exo_mcp` (issue #10). The Bazel target and
crate name are `exo_mcp_rt` (`//rt/crates/exo_mcp:exo_mcp_rt`), so the differential
tests can link the Rust-dialect twin `//rust/crates/exo_mcp` beside it.

The twin depends on `//rust/crates/exo_json`, `exo_http`, `exo_regex` and
`exo_access`. This crate depends on those same dialect crates. It does not depend on
`exo_tools`: the twin does not, and `exo_tools` depends on `exo_mcp`. A dependency on
another stream's `*_rt` crate is not used.

## Layout

| Module | Dialect | Holds |
|---|---|---|
| `frame.rt` | plain Rattle | `content_range`, `skip_space`, `skip_string`, `skip_value`, `take_line`, `line_limit` |
| `phase.rt` | plain Rattle | `Phase`, `answers`, `next`, `fits` |
| the other `src/*.rt` | Rust dialect | the twin's modules, same API |
| `src/tests.rt` and `src/tests/` | Rust dialect | the twin's tests, plus `differential.rt` |

`jsonrpc` calls the proved scanners. Its wrappers keep the twin's answers on the two
edges the proved scanners refuse: `skip_space` past the end returns `at`, and
`skip_value` on a delimiter returns `at`. `stdio::content` calls `frame::content_range`.
`stdio::LineReader::next` asks `frame::take_line` for each buffer, and uses
`phase::fits` only while a line has no newline yet. `session::handle` builds its
output from `phase::answers` and writes the phase only with `phase::next`. `start`
returns whether the request opened the session and does not write the phase.

## What is proved

`bazel build //rt/crates/exo_mcp:exo_mcp_rt` proves every contract below. No goal is
closed with `proved = False` or by weakening a contract.

- **Framing is total and bounded.** `content_range`, `skip_space`, `skip_string`,
  `skip_value` and `take_line` are `#[total]`. A content range stays inside the line.
  A scanner that succeeds returns an index past its start and at most the length.
  `take_line` keeps a line only when it starts at `at`, ends inside the buffer, and
  is at most `max` bytes. `Kept` and `Over` also say that the byte before `end` is
  the first newline at or after `at` (`specs.first_nl`). `Over` says the line is
  longer than `max`. `Open` says there is no newline in `buf[at..]`
  (`specs.no_nl`). The loop invariant carries `no_nl` up to the scan index.
  Measures are in `proofs/Invariants.antt`. A scanner contract bounds a success; it
  does not say that every well-formed string or value succeeds. Those cases are
  tested.
- **The line limit is the spec.** `frame::line_limit` returns `specs.max_line`
  (16777216). `stdio::MAX_LINE` is `frame::MAX_LINE`, the same number.
- **A kept segment is within the budget.** `phase::fits(len, add, max)` is true
  exactly when `len + add ≤ max`, and then both `len` and `add` are at most `max`.
  `take_line` keeps a segment only when it is at most the budget it was given.
- **A decoded request is answered exactly once, unless the session has failed.**
  `phase::answers(phase, request)` is true exactly when `request` is true and the
  phase is not `Failed`. This is the rule for a message that reaches
  `session::handle`. A failed session answers nothing there. A notification, a
  response or an error response is not answered. `stdio::on_line` is outside that
  rule, as in the twin: a line that is JSON but not a message is answered with
  `-32600` without reading the phase, and a syntax error or an over-long line is
  dropped with no answer. `serve` stops at the first fatal handshake error, so it
  does not call `on_line` again on a failed session.
- **Session phases move only along the named edges.** `phase::next` is `#[total]`.
  `Failed` stays `Failed`. `Open` stays `Open`. `Start` with a message that is not a
  request becomes `Failed`. `Start` with a request becomes `Open` or stays `Start`,
  according to `opens`. The result is `Start` only if the phase was `Start`, and
  `Open` only from `Start` or `Open`.

## Open goals

- **`decode`, `handle`, `on_line`, `LineReader::next` and `serve` are not
  `#[total]`.** They call `exo_json`, and `handle` calls `Tools` and the schema.
  Those dialect crates have `.rs` roots, so their functions are unconfined, and a
  confined function cannot call them. The crate root is `#![dialect(Rust)]` for the
  same reason. JSON parsing itself is proved total in `exo_json_rt`; this stream
  depends on the dialect twin `//rust/crates/exo_json`, as the task requires, and
  does not re-prove that parser.
- **`handle` has no contract of its own.** It is dialect code. The proved facts are
  the contracts of `answers` and `next`. That `handle` calls them, pushes the
  answer only when `answers` is true, and writes only the phase `next` returns, is
  checked by the session tests and the differential walk, not by a proof of
  `handle`.
- **The `opens` bit is not proved.** `start` decides whether a request opens the
  session (`initialize`, or metadata of a version the server speaks). That decision
  reads JSON values from `exo_json`. `handle` passes the bit `start` returns to
  `next`. The twin's session tests and the differential corpus check the bit. A
  contract on `start` would need a confined JSON value.
- **`LineReader::next` has no contract.** It is dialect code and it does IO. Each
  call to `take_line` is proved, and a `Kept` segment is at most the budget passed
  in. That the budgets add up to `max` across fills is the reader's loop. The
  trickle differential test feeds one byte per read, so a line crosses fills,
  including a line of exactly `max`, a longer line, and a last line with no
  newline.
- **The response body is not proved.** Method dispatch, schema checks, rules and
  the tool result are the dialect port of the twin. The bytes of the response are
  checked against the twin.
- **HTTP session limits and the lockout are tested, not proved.** `http`,
  `http_checks`, `limits` and `serde_text` are the twin's dialect modules. Their
  tests, including the loopback cases, run in `exo_mcp_rt_test`.

## Differential tests

All of these compare with `//rust/crates/exo_mcp`:

- `decode_matches_the_rust_twin`: the same kind, and the same detail. A request
  compares id, method and repeated keys. A response or an error compares the id.
  A shape error compares `ignorable` and the id. A syntax error compares the kind
  and the offset. The corpus includes nested `params`, a string with `}`, `]` and
  a quote, a scalar last in an object, and a repeated key inside `params`.
- `stdio_matches_the_rust_twin`: conversations that open a session, call a tool,
  send bad lines, omit the final newline, start with a byte order mark, use
  `\r\n`, fail the handshake, and open on the 2026 metadata protocol. Output, log
  and the closed end match.
- `overlong_lines_match_the_rust_twin`: `serve_with` at `max = 16`, including a
  line of exactly 16 bytes and a longer one. Output and the drop log match.
- `trickle_lines_match_the_rust_twin`: `LineReader` and `serve_with` over a reader
  that yields one byte at a time, against the twin.
- `http_helpers_match_the_rust_twin`: `exchange_agent` and `parse_event_id`, and
  `MAX_LINE` against the twin.
- `framing_stays_inside_the_line` checks the proved bounds on short lines. It does
  not call the twin: the twin's `content` is private.
- `a_request_gets_one_response_and_the_phase_stays_valid`: one response per
  request, no response to a notification, an open session stays open, and a failed
  handshake stays failed and answers a later ping with nothing.

The twin's own unit tests are ported as well, including the reference tables and
the HTTP cases against the reference binary.

## Library gaps

- A `.rs` crate root makes every function of that crate unconfined. Search:
  `rattle/tests/dialect/README.md`, and the `.rs` roots under
  `rattle/rust/crates/exo_json`, `exo_http`, `exo_regex` and `exo_access`.
- `#[total]` on an enum does not cover a derived `Debug`. `phase::answers` matches
  the phase instead of calling `PartialEq`.
- Contracts cannot use a `bool` as a proposition. A bool result is written
  `result ≡ true`.

## Split

The library is about 5,500 lines, past the thousand-line mark in
`rattle/CONVENTIONS.md`. A clean split, each part depending only on the ones above
it: `frame` and `phase` (proved, no dialect dependency); `jsonrpc`; `schema`,
`rules`, `error` and `contract`; `session` and `stdio`; `http`, `http_checks`,
`limits` and `serde_text`. `http.rt` alone is over a thousand lines. Inside it the
cut is `exchange_agent`, `uuid_v4` and `parse_event_id`, then the stream type.

## Lines

Library sources 5463, tests 4068, specs 16, proofs 53. The test root is
`src/tests.rt`.
