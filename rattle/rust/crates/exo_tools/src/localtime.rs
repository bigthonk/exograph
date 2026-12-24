//! The server's local date, for the stamp of a written line (contract 4.2), without a
//! time-zone library. std has no notion of a time zone, but it can read the two things
//! a Unix C library or the reference's `jiff` (through `gix::date::Time::now_local_or_utc`)
//! read: the `TZ` variable and the TZif file of the zone (`/etc/localtime`, or one under
//! the zoneinfo directories). This module parses TZif (RFC 8536, versions 1 to 4) and
//! the POSIX TZ rule of its footer, and gives the UTC offset at an instant.
//!
//! Where the zone is looked up, as `jiff` does on Unix:
//! - `TZ` unset: `/etc/localtime`;
//! - `TZ` set and empty: UTC;
//! - `TZ` set: a leading `:` is dropped; an absolute path is a TZif file; otherwise a
//!   zone name under `$TZDIR`, `/usr/share/zoneinfo`, `/usr/share/lib/zoneinfo` or
//!   `/etc/zoneinfo` (a name with a `..` component is refused); otherwise a POSIX TZ
//!   rule such as `EST5EDT,M3.2.0,M11.1.0`; otherwise `/etc/localtime`.
//! - nothing readable: UTC (the reference's `now_local_or_utc` falls back to UTC too).

use exo_vault::NoteDate;

/// A TZif file larger than this is not read (real ones are a few KiB).
const MAX_TZIF_BYTES: u64 = 1 << 20;

/// The directories a zone name is looked up in, after `$TZDIR`.
const ZONE_DIRS: [&str; 3] = [
    "/usr/share/zoneinfo",
    "/usr/share/lib/zoneinfo",
    "/etc/zoneinfo",
];

/// One end of a daylight-saving period in a POSIX TZ rule.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum RuleDay {
    /// `Jn`: day 1 to 365, February 29 never counted.
    Julian1(u16),
    /// `n`: day 0 to 365, February 29 counted.
    Julian0(u16),
    /// `Mm.w.d`: day `d` (0 Sunday) of week `w` (5 the last) of month `m`.
    Month(u8, u8, u8),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct Change {
    day: RuleDay,
    /// Seconds after local midnight (may be negative or past a day).
    time: i64,
}

/// A POSIX TZ rule: a standard offset and, if any, a daylight-saving one with when it
/// starts and ends. Offsets are seconds east of UTC.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Posix {
    std_off: i64,
    dst: Option<(i64, Change, Change)>,
}

/// A zone: the transitions of a TZif file and the rule for times after them.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Zone {
    /// (time, index into `offsets`), in time order.
    transitions: Vec<(i64, usize)>,
    /// The UTC offset of each local time type.
    offsets: Vec<i64>,
    footer: Option<Posix>,
}

// ---------------------------------------------------------------------------
// Days and dates
// ---------------------------------------------------------------------------

/// Days since 1970-01-01 of a proleptic Gregorian date (H. Hinnant's algorithm).
fn days_from_civil(year: i64, month: i64, day: i64) -> i64 {
    let y = if month <= 2 { year - 1 } else { year };
    let era = y.div_euclid(400);
    let yoe = y - era * 400;
    let mp = (month + 9) % 12;
    let doy = (153 * mp + 2) / 5 + day - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

/// The year of a day count since 1970-01-01.
fn year_of_days(days: i64) -> i64 {
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400;
    if month <= 2 { year + 1 } else { year }
}

fn is_leap(year: i64) -> bool {
    (year % 4 == 0 && year % 100 != 0) || year % 400 == 0
}

fn month_days(year: i64, month: i64) -> i64 {
    match month {
        2 => {
            if is_leap(year) {
                29
            } else {
                28
            }
        }
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    }
}

/// The day (since 1970-01-01) a rule names in `year`.
fn rule_day(year: i64, day: RuleDay) -> i64 {
    let jan1 = days_from_civil(year, 1, 1);
    match day {
        RuleDay::Julian1(n) => {
            let n = n as i64;
            let leap_skip = if is_leap(year) && n >= 60 { 1 } else { 0 };
            jan1 + n - 1 + leap_skip
        }
        RuleDay::Julian0(n) => jan1 + n as i64,
        RuleDay::Month(m, w, d) => {
            let (m, w, d) = (m as i64, w as i64, d as i64);
            let first = days_from_civil(year, m, 1);
            // 1970-01-01 was a Thursday (4).
            let weekday = (first + 4).rem_euclid(7);
            let mut day = first + (d - weekday).rem_euclid(7) + 7 * (w - 1);
            let last = first + month_days(year, m) - 1;
            while day > last {
                day -= 7;
            }
            day
        }
    }
}

// ---------------------------------------------------------------------------
// POSIX TZ rules
// ---------------------------------------------------------------------------

struct Cursor<'a> {
    bytes: &'a [u8],
    at: usize,
}

