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
//! The parser is this crate's own, written from the published format. A note it cannot
//! read gives one row that says a note exists and nothing more.

use std::collections::btree_map::Entry;
use std::collections::{BTreeMap, HashMap};
use std::sync::Arc;

use serde_json::Value;

use super::trailers::{SIGNAL_GIT_AI_NOTE, Signal, parse_person};
use crate::mcp::types::AuthorKind;

/// The tier of a contributor read from a recognised note: 2, not 1. The format was
/// read from a summary of the published standard, and no note written by a real tool
/// has been parsed, so the rows are a declared statement that this parser may misread
/// (owner decision, wave 3). Raise it to 1 once real notes have been checked.
pub(crate) const NOTE_TIER: u8 = 2;

/// A note larger than this is not parsed; it is reported as unrecognised.
pub(crate) const NOTE_MAX_BYTES: u64 = 4 * 1024 * 1024;

/// Distinct line ranges read from one note. A note within [`NOTE_MAX_BYTES`] can list
/// about a million; past this many the rest of the note's ranges are not read, and the
/// lines they cover are untracked, which claims nothing (GC-2).
pub(crate) const NOTE_MAX_RANGES: usize = 100_000;

/// A path line longer than this is not a path git would write for a source file; the
/// entries under it are skipped (GC-2).
pub(crate) const NOTE_MAX_PATH_BYTES: usize = 4096;

/// A line range attributed to one contributor: an `attr` row before it has a commit.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub(crate) struct NoteRange {
    /// Shared by every range of the same path: a note may hold a million ranges.
    pub path: Arc<str>,
    pub start_line: u32,
    pub end_line: u32,
    /// Index into [`ParsedNote::contribs`].
    pub contrib: usize,
}

/// What one note says.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub(crate) struct ParsedNote {
    /// Distinct contributors, sorted, so the same note always gives the same rows.
    pub contribs: Vec<Signal>,
    /// Sorted by path and first line; at most one range starts at a given line of a file.
    pub ranges: Vec<NoteRange>,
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
        ranges: Vec::new(),
    }
}

/// The row for a note that exists and was not read (it is over [`NOTE_MAX_BYTES`]).
pub(crate) fn unread_note() -> ParsedNote {
    unrecognised()
}

fn text_field(value: &Value, key: &str) -> Option<String> {
    value
        .get(key)?
        .as_str()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string)
}

fn ai_record(record: Option<&Value>) -> Signal {
    let agent = record.and_then(|r| r.get("agent_id"));
    Signal {
        kind: AuthorKind::Ai,
        name: None,
        email: None,
        tool: agent.and_then(|a| text_field(a, "tool")),
        model: agent.and_then(|a| text_field(a, "model")),
        signal: SIGNAL_GIT_AI_NOTE,
        tier: NOTE_TIER,
    }
}

