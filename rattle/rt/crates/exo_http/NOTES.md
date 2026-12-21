# exo_http_rt

Native Rattle rewrite of `//rust/crates/exo_http`. The crate name is `exo_http_rt` so the
differential tests can link the Rust-dialect twin beside it.

## What is proved

`bazel build //rt/crates/exo_http:exo_http_rt` proves the crate, and the same build proves
the `#[test]` functions.

- Every function in `parse`, `response` and `policy` is `#[total]`, including
  `NoStream::next`: it does not panic, it ends, and it does no IO. `#![total(derives)]`
  makes the standard derives total. The crate does not use a crate-wide `#![total]`.
- The default bodies of `Handler::too_large` and `Handler::notice` are `#[total]`. The
  mark covers the default body only; an impl that overrides either method keeps its own
  marks. `Handler::admit`, `Handler::handle` and `EventStream::next` have no default:
  the caller writes them, and a real handler reads a store, takes locks, logs, or waits
  for events, so the trait does not require them to be total.
- An implementor that reads the clock or a store, or sleeps, stays plain Rattle: it marks
  its own `admit`, `handle`, `notice`, `too_large` or `next` `#[unconfined]` (and
  `#[partial]` if needed). Rattle lets an impl method carry marks the trait method does
  not, and `Server::serve`, the only caller, is already `#[unconfined]`. The server tests
  do this: `Routes::handle` and `Events::next` in `src/tests/server.rt` read `Instant::now`
  and sleep. So the trait needs no effectful variant, and the existing implementors keep
  compiling.
- The RFC 9112 twins live in `specs/Rfc9112.antt`. Parser leaves are proved equal to those
  twins: `trim_ows`, `is_token_byte`, `is_token`, `find_byte`, `parse_decimal`,
  `is_target`, `strip_prefix_ignore_case`, `parse_request_line`,
  `parse_header_line`, `parse_chunk_size`, `Headers::count`, `Headers::one`, and
  `framing_of`.
- Response serialization is proved equal to the twins: `reason`, `bodiless`, `managed`,
  `valid_name`, `valid_value`, `push_decimal`, `push_hex`, `encode_chunk`, `encode_head`,
  and `encode_full`. A successful `encode_head` is the status line, the accepted fields,
  the body delimiter, `connection`, `date`, and the final CRLF. A refused head is error 1
  or 2, and `encode_full` returns that same refusal.
- `scan_line` resumes at `scanned`. When that prefix holds no LF, the result is the RFC
  9112 line. A finished `Whole` line also keeps `len + 2` inside the slice, for every
  `scanned`.
- The parser is bounded. Its `Input` has the ghost invariant `pos ≤ length buf`.
  `Input::rest` and `Parser::buffered` say how that cursor relates to the buffer. A
  finished line advances `pos`.
- `specs/Message.antt` is the whole-request rule: `line_of` takes one line (or refuses it
  as too long, a bare LF or a bare CR), `head_from` runs the request line and the header
  lines under the head limits, `body_from` runs the body states (no body, a fixed length,
  or chunks with their CRLFs and an empty trailer), and `request input limits max_body`
  is a head then a body from the start of `input`, with the count of bytes taken. Both
  rules carry explicit fuel. `request` gives the head more fuel than there are bytes, and
  the body more than its measure, so the fuel never runs out first.
- `parse_request` is proved equal to `specs.request input limits max_body`, for every
  input: the same refusal, the same "not yet" (`Ok None`), and the same request and
  `used` count. It also promises `used ≤ length input`.
- `Parser::poll_head` and `Parser::poll_body` are proved against `head_from` and
  `body_from` from the parser's state, when the parser has not failed and holds no
  partial line scan (`scanned = 0`). `poll_head` also says a finished head leaves the
  parser at `BodyStart` with the head's framing and an empty body, and `poll_body` that a
  finished body leaves it at `RequestLine` with no framing. Both promise that a refusal
  is kept in `failed`. The loops `head_step`
  and `body_step` carry the spec through each turn with a fuel-carrying invariant in
  `proofs/Invariants.antt`; the hand answers are in `proofs/Request.antt`.
- The buffer and cursor live in a private `Input` (`buf`, `pos`, `scanned`, with the ghost
  invariant `pos ≤ length buf`). `Input::take_line` is proved equal to `line_of` on the
  rest of the buffer when `scanned = 0`. `take_head_line` adds the head-size limit and is
  proved equal to `head_line_of`. `take_data` takes a fixed run of body bytes.
- How the rest of the buffer ends a chunk is `crlf_end` (0 for CRLF, 1 for a strict prefix
  of CRLF, 2 otherwise), proved equal to `specs.crlf_end` by structural matching with
  `split_first`.
- `ParseError::status` promises that the status is one of 400, 413, 414 and 431. It
  also gives each error its status: 414 for a long request line, 431 for a long header
  line, too many headers or a large head, 413 for a large body, and 400 otherwise.
- Loop invariants and measures are in `proofs/Invariants.antt`. The head loop decreases
  `length buf - pos`. The body loop decreases `(length buf - pos) * 8` plus a rank of the
  body state, because some body steps change state without consuming a byte.
