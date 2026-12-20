//! The cost of a line of many links or anchors (audit P1, U-3 of the reference), and the
//! check that the linear reading of a line reads exactly what the plain one does.

use std::time::{Duration, Instant};

use crate::anchor::{self, LineAnchors};
use crate::model::{Observation, Pointer};
use crate::parse::{ParsedLine, observation_head, parse_line, provenance_in, relation_head};
use crate::scan;
use crate::testkit::Lcg;
use crate::text::char_before;

const REPOS: [&str; 3] = [
    "github.com/acme/payments",
    "github.com/acme/payments/tools",
    "example.test/acme/my repo",
];
const COMMIT: &str = "4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";

/// `parse_line` the plain way, as the reference's own oracle has it: it compares each
/// new link or anchor with every span before it on the line, and parses each `code://`
/// from scratch with [`anchor::parse`]. Written with iterators and slices, since a
/// test may panic.
fn parse_line_before(line_no: u32, line: &str, repo_ids: &[&str]) -> ParsedLine {
    let mut out = ParsedLine::default();
    let has_link = line.contains("[[");
    let has_anchor = line.contains("code://");
    let head = observation_head(line);
    if !has_link && !has_anchor && head.is_none() {
        return out;
    }
    let mut spans: Vec<(usize, usize)> = Vec::new();
    if has_anchor {
        for (pos, _) in line.match_indices("code://") {
            if spans.iter().any(|(s, e)| pos >= *s && pos < *e) {
                continue;
            }
            if char_before(line, pos).is_some_and(|c| c.is_alphanumeric()) {
                continue;
            }
            if let Some(anchor) = anchor::parse(&line[pos..], repo_ids) {
                spans.push((pos, pos + anchor.raw.len()));
                out.anchors.push(anchor);
            }
        }
    }
    let relation = if head.is_none() {
        relation_head(line)
    } else {
        None
    };
    let review = head.and_then(|(category, _)| {
        crate::parse::REVIEW_CATEGORIES
            .iter()
            .find(|(c, _)| *c == category)
            .map(|(_, t)| *t)
    });
    let mut has_source = false;
    let mut from = 0;
    while let Some((whole_start, whole_end)) = scan::next_wiki(line.as_bytes(), from) {
        from = whole_end;
        if spans
            .iter()
            .any(|(s, e)| whole_start < *e && whole_end > *s)
        {
            continue;
        }
        let inner = &line[whole_start + 2..whole_end - 2];
        let target = inner.split('|').next().unwrap_or(inner).trim();
        let (target, to_line_id) = match target.rsplit_once("#^") {
            Some((t, id))
                if id.len() == 12
                    && id
                        .bytes()
                        .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)) =>
            {
                (t.trim(), Some(id.to_string()))
            }
            _ => (target, None),
        };
        if target.is_empty() {
            continue;
        }
        let before = &line[..whole_start];
        let is_source = before.strip_suffix("src:").is_some_and(|b| {
            !b.chars()
                .next_back()
                .is_some_and(|c| c.is_alphanumeric() || c == '_')
        });
        let mut end = whole_end;
        let mut start = whole_start;
        let (type_, at) = if is_source {
            start -= 4;
            has_source = true;
            let at = scan::citation_at(line, end).map(|(s, e)| {
                end = e;
                line[s..e].to_string()
            });
            ("src".to_string(), at)
        } else if let Some(rel) = relation.filter(|_| out.pointers.is_empty()) {
            (rel.to_string(), None)
        } else if let (Some(review), Some(_)) = (review, &to_line_id) {
            (review.to_string(), None)
        } else {
            ("mentions".to_string(), None)
        };
        spans.push((start, end));
        out.pointers.push(Pointer {
            line: line_no,
            ord: out.pointers.len() as u32,
            type_,
            target: target.to_string(),
            to_line_id,
            at,
        });
    }
    let Some((category, text_start)) = head else {
        return out;
    };
    let mut masked = line.as_bytes().to_vec();
    for (s, e) in &spans {
        for b in &mut masked[*s..*e] {
            *b = b' ';
        }
    }
    let masked = String::from_utf8(masked[text_start.min(masked.len())..].to_vec())
        .expect("spans start and end between characters");
    let unsourced = scan::last_unsourced(&masked);
    out.observation = Some(Observation {
        line: line_no,
        line_id: exo_hash::line_id(line),
        category: category.to_string(),
        provenance: provenance_in(&masked),
        stamp: scan::last_stamp(&masked),
        obs_date: scan::closing_date(masked.trim_end()),
        effective: scan::last_effective(&masked),
        has_evidence: has_source || !out.anchors.is_empty() || unsourced.is_some(),
        unsourced,
    });
    out
}

