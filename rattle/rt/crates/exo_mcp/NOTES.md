# exo_mcp_rt

Native Rattle port of `rattle/rust/crates/exo_mcp` (issue #10). The Bazel target and
crate name are `exo_mcp_rt` (`//rt/crates/exo_mcp:exo_mcp_rt`), so the differential
tests can link the Rust-dialect twin `//rust/crates/exo_mcp` beside it.

The twin depends on `//rust/crates/exo_json`, `exo_http`, `exo_regex`, `exo_config`
and `exo_access`. This crate depends only on their native rewrites `exo_json_rt`,
`exo_http_rt`, `exo_regex_rt`, `exo_config_rt` and `exo_access_rt`. The crate root is plain and
`#![total]`: a function is total unless it says `#[partial]`, and does no IO unless it
says `#[unconfined]`. The differential tests depend on `//rust/crates/exo_mcp`,
`exo_json`, `exo_http` and `exo_access` (`exo_regex` comes in through `exo_mcp`). It
does not depend on `exo_tools`: the twin does not, and `exo_tools` depends on
`exo_mcp`.

## Layout

| Module | Dialect | Holds |
|---|---|---|
| `frame.rt` | plain Rattle | `content_range`, `skip_space`, `skip_string`, `skip_value`, `take_line`, `line_limit` |
| `phase.rt` | plain Rattle | `Phase`, `answers`, `next`, `fits` |
| `jsonrpc.rt` | plain Rattle | `RequestId`, `Request`, `Notification`, `Incoming`, `DecodeError`, `decode` and its readers, over `exo_json_rt` values |
| `opening.rt` | plain Rattle | `ClientInfo`, the protocol constants, `classify`, `opens`, `supported`, and rmcp's readings of `initialize`, `_meta`, capabilities and `clientInfo` |
| `machine.rt` | plain Rattle | `handle` (re-exported as `session::handle`), `#[unconfined]`, with a contract |
| `error.rt` | plain Rattle, `#[total]` | `ToolError`, its error body and the cut to `ANSWER_MAX_BYTES` |
| `schema.rt` | plain Rattle, `#[total]` | `Catalog`, `ToolDef`, the `$ref` inlining, the lint, the validator, `served`, over `exo_regex_rt` patterns |
| `rules.rt` | plain Rattle, `#[total]` | the rules a schema cannot state |
| `reply.rt` | plain Rattle, `#[total]` | `Outgoing`, `RpcError`, `RequestId::to_value` |
| `session.rt` | plain Rattle | `Session`, `Tools`, `start`, `dispatch`, `run_tool` (`#[unconfined]`, as `Tools::call` is), the rest `#[total]` |
| `stdio.rt` | plain Rattle | `LineReader`, `on_message`, `on_line`, `serve`: `content`, `refuse` and `LineReader::new` are `#[total]`, the rest `#[unconfined]` (they read, write or run a tool), with contracts; the reader and `serve` loop until the input ends, so they are `#[partial]` |
| `limits.rt` | plain Rattle, `#[total]` | `Attempts`, `Lines`, `SessionCaps`, `no_room`, `whole_seconds`, the HTTP limits |
| `serde_text.rt` | plain Rattle, `#[total]` | `serde_json`'s words for text that is not JSON, and `located` |
| `http_checks.rt` | plain Rattle, `#[total]` | the header checks against the body, `base64_decode`, `lossy` (as `String::from_utf8_lossy`), on `exo_http_rt` heads |
| `post.rt` | plain Rattle, with contracts | `decode_post` (`#[total]`): the `400` for a body that is no message; `answer_request`, `answer_opening`, `answer_direct` (`#[unconfined]`): the one answer of a request |
| `exchange.rt` | plain Rattle, `#[total]` | `exchange_agent` and serde's words for a bad exchange body, `uuid_v4`, `parse_event_id` |
| `http.rt` | plain Rattle | `Host`, `Settings`, `Hosted` (an `exo_http_rt::Handler`), the sessions and their event streams. What reads the clock, the store or the tools is `#[unconfined]`; what locks or waits is `#[partial]`; the response builders are `#[total]` |
| `contract.rt` | plain Rattle | `TOOLS_V2_JSON`, one constant |
| `show.rt` | Rust dialect | `Debug` and `PartialEq` for the types that hold JSON values, for the tests |
| `src/tests.rt` and `src/tests/` | Rust dialect | the twin's tests, plus `differential.rt`, `validation.rt`, `counters.rt` and `transport.rt`; every function is `#[partial]` and `#[unconfined]` |

`jsonrpc` calls the proved scanners. Its wrappers keep the twin's answers on the two
edges the proved scanners refuse: `skip_space` past the end returns `at`, and
`skip_value` on a delimiter returns `at`. `stdio::content` calls `frame::content_range`.
`stdio::LineReader::next` reads a byte at a time from its buffer and keeps the line
only while it fits, so its own contract states the framing; `frame::take_line` and
`phase::fits` are no longer called by the library, and stay proved and tested.

`handle` matches the message. For a request it asks `phase::answers`; if the session
has failed it answers nothing. Otherwise it classifies the request
(`opening::classify`), takes the bit `opening::opens` of that class, gets the answer
from `session::start` (before the session opens, which branches on the same class) or
`session::dispatch`, writes the phase once with `phase::next`, and pushes the one
answer. Any other message gets no answer, and the phase `phase::next(was, false, _)`.
`start` and `dispatch` build the answer, and do not decide the phase or the answer
count.

`http::Hosted::post` decodes the body with `post::decode_post`, then checks the
headers (`http_checks`). A request of a session becomes a stream whose answer
`post::answer_request` gives when the stream is read; an `initialize` without a
session opens one with `post::answer_opening`; a request that stands alone is
answered by `post::answer_direct`. Each of the three takes the one answer
`session::handle` gives.

## API differences from the twin

- `HostedTools::refresh_access` takes the checked `Config` by value so the
  session can move the organisation into place. The twin takes `&Config`
  and clones the organisation.
- Native HTTP serves MCP alone. The dialect twin shares its session cap
  with Inspector writers. The comparison checks the exact extra phrase in
  the refusal, along with the limit, status and remaining message.
- `Request.params`, `Request.meta`, `Notification.params` and `Notification.meta` are
  `exo_json_rt::Map`s, and `RequestId::from_value`, `session::meta_version`,
  `missing_meta`, `capabilities_ok` and `client_info` read `exo_json_rt` values. That
  is what makes `decode` and `classify` total. `DecodeError::Syntax` holds an
  `exo_json_rt::Error` (same kinds, offsets and `Display`).
- `Outgoing`, `RpcError`, `ToolError`, `ToolDef`, `Catalog`, `Tools`, `CallContext`,
  the schema and the rules hold and take `exo_json_rt` values, and `Tools::call` and
  `CallContext` take `exo_access_rt::Caller`. The `tools/call` arguments go to the
  tool as decoded, with no conversion.
- `Request`, `Notification`, `Incoming`, `Outgoing`, `RpcError`, `ToolError`,
  `ToolDef`, `Catalog`, `Step` and `http_checks::Answer` have no derived `Debug` or `PartialEq`, because
  `exo_json_rt::Value` has neither (its NOTES say why). `show.rt` writes them by hand,
  in the Rust dialect, for the tests: values print as JSON and compare as
  `Value::equals`.
- `Tools::call` is `#[unconfined]`: a tool reads the index and the vault. So
  `session::start`, `dispatch` and `run_tool`, which call it, are `#[unconfined]` too.
- A pattern of a contract file that does not compile is refused with the message
  `schema pattern "<p>" does not compile`, without the twin's `: <regex error>`:
  `exo_regex_rt`'s error text is its `Display`, which is Rust-dialect code that total
  code can't call. Only a broken contract file reaches it.
- `http::Host`'s methods are `#[unconfined]`, and its types and the tools must be
  `Drop`. `http::Settings` has no `Debug`. `Hosted` implements `exo_http_rt::Handler`
  (the same API as the twin's `exo_http`). `exchange_agent`, `uuid_v4` and
  `parse_event_id` live in `exchange.rt`, and `http` re-exports them.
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

- **One line read gives at most one line written, and a request exactly one.**
  `stdio::on_message` ensures `one_answer` (a request to a session that has not
  failed gets exactly one line), `no_answer` (anything else gets none),
  `failed_answers_nothing`, and `follows` (the phase moves as `specs.next_phase`),
  from `session::handle`'s contract and a loop invariant that every answer is
  printed once. `stdio::on_line` ensures `at_most_one`: an empty line, text that is
  not JSON and an ignorable shape give none, `refuse` gives exactly one.
- **LineReader framing.** `LineReader::next` ensures `framed`: a `Whole` line is at
  most `max` bytes (the reader's `max` when called), ends with `\n`, and has no
  other `\n` (`specs.framed`, `specs.clear`, with the lemma `clear-snoc` in
  `proofs/Lines.antt`). Its loop keeps the line read so far clear of newlines and
  within `max`.
- **The HTTP limits.** All of `limits.rt` is `#[total]`. `Attempts::failed` ensures
  `bounded`: a counter that holds at most its capacity of keys still does after a
  failure, whatever the key and the time (windows that are over are dropped, then
  the oldest key that is not refused, and if every key is refused the failure is not
  counted). `grant`, the decision inside `Lines::reserve`, ensures `room` (a place is
  given only when the line, its expired credentials dropped, then holds at most the
  limit), `fewer` (a refusal never adds to the line) and `waits` (a refusal says at
  least one second). `SessionCaps::for_free_descriptors` ensures `2 ≤ total ≤ 128`
  and `1 ≤ per_line ≤ 32`, `per_line ≤ total`; `contract` is 128 and 32. `no_room`
  ensures `fits` (no refusal only when both counts are under their caps) and
  `line_first`.
- **A POST's answer is the request's one answer.** `post::answer_request` ensures
  `answered` (a request to a session that has not failed gets an answer) and
  `failed_answers_nothing`: it takes the answer `session::handle`'s `one_answer`
  says is there, and since `handle` gives exactly one, none is left behind.
  `Session::new` ensures `starts` and `Session::direct` ensures `open`, so
  `post::answer_opening` (an `initialize`, in a new session) and `post::answer_direct`
  (a request that stands alone) ensure that there is always an answer. The `500`s
  `http.rt` keeps for a missing answer ("create stream", "empty response") are never
  sent.
- **A body that is no message gets a `400` with -32700 or -32600.**
  `post::decode_post` ensures `refused`: every refusal is `specs.bad_body` with
  `specs.parse_error` (-32700: not JSON, or a value then more text) or
  `specs.invalid_request` (-32600: JSON that is not a message), an `Answer::Rpc` with
  status 400 and that code.
- **The HTTP checks and the exchange body are total.** Every function of
  `http_checks.rt` and `exchange.rt` is `#[total]`: the `Accept` and `Content-Type`
  readings, the version, method and name checks, base64, the lossy UTF-8 reading,
  `exchange_agent` and its serde words, `uuid_v4` and `parse_event_id`. The lossy
  reading and base64 loops are measured (`proofs/Invariants.antt`); the exchange
  object's loop reads a key a pass and is given one pass more than the body has bytes.
- **The parse-error words are total.** All of `serde_text.rt` is `#[total]`: every
  reader method moves forward over the same text (`moves`), each scanning loop reads
  a byte a pass, the stack of open containers shrinks on each close, and the main
  loop, which reads at least one byte a pass, has one pass more than the text has
  bytes.
- **The JSON layer is total.** Every function of `error.rt`, `schema.rt`,
  `rules.rt` and `reply.rt`, and every function of `session.rt` but the three that
  run a tool, is `#[total]`: it ends, does not panic and does no IO, on any value.
  That covers `Catalog::from_json` and `contract`, the lint, the `$ref` inlining, the
  validator (`validate_arguments`, every keyword), `served`, `canonical_json`,
  `first_repeat`, the rules, `ToolError::to_json` and its cut, `tool_result`,
  `unsupported_version`, `negotiate` and `malformed_call`. The four recursions
  (`walk`, `lint_at`, `inline_refs`, `served_at`) follow the schema and stop past
  `MAX_SCHEMA_DEPTH`; their size is `33 - depth` (`proofs/Invariants.antt`), and a
  recursion that does not go one level deeper fails the build (planted: `walk` on
  an array's items at the same depth fails `walk-smaller`). The loops over a map's
  entries are measured by the entries left. Regular expressions are
  `exo_regex_rt`'s, whose `Regex::new` and `is_match` are total. No functional
  contract yet: the differential tests check the answers.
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
  `dispatch`, the schema, the rules and the tools; their bytes are checked against
  the twin.
- **The JSON layer has no functional contract.** The schema walk is not proved to
  follow JSON Schema, nor the rules their wording, nor the error cut its bound; all
  are total, and `validation.rt` compares them with the twin.
- **`serve` has no contract.** It writes what `on_line` gives and logs an over-long
  line; that it writes nothing else is tested. `on_line` is outside the one-response
  rule, as in the twin: a line that is JSON but not a message is answered with
  `-32600` without reading the phase, and a syntax error or an over-long line is
  dropped. `LineReader::next` is not proved to give every line: that a line within
  `max` is given whole, and a longer one as `TooLong`, is tested against the twin.
  Nor is it proved that a `Whole` line is the next bytes of the input, in order:
  `framed` is about the shape of a line only, and the order is what the differential
  test checks.
- **The lockout and the line cap are proved on their decisions, not on the tables.**
  `Lines::reserve` stores what `grant` decides at the line it found; that it finds
  the right line, and that `Attempts::failed` counts and locks as the twin does, is
  tested (`counters.rt`). `Lines::note` counts credentials that already exist, so a
  line may hold more than the limit after a restart, as in the twin.
- **`serde_text` has no functional contract.** Its words and positions are compared
  with the twin and the reference binary.
- **No byte bound on a response body.** That an answer prints within
  `ANSWER_MAX_BYTES` needs length contracts on `exo_json_rt`'s printer, which it does
  not have; the error-body cut is tested against the twin.
- **`http.rt` has no contract of its own.** It is the glue between `exo_http_rt`, the
  locks, the clock, the store and the proved parts above: which check runs when, the
  session table, the event streams, the replay of a lost stream, the lockout's use of
  `Attempts` and the exchange's use of `Lines`. The HTTP tests (against the reference
  binary's answers, and the twin's HTTP tests ported) check it. Its functions that
  lock or wait are `#[partial]`.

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
- `values_print_as_the_twin_prints`: the same texts parsed by `exo_json_rt` and by
  the twin print the same, before and after `sort_all_keys` (tool arguments reach a
  tool as `exo_json_rt` values, and the answer prints them).
- `validation_matches_the_rust_twin` (`validation.rt`): `validate_arguments` and
  `rules::check` on every call of the reference corpus, and on each accepted call
  with one argument removed, set to each of 25 stand-ins (every JSON kind, the edges
  of `i64` and of 2^53, texts that miss the patterns, repeated items, `[3,3]`), or
  each missing property added as each stand-in: over 20,000 calls, the same
  validated value or the same error body, byte for byte.
- `hand_made_schemas_match_the_rust_twin`: 12 schemas the contract file does not
  have (float bounds, printed as Rust prints an `f64`; integer bounds past 2^53;
  lengths in characters; `uniqueItems` with keys in another order; open and closed
  objects; `enum` of every kind) against 29 values.
- `the_catalog_matches_the_rust_twin`: what `tools/list` announces, each inlined
  input schema and each `served` schema.
- `bad_contract_files_fail_as_in_the_rust_twin`: 22 broken contract files fail with
  the twin's message; a pattern that does not compile fails with the twin's message
  up to the regex error's own text.
- `error_bodies_match_the_rust_twin`: error bodies under and over the answer cap:
  texts that start with one or two ASCII bytes and go on in two- and three-byte
  characters (so byte 4096 falls inside a character), long `field` and `reason`,
  4,000 and 70,000 candidates.
- `stdio_matches_the_rust_twin` also runs six names a client chooses (quotes,
  backslashes, control characters, non-ASCII, invisible characters, a surrogate
  pair) as a tool name and as the method of a first notification, which the answer
  and the log print with `{:?}`; `bad_contract_files_fail_as_in_the_rust_twin` runs
  them as schema keywords.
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
- `counters.rt`: `attempts_match_the_rust_twin` and `lines_match_the_rust_twin`
  run 24,000 random steps each (failures, lookups and successes on six keys, with
  capacities 0 to 4, limits 0 to 3 and moving time; reservations, settlements,
  notes and clears with limits 0 to 3), comparing every answer and every count, and
  check the proved caps at run time. `session_caps_match_the_rust_twin` covers the
  caps for 604 descriptor counts, `no_room` with its status and message on a grid,
  and `whole_seconds` at the edges. `lines_in_pieces_match_the_rust_twin` reads
  3,000 random inputs of `a`, `b`, `\n` and `0xff` with random `max` (0 to 8) from a
  reader that hands out random piece sizes, interrupted reads and, in a quarter of
  the inputs, failed reads, and asks again after the end. `parse_words_match_the_rust_twin`
  compares `error_text` and `located` on 10,000 mutated texts.
- `transport.rt`: `header_checks_match_the_rust_twin` builds 3,000 random heads from
  37 header lines (`Accept` with quotes, escapes, `q` weights such as `0`, `0.`,
  `0.000`, `0.0000`, `0.0001` and `00`, non-ASCII bytes; `Content-Type`; known, unknown
  and non-ASCII versions; `Mcp-Method` with invalid UTF-8; `Mcp-Name` plain, base64
  and broken base64) and compares every check on them, alone and with 9 bodies, and
  `jsonrpc_http_status` for 11 codes. `base64_and_lossy_text_match_the_rust_twin`
  compares `base64_decode` on 20,000 random texts and `lossy` with
  `String::from_utf8_lossy` on 20,000 random byte strings of lead, continuation and
  invalid bytes (a lead byte of every branch and continuation bytes at the edges of
  each range). `exchange_bodies_and_ids_match_the_rust_twin` compares
  `exchange_agent` on 18 bodies and 7,200 mutations of them, `parse_event_id` on 25
  edge cases (signs, overflow at `u64::MAX`, non-ASCII digits) and 5,000 random texts,
  and `uuid_v4` on 2,000 random byte arrays. `refused_bodies_are_the_twins_400s`
  checks, on 5,000 mutated bodies, that `decode_post` refuses exactly what the twin
  refuses, with the twin's status, code, id and words. The twin's `post` is private
  and needs a whole twin `Host` to reach, so the test writes its refusal out again
  from the twin's own `jsonrpc::decode` and `serde_text::error_text`; a change to the
  twin's `http.rs` alone would not show here.
- `http.rt`: `a_call_in_flight_keeps_its_session_and_the_stop_waits_for_it` holds a
  `POST`'s event stream unread, and checks that `wait_idle` waits the grace out, that
  a sweep keeps the session, that the call still gives one answer, that the session
  is swept once the stream is gone, and that `wait_idle` returns as soon as the last
  call ends on another thread.
- `framing_stays_inside_the_line` and
  `a_request_gets_one_response_and_the_phase_stays_valid` check the proved bounds and
  the session rules at run time.

Planting a sign error in `exact_integer` fails `decode_matches_the_rust_twin` and
`ids_match_the_rust_twin`; dropping `2024-11-05` from `supported` fails
`opening_matches_the_rust_twin`; cutting an error text one byte short fails
`error_bodies_match_the_rust_twin`; refusing `lines` whose first equals its last
fails `validation_matches_the_rust_twin`. In the transport and the limits: letting
`LineReader::next` keep a line of `max` bytes before its newline fails `framed`;
evicting only when the counter is over its capacity fails `bounded`; granting a
place when the line already holds the limit fails `room`; and no longer skipping
`\r` as space in `serde_text` fails `parse_words_match_the_rust_twin`. In the HTTP
parts: answering a shape error with -32601 fails `refused`; dropping the answer of
`answer_request` fails `answered`; a lossy reading that lets `E0 80` start a character
fails `base64_and_lossy_text_match_the_rust_twin`; reading a weight of `0.0000` as
zero fails `header_checks_match_the_rust_twin`; and a session id with the wrong
variant bits fails `exchange_bodies_and_ids_match_the_rust_twin` and
`ids_of_sessions_and_events`; taking F1 to F3 continuations from `0x90` fails
`base64_and_lossy_text_match_the_rust_twin`; and leaving out either the count of a
session's calls when a `POST` is admitted or its release when the call ends fails
`a_call_in_flight_keeps_its_session_and_the_stop_waits_for_it`.

The twin's own unit tests are ported as well, including the reference tables and
the HTTP cases against the reference binary.

## Library gaps

- A `.rs` crate root makes every function of that crate unconfined. Search:
  `rattle/tests/dialect/README.md`, and the `.rs` roots under
  `rattle/rust/crates/exo_json`, `exo_http`, `exo_regex` and `exo_access`.
- The plain `Condvar` has no `wait_timeout`. A standing event stream and
  `Hosted::wait_idle` look at an atomic every 10 ms instead (`http::POLL`), so a
  stream ends up to 10 ms after its session does; the twin wakes at once. A count
  that a dropped value gives back is an atomic, so that the drop is total.
- Under a `#![total]` root the Rust-dialect test modules are checked too: every test
  function says `#[partial]` and `#[unconfined]`, and a test value that holds one of
  the twin's types without a total drop (the twin's `Catalog`) holds it leaked.
- A Rust-dialect module of a plain crate cannot mark a struct `#[partial]`; a plain
  one can.
- `Vec::retain` needs an `Unconditional` closure and its contract is `Retains`, so
  the limits filter into a new vector with a loop whose invariant bounds its length.
- `exo_json_rt::Value`'s `Display` and `exo_json_rt::Error`'s `Display` leave a goal
  that the formatter may fail (`format!format-allowed`), so total code prints a
  value with `exo_json_rt::to_string` and an error from its `kind` and `offset`.
- `exo_regex_rt::Error`'s message is its `Display`, Rust-dialect code; see the API
  differences.
- A `for` loop over a slice in a function that has a loop record needs its own
  entry with a measure (`length now.x-iterator`), not only the loops over maps.
- `f64::fract` and `f64::abs` have contracts in terms of `plain_floats`, but an
  `f64 → i64` cast needs a proof that the value fits, so `exact_integer` reads the bits.
- `#[total]` on an enum does not cover a derived `Debug`. `phase::answers` matches
  the phase instead of calling `PartialEq`.
- Contracts cannot use a `bool` as a proposition. A bool result is written
  `result ≡ true`.

## Split

The library is past the thousand-line mark in `rattle/CONVENTIONS.md`. A clean
split, each part depending only on the ones above it: `frame`, `phase`, `jsonrpc` and
`opening` (proved, depending only on `exo_json_rt`); `reply`, `schema`, `rules`,
`error` and `contract` (total, on `exo_json_rt` and `exo_regex_rt`); `session`,
`machine` and `stdio`; `limits`, `serde_text`, `http_checks`, `exchange` and `post`
(total or proved); and `http`, on `exo_http_rt`. `http.rt` is about 1,100 lines;
inside it the cut is the session and stream types (`Live`, `Call`, `Kind`,
`Stream`), then the handler.

## Lines

Library sources 7429 (all but `show.rt`, 7229 lines, are plain Rattle), tests 5896,
specs 363, proofs 304. The test root is `src/tests.rt`; it is not counted as a library
source.
