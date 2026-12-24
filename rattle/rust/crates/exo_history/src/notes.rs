//! Notes under `refs/notes/ai`: the authorship log of the Git AI standard, version 3.
//!
//! A note has an attestation section, a line holding only `---`, and a JSON object:
//!
//! ```text
//! src/price.rs
//!   s_c9883b05a2487d::t_9f8e7d6c5b4a32 1-10,15-20
//!   h_31dce776f88375 11-14
//! "docs/a file.md"
//!   abcd1234abcd1234 3
//! ---
//! { "schema_version": "authorship/3.0.0",
//!   "sessions": { "s_c9883b05a2487d": { "agent_id": { "tool": "cursor", "model": "..." } } },
//!   "humans":   { "h_31dce776f88375": { "author": "Dev <dev@example.test>" } },
//!   "prompts":  { "abcd1234abcd1234": { "agent_id": { "tool": "cursor", "model": "..." } } } }
//! ```
//!
//! A key starting with `s_` names a session (the part before `::`), one starting with
//! `h_` a known human, and any other key a record under `prompts` (the older form). Line
//! numbers are those of the file as of the annotated commit. Lines no entry covers are
//! untracked: nothing is recorded for them, and nothing is assumed.
//!
//! Ported from the reference's `src/history/notes.rs`, with `exo_json` in place of
//! `serde_json`. A note it cannot read gives one row that says a note exists and
//! nothing more. Pure: bytes in, rows out.

use std::collections::HashMap;

use exo_json::Value;

use crate::contrib::{AuthorKind, SIGNAL_GIT_AI_NOTE, Signal, parse_person};

/// The tier of a contributor read from a recognised note: 2, not 1 (the reference's
/// owner decision: no note written by a real tool has been parsed yet).
pub const NOTE_TIER: u8 = 2;

/// A note larger than this is not parsed; it is reported as unrecognised.
pub const NOTE_MAX_BYTES: u64 = 4 * 1024 * 1024;

/// Distinct line ranges read from one note. Past this many the rest of the note's
/// ranges are not read, and the lines they cover are untracked, which claims nothing.
pub const NOTE_MAX_RANGES: usize = 100_000;

/// A path line longer than this is not a path git would write for a source file; the
/// entries under it are skipped.
pub const NOTE_MAX_PATH_BYTES: usize = 4096;

/// A line range attributed to one contributor: an `attr` row before it has a commit.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct NoteRange {
    /// Index into [`ParsedNote::paths`], which is sorted, so this orders as the path.
    pub path: u32,
    pub start_line: u32,
    pub end_line: u32,
    /// Index into [`ParsedNote::contribs`].
    pub contrib: u32,
}

/// What one note says.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ParsedNote {
    /// Distinct contributors, sorted, so the same note always gives the same rows.
    pub contribs: Vec<Signal>,
    /// The paths that have a range, sorted, each once.
    pub paths: Vec<String>,
    /// Sorted by path and first line; at most one range starts at a given line of a file.
    pub ranges: Vec<NoteRange>,
}

impl ParsedNote {
    /// The path of a range.
    pub fn path_of(&self, range: &NoteRange) -> &str {
        match self.paths.get(range.path as usize) {
            Some(path) => path,
            None => "",
        }
    }
}

/// The one row of a note whose format is not recognised.
fn unrecognised() -> ParsedNote {
    ParsedNote {
        contribs: vec![Signal {
            kind: AuthorKind::Unknown,
            name: None,
            email: None,
            tool: None,
            model: None,
            signal: SIGNAL_GIT_AI_NOTE,
            tier: 3,
        }],
        paths: Vec::new(),
        ranges: Vec::new(),
    }
}

/// The row for a note that exists and was not read (it is over [`NOTE_MAX_BYTES`]).
pub fn unread_note() -> ParsedNote {
    unrecognised()
}

fn text_field(value: &Value, key: &str) -> Option<String> {
    let text = value.get(key)?.as_str()?.trim();
    if text.is_empty() {
        None
    } else {
        Some(String::from(text))
    }
}

