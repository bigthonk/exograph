//! What a run says that no two runs say alike, replaced by names: the sandbox's path,
//! tokens and random ids, the time and today's date, and the hashes of text that holds
//! today's date. A hash gets a name only when it is the hash of what is on disk, so a
//! wrong one stays as it is and fails the comparison.

use std::cell::RefCell;
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use exo_json::{Number, Value};

/// In place of the time a credential was made or revoked, when it was another before.
const ANOTHER_TIME: &str = "{another time than before}";

pub struct Normal {
    sandbox: PathBuf,
    /// What was seen, and its name; the longest first.
    known: Vec<(String, String)>,
    counts: BTreeMap<String, usize>,
    started: i64,
    /// Today's date; both dates of a scenario that ran over midnight.
    today: Vec<String>,
    /// When each credential was made and when revoked, as it was first seen: by its id and
    /// the name of the time.
    first: RefCell<BTreeMap<(String, &'static str), String>>,
    /// When the command began that makes or revokes the credential it shows.
    pub acting: Option<i64>,
}

impl Normal {
    pub fn new(sandbox: &Path) -> Normal {
        let mut normal = Normal {
            sandbox: sandbox.to_path_buf(),
            known: Vec::new(),
            counts: BTreeMap::new(),
            started: now(),
            today: Vec::new(),
            first: RefCell::new(BTreeMap::new()),
            acting: None,
        };
        normal.know(&sandbox.display().to_string(), "{S}".to_string());
        normal.look_at_the_clock();
        normal
    }

    /// Names `raw` in everything normalised from here on.
    pub fn know(&mut self, raw: &str, name: String) {
        if raw.is_empty() || self.known.iter().any(|(r, _)| r == raw) {
            return;
        }
        self.known.push((raw.to_string(), name));
        self.known
            .sort_by(|a, b| b.0.len().cmp(&a.0.len()).then(a.0.cmp(&b.0)));
    }

    /// Names `raw` `{<kind>1}`, `{<kind>2}` and so on, in the order seen.
    fn number(&mut self, raw: &str, kind: &str) {
        if self.known.iter().any(|(r, _)| r == raw) {
            return;
        }
        let n = self.counts.entry(kind.to_string()).or_insert(0);
        *n += 1;
        let name = format!("{{{kind}{n}}}");
        self.know(raw, name);
    }

    fn look_at_the_clock(&mut self) {
        let today = date_of(now());
        if !self.today.contains(&today) {
            self.today.push(today);
        }
    }

    /// Whether `YYYY-MM` is the month of this run, or one of its two.
    pub fn is_this_month(&self, month: &str) -> bool {
        self.today.iter().any(|day| day[..7] == *month)
    }

    fn holds_today(&self, text: &str) -> bool {
        self.today.iter().any(|d| text.contains(d.as_str()))
    }

    /// Learns the random ids in `text`, and those and the hashes in the vaults.
    pub fn learn(&mut self, text: &str) {
        self.look_at_the_clock();
        for (at, _) in text.match_indices("exg_") {
            let Some(token) = text.get(at..at + 4 + 12 + 1 + 64) else {
                continue;
            };
            let (Some(id), Some("_"), Some(secret)) =
                (token.get(4..16), token.get(16..17), token.get(17..))
            else {
                continue;
            };
            if !is_hex(id) || !is_hex(secret) {
                continue;
            }
            let hash = sha256(token.as_bytes());
            self.number(token, "token");
            self.number(id, "credential");
            self.number(
                &sha256(format!("exograph-credential-ref/1\n{hash}").as_bytes())[..16],
                "credential-ref",
            );
            self.number(&hash, "token-sha256-");
        }
        for (at, _) in text.match_indices('-') {
            let Some(id) = at.checked_sub(8).and_then(|from| text.get(from..from + 36)) else {
                continue;
            };
            if is_uuid(id) {
                self.number(id, "uuid");
            }
        }
        // The web UI's own token, its sessions, and the name of the file of live events.
        for (before, digits, kind) in [
            ("exgui_", 64, "ui-token"),
            ("\"session\":\"", 32, "ui-session"),
            ("\"session\":\"", 12, "session"),
            ("id: ", 16, "epoch"),
            ("\"newest\":\"", 16, "epoch"),
        ] {
            for (at, _) in text.match_indices(before) {
                let after = &text[at + before.len()..];
                let ends = after
                    .as_bytes()
                    .get(digits)
                    .is_none_or(|b| !b.is_ascii_hexdigit());
                if let Some(id) = after.get(..digits).filter(|id| ends && is_hex(id)) {
                    self.number(id, kind);
                }
            }
        }
        let mut files = Vec::new();
        files_under(&self.sandbox.join("work"), &mut files);
        for file in files {
            self.learn_vault_file(&file);
        }
    }

