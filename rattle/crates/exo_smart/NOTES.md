# exo_smart_rt

Native Rattle rewrite of `//crates/exo_smart` (issue #10): git's smart HTTP
protocol, version 2, as a client. The folder is `exo_smart` and the crate and Bazel
target are `exo_smart_rt`, so the differential tests can link the Rust-dialect twin
beside it. `//rattle/crates/exo_smart` is an alias of `:exo_smart_rt`.

TLS, the trust store and the host check come from the native `//rattle/crates/exo_tls`
(`exo_tls_rt`, with `exo_trust_rt` re-exported as `exo_tls_rt::exo_trust`). The twin
keeps the Rust-dialect `//crates/exo_tls`, which the differential tests link to
build the twin's `NetConnector`.

Every source file is plain Rattle except the tests (`tests.rt`, `differential.rt`,
`vectors.rt`), which are in the Rust dialect as the twin's are. So every `+`, `-`,
index, slice and cast in the library is proved in range, not checked at run time.

## Proved

`bazel build //rattle/crates/exo_smart:exo_smart_rt` proves the contracts. No
`proved = False`, no `unproved`, no axioms. Every function is `#[total]` but the ones
that use the network, the clock or `TlsError`'s formatting (listed under open goals),
the stream readers included.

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
- **What `PktReader` read.** `next` and `expect` state where a line's bytes came from
  (`read`, `specs.ReadsGave`, which is std's `Received`): the stream went from its
  value before the call to its value after through reads that each gave bytes or were
  interrupted (error 4), and the bytes they gave, in order, are exactly the line's own
  bytes, `frame_of head line` (the length bytes, then any data). At a clean end
  (`Ok(None)`, `ended`, `specs.ReadsEnded`) the reads gave nothing and the last one, with
  room, returned 0. `fill` states the same of the buffer it fills. This is the relation
  std's own `read_exact` and `read_to_end` state, so std's lemmas apply: for a stream
  whose `read_gives` names its bytes (an `IsSource`, such as a `&[u8]`), `received`
  turns it into `stream before ≡ frame_of head line ++ stream after`; for a `&[u8]` the
  lemmas `slice_gave` and `slice_ended` (in `specs/Reads.antt`, so other crates can use
  them) state it, and that the slice is empty at a clean end. For a generic stream's
  default `read_gives` (`⊤`), or `Body`'s count bound, the clauses hold of any states
  and bytes and say nothing. A small `interrupted` helper (`match` on the kind) states
  that a retried error is number 4.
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

**What `ls-refs` returns and sends (`src/protocol.rt`, `src/lib.rt`; `specs/Refs.antt`,
`specs/Listing.antt`, `specs/Unique.antt`, `specs/Http.antt`).**

- `is_oid` equals the spec `oid_text` (40 lower-case hex digits), and
  `is_listable_name` equals `listable` (1 to 4096 bytes, none below a space, no DEL).
- `ref_line`'s `shaped`: an accepted line's ref is `ref_shaped`: its name is
  `listable`, its id (none for `unborn`) and its peeled id are `oid_text`, and its
  symref target is `listable`.
- `ref_line`'s `exact`: on `Ok r`, `specs.ref_line_of line ≡ Some r` (`specs/Refs.antt`).
  The line is cut at every space, as `str::split(' ')` cuts it (`specs.words`: n spaces
  give n + 1 words, empty ones included). The first word is the id (`unborn` gives
  none, else it must be `oid_text`), the second is the name (an empty one when there is
  no second word; it must be `listable`), and each later word in turn is applied to the
  ref: `symref-target:<t>` sets the symref target (`t` listable, its bytes counted),
  `peeled:<p>` sets the peeled id (`p` an object id), a later one of each replaces an
  earlier, and any other word is skipped (`specs.with_attrs`). The count is the
  name's bytes plus each target's. It never saturates: it stays at most the line's
  length (loop invariant), so `saturating_add` adds exactly and the spec uses `+`.
  `ref_line` scans bytes for this (`word_end`, `starts_with`, `piece`, each with a
  contract); the proof is in `proofs/Words.antt`. The clause runs one way: a refused
  line is not proved to be one the spec refuses (the only extra refusal, a word that
  is not UTF-8, cannot happen, since the line is a `str` cut at spaces).
- `ls_refs_response_within`'s `shaped`: every ref returned is `ref_shaped`
  (`all_shaped`), and there are at most `max_refs` of them. `ls_refs_response` carries
  both, with `MAX_REFS` (1,000,000) as the bound (`bounded`).
- **Which refs (`lists`).** `ls_refs_response(_within)`: on `Ok refs`, the stream's reads
  (`ReadsGave`, from the body as passed in) gave `bytes`, and `specs.ListsRefs bytes
  refs` (`specs/Listing.antt`): `bytes` are data lines, each as it was read (`Framed`
  length bytes, then the data), then a flush and nothing else, and `refs` are, in order,
  one per data line, the ref `ref_line_of` reads from the line without its newline
  (`RefLines`). `Remote::ls_refs` carries `(bytes : List ℕ) × ListsRefs bytes refs`:
  whatever its stream, the refs are exactly what some whole response lists. Like
  `sent`, that response is not tied to the connection (the bytes are existential), so
  for a caller of `ls_refs` it says only that each ref is what `ref_line_of` reads from
  some line, which is a little more than `shaped` (no space in a name, for one). For a
  `&[u8]` body, `slice_gave` makes `bytes` the body's own first bytes. The clause runs
  one way, as `exact` does: the spec has neither the limits (`max_refs`, `max_bytes`)
  nor UTF-8 validity, so some responses it accepts are refused (as are read errors);
  an `ERR` line, a delimiter and an empty data line it refuses as the code does.
- **`ListsRefs` pins the refs** (`specs/Unique.antt`): bytes list at most one list of
  refs (`lists-unique`: `ListsRefs bytes r1 → ListsRefs bytes r2 → r1 ≡ r2`), and two
  responses at the start of the same bytes list the same refs (`lists-prefix-unique`:
  `ListsRefs b1 r1 → ListsRefs b2 r2 → b1 ++ t1 ≡ b2 ++ t2 → r1 ≡ r2`). A pkt-line's
  four length bytes give its head (`framed-head`), so two `Framed` lines at the start of
  the same bytes are one line with the same bytes after it (`frame-unique`); a flush is
  not a data line, so ref lines before a leading flush are none
  (`no-lines-before-flush`, private); and since `ref_line_of` is a function, equal lines
  name equal refs. `RefLines` is built from the back, so `lines-front` first reads it
  from the front. For a `&[u8]` body, `slice-lists-unique` puts this together with
  `slice_gave`: the refs `lists` gives are those of any whole response the spec accepts
  at the start of the body, so they depend only on the body. For a generic `R` or
  `Remote::ls_refs` the bytes are existential, so this adds nothing for callers until
  the stream names its bytes. The `pub` lemmas (`framed-head`, `frame-unique`,
  `lines-front`, `lists-prefix-unique`, `lists-unique`, `slice-lists-unique`) are in
  `specs/` so dependents can use them.
- `Remote::post`'s `sent`: on `Ok`, `specs.Posted`: some states of the connector's
  stream type are related, by its own `write_all_gives` and `flush_gives`, through one
  successful `write_all` of exactly `request_of` with the method `POST`, the target
  `<repo path>/git-upload-pack`, the accepted type `application/x-git-upload-pack-result`,
  the URL's credentials and the body with its type
  `application/x-git-upload-pack-request`, then one successful `flush`.
- `Remote::ls_refs` carries `bounded`, `shaped`, `lists` (above) and `sent`, the last
  with the body `ls_refs_of` the advertised `object-format` and `unborn` and the
  prefixes.
- What `sent` is worth. Unlike `write_request`'s `sent`, whose states are the caller's
  stream before and after, `Posted`'s states are existential: `post` makes the stream
  with `connect` and `ls_refs` drops it, so no state a caller sees is tied to the
  write. So for any stream type on which any bytes can be written, and then flushed,
  from some state (the default `⊤`, `AppendsAll`, a stream that logs what is written:
  every realistic stream), `Posted` holds for any body, and a caller cannot derive
  from it which bytes went to the server. It is a check on this code only: the proof
  holds for every `write_all_gives`, so code that sent another request instead of this
  one (without the prefixes, to another path) fails it (planted bugs below). It does
  not rule out other writes on the same stream before or after the request, nor the
  request going to one connection while the refs are read from another. Tying it to
  the connection needs a record of what was written in state the caller holds after
  the call (a log inside the stream's own state would still sit under the
  existential), which ghost state here cannot accumulate (see Open goals).
- `specs.all_shaped-at` (`specs/Refs.antt`) turns `all_shaped refs` into `ref_shaped`
  of each ref at an index, for callers.
- `ref_shaped` is looser than the parse, for example: `listable` allows a space, though
  a name or target cut out at spaces holds none; an absent id comes only from a line
  whose id is `unborn`; and the names and targets together are at most
  `MAX_REFS_BYTES`. `ref_line`'s `exact` states the first two for one line, and
  `lists` for every ref returned; the bound on the bytes is not stated.
- `Body`'s `Read` sets `read_gives` to `reads_at_most` (std's `AtMost`): each `read` of
  a response body gives at most as many bytes as it was lent, whatever its inner
  stream claims (an inner count above the room is an error, as before). This is the
  first `Read` in the crate with a defined `read_gives`; it bounds counts and does not
  name the bytes.

**URLs (`src/url.rt`, `src/lib.rt`; `specs/Url.antt`, `specs/Dots.antt`,
`specs/Location.antt`).**

- `parse_url` is `#[total]`: `parse_url_parts`, then `exo_trust_rt`'s total
  `parse_host` on the host. `parse_url_parts` is `#[total]` and is all of `parse_url`
  but that host check. An accepted URL is `https` only when the text starts with `https://` and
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
- `redact` equals `redacted_of`: with no `@` after the scheme, the URL as it is; with
  a scheme, the scheme, `://***` and the rest from the last `@` on, so nothing between
  `://` and the last `@` (a user, a token, a password, with or without `/`) is in the
  result; without a scheme (`user@host:path`), the user before any `:`, `:***` for the
  password, and the rest from the last `@`. The positions are the specs `scheme_at`
  (first `://`), `last_of` and `first_of`, which the byte scans `scheme_end`,
  `last_byte` and `first_byte` equal.
- `remove_dot_segments` equals `remove_dots`, RFC 3986 section 5.2.4 (`specs/Dots.antt`):
  for a path that starts with `/` only steps B, C and E apply, and the spec reads the
  path a byte at a time, each `/` or the end closing a segment (`/.` dropped, `/..`
  dropping the output's last segment and its `/`, any other moved), `/.` and `/..` at
  the end leaving a `/`. Text before the first `/` is dropped, and a path with no `/`
  is `/`, as in the twin.
- `resolve_location` equals `resolved_of`: an absolute URL (`is_absolute`: a `://`
  before any other `/`) as it is; a network path (`//...`) after `https:` or `http:`;
  otherwise the scheme, `//`, `host_header_of`, the path before the first `?` (as it is
  if it starts with `/`, else after `<repo>/info/`) through `remove_dots`, and the
  query from its `?` on.
- `carry_credentials` (the credential rules of a redirect) is `#[total]`: the URL it
  returns is the target's scheme, host, port and path; it never goes from https to
  http; and on a host other than the first it has neither user nor password.
  `redirect_target` is `#[total]` and carries `never_down` and `same_host`.
  `redirect_base` gives a base that, with `/info/refs?service=git-upload-pack` after
  it, is the resolved Location.

**Side band (`src/sideband.rt`).**

- `band_of` is `#[total]` and equals the spec `band_of`.
- `Demux::step` is `#[total]`, with each case in both directions (`Write` only for a
  band-1 payload, counted exactly and within the limit; `Skip`, `OverLimit`,
  `Unbanded`, `TooManyLines`, `ServerError` and `Unknown` exactly where gitprotocol-v2
  puts them). Each step that succeeds counts one more line without pack data or
  writes more of the pack (`moves`), and never takes the line count past its bound
  (`stays_low`), which is the measure of `fetch_response`'s pack loop.
- `demux` (the steps over lines in memory) is `#[total]`; when it succeeds its result
  is exactly `pack_of lines`, at most the limit long.

**The sink of `fetch_response` (`specs/Sink.antt`).** `fetch_response` streams, a
`write_all` per band-1 line with a payload (the twin also writes empty ones; see the
differences). When it returns `Ok(n)`, `sink` states
`Wrote W-Write.write_all_gives sink.old chunks sink.new` and
`length (concat_all chunks) ≡ n`: the sink went from its first value to its last
through one successful `write_all` per chunk, in order, and the count returned is the
length of those chunks together. `n ≤ limit` too. `Remote::fetch` keeps `n ≤ limit`.
Like `sent`, this is only as strong as the stream's own `write_all_gives`. For a
`Vec<u8>` sink the lemma `wrote_appends` (`proofs/Lib.antt`) turns it into
`sink.new ≡ sink.old ++ concat_all chunks`, so the sink grew by exactly `n` bytes. For
a generic sink whose `write_all_gives` is the default `⊤`, `Wrote` can be built
without any write, and the clause names neither the bytes nor what `n` counts.

**The stream readers are total.** `PktReader::fill`, `next` and `expect`,
`read_response`, `Body`'s `raw`, `raw_byte`, `line`, `next_chunk` and `read`,
`capabilities`, `ls_refs_response(_within)` and `fetch_response` are `#[total]`. Each
loop has a measure: a read either adds to a bounded buffer (the line, the head, the
pack), ends the call, or is one of at most `MAX_INTERRUPTS` (2^20) interrupted reads in
that retry loop (one `fill`, one first byte, one head, one byte of a chunk line); the
line loops are bounded by `MAX_CAPABILITIES`, `max_refs`, `MAX_OTHER_LINES`,
`MAX_TRAILERS` and the pack limit. As for any generic function,
this holds as long as the stream's own `read` returns (THREAT_MODEL_DETAILS: a generic
`#[total]` holds only if its bounds' methods do).

**Pure parts of the stream readers, total.** `parse_head` (status 100 to 599, at most
128 headers, framing), `header_line`, `chunk_size`, `ref_line` (a listed name is 1 to
4096 bytes), `capability`, `status_code`, `decimal`, `find`, `is_oid`, `is_prefix`,
`is_listable_name`, `has_word`, `is_media_type`, `status_error`, `step_error` and the
other small helpers.

Memory safety and freedom from overflow of the whole crate, the tests included.

**Planted bugs.** Each of these, made one at a time in a scratch copy, fails the proof:
the sink written with the band byte (`&data[..]`), `Connection: keep` in the request
head, a password pushed into `display`, a length byte of the kept head overwritten,
`h * 15 + l` in `percent_decode`, `no-progres` in the fetch request, a password left on
a URL redirected to another host; and, for this round, `/.` moved instead of dropped,
`drop_segment` keeping the `/`, `/..` at the end leaving no `/`, `/info` for `/info/`,
`redact` writing the userinfo after `://`, or the whole userinfo without a scheme, or
cutting at the first `@`, `is_absolute` not stopping at the first `/`, and `fill` not
counting its interrupted reads (no measure); and, for the `ls-refs` contracts, a
peeled id kept with its `peeled:` prefix, `ls_refs` sending the request without its
prefixes, `post` sending to `/info/refs?service=git-upload-pack`, `g` taken as a hex
digit in `is_oid`, a finished chunked body claiming 2 bytes, and `ls_refs_response`
allowing `MAX_REFS + 1` refs; for `ref_line`'s `exact`, `word_end` stopping at a
tab instead of a space, a symref target cut 7 bytes in (`PEELED.len()`), each attribute
read from one byte later (`pos + 2`), a target counted one byte long, and `unborm` as
the unborn id word; and, for `read`, the first byte read into two bytes of the head,
`fill` reading into the start of its buffer every time, `interrupted` true for every
kind, and a spec end read that returned 1; and, for `lists`, `ls_refs_response_within`
ending at a response-end marker instead of a flush, and, in the spec, a ref read from
the line with its newline, the refs in reverse order, or a response ending in an
empty data line instead of a flush.

## Open goals

- What a generic stream gave `PktReader`. `read` is proved for any `Read`, but a
  generic `Read` has the default `read_gives` (`λ _ _ _ _ _. ⊤`), and for it `ReadsGave`
  holds of any states and bytes, so the clause says nothing (nor for `Body`, whose
  `read_gives` only bounds counts). A `&[u8]` gets the bytes (`slice_gave`); another
  stream that defines `read_gives` (a `Cursor`) needs its own std `IsSource` first. A
  test checks that the reader and `split_pkt` agree.
- The bytes of `sent` and `sink` for a generic `Write` whose `write_all_gives` is the
  default `⊤` (see Library gaps). They are proved for streams that define it, such as
  `Vec<u8>` (`wrote_appends`).
- That the chunks `fetch_response` writes are `pack_of` of the packfile lines. The
  lines come from the stream, which no clause can name (see above); `demux` proves the
  same steps give `pack_of`, and tests compare the sink with `demux` and the twin.
- `#[unconfined]`, now only for the network, the clock and formatting:
  - `NetConnector::connect`, `NetStream`'s and `Timed`'s `Read` and `Write`,
    `Deadline::left`: sockets, `SystemTime::now`, and `exo_tls_rt`'s
    `TlsStream::connect` and its `Read`/`Write`, which are `#[unconfined]` there (they
    read `/dev/urandom` and the clock).
  - `Connector::connect` is declared `#[unconfined]` so that `NetConnector` can
    implement it, and so `Remote::open`, `ls_refs`, `fetch`, `post` and `get`, which
    call it, are too. `Remote::url` and `capabilities` are total.
  - `FetchError`'s `Debug` and `Display`, because `exo_tls_rt` formats a `TlsError`
    in unconfined code.
- `redact`, `remove_dot_segments` and `resolve_location` now have functional
  contracts. What `redact` hides follows from `redacted_of`, not from a separate
  clause: with a scheme, nothing between `://` and the last `@`; without one, the
  password after the login's `:` (the login itself, an ssh user, stays).
- That `ls_refs` sent its request on the connection it read the refs from. `sent` is
  about the stream type (above); a statement about this connection needs the stream's
  state, or a log of what was written, to outlive the call.
- `capabilities` says only what its clauses say: once set, the `ls-refs` and `fetch`
  flags stay set (`fetch_kept`, `ls_refs_kept`).
- That a response `ls_refs_response` refuses is one the spec refuses (`lists` runs one
  way). This needs the spec to gain the limits and UTF-8 validity first. The whole parse
  is also covered by the differential tests.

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
- An empty band-1 payload (a packfile line of just `\x01`) is a `Skip` here, so the
  sink sees no `write_all` of zero bytes, where the twin calls `write_all(&[])`. The
  sink's bytes and the count are the same.
- A read that fails with `ErrorKind::Interrupted` is retried at most `MAX_INTERRUPTS`
  (2^20) times in one retry loop (one `fill`, one first byte, one response head, one
  byte of a chunk line); the next is returned as `FetchError::Io` (or the `io::Error`). The twin
  retries for ever. The bound is what makes the readers total.
- `ref_line` cuts the line at spaces by scanning its bytes, and matches
  `symref-target:` and `peeled:` as byte prefixes, where the twin uses `split(' ')` and
  `strip_prefix`. It also has a refusal the twin lacks ("a pkt-line is not UTF-8", when
  a word cut out is not UTF-8), which cannot happen: the line is a `str` and is cut
  only at spaces. `generated_ls_refs_lines_agree_with_the_twin` compares the two on
  3,000 generated responses.
- `remove_dot_segments`, `resolve_location` and `redact` scan bytes (`/`, `?`, `://`,
  the last `@`, the first `:`) where the twin uses `split`, `find`, `split_once` and
  `rsplit_once`. A seeded test (20,000 generated texts of `/`, `.`, `..`, `:`, `//`,
  `://`, `@`, `?`, `é` and letters) finds them equal to the twin's `redact` and to
  copies of its private `remove_dot_segments` and `resolve_location`.
- `parse_url` checks the host with `exo_trust::parse_host` after lowering it, where the
  twin checks it as written. `parse_host` ignores ASCII case (DNS names, IPv4 digits,
  IPv6 hex digits), so both accept the same hosts.
- The trailing `/`s of the path are cut from the text after the first `/`
  (`trim_end_matches`), where the twin pops them from `/` and that text; the paths are
  the same, and both refuse a URL whose path is only `/`s.

## Tests

`bazel test //rattle/crates/exo_smart:exo_smart_rt_test`. The twin's 19 unit tests, ported
unchanged apart from `#[unconfined]` (the recorded session replayed in whole, 7- and
1-byte reads, every refusal, the bounds at their edges, and `NetConnector` against
loopback servers), plus:

- `interrupted_reads_are_retried_up_to_a_bound`: a stream interrupted before every
  read gives the same lines and body, and one that is always interrupted ends with
  `Interrupted` (pkt-lines and an HTTP response);
- `locations_and_redaction_agree_on_generated_text` (above);
- `a_line_takes_its_own_bytes_and_only_interruptions_are_retried`, for `read` and
  `ended` on a slice stream (each line leaves exactly the bytes after its own, the end
  none) and for `interrupted` (an interruption on the first byte or in the head is
  retried, a `ConnectionReset` there is returned at once);
- `pkt_heads_decode_as_the_spec_says`, `split_pkt_agrees_with_the_reader` and
  `demux_gives_the_band_1_payloads_as_fetch_response_writes_them`, for the contracts'
  functions;
- nine differential tests against `//crates/exo_smart`. Both clients get the same
  responses through replayed connections. The results (by `Debug`), the pack bytes and
  every request byte written must be equal. Each fixed case runs in whole reads and in
  reads of 7 and 1 bytes. The corpus covers URLs (57 texts), `redact`, `is_oid`, the
  recorded session at four limits and cut at about 150 places, advertisements, ls-refs
  and fetch bodies (every refusal, at six limits), HTTP framing (lengths, chunks,
  trailers, heads and header counts at their limits), redirects (4 origins × 28
  locations × 5 codes), requests with and without object-format, unborn, prefixes, wants
  and haves, 3,000 seeded random pkt-line streams, each read as a fetch, an ls-refs and
  an advertisement (every tenth also in 7- and 1-byte reads), the capability-line and
  no-pack-line bounds and the longest pkt-line at their edges, 3,000 generated `ls-refs`
  responses of one to three lines (ids, upper-case and short ids, `unborn` as the id or
  the name, names with `é` or a control byte or 4,097 bytes, good and bad
  `symref-target:` and `peeled:` words (upper-case, 41-digit and non-ASCII peeled ids
  and a non-ASCII target among them), tabs inside a name and after an id, near misses,
  empty words from doubled spaces, a trailing space, newline or both; every tenth also
  in 7- and 1-byte reads; the test checks that more than 300 and fewer than 2,700 are
  taken), and both clients over loopback TCP through their own `NetConnector`, which
  must give the same refs, pack and requests.

## Size

The library is about 2,940 lines (contracts and comments included), with 834 lines of
specs and 1,296 of proofs, over the thousand-line guide in `rattle/CONVENTIONS.md`. The
tests are 2,493 lines (`tests.rt`, `differential.rt`, `vectors.rt`). As the twin's notes say, the clean
split is to move the HTTP client and URLs (`http.rt`, `url.rt`) into a crate of their
own; `pktline.rt`, `sideband.rt` and `protocol.rt` would stay.

## Library gaps

- A generic `Read`'s `read_gives` and `Write`'s `write_all_gives` default to `⊤`, so a
  contract over a generic stream can only state calls (as `sink` and `sent` do), not
  bytes. `std::io::Cursor` and `Vec<u8>` give them; a caller with such a stream gets
  bytes from `sent` and `sink` directly.
- `Read::read` has no contract that bounds the count it returns, so each read whose
  count is used (`fill`, `read_response`, `Body::raw`) is checked against the room
  lent. The first-byte read of `PktReader::next` only asks for a count above 0, as the
  twin does; the byte is in `head[0]` whatever the count. `Body`'s own `read` now
  states the bound (`reads_at_most`), but `PktReader` is generic over its stream, so it
  keeps its check.
- `SystemTime::now` is `#[unconfined]` (`library/std/src/time/system.rt`), so the
  `Read` and `Write` impls of the timed TCP stream are `#[unconfined]`.
- `exo_tls_rt`'s `TlsStream::connect`, `Read`/`Write` and `TlsError` formatting are
  `#[unconfined]` (another stream's crate).
- `Read::read` is not marked `#[total]` in std, so the readers' totality is relative to
  their stream's `read` returning.
- The generic readers' invariants must take `string-String-read-Hidden`
  (`Rattle.std.contracts`), because they format strings.

## Public API

As the twin's, plus the proved core: `pub mod pktline` (`decode_head`, `split_pkt`,
`hex_digit`, `PktReader`, `pkt`, `pkt_line`, `text`, `MAX_INTERRUPTS`) and `pub mod sideband` (`band_of`,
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

The names and signatures are unchanged from the first two rounds; `FetchError::Tls`
holds `exo_tls_rt::TlsError` and `NetConnector::store` is
`exo_tls_rt::exo_trust::TrustStore` (`exo_trust_rt`'s), the native crates' types under
the twin's names.
