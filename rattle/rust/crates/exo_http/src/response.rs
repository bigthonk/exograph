//! Responses and their bytes: a head, a body of known length, or a stream of server-sent
//! events. Pure: nothing here writes to a socket.

use std::time::Duration;

use crate::parse::{Version, is_token_byte};

/// One server-sent event. Named Inspector events lead with their cursor.
/// Unnamed MCP events follow rmcp: data, id, retry, then an empty line.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Event {
    /// A single SSE comment line, ignored by the client.
    pub comment: Option<String>,
    pub event: Option<String>,
    /// `None` writes no `data:` line; `Some("")` writes `data: ` (a priming event).
    pub data: Option<String>,
    pub id: Option<String>,
    /// Milliseconds.
    pub retry: Option<u64>,
}

impl Event {
    /// An event with this data and nothing else.
    pub fn data(data: &str) -> Event {
        Event {
            comment: None,
            event: None,
            data: Some(data.to_string()),
            id: None,
            retry: None,
        }
    }
}

/// The keep-alive comment sent on a quiet event stream.
pub const PING: &[u8] = b":\n\n";

/// Appends `event`'s bytes to `out`.
///
/// A line break inside `data` (CRLF, CR or LF) starts another `data: ` line, so data
/// cannot end the event or add a field. An `event` or `id` that holds CR, LF or NUL is
/// left out, as it cannot be written.
pub fn encode_event(event: &Event, out: &mut Vec<u8>) {
    if let Some(name) = &event.event {
        if let Some(id) = &event.id {
            push_field(b"id: ", id, out);
        }
        push_field(b"event: ", name, out);
    }
    if let Some(data) = &event.data {
        push_data(data.as_bytes(), out);
    }
    if let (None, Some(id)) = (&event.event, &event.id) {
        push_field(b"id: ", id, out);
    }
    if let Some(retry) = event.retry {
        out.extend_from_slice(b"retry: ");
        push_decimal(retry, out);
        out.push(b'\n');
    }
    if let Some(comment) = &event.comment {
        push_field(b": ", comment, out);
    }
    out.push(b'\n');
}

fn push_field(label: &[u8], value: &str, out: &mut Vec<u8>) {
    for &b in value.as_bytes() {
        if b == b'\r' || b == b'\n' || b == 0 {
            return;
        }
    }
    out.extend_from_slice(label);
    out.extend_from_slice(value.as_bytes());
    out.push(b'\n');
}

fn push_data(data: &[u8], out: &mut Vec<u8>) {
    out.extend_from_slice(b"data: ");
    let mut after_cr = false;
    for &b in data {
        if b == b'\n' && after_cr {
            after_cr = false;
            continue;
        }
        after_cr = b == b'\r';
        if b == b'\r' || b == b'\n' {
            out.extend_from_slice(b"\ndata: ");
        } else {
            out.push(b);
        }
    }
    out.push(b'\n');
}

/// Appends `n` in decimal.
pub fn push_decimal(n: u64, out: &mut Vec<u8>) {
    let mut digits = [0u8; 20];
    let mut at = digits.len();
    let mut rest = n;
    loop {
        at -= 1;
        if let Some(slot) = digits.get_mut(at) {
            *slot = b'0' + (rest % 10) as u8;
        }
        rest /= 10;
        if rest == 0 || at == 0 {
            break;
        }
    }
    out.extend_from_slice(digits.get(at..).unwrap_or(&[]));
}

fn push_hex(n: usize, out: &mut Vec<u8>) {
    let mut digits = [0u8; 16];
    let mut at = digits.len();
    let mut rest = n;
    loop {
        at -= 1;
        let digit = (rest % 16) as u8;
        if let Some(slot) = digits.get_mut(at) {
            *slot = if digit < 10 {
                b'0' + digit
            } else {
                b'a' + (digit - 10)
            };
        }
        rest /= 16;
        if rest == 0 || at == 0 {
            break;
        }
    }
    out.extend_from_slice(digits.get(at..).unwrap_or(&[]));
}

/// Appends `data` as one chunk of a chunked body. Empty data appends nothing, since an
/// empty chunk would end the body.
pub fn encode_chunk(data: &[u8], out: &mut Vec<u8>) {
    if data.is_empty() {
        return;
    }
    push_hex(data.len(), out);
    out.extend_from_slice(b"\r\n");
    out.extend_from_slice(data);
    out.extend_from_slice(b"\r\n");
}

/// The end of a chunked body.
pub const LAST_CHUNK: &[u8] = b"0\r\n\r\n";

/// What an event stream has next.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Next {
    Event(Event),
    /// Nothing within the wait; the transport pings if the stream has been quiet long
    /// enough, and asks again.
    Idle,
    /// The stream is over.
    End,
}

/// The events of one response, pulled by the connection's thread.
pub trait EventStream {
    /// The next event, waiting at most about `wait` for it. An implementation that
    /// gives `Idle` at once, without waiting, makes the thread spin.
    fn next(&mut self, wait: Duration) -> Next;
}

/// The stream of a handler that never streams.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct NoStream;

