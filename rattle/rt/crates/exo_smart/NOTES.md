# exo_smart_rt

Native Rattle rewrite of `//rust/crates/exo_smart` (issue #10): git's smart HTTP
protocol, version 2, as a client. The folder is `exo_smart` and the crate and Bazel
target are `exo_smart_rt`, so the differential tests can link the Rust-dialect twin
beside it. `//rt/crates/exo_smart` is an alias of `:exo_smart_rt`.

TLS, the trust store and the host check come from `//rust/crates/exo_tls` (and the
`exo_trust` it re-exports), the twin's own dependency.

Every source file is plain Rattle except the tests (`tests.rt`, `differential.rt`,
`vectors.rt`), which are in the Rust dialect as the twin's are. So every `+`, `-`,
index, slice and cast in the library is proved in range, not checked at run time.

## Proved

`bazel build //rt/crates/exo_smart:exo_smart_rt` proves the contracts. No
`proved = False`, no `unproved`, no axioms. Every function that reads no stream and
calls no Rust-dialect crate is `#[total]`; the stream readers and the `exo_tls` callers
are listed under open goals.

**pkt-lines (`src/pktline.rt`, specs in `specs/Pkt.antt` and `specs/Build.antt`).**

- `hex_digit` is `#[total]` and equals the spec `hex_value` (0-9, a-f, A-F), and a
  digit is below 16.
- `decode_head` is `#[total]` and equals the spec `head_of4`: the four digits read as
  one number, 0, 1 and 2 are flush, delimiter and response end, 3 is refused, more
  than 65520 is refused, and otherwise `HeadData(n - 4)`. A data length is at most
  65516.
- `split_pkt`, the same parsing over bytes in memory, is `#[total]` and equals the spec
  `split_of`. Fewer than four bytes, or a data line whose data is not all there, is
  `Short`. A refused head is its error. Otherwise the result is the head that
  `head_of` gives for the first four bytes, and the line's length.
- **Byte framing of `PktReader`.** `next` and `expect` keep the four length bytes of the
  line they return in the reader (`head`, four bytes, no copy of the data), and
  `framed` states `specs.Framed head line`: `split_of` reads the line's own bytes (the
  length bytes, then for data the data) back as exactly that line, with the head
  `head_for line` and the length `used_of line`, and those bytes are all of it. So a
  data line's length bytes announce exactly its data, and a marker's are 0000, 0001 or
  0002. Data is at most 65516 bytes, bounded before a byte of it is read.
- `pkt` equals the spec `pkt_of` (four lowercase hex digits of the length plus four,
  then the bytes) and `pkt_line` equals `pkt_line_of` (`pkt_of (text ++ "\n")`).
- `text` is `#[total]`: an accepted line is `without_nl data` (one trailing newline
  dropped) and does not start with `ERR `.

**Requests (`src/protocol.rt`, `src/http.rt`; `specs/Build.antt`, `specs/Http.antt`).**

- `command`, `ls_refs_request` and `fetch_request` are `#[total]` and return exactly
  `command_of`, `ls_refs_of` and `fetch_of`: every pkt-line of the request, in order,
  for any prefixes, wants and haves and either capability.
- `base64` is `#[total]` and equals `base64_of`, RFC 4648 with padding, three bytes at a
  time.
- `request_bytes` is `#[total]` and equals `request_of`: the request line, `Host` (the
  spec `host_header_of`), `User-Agent`, `Accept`, `Git-Protocol: version=2`,
  `Connection: close`, `Authorization: Basic base64_of (user ++ ":" ++ password)` only
  when the URL has a user, `Content-Type` and `Content-Length` (`of_natural`, core's
  decimal spec) only with a body, the blank line and the body.
- `write_request` is `#[total]` and `sent`: when it returns `Ok`, the stream went
  through one successful `write_all` of exactly `request_of ...` and then one
  successful `flush`. This is stated with the stream's own `Write` members, so it says
  as much as they do: for a `Vec<u8>` (`write_all_gives` is `AppendsAll`) the stream
  ends with exactly those bytes appended; for a generic stream whose members are the
  default `⊤` it names no bytes (see Library gaps).

**URLs (`src/url.rt`, `src/lib.rt`; `specs/Url.antt`).**

- `parse_url_parts` is `#[total]` and is all of `parse_url` but `exo_trust`'s host
  check. An accepted URL is `https` only when the text starts with `https://` and
  `http` only when it starts with `http://`, ASCII case aside (`SchemeOf`); its host is
  not empty and is in lower case (`lowercase host ≡ host`); its port is not 0; its path
  is `/` and at least one more byte whose last character is not `/` (`RepoPath`).
  `parse_url` carries the same four clauses.
- `percent_decode` is `#[total]` and equals the spec `percent_decoded` (`%XX` in either
  case of hex digit, other bytes as they are) when it succeeds; it refuses only when
  `percent_decoded` is None (a cut or non-hex escape) or its bytes are not UTF-8.
