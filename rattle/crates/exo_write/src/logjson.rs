//! Reading one line of the write log into its fields, exactly as the reference does.
//!
//! The reference reads a line with `serde_json` 1.0 into structs whose fields all have
//! defaults. Which lines that accepts is part of the format: a line it refuses is a
//! damaged line, and a damaged line neither is an entry nor moves the write order on.
//! `exo_json` reads JSON into a tree, which loses what decides some lines (a key given
//! twice, a number written `1.0`, a struct given as an array), so this module reads
//! the bytes straight into the fields, by these rules, all taken from `serde_json` and
//! the code `serde` derives:
//!
//! - A struct is an object or an array. In an array the fields come in the order they
//!   are declared; an array may end early where the remaining fields have defaults,
//!   and may not hold more elements than there are fields.
//! - In an object a key that is a field (or its alias) may come once; a second time
//!   the line is refused, before its value is read. Any other key is skipped with its
//!   value, which must be well-formed JSON; skipping does not recurse and has no depth
//!   limit, does not check that text is UTF-8 or that `\u` escapes pair up.
//! - A number field takes `0` or digits not starting with `0`, with no sign, fraction
//!   or exponent, that fit the type.
//! - A text field takes a string and not `null`. An optional field takes `null` too.
//! - In a string that is kept, or is a key, a byte below 0x20 is refused; `\u` escapes
//!   must be a character or a well-formed surrogate pair; the result must be UTF-8.
//! - White space is space, tab, line feed and carriage return. Nothing but white space
//!   may follow the value.
//!
//! No function here recurses on its input beyond the fixed nesting of the log's own
//! structs (a line, its read-set, a note), and none panics.

use std::collections::BTreeMap;

use crate::types::NoteRead;

/// A refused line. The reference keeps no reason either: a line is an entry or it is
/// damaged.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Refused;

type Res<T> = Result<T, Refused>;

/// A log line as read back, before it is checked (`RawLine`). Every field may be
/// missing.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RawLine {
    pub v: u32,
    pub id: String,
    pub order: Option<u64>,
    pub time: String,
    pub session: String,
    pub author: String,
    pub note: String,
    pub before: Option<String>,
    pub after: Option<String>,
    pub lines: Vec<String>,
    pub served: RawReadSet,
    pub write: Option<String>,
    pub vault: String,
    pub notes: Vec<RawReadNote>,
}

/// A note of a read line, before it is checked.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RawReadNote {
    pub path: String,
    pub checksum: String,
    pub at: Option<u64>,
}

/// The read-set of an entry.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RawReadSet {
    pub code: Vec<String>,
    pub commits: Vec<String>,
    pub notes: Vec<NoteRead>,
    pub tools: BTreeMap<String, u64>,
}

struct Reader<'a> {
    bytes: &'a [u8],
    at: usize,
}

impl<'a> Reader<'a> {
    fn peek(&self) -> Option<u8> {
        self.bytes.get(self.at).copied()
    }

    fn eat(&mut self) {
        self.at = self.at.saturating_add(1);
    }

    fn next(&mut self) -> Option<u8> {
        let b = self.peek();
        if b.is_some() {
            self.eat();
        }
        b
    }

    /// Skips white space and returns the byte after it.
    fn after_space(&mut self) -> Option<u8> {
        loop {
            match self.peek() {
                Some(b' ') | Some(b'\n') | Some(b'\t') | Some(b'\r') => self.eat(),
                other => return other,
            }
        }
    }

    /// The rest of a word whose first byte was eaten: `ull`, `rue`, `alse`.
    fn ident(&mut self, rest: &[u8]) -> Res<()> {
        for expected in rest {
            if self.next() != Some(*expected) {
                return Err(Refused);
            }
        }
        Ok(())
    }

