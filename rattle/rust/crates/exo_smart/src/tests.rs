//! Tests: a session recorded against `git http-backend` (`gen/record.sh`) replayed byte
//! for byte, and pkt-lines, URLs, HTTP framing, the capability advertisement, ls-refs,
//! fetch responses and redirects, each with the cases that must be refused.

mod vectors;

use crate::http::{read_response, write_request};
use crate::pktline::{Pkt, PktReader, pkt, pkt_line, text};
use crate::*;
use std::io::{Read, Write};
use std::time::{Duration, SystemTime};
use vectors::*;

fn unhex(s: &str) -> Vec<u8> {
    let b = s.as_bytes();
    let mut out = Vec::new();
    let mut i = 0;
    while i + 1 < b.len() {
        let hi = (b[i] as char).to_digit(16).unwrap();
        let lo = (b[i + 1] as char).to_digit(16).unwrap();
        out.push((hi * 16 + lo) as u8);
        i += 2;
    }
    out
}

/// One connection of a replay: the request it must receive (if checked) and the
/// response it serves, at most `chunk` bytes per read.
struct ReplayStream {
    expected: Option<Vec<u8>>,
    written: usize,
    response: Vec<u8>,
    at: usize,
    chunk: usize,
}

impl Write for ReplayStream {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        if let Some(expected) = &self.expected {
            assert!(
                self.written + buf.len() <= expected.len(),
                "request too long"
            );
            assert_eq!(
                String::from_utf8_lossy(buf),
                String::from_utf8_lossy(&expected[self.written..self.written + buf.len()])
            );
        }
        self.written += buf.len();
        Ok(buf.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

impl Read for ReplayStream {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        if let Some(expected) = &self.expected {
            assert_eq!(
                self.written,
                expected.len(),
                "read before the whole request"
            );
        }
        let n = std::cmp::min(
            std::cmp::min(buf.len(), self.chunk),
            self.response.len() - self.at,
        );
        buf[..n].copy_from_slice(&self.response[self.at..self.at + n]);
        self.at += n;
        Ok(n)
    }
}

/// Serves one exchange per connection, in order.
struct Replay {
    exchanges: Vec<(Option<Vec<u8>>, Vec<u8>)>,
    next: usize,
    chunk: usize,
}

impl Replay {
    fn new(exchanges: Vec<(Option<Vec<u8>>, Vec<u8>)>) -> Replay {
        Replay {
            exchanges,
            next: 0,
            chunk: usize::MAX,
        }
    }

    /// Responses only: the requests are not checked.
    fn serving(responses: &[&[u8]]) -> Replay {
        let mut exchanges = Vec::new();
        for r in responses {
            exchanges.push((None, r.to_vec()));
        }
        Replay::new(exchanges)
    }
}

impl Connector for Replay {
    type Stream = ReplayStream;
    fn connect(&mut self, _url: &Url) -> Result<ReplayStream, FetchError> {
        if self.next == self.exchanges.len() {
            return Err(FetchError::Protocol("no more connections".into()));
        }
        let (expected, response) = self.exchanges[self.next].clone();
        self.next += 1;
        Ok(ReplayStream {
            expected,
            written: 0,
            response,
            at: 0,
            chunk: self.chunk,
        })
    }
}

fn recorded(chunk: usize) -> Replay {
    let mut exchanges = Vec::new();
    for (sent, got) in EXCHANGES {
        exchanges.push((Some(unhex(sent)), unhex(got)));
    }
    let mut r = Replay::new(exchanges);
    r.chunk = chunk;
    r
}

fn ids(refs: &[RemoteRef]) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for r in refs {
        if let Some(oid) = &r.oid {
            if !out.contains(oid) {
                out.push(oid.clone());
            }
        }
    }
    out
}

#[test]
fn a_recorded_session_replays_byte_for_byte() {
    for chunk in [usize::MAX, 7, 1] {
        let url = format!("http://127.0.0.1:{PORT}/old.git");
        let mut remote = Remote::open(recorded(chunk), &url).unwrap();
        // The redirect was followed to the repository it names.
        assert_eq!(
            remote.url().display(),
            format!("http://127.0.0.1:{PORT}/repo.git")
        );
        assert!(remote.capabilities().unborn);
        assert!(remote.capabilities().object_format);
        let refs = remote
            .ls_refs(&["refs/heads/", "refs/tags/", "refs/notes/"])
            .unwrap();
        let mut listed = Vec::new();
        for r in &refs {
            listed.push(format!(
                "{} {} {} {}",
                r.name,
                r.oid.as_deref().unwrap_or("-"),
                r.symref_target.as_deref().unwrap_or("-"),
                r.peeled.as_deref().unwrap_or("-")
            ));
        }
        assert_eq!(listed.join("\n"), REFS);
        assert_eq!(refs[0].name, "HEAD");
        assert_eq!(refs[0].symref_target.as_deref(), Some("refs/heads/main"));
        let mut pack = Vec::new();
        let n = remote.fetch(&ids(&refs), &[], &mut pack, 1 << 20).unwrap();
        assert_eq!(pack, unhex(PACK));
        assert_eq!(n, pack.len() as u64);
        // Version 2, and 11 objects: 2 commits, 2 trees, 3 blobs, a tag, and the notes
        // commit, tree and blob.
        assert_eq!(&pack[..12], b"PACK\x00\x00\x00\x02\x00\x00\x00\x0b");
        let main = refs[1].oid.clone().unwrap();
        let mut thin = Vec::new();
        remote
            .fetch(&[main], &[HAVE.to_string()], &mut thin, 1 << 20)
            .unwrap();
        assert_eq!(thin, unhex(THIN));
        assert_eq!(&thin[..12], b"PACK\x00\x00\x00\x02\x00\x00\x00\x04");
        // Every recorded connection was made, and no other.
        assert!(matches!(
            remote.ls_refs(&[]),
            Err(FetchError::Protocol(why)) if why == "no more connections"
        ));
    }
}

