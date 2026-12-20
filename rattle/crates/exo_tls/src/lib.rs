//! exo_tls: a TLS 1.3 client (RFC 8446) for the in-process git transport (issue #7).
//!
//! One cipher suite (TLS_CHACHA20_POLY1305_SHA256) and one group (X25519), which run in
//! constant time as plain code. The server is authenticated with `exo_trust` (chain and
//! host name) and its CertificateVerify with `exo_x509`: ECDSA P-256/SHA-256, ECDSA
//! P-384/SHA-384 or RSA-PSS with SHA-256/384/512. No resumption, no 0-RTT, no client
//! certificate (a CertificateRequest is answered with an empty Certificate), no
//! HelloRetryRequest (refused with a clear error: the server wants another group).
//!
//! Every failure is fatal and leaves the stream unusable; the client then sends the
//! server a fatal alert when it can. An end of stream without close_notify is an error,
//! so a truncated response is never taken for a whole one.

mod handshake;
mod keys;
mod record;

use exo_ecdsa::Curve;
use exo_trust::{TrustError, TrustStore};
use exo_x509::{PublicKeyInfo, SignatureAlgorithm};
use handshake as hs;
use keys::{Schedule, Transcript};
use record::{
    ALERT, APPLICATION_DATA, CHANGE_CIPHER_SPEC, HANDSHAKE, Keys, MAX_PLAINTEXT, plain_record,
    read_record,
};
use std::io::{Read, Write};

pub use exo_trust;

/// Most bytes of one handshake message accepted (a long certificate chain fits).
const MAX_HANDSHAKE_MESSAGE: usize = 1 << 17;

/// Most ChangeCipherSpec records dropped in one handshake (a server sends at most one).
const MAX_CCS: usize = 8;

/// Why a connection failed.
#[derive(Debug)]
pub enum TlsError {
    /// Reading or writing the underlying stream failed.
    Io(std::io::Error),
    /// The stream ended without close_notify (in a record, during the handshake, or
    /// after it).
    Truncated,
    /// The server sent a fatal alert (RFC 8446, section 6).
    Alert(u8),
    /// The server broke the protocol: a malformed or unexpected message.
    Protocol(&'static str),
    /// The server asked for something this client does not do.
    Unsupported(&'static str),
    /// A record's tag did not verify.
    BadRecordMac,
    /// The server's chain is not trusted for the host.
    Certificate(TrustError),
    /// The server's CertificateVerify does not verify under its certificate's key.
    BadSignature,
    /// The server's Finished is wrong.
    BadFinished,
    /// No randomness could be read from /dev/urandom.
    NoRandom(std::io::Error),
    /// The host is neither a DNS name nor an IP address.
    BadHost,
}

impl std::fmt::Display for TlsError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            TlsError::Io(e) => write!(f, "TLS: {e}"),
            TlsError::Truncated => write!(f, "TLS: the connection ended without close_notify"),
            TlsError::Alert(a) => write!(f, "TLS: the server sent alert {a} ({})", alert_name(*a)),
            TlsError::Protocol(why) => write!(f, "TLS: protocol error: {why}"),
            TlsError::Unsupported(why) => write!(f, "TLS: unsupported: {why}"),
            TlsError::BadRecordMac => write!(f, "TLS: a record failed its integrity check"),
            TlsError::Certificate(e) => write!(f, "TLS: {e}"),
            TlsError::BadSignature => {
                write!(f, "TLS: the server's handshake signature does not verify")
            }
            TlsError::BadFinished => write!(f, "TLS: the server's Finished does not verify"),
            TlsError::NoRandom(e) => write!(f, "TLS: cannot read /dev/urandom: {e}"),
            TlsError::BadHost => write!(f, "TLS: the host is not a DNS name or an IP address"),
        }
    }
}

impl std::error::Error for TlsError {}

