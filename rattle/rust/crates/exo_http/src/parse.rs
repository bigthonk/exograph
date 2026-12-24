//! An incremental HTTP/1.1 request parser over bytes. No IO: bytes are fed in, heads and
//! bodies come out. Every limit is enforced on the bytes themselves, so the outcome is
//! the same however the input is split into feeds (see `tests/parse.rs`).
//!
//! What is refused, and why, is listed in NOTES.md ("The parser").

/// The sizes a request's head may have.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Limits {
    /// The longest request line, without its CRLF.
    pub max_request_line: usize,
    /// The longest header line, without its CRLF.
    pub max_header_line: usize,
    /// The most header lines.
    pub max_headers: usize,
    /// The most bytes in a head, from the first byte to the blank line, CRLFs included.
    pub max_head_bytes: usize,
}

impl Limits {
    /// The server's limits: 8 KiB lines, 100 headers, a 64 KiB head.
    pub fn standard() -> Limits {
        Limits {
            max_request_line: 8192,
            max_header_line: 8192,
            max_headers: 100,
            max_head_bytes: 65536,
        }
    }
}

/// The longest chunk-size line: sixteen hex digits.
const MAX_CHUNK_LINE: usize = 16;

/// Why a request was refused. After one, the parser gives the same error for ever: the
/// connection's framing is lost.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ParseError {
    RequestLineTooLong,
    HeaderLineTooLong,
    TooManyHeaders,
    HeadTooLarge,
    /// A line ended in LF without CR.
    BareLf,
    /// A CR that is not the one before a line's LF.
    BareCr,
    /// Not `method SP target SP version`.
    BadRequestLine,
    BadMethod,
    BadTarget,
    BadVersion,
    /// A header line that starts with a space or a tab.
    ObsFold,
    /// A header line without a colon.
    BadHeaderLine,
    /// An empty name, or one with a byte that is not a token character, such as a space
    /// before the colon.
    BadHeaderName,
    /// A control character in a value.
    BadHeaderValue,
    /// More than one `Content-Length` header, even when they agree.
    DuplicateContentLength,
    /// A `Content-Length` that is not digits only, or does not fit in 64 bits.
    BadContentLength,
    /// Both `Transfer-Encoding` and `Content-Length`.
    ContentLengthWithTransferEncoding,
    /// A `Transfer-Encoding` that is not exactly one `chunked`, or one in HTTP/1.0.
    BadTransferEncoding,
    /// The body is longer than the limit it was read under.
    BodyTooLarge,
    BadChunkSize,
    /// A chunk-size line with a `;`.
    ChunkExtension,
    /// A chunk's data is not followed by CRLF.
    BadChunkEnd,
    /// A chunked body with trailer fields.
    Trailers,
}

impl ParseError {
    /// The status that answers this error; the connection is closed after it.
    pub fn status(self) -> u16 {
        match self {
            ParseError::RequestLineTooLong => 414,
            ParseError::HeaderLineTooLong => 431,
            ParseError::TooManyHeaders => 431,
            ParseError::HeadTooLarge => 431,
            ParseError::BodyTooLarge => 413,
            _ => 400,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Version {
    Http10,
    Http11,
}

/// How a request's body is delimited.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Framing {
    /// Neither `Content-Length` nor `Transfer-Encoding`: no body.
    None,
    Length(u64),
    Chunked,
}

/// What a header name has in a head.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum One<'a> {
    Missing,
    Single(&'a [u8]),
    Multiple,
}

/// A head's header lines, in order, names in lower case, values without the white space
/// around them. A value is bytes: visible ASCII, spaces, tabs and bytes of 0x80 and up.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Headers {
    entries: Vec<(String, Vec<u8>)>,
}

impl Headers {
    pub fn new() -> Headers {
        Headers {
            entries: Vec::new(),
        }
    }

    /// Adds a line. `name` is stored in lower case.
    pub fn push(&mut self, name: &str, value: &[u8]) {
        self.entries
            .push((name.to_ascii_lowercase(), value.to_vec()));
    }

