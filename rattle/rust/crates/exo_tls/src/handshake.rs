//! Handshake messages (RFC 8446, section 4): the ClientHello written, the server's
//! messages read. Every length is checked against what is left.

use crate::TlsError;

pub const CLIENT_HELLO: u8 = 1;
pub const SERVER_HELLO: u8 = 2;
pub const NEW_SESSION_TICKET: u8 = 4;
pub const ENCRYPTED_EXTENSIONS: u8 = 8;
pub const CERTIFICATE: u8 = 11;
pub const CERTIFICATE_REQUEST: u8 = 13;
pub const CERTIFICATE_VERIFY: u8 = 15;
pub const FINISHED: u8 = 20;
pub const KEY_UPDATE: u8 = 24;

const TLS13: u16 = 0x0304;
const LEGACY_VERSION: u16 = 0x0303;
pub const CHACHA20_POLY1305_SHA256: u16 = 0x1303;
pub const X25519: u16 = 0x001d;

const EXT_SERVER_NAME: u16 = 0;
const EXT_SUPPORTED_GROUPS: u16 = 10;
const EXT_SIGNATURE_ALGORITHMS: u16 = 13;
const EXT_ALPN: u16 = 16;
const EXT_SUPPORTED_VERSIONS: u16 = 43;
const EXT_KEY_SHARE: u16 = 51;

/// Signature schemes for CertificateVerify (section 4.2.3).
pub const ECDSA_P256_SHA256: u16 = 0x0403;
pub const ECDSA_P384_SHA384: u16 = 0x0503;
pub const RSA_PSS_RSAE_SHA256: u16 = 0x0804;
pub const RSA_PSS_RSAE_SHA384: u16 = 0x0805;
pub const RSA_PSS_RSAE_SHA512: u16 = 0x0806;
/// Offered too, since `signature_algorithms` also covers certificates (section 4.2.3),
/// but never accepted in CertificateVerify.
const RSA_PKCS1_SHA256: u16 = 0x0401;
const RSA_PKCS1_SHA384: u16 = 0x0501;
const RSA_PKCS1_SHA512: u16 = 0x0601;

const OFFERED_SCHEMES: [u16; 8] = [
    ECDSA_P256_SHA256,
    ECDSA_P384_SHA384,
    RSA_PSS_RSAE_SHA256,
    RSA_PSS_RSAE_SHA384,
    RSA_PSS_RSAE_SHA512,
    RSA_PKCS1_SHA256,
    RSA_PKCS1_SHA384,
    RSA_PKCS1_SHA512,
];

/// The random of a HelloRetryRequest (section 4.1.3): SHA-256 of "HelloRetryRequest".
const RETRY_RANDOM: [u8; 32] = [
    0xcf, 0x21, 0xad, 0x74, 0xe5, 0x9a, 0x61, 0x11, 0xbe, 0x1d, 0x8c, 0x02, 0x1e, 0x65, 0xb8, 0x91,
    0xc2, 0xa2, 0x11, 0x16, 0x7a, 0xbb, 0x8c, 0x5e, 0x07, 0x9e, 0x09, 0xe2, 0xc8, 0xa8, 0x33, 0x9c,
];

/// A reader over a message body.
pub struct Reader<'a> {
    data: &'a [u8],
    pos: usize,
}

fn decode_error() -> TlsError {
    TlsError::Protocol("malformed handshake message")
}

impl<'a> Reader<'a> {
    pub fn new(data: &'a [u8]) -> Reader<'a> {
        Reader { data, pos: 0 }
    }

    pub fn is_empty(&self) -> bool {
        self.pos == self.data.len()
    }

    pub fn bytes(&mut self, n: usize) -> Result<&'a [u8], TlsError> {
        let end = match self.pos.checked_add(n) {
            Some(e) => e,
            None => return Err(decode_error()),
        };
        if end > self.data.len() {
            return Err(decode_error());
        }
        let out = &self.data[self.pos..end];
        self.pos = end;
        Ok(out)
    }

    pub fn u8(&mut self) -> Result<u8, TlsError> {
        Ok(self.bytes(1)?[0])
    }

