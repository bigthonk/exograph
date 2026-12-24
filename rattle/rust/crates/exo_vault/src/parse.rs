//! The note reader: lines and tokens (contract 4.1, 4.2 and 4.4), and the canonical
//! form of the lines `note_append` writes. `code://` anchors (4.3) are read by
//! [`crate::anchor`], the one implementation of that rule.
//!
//! Everything here is pure. Reading is by token and ignores order; a line that fits no
//! rule is plain text.

use exo_hash::{line_id, sha256};

use crate::anchor::{LineAnchors, SCHEME};
use crate::date::NoteDate;
use crate::frontmatter::{self, Frontmatter};
use crate::model::{Anchor, Layer, Observation, ParsedNote, Pointer, Provenance};
use crate::scan;
use crate::text::{char_at, char_before, count_lines, find_bytes, indent_of, split_lines};

/// Categories whose `[[Title#^line-id]]` pointers are reviews of the line pointed at
/// (contract 4.4), with the relation type each gives. A line that replaces another is
/// `supersedes`; `superseded` is the older name for the same thing, still read.
pub const REVIEW_CATEGORIES: [(&str, &str); 4] = [
    ("endorsed", "endorses"),
    ("supersedes", "supersedes"),
    ("superseded", "supersedes"),
    ("contradiction", "contradicts"),
];

/// The category a line is answered and written with: `superseded`, which older notes
/// use for a line that replaces the one it points at, is `supersedes` (contract 4.4).
pub fn canonical_category(category: &str) -> &str {
    if category == "superseded" {
        "supersedes"
    } else {
        category
    }
}

/// The relation type that a line pointer in a line of `category` has, when the
/// category is one of [`REVIEW_CATEGORIES`].
fn review_type(category: &str) -> Option<&'static str> {
    for (name, type_) in REVIEW_CATEGORIES {
        if name == category {
            return Some(type_);
        }
    }
    None
}

// ---------------------------------------------------------------------------
// Lines of a note
// ---------------------------------------------------------------------------

/// What a line of a note is, before its tokens are read.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LineKind {
    /// Inside the frontmatter block, its `---` lines included.
    Front,
    /// A fence line or a line inside a fenced code block.
    Fence,
    /// Everything else: the lines that are parsed.
    Text,
}

/// If `line` opens or closes a fenced code block: the fence character and its length,
/// and whether anything but whitespace follows the fence.
fn fence_of(line: &str) -> Option<(u8, usize, bool)> {
    let t = line.trim_start();
    let bytes = t.as_bytes();
    let c = *bytes.first()?;
    if c != b'`' && c != b'~' {
        return None;
    }
    let mut len = 0;
    while len < bytes.len() && bytes[len] == c {
        len += 1;
    }
    if len < 3 {
        return None;
    }
    let rest = t.get(len..)?;
    // An opening backtick fence may not carry a backtick in its info string.
    if c == b'`' && rest.contains('`') {
        return None;
    }
    Some((c, len, !rest.trim().is_empty()))
}

/// Reads the frontmatter and marks every line as frontmatter, fenced code or text.
pub fn classify(lines: &[&str]) -> (Frontmatter, Vec<LineKind>) {
    let front = frontmatter::parse(lines);
    let mut kinds = Vec::with_capacity(lines.len());
    let mut open: Option<(u8, usize)> = None;
    for (i, line) in lines.iter().enumerate() {
        if i < front.lines {
            kinds.push(LineKind::Front);
            continue;
        }
        let fence = fence_of(line);
        match open {
            None => match fence {
                Some((c, len, _)) => {
                    open = Some((c, len));
                    kinds.push(LineKind::Fence);
                }
                None => kinds.push(LineKind::Text),
            },
            Some((c, len)) => {
                if let Some((c2, len2, info)) = fence
                    && c == c2
                    && len2 >= len
                    && !info
                {
                    open = None;
                }
                kinds.push(LineKind::Fence);
            }
        }
    }
    (front, kinds)
}