- The head and body loop invariants name `now.self.old.input.pos` and
  `now.self.old.input.buf`. In a `&mut self` loop the invariant's `self` is a `MutValue`,
  and `old` is the parser at the current iteration. The measure names the plain value,
  `now.self.input.pos`. Writing `now.self.input.pos` in the invariant does not elaborate.
- The server does IO. Its IO functions are `#[partial]` and `#[unconfined]`: `Stopper::stop`,
  `Server::bind`, `Server::serve`, `refuse`, `read_some`, `read_head`, `read_body`,
  `write_all`, `date_now`, `serve_connection`, `write_response`, `write_failure`,
  `write_events`, and `finish`. `Server` is `#[partial]` because dropping a `TcpListener`
  may block. `Stopper` has no `Debug`, because `Atomic::fmt` may panic. The differential
  tests are `#[unconfined]` because the twin's dialect is unconfined. The server tests that
  open loopback sockets are `#[unconfined]`, and some are `#[partial]`.

## Agreement with the twin

`src/differential.rt` compares this crate with `//rust/crates/exo_http` on the same
inputs: whole requests, pipelined requests, unfinished requests, the twin's refusal
table, small head limits, request-line and header pieces, and both parsers fed in one
piece, in two pieces, and one byte at a time. Each head those feeds produce is compared
in full: method, target, path, query, authority, version, framing, keep-alive, expect,
and every header. The parse cases include `OPTIONS *`, `HTTPS://`, `http://?x`, and a
header value with a tab and bytes at or above `0x80`. The request-line cases include
the targets the RFC refuses and both crates accept (`GET *`, `http://:80/`,
`http://@/`, `/a{b}|c^d`, `/%zz`), and `#`, `http://`, `http:///`, authority-form and a
missing target, which both refuse.

Response bytes cover version, keep-alive, each delimiter and a date, sampled statuses
between 100 and 999 and refusals outside that range, mixed-case and invalid names, a managed header
with an invalid value, an invalid date, and values with a tab, a byte at or above
`0x80`, or `0x7f`, plus chunk encoding and event lines. `encode_head` and `encode_full`
are compared on statuses 99, 100, 200, 204, 304, 999 and 1000 with good and refused
headers, under both versions, both keep-alive settings, and each delimiter, with and
without `head_only`. `BadStatus` and `BadHeader` are compared as those two errors.
Event comparisons cover an `event` name, and an `event` or `id` that holds CR, LF or
NUL, which the encoder leaves out.

Policy checks cover allowed hosts, the bearer token and its refusals, `hosts_served` for
loopback, the unspecified address, the IPv6 bound addresses `2001:db8::1` and
`fe80::1:0:0:1`, a repeated `--allowed-host`, `AllowedHost::authority`, a host allowed
on one port only, the host and origin refusals, and sources.

The unit tests in `src/tests/` are the twin's tests, written without `unwrap`. The
server tests start the server on `127.0.0.1:0` and speak to it over a loopback socket.

## Where the twins are looser than the RFC

`specs/Rfc9112.antt` states what both crates accept. It is stricter than RFC 9112 in
the ways its header lists, and looser in these, which the differential tests pin:

- Asterisk-form is accepted for any method, as in `GET * HTTP/1.1`. RFC 9112 section
  3.2.4 allows `*` only with OPTIONS.
- Origin-form accepts any visible ASCII byte except `#`. RFC 3986 refuses `"`, `<`,
  `>`, `\`, `^`, a backtick, `{`, `|`, `}` and a `%` that is not followed by two hex
  digits.
- Absolute-form needs only a non-empty authority, so `http://:80/` and `http://@/` are
  accepted. RFC 9110 section 4.2.1 says a recipient must reject an empty host.
- A response to an HTTP/1.0 request is written as HTTP/1.0. RFC 9110 section 2.5 says a
  server should send the highest version it supports.
- `encode_head` writes `transfer-encoding: chunked` for HTTP/1.0 too, which RFC 9112
  section 6.1 forbids, and does not add `connection: close` to a close-delimited body
  asked to keep the connection alive, which RFC 9112 section 6.3 rules out. The server
  never asks for either: it chunks only HTTP/1.1 responses and keeps a connection alive
  only for a framed body. The public `encode_head` keeps the twin's behaviour.
- RFC 9112 section 3.2 says a server must answer 400 to an HTTP/1.1 request with no
  `Host` field, or with more than one. Neither parser checks this. The policy check
  `refused_host_or_origin` refuses a head without exactly one allowed `Host`, and a
  handler that calls it from `admit` gets the RFC's behaviour; a handler that skips it
  sees requests with no `Host`.
- An unknown transfer coding (`gzip`, or `gzip, chunked`) is `BadTransferEncoding`,
  answered with 400. RFC 9112 section 6.1 says a server should answer 501. The twin
  answers 400 too.
- `valid_value` accepts a field value with leading or trailing spaces or tabs. RFC 9110
  section 5.5 says a field value has none; a recipient trims them, so the bytes are
  still read as the same value.
