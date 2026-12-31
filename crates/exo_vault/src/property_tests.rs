//! The properties this crate is written to have proved, sampled: what is rendered reads
//! back, a line id depends on the body of the line only, a parsed anchor stays inside
//! its repository's namespace, and no input makes the reader panic.

use exo_hash::{is_lower_hex, line_body, line_id};

use crate::anchor;
use crate::date::NoteDate;
use crate::model::{Fragment, Layer, Provenance};
use crate::parse::{RenderObservation, parse_line, render_observation, render_relation};
use crate::parse_note;
use crate::testkit::Lcg;
use crate::text::{count_lines, split_lines};

const REPOS: [&str; 2] = ["github.com/acme/payments", "example.test/acme/my repo"];
const COMMIT: &str = "4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";

fn date(s: &str) -> NoteDate {
    NoteDate::parse(s).unwrap()
}

fn pick<'a>(rng: &mut Lcg, from: &[&'a str]) -> &'a str {
    from[rng.below(from.len())]
}

/// Every line `render_observation` writes from valid parts reads back as those parts.
/// The parts are what `note_append` lets through: a text with no token of its own.
#[test]
fn a_rendered_observation_reads_back() {
    let categories = [
        "fact",
        "decision",
        "open question",
        "tech-debt",
        "supersedes",
        "é",
    ];
    let texts = [
        "Plain text",
        "Text with a (bracket) and a # sign",
        "ünïcödé text 日本語",
        "Ends with a date 2026-01-01",
        "x",
    ];
    let dates = [
        "2026",
        "2026-06",
        "2026-06-10",
        "2024-02-29",
        "0001-01-01",
        "9999-12-31",
    ];
    let agents = ["claude-code", "alex", "7of9", "gptX-4", "a"];
    let ids = ["015ee0e9", "00000000", "ffffffff"];
    let titles = ["Pricing review 2026-11-28", "sources/b.md", "Book", "日本"];
    let ats = ["m1", "m12", "p.41", "2026-11-28", "2026-11", "2026"];
    let places = ["standup 2026-11-02", "chat", "é"];
    let mut rng = Lcg(0xfeed);
    for round in 0..4_000 {
        let effective = match rng.below(3) {
            0 => None,
            1 => Some((date(pick(&mut rng, &dates)), None)),
            _ => Some((
                date(pick(&mut rng, &dates)),
                Some(date(pick(&mut rng, &dates))),
            )),
        };
        let mut sources: Vec<(&str, Option<&str>)> = Vec::new();
        for _ in 0..rng.below(4) {
            let at = if rng.below(3) == 0 {
                None
            } else {
                Some(pick(&mut rng, &ats))
            };
            sources.push((pick(&mut rng, &titles), at));
        }
        let unsourced = if rng.below(3) == 0 {
            Some(pick(&mut rng, &places))
        } else {
            None
        };
        let o = RenderObservation {
            category: pick(&mut rng, &categories),
            effective,
            text: pick(&mut rng, &texts),
            provenance: Provenance::ALL[rng.below(3)],
            agent: pick(&mut rng, &agents),
            author_id: pick(&mut rng, &ids),
            today: date(pick(&mut rng, &dates)),
            sources,
            unsourced,
            date: date(pick(&mut rng, &dates)),
        };
        let line = render_observation(&o);
        let parsed = parse_line(round, &line, &REPOS);
        let read = parsed.observation.unwrap_or_else(|| panic!("{line}"));
        assert_eq!(read.line, round);
        assert_eq!(read.category, o.category, "{line}");
        assert_eq!(read.effective, o.effective, "{line}");
        assert_eq!(read.provenance, Some(o.provenance), "{line}");
        let stamp = read.stamp.unwrap_or_else(|| panic!("{line}"));
        assert_eq!(
            (stamp.name.as_str(), stamp.author_id.as_deref(), stamp.date),
            (o.agent, Some(o.author_id), o.today),
            "{line}"
        );
        assert_eq!(read.unsourced.as_deref(), o.unsourced, "{line}");
        assert_eq!(read.obs_date, Some(o.date), "{line}");
        assert_eq!(
            read.has_evidence,
            !o.sources.is_empty() || o.unsourced.is_some()
        );
        let cited: Vec<(&str, Option<&str>)> = parsed
            .pointers
            .iter()
            .map(|p| (p.target.as_str(), p.at.as_deref()))
            .collect();
        assert_eq!(cited, o.sources, "{line}");
        assert!(parsed.pointers.iter().all(|p| p.type_ == "src"), "{line}");
        // And the line is one line of a note, at the same place.
        let note = parse_note("n.md", format!("# T\n\n{line}\n").as_bytes(), &REPOS);
        assert_eq!(note.observations.len(), 1);
        assert_eq!(note.observations[0].line, 3);
        assert_eq!(note.observations[0].line_id, read.line_id);
    }
}

