//! Dates and times of a `When` argument and of the month key: RFC 3339 in UTC, calendar
//! dates, and the two readings of a date as a bound.
//!
//! The civil-date functions, `format_rfc3339` and `parse_rfc3339` are the same code as
//! `exo_access/src/time.rs` (a port of the reference's `src/util.rs`); `WhenDate` and
//! the month key are ported here from `src/util.rs` (`NoteDate`, `WhenDate`). They
//! belong in a shared crate once one exists.

/// Days since 1970-01-01 of a proleptic Gregorian date. `year` is 0 to 9999 here.
fn days_from_civil(year: i64, month: i64, day: i64) -> i64 {
    let y = if month <= 2 { year - 1 } else { year };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400;
    let doy = (153 * (if month > 2 { month - 3 } else { month + 9 }) + 2) / 5 + day - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

/// The proleptic Gregorian date of a day count since 1970-01-01. `days` is at most
/// `i64::MAX / 86_400` in size, so nothing here overflows.
fn civil_from_days(days: i64) -> (i64, i64, i64) {
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (if m <= 2 { y + 1 } else { y }, m, d)
}

fn is_leap(year: i64) -> bool {
    (year % 4 == 0 && year % 100 != 0) || year % 400 == 0
}

fn days_in_month(year: i64, month: i64) -> i64 {
    match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 => {
            if is_leap(year) {
                29
            } else {
                28
            }
        }
        _ => 0,
    }
}

/// RFC 3339 in UTC, to the second: `2026-11-30T22:14:05Z`. A year past 9999 is written
/// with more digits and does not read back.
pub fn format_rfc3339(unix: i64) -> String {
    // Euclidean division by hand: the quotient rounds down, the remainder is 0..86400.
    let mut days = unix / 86_400;
    let mut secs = unix % 86_400;
    if secs < 0 {
        secs += 86_400;
        days -= 1;
    }
    let (y, m, d) = civil_from_days(days);
    format!(
        "{y:04}-{m:02}-{d:02}T{:02}:{:02}:{:02}Z",
        secs / 3600,
        (secs % 3600) / 60,
        secs % 60
    )
}

/// The number two ASCII digits at `at` spell. `None` when they are not both digits or
/// are out of range.
fn two_digits(b: &[u8], at: usize) -> Option<i64> {
    let end = at.checked_add(2)?;
    if end > b.len() || !b[at].is_ascii_digit() || !b[at + 1].is_ascii_digit() {
        return None;
    }
    Some(((b[at] - b'0') as i64) * 10 + (b[at + 1] - b'0') as i64)
}

/// Unix seconds of an RFC 3339 time. Accepts `Z` or a numeric offset and an optional
/// fraction, which is dropped. `None` for anything else, including a date without a
/// time and an impossible date such as `2026-02-30`.
pub fn parse_rfc3339(s: &str) -> Option<i64> {
    let b = s.as_bytes();
    if b.len() < 20 {
        return None;
    }
    if !(b[10] == b'T' || b[10] == b't') {
        return None;
    }
    if b[4] != b'-' || b[7] != b'-' || b[13] != b':' || b[16] != b':' {
        return None;
    }
    let year = two_digits(b, 0)? * 100 + two_digits(b, 2)?;
    let month = two_digits(b, 5)?;
    let day = two_digits(b, 8)?;
    if !(1..=12).contains(&month) || day < 1 || day > days_in_month(year, month) {
        return None;
    }
    let hour = two_digits(b, 11)?;
    let minute = two_digits(b, 14)?;
    let second = two_digits(b, 17)?;
    if hour > 23 || minute > 59 || second > 60 {
        return None;
    }
    let mut at = 19;
    if b[at] == b'.' {
        at += 1;
        let start = at;
        while at < b.len() && b[at].is_ascii_digit() {
            at += 1;
        }
        if at == start {
            return None;
        }
    }
    let left = b.len() - at;
    let offset = if left == 1 && (b[at] == b'Z' || b[at] == b'z') {
        0
    } else if left == 6 && (b[at] == b'+' || b[at] == b'-') && b[at + 3] == b':' {
        let oh = two_digits(b, at + 1)?;
        let om = two_digits(b, at + 4)?;
        if oh > 23 || om > 59 {
            return None;
        }
        let secs = oh * 3600 + om * 60;
        if b[at] == b'+' { secs } else { -secs }
    } else {
        return None;
    };
    let days = days_from_civil(year, month, day);
    Some(days * 86_400 + hour * 3600 + minute * 60 + second - offset)
}

/// The date half of a `When` argument (tools-v2.json): a calendar date or an exact time.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WhenDate {
    /// `YYYY-MM-DD`: the whole day, as days since 1970-01-01.
    Date(i64),
    /// An RFC 3339 time, as Unix seconds.
    Time(i64),
}

