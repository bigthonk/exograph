//! exo_der: a strict reader of DER (ITU-T X.690), the encoding of X.509 certificates,
//! for the git transport's certificate checks (issue #7).
//!
//! Strict means DER, not BER: lengths in the shortest form, no indefinite lengths, no
//! multi-byte tags, INTEGERs without needless leading bytes, BOOLEANs of 00 or FF only,
//! and times in exactly the forms RFC 5280 (section 4.1.2.5) allows. Anything else is an
//! error, so a certificate has one reading.
//!
//! Nothing panics on any input: every slice is taken after a bounds check, and lengths
//! are added with `checked_add`. Nothing recurses: a caller walks nested values by making
//! a `Reader` over a value's contents.

/// The tags this crate's callers use.
pub mod tag {
    pub const BOOLEAN: u8 = 0x01;
    pub const INTEGER: u8 = 0x02;
    pub const BIT_STRING: u8 = 0x03;
    pub const OCTET_STRING: u8 = 0x04;
    pub const NULL: u8 = 0x05;
    pub const OID: u8 = 0x06;
    pub const UTF8_STRING: u8 = 0x0c;
    pub const PRINTABLE_STRING: u8 = 0x13;
    pub const IA5_STRING: u8 = 0x16;
    pub const UTC_TIME: u8 = 0x17;
    pub const GENERALIZED_TIME: u8 = 0x18;
    pub const SEQUENCE: u8 = 0x30;
    pub const SET: u8 = 0x31;

    /// `[n]` EXPLICIT or a constructed IMPLICIT context-specific tag.
    pub const fn context_constructed(n: u8) -> u8 {
        0xa0 | (n & 0x1f)
    }

    /// `[n]` IMPLICIT on a primitive type.
    pub const fn context_primitive(n: u8) -> u8 {
        0x80 | (n & 0x1f)
    }
}

/// Why a DER value was refused. One case is enough: a certificate that is not strict DER
/// is refused whatever the reason.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DerError;

impl std::fmt::Display for DerError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("malformed DER")
    }
}

impl std::error::Error for DerError {}

/// One value: its tag, its contents, and its whole encoding (header and contents).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Tlv<'a> {
    pub tag: u8,
    pub value: &'a [u8],
    pub raw: &'a [u8],
}

/// Reads values one after another from a byte slice.
#[derive(Clone, Debug)]
pub struct Reader<'a> {
    data: &'a [u8],
    pos: usize,
}

impl<'a> Reader<'a> {
    pub fn new(data: &'a [u8]) -> Reader<'a> {
        Reader { data, pos: 0 }
    }

    /// True when every byte has been read.
    pub fn is_empty(&self) -> bool {
        self.pos >= self.data.len()
    }

    /// The tag of the next value, without reading it.
    pub fn peek_tag(&self) -> Option<u8> {
        if self.pos < self.data.len() {
            Some(self.data[self.pos])
        } else {
            None
        }
    }

    /// The next value.
    pub fn read(&mut self) -> Result<Tlv<'a>, DerError> {
        let start = self.pos;
        let tag = self.byte()?;
        // Tag numbers of 31 and up take more bytes; X.509 never uses them.
        if tag & 0x1f == 0x1f {
            return Err(DerError);
        }
        let first = self.byte()?;
        let len = if first < 0x80 {
            first as usize
        } else {
            let count = (first & 0x7f) as usize;
            // 0x80 is BER's indefinite length; more than four bytes is past any
            // certificate.
            if count == 0 || count > 4 {
                return Err(DerError);
            }
            let mut len: usize = 0;
            let mut i = 0;
            while i < count {
                let b = self.byte()?;
                if i == 0 && b == 0 {
                    return Err(DerError); // a leading zero byte: not the shortest form
                }
                len = match len.checked_mul(256) {
                    Some(v) => v | b as usize,
                    None => return Err(DerError),
                };
                i += 1;
            }
            if len < 0x80 {
                return Err(DerError); // fits the short form
            }
            len
        };
        let value_start = self.pos;
        let end = match value_start.checked_add(len) {
            Some(e) if e <= self.data.len() => e,
            _ => return Err(DerError),
        };
        self.pos = end;
        Ok(Tlv {
            tag,
            value: &self.data[value_start..end],
            raw: &self.data[start..end],
        })
    }

    /// The next value, which must have tag `want`; its contents.
    pub fn expect(&mut self, want: u8) -> Result<&'a [u8], DerError> {
        let tlv = self.read()?;
        if tlv.tag != want {
            return Err(DerError);
        }
        Ok(tlv.value)
    }

    /// The next value if it has tag `want`, else nothing (and nothing is read).
    pub fn optional(&mut self, want: u8) -> Result<Option<Tlv<'a>>, DerError> {
        if self.peek_tag() == Some(want) {
            return Ok(Some(self.read()?));
        }
        Ok(None)
    }

    /// Fails unless every byte has been read.
    pub fn finish(&self) -> Result<(), DerError> {
        if self.is_empty() {
            Ok(())
        } else {
            Err(DerError)
        }
    }

    fn byte(&mut self) -> Result<u8, DerError> {
        if self.pos < self.data.len() {
            let b = self.data[self.pos];
            self.pos += 1;
            Ok(b)
        } else {
            Err(DerError)
        }
    }
}