impl<'a> Cursor<'a> {
    fn peek(&self) -> Option<u8> {
        self.bytes.get(self.at).copied()
    }

    fn eat(&mut self, b: u8) -> bool {
        if self.peek() == Some(b) {
            self.at += 1;
            true
        } else {
            false
        }
    }

    fn done(&self) -> bool {
        self.at >= self.bytes.len()
    }

    /// A decimal number of at most `max_digits` digits.
    fn number(&mut self, max_digits: usize) -> Option<i64> {
        let mut value: i64 = 0;
        let mut digits = 0usize;
        while let Some(b) = self.peek() {
            if !b.is_ascii_digit() || digits >= max_digits {
                break;
            }
            value = value * 10 + (b - b'0') as i64;
            digits += 1;
            self.at += 1;
        }
        if digits == 0 { None } else { Some(value) }
    }

    /// A zone abbreviation: `<...>` or three or more letters.
    fn name(&mut self) -> Option<()> {
        if self.eat(b'<') {
            let start = self.at;
            while let Some(b) = self.peek() {
                if b == b'>' {
                    break;
                }
                if !(b.is_ascii_alphanumeric() || b == b'+' || b == b'-') {
                    return None;
                }
                self.at += 1;
            }
            if self.at == start || !self.eat(b'>') {
                return None;
            }
            return Some(());
        }
        let start = self.at;
        while let Some(b) = self.peek() {
            if !b.is_ascii_alphabetic() {
                break;
            }
            self.at += 1;
        }
        if self.at - start < 3 { None } else { Some(()) }
    }

    /// `[+-]hh[:mm[:ss]]` in seconds, hours at most `max_hours`.
    fn hms(&mut self, max_hours: i64) -> Option<i64> {
        let negative = if self.eat(b'-') {
            true
        } else {
            self.eat(b'+');
            false
        };
        let hours = self.number(3)?;
        if hours > max_hours {
            return None;
        }
        let mut seconds = hours * 3600;
        if self.eat(b':') {
            let minutes = self.number(2)?;
            if minutes > 59 {
                return None;
            }
            seconds += minutes * 60;
            if self.eat(b':') {
                let secs = self.number(2)?;
                if secs > 59 {
                    return None;
                }
                seconds += secs;
            }
        }
        Some(if negative { -seconds } else { seconds })
    }

    fn change(&mut self) -> Option<Change> {
        let day = if self.eat(b'J') {
            let n = self.number(3)?;
            if !(1..=365).contains(&n) {
                return None;
            }
            RuleDay::Julian1(n as u16)
        } else if self.eat(b'M') {
            let m = self.number(2)?;
            if !self.eat(b'.') {
                return None;
            }
            let w = self.number(1)?;
            if !self.eat(b'.') {
                return None;
            }
            let d = self.number(1)?;
            if !(1..=12).contains(&m) || !(1..=5).contains(&w) || d > 6 {
                return None;
            }
            RuleDay::Month(m as u8, w as u8, d as u8)
        } else {
            let n = self.number(3)?;
            if n > 365 {
                return None;
            }
            RuleDay::Julian0(n as u16)
        };
        let time = if self.eat(b'/') { self.hms(167)? } else { 7200 };
        Some(Change { day, time })
    }
}

impl Posix {
    /// Parses a POSIX TZ rule (with RFC 8536's extensions: hours to 167 in a time).
    pub fn parse(text: &str) -> Option<Posix> {
        let mut c = Cursor {
            bytes: text.as_bytes(),
            at: 0,
        };
        c.name()?;
        let std_off = -c.hms(24)?;
        if c.done() {
            return Some(Posix { std_off, dst: None });
        }
        c.name()?;
        let dst_off = match c.peek() {
            Some(b',') | None => std_off + 3600,
            Some(_) => -c.hms(24)?,
        };
        let (start, end) = if c.eat(b',') {
            let start = c.change()?;
            if !c.eat(b',') {
                return None;
            }
            (start, c.change()?)
        } else {
            // No rule: the United States' since 2007, as `jiff` and C libraries assume.
            (
                Change {
                    day: RuleDay::Month(3, 2, 0),
                    time: 7200,
                },
                Change {
                    day: RuleDay::Month(11, 1, 0),
                    time: 7200,
                },
            )
        };
        if !c.done() {
            return None;
        }
        Some(Posix {
            std_off,
            dst: Some((dst_off, start, end)),
        })
    }