/// The text of an ATX heading line and its level, or `None`.
pub fn heading_of(line: &str) -> Option<(usize, &str)> {
    let t = line.trim_start();
    if line.len() - t.len() > 3 {
        return None;
    }
    let bytes = t.as_bytes();
    let mut level = 0;
    while level < bytes.len() && bytes[level] == b'#' {
        level += 1;
    }
    if !(1..=6).contains(&level) {
        return None;
    }
    let rest = t.get(level..)?;
    if !rest.is_empty() && !rest.starts_with(' ') && !rest.starts_with('\t') {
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
pub fn title_of(path: &str, front: &Frontmatter, lines: &[&str], kinds: &[LineKind]) -> String {
    if let Some(title) = front.text("title") {
        return title;
    }
    for (i, line) in lines.iter().enumerate() {
        if kinds.get(i) != Some(&LineKind::Text) {
            continue;
        }
        if let Some((_, text)) = heading_of(line)
            && !text.is_empty()
        {
            return text.to_string();
        }
    }
    file_stem(path).to_string()
}

/// The file name of a vault path without its `.md`.
pub fn file_stem(path: &str) -> &str {
    let name = match path.rfind('/') {
        Some(slash) => path.get(slash + 1..).unwrap_or(path),
        None => path,
    };
    name.strip_suffix(".md").unwrap_or(name)
}

// ---------------------------------------------------------------------------
// One line
// ---------------------------------------------------------------------------

/// Everything read from one text line of a derived note.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ParsedLine {
    pub observation: Option<Observation>,
    /// In the order they appear; `ord` counts from 0.
    pub pointers: Vec<Pointer>,
    pub anchors: Vec<Anchor>,
}

/// The category of an observation line and the byte offset at which its text starts,
/// or `None` when the line is not an observation.
pub(crate) fn observation_head(line: &str) -> Option<(&str, usize)> {
    let indent = indent_of(line);
    let rest = line.get(indent..)?.strip_prefix("- [")?;
    let close = rest.find(']')?;
    let category = rest.get(..close)?;
    if category.trim().is_empty() || category == "x" || category == "X" || category == "-" {
        return None;
    }
    let after = rest.get(close + 1..)?;
    if !after.starts_with(' ') || after.trim().is_empty() {
        return None;
    }
    Some((category, indent + 3 + close + 2))
}

/// The relation type of a relation line, or `None`.
pub(crate) fn relation_head(line: &str) -> Option<&str> {
    let body = line.trim_start().strip_prefix("- ")?;
    scan::relation_type(body)
}

/// True when `tail`, the text after a `#`, starts with the word of `p` and the word
/// ends there.
fn tag_at(tail: &str, p: Provenance) -> bool {
    match tail.strip_prefix(p.as_str()) {
        Some(after) => match char_at(after, 0) {
            Some(c) => !(c.is_alphanumeric() || c == '_' || c == '-'),
            None => true,
        },
        None => false,
    }
}

/// The last provenance tag of `masked`: a `#` at the start or after ASCII whitespace,
/// then one of the three words, then no letter, digit, `_` or `-`.
pub(crate) fn provenance_in(masked: &str) -> Option<Provenance> {
    let bytes = masked.as_bytes();
    let mut found = None;
    for pos in 0..bytes.len() {
        if bytes[pos] != b'#' {
            continue;
        }
        if pos > 0 && !bytes[pos - 1].is_ascii_whitespace() {
            continue;
        }
        let tail = masked.get(pos + 1..).unwrap_or("");
        for p in Provenance::ALL {
            if tag_at(tail, p) {
                found = Some(p);
            }
        }
    }
    found
}

/// A span of bytes of a line: its start and its end.
type Span = (usize, usize);

fn count_u32(count: usize) -> u32 {
    u32::try_from(count).unwrap_or(u32::MAX)
}

/// Reads the anchors of `line` into `anchors`, and returns their spans, in order and
/// apart from each other. An anchor does not start right after a letter or a digit,
/// nor inside the anchor before it.
fn read_anchors(line: &str, repo_ids: &[&str], anchors: &mut Vec<Anchor>) -> Vec<Span> {
    let mut spans: Vec<Span> = Vec::new();
    let mut reader = LineAnchors::new(line, repo_ids);
    let bytes = line.as_bytes();
    let mut from = 0;
    while let Some(pos) = find_bytes(bytes, SCHEME.as_bytes(), from) {
        from = pos + SCHEME.len();
        // Every earlier anchor starts before `pos` and ends at or before the start of
        // the last one, so only the last can hold `pos`.
        if let Some((_, end)) = spans.last()
            && pos < *end
        {
            continue;
        }
        let glued = match char_before(line, pos) {
            Some(c) => c.is_alphanumeric(),
            None => false,
        };
        if glued {
            continue;
        }
        if let Some(anchor) = reader.at(pos) {
            spans.push((pos, pos + anchor.raw.len()));
            anchors.push(anchor);
        }
    }
    spans
}

fn overlaps(span: Option<&Span>, start: usize, end: usize) -> bool {
    match span {
        Some((s, e)) => start < *e && end > *s,
        None => false,
    }
}

/// The target of a wiki-link from the text between its brackets, and the line id it
/// points at. `[[target|shown text]]`: the text after the bar is not the target.
fn link_target(inner: &str) -> (&str, Option<&str>) {
    let target = match inner.find('|') {
        Some(bar) => inner.get(..bar).unwrap_or(inner),
        None => inner,
    };
    let target = target.trim();
    if let Some((title, id)) = target.rsplit_once("#^")
        && id.len() == 12
        && exo_hash::is_lower_hex(id)
    {
        return (title.trim(), Some(id));
    }
    (target, None)
}

/// True when `line[..at]` ends with `src:` that stands alone: not after a letter, a
/// digit or `_`.
fn cited_at(line: &str, at: usize) -> bool {
    if at < 4 || line.as_bytes().get(at - 4..at) != Some(b"src:") {
        return false;
    }
    match char_before(line, at - 4) {
        Some(c) => !(c.is_alphanumeric() || c == '_'),
        None => true,
    }
}

/// What the lines before a link decide about its type.
struct LinkContext<'a> {
    line_no: u32,
    /// The relation type, when the line is a relation line.
    relation: Option<&'a str>,
    /// The type of a line pointer, when the line's category is a review.
    review: Option<&'static str>,
}