fn ai_record(record: Option<&Value>) -> Signal {
    let agent = match record {
        Some(record) => record.get("agent_id"),
        None => None,
    };
    let (tool, model) = match agent {
        Some(agent) => (text_field(agent, "tool"), text_field(agent, "model")),
        None => (None, None),
    };
    Signal {
        kind: AuthorKind::Ai,
        name: None,
        email: None,
        tool,
        model,
        signal: SIGNAL_GIT_AI_NOTE,
        tier: NOTE_TIER,
    }
}

fn human_record(record: Option<&Value>) -> Signal {
    let author = match record {
        Some(record) => text_field(record, "author"),
        None => None,
    };
    let (name, email) = match author {
        Some(author) => match parse_person(&author) {
            Some(parts) => parts,
            None => (Some(author), None),
        },
        None => (None, None),
    };
    Signal {
        kind: AuthorKind::Human,
        name,
        email,
        tool: None,
        model: None,
        signal: SIGNAL_GIT_AI_NOTE,
        tier: NOTE_TIER,
    }
}

/// A `u32` as Rust's `str::parse` reads one: digits, with an optional `+` before them.
fn parse_u32(text: &str) -> Option<u32> {
    let bytes = text.as_bytes();
    let digits = match bytes.first() {
        Some(b'+') => bytes.get(1..)?,
        _ => bytes,
    };
    if digits.is_empty() {
        return None;
    }
    let mut value: u32 = 0;
    for b in digits {
        if !b.is_ascii_digit() {
            return None;
        }
        value = value.checked_mul(10)?.checked_add(u32::from(*b - b'0'))?;
    }
    Some(value)
}

fn parse_piece(piece: &str) -> Option<(u32, u32)> {
    let piece = piece.trim();
    let (first, last) = match piece.split_once('-') {
        Some((a, b)) => (parse_u32(a.trim())?, parse_u32(b.trim())?),
        None => {
            let n = parse_u32(piece)?;
            (n, n)
        }
    };
    if first >= 1 && first <= last {
        Some((first, last))
    } else {
        None
    }
}

/// `1-10,15-20,33`: single lines and inclusive ranges, 1-based. Pieces that are not
/// numbers, start at 0 or run backwards are skipped.
pub fn parse_ranges(text: &str) -> Vec<(u32, u32)> {
    let mut out = Vec::new();
    for piece in text.split(',') {
        if let Some(range) = parse_piece(piece) {
            out.push(range);
        }
    }
    out
}

fn record_in<'a>(metadata: &'a Value, map: &str, key: &str) -> Option<&'a Value> {
    metadata.get(map)?.get(key)
}

fn signal_for(metadata: &Value, key: &str) -> Signal {
    if key.starts_with("s_") {
        let session = match key.find("::") {
            Some(at) => key.get(..at).unwrap_or(key),
            None => key,
        };
        ai_record(record_in(metadata, "sessions", session))
    } else if key.starts_with("h_") {
        human_record(record_in(metadata, "humans", key))
    } else {
        ai_record(record_in(metadata, "prompts", key))
    }
}

/// Position of `signal` in `signals`, adding it when it is new.
fn signal_id(signals: &mut Vec<Signal>, ids: &mut HashMap<Signal, u32>, signal: Signal) -> u32 {
    if let Some(id) = ids.get(&signal) {
        return *id;
    }
    let id = signals.len() as u32;
    signals.push(signal.clone());
    ids.insert(signal, id);
    id
}

