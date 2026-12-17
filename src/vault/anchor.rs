//! `code://` anchors (contract 4.3): writing the canonical form, and reading one back.
//!
//! ```text
//! code://<repository id>/<path>[#<fragment>]@<commit>      a file, a symbol or a line span
//! code://<repository id>@<commit>                          a whole commit
//! ```
//!
//! This is the one implementation of the rule. The vault reads anchors out of note
//! lines and out of the write log with [`parse`]; the server writes them into the
//! read-set of every write (contract 5.2) with [`format_loc`] and [`format_commit`], and
//! reads the `anchor` argument of `read` with [`parse`]. `crate::mcp::anchor` is this
//! module under another name.
//!
//! Percent-encoding, as the contract states it: whitespace and `%` are encoded
//! everywhere, and `#` inside the repository id and the path. Nothing else is. A
//! character is encoded as the bytes of its UTF-8 form, each as `%` and two uppercase
//! hex digits.

use std::fmt::Write as _;

use super::{Anchor, Fragment};
use crate::mcp::types::CodeLoc;
use crate::util::Oid;

/// The scheme every anchor starts with.
pub const SCHEME: &str = "code://";

/// The fewest hex digits a commit may have when an anchor is read.
const MIN_COMMIT_DIGITS: usize = 7;
/// The most: a full SHA-256 id.
const MAX_COMMIT_DIGITS: usize = 64;

fn encode_into(text: &str, encode_hash: bool, out: &mut String) {
    for ch in text.chars() {
        if ch.is_whitespace() || ch == '%' || (encode_hash && ch == '#') {
            let mut buffer = [0u8; 4];
            for byte in ch.encode_utf8(&mut buffer).bytes() {
                let _ = write!(out, "%{byte:02X}");
            }
        } else {
            out.push(ch);
        }
    }
}

/// Reverses [`encode_into`]. A `%` that is not followed by two hex digits stands for
/// itself. `None` when the decoded bytes are not UTF-8.
fn decode(text: &str) -> Option<String> {
    String::from_utf8(decode_bytes(text, |_, _| {})).ok()
}

/// The bytes [`decode`] reads `text` as. `literal` is told, for every byte that stands
/// for itself, its offset in `text` and in the output.
fn decode_bytes(text: &str, mut literal: impl FnMut(usize, usize)) -> Vec<u8> {
    let bytes = text.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    let hex = |b: u8| (b as char).to_digit(16).map(|d| d as u8);
    while i < bytes.len() {
        if bytes[i] == b'%'
            && i + 2 < bytes.len()
            && let (Some(high), Some(low)) = (hex(bytes[i + 1]), hex(bytes[i + 2]))
        {
            out.push(high * 16 + low);
            i += 3;
        } else {
            literal(i, out.len());
            out.push(bytes[i]);
            i += 1;
        }
    }
    out
}

/// `Some((first, last))` when `fragment` has the form of a line span: `L10` or `L10-L42`.
fn line_span(fragment: &str) -> Option<(u32, u32)> {
    let number = |digits: &str| {
        (!digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()))
            .then(|| digits.parse::<u32>().ok())
            .flatten()
    };
    let rest = fragment.strip_prefix('L')?;
    match rest.split_once("-L") {
        Some((first, last)) => Some((number(first)?, number(last)?)),
        None => number(rest).map(|line| (line, line)),
    }
}

/// True when `fragment` starts like a line span, whether or not its numbers are usable.
fn looks_like_line_span(fragment: &str) -> bool {
    let digits = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
    match fragment.strip_prefix('L') {
        None => false,
        Some(rest) => match rest.split_once("-L") {
            Some((first, last)) => digits(first) && digits(last),
            None => digits(rest),
        },
    }
}

fn write_fragment(fragment: &Fragment, out: &mut String) {
    out.push('#');
    match fragment {
        Fragment::Lines(first, last) if first == last => {
            let _ = write!(out, "L{first}");
        }
        Fragment::Lines(first, last) => {
            let _ = write!(out, "L{first}-L{last}");
        }
        Fragment::Symbol(name) => {
            let mut encoded = String::new();
            encode_into(name, false, &mut encoded);
            // A symbol whose name reads as a line span ("L10") would come back as one.
            // Its first letter is encoded, which a reader undoes after it has decided
            // that the fragment is not a line span.
            if looks_like_line_span(&encoded) {
                out.push_str("%4C");
                out.push_str(&encoded[1..]);
            } else {
                out.push_str(&encoded);
            }
        }
    }
}