/// Reads the wiki-links of `line` into `pointers`, and returns their spans (with the
/// `src:` before a citation and the position after it) and whether any is a citation.
fn read_links(
    line: &str,
    context: &LinkContext<'_>,
    anchor_spans: &[Span],
    pointers: &mut Vec<Pointer>,
) -> (Vec<Span>, bool) {
    let bytes = line.as_bytes();
    let mut link_spans: Vec<Span> = Vec::new();
    let mut has_source = false;
    // The first anchor that does not end before the link being read. Links come left
    // to right, so an anchor that ends before one link ends before every later link
    // too, and the anchor after this one starts after it ends.
    let mut next_anchor = 0;
    let mut from = 0;
    while let Some((whole_start, whole_end)) = scan::next_wiki(bytes, from) {
        from = whole_end;
        while next_anchor < anchor_spans.len() && anchor_spans[next_anchor].1 <= whole_start {
            next_anchor += 1;
        }
        if overlaps(anchor_spans.get(next_anchor), whole_start, whole_end)
            || overlaps(link_spans.last(), whole_start, whole_end)
        {
            continue;
        }
        let inner = line.get(whole_start + 2..whole_end - 2).unwrap_or("");
        let (target, to_line_id) = link_target(inner);
        if target.is_empty() {
            continue;
        }
        let mut start = whole_start;
        let mut end = whole_end;
        let mut at = None;
        let type_ = if cited_at(line, whole_start) {
            start -= 4;
            has_source = true;
            if let Some((at_start, at_end)) = scan::citation_at(line, whole_end) {
                at = line.get(at_start..at_end).map(str::to_string);
                end = at_end;
            }
            "src"
        } else if context.relation.is_some() && pointers.is_empty() {
            context.relation.unwrap_or("mentions")
        } else if context.review.is_some() && to_line_id.is_some() {
            context.review.unwrap_or("mentions")
        } else {
            "mentions"
        };
        link_spans.push((start, end));
        pointers.push(Pointer {
            line: context.line_no,
            ord: count_u32(pointers.len()),
            type_: type_.to_string(),
            target: target.to_string(),
            to_line_id: to_line_id.map(str::to_string),
            at,
        });
    }
    (link_spans, has_source)
}

/// The text of an observation line from `text_start`, with the spans blanked, so that
/// nothing inside an anchor or a link reads as a token. Offsets from `text_start` stay
/// the same.
fn masked_text(
    line: &str,
    text_start: usize,
    anchor_spans: &[Span],
    link_spans: &[Span],
) -> String {
    let mut masked = line.as_bytes().to_vec();
    for spans in [anchor_spans, link_spans] {
        for (start, end) in spans {
            let end = (*end).min(masked.len());
            let mut i = *start;
            while i < end {
                masked[i] = b' ';
                i += 1;
            }
        }
    }
    let from = text_start.min(masked.len());
    String::from_utf8_lossy(&masked[from..]).into_owned()
}

