//! The words `serde_json` 1.0 has for text that is not JSON, with its line and column.
//!
//! The reference's HTTP transport puts that text into its `400` body (`Parse error:
//! expected value at line 1 column 1`), so to answer with the same bytes this module
//! walks the input the way `serde_json`'s reader does when it builds a `Value`, and
//! stops where it stops. It decides nothing: whether text is JSON is `exo_json`'s
//! call, and this is asked only for text `exo_json` refused.
//!
//! No recursion: open arrays and objects are a stack, at most 127 deep, as in
//! `serde_json`.

/// `serde_json`'s limit: the 128th open array or object is refused.
const DEPTH: usize = 128;

struct Reader<'a> {
    text: &'a [u8],
    at: usize,
}

/// One open array or object.
#[derive(Clone, Copy)]
struct Open {
    object: bool,
    first: bool,
}

enum Scan {
    Good,
    Bad(String),
}

impl Reader<'_> {
    fn peek(&self) -> Option<u8> {
        self.text.get(self.at).copied()
    }

    fn eat(&mut self) {
        self.at = self.at.saturating_add(1);
    }

    fn next(&mut self) -> Option<u8> {
        let byte = self.peek();
        if byte.is_some() {
            self.eat();
        }
        byte
    }

    fn skip_space(&mut self) -> Option<u8> {
        loop {
            match self.peek() {
                Some(b' ') | Some(b'\n') | Some(b'\t') | Some(b'\r') => self.eat(),
                other => return other,
            }
        }
    }

    /// `what at line L column C`, counting the first `upto` bytes as read.
    fn located(&self, what: &str, upto: usize) -> String {
        located(self.text, what, upto)
    }

    /// An error at what has been read.
    fn here(&self, what: &str) -> String {
        self.located(what, self.at)
    }

    /// An error at the byte being looked at, counted as read.
    fn ahead(&self, what: &str) -> String {
        self.located(what, self.at.saturating_add(1).min(self.text.len()))
    }

    fn word(&mut self, rest: &[u8]) -> Scan {
        for expected in rest {
            match self.next() {
                None => return Scan::Bad(self.here(EOF_VALUE)),
                Some(found) => {
                    if found != *expected {
                        return Scan::Bad(self.here("expected ident"));
                    }
                }
            }
        }
        Scan::Good
    }

    fn digits(&mut self) -> usize {
        let mut count = 0usize;
        while let Some(b'0'..=b'9') = self.peek() {
            self.eat();
            count = count.saturating_add(1);
        }
        count
    }

    /// A number whose sign, if any, has been read.
    fn number(&mut self, start: usize) -> Scan {
        match self.next() {
            Some(b'0') => {
                if let Some(b'0'..=b'9') = self.peek() {
                    return Scan::Bad(self.ahead("invalid number"));
                }
            }
            Some(b'1'..=b'9') => {
                self.digits();
            }
            Some(_) => return Scan::Bad(self.here("invalid number")),
            None => return Scan::Bad(self.here(EOF_VALUE)),
        }
        if self.peek() == Some(b'.') {
            self.eat();
            if self.digits() == 0 {
                return match self.peek() {
                    Some(_) => Scan::Bad(self.ahead("invalid number")),
                    None => Scan::Bad(self.ahead(EOF_VALUE)),
                };
            }
        }
        if let Some(b'e') | Some(b'E') = self.peek() {
            self.eat();
            if let Some(b'+') | Some(b'-') = self.peek() {
                self.eat();
            }
            match self.next() {
                None => return Scan::Bad(self.here(EOF_VALUE)),
                Some(b'0'..=b'9') => {}
                Some(_) => return Scan::Bad(self.here("invalid number")),
            }
            self.digits();
        }
        // The grammar holds; what is left to refuse is a size no float has.
        let token = self.text.get(start..self.at).unwrap_or(&[]);
        if let Err(error) = exo_json::parse_bytes(token)
            && error.kind == exo_json::ErrorKind::NumberOutOfRange
        {
            return Scan::Bad(self.here("number out of range"));
        }
        Scan::Good
    }

    fn hex4(&mut self) -> Result<u32, String> {
        let digits = match self.text.get(self.at..self.at.saturating_add(4)) {
            Some(digits) => digits,
            None => {
                self.at = self.text.len();
                return Err(self.here(EOF_STRING));
            }
        };
        self.at = self.at.saturating_add(4);
        let mut value = 0u32;
        for digit in digits {
            let nibble = match digit {
                b'0'..=b'9' => u32::from(digit.wrapping_sub(b'0')),
                b'a'..=b'f' => u32::from(digit.wrapping_sub(b'a')).saturating_add(10),
                b'A'..=b'F' => u32::from(digit.wrapping_sub(b'A')).saturating_add(10),
                _ => return Err(self.here("invalid escape")),
            };
            value = (value << 4) | nibble;
        }
        Ok(value)
    }

    fn escape(&mut self) -> Scan {
        let Some(kind) = self.next() else {
            return Scan::Bad(self.here(EOF_STRING));
        };
        match kind {
            b'"' | b'\\' | b'/' | b'b' | b'f' | b'n' | b'r' | b't' => Scan::Good,
            b'u' => {
                let first = match self.hex4() {
                    Ok(unit) => unit,
                    Err(text) => return Scan::Bad(text),
                };
                if (0xDC00..=0xDFFF).contains(&first) {
                    return Scan::Bad(self.here("lone leading surrogate in hex escape"));
                }
                if !(0xD800..=0xDBFF).contains(&first) {
                    return Scan::Good;
                }
                for expected in *b"\\u" {
                    match self.peek() {
                        None => return Scan::Bad(self.here(EOF_STRING)),
                        Some(found) => {
                            self.eat();
                            if found != expected {
                                return Scan::Bad(self.here("unexpected end of hex escape"));
                            }
                        }
                    }
                }
                match self.hex4() {
                    Err(text) => Scan::Bad(text),
                    Ok(second) => {
                        if (0xDC00..=0xDFFF).contains(&second) {
                            Scan::Good
                        } else {
                            Scan::Bad(self.here("lone leading surrogate in hex escape"))
                        }
                    }
                }
            }
            _ => Scan::Bad(self.here("invalid escape")),
        }
    }

    /// A string whose opening quote has been read.
    fn string(&mut self) -> Scan {
        let start = self.at;
        loop {
            match self.next() {
                None => return Scan::Bad(self.here(EOF_STRING)),
                Some(b'"') => {
                    let body = self
                        .text
                        .get(start..self.at.saturating_sub(1))
                        .unwrap_or(&[]);
                    if std::str::from_utf8(body).is_err() {
                        // serde_json finds this before it steps over the quote.
                        return Scan::Bad(
                            self.located("invalid unicode code point", self.at.saturating_sub(1)),
                        );
                    }
                    return Scan::Good;
                }
                Some(b'\\') => {
                    if let Scan::Bad(text) = self.escape() {
                        return Scan::Bad(text);
                    }
                }
                Some(byte) => {
                    if byte < 0x20 {
                        return Scan::Bad(self.here(
                            "control character (\\u0000-\\u001F) found while parsing a string",
                        ));
                    }
                }
            }
        }
    }
}