/// The magnitude of a non-negative INTEGER (the contents without a sign byte). Refuses
/// an empty, negative or not minimally encoded INTEGER.
pub fn unsigned_integer(value: &[u8]) -> Result<&[u8], DerError> {
    if value.is_empty() || value[0] & 0x80 != 0 {
        return Err(DerError);
    }
    if value.len() > 1 && value[0] == 0 {
        if value[1] & 0x80 == 0 {
            return Err(DerError);
        }
        return Ok(&value[1..]);
    }
    Ok(value)
}

/// A non-negative INTEGER that fits in a u64.
pub fn small_unsigned(value: &[u8]) -> Result<u64, DerError> {
    let mag = unsigned_integer(value)?;
    if mag.len() > 8 {
        return Err(DerError);
    }
    let mut v: u64 = 0;
    for b in mag {
        v = (v << 8) | *b as u64;
    }
    Ok(v)
}

/// A DER BOOLEAN: 00 is false, FF is true, anything else an error.
pub fn boolean(value: &[u8]) -> Result<bool, DerError> {
    match value {
        [0x00] => Ok(false),
        [0xff] => Ok(true),
        _ => Err(DerError),
    }
}

/// The bytes of a BIT STRING with no unused bits (keys and signatures).
pub fn bit_string_bytes(value: &[u8]) -> Result<&[u8], DerError> {
    match value.split_first() {
        Some((0, rest)) => Ok(rest),
        _ => Err(DerError),
    }
}

/// The bits of a BIT STRING of flags (`KeyUsage`): the bytes, with the unused bits of
/// the last byte checked to be zero, as DER requires.
pub fn bit_string_flags(value: &[u8]) -> Result<&[u8], DerError> {
    let (unused, rest) = match value.split_first() {
        Some((u, r)) => (*u, r),
        None => return Err(DerError),
    };
    if unused > 7 || (rest.is_empty() && unused != 0) {
        return Err(DerError);
    }
    if let Some(last) = rest.last() {
        let mask = (1u8 << unused) - 1;
        if last & mask != 0 {
            return Err(DerError);
        }
    }
    Ok(rest)
}

fn digits(bytes: &[u8], at: usize, count: usize) -> Result<i64, DerError> {
    let mut v: i64 = 0;
    let mut i = 0;
    while i < count {
        let c = match bytes.get(at + i) {
            Some(c) if c.is_ascii_digit() => *c,
            _ => return Err(DerError),
        };
        v = v * 10 + (c - b'0') as i64;
        i += 1;
    }
    Ok(v)
}

fn is_leap(year: i64) -> bool {
    (year % 4 == 0 && year % 100 != 0) || year % 400 == 0
}

fn days_in_month(year: i64, month: i64) -> i64 {
    match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 if is_leap(year) => 29,
        2 => 28,
        _ => 0,
    }
}

/// Days from 1970-01-01 to the given date (proleptic Gregorian; Howard Hinnant's
/// `days_from_civil`).
fn days_from_civil(year: i64, month: i64, day: i64) -> i64 {
    let y = if month <= 2 { year - 1 } else { year };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400;
    let m = if month > 2 { month - 3 } else { month + 9 };
    let doy = (153 * m + 2) / 5 + day - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146097 + doe - 719468
}

/// A UTCTime or GeneralizedTime as seconds since 1970-01-01T00:00:00Z, in the forms RFC
/// 5280 allows: `YYMMDDHHMMSSZ` (years 50 to 99 are 19xx, 00 to 49 are 20xx) and
/// `YYYYMMDDHHMMSSZ`. No fractions, no offsets, no leap seconds.
pub fn time(tlv_tag: u8, value: &[u8]) -> Result<i64, DerError> {
    let (year, rest) = match (tlv_tag, value.len()) {
        (tag::UTC_TIME, 13) => {
            let yy = digits(value, 0, 2)?;
            (if yy >= 50 { 1900 + yy } else { 2000 + yy }, 2)
        }
        (tag::GENERALIZED_TIME, 15) => (digits(value, 0, 4)?, 4),
        _ => return Err(DerError),
    };
    if value.last() != Some(&b'Z') {
        return Err(DerError);
    }
    let month = digits(value, rest, 2)?;
    let day = digits(value, rest + 2, 2)?;
    let hour = digits(value, rest + 4, 2)?;
    let minute = digits(value, rest + 6, 2)?;
    let second = digits(value, rest + 8, 2)?;
    if !(1..=12).contains(&month)
        || day < 1
        || day > days_in_month(year, month)
        || hour > 23
        || minute > 59
        || second > 59
    {
        return Err(DerError);
    }
    Ok(days_from_civil(year, month, day) * 86400 + hour * 3600 + minute * 60 + second)
}

/// An OBJECT IDENTIFIER's contents, checked to be well formed: non-empty, each arc's
/// last byte without the high bit, no arc starting with 0x80.
pub fn oid(value: &[u8]) -> Result<&[u8], DerError> {
    if value.is_empty() || value[value.len() - 1] & 0x80 != 0 {
        return Err(DerError);
    }
    let mut start_of_arc = true;
    for b in value {
        if start_of_arc && *b == 0x80 {
            return Err(DerError);
        }
        start_of_arc = b & 0x80 == 0;
    }
    Ok(value)
}

#[cfg(test)]
mod tests;
