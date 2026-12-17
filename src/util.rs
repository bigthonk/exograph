//! Small shared plumbing: object ids, time, dates, hashes, globs and the session id.
//!
//! Everything here is pure except [`now_unix`], [`today_local`] and
//! [`random_session_id`].

use std::fmt;
use std::hash::{BuildHasher, Hasher};
use std::str::FromStr;

use sha2::{Digest, Sha256};

// ---------------------------------------------------------------------------
// Hex
// ---------------------------------------------------------------------------

const HEX: &[u8; 16] = b"0123456789abcdef";

/// Lowercase hex of `bytes`.
pub fn hex_encode(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        out.push(HEX[(b >> 4) as usize] as char);
        out.push(HEX[(b & 0x0f) as usize] as char);
    }
    out
}

/// Bytes of a lowercase hex string. `None` when the length is odd or a character is not
/// one of `0-9a-f` (uppercase is rejected: the contract writes hex in lowercase).
pub fn hex_decode(hex: &str) -> Option<Vec<u8>> {
    let h = hex.as_bytes();
    let (pairs, rest) = h.as_chunks::<2>();
    if !rest.is_empty() {
        return None;
    }
    let mut out = Vec::with_capacity(pairs.len());
    for [high, low] in pairs {
        out.push((hex_val(*high)? << 4) | hex_val(*low)?);
    }
    Some(out)
}

fn hex_val(c: u8) -> Option<u8> {
    match c {
        b'0'..=b'9' => Some(c - b'0'),
        b'a'..=b'f' => Some(c - b'a' + 10),
        _ => None,
    }
}

/// True when `s` is not empty and holds only `0-9a-f`.
pub fn is_lower_hex(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|c| hex_val(c).is_some())
}

// ---------------------------------------------------------------------------
// Object ids
// ---------------------------------------------------------------------------

/// A git object id: 20 bytes (SHA-1) or 32 bytes (SHA-256).
///
/// Contract section 0: full lowercase hex in tool calls and vault text, a `BLOB` in SQL.
/// The type serialises to hex with serde and binds to a `BLOB` with rusqlite, so the two
/// encodings cannot be mixed up.
#[derive(Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct Oid {
    len: u8,
    bytes: [u8; 32],
}

impl Oid {
    /// From raw bytes. `None` unless there are exactly 20 or 32 of them.
    pub fn from_bytes(bytes: &[u8]) -> Option<Oid> {
        if bytes.len() != 20 && bytes.len() != 32 {
            return None;
        }
        let mut buf = [0u8; 32];
        buf[..bytes.len()].copy_from_slice(bytes);
        Some(Oid {
            len: bytes.len() as u8,
            bytes: buf,
        })
    }

    /// From full lowercase hex: 40 or 64 digits. `None` for anything else, including
    /// abbreviations (resolve those with `git::Mirror::resolve_rev`).
    pub fn from_hex(hex: &str) -> Option<Oid> {
        if hex.len() != 40 && hex.len() != 64 {
            return None;
        }
        Oid::from_bytes(&hex_decode(hex)?)
    }

    /// The raw bytes, 20 or 32 of them.
    pub fn as_bytes(&self) -> &[u8] {
        &self.bytes[..self.len as usize]
    }

    /// Full lowercase hex.
    pub fn to_hex(&self) -> String {
        hex_encode(self.as_bytes())
    }
}

impl fmt::Display for Oid {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.to_hex())
    }
}

impl fmt::Debug for Oid {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Oid({})", self.to_hex())
    }
}

impl FromStr for Oid {
    type Err = crate::error::Error;
    fn from_str(s: &str) -> Result<Self, Self::Err> {
        Oid::from_hex(s).ok_or_else(|| {
            crate::error::Error::invalid(
                "oid",
                format!("not a full lowercase hex object id: {s:?}"),
            )
        })
    }
}

impl serde::Serialize for Oid {
    fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        s.serialize_str(&self.to_hex())
    }
}

impl<'de> serde::Deserialize<'de> for Oid {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        let s = String::deserialize(d)?;
        Oid::from_hex(&s)
            .ok_or_else(|| serde::de::Error::custom("expected 40 or 64 lowercase hex digits"))
    }
}

impl rusqlite::types::ToSql for Oid {
    fn to_sql(&self) -> rusqlite::Result<rusqlite::types::ToSqlOutput<'_>> {
        Ok(rusqlite::types::ToSqlOutput::Borrowed(
            rusqlite::types::ValueRef::Blob(self.as_bytes()),
        ))
    }
}

impl rusqlite::types::FromSql for Oid {
    fn column_result(value: rusqlite::types::ValueRef<'_>) -> rusqlite::types::FromSqlResult<Self> {
        let bytes = value.as_blob()?;
        Oid::from_bytes(bytes).ok_or(rusqlite::types::FromSqlError::InvalidBlobSize {
            expected_size: 20,
            blob_size: bytes.len(),
        })
    }
}

/// Splits the `commits.parents` column (parent ids concatenated, first parent first) into
/// ids of `width` bytes each. `None` when the length is not a multiple of `width`.
pub fn split_oids(concatenated: &[u8], width: usize) -> Option<Vec<Oid>> {
    if width == 0 || !concatenated.len().is_multiple_of(width) {
        return None;
    }
    concatenated
        .chunks_exact(width)
        .map(Oid::from_bytes)
        .collect()
}

/// Joins object ids into the `commits.parents` column form.
pub fn join_oids(oids: &[Oid]) -> Vec<u8> {
    let mut out = Vec::with_capacity(oids.len() * 32);
    for o in oids {
        out.extend_from_slice(o.as_bytes());
    }
    out
}

// ---------------------------------------------------------------------------
// Time
// ---------------------------------------------------------------------------

/// Seconds since the Unix epoch, now.
pub fn now_unix() -> i64 {
    match std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH) {
        Ok(d) => d.as_secs() as i64,
        Err(e) => -(e.duration().as_secs() as i64),
    }
}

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
        2 if is_leap(year) => 29,
        2 => 28,
        _ => 0,
    }
}

/// RFC 3339 in UTC, to the second: `2026-11-30T22:14:05Z` (contract section 0).
pub fn format_rfc3339(unix: i64) -> String {
    let days = unix.div_euclid(86_400);
    let secs = unix.rem_euclid(86_400);
    let (y, m, d) = civil_from_days(days);
    format!(
        "{y:04}-{m:02}-{d:02}T{:02}:{:02}:{:02}Z",
        secs / 3600,
        (secs % 3600) / 60,
        secs % 60
    )
}