/// Reads one note. Never fails: what cannot be read is reported as unrecognised.
pub fn parse_note(bytes: &[u8]) -> ParsedNote {
    if bytes.len() as u64 > NOTE_MAX_BYTES {
        return unrecognised();
    }
    let text = String::from_utf8_lossy(bytes);
    let lines: Vec<&str> = text.lines().collect();
    let mut divider = lines.len();
    for i in 0..lines.len() {
        if lines[i] == "---" {
            divider = i;
            break;
        }
    }
    if divider == lines.len() {
        return unrecognised();
    }
    let metadata = match exo_json::parse(&lines[divider + 1..].join("\n")) {
        Ok(metadata) => metadata,
        Err(_) => return unrecognised(),
    };
    let recognised = match metadata.as_object() {
        Some(object) => match object.get("schema_version") {
            Some(version) => match version.as_str() {
                Some(version) => version.starts_with("authorship/"),
                None => false,
            },
            None => false,
        },
        None => false,
    };
    if !recognised {
        return unrecognised();
    }

    // Every record of the metadata is a contributor, whether or not a line names it:
    // a session whose lines were all rewritten before the commit still took part.
    let mut found: Vec<Signal> = Vec::new();
    for map in ["sessions", "humans", "prompts"] {
        let records = match metadata.get(map) {
            Some(Value::Object(records)) => records,
            _ => continue,
        };
        for (_, record) in records.entries() {
            // `sessions` and `humans` are looked up by prefix, so a key filed under
            // the wrong map is read as what its map says it is.
            if map == "humans" {
                found.push(human_record(Some(record)));
            } else {
                found.push(ai_record(Some(record)));
            }
        }
    }
    // Memory stays proportional to the distinct ranges kept, never to path length times
    // range pieces: each path and each contributor is stored once and referred to by
    // index, and ranges are deduplicated as they are read.
    let mut paths: Vec<&str> = Vec::new();
    let mut path_ids: HashMap<&str, u32> = HashMap::new();
    let mut signals: Vec<Signal> = Vec::new();
    let mut signal_ids: HashMap<Signal, u32> = HashMap::new();
    // `(path, first line)` to `(last line, signal)`. `attr` is keyed by commit, path and
    // first line; of two entries that start at the same line, the one sorting first by
    // last line and then by contributor is kept.
    let mut kept: HashMap<(u32, u32), (u32, u32)> = HashMap::new();
    let mut path: Option<u32> = None;
    for line in &lines[..divider] {
        if line.trim().is_empty() {
            continue;
        }
        if line.starts_with(' ') || line.starts_with('\t') {
            let path = match path {
                Some(path) => path,
                None => continue,
            };
            let mut words = line.split_whitespace();
            let (key, ranges) = match (words.next(), words.next()) {
                (Some(key), Some(ranges)) => (key, ranges),
                _ => continue,
            };
            let signal = signal_id(&mut signals, &mut signal_ids, signal_for(&metadata, key));
            for piece in ranges.split(',') {
                let (first, last) = match parse_piece(piece) {
                    Some(range) => range,
                    None => continue,
                };
                match kept.get(&(path, first)) {
                    Some(held) => {
                        let (held_last, held_signal) = *held;
                        let better = match last.cmp(&held_last) {
                            core::cmp::Ordering::Less => true,
                            core::cmp::Ordering::Greater => false,
                            core::cmp::Ordering::Equal => {
                                signals[signal as usize] < signals[held_signal as usize]
                            }
                        };
                        if better {
                            kept.insert((path, first), (last, signal));
                        }
                    }
                    None => {
                        if kept.len() < NOTE_MAX_RANGES {
                            kept.insert((path, first), (last, signal));
                        }
                    }
                }
            }
        } else {
            let name = line.trim();
            let name = match name.strip_prefix('"') {
                Some(inner) => match inner.strip_suffix('"') {
                    Some(inner) => inner,
                    None => name,
                },
                None => name,
            };
            if name.is_empty() || name.len() > NOTE_MAX_PATH_BYTES {
                path = None;
            } else {
                path = Some(match path_ids.get(name) {
                    Some(id) => *id,
                    None => {
                        let id = paths.len() as u32;
                        paths.push(name);
                        path_ids.insert(name, id);
                        id
                    }
                });
            }
        }
    }

    for signal in &signals {
        found.push(signal.clone());
    }
    found.sort();
    found.dedup();
    // Only the paths a kept range names are returned, in order.
    let mut used: Vec<bool> = vec![false; paths.len()];
    for key in kept.keys() {
        used[key.0 as usize] = true;
    }
    let mut sorted_paths: Vec<&str> = Vec::new();
    for i in 0..paths.len() {
        if used[i] {
            sorted_paths.push(paths[i]);
        }
    }
    sorted_paths.sort();
    let mut ranges: Vec<NoteRange> = Vec::with_capacity(kept.len());
    for ((path, first), (last, signal)) in kept {
        let path = match sorted_paths.binary_search(&paths[path as usize]) {
            Ok(at) => at as u32,
            Err(_) => continue,
        };
        let contrib = match found.binary_search(&signals[signal as usize]) {
            Ok(at) => at as u32,
            Err(_) => continue,
        };
        ranges.push(NoteRange {
            path,
            start_line: first,
            end_line: last,
            contrib,
        });
    }
    ranges.sort();
    let mut owned_paths = Vec::with_capacity(sorted_paths.len());
    for path in sorted_paths {
        owned_paths.push(String::from(path));
    }
    ParsedNote {
        contribs: found,
        paths: owned_paths,
        ranges,
    }
}