- `display` equals `display_of secure (is_some user) host port path`, which does not
  read the user's name or the password, so no message built from it can show them.
  `host_header` equals `host_header_of` and `host_text` equals `host_text_of` (an
  address with a colon in brackets). `push_decimal` writes `of_natural`.
- `carry_credentials` (the credential rules of a redirect) is `#[total]`: the URL it
  returns is the target's scheme, host, port and path; it never goes from https to
  http; and on a host other than the first it has neither user nor password.
  `redirect_target` carries `never_down` and `same_host`. `redirect_base` gives a base
  that, with `/info/refs?service=git-upload-pack` after it, is the resolved Location.

**Side band (`src/sideband.rt`).**

- `band_of` is `#[total]` and equals the spec `band_of`.
- `Demux::step` is `#[total]`, with each case in both directions (`Write` only for a
  band-1 payload, counted exactly and within the limit; `Skip`, `OverLimit`,
  `Unbanded`, `TooManyLines`, `ServerError` and `Unknown` exactly where gitprotocol-v2
  puts them).
- `demux` (the steps over lines in memory) is `#[total]`; when it succeeds its result
  is exactly `pack_of lines`, at most the limit long.

**The sink of `fetch_response` (`specs/Sink.antt`).** `fetch_response` streams as the
twin does, a `write_all` per band-1 line. When it returns `Ok(n)`, `sink` states
`Wrote W-Write.write_all_gives sink.old chunks sink.new` and
`length (concat_all chunks) ≡ n`: the sink went from its first value to its last
through one successful `write_all` per chunk, in order, and the count returned is the
length of those chunks together. `n ≤ limit` too. `Remote::fetch` keeps `n ≤ limit`.
Like `sent`, this is only as strong as the stream's own `write_all_gives`. For a
`Vec<u8>` sink the lemma `wrote_appends` (`proofs/Lib.antt`) turns it into
`sink.new ≡ sink.old ++ concat_all chunks`, so the sink grew by exactly `n` bytes. For
a generic sink whose `write_all_gives` is the default `⊤`, `Wrote` can be built
without any write, and the clause names neither the bytes nor what `n` counts.

**Pure parts of the stream readers, total.** `parse_head` (status 100 to 599, at most
128 headers, framing), `header_line`, `chunk_size`, `ref_line` (a listed name is 1 to
4096 bytes), `capability`, `status_code`, `decimal`, `find`, `is_oid`, `is_prefix`,
`is_listable_name`, `has_word`, `is_media_type`, `resolve_location`,
`remove_dot_segments`, `status_error`, `step_error`, `redact` and the other small
helpers.

Memory safety and freedom from overflow of the whole crate, the tests included.

**Planted bugs.** Each of these, made one at a time in a scratch copy, fails the proof:
the sink written with the band byte (`&data[..]`), `Connection: keep` in the request
head, a password pushed into `display`, a length byte of the kept head overwritten,
`h * 15 + l` in `percent_decode`, `no-progres` in the fetch request, and a password
left on a URL redirected to another host.

## Open goals

- Totality of the stream code: `PktReader::fill`, `next` and `expect`,
  `read_response`, `Body`'s reads, `capabilities`, `ls_refs_response(_within)` and
  `fetch_response`. They loop on `Interrupted` (as the twin does), so they end only if
  the stream does. They are proved safe and bounded, and their parsing is in the total
  functions above.
- That `PktReader` reads its stream's bytes. A generic `Read` has the default
  `read_gives` (`λ _ _ _ _ _. ⊤`), so no contract can name the bytes it gave; the
  framing above is about the bytes the reader kept. A test checks that the reader and
  `split_pkt` agree.
- The bytes of `sent` and `sink` for a generic `Write` whose `write_all_gives` is the
  default `⊤` (see Library gaps). They are proved for streams that define it, such as
  `Vec<u8>` (`wrote_appends`).
- That the chunks `fetch_response` writes are `pack_of` of the packfile lines. The
  lines come from the stream, which no clause can name (see above); `demux` proves the
  same steps give `pack_of`, and tests compare the sink with `demux` and the twin.
- `redact`, `resolve_location` and `remove_dot_segments` are total with no functional
  contract (`resolve_location` only keeps a non-empty Location non-empty); the
  differential tests cover them (57 URLs, 4 origins × 28 locations × 5 codes).
- Totality of `parse_url`, `redirect_target`, `Remote` and `NetConnector`. They call
  `exo_tls`, a crate whose root is a `.rs` file, so they are `#[unconfined]`;
  `parse_url` only for `exo_trust::parse_host`. The `exo_tls` dependency is left as it
  is while the tls follow-up is in flight.
- `FetchError`'s `Debug` and `Display` are written out and `#[unconfined]`, because
  `TlsError`'s formatting is in the Rust-dialect `exo_tls`.

