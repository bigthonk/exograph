# exo_mcp_rt

Native Rattle port of `rattle/rust/crates/exo_mcp` (issue #10). The Bazel target and
crate name are `exo_mcp_rt` (`//rt/crates/exo_mcp:exo_mcp_rt`), so the differential
tests can link the Rust-dialect twin `//rust/crates/exo_mcp` beside it.

The twin depends on `//rust/crates/exo_json`, `exo_http`, `exo_regex` and
`exo_access`. This crate depends on those same dialect crates, and on
`//rt/crates/exo_json:exo_json_rt` for the values it decodes (the task allows that one
native dependency). It does not depend on `exo_tools`: the twin does not, and
`exo_tools` depends on `exo_mcp`.

## Layout

| Module | Dialect | Holds |
|---|---|---|
| `frame.rt` | plain Rattle | `content_range`, `skip_space`, `skip_string`, `skip_value`, `take_line`, `line_limit` |
| `phase.rt` | plain Rattle | `Phase`, `answers`, `next`, `fits` |
| `jsonrpc.rt` | plain Rattle | `RequestId`, `Request`, `Notification`, `Incoming`, `DecodeError`, `decode` and its readers, over `exo_json_rt` values |
| `opening.rt` | plain Rattle | `ClientInfo`, the protocol constants, `classify`, `opens`, `supported`, and rmcp's readings of `initialize`, `_meta`, capabilities and `clientInfo` |
| `machine.rt` | plain Rattle | `handle` (re-exported as `session::handle`), `#[unconfined]`, with a contract |
| `reply.rt` | Rust dialect | `Outgoing`, `RpcError`, `RequestId::to_value`, `Debug` for the decoded messages, and `to_twin` / `map_to_twin` |
| the other `src/*.rt` | Rust dialect | the twin's modules, same API |
| `src/tests.rt` and `src/tests/` | Rust dialect | the twin's tests, plus `differential.rt` |

`jsonrpc` calls the proved scanners. Its wrappers keep the twin's answers on the two
edges the proved scanners refuse: `skip_space` past the end returns `at`, and
`skip_value` on a delimiter returns `at`. `stdio::content` calls `frame::content_range`.
`stdio::LineReader::next` asks `frame::take_line` for each buffer, and uses
`phase::fits` only while a line has no newline yet.

`handle` matches the message. For a request it asks `phase::answers`; if the session
has failed it answers nothing. Otherwise it classifies the request
(`opening::classify`), takes the bit `opening::opens` of that class, gets the answer
from `session::start` (before the session opens, which branches on the same class) or
`session::dispatch`, writes the phase once with `phase::next`, and pushes the one
answer. Any other message gets no answer, and the phase `phase::next(was, false, _)`.
`start` and `dispatch` are the twin's dialect code; they build the answer, and do not
decide the phase or the answer count.

## API differences from the twin

- `Request.params`, `Request.meta`, `Notification.params` and `Notification.meta` are
  `exo_json_rt::Map`s, and `RequestId::from_value`, `session::meta_version`,
  `missing_meta`, `capabilities_ok` and `client_info` read `exo_json_rt` values. That
  is what makes `decode` and `classify` total. `DecodeError::Syntax` holds an
  `exo_json_rt::Error` (same kinds, offsets and `Display`).
- `Request`, `Notification` and `Incoming` derive `Clone` but not `PartialEq`, because
  `exo_json_rt::Map` has no `PartialEq` (its NOTES say why). `Debug` is written by hand
  in `reply.rt` and prints the maps as JSON.
- `Outgoing`, `RpcError`, `Tools`, `CallContext`, the schema and the rules keep the
  twin's `exo_json` values. `session::dispatch` converts the `tools/call` arguments
  with `reply::map_to_twin`, which keeps the keys in order and each number as the
  same kind (integer or float).
- `RequestId::from_value` reads a float id from its bits (`exact_integer`), not with
  `fract`, `abs` and `as`. The answers are the same; the differential test checks them.

## What is proved

`bazel build //rt/crates/exo_mcp:exo_mcp_rt` proves every contract below. No goal is
closed with `proved = False` or by weakening a contract. Planting a false clause in
`handle` and in `classify` makes the build fail on exactly that clause.

- **Decoding is total.** `jsonrpc::decode` is `#[total]`: for every byte slice it ends,
  does not panic and does no IO. So are `from_value`, `split_params`, `object_keys`,
  `ignorable`, `is_standard_method`, `RequestId::from_value`, `exact_integer`, `field`
  and `lookup`. The JSON parse is `exo_json_rt::parse_bytes`, which that crate proves
  total. `object_keys`' loop has the measure `length text - i`
  (`proofs/Invariants.antt`): each pass moves past a key string. Rattle also proves the
  absence of overflow, bad shifts, bad casts and bad indices, including the shift and
  the `u64 → i64` cast in `exact_integer`.
- **The opening decision is total, and tied to the method.**
  `opening::classify` and every reading it makes (`initialize_params`,
  `capabilities_ok`, `client_info`, `meta_version`, `missing_meta`, `is_discover`) are
  `#[total]`. Its contract: a request named `ping` is `Ping`; `Initialize` only for a
  request named `initialize`; `Discover` only for one named `server/discover`; and
  `Inline v` only when `v` is one of the five versions in `SUPPORTED_VERSIONS`
  (`specs.Supported`) and the method is not `ping`. `opening::opens` is true exactly
  for `Initialize` and `Inline _`. `opening::supported(v)` is true exactly when
  `specs.Supported v`. Method names and versions are compared as their bytes
  (`specs.ping`, `specs.initialize`, `specs.discover`).
- **`handle` follows the tables.** `machine::handle` is `#[unconfined]` (the tools do
  IO) and its contract holds whatever `start`, `dispatch` and the tools do:
  - a request gets exactly one answer unless the session has failed
    (`length result.out ≡ 1`); a notification, a response or an error response gets
    none; a failed session answers nothing;
  - a request is never fatal (`result.fatal ≡ None`);
  - a failed session stays failed, an open session stays open, a session whose first
    message is not a request fails, and a request to a starting session leaves it
    starting or open;
  - `ping` to a starting session leaves it starting (`specs.IsPing`);
  - a starting session becomes open only on a request that is named `initialize` or
    is not named `ping` (`specs.Opens`).
  The proof goes through `phase::answers` (with the new clause `refused_request`),
  `phase::next` (with the new clause `opened_by_bit`), `classify` and `opens`.
- **Framing is total and bounded.** `content_range`, `skip_space`, `skip_string`,
  `skip_value` and `take_line` are `#[total]`. A content range stays inside the line.
  A scanner that succeeds returns an index past its start and at most the length.
  `take_line` keeps a line only when it starts at `at`, ends inside the buffer, and
  is at most `max` bytes. `Kept` and `Over` also say that the byte before `end` is
  the first newline at or after `at` (`specs.first_nl`). `Over` says the line is
  longer than `max`. `Open` says there is no newline in `buf[at..]`
  (`specs.no_nl`). A scanner contract bounds a success; it does not say that every
  well-formed string or value succeeds. Those cases are tested.
- **The line limit is the spec.** `frame::line_limit` returns `specs.max_line`
  (16777216). `stdio::MAX_LINE` is `frame::MAX_LINE`, the same number.
- **A kept segment is within the budget.** `phase::fits(len, add, max)` is true
  exactly when `len + add ≤ max`, and then both `len` and `add` are at most `max`.
- **The tables.** `phase::answers` is true exactly for a request to a session that has
  not failed. `phase::next`: `Failed` stays `Failed`, `Open` stays `Open`, `Start`
  with a message that is not a request becomes `Failed`, and `Start` with a request
  becomes `Open` or stays `Start` according to `opens`.

## Open goals

- **That `handle` passes `opens(classify(request))` to `next` is read from the code,
  not proved.** A clause cannot name a Rattle function, and `classify` has no spec
  twin (it would need a spec of a map's contents, below). So the contract bounds the
  phase from both sides (failed and open stay, a non-request fails a starting session,
  a request leaves it starting or open, `ping` leaves it starting, it opens only on
  `initialize` or a method other than `ping`) but does not force the open edge: a
  `handle` that always passed `false` would meet it too. The twin's session tests and
  `opening_matches_the_rust_twin` check that the edge is taken.
- **Which version opens the session is not tied to `_meta`.** `classify`'s `Inline v`
  says `v` is supported, not that `v` is the string under
  `io.modelcontextprotocol/protocolVersion` in the request's `_meta`. Likewise
  `Initialize` says the method is `initialize`, not that the params passed rmcp's
  shape checks, and `Discover` does not say the params were empty. Stating those needs
  a spec of a map's contents, and `exo_json_rt`'s `Map::keys`, `Map::values`,
  `Map::is_empty` and `Value::as_str` have no `ensures` that link their results to the
  map's model (see "Library gaps"). The readings are total and the differential tests
  compare them with the twin.
- **The answer is not proved to answer the request.** `handle` proves how many answers
  there are, not their ids or bodies. The bodies come from `session::start` and
  `dispatch` (dialect code, the twin's port), the schema, the rules and the tools;
  their bytes are checked against the twin.
- **`stdio::on_line`, `LineReader::next` and `serve` have no contract.** They are
  dialect code that does IO. `on_line` is outside the one-response rule, as in the
  twin: a line that is JSON but not a message is answered with `-32600` without
  reading the phase, and a syntax error or an over-long line is dropped. Each
  `take_line` call is proved; that the budgets add up across fills is tested, by the
  trickle differential test.
- **`reply::map_to_twin` is not proved to keep the JSON.** It is a dialect copy,
  bounded at 128 levels (deeper than the parser allows). It keeps the key order and
  the number kind; `values_cross_to_the_twin_unchanged` compares it with the twin's
  parse of the same text.
- **HTTP session limits and the lockout are tested, not proved.** `http`,
  `http_checks`, `limits` and `serde_text` are the twin's dialect modules.

## Differential tests

All of these compare with `//rust/crates/exo_mcp`:

- `decode_matches_the_rust_twin`: the same kind, and the same detail. A request
  compares id, method, repeated keys, and `params` and `_meta` printed as JSON; a
  notification compares method, `params` and `_meta`. A response or an error compares the id.
  A shape error compares `ignorable` and the id. A syntax error compares the kind
  and the offset. The corpus has nested `params`, a string with `}`, `]` and a quote,
  repeated keys in and around `params` and `_meta`, escaped and repeated non-ASCII
  keys, float ids at the edges of 2^53, `-0.0`, a subnormal, error codes at the edges
  of `i32`, a byte order mark, invalid UTF-8, and two values in a row.
- `cut_and_mutated_lines_match_the_rust_twin`: every prefix of every corpus line, and
  every byte replaced by each of `"{}[],:\0 a`.
- `ids_match_the_rust_twin`: `RequestId::from_value` on 46 values, among them
  `4503599627370495.5`, `±9007199254740991.0`, `±9007199254740992.0`, `5e-324`,
  `1.7976931348623157e308`, `i64::MIN`, `u64::MAX`, strings and non-numbers.
- `opening_matches_the_rust_twin`: a first request of each class `classify` names
  (`ping` with and without metadata, `initialize` with a good, an unknown, a
  repeated-key and a bad-shape params, `server/discover` with empty and non-empty
  params, missing or malformed metadata, an unsupported version, a `tools/call` with
  the metadata of each supported version, a notification and a response), then
  `ping`, `tools/list` and `tools/call`. Output, log and the closed end match.
- `stdio_matches_the_rust_twin`: conversations that open a session, call a tool,
  send bad lines, omit the final newline, start with a byte order mark, use
  `\r\n`, fail the handshake, and open on the 2026 metadata protocol.
- `overlong_lines_match_the_rust_twin` and `trickle_lines_match_the_rust_twin`: the
  line limit at `max = 16`, and a reader that yields one byte at a time.
- `values_cross_to_the_twin_unchanged`: `to_twin` and `map_to_twin` against the
  twin's parse of the same text: the printed JSON (key order, number kinds) and `==`.
- `http_checks_match_the_rust_twin`: `is_legacy_request`,
  `validate_request_meta_version`, `validate_standard_headers` and
  `has_per_request_version` on 11 bodies (`initialize`, `ping`, notifications, a
  response, 2026 requests with and without metadata, `tools/call` with a good and a
  bad name, `server/discover`) under 9 header sets (no version, old and new
  versions, matching and mismatched `Mcp-Method` and `Mcp-Name`, a repeated header,
  an unknown version). The HTTP transport itself is covered by the twin's ported HTTP
  tests.
- `http_helpers_match_the_rust_twin`: `exchange_agent`, `parse_event_id`, `MAX_LINE`
  and the embedded contract text.
- `framing_stays_inside_the_line` and
  `a_request_gets_one_response_and_the_phase_stays_valid` check the proved bounds and
  the session rules at run time.

Planting a sign error in `exact_integer` fails `decode_matches_the_rust_twin` and
`ids_match_the_rust_twin`; dropping `2024-11-05` from `supported` fails
`opening_matches_the_rust_twin`.

The twin's own unit tests are ported as well, including the reference tables and
the HTTP cases against the reference binary.

## Library gaps

- A `.rs` crate root makes every function of that crate unconfined. Search:
  `rattle/tests/dialect/README.md`, and the `.rs` roots under
  `rattle/rust/crates/exo_json`, `exo_http`, `exo_regex` and `exo_access`.
- `exo_json_rt`'s `Map::get`, `Map::contains_key` and `Map::insert` are not
  `#[total]` (`rt/crates/exo_json/src/map.rt`), so total code here scans
  `Map::keys()` itself (`jsonrpc::lookup`) and builds maps with
  `Map::from_entries`. `Map::keys`, `Map::values`, `Map::is_empty` and the
  `Value::as_*` accessors are `#[total]` but have no `ensures`, so a contract here
  cannot say what a map holds. Search: `grep -n 'pub fn' rt/crates/exo_json/src/map.rt`.
- `f64::fract` and `f64::abs` have contracts in terms of `plain_floats`, but an
  `f64 → i64` cast needs a proof that the value fits, so `exact_integer` reads the bits.
- `#[total]` on an enum does not cover a derived `Debug`. `phase::answers` matches
  the phase instead of calling `PartialEq`.
- Contracts cannot use a `bool` as a proposition. A bool result is written
  `result ≡ true`.

## Split

The library is about 6,000 lines, past the thousand-line mark in
`rattle/CONVENTIONS.md`. A clean split, each part depending only on the ones above
it: `frame`, `phase`, `jsonrpc` and `opening` (plain Rattle, proved, depending only on
`exo_json_rt`); `reply`, `schema`, `rules`, `error` and `contract`; `session`,
`machine` and `stdio`; `http`, `http_checks`, `limits` and `serde_text`. `http.rt`
alone is over a thousand lines. Inside it the cut is `exchange_agent`, `uuid_v4` and
`parse_event_id`, then the stream type.

## Lines

Library sources 6023 (of which the plain Rattle modules `frame`, `phase`, `jsonrpc`,
`opening` and `machine` are 1479), tests 4387, specs 49, proofs 61. The test root is
`src/tests.rt`.