/// Checks that the line reads the same both ways, and that the anchor reader answers
/// what `anchor::parse` answers at every `code://` of it, not only at those
/// `parse_line` asks about.
fn check(line: &str, repos: &[&str]) {
    assert_eq!(
        parse_line(7, line, repos),
        parse_line_before(7, line, repos),
        "{line:?}"
    );
    let mut reader = LineAnchors::new(line, repos);
    for (pos, _) in line.match_indices(anchor::SCHEME) {
        assert_eq!(
            reader.at(pos),
            anchor::parse(&line[pos..], repos),
            "at {pos} of {line:?}"
        );
    }
}

/// Pieces that lines are made of: every token kind, and the characters the readers
/// split on, decode or stop at.
const PIECES: &[&str] = &[
    "code://",
    "code://github.com/acme/payments/src/a.rs",
    "code://github.com/acme/payments",
    "code://example.test/acme/my%20repo/x",
    "code://a/b",
    "code://a",
    "xcode://",
    "a",
    "b/",
    "/",
    "//",
    "#",
    "#L1",
    "#L0",
    "#L3-L2",
    "#L10-L42",
    "L",
    "1",
    "-L",
    "-L9",
    "%FF",
    "%C3%A9",
    "%C3",
    "%A9",
    "%4C1",
    "%23",
    "%2",
    "%",
    "@",
    "@1234567",
    "@abcdef0",
    "@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c",
    "@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c4f2a9c0d1e5b7a8c9d0e1f2a3",
    "@12345g",
    " ",
    "  ",
    "\t",
    "\u{3000}",
    "é",
    "日本",
    "[[",
    "]]",
    "[",
    "]",
    "[[t]]",
    "[[Pricing review]]",
    "[[t|shown]]",
    "[[N#^0123456789ab]]",
    "[[N#^0123456789aB]]",
    "[[]]",
    "[[ ]]",
    "src:",
    "src:[[S]]",
    "nosrc:[[S]]",
    " @m1",
    " @m",
    " p.2",
    " @2026-01-01",
    " @2026-13-01",
    "#stated",
    "#inferred",
    "(by:claude 2026-10-01)",
    "(by:claude-code@015ee0e9 2026-11-30)",
    "(unsourced - owner fiat, chat)",
    "@effective:2026-06",
    "@effective[2026-06-10,2026-07-27)",
    "(2026-11-28)",
    "(",
    ")",
    ".",
    "|",
    "x",
];
const HEADS: &[&str] = &[
    "",
    "- [fact] ",
    "- [decision] ",
    "- [endorsed] ",
    "- [supersedes] ",
    "- [contradiction] ",
    "- depends_on [[Claims Intake]] ",
    "- relates ",
    "  - [x] ",
    "# ",
];

#[test]
fn generated_lines_read_the_same_as_before() {
    let mut rng = Lcg(0x5eed);
    let repo_sets: [&[&str]; 3] = [&REPOS, &["example.test/acme/payments"], &[]];
    for i in 0..20_000 {
        let mut line = HEADS[rng.below(HEADS.len())].to_string();
        for _ in 0..rng.below(40) {
            line.push_str(PIECES[rng.below(PIECES.len())]);
        }
        check(&line, repo_sets[i % repo_sets.len()]);
    }
}

#[test]
fn lines_of_many_tokens_read_the_same_as_before() {
    let anchor = format!("code://github.com/acme/payments/src/a.rs#L1@{COMMIT}");
    let units = [
        "[[t]] ".to_string(),
        "[[t]]".to_string(),
        "src:[[S]] @m1 ".to_string(),
        "[[N#^0123456789ab]] ".to_string(),
        "code://".to_string(),
        "code://a/b#".to_string(),
        "code://a#".to_string(),
        "code://a/b#%FF".to_string(),
        format!("{anchor} "),
        format!("{anchor}[[t]]"),
        format!("[[{anchor}]] "),
    ];
    let tails = [
        "",
        "@1234567",
        "%FF@1234567",
        "#L1-L0@1234567",
        " (2026-01-01)",
    ];
    for head in ["", "- [fact] ", "- [endorsed] ", "- depends_on "] {
        for unit in &units {
            for tail in tails {
                check(&format!("{head}{}{tail}", unit.repeat(300)), &REPOS);
            }
        }
    }
}

