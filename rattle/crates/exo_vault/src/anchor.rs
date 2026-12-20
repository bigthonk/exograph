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
//! reads the `anchor` argument of `read` with [`parse`].
//!
//! Percent-encoding, as the contract states it: whitespace and `%` are encoded
//! everywhere, and `#` inside the repository id and the path. Nothing else is. A
//! character is encoded as the bytes of its UTF-8 form, each as `%` and two uppercase
//! hex digits.

use crate::ids::Oid;
use crate::model::{Anchor, CodeLoc, Fragment};
use crate::text::{find_bytes, find_whitespace};

/// The scheme every anchor starts with.
pub const SCHEME: &str = "code://";

/// The fewest hex digits a commit may have when an anchor is read.
const MIN_COMMIT_DIGITS: usize = 7;
/// The most: a full SHA-256 id.
const MAX_COMMIT_DIGITS: usize = 64;

const UPPER_HEX: &[u8; 16] = b"0123456789ABCDEF";

fn encode_into(text: &str, encode_hash: bool, out: &mut String) {
    for ch in text.chars() {
        if ch.is_whitespace() || ch == '%' || (encode_hash && ch == '#') {
            let mut buffer = [0u8; 4];
            let encoded = ch.encode_utf8(&mut buffer);
            for byte in encoded.as_bytes() {
                out.push('%');
                out.push(UPPER_HEX[(byte >> 4) as usize] as char);
                out.push(UPPER_HEX[(byte & 0x0f) as usize] as char);
            }
        } else {
            out.push(ch);
        }
    }
}

/// The value of a hex digit in either case.
fn hex_digit(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

/// The byte that the escape at `i` of `bytes` stands for, when `bytes[i]` is a `%`
/// followed by two hex digits and at least one more byte. (An escape that ends the text
/// stands for itself; an anchor's text never ends with one, since the commit follows.)
fn escape_at(bytes: &[u8], i: usize) -> Option<u8> {
    if bytes[i] != b'%' || i + 2 >= bytes.len() {
        return None;
    }
    let high = hex_digit(bytes[i + 1])?;
    let low = hex_digit(bytes[i + 2])?;
    Some(high * 16 + low)
}

/// Reverses [`encode_into`]. A `%` that is not followed by two hex digits stands for
/// itself. `None` when the decoded bytes are not UTF-8.
fn decode(text: &str) -> Option<String> {
    String::from_utf8(decode_bytes(text)).ok()
}

/// The bytes [`decode`] reads `text` as.
fn decode_bytes(text: &str) -> Vec<u8> {
    let bytes = text.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        match escape_at(bytes, i) {
            Some(byte) => {
                out.push(byte);
                i += 3;
            }
            None => {
                out.push(bytes[i]);
                i += 1;
            }
        }
    }
    out
}

/// [`decode_bytes`], and for every `#` of `text` (a `#` always stands for itself) its
/// offset in `text` plus `base`, and its offset in the decoded bytes.
fn decode_with_hashes(text: &str, base: usize) -> (Vec<u8>, Vec<(usize, usize)>) {
    let bytes = text.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut hashes = Vec::new();
    let mut i = 0;
    while i < bytes.len() {
        match escape_at(bytes, i) {
            Some(byte) => {
                out.push(byte);
                i += 3;
            }
            None => {
                if bytes[i] == b'#' {
                    hashes.push((base + i, out.len()));
                }
                out.push(bytes[i]);
                i += 1;
            }
        }
    }
    (out, hashes)
}

fn all_digits(s: &str) -> bool {
    if s.is_empty() {
        return false;
    }
    for b in s.as_bytes() {
        if !b.is_ascii_digit() {
            return false;
        }
    }
    true
}

