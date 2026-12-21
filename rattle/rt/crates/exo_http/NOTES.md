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
- The parser is bounded. `Parser` has the ghost invariant `pos ≤ length buf`. `rest` and
  `buffered` say how that cursor relates to the buffer. A finished line advances `pos`.
- `parse_request` promises `used ≤ length input` when it returns a whole request. The
  count is `input.len() - parser.buffered()`, with no saturating subtraction. `Parser::new`
  starts with an empty buffer and cursor 0. One `feed` of `input` leaves the buffer the
  same length as `input` and the cursor at 0. `poll_head` and `poll_body` leave the buffer
  unchanged and never move the cursor backward, and the head and body loops keep that
  frame from the state the loop started in. `buffered` is then the unconsumed suffix, so
  `used` is the prefix the parser consumed, and the subtraction is in range.
- `ParseError::status` promises that the status is one of 400, 413, 414 and 431. It
  also gives each error its status: 414 for a long request line, 431 for a long header
  line, too many headers or a large head, 413 for a large body, and 400 otherwise.
- Loop invariants and measures are in `proofs/Invariants.antt`. The head loop decreases
  `length buf - pos`. The body loop decreases `(length buf - pos) * 8` plus a rank of the
  body state, because some body steps change state without consuming a byte.
- The head and body loop invariants name `now.self.old.pos` and `now.self.old.buf`. In a
  `&mut self` loop the invariant's `self` is a `MutValue`, and `old` is the parser at the
  current iteration. The measure names the plain value, `now.self.pos`. Writing
  `now.self.pos` in the invariant does not elaborate.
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

Response bytes cover version, keep-alive, each delimiter and a date, statuses 100 to
999 and the refusals outside that range, mixed-case and invalid names, a managed header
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

## Differences from the twin

- `Handler`, `Ticket` and `Stream` require `Drop`, because a native type is linear unless
  it can be dropped. The twin's dialect drops every type.
- `scan_line` resumes at `scanned`, clamped to the end of the slice. The twin starts at
  `scanned` and its loop stops at the end of the slice, so both give the same answer for
  every count. When the skipped prefix holds no LF, that answer is the RFC 9112 line.
- `ascii_string` uses `to_owned` where the twin uses `to_string`. Both copy the same
  ASCII bytes.

## Open goals

- `scan_line` equals the RFC 9112 line only when its first `scanned` bytes hold no LF.
  `take_line` does not carry that fact, so no caller yet gets the RFC line equality
  from it; it gets the bound on `len + 2`.
- The constant `LAST_CHUNK` is not tied to a spec. It is the five bytes `0\r\n\r\n`,
  and the server tests check the chunked bodies that end with it.
- `parse_request`, `Parser::poll_head`, and `Parser::poll_body` are not yet equal to an
  AnTT function of the whole input. The line, header, chunk, and framing twins are proved,
  and the cursor bound is proved. That a whole request, including `used` when bytes remain
  for the next request, agrees with the twin is checked by the differential tests.
- `encode_event`, `http_date`, and the `policy` functions are total, and the differential
  tests compare them with the twin. They do not yet have functional contracts against an
  AnTT twin.
- The twins are not yet checked apart from the code. Round-trip lemmas between the
  parse and serialize twins, such as `decimal (decimal_digits n) ≡ Some n` and
  `chunk_size (hex_digits n) ≡ Ok n`, would catch a mistake that the code, the AnTT
  twin and the Rust twin share.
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

- A caller sees only a callee's contract, so `take_line`, `take_head_line`, `take_data`,
  `consume`, `rest` and `buffered` state how `pos` and `buf` change. Without those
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