    /// Seconds east of UTC at the Unix time `t`.
    pub fn offset_at(&self, t: i64) -> i64 {
        let (dst_off, start, end) = match self.dst {
            Some(dst) => dst,
            None => return self.std_off,
        };
        let year = year_of_days(t.saturating_add(self.std_off).div_euclid(86_400));
        // A start is written in standard time, an end in daylight-saving time.
        // Saturating: `t` is the clock's, but a clock far off must not overflow.
        let begins = rule_day(year, start.day)
            .saturating_mul(86_400)
            .saturating_add(start.time - self.std_off);
        let ends = rule_day(year, end.day)
            .saturating_mul(86_400)
            .saturating_add(end.time - dst_off);
        let in_dst = if begins < ends {
            begins <= t && t < ends
        } else {
            !(ends <= t && t < begins)
        };
        if in_dst { dst_off } else { self.std_off }
    }
}

// ---------------------------------------------------------------------------
// TZif
// ---------------------------------------------------------------------------

fn be_u32(bytes: &[u8], at: usize) -> Option<u32> {
    let end = at.checked_add(4)?;
    let b = bytes.get(at..end)?;
    Some(u32::from_be_bytes([b[0], b[1], b[2], b[3]]))
}

fn be_i64(bytes: &[u8], at: usize) -> Option<i64> {
    let end = at.checked_add(8)?;
    let b = bytes.get(at..end)?;
    Some(i64::from_be_bytes([
        b[0], b[1], b[2], b[3], b[4], b[5], b[6], b[7],
    ]))
}

/// The counts of a TZif header at `at`: isutcnt, isstdcnt, leapcnt, timecnt, typecnt,
/// charcnt.
fn header(bytes: &[u8], at: usize) -> Option<[usize; 6]> {
    if bytes.get(at..at.checked_add(4)?)? != b"TZif" {
        return None;
    }
    let mut counts = [0usize; 6];
    for (i, count) in counts.iter_mut().enumerate() {
        *count = be_u32(bytes, at.checked_add(20 + 4 * i)?)? as usize;
    }
    Some(counts)
}

/// The length of a data block with these counts and `time_size`-byte times.
fn block_len(counts: &[usize; 6], time_size: usize) -> Option<usize> {
    let [isut, isstd, leap, time, types, chars] = *counts;
    let mut len = time.checked_mul(time_size)?;
    len = len.checked_add(time)?;
    len = len.checked_add(types.checked_mul(6)?)?;
    len = len.checked_add(chars)?;
    len = len.checked_add(leap.checked_mul(time_size.checked_add(4)?)?)?;
    len = len.checked_add(isstd)?;
    len.checked_add(isut)
}

impl Zone {
    /// A zone of a TZif file; `None` for anything that is not one.
    pub fn parse(bytes: &[u8]) -> Option<Zone> {
        let first = header(bytes, 0)?;
        let version = *bytes.get(4)?;
        let (counts, base, time_size) = if version >= b'2' {
            let second = 44usize.checked_add(block_len(&first, 4)?)?;
            (header(bytes, second)?, second.checked_add(44)?, 8usize)
        } else {
            (first, 44usize, 4usize)
        };
        let [_, _, _, timecnt, typecnt, _] = counts;
        if typecnt == 0 {
            return None;
        }
        let mut transitions = Vec::with_capacity(timecnt.min(4096));
        let index_base = base.checked_add(timecnt.checked_mul(time_size)?)?;
        let types_base = index_base.checked_add(timecnt)?;
        for i in 0..timecnt {
            let at = base.checked_add(i.checked_mul(time_size)?)?;
            let time = if time_size == 8 {
                be_i64(bytes, at)?
            } else {
                be_u32(bytes, at)? as i32 as i64
            };
            let index = *bytes.get(index_base.checked_add(i)?)? as usize;
            if index >= typecnt {
                return None;
            }
            transitions.push((time, index));
        }
        let mut offsets = Vec::with_capacity(typecnt);
        for i in 0..typecnt {
            let at = types_base.checked_add(i.checked_mul(6)?)?;
            offsets.push(be_u32(bytes, at)? as i32 as i64);
        }
        let mut footer = None;
        if version >= b'2' {
            let end = base.checked_add(block_len(&counts, 8)?)?;
            let rest = bytes.get(end..)?;
            if rest.first() == Some(&b'\n') {
                let body = &rest[1..];
                if let Some(close) = body.iter().position(|b| *b == b'\n') {
                    if close > 0 {
                        footer = Posix::parse(core::str::from_utf8(&body[..close]).ok()?);
                    }
                }
            }
        }
        Some(Zone {
            transitions,
            offsets,
            footer,
        })
    }