    pub fn entries(&self) -> &[(String, Vec<u8>)] {
        &self.entries
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    /// How many lines have this name (given in lower case).
    pub fn count(&self, name: &str) -> usize {
        let mut n = 0usize;
        for (key, _) in &self.entries {
            if key == name {
                n = n.saturating_add(1);
            }
        }
        n
    }

    /// The value of this name (given in lower case), when exactly one line has it.
    pub fn one(&self, name: &str) -> One<'_> {
        let mut found = One::Missing;
        for (key, value) in &self.entries {
            if key == name {
                found = match found {
                    One::Missing => One::Single(value),
                    _ => One::Multiple,
                };
            }
        }
        found
    }

    /// The first value of this name (given in lower case).
    pub fn get(&self, name: &str) -> Option<&[u8]> {
        for (key, value) in &self.entries {
            if key == name {
                return Some(value);
            }
        }
        None
    }

    /// The first value of this name, when it is visible ASCII, spaces and tabs only.
    pub fn get_str(&self, name: &str) -> Option<&str> {
        match self.get(name) {
            Some(value) => ascii_text(value),
            None => None,
        }
    }

    /// Whether any line of this name lists `token` among its comma-separated items,
    /// whatever its case.
    pub fn lists(&self, name: &str, token: &str) -> bool {
        for (key, value) in &self.entries {
            if key == name && list_has(value, token.as_bytes()) {
                return true;
            }
        }
        false
    }
}

/// `value` as text, when it holds visible ASCII, spaces and tabs only.
pub fn ascii_text(value: &[u8]) -> Option<&str> {
    for &b in value {
        if !(b == b'\t' || (0x20..=0x7e).contains(&b)) {
            return None;
        }
    }
    core::str::from_utf8(value).ok()
}

fn list_has(value: &[u8], token: &[u8]) -> bool {
    let mut start = 0usize;
    let mut i = 0usize;
    while i <= value.len() {
        let at_end = i == value.len();
        if at_end || value.get(i) == Some(&b',') {
            if let Some(item) = value.get(start..i)
                && trim_ows(item).eq_ignore_ascii_case(token)
            {
                return true;
            }
            start = i.saturating_add(1);
        }
        i = i.saturating_add(1);
    }
    false
}

/// `bytes` without the spaces and tabs at its ends.
pub fn trim_ows(bytes: &[u8]) -> &[u8] {
    let mut start = 0usize;
    let mut end = bytes.len();
    while start < end && is_ows(bytes.get(start)) {
        start += 1;
    }
    while end > start && is_ows(bytes.get(end - 1)) {
        end -= 1;
    }
    bytes.get(start..end).unwrap_or(&[])
}

fn is_ows(byte: Option<&u8>) -> bool {
    matches!(byte, Some(&b' ') | Some(&b'\t'))
}

/// A request's head: everything before its body.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Head {
    /// The method as sent; methods are case-sensitive.
    pub method: String,
    /// The request target as sent: `/path?query`, `http://host/path` or `*`.
    pub target: String,
    pub version: Version,
    pub headers: Headers,
    pub framing: Framing,
}

impl Head {
    /// The target's path, not percent-decoded: for `/mcp?x=1` it is `/mcp`, for
    /// `http://host/mcp` it is `/mcp`, for `http://host` it is `/`, for `*` it is `*`.
    pub fn path(&self) -> &str {
        let rest = self.after_authority();
        let path = match rest.find('?') {
            Some(q) => rest.get(..q).unwrap_or(""),
            None => rest,
        };
        if path.is_empty() { "/" } else { path }
    }

    /// The target's query, without the `?`.
    pub fn query(&self) -> Option<&str> {
        let rest = self.after_authority();
        match rest.find('?') {
            Some(q) => rest.get(q.saturating_add(1)..),
            None => None,
        }
    }

    /// The authority of an absolute-form target (`host`, `host:port`, with any user
    /// information); `None` for the other forms.
    pub fn authority(&self) -> Option<&str> {
        let after = self.after_scheme()?;
        Some(after.get(..authority_end(after)).unwrap_or(""))
    }

    fn after_scheme(&self) -> Option<&str> {
        if self.target.starts_with('/') || self.target == "*" {
            return None;
        }
        let at = self.target.find("://")?;
        self.target.get(at.saturating_add(3)..)
    }