/// Lines at the edges of the span rules: an anchor that ends where a link starts and
/// another inside that link, links inside anchors and anchors inside links, a
/// `code://` right after a commit, citations whose span reaches past the link.
#[test]
fn edge_lines_read_the_same_as_before() {
    let c = COMMIT;
    let lines = [
        "- [fact] code://a/b@1234567[[ code://c/d@7654321]] (2026-01-01)".to_string(),
        "- [fact] code://a/b@1234567[[t]] code://c/d@7654321[[u]]".to_string(),
        "- [fact] code://a/b@1234567[[ x]] [[ code://c/d@7654321]]".to_string(),
        "- [fact] [[code://a/b@1234567]] [[ code://a/b@1234567]]".to_string(),
        "- [fact] [[t code://a/b@1234567 u]]code://c/d@7654321".to_string(),
        "- [fact] code://a/b#[[t]]@1234567 [[t]]".to_string(),
        "- [fact] code://a/b@1234567code://c/d@7654321".to_string(),
        "- [fact] code://a/b@1234567 code://c/d@7654321 code://e/f@abcdef0".to_string(),
        "- [fact] src:[[S]] @m1code://a/b@1234567 src:[[T]] p.2".to_string(),
        "- [fact] src:code://a/b@1234567[[S]] @m1".to_string(),
        format!("- [fact] code://github.com/acme/payments/x#L1-L2@{c}[[t]]#L1@{c}"),
        format!("- [fact] code://a/b#code://a/b#%C3%A9@{c} code://a/b#%C3#%A9@{c}"),
        format!("- [fact] code://a/b#x#%FF#y@{c} code://a/b#%FF#L5@{c}"),
        format!("- [fact] code://a#L1@{c} code://a/b#@{c} code://a/b#L0@{c}"),
        format!("- [fact] code://x//y/z@{c} code://x/y/z/@{c} code://%2F/y@{c}"),
    ];
    for line in &lines {
        for repos in [&REPOS[..], &["a/b"], &[]] {
            check(line, repos);
        }
    }
}

/// The fastest of three readings of `line`.
fn fastest(line: &str) -> Duration {
    (0..3)
        .map(|_| {
            let started = Instant::now();
            std::hint::black_box(parse_line(1, std::hint::black_box(line), &REPOS));
            started.elapsed()
        })
        .min()
        .expect("three readings")
}

/// A line of n links or anchors costs about n: sixteen times as many cost far less
/// than the 256 times that comparing each with every one before it costs. The bound,
/// 100 times plus 100 ms, leaves a linear reading six times its expected time.
#[test]
fn sixteen_times_the_tokens_on_one_line_cost_about_sixteen_times_as_much() {
    let anchor = format!("code://github.com/acme/payments/src/a.rs#L1@{COMMIT} ");
    let cases = [
        ("links", "[[t]] ".to_string(), "", 4_000),
        ("cited sources", "src:[[S]] @m1 ".to_string(), "", 4_000),
        ("anchors", anchor, "", 2_000),
        ("bare schemes", "code://".to_string(), "", 500),
        (
            "schemes before a commit",
            "code://".to_string(),
            "@1234567",
            500,
        ),
        ("fragments", "code://a/b#".to_string(), "%FF@1234567", 500),
        ("empty paths", "code://a#".to_string(), "@1234567", 500),
    ];
    for (name, unit, tail, n) in cases {
        let line = |n: usize| format!("- [fact] {}{tail} (2026-01-01)", unit.repeat(n));
        let small = fastest(&line(n));
        let large = fastest(&line(16 * n));
        eprintln!("{name}: {n} took {small:?}, {} took {large:?}", 16 * n);
        assert!(
            large < small * 100 + Duration::from_millis(100),
            "{name}: {n} on one line took {small:?}, {} took {large:?}",
            16 * n
        );
    }
}