/// The names of the alerts a server is likely to send (section 6).
fn alert_name(code: u8) -> &'static str {
    match code {
        0 => "close_notify",
        10 => "unexpected_message",
        20 => "bad_record_mac",
        22 => "record_overflow",
        40 => "handshake_failure",
        42 => "bad_certificate",
        47 => "illegal_parameter",
        50 => "decode_error",
        51 => "decrypt_error",
        70 => "protocol_version",
        71 => "insufficient_security",
        80 => "internal_error",
        86 => "inappropriate_fallback",
        90 => "user_canceled",
        109 => "missing_extension",
        110 => "unsupported_extension",
        112 => "unrecognized_name",
        116 => "certificate_required",
        120 => "no_application_protocol",
        _ => "unknown",
    }
}

/// The alert the client sends for a failure, if any.
fn alert_for(e: &TlsError) -> Option<u8> {
    match e {
        TlsError::Io(_) | TlsError::Truncated | TlsError::Alert(_) | TlsError::NoRandom(_) => None,
        TlsError::BadHost => None,
        TlsError::Protocol(_) => Some(10),
        TlsError::Unsupported(_) => Some(40),
        TlsError::BadRecordMac => Some(20),
        TlsError::Certificate(TrustError::Expired)
        | TlsError::Certificate(TrustError::NotYetValid) => Some(45),
        TlsError::Certificate(TrustError::UnknownIssuer) => Some(48),
        TlsError::Certificate(_) => Some(42),
        TlsError::BadSignature | TlsError::BadFinished => Some(51),
    }
}

/// How a connection is made: the trust store and the ALPN protocols to offer.
pub struct Config<'a> {
    pub store: &'a TrustStore,
    pub alpn: &'a [&'a str],
}

/// Fresh randomness for one handshake: the client random, the legacy session id and the
/// X25519 private key.
pub struct Entropy {
    pub random: [u8; 32],
    pub session_id: [u8; 32],
    pub key: [u8; 32],
}

impl Entropy {
    /// 96 bytes from /dev/urandom.
    pub fn from_os() -> Result<Entropy, TlsError> {
        let mut bytes = [0u8; 96];
        let mut file = match std::fs::File::open("/dev/urandom") {
            Ok(f) => f,
            Err(e) => return Err(TlsError::NoRandom(e)),
        };
        if let Err(e) = file.read_exact(&mut bytes) {
            return Err(TlsError::NoRandom(e));
        }
        let mut out = Entropy {
            random: [0; 32],
            session_id: [0; 32],
            key: [0; 32],
        };
        out.random.copy_from_slice(&bytes[..32]);
        out.session_id.copy_from_slice(&bytes[32..64]);
        out.key.copy_from_slice(&bytes[64..]);
        Ok(out)
    }
}

/// The current Unix time in seconds, for certificate validity.
pub fn unix_now() -> i64 {
    match std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH) {
        Ok(d) => d.as_secs() as i64,
        Err(_) => 0,
    }
}

/// A TLS connection over `S`, after its handshake. Reads and writes application data.
pub struct TlsStream<S: Read + Write> {
    stream: S,
    read_keys: Keys,
    write_keys: Keys,
    read_secret: keys::Secret,
    write_secret: keys::Secret,
    /// Decrypted application data not yet returned by `read`.
    pending: Vec<u8>,
    pending_at: usize,
    /// Handshake bytes after the handshake (NewSessionTicket, KeyUpdate), not yet whole.
    post_handshake: Vec<u8>,
    alpn: Option<Vec<u8>>,
    /// close_notify was received: reads return 0 from now on.
    closed: bool,
    /// A fatal error happened: nothing more is read or written.
    failed: bool,
}

/// The handshake in progress: the stream, the transcript and the handshake bytes read
/// but not yet used.
struct Handshake<'a, S: Read + Write> {
    stream: &'a mut S,
    transcript: Transcript,
    buffer: Vec<u8>,
    read_keys: Option<Keys>,
    /// How many ChangeCipherSpec records were dropped (section 5).
    ccs_dropped: usize,
}

