//! Dates and times, as `toml_datetime` 1.1 reads and prints them. The configuration
//! has no key that takes one; they are read so that a document holding one is judged
//! as the reference judges it (a date under `schema = 1` is still a `schema = 1` file).

use std::fmt;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Date {
    pub year: u16,
    pub month: u8,
    pub day: u8,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Time {
    pub hour: u8,
    pub minute: u8,
    pub second: Option<u8>,
    pub nanosecond: Option<u32>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Offset {
    Z,
    /// Minutes east of UTC.
    Custom(i16),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Datetime {
    pub date: Option<Date>,
    pub time: Option<Time>,
    pub offset: Option<Offset>,
}

impl fmt::Display for Datetime {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if let Some(date) = &self.date {
            write!(f, "{:04}-{:02}-{:02}", date.year, date.month, date.day)?;
        }
        if let Some(time) = &self.time {
            if self.date.is_some() {
                f.write_str("T")?;
            }
            write!(f, "{:02}:{:02}", time.hour, time.minute)?;
            let second = match time.second {
                Some(second) => Some(second),
                None => {
                    if time.nanosecond.is_some() {
                        Some(0)
                    } else {
                        None
                    }
                }
            };
            if let Some(second) = second {
                write!(f, ":{second:02}")?;
            }
            if let Some(nanosecond) = time.nanosecond {
                let digits = format!("{nanosecond:09}");
                let mut trimmed = digits.trim_end_matches('0');
                if trimmed.is_empty() {
                    trimmed = "0";
                }
                write!(f, ".{trimmed}")?;
            }
        }
        match self.offset {
            Some(Offset::Z) => f.write_str("Z")?,
            Some(Offset::Custom(minutes)) => {
                let mut minutes = i32::from(minutes);
                let mut sign = '+';
                if minutes < 0 {
                    minutes = -minutes;
                    sign = '-';
                }
                write!(f, "{sign}{:02}:{:02}", minutes / 60, minutes % 60)?;
            }
            None => {}
        }
        Ok(())
    }
}

/// Why a text is not a date or time: `what` part is wrong, and what was wanted there.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DatetimeError {
    what: Option<&'static str>,
    expected: Option<&'static str>,
}

impl fmt::Display for DatetimeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self.what {
            Some(what) => write!(f, "invalid {what}")?,
            None => f.write_str("invalid datetime")?,
        }
        if let Some(expected) = self.expected {
            write!(f, ", expected {expected}")?;
        }
        Ok(())
    }
}

const PLAIN: DatetimeError = DatetimeError {
    what: None,
    expected: None,
};

fn wrong(what: &'static str, expected: &'static str) -> DatetimeError {
    DatetimeError {
        what: Some(what),
        expected: Some(expected),
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Kind {
    Digits,
    Dash,
    Colon,
    Dot,
    T,
    Space,
    Z,
    Plus,
    Unknown,
}

#[derive(Clone, Copy)]
struct Token<'s> {
    kind: Kind,
    raw: &'s [u8],
}

#[derive(Clone, Copy)]
struct Lexer<'s> {
    stream: &'s [u8],
}

impl<'s> Lexer<'s> {
    fn next(&mut self) -> Option<Token<'s>> {
        let first = *self.stream.first()?;
        let (kind, end) = match first {
            b'0'..=b'9' => {
                let mut end = 0;
                while end < self.stream.len() && self.stream[end].is_ascii_digit() {
                    end += 1;
                }
                (Kind::Digits, end)
            }
            b'-' => (Kind::Dash, 1),
            b':' => (Kind::Colon, 1),
            b'T' | b't' => (Kind::T, 1),
            b' ' => (Kind::Space, 1),
            b'Z' | b'z' => (Kind::Z, 1),
            b'+' => (Kind::Plus, 1),
            b'.' => (Kind::Dot, 1),
            _ => (Kind::Unknown, self.stream.len()),
        };
        let (raw, rest) = self.stream.split_at(end);
        self.stream = rest;
        Some(Token { kind, raw })
    }

    fn peek_kind(&self) -> Option<Kind> {
        let mut copy = *self;
        copy.next().map(|token| token.kind)
    }

    /// The next token, which must be of `kind`.
    fn want(
        &mut self,
        kind: Kind,
        what: &'static str,
        expected: &'static str,
    ) -> Result<Token<'s>, DatetimeError> {
        match self.next() {
            Some(token) => {
                if token.kind == kind {
                    Ok(token)
                } else {
                    Err(wrong(what, expected))
                }
            }
            None => Err(wrong(what, expected)),
        }
    }
}