    fn after_authority(&self) -> &str {
        match self.after_scheme() {
            None => &self.target,
            Some(after) => {
                let rest = after.get(authority_end(after)..).unwrap_or("");
                if rest.starts_with('/') {
                    rest
                } else if rest.is_empty() {
                    "/"
                } else {
                    rest
                }
            }
        }
    }

    /// The first header of this name (given in lower case), as text.
    pub fn header(&self, name: &str) -> Option<&str> {
        self.headers.get_str(name)
    }

    /// Whether the client lets the connection be used again: HTTP/1.1 without
    /// `Connection: close`, or HTTP/1.0 with `Connection: keep-alive`.
    pub fn keep_alive(&self) -> bool {
        if self.headers.lists("connection", "close") {
            return false;
        }
        match self.version {
            Version::Http11 => true,
            Version::Http10 => self.headers.lists("connection", "keep-alive"),
        }
    }

    /// Whether the client waits for `100 Continue` before it sends the body.
    pub fn expects_continue(&self) -> bool {
        match self.version {
            Version::Http11 => match self.headers.get("expect") {
                Some(value) => value.eq_ignore_ascii_case(b"100-continue"),
                None => false,
            },
            Version::Http10 => false,
        }
    }
}

fn authority_end(after_scheme: &str) -> usize {
    let bytes = after_scheme.as_bytes();
    let mut i = 0usize;
    while i < bytes.len() {
        match bytes.get(i) {
            Some(&b'/') | Some(&b'?') => return i,
            _ => i += 1,
        }
    }
    bytes.len()
}

/// A whole request.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Request {
    pub head: Head,
    pub body: Vec<u8>,
}

// ---- pure pieces -----------------------------------------------------------------------

/// Whether `b` may be in a method or a header name (RFC 9110 `tchar`).
pub fn is_token_byte(b: u8) -> bool {
    b.is_ascii_alphanumeric()
        || matches!(
            b,
            b'!' | b'#'
                | b'$'
                | b'%'
                | b'&'
                | b'\''
                | b'*'
                | b'+'
                | b'-'
                | b'.'
                | b'^'
                | b'_'
                | b'`'
                | b'|'
                | b'~'
        )
}

fn is_token(bytes: &[u8]) -> bool {
    if bytes.is_empty() {
        return false;
    }
    for &b in bytes {
        if !is_token_byte(b) {
            return false;
        }
    }
    true
}

fn ascii_string(bytes: &[u8]) -> Option<String> {
    match core::str::from_utf8(bytes) {
        Ok(text) => Some(text.to_string()),
        Err(_) => None,
    }
}

/// Where the first `needle` is in `bytes`.
fn find_byte(bytes: &[u8], needle: u8) -> Option<usize> {
    for (i, &b) in bytes.iter().enumerate() {
        if b == needle {
            return Some(i);
        }
    }
    None
}

/// A request line without its CRLF, as `(method, target, version)`.
pub fn parse_request_line(line: &[u8]) -> Result<(String, String, Version), ParseError> {
    let first = find_byte(line, b' ').ok_or(ParseError::BadRequestLine)?;
    let method = line.get(..first).ok_or(ParseError::BadRequestLine)?;
    let rest = line
        .get(first.saturating_add(1)..)
        .ok_or(ParseError::BadRequestLine)?;
    let second = find_byte(rest, b' ').ok_or(ParseError::BadRequestLine)?;
    let target = rest.get(..second).ok_or(ParseError::BadRequestLine)?;
    let version = rest
        .get(second.saturating_add(1)..)
        .ok_or(ParseError::BadRequestLine)?;
    if find_byte(version, b' ').is_some() {
        return Err(ParseError::BadRequestLine);
    }
    if !is_token(method) {
        return Err(ParseError::BadMethod);
    }
    if !is_target(target) {
        return Err(ParseError::BadTarget);
    }
    let version = if version == b"HTTP/1.1" {
        Version::Http11
    } else if version == b"HTTP/1.0" {
        Version::Http10
    } else {
        return Err(ParseError::BadVersion);
    };
    let method = ascii_string(method).ok_or(ParseError::BadMethod)?;
    let target = ascii_string(target).ok_or(ParseError::BadTarget)?;
    Ok((method, target, version))
}

