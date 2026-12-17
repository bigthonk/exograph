//! The note reader: lines and tokens (contract 4.1, 4.2 and 4.4), and the canonical
//! form of the lines `note_append` writes. `code://` anchors (4.3) are read by
//! [`super::anchor`], the one implementation of that rule.
//!
//! Everything here is pure. Reading is by token and ignores order; a line that fits no
//! rule is plain text.

use std::sync::LazyLock;

use regex::Regex;

use super::frontmatter::{self, Frontmatter};
use super::{Anchor, Layer, Observation, ParsedNote, Pointer, Stamp};
use crate::mcp::types::Provenance;
use crate::util::{NoteDate, line_id, sha256};

const DATE: &str = r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?";

static STAMP: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(&format!(
        r"\(by:([a-z0-9][A-Za-z0-9-]*)(?:@([0-9a-f]{{8}}))? ({DATE})\)"
    ))
    .expect("the stamp pattern")
});
static UNSOURCED: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"\(unsourced - owner fiat, ([^)]*)\)").expect("the unsourced pattern")
});
static EFFECTIVE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(&format!(
        r"@effective(?::({DATE})\b|\[({DATE}),[ \t]*({DATE})?\))"
    ))
    .expect("the effective pattern")
});
static OBS_DATE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(&format!(r"\(({DATE})\)$")).expect("the date pattern"));
static WIKI: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\[\[([^\[\]]+)\]\]").expect("the link pattern"));
static SOURCE_AT: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(&format!(r"^(?: @(m[0-9]+)\b| @({DATE})\b| (p\.[0-9]+)\b)"))
        .expect("the citation pattern")
});
static RELATION: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^([a-z][A-Za-z0-9_]*) \[\[[^\[\]]+\]\]").expect("the relation pattern")
});

/// Categories whose `[[Title#^line-id]]` pointers are reviews of the line pointed at
/// (contract 4.4), with the relation type each gives. A line that replaces another is
/// `supersedes`; `superseded` is the older name for the same thing, still read.
pub(crate) const REVIEW_CATEGORIES: [(&str, &str); 4] = [
    ("endorsed", "endorses"),
    ("supersedes", "supersedes"),
    ("superseded", "supersedes"),
    ("contradiction", "contradicts"),
];

/// The category a line is answered and written with: `superseded`, which older notes
/// use for a line that replaces the one it points at, is `supersedes` (contract 4.4).
pub(crate) fn canonical_category(category: &str) -> &str {
    if category == "superseded" {
        "supersedes"
    } else {
        category
    }
}

// ---------------------------------------------------------------------------
// Lines of a note
// ---------------------------------------------------------------------------

/// What a line of a note is, before its tokens are read.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum LineKind {
    /// Inside the frontmatter block, its `---` lines included.
    Front,
    /// A fence line or a line inside a fenced code block.
    Fence,
    /// Everything else: the lines that are parsed.
    Text,
}

/// Splits text into lines the way line numbers count them: at `\n`, without the line
/// end and without a `\r` before it. Text that ends with a line feed has no empty last
/// line, so the number of lines equals `text::count_lines`.
pub(crate) fn split_lines(text: &str) -> Vec<&str> {
    if text.is_empty() {
        return Vec::new();
    }
    let body = text.strip_suffix('\n').unwrap_or(text);
    body.split('\n')
        .map(|l| l.strip_suffix('\r').unwrap_or(l))
        .collect()
}

/// If `line` opens or closes a fenced code block: the fence character and its length,
/// and whether anything but whitespace follows the fence.
fn fence_of(line: &str) -> Option<(u8, usize, bool)> {
    let t = line.trim_start();
    let c = *t.as_bytes().first()?;
    if c != b'`' && c != b'~' {
        return None;
    }
    let len = t.bytes().take_while(|b| *b == c).count();
    if len < 3 {
        return None;
    }
    let rest = &t[len..];
    // An opening backtick fence may not carry a backtick in its info string.
    if c == b'`' && rest.contains('`') {
        return None;
    }
    Some((c, len, !rest.trim().is_empty()))
}

/// Reads the frontmatter and marks every line as frontmatter, fenced code or text.
pub(crate) fn classify(lines: &[&str]) -> (Frontmatter, Vec<LineKind>) {
    let front = frontmatter::parse(lines);
    let mut kinds = Vec::with_capacity(lines.len());
    let mut open: Option<(u8, usize)> = None;
    for (i, line) in lines.iter().enumerate() {
        if i < front.lines {
            kinds.push(LineKind::Front);
            continue;
        }
        match (open, fence_of(line)) {
            (None, Some((c, len, _))) => {
                open = Some((c, len));
                kinds.push(LineKind::Fence);
            }
            (Some((c, len)), Some((c2, len2, info))) if c == c2 && len2 >= len && !info => {
                open = None;
                kinds.push(LineKind::Fence);
            }
            (Some(_), _) => kinds.push(LineKind::Fence),
            (None, None) => kinds.push(LineKind::Text),
        }
    }
    (front, kinds)
}

/// The text of an ATX heading line and its level, or `None`.
pub(crate) fn heading_of(line: &str) -> Option<(usize, &str)> {
    let t = line.trim_start();
    if line.len() - t.len() > 3 {
        return None;
    }
    let level = t.bytes().take_while(|b| *b == b'#').count();
    if !(1..=6).contains(&level) {
        return None;
    }
    let rest = &t[level..];
    if !rest.is_empty() && !rest.starts_with([' ', '\t']) {
        return None;
    }
    let text = rest.trim();
    // A closing run of '#' is decoration.
    let without = text.trim_end_matches('#');
    let text = if without.len() < text.len() && (without.is_empty() || without.ends_with(' ')) {
        without.trim_end()
    } else {
        text
    };
    Some((level, text))
}

/// The title of a note: the frontmatter `title`, else the first heading, else the file
/// name without `.md`.
pub(crate) fn title_of(
    path: &str,
    front: &Frontmatter,
    lines: &[&str],
    kinds: &[LineKind],
) -> String {
    if let Some(title) = front.text("title") {
        return title;
    }
    for (line, kind) in lines.iter().zip(kinds) {
        if *kind == LineKind::Text
            && let Some((_, text)) = heading_of(line)
            && !text.is_empty()
        {
            return text.to_string();
        }
    }
    file_stem(path).to_string()
}

/// The file name of a vault path without its `.md`.
pub(crate) fn file_stem(path: &str) -> &str {
    let name = path.rsplit('/').next().unwrap_or(path);
    name.strip_suffix(".md").unwrap_or(name)
}

fn is_hex_digit(b: u8) -> bool {
    b.is_ascii_digit() || (b'a'..=b'f').contains(&b)
}

// ---------------------------------------------------------------------------
// One line
// ---------------------------------------------------------------------------

/// Everything read from one text line of a derived note.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub(crate) struct ParsedLine {
    pub observation: Option<Observation>,
    /// In the order they appear; `ord` counts from 0.
    pub pointers: Vec<Pointer>,
    pub anchors: Vec<Anchor>,
}

/// The category of an observation line and the byte offset at which its text starts,
/// or `None` when the line is not an observation.
fn observation_head(line: &str) -> Option<(&str, usize)> {
    let indent = line.len() - line.trim_start().len();
    let rest = line[indent..].strip_prefix("- [")?;
    let close = rest.find(']')?;
    let category = &rest[..close];
    if category.trim().is_empty() || matches!(category, "x" | "X" | "-") {
        return None;
    }
    let after = &rest[close + 1..];
    if !after.starts_with(' ') || after.trim().is_empty() {
        return None;
    }
    Some((category, indent + 3 + close + 2))
}

