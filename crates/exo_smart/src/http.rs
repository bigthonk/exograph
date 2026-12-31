//! A small HTTP/1.1 client (RFC 9112): one request per connection, a response head of
//! bounded size, and a body framed by Content-Length, chunked transfer coding, or the
//! end of the connection.

use crate::FetchError;
use crate::url::Url;
use std::io::{Read, Write};

/// The User-Agent: git's servers look for `git/` to speak the smart protocol, as
/// libgit2's does.
pub const USER_AGENT: &str = "git/2.0 (exograph)";

/// Most bytes of a response head, and of one header line.
const MAX_HEAD: usize = 64 * 1024;
const MAX_HEADERS: usize = 128;
/// Most bytes of a chunk-size line or a trailer line.
const MAX_CHUNK_LINE: usize = 4096;
/// Most trailer lines after the last chunk.
const MAX_TRAILERS: usize = 128;

fn base64(data: &[u8]) -> String {
    const A: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(data.len().div_ceil(3) * 4);
    let mut i = 0;
    while i < data.len() {
        let b0 = data[i] as u32;
        let b1 = if i + 1 < data.len() {
            data[i + 1] as u32
        } else {
            0
        };
        let b2 = if i + 2 < data.len() {
            data[i + 2] as u32
        } else {
            0
        };
        let n = (b0 << 16) | (b1 << 8) | b2;
        out.push(A[(n >> 18) as usize & 63] as char);
        out.push(A[(n >> 12) as usize & 63] as char);
        out.push(if i + 1 < data.len() {
            A[(n >> 6) as usize & 63] as char
        } else {
            '='
        });
        out.push(if i + 2 < data.len() {
            A[n as usize & 63] as char
        } else {
            '='
        });
        i += 3;
    }
    out
}

/// Writes one request: `method` and `target` (path and query), the headers git's smart
/// HTTP client sends, Basic authentication when the URL has a user, and `body` with its
/// type when there is one.
pub fn write_request<W: Write>(
    stream: &mut W,
    url: &Url,
    method: &str,
    target: &str,
    accept: &str,
    body: Option<(&str, &[u8])>,
) -> Result<(), FetchError> {
    let mut head = format!(
        "{method} {target} HTTP/1.1\r\nHost: {}\r\nUser-Agent: {USER_AGENT}\r\nAccept: {accept}\r\nGit-Protocol: version=2\r\nConnection: close\r\n",
        url.host_header()
    );
    if let Some(user) = &url.user {
        let credentials = format!("{user}:{}", url.password.as_deref().unwrap_or(""));
        head.push_str(&format!(
            "Authorization: Basic {}\r\n",
            base64(credentials.as_bytes())
        ));
    }
    if let Some((content_type, data)) = body {
        head.push_str(&format!(
            "Content-Type: {content_type}\r\nContent-Length: {}\r\n",
            data.len()
        ));
    }
    head.push_str("\r\n");
    let mut all = head.into_bytes();
    if let Some((_, data)) = body {
        all.extend_from_slice(data);
    }
    if let Err(e) = stream.write_all(&all) {
        return Err(FetchError::Io(e));
    }
    match stream.flush() {
        Ok(()) => Ok(()),
        Err(e) => Err(FetchError::Io(e)),
    }
}

/// How the body ends.
enum Framing {
    Length(u64),
    /// Bytes left in the current chunk; `done` after the last chunk and trailers.
    Chunked {
        left: u64,
        done: bool,
    },
    Close,
}

/// A response's body, read through its framing. Bytes read past the head come first.
pub struct Body<R: Read> {
    inner: R,
    buffer: Vec<u8>,
    at: usize,
    framing: Framing,
}

/// A response: the status code, the headers (names in lower case) and the body.
pub struct Response<R: Read> {
    pub status: u16,
    pub headers: Vec<(String, String)>,
    pub body: Body<R>,
}

impl<R: Read> Response<R> {
    /// The value of the header `name` (lower case), if present.
    pub fn header(&self, name: &str) -> Option<&str> {
        for (n, v) in &self.headers {
            if n == name {
                return Some(v);
            }
        }
        None
    }
}

fn bad(why: &str) -> FetchError {
    FetchError::Protocol(format!("bad HTTP response: {why}"))
}