    fn hex4(&mut self) -> Res<u32> {
        let mut n = 0u32;
        for _ in 0..4 {
            let digit = match self.next() {
                Some(b) => match (b as char).to_digit(16) {
                    Some(digit) => digit,
                    None => return Err(Refused),
                },
                None => return Err(Refused),
            };
            n = n * 16 + digit;
        }
        Ok(n)
    }

    /// A string whose opening quote was eaten, as text.
    fn string_body(&mut self) -> Res<String> {
        let mut out: Vec<u8> = Vec::new();
        loop {
            let b = match self.next() {
                Some(b) => b,
                None => return Err(Refused),
            };
            if b == b'"' {
                break;
            }
            if b < 0x20 {
                return Err(Refused);
            }
            if b != b'\\' {
                out.push(b);
                continue;
            }
            let escape = match self.next() {
                Some(escape) => escape,
                None => return Err(Refused),
            };
            match escape {
                b'"' => out.push(b'"'),
                b'\\' => out.push(b'\\'),
                b'/' => out.push(b'/'),
                b'b' => out.push(0x08),
                b'f' => out.push(0x0C),
                b'n' => out.push(b'\n'),
                b'r' => out.push(b'\r'),
                b't' => out.push(b'\t'),
                b'u' => {
                    let first = self.hex4()?;
                    let code = if (0xDC00..=0xDFFF).contains(&first) {
                        return Err(Refused);
                    } else if (0xD800..=0xDBFF).contains(&first) {
                        if self.next() != Some(b'\\') {
                            return Err(Refused);
                        }
                        if self.next() != Some(b'u') {
                            return Err(Refused);
                        }
                        let second = self.hex4()?;
                        if !(0xDC00..=0xDFFF).contains(&second) {
                            return Err(Refused);
                        }
                        (((first - 0xD800) << 10) | (second - 0xDC00)) + 0x1_0000
                    } else {
                        first
                    };
                    let c = match char::from_u32(code) {
                        Some(c) => c,
                        None => return Err(Refused),
                    };
                    let mut utf8 = [0u8; 4];
                    out.extend_from_slice(c.encode_utf8(&mut utf8).as_bytes());
                }
                _ => return Err(Refused),
            }
        }
        match String::from_utf8(out) {
            Ok(text) => Ok(text),
            Err(_) => Err(Refused),
        }
    }

    /// A string whose opening quote was eaten, skipped.
    fn skip_string_body(&mut self) -> Res<()> {
        loop {
            let b = match self.next() {
                Some(b) => b,
                None => return Err(Refused),
            };
            if b == b'"' {
                return Ok(());
            }
            if b < 0x20 {
                return Err(Refused);
            }
            if b != b'\\' {
                continue;
            }
            match self.next() {
                Some(b'"') | Some(b'\\') | Some(b'/') | Some(b'b') | Some(b'f') | Some(b'n')
                | Some(b'r') | Some(b't') => {}
                Some(b'u') => {
                    self.hex4()?;
                }
                _ => return Err(Refused),
            }
        }
    }

    fn skip_digits(&mut self) -> bool {
        let mut any = false;
        while let Some(b'0'..=b'9') = self.peek() {
            self.eat();
            any = true;
        }
        any
    }

    /// A number without its sign, skipped.
    fn skip_number(&mut self) -> Res<()> {
        match self.next() {
            Some(b'0') => {
                if let Some(b'0'..=b'9') = self.peek() {
                    return Err(Refused);
                }
            }
            Some(b'1'..=b'9') => {
                self.skip_digits();
            }
            _ => return Err(Refused),
        }
        if self.peek() == Some(b'.') {
            self.eat();
            if !self.skip_digits() {
                return Err(Refused);
            }
        }
        if matches!(self.peek(), Some(b'e') | Some(b'E')) {
            self.eat();
            if matches!(self.peek(), Some(b'+') | Some(b'-')) {
                self.eat();
            }
            match self.next() {
                Some(b'0'..=b'9') => {}
                _ => return Err(Refused),
            }
            self.skip_digits();
        }
        Ok(())
    }

