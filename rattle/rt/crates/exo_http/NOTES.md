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
  `scanned`. `Input` carries a second ghost field, `fresh`: its first `scanned` bytes past
  `pos` hold no LF. `Input::feed` keeps it (it moves the unread bytes to the front, then
  appends), and so does `take_line` on every path. So a parser fed in pieces, which stops
  mid-line with `scanned > 0`, still reads the RFC line after the next `feed`.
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
  `used` count. It also promises `used ≤ length input`. It runs one private
  `Parser::poll_request` (head, then body), which is proved against
  `specs.request_at buf pos` from the parser's start state.
- `Parser::poll_head` and `Parser::poll_body` are proved against `head_from` and
  `body_from` from the parser's state whenever the parser has not failed, whatever
  partial line scan it holds. `poll_head` also says a finished head leaves the
  parser at `BodyStart` with the head's framing and an empty body, and the head counters,
  method, target and header list cleared. `poll_body` says a finished body leaves it at
  `RequestLine` with no framing, version `Http11`, an empty body and the rest as it was:
  the start state again. Both promise that a refusal is kept in `failed`.
- Pipelining: `Parser::feed` keeps every field but the buffer, and its new buffer is the
  unread bytes then the new ones. `request_shift` proves
  `request_at buf p ≡ shift p (request (drop p buf))`, so the next request in a buffer is
  parsed as if it came alone, with positions moved by `p`. Each poll's contract starts
  from the parser's state and ends in the start state, so by chaining them, each request
  after a whole one is `request` of the bytes left. No single lemma states that sequence
  over several `feed` calls. `poll_request` drops a head when its body is not all there
  yet, which is why only `parse_request`, with all its bytes, uses it.
- The loops `head_step`
  and `body_step` carry the spec through each turn with a fuel-carrying invariant in
  `proofs/Invariants.antt`; the hand answers are in `proofs/Request.antt`.
- The accessors that decide how a connection goes on have contracts against RFC twins in
  `specs/Policy.antt`: `Headers::get` (`first_value`), `Headers::lists` and `list_has`
  (the comma-separated items of RFC 9110 section 5.6.1, `items_acc` and `any_item`),
  `Head::keep_alive` (RFC 9112 section 9.3, `keeps_alive`) and `Head::expects_continue`
  (RFC 9110 section 10.1.1, `expects_100`). Content-Length against Transfer-Encoding is
  `framing_of` against `framing` (error 17 when both are present).
- Server-sent events: `encode_event` (with `push_field` and `push_data`) is proved equal to
  `event_wire`. A line break in the data (CRLF, CR or LF) starts a new `data: ` line, and
  an `event` or `id` value holding CR, LF or NUL is left out.
- Policy: `parse_port`, `all_host` and `all_ipv6` are proved against `port`, `host_byte`
  and `ipv6_byte`. `split_authority` is proved equal to `split_t` (an IP literal in
  brackets, or a name split at its first colon, lower-cased, with a port of one or more
  digits, leading zeros allowed, at most 65535). `split_t` states the twin's reading of
  `host [ ":" port ]` rather than RFC 3986's grammar: a registered name is letters,
  digits, `-` and `.` only, narrower than `reg-name`; a bracketed IP literal is any hex
  digits, colons and dots with a colon, looser than `IPv6address`, and `IPvFuture` is not
  read. Either way the host must still equal an allowed one. `names_allowed_host` is proved
  equal to `names_allowed` (`split_t`, then `allowed_by`). `refused_host_or_origin` is
  proved equal to `refusal_t`: `Some Origin` when an `Origin` field is present, else
  `None` exactly when there is one `Host` field, its value is text that names one of
  `hosts`, and the target's authority, if it is in absolute form, names one of `hosts`
  too. That is the check against DNS rebinding.
  `target_authority` (after the first `://`, up to the first `/` or `?`) is proved
  against the spec of the same name, through `authority_span`, which gives where that
  authority starts and ends in the target (`specs.authority_span`).
- The target's parts, in `proofs/Span.antt`: `Head::authority` is `target_authority`,
  `Head::path` is `path_t` (from where the authority ends, or from the start, up to the
  first `?`, and `/` when that is empty) and `Head::query` is `query_t` (what follows
  that `?`). Each part is cut out of the target's text at an ASCII byte (`/`, `?`, or
  the end), so every cut is at a character boundary and `str::get` never refuses it.