/// Reads one line of a derived note that is neither frontmatter nor fenced code.
/// `line_no` is 1-based.
pub fn parse_line(line_no: u32, line: &str, repo_ids: &[&str]) -> ParsedLine {
    let mut out = ParsedLine::default();
    // Cheap exits: most lines of a note hold no token at all.
    let has_link = line.contains("[[");
    let has_anchor = line.contains(SCHEME);
    let head = observation_head(line);
    if !has_link && !has_anchor && head.is_none() {
        return out;
    }

    // Spans that other tokens are not looked for in: anchors and wiki-links. Each list
    // is found left to right and its spans do not overlap, so a new token is compared
    // with one span of each, not with every span before it: a line of n links costs n.
    let anchor_spans = if has_anchor {
        read_anchors(line, repo_ids, &mut out.anchors)
    } else {
        Vec::new()
    };
    let context = LinkContext {
        line_no,
        relation: if head.is_none() {
            relation_head(line)
        } else {
            None
        },
        review: match head {
            Some((category, _)) => review_type(category),
            None => None,
        },
    };
    let (link_spans, has_source) = if has_link {
        read_links(line, &context, &anchor_spans, &mut out.pointers)
    } else {
        (Vec::new(), false)
    };

    let (category, text_start) = match head {
        Some(head) => head,
        None => return out,
    };
    let masked = masked_text(line, text_start, &anchor_spans, &link_spans);
    let unsourced = scan::last_unsourced(&masked);
    out.observation = Some(Observation {
        line: line_no,
        line_id: line_id(line),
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

// ---------------------------------------------------------------------------
// A whole note
// ---------------------------------------------------------------------------

pub(crate) fn parse_note_impl(path: &str, bytes: &[u8], repo_ids: &[&str]) -> ParsedNote {
    let text = String::from_utf8_lossy(bytes);
    parse_text(path, &text, bytes, repo_ids).0
}

/// Parses a note whose bytes were already read as text (lossily, when they are not
/// UTF-8). Also returns the number of lines its frontmatter takes.
pub fn parse_text(path: &str, text: &str, bytes: &[u8], repo_ids: &[&str]) -> (ParsedNote, usize) {
    let lines = split_lines(text);
    let (front, kinds) = classify(&lines);
    let layer = Layer::of_path(path);
    let mut note = ParsedNote {
        title: title_of(path, &front, &lines, &kinds),
        type_: front.text("type"),
        author: front.text("author"),
        layer,
        checksum: sha256(bytes),
        lines: u32::try_from(count_lines(bytes)).unwrap_or(u32::MAX),
        observations: Vec::new(),
        pointers: Vec::new(),
        anchors: Vec::new(),
    };
    if layer == Layer::Source {
        return (note, front.lines);
    }
    for (i, line) in lines.iter().enumerate() {
        if kinds.get(i) != Some(&LineKind::Text) {
            continue;
        }
        let line_no = match u32::try_from(i + 1) {
            Ok(line_no) => line_no,
            Err(_) => break,
        };
        let parsed = parse_line(line_no, line, repo_ids);
        if let Some(observation) = parsed.observation {
            note.observations.push(observation);
        }
        for pointer in parsed.pointers {
            note.pointers.push(pointer);
        }
        let mut ord = 0u32;
        for anchor in parsed.anchors {
            note.anchors.push((line_no, ord, anchor));
            ord = ord.saturating_add(1);
        }
    }
    (note, front.lines)
}

// ---------------------------------------------------------------------------
// Canonical rendering
// ---------------------------------------------------------------------------

/// One observation to write, already validated.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RenderObservation<'a> {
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
pub fn render_observation(o: &RenderObservation<'_>) -> String {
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
        if let Some(at) = at {
            if at.starts_with("p.") {
                out.push_str(&format!(" {at}"));
            } else {
                out.push_str(&format!(" @{at}"));
            }
        }
    }
    if let Some(place) = o.unsourced {
        out.push_str(&format!(" (unsourced - owner fiat, {place})"));
    }
    out.push_str(&format!(" ({})", o.date));
    out
}

/// The canonical relation line.
pub fn render_relation(type_: &str, target: &str) -> String {
    format!("- {type_} [[{target}]]")
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::{Fragment, Stamp};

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
            assert_eq!(note.lines as u64, count_lines(&bytes));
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
                count_lines(text.as_bytes()),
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