/// Reads a response head, leaving the body to be read.
pub fn read_response<R: Read>(mut inner: R) -> Result<Response<R>, FetchError> {
    let mut buffer = Vec::with_capacity(4096);
    let mut chunk = [0u8; 4096];
    let head_end = loop {
        if let Some(i) = find(&buffer, b"\r\n\r\n") {
            // The last read may have brought the end of a head already too long.
            if i > MAX_HEAD {
                return Err(bad("the head is too long"));
            }
            break i;
        }
        if buffer.len() > MAX_HEAD {
            return Err(bad("the head is too long"));
        }
        let n = match inner.read(&mut chunk) {
            Ok(0) => return Err(bad("the connection ended in the head")),
            Ok(n) => n,
            Err(e) => {
                if e.kind() == std::io::ErrorKind::Interrupted {
                    continue;
                }
                return Err(FetchError::Io(e));
            }
        };
        buffer.extend_from_slice(&chunk[..n]);
    };
    let head = match std::str::from_utf8(&buffer[..head_end]) {
        Ok(h) => h.to_string(),
        Err(_) => return Err(bad("the head is not text")),
    };
    let mut lines = head.split("\r\n");
    let status_line = lines.next().unwrap_or("");
    let mut parts = status_line.splitn(3, ' ');
    let version = parts.next().unwrap_or("");
    let code = parts.next().unwrap_or("");
    if (version != "HTTP/1.1" && version != "HTTP/1.0") || code.len() != 3 {
        return Err(bad("the status line"));
    }
    let status = match code.parse::<u16>() {
        Ok(s) => s,
        Err(_) => return Err(bad("the status code")),
    };
    if !(100..600).contains(&status) || !code.bytes().all(|c| c.is_ascii_digit()) {
        return Err(bad("the status code"));
    }
    let mut headers = Vec::new();
    for line in lines {
        if headers.len() == MAX_HEADERS {
            return Err(bad("too many headers"));
        }
        headers.push(header_line(line)?);
    }
    let mut chunked = false;
    let mut length: Option<u64> = None;
    for (name, value) in &headers {
        if name == "transfer-encoding" {
            if !value.eq_ignore_ascii_case("chunked") {
                return Err(bad("a transfer coding other than chunked"));
            }
            chunked = true;
        } else if name == "content-encoding" {
            // Nothing but identity was accepted (no Accept-Encoding is sent).
            if !value.eq_ignore_ascii_case("identity") {
                return Err(bad("a content coding was applied"));
            }
        } else if name == "content-length" {
            if value.is_empty() || !value.bytes().all(|c| c.is_ascii_digit()) {
                return Err(bad("Content-Length"));
            }
            let n = match value.parse::<u64>() {
                Ok(n) => n,
                Err(_) => return Err(bad("Content-Length")),
            };
            if length.is_some_and(|l| l != n) {
                return Err(bad("two Content-Lengths"));
            }
            length = Some(n);
        }
    }
    // Chunked framing wins over a length (RFC 9112, section 6.3).
    let framing = if chunked {
        Framing::Chunked {
            left: 0,
            done: false,
        }
    } else if let Some(n) = length {
        Framing::Length(n)
    } else {
        Framing::Close
    };
    let body = Body {
        inner,
        buffer,
        at: head_end + 4,
        framing,
    };
    Ok(Response {
        status,
        headers,
        body,
    })
}

/// A tchar of RFC 9110, section 5.6.2.
fn is_token_byte(c: u8) -> bool {
    c.is_ascii_alphanumeric() || b"!#$%&'*+-.^_`|~".contains(&c)
}

/// One header line: the name (a token, in lower case) and the value without the spaces
/// around it. No folding, and no control characters in the value (the rules `exo_http`
/// applies to requests).
fn header_line(line: &str) -> Result<(String, String), FetchError> {
    let colon = match line.find(':') {
        Some(c) => c,
        None => return Err(bad("a header without a colon")),
    };
    let name = &line[..colon];
    if name.is_empty() || !name.bytes().all(is_token_byte) {
        return Err(bad("a header name"));
    }
    let value = line[colon + 1..].trim_matches(|c| c == ' ' || c == '\t');
    for c in value.bytes() {
        if c != b'\t' && (c < 0x20 || c == 0x7f) {
            return Err(bad("a control character in a header"));
        }
    }
    Ok((name.to_ascii_lowercase(), value.to_string()))
}

