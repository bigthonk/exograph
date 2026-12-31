# exo_smart

git's smart HTTP protocol, version 2, as a client (gitprotocol-http, gitprotocol-v2,
gitprotocol-common), for the in-process git transport (issue #7). The Rust reference
(`src/git/mirror.rs`) runs system git, so the reference behaviour is git's own: the same
requests a v2 `git fetch` over HTTP makes, and the same refusals.

## Done

- URLs (`parse_url`): `https://` and `http://` only; any other scheme (ssh, git, file, a
  bare path or scp-like `host:path`) is refused with a message that says so. A user and
  password are percent-decoded and sent as HTTP Basic credentials; `Url`'s `Debug` and
  `display`, `redact` and every error print the user and password as `***` (a token may
  be the user alone, as GitHub allows). `redact` takes all up to the last `@` for them,
  so a `/` in a password is hidden too; without a scheme (scp-like `user@host:path`) it
  keeps the user, an ssh login, and hides only a password.
  No query, fragment, spaces, control characters or backslashes; ports 1 to 65535 in
  digits; IPv6 in brackets; the host must be a DNS name or an IP address
  (`exo_trust::parse_host`), kept in lower case. Any text is read without a panic.
- HTTP/1.1 (RFC 9112), one request per connection (`Connection: close`): `Host`,
  `User-Agent: git/2.0 (exograph)` (servers look for `git/`), `Git-Protocol: version=2`.
  Responses: a head of at most 64 KiB and 128 headers, no folded headers; the body
  framed by chunked coding (which wins over Content-Length), Content-Length (digits
  only; two different ones refused), or the end of the connection, which for https is
  TLS close_notify, so a cut response is an error. No other transfer coding and no
  content coding (no Accept-Encoding is sent). Chunk lines at most 4 KiB, extensions and
  up to 128 trailers read past, each chunk's CRLF checked.
- `Remote::open`: `GET <repo>/info/refs?service=git-upload-pack` must answer 200 with
  `application/x-git-upload-pack-advertisement` (parameters and case aside; else "does
  not speak git's smart HTTP protocol": a dumb server or a web page); the advertisement
  must say `version 2` and offer `ls-refs` and `fetch`, with object-format sha1 if any,
  in at most 1,000 lines. Up to 5 redirects (301, 302, 303, 307, 308), on the first
  request only, as git does (`http.followRedirects=initial`). The Location is resolved
  as curl resolves it for git (RFC 3986: absolute, `//host/...`, `/path`, or relative to
  `<repo>/info/`, dot segments removed) and must end with
  `/info/refs?service=git-upload-pack`; https never goes to http; credentials go only to
  the same host, on the same port or from http on 80 to https on 443, and never to
  another host. 401, 403 and 404 have messages that say what to do.
- `ls_refs(prefixes)`: `symrefs`, `peel`, `unborn` when offered, `ref-prefix HEAD` and
  each prefix (refused before anything is sent if empty, with a space or control
  character, or too long for one pkt-line). Each line: a 40-digit lower-case id or `unborn`, a ref name of 1 to 4096
  bytes without control characters, `symref-target:` (the same rule) and `peeled:` (an
  id). At most 1,000,000 refs and 64 MiB of names and targets. The names are not yet checked as git ref names: the caller that
  writes them must (part 6).
- `fetch(wants, haves, sink, limit)`: `ofs-delta`, `no-progress`, wants, haves and
  `done` in one round (no negotiation: the server sends the pack at once). Sections
  before `packfile` (acknowledgments, shallow-info, wanted-refs, packfile-uris) are read
  past, others refused. In the packfile section band 1 is streamed to `sink`, at most
  `limit` bytes, band 2 dropped and band 3 is the server's error. At most 1,000,000
  pkt-lines that carry no pack data (section lines, progress, empty band-1 lines). `ERR` lines anywhere
  are the server's error. Ids are checked before anything is sent; no wants, no request.
- `NetConnector`: TCP with a timeout for connecting and for each read and write, a
  limit on each connection's whole time from before it connects, the TLS handshake
  included (as the reference's `transfer_limit` bounds a git command): once less time
  is left than the timeout, the socket's timeouts are shortened to what is left, so no
  read or write waits past it. Then `exo_tls`
  for https against the trust store given (ALPN http/1.1). Looking the host up is left
  to the system resolver's own timeouts: std has no lookup with a time limit.
- The HTTP head is at most 64 KiB, checked again when its end arrives in the read that
  passed the bound; the capability lines are counted without their flush.
- 19 tests (`cargo test -p exo_smart`):
  - A session recorded against `git http-backend` behind `gen/server.py`
    (`gen/record.sh`, git 2.43.0, a repository with fixed names and dates): a redirect,
    the advertisement (Content-Length), ls-refs (chunked, 61-byte chunks with an
    extension and a trailer), a full fetch and a fetch with a have (both ended by
    closing). Replayed in whole, 7- and 1-byte reads; the client's requests must equal
    the recording byte for byte; a pack over the limit is refused.
  - pkt-lines, URLs (non-ASCII text, passwords with `/`), HTTP framing (each refusal),
    requests and Basic credentials, the advertisement, ls-refs lines, fetch responses
    (bands, sections, limit), Location resolution, redirects and credentials across
    hosts and schemes, media types, command responses, and each bound on what a server
    sends (capability lines, lines without pack data, trailers, symref targets, the
    head, refs and their bytes with small stand-in limits), prefixes, and a token given
    as the user kept out of messages.
  - `NetConnector` against loopback servers that send nothing or a byte now and then:
    reads, and a TLS handshake, end at the limit, not at the much longer timeout.
- Tried by hand (`cargo run --example remote <url>`, system store) on 2026-12-20:
  github.com, gitlab.com and codeberg.org listed refs and HEAD's branch and sent their
  packs (up to 1 MB); a missing GitHub repository gives the 401 message; ssh:// is
  refused.

## Not done

- No contracts; `specs/` and `proofs/` are empty.
- No ssh://, git:// or file:// transports, no protocol v0/v1, no SHA-256 repositories,
  no shallow or partial clones, no packfile-uris, no negotiation rounds (all haves are
  sent at once), no credential helpers (credentials come from the URL), no proxies.
- Around 1,000 lines of code without tests: if it grows, split the HTTP client and URLs
  (`http.rs`, `url.rs`) into their own crate.