/// The relation type of a relation line, or `None`.
fn relation_head(line: &str) -> Option<&str> {
    let body = line.trim_start().strip_prefix("- ")?;
    let caps = RELATION.captures(body)?;
    Some(caps.get(1)?.as_str())
}

fn provenance_in(masked: &str) -> Option<Provenance> {
    let bytes = masked.as_bytes();
    let mut found = None;
    for (pos, _) in masked.match_indices('#') {
        if pos > 0 && !bytes[pos - 1].is_ascii_whitespace() {
            continue;
        }
        let rest = &masked[pos + 1..];
        for p in Provenance::ALL {
            if let Some(tail) = rest.strip_prefix(p.as_str()) {
                let boundary = tail
                    .chars()
                    .next()
                    .is_none_or(|c| !(c.is_alphanumeric() || c == '_' || c == '-'));
                if boundary {
                    found = Some(*p);
                }
            }
        }
    }
    found
}

/// Reads one line of a derived note that is neither frontmatter nor fenced code.
/// `line_no` is 1-based.
pub(crate) fn parse_line(line_no: u32, line: &str, repo_ids: &[&str]) -> ParsedLine {
    let mut out = ParsedLine::default();
    // Cheap exits: most lines of a note hold no token at all.
    let has_link = line.contains("[[");
    let has_anchor = line.contains("code://");
    let head = observation_head(line);
    if !has_link && !has_anchor && head.is_none() {
        return out;
    }

    // Spans that other tokens are not looked for in: anchors and wiki-links. Each list
    // is found left to right and its spans do not overlap, so a new token is compared
    // with one span of each, not with every span before it: a line of n links costs n.
    let mut anchor_spans: Vec<(usize, usize)> = Vec::new();
    let mut link_spans: Vec<(usize, usize)> = Vec::new();
    if has_anchor {
        let mut anchors = super::anchor::LineAnchors::new(line, repo_ids);
        for (pos, _) in line.match_indices("code://") {
            // Every earlier anchor starts before `pos` and ends at or before the start
            // of the last one, so only the last can hold `pos`.
            if anchor_spans.last().is_some_and(|(_, e)| pos < *e) {
                continue;
            }
            let glued = line[..pos]
                .chars()
                .next_back()
                .is_some_and(|c| c.is_alphanumeric());
            if glued {
                continue;
            }
            if let Some(anchor) = anchors.at(pos) {
                anchor_spans.push((pos, pos + anchor.raw.len()));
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
        REVIEW_CATEGORIES
            .iter()
            .find(|(c, _)| *c == category)
            .map(|(_, t)| *t)
    });
    let mut has_source = false;
    if has_link {
        // The first anchor that does not end before the link being read. Links come
        // left to right, so an anchor that ends before one link ends before every
        // later link too, and the anchor after this one starts after it ends.
        let mut next_anchor = 0;
        for m in WIKI.captures_iter(line) {
            let whole = m.get(0).expect("group 0");
            while anchor_spans
                .get(next_anchor)
                .is_some_and(|(_, e)| *e <= whole.start())
            {
                next_anchor += 1;
            }
            let overlaps = |span: Option<&(usize, usize)>| {
                span.is_some_and(|(s, e)| whole.start() < *e && whole.end() > *s)
            };
            if overlaps(anchor_spans.get(next_anchor)) || overlaps(link_spans.last()) {
                continue;
            }
            let inner = m.get(1).expect("group 1").as_str();
            // `[[target|shown text]]`: the text after the bar is not the target.
            let target = inner.split('|').next().unwrap_or(inner).trim();
            let (target, to_line_id) = match target.rsplit_once("#^") {
                Some((t, id)) if id.len() == 12 && id.bytes().all(is_hex_digit) => {
                    (t.trim(), Some(id.to_string()))
                }
                _ => (target, None),
            };
            if target.is_empty() {
                continue;
            }
            let before = &line[..whole.start()];
            let is_source = before.strip_suffix("src:").is_some_and(|b| {
                !b.chars()
                    .next_back()
                    .is_some_and(|c| c.is_alphanumeric() || c == '_')
            });
            let mut end = whole.end();
            let mut start = whole.start();
            let (type_, at) = if is_source {
                start -= 4;
                has_source = true;
                let at = SOURCE_AT.captures(&line[end..]).and_then(|caps| {
                    let m = caps.get(1).or(caps.get(2)).or(caps.get(3))?;
                    if caps.get(2).is_some() && NoteDate::parse(m.as_str()).is_none() {
                        return None;
                    }
                    end += caps.get(0).expect("group 0").end();
                    Some(m.as_str().to_string())
                });
                ("src".to_string(), at)
            } else if let Some(rel) = relation.filter(|_| out.pointers.is_empty()) {
                (rel.to_string(), None)
            } else if let (Some(review), Some(_)) = (review, &to_line_id) {
                (review.to_string(), None)
            } else {
                ("mentions".to_string(), None)
            };
            link_spans.push((start, end));
            out.pointers.push(Pointer {
                line: line_no,
                ord: out.pointers.len() as u32,
                type_,
                target: target.to_string(),
                to_line_id,
                at,
            });
        }
    }

    let Some((category, text_start)) = head else {
        return out;
    };
    // The text with anchors and links blanked, so that nothing inside them reads as a
    // token. Offsets stay the same.
    let mut masked = line.as_bytes().to_vec();
    for (s, e) in anchor_spans.iter().chain(&link_spans) {
        for b in &mut masked[*s..*e] {
            *b = b' ';
        }
    }
    let masked = String::from_utf8_lossy(&masked[text_start.min(masked.len())..]).into_owned();
    let stamp = STAMP
        .captures_iter(&masked)
        .filter_map(|caps| {
            Some(Stamp {
                name: caps[1].to_string(),
                author_id: caps.get(2).map(|m| m.as_str().to_string()),
                date: NoteDate::parse(&caps[3])?,
            })
        })
        .last();
    let unsourced = UNSOURCED
        .captures_iter(&masked)
        .map(|caps| caps[1].trim().to_string())
        .filter(|place| !place.is_empty())
        .last();
    let effective = EFFECTIVE
        .captures_iter(&masked)
        .filter_map(|caps| match (caps.get(1), caps.get(2), caps.get(3)) {
            (Some(single), _, _) => Some((NoteDate::parse(single.as_str())?, None)),
            (None, Some(from), None) => Some((NoteDate::parse(from.as_str())?, None)),
            (None, Some(from), Some(to)) => Some((
                NoteDate::parse(from.as_str())?,
                Some(NoteDate::parse(to.as_str())?),
            )),
            _ => None,
        })
        .last();
    let obs_date = OBS_DATE
        .captures(masked.trim_end())
        .and_then(|caps| NoteDate::parse(&caps[1]));
    out.observation = Some(Observation {
        line: line_no,
        line_id: line_id(line),
        category: category.to_string(),
        provenance: provenance_in(&masked),
        stamp,
        obs_date,
        effective,
        has_evidence: has_source || !out.anchors.is_empty() || unsourced.is_some(),
        unsourced,
    });
    out
}

// ---------------------------------------------------------------------------
// A whole note
// ---------------------------------------------------------------------------

pub(crate) fn parse_note_impl(path: &str, bytes: &[u8], repo_ids: &[&str]) -> ParsedNote {
    let text = String::from_utf8_lossy(bytes);
    parse_text(path, &text, bytes, repo_ids).0
}

/// Parses a note whose bytes were already read as text (lossily, when they are not
/// UTF-8). Also returns the number of lines its frontmatter takes.
pub(crate) fn parse_text(
    path: &str,
    text: &str,
    bytes: &[u8],
    repo_ids: &[&str],
) -> (ParsedNote, usize) {
    let lines = split_lines(text);
    let (front, kinds) = classify(&lines);
    let layer = Layer::of_path(path);
    let mut note = ParsedNote {
        title: title_of(path, &front, &lines, &kinds),
        type_: front.text("type"),
        author: front.text("author"),
        layer,
        checksum: sha256(bytes),
        lines: u32::try_from(crate::text::count_lines(bytes)).unwrap_or(u32::MAX),
        observations: Vec::new(),
        pointers: Vec::new(),
        anchors: Vec::new(),
    };
    if layer == Layer::Source {
        return (note, front.lines);
    }
    for (i, (line, kind)) in lines.iter().zip(&kinds).enumerate() {
        if *kind != LineKind::Text {
            continue;
        }
        let Ok(line_no) = u32::try_from(i + 1) else {
            break;
        };
        let parsed = parse_line(line_no, line, repo_ids);
        note.observations.extend(parsed.observation);
        note.pointers.extend(parsed.pointers);
        note.anchors.extend(
            parsed
                .anchors
                .into_iter()
                .enumerate()
                .map(|(ord, anchor)| (line_no, ord as u32, anchor)),
        );
    }
    (note, front.lines)
}

// ---------------------------------------------------------------------------
// Canonical rendering
// ---------------------------------------------------------------------------

/// One observation to write, already validated.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct RenderObservation<'a> {
    pub category: &'a str,
    pub effective: Option<(NoteDate, Option<NoteDate>)>,
    pub text: &'a str,
    pub provenance: Provenance,
    pub agent: &'a str,
    pub author_id: &'a str,
    pub today: NoteDate,
    /// `(title, at)`.
    pub sources: Vec<(&'a str, Option<&'a str>)>,
    pub unsourced: Option<&'a str>,
    pub date: NoteDate,
}