    fn learn_vault_file(&mut self, file: &Path) {
        let shown = file.display().to_string();
        let Some((_, rel)) = shown.split_once("/vaults/") else {
            return;
        };
        let Ok(bytes) = std::fs::read(file) else {
            return;
        };
        let text = String::from_utf8_lossy(&bytes);
        if !self.holds_today(&text) {
            return;
        }
        if let Some(session) = rel
            .strip_suffix(".jsonl")
            .and_then(|r| r.rsplit('/').next())
            && session.len() == 12
            && is_hex(session)
        {
            self.number(session, "session");
            return;
        }
        let hash = sha256(&bytes);
        if !self.known.iter().any(|(r, _)| *r == hash) {
            let version = self.counts.entry(rel.to_string()).or_insert(0);
            *version += 1;
            let name = if *version == 1 {
                format!("{{hash of {rel}}}")
            } else {
                format!("{{hash {version} of {rel}}}")
            };
            self.know(&hash, name);
        }
        for (n, line) in text.lines().enumerate() {
            if line.starts_with("- ") && self.holds_today(line) {
                self.know(&line_id(line), format!("{{line id of {rel}:{}}}", n + 1));
            }
        }
    }

    pub fn text(&self, text: &str) -> String {
        let mut out = self.lifetimes(text);
        for (raw, name) in &self.known {
            out = out.replace(raw.as_str(), name);
        }
        out = self.times(&out);
        for day in &self.today {
            // Only the log of a session of this run: the logs a root came with keep the
            // month they are under, which may be this one.
            out = out.replace(
                &format!("writes/{}/{{session", &day[..7]),
                "writes/{month}/{session",
            );
            out = out.replace(day.as_str(), "{today}");
        }
        durations(&waits(&out))
    }

    /// RFC 3339 times of this run: `{now}`, and `{now+N}` for N whole minutes later.
    fn times(&self, text: &str) -> String {
        let mut out = String::new();
        let mut rest = text;
        while let Some(at) = rest.find('T') {
            let time = at
                .checked_sub(10)
                .and_then(|from| Some((from, time_at(rest.get(from..)?)?)));
            let named = time
                .and_then(|(from, (unix, length))| Some((from, self.name_of_time(unix)?, length)));
            match named {
                Some((from, name, length)) => {
                    out.push_str(&rest[..from]);
                    out.push_str(&name);
                    // It keeps its form: `{now}ms` has milliseconds.
                    if length == 24 {
                        out.push_str("ms");
                    }
                    rest = &rest[from + length..];
                }
                None => {
                    out.push_str(&rest[..=at]);
                    rest = &rest[at + 1..];
                }
            }
        }
        out + rest
    }

    fn name_of_time(&self, unix: i64) -> Option<String> {
        let (from, to) = (self.started - 1, now() + 1);
        if unix < from {
            return None;
        }
        // The least number of whole minutes that, taken off, lands in this run.
        let minutes = if unix <= to { 0 } else { (unix - to + 59) / 60 };
        match minutes {
            0 => Some("{now}".to_string()),
            _ if unix - minutes * 60 >= from => Some(format!("{{now+{}}}", minutes * 60)),
            _ => None,
        }
    }

    /// Whether a credential now gives another time for `what` than when it was first seen.
    fn moved(&self, what: &'static str, id: Option<&str>, when: Option<&str>) -> bool {
        let (Some(id), Some(when)) = (id, when) else {
            return false;
        };
        let mut first = self.first.borrow_mut();
        let key = (id.to_string(), what);
        // What a command does now, it did not do before it began.
        if let (Some(began), false) = (self.acting, first.contains_key(&key))
            && unix_of(when).is_none_or(|t| t < began || t > now())
        {
            return true;
        }
        first.entry(key).or_insert_with(|| when.to_string()) != when
    }