/// Origin form (`/...`), `*`, or absolute form (`http://authority...`, `https://...`,
/// the authority not empty); visible ASCII only, and no `#`.
fn is_target(target: &[u8]) -> bool {
    for &b in target {
        if !(0x21..=0x7e).contains(&b) || b == b'#' {
            return false;
        }
    }
    if target == b"*" {
        return true;
    }
    match target.first() {
        Some(&b'/') => true,
        Some(_) => {
            let after = match strip_prefix_ignore_case(target, b"http://") {
                Some(after) => after,
                None => match strip_prefix_ignore_case(target, b"https://") {
                    Some(after) => after,
                    None => return false,
                },
            };
            !matches!(after.first(), None | Some(&b'/') | Some(&b'?'))
        }
        None => false,
    }
}

fn strip_prefix_ignore_case<'a>(bytes: &'a [u8], prefix: &[u8]) -> Option<&'a [u8]> {
    let head = bytes.get(..prefix.len())?;
    if head.eq_ignore_ascii_case(prefix) {
        bytes.get(prefix.len()..)
    } else {
        None
    }
}

/// A header line without its CRLF, as its name in lower case and its trimmed value.
pub fn parse_header_line(line: &[u8]) -> Result<(String, Vec<u8>), ParseError> {
    if is_ows(line.first()) {
        return Err(ParseError::ObsFold);
    }
    let colon = find_byte(line, b':').ok_or(ParseError::BadHeaderLine)?;
    let name = line.get(..colon).ok_or(ParseError::BadHeaderLine)?;
    let value = line
        .get(colon.saturating_add(1)..)
        .ok_or(ParseError::BadHeaderLine)?;
    if !is_token(name) {
        return Err(ParseError::BadHeaderName);
    }
    let value = trim_ows(value);
    for &b in value {
        let allowed = b == b'\t' || (0x20..=0x7e).contains(&b) || b >= 0x80;
        if !allowed {
            return Err(ParseError::BadHeaderValue);
        }
    }
    let name = ascii_string(name).ok_or(ParseError::BadHeaderName)?;
    Ok((name.to_ascii_lowercase(), value.to_vec()))
}

/// How the body of a request with these headers is delimited.
pub fn framing_of(headers: &Headers, version: Version) -> Result<Framing, ParseError> {
    let encodings = headers.count("transfer-encoding");
    let lengths = headers.count("content-length");
    if encodings > 0 && lengths > 0 {
        return Err(ParseError::ContentLengthWithTransferEncoding);
    }
    if encodings > 0 {
        if version == Version::Http10 {
            return Err(ParseError::BadTransferEncoding);
        }
        if let One::Single(value) = headers.one("transfer-encoding")
            && value.eq_ignore_ascii_case(b"chunked")
        {
            return Ok(Framing::Chunked);
        }
        return Err(ParseError::BadTransferEncoding);
    }
    match headers.one("content-length") {
        One::Missing => Ok(Framing::None),
        One::Multiple => Err(ParseError::DuplicateContentLength),
        One::Single(value) => match parse_decimal(value) {
            Some(n) => Ok(Framing::Length(n)),
            None => Err(ParseError::BadContentLength),
        },
    }
}

/// One or more ASCII digits as a number, if it fits.
pub fn parse_decimal(digits: &[u8]) -> Option<u64> {
    if digits.is_empty() {
        return None;
    }
    let mut n = 0u64;
    for &b in digits {
        if !b.is_ascii_digit() {
            return None;
        }
        n = n.checked_mul(10)?.checked_add(u64::from(b - b'0'))?;
    }
    Some(n)
}

/// A chunk-size line without its CRLF: one to sixteen hex digits, nothing else.
pub fn parse_chunk_size(line: &[u8]) -> Result<u64, ParseError> {
    if find_byte(line, b';').is_some() {
        return Err(ParseError::ChunkExtension);
    }
    if line.is_empty() || line.len() > MAX_CHUNK_LINE {
        return Err(ParseError::BadChunkSize);
    }
    let mut n = 0u64;
    for &b in line {
        let digit = match b {
            b'0'..=b'9' => b - b'0',
            b'a'..=b'f' => b - b'a' + 10,
            b'A'..=b'F' => b - b'A' + 10,
            _ => return Err(ParseError::BadChunkSize),
        };
        n = n
            .checked_mul(16)
            .and_then(|n| n.checked_add(u64::from(digit)))
            .ok_or(ParseError::BadChunkSize)?;
    }
    Ok(n)
}