- `AllowedHost::parse` is `split_t` of the value trimmed as `str::trim` trims it
  (`TrimsSpace`). `AllowedHost::ip` is `ip_host`: the address as `IpAddr`'s `Display`
  writes it, with no port. `AllowedHost::authority` writes `authority_t`: the host, in
  brackets when it holds a colon, then `:port` when there is a port. Two round trips in
  `proofs/Allowed.antt` join them: `authority_round_trip` (`split_t x ≡ Some (h, p)`
  gives `split_t (authority_t h p) ≡ Some (h, p)`) and `parse_authority_round_trip` (an
  allowed host that `parse` read is read back the same from its `authority()`, trimmed).
- `hosts_served local extra` is `served_t local extra`: `localhost`, `127.0.0.1` and
  `::1`, then the bound address unless it is unspecified, then each extra host, each
  host and port once and in that order. `served_allows` says what that list lets in:
  a host and port is allowed by it exactly when a loopback name allows it, or the bound
  address does and is not unspecified, or an extra host does.
- `bearer` also promises `bearer_token` of the token it returns: one or more text bytes
  whose first and last are neither a space nor a tab. That is exactly what it accepts:
  `bearer_takes` shows that every such token after `Bearer` and one space, in the one
  `Authorization` field, is returned. It does not check RFC 6750's narrower `b64token`,
  as the twin does not; see the comment on `bearer_token`.
- Small accessors have exact contracts: `Limits::standard`, `Headers::push`, `entries`,
  `is_empty` and `get_str`, `Head::header`, `Parser::phase` (`phase_of`) and `is_idle`,
  `Refusal::message` (`refusal_message`), `Event::data`, the `Response` constructors
  (`new`, `header`, `body`, `text`, `json`, `events`), `Config::contract` (field by
  field, durations in nanoseconds) and `Server::local_addr`.