    /// What [`Normal::value`] does with the times of a credential, in lines of JSON, as
    /// credentials are kept on disk.
    fn lifetimes(&self, text: &str) -> String {
        let field = |line: &str, key: &str| {
            let from = line.find(key)? + key.len();
            let to = from + line[from..].find('"')?;
            Some(from..to)
        };
        let mut out = String::new();
        for line in text.split_inclusive('\n') {
            let mut line = line.to_string();
            let read = |line: &str, key: &str| field(line, key).map(|at| line[at].to_string());
            let created = read(&line, "\"created\":\"");
            let id = read(&line, "\"id\":\"");
            if let Some(at) = field(&line, "\"expires\":\"")
                && let Some(name) = lifetime(created.as_deref(), line.get(at.clone()))
            {
                line.replace_range(at, &name);
            }
            for (what, key) in [("created", "\"created\":\""), ("revoked", "\"revoked\":\"")] {
                if let Some(at) = field(&line, key)
                    && self.moved(what, id.as_deref(), line.get(at.clone()))
                {
                    line.replace_range(at, ANOTHER_TIME);
                }
            }
            out.push_str(&line);
        }
        out
    }

    /// Every string of `value`, keys too, and how long calls took.
    pub fn value(&self, value: &Value) -> Value {
        match value {
            Value::String(s) => Value::from(self.text(s)),
            Value::Array(items) => Value::Array(items.iter().map(|v| self.value(v)).collect()),
            Value::Object(map) => {
                let mut entries = Vec::new();
                let expires = lifetime(value["created"].as_str(), value["expires"].as_str());
                for (key, item) in map.iter() {
                    let item = match item.as_i64() {
                        Some(_) if key == "ms" => Value::from("{ms}"),
                        _ if key == "expires" && expires.is_some() => {
                            Value::from(expires.as_deref())
                        }
                        _ if ["created", "revoked"].iter().any(|what| {
                            key == *what && self.moved(what, value["id"].as_str(), item.as_str())
                        }) =>
                        {
                            Value::from(ANOTHER_TIME)
                        }
                        _ => self.value(item),
                    };
                    entries.push((self.text(key), item));
                }
                Value::Object(exo_json::Map::from_entries(entries))
            }
            other => other.clone(),
        }
    }
}

/// `{created+N}`: when a credential expires, by when it was made. Exact, where `{now+N}`
/// allows for the seconds a run takes.
fn lifetime(created: Option<&str>, expires: Option<&str>) -> Option<String> {
    let whole = |text: &str| {
        // To the second, as credentials are written; no other form is taken for it.
        time_at(text)
            .filter(|(_, length)| *length == text.len() && *length == 20)
            .map(|(unix, _)| unix)
    };
    let seconds = whole(expires?)? - whole(created?)?;
    Some(format!("{{created{seconds:+}}}"))
}

/// Seconds that count down, by the whole half minutes they are within.
pub fn countdown(seconds: u64) -> String {
    format!("{{up to {}}}", seconds.div_ceil(30) * 30)
}

/// "try again in N seconds" counts down.
fn waits(text: &str) -> String {
    let Some((before, after)) = text.split_once("again in ") else {
        return text.to_string();
    };
    let rest = after.trim_start_matches(|c: char| c.is_ascii_digit());
    if rest.len() < after.len() && rest.starts_with(" second") {
        let n = after[..after.len() - rest.len()].parse().unwrap_or(0);
        format!("{before}again in {}{}", countdown(n), waits(rest))
    } else {
        format!("{before}again in {}", waits(after))
    }
}

/// How long a call took, in JSON that is inside other text.
fn durations(text: &str) -> String {
    let mut parts = text.split("\"ms\":");
    let mut out = parts.next().unwrap_or("").to_string();
    for part in parts {
        out.push_str("\"ms\":{ms}");
        out.push_str(part.trim_start_matches(|c: char| c.is_ascii_digit()));
    }
    out
}

pub fn now() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

pub fn sha256(bytes: &[u8]) -> String {
    exo_hash::sha256(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// The id of an observation line (docs/CONTRACT.md, section 4.4).
pub fn line_id(line: &str) -> String {
    sha256(
        line.trim_start()
            .trim_start_matches("- ")
            .trim_end()
            .as_bytes(),
    )[..12]
        .to_string()
}

/// Every file under `dir`, in the order of their paths, without the derived index, the
/// mirrors and what is inside a `.git`.
pub fn files_under(dir: &Path, out: &mut Vec<PathBuf>) {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return;
    };
    let mut paths: Vec<PathBuf> = entries.filter_map(|e| Some(e.ok()?.path())).collect();
    paths.sort();
    for path in paths {
        let skipped = path
            .file_name()
            .is_some_and(|n| n == "index" || n == "mirrors" || n == ".git");
        if path.is_dir() && !skipped {
            files_under(&path, out);
        } else if path.is_file() {
            out.push(path);
        }
    }
}

fn is_hex(text: &str) -> bool {
    text.bytes()
        .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn is_uuid(text: &str) -> bool {
    text.bytes().enumerate().all(|(i, b)| match i {
        8 | 13 | 18 | 23 => b == b'-',
        // A random one: version 4, of the usual variant.
        14 => b == b'4',
        19 => matches!(b, b'8' | b'9' | b'a' | b'b'),
        _ => b.is_ascii_digit() || (b'a'..=b'f').contains(&b),
    })
}

/// The time `text` starts with, to the second or the millisecond, and its length.
fn time_at(text: &str) -> Option<(i64, usize)> {
    if let Some(unix) = text.get(..20).and_then(unix_of) {
        return Some((unix, 20));
    }
    let (seconds, rest) = (text.get(..19)?, text.get(19..24)?.as_bytes());
    let millis = rest[0] == b'.' && rest[1..4].iter().all(u8::is_ascii_digit) && rest[4] == b'Z';
    if millis {
        Some((unix_of(&format!("{seconds}Z"))?, 24))
    } else {
        None
    }
}

/// The Unix time of `YYYY-MM-DDTHH:MM:SSZ`.
fn unix_of(text: &str) -> Option<i64> {
    let bytes = text.as_bytes();
    let shape = |i: usize, b: u8| match i {
        4 | 7 => b == b'-',
        10 => b == b'T',
        13 | 16 => b == b':',
        19 => b == b'Z',
        _ => b.is_ascii_digit(),
    };
    if bytes.len() != 20 || !bytes.iter().enumerate().all(|(i, b)| shape(i, *b)) {
        return None;
    }
    let n = |from: usize, to: usize| text[from..to].parse::<i64>().ok();
    // Days from 1970-01-01, with years that start in March.
    let (year, month, day) = (n(0, 4)?, n(5, 7)?, n(8, 10)?);
    let y = if month <= 2 { year - 1 } else { year };
    let doy = (153 * ((month + 9) % 12) + 2) / 5 + day - 1;
    let days = y * 365 + y / 4 - y / 100 + y / 400 + doy - 719_468;
    let (hour, minute, second) = (n(11, 13)?, n(14, 16)?, n(17, 19)?);
    // A day no month has comes back as another one.
    let real = date_of(days * 86_400) == text[..10] && hour < 24 && minute < 60 && second < 60;
    real.then_some(days * 86_400 + hour * 3_600 + minute * 60 + second)
}

/// The UTC date of a Unix time.
fn date_of(unix: i64) -> String {
    let days = unix.div_euclid(86_400) + 719_468;
    let era = days.div_euclid(146_097);
    let doe = days.rem_euclid(146_097);
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let (day, month) = (
        doy - (153 * mp + 2) / 5 + 1,
        if mp < 10 { mp + 3 } else { mp - 9 },
    );
    format!(
        "{:04}-{month:02}-{day:02}",
        yoe + era * 400 + i64::from(month <= 2)
    )
}

/// A whole number out of a fixture.
pub fn count(value: Option<&Value>, default: i64) -> i64 {
    value
        .and_then(Value::as_number)
        .as_ref()
        .and_then(Number::as_i64)
        .unwrap_or(default)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn normal() -> Normal {
        Normal::new(Path::new("/nowhere/at/all"))
    }

    #[test]
    fn text_with_wide_letters_near_a_time_is_left_alone() {
        for text in [
            "\u{e9}123456789T",
            "T",
            "\u{e9}T\u{e9}",
            "exg_\u{e9}",
            "2026\u{2013}12\u{2013}23T",
        ] {
            assert_eq!(normal().text(text), text);
            normal().learn(text);
        }
    }

    #[test]
    fn only_a_log_of_this_run_loses_its_month() {
        let mut normal = normal();
        let month = date_of(now())[..7].to_string();
        normal.number("0123456789ab", "session");
        assert_eq!(
            normal.text(&format!("writes/{month}/0123456789ab.jsonl")),
            "writes/{month}/{session1}.jsonl"
        );
        let old = format!("writes/{month}/d4d4d4d4d4d4.jsonl");
        assert_eq!(normal.text(&old), old);
    }

    #[test]
    fn what_only_looks_like_a_token_is_none() {
        let text = format!("exg_{}\u{e9}{}", "a".repeat(11), "b".repeat(64));
        normal().learn(&text);
        assert_eq!(normal().text(&text), text);
    }

    #[test]
    fn a_time_no_clock_shows_is_none() {
        assert_eq!(unix_of("1970-01-02T00:00:01Z"), Some(86_401));
        assert_eq!(unix_of("2024-02-29T23:59:59Z"), Some(1_709_251_199));
        for text in [
            "2026-12-23T24:00:00Z",
            "2026-02-29T00:00:00Z",
            "2026-13-01T00:00:00Z",
            "2026-12-23T12:60:00Z",
            "2026-12-23T12:00:60Z",
            "2026-00-10T00:00:00Z",
        ] {
            assert_eq!(unix_of(text), None, "{text}");
        }
        assert_eq!(
            lifetime(
                Some("2026-12-23T12:00:00Z"),
                Some("2026-12-24T00:00:00.999Z")
            ),
            None
        );
    }

    #[test]
    fn a_lifetime_is_exact() {
        let line = "{\"created\":\"2026-11-29T08:10:00Z\",\"expires\":\"2026-11-29T20:09:59Z\"}";
        assert!(normal().text(line).contains("\"{created+43199}\""));
        let value = exo_json::parse(line).expect("JSON");
        assert!(exo_json::to_string(&normal().value(&value)).contains("\"{created+43199}\""));
    }

    #[test]
    fn a_credential_keeps_its_times() {
        let normal = normal();
        let seen = |when: &str| {
            let text = format!("{{\"id\":\"a\",\"revoked\":\"{when}\"}}");
            exo_json::to_string(&normal.value(&exo_json::parse(&text).expect("JSON")))
        };
        let first = seen("2026-11-29T08:10:00Z");
        assert_eq!(seen("2026-11-29T08:10:00Z"), first);
        assert!(seen("2026-11-29T08:10:01Z").contains("another time"));
        let kept = |when: &str| normal.text(&format!("{{\"id\":\"a\",\"revoked\":\"{when}\"}}\n"));
        assert!(!kept("2026-11-29T08:10:00Z").contains("another time"));
        assert!(kept("2026-11-29T08:10:01Z").contains("another time"));
        let made = |when: &str| normal.text(&format!("{{\"id\":\"b\",\"created\":\"{when}\"}}"));
        assert!(!made("2026-11-29T08:10:00Z").contains("another time"));
        assert!(made("2026-11-29T08:10:01Z").contains("another time"));
    }

    #[test]
    fn a_command_does_not_act_before_it_began() {
        let mut normal = normal();
        normal.acting = Some(1_000_000_000);
        let seen = |id: &str, when: &str| {
            let text = format!("{{\"id\":\"{id}\",\"revoked\":\"{when}\"}}");
            normal.text(&text).contains("another time")
        };
        assert!(seen("a", "2001-09-09T01:46:39Z"));
        assert!(!seen("b", "2001-09-09T01:46:40Z"));
        // Seen before, it stays as it was.
        normal.acting = Some(now());
        let text = "{\"id\":\"b\",\"revoked\":\"2001-09-09T01:46:40Z\"}";
        assert!(!normal.text(text).contains("another time"));
    }

    #[test]
    fn a_countdown_keeps_its_length() {
        let said = |n: u32| normal().text(&format!("try again in {n} seconds"));
        assert_eq!(said(59), "try again in {up to 60} seconds");
        assert_eq!(said(60), said(41));
        assert_eq!(said(86_400), "try again in {up to 86400} seconds");
        assert_eq!(said(2), "try again in {up to 30} seconds");
        assert_eq!(said(0), "try again in {up to 0} seconds");
    }
}
