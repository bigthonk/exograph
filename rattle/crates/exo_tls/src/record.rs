//! The TLS 1.3 record layer (RFC 8446, section 5) with AEAD_CHACHA20_POLY1305.

use crate::TlsError;
use crate::keys::expand_label;
use exo_chacha::{KEY_LEN, NONCE_LEN, TAG_LEN};
use std::io::Read;

pub const CHANGE_CIPHER_SPEC: u8 = 20;
pub const ALERT: u8 = 21;
pub const HANDSHAKE: u8 = 22;
pub const APPLICATION_DATA: u8 = 23;

/// Most plaintext in one record (section 5.1).
pub const MAX_PLAINTEXT: usize = 1 << 14;
/// Most bytes in one protected record's body (section 5.2).
const MAX_CIPHERTEXT: usize = MAX_PLAINTEXT + 256;

/// One record as read: its type, header (the AEAD's additional data) and body.
pub struct Record {
    pub content_type: u8,
    pub header: [u8; 5],
    pub body: Vec<u8>,
}

/// Reads one record. `Ok(None)` is a clean end of stream between records; an end inside a
/// record is an error. The legacy version is not checked, as section 5.1 says.
pub fn read_record<R: Read>(stream: &mut R) -> Result<Option<Record>, TlsError> {
    let mut header = [0u8; 5];
    let mut got = 0;
    while got < header.len() {
        match stream.read(&mut header[got..]) {
            Ok(0) if got == 0 => return Ok(None),
            Ok(0) => return Err(TlsError::Truncated),
            Ok(n) => got += n,
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => {}
            Err(e) => return Err(TlsError::Io(e)),
        }
    }
    let content_type = header[0];
    let len = u16::from_be_bytes([header[3], header[4]]) as usize;
    let limit = if content_type == APPLICATION_DATA {
        MAX_CIPHERTEXT
    } else {
        MAX_PLAINTEXT
    };
    if len > limit {
        return Err(TlsError::Protocol("record too long"));
    }
    if len == 0 && content_type != APPLICATION_DATA {
        return Err(TlsError::Protocol("empty record"));
    }
    let mut body = vec![0u8; len];
    let mut filled = 0;
    while filled < len {
        match stream.read(&mut body[filled..]) {
            Ok(0) => return Err(TlsError::Truncated),
            Ok(n) => filled += n,
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => {}
            Err(e) => return Err(TlsError::Io(e)),
        }
    }
    Ok(Some(Record {
        content_type,
        header,
        body,
    }))
}

/// A plaintext record (before keys are set), with the given legacy version.
pub fn plain_record(content_type: u8, version: u16, data: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(5 + data.len());
    out.push(content_type);
    out.extend_from_slice(&version.to_be_bytes());
    out.extend_from_slice(&(data.len() as u16).to_be_bytes());
    out.extend_from_slice(data);
    out
}

/// The keys of one direction, and its record sequence number.
pub struct Keys {
    key: [u8; KEY_LEN],
    iv: [u8; NONCE_LEN],
    sequence: u64,
}

impl Keys {
    /// The record key and IV of a traffic secret (section 7.3).
    pub fn new(traffic_secret: &[u8]) -> Keys {
        let mut key = [0u8; KEY_LEN];
        let mut iv = [0u8; NONCE_LEN];
        expand_label(traffic_secret, b"key", &[], &mut key);
        expand_label(traffic_secret, b"iv", &[], &mut iv);
        Keys {
            key,
            iv,
            sequence: 0,
        }
    }

    /// The per-record nonce (section 5.3), and the sequence number moved on. Refuses to
    /// reuse a nonce after 2^64 records.
    fn next_nonce(&mut self) -> Result<[u8; NONCE_LEN], TlsError> {
        let mut nonce = self.iv;
        let seq = self.sequence.to_be_bytes();
        let mut i = 0;
        while i < 8 {
            nonce[NONCE_LEN - 8 + i] ^= seq[i];
            i += 1;
        }
        self.sequence = match self.sequence.checked_add(1) {
            Some(s) => s,
            None => return Err(TlsError::Protocol("record sequence number exhausted")),
        };
        Ok(nonce)
    }

    /// Protects `data` (at most `MAX_PLAINTEXT` bytes) as a record of `content_type`.
    pub fn seal(&mut self, content_type: u8, data: &[u8]) -> Result<Vec<u8>, TlsError> {
        if data.len() > MAX_PLAINTEXT {
            return Err(TlsError::Protocol("record too long"));
        }
        let nonce = self.next_nonce()?;
        let inner_len = data.len() + 1;
        let mut out = Vec::with_capacity(5 + inner_len + TAG_LEN);
        out.push(APPLICATION_DATA);
        out.extend_from_slice(&[0x03, 0x03]);
        out.extend_from_slice(&((inner_len + TAG_LEN) as u16).to_be_bytes());
        out.extend_from_slice(data);
        out.push(content_type);
        let (header, inner) = out.split_at_mut(5);
        let tag = match exo_chacha::seal(&self.key, &nonce, header, inner) {
            Ok(t) => t,
            Err(_) => return Err(TlsError::Protocol("record too long")),
        };
        out.extend_from_slice(&tag);
        Ok(out)
    }

    /// Opens a protected record: checks its tag, decrypts it and strips the padding.
    /// Returns the inner content type and the content.
    pub fn open(&mut self, record: Record) -> Result<(u8, Vec<u8>), TlsError> {
        let Record {
            content_type,
            header,
            mut body,
        } = record;
        if content_type != APPLICATION_DATA {
            return Err(TlsError::Protocol("unprotected record after keys were set"));
        }
        if body.len() < TAG_LEN + 1 {
            return Err(TlsError::Protocol("record too short"));
        }
        let nonce = self.next_nonce()?;
        let tag_at = body.len() - TAG_LEN;
        let tag = body.split_off(tag_at);
        if exo_chacha::open(&self.key, &nonce, &header, &mut body, &tag).is_err() {
            return Err(TlsError::BadRecordMac);
        }
        if body.len() > MAX_PLAINTEXT + 1 {
            return Err(TlsError::Protocol("record too long"));
        }
        // TLSInnerPlaintext: content, the type, then zeros.
        let mut end = body.len();
        while end > 0 && body[end - 1] == 0 {
            end -= 1;
        }
        if end == 0 {
            return Err(TlsError::Protocol("record without a content type"));
        }
        let inner_type = body[end - 1];
        body.truncate(end - 1);
        Ok((inner_type, body))
    }
}