/// Unix seconds of an RFC 3339 time. Accepts `Z` or a numeric offset and an optional
/// fraction, which is dropped. `None` for anything else, including a date without a time.
pub fn parse_rfc3339(s: &str) -> Option<i64> {
    let b = s.as_bytes();
    if b.len() < 20 || !(b[10] == b'T' || b[10] == b't') {
        return None;
    }
    let date = NoteDate::parse(&s[..10])?;
    let (month, day) = (date.month?, date.day?);
    if b[13] != b':' || b[16] != b':' {
        return None;
    }
    let hour = two_digits(&b[11..13])?;
    let minute = two_digits(&b[14..16])?;
    let second = two_digits(&b[17..19])?;
    if hour > 23 || minute > 59 || second > 60 {
        return None;
    }
    let mut rest = &b[19..];
    if rest.first() == Some(&b'.') {
        let digits = rest[1..].iter().take_while(|c| c.is_ascii_digit()).count();
        if digits == 0 {
            return None;
        }
        rest = &rest[1 + digits..];
    }
    let offset = match rest {
        [b'Z'] | [b'z'] => 0,
        [sign @ (b'+' | b'-'), h1, h2, b':', m1, m2] => {
            let oh = two_digits(&[*h1, *h2])?;
            let om = two_digits(&[*m1, *m2])?;
            if oh > 23 || om > 59 {
                return None;
            }
            let secs = (oh * 3600 + om * 60) as i64;
            if *sign == b'+' { secs } else { -secs }
        }
        _ => return None,
    };
    let days = days_from_civil(date.year as i64, month as u32, day as u32);
    Some(days * 86_400 + (hour * 3600 + minute * 60 + second) as i64 - offset)
}

fn two_digits(b: &[u8]) -> Option<u32> {
    if b.len() == 2 && b[0].is_ascii_digit() && b[1].is_ascii_digit() {
        Some(((b[0] - b'0') * 10 + (b[1] - b'0')) as u32)
    } else {
        None
    }
}

// ---------------------------------------------------------------------------
// Dates on note lines and in `When` arguments
// ---------------------------------------------------------------------------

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
        if !matches!(b.len(), 4 | 7 | 10) || !b[..4].iter().all(u8::is_ascii_digit) {
            return None;
        }
        let year: u16 = s[..4].parse().ok()?;
        let mut date = NoteDate {
            year,
            month: None,
            day: None,
        };
        if b.len() >= 7 {
            if b[4] != b'-' {
                return None;
            }
            let month = two_digits(&b[5..7])?;
            if !(1..=12).contains(&month) {
                return None;
            }
            date.month = Some(month as u8);
            if b.len() == 10 {
                if b[7] != b'-' {
                    return None;
                }
                let day = two_digits(&b[8..10])?;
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
            (Some(_), None) if m == 12 => (y + 1, 1, 1),
            (Some(_), None) => (y, m + 1, 1),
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

    /// The `YYYY-MM-DD` date that contains `unix`, in UTC.
    pub fn from_unix(unix: i64) -> NoteDate {
        NoteDate::from_days(unix.div_euclid(86_400))
    }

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

/// Today's date in the server's local time zone (contract 4.2: the stamp date).
///
/// The zone offset comes from `gix::date`, which already links a time zone database, so
/// no further dependency is needed. Falls back to UTC when the zone cannot be read.
pub fn today_local() -> NoteDate {
    let now = gix::date::Time::now_local_or_utc();
    NoteDate::from_days((now.seconds + now.offset as i64).div_euclid(86_400))
}

/// The date half of a `When` argument (tools-v2.json): a calendar date or an exact time.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WhenDate {
    /// `YYYY-MM-DD`: the whole day.
    Date(NoteDate),
    /// An RFC 3339 time, as Unix seconds.
    Time(i64),
}

impl WhenDate {
    /// `None` when `s` is neither a date nor an RFC 3339 time. A `When` value that fails
    /// here is a commit id or a ref name.
    pub fn parse(s: &str) -> Option<WhenDate> {
        // Only a full date counts here. `2026` or `2026-09` could as well be a tag, and
        // the schema names the `2026-09-30` form.
        match NoteDate::parse(s) {
            Some(d) if d.day.is_some() => Some(WhenDate::Date(d)),
            Some(_) => None,
            None => parse_rfc3339(s).map(WhenDate::Time),
        }
    }

    /// As an upper bound or `as_of`: commits with `commit_time <= ` this value qualify.
    /// A date means the end of its last day.
    pub fn upper_unix(&self) -> i64 {
        match self {
            WhenDate::Date(d) => d.end_unix() - 1,
            WhenDate::Time(t) => *t,
        }
    }

    /// As a lower bound: the resolved commit is the nearest to the head with
    /// `commit_time < ` this value. A date means the start of its first day.
    pub fn lower_unix(&self) -> i64 {
        match self {
            WhenDate::Date(d) => d.start_unix(),
            WhenDate::Time(t) => *t,
        }
    }
}

// ---------------------------------------------------------------------------
// SHA-256: checksums, line ids, author ids
// ---------------------------------------------------------------------------

/// SHA-256 of `bytes`.
pub fn sha256(bytes: &[u8]) -> [u8; 32] {
    let mut out = [0u8; 32];
    out.copy_from_slice(&Sha256::digest(bytes));
    out
}

/// SHA-256 of `bytes` as 64 lowercase hex digits.
pub fn sha256_hex(bytes: &[u8]) -> String {
    hex_encode(&sha256(bytes))
}

/// A note checksum over the file's bytes: `sha256:` and 64 hex digits (contract section 0).
pub fn note_checksum(file_bytes: &[u8]) -> String {
    format!("sha256:{}", sha256_hex(file_bytes))
}

/// Formats 32 stored checksum bytes (`note.checksum`) the way tools print them.
pub fn checksum_to_string(sha: &[u8]) -> String {
    format!("sha256:{}", hex_encode(sha))
}

/// The 32 bytes of a `sha256:<64 hex>` string. `None` for any other form.
pub fn parse_checksum(s: &str) -> Option<[u8; 32]> {
    let hex = s.strip_prefix("sha256:")?;
    if hex.len() != 64 {
        return None;
    }
    hex_decode(hex)?.try_into().ok()
}

/// The part of a note line that its id is computed over: the line without leading
/// whitespace, without the `- ` list marker and without trailing whitespace
/// (contract 4.4).
pub fn line_body(line: &str) -> &str {
    let s = line.trim_start();
    let s = s.strip_prefix("- ").unwrap_or(s);
    s.trim_end()
}

/// The id of a note line: the first 12 hex digits of the SHA-256 of [`line_body`]
/// (contract 4.4).
pub fn line_id(line: &str) -> String {
    sha256_hex(line_body(line).as_bytes())[..12].to_string()
}

/// The fields an author id is computed over (contract 5.1). Absent values are `None`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct AuthorFields<'a> {
    /// `human`, `ai`, `mixed` or `unknown`.
    pub kind: &'a str,
    pub principal: &'a str,
    pub agent: &'a str,
    pub model: Option<&'a str>,
    /// `configured` or `client-reported`.
    pub model_trust: Option<&'a str>,
    pub harness: Option<&'a str>,
    pub harness_trust: Option<&'a str>,
}

/// The author id: the first 8 hex digits of the SHA-256 of the eight-line block in
/// contract 5.1.
pub fn author_id(f: &AuthorFields<'_>) -> String {
    let block = format!(
        "exograph-author/1\nkind={}\nprincipal={}\nagent={}\nmodel={}\nmodel_trust={}\nharness={}\nharness_trust={}\n",
        f.kind,
        f.principal,
        f.agent,
        f.model.unwrap_or(""),
        f.model_trust.unwrap_or(""),
        f.harness.unwrap_or(""),
        f.harness_trust.unwrap_or(""),
    );
    sha256_hex(block.as_bytes())[..8].to_string()
}