/// The commit a path of the notes tree annotates: its hex digits, with or without the
/// directory levels git fans notes out into.
pub fn annotated_commit(path: &str) -> Option<exo_git::Oid> {
    let mut hex = String::with_capacity(path.len());
    for c in path.chars() {
        if c != '/' {
            hex.push(c);
        }
    }
    // The reference's `Oid::from_hex` takes lowercase digits only.
    for b in hex.bytes() {
        if !(b.is_ascii_digit() || (b'a'..=b'f').contains(&b)) {
            return None;
        }
    }
    exo_git::Oid::from_hex(&hex)
}

#[cfg(test)]
mod tests {
    use super::*;

    const NOTE: &str = r#"src/price.rs
  s_c9883b05a2487d::t_9f8e7d6c5b4a32 1-10,15-20
  s_c9883b05a2487d::t_0000000000000a 30
  h_31dce776f88375 11-14
"docs/a file.md"
  abcd1234abcd1234 3,5-6
---
{
  "schema_version": "authorship/3.0.0",
  "git_ai_version": "1.2.3",
  "base_commit_sha": "0123456789abcdef0123456789abcdef01234567",
  "sessions": {
    "s_c9883b05a2487d": {
      "agent_id": { "tool": "cursor", "id": "6ef2299e", "model": "claude-sonnet-4-5" },
      "human_author": "dev@example.test"
    }
  },
  "humans": { "h_31dce776f88375": { "author": "Dev Fixture <dev@example.test>" } },
  "prompts": {
    "abcd1234abcd1234": {
      "agent_id": { "tool": "copilot", "id": "x", "model": "gpt-4" },
      "human_author": "Dev Fixture <dev@example.test>",
      "total_additions": 25, "total_deletions": 5, "accepted_lines": 20, "overriden_lines": 0
    }
  }
}
"#;

    #[test]
    fn a_standard_note_gives_contributors_and_line_ranges() {
        let note = parse_note(NOTE.as_bytes());
        let summary: Vec<String> = note
            .contribs
            .iter()
            .map(|s| {
                format!(
                    "{} name={:?} tool={:?} model={:?} tier={}",
                    s.kind.as_str(),
                    s.name,
                    s.tool,
                    s.model,
                    s.tier
                )
            })
            .collect();
        assert_eq!(
            summary,
            [
                "human name=Some(\"Dev Fixture\") tool=None model=None tier=2",
                "ai name=None tool=Some(\"copilot\") model=Some(\"gpt-4\") tier=2",
                "ai name=None tool=Some(\"cursor\") model=Some(\"claude-sonnet-4-5\") tier=2",
            ]
        );
        assert_eq!(note.contribs[0].email.as_deref(), Some("dev@example.test"));
        assert!(note.contribs.iter().all(|s| s.signal == "git-ai-note"));
        let ranges: Vec<(&str, u32, u32, u32)> = note
            .ranges
            .iter()
            .map(|r| (note.path_of(r), r.start_line, r.end_line, r.contrib))
            .collect();
        assert_eq!(
            ranges,
            [
                ("docs/a file.md", 3, 3, 1),
                ("docs/a file.md", 5, 6, 1),
                ("src/price.rs", 1, 10, 2),
                ("src/price.rs", 11, 14, 0),
                ("src/price.rs", 15, 20, 2),
                ("src/price.rs", 30, 30, 2),
            ]
        );
    }

