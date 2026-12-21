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
`proved = False`, no `unproved`, no axioms.

**pkt-lines (`src/pktline.rt`, specs in `specs/Pkt.antt`).**

- `hex_digit` is `#[total]` and equals the spec `hex_value` (0-9, a-f, A-F), and a
  digit is below 16.
- `decode_head` is `#[total]` and equals the spec `head_of4`: the four digits read as
  one number, 0, 1 and 2 are flush, delimiter and response end, 3 is refused, more
  than 65520 is refused, and otherwise `HeadData(n - 4)`. A data length is at most
  65516.
- `split_pkt`, the same parsing over bytes in memory, is `#[total]` and equals the spec
  `split_of`. Fewer than four bytes, or a data line whose data is not all there, is
  `Short`. A refused head is its error. Otherwise the result is the head that
  `head_of` gives for the first four bytes, and the line's length: 4 for a marker,
  the data length plus 4 for data. A line also fits in `bytes`, and its data is at most
  65516 bytes. `proofs/Lib.antt` proves this with the lemma `head_of_elements`.
- `PktReader::next` and `expect` return data of at most 65516 bytes. They read the
  four length bytes, decode them with `decode_head`, and then read exactly the bytes
  those announce, so the buffer is bounded before a byte of data is read. A reader
  that claims more bytes than it was lent is an error, not an out-of-bounds slice.

**Side band (`src/sideband.rt`).**

- `band_of` is `#[total]` and equals the spec `band_of`: band 1, 2 and 3 by the first
  byte, an empty line and any other band refused.
- `Demux::step` is `#[total]`, with each case in both directions:
  - `Write` only for band 1 with a payload (at least 2 bytes), and then the pack count
    grows by exactly the payload's length and stays within the limit. Such a line
    within the limit always gives `Write`.
  - `Skip` only for progress or an empty band-1 line, and the count is unchanged.
    Progress below the line bound always gives `Skip`.
  - An empty band-1 line below the line bound, with the count within the limit,
    always gives `Skip`.
  - `OverLimit` exactly when a band-1 payload would pass the limit.
  - An empty line always gives `Unbanded`, and only it does.
  - `TooManyLines` only at the line bound. Below it, band 3 always gives
    `ServerError` and an unknown band `Unknown`, and only band 3 gives `ServerError`.
  - The limit never changes, and lines without pack data stay at most 1,000,000.
- `demux` (the steps over lines in memory) is `#[total]`. When it succeeds, its result
  is exactly the spec `pack_of lines`: each band-1 payload, in order, nothing else, and
  its length is at most the limit. Its errors are not in its contract: by its code
  they are `Demux::step`'s on the first line refused, which tests check. The proof is the loop invariant `out ++ pack_of rest ≡ pack_of lines`
  and two lemmas in `proofs/Lib.antt`.
- `fetch_response` and `Remote::fetch` return a pack length at most `limit`.
  `fetch_response` writes to its sink the same `&line[1..]` that `demux` appends, at
  the same `Write` steps.

**Bounds elsewhere.** `ls_refs_response_within` returns at most `max_refs` refs.
`status_code` gives 100 to 599. `parse_port` never gives 0. `find` returns a position
whose match fits. `is_oid` means 40 bytes, `is_prefix` 1 to 65504 bytes,
`is_listable_name` 1 to 4096 bytes. `base64`, `decimal`, `digit`, `has_forbidden`,
`is_token_byte` and the other small helpers are `#[total]`.

Memory safety and freedom from overflow of the whole crate, the tests included.

## Open goals

- That `PktReader` decodes the bytes of its stream as `split_of` says. `Read::read`
  has no contract that names the bytes it gives, so the stream's bytes cannot be
  named in an `ensures`. The reader calls `decode_head`, whose result is proved, and
  bounds the data by it. A test checks that the reader and `split_pkt` agree.
- Totality of the stream code. `PktReader`, `read_response`, `Body` and the protocol
  readers loop on `Interrupted`, so they end only if the stream does. They are proved
  safe and bounded, not total. `split_pkt` is the total statement of the same parsing,
  and a test checks that it agrees with the reader.
- That `fetch_response` writes exactly `pack_of` of the packfile lines to its sink. The
  sink is a generic `Write`, whose `write_all` has no contract that names the bytes
  written. The same steps are proved to give `pack_of` in `demux`, and tests compare
  the sink with `demux` and with the twin.
- Functional contracts for URLs, HTTP framing and requests. They are checked against
  the twin by the differential tests only.
- Totality of `parse_url`, `redirect_target`, `Remote` and `NetConnector`. They call
  `exo_tls`, a crate whose root is a `.rs` file, so they are `#[unconfined]`.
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

The library is about 2,200 lines (contracts and comments included), over the
thousand-line guide in `rattle/CONVENTIONS.md`. As the twin's notes say, the clean
split is to move the HTTP client and URLs (`http.rt`, `url.rt`) into a crate of their
own; `pktline.rt`, `sideband.rt` and `protocol.rt` would stay.

## Library gaps

- `Read::read` has no contract that bounds the count it returns
  (`library/std/src/io/read.rt`), so each read is checked against the room lent.
- `Write::write_all` has no contract that names the bytes written, which leaves the
  sink's content open above.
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