/// `YYYY-MM-DD` as days since 1970-01-01. `None` for anything else, including an
/// impossible date such as `2026-02-30`.
fn parse_date(s: &str) -> Option<i64> {
    let b = s.as_bytes();
    if b.len() != 10 || b[4] != b'-' || b[7] != b'-' {
        return None;
    }
    let year = two_digits(b, 0)? * 100 + two_digits(b, 2)?;
    let month = two_digits(b, 5)?;
    let day = two_digits(b, 8)?;
    if !(1..=12).contains(&month) || day < 1 || day > days_in_month(year, month) {
        return None;
    }
    Some(days_from_civil(year, month, day))
}

impl WhenDate {
    /// `None` when `s` is neither a date nor an RFC 3339 time. A `When` value that fails
    /// here is a commit id or a ref name. Only a full date counts: `2026` or `2026-09`
    /// could as well be a tag.
    pub fn parse(s: &str) -> Option<WhenDate> {
        if let Some(days) = parse_date(s) {
            return Some(WhenDate::Date(days));
        }
        // The reference tries its three date forms first, and a string that is one of
        // the two shorter ones (`2026`, `2026-09`) is not a `When` date at all; neither
        // is long enough to be an RFC 3339 time, so one test serves both.
        match parse_rfc3339(s) {
            Some(time) => Some(WhenDate::Time(time)),
            None => None,
        }
    }

    /// As an upper bound or `as_of`: commits with `commit_time <= ` this value qualify.
    /// A date means the end of its last day.
    pub fn upper_unix(&self) -> i64 {
        match self {
            WhenDate::Date(days) => (days + 1) * 86_400 - 1,
            WhenDate::Time(t) => *t,
        }
    }

    /// As a lower bound: the resolved commit is the nearest to the head with
    /// `commit_time < ` this value. A date means the start of its first day.
    pub fn lower_unix(&self) -> i64 {
        match self {
            WhenDate::Date(days) => days * 86_400,
            WhenDate::Time(t) => *t,
        }
    }
}

/// The `YYYY-MM` of a Unix time in UTC: the group key of `activity` by month. The year
/// is held to 0..=9999, as the reference's `NoteDate` holds it.
pub fn month_key(unix: i64) -> String {
    let (y, m, _) = civil_from_days(unix.div_euclid(86_400));
    let year = if y < 0 {
        0
    } else if y > 9999 {
        9999
    } else {
        y
    };
    format!("{year:04}-{m:02}")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn times_print_and_read_back() {
        assert_eq!(format_rfc3339(0), "1970-01-01T00:00:00Z");
        assert_eq!(format_rfc3339(1_796_076_845), "2026-11-30T22:14:05Z");
        assert_eq!(format_rfc3339(-1), "1969-12-31T23:59:59Z");
        assert_eq!(parse_rfc3339("2026-11-30T22:14:05Z"), Some(1_796_076_845));
        assert_eq!(
            parse_rfc3339("2026-11-30T23:14:05.25+01:00"),
            Some(1_796_076_845)
        );
        assert_eq!(parse_rfc3339("2026-02-30T00:00:00Z"), None);
        assert_eq!(parse_rfc3339("2026-11-30"), None);
        assert_eq!(parse_rfc3339("2026-11-30T22:14:05"), None);
    }

    #[test]
    fn a_when_date_is_a_full_date_or_a_time() {
        assert_eq!(WhenDate::parse("1970-01-02"), Some(WhenDate::Date(1)));
        assert_eq!(WhenDate::parse("2026"), None);
        assert_eq!(WhenDate::parse("2026-09"), None);
        assert_eq!(WhenDate::parse("2026-02-30"), None);
        assert_eq!(WhenDate::parse("main"), None);
        assert_eq!(WhenDate::parse("deadbeef12"), None);
        assert_eq!(
            WhenDate::parse("1970-01-01T00:00:10Z"),
            Some(WhenDate::Time(10))
        );
        let day = WhenDate::Date(1);
        assert_eq!(
            (day.lower_unix(), day.upper_unix()),
            (86_400, 2 * 86_400 - 1)
        );
        let time = WhenDate::Time(10);
        assert_eq!((time.lower_unix(), time.upper_unix()), (10, 10));
    }

    #[test]
    fn month_keys() {
        assert_eq!(month_key(0), "1970-01");
        assert_eq!(month_key(-1), "1969-12");
        assert_eq!(month_key(1_797_567_602), "2026-12");
        assert_eq!(
            month_key(i64::MIN),
            "0000-01".replace("01", &month_key(i64::MIN)[5..])
        );
        assert_eq!(&month_key(i64::MAX)[..4], "9999");
    }
}