    pub fn u16(&mut self) -> Result<u16, TlsError> {
        let b = self.bytes(2)?;
        Ok(u16::from_be_bytes([b[0], b[1]]))
    }

    pub fn u24(&mut self) -> Result<usize, TlsError> {
        let b = self.bytes(3)?;
        Ok(((b[0] as usize) << 16) | ((b[1] as usize) << 8) | b[2] as usize)
    }

    /// A vector with a 1-, 2- or 3-byte length.
    pub fn vec8(&mut self) -> Result<&'a [u8], TlsError> {
        let n = self.u8()? as usize;
        self.bytes(n)
    }

    pub fn vec16(&mut self) -> Result<&'a [u8], TlsError> {
        let n = self.u16()? as usize;
        self.bytes(n)
    }

    pub fn vec24(&mut self) -> Result<&'a [u8], TlsError> {
        let n = self.u24()?;
        self.bytes(n)
    }

    pub fn finish(&self) -> Result<(), TlsError> {
        if self.is_empty() {
            Ok(())
        } else {
            Err(decode_error())
        }
    }
}

fn put_u16(out: &mut Vec<u8>, v: u16) {
    out.extend_from_slice(&v.to_be_bytes());
}

/// `body` with a 2-byte length in front.
fn put_vec16(out: &mut Vec<u8>, body: &[u8]) {
    put_u16(out, body.len() as u16);
    out.extend_from_slice(body);
}

fn put_extension(out: &mut Vec<u8>, kind: u16, body: &[u8]) {
    put_u16(out, kind);
    put_vec16(out, body);
}

/// A handshake message: type, 3-byte length, body.
pub fn message(kind: u8, body: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(4 + body.len());
    out.push(kind);
    let n = body.len();
    out.extend_from_slice(&[(n >> 16) as u8, (n >> 8) as u8, n as u8]);
    out.extend_from_slice(body);
    out
}

/// What the ClientHello carries.
pub struct Hello<'a> {
    pub random: &'a [u8; 32],
    pub session_id: &'a [u8; 32],
    pub key_share: &'a [u8; 32],
    /// The host for server_name, when it is a DNS name (section 3 of RFC 6066 forbids
    /// addresses there), without a trailing dot.
    pub server_name: Option<&'a str>,
    /// ALPN protocols to offer, if any.
    pub alpn: &'a [&'a str],
}

/// The ClientHello message (section 4.1.2): one suite, one group, TLS 1.3 only.
pub fn client_hello(h: &Hello) -> Vec<u8> {
    let mut body = Vec::with_capacity(256);
    put_u16(&mut body, LEGACY_VERSION);
    body.extend_from_slice(h.random);
    body.push(32);
    body.extend_from_slice(h.session_id);
    put_vec16(&mut body, &CHACHA20_POLY1305_SHA256.to_be_bytes());
    body.extend_from_slice(&[1, 0]); // legacy_compression_methods: null

    let mut ext = Vec::with_capacity(160);
    if let Some(name) = h.server_name {
        let mut list = vec![0u8]; // host_name
        put_vec16(&mut list, name.as_bytes());
        let mut e = Vec::new();
        put_vec16(&mut e, &list);
        put_extension(&mut ext, EXT_SERVER_NAME, &e);
    }
    let mut groups = Vec::new();
    put_vec16(&mut groups, &X25519.to_be_bytes());
    put_extension(&mut ext, EXT_SUPPORTED_GROUPS, &groups);
    let mut schemes = Vec::new();
    for s in OFFERED_SCHEMES {
        put_u16(&mut schemes, s);
    }
    let mut e = Vec::new();
    put_vec16(&mut e, &schemes);
    put_extension(&mut ext, EXT_SIGNATURE_ALGORITHMS, &e);
    if !h.alpn.is_empty() {
        let mut list = Vec::new();
        for p in h.alpn {
            list.push(p.len() as u8);
            list.extend_from_slice(p.as_bytes());
        }
        let mut e = Vec::new();
        put_vec16(&mut e, &list);
        put_extension(&mut ext, EXT_ALPN, &e);
    }
    put_extension(&mut ext, EXT_SUPPORTED_VERSIONS, &[2, 0x03, 0x04]);
    let mut share = Vec::new();
    put_u16(&mut share, X25519);
    put_vec16(&mut share, h.key_share);
    let mut e = Vec::new();
    put_vec16(&mut e, &share);
    put_extension(&mut ext, EXT_KEY_SHARE, &e);

    put_vec16(&mut body, &ext);
    message(CLIENT_HELLO, &body)
}

