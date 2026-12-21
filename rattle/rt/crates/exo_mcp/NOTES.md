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
| `frame.rt` | plain Rattle | `content_range`, `skip_space`, `skip_string`, `skip_value`, `take_line` |
| `phase.rt` | plain Rattle | `Phase`, `answers`, `next`, `fits` |
| the other `src/*.rt` | Rust dialect | the twin's modules, same API |
| `src/tests.rt` and `src/tests/` | Rust dialect | the twin's tests, plus `differential.rt` |

`jsonrpc` calls the proved scanners. `stdio::content` calls `frame::content_range`.
`stdio::LineReader` keeps a line only while `phase::fits` is true. `session::handle`
answers a message only when `phase::answers` is true, and writes the next phase with
`phase::next`.

## What is proved

`bazel build //rt/crates/exo_mcp:exo_mcp_rt` proves every contract below. No goal is
closed with `proved = False` or by weakening a contract.

- **Framing is total and bounded.** `content_range`, `skip_space`, `skip_string`,
  `skip_value` and `take_line` are `#[total]`. A content range stays inside the line.
  A scanner that succeeds returns an index past its start and at most the length.
  `take_line` keeps a line only when it starts at `at`, ends inside the buffer, and
  is at most `max` bytes. A line longer than `max` is `Over`, and its end is still
  inside the buffer. Loop measures are in `proofs/Invariants.antt`.
- **A kept stdio line is within the limit.** `phase::fits(len, add, max)` is true
  exactly when `len + add ≤ max`, and then both `len` and `add` are at most `max`.
  The reader drops the line when `fits` is false, so a `Line::Whole` it returns is
  at most `max` bytes. The reader itself is dialect code: it does IO.
- **Every request of a live session gets exactly one response.**
  `phase::answers(phase, request)` is true exactly when `request` is true and the
  phase is not `Failed`. `handle` pushes one outgoing message when `answers` is
  true, and none when it is false. A failed session answers nothing, including a
  later request. A notification, a response or an error response is not answered.
- **Session phases move only along the named edges.** `phase::next` is `#[total]`.
  `Failed` stays `Failed`. `Open` stays `Open`. `Start` with a message that is not a
  request becomes `Failed`. `Start` with a request becomes `Open` or stays `Start`,
  according to `opens`. The result is `Start` only if the phase was `Start`, and
  `Open` only from `Start` or `Open`. `handle` writes the phase `next` returns.

## Open goals

- **`decode`, `handle`, `on_line` and `serve` are not `#[total]`.** They call
  `exo_json`, and `handle` calls `Tools` and the schema. Those dialect crates have
  `.rs` roots, so their functions are unconfined, and a confined function cannot
  call them. The crate root is `#![dialect(Rust)]` for the same reason. JSON parsing
  itself is proved total in `exo_json_rt`; this stream depends on the dialect twin
  `//rust/crates/exo_json`, as the task requires, and does not re-prove that parser.
- **The `opens` bit is not proved.** `start` decides whether a request opens the
  session (`initialize`, or metadata of a version the server speaks). That decision
  reads JSON values from `exo_json`. `handle` reads the phase `start` left and
  passes it to `next`. The twin's session tests and the differential corpus check
  the bit. A contract on `start` would need a confined JSON value.
- **The response body is not proved.** Method dispatch, schema checks, rules and
  the tool result are the dialect port of the twin. The proof covers how many
  responses leave `handle`, and which phase it writes. The bytes of the response
  are checked against the twin.
- **HTTP session limits and the lockout are tested, not proved.** `http`,
  `http_checks`, `limits` and `serde_text` are the twin's dialect modules. Their
  tests, including the loopback cases, run in `exo_mcp_rt_test`.

## Differential tests

`differential_matches_the_rust_twin` is three checks, all against
`//rust/crates/exo_mcp`:

- `decode` on a corpus of requests, notifications, responses, repeats, trailing
  text and non-messages: the same kind, and for a request the same method, id and
  repeated keys.
- `stdio::serve` on conversations that open a session, call a tool, send bad lines,
  omit the final newline, start with a byte order mark, fail the handshake, and
  open on the 2026 metadata protocol. Output, log and the closed/fatal end match.
- Framing bounds on short lines, and the session walk: one response per request,
  no response to a notification, a failed handshake stays failed and answers a
  later ping with nothing.

The twin's own unit tests are ported as well, including the reference tables and
the HTTP cases.

## Library gaps

- A `.rs` crate root makes every function of that crate unconfined. Search:
  `rattle/tests/dialect/README.md`, and the `.rs` roots under
  `rattle/rust/crates/exo_json`, `exo_http`, `exo_regex` and `exo_access`.
- `#[total]` on an enum does not cover a derived `Debug`. `phase::answers` matches
  the phase instead of calling `PartialEq`.
- Contracts cannot use a `bool` as a proposition. A bool result is written
  `result ≡ true`.

## Lines

Library sources 5412, tests 3815, specs 7, proofs 52. The test root is
`src/tests.rt`.