/// The canonical line of contract 4.2: category, `@effective`, text, provenance, stamp,
/// sources or the unsourced marker, observation date.
pub(crate) fn render_observation(o: &RenderObservation<'_>) -> String {
    let mut out = format!("- [{}] ", o.category);
    match o.effective {
        Some((from, Some(to))) => out.push_str(&format!("@effective[{from},{to}) ")),
        Some((from, None)) => out.push_str(&format!("@effective:{from} ")),
        None => {}
    }
    out.push_str(o.text);
    out.push_str(&format!(" #{}", o.provenance));
    out.push_str(&format!(" (by:{}@{} {})", o.agent, o.author_id, o.today));
    for (title, at) in &o.sources {
        out.push_str(&format!(" src:[[{title}]]"));
        match at {
            Some(at) if at.starts_with("p.") => out.push_str(&format!(" {at}")),
            Some(at) => out.push_str(&format!(" @{at}")),
            None => {}
        }
    }
    if let Some(place) = o.unsourced {
        out.push_str(&format!(" (unsourced - owner fiat, {place})"));
    }
    out.push_str(&format!(" ({})", o.date));
    out
}

/// The canonical relation line.
pub(crate) fn render_relation(type_: &str, target: &str) -> String {
    format!("- {type_} [[{target}]]")
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::vault::Fragment;

    const REPOS: [&str; 2] = ["github.com/acme/payments", "github.com/acme/payments/tools"];
    const COMMIT: &str = "4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";

    const EXAMPLE_1: &str = "- [decision] Price lookups go through code://github.com/acme/payments/src/price.rs#PricingClient.price@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c #inferred (by:claude-code@015ee0e9 2026-11-30) src:[[Pricing review 2026-11-28]] @m4 (2026-11-28)";
    const EXAMPLE_2: &str = "- [status] @effective[2026-06-10,2026-07-27) Quotes were served from the legacy cache #stated (by:claude-code@015ee0e9 2026-11-30) src:[[Pricing review 2026-11-28]] @m9 (2026-07-27)";
    const EXAMPLE_3: &str = "- depends_on [[Claims Intake]]";
    const EXAMPLE_4: &str = "- [endorsed] Checked against the handler [[Pricing#^7eb7bae91f7a]] #stated (by:alex@2911fed2 2026-12-02) (unsourced - owner fiat, review 2026-12-02) (2026-12-02)";

    fn date(s: &str) -> NoteDate {
        NoteDate::parse(s).unwrap()
    }

    fn obs(line: &str) -> Observation {
        parse_line(1, line, &REPOS)
            .observation
            .unwrap_or_else(|| panic!("not an observation: {line}"))
    }

    // ---- the contract's own example lines ----

    #[test]
    fn contract_example_decision_line() {
        let p = parse_line(12, EXAMPLE_1, &REPOS);
        let o = p.observation.unwrap();
        assert_eq!(o.line, 12);
        assert_eq!(o.line_id, "7eb7bae91f7a");
        assert_eq!(o.category, "decision");
        assert_eq!(o.provenance, Some(Provenance::Inferred));
        assert_eq!(
            o.stamp,
            Some(Stamp {
                name: "claude-code".into(),
                author_id: Some("015ee0e9".into()),
                date: date("2026-11-30")
            })
        );
        assert_eq!(o.obs_date, Some(date("2026-11-28")));
        assert_eq!(o.effective, None);
        assert_eq!(o.unsourced, None);
        assert!(o.has_evidence);
        assert_eq!(
            p.pointers,
            [Pointer {
                line: 12,
                ord: 0,
                type_: "src".into(),
                target: "Pricing review 2026-11-28".into(),
                to_line_id: None,
                at: Some("m4".into())
            }]
        );
        assert_eq!(
            p.anchors,
            [Anchor {
                raw: format!(
                    "code://github.com/acme/payments/src/price.rs#PricingClient.price@{COMMIT}"
                ),
                repo: "github.com/acme/payments".into(),
                repo_known: true,
                path: "src/price.rs".into(),
                fragment: Some(Fragment::Symbol("PricingClient.price".into())),
                commit: COMMIT.into()
            }]
        );
    }

    #[test]
    fn contract_example_status_line() {
        let p = parse_line(1, EXAMPLE_2, &REPOS);
        let o = p.observation.unwrap();
        assert_eq!(o.category, "status");
        assert_eq!(o.provenance, Some(Provenance::Stated));
        assert_eq!(
            o.effective,
            Some((date("2026-06-10"), Some(date("2026-07-27"))))
        );
        assert_eq!(o.obs_date, Some(date("2026-07-27")));
        assert_eq!(p.pointers.len(), 1);
        assert_eq!(p.pointers[0].at.as_deref(), Some("m9"));
        assert!(p.anchors.is_empty());
        assert!(o.has_evidence);
    }

    #[test]
    fn contract_example_relation_line() {
        let p = parse_line(3, EXAMPLE_3, &REPOS);
        assert!(p.observation.is_none());
        assert_eq!(
            p.pointers,
            [Pointer {
                line: 3,
                ord: 0,
                type_: "depends_on".into(),
                target: "Claims Intake".into(),
                to_line_id: None,
                at: None
            }]
        );
    }

    #[test]
    fn contract_example_endorsement_line() {
        let p = parse_line(1, EXAMPLE_4, &REPOS);
        let o = p.observation.unwrap();
        assert_eq!(o.category, "endorsed");
        assert_eq!(o.provenance, Some(Provenance::Stated));
        assert_eq!(o.stamp.as_ref().unwrap().name, "alex");
        assert_eq!(
            o.stamp.as_ref().unwrap().author_id.as_deref(),
            Some("2911fed2")
        );
        assert_eq!(o.unsourced.as_deref(), Some("review 2026-12-02"));
        assert_eq!(o.obs_date, Some(date("2026-12-02")));
        assert!(o.has_evidence);
        assert_eq!(
            p.pointers,
            [Pointer {
                line: 1,
                ord: 0,
                type_: "endorses".into(),
                target: "Pricing".into(),
                to_line_id: Some("7eb7bae91f7a".into()),
                at: None
            }]
        );
    }

    // ---- observations and checkboxes ----

    #[test]
    fn checkboxes_and_other_list_items_are_not_observations() {
        for line in [
            "- [ ] ask who owns the queue",
            "- [x] done",
            "- [X] done",
            "- [-] dropped",
            "- [link](https://example.test) to a page",
            "- [link][ref] by reference",
            "- [fact]",
            "- [fact] ",
            "- [fact]no space",
            "- [] empty category",
            "- [  ] wide checkbox",
            "- plain item",
            "* [fact] a star bullet",
            "[fact] no bullet",
            "-[fact] no space after the dash",
            "- [unclosed text",
            "",
            "   ",
        ] {
            assert!(
                parse_line(1, line, &REPOS).observation.is_none(),
                "{line:?}"
            );
        }
    }

    #[test]
    fn categories_are_kept_as_written() {
        assert_eq!(
            obs("- [open question] why? #hunch").category,
            "open question"
        );
        assert_eq!(obs("- [tech-debt] old cache").category, "tech-debt");
        assert_eq!(obs("  - [fact] indented").category, "fact");
        assert_eq!(obs("\t- [fact] tabbed").category, "fact");
        assert_eq!(obs("- [xx] two letters").category, "xx");
        assert_eq!(obs("- [déjà] accents").category, "déjà");
    }

    #[test]
    fn a_bare_observation_is_a_defect_twice_over() {
        let o = obs("- [fact] Nothing else on this line");
        assert_eq!(o.provenance, None);
        assert_eq!(o.stamp, None);
        assert_eq!(o.obs_date, None);
        assert_eq!(o.effective, None);
        assert_eq!(o.unsourced, None);
        assert!(!o.has_evidence);
        assert_eq!(o.line_id, line_id("- [fact] Nothing else on this line"));
    }

    #[test]
    fn line_ids_ignore_indentation_and_trailing_space() {
        let a = obs("- [fact] Same text #stated");
        let b = obs("    - [fact] Same text #stated   ");
        assert_eq!(a.line_id, b.line_id);
        assert_ne!(a.line_id, obs("- [fact] Same text #hunch").line_id);
    }

    // ---- provenance ----

    #[test]
    fn provenance_tags() {
        assert_eq!(obs("- [a] t #stated").provenance, Some(Provenance::Stated));
        assert_eq!(
            obs("- [a] t #inferred.").provenance,
            Some(Provenance::Inferred)
        );
        assert_eq!(obs("- [a] #hunch t").provenance, Some(Provenance::Hunch));
        assert_eq!(
            obs("- [a] t (#stated)").provenance,
            None,
            "glued to a bracket"
        );
        assert_eq!(obs("- [a] t #statedly").provenance, None);
        assert_eq!(obs("- [a] t #stated-ish").provenance, None);
        assert_eq!(obs("- [a] t x#stated").provenance, None);
        assert_eq!(obs("- [a] t #Stated").provenance, None);
        assert_eq!(obs("- [a] t #extracted").provenance, None);
        assert_eq!(obs("- [a] t #tag #other").provenance, None);
    }

    #[test]
    fn the_last_provenance_tag_counts() {
        assert_eq!(
            obs("- [a] t #stated then #hunch").provenance,
            Some(Provenance::Hunch)
        );
        assert_eq!(
            obs("- [a] #hunch #inferred #stated").provenance,
            Some(Provenance::Stated)
        );
    }

    #[test]
    fn a_tag_inside_an_anchor_or_a_link_is_not_provenance() {
        let line = format!(
            "- [a] see code://github.com/acme/payments/README.md#stated@{COMMIT} and [[Notes #hunch]]"
        );
        let p = parse_line(1, &line, &REPOS);
        assert_eq!(p.observation.unwrap().provenance, None);
        assert_eq!(
            p.anchors[0].fragment,
            Some(Fragment::Symbol("stated".into()))
        );
        assert_eq!(p.pointers[0].target, "Notes #hunch");
    }

    // ---- stamps ----

    #[test]
    fn stamps_with_and_without_an_author_id() {
        let with = obs("- [a] t (by:claude-code@015ee0e9 2026-11-30)")
            .stamp
            .unwrap();
        assert_eq!(with.name, "claude-code");
        assert_eq!(with.author_id.as_deref(), Some("015ee0e9"));
        assert_eq!(with.date, date("2026-11-30"));
        let legacy = obs("- [a] t (by:claude 2026-10)").stamp.unwrap();
        assert_eq!(legacy.name, "claude");
        assert_eq!(legacy.author_id, None);
        assert_eq!(legacy.date, date("2026-10"));
        let year = obs("- [a] t (by:7of9 2026)").stamp.unwrap();
        assert_eq!((year.name.as_str(), year.date), ("7of9", date("2026")));
        assert_eq!(
            obs("- [a] t (by:gptX-4 2026-01-02)").stamp.unwrap().name,
            "gptX-4"
        );
    }

    #[test]
    fn malformed_stamps_are_text() {
        for line in [
            "- [a] t (by:Claude 2026-11-30)",
            "- [a] t (by:claude@015EE0E9 2026-11-30)",
            "- [a] t (by:claude@015ee0 2026-11-30)",
            "- [a] t (by:claude@015ee0e9a 2026-11-30)",
            "- [a] t (by:claude 2026-13-01)",
            "- [a] t (by:claude 2026-02-30)",
            "- [a] t (by:claude  2026-11-30)",
            "- [a] t (by:claude 2026-11-30 )",
            "- [a] t (by:claude)",
            "- [a] t (by: claude 2026-11-30)",
            "- [a] t by:claude 2026-11-30",
            "- [a] t (by:-x 2026-11-30)",
            "- [a] t (by:a_b 2026-11-30)",
        ] {
            assert_eq!(obs(line).stamp, None, "{line}");
        }
    }

    #[test]
    fn the_last_stamp_counts() {
        let s = obs("- [a] t (by:claude 2026-10-01) later (by:alex@2911fed2 2026-12-02)")
            .stamp
            .unwrap();
        assert_eq!(s.name, "alex");
        // A malformed later stamp does not hide an earlier good one.
        let s = obs("- [a] t (by:claude 2026-10-01) (by:alex 2026-99-99)")
            .stamp
            .unwrap();
        assert_eq!(s.name, "claude");
    }

    // ---- sources ----

    #[test]
    fn source_citations() {
        let p = parse_line(
            4,
            "- [a] t src:[[Review A]] @m12 src:[[sources/b.md]] @2026-11-28 src:[[Book]] p.41 src:[[Plain]] src:[[Month]] @2026-11",
            &REPOS,
        );
        let got: Vec<(&str, &str, Option<&str>)> = p
            .pointers
            .iter()
            .map(|p| (p.type_.as_str(), p.target.as_str(), p.at.as_deref()))
            .collect();
        assert_eq!(
            got,
            [
                ("src", "Review A", Some("m12")),
                ("src", "sources/b.md", Some("2026-11-28")),
                ("src", "Book", Some("p.41")),
                ("src", "Plain", None),
                ("src", "Month", Some("2026-11")),
            ]
        );
        assert_eq!(
            p.pointers.iter().map(|p| p.ord).collect::<Vec<_>>(),
            [0, 1, 2, 3, 4]
        );
        assert!(p.observation.unwrap().has_evidence);
    }

    #[test]
    fn what_follows_a_citation_must_fit_the_grammar() {
        let at = |line: &str| parse_line(1, line, &REPOS).pointers[0].at.clone();
        assert_eq!(at("- [a] src:[[S]] @m4x"), None);
        assert_eq!(at("- [a] src:[[S]] @m"), None);
        assert_eq!(at("- [a] src:[[S]] @2026-13-40"), None);
        assert_eq!(at("- [a] src:[[S]]  @m4"), None, "two spaces");
        assert_eq!(at("- [a] src:[[S]] p41"), None);
        assert_eq!(at("- [a] src:[[S]] p.x"), None);
        assert_eq!(at("- [a] src:[[S]] @m4."), Some("m4".into()));
        assert_eq!(at("- [a] src:[[S]] @m4)"), Some("m4".into()));
        assert_eq!(at("- [a] src:[[S]] @effective:2026"), None);
    }

    #[test]
    fn the_date_after_a_citation_is_not_the_observation_date() {
        let o = obs("- [a] t #stated src:[[S]] @2026-11-28");
        assert_eq!(o.obs_date, None);
        let o = obs("- [a] t #stated src:[[S]] @2026-11-28 (2026-11-29)");
        assert_eq!(o.obs_date, Some(date("2026-11-29")));
    }

    #[test]
    fn a_source_needs_its_prefix_to_stand_alone() {
        let p = parse_line(1, "- [a] nosrc:[[X]] and (src:[[Y]])", &REPOS);
        assert_eq!(p.pointers[0].type_, "mentions");
        assert_eq!(p.pointers[1].type_, "src");
        assert!(p.observation.unwrap().has_evidence);
    }

    // ---- the unsourced marker ----

    #[test]
    fn unsourced_markers() {
        let o = obs(
            "- [rule] No deploys on Friday #stated (unsourced - owner fiat, standup 2026-11-02)",
        );
        assert_eq!(o.unsourced.as_deref(), Some("standup 2026-11-02"));
        assert!(o.has_evidence);
        assert_eq!(o.obs_date, None, "the marker is not a date");
        let last =
            obs("- [rule] t (unsourced - owner fiat, first) (unsourced - owner fiat, second)");
        assert_eq!(last.unsourced.as_deref(), Some("second"));
        for line in [
            "- [rule] t (unsourced - owner fiat, )",
            "- [rule] t (unsourced - owner fiat)",
            "- [rule] t (unsourced owner fiat, x)",
            "- [rule] t unsourced - owner fiat, x",
            "- [rule] t (Unsourced - owner fiat, x)",
        ] {
            let o = obs(line);
            assert_eq!(o.unsourced, None, "{line}");
            assert!(!o.has_evidence, "{line}");
        }
    }

    // ---- @effective ----

    #[test]
    fn effective_both_forms() {
        assert_eq!(
            obs("- [status] @effective:2026-06-10 Live #stated").effective,
            Some((date("2026-06-10"), None))
        );
        assert_eq!(
            obs("- [status] @effective:2026-06 Live").effective,
            Some((date("2026-06"), None))
        );
        assert_eq!(
            obs("- [status] @effective[2026-06-10,2026-07-27) Was live").effective,
            Some((date("2026-06-10"), Some(date("2026-07-27"))))
        );
        assert_eq!(
            obs("- [status] @effective[2026-06-10,) Still live").effective,
            Some((date("2026-06-10"), None))
        );
        assert_eq!(
            obs("- [status] @effective[2026, 2027) All year").effective,
            Some((date("2026"), Some(date("2027"))))
        );
        // Anywhere on the line, and the last one counts.
        assert_eq!(
            obs("- [status] Live @effective:2026-01-01 no, @effective:2026-02-01").effective,
            Some((date("2026-02-01"), None))
        );
    }

    #[test]
    fn malformed_effective_is_text() {
        for line in [
            "- [s] @effective Live",
            "- [s] @effective: 2026-06-10 Live",
            "- [s] @effective:June Live",
            "- [s] @effective:2026-13 Live",
            "- [s] @effective[2026-06-10] Live",
            "- [s] @effective[2026-06-10,2026-07-27] Live",
            "- [s] @effective[,2026-07-27) Live",
            "- [s] @effective[2026-06-31,) Live",
            "- [s] @effective(2026-06-10,2026-07-27) Live",
            "- [s] effective:2026-06-10 Live",
        ] {
            assert_eq!(obs(line).effective, None, "{line}");
        }
    }

    // ---- observation date ----

    #[test]
    fn the_observation_date_is_the_last_thing_on_the_line() {
        assert_eq!(obs("- [a] t (2026)").obs_date, Some(date("2026")));
        assert_eq!(obs("- [a] t (2026-11)").obs_date, Some(date("2026-11")));
        assert_eq!(
            obs("- [a] t (2026-11-28)  ").obs_date,
            Some(date("2026-11-28"))
        );
        assert_eq!(obs("- [a] t (2026-11-28).").obs_date, None);
        assert_eq!(obs("- [a] (2026-11-28) t").obs_date, None);
        assert_eq!(obs("- [a] t (2026-11-31)").obs_date, None);
        assert_eq!(obs("- [a] t (28 Nov 2026)").obs_date, None);
        assert_eq!(obs("- [a] t 2026-11-28").obs_date, None);
        assert_eq!(
            obs("- [a] t (by:claude 2026-10-01)").obs_date,
            None,
            "a stamp is not a date"
        );
    }

    // ---- tokens in any order ----

    #[test]
    fn tokens_are_read_in_any_order() {
        let shuffled = format!(
            "- [decision] (by:claude 2026-10-01) src:[[Review]] @m2 #inferred Lookups use code://github.com/acme/payments/src/price.rs#L10-L42@{COMMIT} @effective:2026-06 (unsourced - owner fiat, chat) (2026-09-30)"
        );
        let p = parse_line(1, &shuffled, &REPOS);
        let o = p.observation.unwrap();
        assert_eq!(o.provenance, Some(Provenance::Inferred));
        assert_eq!(o.stamp.unwrap().name, "claude");
        assert_eq!(o.effective, Some((date("2026-06"), None)));
        assert_eq!(o.unsourced.as_deref(), Some("chat"));
        assert_eq!(o.obs_date, Some(date("2026-09-30")));
        assert_eq!(p.pointers[0].at.as_deref(), Some("m2"));
        assert_eq!(p.anchors[0].fragment, Some(Fragment::Lines(10, 42)));
    }

    // ---- pointers and wiki-links ----

    #[test]
    fn both_names_of_a_replacing_line_supersede() {
        for category in ["supersedes", "superseded"] {
            let line = format!("- [{category}] pins 2.13.0 [[Kestrel#^1b7c08d81911]] #stated");
            let p = parse_line(1, &line, &REPOS);
            assert_eq!(p.pointers[0].type_, "supersedes", "{category}");
            assert_eq!(canonical_category(category), "supersedes");
        }
        assert_eq!(canonical_category("fact"), "fact");
    }

    #[test]
    fn review_pointers_take_the_category() {
        for (category, type_) in REVIEW_CATEGORIES {
            let line =
                format!("- [{category}] see [[Pricing#^7eb7bae91f7a]] and [[Other]] #stated");
            let p = parse_line(1, &line, &REPOS);
            assert_eq!(p.pointers[0].type_, type_);
            assert_eq!(p.pointers[0].to_line_id.as_deref(), Some("7eb7bae91f7a"));
            assert_eq!(p.pointers[1].type_, "mentions");
            assert_eq!(p.pointers[1].to_line_id, None);
        }
        // In any other line a line pointer is a mention that keeps its line id.
        let p = parse_line(1, "- [fact] see [[Pricing#^7eb7bae91f7a]]", &REPOS);
        assert_eq!(p.pointers[0].type_, "mentions");
        assert_eq!(p.pointers[0].target, "Pricing");
        assert_eq!(p.pointers[0].to_line_id.as_deref(), Some("7eb7bae91f7a"));
        let p = parse_line(1, "Prose that points at [[Pricing#^7eb7bae91f7a]].", &REPOS);
        assert_eq!(p.pointers[0].type_, "mentions");
    }

    #[test]
    fn only_twelve_hex_digits_are_a_line_id() {
        for target in [
            "Pricing#^7eb7bae91f7",
            "Pricing#^7eb7bae91f7a0",
            "Pricing#^7EB7BAE91F7A",
            "Pricing#^block-name",
            "Pricing#Heading",
        ] {
            let p = parse_line(1, &format!("- [endorsed] ok [[{target}]]"), &REPOS);
            assert_eq!(p.pointers[0].to_line_id, None, "{target}");
            assert_eq!(p.pointers[0].target, target);
            assert_eq!(p.pointers[0].type_, "mentions");
        }
    }

    #[test]
    fn wiki_links_anywhere_are_mentions() {
        let p = parse_line(
            9,
            "Talked to [[Sam Field]] and [[people/alex.md|Alex]] about [[  ]] it.",
            &REPOS,
        );
        assert!(p.observation.is_none());
        let got: Vec<(&str, &str, u32)> = p
            .pointers
            .iter()
            .map(|p| (p.type_.as_str(), p.target.as_str(), p.ord))
            .collect();
        assert_eq!(
            got,
            [
                ("mentions", "Sam Field", 0),
                ("mentions", "people/alex.md", 1)
            ]
        );
        assert!(
            parse_line(1, "an [[unclosed link", &REPOS)
                .pointers
                .is_empty()
        );
        assert!(parse_line(1, "[[]]", &REPOS).pointers.is_empty());
        assert!(
            parse_line(1, "[single] brackets", &REPOS)
                .pointers
                .is_empty()
        );
        let p = parse_line(1, "- [ ] ask [[Sam Field]]", &REPOS);
        assert_eq!(p.pointers[0].type_, "mentions");
    }

    #[test]
    fn relation_lines() {
        let rel = |line: &str| {
            parse_line(1, line, &REPOS)
                .pointers
                .into_iter()
                .map(|p| (p.type_, p.target))
                .collect::<Vec<_>>()
        };
        assert_eq!(
            rel("- part_of [[Payments Platform]]"),
            [("part_of".to_string(), "Payments Platform".to_string())]
        );
        assert_eq!(
            rel("  - relates_to2 [[projects/pricing.md]]  "),
            [("relates_to2".to_string(), "projects/pricing.md".to_string())]
        );
        // Text after the link is allowed; further links are mentions.
        assert_eq!(
            rel("- supersedes [[Old Plan]] (see also [[Older Plan]])"),
            [
                ("supersedes".to_string(), "Old Plan".to_string()),
                ("mentions".to_string(), "Older Plan".to_string())
            ]
        );
        for line in [
            "- Depends_on [[X]]",
            "- 2nd [[X]]",
            "- depends-on [[X]]",
            "- depends on [[X]]",
            "- depends_on: [[X]]",
            "- depends_on  [[X]]",
            "- [[X]]",
            "depends_on [[X]]",
        ] {
            let got = rel(line);
            assert!(got.iter().all(|(t, _)| t == "mentions"), "{line}: {got:?}");
        }
    }

    // ---- anchors in lines (the anchor rule itself is tested in `super::anchor`) ----

    #[test]
    fn anchors_in_a_line() {
        let line = format!(
            "- [fact] Compare (code://github.com/acme/payments/a.rs@{COMMIT}) with `code://github.com/acme/payments/b.rs#f@{COMMIT}`, not barcode://x@{COMMIT} nor code://broken"
        );
        let p = parse_line(5, &line, &REPOS);
        assert_eq!(p.anchors.len(), 2);
        assert_eq!(p.anchors[0].path, "a.rs");
        assert_eq!(p.anchors[1].path, "b.rs");
        assert!(p.observation.unwrap().has_evidence);
        // Anchors count in prose too.
        let prose = format!("See code://github.com/acme/payments@{COMMIT}.");
        assert_eq!(parse_line(1, &prose, &REPOS).anchors.len(), 1);
    }

    // ---- whole notes ----

    #[test]
    fn a_derived_note() {
        let text = format!(
            "---\ntitle: Pricing\ntype: project\nauthor: claude\n---\n# Heading\n\nProse with [[Sam Field]].\n\n## Observations\n\n{EXAMPLE_1}\n{EXAMPLE_2}\n- [ ] a task\n\n```md\n{EXAMPLE_4}\n- other [[Fenced]]\n```\n\n## Relations\n\n{EXAMPLE_3}\n"
        );
        let note = parse_note_impl("projects/pricing.md", text.as_bytes(), &REPOS);
        assert_eq!(note.title, "Pricing");
        assert_eq!(note.type_.as_deref(), Some("project"));
        assert_eq!(note.author.as_deref(), Some("claude"));
        assert_eq!(note.layer, Layer::Derived);
        assert_eq!(note.checksum, sha256(text.as_bytes()));
        assert_eq!(note.lines, 23);
        assert_eq!(
            note.observations.iter().map(|o| o.line).collect::<Vec<_>>(),
            [12, 13]
        );
        let pointers: Vec<(u32, u32, &str)> = note
            .pointers
            .iter()
            .map(|p| (p.line, p.ord, p.type_.as_str()))
            .collect();
        assert_eq!(
            pointers,
            [
                (8, 0, "mentions"),
                (12, 0, "src"),
                (13, 0, "src"),
                (23, 0, "depends_on")
            ]
        );
        assert_eq!(note.anchors.len(), 1);
        assert_eq!((note.anchors[0].0, note.anchors[0].1), (12, 0));
    }

    #[test]
    fn a_source_note_is_text_only() {
        let text = format!("# Review\n\n{EXAMPLE_1}\n{EXAMPLE_3}\n");
        let note = parse_note_impl("sources/reviews/r.md", text.as_bytes(), &REPOS);
        assert_eq!(note.layer, Layer::Source);
        assert_eq!(note.title, "Review");
        assert_eq!(note.lines, 4);
        assert!(note.observations.is_empty());
        assert!(note.pointers.is_empty());
        assert!(note.anchors.is_empty());
    }

    #[test]
    fn titles() {
        let title = |path: &str, text: &str| parse_note_impl(path, text.as_bytes(), &[]).title;
        assert_eq!(
            title("a/b.md", "---\ntitle: From front\n---\n# Heading\n"),
            "From front"
        );
        assert_eq!(
            title(
                "a/b.md",
                "---\ntype: x\n---\n\n## Second level ##\n# First\n"
            ),
            "Second level"
        );
        assert_eq!(title("a/b.md", "```\n# in a fence\n```\ntext\n"), "b");
        assert_eq!(title("a/file name.md", "no heading\n"), "file name");
        assert_eq!(title("top.md", ""), "top");
        assert_eq!(
            title("a/b.md", "#hashtag is not a heading\n#\n# Real\n"),
            "Real"
        );
        assert_eq!(
            title("a/b.md", "---\ntitle: ''\n---\n# Fallback\n"),
            "Fallback"
        );
        assert_eq!(title("a/c#.md", "# C# notes\n"), "C# notes");
    }

    #[test]
    fn fenced_blocks() {
        let count = |text: &str| {
            parse_note_impl("n.md", text.as_bytes(), &[])
                .observations
                .len()
        };
        let o = "- [fact] line #stated\n";
        assert_eq!(count(&format!("```\n{o}```\n{o}")), 1);
        assert_eq!(count(&format!("~~~\n{o}~~~\n{o}")), 1);
        assert_eq!(
            count(&format!("````\n{o}```\n{o}````\n{o}")),
            1,
            "a longer fence"
        );
        assert_eq!(
            count(&format!("```\n{o}~~~\n{o}```\n{o}")),
            1,
            "another character"
        );
        assert_eq!(count(&format!("```rust\n{o}```\n{o}")), 1);
        assert_eq!(count(&format!("```\n{o}``` not a close\n{o}```\n{o}")), 1);
        assert_eq!(count(&format!("  ```\n{o}  ```\n{o}")), 1, "indented fence");
        assert_eq!(
            count(&format!("```\n{o}{o}")),
            0,
            "an unclosed fence runs to the end"
        );
        assert_eq!(
            count(&format!("``\n{o}")),
            1,
            "two backticks are not a fence"
        );
        assert_eq!(count(&format!("`code` and ```inline``` \n{o}")), 1);
    }

    #[test]
    fn frontmatter_lines_are_not_parsed() {
        let text = "---\ntitle: T\nnote: \"- [fact] in frontmatter #stated\"\n- [fact] also frontmatter\n---\n- [fact] body\n";
        let note = parse_note_impl("n.md", text.as_bytes(), &[]);
        assert_eq!(note.observations.len(), 1);
        assert_eq!(note.observations[0].line, 6);
    }

    #[test]
    fn odd_input_never_panics() {
        let cases: Vec<Vec<u8>> = vec![
            vec![],
            vec![b'\n'; 5],
            vec![
                0xff, 0xfe, 0x00, b'\n', b'-', b' ', b'[', 0xc3, b']', b' ', b'x',
            ],
            b"- [a] \xf0\x9f code://\xff@abcdef0 [[\xff]] (by:\xff 2026)\n".to_vec(),
            b"\r\n\r\n- [fact] crlf #stated (2026-01-01)\r\n".to_vec(),
            "- [fact] ".repeat(10_000).into_bytes(),
            format!("- [fact] {}", "[[".repeat(5_000)).into_bytes(),
            format!("- [fact] {}", "code://".repeat(1_000)).into_bytes(),
            format!("- [fact] {}", "@effective[".repeat(2_000)).into_bytes(),
            format!("- [fact] {}", "(by:a 2026) ".repeat(2_000)).into_bytes(),
            "---\n".repeat(1_000).into_bytes(),
            "```\n".repeat(1_001).into_bytes(),
            "- [é] ünïcödé [[日本語#^7eb7bae91f7a]] code://例.test/a/b/ç.rs#関数@abcdef0 #stated"
                .as_bytes()
                .to_vec(),
        ];
        for bytes in cases {
            let note = parse_note_impl("odd/note.md", &bytes, &REPOS);
            assert_eq!(note.lines as u64, crate::text::count_lines(&bytes));
        }
        let crlf = parse_note_impl(
            "n.md",
            b"- [fact] crlf #stated (2026-01-01)\r\n- next_to [[B]]\r\n",
            &[],
        );
        assert_eq!(crlf.observations[0].obs_date, Some(date("2026-01-01")));
        assert_eq!(
            crlf.observations[0].line_id,
            line_id("- [fact] crlf #stated (2026-01-01)")
        );
        assert_eq!(crlf.pointers[0].type_, "next_to");
    }

    #[test]
    fn split_lines_matches_the_line_count() {
        for text in ["", "a", "a\n", "a\nb", "a\n\n", "\n", "\r\n", "a\r\nb\r\n"] {
            assert_eq!(
                split_lines(text).len() as u64,
                crate::text::count_lines(text.as_bytes()),
                "{text:?}"
            );
        }
        assert_eq!(split_lines("a\r\nb\r\n"), ["a", "b"]);
        assert_eq!(split_lines("a\n\n"), ["a", ""]);
    }

    // ---- rendering ----

    #[test]
    fn rendering_reproduces_the_contract_examples() {
        let anchor_text = format!(
            "Price lookups go through code://github.com/acme/payments/src/price.rs#PricingClient.price@{COMMIT}"
        );
        let first = render_observation(&RenderObservation {
            category: "decision",
            effective: None,
            text: &anchor_text,
            provenance: Provenance::Inferred,
            agent: "claude-code",
            author_id: "015ee0e9",
            today: date("2026-11-30"),
            sources: vec![("Pricing review 2026-11-28", Some("m4"))],
            unsourced: None,
            date: date("2026-11-28"),
        });
        assert_eq!(first, EXAMPLE_1);
        assert_eq!(line_id(&first), "7eb7bae91f7a");

        let second = render_observation(&RenderObservation {
            category: "status",
            effective: Some((date("2026-06-10"), Some(date("2026-07-27")))),
            text: "Quotes were served from the legacy cache",
            provenance: Provenance::Stated,
            agent: "claude-code",
            author_id: "015ee0e9",
            today: date("2026-11-30"),
            sources: vec![("Pricing review 2026-11-28", Some("m9"))],
            unsourced: None,
            date: date("2026-07-27"),
        });
        assert_eq!(second, EXAMPLE_2);

        let fourth = render_observation(&RenderObservation {
            category: "endorsed",
            effective: None,
            text: "Checked against the handler [[Pricing#^7eb7bae91f7a]]",
            provenance: Provenance::Stated,
            agent: "alex",
            author_id: "2911fed2",
            today: date("2026-12-02"),
            sources: vec![],
            unsourced: Some("review 2026-12-02"),
            date: date("2026-12-02"),
        });
        assert_eq!(fourth, EXAMPLE_4);
        assert_eq!(render_relation("depends_on", "Claims Intake"), EXAMPLE_3);
    }

    #[test]
    fn rendering_the_other_forms() {
        let line = render_observation(&RenderObservation {
            category: "status",
            effective: Some((date("2026-06"), None)),
            text: "Live",
            provenance: Provenance::Hunch,
            agent: "a",
            author_id: "00000000",
            today: date("2026-12-01"),
            sources: vec![
                ("Book", Some("p.41")),
                ("Chat", Some("2026-11-28")),
                ("Plain", None),
            ],
            unsourced: None,
            date: date("2026"),
        });
        assert_eq!(
            line,
            "- [status] @effective:2026-06 Live #hunch (by:a@00000000 2026-12-01) src:[[Book]] p.41 src:[[Chat]] @2026-11-28 src:[[Plain]] (2026)"
        );
        // And it reads back as what was rendered.
        let p = parse_line(1, &line, &[]);
        let o = p.observation.unwrap();
        assert_eq!(o.effective, Some((date("2026-06"), None)));
        assert_eq!(o.provenance, Some(Provenance::Hunch));
        assert_eq!(o.obs_date, Some(date("2026")));
        assert_eq!(
            p.pointers
                .iter()
                .map(|p| p.at.as_deref())
                .collect::<Vec<_>>(),
            [Some("p.41"), Some("2026-11-28"), None]
        );
    }
}