#[test]
fn a_rendered_relation_reads_back() {
    for type_ in ["depends_on", "part_of", "a", "relatesTo2"] {
        for target in ["Claims Intake", "projects/pricing.md", "日本", "A (b) c"] {
            let line = render_relation(type_, target);
            let parsed = parse_line(4, &line, &[]);
            assert!(parsed.observation.is_none());
            assert_eq!(parsed.pointers.len(), 1, "{line}");
            assert_eq!(parsed.pointers[0].type_, type_);
            assert_eq!(parsed.pointers[0].target, target);
            assert_eq!((parsed.pointers[0].line, parsed.pointers[0].ord), (4, 0));
        }
    }
}

/// The id of an observation is `line_id` of its line, which is the hash of its body:
/// indentation, the list marker, trailing space, the line's number and the repository
/// ids do not enter it.
#[test]
fn a_line_id_is_a_function_of_the_body() {
    let bodies = [
        "[fact] One #stated (2026-01-01)",
        "[fact] code://github.com/acme/payments/a.rs@4f2a9c0d #inferred",
        "[é] ünï [[日本#^7eb7bae91f7a]]",
    ];
    for body in bodies {
        let plain = format!("- {body}");
        let expected = line_id(body);
        assert_eq!(expected.len(), 12);
        assert!(is_lower_hex(&expected));
        for (number, line) in [
            plain.clone(),
            format!("    - {body}"),
            format!("\t- {body}  \t"),
            format!("\u{3000}- {body}\u{a0}"),
        ]
        .iter()
        .enumerate()
        {
            assert_eq!(line_body(line), body, "{line:?}");
            for repos in [&REPOS[..], &[]] {
                let o = parse_line(number as u32 + 1, line, repos)
                    .observation
                    .unwrap();
                assert_eq!(o.line_id, expected, "{line:?}");
            }
        }
        assert_ne!(line_id(&format!("- {body}.")), expected);
    }
}

