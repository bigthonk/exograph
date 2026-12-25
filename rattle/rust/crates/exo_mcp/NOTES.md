# exo_mcp

The MCP server layer: what `rmcp` 3.12 and `src/mcp/{mod,server,http,schema,types,support,rules}.rs`
do in the Rust reference, without `rmcp`, `serde`, `tokio` or `hyper`. The tools are behind
a trait; this crate never runs one itself.

Sources read: the reference files above, `tests/mcp_{stdio,http,tools}.rs`,
`docs/CONTRACT.md` section 7, `docs/contract/tools-v2.json`, and rmcp 3.12.0's
`model.rs`, `service/server.rs`, `transport/async_rw.rs` and
`transport/streamable_http_server/{tower,session/local}.rs`. Where the sources were not
enough, the reference binary was asked (see "Agreement with the reference").

## State

Done and tested (79 tests, `cargo test -p exo_mcp`, no warnings):

- JSON-RPC 2.0 messages to and from `exo_json` values (`jsonrpc`).
- The schema validator and the cross-field rules, with the reference's messages (`schema`, `rules`).
- The session state machine, as a pure function over a `Tools` trait (`session`).
- The stdio transport over any `Read`/`Write` (`stdio`).
- The HTTP transport as an `exo_http::Handler`: token to caller, failure delay and
  lockout, `Host`/`Origin`, `/credential/exchange`, sessions, event streams, replay,
  body limits, stopping (`http`, `http_checks`, `limits`, `serde_text`).

Not done, on purpose (they belong to the crate that implements the tools or the binary):

- The tools. `Tools::call` gets validated arguments and returns a body or a `ToolError`.
- `fit_answer` (cutting a *successful* answer to 256 KiB), the read set, `without_root_paths`.
  Error bodies are bounded here (`ToolError::to_json`), successes are passed through.
  `Host::public_text` is the hook for removing root paths from log lines.
- Reading `exograph.toml`. `Host::config` supplies the config for the credential
  check and the call. A queued call carries its own copy until its turn, when
  `HostedTools::refresh_access` applies the people and agents to the session.
- Measuring free file descriptors: `SessionCaps::for_free_descriptors(n)` is the
  reference's arithmetic; the embedder supplies `n` (default: the contract's 128 / 32).
- The ten-minute prune timer: `Hosted::prune` is the body; the embedder calls it.
- Signals. `Hosted::shutdown(&stopper)` is what a signal handler should call.

## Layout: five crates in one

Each group depends only on the ones above it and could be cut out as it stands.

| would be | modules | lines | depends on |
|---|---|---|---|
| `exo_mcp_jsonrpc` | `jsonrpc` | 519 | exo_json |
| `exo_mcp_schema` | `schema`, `rules`, `error`, `contract` | 633 + 290 + 120 + 232 | exo_json, exo_regex |
| `exo_mcp_session` | `session` | 692 | the two above, exo_access (`Caller` only) |
| `exo_mcp_stdio` | `stdio` | 227 | session |
| `exo_mcp_http` | `http`, `http_checks`, `limits`, `serde_text` | 1138 + 472 + 311 + 380 | session, exo_http, exo_access, exo_config |

