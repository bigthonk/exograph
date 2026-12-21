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
closed with `proved = False` or by weakening a contract. Planting a bug makes the build
fail on exactly the clause it breaks: `handle` passing `false` as the bit fails
`follows` and `opens_exactly`, `classify` skipping the capabilities check fails
`opens_bit`, `classify` reading `_meta` before an `initialize` that also carries
it fails `class` and `opens_bit`, and `is_string_list` testing for objects fails its
contract and loop invariant.

- **Decoding is total.** `jsonrpc::decode` is `#[total]`: for every byte slice it ends,
  does not panic and does no IO. So are `from_value`, `split_params`, `object_keys`,
  `ignorable`, `is_standard_method`, `RequestId::from_value` and `exact_integer`. Map
  reads use `exo_json_rt`'s total `Map::get`, `Map::contains_key` and `Value::get`,
  and `split_params` walks the map with the total `Map::iter` (measure: the entries
  left). The JSON parse is `exo_json_rt::parse_bytes`, which that crate proves
  total. `object_keys`' loop has the measure `length text - i`
  (`proofs/Invariants.antt`): each pass moves past a key string. Rattle also proves the
  absence of overflow, bad shifts, bad casts and bad indices, including the shift and
  the `u64 → i64` cast in `exact_integer`.
- **The opening decision is the twin's `start`, as a spec.** `specs/Lib.antt` writes
  the decision out over `exo_json_rt`'s model of a map (`lookup`, `keys_of`,
  `values_of`): `request_opens r` is false for `ping`, and otherwise true exactly for
  an `initialize` that rmcp reads (`init_ok`: no repeated `protocolVersion`,
  `capabilities` or `clientInfo`, a string version, `capabilities_ok` and
  `client_ok`, with rmcp's shapes for roots, sampling, elicitation, icons and the
  rest), or for a request whose `_meta` has a string protocol version `v` and
  well-formed client capabilities, that is not a `server/discover` with empty params,
  and whose `v` the server speaks (`is_supported`). Every reading in `opening.rt` has
  a contract that names its spec twin (`capabilities_ok`, `client_info`,
  `initialize_params`, `initialize_version`, `meta_version`, `meta_capabilities`,
  `meta_client`, `is_discover`, `is_repeated`, `supported` and the field helpers),
  except `missing_meta`, whose list of keys only the tests check, and all are
  `#[total]`. The loops
  over lists, map values and icons carry the invariant "the answer for the whole list
  is the answer for what is left" (`proofs/Invariants.antt`).
  `opening::classify`'s contract: `specs.class_tag result ≡ specs.request_tag
  request`, so the class is exactly the one `request_tag` names, in the twin's order
  (`ping`, a readable `initialize`, missing or malformed `_meta`, `server/discover`
  with empty params, an unsupported version, inline); `specs.class_opens result ≡
  specs.request_opens request` (the class opens exactly when the request does);
  `Inline v` only when `specs.meta_version request.meta ≡ Some v` (the string under
  `io.modelcontextprotocol/protocolVersion` in `_meta`) and `is_supported v`, and
  `Unsupported v` only when `meta_version` is `Some v`. The keys a `MissingMeta`
  carries are not in the contract.
  `opening::opens` is `specs.class_opens`.
- **`handle` follows the tables exactly.** `machine::handle` is `#[unconfined]` (the
  tools do IO) and its contract holds whatever `start`, `dispatch` and the tools do:
  - `result.state.phase ≡ specs.next_phase state.phase (specs.is_request message)
    (specs.message_opens message)`: the next phase is `phase::next` of the request bit
    and the opens bit of the message, so a starting session opens on exactly the
    requests that `request_opens` names (`opens_exactly`), and stays starting on the
    others; a failed session stays failed, an open one stays open, and a first message
    that is not a request fails the session;
  - a request gets exactly one answer unless the session has failed
    (`length result.out ≡ 1`); a notification, a response or an error response gets
    none; a failed session answers nothing;
  - a request is never fatal (`result.fatal ≡ None`).
  The proof goes through `phase::answers`, `phase::next` (clause `spec`:
  `result ≡ specs.next_phase phase request opens`), `classify` and `opens`.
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
  not failed. `phase::next` is `specs.next_phase`: `Failed` stays `Failed`, `Open`
  stays `Open`, `Start` with a message that is not a request becomes `Failed`, and
  `Start` with a request becomes `Open` or stays `Start` according to `opens`.

## Open goals

- **The spec of the opening decision is checked against the twin, not derived from
  it.** `request_opens`, `request_tag` and their readers are written from the twin's `start`,
  `initialize_params`, `missing_meta`, `capabilities_ok` and `client_info`; that the
  Rust twin decides the same is what `opening_matches_the_rust_twin` and the session
  tests check.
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
- The crate root stays `#![dialect(Rust)]` until the schema and rules can drop
  `//rust/crates/exo_regex` for a native regex crate; the plain modules opt in one by
  one. (exo_json_rt's accessor contracts, which this crate's proofs now use, closed
  the earlier gap that blocked the opening proofs.)
- `f64::fract` and `f64::abs` have contracts in terms of `plain_floats`, but an
  `f64 → i64` cast needs a proof that the value fits, so `exact_integer` reads the bits.
- `#[total]` on an enum does not cover a derived `Debug`. `phase::answers` matches
  the phase instead of calling `PartialEq`.
- Contracts cannot use a `bool` as a proposition. A bool result is written
  `result ≡ true`.

## Split

The library is about 6,100 lines, past the thousand-line mark in
`rattle/CONVENTIONS.md`. A clean split, each part depending only on the ones above
it: `frame`, `phase`, `jsonrpc` and `opening` (plain Rattle, proved, depending only on
`exo_json_rt`); `reply`, `schema`, `rules`, `error` and `contract`; `session`,
`machine` and `stdio`; `http`, `http_checks`, `limits` and `serde_text`. `http.rt`
alone is over a thousand lines. Inside it the cut is `exchange_agent`, `uuid_v4` and
`parse_event_id`, then the stream type.

## Lines

Library sources 6079 (of which the plain Rattle modules `frame`, `phase`, `jsonrpc`,
`opening` and `machine` are 1535), tests 4410, specs 338, proofs 98. The test root is
`src/tests.rt`.