/// What the bytes from a line's start hold.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Line {
    /// No LF yet, and not too long yet.
    Partial,
    /// `len` bytes of content, then CRLF.
    Whole {
        len: usize,
    },
    /// Refused: too long, a bare LF or a bare CR.
    TooLong,
    BareLf,
    BareCr,
}

/// Looks for a line of at most `max` bytes at the start of `bytes`. `scanned` bytes are
/// known to hold no LF. A line that is too long is `TooLong` whatever else is wrong with
/// it, and as soon as `max + 2` bytes are there without an LF, so the answer does not
/// depend on how many bytes have come.
fn scan_line(bytes: &[u8], scanned: usize, max: usize) -> Line {
    let mut i = scanned;
    let mut lf = None;
    while i < bytes.len() {
        if bytes.get(i) == Some(&b'\n') {
            lf = Some(i);
            break;
        }
        i += 1;
    }
    let Some(lf) = lf else {
        return if bytes.len() > max.saturating_add(1) {
            Line::TooLong
        } else {
            Line::Partial
        };
    };
    let has_cr = lf > 0 && bytes.get(lf - 1) == Some(&b'\r');
    let len = if has_cr { lf - 1 } else { lf };
    if len > max {
        return Line::TooLong;
    }
    if !has_cr {
        return Line::BareLf;
    }
    let content = bytes.get(..len).unwrap_or(&[]);
    if find_byte(content, b'\r').is_some() {
        Line::BareCr
    } else {
        Line::Whole { len }
    }
}

// ---- the parser ------------------------------------------------------------------------

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum State {
    /// Before a request line; empty lines are skipped.
    RequestLine,
    Headers,
    /// The head is out; the body has not been asked for.
    BodyStart,
    Fixed {
        remaining: usize,
    },
    ChunkSize,
    ChunkData {
        remaining: usize,
    },
    ChunkEnd,
    Trailer,
}

/// Where a parser is in its input.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Phase {
    /// In a head, or between requests: call [`Parser::poll_head`].
    Head,
    /// A head is out and its body is not: call [`Parser::poll_body`].
    Body,
    Failed,
}

/// The parser of one connection's requests, one after another.
///
/// ```text
/// feed(bytes) ; poll_head() -> Some(head) ; poll_body(limit) -> Some(body) ; poll_head() ...
/// ```
///
/// `poll_*` give `Ok(None)` when more bytes are needed. Bytes after a request stay for
/// the next one. Call a `poll_*` after every `feed`: the parser holds at most one line,
/// or one read of body, beyond what it has given out, but `feed` itself takes anything.
#[derive(Debug)]
pub struct Parser {
    limits: Limits,
    buf: Vec<u8>,
    /// The first byte of `buf` not yet consumed.
    pos: usize,
    /// Bytes after `pos` known to hold no LF.
    scanned: usize,
    state: State,
    head_bytes: usize,
    method: String,
    target: String,
    version: Version,
    headers: Headers,
    framing: Framing,
    body: Vec<u8>,
    failed: Option<ParseError>,
}

impl Parser {
    pub fn new(limits: Limits) -> Parser {
        Parser {
            limits,
            buf: Vec::new(),
            pos: 0,
            scanned: 0,
            state: State::RequestLine,
            head_bytes: 0,
            method: String::new(),
            target: String::new(),
            version: Version::Http11,
            headers: Headers::new(),
            framing: Framing::None,
            body: Vec::new(),
            failed: None,
        }
    }

    /// Takes more bytes of the connection.
    pub fn feed(&mut self, bytes: &[u8]) {
        if self.failed.is_some() {
            return;
        }
        if self.pos > 0 {
            if self.pos >= self.buf.len() {
                self.buf.clear();
            } else {
                self.buf.drain(..self.pos);
            }
            self.pos = 0;
        }
        self.buf.extend_from_slice(bytes);
    }

    pub fn phase(&self) -> Phase {
        if self.failed.is_some() {
            return Phase::Failed;
        }
        match self.state {
            State::RequestLine | State::Headers => Phase::Head,
            _ => Phase::Body,
        }
    }

