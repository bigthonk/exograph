//! Tests: RFC 8448's key schedule, the record layer, message parsing, ChangeCipherSpec and
//! KeyUpdate handling, and five handshakes recorded against `openssl s_server`
//! (`gen/record.sh`) replayed byte for byte.

mod rfc8448;
mod vectors;

use crate::handshake as hs;
use crate::keys::{self, Schedule, Transcript};
use crate::record::{self, Keys, Record};
use crate::*;
use vectors::*;

/// 2030-01-01T00:00:00Z, the time of the recordings (the test PKI is valid 2026-2036).
const NOW: i64 = 1_893_456_000;

fn unhex(s: &str) -> Vec<u8> {
    let b: Vec<u8> = s.bytes().filter(|c| !c.is_ascii_whitespace()).collect();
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

/// The fixed randomness of the recordings (`examples/record.rs`).
fn entropy() -> Entropy {
    let mut e = Entropy {
        random: [0; 32],
        session_id: [0; 32],
        key: [0; 32],
    };
    let mut i = 0;
    while i < 32 {
        e.random[i] = i as u8;
        e.session_id[i] = 0x80 | i as u8;
        e.key[i] = 0x40 ^ (i as u8).wrapping_mul(7);
        i += 1;
    }
    e
}

/// A stream that serves `input` at most `chunk` bytes per read and keeps what is
/// written.
struct Mock {
    input: Vec<u8>,
    at: usize,
    chunk: usize,
    output: Vec<u8>,
}

impl Mock {
    fn new(input: Vec<u8>, chunk: usize) -> Mock {
        Mock {
            input,
            at: 0,
            chunk,
            output: Vec::new(),
        }
    }
}

impl Read for Mock {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        let n = std::cmp::min(
            std::cmp::min(buf.len(), self.chunk),
            self.input.len() - self.at,
        );
        buf[..n].copy_from_slice(&self.input[self.at..self.at + n]);
        self.at += n;
        Ok(n)
    }
}