impl<S: Read + Write> Handshake<'_, S> {
    /// The next whole handshake message (header included), reading records as needed.
    fn next_message(&mut self) -> Result<(u8, Vec<u8>), TlsError> {
        loop {
            if self.buffer.len() >= 4 {
                let len = ((self.buffer[1] as usize) << 16)
                    | ((self.buffer[2] as usize) << 8)
                    | self.buffer[3] as usize;
                if len > MAX_HANDSHAKE_MESSAGE {
                    return Err(TlsError::Protocol("handshake message too long"));
                }
                if self.buffer.len() >= 4 + len {
                    let rest = self.buffer.split_off(4 + len);
                    let message = std::mem::replace(&mut self.buffer, rest);
                    return Ok((message[0], message));
                }
            }
            self.read_more()?;
        }
    }

    /// Reads one record into `buffer`.
    fn read_more(&mut self) -> Result<(), TlsError> {
        let record = match read_record(&mut *self.stream)? {
            Some(r) => r,
            None => return Err(TlsError::Truncated),
        };
        if record.content_type == CHANGE_CIPHER_SPEC {
            // Middlebox compatibility (section 5): an unprotected record of the byte 1,
            // before the server's Finished, is dropped. Not inside a handshake message
            // split across records (section 5.1), and at most MAX_CCS of them, so that a
            // server cannot keep the client reading them forever.
            if !self.buffer.is_empty() || record.body != [1] || self.ccs_dropped >= MAX_CCS {
                return Err(TlsError::Protocol("unexpected ChangeCipherSpec"));
            }
            self.ccs_dropped += 1;
            return Ok(());
        }
        let (content_type, data) = match self.read_keys.as_mut() {
            Some(k) => k.open(record)?,
            None => (record.content_type, record.body),
        };
        if content_type == ALERT {
            return Err(alert_error(&data));
        }
        if content_type != HANDSHAKE || data.is_empty() {
            return Err(TlsError::Protocol("unexpected record during the handshake"));
        }
        self.buffer.extend_from_slice(&data);
        Ok(())
    }

    /// Reads the next message, which must be of `kind`, and returns its body. Adds it to
    /// the transcript.
    fn expect(&mut self, kind: u8) -> Result<Vec<u8>, TlsError> {
        let (got, message) = self.next_message()?;
        if got != kind {
            return Err(TlsError::Protocol("unexpected handshake message"));
        }
        self.transcript.add(&message);
        Ok(message[4..].to_vec())
    }

    /// Keys change only at a message boundary (section 5.1).
    fn at_boundary(&self) -> Result<(), TlsError> {
        if self.buffer.is_empty() {
            Ok(())
        } else {
            Err(TlsError::Protocol("handshake message spans a key change"))
        }
    }
}

/// The error for an alert record's content.
fn alert_error(data: &[u8]) -> TlsError {
    if data.len() != 2 {
        return TlsError::Protocol("malformed alert");
    }
    TlsError::Alert(data[1])
}

/// The signature algorithm for a CertificateVerify scheme under the leaf's key. A P-256
/// scheme needs a P-256 key and a P-384 one a P-384 key (section 4.2.3); RSA-PSS needs an
/// RSA key. PKCS #1 v1.5 is never accepted here (section 4.4.3).
fn verify_algorithm(scheme: u16, key: &PublicKeyInfo) -> Result<SignatureAlgorithm, TlsError> {
    let curve = match key {
        PublicKeyInfo::Ec { curve, .. } => Some(*curve),
        _ => None,
    };
    let rsa = matches!(key, PublicKeyInfo::Rsa { .. });
    if scheme == hs::ECDSA_P256_SHA256 && curve == Some(Curve::P256) {
        Ok(SignatureAlgorithm::EcdsaSha256)
    } else if scheme == hs::ECDSA_P384_SHA384 && curve == Some(Curve::P384) {
        Ok(SignatureAlgorithm::EcdsaSha384)
    } else if scheme == hs::RSA_PSS_RSAE_SHA256 && rsa {
        Ok(SignatureAlgorithm::RsaPssSha256)
    } else if scheme == hs::RSA_PSS_RSAE_SHA384 && rsa {
        Ok(SignatureAlgorithm::RsaPssSha384)
    } else if scheme == hs::RSA_PSS_RSAE_SHA512 && rsa {
        Ok(SignatureAlgorithm::RsaPssSha512)
    } else {
        Err(TlsError::Protocol(
            "CertificateVerify scheme does not fit the key",
        ))
    }
}