/// The number a run of digits stands for, if it is below `limit`.
fn number(digits: &[u8], limit: u32) -> Result<u32, DatetimeError> {
    let mut value: u32 = 0;
    for b in digits {
        if !b.is_ascii_digit() {
            return Err(PLAIN);
        }
        value = match value.checked_mul(10) {
            Some(v) => v,
            None => return Err(PLAIN),
        };
        value = match value.checked_add(u32::from(*b - b'0')) {
            Some(v) => v,
            None => return Err(PLAIN),
        };
        if value >= limit {
            return Err(PLAIN);
        }
    }
    Ok(value)
}

fn small(digits: &[u8]) -> Result<u8, DatetimeError> {
    match u8::try_from(number(digits, 256)?) {
        Ok(v) => Ok(v),
        Err(_) => Err(PLAIN),
    }
}

fn nanoseconds(digits: &[u8]) -> u32 {
    let mut value: u32 = 0;
    let mut place: u32 = 100_000_000;
    for (i, b) in digits.iter().enumerate() {
        if i < 9 && b.is_ascii_digit() {
            value = value.saturating_add(place.saturating_mul(u32::from(*b - b'0')));
            place /= 10;
        }
    }
    value
}

/// Reads a date, a time, or a date and time with an optional offset.
pub fn parse_datetime(text: &str) -> Result<Datetime, DatetimeError> {
    let mut result = Datetime {
        date: None,
        time: None,
        offset: None,
    };
    let mut lexer = Lexer {
        stream: text.as_bytes(),
    };
    let start = DatetimeError {
        what: None,
        expected: Some("year or hour"),
    };
    let sep_wanted = DatetimeError {
        what: None,
        expected: Some("`-` (YYYY-MM) or `:` (HH:MM)"),
    };
    let digits = match lexer.next() {
        Some(token) => token,
        None => return Err(start),
    };
    if digits.kind != Kind::Digits {
        return Err(start);
    }
    let sep = match lexer.next() {
        Some(token) => token,
        None => return Err(sep_wanted),
    };
    match sep.kind {
        Kind::Dash => {
            let year = digits;
            let month = lexer.want(Kind::Digits, "date", "month")?;
            lexer.want(Kind::Dash, "date", "`-` (MM-DD)")?;
            let day = lexer.want(Kind::Digits, "date", "day")?;
            if year.raw.len() != 4 {
                return Err(wrong("date", "a four-digit year (YYYY)"));
            }
            if month.raw.len() != 2 {
                return Err(wrong("date", "a two-digit month (MM)"));
            }
            if day.raw.len() != 2 {
                return Err(wrong("date", "a two-digit day (DD)"));
            }
            let year = match u16::try_from(number(year.raw, 65_536)?) {
                Ok(v) => v,
                Err(_) => return Err(PLAIN),
            };
            let month = small(month.raw)?;
            let day = small(day.raw)?;
            if !(1..=12).contains(&month) {
                return Err(wrong("date", "month between 01 and 12"));
            }
            let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
            let (max_day, expected_day) = match month {
                2 => {
                    if leap {
                        (29, "day between 01 and 29")
                    } else {
                        (28, "day between 01 and 28")
                    }
                }
                4 | 6 | 9 | 11 => (30, "day between 01 and 30"),
                _ => (31, "day between 01 and 31"),
            };
            if day < 1 || day > max_day {
                return Err(wrong("date", expected_day));
            }
            result.date = Some(Date { year, month, day });
        }
        Kind::Colon => {
            lexer = Lexer {
                stream: text.as_bytes(),
            };
        }
        _ => return Err(sep_wanted),
    }

    let partial_time = if result.date.is_some() {
        match lexer.next() {
            Some(token) => {
                if token.kind == Kind::T || token.kind == Kind::Space {
                    true
                } else {
                    return Err(wrong("date-time", "`T` between date and time"));
                }
            }
            None => false,
        }
    } else {
        true
    };

    if partial_time {
        let hour = lexer.want(Kind::Digits, "time", "hour")?;
        lexer.want(Kind::Colon, "time", "`:` (HH:MM)")?;
        let minute = lexer.want(Kind::Digits, "time", "minute")?;
        let second = if lexer.peek_kind() == Some(Kind::Colon) {
            let _ = lexer.next();
            Some(lexer.want(Kind::Digits, "time", "second")?)
        } else {
            None
        };
        let nanosecond = if second.is_some() && lexer.peek_kind() == Some(Kind::Dot) {
            let _ = lexer.next();
            Some(lexer.want(Kind::Digits, "time", "nanosecond")?)
        } else {
            None
        };
        if hour.raw.len() != 2 {
            return Err(wrong("time", "a two-digit hour (HH)"));
        }
        if minute.raw.len() != 2 {
            return Err(wrong("time", "a two-digit minute (MM)"));
        }
        if let Some(second) = second
            && second.raw.len() != 2
        {
            return Err(wrong("time", "a two-digit second (SS)"));
        }
        let time = Time {
            hour: small(hour.raw)?,
            minute: small(minute.raw)?,
            second: match second {
                Some(second) => Some(small(second.raw)?),
                None => None,
            },
            nanosecond: nanosecond.map(|token| nanoseconds(token.raw)),
        };
        if time.hour > 23 {
            return Err(wrong("time", "hour between 00 and 23"));
        }
        if time.minute > 59 {
            return Err(wrong("time", "minute between 00 and 59"));
        }
        if time.second.unwrap_or(0) > 60 {
            return Err(wrong("time", "second between 00 and 60"));
        }
        result.time = Some(time);
    }

    if result.date.is_some()
        && result.time.is_some()
        && let Some(token) = lexer.next()
    {
        match token.kind {
            Kind::Z => result.offset = Some(Offset::Z),
            Kind::Plus | Kind::Dash => {
                let hours = lexer.want(Kind::Digits, "offset", "hour")?;
                lexer.want(Kind::Colon, "offset", "`:` (HH:MM)")?;
                let minutes = lexer.want(Kind::Digits, "offset", "minute")?;
                if hours.raw.len() != 2 {
                    return Err(wrong("offset", "a two-digit hour (HH)"));
                }
                if minutes.raw.len() != 2 {
                    return Err(wrong("offset", "a two-digit minute (MM)"));
                }
                let hours = small(hours.raw)?;
                let minutes = small(minutes.raw)?;
                if hours > 23 {
                    return Err(wrong("offset", "hours between 00 and 23"));
                }
                if minutes > 59 {
                    return Err(wrong("offset", "minutes between 00 and 59"));
                }
                let mut total = i16::from(hours) * 60 + i16::from(minutes);
                if token.kind == Kind::Dash {
                    total = -total;
                }
                result.offset = Some(Offset::Custom(total));
            }
            _ => return Err(wrong("offset", "`Z`, +OFFSET, -OFFSET")),
        }
    }

    if !lexer.stream.is_empty() {
        return Err(PLAIN);
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn show(text: &str) -> String {
        match parse_datetime(text) {
            Ok(value) => value.to_string(),
            Err(e) => e.to_string(),
        }
    }

    #[test]
    fn the_forms() {
        assert_eq!(show("1979-05-27T07:32:00Z"), "1979-05-27T07:32:00Z");
        assert_eq!(
            show("1979-05-27 07:32:00.5-07:00"),
            "1979-05-27T07:32:00.5-07:00"
        );
        assert_eq!(show("1979-05-27t07:32"), "1979-05-27T07:32");
        assert_eq!(show("1979-05-27"), "1979-05-27");
        assert_eq!(show("07:32:00.000"), "07:32:00.0");
        assert_eq!(show("07:32:00.1234567899"), "07:32:00.123456789");
        assert_eq!(show("2000-02-29"), "2000-02-29");
    }

    #[test]
    fn refusals() {
        assert_eq!(
            show("1979-5-27"),
            "invalid date, expected a two-digit month (MM)"
        );
        assert_eq!(
            show("1900-02-29"),
            "invalid date, expected day between 01 and 28"
        );
        assert_eq!(
            show("1979-13-01"),
            "invalid date, expected month between 01 and 12"
        );
        assert_eq!(show("1979-05"), "invalid date, expected `-` (MM-DD)");
        assert_eq!(
            show("1979-05-27x"),
            "invalid date-time, expected `T` between date and time"
        );
        assert_eq!(
            show("24:00"),
            "invalid time, expected hour between 00 and 23"
        );
        assert_eq!(show("07:32:"), "invalid time, expected second");
        assert_eq!(show("07:32Z"), "invalid datetime");
        assert_eq!(
            show("1979-05-27T07:32:00+25:00"),
            "invalid offset, expected hours between 00 and 23"
        );
        assert_eq!(
            show("1979-05-27T07:32:00x"),
            "invalid offset, expected `Z`, +OFFSET, -OFFSET"
        );
        assert_eq!(
            show("99999-01-01"),
            "invalid date, expected a four-digit year (YYYY)"
        );
        assert_eq!(
            show("1979-001-01"),
            "invalid date, expected a two-digit month (MM)"
        );
        assert_eq!(show("x"), "invalid datetime, expected year or hour");
        assert_eq!(
            show("12"),
            "invalid datetime, expected `-` (YYYY-MM) or `:` (HH:MM)"
        );
    }
}