/// Reads an extension list into (type, body) pairs, refusing a type that repeats
/// (section 4.2).
fn extensions(data: &[u8]) -> Result<Vec<(u16, &[u8])>, TlsError> {
    let mut r = Reader::new(data);
    let mut out: Vec<(u16, &[u8])> = Vec::new();
    while !r.is_empty() {
        let kind = r.u16()?;
        let body = r.vec16()?;
        for (k, _) in &out {
            if *k == kind {
                return Err(TlsError::Protocol("repeated extension"));
            }
        }
        out.push((kind, body));
    }
    Ok(out)
}

/// What the ServerHello gives: the server's X25519 key.
pub fn server_hello(body: &[u8], session_id: &[u8; 32]) -> Result<[u8; 32], TlsError> {
    let mut r = Reader::new(body);
    if r.u16()? != LEGACY_VERSION {
        return Err(TlsError::Unsupported("server does not speak TLS 1.3"));
    }
    let random = r.bytes(32)?;
    if random == RETRY_RANDOM {
        return Err(TlsError::Unsupported(
            "server sent a HelloRetryRequest (it wants a group other than X25519, or a cookie)",
        ));
    }
    if r.vec8()? != session_id {
        return Err(TlsError::Protocol(
            "ServerHello does not echo the session id",
        ));
    }
    if r.u16()? != CHACHA20_POLY1305_SHA256 {
        return Err(TlsError::Protocol(
            "server chose a cipher suite that was not offered",
        ));
    }
    if r.u8()? != 0 {
        return Err(TlsError::Protocol("server chose a compression method"));
    }
    let list = r.vec16()?;
    r.finish()?;
    let mut version = None;
    let mut key = None;
    for (kind, ext) in extensions(list)? {
        let mut e = Reader::new(ext);
        if kind == EXT_SUPPORTED_VERSIONS {
            version = Some(e.u16()?);
        } else if kind == EXT_KEY_SHARE {
            if e.u16()? != X25519 {
                return Err(TlsError::Protocol(
                    "server chose a group that was not offered",
                ));
            }
            let k = e.vec16()?;
            if k.len() != 32 {
                return Err(decode_error());
            }
            let mut out = [0u8; 32];
            out.copy_from_slice(k);
            key = Some(out);
        } else {
            return Err(TlsError::Protocol(
                "ServerHello has an extension that was not offered",
            ));
        }
        e.finish()?;
    }
    if version != Some(TLS13) {
        // Without supported_versions this is TLS 1.2 or older, which is refused.
        return Err(TlsError::Unsupported("server does not speak TLS 1.3"));
    }
    match key {
        Some(k) => Ok(k),
        None => Err(TlsError::Protocol("ServerHello has no key share")),
    }
}

/// EncryptedExtensions (section 4.3.1): only extensions the client offered and a server
/// may answer with (section 4.2): server_name only if it was sent (`sni_sent`), ALPN only
/// if protocols were offered. Returns the ALPN protocol chosen, if any.
pub fn encrypted_extensions(
    body: &[u8],
    sni_sent: bool,
    alpn: &[&str],
) -> Result<Option<Vec<u8>>, TlsError> {
    let mut r = Reader::new(body);
    let list = r.vec16()?;
    r.finish()?;
    let mut chosen = None;
    for (kind, ext) in extensions(list)? {
        if kind == EXT_SERVER_NAME && sni_sent {
            if !ext.is_empty() {
                return Err(decode_error());
            }
        } else if kind == EXT_SUPPORTED_GROUPS {
            // The server's preferences, for later connections; nothing to do.
        } else if kind == EXT_ALPN && !alpn.is_empty() {
            let mut e = Reader::new(ext);
            let mut names = Reader::new(e.vec16()?);
            e.finish()?;
            let name = names.vec8()?;
            names.finish()?;
            if !alpn.iter().any(|p| p.as_bytes() == name) {
                return Err(TlsError::Protocol(
                    "server chose an ALPN protocol that was not offered",
                ));
            }
            chosen = Some(name.to_vec());
        } else {
            return Err(TlsError::Protocol(
                "EncryptedExtensions has an extension that was not offered",
            ));
        }
    }
    Ok(chosen)
}