impl EventStream for NoStream {
    fn next(&mut self, _wait: Duration) -> Next {
        Next::End
    }
}

/// A response's body.
#[derive(Debug)]
pub enum Body<S> {
    Full(Vec<u8>),
    /// A `text/event-stream` body, written as it comes.
    Events(S),
}

/// A response. The transport adds `content-length` or `transfer-encoding`, `connection`
/// and `date` itself; those names among `headers` are left out, except that
/// `connection: close` asks for the connection to be closed after this response.
#[derive(Debug)]
pub struct Response<S = NoStream> {
    pub status: u16,
    pub headers: Vec<(String, String)>,
    pub body: Body<S>,
}

impl<S> Response<S> {
    /// An empty response.
    pub fn new(status: u16) -> Response<S> {
        Response {
            status,
            headers: Vec::new(),
            body: Body::Full(Vec::new()),
        }
    }

    /// The same response with one more header.
    pub fn header(mut self, name: &str, value: &str) -> Response<S> {
        self.headers.push((name.to_string(), value.to_string()));
        self
    }

    /// The same response with this body.
    pub fn body(mut self, body: Vec<u8>) -> Response<S> {
        self.body = Body::Full(body);
        self
    }

    /// `text/plain; charset=utf-8`, as the reference's `text`.
    pub fn text(status: u16, body: &str) -> Response<S> {
        Response::new(status)
            .header("content-type", "text/plain; charset=utf-8")
            .body(body.as_bytes().to_vec())
    }

    /// `application/json`, as the reference's `json_response`.
    pub fn json(status: u16, body: Vec<u8>) -> Response<S> {
        Response::new(status)
            .header("content-type", "application/json")
            .body(body)
    }

    /// An event stream with rmcp's headers: `text/event-stream`, `cache-control:
    /// no-cache`, `x-accel-buffering: no`.
    pub fn events(stream: S) -> Response<S> {
        Response {
            status: 200,
            headers: Vec::new(),
            body: Body::Events(stream),
        }
        .header("content-type", "text/event-stream")
        .header("cache-control", "no-cache")
        .header("x-accel-buffering", "no")
    }

    /// Whether the handler asked for the connection to be closed.
    pub fn asks_close(&self) -> bool {
        for (name, value) in &self.headers {
            if name.eq_ignore_ascii_case("connection") && value.trim().eq_ignore_ascii_case("close")
            {
                return true;
            }
        }
        false
    }
}

/// How a response's body is delimited on the wire.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Delimit {
    /// `content-length: n`.
    Length(usize),
    /// `transfer-encoding: chunked`.
    Chunked,
    /// Neither: the body ends when the connection does (a stream over HTTP/1.0).
    UntilClose,
}

/// What a head is written for.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct HeadOptions<'a> {
    /// The request's version; the response is written in it.
    pub version: Version,
    /// Whether the connection stays open after this response.
    pub keep_alive: bool,
    /// The `date` header's value, if one is sent.
    pub date: Option<&'a str>,
}

/// A response that cannot be written.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ResponseError {
    /// Not 100 to 999.
    BadStatus,
    /// A header name that is not a token, or a value with a control character.
    BadHeader,
}

/// The standard phrase of a status.
pub fn reason(status: u16) -> &'static str {
    match status {
        100 => "Continue",
        101 => "Switching Protocols",
        200 => "OK",
        201 => "Created",
        202 => "Accepted",
        204 => "No Content",
        206 => "Partial Content",
        301 => "Moved Permanently",
        302 => "Found",
        303 => "See Other",
        304 => "Not Modified",
        307 => "Temporary Redirect",
        308 => "Permanent Redirect",
        400 => "Bad Request",
        401 => "Unauthorized",
        403 => "Forbidden",
        404 => "Not Found",
        405 => "Method Not Allowed",
        406 => "Not Acceptable",
        408 => "Request Timeout",
        409 => "Conflict",
        410 => "Gone",
        411 => "Length Required",
        413 => "Payload Too Large",
        414 => "URI Too Long",
        415 => "Unsupported Media Type",
        417 => "Expectation Failed",
        422 => "Unprocessable Entity",
        426 => "Upgrade Required",
        429 => "Too Many Requests",
        431 => "Request Header Fields Too Large",
        500 => "Internal Server Error",
        501 => "Not Implemented",
        502 => "Bad Gateway",
        503 => "Service Unavailable",
        504 => "Gateway Timeout",
        505 => "HTTP Version Not Supported",
        _ => "Unknown",
    }
}

/// Whether a response of this status has no body and no `content-length`.
pub fn bodiless(status: u16) -> bool {
    status < 200 || status == 204 || status == 304
}

fn managed(name: &str) -> bool {
    name.eq_ignore_ascii_case("content-length")
        || name.eq_ignore_ascii_case("transfer-encoding")
        || name.eq_ignore_ascii_case("connection")
        || name.eq_ignore_ascii_case("date")
}

fn valid_name(name: &str) -> bool {
    if name.is_empty() {
        return false;
    }
    for &b in name.as_bytes() {
        if !is_token_byte(b) {
            return false;
        }
    }
    true
}

