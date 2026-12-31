# exo_http

A small HTTP/1.1 server for the hosted MCP transport (contract 7.4), on
`std::net::TcpListener` and threads. It replaces what hyper, hyper-util and tokio do under
`src/mcp/http.rs`. It is the transport only: no JSON, no MCP, no credentials. The later MCP
crate supplies those through `Handler`.

**No TLS.** The server speaks plain HTTP, as the reference does; a remote deployment
terminates TLS in a reverse proxy in front of it (contract 7.4).

## State

Done, and tested (62 tests, `cargo test -p exo_http`):

- `parse`: incremental request parser, pure. Request line, headers, `Content-Length` and
  chunked bodies, limits, every smuggling shape below.
- `response`: response heads, fixed-length bodies, server-sent events, chunked framing,
  the `date` value. Pure.
- `policy`: the bearer token, `Host`/`Origin` rule, allowed hosts, sources. Pure; ported
  from the reference with its unit tests.
- `server`: bind, accept, one thread per admitted connection, timeouts, keep-alive,
  streaming, stop.

Not done here (the MCP crate's work, specified in "What the MCP crate must do" below):
routes, credentials, the failed-attempt limiter, sessions, the JSON bodies, the MCP
checks rmcp makes, stopping on a signal.

## Layout

Non-test code is about 1,770 lines (parse 750, server 440, response 380, policy 200 lines of
code without comments), past the size where a crate should be split. It is already cut
where it would split; no module reaches into another's private parts:

| Module | Would be crate | Depends on | Does IO |
|---|---|---|---|
| `parse` | `exo_http_parse` | nothing | no |
| `response` | `exo_http_response` | `parse` (`Version`, `is_token_byte`) | no |
| `policy` | `exo_http_policy` | `parse` (`Head`) | no |
| `server` | `exo_http` | all three | yes |

Split `parse` out first: it is the largest, the one with a proof worth having, and the
other three would no longer be reproved when it changes.

## Public API

```rust
// parse
Limits { max_request_line, max_header_line, max_headers, max_head_bytes }   Limits::standard()
Parser::new(limits); .feed(&[u8]); .poll_head() -> Result<Option<Head>, ParseError>;
    .poll_body(limit) -> Result<Option<Vec<u8>>, ParseError>; .phase(); .buffered(); .is_idle()
parse_request(input, limits, max_body) -> Result<Option<(Request, usize)>, ParseError>   // one shot
Head { method, target, version, headers, framing }  .path() .query() .authority() .header(name)
    .keep_alive() .expects_continue()
Headers  .get .get_str .one -> One::{Missing,Single,Multiple} .count .lists(name, token) .entries
Request { head, body }      Version::{Http10,Http11}      Framing::{None,Length(u64),Chunked}
ParseError (23 cases)  .status() -> 400 | 413 | 414 | 431
parse_request_line, parse_header_line, framing_of, parse_decimal, parse_chunk_size, trim_ows

// response
Response<S = NoStream> { status, headers, body: Body<S> }
    ::new(status) .header(n, v) .body(bytes) ::text(status, &str) ::json(status, bytes) ::events(stream)
Body::{Full(Vec<u8>), Events(S)}
trait EventStream { fn next(&mut self, wait: Duration) -> Next }     Next::{Event(Event), Idle, End}
Event { event, data, id, retry }   encode_event(&Event, &mut Vec<u8>)   PING = ":\n\n"
encode_head(status, headers, Delimit, HeadOptions) / encode_full(..) -> Result<Vec<u8>, ResponseError>
encode_chunk, LAST_CHUNK, http_date(unix_seconds), reason(status)

// policy
bearer(&Head) -> Option<&str>
AllowedHost::parse(&str) -> Option<AllowedHost>;  hosts_served(local_ip, extra);  names_allowed_host
refused_host_or_origin(&Head, &[AllowedHost]) -> Option<Refusal>;  Refusal::message()
source_of(IpAddr) -> Source;  Source::name()

// server
Config { limits, head_timeout, body_timeout, write_timeout, max_connections, max_per_source,
         max_requests, ping_every, refuse_with_503, send_date, linger }     Config::contract(allow_remote)
trait Handler: Send + Sync + 'static {
    type Ticket; type Stream: EventStream;
    fn admit(&self, head: &Head, peer: SocketAddr) -> Admission<Ticket, Stream>;   // before the body
    fn handle(&self, ticket, request: Request, peer: SocketAddr) -> Response<Stream>;
    fn too_large(&self, ticket, head: &Head, max_body: usize) -> Response<Stream>; // default: 413 text
    fn notice(&self, Notice) {}                                                      // for the log
}
Admission::{Accept { ticket, max_body }, Reject(Response)}
Server::bind(addr) -> io::Result<Server>; .local_addr(); .stopper() -> Stopper; .serve(config, Arc<H>)
Stopper::stop()
```

`admit` sees the head only. That is what lets the handler keep the reference's order: the
token is checked, and a request refused, before any of its body is read.

## HTTP behaviours of the reference

This list is the spec for this crate and for the MCP crate. Sources: `src/mcp/http.rs`
(E), contract 7.4 (C), rmcp 3.12.0 `transport/streamable_http_server/tower.rs` and
`common/server_side_http.rs` under its default config with `with_allowed_hosts` and
`enforce_origin_validation` (R), sse-stream 0.2.6 (S), hyper 1.13 (H), `tests/mcp_http.rs` (T).
"T" in the last column: this crate does it. "M": the MCP crate must, through `Handler`.

### Connections (E `accept_loop`, C)

| Behaviour | Who |
|---|---|
| Plain HTTP/1.1 (and 1.0) over TCP. No TLS, no HTTP/2, no upgrade. | T |
| Binds only loopback addresses unless `--allow-remote` (`bind_addresses`). | M (bind check); T binds what it is given |
| At most 128 connections at once; with `--allow-remote` at most 32 from one source. A source is the peer's IPv4 address, an IPv4-mapped IPv6 address as IPv4, any other IPv6 address as its /64. | T (`Config::contract`, `source_of`) |
| A connection beyond a cap is closed as it comes in, nothing read, nothing written. Logged once per run of refusals. | T (`Notice::Refusing`; `refuse_with_503` is an option, off) |
| A client has 10 s to send a whole request head, from the connection's start or the end of the previous answer. Then the connection is closed with no answer. This also closes idle kept-alive connections. | T (`head_timeout`: one deadline for the head, not per read) |
| A body and an answer have no deadline: they come after the token check. | T by default (`body_timeout`, `write_timeout` are `None`); a set `body_timeout` answers `408` |
| `accept` failing: logged, 100 ms pause, go on. | T (`Notice::AcceptFailed`) |
| Keep-alive: HTTP/1.1 connections are reused until `Connection: close`; HTTP/1.0 only with `Connection: keep-alive`. | T |
| On SIGTERM/SIGINT the accept loop ends; open connections go on, and a request on one is `503` `text/plain` `the server is stopping`. | T: `Stopper` ends the loop; M: the signal and the `503` |

### Every request, in this order (E `route`)

| # | Check | Answer when it fails | Who |
|---|---|---|---|
| 1 | The request head parses (H). | `400`, empty body, connection closed. Head too large `431`; target too long `414`. | T |
| 2 | `Authorization: Bearer <token>`: exactly one `Authorization` header, visible ASCII, scheme `bearer` in any case, one space, the token trimmed and not empty. Then the credential, its parents and its chain are checked. | `401`, `WWW-Authenticate: Bearer`, `application/json` `{"error":{"code":"refused","message":"unauthorized"}}`, no sooner than 100 ms after the request came in. Same answer whatever failed. | T `bearer`; M the rest |
| 3 | Failed attempts: 10 per source and credential id, or 100 per source, in 60 s. The token is still checked. | A wrong token then gets `429`, `Retry-After: <seconds>`, JSON code `refused`, also after at least 100 ms. | M (`source_of` from T) |
| 4 | `exograph.toml` can be read. | `503`, JSON code `internal`. | M |
| 5 | No `Origin` header at all. | `403`, JSON code `refused`, message `Refusal::Origin.message()`. | T `refused_host_or_origin`; M the body |
| 6 | Exactly one `Host` header, naming an allowed host; the authority of an absolute-form target too. Allowed: `localhost`, `127.0.0.1`, `[::1]`, the bound address unless it is a wildcard, each `--allowed-host`. No port in the allowed name matches any port; with a port, only it. Names compare in lower case. | `403`, JSON code `refused`, message `Refusal::Host.message()`. | T; M the body |
| 7 | Route by path (the raw path, no percent-decoding, query ignored): `/mcp`; `/credential/exchange` with `POST`. | `/credential/exchange` with another method: `405` `text/plain; charset=utf-8` `method not allowed\n`. Any other path: `404` `text/plain; charset=utf-8` `not found\n`. | M |

Steps 2 to 7 need only the head, so `admit` does them and the body is never read for a
refused request.

### `/credential/exchange` (E `exchange`)

| Behaviour | Who |
|---|---|
| Body read up to 16 KiB; larger or unreadable: `400` JSON, code `invalid_argument`, field `body`, "the body could not be read, or is too large". | M: `Accept { max_body: 16384 }` and `too_large` |
| More than 10 exchanges per line in 60 s, or 64 live exchanged credentials: `429`, `Retry-After`, JSON `refused`. | M |
| `200` JSON `{"id","token","chain":[...],"expires"}`; bad body or name `400`; agent may not act `403`. | M |

### `/mcp` (E `mcp_request`, then R)

Before rmcp sees the request (E):

| Behaviour | Who |
|---|---|
| `Mcp-Session-Id` naming a session this credential did not open (or no session): `404` `text/plain; charset=utf-8` `Not Found: Session not found\n`. | M |
| `POST` without `Mcp-Session-Id` when the line has 32 sessions: `429` JSON `refused`; when the server has 128: `503` JSON `refused`. Checked again after the session opens. | M |

rmcp's checks, in order. Its plain-text bodies carry no `Content-Type` unless said, and no
newline at the end:

| # | Check | Answer when it fails |
|---|---|---|
| 1 | `Host` and `Origin` again (same rule; never fails after E's check). | |
| 2 | Method is `GET`, `POST` or `DELETE`. | `405`, `Allow: GET, POST, DELETE`, `Method Not Allowed` |
| 3 | `POST`: `Accept` lists both `application/json` and `text/event-stream`. `GET`: lists `text/event-stream`. All `Accept` headers are split on unquoted `,`, then on unquoted `;`; the first part is trimmed and compared in any case to the exact media type; an entry with a well-formed `q` of zero does not count. `*/*` and `application/*` do not satisfy it. | `406`, `Not Acceptable: Client must accept both application/json and text/event-stream`, or for `GET` `Not Acceptable: Client must accept text/event-stream` |
| 4 | `POST`: `Content-Type`, up to the first `;`, trimmed, is `application/json` in any case. | `415`, `Unsupported Media Type: Content-Type must be application/json` |
| 5 | `POST`: body of at most 4 MiB (4,194,304 bytes), counted as it is read, whatever `Content-Length` says. | `413`, `Payload Too Large: request body exceeds 4194304 bytes` |
| 6 | `POST`: the body is JSON, and a JSON-RPC message (no batches). | `400` `application/json`: code `-32700` `Parse error: ...` or `-32600` `Invalid request: ...` |
| 7 | `MCP-Protocol-Version`, if present, is one of `2024-11-05`, `2025-03-26`, `2025-06-18`, `2025-11-25`, `2026-07-28`. Absent means `2025-03-26`. | `400`, `Bad Request: Unsupported MCP-Protocol-Version: <v>`; and the JSON `-32600`/`-32020`/`-32602` cases where the header disagrees with the body |
| 8 | A request that is not `initialize` (and not protocol `2026-07-28`) carries `Mcp-Session-Id`. | `400`, `Bad Request: Session ID is required` |
| 9 | The session exists. | `404`, `Not Found: Session not found` (`DELETE` of an unknown id is still `202`) |
| 10 | `GET` or `DELETE` on protocol `2026-07-28`. | `405`, `Allow: POST`, `Method Not Allowed` |

Checks 2 to 4 and 7 to 10 need only the head (`admit`); 5 is `Accept { max_body: 4194304 }`
with `too_large`; 6 needs the body (`handle`).

Answers:

| Request | Answer |
|---|---|
| `POST` of a request | `200`, `content-type: text/event-stream`, `cache-control: no-cache`, `x-accel-buffering: no`, chunked. `initialize` also has `mcp-session-id: <uuid v4, 36 characters>`. Events: a priming event, the messages, then the stream ends when the response to that request has been sent. JSON-RPC errors travel in the stream at `200`. |
| `POST` of a notification or a response | `202`, empty body |
| `GET` | `200`, the same three headers, a stream that stays open; with `Last-Event-ID` it replays; a failed resume is `200` with an empty stream |
| `DELETE` | `202`, empty body; the session ends |
| Protocol `2026-07-28` `POST` | no session; `200` stream with no priming event and no `id:` lines; a first message that is a terminal error is plain JSON with `404` (`-32601`) or `400` |

Server-sent events on the wire (S, R):

- An event is `data: <text>\n`, then `id: <id>\n`, then `retry: <ms>\n`, then `\n`. Each is
  left out when absent. LF only. `event:` is never sent (it would come first).
- Priming event: `data: \nid: 0\nretry: 3000\n\n` on `initialize` and a standalone `GET`;
  `data: \nid: 0/<n>\nretry: 3000\n\n` on a session's `POST` stream.
- Message: `data: <compact JSON>\nid: <k>/<n>\n\n`; standalone stream ids are `0`, `1`, ...;
  the `initialize` result has no `id:` line.
- After 15 s without an event: `:\n\n`. The timer restarts on each event.
- The stream ends by the body ending; there is no last event.
- A session idles out after 300 s without a client message; pings do not count.

### What hyper adds (H)

| Behaviour | Here |
|---|---|
| Header names written in lower case; `content-length` on fixed bodies (also `0` on an empty `202`); `transfer-encoding: chunked` on streams; a `date` header. | Same |
| `HEAD`: the head only. `204`/`304`: no body, no `content-length`. | Same |
| `Expect: 100-continue`: `HTTP/1.1 100 Continue` when the body is first asked for. | Same: sent after `admit` accepts, if the body is not already there |
| A response sent before the request's body was read: the connection closes after it. | Same, unless all of the body had arrived |
| Up to 100 headers, a head of up to about 400 KiB. | 100 headers, 8 KiB a line, 64 KiB a head |

## The parser: what is refused

Every refusal closes the connection after its answer; a parser that has failed gives the
same error for ever, so nothing after a refused request is read as a request.

| Shape | Error | Status |
|---|---|---|
| Request line or target too long | `RequestLineTooLong` | 414 |
| Header line too long, too many headers, head too large | `HeaderLineTooLong`, `TooManyHeaders`, `HeadTooLarge` | 431 |
| A line ending in LF without CR, anywhere in the head, a chunk-size line or the trailer | `BareLf` | 400 |
| A CR not followed by LF inside a line | `BareCr` | 400 |
| Not `method SP target SP version` (wrong count of spaces, tabs) | `BadRequestLine` | 400 |
| Method not a token | `BadMethod` | 400 |
| Target not `/...`, `*` or `http(s)://authority...`; a control, space, non-ASCII byte or `#` in it | `BadTarget` | 400 |
| Version not `HTTP/1.1` or `HTTP/1.0` | `BadVersion` | 400 |
| A header line starting with space or tab (obs-fold; also before the first header) | `ObsFold` | 400 |
| A header line without `:` | `BadHeaderLine` | 400 |
| Header name empty or not a token, which includes a space before the colon | `BadHeaderName` | 400 |
| A control character (other than tab) or DEL in a header value | `BadHeaderValue` | 400 |
| Two `Content-Length` headers, even equal ones | `DuplicateContentLength` | 400 |
| `Content-Length` not digits only (`+3`, `3, 3`, `0x3`, empty) or over 64 bits | `BadContentLength` | 400 |
| `Content-Length` with `Transfer-Encoding`, in either order | `ContentLengthWithTransferEncoding` | 400 |
| `Transfer-Encoding` other than one `chunked` (two headers, `gzip, chunked`, empty), or in HTTP/1.0 | `BadTransferEncoding` | 400 |
| Chunk size not 1 to 16 hex digits (spaces, `0x`, sign) | `BadChunkSize` | 400 |
| A chunk extension (`;`) | `ChunkExtension` | 400 |
| Chunk data not followed by CRLF | `BadChunkEnd` | 400 |
| Trailer fields after the last chunk | `Trailers` | 400 |
| Body over the limit it is read under, from `Content-Length` or as chunks add up | `BodyTooLarge` | 413 (the handler's `too_large`) |

Accepted on purpose: empty lines before a request line (counted against the head's size);
bytes of 0x80 and up in header values (kept as bytes; `get_str` gives `None`); any token
as a method; leading zeros in `Content-Length` and chunk sizes; a request with neither
framing header has no body.

The parser does not require `Host`: the reference answers a missing or doubled `Host` with
`403` after the token check, so that is `policy`'s.

## Deliberate differences from the reference

1. **Stricter parsing than hyper.** hyper accepts equal duplicate `Content-Length`
   headers, chunk extensions, trailers, authority-form targets (`CONNECT host:port`) and
   much larger heads. These are refused here (table above). No MCP client sends them.
2. **Head limits are smaller:** 8 KiB lines and a 64 KiB head against hyper's ~400 KiB.
3. **A connection answers at most 1,000 requests** (`max_requests`), then closes with
   `connection: close`. hyper has no cap. Clients reconnect.
4. **A refused request's unread body.** hyper may read a little of it to keep the
   connection; here the connection is kept only if the whole body had already arrived.
   Otherwise the answer says `connection: close`, and the socket is read and dropped for
   up to `linger` (500 ms, 64 KiB) so that the answer is not lost to a reset.
5. **Server-sent events with line breaks in `data`.** sse-stream writes them raw, which
   would let data forge fields. Here each line gets its own `data: `, and an `id` or
   `event` with CR, LF or NUL is left out. rmcp's data is single-line JSON, so its bytes
   are unchanged.
6. **One thread per connection**, where the reference has one task. The caps are the
   same (128), so the worst case is 128 threads plus the accept thread. The reference's
   test that hung-up clients hold no thread (`writes_that_wait_hold_no_thread`) is about
   tool calls, and is the MCP crate's to meet: a streaming response must not need a
   thread of its own beyond the connection's.
7. **An event stream is pulled** (`EventStream::next(wait)`) by the connection's thread,
   not pushed. A client that has gone is noticed at the next write, at most `ping_every`
   later (15 s), where hyper notices at once. Until then the place is held.
8. **A response the handler builds wrongly** (a header with CR or LF, a status outside
   100 to 999) is answered `500` with an empty body. The `http` crate would have panicked
   or refused at build time.
9. **Header order and bytes are not hyper's.** Names are lower-case as hyper's are; the
   order is the handler's headers, then `content-length` or `transfer-encoding`, then
   `connection`, then `date`. Chunk sizes are lower-case hex, one chunk for each event.
10. **No logging.** The reference writes to standard error; here `Handler::notice` is
    called and the MCP crate logs.

## std APIs

Everything used was found in Rattle's library (`library/{core,alloc,std}/src`; search with
`grep -R`, since many files there are links): `TcpListener::{bind, accept, local_addr}`,
`TcpStream::{connect_timeout, set_read_timeout, set_write_timeout, set_nodelay, shutdown}`,
`Read`/`Write` for `&TcpStream`, `io::ErrorKind`, `thread::Builder::spawn`, `thread::sleep`,
`Arc`, `AtomicBool`, `Instant`, `SystemTime`/`UNIX_EPOCH`, `Duration::saturating_sub`,
`SocketAddr::set_ip`, `Ipv6Addr::{segments, to_ipv4_mapped}`, `Vec::drain`.

Avoided, because Rattle lacks them or they differ:

- **`Mutex`, `Condvar`, `mpsc`.** Rattle's plain `Mutex::lock` returns the guard, the
  dialect's returns a `LockResult`; rather than depend on which one `.rs` files see, the
  server shares only `AtomicBool`s. The list of open connections belongs to the accept
  thread alone; a connection's thread marks its place done through one flag.
- **`JoinHandle::join`.** Same split (`T` against `Result<T>`). The server never joins:
  connection threads are detached, and `serve` runs on the caller's thread. (The tests
  join with `.unwrap()`, which the dialect's `thread` accepts.)
- **Unwinding.** `Place` gives a connection's place back in `Drop`; under cargo that
  also covers a handler that panics, in Rattle a panic ends the process anyway.
- **`usize::try_from(u64)`**: a comparison and a cast are used instead. (The library
  has it, `library/core/src/convert/fallible.rt:97`; corrected 2026-12-19.)
- **No socket options beyond the above:** no `SO_REUSEADDR` control, no `poll`, no
  non-blocking accept. So `Stopper::stop` wakes the accept loop by connecting to it.
- **No date formatting, no hex formatting of chunk sizes:** written here (`http_date`,
  `push_hex`). `format!` is used only in `Source::name`.

The tests use more of std than the library code (`mem::replace`, `from_str_radix`,
`windows`, `split_once`, closures); check them when the Rattle builder exists.

## Known gaps

- **Not checked by Rattle.** Only cargo has compiled this. `let ... else`, default type
  parameters (`Response<S = NoStream>`), associated types on `Handler` and a function
  pointer argument (`policy::all_bytes`) are the constructs to check first.
- **A stream holds its connection's thread**, and a vanished client is noticed only at
  the next write (difference 7). With 128 places this is the reference's exposure too,
  but a credential holder can pin places with idle `GET` streams for as long as pings
  are accepted, as in the reference.
- **No deadline on bodies or writes by default**, as the reference (after the token
  check). Unlike the reference, a thread waits, not a task. `body_timeout` and
  `write_timeout` exist; the MCP crate should consider setting them for remote serving.
- **Stopping does not wait.** `Stopper::stop` ends the accept loop; connection threads
  go on until their connections close. The reference's 35 s wait for tool calls is the
  MCP crate's, which also has to answer `503` on open connections meanwhile.
- **A spinning stream.** An `EventStream` that returns `Idle` without waiting spins its
  thread. That is a handler bug, not something a client can cause.
- **The 100 ms floor on `401`/`429`** is a sleep in `admit`, on the connection's thread.
- **`Expect` other than `100-continue`** is ignored, not answered `417`.
- **IPv6 zone ids, `Host` validation beyond the reference's**: as the reference.
- `Last-Event-ID`, session ids and protocol headers are read by the handler from
  `Head::header`; nothing here interprets them.

## Properties to prove first

1. **The parser never panics**, for any bytes and any sequence of `feed`, `poll_head`,
   `poll_body`. Every index is a `get`, every sum on input sizes is checked or
   saturating; the remaining plain arithmetic (`lf - 1`, `remaining - n`, `end - 1`) has
   its bound in the line above. This is the property the process's life depends on.
2. **Splitting does not matter:** for any input and any way of cutting it into feeds,
   the sequence of heads, bodies and the first error is the same as for one feed. Tested
   for every cut in two and byte-at-a-time on the tables, not proved. The invariant is
   that `scan_line` decides from a prefix: `TooLong` once `max + 2` bytes hold no LF,
   whatever follows.
3. **Bounded memory:** between polls the parser holds at most one line (`max + 2` bytes)
   plus what was fed last, and a body never grows past the limit given to `poll_body`
   (`fits` is checked before any chunk's data is taken).
4. **One framing, one request:** `framing_of` gives `Chunked` only for exactly one
   `transfer-encoding: chunked` and no `content-length`, and `Length(n)` only for
   exactly one all-digit `content-length`; a failed parser never yields a head again.
5. **A response head cannot be split:** `encode_head` returns bytes with exactly one
   empty line, at the end, for any status and header strings it accepts; and
   `encode_event` output ends in exactly one empty line with every line starting with a
   field name it chose, for any `Event`.
6. **Round trip:** `parse_request` of `encode_chunk`ed data gives the data back (tested),
   and `parse_header_line(name ": " value)` gives back any pair `encode_head` accepts.
7. **Admission:** `has_room` never admits past `total` or `per_source`, and
   `forget_closed` removes exactly the places marked done.
8. **`names_allowed_host` and `bearer` agree with the reference** on the reference's
   test tables (tested); then that `split_authority` accepts only `[A-Za-z0-9.-]` names
   or bracketed hex-colon-dot, with a port of at most 65535.