impl<S: Read + Write> TlsStream<S> {
    /// Connects over `stream` to `host` (a DNS name or an IP address, as in the URL),
    /// with randomness from /dev/urandom and the system clock.
    pub fn connect(stream: S, host: &str, config: &Config) -> Result<TlsStream<S>, TlsError> {
        let entropy = Entropy::from_os()?;
        TlsStream::connect_with(stream, host, config, unix_now(), &entropy)
    }

    /// `connect` with the time and randomness given, for tests.
    pub fn connect_with(
        mut stream: S,
        host: &str,
        config: &Config,
        now: i64,
        entropy: &Entropy,
    ) -> Result<TlsStream<S>, TlsError> {
        let mut write_keys: Option<Keys> = None;
        match handshake(&mut stream, host, config, now, entropy, &mut write_keys) {
            Ok(done) => Ok(TlsStream {
                stream,
                read_keys: Keys::new(&done.server_secret),
                write_keys: Keys::new(&done.client_secret),
                read_secret: done.server_secret,
                write_secret: done.client_secret,
                pending: Vec::new(),
                pending_at: 0,
                post_handshake: Vec::new(),
                alpn: done.alpn,
                closed: false,
                failed: false,
            }),
            Err(e) => {
                send_alert(&mut stream, write_keys.as_mut(), &e);
                Err(e)
            }
        }
    }

    /// The ALPN protocol the server chose, if any.
    pub fn alpn(&self) -> Option<&[u8]> {
        self.alpn.as_deref()
    }

    /// The underlying stream.
    pub fn get_ref(&self) -> &S {
        &self.stream
    }

    /// Sends close_notify. Reading may go on until the server's close_notify.
    pub fn close(&mut self) -> std::io::Result<()> {
        if self.failed {
            return Ok(());
        }
        let record = match self.write_keys.seal(ALERT, &[1, 0]) {
            Ok(r) => r,
            Err(e) => return Err(io_error(e)),
        };
        self.stream.write_all(&record)?;
        self.stream.flush()
    }

    /// Fails the connection: an alert to the server if one fits, and no more use.
    fn fail(&mut self, e: TlsError) -> std::io::Error {
        self.failed = true;
        send_alert(&mut self.stream, Some(&mut self.write_keys), &e);
        io_error(e)
    }

    /// Handles the handshake messages after the handshake: NewSessionTicket (ignored,
    /// since there is no resumption) and KeyUpdate.
    fn post_handshake_messages(&mut self) -> Result<(), TlsError> {
        loop {
            if self.post_handshake.len() < 4 {
                return Ok(());
            }
            let b = &self.post_handshake;
            let len = ((b[1] as usize) << 16) | ((b[2] as usize) << 8) | b[3] as usize;
            if len > MAX_HANDSHAKE_MESSAGE {
                return Err(TlsError::Protocol("handshake message too long"));
            }
            if b.len() < 4 + len {
                return Ok(());
            }
            let rest = self.post_handshake.split_off(4 + len);
            let message = std::mem::replace(&mut self.post_handshake, rest);
            match message[0] {
                hs::NEW_SESSION_TICKET => {}
                hs::KEY_UPDATE => {
                    let requested = hs::key_update(&message[4..])?;
                    if !self.post_handshake.is_empty() {
                        return Err(TlsError::Protocol("handshake message spans a key change"));
                    }
                    self.read_secret = keys::next_traffic_secret(&self.read_secret);
                    self.read_keys = Keys::new(&self.read_secret);
                    if requested {
                        let update = hs::message(hs::KEY_UPDATE, &[0]);
                        let record = self.write_keys.seal(HANDSHAKE, &update)?;
                        if let Err(e) = self.stream.write_all(&record) {
                            return Err(TlsError::Io(e));
                        }
                        self.write_secret = keys::next_traffic_secret(&self.write_secret);
                        self.write_keys = Keys::new(&self.write_secret);
                    }
                }
                _ => return Err(TlsError::Protocol("unexpected handshake message")),
            }
        }
    }