    /// Skips one value of any shape. `open` holds the brackets and braces not yet
    /// closed, so nothing here recurses.
    fn skip_value(&mut self) -> Res<()> {
        let mut open: Vec<u8> = Vec::new();
        let mut enclosing: Option<u8> = None;
        loop {
            let peek = match self.after_space() {
                Some(b) => b,
                None => return Err(Refused),
            };
            let opened = match peek {
                b'n' => {
                    self.eat();
                    self.ident(b"ull")?;
                    None
                }
                b't' => {
                    self.eat();
                    self.ident(b"rue")?;
                    None
                }
                b'f' => {
                    self.eat();
                    self.ident(b"alse")?;
                    None
                }
                b'-' => {
                    self.eat();
                    self.skip_number()?;
                    None
                }
                b'0'..=b'9' => {
                    self.skip_number()?;
                    None
                }
                b'"' => {
                    self.eat();
                    self.skip_string_body()?;
                    None
                }
                b'[' | b'{' => {
                    if let Some(outer) = enclosing.take() {
                        open.push(outer);
                    }
                    self.eat();
                    Some(peek)
                }
                _ => return Err(Refused),
            };
            let mut accept_comma;
            let mut frame;
            match opened {
                Some(new) => {
                    accept_comma = false;
                    frame = new;
                }
                None => match enclosing.take() {
                    Some(outer) => {
                        accept_comma = true;
                        frame = outer;
                    }
                    None => return Ok(()),
                },
            }
            // Close what ends here; stop at the next element.
            loop {
                let next = match self.after_space() {
                    Some(b) => b,
                    None => return Err(Refused),
                };
                if next == b',' && accept_comma {
                    self.eat();
                    break;
                }
                let closes = (next == b']' && frame == b'[') || (next == b'}' && frame == b'{');
                if !closes {
                    if accept_comma {
                        return Err(Refused);
                    }
                    break;
                }
                self.eat();
                frame = match open.pop() {
                    Some(outer) => outer,
                    None => return Ok(()),
                };
                accept_comma = true;
            }
            if frame == b'{' {
                match self.after_space() {
                    Some(b'"') => self.eat(),
                    _ => return Err(Refused),
                }
                self.skip_string_body()?;
                match self.after_space() {
                    Some(b':') => self.eat(),
                    _ => return Err(Refused),
                }
            }
            enclosing = Some(frame);
        }
    }

    // --- typed values ---

    fn string(&mut self) -> Res<String> {
        match self.after_space() {
            Some(b'"') => {
                self.eat();
                self.string_body()
            }
            _ => Err(Refused),
        }
    }

    /// True when the value is `null`, which is then eaten.
    fn null(&mut self) -> Res<bool> {
        match self.after_space() {
            Some(b'n') => {
                self.eat();
                self.ident(b"ull")?;
                Ok(true)
            }
            _ => Ok(false),
        }
    }

    fn opt_string(&mut self) -> Res<Option<String>> {
        if self.null()? {
            return Ok(None);
        }
        Ok(Some(self.string()?))
    }

    fn u64(&mut self) -> Res<u64> {
        let first = match self.after_space() {
            Some(b) => b,
            None => return Err(Refused),
        };
        let mut n: u64;
        match first {
            b'0' => {
                self.eat();
                if let Some(b'0'..=b'9') = self.peek() {
                    return Err(Refused);
                }
                n = 0;
            }
            b'1'..=b'9' => {
                self.eat();
                n = u64::from(first - b'0');
                while let Some(digit @ b'0'..=b'9') = self.peek() {
                    self.eat();
                    n = match n.checked_mul(10) {
                        Some(n) => n,
                        None => return Err(Refused),
                    };
                    n = match n.checked_add(u64::from(digit - b'0')) {
                        Some(n) => n,
                        None => return Err(Refused),
                    };
                }
            }
            _ => return Err(Refused),
        }
        // A fraction or an exponent makes it a float, which no field takes.
        if matches!(self.peek(), Some(b'.') | Some(b'e') | Some(b'E')) {
            return Err(Refused);
        }
        Ok(n)
    }

