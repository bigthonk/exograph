//! Dates on note lines: `YYYY`, `YYYY-MM` or `YYYY-MM-DD` (the reference's
//! `util::NoteDate`, with the calendar arithmetic it needs).

use std::fmt;

/// Days since 1970-01-01 of a proleptic Gregorian date.
pub fn days_from_civil(year: i64, month: u32, day: u32) -> i64 {
    let y = if month <= 2 { year - 1 } else { year };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400;
    let m = month as i64;
    let doy = (153 * (if m > 2 { m - 3 } else { m + 9 }) + 2) / 5 + day as i64 - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

/// The proleptic Gregorian date of a day count since 1970-01-01.
pub fn civil_from_days(days: i64) -> (i64, u32, u32) {
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let m = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    (if m <= 2 { y + 1 } else { y }, m, d)
}

fn is_leap(year: i64) -> bool {
    (year % 4 == 0 && year % 100 != 0) || year % 400 == 0
}

fn days_in_month(year: i64, month: u32) -> u32 {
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

/// The number that `count` ASCII digits at `from` spell, or `None` when the bytes are
/// not there or are not all digits. `count` is at most 4.
fn digits(bytes: &[u8], from: usize, count: usize) -> Option<u32> {
    let mut value = 0u32;
    for offset in 0..count {
        let byte = *bytes.get(from.checked_add(offset)?)?;
        if !byte.is_ascii_digit() {
            return None;
        }
        value = value * 10 + (byte - b'0') as u32;
    }
    Some(value)
}

/// A date as it appears on a note line: `YYYY`, `YYYY-MM` or `YYYY-MM-DD`.
///
/// A shorter form names the whole period: `2026-06` is all of June 2026.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct NoteDate {
    pub year: u16,
    pub month: Option<u8>,
    pub day: Option<u8>,
}

impl NoteDate {
    /// Parses exactly one of the three forms. `None` for anything else, including an
    /// impossible date such as `2026-02-30`.
    pub fn parse(s: &str) -> Option<NoteDate> {
        let b = s.as_bytes();
        if b.len() != 4 && b.len() != 7 && b.len() != 10 {
            return None;
        }
        let year = digits(b, 0, 4)?;
        let mut date = NoteDate {
            year: year as u16,
            month: None,
            day: None,
        };
        if b.len() >= 7 {
            if b[4] != b'-' {
                return None;
            }
            let month = digits(b, 5, 2)?;
            if !(1..=12).contains(&month) {
                return None;
            }
            date.month = Some(month as u8);
            if b.len() == 10 {
                if b[7] != b'-' {
                    return None;
                }
                let day = digits(b, 8, 2)?;
                if day < 1 || day > days_in_month(year as i64, month) {
                    return None;
                }
                date.day = Some(day as u8);
            }
        }
        Some(date)
    }

    /// The first day of the period, as `(year, month, day)`.
    fn first(&self) -> (i64, u32, u32) {
        (
            self.year as i64,
            self.month.unwrap_or(1) as u32,
            self.day.unwrap_or(1) as u32,
        )
    }

    /// The first day after the period, as `(year, month, day)`.
    fn after(&self) -> (i64, u32, u32) {
        let (y, m, d) = self.first();
        match (self.month, self.day) {
            (None, _) => (y + 1, 1, 1),
            (Some(_), None) => {
                if m == 12 {
                    (y + 1, 1, 1)
                } else {
                    (y, m + 1, 1)
                }
            }
            (Some(_), Some(_)) => civil_from_days(days_from_civil(y, m, d) + 1),
        }
    }

    /// Unix time of the first second of the period, in UTC.
    pub fn start_unix(&self) -> i64 {
        let (y, m, d) = self.first();
        days_from_civil(y, m, d) * 86_400
    }

    /// Unix time of the first second after the period, in UTC (an exclusive end).
    pub fn end_unix(&self) -> i64 {
        let (y, m, d) = self.after();
        days_from_civil(y, m, d) * 86_400
    }

    /// The first day of the period as `YYYY-MM-DD`: the `obs.valid_from` form.
    pub fn first_day(&self) -> String {
        let (y, m, d) = self.first();
        format!("{y:04}-{m:02}-{d:02}")
    }

    /// The first day after the period as `YYYY-MM-DD`: an exclusive end.
    pub fn day_after(&self) -> String {
        let (y, m, d) = self.after();
        format!("{y:04}-{m:02}-{d:02}")
    }

    /// The `YYYY-MM-DD` date that contains `unix`, in UTC. A year outside 0 to 9999 is
    /// clamped to that range.
    pub fn from_unix(unix: i64) -> NoteDate {
        NoteDate::from_days(unix.div_euclid(86_400))
    }

    /// The date of a day count since 1970-01-01. `days` is a Unix time divided by
    /// 86 400, so it is small enough that the arithmetic cannot overflow.
    fn from_days(days: i64) -> NoteDate {
        let (y, m, d) = civil_from_days(days);
        NoteDate {
            year: y.clamp(0, 9999) as u16,
            month: Some(m as u8),
            day: Some(d as u8),
        }
    }
}

impl fmt::Display for NoteDate {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{:04}", self.year)?;
        if let Some(m) = self.month {
            write!(f, "-{m:02}")?;
            if let Some(d) = self.day {
                write!(f, "-{d:02}")?;
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn leap_by_the_rule(year: i64) -> bool {
        if year % 400 == 0 {
            true
        } else if year % 100 == 0 {
            false
        } else {
            year % 4 == 0
        }
    }

    #[test]
    fn civil_round_trip() {
        for days in [-800_000, -1, 0, 1, 59, 60, 11_016, 20_000, 2_932_896] {
            let (y, m, d) = civil_from_days(days);
            assert_eq!(days_from_civil(y, m, d), days, "{y}-{m}-{d}");
        }
        assert_eq!(civil_from_days(0), (1970, 1, 1));
        assert_eq!(civil_from_days(20_787), (2026, 11, 30));
    }

    #[test]
    fn the_twenty_ninth_of_february_exists_only_in_a_leap_year() {
        for year in 1600..=2500_i64 {
            let text = format!("{year:04}-02-29");
            assert_eq!(
                NoteDate::parse(&text).is_some(),
                leap_by_the_rule(year),
                "{text}"
            );
        }
    }

    #[test]
    fn note_dates() {
        let y = NoteDate::parse("2026").unwrap();
        assert_eq!(y.to_string(), "2026");
        assert_eq!(y.first_day(), "2026-01-01");
        assert_eq!(y.day_after(), "2027-01-01");
        assert_eq!(y.start_unix(), 1_767_225_600);
        assert_eq!(y.end_unix(), 1_798_761_600);

        let m = NoteDate::parse("2026-12").unwrap();
        assert_eq!(m.to_string(), "2026-12");
        assert_eq!(m.first_day(), "2026-12-01");
        assert_eq!(m.day_after(), "2027-01-01");

        let feb = NoteDate::parse("2024-02").unwrap();
        assert_eq!(feb.day_after(), "2024-03-01");
        assert_eq!(feb.end_unix() - feb.start_unix(), 29 * 86_400);

        let d = NoteDate::parse("2026-11-30").unwrap();
        assert_eq!(d.to_string(), "2026-11-30");
        assert_eq!(d.first_day(), "2026-11-30");
        assert_eq!(d.day_after(), "2026-12-01");
        assert_eq!(d.end_unix() - d.start_unix(), 86_400);

        for bad in [
            "",
            "26",
            "2026-",
            "2026-1",
            "2026-13",
            "2026-00",
            "2026-02-30",
            "2025-02-29",
            "2026-11-3",
            "2026/11/30",
            "2026-11-30T00:00:00Z",
            "abcd",
            "+026",
            "2026-0;",
            "2026-01-0;",
            "2026-11-00",
            "２０２６",
            "2026-1é",
            "20é",
            "2026\u{0}11",
        ] {
            assert_eq!(NoteDate::parse(bad), None, "{bad:?}");
        }
        assert!(NoteDate::parse("2024-02-29").is_some());
        assert_eq!(NoteDate::parse("0000").unwrap().to_string(), "0000");
        assert_eq!(
            NoteDate::parse("9999-12-31").unwrap().day_after(),
            "10000-01-01"
        );
        assert_eq!(NoteDate::from_unix(1_796_076_845).to_string(), "2026-11-30");
        assert_eq!(NoteDate::from_unix(-1).to_string(), "1969-12-31");
        assert!(
            y < d && d < m,
            "a year sorts before its months, and months in order"
        );
    }

    #[test]
    fn far_times_are_clamped_and_never_overflow() {
        assert_eq!(NoteDate::from_unix(i64::MAX).year, 9999);
        assert_eq!(NoteDate::from_unix(i64::MIN).year, 0);
        assert_eq!(NoteDate::from_unix(i64::MAX).to_string().len(), 10);
    }
}