impl Write for Mock {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        self.output.extend_from_slice(buf);
        Ok(buf.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

fn store() -> exo_trust::TrustStore {
    let pem = format!(
        "-----BEGIN CERTIFICATE-----\n{}\n-----END CERTIFICATE-----\n",
        base64(&unhex(ROOT))
    );
    exo_trust::TrustStore::from_pem(pem.as_bytes())
}

fn base64(data: &[u8]) -> String {
    const A: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::new();
    for chunk in data.chunks(3) {
        let b = [
            chunk[0],
            *chunk.get(1).unwrap_or(&0),
            *chunk.get(2).unwrap_or(&0),
        ];
        let n = ((b[0] as u32) << 16) | ((b[1] as u32) << 8) | b[2] as u32;
        out.push(A[(n >> 18) as usize & 63] as char);
        out.push(A[(n >> 12) as usize & 63] as char);
        out.push(if chunk.len() > 1 {
            A[(n >> 6) as usize & 63] as char
        } else {
            '='
        });
        out.push(if chunk.len() > 2 {
            A[n as usize & 63] as char
        } else {
            '='
        });
    }
    out
}

/// Replays a recording: the handshake, the request, the whole response and the closes.
/// Returns what the client wrote, or the first error.
fn replay(
    server: &[u8],
    chunk: usize,
    host: &str,
    now: i64,
) -> Result<(Vec<u8>, Vec<u8>), TlsError> {
    let store = store();
    let config = Config {
        store: &store,
        alpn: &["http/1.1"],
    };
    let mock = Mock::new(server.to_vec(), chunk);
    let mut tls = TlsStream::connect_with(mock, host, &config, now, &entropy())?;
    tls.write_all(b"GET / HTTP/1.0\r\n\r\n")
        .map_err(TlsError::Io)?;
    let mut response = Vec::new();
    let mut buf = [0u8; 1000];
    loop {
        match tls.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => response.extend_from_slice(&buf[..n]),
            Err(e) => return Err(TlsError::Io(e)),
        }
    }
    tls.close().map_err(TlsError::Io)?;
    Ok((tls.get_ref().output.clone(), response))
}

#[test]
fn recorded_handshakes_replay_byte_for_byte() {
    for (client, server, response, alpn) in [
        (ECDSA_CLIENT, ECDSA_SERVER, ECDSA_RESPONSE, ECDSA_ALPN),
        (RSA_CLIENT, RSA_SERVER, RSA_RESPONSE, RSA_ALPN),
        (
            CERT_REQUEST_CLIENT,
            CERT_REQUEST_SERVER,
            CERT_REQUEST_RESPONSE,
            CERT_REQUEST_ALPN,
        ),
    ] {
        // Whole records, and the stream cut into 1- and 7-byte reads.
        for chunk in [usize::MAX, 7, 1] {
            let (written, got) = replay(&unhex(server), chunk, "tls.test", NOW).unwrap();
            assert_eq!(written, unhex(client));
            assert_eq!(got, unhex(response));
        }
        assert_eq!(unhex(alpn), b"http/1.1");
    }
    // For an IP address no server_name is sent, and the certificate's iPAddress matches.
    let (written, got) = replay(&unhex(IP_SERVER), 7, "127.0.0.1", NOW).unwrap();
    assert_eq!(written, unhex(IP_CLIENT));
    assert_eq!(got, unhex(IP_RESPONSE));
    assert_eq!(unhex(IP_ALPN), b"http/1.1");
    assert!(!unhex(IP_CLIENT).windows(8).any(|w| w == b"tls.test"));
    // The response is what s_server -www writes.
    assert!(unhex(ECDSA_RESPONSE).starts_with(b"HTTP/1.0 200 ok\r\n"));
    // Asked for a certificate, the client sent one more record than without (the empty
    // Certificate, 8 bytes, protected: 30), before its Finished, and the server, which
    // checks that Finished over a transcript holding it, answered.
    assert_eq!(
        records(&unhex(CERT_REQUEST_CLIENT)).len(),
        records(&unhex(ECDSA_CLIENT)).len() + 1
    );
    assert_eq!(
        unhex(CERT_REQUEST_CLIENT).len(),
        unhex(ECDSA_CLIENT).len() + 30
    );
    assert!(unhex(CERT_REQUEST_RESPONSE).starts_with(b"HTTP/1.0 200 ok\r\n"));
}

/// The (offset, length) of each record in a recording.
fn records(data: &[u8]) -> Vec<(usize, usize)> {
    let mut out = Vec::new();
    let mut at = 0;
    while at < data.len() {
        let n = u16::from_be_bytes([data[at + 3], data[at + 4]]) as usize;
        out.push((at, 5 + n));
        at += 5 + n;
    }
    out
}

#[test]
fn any_changed_server_byte_fails_the_connection() {
    let server = unhex(ECDSA_SERVER);
    let recs = records(&server);
    // The legacy version of a plaintext record (ServerHello, ChangeCipherSpec), which
    // section 5.1 says to ignore, may change; nothing else may. A protected record's
    // header is the AEAD's additional data.
    let ignored = |i: usize| {
        recs.iter()
            .any(|(at, _)| server[*at] != 23 && (i == at + 1 || i == at + 2))
    };
    let mut i = 0;
    while i < server.len() {
        let mut changed = server.clone();
        changed[i] ^= 0x01;
        let result = replay(&changed, usize::MAX, "tls.test", NOW);
        if ignored(i) {
            assert!(result.is_ok(), "version byte {i}");
        } else {
            assert!(result.is_err(), "byte {i} of {}", server.len());
        }
        // Every byte of the short records, and every 61st of the long ones.
        i += if recs
            .iter()
            .any(|(at, n)| i >= *at && i < at + n && *n > 500)
        {
            61
        } else {
            1
        };
    }
}

#[test]
fn a_cut_stream_is_an_error_never_a_short_response() {
    let server = unhex(ECDSA_SERVER);
    for (at, len) in records(&server) {
        for cut in [at, at + 1, at + 5, at + len - 1] {
            match replay(&server[..cut], usize::MAX, "tls.test", NOW) {
                Err(TlsError::Truncated) => {}
                Err(TlsError::Io(e)) => assert_eq!(e.kind(), std::io::ErrorKind::UnexpectedEof),
                other => panic!("cut at {cut}: {:?}", other.map(|_| ())),
            }
        }
    }
}

#[test]
fn the_server_must_be_trusted_for_the_host_now() {
    let server = unhex(ECDSA_SERVER);
    let fails = |host: &str, now: i64| match replay(&server, usize::MAX, host, now) {
        Err(TlsError::Certificate(e)) => e,
        other => panic!("{:?}", other.map(|_| ())),
    };
    assert_eq!(
        fails("tls.test", 2_082_758_401),
        exo_trust::TrustError::Expired
    );
    assert_eq!(
        fails("tls.test", 1_767_225_599),
        exo_trust::TrustError::NotYetValid
    );
    // Another store.
    let empty = exo_trust::TrustStore::from_pem(b"");
    let config = Config {
        store: &empty,
        alpn: &["http/1.1"],
    };
    let mock = Mock::new(server.clone(), usize::MAX);
    match TlsStream::connect_with(mock, "tls.test", &config, NOW, &entropy()) {
        Err(TlsError::Certificate(exo_trust::TrustError::UnknownIssuer)) => {}
        other => panic!("{:?}", other.map(|_| ())),
    }
    assert!(matches!(
        replay(&server, usize::MAX, "bad host", NOW),
        Err(TlsError::BadHost)
    ));
    // Recorded for wrong.test, which the certificate does not name: the client stops
    // after the server's Certificate and sends bad_certificate (42) under its handshake
    // keys, which is what it wrote last.
    let mock = Mock::new(unhex(WRONG_HOST_SERVER), usize::MAX);
    let store = store();
    let config = Config {
        store: &store,
        alpn: &["http/1.1"],
    };
    match TlsStream::connect_with(mock, "wrong.test", &config, NOW, &entropy()) {
        Err(TlsError::Certificate(exo_trust::TrustError::NameMismatch)) => {}
        other => panic!("{:?}", other.map(|_| ())),
    }
    let written = unhex(WRONG_HOST_CLIENT);
    let last = records(&written).pop().unwrap();
    assert_eq!((written[last.0], last.1), (23, 5 + 2 + 1 + 16));
}

#[test]
fn other_client_randomness_cannot_read_the_server() {
    // With other randomness the transcript differs, so the handshake keys differ and the
    // recorded server's first protected record cannot be opened.
    let store = store();
    let config = Config {
        store: &store,
        alpn: &["http/1.1"],
    };
    let run = |e: &Entropy| {
        let mock = Mock::new(unhex(ECDSA_SERVER), usize::MAX);
        TlsStream::connect_with(mock, "tls.test", &config, NOW, e).map(|_| ())
    };
    let mut e = entropy();
    e.key[1] ^= 1;
    assert!(matches!(run(&e), Err(TlsError::BadRecordMac)));
    let mut e = entropy();
    e.random[0] ^= 1;
    assert!(matches!(run(&e), Err(TlsError::BadRecordMac)));
    let mut e = entropy();
    e.session_id[0] ^= 1;
    assert!(matches!(run(&e), Err(TlsError::Protocol(_)))); // not echoed
    // The low three bits of the X25519 key are cleared by clamping (RFC 7748), so this
    // is the same key, and the same handshake.
    let mut e = entropy();
    e.key[0] ^= 1;
    assert!(run(&e).is_ok());
}

#[test]
fn rfc_8448_key_schedule() {
    // RFC 8448, section 3. Its suite is AES-128-GCM, but the SHA-256 schedule, the
    // transcript, HKDF-Expand-Label and the Finished MAC are the same for ChaCha20.
    let key = |s: &str| -> [u8; 32] { unhex(s).try_into().unwrap() };
    let shared =
        exo_x25519::shared_secret(&key(rfc8448::CLIENT_PRIVATE), &key(rfc8448::SERVER_PUBLIC))
            .unwrap();
    assert_eq!(shared.to_vec(), unhex(rfc8448::SHARED));
    let mut t = Transcript::new();
    t.add(&unhex(rfc8448::CLIENT_HELLO));
    t.add(&unhex(rfc8448::SERVER_HELLO));
    let schedule = Schedule::new(&shared);
    let (c_hs, s_hs) = schedule.handshake_traffic(&t.current());
    assert_eq!(c_hs.to_vec(), unhex(rfc8448::C_HS_TRAFFIC));
    assert_eq!(s_hs.to_vec(), unhex(rfc8448::S_HS_TRAFFIC));
    let mut k16 = [0u8; 16];
    keys::expand_label(&s_hs, b"key", &[], &mut k16);
    assert_eq!(k16.to_vec(), unhex(rfc8448::S_HS_KEY_16));
    let mut iv = [0u8; 12];
    keys::expand_label(&s_hs, b"iv", &[], &mut iv);
    assert_eq!(iv.to_vec(), unhex(rfc8448::S_HS_IV));
    t.add(&unhex(rfc8448::ENCRYPTED_EXTENSIONS));
    t.add(&unhex(rfc8448::CERTIFICATE));
    t.add(&unhex(rfc8448::CERTIFICATE_VERIFY));
    let finished = unhex(rfc8448::SERVER_FINISHED);
    assert_eq!(
        keys::finished_mac(&s_hs, &t.current()).to_vec(),
        finished[4..].to_vec()
    );
    t.add(&finished);
    let (c_ap, s_ap) = schedule.application_traffic(&t.current());
    assert_eq!(c_ap.to_vec(), unhex(rfc8448::C_AP_TRAFFIC));
    assert_eq!(s_ap.to_vec(), unhex(rfc8448::S_AP_TRAFFIC));
    // The RFC's messages parse as this crate reads them, as far as they go: the server
    // chose AES-128-GCM, which is refused, and its Certificate is read.
    let sh = unhex(rfc8448::SERVER_HELLO);
    let mut id = [0u8; 32];
    id.copy_from_slice(&[0; 32]);
    assert!(matches!(
        hs::server_hello(&sh[4..], &id),
        Err(TlsError::Protocol(_))
    ));
    let certificate = unhex(rfc8448::CERTIFICATE);
    assert_eq!(hs::certificate(&certificate[4..]).unwrap().len(), 1);
    let ee = unhex(rfc8448::ENCRYPTED_EXTENSIONS);
    // Its EncryptedExtensions answers with record_size_limit (28), which was not offered.
    assert!(hs::encrypted_extensions(&ee[4..], true, &[]).is_err());
    let cv = unhex(rfc8448::CERTIFICATE_VERIFY);
    let (scheme, signature) = hs::certificate_verify(&cv[4..]).unwrap();
    assert_eq!((scheme, signature.len()), (hs::RSA_PSS_RSAE_SHA256, 128));
}

#[test]
fn records_seal_and_open() {
    let secret = [7u8; 32];
    let mut writer = Keys::new(&secret);
    let mut reader = Keys::new(&secret);
    for (kind, data) in [
        (23u8, &b"hello"[..]),
        (22, &[1, 2, 3][..]),
        (21, &[1, 0][..]),
        (23, &[][..]),
    ] {
        let sealed = writer.seal(kind, data).unwrap();
        assert_eq!(&sealed[..3], &[23, 3, 3]);
        assert_eq!(sealed.len(), 5 + data.len() + 1 + 16);
        let r = record::read_record(&mut &sealed[..]).unwrap().unwrap();
        assert_eq!(reader.open(r).unwrap(), (kind, data.to_vec()));
    }
    // The largest record, and one byte more.
    let big = vec![0x55u8; record::MAX_PLAINTEXT];
    let sealed = writer.seal(23, &big).unwrap();
    let r = record::read_record(&mut &sealed[..]).unwrap().unwrap();
    assert_eq!(reader.open(r).unwrap().1, big);
    assert!(
        writer
            .seal(23, &vec![0u8; record::MAX_PLAINTEXT + 1])
            .is_err()
    );
    // Out of order: the nonce follows the sequence number.
    let first = writer.seal(23, b"one").unwrap();
    let second = writer.seal(23, b"two").unwrap();
    let r = record::read_record(&mut &second[..]).unwrap().unwrap();
    assert!(matches!(reader.open(r), Err(TlsError::BadRecordMac)));
    let _ = first;
}

/// A protected record built by hand: `inner` is TLSInnerPlaintext (content, type,
/// zeros), sealed under the key and nonce of a fresh `Keys` for `secret`.
fn hand_record(secret: &[u8; 32], inner: &[u8]) -> Record {
    let mut k = Keys::new(secret);
    // seal() appends the type byte; seal the inner bytes minus their last one with the
    // last one as the type.
    let (body, kind) = inner.split_at(inner.len() - 1);
    let sealed = k.seal(kind[0], body).unwrap();
    record::read_record(&mut &sealed[..]).unwrap().unwrap()
}

#[test]
fn records_that_break_the_rules_are_refused() {
    let secret = [9u8; 32];
    // Padding is stripped; content type 0 with only zeros is refused.
    let r = hand_record(&secret, &[b'h', b'i', 23, 0, 0, 0, 0]);
    assert_eq!(Keys::new(&secret).open(r).unwrap(), (23, b"hi".to_vec()));
    let r = hand_record(&secret, &[0, 0, 22, 0]);
    assert_eq!(Keys::new(&secret).open(r).unwrap(), (22, vec![0, 0]));
    let r = hand_record(&secret, &[0, 0, 0]);
    assert!(Keys::new(&secret).open(r).is_err());
    // A changed header (the additional data) or body.
    let mut sealed = Keys::new(&secret).seal(23, b"data").unwrap();
    sealed[2] ^= 1;
    let r = record::read_record(&mut &sealed[..]).unwrap().unwrap();
    assert!(matches!(
        Keys::new(&secret).open(r),
        Err(TlsError::BadRecordMac)
    ));
    // Too short to hold a tag and a type; an unprotected type after keys.
    let short = Record {
        content_type: 23,
        header: [23, 3, 3, 0, 16],
        body: vec![0; 16],
    };
    assert!(Keys::new(&secret).open(short).is_err());
    let plain = Record {
        content_type: 22,
        header: [22, 3, 3, 0, 20],
        body: vec![0; 20],
    };
    assert!(Keys::new(&secret).open(plain).is_err());
    // Lengths over the limits, an empty plaintext record, and ends inside a record.
    assert!(record::read_record(&mut &[23, 3, 3, 0x41, 0x01][..]).is_err());
    assert!(record::read_record(&mut &[22, 3, 3, 0x40, 0x01][..]).is_err());
    assert!(record::read_record(&mut &[22, 3, 3, 0, 0][..]).is_err());
    assert!(matches!(
        record::read_record(&mut &[22, 3][..]),
        Err(TlsError::Truncated)
    ));
    assert!(matches!(
        record::read_record(&mut &[22, 3, 3, 0, 2, 1][..]),
        Err(TlsError::Truncated)
    ));
    assert!(matches!(record::read_record(&mut &[][..]), Ok(None)));
}

/// A ServerHello body with these parts.
fn server_hello(version: u16, random: [u8; 32], echo: &[u8], suite: u16, exts: &[u8]) -> Vec<u8> {
    let mut b = version.to_be_bytes().to_vec();
    b.extend_from_slice(&random);
    b.push(echo.len() as u8);
    b.extend_from_slice(echo);
    b.extend_from_slice(&suite.to_be_bytes());
    b.push(0);
    b.extend_from_slice(&(exts.len() as u16).to_be_bytes());
    b.extend_from_slice(exts);
    b
}

fn ext(kind: u16, body: &[u8]) -> Vec<u8> {
    let mut v = kind.to_be_bytes().to_vec();
    v.extend_from_slice(&(body.len() as u16).to_be_bytes());
    v.extend_from_slice(body);
    v
}

#[test]
fn server_hellos_are_read_strictly() {
    let id = [0x80u8; 32];
    let key = [9u8; 32];
    let versions = ext(43, &[3, 4]);
    let mut share_body = vec![0, 0x1d, 0, 32];
    share_body.extend_from_slice(&key);
    let share = ext(51, &share_body);
    let good = [versions.clone(), share.clone()].concat();
    let sh = |random: [u8; 32], echo: &[u8], suite: u16, exts: &[u8]| {
        hs::server_hello(&server_hello(0x0303, random, echo, suite, exts), &id)
    };
    assert_eq!(sh([1; 32], &id, 0x1303, &good).unwrap(), key);
    assert_eq!(
        sh(
            [1; 32],
            &id,
            0x1303,
            &[share.clone(), versions.clone()].concat()
        )
        .unwrap(),
        key
    );
    let unsupported = |r: Result<[u8; 32], TlsError>| matches!(r, Err(TlsError::Unsupported(_)));
    let protocol = |r: Result<[u8; 32], TlsError>| matches!(r, Err(TlsError::Protocol(_)));
    // HelloRetryRequest, TLS 1.2 (no supported_versions) and a wrong version.
    let mut retry = [0u8; 32];
    retry.copy_from_slice(&exo_hash::sha256(b"HelloRetryRequest"));
    assert!(unsupported(sh(retry, &id, 0x1303, &good)));
    assert!(unsupported(sh([1; 32], &id, 0x1303, &share)));
    assert!(unsupported(sh(
        [1; 32],
        &id,
        0x1303,
        &[ext(43, &[3, 3]), share.clone()].concat()
    )));
    assert!(unsupported(hs::server_hello(
        &server_hello(0x0302, [1; 32], &id, 0x1303, &good),
        &id
    )));
    // Another session id, suite, group or key length; extensions not offered, repeated,
    // or missing; trailing bytes.
    assert!(protocol(sh([1; 32], &[0x80; 31], 0x1303, &good)));
    assert!(protocol(sh([1; 32], &id, 0x1301, &good)));
    let mut p256 = share_body.clone();
    p256[1] = 0x17;
    assert!(protocol(sh(
        [1; 32],
        &id,
        0x1303,
        &[versions.clone(), ext(51, &p256)].concat()
    )));
    assert!(protocol(sh(
        [1; 32],
        &id,
        0x1303,
        &[versions.clone(), ext(51, &share_body[..35])].concat()
    )));
    assert!(protocol(sh(
        [1; 32],
        &id,
        0x1303,
        &[good.clone(), ext(0, &[])].concat()
    )));
    assert!(protocol(sh(
        [1; 32],
        &id,
        0x1303,
        &[good.clone(), versions.clone()].concat()
    )));
    assert!(protocol(sh([1; 32], &id, 0x1303, &versions)));
    let mut trailing = server_hello(0x0303, [1; 32], &id, 0x1303, &good);
    trailing.push(0);
    assert!(protocol(hs::server_hello(&trailing, &id)));
    let short = server_hello(0x0303, [1; 32], &id, 0x1303, &good);
    let mut n = 0;
    while n < short.len() {
        assert!(hs::server_hello(&short[..n], &id).is_err());
        n += 1;
    }
}

#[test]
fn encrypted_extensions_hold_only_what_was_offered() {
    let list = |exts: &[Vec<u8>]| {
        let body = exts.concat();
        let mut v = (body.len() as u16).to_be_bytes().to_vec();
        v.extend_from_slice(&body);
        v
    };
    let alpn = |name: &[u8]| {
        let mut names = vec![name.len() as u8];
        names.extend_from_slice(name);
        let mut body = (names.len() as u16).to_be_bytes().to_vec();
        body.extend_from_slice(&names);
        ext(16, &body)
    };
    let offered = ["http/1.1"];
    assert_eq!(
        hs::encrypted_extensions(&list(&[]), true, &offered).unwrap(),
        None
    );
    assert_eq!(
        hs::encrypted_extensions(
            &list(&[ext(0, &[]), ext(10, &[0, 2, 0, 0x1d]), alpn(b"http/1.1")]),
            true,
            &offered
        )
        .unwrap(),
        Some(b"http/1.1".to_vec())
    );
    let refused = |exts: &[Vec<u8>], sni_sent: bool, alpn: &[&str]| {
        hs::encrypted_extensions(&list(exts), sni_sent, alpn).is_err()
    };
    assert!(refused(&[alpn(b"h2")], true, &offered));
    assert!(refused(&[alpn(b"http/1.1")], true, &[]));
    assert!(refused(&[ext(0, &[0])], true, &offered));
    assert!(refused(&[ext(28, &[0x40, 1])], true, &offered));
    assert!(refused(&[ext(0, &[]), ext(0, &[])], true, &offered));
    // server_name answers only a server_name that was sent (none is for an IP address).
    assert!(refused(&[ext(0, &[])], false, &offered));
}

#[test]
fn the_client_hello_offers_one_suite_one_group_and_tls_1_3() {
    let e = entropy();
    let share = exo_x25519::public_key(&e.key);
    let h = |name: Option<&str>| {
        hs::client_hello(&hs::Hello {
            random: &e.random,
            session_id: &e.session_id,
            key_share: &share,
            server_name: name,
            alpn: &["http/1.1"],
        })
    };
    let with = h(Some("tls.test"));
    // The recorded ClientHello is this message in a record.
    assert_eq!(&unhex(ECDSA_CLIENT)[5..5 + with.len()], &with[..]);
    let has = |m: &[u8], needle: &[u8]| m.windows(needle.len()).any(|w| w == needle);
    assert!(has(&with, &[0, 2, 0x13, 0x03, 1, 0])); // one suite, null compression
    assert!(has(&with, &[0, 43, 0, 3, 2, 3, 4])); // supported_versions: TLS 1.3
    assert!(has(&with, &[0, 10, 0, 4, 0, 2, 0, 0x1d])); // supported_groups: X25519
    assert!(has(&with, b"\x00\x00\x00\x0d\x00\x0b\x00\x00\x08tls.test"));
    let without = h(None);
    assert!(!has(&without, b"tls.test"));
    assert_eq!(with.len() - without.len(), 17);
}

#[test]
fn certificate_verify_schemes_must_fit_the_key() {
    let root = unhex(ROOT);
    let p256 = exo_x509::parse(&root).unwrap().public_key;
    assert_eq!(
        verify_algorithm(hs::ECDSA_P256_SHA256, &p256).unwrap(),
        SignatureAlgorithm::EcdsaSha256
    );
    for scheme in [
        hs::ECDSA_P384_SHA384,
        hs::RSA_PSS_RSAE_SHA256,
        0x0401,
        0x0201,
        0x0807,
        0,
    ] {
        assert!(verify_algorithm(scheme, &p256).is_err(), "{scheme:04x}");
    }
    let rsa = PublicKeyInfo::Rsa {
        n: &[0xc5; 256],
        e: &[1, 0, 1],
    };
    assert_eq!(
        verify_algorithm(hs::RSA_PSS_RSAE_SHA384, &rsa).unwrap(),
        SignatureAlgorithm::RsaPssSha384
    );
    assert!(verify_algorithm(0x0401, &rsa).is_err()); // PKCS #1 v1.5 is not for TLS 1.3
    assert!(verify_algorithm(hs::ECDSA_P256_SHA256, &rsa).is_err());
    assert!(verify_algorithm(hs::RSA_PSS_RSAE_SHA256, &PublicKeyInfo::Unsupported).is_err());
}

#[test]
fn post_handshake_messages_and_alerts() {
    assert!(!hs::key_update(&[0]).unwrap());
    assert!(hs::key_update(&[1]).unwrap());
    for bad in [&[][..], &[2][..], &[0, 0][..]] {
        assert!(hs::key_update(bad).is_err());
    }
    assert!(matches!(alert_error(&[2, 40]), TlsError::Alert(40)));
    assert!(matches!(alert_error(&[2]), TlsError::Protocol(_)));
    assert_eq!(alert_name(40), "handshake_failure");
    assert_eq!(alert_for(&TlsError::BadFinished), Some(51));
    assert_eq!(
        alert_for(&TlsError::Certificate(exo_trust::TrustError::UnknownIssuer)),
        Some(48)
    );
    assert_eq!(alert_for(&TlsError::Truncated), None);
    // The next traffic secret is HKDF-Expand-Label(secret, "traffic upd", "", 32).
    let mut expected = [0u8; 32];
    keys::expand_label(&[3u8; 32], b"traffic upd", &[], &mut expected);
    assert_eq!(keys::next_traffic_secret(&[3u8; 32]), expected);
}

#[test]
fn certificate_requests_and_entries_hold_only_what_fits() {
    let sig_algs = ext(13, &[0, 2, 0x04, 0x03]);
    let request = |context: &[u8], exts: &[u8]| {
        let mut b = vec![context.len() as u8];
        b.extend_from_slice(context);
        b.extend_from_slice(&(exts.len() as u16).to_be_bytes());
        b.extend_from_slice(exts);
        b
    };
    assert!(hs::certificate_request(&request(&[], &sig_algs)).is_ok());
    // A context (only for post-handshake authentication), no signature_algorithms, no
    // extensions at all, a repeated one, trailing bytes.
    assert!(hs::certificate_request(&request(&[7], &sig_algs)).is_err());
    assert!(hs::certificate_request(&request(&[], &ext(0, &[]))).is_err());
    assert!(hs::certificate_request(&request(&[], &[])).is_err());
    assert!(
        hs::certificate_request(&request(
            &[],
            &[sig_algs.clone(), sig_algs.clone()].concat()
        ))
        .is_err()
    );
    let mut trailing = request(&[], &sig_algs);
    trailing.push(0);
    assert!(hs::certificate_request(&trailing).is_err());
    assert_eq!(hs::empty_certificate(), [11, 0, 0, 4, 0, 0, 0, 0]);
    // A Certificate entry with an extension (an unrequested OCSP response) is refused.
    let entry = |exts: &[u8]| {
        let der = [0x30u8, 0];
        let mut e = vec![0, 0, der.len() as u8];
        e.extend_from_slice(&der);
        e.extend_from_slice(&(exts.len() as u16).to_be_bytes());
        e.extend_from_slice(exts);
        let mut b = vec![0, 0, 0, e.len() as u8];
        b.extend_from_slice(&e);
        b
    };
    assert_eq!(hs::certificate(&entry(&[])).unwrap(), [&[0x30u8, 0][..]]);
    assert!(hs::certificate(&entry(&ext(5, &[1, 0, 0, 1, 0]))).is_err());
}

/// A handshake in progress over a stream that serves `input`, before any keys.
fn handshake_reading(mock: &mut Mock) -> Handshake<'_, Mock> {
    Handshake {
        stream: mock,
        transcript: Transcript::new(),
        buffer: Vec::new(),
        read_keys: None,
        ccs_dropped: 0,
    }
}