/// An anchor that parses names a repository and a path with no empty segment, and
/// reading the anchors of a line never reaches past the line.
#[test]
fn parsed_anchors_stay_inside_their_repository() {
    let pieces = [
        "code://",
        "github.com/acme/payments",
        "example.test/acme/my%20repo",
        "a",
        "b",
        "/",
        "//",
        "..",
        ".",
        "%2F",
        "%2f",
        "%2E%2E",
        "%00",
        "%",
        "#",
        "L1",
        "-L2",
        "@",
        "4f2a9c0d",
        "é",
        " ",
        "x",
    ];
    let mut rng = Lcg(0xa11c);
    let mut parsed = 0;
    for _ in 0..30_000 {
        let mut text = String::from("code://");
        for _ in 0..rng.below(12) {
            text.push_str(pick(&mut rng, &pieces));
        }
        text.push('@');
        text.push_str(&COMMIT[..7 + rng.below(34)]);
        text.push_str(pick(&mut rng, &["", ")", " x", "/y", "#z"]));
        let anchor = match anchor::parse(&text, &REPOS) {
            Some(anchor) => anchor,
            None => continue,
        };
        parsed += 1;
        assert!(text.starts_with(&anchor.raw), "{text:?}");
        assert!(!anchor.repo.is_empty(), "{text:?}");
        for part in [&anchor.repo, &anchor.path] {
            assert!(!part.starts_with('/') && !part.ends_with('/'), "{text:?}");
            assert!(!part.contains("//"), "{text:?}");
        }
        if anchor.repo_known {
            assert!(REPOS.contains(&anchor.repo.as_str()), "{text:?}");
        } else {
            assert!(anchor.repo.split('/').count() <= 3, "{text:?}");
        }
        match &anchor.fragment {
            Some(Fragment::Lines(first, last)) => assert!(*first >= 1 && first <= last),
            Some(Fragment::Symbol(name)) => assert!(!name.is_empty()),
            None => {}
        }
        assert!(
            anchor.fragment.is_none() || !anchor.path.is_empty(),
            "{text:?}"
        );
        // Written again it is canonical, and reads back as the same place.
        let canonical = anchor::format_anchor(&anchor);
        let again = anchor::parse(&canonical, &REPOS).unwrap_or_else(|| panic!("{canonical}"));
        assert_eq!(again.raw, canonical, "{text:?}");
        assert_eq!(again.path, anchor.path, "{text:?}");
        assert_eq!(again.fragment, anchor.fragment, "{text:?}");
        assert_eq!(again.commit, anchor.commit, "{text:?}");
        if anchor.repo_known {
            assert_eq!(again.repo, anchor.repo, "{text:?}");
        }
    }
    assert!(parsed > 1_000, "{parsed}");
}

/// What holds of every parsed note, whatever its bytes.
fn check_note(path: &str, bytes: &[u8]) {
    let note = parse_note(path, bytes, &REPOS);
    assert_eq!(note.lines as u64, count_lines(bytes));
    assert_eq!(note.checksum, exo_hash::sha256(bytes));
    assert_eq!(note.layer, Layer::of_path(path));
    let text = String::from_utf8_lossy(bytes);
    let lines = split_lines(&text);
    let mut last = 0;
    for o in &note.observations {
        assert!(o.line > last && o.line <= note.lines, "lines go up");
        last = o.line;
        let line = lines[o.line as usize - 1];
        assert_eq!(o.line_id, line_id(line));
        assert!(line.trim_start().starts_with("- ["));
        assert!(!o.category.trim().is_empty());
        if let Some(stamp) = &o.stamp {
            assert!(!stamp.name.is_empty());
            if let Some(id) = &stamp.author_id {
                assert!(id.len() == 8 && is_lower_hex(id));
            }
        }
        if let Some(place) = &o.unsourced {
            assert!(!place.trim().is_empty() && !place.contains(')'));
            assert!(o.has_evidence);
        }
    }
    let mut before = (0, 0);
    for (i, p) in note.pointers.iter().enumerate() {
        assert!(p.line >= 1 && p.line <= note.lines);
        assert!(i == 0 || (p.line, p.ord) > before, "pointers are in order");
        before = (p.line, p.ord);
        assert!(!p.target.is_empty() && p.target == p.target.trim());
        assert!(!p.target.contains("[[") && !p.target.contains("]]"));
        if let Some(id) = &p.to_line_id {
            assert!(id.len() == 12 && is_lower_hex(id));
        }
        assert!(p.at.is_none() || p.type_ == "src");
        assert!(lines[p.line as usize - 1].contains(&p.target));
    }
    for (line, _, anchor) in &note.anchors {
        assert!(lines[*line as usize - 1].contains(&anchor.raw));
        assert!((7..=64).contains(&anchor.commit.len()));
    }
    if note.layer == Layer::Source {
        assert!(note.observations.is_empty() && note.pointers.is_empty());
        assert!(note.anchors.is_empty());
    }
}