5,040 lines of code (232 of them the embedded contract), 3,463 lines of tests (1,141 of
them tables generated from the reference binary's answers). `http.rs` is over the
thousand-line mark: the clean cut inside it is `exchange_agent` + `uuid_v4` +
`parse_event_id` (pure, about 170 lines) and the `Stream` type (about 100 lines).

## Public API

```rust
// session.rs: what the tools crate implements
pub type ToolResult = Result<exo_json::Value, ToolError>;
pub trait Tools {
    /// The catalog `tools/list` announces and calls are validated against.
    fn catalog(&self) -> &Catalog;
    /// `args` passed the tool's schema (defaults filled, keys sorted) and its rules.
    /// Must not panic; every failure is an Err.
    fn call(&mut self, name: &str, args: &Map, caller: Option<&Caller>, context: &CallContext<'_>) -> ToolResult;
}
pub struct CallContext<'a> {
    pub given: &'a Map,                     // the arguments as written, before defaults
    pub client: Option<&'a ClientInfo>,     // clientInfo; .harness() is "name version"
    pub protocol_version: Option<&'a str>,
    pub request_id: &'a RequestId,
}
pub fn handle<T: Tools>(state: Session, message: Incoming, caller: Option<&Caller>, tools: &mut T) -> Step;
pub struct Step { pub state: Session, pub out: Vec<Outgoing>, pub fatal: Option<String> }
Session::new(ServerInfo) / Session::direct(ServerInfo, version) / is_open / has_failed / client / peer_version

// error.rs
ToolError { code, message, extra }  ::new / invalid(field, msg) / not_found / refused / internal / with(key, value) / to_json()

// jsonrpc.rs
decode(&[u8]) -> Result<Incoming, DecodeError>      // Syntax | Shape{ignorable,id} | ShapeThenMore
Incoming::{Request, Notification, Response{id}, Error{id}}
Outgoing::{Result{id,result}, Error{id,error}}  .to_value() / .to_json()
RequestId::{Number(i64), String}   RpcError{code,message,data}

// schema.rs, rules.rs
Catalog::contract() / from_json(text, names) / listed() / find(name) / validate_arguments(tool, &Value) / validate(schema, value)
rules::check(tool, &Map) -> Result<(), ToolError>

// stdio.rs
serve(input, &mut output, &mut log, ServerInfo, Option<&Caller>, &mut tools) -> End   // Closed | Fatal(text) | Io(error)
on_line(Session, &[u8], caller, &mut tools) -> LineStep      // one line, no I/O

// http.rs
pub trait Host: Send + Sync + 'static {
    type Tools: HostedTools + Send + 'static; type Store: CredentialStore; type Random: RandomSource;
    fn now(&self) -> i64; fn store(&self) -> Self::Store; fn random(&self) -> Self::Random;
    fn config(&self) -> Result<exo_config::Config, String>;    // read again for every request
    fn open(&self, config: exo_config::Config) -> Self::Tools; // one per session or sessionless request
    fn log(&self, line: &str) {}  fn public_text(&self, text: &str) -> String
}
Hosted::new(host, Settings::contract(server, local_ip, &extra_hosts))   // implements exo_http::Handler
Hosted::{recount, prune, session_count, begin_stop, wait_idle(grace), shutdown(&Stopper)}
```

A binary: `Server::bind(addr)?.serve(Config::contract(allow_remote), Arc::new(Hosted::new(..)))`.

## The protocol surface

Everything below was checked against the reference binary unless marked otherwise.

### Versions

Known: `2024-11-05`, `2025-03-26`, `2025-06-18`, `2025-11-25`, `2026-07-28`.
`initialize` answers the requested version if it is one of the first four, otherwise
`2025-11-25` (never `2026-07-28`, which has no `initialize`). Every result below is
written with the keys in the order shown.

### Reading a message

A message is one JSON object: `jsonrpc` is the string `"2.0"`; then

- request: `method` (string) and `id`; no `result`, no `error`;
- notification: `method`, no `id`;
- response: `result` and a valid `id`;
- error: `error` = `{code: i32 integer, message: string, data?}`; `id` may be absent or null.

`params` is absent, null or an object (an array is refused); `params._meta` is absent,
null or an object. An id is a string, an integer that fits `i64`, or a float that is a
whole number below 2^53 in size (written back as an integer). A repeated `jsonrpc`,
`id`, `method`, `params`, `result`, `error` or `params._meta` makes the message invalid
(other repeated keys: the last wins; a repeated key directly in `params` of
`tools/call` is remembered and refuses the call). A batch (array) is not a message.
Unknown top-level keys are ignored.

### Lifecycle

| state | message | answer |
|---|---|---|
| new | `ping` | `{}`; still new |
| new | `initialize` with `protocolVersion` (string), `capabilities` (object), `clientInfo` `{name, version}` strings | `{"protocolVersion":V,"capabilities":{"tools":{}},"serverInfo":{"name":"exograph","version":"0.1.0"}}`; open. `notifications/initialized` is not waited for |
| new | `server/discover` with full `_meta` and no other params | the discover result (below); still new |
| new | any other request whose `_meta` has `io.modelcontextprotocol/protocolVersion` (string) and `io.modelcontextprotocol/clientCapabilities` (object) | unknown version: `-32022`; else the session opens "inline" and the request is served as below |
| new | any other request (also `initialize` with params that are not as above) | `-32602` `request _meta is missing or has malformed required fields: <the missing keys, in the order above, joined ", ">` |
| new | notification, response or error | nothing is written; the server ends (`fatal`); stdio exit code 1 |
| open | `ping` | `{}`; but `-32601` `ping` when the session is inline or on `2026-07-28` |
| open | `initialize` (well-formed) | answered again; client and version replaced by this one's, the version as the client wrote it |
| open | `tools/list` (any params) | `{"tools":[...]}`; inline or `2026-07-28`: `{"resultType":"complete","ttlMs":0,"cacheScope":"private","tools":[...]}` |
| open | `tools/call` | below |
| open | `server/discover` (well-formed) | `{"resultType":"complete","supportedVersions":[the five],"capabilities":{"tools":{}},"ttlMs":0,"cacheScope":"private","_meta":{"io.modelcontextprotocol/serverInfo":{"name":..,"version":..}}}` |
| open | any other method, `""` included; a known method with params of the wrong shape | `-32601`, message = the method name, no data |
| open | notification (`notifications/initialized`, `cancelled`, `progress`, unknown) | nothing |
| open | response or error | nothing |

An open session checks `_meta` on every request first: an unknown
`io.modelcontextprotocol/protocolVersion` is `-32022` `Unsupported protocol version`
with `data` `{"requested":V,"supported":[the five]}`; the two `_meta` keys are required
again (the `-32602` above) when the session is inline, when the request is
`server/discover`, or when its `_meta` version is `2026-07-28`.

Cancellation and progress: the server is single-threaded per session, so a
`notifications/cancelled` is read after the call it names has been answered and changes
nothing; the server sends no progress, no log and no list-changed notifications, and no
requests of its own.

### tools/list

The eight tools of `tools-v2.json` in the contract's order, each
`{"name","description","inputSchema","annotations"}`: `$ref` inlined, validation-only
keywords dropped (`served`), schema keys sorted, annotations in the order
`readOnlyHint, destructiveHint, idempotentHint, openWorldHint`. The file is embedded as
`contract::TOOLS_V2_JSON`; the cargo integration test `tests/contract.rs` compares it
byte for byte with `docs/contract/tools-v2.json` and fails if it cannot read the file, and
`the_list_is_the_reference_binarys` pins the `tools` array to the reference binary's
(12,718 bytes, FNV-1a-64 `c4b1fff7a8d9fd9b`). No pagination: `cursor` is ignored.

### tools/call

Well-formed params: `name` string, `arguments` absent, null or object. In order:

1. unknown name: `invalid_argument`, field `tool`, `tool: no tool named "X"; the tools are search, read, symbol, map, history, links, note_append, status`;
2. the schema (first violation, keys visited in sorted order, defaults filled);
3. the cross-field rules of `rules.rs`;
4. `Tools::call`.

The answer is always a JSON-RPC *result*:

```
{"content":[{"type":"text","text":"<the body as compact JSON, keys sorted>"}],"structuredContent":<the body>,"isError":<bool>}
```

with `"resultType":"complete"` first when the session is inline or on `2026-07-28`. An
error body is `{"error":{"code":..,"message":..,"field"?:..,...}}`, keys sorted, cut to
fit 256 KiB (texts to 4096 bytes + `...`, then list entries dropped).

Params that are not well-formed still get a result, not `-32601` (the reference's
`ServerHandler::on_custom_request`), printed with *sorted* keys and `resultType` under
every version: `{"content":[{"text":..,"type":"text"}],"isError":true,"resultType":"complete","structuredContent":{..}}`,
the error being `invalid_argument` with

| params | field | message after `field: ` |
|---|---|---|
| absent / null | `tool` | `a tools/call request needs params with a tool name` |
| no `name` | `tool` | `a tools/call request needs the name of a tool` |
| `name` not a string | `tool` | `the tool name must be a string` |
| `arguments` not an object | `arguments` | `arguments must be a JSON object of the tool's parameters` |
| anything else (repeated key, bad `inputResponses`/`requestState`, ...) | `arguments` | `the request could not be read as a tool call` |

### JSON-RPC errors, all of them

| code | message | when |
|---|---|---|
| -32700 | `Parse error: <serde_json's words> at line L column C` | HTTP only: the body is not JSON |
| -32700 | `Parse error: unrecognized JSON-RPC message` | HTTP only: a JSON value that is no message, then more text |
| -32600 | `Invalid request` (no `id`) | stdio: JSON that is no message |
| -32600 | `Invalid request: unrecognized JSON-RPC message` (with the `id` if it is a valid one) | HTTP: the same |
| -32600 | `stateless server does not accept JSON-RPC responses` | HTTP, sessionless request that is a response |
| -32600 | `Invalid Request: MCP-Protocol-Version header (H) does not match initialize params.protocolVersion (B)` / `... header is not valid UTF-8` | HTTP initialize |
| -32601 | the method name | unknown method |
| -32602 | `request _meta is missing or has malformed required fields: ...` | above |
| -32602 | `Invalid params: ...` | HTTP: `_meta` unreadable for the header checks |
| -32603 | not produced | |
| -32020 | header mismatch (`Mcp-Method header \`X\` does not match body method \`Y\``, `missing required Mcp-Method header`, `missing required Mcp-Name header for \`M\``, `Mcp-Name header is not valid Base64`, `Mcp-Name header \`X\` does not match body value \`Y\``, `duplicate Mcp-Method header`, `request _meta protocolVersion requires MCP-Protocol-Version header`, `MCP-Protocol-Version header (H) does not match request _meta protocolVersion (M)`) | HTTP, protocol `2026-07-28` |
| -32022 | `Unsupported protocol version`, data `{requested, supported}` | above |

### Stdio

Newline-delimited JSON. A line ends at `\n`; one trailing `\r` and a leading UTF-8
byte order mark are dropped; a line that is then empty is skipped. A line longer than
16 MiB counting its `\n` is dropped whole (bounded memory: at most the limit is held)
and one line is written to the log; the reference drops it silently. A last line
without `\n` is not a message. End of input ends the server (exit 0).

- Not JSON (also: invalid UTF-8, a number out of range, nesting past the parser's
  depth, a valid message followed by more text): no answer.
- JSON that is no message: `{"jsonrpc":"2.0","error":{"code":-32600,"message":"Invalid request"}}`,
  also when more text follows the value. Except, silently dropped: an object with a
  string `method` that has no `id` and is not an MCP method, or whose method starts
  with `notifications/` and is not an MCP notification (rmcp's leniency for foreign
  notifications).
- One answer per line, compact, ending `\n`, flushed. Nothing else is written to stdout.
- A write error ends the server (`End::Io`).

### HTTP

In this order, for every request (the reference's `route`):

1. Stopping: `503` text `the server is stopping`.
2. The token: `Authorization: Bearer exg_..` through `exo_access::credential::authenticate_line`,
   then the chain against the `Org` (`reach`). Refused: `401`
   `{"error":{"code":"refused","message":"unauthorized"}}` + `www-authenticate: Bearer`,
   never sooner than 100 ms after the request began. A refused token counts against
   `"<source> <token id>"` (10 in 60 s) and against the source (100 in 60 s); past
   that, a *refused* token gets `429` + `retry-after` and `too many failed attempts
   with this credential; try again in N seconds`. A valid token is served even while
   its key is locked, and clears its count: the lock turns 401 into 429 and nothing
   else. This is what the reference does; see "Worth a second look".
   No `Authorization` at all is not counted. An unreadable config: `503`
   `internal: the server's config cannot be read`.
3. `Host` and `Origin` (`exo_http::policy`): `403` `refused`.
4. The path: `/mcp`, `/credential/exchange` (POST only, else `405` text `method not allowed\n`), else `404` text `not found\n`.

`/credential/exchange`: at most 10 per line (issued credential and all exchanged from
it) per 60 s, counted before the body is read: `429`. Body up to 16 KiB (over: `400`
`invalid_argument` field `body`), `{"agent":"name"}` and nothing else, refused with
serde_json's words and position (`400`, field `body`). At most 64 live exchanged
credentials per line (`429`, `retry-after` until the first expires). Success: `200`
`{"chain":[..],"expires":"<RFC 3339>","id":..,"token":..}`. Failures of the exchange
itself: `invalid_argument` 400, `refused` 403, anything else 500 (logged, not shown).

`/mcp`, from the head: a `Mcp-Session-Id` that is unknown, expired or another
credential's: `404` text `Not Found: Session not found\n` (before any other check). A
POST without a session id when the line has 32 sessions open (`429`) or the server 128
(`503`). Then by method:

- `POST`: `Accept` must name both `application/json` and `text/event-stream` (`406`
  `Not Acceptable: Client must accept both application/json and text/event-stream`);
  `Content-Type` must be `application/json` (`415` `Unsupported Media Type: Content-Type must be application/json`);
  body up to 4 MiB (`413` `Payload Too Large: request body exceeds 4194304 bytes`).
  Then the body:
  - not a message: `400` with the `-32700` / `-32600` bodies above;
  - protocol `2026-07-28` (header, or `_meta`), or `server/discover`: served without a
    session. Header checks first (`400` `Bad Request: Unsupported MCP-Protocol-Version: V`,
    the `-32020` family). A notification: `202`. The answer is plain JSON with status
    `400` (-32022, -32020, -32602 for malformed `_meta`) or `404` (-32601), otherwise
    `200` as an event stream of one `data:` event;
  - with a session: a request is answered `200` as an event stream, `data: \nid: 0/<n>\nretry: 3000\n\n`
    then `data: <answer>\nid: 1/<n>\n\n`, `n` counting the session's requests from 0;
    a notification, response or error: `202`, empty;
  - without a session: `initialize` opens one: `200`, `mcp-session-id: <UUID v4>`,
    `data: \nid: 0\nretry: 3000\n\n` then `data: <answer>\n\n`. Anything else: `400`
    `Bad Request: Session ID is required`.
- `GET`: `Accept` must name `text/event-stream` (`406` `Not Acceptable: Client must accept text/event-stream`);
  no session id: `400` as above. The standing stream: the priming event (`id: 0`),
  then nothing until the session ends. `Last-Event-ID: i/n` replays stream `n` from
  event `i` (inclusive, rmcp's behaviour) if it finished less than 60 s ago; for one that
  is not answered yet the new stream takes the place of the old one, which ends, and
  gives the answer when it comes; else an empty stream; a bare index: the standing stream without priming; unreadable: an
  empty stream.
- `DELETE`: ends the session, `202`. No session id: `400`.
- `GET`/`DELETE` with `MCP-Protocol-Version: 2026-07-28`: `405`, `allow: POST`.
- Other methods: `405`, `allow: GET, POST, DELETE`, `Method Not Allowed`.

Event streams carry `content-type: text/event-stream`, `cache-control: no-cache`,
`x-accel-buffering: no`. A session with no request for five minutes is closed (swept
whenever sessions are looked at). A session belongs to the credential that opened it.

Stopping (`Hosted::shutdown`): new requests get the `503`; standing streams end;
requests in flight are waited for up to 35 s (`CALLS_GRACE`), after the reference's line
`waiting up to 35 seconds for N running tool call(s) to finish`; then `Stopper::stop`. A
request answered with an event stream, other than `initialize`, is in flight until its
answer is written, any other only while it is handled. The line counts the tool calls,
the only requests the reference waits for, and only until the tool returns: here a client
that does not read its answer is waited for too. `N tool call(s) still running` is logged
when the 35 s did not do. A request that got past the first
check just before the stop but was not counted yet gets the `503` too.

## Concurrency

Decided with issue #349: over HTTP a session behaves as the reference's does (contract
7.4); over stdio it need not.

Over HTTP (`http.rs`, `Live`):

- The tool calls of a session run one at a time, in the order they came, each on a thread
  of its own that ends with the call. At most 32 wait (`MAX_WAITING_CALLS`); one more is
  answered `refused` at once. Calls of different sessions run side by side.
- Every other request is answered at once, also while a call runs.
- `notifications/cancelled` ends the stream of its request without an answer. A call that
  waited never runs; one that runs is not interrupted, and its answer is dropped.
- A connection that closes cancels nothing. The call keeps its place and runs, a stop
  waits for it, and `Last-Event-ID` gets its answer.
- `DELETE` ends the streams of the session's requests at once. The calls it has queued
  still run, as in the reference.

What differs, and is accepted:

- Over stdio a message is handled before the next one is read. The contract asks for no
  more: calls run one at a time and all wait their turn there. But a `ping` sent during a
  call is answered after it, and a cancel comes too late. A call sent behind the running
  one before a SIGTERM or SIGINT does not run, in either program. The reference answers
  it `refused`; here it gets that answer only when it was read in one piece with the
  running one and its arguments are valid (else it is told what is wrong with them), and
  otherwise none. In return the answers come in
  the order of the requests, which `exograph_rt_vs_rust` relies on.
- The reference runs at most 28 reads and 4 writes at once over all sessions, to spare its
  runtime's threads. Here a running call has a thread, so the cap on sessions bounds
  those of sessions; for that a deleted session counts as open until its calls are over.
  A request without a session runs on its connection's thread, and the cap on connections
  bounds it.

## Agreement with the reference

Harness, outside the tree (`stdio_run.py`, `sync_run.py`, `http_cmp.py`, `http_cmp2.py`), run against
`target/release/exograph` and a stub server built on this crate (stub tools echo
their arguments). Compared byte for byte; date, session ids and chunk framing normalised.

| what | sent | identical | the rest |
|---|---|---|---|
| stdio conversations (lifecycle, ids, malformed lines, versions, methods) | 222 | 220 | 1: id `9007199254740991.0` (below). 1: a `status` call both accept; the tool's own body differs (stub) |
| `tools/call` for all eight tools and unknown tools (schema + rules) | 2,665 | 2,526 | 119 accepted by both, tool body differs (stub). 20 refused by the reference *tool*, not its validator (a cursor "this server did not issue", `map` with two refs, `history` `author.principal`): out of this crate's reach. No validator disagreement |
| HTTP requests (auth, paths, headers, bodies, sessions, exchange, stateless) | 357 | 356 | 1: an extra `connection: close` (below) |
| HTTP lockout, valid token while locked, 4 MiB | 15 | 14 | 1: the same header |

280 refusals and 86 acceptances from the second row, 79 parse-error texts and the 357
HTTP requests with the reference's answers are in the crate as tables
(`tests/reference_cases.rs`, `serde_cases.rs`, `http_cases.rs`) and are run by `cargo test`.

By a script against both programs (issue #349): requests during a call, a full queue,
cancelled, abandoned and resumed calls, `DELETE` during a call, odd cancels. No difference
but one left alone: rmcp reads a cancel that names `requestId` twice as none, here the last
one counts.

Not compared: session caps under real descriptor limits.

## Deliberate differences

1. **Over stdio, one message is handled before the next is read**, and there is no limit
   on calls that wait: see "Concurrency".
2. **No token-check semaphore** (`MAX_TOKEN_CHECKS`): `exo_http` bounds connections.
3. **Replay**: the 33 request streams of a session that ended last are kept for 60 s; the
   reference has no such cap.
4. **Id `9007199254740991.0`**: written back as `...991`; the reference writes `...990`
   because of how serde_json reads the float. All other float ids agree.
5. **The handshake failure text**: `the MCP handshake failed: expect initialized request, but received the notification "X"`
   (or `a response` / `an error`); the reference prints rmcp's `Debug` of the message.
6. **An over-long stdio line is logged**; the reference says nothing.
7. **`connection: close`** on the two over-limit answers, from `exo_http` (it does not
   read the rest of the body); chunk sizes are lower-case hex there, upper-case in hyper.
8. **serde's sequence form** of typed params (`"params":["2025-06-18",{},{..}]` is
   refused by rmcp at the message level anyway) is not accepted; in the exchange body
   `["agent"]` is accepted, as serde does.
9. **Parse error texts** are a re-implementation of serde_json's wording and positions
   (`serde_text`), checked on about 120 bodies; an input outside what was tried could
   differ in the words, never in the status or code.
10. **Exchange counting** is checked and counted under one lock; the reference checks,
    then counts.
11. **A tool that panics** (under cargo; a Rattle panic ends the process): a session's call
   over HTTP is answered `internal: the call did not finish`; over stdio the panic ends the
   server without an answer. The reference answers both, and names the tool and the panic.
12. **Two unanswered requests with one id**, a client's mistake: a cancel means the last one
   of those a session still keeps for replay.

## Worth a second look in the reference

- A valid token is accepted while its source or id is locked out, so the lockout does
  not slow a guesser who also holds one valid token, and the 100 ms floor is the only
  cost per guess. Replicated, not changed.
- `initialize` on an open session replaces the negotiated version by the raw requested
  one, so a second `initialize` asking for `2026-07-28` turns `ping` off. Replicated.

## std APIs, locks and channels

Used: `std::sync::{Arc, Mutex, MutexGuard, Condvar}`, `std::sync::atomic::{AtomicBool, Ordering}`,
`std::time::{Duration, Instant}` (`now`, `elapsed`, `saturating_duration_since`,
`checked_add`), `std::thread::sleep` (the refusal floor), `std::io::{Read, Write}`,
`std::net::{IpAddr, SocketAddr}`. Tests also use `std::thread::spawn`, `TcpStream`, `std::fs::read`.

What Rattle's library has (searched with `find -L .../library -name '*.rs' -o -name '*.rt'`):

- `Mutex`, `Condvar`, `RwLock`, `mpsc` and `Arc` are all there. In the Rust-dialect
  files `Mutex::lock` returns `LockResult<MutexGuard>` as in Rust; in the plain Rattle
  `Mutex` it returns the guard itself (no poisoning). All locking here goes through one
  function, `http::lock`, which matches on the result and takes the guard out of a
  `PoisonError`, so only that function changes if the signature does.
  `Condvar::wait_timeout` returns the guard with a timeout flag; it is matched the same way.
- `AtomicBool` is there. Counters are `Mutex<usize>` (`Gate`); `AtomicUsize` exists too,
  as an alias of `Atomic<usize>` (`library/core/src/sync/atomic/plain.rt:23`; it was
  listed here as not found until 2026-12-19). `exo_http` uses no `Mutex` at all, only `AtomicBool`.
- `HashMap` exists, but every table here is a `Vec` searched linearly (sessions at most
  128, attempt counters at most 4096): simpler to specify, and bounded.
- Channels were not needed: a session is `Arc<Live>` with two mutexes (`work`: state and
  tools; `signal`: closed flag, counters, finished streams) and one `Condvar`. A request
  stream locks `work` for the length of its call; a standing stream waits on the
  `Condvar`. Lock order is `sessions` then `signal`; `work` is never held while taking
  another lock.
- No `cfg` other than `cfg(test)`, no `unsafe`, no `dyn`, no recursion without a depth
  limit (`schema`: 32; `serde_text` and the key scanner are iterative).

Missing and written here: base64 decoding (`http_checks::base64_decode`), UUID v4
formatting, serde_json's error positions, FNV in a test.

## Workarounds for sibling crates

None was needed. Two things to know: `exo_http` answers a request whose body is over
the handler's limit with `connection: close` (difference 7), and while this crate was
being written the workspace did not load for a time (a sibling without `src/lib.rs`), so
development used a scratch workspace of links; the final three test runs were in the
real workspace.

## Properties to prove first

1. **No panic, any bytes**: `jsonrpc::decode`, `stdio::on_line`, `session::handle`,
   `Catalog::validate`, `rules::check`, `serde_text::error_text`, `http::exchange_agent`,
   `base64_decode` are total. (No indexing without a bound, saturating arithmetic.)
2. **One answer per request, none otherwise**: `handle` returns exactly one `Outgoing`
   carrying the request's id for a `Request` (zero only with `fatal`), and none for a
   notification, response or error.
3. **The validator is sound and idempotent**: if `validate(schema, v) = Ok(w)` then
   `validate(schema, w) = Ok(w)`, `w` has no key outside `properties` when
   `additionalProperties` is false, and every `required` key is present.
4. **Round trip**: `decode(to_json(m))` gives back `m` for every `Outgoing`, and
   `RequestId::from_value(id.to_value()) = Some(id)`.
5. **The state machine is monotone**: an open session never becomes new again; a failed
   one answers nothing; no tool is called before the session is open.
6. **Bounded memory**: `LineReader` never holds more than `max` bytes; `Attempts` never
   holds more than its capacity and never evicts a locked key; `Lines::reserve` never
   lets a line pass its limit; `no_room` refuses exactly when a cap is reached, so the
   session table never exceeds `caps.total`.
7. **Lockout arithmetic**: after `limit` failures inside a window `blocked` is `Some`
   until the window ends and `None` after.
8. **A session is reachable only with the credential that opened it**
   (`session_of(id, credential)`).