#[test]
fn a_pack_over_the_limit_is_refused() {
    let url = format!("http://127.0.0.1:{PORT}/old.git");
    let mut remote = Remote::open(recorded(usize::MAX), &url).unwrap();
    let refs = remote
        .ls_refs(&["refs/heads/", "refs/tags/", "refs/notes/"])
        .unwrap();
    let limit = unhex(PACK).len() as u64 - 1;
    let mut pack = Vec::new();
    assert!(matches!(
        remote.fetch(&ids(&refs), &[], &mut pack, limit),
        Err(FetchError::TooLarge(_))
    ));
}

#[test]
fn pkt_lines_are_read_strictly() {
    assert_eq!(pkt(b"a"), b"0005a");
    assert_eq!(pkt_line("x"), b"0006x\n");
    let mut r = PktReader::new(&b"00000001000200070a\n0009abcde"[..]);
    assert_eq!(r.next().unwrap(), Some(Pkt::Flush));
    assert_eq!(r.next().unwrap(), Some(Pkt::Delim));
    assert_eq!(r.next().unwrap(), Some(Pkt::ResponseEnd));
    assert_eq!(r.next().unwrap(), Some(Pkt::Data(b"0a\n".to_vec())));
    assert_eq!(r.next().unwrap(), Some(Pkt::Data(b"abcde".to_vec())));
    assert_eq!(r.next().unwrap(), None);
    assert!(r.expect().is_err());
    // A length of 3, too long, not hex, cut inside the length or the data.
    for bad in [&b"0003"[..], b"fff1", b"00g5a", b"000", b"0008abc"] {
        assert!(PktReader::new(bad).next().is_err(), "{bad:?}");
    }
    // The longest one.
    let mut longest = b"fff0".to_vec();
    longest.extend_from_slice(&[b'x'; 65516]);
    assert!(PktReader::new(&longest[..]).next().is_ok());
    assert_eq!(text(b"ls-refs\n").unwrap(), "ls-refs");
    assert_eq!(text(b"no newline").unwrap(), "no newline");
    assert!(
        matches!(text(b"ERR access denied\n"), Err(FetchError::Remote(m)) if m == "access denied")
    );
    assert!(text(&[0xff, b'\n']).is_err());
}

#[test]
fn urls_are_https_or_http_with_a_path() {
    let u = parse_url("https://github.com/bigthonk/exograph.git/").unwrap();
    assert!(u.secure);
    assert_eq!(
        (u.host.as_str(), u.port, u.path.as_str()),
        ("github.com", 443, "/bigthonk/exograph.git")
    );
    assert_eq!((u.user.clone(), u.password.clone()), (None, None));
    assert_eq!(u.host_header(), "github.com");
    let u = parse_url("HTTP://x%40y:p%3Ass@[::1]:8080/r").unwrap();
    assert!(!u.secure);
    assert_eq!(
        (u.host.as_str(), u.port, u.path.as_str()),
        ("::1", 8080, "/r")
    );
    assert_eq!(u.user.as_deref(), Some("x@y"));
    assert_eq!(u.password.as_deref(), Some("p:ss"));
    assert_eq!(u.host_header(), "[::1]:8080");
    // Neither the user nor the password is printed, only `***`.
    assert_eq!(u.display(), "http://***@[::1]:8080/r");
    assert_eq!(format!("{u:?}"), u.display());
    let u = parse_url("https://token@10.0.0.1:443/a/b").unwrap();
    assert_eq!(u.display(), "https://***@10.0.0.1/a/b");
    // Other schemes are refused with what is supported.
    for other in [
        "ssh://git@github.com/a/b",
        "git@github.com:a/b",
        "git://h/a",
        "file:///tmp/a",
        "/tmp/a",
        "ftp://h/a",
    ] {
        match parse_url(other) {
            Err(FetchError::Unsupported(m)) => assert!(m.contains("https://"), "{m}"),
            r => panic!("{other}: {:?}", r.map(|u| u.display())),
        }
    }
    for bad in [
        "https://github.com",
        "https://github.com/",
        "https:///a",
        "https://h/a b",
        "https://h/a\tb",
        "https://h/a?x=1",
        "https://h/a#f",
        "https://h:0/a",
        "https://h:+1/a",
        "https://h:65536/a",
        "https://h:/a",
        "https://[::1/a",
        "https://[::1]x/a",
        "https://a:b:c/a",
        "https://u%zz@h/a",
        "https://u%2@h/a",
        "https://u%ff@h/a",
        "https://h\\x/a",
        "https://bad_host!/a",
    ] {
        assert!(matches!(parse_url(bad), Err(FetchError::Url(_))), "{bad}");
    }
    // Messages never carry the password.
    match parse_url("https://u:secret@h/a?q") {
        Err(e) => assert!(!e.to_string().contains("secret"), "{e}"),
        Ok(_) => panic!(),
    }
    assert_eq!(redact("https://u:secret@h/a"), "https://***@h/a");
    assert_eq!(redact("https://token@h/a"), "https://***@h/a");
    // A path with an `@` in it loses its host in a message; a password is never shown.
    assert_eq!(redact("https://h/a@b"), "https://***@b");
    assert_eq!(redact("not a url"), "not a url");
}