    #[test]
    fn two_sessions_of_one_tool_and_model_are_one_contributor() {
        let note = parse_note(
            br#"a.rs
  s_aaaaaaaaaaaaaa::t_1 1-2
  s_bbbbbbbbbbbbbb::t_2 3-4
---
{"schema_version":"authorship/3.0.0","base_commit_sha":"","prompts":{},
 "sessions":{"s_aaaaaaaaaaaaaa":{"agent_id":{"tool":"claude","id":"1","model":"m"}},
             "s_bbbbbbbbbbbbbb":{"agent_id":{"tool":"claude","id":"2","model":"m"}}}}
"#,
        );
        assert_eq!(note.contribs.len(), 1);
        assert_eq!(note.ranges.len(), 2);
        assert!(note.ranges.iter().all(|r| r.contrib == 0));
    }

    #[test]
    fn a_session_with_no_lines_is_still_a_contributor() {
        let note = parse_note(
            br#"---
{"schema_version":"authorship/3.0.0","base_commit_sha":"","prompts":{},
 "sessions":{"s_aaaaaaaaaaaaaa":{"agent_id":{"tool":"codex","id":"1","model":"gpt-5"}}}}"#,
        );
        assert_eq!(note.contribs.len(), 1);
        assert_eq!(note.contribs[0].tool.as_deref(), Some("codex"));
        assert!(note.ranges.is_empty());
    }

    #[test]
    fn a_tracked_commit_with_no_record_gives_no_rows() {
        let note = parse_note(
            b"---\n{\"schema_version\":\"authorship/3.0.0\",\"base_commit_sha\":\"\",\"prompts\":{}}\n",
        );
        assert_eq!(note, ParsedNote::default());
    }

    #[test]
    fn a_key_the_metadata_does_not_hold_is_kept_by_its_prefix() {
        let note = parse_note(
            b"a.rs\n  s_missing::t_1 1\n  h_missing 2\n  feedfacefeedface 3\n---\n{\"schema_version\":\"authorship/3.0.0\"}\n",
        );
        let kinds: Vec<AuthorKind> = note.contribs.iter().map(|s| s.kind).collect();
        assert_eq!(kinds, [AuthorKind::Human, AuthorKind::Ai]);
        assert!(
            note.contribs
                .iter()
                .all(|s| s.tool.is_none() && s.name.is_none())
        );
        assert_eq!(note.ranges.len(), 3);
    }

    #[test]
    fn overlapping_and_malformed_ranges() {
        assert_eq!(parse_ranges("1-10,15-20,33"), [(1, 10), (15, 20), (33, 33)]);
        assert_eq!(parse_ranges("0,5-3,x,7-,-2, 9 ,4-4"), [(9, 9), (4, 4)]);
        assert_eq!(parse_ranges(""), []);
        assert_eq!(parse_ranges("99999999999999999999"), []);
        assert_eq!(
            parse_ranges("+3,+4-+5,++6,+"),
            [(3, 3), (4, 5)],
            "as Rust parses a u32"
        );
        // Two entries that start at the same line: the first in sorted order is kept.
        let note = parse_note(
            b"a.rs\n  h_x 5-9\n  k1 5-6\n---\n{\"schema_version\":\"authorship/3.0.0\"}\n",
        );
        assert_eq!(note.ranges.len(), 1);
        assert_eq!((note.ranges[0].start_line, note.ranges[0].end_line), (5, 6));
    }

    #[test]
    fn anything_else_is_one_unknown_row() {
        for bytes in [
            &b"model: example/model-1\n"[..],
            b"",
            b"---\n",
            b"---\nnot json\n",
            b"---\n[1, 2]\n",
            b"---\n{\"schema_version\": 3}\n",
            b"---\n{\"schema_version\": \"something/1\"}\n",
            b"a.rs\n  k 1\n{\"schema_version\":\"authorship/3.0.0\"}\n",
            b"\xff\xfe\x00binary",
        ] {
            let note = parse_note(bytes);
            assert_eq!(note, unrecognised(), "{:?}", String::from_utf8_lossy(bytes));
            assert_eq!(note.contribs[0].kind, AuthorKind::Unknown);
            assert_eq!(note.contribs[0].tier, 3);
            assert_eq!(note.contribs[0].signal, "git-ai-note");
        }
        let huge = vec![b'a'; NOTE_MAX_BYTES as usize + 1];
        assert_eq!(parse_note(&huge), unrecognised());
    }