- Server helpers: `frame` writes `event_wire`, inside `encode_chunk` when the body is
  chunked (`framed_event`). `has_room` is `has_room_t`: fewer than `total` connections
  open and, with a cap per source, fewer than `most` from this source (`count_source`,
  through `same_source`: the same kind and the same octets or segments; a loop
  invariant in `proofs/Invariants.antt`, the count's bound in `proofs/Room.antt`).
  `Server::stopper`'s wake address is `wake_t`: the bound address, with the loopback
  address of its kind in place of an unspecified one.
- `Response::asks_close` is `AsksClose`: some field named `connection` in any case whose
  value, trimmed as `str::trim` trims it, is `close` in any case; `false` exactly when
  there is none. `str::trim`'s contract is a relation, so `proofs/Trim.antt` proves
  `trims_unique`: it holds of one text only, from the library's `first_once` and
  `last_once`.
- `bearer` is proved equal to `bearer_t`: the one `Authorization` field, when its value is
  text, split at its first space; the scheme is `Bearer` in any case and the token is the
  rest with OWS trimmed, not empty (RFC 6750 section 2.1, RFC 9110 section 11.1).
  `ascii_text` promises `None` exactly when a byte is not text (tab or `0x20`..`0x7e`),
  and the same bytes otherwise.
- `http_date` is proved to write the IMF-fixdate of RFC 9110 section 5.6.7
  (`specs/Date.antt`, `IsFixdate`): the date `y-m-d` it writes is a real date whose day
  number, counted one year and one month at a time from 0001-01-01, is 1970-01-01's plus
  the whole days of the clamped time, with `hh:mm:ss` from the same time and the week day
  from the day number (0001-01-01 was a Monday).
  The code's arithmetic is Howard Hinnant's `civil_from_days`, proved against that
  calendar in `proofs/Date.antt` for every day up to 9999-12-31; later times are written
  as the last second of 9999.
- `source_of` is proved equal to `source_t` (an IPv4-mapped IPv6 address counts as IPv4,
  any other IPv6 address as its first four segments), and `Source::name` writes
  `v4_name` (dotted decimal) or `v6_name` (four lower-case hex segments, then `::/64`).
- `specs/Abnf.antt` states RFC 9112's grammar as rules on bytes, built by
  concatenation, with no scanner in them. It borrows from `specs/Rfc9112.antt` only
  the byte classes with `all` and `token`, the values of digit strings (`decimal`,
  `hex_acc`) and the plain list functions `count_name` and `first_value`; from
  `specs/Message.antt` only the version literals `version_wire`. The rules are `IsTarget` (asterisk-,
  origin- or absolute-form, with `IsAbsoluteForm` naming the scheme and a non-empty
  authority; its comment lists where it is looser than the RFC, as the crate is),
  `IsRequestLine` (`method SP request-target SP HTTP-version`), `IsFieldLine`
  (`field-name ":" OWS field-value OWS`, with `IsOws` and `IsFieldValue`), `Framed`
  (how section 6.3 frames a request's body: none, one `content-length`, or HTTP/1.1
  `transfer-encoding: chunked`) and `IsChunkSize` (`1*HEXDIG`, at most 16). In
  `proofs/Leaves.antt` each leaf twin is proved equal to its rule in both directions:
  `target_sound` and `target_complete` (any case in the scheme),
  `request_line_sound` and `request_line_complete`, `field_line_sound` and
  `field_line_complete` (any OWS around the value, any case in the name),
  `framing_sound` and `framing_complete`, and `chunk_size_sound` and
  `chunk_size_complete` (leading zeros and upper-case digits included).
- `specs/Abnf.antt` also states a whole request: `IsRequest lim limit wire req` is
  `IsHead` (any number of empty lines, the request line, the field lines and the empty
  line, each line ended by CRLF, within `lim`'s four head limits, with `Framed`
  framing) followed by `IsBody` (nothing, exactly the Content-Length bytes, or
  `IsChunked`: chunks of `IsChunkSize` digits and as many data bytes, a last chunk of
  zeros and an empty trailer), with at most `limit` body bytes. `request_complete` in
  `proofs/Whole.antt` proves that `request (wire ++ rest) lim limit` reads any such
  `wire` as `req` and takes exactly `length wire` bytes, whatever `rest` is. Unlike the
  round trips, the head may have leading empty lines, any OWS and any case in field
  names, and the chunk sizes may have leading zeros or upper-case digits.
  `request_sound` in `proofs/Sound.antt` is the other direction: when `request input
  lim limit` is `Ok (Some (req, used))`, `take used input` is a request of the rule
  and `req` is the one it gives. `parse_request` carries both as contract clauses,
  `grammar_sound` and `grammar_complete`, answered from its contract `result ≡
  specs.request …`. So the parser takes exactly the requests of the rule, each as the
  rule says. When it answers `Ok None` or an error, completeness says no prefix of the
  input is a request of the rule. Which of those two answers it gives, and which error,
  the rule does not say; that is `specs/Message.antt`'s state machine, checked by the
  differential tests.
- Round trips in `proofs/RoundTrip.antt` check the parse twins against the serialize
  twins, apart from the code: `decimal (decimal_digits n) ≡ Some n` and
  `chunk_size (hex_digits n) ≡ Ok n` for every `u64`; `scan_line` and `line_of` on a line
  then CRLF; `request_line_t` and `field_line_t` on what `request_line_wire` and
  `field_line_wire` write; and `request_round_trip`: `request (request_wire m t v fields
  body ++ rest)` gives the request back with its length used, for a token method, a
  request target, lower-case token field names with trimmed values of field bytes, a body
  framed by no field or by `content-length`, within every limit. `request_at_round_trip`
  states it at any position of a buffer. The framing is a premise of these two
  (`framing_t fields v ≡ Ok f`); `content_length_frames` discharges it for one
  `content-length` field holding `decimal_digits n` and no `transfer-encoding`, through
  the decimal round trip, and `no_framing` for neither field.
- `request_round_trip_chunked` does the same for a chunked HTTP/1.1 body: the chunks
  `cs`, written as `chunks_wire cs` (each chunk by `encode_chunk`, then `last_chunk`),
  read back as their data `chunks_data cs`, within the body limit, and the parser takes
  exactly the request's bytes. A zero-length chunk is not sent, so it reads back as
  nothing. `chunked_frames` discharges its framing premise for one `transfer-encoding`
  field whose value is `chunked` in any case and no `content-length`. The last chunk,
  `0` CRLF then the CRLF of an empty trailer section, is the spec `last_chunk`; the
  server writes it through `last_chunk()`, whose contract is that spec, and the public
  `LAST_CHUNK` constant holds the same bytes.
- The buffer and cursor live in a private `Input` (`buf`, `pos`, `scanned`, with the ghost
  invariant `pos ≤ length buf`). `Input::take_line` is proved equal to `line_of` on the
  rest of the buffer, whatever `scanned` is (the `fresh` invariant above). `take_head_line`
  adds the head-size limit and is proved equal to `head_line_of`. `take_data` takes a fixed run of body bytes.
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
- For an absolute-form target, RFC 9112 section 3.2.2 says a server must ignore `Host`
  and use the target's authority. `refused_host_or_origin` (`refusal_t`) requires both
  the `Host` field and the target's authority to name an allowed host, as the twin does.
  That is stricter: no request passes that the RFC's reading would refuse.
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

- The Inspector in the Rust dialect sends SSE keepalives as comments. Native
  events have no comment field. `same_event` sets the twin's comment to
  `None`. For a named event with a valid ID it requires the native ID
  after the data and the Inspector ID first. It compares every byte,
  including the retry line, line endings and the terminating blank line.
- `expects_continue` (`expects_100`) is the twin's rule, narrower than RFC 9110 section
  10.1.1 on lists: it compares the whole value of the first `Expect` field with
  `100-continue`, so `100-continue, foo` and a later `Expect` field are not read as
  expecting 100 Continue.
- `Input::feed` with a consumed prefix copies the unread bytes into a new buffer
  (`rest().to_vec()`) where the twin drains the prefix in place. The buffer that results
  is the same, and the copy is what `feed`'s contract is proved on, but each such feed
  allocates afresh, so a long stream of small feeds reallocates more than the twin.
- `parse_port` (`port`) refuses an empty port, so `host:` is not an allowed host. RFC 3986
  section 3.2.3 and RFC 9110 section 4.2.3 read an empty port as the default one. The twin
  refuses it too; it is the safer reading for the `Host` check.
- A finished body resets the parser's `version` to `Http11`, so the parser is back in its
  start state. The twin keeps the last request's version. The version is set from the
  next request line before anything reads it, so only `Parser`'s `Debug` output can tell
  them apart.
- `names_allowed_host` matches through a private `allows(hosts, host, port)`, which
  compares the port with a `match` where the twin compares `Option`s. The answers are
  the same.
- `Handler`, `Ticket` and `Stream` require `Drop`, because a native type is linear unless
  it can be dropped. The twin's dialect drops every type.
- `scan_line` resumes at `scanned`, clamped to the end of the slice. The twin starts at
  `scanned` and its loop stops at the end of the slice, so both give the same answer for
  every count. When the skipped prefix holds no LF, that answer is the RFC 9112 line.
- `Parser`'s derived `Debug` shows the buffer and cursor nested as
  `input: Input { buf, pos, scanned }`.
- `bearer`, `split_authority` and `refused_host_or_origin` work on bytes (`find_byte`,
  `trim_ows`, `path_start`) where the twin uses `str::find`, `str::trim` and
  `Head::authority`. The answers are the same: the bearer value is checked to be text
  first, so the only white space `trim` could remove is the space and tab that
  `trim_ows` removes, and every byte the authority checks accept is ASCII.
- `ascii_string` uses `to_owned` where the twin uses `to_string`. Both copy the same
  ASCII bytes.
- The head-size check compares the line with the room left
  (`len >= room || room - len < 2`), where the twin adds `len + 2` to the count with
  saturation. They differ only when `max_head_bytes` is `usize::MAX` and the count would
  overflow, which no input of a real size reaches. The comparison is what
  `specs.head_line_of` states.

## Open goals

- `specs/Message.antt` joins the leaf twins with the parser's own state machine (its
  `State`, the `body_rank` measure, `crlf_end`'s codes). The grammar of
  `specs/Abnf.antt` now pins down which inputs it accepts and what it reads from them,
  both ways. What it answers otherwise, `Ok None` (more bytes needed) or which
  `ParseError`, is stated only by that state machine. It is checked against RFC 9112
  sections 2.1 and 6.3 only by the differential tests. A grammar of prefixes and of
  error causes would close that, but RFC 9112 does not rank the causes of an error,
  so that grammar would have to copy the parser's own order.
- Functions with no functional contract, and why:
  - `forget_closed` reads each connection's `AtomicBool`, which other threads set, so
    which connections it keeps depends on them and an exact contract is out of reach.
    That it keeps some of them in order could be stated, but says little.
  - `Server::stopper` shares the stop flag through an `Arc` clone, and a contract cannot
    say that two `Arc`s point at one flag; only its wake address is stated.
  - `NoStream::next` (always `End`) and the default body of `Handler::too_large` (a
    `413` text answer): Rattle takes an impl method's `ensures` from its trait, so a
    contract here would bind every implementor of `EventStream` or `Handler`.
  - The `#[unconfined]` IO functions listed above.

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
  address itself with `push_decimal` and `push_hex`, whose contracts its own contract is
  proved from.
- Derived `Debug` on `TcpListener` and `AtomicBool` is not total, so `Server` and
  `Stopper` do not derive it.
- A constant that calls `Duration::from_secs` needs `const_eval = True` on the library
  rule.
- `str::trim` is stated as a relation (`Trims`), with no lemma that it is a function;
  `proofs/Trim.antt` proves that (`trims_unique`) for `asks_close`.
- Specs cannot import the generated contracts module, so they cannot name a derived
  `PartialEq`'s `eq`. `has_room` compares sources with a written-out `same_source`
  instead of `==`, comparing as the derive does: the same variant and equal arrays.
- A tactic does not unfold an `unfoldable` spec unless the proof names it on an
  `unfolding` line. `chunked_line`, `close_line`, `keep_alive_line`, and `date_prefix`
  stay `abbrev`, so a proof can name their bytes without unfolding them.