/// The fields a version 2 author id is computed over (contract 7.5). Absent values are
/// `None`; `owners` is empty when no agent is in the chain.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct AuthorFieldsV2<'a> {
    /// `human`, `ai`, `mixed` or `unknown`.
    pub kind: &'a str,
    /// `person:alice > agent:alice-assistant`.
    pub chain: &'a str,
    /// `agent:alice-assistant=person:alice; ...`, in chain order.
    pub owners: &'a str,
    /// `credential` or `local`.
    pub identity_trust: &'a str,
    pub model: Option<&'a str>,
    pub model_trust: Option<&'a str>,
    pub harness: Option<&'a str>,
    pub harness_trust: Option<&'a str>,
}

/// The version 2 author id: the first 8 hex digits of the SHA-256 of the nine-line
/// block in contract 7.5.
pub fn author_id_v2(f: &AuthorFieldsV2<'_>) -> String {
    author_id_v2_salted(f, None)
}

/// [`author_id_v2`] of a record that carries a `salt`: the nine lines, then
/// `salt=<salt>` and a line feed. A record has a salt only when the id of its fields
/// was already taken by another record in its vault (contract 7.5).
pub fn author_id_v2_salted(f: &AuthorFieldsV2<'_>, salt: Option<&str>) -> String {
    let mut block = format!(
        "exograph-author/2\nkind={}\nchain={}\nowners={}\nidentity_trust={}\nmodel={}\nmodel_trust={}\nharness={}\nharness_trust={}\n",
        f.kind,
        f.chain,
        f.owners,
        f.identity_trust,
        f.model.unwrap_or(""),
        f.model_trust.unwrap_or(""),
        f.harness.unwrap_or(""),
        f.harness_trust.unwrap_or(""),
    );
    if let Some(salt) = salt {
        block.push_str(&format!("salt={salt}\n"));
    }
    sha256_hex(block.as_bytes())[..8].to_string()
}

/// `n` random bytes from the operating system, as lowercase hex.
pub fn random_hex(n: usize) -> std::io::Result<String> {
    let mut bytes = vec![0u8; n];
    getrandom::fill(&mut bytes).map_err(|e| std::io::Error::other(e.to_string()))?;
    Ok(hex_encode(&bytes))
}

// ---------------------------------------------------------------------------
// Private files
// ---------------------------------------------------------------------------

/// Creates a new file at `path` for writing, readable and writable by its owner only
/// (0600 on Unix). Fails with `AlreadyExists` when anything is at `path`, a symbolic
/// link included, which is never followed (`O_CREAT | O_EXCL`).
pub fn new_private_file(path: &std::path::Path) -> std::io::Result<std::fs::File> {
    let mut options = std::fs::OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    options.open(path)
}