    /// Bytes fed and not yet consumed.
    pub fn buffered(&self) -> usize {
        self.buf.len().saturating_sub(self.pos)
    }

    /// Whether no byte of a next request has been consumed or is waiting.
    pub fn is_idle(&self) -> bool {
        self.state == State::RequestLine && self.buffered() == 0 && self.head_bytes == 0
    }

    fn fail<T>(&mut self, error: ParseError) -> Result<T, ParseError> {
        self.failed = Some(error);
        Err(error)
    }

    fn rest(&self) -> &[u8] {
        self.buf.get(self.pos..).unwrap_or(&[])
    }

    fn consume(&mut self, n: usize) {
        self.pos = self.pos.saturating_add(n).min(self.buf.len());
        self.scanned = 0;
    }

    /// The next line of at most `max` bytes, copied out and consumed; `Ok(None)` when it
    /// is not all there. `too_long` is the error of a longer one.
    fn take_line(
        &mut self,
        max: usize,
        too_long: ParseError,
    ) -> Result<Option<Vec<u8>>, ParseError> {
        match scan_line(self.rest(), self.scanned, max) {
            Line::Partial => {
                self.scanned = self.buffered();
                Ok(None)
            }
            Line::TooLong => Err(too_long),
            Line::BareLf => Err(ParseError::BareLf),
            Line::BareCr => Err(ParseError::BareCr),
            Line::Whole { len } => {
                let line = self.rest().get(..len).unwrap_or(&[]).to_vec();
                self.consume(len.saturating_add(2));
                Ok(Some(line))
            }
        }
    }

    /// A line of the head, counted against the head's size.
    fn take_head_line(
        &mut self,
        max: usize,
        too_long: ParseError,
    ) -> Result<Option<Vec<u8>>, ParseError> {
        let Some(line) = self.take_line(max, too_long)? else {
            return Ok(None);
        };
        self.head_bytes = self.head_bytes.saturating_add(line.len()).saturating_add(2);
        if self.head_bytes > self.limits.max_head_bytes {
            return Err(ParseError::HeadTooLarge);
        }
        Ok(Some(line))
    }

    /// The next request's head, once, when it is all there.
    pub fn poll_head(&mut self) -> Result<Option<Head>, ParseError> {
        if let Some(error) = self.failed {
            return Err(error);
        }
        match self.head_step() {
            Ok(head) => Ok(head),
            Err(error) => self.fail(error),
        }
    }

    fn head_step(&mut self) -> Result<Option<Head>, ParseError> {
        loop {
            match self.state {
                State::RequestLine => {
                    let max = self.limits.max_request_line;
                    let Some(line) = self.take_head_line(max, ParseError::RequestLineTooLong)?
                    else {
                        return Ok(None);
                    };
                    if line.is_empty() {
                        continue;
                    }
                    let (method, target, version) = parse_request_line(&line)?;
                    self.method = method;
                    self.target = target;
                    self.version = version;
                    self.headers = Headers::new();
                    self.state = State::Headers;
                }
                State::Headers => {
                    let max = self.limits.max_header_line;
                    let Some(line) = self.take_head_line(max, ParseError::HeaderLineTooLong)?
                    else {
                        return Ok(None);
                    };
                    if line.is_empty() {
                        return self.finish_head().map(Some);
                    }
                    if self.headers.len() >= self.limits.max_headers {
                        return Err(ParseError::TooManyHeaders);
                    }
                    let (name, value) = parse_header_line(&line)?;
                    self.headers.entries.push((name, value));
                }
                _ => return Ok(None),
            }
        }
    }

    fn finish_head(&mut self) -> Result<Head, ParseError> {
        let framing = framing_of(&self.headers, self.version)?;
        self.framing = framing;
        self.state = State::BodyStart;
        self.head_bytes = 0;
        self.body = Vec::new();
        Ok(Head {
            method: core::mem::take(&mut self.method),
            target: core::mem::take(&mut self.target),
            version: self.version,
            headers: core::mem::take(&mut self.headers),
            framing,
        })
    }