    /// A zone that is one POSIX rule.
    pub fn of_rule(rule: Posix) -> Zone {
        Zone {
            transitions: Vec::new(),
            offsets: vec![rule.std_off],
            footer: Some(rule),
        }
    }

    /// Seconds east of UTC at the Unix time `t`.
    pub fn offset_at(&self, t: i64) -> i64 {
        let past = self.transitions.partition_point(|(time, _)| *time <= t);
        if past == 0 {
            if self.transitions.is_empty() {
                if let Some(rule) = &self.footer {
                    return rule.offset_at(t);
                }
            }
            // Before the first transition: local time type 0 (RFC 8536, 3.2).
            return match self.offsets.first() {
                Some(off) => *off,
                None => 0,
            };
        }
        if past == self.transitions.len() {
            if let Some(rule) = &self.footer {
                return rule.offset_at(t);
            }
        }
        match self.transitions.get(past - 1) {
            Some((_, index)) => match self.offsets.get(*index) {
                Some(off) => *off,
                None => 0,
            },
            None => 0,
        }
    }
}

// ---------------------------------------------------------------------------
// The system's zone
// ---------------------------------------------------------------------------

fn read_zone_file(path: &std::path::Path) -> Option<Zone> {
    let meta = std::fs::metadata(path).ok()?;
    if !meta.is_file() || meta.len() > MAX_TZIF_BYTES {
        return None;
    }
    Zone::parse(&std::fs::read(path).ok()?)
}

/// A zone name that may be joined to a zoneinfo directory: relative, no `..`.
fn safe_zone_name(name: &str) -> bool {
    if name.is_empty() || name.starts_with('/') {
        return false;
    }
    for part in name.split('/') {
        if part == ".." || part.is_empty() {
            return false;
        }
    }
    true
}

/// The zone `TZ` (as given, or `None` when unset) names; see the module's text.
pub fn zone_of(tz: Option<&str>, tzdir: Option<&str>) -> Option<Zone> {
    let tz = match tz {
        None => return read_zone_file(std::path::Path::new("/etc/localtime")),
        Some(tz) => tz,
    };
    let tz = match tz.strip_prefix(':') {
        Some(rest) => rest,
        None => tz,
    };
    if tz.is_empty() {
        return Some(Zone::of_rule(Posix {
            std_off: 0,
            dst: None,
        }));
    }
    if tz.starts_with('/') {
        if let Some(zone) = read_zone_file(std::path::Path::new(tz)) {
            return Some(zone);
        }
    } else if safe_zone_name(tz) {
        if let Some(dir) = tzdir {
            if let Some(zone) = read_zone_file(&std::path::Path::new(dir).join(tz)) {
                return Some(zone);
            }
        }
        for dir in ZONE_DIRS {
            if let Some(zone) = read_zone_file(&std::path::Path::new(dir).join(tz)) {
                return Some(zone);
            }
        }
    }
    if let Some(rule) = Posix::parse(tz) {
        return Some(Zone::of_rule(rule));
    }
    read_zone_file(std::path::Path::new("/etc/localtime"))
}

fn env_text(name: &str) -> Option<String> {
    match std::env::var_os(name) {
        Some(value) => match value.into_string() {
            Ok(text) => Some(text),
            // Not UTF-8: no zone name or rule can be such text.
            Err(_) => Some(String::from("\u{0}")),
        },
        None => None,
    }
}

/// The system's UTC offset at `t`, in seconds east; 0 when no zone can be read.
pub fn local_offset(t: i64) -> i64 {
    let tz = env_text("TZ");
    let tzdir = env_text("TZDIR");
    match zone_of(tz.as_deref(), tzdir.as_deref()) {
        Some(zone) => zone.offset_at(t),
        None => 0,
    }
}