    fn opt_u64(&mut self) -> Res<Option<u64>> {
        if self.null()? {
            return Ok(None);
        }
        Ok(Some(self.u64()?))
    }

    fn u32(&mut self) -> Res<u32> {
        match u32::try_from(self.u64()?) {
            Ok(n) => Ok(n),
            Err(_) => Err(Refused),
        }
    }

    // --- arrays and objects ---

    /// Whether an array has another element; eats the comma before it.
    fn next_element(&mut self, first: bool) -> Res<bool> {
        match self.after_space() {
            Some(b']') => Ok(false),
            Some(b',') => {
                if first {
                    // The element that is read next refuses it.
                    return Ok(true);
                }
                self.eat();
                match self.after_space() {
                    Some(b']') => Err(Refused),
                    Some(_) => Ok(true),
                    None => Err(Refused),
                }
            }
            Some(_) => {
                if first {
                    Ok(true)
                } else {
                    Err(Refused)
                }
            }
            None => Err(Refused),
        }
    }

    /// The end of an array whose elements were read: `]`.
    fn end_seq(&mut self) -> Res<()> {
        match self.after_space() {
            Some(b']') => {
                self.eat();
                Ok(())
            }
            _ => Err(Refused),
        }
    }

    /// The next key of an object and its colon; `None` at the closing brace, which is
    /// eaten.
    fn next_key(&mut self, first: bool) -> Res<Option<String>> {
        let peek = match self.after_space() {
            Some(b) => b,
            None => return Err(Refused),
        };
        match peek {
            b'}' => {
                self.eat();
                return Ok(None);
            }
            b',' => {
                if first {
                    return Err(Refused);
                }
                self.eat();
                match self.after_space() {
                    Some(b'"') => {}
                    _ => return Err(Refused),
                }
            }
            b'"' => {
                if !first {
                    return Err(Refused);
                }
            }
            _ => return Err(Refused),
        }
        self.eat();
        let key = self.string_body()?;
        match self.after_space() {
            Some(b':') => self.eat(),
            _ => return Err(Refused),
        }
        Ok(Some(key))
    }

    fn strings(&mut self) -> Res<Vec<String>> {
        match self.after_space() {
            Some(b'[') => self.eat(),
            _ => return Err(Refused),
        }
        let mut out = Vec::new();
        let mut first = true;
        while self.next_element(first)? {
            first = false;
            out.push(self.string()?);
        }
        self.end_seq()?;
        Ok(out)
    }

    fn tools(&mut self) -> Res<BTreeMap<String, u64>> {
        match self.after_space() {
            Some(b'{') => self.eat(),
            _ => return Err(Refused),
        }
        let mut out = BTreeMap::new();
        let mut first = true;
        loop {
            let key = match self.next_key(first)? {
                Some(key) => key,
                None => break,
            };
            first = false;
            let count = self.u64()?;
            out.insert(key, count);
        }
        Ok(out)
    }

    fn list<T: Fields>(&mut self) -> Res<Vec<T>> {
        match self.after_space() {
            Some(b'[') => self.eat(),
            _ => return Err(Refused),
        }
        let mut out = Vec::new();
        let mut first = true;
        while self.next_element(first)? {
            first = false;
            out.push(self.record::<T>()?);
        }
        self.end_seq()?;
        Ok(out)
    }