- The reason phrases for 413 and 422 are the older "Payload Too Large" and "Unprocessable
  Entity". RFC 9110 renamed them "Content Too Large" and "Unprocessable Content". A
  client ignores the reason phrase (RFC 9112 section 4), and the twin uses the old ones.
- A handler that returns an event stream with a status that has no body (1xx, 204,
  304) gets a head without a delimiter followed by chunked event bytes, which RFC 9110
  section 6.4.1 rules out. The twin does the same. A handler should not do it; the
  server does not stop it.

## Differences from the twin

- `Handler`, `Ticket` and `Stream` require `Drop`, because a native type is linear unless
  it can be dropped. The twin's dialect drops every type.
- `scan_line` resumes at `scanned`, clamped to the end of the slice. The twin starts at
  `scanned` and its loop stops at the end of the slice, so both give the same answer for
  every count. When the skipped prefix holds no LF, that answer is the RFC 9112 line.
- `Parser`'s derived `Debug` shows the buffer and cursor nested as
  `input: Input { buf, pos, scanned }`.
- `ascii_string` uses `to_owned` where the twin uses `to_string`. Both copy the same
  ASCII bytes.
- The head-size check compares the line with the room left
  (`len >= room || room - len < 2`), where the twin adds `len + 2` to the count with
  saturation. They differ only when `max_head_bytes` is `usize::MAX` and the count would
  overflow, which no input of a real size reaches. The comparison is what
  `specs.head_line_of` states.

## Open goals

- `scan_line` equals the RFC 9112 line only when its first `scanned` bytes hold no LF.
  `take_line`, `poll_head` and `poll_body` state the spec equality only when
  `scanned = 0`. A parser fed in pieces stops mid-line with `scanned > 0`, and the poll
  after the next `feed` is not yet tied to the spec. That incremental parsing gives the
  same heads and bodies as one whole feed is checked by the differential tests (every
  two-piece cut and byte at a time), not proved.
- The constant `LAST_CHUNK` is not tied to a spec. It is the five bytes `0\r\n\r\n`,
  and the server tests check the chunked bodies that end with it.
- `encode_event`, `http_date`, and the `policy` functions are total, and the differential
  tests compare them with the twin. They do not yet have functional contracts against an
  AnTT twin.
- The twins are not yet checked apart from the code. Round-trip lemmas between the
  parse and serialize twins, such as `decimal (decimal_digits n) ≡ Some n` and
  `chunk_size (hex_digits n) ≡ Ok n`, would catch a mistake that the code, the AnTT
  twin and the Rust twin share.
- `specs/Message.antt` joins the leaf twins with the parser's own state machine (its
  `State`, the `body_rank` measure, `crlf_end`'s codes). The leaves follow RFC 9112, but
  the joining is checked against RFC 9112 sections 2.1 and 6.3 only by the differential
  tests. A round trip, such as `request` of a serialized request giving it back with
  `used` its length, would check it apart from the code.
- After a whole request, `poll_body` says the parser is at `RequestLine` with no framing,
  but no contract says `head_bytes` is back to 0, so the next request on the same
  parser (pipelining) is tied to `head_from` from that state, not to `request` of the
  remaining bytes. The differential tests feed pipelined requests.
- `Headers::get`, `get_str`, `lists`, `Head` accessors, and the small `Response`
  constructors are total. Their results are checked by the unit tests and the differential
  tests, not by functional contracts.

## Split

The crate is past the thousand-line guide, and `src/parse.rt` alone is over that. This
stream may touch only this folder, so the split is left for a later change: `Headers` and
`Head` apart from `Parser`, then `parse`, `response` and `policy` as one pure crate, and
`server` as a crate that depends on the pure one. `TOOLCHAIN.md` already lists the twin's
tests among those that open loopback sockets. Adding `exo_http_rt` to that list is outside
this folder.

## Library gaps

Searched `/home/ubuntu/rattle/rattle/library` for the std APIs this port uses
(`TcpListener`, `TcpStream`, `to_ascii_lowercase`, `eq_ignore_ascii_case`,
`extend_from_slice`, `drain`, `from_utf8`, `from_str_radix`, `connect_timeout`). Those
APIs are present. The gaps that changed the port are proof gaps, not missing functions:

- A caller sees only a callee's contract, so `Input::take_line`, `take_head_line`,
  `take_data`, `Input::consume`, `Input::rest` and `Parser::buffered` state how `pos` and
  `buf` change. Without those
  clauses the head and body loop measures do not prove.
- `IpAddr` implements `Display`, which `AllowedHost::ip` uses. `Source::name` writes the
  address itself.
- Derived `Debug` on `TcpListener` and `AtomicBool` is not total, so `Server` and
  `Stopper` do not derive it.
- A constant that calls `Duration::from_secs` needs `const_eval = True` on the library
  rule.
- A tactic does not unfold an `unfoldable` spec unless the proof names it on an
  `unfolding` line. `chunked_line`, `close_line`, `keep_alive_line`, and `date_prefix`
  stay `abbrev`, so a proof can name their bytes without unfolding them.
