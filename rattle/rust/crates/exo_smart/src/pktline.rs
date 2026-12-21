//! pkt-lines (git's gitprotocol-common): a 4-digit hex length that counts itself, then
//! the data; 0000 is a flush, 0001 a delimiter and 0002 the end of a response.

use crate::FetchError;
use std::io::Read;

/// Most bytes in one pkt-line, its length included (LARGE_PACKET_MAX).
pub const MAX_PKT: usize = 65520;

/// One pkt-line read.
#[derive(Debug, PartialEq, Eq)]
pub enum Pkt {
    Data(Vec<u8>),
    Flush,
    Delim,
    ResponseEnd,
}

/// `data` as a pkt-line. Callers keep `data` under `MAX_PKT - 4` bytes.
pub fn pkt(data: &[u8]) -> Vec<u8> {
    let n = data.len() + 4;
    let mut out = format!("{n:04x}").into_bytes();
    out.extend_from_slice(data);
    out
}

/// `text` and a newline, as a pkt-line.
pub fn pkt_line(text: &str) -> Vec<u8> {
    let mut data = text.as_bytes().to_vec();
    data.push(b'\n');
    pkt(&data)
}

pub const FLUSH: &[u8] = b"0000";
pub const DELIM: &[u8] = b"0001";

fn hex_digit(c: u8) -> Option<usize> {
    match c {
        b'0'..=b'9' => Some((c - b'0') as usize),
        b'a'..=b'f' => Some((c - b'a') as usize + 10),
        b'A'..=b'F' => Some((c - b'A') as usize + 10),
        _ => None,
    }
}

/// Reads pkt-lines from a stream.
pub struct PktReader<R: Read> {
    inner: R,
}

impl<R: Read> PktReader<R> {
    pub fn new(inner: R) -> PktReader<R> {
        PktReader { inner }
    }

    fn fill(&mut self, buf: &mut [u8]) -> Result<(), FetchError> {
        let mut got = 0;
        while got < buf.len() {
            match self.inner.read(&mut buf[got..]) {
                Ok(0) => {
                    return Err(FetchError::Protocol(
                        "the response ended inside a pkt-line".into(),
                    ));
                }
                Ok(n) => got += n,
                Err(e) => {
                    if e.kind() != std::io::ErrorKind::Interrupted {
                        return Err(FetchError::Io(e));
                    }
                }
            }
        }
        Ok(())
    }

    /// The next pkt-line. A clean end of the stream before one is `Ok(None)`.
    pub fn next(&mut self) -> Result<Option<Pkt>, FetchError> {
        let mut head = [0u8; 4];
        loop {
            match self.inner.read(&mut head[..1]) {
                Ok(0) => return Ok(None),
                Ok(_) => break,
                Err(e) => {
                    if e.kind() != std::io::ErrorKind::Interrupted {
                        return Err(FetchError::Io(e));
                    }
                }
            }
        }
        self.fill(&mut head[1..])?;
        let mut n = 0usize;
        for c in head {
            match hex_digit(c) {
                Some(d) => n = n * 16 + d,
                None => return Err(FetchError::Protocol("a pkt-line length is not hex".into())),
            }
        }
        match n {
            0 => return Ok(Some(Pkt::Flush)),
            1 => return Ok(Some(Pkt::Delim)),
            2 => return Ok(Some(Pkt::ResponseEnd)),
            3 => return Err(FetchError::Protocol("a pkt-line length of 3".into())),
            _ => {}
        }
        if n > MAX_PKT {
            return Err(FetchError::Protocol("a pkt-line is too long".into()));
        }
        let mut data = vec![0u8; n - 4];
        self.fill(&mut data)?;
        Ok(Some(Pkt::Data(data)))
    }

    /// The next pkt-line, which must be there.
    pub fn expect(&mut self) -> Result<Pkt, FetchError> {
        match self.next()? {
            Some(p) => Ok(p),
            None => Err(FetchError::Protocol("the response ended early".into())),
        }
    }
}

/// A data line without its trailing newline, as text; an `ERR` line from the server is
/// its error.
pub fn text(data: &[u8]) -> Result<&str, FetchError> {
    let line = match data.last() {
        Some(b'\n') => &data[..data.len() - 1],
        _ => data,
    };
    let line = match std::str::from_utf8(line) {
        Ok(s) => s,
        Err(_) => return Err(FetchError::Protocol("a pkt-line is not UTF-8".into())),
    };
    if let Some(message) = line.strip_prefix("ERR ") {
        return Err(FetchError::Remote(message.to_string()));
    }
    Ok(line)
}