/// Certificate (section 4.4.2): the DER of each entry, leaf first. The context must be
/// empty, as it is for a server. Entry extensions must answer ClientHello extensions,
/// and the client asks for none (no status_request, no SCTs), so each entry's must be
/// empty.
pub fn certificate(body: &[u8]) -> Result<Vec<&[u8]>, TlsError> {
    let mut r = Reader::new(body);
    if !r.vec8()?.is_empty() {
        return Err(TlsError::Protocol(
            "server Certificate has a request context",
        ));
    }
    let mut list = Reader::new(r.vec24()?);
    r.finish()?;
    let mut out = Vec::new();
    while !list.is_empty() {
        let der = list.vec24()?;
        if der.is_empty() {
            return Err(decode_error());
        }
        if !list.vec16()?.is_empty() {
            return Err(TlsError::Protocol(
                "server Certificate entry has an extension that was not offered",
            ));
        }
        out.push(der);
        if out.len() > exo_trust::MAX_PRESENTED {
            return Err(TlsError::Protocol("server sent too many certificates"));
        }
    }
    if out.is_empty() {
        return Err(TlsError::Protocol("server sent no certificate"));
    }
    Ok(out)
}

/// CertificateVerify (section 4.4.3): the scheme and the signature.
pub fn certificate_verify(body: &[u8]) -> Result<(u16, &[u8]), TlsError> {
    let mut r = Reader::new(body);
    let scheme = r.u16()?;
    let signature = r.vec16()?;
    r.finish()?;
    Ok((scheme, signature))
}

/// CertificateRequest in the handshake (section 4.3.2): the context must be empty (it is
/// only for post-handshake authentication, which the client does not offer) and the
/// extensions must be well formed and hold signature_algorithms. The client declines,
/// so their contents are not needed.
pub fn certificate_request(body: &[u8]) -> Result<(), TlsError> {
    let mut r = Reader::new(body);
    if !r.vec8()?.is_empty() {
        return Err(TlsError::Protocol(
            "CertificateRequest in the handshake has a context",
        ));
    }
    let list = r.vec16()?;
    r.finish()?;
    let mut signature_algorithms = false;
    for (kind, _) in extensions(list)? {
        if kind == EXT_SIGNATURE_ALGORITHMS {
            signature_algorithms = true;
        }
    }
    if !signature_algorithms {
        return Err(TlsError::Protocol(
            "CertificateRequest has no signature_algorithms",
        ));
    }
    Ok(())
}

/// The client's Certificate when it has none, in answer to a CertificateRequest in the
/// handshake: an empty context and an empty list.
pub fn empty_certificate() -> Vec<u8> {
    message(CERTIFICATE, &[0, 0, 0, 0])
}

/// KeyUpdate (section 4.6.3): whether the server asks for an update back.
pub fn key_update(body: &[u8]) -> Result<bool, TlsError> {
    match body {
        [0] => Ok(false),
        [1] => Ok(true),
        _ => Err(TlsError::Protocol("malformed KeyUpdate")),
    }
}

/// What CertificateVerify signs (section 4.4.3).
pub fn verify_content(transcript_hash: &[u8]) -> Vec<u8> {
    let mut out = vec![0x20u8; 64];
    out.extend_from_slice(b"TLS 1.3, server CertificateVerify");
    out.push(0);
    out.extend_from_slice(transcript_hash);
    out
}