/// The number that a run of ASCII digits spells. `None` when `digits` is empty, holds
/// anything else, or spells more than a `u32` holds.
fn number(digits: &str) -> Option<u32> {
    if !all_digits(digits) {
        return None;
    }
    let mut value = 0u32;
    for b in digits.as_bytes() {
        value = value.checked_mul(10)?.checked_add((b - b'0') as u32)?;
    }
    Some(value)
}

/// `Some((first, last))` when `fragment` has the form of a line span: `L10` or `L10-L42`.
fn line_span(fragment: &str) -> Option<(u32, u32)> {
    let rest = fragment.strip_prefix('L')?;
    match rest.split_once("-L") {
        Some((first, last)) => Some((number(first)?, number(last)?)),
        None => {
            let line = number(rest)?;
            Some((line, line))
        }
    }
}

/// True when `fragment` starts like a line span, whether or not its numbers are usable.
fn looks_like_line_span(fragment: &str) -> bool {
    match fragment.strip_prefix('L') {
        None => false,
        Some(rest) => match rest.split_once("-L") {
            Some((first, last)) => all_digits(first) && all_digits(last),
            None => all_digits(rest),
        },
    }
}

fn write_lines(first: u32, last: u32, out: &mut String) {
    out.push('L');
    out.push_str(&first.to_string());
    if first != last {
        out.push_str("-L");
        out.push_str(&last.to_string());
    }
}