/// `what at line L column C` as `serde_json` counts: the line is one more than the
/// line ends among the first `upto` bytes of `text`, the column the bytes after the
/// last of them.
pub fn located(text: &[u8], what: &str, upto: usize) -> String {
    let mut line = 1usize;
    let mut column = 0usize;
    for byte in text.iter().take(upto) {
        if *byte == b'\n' {
            line = line.saturating_add(1);
            column = 0;
        } else {
            column = column.saturating_add(1);
        }
    }
    format!("{what} at line {line} column {column}")
}

const EOF_VALUE: &str = "EOF while parsing a value";
const EOF_STRING: &str = "EOF while parsing a string";

/// What `serde_json::from_slice::<Value>` says of `text`, or `None` when it finds
/// nothing wrong.
pub fn error_text(text: &[u8]) -> Option<String> {
    let mut reader = Reader { text, at: 0 };
    let mut open: Vec<Open> = Vec::new();
    loop {
        // A value starts here.
        let Some(first) = reader.skip_space() else {
            return Some(reader.ahead(EOF_VALUE));
        };
        let scan = match first {
            b'n' => {
                reader.eat();
                reader.word(b"ull")
            }
            b't' => {
                reader.eat();
                reader.word(b"rue")
            }
            b'f' => {
                reader.eat();
                reader.word(b"alse")
            }
            b'-' => {
                let start = reader.at;
                reader.eat();
                reader.number(start)
            }
            b'0'..=b'9' => {
                let start = reader.at;
                reader.number(start)
            }
            b'"' => {
                reader.eat();
                reader.string()
            }
            b'[' | b'{' => {
                if open.len().saturating_add(1) >= DEPTH {
                    return Some(reader.ahead("recursion limit exceeded"));
                }
                reader.eat();
                open.push(Open {
                    object: first == b'{',
                    first: true,
                });
                Scan::Good
            }
            _ => return Some(reader.ahead("expected value")),
        };
        if let Scan::Bad(text) = scan {
            return Some(text);
        }
        // What follows a value, or the start of a container: the next element, the
        // next key, or the ends of the containers that are finished.
        loop {
            let Some(top) = open.last().copied() else {
                return reader
                    .skip_space()
                    .map(|_| reader.ahead("trailing characters"));
            };
            let peek = reader.skip_space();
            if top.object {
                let Some(mut peek) = peek else {
                    return Some(reader.ahead("EOF while parsing an object"));
                };
                if peek == b'}' {
                    reader.eat();
                    open.pop();
                    continue;
                }
                if top.first {
                    if let Some(slot) = open.last_mut() {
                        slot.first = false;
                    }
                } else if peek == b',' {
                    reader.eat();
                    match reader.skip_space() {
                        Some(next) => peek = next,
                        None => return Some(reader.ahead(EOF_VALUE)),
                    }
                } else {
                    return Some(reader.ahead("expected `,` or `}`"));
                }
                if peek == b'}' {
                    return Some(reader.ahead("trailing comma"));
                }
                if peek != b'"' {
                    return Some(reader.ahead("key must be a string"));
                }
                reader.eat();
                if let Scan::Bad(text) = reader.string() {
                    return Some(text);
                }
                match reader.skip_space() {
                    Some(b':') => reader.eat(),
                    Some(_) => return Some(reader.ahead("expected `:`")),
                    None => return Some(reader.ahead("EOF while parsing an object")),
                }
                break;
            }
            let Some(peek) = peek else {
                return Some(reader.ahead("EOF while parsing a list"));
            };
            if peek == b']' {
                reader.eat();
                open.pop();
                continue;
            }
            if top.first {
                if let Some(slot) = open.last_mut() {
                    slot.first = false;
                }
            } else if peek == b',' {
                reader.eat();
                match reader.skip_space() {
                    Some(b']') => return Some(reader.ahead("trailing comma")),
                    Some(_) => {}
                    None => return Some(reader.ahead(EOF_VALUE)),
                }
            } else {
                return Some(reader.ahead("expected `,` or `]`"));
            }
            break;
        }
    }
}
