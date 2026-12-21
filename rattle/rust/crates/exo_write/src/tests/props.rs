//! The properties of `core`, checked over generated notes and generated sequences of
//! writes. Each is a plain function of `crate::core`; these tests are the statements a
//! proof would start from, run on many inputs.

use exo_hash::{line_id, note_checksum};
use exo_vault::Provenance;

use crate::authors::session_author;
use crate::core::{
    Plan, Stamp, appends_at_end, entry_matches_plan, is_old_with_runs_inserted, is_prefix,
    line_ids_kept, lines_read_back, log_line, observation_lines, plan, plan_only_inserts,
};
use crate::logline::{LoggedReadSet, parse_entry, render_log_line};
use crate::resolver::MemTitles;
use crate::testkit::*;
use crate::types::{AppendRequest, Author, NewObservation, NewSource, ReadSet};
use crate::validate::check_request;
use crate::writelog::{ReadBudget, read_log};

const REPO: &[&str] = &["github.com/acme/payments"];

/// A small generator, the same in every run.
struct Gen(u64);

impl Gen {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }

    fn below(&mut self, n: usize) -> usize {
        (self.next() % n as u64) as usize
    }

    fn pick<'a>(&mut self, of: &[&'a str]) -> &'a str {
        of[self.below(of.len())]
    }

    fn words(&mut self) -> String {
        let n = 1 + self.below(6);
        let mut out = String::new();
        for i in 0..n {
            if i > 0 {
                out.push(' ');
            }
            out.push_str(self.pick(&[
                "price",
                "lookups",
                "go",
                "through",
                "the",
                "client",
                "日本語",
                "naïve",
                "[[Link]]",
                "`code`",
                "#tag",
                "a-b",
                "(note)",
                "100%",
                "x_y",
                "\"quoted\"",
                "back\\slash",
                "*bold*",
            ]));
        }
        out
    }

    /// A note as a person might have left it: sections in any order and number, odd
    /// spacing, fences, either line end, and maybe no line end at the end.
    fn note(&mut self) -> Vec<u8> {
        let end = if self.below(5) == 0 { "\r\n" } else { "\n" };
        let mut out = String::new();
        if self.below(3) == 0 {
            out.push_str(&format!("---{end}title: T{end}tags: [a, b]{end}---{end}"));
        }
        let parts = self.below(12);
        for _ in 0..parts {
            let piece = match self.below(16) {
                0 => "## Observations".to_string(),
                1 => "## Relations".to_string(),
                2 => "# Title".to_string(),
                3 => "### Deeper".to_string(),
                4 => "## Later".to_string(),
                5 | 6 => String::new(),
                7 => format!("- [fact] {} #stated (by:alex 2026-01-02)", self.words()),
                8 => format!(
                    "- [{}] {}",
                    self.pick(&["decision", "risk", "a", "x"]),
                    self.words()
                ),
                9 => format!(
                    "- depends_on [[{}]]",
                    self.pick(&["Pricing", "Claims", "A|b"])
                ),
                10 => format!("```{end}## Observations{end}- [fact] fenced{end}```"),
                11 => format!("   - [fact] indented {}  ", self.words()),
                12 => "## Observations ##".to_string(),
                13 => "- [ ] a checkbox".to_string(),
                14 => format!("> quoted {}", self.words()),
                _ => self.words(),
            };
            out.push_str(&piece);
            out.push_str(end);
        }
        let mut bytes = out.into_bytes();
        match self.below(8) {
            // No line end at the end of the file.
            0 => {
                while bytes.last() == Some(&b'\n') || bytes.last() == Some(&b'\r') {
                    bytes.pop();
                }
            }
            // A last line cut short.
            1 => bytes.extend_from_slice(b"- [fact] half a li"),
            // Bytes that are not UTF-8, in the prose.
            2 => {
                let mut with = b"caf\xe9 \xff\xfe\n".to_vec();
                with.extend_from_slice(&bytes);
                bytes = with;
            }
            _ => {}
        }
        bytes
    }

    fn request(&mut self, exists: bool, bytes: Option<&[u8]>) -> AppendRequest {
        let mut observations = Vec::new();
        let mut relations = Vec::new();
        let n = self.below(4);
        for _ in 0..n {
            let sourced = self.below(2) == 0;
            observations.push(NewObservation {
                category: self
                    .pick(&["fact", "decision", "risk", "supersedes", "open_question"])
                    .to_string(),
                text: self.words(),
                provenance: Provenance::ALL[self.below(3)],
                sources: if sourced {
                    vec![NewSource {
                        title: "S".into(),
                        at: Some(format!("m{}", self.below(90))),
                    }]
                } else {
                    Vec::new()
                },
                unsourced: if sourced {
                    None
                } else {
                    Some("standup".into())
                },
                date: if self.below(3) == 0 {
                    Some("2026-11".into())
                } else {
                    None
                },
                effective_from: if self.below(4) == 0 {
                    Some("2026-06-10".into())
                } else {
                    None
                },
                effective_to: None,
            });
        }
        let m = if n == 0 {
            1 + self.below(3)
        } else {
            self.below(3)
        };
        for _ in 0..m {
            relations.push(relation(
                self.pick(&["depends_on", "part_of", "about"]),
                self.pick(&["Pricing", "Claims Intake", "notes/x.md", "日本語"]),
            ));
        }
        AppendRequest {
            note: "notes/n.md".into(),
            title: if exists {
                None
            } else {
                Some(format!("Note {}", self.words()))
            },
            expected_checksum: bytes.map(note_checksum),
            observations,
            relations,
            ..AppendRequest::default()
        }
    }
}