/// The cost of a line of many links or anchors (audit P1, U-3), and the proof that the
/// linear reading of a line reads exactly what the reading before it did.
#[cfg(test)]
mod line_cost {
    use std::time::{Duration, Instant};

    use super::*;
    use crate::vault::anchor::{self, LineAnchors};

    const REPOS: [&str; 3] = [
        "github.com/acme/payments",
        "github.com/acme/payments/tools",
        "example.test/acme/my repo",
    ];
    const COMMIT: &str = "4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";

    /// `parse_line` as it was before the linear reading, kept word for word as the
    /// oracle: it compares each new link or anchor with every span before it on the
    /// line, and parses each `code://` from scratch.
    fn parse_line_before(line_no: u32, line: &str, repo_ids: &[&str]) -> ParsedLine {
        let mut out = ParsedLine::default();
        // Cheap exits: most lines of a note hold no token at all.
        let has_link = line.contains("[[");
        let has_anchor = line.contains("code://");
        let head = observation_head(line);
        if !has_link && !has_anchor && head.is_none() {
            return out;
        }

        // Spans that other tokens are not looked for in: anchors and wiki-links.
        let mut spans: Vec<(usize, usize)> = Vec::new();
        if has_anchor {
            for (pos, _) in line.match_indices("code://") {
                if spans.iter().any(|(s, e)| pos >= *s && pos < *e) {
                    continue;
                }
                let glued = line[..pos]
                    .chars()
                    .next_back()
                    .is_some_and(|c| c.is_alphanumeric());
                if glued {
                    continue;
                }
                if let Some(anchor) = crate::vault::anchor::parse(&line[pos..], repo_ids) {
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
            REVIEW_CATEGORIES
                .iter()
                .find(|(c, _)| *c == category)
                .map(|(_, t)| *t)
        });
        let mut has_source = false;
        if has_link {
            for m in WIKI.captures_iter(line) {
                let whole = m.get(0).expect("group 0");
                if spans
                    .iter()
                    .any(|(s, e)| whole.start() < *e && whole.end() > *s)
                {
                    continue;
                }
                let inner = m.get(1).expect("group 1").as_str();
                // `[[target|shown text]]`: the text after the bar is not the target.
                let target = inner.split('|').next().unwrap_or(inner).trim();
                let (target, to_line_id) = match target.rsplit_once("#^") {
                    Some((t, id)) if id.len() == 12 && id.bytes().all(is_hex_digit) => {
                        (t.trim(), Some(id.to_string()))
                    }
                    _ => (target, None),
                };
                if target.is_empty() {
                    continue;
                }
                let before = &line[..whole.start()];
                let is_source = before.strip_suffix("src:").is_some_and(|b| {
                    !b.chars()
                        .next_back()
                        .is_some_and(|c| c.is_alphanumeric() || c == '_')
                });
                let mut end = whole.end();
                let mut start = whole.start();
                let (type_, at) = if is_source {
                    start -= 4;
                    has_source = true;
                    let at = SOURCE_AT.captures(&line[end..]).and_then(|caps| {
                        let m = caps.get(1).or(caps.get(2)).or(caps.get(3))?;
                        if caps.get(2).is_some() && NoteDate::parse(m.as_str()).is_none() {
                            return None;
                        }
                        end += caps.get(0).expect("group 0").end();
                        Some(m.as_str().to_string())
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
        }

        let Some((category, text_start)) = head else {
            return out;
        };
        // The text with anchors and links blanked, so that nothing inside them reads as a
        // token. Offsets stay the same.
        let mut masked = line.as_bytes().to_vec();
        for (s, e) in &spans {
            for b in &mut masked[*s..*e] {
                *b = b' ';
            }
        }
        let masked = String::from_utf8_lossy(&masked[text_start.min(masked.len())..]).into_owned();
        let stamp = STAMP
            .captures_iter(&masked)
            .filter_map(|caps| {
                Some(Stamp {
                    name: caps[1].to_string(),
                    author_id: caps.get(2).map(|m| m.as_str().to_string()),
                    date: NoteDate::parse(&caps[3])?,
                })
            })
            .last();
        let unsourced = UNSOURCED
            .captures_iter(&masked)
            .map(|caps| caps[1].trim().to_string())
            .filter(|place| !place.is_empty())
            .last();
        let effective = EFFECTIVE
            .captures_iter(&masked)
            .filter_map(|caps| match (caps.get(1), caps.get(2), caps.get(3)) {
                (Some(single), _, _) => Some((NoteDate::parse(single.as_str())?, None)),
                (None, Some(from), None) => Some((NoteDate::parse(from.as_str())?, None)),
                (None, Some(from), Some(to)) => Some((
                    NoteDate::parse(from.as_str())?,
                    Some(NoteDate::parse(to.as_str())?),
                )),
                _ => None,
            })
            .last();
        let obs_date = OBS_DATE
            .captures(masked.trim_end())
            .and_then(|caps| NoteDate::parse(&caps[1]));
        out.observation = Some(Observation {
            line: line_no,
            line_id: line_id(line),
            category: category.to_string(),
            provenance: provenance_in(&masked),
            stamp,
            obs_date,
            effective,
            has_evidence: has_source || !out.anchors.is_empty() || unsourced.is_some(),
            unsourced,
        });
        out
    }

    /// Checks that the line reads the same as before, and that the anchor reader
    /// answers what `anchor::parse` answers at every `code://` of it, not only at those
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

    /// A generator of numbers that needs no crate: a linear congruential generator.
    struct Lcg(u64);

    impl Lcg {
        fn below(&mut self, n: usize) -> usize {
            self.0 = self
                .0
                .wrapping_mul(6_364_136_223_846_793_005)
                .wrapping_add(1_442_695_040_888_963_407);
            ((self.0 >> 33) % n as u64) as usize
        }
    }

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

    /// The committed fuzz corpus of the audit (the `frontmatter` and `note` targets),
    /// every line of every input, read with three sets of repository ids.
    #[test]
    fn the_fuzz_corpus_reads_the_same_as_before() {
        let archive = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("docs/audits/harness/2026-12-p1-fuzz/corpus.tar.xz");
        let tmp = tempfile::tempdir().unwrap();
        let status = std::process::Command::new("tar")
            .arg("-xJf")
            .arg(&archive)
            .arg("-C")
            .arg(tmp.path())
            .status()
            .expect("tar runs");
        assert!(status.success(), "tar -xJf {archive:?} failed: {status}");
        let repo_sets: [&[&str]; 3] = [&REPOS, &["example.test/acme/payments"], &[]];
        let mut inputs = 0;
        for target in ["frontmatter", "note"] {
            for entry in std::fs::read_dir(tmp.path().join("corpus").join(target)).unwrap() {
                let data = std::fs::read(entry.unwrap().path()).unwrap();
                let text = String::from_utf8_lossy(&data);
                for line in split_lines(&text) {
                    for repos in repo_sets {
                        check(line, repos);
                    }
                }
                inputs += 1;
            }
        }
        assert!(inputs > 100, "the corpus has {inputs} inputs");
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
}