    /// A struct: an object by field name, or an array by field position.
    fn record<T: Fields>(&mut self) -> Res<T> {
        let mut out = T::default();
        let mut seen = [false; MAX_FIELDS];
        match self.after_space() {
            Some(b'[') => {
                self.eat();
                let mut first = true;
                for index in 0..T::COUNT {
                    if self.next_element(first)? {
                        first = false;
                        out.read(index, self)?;
                        if let Some(slot) = seen.get_mut(index) {
                            *slot = true;
                        }
                    }
                }
                self.end_seq()?;
            }
            Some(b'{') => {
                self.eat();
                let mut first = true;
                loop {
                    let key = match self.next_key(first)? {
                        Some(key) => key,
                        None => break,
                    };
                    first = false;
                    match T::index(&key) {
                        Some(index) => {
                            match seen.get_mut(index) {
                                Some(slot) => {
                                    if *slot {
                                        return Err(Refused);
                                    }
                                    *slot = true;
                                }
                                None => return Err(Refused),
                            }
                            out.read(index, self)?;
                        }
                        None => self.skip_value()?,
                    }
                }
            }
            _ => return Err(Refused),
        }
        for index in 0..T::COUNT {
            if T::required(index) && seen.get(index).copied() != Some(true) {
                return Err(Refused);
            }
        }
        Ok(out)
    }
}

/// The most fields a struct of the log has.
const MAX_FIELDS: usize = 14;

/// A struct of the log: its fields by name and by position.
trait Fields: Default {
    /// How many fields, at most [`MAX_FIELDS`].
    const COUNT: usize;
    /// The position of the field a key names.
    fn index(key: &str) -> Option<usize>;
    /// True for a field with no default.
    fn required(index: usize) -> bool;
    /// Reads the value of field `index`.
    fn read(&mut self, index: usize, reader: &mut Reader<'_>) -> Res<()>;
}

impl Fields for RawLine {
    const COUNT: usize = 14;

    fn index(key: &str) -> Option<usize> {
        match key {
            "v" => Some(0),
            "id" => Some(1),
            "order" => Some(2),
            "time" => Some(3),
            "session" => Some(4),
            "author" => Some(5),
            "note" => Some(6),
            "before" => Some(7),
            "after" => Some(8),
            "lines" => Some(9),
            "served" | "read_set" => Some(10),
            "write" => Some(11),
            "vault" => Some(12),
            "notes" => Some(13),
            _ => None,
        }
    }

    fn required(_index: usize) -> bool {
        false
    }

    fn read(&mut self, index: usize, r: &mut Reader<'_>) -> Res<()> {
        match index {
            0 => self.v = r.u32()?,
            1 => self.id = r.string()?,
            2 => self.order = r.opt_u64()?,
            3 => self.time = r.string()?,
            4 => self.session = r.string()?,
            5 => self.author = r.string()?,
            6 => self.note = r.string()?,
            7 => self.before = r.opt_string()?,
            8 => self.after = r.opt_string()?,
            9 => self.lines = r.strings()?,
            10 => self.served = r.record::<RawReadSet>()?,
            11 => self.write = r.opt_string()?,
            12 => self.vault = r.string()?,
            13 => self.notes = r.list::<RawReadNote>()?,
            _ => return Err(Refused),
        }
        Ok(())
    }
}

impl Fields for RawReadSet {
    const COUNT: usize = 4;

    fn index(key: &str) -> Option<usize> {
        match key {
            "code" => Some(0),
            "commits" => Some(1),
            "notes" => Some(2),
            "tools" => Some(3),
            _ => None,
        }
    }

    fn required(_index: usize) -> bool {
        false
    }

    fn read(&mut self, index: usize, r: &mut Reader<'_>) -> Res<()> {
        match index {
            0 => self.code = r.strings()?,
            1 => self.commits = r.strings()?,
            2 => self.notes = r.list::<NoteRead>()?,
            3 => self.tools = r.tools()?,
            _ => return Err(Refused),
        }
        Ok(())
    }
}

impl Fields for NoteRead {
    const COUNT: usize = 3;

    fn index(key: &str) -> Option<usize> {
        match key {
            "vault" => Some(0),
            "path" => Some(1),
            "checksum" => Some(2),
            _ => None,
        }
    }

    fn required(index: usize) -> bool {
        index != 0
    }