    /// The body of the request whose head came last, once, when it is all there. A body
    /// of more than `limit` bytes is `BodyTooLarge`, as soon as its length is known.
    /// Give the same `limit` each time for one request.
    pub fn poll_body(&mut self, limit: usize) -> Result<Option<Vec<u8>>, ParseError> {
        if let Some(error) = self.failed {
            return Err(error);
        }
        match self.body_step(limit) {
            Ok(body) => Ok(body),
            Err(error) => self.fail(error),
        }
    }

    fn body_step(&mut self, limit: usize) -> Result<Option<Vec<u8>>, ParseError> {
        loop {
            match self.state {
                State::RequestLine | State::Headers => return Ok(None),
                State::BodyStart => match self.framing {
                    Framing::None => return Ok(Some(self.finish_body())),
                    Framing::Chunked => self.state = State::ChunkSize,
                    Framing::Length(n) => {
                        let remaining = fits(n, limit, 0)?;
                        self.state = State::Fixed { remaining };
                    }
                },
                State::Fixed { remaining } => {
                    let left = self.take_data(remaining);
                    if left > 0 {
                        self.state = State::Fixed { remaining: left };
                        return Ok(None);
                    }
                    return Ok(Some(self.finish_body()));
                }
                State::ChunkSize => {
                    let Some(line) = self.take_line(MAX_CHUNK_LINE, ParseError::BadChunkSize)?
                    else {
                        return Ok(None);
                    };
                    let size = parse_chunk_size(&line)?;
                    if size == 0 {
                        self.state = State::Trailer;
                    } else {
                        let remaining = fits(size, limit, self.body.len())?;
                        self.state = State::ChunkData { remaining };
                    }
                }
                State::ChunkData { remaining } => {
                    let left = self.take_data(remaining);
                    if left > 0 {
                        self.state = State::ChunkData { remaining: left };
                        return Ok(None);
                    }
                    self.state = State::ChunkEnd;
                }
                State::ChunkEnd => {
                    let rest = self.rest();
                    match (rest.first(), rest.get(1)) {
                        (Some(&b'\r'), Some(&b'\n')) => {
                            self.consume(2);
                            self.state = State::ChunkSize;
                        }
                        (None, _) | (Some(&b'\r'), None) => return Ok(None),
                        _ => return Err(ParseError::BadChunkEnd),
                    }
                }
                State::Trailer => {
                    let max = self.limits.max_header_line;
                    let Some(line) = self.take_line(max, ParseError::HeaderLineTooLong)? else {
                        return Ok(None);
                    };
                    if !line.is_empty() {
                        return Err(ParseError::Trailers);
                    }
                    return Ok(Some(self.finish_body()));
                }
            }
        }
    }

    /// Moves up to `remaining` waiting bytes into the body; gives how many are still
    /// to come.
    fn take_data(&mut self, remaining: usize) -> usize {
        let n = remaining.min(self.buffered());
        let end = self.pos.saturating_add(n);
        if let Some(data) = self.buf.get(self.pos..end) {
            self.body.extend_from_slice(data);
        }
        self.consume(n);
        remaining - n
    }

    fn finish_body(&mut self) -> Vec<u8> {
        self.state = State::RequestLine;
        self.framing = Framing::None;
        core::mem::take(&mut self.body)
    }
}

/// `more` further bytes of body as a count, when `have + more` is within `limit`.
fn fits(more: u64, limit: usize, have: usize) -> Result<usize, ParseError> {
    if more > usize::MAX as u64 {
        return Err(ParseError::BodyTooLarge);
    }
    let more = more as usize;
    match have.checked_add(more) {
        Some(total) if total <= limit => Ok(more),
        _ => Err(ParseError::BodyTooLarge),
    }
}

/// Parses one request from the start of `input`, in one go: the request and how many
/// bytes it took, or `None` when `input` does not hold a whole one.
pub fn parse_request(
    input: &[u8],
    limits: Limits,
    max_body: usize,
) -> Result<Option<(Request, usize)>, ParseError> {
    let mut parser = Parser::new(limits);
    parser.feed(input);
    let Some(head) = parser.poll_head()? else {
        return Ok(None);
    };
    let Some(body) = parser.poll_body(max_body)? else {
        return Ok(None);
    };
    let used = input.len().saturating_sub(parser.buffered());
    Ok(Some((Request { head, body }, used)))
}