fn write_fragment(fragment: &Fragment, out: &mut String) {
    out.push('#');
    match fragment {
        Fragment::Lines(first, last) => write_lines(*first, *last, out),
        Fragment::Symbol(name) => {
            let mut encoded = String::new();
            encode_into(name, false, &mut encoded);
            // A symbol whose name reads as a line span ("L10") would come back as one.
            // Its first letter is encoded, which a reader undoes after it has decided
            // that the fragment is not a line span.
            if looks_like_line_span(&encoded) {
                out.push_str("%4C");
                out.push_str(encoded.get(1..).unwrap_or(""));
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
            Fragment::Lines(first, last) => {
                let mut out = String::new();
                write_lines(*first, *last, &mut out);
                out
            }
            Fragment::Symbol(name) => name.clone(),
        }
    }

    /// Reads the stored form back: a usable line span is a line span, anything else is
    /// a symbol name. (A symbol that is itself named like a line span, such as `L10`,
    /// therefore reads back as that span: the column has no way to tell them apart.)
    pub fn from_text(text: &str) -> Fragment {
        if let Some((first, last)) = line_span(text) {
            if first >= 1 && first <= last {
                return Fragment::Lines(first, last);
            }
        }
        Fragment::Symbol(text.to_string())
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
    let mut fragment = None;
    if let Some([first, last]) = loc.lines {
        fragment = Some(Fragment::Lines(first, last));
    }
    if let Some(symbol) = &loc.symbol {
        if !symbol.is_empty() {
            fragment = Some(Fragment::Symbol(symbol.clone()));
        }
    }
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

fn is_lower_hex_byte(b: u8) -> bool {
    b.is_ascii_digit() || (b'a'..=b'f').contains(&b)
}

/// The last `@` of `token` that is followed by at least seven lowercase hex digits:
/// its position and the length of the run of digits.
fn commit_marker(token: &str) -> Option<(usize, usize)> {
    let bytes = token.as_bytes();
    let mut at = bytes.len();
    // The run of digits that starts at `at`, the offset last looked at. An `@` is not
    // a digit, so the run after an `@` is the one counted since.
    let mut digits = 0;
    while at > 0 {
        at -= 1;
        if bytes[at] == b'@' {
            if digits >= MIN_COMMIT_DIGITS {
                return Some((at, digits));
            }
            digits = 0;
        } else if is_lower_hex_byte(bytes[at]) {
            digits += 1;
        } else {
            digits = 0;
        }
    }
    None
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
    let token_end = find_whitespace(rest).unwrap_or(rest.len());
    let token = rest.get(..token_end)?;
    let (at, digits) = commit_marker(token)?;
    if digits > MAX_COMMIT_DIGITS {
        return None;
    }
    let body = token.get(..at)?;
    let (location, fragment) = match body.split_once('#') {
        Some((location, fragment)) => (location, Some(fragment)),
        None => (body, None),
    };
    let (repo, repo_known, path) = place_of(location, repo_ids)?;
    let fragment = match fragment {
        None => None,
        Some(raw) => {
            if path.is_empty() {
                return None;
            }
            Some(fragment_of(raw)?)
        }
    };
    let mut raw = String::from(SCHEME);
    raw.push_str(token.get(..at + 1 + digits)?);
    Some(Anchor {
        raw,
        repo,
        repo_known,
        path,
        fragment,
        commit: token.get(at + 1..at + 1 + digits)?.to_string(),
    })
}

/// True when a `/`-separated text has an empty segment: it is empty, starts or ends
/// with `/`, or holds `//`.
fn has_empty_segment(location: &str) -> bool {
    let bytes = location.as_bytes();
    let mut segment_start = true;
    for b in bytes {
        if *b == b'/' {
            if segment_start {
                return true;
            }
            segment_start = true;
        } else {
            segment_start = false;
        }
    }
    segment_start
}

fn without_leading_slashes(s: &str) -> &str {
    s.trim_start_matches('/')
}

/// The repository id, whether it is a configured one, and the path of an anchor, read
/// from the raw text between `code://` and the fragment or the commit. `None` when they
/// are not well-formed.
fn place_of(location: &str, repo_ids: &[&str]) -> Option<(String, bool, String)> {
    let location = decode(location)?;
    if has_empty_segment(&location) {
        return None;
    }

    // The longest configured id that the location starts with, whole segments only,
    // and what follows it.
    let mut known: Option<(&str, &str)> = None;
    for id in repo_ids {
        if id.is_empty() {
            continue;
        }
        if let Some(after) = location.strip_prefix(*id) {
            if after.is_empty() || after.starts_with('/') {
                let longer = match known {
                    Some((best, _)) => id.len() >= best.len(),
                    None => true,
                };
                if longer {
                    known = Some((*id, after));
                }
            }
        }
    }
    match known {
        Some((id, after)) => Some((
            id.to_string(),
            true,
            without_leading_slashes(after).to_string(),
        )),
        None => {
            // The end of the third segment, or of the text when it has fewer.
            let bytes = location.as_bytes();
            let mut end = bytes.len();
            let mut slashes = 0;
            for (i, b) in bytes.iter().enumerate() {
                if *b == b'/' {
                    slashes += 1;
                    if slashes == 3 {
                        end = i;
                        break;
                    }
                }
            }
            let repo = location.get(..end)?;
            if repo.is_empty() {
                return None;
            }
            Some((
                repo.to_string(),
                false,
                without_leading_slashes(location.get(end..)?).to_string(),
            ))
        }
    }
}

/// The fragment of an anchor whose path is not empty, read from the raw text between
/// the `#` and the commit. `None` when it is not well-formed.
fn fragment_of(raw: &str) -> Option<Fragment> {
    if raw.is_empty() {
        return None;
    }
    if looks_like_line_span(raw) {
        let (first, last) = line_span(raw)?;
        if first == 0 || first > last {
            return None;
        }
        return Some(Fragment::Lines(first, last));
    }
    Some(Fragment::Symbol(decode(raw)?))
}

/// Reads the anchors of one line, at the `code://` positions its caller asks about, in
/// increasing order. [`LineAnchors::at`] answers what [`parse`] answers for the text from
/// that position, but what the answers have in common is found once: where the token
/// ends, its commit, the next `#` and `//`, and what the fragments ending at the commit
/// decode to. Calling [`parse`] at every `code://` reads the rest of the token each
/// time, so a token of n of them costs n times its length; this costs about its length.
pub struct LineAnchors<'a> {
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

/// The length that the first byte of a UTF-8 character announces; 0 for a byte that
/// starts none.
fn announced_len(first: u8) -> usize {
    match first {
        0x00..=0x7f => 1,
        0xc2..=0xdf => 2,
        0xe0..=0xef => 3,
        0xf0..=0xf4 => 4,
        _ => 0,
    }
}

impl Fragments {
    /// Reads the fragments of `line[from..at]`, where `line[from - 1]` is a `#` and
    /// `at` is the token's commit marker.
    fn read(line: &str, from: usize, at: usize) -> Option<Fragments> {
        let raw = line.get(from..at)?.as_bytes();
        let mut plain_from = from;
        let mut i = raw.len();
        while i > 0 {
            let b = raw[i - 1];
            if !(b.is_ascii_digit() || b == b'L' || b == b'-') {
                plain_from = from + i;
                break;
            }
            i -= 1;
        }
        let (decoded, hashes) = decode_with_hashes(line.get(from - 1..at)?, from - 1);
        let mut utf8_from = vec![false; decoded.len() + 1];
        utf8_from[decoded.len()] = true;
        let mut j = decoded.len();
        while j > 0 {
            j -= 1;
            let len = announced_len(decoded[j]);
            utf8_from[j] = len > 0
                && j + len <= decoded.len()
                && std::str::from_utf8(&decoded[j..j + len]).is_ok()
                && utf8_from[j + len];
        }
        Some(Fragments {
            plain_from,
            hashes,
            utf8_from,
        })
    }

    /// Whether the fragment that starts after the `#` at `hash` decodes to UTF-8, when
    /// that `#` is one of these fragments'.
    fn is_utf8_after(&self, hash: usize) -> Option<bool> {
        let mut low = 0usize;
        let mut high = self.hashes.len();
        while low < high {
            let middle = low + (high - low) / 2;
            let (offset, decoded_offset) = self.hashes[middle];
            if offset < hash {
                low = middle + 1;
            } else if offset > hash {
                high = middle;
            } else {
                return self.utf8_from.get(decoded_offset + 1).copied();
            }
        }
        None
    }
}

impl<'a> LineAnchors<'a> {
    pub fn new(line: &'a str, repo_ids: &'a [&'a str]) -> Self {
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
    /// the call before. `None` also when `pos` is not an offset of the line.
    pub fn at(&mut self, pos: usize) -> Option<Anchor> {
        let line = self.line;
        if !line.get(pos..)?.starts_with(SCHEME) {
            return None;
        }
        let start = pos + SCHEME.len();
        if start > self.token_end {
            // A new token: the last one ended before this one starts.
            let rest = line.get(start..)?;
            self.token_end = start + find_whitespace(rest).unwrap_or(rest.len());
            self.marker = match commit_marker(line.get(start..self.token_end)?) {
                Some((at, digits)) => Some((start + at, digits)),
                None => None,
            };
            self.fragments = None;
        }
        // The last marker of the token from an earlier start is the last of this one
        // when it comes after this start, and this one has none when it does not.
        let (at, digits) = self.marker?;
        if at < start {
            return None;
        }
        if digits > MAX_COMMIT_DIGITS {
            return None;
        }
        let token_bytes = line.as_bytes().get(..self.token_end)?;
        if self.hash < start {
            self.hash = find_bytes(token_bytes, b"#", start).unwrap_or(self.token_end);
        }
        if self.slashes < start {
            self.slashes = find_bytes(token_bytes, b"//", start).unwrap_or(self.token_end);
        }
        let location_end = self.hash.min(at);
        // A `//` stands for itself when decoded, so it makes an empty segment. This also
        // keeps the location read below shorter than the gap to the next `code://`.
        if self.slashes + 2 <= location_end {
            return None;
        }
        let (repo, repo_known, path) = place_of(line.get(start..location_end)?, self.repo_ids)?;
        let fragment = if self.hash < at {
            if path.is_empty() {
                return None;
            }
            Some(self.fragment(self.hash + 1, at)?)
        } else {
            None
        };
        let mut raw = String::from(SCHEME);
        raw.push_str(line.get(start..at + 1 + digits)?);
        Some(Anchor {
            raw,
            repo,
            repo_known,
            path,
            fragment,
            commit: line.get(at + 1..at + 1 + digits)?.to_string(),
        })
    }

    /// [`fragment_of`] the text from `from`, just after a `#`, to the commit at `at`.
    fn fragment(&mut self, from: usize, at: usize) -> Option<Fragment> {
        let raw = self.line.get(from..at)?;
        if raw.is_empty() {
            return None;
        }
        if self.fragments.is_none() {
            self.fragments = Some(Fragments::read(self.line, from, at)?);
        }
        let fragments = self.fragments.as_ref()?;
        if from >= fragments.plain_from {
            // It may be a line span: read it as `parse` does, which costs no more than
            // the run, and only one fragment of a token can start inside it.
            return fragment_of(raw);
        }
        // Not a line span, so a symbol when its decoded bytes are UTF-8.
        match fragments.is_utf8_after(from - 1) {
            Some(true) => Some(Fragment::Symbol(decode(raw)?)),
            Some(false) => None,
            None => fragment_of(raw),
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

    // ---- cases the reference does not have ----

    /// What a reader may rely on: a parsed anchor's parts cannot lead outside the
    /// repository's tree by an empty segment, and its text is the start of what was
    /// read.
    fn check_parsed(text: &str, anchor: &Anchor) {
        assert!(text.starts_with(&anchor.raw), "{text:?}");
        assert!(anchor.raw.starts_with(SCHEME));
        assert!(anchor.raw.ends_with(&format!("@{}", anchor.commit)));
        assert!((7..=64).contains(&anchor.commit.len()));
        assert!(exo_hash::is_lower_hex(&anchor.commit));
        assert!(!anchor.repo.is_empty());
        assert!(!anchor.repo.starts_with('/') && !anchor.repo.ends_with('/'));
        assert!(!anchor.path.starts_with('/') && !anchor.path.ends_with('/'));
        assert!(!anchor.repo.contains("//") && !anchor.path.contains("//"));
        if anchor.path.is_empty() {
            assert_eq!(anchor.fragment, None);
        }
        match &anchor.fragment {
            Some(Fragment::Lines(first, last)) => assert!(*first >= 1 && first <= last),
            Some(Fragment::Symbol(name)) => assert!(!name.is_empty()),
            None => {}
        }
        // The canonical form reads back as the same anchor.
        let canonical = format_anchor(anchor);
        let again = parse(&canonical, &[anchor.repo.as_str()]).unwrap();
        assert_eq!(again.raw, canonical);
        assert_eq!(
            (&again.repo, &again.path, &again.fragment, &again.commit),
            (&anchor.repo, &anchor.path, &anchor.fragment, &anchor.commit),
            "{text:?}"
        );
    }

    #[test]
    fn hostile_anchors_never_panic_and_never_break_the_rules() {
        let commit = "@4f2a9c0d";
        let bodies = [
            "",
            "/",
            "//",
            "a",
            "a/",
            "/a",
            "a//b",
            "a/b/c/",
            "a/b/c//d",
            "%2F",
            "%2f/%2F/x",
            "a/b/c/%2F",
            "a/b/c/..",
            "a/b/c/../../../etc/passwd",
            "../../x",
            "./.",
            "a/b/c/d#",
            "a/b/c/d##",
            "a/b/c/d#%",
            "a/b/c/d#%4",
            "a/b/c/d#%4C",
            "a/b/c/d#%4C1",
            "a/b/c/d#L",
            "a/b/c/d#L-L",
            "a/b/c/d#L1-L",
            "a/b/c/d#L1-L2-L3",
            "a/b/c/d#L4294967295",
            "a/b/c/d#L4294967296",
            "a/b/c/d#L4294967295-L4294967296",
            "a/b/c/d#L00000000000000000001",
            "a/b/c/d#L1#L2",
            "a/b/c/d#%FF",
            "a/b/c/d#%F0%9F%98",
            "a/b/c/d#%F0%9F%98%80",
            "a/b/c/d#%ED%A0%80",
            "a/b/c/d#%C0%80",
            "a/b/c/%00",
            "a/b/c/%0A",
            "a/b/%20/c",
            "%20/b/c",
            "a/b/c/d@",
            "a/b/c/d@@",
            "@@@",
            "#@",
            "é/ü/日/本#語",
            "\u{feff}/b/c",
            "a/b/c/d%",
            "a/b/c/d%4",
            "a/b/c/%%%%",
        ];
        let repo_sets: [&[&str]; 4] = [&[], &["a/b"], &["a", "a/b", "a/b/c", ""], &["é/ü", "%20/b"]];
        for body in bodies {
            for tail in ["", ")", "@1234567", "x", "@", "#f", " more"] {
                let text = format!("code://{body}{commit}{tail}");
                for repos in repo_sets {
                    let parsed = parse(&text, repos);
                    if let Some(anchor) = &parsed {
                        check_parsed(&text, anchor);
                    }
                    let line = format!("x {text}");
                    assert_eq!(LineAnchors::new(&line, repos).at(2), parsed, "{text:?}");
                }
            }
        }
        // A path may hold `..`: it is a name here, and the reader of the repository
        // decides what it means. It cannot hold an empty segment or start with `/`.
        let dots = parse("code://a/b/c/../x@4f2a9c0d", &[]).unwrap();
        assert_eq!(dots.path, "../x");
        assert_eq!(parse("code://a/b/c/%2Fetc@4f2a9c0d", &[]), None);
        // An encoded slash is a slash once decoded, so it separates segments.
        let encoded = parse("code://a%2Fb%2Fc%2Fd@4f2a9c0d", &[]).unwrap();
        assert_eq!((encoded.repo.as_str(), encoded.path.as_str()), ("a/b/c", "d"));
        assert_eq!(format_anchor(&encoded), "code://a/b/c/d@4f2a9c0d");
    }

    #[test]
    fn the_line_reader_refuses_offsets_that_are_not_the_line_s() {
        let line = "é code://a/b/c/d@4f2a9c0d";
        let mut reader = LineAnchors::new(line, &[]);
        assert_eq!(reader.at(1), None, "inside a character");
        assert_eq!(reader.at(0), None);
        assert!(reader.at(3).is_some());
        assert_eq!(reader.at(line.len()), None);
        assert_eq!(reader.at(line.len() + 1), None);
        assert_eq!(reader.at(usize::MAX - 3), None);
    }

    #[test]
    fn a_long_token_of_many_schemes() {
        let line = format!("{}@4f2a9c0d", "code://a/b#".repeat(2_000));
        let mut reader = LineAnchors::new(&line, &[]);
        let mut found = 0;
        let mut pos = 0;
        while let Some(at) = find_bytes(line.as_bytes(), b"code://", pos) {
            if reader.at(at).is_some() {
                found += 1;
            }
            pos = at + 1;
        }
        assert_eq!(found, 0, "`a/b` is a repository with no path, so no fragment");
        let line = format!("{}@4f2a9c0d", "code://a/b/c/d#".repeat(2_000));
        let mut reader = LineAnchors::new(&line, &[]);
        let mut pos = 0;
        while let Some(at) = find_bytes(line.as_bytes(), b"code://", pos) {
            if reader.at(at).is_some() {
                found += 1;
            }
            pos = at + 1;
        }
        // All but the last, whose fragment is empty. An earlier one reads the rest of
        // the token as a symbol name; `//` is allowed in a fragment.
        assert_eq!(found, 1_999);
    }
}