/// Opens `path` for appending, creating it readable and writable by its owner only
/// (0600 on Unix) when it does not exist. The file is also open for reading, so the
/// caller can look at what it ends with; every write still lands at its end.
pub fn append_private_file(path: &std::path::Path) -> std::io::Result<std::fs::File> {
    let mut options = std::fs::OpenOptions::new();
    options.create(true).read(true).append(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    options.open(path)
}

/// `create_dir_all`, with every directory it creates open to its owner only (0700 on
/// Unix). Directories that exist are left as they are.
pub fn create_private_dir_all(path: &std::path::Path) -> std::io::Result<()> {
    let mut builder = std::fs::DirBuilder::new();
    builder.recursive(true);
    #[cfg(unix)]
    std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
    builder.create(path)
}

/// `create_dir`, the directory open to its owner only (0700 on Unix).
pub fn create_private_dir(path: &std::path::Path) -> std::io::Result<()> {
    let mut builder = std::fs::DirBuilder::new();
    #[cfg(unix)]
    std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
    builder.create(path)
}

// ---------------------------------------------------------------------------
// Directory listings
// ---------------------------------------------------------------------------

/// The entries of the directory `dir`, if it can also be entered. A directory that may
/// be read but not searched (mode 644) lists its names, yet nothing in it can be looked
/// at or opened, so each entry would fail on its own; it is refused here as one that
/// cannot be listed, with the error of looking into it (`PermissionDenied`), so the
/// vault pass counts it once.
pub fn read_dir_entered(dir: &std::path::Path) -> std::io::Result<std::fs::ReadDir> {
    let entries = std::fs::read_dir(dir)?;
    std::fs::symlink_metadata(dir.join("."))?;
    Ok(entries)
}

/// The entries of the directory `dir`, sorted by name. A file system lists a directory
/// in an order of its own (by a hash of the name on APFS and ext4, newest first on
/// tmpfs), so a listing whose order can reach a message or an answer goes through here,
/// and the same files give the same words on every machine (audit P1, check 1.11). An
/// entry that cannot be read is an error, as `read_dir` gives it.
pub fn sorted_dir(dir: &std::path::Path) -> std::io::Result<Vec<std::fs::DirEntry>> {
    let mut entries = std::fs::read_dir(dir)?.collect::<std::io::Result<Vec<_>>>()?;
    entries.sort_by_key(std::fs::DirEntry::file_name);
    Ok(entries)
}

// ---------------------------------------------------------------------------
// Globs
// ---------------------------------------------------------------------------

/// Matches one path segment against a pattern in which `*` stands for any run of
/// characters, possibly empty. No other character is special.
fn segment_match(pattern: &[u8], text: &[u8]) -> bool {
    let (mut p, mut t) = (0, 0);
    let mut star: Option<(usize, usize)> = None;
    while t < text.len() {
        if p < pattern.len() && pattern[p] == b'*' {
            star = Some((p, t));
            p += 1;
        } else if p < pattern.len() && pattern[p] == text[t] {
            p += 1;
            t += 1;
        } else if let Some((sp, st)) = star {
            p = sp + 1;
            t = st + 1;
            star = Some((sp, st + 1));
        } else {
            return false;
        }
    }
    pattern[p..].iter().all(|c| *c == b'*')
}

fn segments(s: &str) -> Vec<&str> {
    s.split('/')
        .filter(|seg| !seg.is_empty() && *seg != ".")
        .collect()
}

/// True for a character that must not appear in a line the server writes into a note:
/// a control character, a Unicode line or paragraph separator (which some readers
/// treat as a line break, so that text after it would read as a line of its own), a
/// bidirectional control (which reorders what a person sees), and the invisible
/// characters U+200B, U+2060 and U+FEFF (which make two different strings look alike).
///
/// The joiners U+200C and U+200D are allowed: Persian, Indic scripts and emoji use them.
pub fn unsafe_in_a_line(c: char) -> bool {
    c.is_control()
        || matches!(
            c,
            '\u{2028}' | '\u{2029}'
                | '\u{200E}' | '\u{200F}'
                | '\u{202A}'..='\u{202E}'
                | '\u{2066}'..='\u{2069}'
                | '\u{200B}' | '\u{2060}' | '\u{FEFF}'
        )
}

/// True for a character that must not appear in the path of a note the server writes:
/// everything [`unsafe_in_a_line`] names, and every other invisible or look-alike
/// space, so that no directory can be made that displays as `sources` or `.exograph`.
pub fn unsafe_in_a_path(c: char) -> bool {
    unsafe_in_a_line(c)
        || matches!(
            c,
            '\u{00A0}' | '\u{00AD}' | '\u{034F}' | '\u{061C}' | '\u{115F}' | '\u{1160}'
                | '\u{17B4}' | '\u{17B5}' | '\u{180B}'..='\u{180F}'
                | '\u{2000}'..='\u{200F}'
                | '\u{202F}' | '\u{205F}'..='\u{206F}'
                | '\u{3000}' | '\u{3164}' | '\u{FE00}'..='\u{FE0F}' | '\u{FFA0}'
                | '\u{E0000}'..='\u{E0FFF}'
        )
}

/// The skeleton of a path segment: what it looks like, for comparing it with a reserved
/// name such as `sources` or a leading dot.
///
/// Each character is case-folded fully (upper case, then lower case, so the long s
/// `ſ` folds to `s` as a case-insensitive file system folds it), the folded text is put
/// in canonical decomposition (NFD, so a precomposed `ṡ`, `ŝ` or `ó` becomes its base
/// letter and a mark), the compatibility forms of NFKC that matter for Latin letters
/// (full-width forms, mathematical letters and digits, letter-like symbols) are mapped
/// to ASCII, combining marks are dropped, and the common look-alikes of Unicode TR39
/// for the letters of `sources` and for `.` (Cyrillic `ѕ о с е г ꙅ`, Greek `ο υ σ`,
/// small capitals, Cherokee, Armenian, digit zeros, letters with a hook, stroke, bar or
/// tail that does not decompose, such as `ʂ ꞩ ø ʉ ɍ ȼ ɇ`) are mapped to the ASCII
/// letter they pass for. ASCII is only lower-cased, so for an ASCII segment the
/// skeleton is its lower case.
///
/// It is deliberately coarse: it decides only whether a segment may be written, never
/// how a segment is stored.
pub fn path_skeleton(segment: &str) -> String {
    use unicode_normalization::UnicodeNormalization;
    use unicode_normalization::char::is_combining_mark;
    if segment.is_ascii() {
        return segment.to_ascii_lowercase();
    }
    let folded: String = segment
        .chars()
        .flat_map(char::to_uppercase)
        .flat_map(char::to_lowercase)
        .collect();
    let mut out = String::with_capacity(folded.len());
    for c in folded.nfd() {
        if c.is_ascii() {
            out.push(c);
        } else if let Some(mapped) = skeleton_char(c) {
            out.push(mapped);
        } else if !is_combining_mark(c) {
            out.push(c);
        }
    }
    out
}

/// The ASCII character a folded non-ASCII character passes for, if any.
fn skeleton_char(c: char) -> Option<char> {
    let cp = c as u32;
    // Full-width ASCII (NFKC).
    if (0xFF01..=0xFF5E).contains(&cp) {
        return char::from_u32(cp - 0xFEE0).map(|a| a.to_ascii_lowercase());
    }
    // Mathematical alphanumeric letters, 13 alphabets of A-Z then a-z (NFKC).
    if (0x1D400..=0x1D6A3).contains(&cp) {
        let i = ((cp - 0x1D400) % 52) as u8;
        return Some((b'a' + i % 26) as char);
    }
    // Mathematical digits (NFKC).
    if (0x1D7CE..=0x1D7FF).contains(&cp) {
        return Some((b'0' + ((cp - 0x1D7CE) % 10) as u8) as char);
    }
    Some(match c {
        // s
        '\u{0455}' | '\u{A731}' | '\u{01BD}' | '\u{ABAA}' | '\u{10448}' | '\u{0282}'
        | '\u{A7A9}' | '\u{A645}' | '\u{023F}' | '\u{1D8A}' | '\u{1D74}' => 's',
        // o, and the zeros that pass for it
        '\u{043E}' | '\u{03BF}' | '\u{03C3}' | '\u{0585}' | '\u{1D0F}' | '\u{1D11}'
        | '\u{2134}' | '\u{05E1}' | '\u{0647}' | '\u{0665}' | '\u{06F5}' | '\u{0966}'
        | '\u{0A66}' | '\u{0AE6}' | '\u{0BE6}' | '\u{0C66}' | '\u{0CE6}' | '\u{0D66}'
        | '\u{0E50}' | '\u{0ED0}' | '\u{101D}' | '\u{1040}' | '\u{2C9F}' | '\u{ABBB}'
        | '\u{00F8}' | '\u{0275}' | '\u{A74B}' | '\u{A74D}' | '\u{1D13}' | '\u{04E9}'
        | '\u{0473}' | '\u{2C7A}' => 'o',
        // u
        '\u{03C5}' | '\u{057D}' | '\u{1D1C}' | '\u{028B}' | '\u{A79F}' | '\u{AB4E}'
        | '\u{AB52}' | '\u{222A}' | '\u{22C3}' | '\u{144C}' | '\u{0289}' | '\u{1D7E}'
        | '\u{1D99}' => 'u',
        // r
        '\u{0433}' | '\u{1D26}' | '\u{2C85}' | '\u{AB81}' | '\u{AB47}' | '\u{AB48}'
        | '\u{AB71}' | '\u{0280}' | '\u{211B}' | '\u{211C}' | '\u{211D}' | '\u{024D}'
        | '\u{027C}' | '\u{027D}' | '\u{027E}' | '\u{1D72}' | '\u{1D73}' | '\u{1D89}'
        | '\u{A7A7}' | '\u{A75B}' => 'r',
        // c
        '\u{0441}' | '\u{03F2}' | '\u{217D}' | '\u{1D04}' | '\u{2CA5}' | '\u{ABAF}'
        | '\u{2102}' | '\u{212D}' | '\u{1043D}' | '\u{0188}' | '\u{023C}' | '\u{0255}'
        | '\u{A793}' | '\u{A794}' => 'c',
        // e
        '\u{0435}' | '\u{04BD}' | '\u{212E}' | '\u{212F}' | '\u{2147}' | '\u{AB32}'
        | '\u{1D07}' | '\u{2130}' | '\u{AB7C}' | '\u{0247}' | '\u{1D92}' | '\u{AB34}'
        | '\u{2C78}' => 'e',
        // .
        '\u{2024}' | '\u{A4F8}' | '\u{0660}' | '\u{06F0}' | '\u{0701}' | '\u{0702}'
        | '\u{10A50}' | '\u{A60E}' | '\u{FE52}' | '\u{1D16D}' => '.',
        _ => return None,
    })
}

/// A score as a share of the best score of its scope, rounded to four decimals: what a
/// `search` answer serves, so that the scopes compare. A scope whose best score is not
/// positive has every hit at 1; a score that is not finite is 0.
pub fn score_share(score: f64, best: f64) -> f64 {
    if best > 0.0 {
        let share = (score / best).clamp(0.0, 1.0);
        if share.is_finite() {
            (share * 1e4).round() / 1e4
        } else {
            0.0
        }
    } else {
        1.0
    }
}

/// The longest `PathGlob` a tool takes, in characters (tools-v2.json).
pub const PATH_GLOB_MAX_CHARS: usize = 1024;
/// The most segments of a `PathGlob` a tool takes (tools-v2.json): a glob is matched
/// against every path of a tree at a cost of its segments times the path's, so a
/// glob of 60,000 segments cost seconds of CPU for an answer with no hit.
pub const PATH_GLOB_MAX_SEGMENTS: usize = 64;

/// The number of segments of a `PathGlob`, as [`PathGlob`] counts them: empty
/// segments and `.` are not counted.
pub fn path_glob_segments(pattern: &str) -> usize {
    segments(pattern).len()
}

/// `PathGlob` from tools-v2.json: `*` matches inside a segment, `**` across segments, and
/// a directory path matches everything under it. Matching is case-sensitive.
///
/// The last rule means a pattern matches when it matches the whole path or any leading
/// run of its segments: `src` matches `src/a/b.rs`, and `src/*.rs` matches `src/a.rs`.
/// `*.rs` matches only at the top level; write `**/*.rs` for any depth.
///
/// The pattern is split once, by [`PathGlob::new`], and then matched against any number
/// of paths. The work of one match is the number of pattern segments times the number
/// of path segments, whatever the pattern: a pattern of many `**` is not tried split by
/// split.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PathGlob {
    /// The segments, with several `**` in a row as one: they match what one does.
    pat: Vec<String>,
}

