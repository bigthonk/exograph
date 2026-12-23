//! What a run says that no two runs say alike, replaced by names: the sandbox's path,
//! tokens and random ids, the time and today's date, and the hashes of text that holds
//! today's date. A hash gets a name only when it is the hash of what is on disk, so a
//! wrong one stays as it is and fails the comparison.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use exo_json::{Number, Value};

pub struct Normal {
    sandbox: PathBuf,
    /// What was seen, and its name; the longest first.
    known: Vec<(String, String)>,
    counts: BTreeMap<String, usize>,
    started: i64,
    /// Today's date; both dates of a scenario that ran over midnight.
    today: Vec<String>,
}

impl Normal {
    pub fn new(sandbox: &Path) -> Normal {
        let mut normal = Normal {
            sandbox: sandbox.to_path_buf(),
            known: Vec::new(),
            counts: BTreeMap::new(),
            started: now(),
            today: Vec::new(),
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
            let (id, secret) = (&token[4..16], &token[17..]);
            if !is_hex(id) || !is_hex(secret) || token.as_bytes()[16] != b'_' {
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
        let mut out = text.to_string();
        for (raw, name) in &self.known {
            out = out.replace(raw.as_str(), name);
        }
        out = self.times(&out);
        for day in &self.today {
            out = out.replace(&format!("writes/{}/", &day[..7]), "writes/{month}/");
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
                .and_then(|from| Some((from, time_at(&rest[from..])?)));
            let named = time
                .and_then(|(from, (unix, length))| Some((from, self.name_of_time(unix)?, length)));
            match named {
                Some((from, name, length)) => {
                    out.push_str(&rest[..from]);
                    out.push_str(&name);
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

    /// Every string of `value`, keys too, and the seconds a repository is behind.
    pub fn value(&self, value: &Value) -> Value {
        match value {
            Value::String(s) => Value::from(self.text(s)),
            Value::Array(items) => Value::Array(items.iter().map(|v| self.value(v)).collect()),
            Value::Object(map) => {
                let mut entries = Vec::new();
                for (key, item) in map.iter() {
                    let lag = matches!(&key[..], "lag_seconds" | "max_lag_seconds");
                    let item = match item.as_i64() {
                        Some(n) if lag && n > 0 => Value::from("{seconds}"),
                        Some(_) if key == "ms" => Value::from("{ms}"),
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

/// `retry-after` and "try again in N seconds" count down.
fn waits(text: &str) -> String {
    let Some((before, after)) = text.split_once("again in ") else {
        return text.to_string();
    };
    let rest = after.trim_start_matches(|c: char| c.is_ascii_digit());
    if rest.len() < after.len() && rest.starts_with(" second") {
        format!("{before}again in {{n}}{}", waits(rest))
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
    Some(days * 86_400 + n(11, 13)? * 3_600 + n(14, 16)? * 60 + n(17, 19)?)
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