## Differences from the twin

None on any input the differential tests found. By design:

- A pack longer than `u64::MAX` bytes with `limit` equal to `u64::MAX` is refused here
  (`checked_add`). The twin saturates and goes on. No pack reaches that size.
- `ls-refs` byte counting saturates where the twin's `+=` would overflow (and panic in
  the dialect). With `max_bytes` below `usize::MAX`, as both crates' public functions
  use it, both refuse as soon as the count passes `max_bytes`.
- `pkt` keeps the low four hex digits of a length past 65535, where the twin writes
  five. No caller makes such a line: prefixes are checked by `is_prefix` and ids by
  `is_oid` first.
- A `Read` that claims more bytes than it was lent is an error here, where the twin
  panics on the slice.
- `parse_url` checks the host with `exo_trust::parse_host` after lowering it, where the
  twin checks it as written. `parse_host` ignores ASCII case (DNS names, IPv4 digits,
  IPv6 hex digits), so both accept the same hosts.
- The trailing `/`s of the path are cut from the text after the first `/`
  (`trim_end_matches`), where the twin pops them from `/` and that text; the paths are
  the same, and both refuse a URL whose path is only `/`s.

## Tests

`bazel test //rt/crates/exo_smart:exo_smart_rt_test`. The twin's 19 unit tests, ported
unchanged apart from `#[unconfined]` (the recorded session replayed in whole, 7- and
1-byte reads, every refusal, the bounds at their edges, and `NetConnector` against
loopback servers), plus:

- `pkt_heads_decode_as_the_spec_says`, `split_pkt_agrees_with_the_reader` and
  `demux_gives_the_band_1_payloads_as_fetch_response_writes_them`, for the contracts'
  functions;
- eight differential tests against `//rust/crates/exo_smart`. Both clients get the same
  responses through replayed connections. The results (by `Debug`), the pack bytes and
  every request byte written must be equal. Each fixed case runs in whole reads and in
  reads of 7 and 1 bytes. The corpus covers URLs (57 texts), `redact`, `is_oid`, the
  recorded session at four limits and cut at about 150 places, advertisements,
  ls-refs and fetch bodies (every refusal, at six limits), HTTP framing (lengths,
  chunks, trailers, heads and header counts at their limits), redirects (4 origins ×
  28 locations × 5 codes), requests with and without object-format, unborn, prefixes,
  wants and haves, 3,000 seeded random pkt-line streams, each read as a fetch, an
  ls-refs and an advertisement (every tenth also in 7- and 1-byte reads), the
  capability-line and no-pack-line bounds and the longest pkt-line at their edges,
  and both clients over loopback TCP through their own `NetConnector`, which must
  give the same refs, pack and requests.

## Size

The library is about 2,560 lines (contracts and comments included), with 420 lines of
specs and 490 of proofs, over the thousand-line guide in `rattle/CONVENTIONS.md`. As the twin's notes say, the clean
split is to move the HTTP client and URLs (`http.rt`, `url.rt`) into a crate of their
own; `pktline.rt`, `sideband.rt` and `protocol.rt` would stay.

## Library gaps

- A generic `Read`'s `read_gives` and `Write`'s `write_all_gives` default to `⊤`, so a
  contract over a generic stream can only state calls (as `sink` and `sent` do), not
  bytes. `std::io::Cursor` and `Vec<u8>` give them; a caller with such a stream gets
  bytes from `sent` and `sink` directly.
- `Read::read` has no contract that bounds the count it returns, so each read is
  checked against the room lent.
- `SystemTime::now` is `#[unconfined]` (`library/std/src/time/system.rt`), so the
  `Read` and `Write` impls of the timed TCP stream are `#[unconfined]`.
- The generic readers' invariants must take `string-String-read-Hidden`
  (`Rattle.std.contracts`), because they format strings.

## Public API

As the twin's, plus the proved core: `pub mod pktline` (`decode_head`, `split_pkt`,
`hex_digit`, `PktReader`, `pkt`, `pkt_line`, `text`) and `pub mod sideband` (`band_of`,
`Demux`, `demux`), and the protocol functions `capabilities`, `ls_refs_request`,
`ls_refs_response`, `ls_refs_response_within`, `fetch_request`, `fetch_response`,
`is_prefix`, `MAX_PREFIX` and `base64`.

```
pub fn parse_url(text: &str) -> Result<Url, FetchError>;
pub fn redact(url: &str) -> String;
pub fn is_oid(s: &str) -> bool;
pub trait Connector { type Stream: Read + Write + Drop; fn connect(..) }
pub struct NetConnector { store, timeout, limit }
pub struct Remote<C>;  // open(connector, url), url(), capabilities(), ls_refs, fetch
pub enum FetchError { Url, Unsupported, Io, Tls, Http { status, message }, Protocol, Remote, TooLarge }
```