impl PathGlob {
    pub fn new(pattern: &str) -> PathGlob {
        let mut pat: Vec<String> = segments(pattern).into_iter().map(str::to_string).collect();
        pat.dedup_by(|b, a| *a == "**" && *b == "**");
        PathGlob { pat }
    }

    /// True when the glob matches `path`.
    pub fn matches(&self, path: &str) -> bool {
        let pat = &self.pat;
        let done = pat.len();
        // `at[i]`: the first `i` pattern segments can match the path segments read so
        // far. A `**` may match nothing, so reaching it also reaches the segment after it.
        let settle = |at: &mut [bool]| {
            for i in 0..done {
                if at[i] && pat[i] == "**" {
                    at[i + 1] = true;
                }
            }
        };
        let mut at = vec![false; done + 1];
        at[0] = true;
        settle(&mut at);
        let mut next = vec![false; done + 1];
        for segment in segments(path) {
            // The whole pattern matched a leading run of segments: a directory matches
            // everything under it.
            if at[done] {
                return true;
            }
            next.iter_mut().for_each(|reached| *reached = false);
            for i in 0..done {
                if !at[i] {
                    continue;
                }
                if pat[i] == "**" {
                    next[i] = true;
                } else if segment_match(pat[i].as_bytes(), segment.as_bytes()) {
                    next[i + 1] = true;
                }
            }
            settle(&mut next);
            if !next.iter().any(|reached| *reached) {
                return false;
            }
            std::mem::swap(&mut at, &mut next);
        }
        at[done]
    }
}

/// [`PathGlob::matches`] for one path. A caller that matches many paths against the
/// same pattern makes the [`PathGlob`] once instead.
pub fn path_glob_match(pattern: &str, path: &str) -> bool {
    PathGlob::new(pattern).matches(path)
}

/// The directory prefix of a `PathGlob` that holds no wildcard, without a trailing slash:
/// `src/net` for `src/net/*/mod.rs`, and the empty string for `**/*.rs`. Every path the
/// glob matches is this prefix or lies under it, so an index can narrow by it first.
pub fn path_glob_prefix(pattern: &str) -> String {
    segments(pattern)
        .into_iter()
        .take_while(|seg| !seg.contains('*'))
        .collect::<Vec<_>>()
        .join("/")
}

/// One entry of `Repos` from tools-v2.json against a repository id: `*` matches inside
/// one path segment, and the number of segments must be equal.
pub fn repo_glob_match(pattern: &str, repo_id: &str) -> bool {
    let (p, r) = (segments(pattern), segments(repo_id));
    p.len() == r.len()
        && p.iter()
            .zip(&r)
            .all(|(ps, rs)| segment_match(ps.as_bytes(), rs.as_bytes()))
}

// ---------------------------------------------------------------------------
// Session id
// ---------------------------------------------------------------------------