    /// Reads records until there is application data, close_notify, or an error.
    fn fill(&mut self) -> Result<(), TlsError> {
        while self.pending_at == self.pending.len() && !self.closed {
            let record = match read_record(&mut self.stream)? {
                Some(r) => r,
                None => return Err(TlsError::Truncated),
            };
            let (content_type, data) = self.read_keys.open(record)?;
            match content_type {
                APPLICATION_DATA => {
                    if !self.post_handshake.is_empty() {
                        return Err(TlsError::Protocol("data inside a handshake message"));
                    }
                    self.pending = data;
                    self.pending_at = 0;
                }
                HANDSHAKE => {
                    if data.is_empty() {
                        return Err(TlsError::Protocol("empty handshake record"));
                    }
                    self.post_handshake.extend_from_slice(&data);
                    self.post_handshake_messages()?;
                }
                ALERT => {
                    // close_notify, whatever the (ignored) level byte says.
                    if data.len() == 2 && data[1] == 0 {
                        self.closed = true;
                    } else {
                        return Err(alert_error(&data));
                    }
                }
                _ => return Err(TlsError::Protocol("unexpected record type")),
            }
        }
        Ok(())
    }
}

impl<S: Read + Write> Read for TlsStream<S> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        if self.failed {
            return Err(std::io::Error::other("TLS: the connection has failed"));
        }
        if buf.is_empty() {
            return Ok(0);
        }
        if let Err(e) = self.fill() {
            return Err(self.fail(e));
        }
        if self.pending_at == self.pending.len() {
            return Ok(0); // close_notify
        }
        let n = std::cmp::min(buf.len(), self.pending.len() - self.pending_at);
        buf[..n].copy_from_slice(&self.pending[self.pending_at..self.pending_at + n]);
        self.pending_at += n;
        Ok(n)
    }
}

impl<S: Read + Write> Write for TlsStream<S> {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        if self.failed {
            return Err(std::io::Error::other("TLS: the connection has failed"));
        }
        let n = std::cmp::min(buf.len(), MAX_PLAINTEXT);
        let record = match self.write_keys.seal(APPLICATION_DATA, &buf[..n]) {
            Ok(r) => r,
            Err(e) => return Err(self.fail(e)),
        };
        self.stream.write_all(&record)?;
        Ok(n)
    }

    fn flush(&mut self) -> std::io::Result<()> {
        self.stream.flush()
    }
}

fn io_error(e: TlsError) -> std::io::Error {
    match e {
        TlsError::Io(e) => e,
        TlsError::Truncated => {
            std::io::Error::new(std::io::ErrorKind::UnexpectedEof, TlsError::Truncated)
        }
        other => std::io::Error::new(std::io::ErrorKind::InvalidData, other),
    }
}

/// Sends a fatal alert for `e`, protected if keys are set; errors are ignored, since
/// the connection is failing anyway.
fn send_alert<S: Write>(stream: &mut S, keys: Option<&mut Keys>, e: &TlsError) {
    let code = match alert_for(e) {
        Some(c) => c,
        None => return,
    };
    let record = match keys {
        Some(k) => match k.seal(ALERT, &[2, code]) {
            Ok(r) => r,
            Err(_) => return,
        },
        None => plain_record(ALERT, 0x0303, &[2, code]),
    };
    let _ = stream.write_all(&record);
    let _ = stream.flush();
}

/// What a finished handshake leaves.
struct Done {
    client_secret: keys::Secret,
    server_secret: keys::Secret,
    alpn: Option<Vec<u8>>,
}