impl Fragment {
    /// The fragment as `link.fragment` stores it: `L10-L42`, `L10`, or the qualified
    /// name, not encoded.
    pub fn as_text(&self) -> String {
        match self {
            Fragment::Lines(first, last) if first == last => format!("L{first}"),
            Fragment::Lines(first, last) => format!("L{first}-L{last}"),
            Fragment::Symbol(name) => name.clone(),
        }
    }

    /// Reads the stored form back: a usable line span is a line span, anything else is
    /// a symbol name. (A symbol that is itself named like a line span, such as `L10`,
    /// therefore reads back as that span: the column has no way to tell them apart.)
    pub fn from_text(text: &str) -> Fragment {
        match line_span(text) {
            Some((first, last)) if first >= 1 && first <= last => Fragment::Lines(first, last),
            _ => Fragment::Symbol(text.to_string()),
        }
    }
}

/// The canonical anchor from its parts, with the commit as text (it may be an
/// abbreviation someone wrote). An empty `path` gives a whole-commit anchor, which has
/// no fragment.
pub fn format_parts(repo: &str, path: &str, fragment: Option<&Fragment>, commit: &str) -> String {
    let mut out = String::from(SCHEME);
    encode_into(repo, true, &mut out);
    if !path.is_empty() {
        out.push('/');
        encode_into(path, true, &mut out);
        if let Some(fragment) = fragment {
            write_fragment(fragment, &mut out);
        }
    }
    out.push('@');
    out.push_str(commit);
    out
}

/// The canonical anchor of a file, a symbol or a line span at a commit.
pub fn format_code(repo: &str, path: &str, fragment: Option<&Fragment>, commit: &Oid) -> String {
    format_parts(repo, path, fragment, &commit.to_hex())
}

/// The canonical anchor of a whole commit: `code://<repository id>@<commit>`.
pub fn format_commit(repo: &str, commit: &Oid) -> String {
    format_parts(repo, "", None, &commit.to_hex())
}

/// The canonical anchor of a location a tool served, at the granularity it was served
/// (contract 5.2): the symbol when the location names one, else the line span when it
/// has one, else the file.
pub fn format_loc(loc: &CodeLoc) -> String {
    let fragment = match (&loc.symbol, loc.lines) {
        (Some(symbol), _) if !symbol.is_empty() => Some(Fragment::Symbol(symbol.clone())),
        (_, Some([first, last])) => Some(Fragment::Lines(first, last)),
        _ => None,
    };
    format_code(&loc.repo, &loc.path, fragment.as_ref(), &loc.commit)
}

/// The canonical text of a parsed anchor, with the commit as it was written.
pub fn format_anchor(anchor: &Anchor) -> String {
    format_parts(
        &anchor.repo,
        &anchor.path,
        anchor.fragment.as_ref(),
        &anchor.commit,
    )
}

/// The last `@` of `token` that is followed by at least seven lowercase hex digits:
/// its position and the length of the run of digits.
fn commit_marker(token: &str) -> Option<(usize, usize)> {
    token.rmatch_indices('@').find_map(|(at, _)| {
        let digits = token[at + 1..]
            .bytes()
            .take_while(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(b))
            .count();
        (digits >= MIN_COMMIT_DIGITS).then_some((at, digits))
    })
}