    const META: &str = "---\n{\"schema_version\":\"authorship/3.0.0\",\"sessions\":{\"s_1\":{\"agent_id\":{\"tool\":\"x\"}}}}\n";

    /// GC-2: every range piece used to clone its path before dedup, so a note within
    /// the size cap (a path of kilobytes, then a million `1,` pieces) asked for
    /// terabytes.
    #[test]
    fn a_note_at_the_size_cap_costs_memory_in_proportion_to_its_ranges() {
        let path = "p".repeat(NOTE_MAX_PATH_BYTES);
        let mut note = format!("{path}\n  s_1 ");
        let pieces = (NOTE_MAX_BYTES as usize - path.len() - META.len() - 64) / 2;
        note.push_str(&"1,".repeat(pieces));
        note.push_str("1\n");
        note.push_str(META);
        assert!(note.len() as u64 <= NOTE_MAX_BYTES);
        let parsed = parse_note(note.as_bytes());
        assert_eq!(parsed.ranges.len(), 1);
        assert_eq!(parsed.path_of(&parsed.ranges[0]).len(), NOTE_MAX_PATH_BYTES);
    }

    #[test]
    fn ranges_share_their_path_and_are_capped() {
        let pieces: Vec<String> = (1..=NOTE_MAX_RANGES as u32 + 5_000)
            .map(|n| n.to_string())
            .collect();
        let note = format!(
            "a.rs\n  s_1 {}\n\"a.rs\"\n  s_1 1-3\n{META}",
            pieces.join(",")
        );
        let parsed = parse_note(note.as_bytes());
        assert_eq!(parsed.ranges.len(), NOTE_MAX_RANGES);
        assert_eq!(
            parsed.ranges.last().unwrap().start_line,
            NOTE_MAX_RANGES as u32
        );
        // The same path written twice is one path, and its ranges still dedup.
        assert_eq!(
            (parsed.ranges[0].start_line, parsed.ranges[0].end_line),
            (1, 1)
        );
        assert_eq!(parsed.paths, ["a.rs"]);
        assert!(parsed.ranges.iter().all(|r| r.path == 0));
        // A path over the cap: its entries are skipped, the contributor is kept.
        let long = "q".repeat(NOTE_MAX_PATH_BYTES + 1);
        let parsed = parse_note(format!("{long}\n  s_1 1\nb.rs\n  s_1 2\n{META}").as_bytes());
        assert_eq!(parsed.ranges.len(), 1);
        assert_eq!(parsed.path_of(&parsed.ranges[0]), "b.rs");
        assert_eq!(parsed.contribs.len(), 1);
    }

    #[test]
    fn odd_shapes_inside_a_recognised_note_do_not_panic() {
        let note = parse_note(
            b"  orphan 1-2\n\n\"\"\n  k 1\nb.rs\n  lonely\n  k\t7\n---\n\
              {\"schema_version\":\"authorship/3.0.0\",\"sessions\":[],\"humans\":{\"h_1\":7},\
               \"prompts\":{\"k\":{\"agent_id\":\"cursor\"}}}\n",
        );
        // The orphan entry and the entry under an empty path are dropped; `k 7` stays.
        assert_eq!(note.ranges.len(), 1);
        assert_eq!(note.path_of(&note.ranges[0]), "b.rs");
        assert_eq!(note.contribs.len(), 2);
    }

    #[test]
    fn notes_tree_paths_name_commits() {
        let hex = "0123456789abcdef0123456789abcdef01234567";
        let id = exo_git::Oid::from_hex(hex);
        assert!(id.is_some());
        assert_eq!(annotated_commit(hex), id);
        assert_eq!(
            annotated_commit(&format!("{}/{}", &hex[..2], &hex[2..])),
            id
        );
        assert_eq!(
            annotated_commit(&format!("{}/{}/{}", &hex[..2], &hex[2..4], &hex[4..])),
            id
        );
        assert_eq!(annotated_commit("README"), None);
        assert_eq!(annotated_commit(&hex.to_uppercase()), None);
        assert_eq!(annotated_commit(&hex[..39]), None);
    }
}