/// The whole handshake (section 2, figure 1, without PSK). `write_keys` holds the
/// client's handshake keys once they exist, so that a failure can be alerted under them.
fn handshake<S: Read + Write>(
    stream: &mut S,
    host: &str,
    config: &Config,
    now: i64,
    entropy: &Entropy,
    write_keys: &mut Option<Keys>,
) -> Result<Done, TlsError> {
    let server_name = match exo_trust::parse_host(host) {
        Some(exo_trust::Host::Dns(name)) => Some(name.trim_end_matches('.').to_string()),
        Some(exo_trust::Host::Ip(_)) => None,
        None => return Err(TlsError::BadHost),
    };
    let key_share = exo_x25519::public_key(&entropy.key);
    let hello = hs::client_hello(&hs::Hello {
        random: &entropy.random,
        session_id: &entropy.session_id,
        key_share: &key_share,
        server_name: server_name.as_deref(),
        alpn: config.alpn,
    });
    if let Err(e) = stream.write_all(&plain_record(HANDSHAKE, 0x0301, &hello)) {
        return Err(TlsError::Io(e));
    }
    if let Err(e) = stream.flush() {
        return Err(TlsError::Io(e));
    }

    let mut h = Handshake {
        stream,
        transcript: Transcript::new(),
        buffer: Vec::new(),
        read_keys: None,
        ccs_dropped: 0,
    };
    h.transcript.add(&hello);
    let server_hello = h.expect(hs::SERVER_HELLO)?;
    let server_key = hs::server_hello(&server_hello, &entropy.session_id)?;
    h.at_boundary()?;
    let shared = match exo_x25519::shared_secret(&entropy.key, &server_key) {
        Ok(s) => s,
        Err(_) => return Err(TlsError::Protocol("server's X25519 key is of small order")),
    };
    let schedule = Schedule::new(&shared);
    let (client_hs, server_hs) = schedule.handshake_traffic(&h.transcript.current());
    h.read_keys = Some(Keys::new(&server_hs));
    *write_keys = Some(Keys::new(&client_hs));

    let extensions = h.expect(hs::ENCRYPTED_EXTENSIONS)?;
    let alpn = hs::encrypted_extensions(&extensions, server_name.is_some(), config.alpn)?;

    let mut next = h.next_message()?;
    let mut requested = false;
    if next.0 == hs::CERTIFICATE_REQUEST {
        h.transcript.add(&next.1);
        hs::certificate_request(&next.1[4..])?;
        requested = true;
        next = h.next_message()?;
    }
    let message = next.1;
    if next.0 != hs::CERTIFICATE {
        return Err(TlsError::Protocol("unexpected handshake message"));
    }
    h.transcript.add(&message);
    let chain = hs::certificate(&message[4..])?;
    if let Err(e) = exo_trust::verify_server(config.store, &chain, host, now) {
        return Err(TlsError::Certificate(e));
    }
    let leaf = match exo_x509::parse(chain[0]) {
        Ok(c) => c,
        Err(e) => return Err(TlsError::Certificate(TrustError::BadCertificate(e))),
    };

    let signed_hash = h.transcript.current();
    let verify = h.expect(hs::CERTIFICATE_VERIFY)?;
    let (scheme, signature) = hs::certificate_verify(&verify)?;
    let algorithm = verify_algorithm(scheme, &leaf.public_key)?;
    let content = hs::verify_content(&signed_hash);
    match exo_x509::verify_signature(algorithm, &leaf.public_key, &content, signature) {
        Ok(()) => {}
        Err(_) => return Err(TlsError::BadSignature),
    }

    let finished_hash = h.transcript.current();
    let finished = h.expect(hs::FINISHED)?;
    let expected = keys::finished_mac(&server_hs, &finished_hash);
    if !exo_hash::ct_eq(&finished, &expected) {
        return Err(TlsError::BadFinished);
    }
    h.at_boundary()?;
    let (client_ap, server_ap) = schedule.application_traffic(&h.transcript.current());

    // The client's flight: ChangeCipherSpec for middleboxes (appendix D.4), then, if
    // asked, an empty Certificate, then Finished, under the handshake keys.
    let mut flight = plain_record(CHANGE_CIPHER_SPEC, 0x0303, &[1]);
    let keys = match write_keys.as_mut() {
        Some(k) => k,
        None => return Err(TlsError::Protocol("no handshake keys")),
    };
    if requested {
        let certificate = hs::empty_certificate();
        h.transcript.add(&certificate);
        flight.extend_from_slice(&keys.seal(HANDSHAKE, &certificate)?);
    }
    let mac = keys::finished_mac(&client_hs, &h.transcript.current());
    flight.extend_from_slice(&keys.seal(HANDSHAKE, &hs::message(hs::FINISHED, &mac))?);
    if let Err(e) = h.stream.write_all(&flight) {
        return Err(TlsError::Io(e));
    }
    if let Err(e) = h.stream.flush() {
        return Err(TlsError::Io(e));
    }
    Ok(Done {
        client_secret: client_ap,
        server_secret: server_ap,
        alpn,
    })
}

#[cfg(test)]
mod tests;