#[test]
fn change_cipher_spec_is_dropped_only_between_messages() {
    let ccs = plain_record(CHANGE_CIPHER_SPEC, 0x0303, &[1]);
    let message = hs::message(hs::ENCRYPTED_EXTENSIONS, &[0, 0]);
    // Up to MAX_CCS of them, before and between whole messages, are dropped.
    let mut input = ccs.repeat(MAX_CCS - 1);
    input.extend_from_slice(&plain_record(HANDSHAKE, 0x0303, &message));
    input.extend_from_slice(&ccs);
    input.extend_from_slice(&plain_record(HANDSHAKE, 0x0303, &message));
    let mut mock = Mock::new(input, usize::MAX);
    let mut h = handshake_reading(&mut mock);
    assert_eq!(h.next_message().unwrap().1, message);
    assert_eq!(h.next_message().unwrap().1, message);
    // One more is refused.
    let mut input = ccs.repeat(MAX_CCS + 1);
    input.extend_from_slice(&plain_record(HANDSHAKE, 0x0303, &message));
    let mut mock = Mock::new(input, usize::MAX);
    assert!(matches!(
        handshake_reading(&mut mock).next_message(),
        Err(TlsError::Protocol(_))
    ));
    // Between two records of one message (section 5.1), or with a byte other than 1.
    let mut input = plain_record(HANDSHAKE, 0x0303, &message[..3]);
    input.extend_from_slice(&ccs);
    input.extend_from_slice(&plain_record(HANDSHAKE, 0x0303, &message[3..]));
    let mut mock = Mock::new(input, usize::MAX);
    assert!(matches!(
        handshake_reading(&mut mock).next_message(),
        Err(TlsError::Protocol(_))
    ));
    let mut input = plain_record(CHANGE_CIPHER_SPEC, 0x0303, &[2]);
    input.extend_from_slice(&plain_record(HANDSHAKE, 0x0303, &message));
    let mut mock = Mock::new(input, usize::MAX);
    assert!(handshake_reading(&mut mock).next_message().is_err());
    // Without the CCS, the split message is put back together.
    let mut input = plain_record(HANDSHAKE, 0x0303, &message[..3]);
    input.extend_from_slice(&plain_record(HANDSHAKE, 0x0303, &message[3..]));
    let mut mock = Mock::new(input, usize::MAX);
    assert_eq!(
        handshake_reading(&mut mock).next_message().unwrap().1,
        message
    );
}