#[test]
fn hostile_notes_never_panic() {
    let cases: Vec<Vec<u8>> = vec![
        vec![],
        vec![0],
        vec![0xff; 100],
        vec![b'\n'; 70_000],
        vec![b'\r'; 1_000],
        b"\xef\xbb\xbf---\ntitle: \xff\n---\n- [a] x\n".to_vec(),
        b"---\n---\n---\n---\n".to_vec(),
        b"---".to_vec(),
        b"---\n".to_vec(),
        b"- [".to_vec(),
        b"- []".to_vec(),
        b"- [a]".to_vec(),
        b"- [a] ".to_vec(),
        b"- [a] \xf0\x9f\x98".to_vec(),
        b"- [a] x [[\xe6\x97]] src:[[\xff]] @m1".to_vec(),
        b"- [a] src:[[S]] @".to_vec(),
        b"- [a] src:[[S]] @m".to_vec(),
        b"- [a] src:[[S]] p.".to_vec(),
        b"src:[[S]]".to_vec(),
        b"[[S]] @m1 src:".to_vec(),
        b"- [a] (by:".to_vec(),
        b"- [a] @effective[2026,".to_vec(),
        b"- [a] (unsourced - owner fiat, ".to_vec(),
        b"- [a] (".to_vec(),
        b"- [a] ()".to_vec(),
        b"- [a] #".to_vec(),
        b"- [a] code://a/b/c/d#L4294967296@4f2a9c0d".to_vec(),
        b"- [a] code://%@4f2a9c0d code://%4@4f2a9c0d code://%41@4f2a9c0d".to_vec(),
        "- [a] \u{2028}x\u{2029} \u{85} \u{0} (2026)\u{a0}"
            .as_bytes()
            .to_vec(),
        "\u{3000}\u{3000}\u{3000}\u{3000}- [a] wide indent (2026)"
            .as_bytes()
            .to_vec(),
        "#".repeat(100_000).into_bytes(),
        "- [a] ".repeat(20_000).into_bytes(),
        "]".repeat(50_000).into_bytes(),
        format!("- [a] {}", "(by:a@".repeat(10_000)).into_bytes(),
        format!("- [a] {}", "(unsourced - owner fiat, ".repeat(5_000)).into_bytes(),
        format!("- [a] {}", "src:[[S]] @2026-01-01".repeat(5_000)).into_bytes(),
        format!("- [a] {}", "[[a|".repeat(10_000)).into_bytes(),
        format!("- [a] {}", "#stated ".repeat(10_000)).into_bytes(),
        format!("- [a] {})", "(".repeat(50_000)).into_bytes(),
        format!("{}\n- [a] x", "~~~\n".repeat(999)).into_bytes(),
        format!("- x [[{}]]", "a".repeat(100_000)).into_bytes(),
        format!("- [{}] x", "c".repeat(100_000)).into_bytes(),
    ];
    for bytes in &cases {
        for path in ["a/b.md", "sources/a.md", "", "/", "x"] {
            check_note(path, bytes);
        }
    }
}

#[test]
fn random_bytes_never_panic() {
    let alphabet: &[u8] =
        b"-[] ()#@:|\n\r\tabcxL0129%/._`~'\"\\,>srcode\xc3\xa9\xe6\x97\xa5\xff\xf0\x80";
    let words: [&[u8]; 16] = [
        b"- [fact] ",
        b"code://",
        b"[[",
        b"]]",
        b"src:",
        b" @m4",
        b"(by:claude@015ee0e9 2026-11-30)",
        b"@effective:",
        b"@effective[2026,",
        b"(unsourced - owner fiat, ",
        b"#stated",
        b"(2026-11-28)",
        b"@4f2a9c0d1e5b7a8c",
        b"---\n",
        b"```\n",
        b"title: ",
    ];
    let mut rng = Lcg(0xb17e5);
    for _ in 0..6_000 {
        let mut bytes = Vec::new();
        for _ in 0..rng.below(60) {
            if rng.below(3) == 0 {
                bytes.extend_from_slice(words[rng.below(words.len())]);
            } else {
                bytes.push(alphabet[rng.below(alphabet.len())]);
            }
        }
        check_note("r/n.md", &bytes);
    }
}