/// Reads one anchor from the start of `text` (contract 4.3). `repo_ids` are the
/// configured repository ids.
///
/// The anchor's token ends at the first whitespace. Inside it the commit is the run of
/// hex digits after the last `@` that is followed by at least seven of them, and the
/// anchor ends with that run, so a `)` or `.` after it is not part of the anchor. The
/// fragment starts at the first `#`. The repository id is the longest configured id that
/// the rest starts with, whole segments only; when none does, the first three segments
/// are taken and [`Anchor::repo_known`] is false.
///
/// `None` when `text` does not start with a well-formed anchor: no `code://`, no commit,
/// a commit longer than 64 digits, an empty segment in the repository id or the path
/// (`a//b`, or a `/` with no path after it), a fragment without a path, an empty
/// fragment, a line span whose first line is 0 or after its last, or bytes that are not
/// UTF-8 once decoded. A fragment that has the form of a line span is one: a symbol
/// whose name has that form is written with its first letter encoded (`%4C10`).
pub fn parse(text: &str, repo_ids: &[&str]) -> Option<Anchor> {
    let rest = text.strip_prefix(SCHEME)?;
    let token_end = rest.find(char::is_whitespace).unwrap_or(rest.len());
    let token = &rest[..token_end];
    let (at, digits) = commit_marker(token)?;
    if digits > MAX_COMMIT_DIGITS {
        return None;
    }
    let body = &token[..at];
    let (location, fragment) = match body.split_once('#') {
        Some((location, fragment)) => (location, Some(fragment)),
        None => (body, None),
    };
    let (repo, repo_known, path) = place_of(location, repo_ids)?;
    let fragment = match fragment {
        None => None,
        Some(_) if path.is_empty() => return None,
        Some(raw) => Some(fragment_of(raw)?),
    };
    Some(Anchor {
        raw: format!("{SCHEME}{}", &token[..at + 1 + digits]),
        repo,
        repo_known,
        path,
        fragment,
        commit: token[at + 1..at + 1 + digits].to_string(),
    })
}

/// The repository id, whether it is a configured one, and the path of an anchor, read
/// from the raw text between `code://` and the fragment or the commit. `None` when they
/// are not well-formed.
fn place_of(location: &str, repo_ids: &[&str]) -> Option<(String, bool, String)> {
    let location = decode(location)?;
    if location.is_empty() || location.split('/').any(str::is_empty) {
        return None;
    }

    let known = repo_ids
        .iter()
        .filter(|id| {
            !id.is_empty()
                && location
                    .strip_prefix(**id)
                    .is_some_and(|after| after.is_empty() || after.starts_with('/'))
        })
        .max_by_key(|id| id.len());
    let (repo, path) = match known {
        Some(id) => (
            (*id).to_string(),
            location[id.len()..].trim_start_matches('/').to_string(),
        ),
        None => {
            // The end of the third segment, or of the text when it has fewer.
            let end = location
                .match_indices('/')
                .nth(2)
                .map_or(location.len(), |(i, _)| i);
            (
                location[..end].to_string(),
                location[end..].trim_start_matches('/').to_string(),
            )
        }
    };
    if repo.is_empty() {
        return None;
    }
    Some((repo, known.is_some(), path))
}

/// The fragment of an anchor whose path is not empty, read from the raw text between
/// the `#` and the commit. `None` when it is not well-formed.
fn fragment_of(raw: &str) -> Option<Fragment> {
    match raw {
        "" => None,
        raw if looks_like_line_span(raw) => {
            let (first, last) = line_span(raw)?;
            if first == 0 || first > last {
                return None;
            }
            Some(Fragment::Lines(first, last))
        }
        raw => Some(Fragment::Symbol(decode(raw)?)),
    }
}

/// Reads the anchors of one line, at the `code://` positions its caller asks about, in
/// increasing order. [`LineAnchors::at`] answers what [`parse`] answers for the text from
/// that position, but what the answers have in common is found once: where the token
/// ends, its commit, the next `#` and `//`, and what the fragments ending at the commit
/// decode to. Calling [`parse`] at every `code://` reads the rest of the token each
/// time, so a token of n of them costs n times its length; this costs about its length.
pub(crate) struct LineAnchors<'a> {
    line: &'a str,
    repo_ids: &'a [&'a str],
    /// The end of the token last read (its first whitespace, or the end of the line),
    /// and its commit marker as [`commit_marker`] finds it, at offsets in the line.
    token_end: usize,
    marker: Option<(usize, usize)>,
    /// The first `#` and the first `//` at or after where they were last looked for,
    /// within the token; the token's end when it has none.
    hash: usize,
    slashes: usize,
    /// What fragments ending at the token's commit read as, once one is asked for.
    fragments: Option<Fragments>,
}

/// The fragments of one token: those that end at its commit and start after a `#` at or
/// after the first one asked about.
struct Fragments {
    /// Where the run of `0`-`9`, `L` and `-` that ends at the commit starts. Only a
    /// fragment inside it can have the form of a line span.
    plain_from: usize,
    /// Each `#` of the fragments, in order: its offset in the line and in the decoded
    /// bytes. A `#` always stands for itself, so the decoded bytes of a fragment that
    /// starts after it are those after its own.
    hashes: Vec<(usize, usize)>,
    /// For each offset in the decoded bytes, and their end, whether the bytes from there
    /// to the end are UTF-8.
    utf8_from: Vec<bool>,
}