fn human_record(record: Option<&Value>) -> Signal {
    let author = record.and_then(|r| text_field(r, "author"));
    let (name, email) = match author.as_deref() {
        Some(author) => parse_person(author).unwrap_or((Some(author.to_string()), None)),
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

/// `1-10,15-20,33`: single lines and inclusive ranges, 1-based. Pieces that are not
/// numbers, start at 0 or run backwards are skipped.
fn parse_ranges(text: &str) -> Vec<(u32, u32)> {
    text.split(',')
        .filter_map(|piece| {
            let piece = piece.trim();
            let (first, last) = match piece.split_once('-') {
                Some((a, b)) => (a.trim().parse::<u32>().ok()?, b.trim().parse::<u32>().ok()?),
                None => {
                    let n = piece.parse::<u32>().ok()?;
                    (n, n)
                }
            };
            (first >= 1 && first <= last).then_some((first, last))
        })
        .collect()
}

/// Reads one note. Never fails: what cannot be read is reported as unrecognised.
pub(crate) fn parse_note(bytes: &[u8]) -> ParsedNote {
    if bytes.len() as u64 > NOTE_MAX_BYTES {
        return unrecognised();
    }
    let text = String::from_utf8_lossy(bytes);
    let lines: Vec<&str> = text.lines().collect();
    let Some(divider) = lines.iter().position(|line| *line == "---") else {
        return unrecognised();
    };
    let Ok(metadata) = serde_json::from_str::<Value>(&lines[divider + 1..].join("\n")) else {
        return unrecognised();
    };
    let recognised = metadata.is_object()
        && metadata
            .get("schema_version")
            .and_then(Value::as_str)
            .is_some_and(|v| v.starts_with("authorship/"));
    if !recognised {
        return unrecognised();
    }
    let record = |map: &str, key: &str| metadata.get(map).and_then(|m| m.get(key));
    let signal_for = |key: &str| -> Signal {
        if key.starts_with("s_") {
            let session = key.split("::").next().unwrap_or(key);
            ai_record(record("sessions", session))
        } else if key.starts_with("h_") {
            human_record(record("humans", key))
        } else {
            ai_record(record("prompts", key))
        }
    };

    // Every record of the metadata is a contributor, whether or not a line names it:
    // a session whose lines were all rewritten before the commit still took part.
    let mut found: Vec<Signal> = Vec::new();
    for map in ["sessions", "humans", "prompts"] {
        if let Some(Value::Object(records)) = metadata.get(map) {
            for key in records.keys() {
                // `sessions` and `humans` are looked up by prefix, so a key filed under
                // the wrong map is read as what its map says it is.
                found.push(match map {
                    "humans" => human_record(records.get(key)),
                    _ => ai_record(records.get(key)),
                });
            }
        }
    }
    // Memory stays proportional to the distinct ranges kept, never to path length times
    // range pieces: each path and each contributor is stored once and referred to by
    // index, and ranges are deduplicated as they are read (GC-2).
    let mut paths: Vec<Arc<str>> = Vec::new();
    let mut path_ids: HashMap<Arc<str>, usize> = HashMap::new();
    let mut signals: Vec<Signal> = Vec::new();
    let mut signal_ids: HashMap<Signal, usize> = HashMap::new();
    // `(path, first line)` to `(last line, signal)`. `attr` is keyed by commit, path and
    // first line; of two entries that start at the same line, the one sorting first by
    // last line and then by contributor is kept.
    let mut kept: BTreeMap<(usize, u32), (u32, usize)> = BTreeMap::new();
    let mut path: Option<usize> = None;
    for line in &lines[..divider] {
        if line.trim().is_empty() {
            continue;
        }
        if line.starts_with([' ', '\t']) {
            let Some(path) = path else { continue };
            let mut words = line.split_whitespace();
            let (Some(key), Some(ranges)) = (words.next(), words.next()) else {
                continue;
            };
            let signal = signal_for(key);
            let signal = match signal_ids.get(&signal) {
                Some(id) => *id,
                None => {
                    signals.push(signal.clone());
                    signal_ids.insert(signal, signals.len() - 1);
                    signals.len() - 1
                }
            };
            for (first, last) in parse_ranges(ranges) {
                let full = kept.len() >= NOTE_MAX_RANGES;
                match kept.entry((path, first)) {
                    Entry::Occupied(mut held) => {
                        let (held_last, held_signal) = *held.get();
                        let better = last
                            .cmp(&held_last)
                            .then_with(|| signals[signal].cmp(&signals[held_signal]));
                        if better.is_lt() {
                            held.insert((last, signal));
                        }
                    }
                    Entry::Vacant(slot) if !full => {
                        slot.insert((last, signal));
                    }
                    Entry::Vacant(_) => {}
                }
            }
        } else {
            let name = line.trim();
            let name = name
                .strip_prefix('"')
                .and_then(|n| n.strip_suffix('"'))
                .unwrap_or(name);
            path = (!name.is_empty() && name.len() <= NOTE_MAX_PATH_BYTES).then(|| match path_ids
                .get(name)
            {
                Some(id) => *id,
                None => {
                    let shared: Arc<str> = Arc::from(name);
                    paths.push(shared.clone());
                    path_ids.insert(shared, paths.len() - 1);
                    paths.len() - 1
                }
            });
        }
    }

    found.extend(signals.iter().cloned());
    found.sort();
    found.dedup();
    let index: BTreeMap<&Signal, usize> = found.iter().enumerate().map(|(i, s)| (s, i)).collect();
    let mut ranges: Vec<NoteRange> = kept
        .into_iter()
        .map(|((path, first), (last, signal))| NoteRange {
            path: paths[path].clone(),
            start_line: first,
            end_line: last,
            contrib: index[&signals[signal]],
        })
        .collect();
    ranges.sort();
    ParsedNote {
        contribs: found,
        ranges,
    }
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
                    s.kind, s.name, s.tool, s.model, s.tier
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
        let ranges: Vec<(&str, u32, u32, usize)> = note
            .ranges
            .iter()
            .map(|r| (&*r.path, r.start_line, r.end_line, r.contrib))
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
    /// terabytes, and the indexer aborted on every start while the note stayed.
    #[test]
    fn a_note_at_the_size_cap_costs_memory_in_proportion_to_its_ranges() {
        let path = "p".repeat(NOTE_MAX_PATH_BYTES);
        let mut note = format!("{path}\n  s_1 ");
        let pieces = (NOTE_MAX_BYTES as usize - path.len() - META.len() - 64) / 2;
        note.push_str(&"1,".repeat(pieces));
        note.push_str("1\n");
        note.push_str(META);
        assert!(note.len() as u64 <= NOTE_MAX_BYTES);
        let started = std::time::Instant::now();
        let parsed = parse_note(note.as_bytes());
        assert_eq!(parsed.ranges.len(), 1);
        assert_eq!(parsed.ranges[0].path.len(), NOTE_MAX_PATH_BYTES);
        assert!(started.elapsed() < std::time::Duration::from_secs(20));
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
        let first = &parsed.ranges[0].path;
        assert!(parsed.ranges.iter().all(|r| Arc::ptr_eq(&r.path, first)));
        // A path over the cap: its entries are skipped, the contributor is kept.
        let long = "q".repeat(NOTE_MAX_PATH_BYTES + 1);
        let parsed = parse_note(format!("{long}\n  s_1 1\nb.rs\n  s_1 2\n{META}").as_bytes());
        assert_eq!(parsed.ranges.len(), 1);
        assert_eq!(&*parsed.ranges[0].path, "b.rs");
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
        assert_eq!(&*note.ranges[0].path, "b.rs");
        assert_eq!(note.contribs.len(), 2);
    }
}