fn author() -> Author {
    let config = config();
    let who = caller(&config, "claude-code");
    session_author(&config, who.as_ref(), None, Some("claude-code 2.1.332")).unwrap()
}

fn titles() -> MemTitles {
    MemTitles::new(&[("sources/s.md", "S"), ("notes/other.md", "Other")])
}

/// Every property of one plan. `old` is the note the plan was made against.
fn check(p: &Plan, old: Option<&[u8]>, order: u64) {
    // P1: only insertions, at most two runs.
    assert!(plan_only_inserts(p));
    match old {
        Some(old) => {
            assert!(!p.created);
            assert_eq!(p.base, old);
            assert!(is_old_with_runs_inserted(old, &p.content, &p.insertions));
            // P3: every observation the note held keeps its line id and its order.
            assert!(
                line_ids_kept("notes/n.md", old, &p.content, &observation_lines(p), REPO),
                "{:?}\n->\n{:?}",
                String::from_utf8_lossy(old),
                String::from_utf8_lossy(&p.content)
            );
            assert_eq!(p.before.as_deref(), Some(note_checksum(old).as_str()));
        }
        None => {
            assert!(p.created && p.before.is_none());
            assert!(p.base.starts_with(b"---\ntitle: "));
        }
    }
    // P2: the base is a prefix of the content when no run went in before its end.
    if appends_at_end(p) {
        assert!(is_prefix(&p.base, &p.content));
    }
    // The converse does not hold: a run that starts with a blank line, put before the
    // blank line that ends the note (`## Observations\n\n`), leaves the old note a
    // prefix although its offset is before the end.
    // P4: every line is in the content where the plan says, and reads back.
    assert!(lines_read_back("notes/n.md", p, REPO));
    assert_eq!(p.lines.len(), p.written.len());
    for (i, w) in p.written.iter().enumerate() {
        assert_eq!(w.line_id, line_id(&p.lines[i]));
        assert!(!p.lines[i].contains('\n') && !p.lines[i].contains('\r'));
    }
    // A note that ended without a line end still does, unless a run went in there.
    if p.base.ends_with(b"\n") || p.created {
        assert!(p.content.ends_with(b"\n"));
    }
    assert_eq!(p.after, note_checksum(&p.content));
    // P5: the log entry of the plan, written and read back, says what is true of it.
    let set = ReadSet::default();
    let id = format!("{SESSION}.{order}");
    let stamp = Stamp {
        write_id: &id,
        order,
        time: "2026-11-30T22:14:05Z",
        session: SESSION,
        credential: None,
        vault: "person/alex",
    };
    let text = render_log_line(&log_line(
        p,
        &stamp,
        "notes/n.md",
        "5d4553b9",
        LoggedReadSet::all(&set),
    ));
    assert!(!text.contains('\n'));
    let entry = parse_entry(&text).unwrap();
    assert!(entry_matches_plan(&entry, p));
    assert_eq!((entry.order, entry.n), (Some(order), order));
}

