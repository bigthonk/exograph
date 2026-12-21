//! RFC 3339 times in UTC, to the second, as a credential file stores them (contract
//! section 0). Ported from `format_rfc3339` and `parse_rfc3339` in the reference's
//! `src/util.rs`; they belong in a shared crate once one exists.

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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn times_print_and_read_back() {
        assert_eq!(format_rfc3339(0), "1970-01-01T00:00:00Z");
        assert_eq!(format_rfc3339(1_796_076_845), "2026-11-30T22:14:05Z");
        assert_eq!(format_rfc3339(-1), "1969-12-31T23:59:59Z");
        assert_eq!(format_rfc3339(951_782_400), "2000-02-29T00:00:00Z");
        assert_eq!(format_rfc3339(253_402_300_799), "9999-12-31T23:59:59Z");
        for t in [
            0,
            1,
            -1,
            -86_400,
            -86_401,
            59,
            86_399,
            86_400,
            951_782_400,
            1_796_076_845,
            253_402_300_799,
            -62_167_219_200,
        ] {
            assert_eq!(parse_rfc3339(&format_rfc3339(t)), Some(t), "{t}");
        }
    }

    #[test]
    fn offsets_fractions_and_case() {
        let t = 1_796_076_845;
        assert_eq!(parse_rfc3339("2026-11-30t22:14:05z"), Some(t));
        assert_eq!(parse_rfc3339("2026-11-30T22:14:05.123456Z"), Some(t));
        assert_eq!(parse_rfc3339("2026-12-01T00:14:05+02:00"), Some(t));
        assert_eq!(parse_rfc3339("2026-11-30T17:44:05.5-04:30"), Some(t));
        // A leap second is read as the next second.
        assert_eq!(parse_rfc3339("2026-11-30T22:14:60Z"), Some(t + 55));
    }

    #[test]
    fn what_is_not_a_time_is_none_and_nothing_panics() {
        for bad in [
            "",
            "2026-11-30",
            "2026-11-30T22:14:05",
            "2026-11-30 22:14:05Z",
            "2026-11-30T22:14:05.Z",
            "2026-11-30T22:14:05ZZ",
            "2026-11-30T22:14:05+0200",
            "2026-11-30T22:14:05+24:00",
            "2026-11-30T22:14:05+02:60",
            "2026-11-30T24:00:00Z",
            "2026-11-30T22:60:00Z",
            "2026-11-30T22:14:61Z",
            "2026-02-30T00:00:00Z",
            "2025-02-29T00:00:00Z",
            "2026-13-01T00:00:00Z",
            "2026-00-10T00:00:00Z",
            "2026-11-00T00:00:00Z",
            "2026/11/30T22:14:05Z",
            "+026-11-30T22:14:05Z",
            "8215747-12-14T00:00:00Z",
            "2026-11-30T22:14:05\u{e9}",
            "\u{e9}\u{e9}\u{e9}\u{e9}\u{e9}T\u{e9}\u{e9}\u{e9}\u{e9}\u{e9}\u{e9}",
            "2026-11-30T22:14:0\u{e9}Z",
            "2026-11-30T22:14:05.5",
            "2026-11-30T22:14:05.5+",
        ] {
            assert_eq!(parse_rfc3339(bad), None, "{bad:?}");
        }
        assert!(format_rfc3339(i64::MAX).len() > 20);
        assert_eq!(parse_rfc3339(&format_rfc3339(i64::MAX)), None);
        assert_eq!(parse_rfc3339(&format_rfc3339(i64::MIN)), None);
        assert_eq!(parse_rfc3339(&format_rfc3339(253_402_300_800)), None);
    }
}