/// Reads a whole response from `bytes` in reads of at most `chunk` bytes: the status
/// and the body, or the error.
fn response(bytes: &[u8], chunk: usize) -> Result<(u16, Vec<u8>), String> {
    let stream = ReplayStream {
        expected: None,
        written: 0,
        response: bytes.to_vec(),
        at: 0,
        chunk,
    };
    let mut r = read_response(stream).map_err(|e| e.to_string())?;
    let mut body = Vec::new();
    r.body.read_to_end(&mut body).map_err(|e| e.to_string())?;
    Ok((r.status, body))
}

#[test]
fn http_bodies_are_framed_by_length_chunks_or_the_end() {
    let cases: [(&[u8], &[u8]); 6] = [
        // Bytes past Content-Length are not part of the body.
        (b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nabcdef", b"abc"),
        (b"HTTP/1.0 404 Not Found\r\ncontent-length: 0\r\n\r\n", b""),
        (b"HTTP/1.1 200 OK\r\nX: y\r\n\r\nto the end", b"to the end"),
        (
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3;a=b\r\nabc\r\nA\r\n0123456789\r\n0\r\nT: v\r\n\r\nafter",
            b"abc0123456789",
        ),
        // Chunked wins over a length; the same length twice is one length.
        (
            b"HTTP/1.1 200 OK\r\nContent-Length: 1\r\nTransfer-Encoding: Chunked\r\n\r\n2\r\nab\r\n0\r\n\r\n",
            b"ab",
        ),
        (b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nContent-Length: 2\r\n\r\nab", b"ab"),
    ];
    for (bytes, body) in cases {
        for chunk in [usize::MAX, 3, 1] {
            assert_eq!(
                response(bytes, chunk).unwrap().1,
                body,
                "{}",
                String::from_utf8_lossy(bytes)
            );
        }
    }
    assert_eq!(response(cases[1].0, 1).unwrap().0, 404);
    let refused: [&[u8]; 24] = [
        b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nabc",
        b"HTTP/1.1 200 OK\r\nContent-Length: 1\r\nContent-Length: 2\r\n\r\nab",
        b"HTTP/1.1 200 OK\r\nContent-Length: +2\r\n\r\nab",
        b"HTTP/1.1 200 OK\r\nContent-Length: -1\r\n\r\nab",
        b"HTTP/1.1 200 OK\r\nContent-Length: \r\n\r\nab",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: gzip, chunked\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: 0\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabcX\r\n0\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\nabc\r\n0\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n1000000000000000\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nab",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nab\r\n0\r\n",
        b"HTTP/2 200 OK\r\n\r\n",
        b"HTTP/1.1 20 OK\r\n\r\n",
        b"HTTP/1.1 2x0 OK\r\n\r\n",
        b"HTTP/1.1 099 Low\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nX: y\r\n folded\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nno colon\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nBad Name: x\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nBad(Name): x\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nX: a\x01b\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n",
    ];
    for bytes in refused {
        assert!(
            response(bytes, usize::MAX).is_err(),
            "{}",
            String::from_utf8_lossy(bytes)
        );
    }
    // A head too long, too many headers, a chunk line too long.
    let mut long = b"HTTP/1.1 200 OK\r\nX: ".to_vec();
    long.extend_from_slice(&[b'a'; 70_000]);
    long.extend_from_slice(b"\r\n\r\n");
    assert!(response(&long, usize::MAX).is_err());
    let mut many = b"HTTP/1.1 200 OK\r\n".to_vec();
    for _ in 0..129 {
        many.extend_from_slice(b"X: y\r\n");
    }
    many.extend_from_slice(b"\r\n");
    assert!(response(&many, usize::MAX).is_err());
    let mut ext = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n1;".to_vec();
    ext.extend_from_slice(&[b'e'; 5000]);
    ext.extend_from_slice(b"\r\na\r\n0\r\n\r\n");
    assert!(response(&ext, usize::MAX).is_err());
    // Headers are looked up by lower-case name, with spaces trimmed.
    let stream = ReplayStream {
        expected: None,
        written: 0,
        response: b"HTTP/1.1 200 OK\r\nContent-Type:  text/plain \r\n\r\n".to_vec(),
        at: 0,
        chunk: usize::MAX,
    };
    let r = read_response(stream).unwrap();
    assert_eq!(r.header("content-type"), Some("text/plain"));
    assert_eq!(r.header("location"), None);
}

#[test]
fn requests_carry_the_host_the_protocol_and_credentials() {
    let mut out = Vec::new();
    let url = parse_url("https://u%20s:p%40ss@example.test:8443/r.git").unwrap();
    write_request(
        &mut out,
        &url,
        "POST",
        "/r.git/git-upload-pack",
        "a/b",
        Some(("c/d", b"xyz")),
    )
    .unwrap();
    // base64("u s:p@ss") is dSBzOnBAc3M=.
    assert_eq!(
        String::from_utf8(out).unwrap(),
        "POST /r.git/git-upload-pack HTTP/1.1\r\nHost: example.test:8443\r\nUser-Agent: git/2.0 (exograph)\r\nAccept: a/b\r\nGit-Protocol: version=2\r\nConnection: close\r\nAuthorization: Basic dSBzOnBAc3M=\r\nContent-Type: c/d\r\nContent-Length: 3\r\n\r\nxyz"
    );
    let mut out = Vec::new();
    let url = parse_url("https://token@example.test/r").unwrap();
    write_request(&mut out, &url, "GET", "/r/info/refs", "*/*", None).unwrap();
    let text = String::from_utf8(out).unwrap();
    // base64("token:") is dG9rZW46.
    assert!(
        text.contains("\r\nAuthorization: Basic dG9rZW46\r\n"),
        "{text}"
    );
    assert!(text.contains("\r\nHost: example.test\r\n"));
    assert!(!text.contains("Content-Length"));
}

fn advertisement(lines: &[&str]) -> Vec<u8> {
    let mut out = pkt_line("# service=git-upload-pack");
    out.extend_from_slice(b"0000");
    for l in lines {
        out.extend(pkt_line(l));
    }
    out.extend_from_slice(b"0000");
    out
}

#[test]
fn the_advertisement_must_be_version_2_with_ls_refs_and_fetch() {
    let caps =
        protocol::capabilities(&advertisement(&["version 2", "ls-refs", "fetch=shallow"])[..])
            .unwrap();
    assert!(!caps.unborn && !caps.object_format);
    // Without the service line (as git's own servers answer a v2 request too).
    let mut bare = pkt_line("version 2");
    bare.extend(pkt_line("ls-refs=unborn"));
    bare.extend(pkt_line("fetch"));
    bare.extend_from_slice(b"0000");
    assert!(protocol::capabilities(&bare[..]).unwrap().unborn);
    let unsupported: [&[&str]; 4] = [
        // Version 0: a ref advertisement.
        &["0000000000000000000000000000000000000000 capabilities^{}\0side-band-64k"],
        &["version 1"],
        &["version 2", "ls-refs", "fetch", "object-format=sha256"],
        &["version 2", "ls-refs"],
    ];
    for lines in unsupported {
        assert!(
            matches!(
                protocol::capabilities(&advertisement(lines)[..]),
                Err(FetchError::Unsupported(_))
            ),
            "{lines:?}"
        );
    }
    assert!(matches!(
        protocol::capabilities(&advertisement(&["ERR no such repository"])[..]),
        Err(FetchError::Remote(_))
    ));
    for bad in [
        &b""[..],
        b"0000",
        b"001e# service=git-upload-pack\n000eversion 2\n",
        b"000eversion 2\n0001",
    ] {
        assert!(protocol::capabilities(bad).is_err(), "{bad:?}");
    }
}

#[test]
fn ls_refs_lines_are_checked() {
    let id = "1111111111111111111111111111111111111abc";
    let mut body = pkt_line("unborn HEAD symref-target:refs/heads/main");
    body.extend(pkt_line(&format!(
        "{id} refs/tags/t peeled:{}",
        "2".repeat(40)
    )));
    body.extend_from_slice(b"0000");
    let refs = protocol::ls_refs_response(&body[..]).unwrap();
    assert_eq!(refs.len(), 2);
    assert_eq!(refs[0].oid, None);
    assert_eq!(refs[0].symref_target.as_deref(), Some("refs/heads/main"));
    assert_eq!(refs[1].peeled, Some("2".repeat(40)));
    for line in [
        format!("{} refs/heads/a", &id[..39]),
        format!("{} refs/heads/a", id.to_uppercase()),
        id.to_string(),
        format!("{id} refs/heads/\x01"),
        format!("{id} refs/tags/t peeled:xyz"),
        format!("{id} {}", "r".repeat(4097)),
        "ERR stop".to_string(),
    ] {
        let mut body = pkt_line(&line);
        body.extend_from_slice(b"0000");
        assert!(protocol::ls_refs_response(&body[..]).is_err(), "{line}");
    }
    // A delimiter, or an end before the flush.
    assert!(protocol::ls_refs_response(&b"0001"[..]).is_err());
    assert!(protocol::ls_refs_response(&pkt_line(&format!("{id} HEAD"))[..]).is_err());
    assert!(is_oid(id) && !is_oid(&id[1..]) && !is_oid(&"g".repeat(40)));
}

/// A pkt-line on side-band `band`.
fn band(band: u8, data: &[u8]) -> Vec<u8> {
    let mut d = vec![band];
    d.extend_from_slice(data);
    pkt(&d)
}

#[test]
fn fetch_responses_carry_one_pack_on_band_1() {
    let mut body = pkt_line("acknowledgments");
    body.extend(pkt_line("ready"));
    body.extend_from_slice(b"0001");
    body.extend(pkt_line("packfile"));
    body.extend(band(2, b"Counting objects\r"));
    body.extend(band(1, b"PACK"));
    body.extend(band(1, b"rest"));
    body.extend_from_slice(b"0000");
    let mut sink = Vec::new();
    assert_eq!(
        protocol::fetch_response(&body[..], &mut sink, 8).unwrap(),
        8
    );
    assert_eq!(sink, b"PACKrest");
    let mut sink = Vec::new();
    assert!(matches!(
        protocol::fetch_response(&body[..], &mut sink, 7),
        Err(FetchError::TooLarge(_))
    ));
    let mut error = pkt_line("packfile");
    error.extend(band(3, b"pack-objects died\n"));
    assert!(matches!(
        protocol::fetch_response(&error[..], &mut Vec::new(), 100),
        Err(FetchError::Remote(m)) if m == "pack-objects died"
    ));
    let refused: [Vec<u8>; 6] = [
        [pkt_line("surprise"), b"0001".to_vec()].concat(),
        [pkt_line("packfile"), band(4, b"x"), b"0000".to_vec()].concat(),
        [pkt_line("packfile"), pkt(b""), b"0000".to_vec()].concat(),
        [pkt_line("packfile"), band(1, b"PACK")].concat(),
        [pkt_line("acknowledgments"), b"0000".to_vec()].concat(),
        b"0000".to_vec(),
    ];
    for body in refused {
        assert!(
            protocol::fetch_response(&body[..], &mut Vec::new(), 100).is_err(),
            "{body:?}"
        );
    }
}

#[test]
fn requests_name_what_is_wanted() {
    let caps = Capabilities {
        unborn: false,
        object_format: false,
    };
    let ls = protocol::ls_refs_request(&[], &caps);
    assert_eq!(
        ls,
        b"0014command=ls-refs\n001dagent=git/2.0-(exograph)\n0001000csymrefs\n0009peel\n0000"
    );
    let want = "a".repeat(40);
    let fetch = protocol::fetch_request(std::slice::from_ref(&want), &[], &caps);
    assert_eq!(
        String::from_utf8(fetch).unwrap(),
        format!(
            "0012command=fetch\n001dagent=git/2.0-(exograph)\n0001000eofs-delta\n0010no-progress\n0032want {want}\n0009done\n0000"
        )
    );
}

const OK_ADVERTISEMENT: &[u8] = b"HTTP/1.1 200 OK\r\nContent-Type: application/x-git-upload-pack-advertisement\r\n\r\n000eversion 2\n000cls-refs\n000afetch\n0000";

fn open(url: &str, responses: &[&[u8]]) -> Result<Remote<Replay>, FetchError> {
    Remote::open(Replay::serving(responses), url)
}

#[test]
fn opening_follows_redirects_and_explains_refusals() {
    // Relative and absolute redirects, up to five.
    let relative: &[u8] =
        b"HTTP/1.1 302 Found\r\nLocation: /b/info/refs?service=git-upload-pack\r\n\r\n";
    let absolute: &[u8] = b"HTTP/1.1 301 Moved\r\nLocation: https://other.test/c/info/refs?service=git-upload-pack\r\n\r\n";
    let r = open("https://h.test/a", &[relative, absolute, OK_ADVERTISEMENT]).unwrap();
    assert_eq!(r.url().display(), "https://other.test/c");
    let mut five = vec![relative; 5];
    five.push(OK_ADVERTISEMENT);
    assert!(open("https://h.test/a", &five).is_ok());
    let mut six = vec![relative; 6];
    six.push(OK_ADVERTISEMENT);
    assert!(matches!(
        open("https://h.test/a", &six),
        Err(FetchError::Protocol(_))
    ));
    let no_location: &[u8] = b"HTTP/1.1 301 Moved\r\n\r\n";
    assert!(open("https://h.test/a", &[no_location]).is_err());
    // Failures say what to do.
    let not_found: &[u8] = b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n";
    match open("https://h.test/a", &[not_found]) {
        Err(FetchError::Http {
            status: 404,
            message,
        }) => assert!(message.contains("https://h.test/a")),
        _ => panic!(),
    }
    let unauthorized: &[u8] = b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n\r\n";
    match open("https://h.test/a", &[unauthorized]) {
        Err(FetchError::Http {
            status: 401,
            message,
        }) => assert!(message.contains("put a user and token in the repository URL")),
        _ => panic!(),
    }
    match open("https://u:secret@h.test/a", &[unauthorized]) {
        Err(e) => {
            assert!(e.to_string().contains("refused the URL's credentials"));
            assert!(!e.to_string().contains("secret"));
        }
        Ok(_) => panic!(),
    }
    // A dumb HTTP server, or a web page.
    let dumb: &[u8] = b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n\r\nabc\trefs/heads/main\n";
    assert!(matches!(
        open("https://h.test/a", &[dumb]),
        Err(FetchError::Unsupported(_))
    ));
}

#[test]
fn redirects_stay_on_the_repository_and_keep_credentials_to_its_host() {
    let from = parse_url("https://u:p@h.test/a").unwrap();
    let to = |location: &str| redirect_target(&from, location);
    let same = to("/b/info/refs?service=git-upload-pack").unwrap();
    assert_eq!((same.host.as_str(), same.path.as_str()), ("h.test", "/b"));
    assert_eq!(
        (same.user.as_deref(), same.password.as_deref()),
        (Some("u"), Some("p"))
    );
    let absolute = to("https://h.test/c/info/refs?service=git-upload-pack").unwrap();
    assert_eq!(absolute.user.as_deref(), Some("u"));
    // Another host gets no credentials, not even ones written in the Location.
    let other = to("https://other.test/d/info/refs?service=git-upload-pack").unwrap();
    assert_eq!((other.user.clone(), other.password.clone()), (None, None));
    let other = to("https://x:y@other.test/d/info/refs?service=git-upload-pack").unwrap();
    assert_eq!((other.user.clone(), other.password.clone()), (None, None));
    // Another port of the same host keeps only what the Location says.
    let port = to("https://h.test:8443/e/info/refs?service=git-upload-pack").unwrap();
    assert_eq!(port.user, None);
    for bad in [
        "http://h.test/a/info/refs?service=git-upload-pack",
        "https://h.test/login",
        "/info/refs?service=git-upload-pack",
        "/a b/info/refs?service=git-upload-pack",
        "ssh://h.test/a/info/refs?service=git-upload-pack",
        "https://h.test/a/info/refs?service=git-receive-pack",
    ] {
        assert!(to(bad).is_err(), "{bad}");
    }
    // `info/refs` alone, relative to <repo>/info/, names the repository <repo>/info.
    assert_eq!(
        to("info/refs?service=git-upload-pack").unwrap().display(),
        "https://***@h.test/a/info"
    );
    // From http, to https is fine.
    let plain = parse_url("http://h.test/a").unwrap();
    assert!(
        redirect_target(&plain, "https://h.test/a/info/refs?service=git-upload-pack")
            .unwrap()
            .secure
    );
}

#[test]
fn commands_check_their_responses() {
    let ok_result: &[u8] =
        b"HTTP/1.1 200 OK\r\nContent-Type: application/x-git-upload-pack-result\r\n\r\n0000";
    let mut r = open("https://h.test/a", &[OK_ADVERTISEMENT, ok_result]).unwrap();
    assert_eq!(r.ls_refs(&["refs/heads/"]).unwrap(), Vec::new());
    // Nothing wanted: no request at all (the replay has no connection left).
    assert_eq!(r.fetch(&[], &[], &mut Vec::new(), 10).unwrap(), 0);
    // Ids are checked before anything is sent.
    let want = vec!["a".repeat(40)];
    for bad in [vec!["HEAD".to_string()], vec!["A".repeat(40)]] {
        assert!(
            matches!(r.fetch(&bad, &[], &mut Vec::new(), 10), Err(FetchError::Protocol(m)) if m.contains("not an object id"))
        );
        assert!(
            matches!(r.fetch(&want, &bad, &mut Vec::new(), 10), Err(FetchError::Protocol(m)) if m.contains("not an object id"))
        );
    }
    let wrong_type: &[u8] = b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n0000";
    let mut r = open("https://h.test/a", &[OK_ADVERTISEMENT, wrong_type]).unwrap();
    assert!(matches!(r.ls_refs(&[]), Err(FetchError::Protocol(_))));
    let forbidden: &[u8] = b"HTTP/1.1 403 Forbidden\r\n\r\n";
    let mut r = open("https://h.test/a", &[OK_ADVERTISEMENT, forbidden]).unwrap();
    assert!(matches!(
        r.fetch(&want, &[], &mut Vec::new(), 10),
        Err(FetchError::Http { status: 403, .. })
    ));
}

#[test]
fn urls_with_any_characters_never_panic_and_never_show_a_password() {
    // Byte 7 or 8 inside a character: no slice may cut it.
    for text in [
        "https:/\u{e9}x",
        "http:/\u{e9}",
        "\u{e9}\u{e9}\u{e9}\u{e9}\u{e9}",
        "https://h/\u{e9}",
        "https://\u{e9}/a",
    ] {
        let _ = parse_url(text);
        let _ = redact(text);
    }
    assert!(parse_url("https://h.test/caf\u{e9}").is_ok());
    // A password with a `/` in it, which no parser takes for one, is still hidden.
    assert_eq!(redact("https://u:p/ss@h/a"), "https://***@h/a");
    match parse_url("https://u:p/ss@h/a?q") {
        Err(e) => assert!(!e.to_string().contains("p/ss"), "{e}"),
        Ok(_) => panic!(),
    }
    assert_eq!(redact("u:secret@h:a/b"), "u:***@h:a/b");
    assert_eq!(redact("git@github.com:a/b"), "git@github.com:a/b");
    // Host names are kept in one case.
    assert_eq!(
        parse_url("https://GitHub.COM/a").unwrap().host,
        "github.com"
    );
    // A Location with any characters, from a server, never panics either.
    let from = parse_url("https://h.test/a").unwrap();
    for location in [
        "\u{e9}\u{e9}\u{e9}\u{e9}",
        "https:/\u{e9}x/info/refs?service=git-upload-pack",
        "/\u{e9}/info/refs?service=git-upload-pack",
    ] {
        let _ = redirect_target(&from, location);
    }
}

#[test]
fn locations_resolve_like_curl() {
    assert_eq!(remove_dot_segments("/a/./b/../c"), "/a/c");
    assert_eq!(remove_dot_segments("/../x"), "/x");
    assert_eq!(remove_dot_segments("/a/.."), "/");
    assert_eq!(remove_dot_segments("/a/b/"), "/a/b/");
    let from = parse_url("https://u:p@h.test/a").unwrap();
    let to = |location: &str| redirect_target(&from, location).map(|u| u.display());
    // Relative to <repo>/info/, as curl resolves against <repo>/info/refs.
    assert_eq!(
        to("../../b/info/refs?service=git-upload-pack").unwrap(),
        "https://***@h.test/b"
    );
    assert_eq!(
        to("x.git/info/refs?service=git-upload-pack").unwrap(),
        "https://***@h.test/a/info/x.git"
    );
    assert_eq!(
        to("./../../c/./info/refs?service=git-upload-pack").unwrap(),
        "https://***@h.test/c"
    );
    // Protocol-relative: another host, with this scheme and without credentials.
    assert_eq!(
        to("//other.test/d/info/refs?service=git-upload-pack").unwrap(),
        "https://other.test/d"
    );
    // The whole tail, with its slash, must be there; and something before it.
    for bad in [
        "https://h.test/not-a-repoinfo/refs?service=git-upload-pack",
        "../../info/refs?service=git-upload-pack",
        "/b/info/refs?service=git-upload-pack&x=1",
        "/b/info/refs?service=git-upload-pack#f",
    ] {
        assert!(to(bad).is_err(), "{bad}");
    }
    // From http to https on the same host and the default ports, the credentials stay
    // (they were sent in the clear already); on another port they do not.
    let plain = parse_url("http://u:p@h.test/a").unwrap();
    let up = redirect_target(&plain, "https://h.test/a/info/refs?service=git-upload-pack").unwrap();
    assert_eq!(
        (up.user.as_deref(), up.password.as_deref()),
        (Some("u"), Some("p"))
    );
    let plain = parse_url("http://u:p@h.test:8080/a").unwrap();
    let up = redirect_target(&plain, "https://h.test/a/info/refs?service=git-upload-pack").unwrap();
    assert_eq!(up.user, None);
    // Host names compare without case.
    let up = redirect_target(&from, "https://H.TEST/e/info/refs?service=git-upload-pack").unwrap();
    assert_eq!(up.user.as_deref(), Some("u"));
}

#[test]
fn content_types_match_with_parameters_and_any_case() {
    assert!(is_media_type(
        Some("application/x-git-upload-pack-result"),
        "application/x-git-upload-pack-result"
    ));
    assert!(is_media_type(
        Some("Application/X-Git-Upload-Pack-Result ; charset=utf-8"),
        "application/x-git-upload-pack-result"
    ));
    assert!(!is_media_type(
        Some("application/x-git-upload-pack-results"),
        "application/x-git-upload-pack-result"
    ));
    assert!(!is_media_type(None, "application/x-git-upload-pack-result"));
    let with_charset: &[u8] = b"HTTP/1.1 200 OK\r\nContent-Type: application/x-git-upload-pack-advertisement; charset=utf-8\r\n\r\n000eversion 2\n000cls-refs\n000afetch\n0000";
    assert!(open("https://h.test/a", &[with_charset]).is_ok());
}

#[test]
fn what_a_server_sends_is_bounded() {
    // Capability lines.
    let mut lines = vec!["version 2", "ls-refs", "fetch"];
    lines.resize(1003, "x");
    assert!(matches!(
        protocol::capabilities(&advertisement(&lines)[..]),
        Err(FetchError::TooLarge(_))
    ));
    // Lines without pack data: progress, empty band-1 lines, section lines.
    for filler in [band(2, b"."), band(1, b"")] {
        let mut body = pkt_line("packfile");
        for _ in 0..1_000_001 {
            body.extend_from_slice(&filler);
        }
        body.extend_from_slice(b"0000");
        assert!(matches!(
            protocol::fetch_response(&body[..], &mut Vec::new(), 100),
            Err(FetchError::TooLarge(_))
        ));
    }
    let mut body = pkt_line("acknowledgments");
    for _ in 0..1_000_001 {
        body.extend(pkt_line("NAK"));
    }
    assert!(matches!(
        protocol::fetch_response(&body[..], &mut Vec::new(), 100),
        Err(FetchError::TooLarge(_))
    ));
    // Under the bound, progress is fine.
    let mut body = pkt_line("packfile");
    for _ in 0..1000 {
        body.extend(band(2, b"."));
    }
    body.extend(band(1, b"PACK"));
    body.extend_from_slice(b"0000");
    assert_eq!(
        protocol::fetch_response(&body[..], &mut Vec::new(), 100).unwrap(),
        4
    );
    // Trailers.
    let mut many = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n".to_vec();
    for _ in 0..129 {
        many.extend_from_slice(b"T: v\r\n");
    }
    many.extend_from_slice(b"\r\n");
    assert!(response(&many, usize::MAX).is_err());
    let mut few = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n".to_vec();
    for _ in 0..128 {
        few.extend_from_slice(b"T: v\r\n");
    }
    few.extend_from_slice(b"\r\n");
    assert_eq!(response(&few, usize::MAX).unwrap().1, b"");
    // Symref targets are checked like names.
    let id = "1".repeat(40);
    for target in ["refs/heads/\u{1}", ""] {
        let mut body = pkt_line(&format!("{id} HEAD symref-target:{target}"));
        body.extend_from_slice(b"0000");
        assert!(protocol::ls_refs_response(&body[..]).is_err(), "{target:?}");
    }
    let mut body = pkt_line(&format!("{id} HEAD symref-target:{}", "r".repeat(4097)));
    body.extend_from_slice(b"0000");
    assert!(protocol::ls_refs_response(&body[..]).is_err());
}

#[test]
fn limits_hold_at_their_edges() {
    // 1000 capability lines are read; the flush is not one of them.
    let mut lines = vec!["version 2", "ls-refs", "fetch"];
    lines.resize(1001, "x");
    assert!(protocol::capabilities(&advertisement(&lines)[..]).is_ok());
    lines.push("x");
    assert!(matches!(
        protocol::capabilities(&advertisement(&lines)[..]),
        Err(FetchError::TooLarge(_))
    ));
    // A head that ends within the read that took it past its limit is still too long.
    let head = |len: usize| {
        let mut h = b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nX: ".to_vec();
        let filler = len - h.len() - 4;
        h.resize(h.len() + filler, b'a');
        h.extend_from_slice(b"\r\n\r\n");
        h
    };
    assert!(response(&head(64 * 1024), usize::MAX).is_ok());
    assert!(response(&head(64 * 1024 + 100), usize::MAX).is_err());
    // Refs and the bytes of their names, with small limits standing in for the real ones.
    let id = "1".repeat(40);
    let mut body = Vec::new();
    for i in 0..3 {
        body.extend(pkt_line(&format!("{id} refs/heads/b{i}")));
    }
    body.extend_from_slice(b"0000");
    assert_eq!(
        protocol::ls_refs_response_within(&body[..], 3, 39)
            .unwrap()
            .len(),
        3
    );
    assert!(matches!(
        protocol::ls_refs_response_within(&body[..], 2, 39),
        Err(FetchError::TooLarge(_))
    ));
    assert!(matches!(
        protocol::ls_refs_response_within(&body[..], 3, 38),
        Err(FetchError::TooLarge(_))
    ));
    // A prefix that cannot be sent in one pkt-line, or with a newline, is refused before
    // anything is sent.
    let long = "r".repeat(protocol::MAX_PREFIX + 1);
    for bad in [long.as_str(), "refs/heads/\nfetch", ""] {
        let mut r = open("https://h.test/a", &[OK_ADVERTISEMENT]).unwrap();
        assert!(
            matches!(r.ls_refs(&[bad]), Err(FetchError::Unsupported(_))),
            "{bad:?}"
        );
    }
    let longest = "r".repeat(protocol::MAX_PREFIX);
    let request = protocol::ls_refs_request(&[longest.as_str()], &Capabilities::default());
    assert!(request.windows(4).any(|w| w == b"fff0"));
    // A chunk line of 4096 bytes is read; one of 4097 is not.
    let chunk_line = |len: usize| {
        let mut r = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n1;".to_vec();
        r.resize(r.len() + len - 2, b'e');
        r.extend_from_slice(b"\r\na\r\n0\r\n\r\n");
        r
    };
    assert_eq!(response(&chunk_line(4096), usize::MAX).unwrap().1, b"a");
    assert!(response(&chunk_line(4097), usize::MAX).is_err());
    // A token given as the user is never printed.
    let not_found: &[u8] = b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n";
    match open("https://ghp_token@h.test/a", &[not_found]) {
        Err(e) => {
            assert!(!e.to_string().contains("ghp_token"), "{e}");
            assert!(e.to_string().contains("https://***@h.test/a"), "{e}");
        }
        Ok(_) => panic!(),
    }
}

/// A server on the loopback interface for one connection: it gets up to `send` bytes,
/// one every `every` milliseconds, and is held open until two seconds have passed.
fn slow_server(send: usize, every: u64) -> (u16, std::thread::JoinHandle<()>) {
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let server = std::thread::spawn(move || {
        if let Ok((mut conn, _)) = listener.accept() {
            let start = SystemTime::now();
            let held = |start: SystemTime| {
                start.elapsed().unwrap_or(Duration::ZERO) < Duration::from_secs(2)
            };
            for _ in 0..send {
                if !held(start) || conn.write_all(b"H").is_err() {
                    break;
                }
                std::thread::sleep(Duration::from_millis(every));
            }
            while held(start) {
                std::thread::sleep(Duration::from_millis(20));
            }
        }
    });
    (port, server)
}

fn net(limit_ms: u64) -> NetConnector {
    NetConnector {
        store: exo_tls::exo_trust::TrustStore::default(),
        timeout: Duration::from_secs(10),
        limit: Duration::from_millis(limit_ms),
    }
}

#[test]
fn net_connections_end_at_their_limit_whatever_the_server_does() {
    let quick = Duration::from_millis(1500);
    // A server that sends nothing: the read waits no longer than the limit, not the
    // ten-second timeout.
    let (port, server) = slow_server(0, 0);
    let url = parse_url(&format!("http://127.0.0.1:{port}/r")).unwrap();
    let start = SystemTime::now();
    let mut stream = net(200).connect(&url).unwrap();
    let mut buf = [0u8; 16];
    assert!(stream.read(&mut buf).is_err());
    assert!(start.elapsed().unwrap() < quick);
    server.join().unwrap();
    // A server that sends a byte now and then, never stalling for the timeout.
    let (port, server) = slow_server(1000, 20);
    let url = parse_url(&format!("http://127.0.0.1:{port}/r")).unwrap();
    let start = SystemTime::now();
    let mut stream = net(300).connect(&url).unwrap();
    let mut got = 0;
    loop {
        match stream.read(&mut buf) {
            Ok(0) => panic!("the server closed"),
            Ok(n) => got += n,
            Err(_) => break,
        }
    }
    assert!(got > 0);
    assert!(start.elapsed().unwrap() < quick);
    server.join().unwrap();
    // The TLS handshake with a server that never answers is under the limit too.
    let (port, server) = slow_server(0, 0);
    let url = parse_url(&format!("https://127.0.0.1:{port}/r")).unwrap();
    let start = SystemTime::now();
    assert!(net(200).connect(&url).is_err());
    assert!(start.elapsed().unwrap() < quick);
    server.join().unwrap();
}