#[test]
fn every_plan_against_a_generated_note_only_inserts_and_reads_back() {
    let author = author();
    let mut generator = Gen(0x9E3779B97F4A7C15);
    let (mut accepted, mut refused, mut at_end) = (0u32, 0u32, 0u32);
    for _ in 0..3000 {
        let old = generator.note();
        let request = generator.request(true, Some(&old));
        let checked = check_request(&request).unwrap();
        match plan(
            &request,
            &checked,
            Some(&old),
            &author,
            date("2026-11-30"),
            REPO,
            &mut titles(),
        ) {
            Ok(p) => {
                check(&p, Some(&old), 1);
                accepted += 1;
                if appends_at_end(&p) {
                    at_end += 1;
                }
            }
            // A note the new lines would not be read in (an open fence at its end, a
            // frontmatter never closed) is refused whole.
            Err(error) => {
                assert_eq!(error.code(), "invalid_argument", "{error}");
                refused += 1;
            }
        }
    }
    assert!(accepted > 2000, "{accepted} accepted, {refused} refused");
    assert!(
        at_end > 100 && at_end < accepted,
        "both cases of P2 are met: {at_end} of {accepted}"
    );
}

#[test]
fn a_sequence_of_writes_keeps_everything_every_earlier_write_put_there() {
    let author = author();
    let mut generator = Gen(0xD1B54A32D192ED03);
    for _ in 0..200 {
        let first = generator.request(false, None);
        let checked = check_request(&first).unwrap();
        let mut current = plan(
            &first,
            &checked,
            None,
            &author,
            date("2026-11-30"),
            REPO,
            &mut titles(),
        )
        .unwrap();
        check(&current, None, 1);
        let mut ids: Vec<String> = current
            .written
            .iter()
            .take(current.observations)
            .map(|w| w.line_id.clone())
            .collect();
        let mut all_lines: Vec<String> = current.lines.clone();
        for step in 2..8u64 {
            let old = current.content.clone();
            let request = generator.request(true, Some(&old));
            let checked = check_request(&request).unwrap();
            let next = plan(
                &request,
                &checked,
                Some(&old),
                &author,
                date("2026-12-01"),
                REPO,
                &mut titles(),
            )
            .unwrap();
            check(&next, Some(&old), step);
            // A note the server made has its two sections last or alone: once both
            // exist, relations go at the very end and observations in the middle.
            for w in next.written.iter().take(next.observations) {
                ids.push(w.line_id.clone());
            }
            all_lines.extend(next.lines.iter().cloned());
            current = next;
        }
        // Every line any write of the sequence wrote is still there, once per time it
        // was written, byte for byte.
        let text = String::from_utf8(current.content.clone()).unwrap();
        let (parsed, _) = exo_vault::parse::parse_text("notes/n.md", &text, &current.content, REPO);
        let mut found: Vec<String> = parsed
            .observations
            .iter()
            .map(|o| o.line_id.clone())
            .collect();
        found.sort();
        ids.sort();
        assert_eq!(found, ids);
        for line in &all_lines {
            let wanted = all_lines.iter().filter(|l| *l == line).count();
            assert_eq!(text.lines().filter(|l| l == line).count(), wanted, "{line}");
        }
        // A stale checksum is refused whatever else the call holds.
        let mut stale = generator.request(true, Some(b"something else"));
        stale.expected_checksum = Some(note_checksum(b"something else"));
        let checked = check_request(&stale).unwrap();
        let error = plan(
            &stale,
            &checked,
            Some(&current.content),
            &author,
            date("2026-12-01"),
            REPO,
            &mut titles(),
        )
        .unwrap_err();
        assert_eq!(error.code(), "stale_checksum");
    }
}