impl<'a> LineAnchors<'a> {
    pub(crate) fn new(line: &'a str, repo_ids: &'a [&'a str]) -> Self {
        LineAnchors {
            line,
            repo_ids,
            token_end: 0,
            marker: None,
            hash: 0,
            slashes: 0,
            fragments: None,
        }
    }

    /// The anchor that starts at `pos`, where the line holds `code://`: what
    /// [`parse`]`(&line[pos..])` answers. Each call must ask about a later position than
    /// the call before.
    pub(crate) fn at(&mut self, pos: usize) -> Option<Anchor> {
        let line = self.line;
        if !line[pos..].starts_with(SCHEME) {
            return None;
        }
        let start = pos + SCHEME.len();
        if start > self.token_end {
            // A new token: the last one ended before this one starts.
            let rest = &line[start..];
            self.token_end = start + rest.find(char::is_whitespace).unwrap_or(rest.len());
            self.marker = commit_marker(&line[start..self.token_end])
                .map(|(at, digits)| (start + at, digits));
            self.fragments = None;
        }
        // The last marker of the token from an earlier start is the last of this one
        // when it comes after this start, and this one has none when it does not.
        let (at, digits) = self.marker.filter(|(at, _)| *at >= start)?;
        if digits > MAX_COMMIT_DIGITS {
            return None;
        }
        let token = &line[start..self.token_end];
        if self.hash < start {
            self.hash = start + token.find('#').unwrap_or(token.len());
        }
        if self.slashes < start {
            self.slashes = start + token.find("//").unwrap_or(token.len());
        }
        let location_end = self.hash.min(at);
        // A `//` stands for itself when decoded, so it makes an empty segment. This also
        // keeps the location read below shorter than the gap to the next `code://`.
        if self.slashes + 2 <= location_end {
            return None;
        }
        let (repo, repo_known, path) = place_of(&line[start..location_end], self.repo_ids)?;
        let fragment = if self.hash < at {
            if path.is_empty() {
                return None;
            }
            Some(self.fragment(self.hash + 1, at)?)
        } else {
            None
        };
        Some(Anchor {
            raw: format!("{SCHEME}{}", &line[start..at + 1 + digits]),
            repo,
            repo_known,
            path,
            fragment,
            commit: line[at + 1..at + 1 + digits].to_string(),
        })
    }

    /// [`fragment_of`] the text from `from`, just after a `#`, to the commit at `at`.
    fn fragment(&mut self, from: usize, at: usize) -> Option<Fragment> {
        let raw = &self.line[from..at];
        if raw.is_empty() {
            return None;
        }
        let line = self.line;
        let fragments = self.fragments.get_or_insert_with(|| {
            let plain = |b: &u8| b.is_ascii_digit() || *b == b'L' || *b == b'-';
            let plain_from = from
                + raw
                    .as_bytes()
                    .iter()
                    .rposition(|b| !plain(b))
                    .map_or(0, |i| i + 1);
            let mut hashes = Vec::new();
            let decoded = decode_bytes(&line[from - 1..at], |i, j| {
                if line.as_bytes()[from - 1 + i] == b'#' {
                    hashes.push((from - 1 + i, j));
                }
            });
            let mut utf8_from = vec![false; decoded.len() + 1];
            utf8_from[decoded.len()] = true;
            for j in (0..decoded.len()).rev() {
                let len = match decoded[j] {
                    0x00..=0x7f => 1,
                    0xc2..=0xdf => 2,
                    0xe0..=0xef => 3,
                    0xf0..=0xf4 => 4,
                    _ => 0,
                };
                utf8_from[j] = len > 0
                    && j + len <= decoded.len()
                    && std::str::from_utf8(&decoded[j..j + len]).is_ok()
                    && utf8_from[j + len];
            }
            Fragments {
                plain_from,
                hashes,
                utf8_from,
            }
        });
        if from >= fragments.plain_from {
            // It may be a line span: read it as `parse` does, which costs no more than
            // the run, and only one fragment of a token can start inside it.
            return fragment_of(raw);
        }
        // Not a line span, so a symbol when its decoded bytes are UTF-8.
        match fragments
            .hashes
            .binary_search_by_key(&(from - 1), |(h, _)| *h)
        {
            Ok(i) if fragments.utf8_from[fragments.hashes[i].1 + 1] => {
                Some(Fragment::Symbol(decode(raw)?))
            }
            Ok(_) => None,
            Err(_) => fragment_of(raw),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const REPOS: [&str; 3] = [
        "github.com/acme/payments",
        "github.com/acme/payments/vendored",
        "example.test/acme/my repo",
    ];
    const COMMIT: &str = "4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";

    fn oid() -> Oid {
        Oid::from_hex(COMMIT).unwrap()
    }

    #[test]
    fn the_contract_example_is_canonical() {
        let text =
            format!("code://github.com/acme/payments/src/price.rs#PricingClient.price@{COMMIT}");
        let anchor = parse(&text, &REPOS).unwrap();
        assert_eq!(anchor.raw, text);
        assert_eq!(anchor.repo, "github.com/acme/payments");
        assert!(anchor.repo_known);
        assert_eq!(anchor.path, "src/price.rs");
        assert_eq!(
            anchor.fragment,
            Some(Fragment::Symbol("PricingClient.price".into()))
        );
        assert_eq!(anchor.commit, COMMIT);
        assert_eq!(format_anchor(&anchor), text);
        assert_eq!(
            format_code(
                "github.com/acme/payments",
                "src/price.rs",
                Some(&Fragment::Symbol("PricingClient.price".into())),
                &oid()
            ),
            text
        );
        // The whole-commit example of contract 5.2.
        assert_eq!(
            format_commit("github.com/acme/payments", &oid()),
            format!("code://github.com/acme/payments@{COMMIT}")
        );
    }

    #[test]
    fn the_three_granularities_and_a_whole_commit() {
        let file = format_code("github.com/acme/payments", "src/price.rs", None, &oid());
        assert_eq!(
            file,
            format!("code://github.com/acme/payments/src/price.rs@{COMMIT}")
        );
        let parsed = parse(&file, &REPOS).unwrap();
        assert_eq!(parsed.fragment, None);
        assert_eq!(parsed.path, "src/price.rs");

        let span = format_code(
            "github.com/acme/payments",
            "src/price.rs",
            Some(&Fragment::Lines(10, 42)),
            &oid(),
        );
        assert!(span.ends_with(&format!("src/price.rs#L10-L42@{COMMIT}")));
        assert_eq!(
            parse(&span, &REPOS).unwrap().fragment,
            Some(Fragment::Lines(10, 42))
        );
        let line = format_code("r", "a", Some(&Fragment::Lines(7, 7)), &oid());
        assert!(line.contains("#L7@"), "{line}");
        assert_eq!(
            parse(
                &format!("code://github.com/acme/payments/a#L7@{COMMIT}"),
                &REPOS
            )
            .unwrap()
            .fragment,
            Some(Fragment::Lines(7, 7))
        );

        let commit = parse(&format!("code://github.com/acme/payments@{COMMIT}"), &REPOS).unwrap();
        assert_eq!(commit.path, "");
        assert_eq!(commit.fragment, None);
        assert_eq!(commit.repo, "github.com/acme/payments");
        assert_eq!(format_anchor(&commit), commit.raw);
    }

    #[test]
    fn a_served_location_becomes_the_anchor_of_its_granularity() {
        let mut loc = CodeLoc {
            repo: "github.com/acme/payments".into(),
            path: "src/price.rs".into(),
            commit: oid(),
            lines: Some([10, 42]),
            symbol: Some("PricingClient.price".into()),
        };
        assert!(format_loc(&loc).contains("#PricingClient.price@"));
        loc.symbol = None;
        assert!(format_loc(&loc).contains("#L10-L42@"));
        loc.lines = None;
        assert!(format_loc(&loc).ends_with(&format!("src/price.rs@{COMMIT}")));
        loc.symbol = Some(String::new());
        assert!(
            !format_loc(&loc).contains('#'),
            "an empty symbol is no symbol"
        );
    }

    #[test]
    fn whitespace_percent_and_hash_are_encoded() {
        let text = format_code(
            "example.test/acme/my repo",
            "docs/100% done #1.md",
            Some(&Fragment::Symbol("operator #\t%".into())),
            &oid(),
        );
        assert_eq!(
            text,
            format!(
                "code://example.test/acme/my%20repo/docs/100%25%20done%20%231.md#operator%20#%09%25@{COMMIT}"
            )
        );
        assert!(!text.contains(char::is_whitespace));
        let anchor = parse(&text, &REPOS).unwrap();
        assert_eq!(anchor.repo, "example.test/acme/my repo");
        assert!(anchor.repo_known);
        assert_eq!(anchor.path, "docs/100% done #1.md");
        assert_eq!(
            anchor.fragment,
            Some(Fragment::Symbol("operator #\t%".into()))
        );
        assert_eq!(format_anchor(&anchor), text);

        // Other characters stand for themselves, including non-ASCII ones and '@'.
        let plain = format_code("h/o/r", "src/naïve@v2/λ.rs", None, &oid());
        assert_eq!(plain, format!("code://h/o/r/src/naïve@v2/λ.rs@{COMMIT}"));
        assert_eq!(parse(&plain, &[]).unwrap().path, "src/naïve@v2/λ.rs");
        // Non-breaking and other Unicode spaces are whitespace too.
        let nbsp = format_code("h/o/r", "a\u{a0}b", None, &oid());
        assert!(nbsp.contains("a%C2%A0b"), "{nbsp}");
        assert_eq!(parse(&nbsp, &[]).unwrap().path, "a\u{a0}b");
    }

    #[test]
    fn format_and_parse_round_trip() {
        let repos = [
            "github.com/acme/payments",
            "example.test/acme/my repo",
            "h/o/r",
        ];
        let paths = [
            "a.rs",
            "src/deep/er/x.rs",
            "with space/and#hash/100%.txt",
            "trailing@1234567",
            "tab\there",
            "L10",
            "%41 literal",
            "ünï/cödé.md",
        ];
        let symbols = [
            "main",
            "PricingClient.price",
            "operator==",
            "a b",
            "weird#name",
            "at@deadbeef",
            "L10",
            "L10-L42",
            "Lx",
            "100%",
            "%4C10",
            "mod.Type<T, U>.method",
        ];
        let mut fragments: Vec<Option<Fragment>> = vec![
            None,
            Some(Fragment::Lines(1, 1)),
            Some(Fragment::Lines(10, 42)),
            Some(Fragment::Lines(4_000_000, 4_000_001)),
        ];
        fragments.extend(
            symbols
                .iter()
                .map(|s| Some(Fragment::Symbol(s.to_string()))),
        );
        for repo in repos {
            for path in paths {
                for fragment in &fragments {
                    let text = format_code(repo, path, fragment.as_ref(), &oid());
                    assert!(!text.contains(char::is_whitespace), "{text}");
                    let anchor =
                        parse(&text, &repos).unwrap_or_else(|| panic!("{text} does not parse"));
                    assert_eq!(anchor.raw, text);
                    assert_eq!(anchor.repo, repo, "{text}");
                    assert_eq!(anchor.path, path, "{text}");
                    assert_eq!(&anchor.fragment, fragment, "{text}");
                    assert_eq!(anchor.commit, COMMIT);
                    assert_eq!(format_anchor(&anchor), text);
                    // The same anchor inside a sentence ends where its commit ends.
                    let line = format!("{text}). More text @abcdef0123 follows");
                    assert_eq!(parse(&line, &repos).unwrap().raw, text);
                }
            }
            let commit = format_commit(repo, &oid());
            let anchor = parse(&commit, &repos).unwrap();
            assert_eq!((anchor.repo.as_str(), anchor.path.as_str()), (repo, ""));
        }
    }

    #[test]
    fn the_stored_form_of_a_fragment() {
        assert_eq!(Fragment::Lines(7, 7).as_text(), "L7");
        assert_eq!(Fragment::Lines(7, 9).as_text(), "L7-L9");
        assert_eq!(Fragment::Symbol("a.b c".into()).as_text(), "a.b c");
        assert_eq!(Fragment::from_text("L7"), Fragment::Lines(7, 7));
        assert_eq!(Fragment::from_text("L7-L9"), Fragment::Lines(7, 9));
        assert_eq!(Fragment::from_text("a.b"), Fragment::Symbol("a.b".into()));
        for odd in ["L0", "L5-L2", "L5-", "L5-9", "Lines", "L99999999999"] {
            assert_eq!(Fragment::from_text(odd), Fragment::Symbol(odd.into()));
        }
    }

    #[test]
    fn a_fragment_with_the_form_of_a_line_span_is_one() {
        let at = |fragment: &str| {
            parse(
                &format!("code://github.com/acme/payments/a.rs#{fragment}@{COMMIT}"),
                &REPOS,
            )
            .map(|a| a.fragment)
        };
        assert_eq!(at("L7-L7"), Some(Some(Fragment::Lines(7, 7))));
        // The form of a span with numbers no span can have: not an anchor.
        assert_eq!(at("L0"), None);
        assert_eq!(at("L5-L2"), None);
        // Not the form of a span: a symbol name.
        for name in ["L5-", "L5-9", "Lines", "L", "l7"] {
            assert_eq!(
                at(name),
                Some(Some(Fragment::Symbol(name.into()))),
                "{name}"
            );
        }
        // A symbol that is named like a span is written with its first letter encoded.
        assert_eq!(at("%4C7"), Some(Some(Fragment::Symbol("L7".into()))));
    }

    #[test]
    fn format_parts_keeps_the_commit_as_written() {
        assert_eq!(
            format_parts("github.com/acme/payments", "", None, "4f2a9c0"),
            "code://github.com/acme/payments@4f2a9c0"
        );
        assert_eq!(
            format_parts(
                "github.com/acme/payments",
                "",
                Some(&Fragment::Lines(1, 2)),
                "4f2a9c0"
            ),
            "code://github.com/acme/payments@4f2a9c0",
            "a whole commit has no part to name"
        );
        assert_eq!(
            format_parts(
                "github.com/acme/payments",
                "docs/My File#v2%.md",
                Some(&Fragment::Symbol("Outer.inner fn".into())),
                COMMIT
            ),
            format!(
                "code://github.com/acme/payments/docs/My%20File%23v2%25.md#Outer.inner%20fn@{COMMIT}"
            )
        );
    }

    #[test]
    fn the_repository_is_the_longest_configured_prefix() {
        let inner = parse(
            &format!("code://github.com/acme/payments/vendored/lib/a.c@{COMMIT}"),
            &REPOS,
        )
        .unwrap();
        assert_eq!(inner.repo, "github.com/acme/payments/vendored");
        assert_eq!(inner.path, "lib/a.c");
        // A configured id is a prefix only at a segment boundary.
        let other = parse(
            &format!("code://github.com/acme/payments-old/src/a.rs@{COMMIT}"),
            &REPOS,
        )
        .unwrap();
        assert_eq!(other.repo, "github.com/acme/payments-old");
        assert!(!other.repo_known);
        assert_eq!(other.path, "src/a.rs");
        // Unknown repository: the first three segments.
        let unknown = parse(&format!("code://gitlab.com/x/y/z/w.py#f@{COMMIT}"), &REPOS).unwrap();
        assert_eq!(unknown.repo, "gitlab.com/x/y");
        assert!(!unknown.repo_known);
        assert_eq!(unknown.path, "z/w.py");
        // Fewer than three segments: all of them, as a whole-commit anchor.
        let short = parse(&format!("code://localhost/tool@{COMMIT}"), &REPOS).unwrap();
        assert_eq!(short.repo, "localhost/tool");
        assert_eq!(short.path, "");
        assert!(!short.repo_known);
    }

    #[test]
    fn the_commit_is_the_last_run_of_seven_or_more_hex_digits() {
        let short = parse("code://github.com/acme/payments/a.rs@4f2a9c0", &REPOS).unwrap();
        assert_eq!(short.commit, "4f2a9c0");
        // What follows the run is not part of the anchor.
        for tail in [")", ".", ",", "]]", "G", "@x", "\n- next"] {
            let text = format!("code://github.com/acme/payments/a.rs#f@4f2a9c0d{tail}");
            let anchor = parse(&text, &REPOS).unwrap();
            assert_eq!(anchor.commit, "4f2a9c0d", "{tail:?}");
            assert_eq!(
                anchor.raw,
                "code://github.com/acme/payments/a.rs#f@4f2a9c0d"
            );
        }
        // An earlier '@' with hex after it belongs to the path.
        let two = parse(
            &format!("code://github.com/acme/payments/pkg@1234567/a.rs@{COMMIT}"),
            &REPOS,
        )
        .unwrap();
        assert_eq!(two.path, "pkg@1234567/a.rs");
        assert_eq!(two.commit, COMMIT);
        // A scoped package directory, and a mention after the commit.
        let scoped = parse(
            &format!(
                "code://github.com/acme/payments/node_modules/@types/node/index.d.ts@{COMMIT}"
            ),
            &REPOS,
        )
        .unwrap();
        assert_eq!(scoped.path, "node_modules/@types/node/index.d.ts");
        let mention = parse(
            &format!("code://github.com/acme/payments/a.rs@{COMMIT}@alex"),
            &REPOS,
        )
        .unwrap();
        assert_eq!(
            (mention.path.as_str(), mention.commit.as_str()),
            ("a.rs", COMMIT)
        );
        // The run stops at the first character that is not a lowercase hex digit.
        let cut = parse("code://github.com/acme/payments/a.rs@abcdef0123XYZ", &REPOS).unwrap();
        assert_eq!(cut.raw, "code://github.com/acme/payments/a.rs@abcdef0123");
        // A later '@' with too few digits is skipped.
        let skipped = parse(
            "code://github.com/acme/payments/a.rs@4f2a9c0d1e@abc",
            &REPOS,
        )
        .unwrap();
        assert_eq!(skipped.commit, "4f2a9c0d1e");
        // A full SHA-256 id is accepted; one digit more is not an id.
        let long = "a".repeat(64);
        assert_eq!(
            parse(&format!("code://h/o/r/a@{long}"), &[])
                .unwrap()
                .commit,
            long
        );
        assert_eq!(parse(&format!("code://h/o/r/a@{long}a"), &[]), None);
    }

    #[test]
    fn malformed_anchors_are_not_anchors() {
        for text in [
            "",
            "code://",
            "code:/github.com/acme/payments/a.rs@4f2a9c0d",
            "https://github.com/acme/payments/a.rs@4f2a9c0d",
            "code://github.com/acme/payments/a.rs",
            "code://github.com/acme/payments/a.rs@",
            "code://github.com/acme/payments/a.rs@4f2a9c",
            "code://github.com/acme/payments/a.rs@4F2A9C0D",
            "code://@4f2a9c0d",
            "code://github.com/acme/payments#f@4f2a9c0d",
            "code://github.com/acme/payments#L1@4f2a9c0d",
            "code://github.com//payments/a.rs@4f2a9c0d",
            "code://github.com/acme/payments/@4f2a9c0d",
            "code://github.com/acme/payments/src//a.rs@4f2a9c0d",
            "code://github.com/acme/payments/a.rs@main",
            "code://github.com/acme/payments/a.rs#@4f2a9c0d",
            "code://github.com/acme/payments/a.rs#L0@4f2a9c0d",
            "code://github.com/acme/payments/a.rs#L9-L3@4f2a9c0d",
            "code://github.com/acme/payments/a.rs#L99999999999@4f2a9c0d",
            "code://github.com/acme/payments/%FF.rs@4f2a9c0d",
            "code://github.com/acme/payments/a.rs#%C3@4f2a9c0d",
            " code://github.com/acme/payments/a.rs@4f2a9c0d",
            "code:// github.com/acme/payments/a.rs@4f2a9c0d",
        ] {
            assert_eq!(parse(text, &REPOS), None, "{text:?}");
        }
        // A broken escape stands for itself.
        let literal = parse("code://h/o/r/100%zz.txt@4f2a9c0d", &[]).unwrap();
        assert_eq!(literal.path, "100%zz.txt");
        let at_end = parse("code://h/o/r/50%@4f2a9c0d", &[]).unwrap();
        assert_eq!(at_end.path, "50%");
        // Lowercase escapes are read; the canonical form writes them uppercase.
        let lower = parse("code://h/o/r/a%c2%a0b#c%09d@4f2a9c0d", &[]).unwrap();
        assert_eq!(lower.path, "a\u{a0}b");
        assert_eq!(lower.fragment, Some(Fragment::Symbol("c\td".into())));
        assert_eq!(
            format_anchor(&lower),
            "code://h/o/r/a%C2%A0b#c%09d@4f2a9c0d"
        );
    }
}