    fn read(&mut self, index: usize, r: &mut Reader<'_>) -> Res<()> {
        match index {
            0 => self.vault = r.string()?,
            1 => self.path = r.string()?,
            2 => self.checksum = r.string()?,
            _ => return Err(Refused),
        }
        Ok(())
    }
}

impl Fields for RawReadNote {
    const COUNT: usize = 3;

    fn index(key: &str) -> Option<usize> {
        match key {
            "path" => Some(0),
            "checksum" => Some(1),
            "at" => Some(2),
            _ => None,
        }
    }

    fn required(_index: usize) -> bool {
        false
    }

    fn read(&mut self, index: usize, r: &mut Reader<'_>) -> Res<()> {
        match index {
            0 => self.path = r.string()?,
            1 => self.checksum = r.string()?,
            2 => self.at = r.opt_u64()?,
            _ => return Err(Refused),
        }
        Ok(())
    }
}

/// Reads one line of the log from its bytes, which need not be UTF-8 (`from_slice`).
pub fn read_raw_line(bytes: &[u8]) -> Result<RawLine, Refused> {
    let mut reader = Reader { bytes, at: 0 };
    let line = reader.record::<RawLine>()?;
    match reader.after_space() {
        None => Ok(line),
        Some(_) => Err(Refused),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ok(text: &str) -> RawLine {
        match read_raw_line(text.as_bytes()) {
            Ok(line) => line,
            Err(_) => panic!("refused: {text}"),
        }
    }

    fn refused(text: &str) -> bool {
        read_raw_line(text.as_bytes()).is_err()
    }

    #[test]
    fn an_object_by_name() {
        let line = ok(
            r#" {"v":1,"id":"a.1","order":7,"time":"t","session":"s","author":"x","note":"n.md","before":null,"after":"sha","lines":["- a","- b"],"served":{"code":["c"],"commits":[],"notes":[{"path":"p","checksum":"k"},{"vault":"org","path":"q","checksum":"k"}],"tools":{"b":2,"a":1}},"extra":[{"deep":[1.5e3,true,null]}]} "#,
        );
        assert_eq!((line.v, line.id.as_str(), line.order), (1, "a.1", Some(7)));
        assert_eq!(line.before, None);
        assert_eq!(line.after.as_deref(), Some("sha"));
        assert_eq!(line.lines, vec!["- a".to_string(), "- b".to_string()]);
        assert_eq!(line.served.notes.len(), 2);
        assert_eq!(line.served.notes[1].vault, "org");
        assert_eq!(line.served.tools.get("b"), Some(&2));
        assert_eq!(ok("{}"), RawLine::default());
        assert_eq!(
            ok("{\"read_set\":{\"code\":[\"x\"]}}").served.code,
            vec!["x".to_string()]
        );
    }

    #[test]
    fn an_array_by_position() {
        let line = ok(
            r#"[1,"a.1",null,"t","s","x","n.md",null,"k",["l"],[["c"],[],[["org","p","k"]],{}],null,"v",[["p","k",3]]]"#,
        );
        assert_eq!(line.id, "a.1");
        assert_eq!(line.served.notes[0].path, "p");
        assert_eq!(line.notes[0].at, Some(3));
        assert_eq!(ok("[]"), RawLine::default());
        assert_eq!(ok("[1]").v, 1);
        // One element too many.
        assert!(refused(
            r#"[1,"a",null,"t","s","x","n",null,null,[],[],null,"v",[],0]"#
        ));
        // A read-set note needs its path and checksum, also by position.
        assert!(refused(r#"{"served":{"notes":[["org"]]}}"#));
        assert!(refused(
            r#"{"served":{"notes":[{"vault":"org","path":"p"}]}}"#
        ));
        assert!(refused("[1,]"));
        assert!(refused("[1 2]"));
    }

    #[test]
    fn what_is_refused() {
        for text in [
            "",
            "null",
            "1",
            "\"x\"",
            "{",
            "{\"v\":1",
            "{\"v\":1,}",
            "{,}",
            "{\"v\" 1}",
            "{\"v\":1}x",
            "{\"v\":1}{}",
            "{v:1}",
            "{\"v\":1 \"id\":\"a\"}",
            // Numbers.
            "{\"v\":-1}",
            "{\"v\":1.0}",
            "{\"v\":1e0}",
            "{\"v\":01}",
            "{\"v\":4294967296}",
            "{\"v\":\"1\"}",
            "{\"v\":null}",
            "{\"order\":18446744073709551616}",
            "{\"order\":-0}",
            "{\"order\":1.5}",
            // Text.
            "{\"id\":null}",
            "{\"id\":1}",
            "{\"id\":\"a\nb\"}",
            "{\"id\":\"\\x\"}",
            "{\"id\":\"\\ud800\"}",
            "{\"id\":\"\\udc00\"}",
            "{\"id\":\"\\ud800\\u0041\"}",
            "{\"id\":\"\\u12\"}",
            "{\"id\":\"abc}",
            // A field twice, also under its alias.
            "{\"v\":1,\"v\":1}",
            "{\"served\":{},\"read_set\":{}}",
            // What is skipped must still be JSON.
            "{\"x\":}",
            "{\"x\":tru}",
            "{\"x\":[1,]}",
            "{\"x\":{\"a\"}}",
            "{\"x\":01}",
            "{\"x\":1.}",
            "{\"x\":1e}",
            "{\"x\":\"\\q\"}",
            "{\"x\":[}",
            "{\"x\":-}",
            "{\"x\":\"a\u{1}\"}",
            "{\"x\":{1:2}}",
            "{\"x\":[1 2]}",
        ] {
            assert!(refused(text), "{text:?}");
        }
    }

    #[test]
    fn what_is_taken() {
        for text in [
            "{\"v\":0}",
            "{\"v\":4294967295}",
            "{\"order\":18446744073709551615}",
            "{\"order\":null}",
            "{\"before\":null,\"after\":null,\"write\":null}",
            "\t{ \"v\" : 1 , \"id\" : \"a\" }\r\n",
            "{\"x\":-0.5E+3}",
            "{\"x\":\"\\ud800\"}",
            "{\"x\":\"\\udc00\\u0041\"}",
            "{\"x\":[[[[{\"a\":[]}]]]]}",
            "{\"x\":1,\"x\":2}",
            "{\"id\":\"\\ud83d\\ude00\\u00e9\\n\\/\"}",
            "{\"served\":{\"tools\":{\"a\":1,\"a\":2}}}",
            "{\"\\u0076\":1}",
        ] {
            assert!(!refused(text), "{text:?}");
        }
        assert_eq!(
            ok("{\"id\":\"\\ud83d\\ude00\\u00e9\\n\\/\"}").id,
            "\u{1F600}\u{e9}\n/"
        );
        assert_eq!(ok("{\"\\u0076\":1}").v, 1);
        assert_eq!(
            ok("{\"served\":{\"tools\":{\"a\":1,\"a\":2}}}")
                .served
                .tools
                .get("a"),
            Some(&2)
        );
    }

    #[test]
    fn bytes_that_are_not_text() {
        // Kept text must be UTF-8; skipped text need not be.
        assert!(read_raw_line(b"{\"id\":\"\xff\"}").is_err());
        assert!(read_raw_line(b"{\"\xff\":1}").is_err());
        assert!(read_raw_line(b"{\"x\":\"\xff\"}").is_ok());
        assert!(read_raw_line(b"{\"x\":{\"k\":\"\xff\"}}").is_ok());
    }

    #[test]
    fn skipping_does_not_recurse() {
        let depth = 200_000;
        let mut text = String::from("{\"x\":");
        for _ in 0..depth {
            text.push('[');
        }
        for _ in 0..depth {
            text.push(']');
        }
        text.push('}');
        assert!(!refused(&text));
        text.pop();
        text.pop();
        text.push('}');
        assert!(refused(&text));
    }
}