/// A connection after its handshake, with these traffic secrets, over a stream that
/// serves `input`.
fn connected(input: Vec<u8>, read: &keys::Secret, write: &keys::Secret) -> TlsStream<Mock> {
    TlsStream {
        stream: Mock::new(input, usize::MAX),
        read_keys: Keys::new(read),
        write_keys: Keys::new(write),
        read_secret: *read,
        write_secret: *write,
        pending: Vec::new(),
        pending_at: 0,
        post_handshake: Vec::new(),
        alpn: None,
        closed: false,
        failed: false,
    }
}

/// Everything `tls` reads up to close_notify, or the error.
fn read_to_end(tls: &mut TlsStream<Mock>) -> std::io::Result<Vec<u8>> {
    let mut out = Vec::new();
    tls.read_to_end(&mut out)?;
    Ok(out)
}

#[test]
fn key_update_changes_the_keys_at_a_record_boundary() {
    let (read, write) = ([5u8; 32], [6u8; 32]);
    let next_read = keys::next_traffic_secret(&read);
    let next_write = keys::next_traffic_secret(&write);
    let ticket = hs::message(hs::NEW_SESSION_TICKET, &[0; 13]);
    let update = |requested: u8| hs::message(hs::KEY_UPDATE, &[requested]);
    for requested in [0u8, 1] {
        // A NewSessionTicket and data under the first keys, the server's KeyUpdate, then
        // data and close_notify under the next ones.
        let mut old = Keys::new(&read);
        let mut new = Keys::new(&next_read);
        let mut input = old.seal(HANDSHAKE, &ticket).unwrap();
        input.extend_from_slice(&old.seal(APPLICATION_DATA, b"before ").unwrap());
        input.extend_from_slice(&old.seal(HANDSHAKE, &update(requested)).unwrap());
        input.extend_from_slice(&new.seal(APPLICATION_DATA, b"after").unwrap());
        input.extend_from_slice(&new.seal(ALERT, &[1, 0]).unwrap());
        let mut tls = connected(input, &read, &write);
        assert_eq!(read_to_end(&mut tls).unwrap(), b"before after");
        tls.write_all(b"x").unwrap();
        // Asked to, the client answers with its own KeyUpdate (not requesting one) under
        // its old keys, and writes under its next ones from then on.
        let mut old_w = Keys::new(&write);
        let mut expected = Vec::new();
        if requested == 1 {
            expected.extend_from_slice(&old_w.seal(HANDSHAKE, &update(0)).unwrap());
            let mut new_w = Keys::new(&next_write);
            expected.extend_from_slice(&new_w.seal(APPLICATION_DATA, b"x").unwrap());
        } else {
            expected.extend_from_slice(&old_w.seal(APPLICATION_DATA, b"x").unwrap());
        }
        assert_eq!(tls.get_ref().output, expected);
    }
    // Data under the old keys after a KeyUpdate fails its tag.
    let mut old = Keys::new(&read);
    let mut input = old.seal(HANDSHAKE, &update(0)).unwrap();
    input.extend_from_slice(&old.seal(APPLICATION_DATA, b"stale").unwrap());
    assert!(matches!(
        connected(input, &read, &write).fill(),
        Err(TlsError::BadRecordMac)
    ));
    // A KeyUpdate with more handshake bytes after it in its record (a key change inside
    // a record), or split before data, is refused; a failed connection stays failed.
    let mut old = Keys::new(&read);
    let mut inner = update(0);
    inner.extend_from_slice(&ticket[..2]);
    let input = old.seal(HANDSHAKE, &inner).unwrap();
    let mut tls = connected(input, &read, &write);
    assert!(read_to_end(&mut tls).is_err());
    assert!(tls.write_all(b"x").is_err());
    let mut old = Keys::new(&read);
    let mut input = old.seal(HANDSHAKE, &update(0)[..2]).unwrap();
    input.extend_from_slice(&old.seal(APPLICATION_DATA, b"data").unwrap());
    assert!(read_to_end(&mut connected(input, &read, &write)).is_err());
}