/// The system's clock, with the date taken in the server's local time zone: the
/// reference's `today_local`.
#[derive(Clone, Copy, Debug, Default)]
pub struct LocalClock;

impl exo_write::Clock for LocalClock {
    fn now_unix(&self) -> i64 {
        exo_write::UtcClock.now_unix()
    }

    fn today(&self) -> NoteDate {
        let now = self.now_unix();
        NoteDate::from_unix(now.saturating_add(local_offset(now)))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A TZif v2 file: the given transitions and types, and a footer.
    fn tzif(transitions: &[(i64, u8)], offsets: &[(i32, u8)], footer: &str) -> Vec<u8> {
        fn head(out: &mut Vec<u8>, timecnt: usize, typecnt: usize) {
            out.extend_from_slice(b"TZif2");
            out.extend_from_slice(&[0u8; 15]);
            for count in [0, 0, 0, timecnt, typecnt, 4] {
                out.extend_from_slice(&(count as u32).to_be_bytes());
            }
        }
        let mut out = Vec::new();
        // An empty v1 block with one type, as `zic -b slim` writes.
        head(&mut out, 0, 1);
        out.extend_from_slice(&[0, 0, 0, 0, 0, 0]);
        out.extend_from_slice(b"UTC\0");
        head(&mut out, transitions.len(), offsets.len());
        for (time, _) in transitions {
            out.extend_from_slice(&time.to_be_bytes());
        }
        for (_, index) in transitions {
            out.push(*index);
        }
        for (off, dst) in offsets {
            out.extend_from_slice(&off.to_be_bytes());
            out.push(*dst);
            out.push(0);
        }
        out.extend_from_slice(b"ABC\0");
        out.push(b'\n');
        out.extend_from_slice(footer.as_bytes());
        out.push(b'\n');
        out
    }

    fn unix(y: i64, m: i64, d: i64, hh: i64, mm: i64) -> i64 {
        days_from_civil(y, m, d) * 86_400 + hh * 3600 + mm * 60
    }

    #[test]
    fn days_and_years() {
        assert_eq!(days_from_civil(1970, 1, 1), 0);
        assert_eq!(days_from_civil(2000, 3, 1), 11_017);
        assert_eq!(year_of_days(days_from_civil(2026, 12, 31)), 2026);
        assert_eq!(year_of_days(days_from_civil(2027, 1, 1)), 2027);
        assert_eq!(year_of_days(-1), 1969);
        // The second Sunday of March 2026 is the 8th; the first of November the 1st.
        assert_eq!(
            rule_day(2026, RuleDay::Month(3, 2, 0)),
            days_from_civil(2026, 3, 8)
        );
        assert_eq!(
            rule_day(2026, RuleDay::Month(11, 1, 0)),
            days_from_civil(2026, 11, 1)
        );
        // The last Sunday of October 2026 is the 25th.
        assert_eq!(
            rule_day(2026, RuleDay::Month(10, 5, 0)),
            days_from_civil(2026, 10, 25)
        );
        assert_eq!(
            rule_day(2024, RuleDay::Julian1(60)),
            days_from_civil(2024, 3, 1)
        );
        assert_eq!(
            rule_day(2024, RuleDay::Julian0(59)),
            days_from_civil(2024, 2, 29)
        );
    }

    #[test]
    fn posix_rules() {
        let phoenix = Posix::parse("MST7").unwrap();
        assert_eq!(phoenix.offset_at(unix(2026, 12, 19, 23, 59)), -7 * 3600);
        let new_york = Posix::parse("EST5EDT,M3.2.0,M11.1.0").unwrap();
        assert_eq!(new_york.offset_at(unix(2026, 1, 15, 12, 0)), -5 * 3600);
        assert_eq!(new_york.offset_at(unix(2026, 7, 1, 12, 0)), -4 * 3600);
        // 2026-03-08 02:00 EST is 07:00 UTC.
        assert_eq!(new_york.offset_at(unix(2026, 3, 8, 6, 59)), -5 * 3600);
        assert_eq!(new_york.offset_at(unix(2026, 3, 8, 7, 0)), -4 * 3600);
        // 2026-11-01 02:00 EDT is 06:00 UTC.
        assert_eq!(new_york.offset_at(unix(2026, 11, 1, 5, 59)), -4 * 3600);
        assert_eq!(new_york.offset_at(unix(2026, 11, 1, 6, 0)), -5 * 3600);
        assert_eq!(
            Posix::parse("EST5EDT"),
            Some(new_york),
            "no rule: the US one"
        );
        // The southern hemisphere: daylight saving across the new year.
        let sydney = Posix::parse("AEST-10AEDT,M10.1.0,M4.1.0/3").unwrap();
        assert_eq!(sydney.offset_at(unix(2026, 1, 1, 0, 0)), 11 * 3600);
        assert_eq!(sydney.offset_at(unix(2026, 7, 1, 0, 0)), 10 * 3600);
        let india = Posix::parse("<+0530>-5:30").unwrap();
        assert_eq!(india.offset_at(0), 5 * 3600 + 1800);
        for bad in [
            "",
            "M",
            "EST",
            "EST5EDT,M3.2.0",
            "EST5EDT,M13.1.0,M11.1.0",
            "EST99",
            "<>5",
            "EST5x",
            "EST5EDT,J0,J5",
        ] {
            assert_eq!(Posix::parse(bad), None, "{bad:?}");
        }
    }

    #[test]
    fn tzif_files() {
        // A zone that moved from +1 to +2 at t = 1000, then follows a rule.
        let bytes = tzif(&[(1000, 1)], &[(3600, 0), (7200, 0)], "<+03>-3");
        let zone = Zone::parse(&bytes).unwrap();
        assert_eq!(zone.offset_at(999), 3600);
        assert_eq!(
            zone.offset_at(1000),
            3 * 3600,
            "past the last transition: the footer"
        );
        let no_footer = tzif(&[(1000, 1), (2000, 0)], &[(3600, 0), (7200, 1)], "");
        let zone = Zone::parse(&no_footer).unwrap();
        assert_eq!((zone.offset_at(1500), zone.offset_at(5000)), (7200, 3600));
        let only_rule = tzif(&[], &[(-25200, 0)], "MST7");
        assert_eq!(Zone::parse(&only_rule).unwrap().offset_at(0), -25200);
        // Every cut of a valid file, and garbage, is refused or read without a panic.
        for end in 0..bytes.len() {
            let _ = Zone::parse(&bytes[..end]);
        }
        assert_eq!(Zone::parse(b"TZif2"), None);
        let mut huge = bytes.clone();
        huge[20 + 44 + 4 * 3..20 + 44 + 4 * 4].copy_from_slice(&u32::MAX.to_be_bytes());
        let _ = Zone::parse(&huge);
        let mut bad_index = tzif(&[(1000, 7)], &[(3600, 0)], "");
        assert_eq!(Zone::parse(&bad_index), None);
        bad_index.clear();
    }

    #[test]
    fn where_the_zone_comes_from() {
        assert_eq!(zone_of(Some(""), None).unwrap().offset_at(0), 0);
        assert_eq!(zone_of(Some(":"), None).unwrap().offset_at(0), 0);
        assert_eq!(
            zone_of(Some("EST5EDT,M3.2.0,M11.1.0"), None)
                .unwrap()
                .offset_at(unix(2026, 7, 1, 0, 0)),
            -4 * 3600
        );
        let dir = std::env::temp_dir().join(format!("exo-tools-tz-{}", std::process::id()));
        std::fs::create_dir_all(dir.join("Test")).unwrap();
        std::fs::write(
            dir.join("Test/Zone"),
            tzif(&[], &[(19800, 0)], "<+0530>-5:30"),
        )
        .unwrap();
        let d = dir.to_str().unwrap();
        assert_eq!(
            zone_of(Some("Test/Zone"), Some(d)).unwrap().offset_at(0),
            19800
        );
        let path = format!("{d}/Test/Zone");
        assert_eq!(zone_of(Some(&path), None).unwrap().offset_at(0), 19800);
        assert_eq!(
            zone_of(Some(&format!(":{path}")), None)
                .unwrap()
                .offset_at(0),
            19800
        );
        assert!(
            !safe_zone_name("../etc/passwd")
                && !safe_zone_name("a//b")
                && safe_zone_name("America/Phoenix")
        );
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn the_systems_zone_is_read_without_a_panic() {
        // Whatever this machine has; the date is a real one.
        let now = exo_write::Clock::now_unix(&LocalClock);
        let offset = local_offset(now);
        assert!(offset.abs() <= 26 * 3600, "{offset}");
        let today = exo_write::Clock::today(&LocalClock);
        assert_eq!(today.to_string().len(), 10);
    }
}