fn find(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    if haystack.len() < needle.len() {
        return None;
    }
    let mut i = 0;
    while i + needle.len() <= haystack.len() {
        if &haystack[i..i + needle.len()] == needle {
            return Some(i);
        }
        i += 1;
    }
    None
}

impl<R: Read> Body<R> {
    /// Reads raw bytes: what was buffered, then the stream.
    fn raw(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        if self.at < self.buffer.len() {
            let n = std::cmp::min(buf.len(), self.buffer.len() - self.at);
            buf[..n].copy_from_slice(&self.buffer[self.at..self.at + n]);
            self.at += n;
            return Ok(n);
        }
        self.inner.read(buf)
    }

    fn raw_byte(&mut self) -> std::io::Result<u8> {
        let mut b = [0u8; 1];
        loop {
            match self.raw(&mut b) {
                Ok(0) => {
                    return Err(std::io::Error::new(
                        std::io::ErrorKind::UnexpectedEof,
                        "the connection ended in a chunked body",
                    ));
                }
                Ok(_) => return Ok(b[0]),
                Err(e) => {
                    if e.kind() != std::io::ErrorKind::Interrupted {
                        return Err(e);
                    }
                }
            }
        }
    }

    /// One CRLF-ended line of a chunked body, without the CRLF.
    fn line(&mut self) -> std::io::Result<Vec<u8>> {
        let mut out = Vec::new();
        loop {
            let b = self.raw_byte()?;
            if b == b'\n' {
                if out.last() == Some(&b'\r') {
                    out.pop();
                    return Ok(out);
                }
                return Err(invalid("a bare LF in a chunked body"));
            }
            out.push(b);
            // The line, and room for its CR.
            if out.len() > MAX_CHUNK_LINE + 1 {
                return Err(invalid("a chunk line is too long"));
            }
        }
    }

    /// Reads the next chunk's size, or the end of the body. Returns false at the end.
    fn next_chunk(&mut self) -> std::io::Result<u64> {
        let line = self.line()?;
        let size_end = line.iter().position(|c| *c == b';').unwrap_or(line.len());
        let digits = &line[..size_end];
        if digits.is_empty() || digits.len() > 15 {
            return Err(invalid("a chunk size"));
        }
        let mut size: u64 = 0;
        for c in digits {
            let d = match (*c as char).to_digit(16) {
                Some(d) => d as u64,
                None => return Err(invalid("a chunk size")),
            };
            size = size * 16 + d;
        }
        Ok(size)
    }
}

fn invalid(why: &str) -> std::io::Error {
    std::io::Error::new(std::io::ErrorKind::InvalidData, why.to_string())
}

impl<R: Read> Read for Body<R> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        if buf.is_empty() {
            return Ok(0);
        }
        match self.framing {
            Framing::Close => self.raw(buf),
            Framing::Length(0) => Ok(0),
            Framing::Length(left) => {
                let want = std::cmp::min(buf.len() as u64, left) as usize;
                let n = self.raw(&mut buf[..want])?;
                if n == 0 {
                    return Err(std::io::Error::new(
                        std::io::ErrorKind::UnexpectedEof,
                        "the connection ended before Content-Length bytes",
                    ));
                }
                self.framing = Framing::Length(left - n as u64);
                Ok(n)
            }
            Framing::Chunked { done: true, .. } => Ok(0),
            Framing::Chunked { left, done: false } => {
                let mut left = left;
                if left == 0 {
                    left = self.next_chunk()?;
                    if left == 0 {
                        // The last chunk: trailers up to an empty line.
                        let mut trailers = 0;
                        while !self.line()?.is_empty() {
                            trailers += 1;
                            if trailers > MAX_TRAILERS {
                                return Err(invalid("too many trailers"));
                            }
                        }
                        self.framing = Framing::Chunked {
                            left: 0,
                            done: true,
                        };
                        return Ok(0);
                    }
                }
                let want = std::cmp::min(buf.len() as u64, left) as usize;
                let n = self.raw(&mut buf[..want])?;
                if n == 0 {
                    return Err(std::io::Error::new(
                        std::io::ErrorKind::UnexpectedEof,
                        "the connection ended in a chunk",
                    ));
                }
                left -= n as u64;
                if left == 0 && !self.line()?.is_empty() {
                    return Err(invalid("a chunk is not followed by CRLF"));
                }
                self.framing = Framing::Chunked { left, done: false };
                Ok(n)
            }
        }
    }
}