/// Twelve random lowercase hex digits (contract 5.2: the write-log session).
///
/// The randomness is the standard library's per-process hash seed, which the operating
/// system supplies, mixed with the clock and the process id. It is not a secret and is
/// not used as one; it only has to differ between server processes.
pub fn random_session_id() -> String {
    let mut seed = Vec::with_capacity(64);
    for _ in 0..2 {
        let mut h = std::collections::hash_map::RandomState::new().build_hasher();
        h.write_u64(0x6578_6f67_7261_7068);
        seed.extend_from_slice(&h.finish().to_le_bytes());
    }
    if let Ok(d) = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH) {
        seed.extend_from_slice(&d.as_nanos().to_le_bytes());
    }
    seed.extend_from_slice(&std::process::id().to_le_bytes());
    sha256_hex(&seed)[..12].to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sorted_dir_lists_by_name() {
        let tmp = tempfile::tempdir().unwrap();
        // No two names differ by case only: a file system may fold them to one.
        let names = ["c", "a", "B", "b.md", "a0", "Z", "a-b"];
        for name in names {
            std::fs::write(tmp.path().join(name), "x").unwrap();
        }
        std::fs::create_dir(tmp.path().join("d")).unwrap();
        let listed: Vec<String> = sorted_dir(tmp.path())
            .unwrap()
            .iter()
            .map(|e| e.file_name().into_string().unwrap())
            .collect();
        assert_eq!(listed, ["B", "Z", "a", "a-b", "a0", "b.md", "c", "d"]);
        let missing = sorted_dir(&tmp.path().join("missing")).unwrap_err();
        assert_eq!(missing.kind(), std::io::ErrorKind::NotFound);
    }

    #[test]
    fn path_skeletons() {
        for twin in [
            "sources",
            "SOURCES",
            "\u{017F}ources",
            "\u{0455}ources",
            "\u{0405}OURCES",
            "\u{FF33}ources",
            "\u{1D42C}\u{1D428}urces",
            "s\u{0301}ources",
            "\u{13DA}ources",
        ] {
            assert_eq!(path_skeleton(twin), "sources", "{twin:?}");
        }
        // FS-4 residuals: precomposed letters (NFD first), letters with a hook, stroke,
        // bar or tail that do not decompose, and Cyrillic reversed dze; then one sibling
        // per letter of `sources`.
        for twin in [
            "\u{1E61}ources",                                           // ṡ precomposed
            "\u{015D}ources",                                           // ŝ
            "s\u{00F3}urces",                                           // ó
            "\u{1E60}OURCES",                                           // Ṡ
            "\u{0282}ources",                                           // ʂ
            "\u{A7A9}ources",                                           // ꞩ
            "\u{A7A8}OURCES",                                           // Ꞩ
            "\u{A645}ources",                                           // ꙅ
            "\u{A644}OURCES",                                           // Ꙅ
            "\u{023F}ources",                                           // ȿ
            "\u{1D8A}ources",                                           // ᶊ
            "\u{1D74}ources",                                           // ᵴ
            "\u{015F}\u{01FF}\u{00FC}\u{0155}\u{00E7}\u{00E9}\u{1E69}", // şǿüŕçéṩ
            "s\u{00F8}urces",                                           // ø
            "s\u{0275}urces",                                           // ɵ
            "s\u{A74B}urces",                                           // ꝋ
            "s\u{04E9}urces",                                           // ө
            "so\u{0289}rces",                                           // ʉ
            "so\u{1D7E}rces",                                           // ᵾ
            "sou\u{024D}ces",                                           // ɍ
            "sou\u{027D}ces",                                           // ɽ
            "sou\u{A7A7}ces",                                           // ꞧ
            "sour\u{023C}es",                                           // ȼ
            "sour\u{0188}es",                                           // ƈ
            "sour\u{A793}es",                                           // ꞓ
            "sourc\u{0247}s",                                           // ɇ
            "sourc\u{1D92}s",                                           // ᶒ
            "source\u{0282}",                                           // ʂ last
        ] {
            assert_eq!(path_skeleton(twin), "sources", "{twin:?}");
        }
        for dot in [
            ".git",
            "\u{FF0E}git",
            "\u{2024}x",
            "\u{A4F8}x",
            "\u{FE52}git",
            "\u{1D16D}git",
        ] {
            assert!(path_skeleton(dot).starts_with('.'), "{dot:?}");
        }
        for other in [
            "sources-old",
            "my sources",
            "café",
            "Источники",
            "研究",
            "s0urces",
            "\u{00C5}sa",
            "\u{00F8}l",
            "na\u{00EF}ve",
        ] {
            assert_ne!(path_skeleton(other), "sources", "{other:?}");
            assert!(!path_skeleton(other).starts_with('.'), "{other:?}");
        }
    }

    #[test]
    fn hex_round_trip() {
        assert_eq!(hex_encode(&[0x00, 0xab, 0xff]), "00abff");
        assert_eq!(hex_decode("00abff"), Some(vec![0x00, 0xab, 0xff]));
        assert_eq!(hex_decode("0"), None);
        assert_eq!(hex_decode("0G"), None);
        assert_eq!(hex_decode("AB"), None, "uppercase is rejected");
        assert!(is_lower_hex("4f2a9c0"));
        assert!(!is_lower_hex(""));
        assert!(!is_lower_hex("4F"));
    }

    #[test]
    fn oid_forms() {
        let hex = "4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";
        let oid = Oid::from_hex(hex).unwrap();
        assert_eq!(oid.as_bytes().len(), 20);
        assert_eq!(oid.to_hex(), hex);
        assert_eq!(oid.to_string(), hex);
        assert_eq!(Oid::from_bytes(oid.as_bytes()), Some(oid));
        assert_eq!(hex.parse::<Oid>().unwrap(), oid);
        assert!(Oid::from_hex(&hex[..39]).is_none());
        assert!(Oid::from_hex(&hex.to_uppercase()).is_none());
        assert!(Oid::from_bytes(&[0u8; 21]).is_none());
        let long = "ab".repeat(32);
        assert_eq!(Oid::from_hex(&long).unwrap().as_bytes().len(), 32);
        assert!("zz".parse::<Oid>().is_err());
    }

    #[test]
    fn oid_serde_and_sql() {
        let hex = "4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";
        let oid = Oid::from_hex(hex).unwrap();
        assert_eq!(serde_json::to_string(&oid).unwrap(), format!("\"{hex}\""));
        let back: Oid = serde_json::from_str(&format!("\"{hex}\"")).unwrap();
        assert_eq!(back, oid);
        assert!(serde_json::from_str::<Oid>("\"abc\"").is_err());

        let conn = rusqlite::Connection::open_in_memory().unwrap();
        conn.execute_batch("CREATE TABLE t (oid BLOB NOT NULL) STRICT")
            .unwrap();
        conn.execute("INSERT INTO t VALUES (?1)", [&oid]).unwrap();
        let read: Oid = conn
            .query_row("SELECT oid FROM t", [], |r| r.get(0))
            .unwrap();
        assert_eq!(read, oid);
        let len: i64 = conn
            .query_row("SELECT length(oid) FROM t", [], |r| r.get(0))
            .unwrap();
        assert_eq!(len, 20);
    }

    #[test]
    fn oid_lists() {
        let a = Oid::from_bytes(&[1u8; 20]).unwrap();
        let b = Oid::from_bytes(&[2u8; 20]).unwrap();
        let joined = join_oids(&[a, b]);
        assert_eq!(joined.len(), 40);
        assert_eq!(split_oids(&joined, 20), Some(vec![a, b]));
        assert_eq!(split_oids(&[], 20), Some(vec![]));
        assert_eq!(split_oids(&joined[..39], 20), None);
    }

    #[test]
    fn rfc3339_format_and_parse() {
        assert_eq!(format_rfc3339(0), "1970-01-01T00:00:00Z");
        // The contract's example time.
        let t = parse_rfc3339("2026-11-30T22:14:05Z").unwrap();
        assert_eq!(t, 1_796_076_845);
        assert_eq!(format_rfc3339(t), "2026-11-30T22:14:05Z");
        assert_eq!(format_rfc3339(951_782_400), "2000-02-29T00:00:00Z");
        assert_eq!(format_rfc3339(-1), "1969-12-31T23:59:59Z");
        assert_eq!(parse_rfc3339("2026-11-30T22:14:05.123Z"), Some(t));
        assert_eq!(parse_rfc3339("2026-12-01T00:14:05+02:00"), Some(t));
        assert_eq!(parse_rfc3339("2026-11-30T17:14:05-05:00"), Some(t));
        assert_eq!(parse_rfc3339("2026-11-30"), None);
        assert_eq!(parse_rfc3339("2026-11-30T22:14:05"), None);
        assert_eq!(parse_rfc3339("2026-13-30T22:14:05Z"), None);
        assert_eq!(parse_rfc3339("2026-11-30T25:14:05Z"), None);
        assert_eq!(parse_rfc3339("2026-11-30 22:14:05Z"), None);
    }

    /// Audit P1, T-9: one wrong separator in a time is refused, and an offset with
    /// minutes moves the time by its minutes. The same parser reads `When` arguments of
    /// `history`, credential expiry times and write-log times: a malformed time must be
    /// refused, not read as some other time.
    #[test]
    fn rfc3339_times_honour_offset_minutes_and_refuse_malformed_fields() {
        let at = parse_rfc3339;
        let utc = at("2026-01-01T04:30:00Z").unwrap();

        // Offsets with minutes (India, Newfoundland).
        assert_eq!(at("2026-01-01T10:00:00+05:30"), Some(utc));
        assert_eq!(at("2026-01-01T01:00:00-03:30"), Some(utc));
        assert_eq!(
            at("2026-01-01T04:30:00+23:59"),
            Some(utc - 23 * 3600 - 59 * 60)
        );
        assert_eq!(
            at("2026-01-01T04:30:00-23:59"),
            Some(utc + 23 * 3600 + 59 * 60)
        );

        // The largest values of each field are accepted, a leap second included.
        assert_eq!(
            at("2026-01-01T23:59:60Z"),
            Some(utc + 19 * 3600 + 29 * 60 + 60)
        );

        // One value past each field is refused.
        for bad in [
            "2026-01-01T24:00:00Z",
            "2026-01-01T10:60:00Z",
            "2026-01-01T10:00:61Z",
            "2026-01-01T10:00:00+24:00",
            "2026-01-01T10:00:00+05:60",
            // One separator wrong, the other right.
            "2026-01-01T10x00:00Z",
            "2026-01-01T10:00x00Z",
            // A field that is not two digits. `;` is the digit after `9` in ASCII.
            "2026-01-01T0;:00:00Z",
            "2026-01-01T10:0;:00Z",
            "2026-01-01T~1:00:00Z",
            "2026-0;-01T10:00:00Z",
            "2026-01-01T10:00:00+0;:00",
        ] {
            assert_eq!(at(bad), None, "{bad}");
        }
        assert_eq!(NoteDate::parse("2026-0;"), None);
        assert_eq!(NoteDate::parse("2026-01-0;"), None);
    }

    #[test]
    fn civil_round_trip() {
        for days in [-800_000, -1, 0, 1, 59, 60, 11_016, 20_000, 2_932_896] {
            let (y, m, d) = civil_from_days(days);
            assert_eq!(days_from_civil(y, m, d), days, "{y}-{m}-{d}");
        }
        assert_eq!(civil_from_days(0), (1970, 1, 1));
        assert_eq!(days_from_civil(2000, 3, 1), 11_017);
    }

    /// The Gregorian leap rule, written out independently of [`is_leap`].
    fn leap_by_the_rule(year: i64) -> bool {
        (year % 4 == 0 && year % 100 != 0) || year % 400 == 0
    }

    fn month_length(year: i64, month: u32) -> u32 {
        match month {
            2 if leap_by_the_rule(year) => 29,
            2 => 28,
            4 | 6 | 9 | 11 => 30,
            _ => 31,
        }
    }

    /// Audit P1, T-8: the century term of `civil_from_days` and the "divisible by 400"
    /// rule of `is_leap` are pinned. Commit times of a mirrored repository may lie
    /// anywhere (a project imported from an old system has commits from the 1990s);
    /// they are printed with `format_rfc3339`, and note-line dates are checked with the
    /// leap rule.
    #[test]
    fn calendar_dates_from_1600_to_2500_are_each_the_day_after_the_one_before() {
        // Fixed points on both sides of 2000 and of the century and era boundaries.
        assert_eq!(format_rfc3339(0), "1970-01-01T00:00:00Z");
        assert_eq!(format_rfc3339(946_684_799), "1999-12-31T23:59:59Z");
        assert_eq!(format_rfc3339(951_868_800), "2000-03-01T00:00:00Z");
        assert_eq!(format_rfc3339(-2_203_891_200), "1900-03-01T00:00:00Z");
        assert_eq!(format_rfc3339(4_107_542_400), "2100-03-01T00:00:00Z");
        assert_eq!(format_rfc3339(13_574_563_200), "2400-02-29T00:00:00Z");

        // Every day from 1600-01-01 to 2500-12-31 follows the one before it.
        let first = days_from_civil(1600, 1, 1);
        let last = days_from_civil(2500, 12, 31);
        let mut date = (1600_i64, 1_u32, 1_u32);
        assert_eq!(civil_from_days(first), date);
        for day in first + 1..=last {
            let (y, m, d) = date;
            date = if d < month_length(y, m) {
                (y, m, d + 1)
            } else if m < 12 {
                (y, m + 1, 1)
            } else {
                (y + 1, 1, 1)
            };
            assert_eq!(civil_from_days(day), date, "day {day}");
            assert_eq!(days_from_civil(date.0, date.1, date.2), day, "{date:?}");
        }

        // A note-line date of 29 February exists only in a leap year.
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
        assert_eq!(format_rfc3339(y.start_unix()), "2026-01-01T00:00:00Z");
        assert_eq!(format_rfc3339(y.end_unix()), "2027-01-01T00:00:00Z");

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
        ] {
            assert_eq!(NoteDate::parse(bad), None, "{bad:?}");
        }
        assert!(NoteDate::parse("2024-02-29").is_some());
        assert_eq!(NoteDate::from_unix(1_796_076_845).to_string(), "2026-11-30");
        assert!(
            y < d && d < m,
            "a year sorts before its months, and months in order"
        );
    }

    #[test]
    fn today_is_a_full_date() {
        let t = today_local();
        assert!(t.month.is_some() && t.day.is_some());
        assert!(t.year >= 2024);
    }

    #[test]
    fn when_dates() {
        let d = WhenDate::parse("2026-09-30").unwrap();
        assert_eq!(format_rfc3339(d.lower_unix()), "2026-09-30T00:00:00Z");
        assert_eq!(format_rfc3339(d.upper_unix()), "2026-09-30T23:59:59Z");
        let t = WhenDate::parse("2026-09-30T12:00:00Z").unwrap();
        assert_eq!(t.lower_unix(), t.upper_unix());
        assert_eq!(WhenDate::parse("main"), None);
        assert_eq!(WhenDate::parse("2026"), None, "a bare year may be a tag");
        assert_eq!(WhenDate::parse("2026-09"), None);
        assert_eq!(WhenDate::parse("4f2a9c0"), None);
        assert_eq!(WhenDate::parse("refs/tags/v3.2"), None);
    }

    #[test]
    fn checksums() {
        let c = note_checksum(b"");
        assert_eq!(
            c,
            "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        let raw = parse_checksum(&c).unwrap();
        assert_eq!(raw, sha256(b""));
        assert_eq!(checksum_to_string(&raw), c);
        assert_eq!(parse_checksum("sha256:abcd"), None);
        assert_eq!(parse_checksum(&c[7..]), None);
    }

    /// Contract 4.4: "The first example line in section 4.2 has line id 7eb7bae91f7a."
    #[test]
    fn line_id_matches_the_contract_example() {
        let line = "- [decision] Price lookups go through code://github.com/acme/payments/src/price.rs#PricingClient.price@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c #inferred (by:claude-code@015ee0e9 2026-11-30) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)";
        assert_eq!(line_id(line), "7eb7bae91f7a");
        assert_eq!(line_id(&format!("  {line}  \r\n")), "7eb7bae91f7a");
        assert_eq!(line_id(&line[2..]), "7eb7bae91f7a");
        assert_eq!(line_body("\t- [x] done  "), "[x] done");
        assert_ne!(line_id("- depends_on [[Claims Intake]]"), "7eb7bae91f7a");
    }

    /// Contract 7.5: "That block hashes to 6907aef2".
    #[test]
    fn author_id_v2_matches_the_contract_example() {
        let fields = AuthorFieldsV2 {
            kind: "ai",
            chain: "person:alice > agent:alice-assistant > agent:review-bot",
            owners: "agent:alice-assistant=person:alice; agent:review-bot=team:platform",
            identity_trust: "credential",
            model: Some("anthropic/claude-opus-5-5"),
            model_trust: Some("client-reported"),
            harness: Some("claude-code 2.1.334"),
            harness_trust: Some("client-reported"),
        };
        assert_eq!(author_id_v2(&fields), "6907aef2");
        let local = AuthorFieldsV2 {
            identity_trust: "local",
            ..fields
        };
        assert_ne!(author_id_v2(&local), "6907aef2", "trust is hashed");
    }

    /// Contract 5.1: "That block hashes to 015ee0e9". Contract 4.4 uses `alex@2911fed2`
    /// for the human owner, which is the same rule with no model or harness.
    #[test]
    fn author_id_matches_the_contract_examples() {
        let ai = AuthorFields {
            kind: "ai",
            principal: "alex",
            agent: "claude-code",
            model: Some("anthropic/claude-fable-5-2"),
            model_trust: Some("client-reported"),
            harness: Some("claude-code 2.1.332"),
            harness_trust: Some("client-reported"),
        };
        assert_eq!(author_id(&ai), "015ee0e9");
        let human = AuthorFields {
            kind: "human",
            principal: "alex",
            agent: "alex",
            model: None,
            model_trust: None,
            harness: None,
            harness_trust: None,
        };
        assert_eq!(author_id(&human), "2911fed2");
        let other = AuthorFields {
            model_trust: Some("configured"),
            ..ai
        };
        assert_ne!(
            author_id(&other),
            "015ee0e9",
            "a trust label is part of the id"
        );
    }

    /// The matcher this file had before: every split of the path tried for every `**`.
    /// Right, and exponential in the number of `**`.
    fn path_glob_match_by_trying(pattern: &str, path: &str) -> bool {
        fn go(pat: &[&str], path: &[&str]) -> bool {
            match pat.split_first() {
                None => true,
                Some((&"**", rest)) => (0..=path.len()).any(|skip| go(rest, &path[skip..])),
                Some((seg, rest)) => match path.split_first() {
                    Some((first, tail)) => {
                        segment_match(seg.as_bytes(), first.as_bytes()) && go(rest, tail)
                    }
                    None => false,
                },
            }
        }
        go(&segments(pattern), &segments(path))
    }

    #[test]
    fn a_glob_of_many_double_stars_is_matched_in_no_time_and_as_before() {
        // 30 `**` took minutes: about 1.6 times longer for each one added.
        let pattern = format!("{}zzz", "**/".repeat(30));
        let deep = "a/b/c/d/e/f/g/h/i/j/k/l/m/n/o/p/q/r/s/t.rs";
        let started = std::time::Instant::now();
        for _ in 0..1000 {
            assert!(!path_glob_match(&pattern, deep));
        }
        assert!(path_glob_match(&format!("{}t.rs", "**/".repeat(30)), deep));
        // The old matcher took minutes for one of these calls; a thousand take
        // milliseconds now. Generous, so that a loaded machine cannot fail it (audit
        // P1, T-2).
        assert!(started.elapsed() < std::time::Duration::from_secs(60));

        // The same answers as trying every split, over every pattern and path that
        // can be made of a few segments.
        let parts = ["**", "*", "a", "b", "a*", "*.rs", "x.rs"];
        let names = ["a", "b", "ab", "x.rs", "c"];
        let mut patterns: Vec<String> = vec![String::new()];
        let mut paths: Vec<String> = vec![String::new()];
        for _ in 0..3 {
            let longer: Vec<String> = patterns
                .iter()
                .flat_map(|p| parts.iter().map(move |s| format!("{p}/{s}")))
                .collect();
            patterns.extend(longer);
            patterns.sort();
            patterns.dedup();
        }
        for _ in 0..4 {
            let longer: Vec<String> = paths
                .iter()
                .flat_map(|p| names.iter().map(move |s| format!("{p}/{s}")))
                .collect();
            paths.extend(longer);
            paths.sort();
            paths.dedup();
        }
        for pattern in &patterns {
            for path in &paths {
                assert_eq!(
                    path_glob_match(pattern, path),
                    path_glob_match_by_trying(pattern, path),
                    "{pattern:?} against {path:?}"
                );
            }
        }
    }

    #[test]
    fn a_compiled_glob_answers_every_path_as_a_fresh_one() {
        let paths = [
            "src/a/mod.rs",
            "lib/mod.rs",
            "src/mod.rs",
            "src",
            "src/a/b/c/mod.rs",
            "",
        ];
        for pattern in ["src/**/mod.rs", "**/*.rs", "src", "*/mod.rs", "./src//a"] {
            let glob = PathGlob::new(pattern);
            for _ in 0..2 {
                for path in paths {
                    assert_eq!(
                        glob.matches(path),
                        PathGlob::new(pattern).matches(path),
                        "{pattern} {path}"
                    );
                }
            }
        }
        assert_eq!(path_glob_segments("./src//a/**/"), 3);
    }

    #[test]
    fn path_globs() {
        // A plain path matches itself and everything under it.
        assert!(path_glob_match("src/price.rs", "src/price.rs"));
        assert!(path_glob_match("src", "src/a/b.rs"));
        assert!(path_glob_match("src/", "src/a/b.rs"));
        assert!(path_glob_match("./src", "src/a.rs"));
        assert!(!path_glob_match("src", "srcs/a.rs"));
        assert!(!path_glob_match("src/a/b.rs", "src/a"));
        // '*' stays inside one segment.
        assert!(path_glob_match("src/*.rs", "src/a.rs"));
        assert!(!path_glob_match("src/*.rs", "src/a/b.rs"));
        assert!(path_glob_match("*.rs", "main.rs"));
        assert!(!path_glob_match("*.rs", "src/main.rs"));
        assert!(path_glob_match("src/*/mod.rs", "src/git/mod.rs"));
        assert!(path_glob_match("src/a*b*c", "src/aXbYc"));
        assert!(!path_glob_match("src/a*b*c", "src/aXbY"));
        assert!(
            path_glob_match("src/*", "src/a/b.rs"),
            "a directory match covers its files"
        );
        // '**' crosses segments, including none.
        assert!(path_glob_match("**/*.rs", "main.rs"));
        assert!(path_glob_match("**/*.rs", "a/b/c/main.rs"));
        assert!(path_glob_match("src/**/mod.rs", "src/mod.rs"));
        assert!(path_glob_match("src/**/mod.rs", "src/a/b/mod.rs"));
        assert!(!path_glob_match("src/**/mod.rs", "lib/a/mod.rs"));
        assert!(path_glob_match("**", "anything/at/all"));
        // Case-sensitive, and nothing but '*' is special.
        assert!(!path_glob_match("SRC", "src/a.rs"));
        assert!(!path_glob_match("src/?.rs", "src/a.rs"));
        assert!(path_glob_match("src/[a].rs", "src/[a].rs"));
    }

    #[test]
    fn path_glob_prefixes() {
        assert_eq!(path_glob_prefix("src/net/*/mod.rs"), "src/net");
        assert_eq!(path_glob_prefix("**/*.rs"), "");
        assert_eq!(path_glob_prefix("src/price.rs"), "src/price.rs");
        assert_eq!(path_glob_prefix("/src//a/"), "src/a");
    }

    #[test]
    fn repo_globs() {
        assert!(repo_glob_match(
            "github.com/acme/payments",
            "github.com/acme/payments"
        ));
        assert!(repo_glob_match(
            "github.com/acme/*",
            "github.com/acme/payments"
        ));
        assert!(repo_glob_match(
            "github.com/*/pay*",
            "github.com/acme/payments"
        ));
        assert!(!repo_glob_match("github.com/*", "github.com/acme/payments"));
        assert!(!repo_glob_match("github.com/acme/*", "github.com/acme"));
        assert!(!repo_glob_match(
            "github.com/acme",
            "github.com/acme/payments"
        ));
        assert!(!repo_glob_match("*", "github.com/acme/payments"));
    }

    #[test]
    fn session_ids() {
        let a = random_session_id();
        let b = random_session_id();
        assert_eq!(a.len(), 12);
        assert!(is_lower_hex(&a));
        assert_ne!(a, b);
    }
}