#[test]
fn on_disk_the_log_and_the_notes_agree_after_every_write() {
    let kit = Kit::new();
    kit.write("person/alex", "sources/s.md", "---\ntitle: S\n---\n# S\n");
    let who = caller(&kit.config, "claude-code");
    let mut generator = Gen(0x2545F4914F6CDD1D);
    let notes = ["notes/n.md", "notes/m.md", "deep/dir/o.md"];
    let mut seq = 0u32;
    let mut refused = 0u32;
    for step in 0..120 {
        let note = notes[generator.below(notes.len())];
        let path = kit.vault_dir("person/alex").join(note);
        let old = std::fs::read(&path).ok();
        // Now and then a person edits the note between two writes, or the call is
        // stale or hostile.
        if old.is_some() && generator.below(10) == 0 {
            let mut edited = old.clone().unwrap();
            edited.extend_from_slice(b"\nA line a person added\n");
            std::fs::write(&path, &edited).unwrap();
        }
        let old = std::fs::read(&path).ok();
        let mut request = generator.request(old.is_some(), old.as_deref());
        request.note = note.to_string();
        if let Some(title) = &mut request.title {
            title.push_str(&format!(" {step}"));
        }
        let bad = generator.below(6) == 0;
        if bad {
            match generator.below(3) {
                0 => request.expected_checksum = Some(note_checksum(b"stale")),
                1 => request.relations.push(relation("Bad Type", "X")),
                _ => request.note = "../escape.md".into(),
            }
        }
        seq += 1;
        let before_files = kit.files();
        let before_log = kit.log_lines("person/alex").len();
        match kit.append(&writer(who.as_ref(), seq), &request) {
            Ok(result) => {
                assert!(
                    !bad || (old.is_none() && request.note == note),
                    "{request:?}"
                );
                let new = std::fs::read(&path).unwrap();
                assert_eq!(result.checksum, note_checksum(&new));
                // The last log entry is this write, and its digests are those of the
                // bytes on disk before and after.
                let log = read_log(&kit.vault("person/alex"), &mut ReadBudget::default()).unwrap();
                assert_eq!(log.damaged, 0);
                assert_eq!(log.entries.len(), before_log + 1);
                let entry = &log.entries[log.entries.len() - 1];
                assert_eq!(entry.id, result.write_id);
                assert_eq!(entry.order, Some(log.entries.len() as u64));
                assert_eq!(entry.before, old.as_deref().map(note_checksum));
                assert_eq!(entry.after.as_deref(), Some(result.checksum.as_str()));
                assert_eq!(entry.note, note);
                assert_eq!(entry.author, result.author.id);
                // Each logged line is in the note at the line the answer names.
                let text = String::from_utf8_lossy(&new).into_owned();
                let lines: Vec<&str> = text.lines().collect();
                assert_eq!(entry.lines.len(), result.written.len());
                for (i, w) in result.written.iter().enumerate() {
                    assert_eq!(lines[w.line as usize - 1], entry.lines[i]);
                    assert_eq!(w.line_id, line_id(&entry.lines[i]));
                }
                // And the note is the old one with lines added: taking the written
                // lines out again leaves every old line, in order.
                if let Some(old) = &old {
                    let old_text = String::from_utf8_lossy(old).into_owned();
                    let mut left = lines.iter();
                    for wanted in old_text.lines() {
                        assert!(left.any(|l| *l == wanted), "{wanted:?} is gone from {note}");
                    }
                    assert!(new.len() > old.len());
                }
                // No other note changed.
                let after_files = kit.files();
                for (name, bytes) in &before_files {
                    if !name.ends_with(note) && !name.contains("/.exograph/") {
                        assert_eq!(after_files.get(name), Some(bytes), "{name}");
                    }
                }
            }
            Err(error) => {
                refused += 1;
                assert_eq!(kit.files(), before_files, "{error}");
            }
        }
    }
    assert!(refused > 5 && refused < 60, "{refused}");
    // The chain of the log: each entry's `before` is the `after` of the entry before
    // it for the same note, unless a person edited the note in between.
    let log = read_log(&kit.vault("person/alex"), &mut ReadBudget::default()).unwrap();
    let mut orders = Vec::new();
    for e in &log.entries {
        orders.push(e.order.unwrap());
    }
    let expected: Vec<u64> = (1..=log.entries.len() as u64).collect();
    assert_eq!(orders, expected);
    for note in notes {
        let path = kit.vault_dir("person/alex").join(note);
        if let Ok(bytes) = std::fs::read(&path) {
            let mut last = None;
            for e in &log.entries {
                if e.note == note {
                    last = e.after.clone();
                }
            }
            assert_eq!(last, Some(note_checksum(&bytes)), "{note}");
        }
    }
}