fn valid_value(value: &str) -> bool {
    for &b in value.as_bytes() {
        if (b < 0x20 && b != b'\t') || b == 0x7f {
            return false;
        }
    }
    true
}

/// The bytes of a response's head, up to and with its empty line: the status line, then
/// `headers` in order with their names in lower case, then `content-length` or
/// `transfer-encoding`, then `connection`, then `date`.
///
/// `connection: close` is written when the connection will close; `connection:
/// keep-alive` when an HTTP/1.0 connection stays open.
pub fn encode_head(
    status: u16,
    headers: &[(String, String)],
    delimit: Delimit,
    options: HeadOptions<'_>,
) -> Result<Vec<u8>, ResponseError> {
    if !(100..=999).contains(&status) {
        return Err(ResponseError::BadStatus);
    }
    let mut out = Vec::with_capacity(256);
    out.extend_from_slice(match options.version {
        Version::Http11 => b"HTTP/1.1 ",
        Version::Http10 => b"HTTP/1.0 ",
    });
    push_decimal(u64::from(status), &mut out);
    out.push(b' ');
    out.extend_from_slice(reason(status).as_bytes());
    out.extend_from_slice(b"\r\n");
    for (name, value) in headers {
        if managed(name) {
            continue;
        }
        if !valid_name(name) || !valid_value(value) {
            return Err(ResponseError::BadHeader);
        }
        out.extend_from_slice(name.to_ascii_lowercase().as_bytes());
        out.extend_from_slice(b": ");
        out.extend_from_slice(value.as_bytes());
        out.extend_from_slice(b"\r\n");
    }
    if !bodiless(status) {
        match delimit {
            Delimit::Length(n) => {
                out.extend_from_slice(b"content-length: ");
                push_decimal(n as u64, &mut out);
                out.extend_from_slice(b"\r\n");
            }
            Delimit::Chunked => out.extend_from_slice(b"transfer-encoding: chunked\r\n"),
            Delimit::UntilClose => {}
        }
    }
    if !options.keep_alive {
        out.extend_from_slice(b"connection: close\r\n");
    } else if options.version == Version::Http10 {
        out.extend_from_slice(b"connection: keep-alive\r\n");
    }
    if let Some(date) = options.date
        && valid_value(date)
    {
        out.extend_from_slice(b"date: ");
        out.extend_from_slice(date.as_bytes());
        out.extend_from_slice(b"\r\n");
    }
    out.extend_from_slice(b"\r\n");
    Ok(out)
}

/// The bytes of a whole response with a body of known length. `head_only` (the answer
/// to `HEAD`) writes the head, with the body's length, and no body.
pub fn encode_full(
    status: u16,
    headers: &[(String, String)],
    body: &[u8],
    head_only: bool,
    options: HeadOptions<'_>,
) -> Result<Vec<u8>, ResponseError> {
    let mut out = encode_head(status, headers, Delimit::Length(body.len()), options)?;
    if !head_only && !bodiless(status) {
        out.extend_from_slice(body);
    }
    Ok(out)
}

const DAYS: [&str; 7] = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS: [&str; 12] = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];

/// The `date` header's value for a time in seconds since 1970 (UTC), as
/// `Sun, 06 Nov 1994 08:49:37 GMT`. Years after 9999 are written as 9999-12-31.
pub fn http_date(unix_seconds: u64) -> String {
    // The last second of year 9999.
    let seconds = unix_seconds.min(253_402_300_799);
    let days = seconds / 86_400;
    let in_day = seconds % 86_400;
    // Days to a date, after Howard Hinnant's civil_from_days, for days >= 0.
    let z = days + 719_468;
    let era = z / 146_097;
    let doe = z % 146_097;
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + u64::from(month <= 2);
    let mut out = Vec::with_capacity(29);
    out.extend_from_slice(name_at(&DAYS, (days + 4) % 7).as_bytes());
    out.extend_from_slice(b", ");
    push_padded(day, 2, &mut out);
    out.push(b' ');
    out.extend_from_slice(name_at(&MONTHS, month - 1).as_bytes());
    out.push(b' ');
    push_padded(year, 4, &mut out);
    out.push(b' ');
    push_padded(in_day / 3_600, 2, &mut out);
    out.push(b':');
    push_padded(in_day % 3_600 / 60, 2, &mut out);
    out.push(b':');
    push_padded(in_day % 60, 2, &mut out);
    out.extend_from_slice(b" GMT");
    String::from_utf8(out).unwrap_or_default()
}

fn name_at(names: &[&'static str], index: u64) -> &'static str {
    for (i, name) in names.iter().enumerate() {
        if i as u64 == index {
            return name;
        }
    }
    "???"
}

/// `n` in decimal, with zeros before it up to `width` digits.
fn push_padded(n: u64, width: usize, out: &mut Vec<u8>) {
    let mut digits = Vec::with_capacity(20);
    push_decimal(n, &mut digits);
    let mut pad = digits.len();
    while pad < width {
        out.push(b'0');
        pad += 1;
    }
    out.extend_from_slice(&digits);
}
