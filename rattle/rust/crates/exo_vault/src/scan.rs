//! The tokens of a note line, matched by hand.
//!
//! The reference reads them with seven patterns of the `regex` crate. Each function
//! here matches exactly what one of those patterns matches, with the same choice where
//! a pattern could match in more than one way; the pattern is quoted above it. `DATE`
//! stands for `[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?`.
//!
//! All offsets are bytes. The characters these tokens are made of are ASCII, so a byte
//! comparison is a character comparison, and every offset a function returns is at a
//! character boundary of the text it was given.

use crate::date::NoteDate;
use crate::model::Stamp;
use crate::text::{char_at, find_bytes, has_at};
use crate::word::is_word_char;

fn byte_at(bytes: &[u8], at: usize) -> Option<u8> {
    bytes.get(at).copied()
}

fn is_digit_at(bytes: &[u8], at: usize) -> bool {
    match bytes.get(at) {
        Some(b) => b.is_ascii_digit(),
        None => false,
    }
}

fn two_digits_at(bytes: &[u8], at: usize) -> bool {
    is_digit_at(bytes, at) && is_digit_at(bytes, at + 1)
}

fn is_lower_hex_byte(b: u8) -> bool {
    b.is_ascii_digit() || (b'a'..=b'f').contains(&b)
}

/// The length of the longest `DATE` at `at`: 10, 7 or 4, or 0 when there is none. The
/// shorter forms that also match there are the smaller of these numbers.
fn date_len(bytes: &[u8], at: usize) -> usize {
    if !(two_digits_at(bytes, at) && two_digits_at(bytes, at + 2)) {
        return 0;
    }
    if !(byte_at(bytes, at + 4) == Some(b'-') && two_digits_at(bytes, at + 5)) {
        return 4;
    }
    if !(byte_at(bytes, at + 7) == Some(b'-') && two_digits_at(bytes, at + 8)) {
        return 7;
    }
    10
}

/// The end of the run of ASCII digits that starts at `at`.
fn digits_end(bytes: &[u8], at: usize) -> usize {
    let mut end = at;
    while is_digit_at(bytes, end) {
        end += 1;
    }
    end
}

/// `\b` at `at`, where the character before `at` is a word character: true at the end
/// of the text and before a character that is not in `\w`.
fn word_ends_at(text: &str, at: usize) -> bool {
    match char_at(text, at) {
        Some(c) => !is_word_char(c),
        None => true,
    }
}

/// `(DATE)\b` at `at`: the length of the date. The pattern prefers the longest form and
/// gives a part back when no boundary follows: `2026-06-10x` reads as `2026-06`, since
/// a boundary lies between `6` and `-`.
fn date_then_boundary(text: &str, at: usize) -> Option<usize> {
    let longest = date_len(text.as_bytes(), at);
    for len in [10usize, 7, 4] {
        if len <= longest && word_ends_at(text, at + len) {
            return Some(len);
        }
    }
    None
}

/// The text of `text[from..to]`, or the empty text when the range is not one of the
/// text's (which the callers' offsets rule out).
fn part(text: &str, from: usize, to: usize) -> &str {
    text.get(from..to).unwrap_or("")
}

// ---------------------------------------------------------------------------
// Stamps
// ---------------------------------------------------------------------------

/// One match of the stamp pattern at `start`, where the text holds `(by:`: its end, and
/// the stamp when its date is a real one.
fn stamp_at(text: &str, start: usize) -> Option<(usize, Option<Stamp>)> {
    let bytes = text.as_bytes();
    let name_start = start + 4;
    let first = byte_at(bytes, name_start)?;
    if !(first.is_ascii_lowercase() || first.is_ascii_digit()) {
        return None;
    }
    let mut name_end = name_start + 1;
    while let Some(b) = byte_at(bytes, name_end) {
        if b.is_ascii_alphanumeric() || b == b'-' {
            name_end += 1;
        } else {
            break;
        }
    }
    // `@` cannot be the space the pattern wants next, so an `@` must start an id.
    let mut at = name_end;
    let mut id: Option<(usize, usize)> = None;
    if byte_at(bytes, at) == Some(b'@') {
        for offset in 1..=8 {
            if !is_lower_hex_byte(byte_at(bytes, at + offset)?) {
                return None;
            }
        }
        id = Some((at + 1, at + 9));
        at += 9;
    }
    if byte_at(bytes, at) != Some(b' ') {
        return None;
    }
    let date_start = at + 1;
    let len = date_len(bytes, date_start);
    if len == 0 || byte_at(bytes, date_start + len) != Some(b')') {
        return None;
    }
    let end = date_start + len + 1;
    let stamp = match NoteDate::parse(part(text, date_start, date_start + len)) {
        Some(date) => Some(Stamp {
            name: part(text, name_start, name_end).to_string(),
            author_id: id.map(|(from, to)| part(text, from, to).to_string()),
            date,
        }),
        None => None,
    };
    Some((end, stamp))
}

/// `\(by:([a-z0-9][A-Za-z0-9-]*)(?:@([0-9a-f]{8}))? (DATE)\)`: the last match in `text`
/// whose date is a real one.
pub(crate) fn last_stamp(text: &str) -> Option<Stamp> {
    let bytes = text.as_bytes();
    let mut found = None;
    let mut pos = 0;
    while let Some(start) = find_bytes(bytes, b"(by:", pos) {
        match stamp_at(text, start) {
            Some((end, stamp)) => {
                if stamp.is_some() {
                    found = stamp;
                }
                pos = end;
            }
            None => pos = start + 1,
        }
    }
    found
}

// ---------------------------------------------------------------------------
// The unsourced marker
// ---------------------------------------------------------------------------

const UNSOURCED: &[u8] = b"(unsourced - owner fiat, ";

/// `\(unsourced - owner fiat, ([^)]*)\)`: the place of the last match in `text` whose
/// place is not blank, trimmed. Matches do not overlap: one that starts inside the
/// place of another is part of that place.
pub(crate) fn last_unsourced(text: &str) -> Option<String> {
    let bytes = text.as_bytes();
    let mut found = None;
    let mut pos = 0;
    while let Some(start) = find_bytes(bytes, UNSOURCED, pos) {
        let place_start = start + UNSOURCED.len();
        // Without a `)` after this marker there is none after a later one either.
        let close = match find_bytes(bytes, b")", place_start) {
            Some(close) => close,
            None => break,
        };
        let place = part(text, place_start, close).trim();
        if !place.is_empty() {
            found = Some(place.to_string());
        }
        pos = close + 1;
    }
    found
}

// ---------------------------------------------------------------------------
// @effective
// ---------------------------------------------------------------------------

const EFFECTIVE: &[u8] = b"@effective";

/// A period of validity: its start, and its exclusive end when it has one.
pub(crate) type Effective = (NoteDate, Option<NoteDate>);

/// One match of the pattern at `start`, where the text holds `@effective`: its end,
/// and the period when its dates are real ones.
fn effective_at(text: &str, start: usize) -> Option<(usize, Option<Effective>)> {
    let bytes = text.as_bytes();
    let after = start + EFFECTIVE.len();
    match byte_at(bytes, after) {
        Some(b':') => {
            let from = after + 1;
            let len = date_then_boundary(text, from)?;
            let period = match NoteDate::parse(part(text, from, from + len)) {
                Some(date) => Some((date, None)),
                None => None,
            };
            Some((from + len, period))
        }
        Some(b'[') => {
            let from = after + 1;
            let from_len = date_len(bytes, from);
            if from_len == 0 || byte_at(bytes, from + from_len) != Some(b',') {
                return None;
            }
            let mut to = from + from_len + 1;
            while byte_at(bytes, to) == Some(b' ') || byte_at(bytes, to) == Some(b'\t') {
                to += 1;
            }
            let to_len = date_len(bytes, to);
            if byte_at(bytes, to + to_len) != Some(b')') {
                return None;
            }
            let end = to + to_len + 1;
            let first = NoteDate::parse(part(text, from, from + from_len));
            let period = match first {
                None => None,
                Some(first) => {
                    if to_len == 0 {
                        Some((first, None))
                    } else {
                        match NoteDate::parse(part(text, to, to + to_len)) {
                            Some(last) => Some((first, Some(last))),
                            None => None,
                        }
                    }
                }
            };
            Some((end, period))
        }
        _ => None,
    }
}

/// `@effective(?::(DATE)\b|\[(DATE),[ \t]*(DATE)?\))`: the last match in `text` whose
/// dates are real ones.
pub(crate) fn last_effective(text: &str) -> Option<Effective> {
    let bytes = text.as_bytes();
    let mut found = None;
    let mut pos = 0;
    while let Some(start) = find_bytes(bytes, EFFECTIVE, pos) {
        match effective_at(text, start) {
            Some((end, period)) => {
                if period.is_some() {
                    found = period;
                }
                pos = end;
            }
            None => pos = start + 1,
        }
    }
    found
}

// ---------------------------------------------------------------------------
// The observation date
// ---------------------------------------------------------------------------

/// `\((DATE)\)$`: the date in brackets that `text` ends with, when it is a real one.
/// The caller has trimmed the end of `text`.
pub(crate) fn closing_date(text: &str) -> Option<NoteDate> {
    let bytes = text.as_bytes();
    if bytes.last() != Some(&b')') {
        return None;
    }
    let close = bytes.len() - 1;
    for len in [10usize, 7, 4] {
        // The three forms have different lengths, and at most one of them has its `(`
        // in the right place.
        if close > len && bytes[close - len - 1] == b'(' && date_len(bytes, close - len) == len {
            return NoteDate::parse(part(text, close - len, close));
        }
    }
    None
}

// ---------------------------------------------------------------------------
// Wiki-links
// ---------------------------------------------------------------------------

/// `\[\[([^\[\]]+)\]\]` at `start`: the end of the match. The text inside is
/// `text[start + 2..end - 2]`.
pub(crate) fn wiki_at(bytes: &[u8], start: usize) -> Option<usize> {
    if !has_at(bytes, start, b"[[") {
        return None;
    }
    let mut end = start + 2;
    while let Some(b) = byte_at(bytes, end) {
        if b == b'[' || b == b']' {
            break;
        }
        end += 1;
    }
    if end == start + 2 || !has_at(bytes, end, b"]]") {
        return None;
    }
    Some(end + 2)
}

/// The first match of the wiki-link pattern that starts at or after `from`: its start
/// and its end. Calling this again with `from` set to the end it returned gives the
/// matches of the pattern in the order, and with the gaps, that the reference's
/// `captures_iter` gives them.
pub(crate) fn next_wiki(bytes: &[u8], from: usize) -> Option<(usize, usize)> {
    let mut pos = from;
    while let Some(start) = find_bytes(bytes, b"[[", pos) {
        match wiki_at(bytes, start) {
            Some(end) => return Some((start, end)),
            None => pos = start + 1,
        }
    }
    None
}

// ---------------------------------------------------------------------------
// What follows a citation
// ---------------------------------------------------------------------------

/// `^(?: @(m[0-9]+)\b| @(DATE)\b| (p\.[0-9]+)\b)` on `text[from..]`: where the match
/// ends, and where the captured position starts (after the space and the `@`). `None`
/// when nothing matches, and also when a date matches that is not a real one.
pub(crate) fn citation_at(text: &str, from: usize) -> Option<(usize, usize)> {
    let bytes = text.as_bytes();
    if has_at(bytes, from, b" @m") {
        let start = from + 2;
        let end = digits_end(bytes, start + 1);
        if end > start + 1 && word_ends_at(text, end) {
            return Some((start, end));
        }
        return None;
    }
    if has_at(bytes, from, b" @") {
        let start = from + 2;
        let len = date_then_boundary(text, start)?;
        NoteDate::parse(part(text, start, start + len))?;
        return Some((start, start + len));
    }
    if has_at(bytes, from, b" p.") {
        let start = from + 1;
        let end = digits_end(bytes, start + 2);
        if end > start + 2 && word_ends_at(text, end) {
            return Some((start, end));
        }
    }
    None
}

// ---------------------------------------------------------------------------
// Relation lines
// ---------------------------------------------------------------------------

/// `^([a-z][A-Za-z0-9_]*) \[\[[^\[\]]+\]\]` on `body`: the relation type.
pub(crate) fn relation_type(body: &str) -> Option<&str> {
    let bytes = body.as_bytes();
    if !byte_at(bytes, 0)?.is_ascii_lowercase() {
        return None;
    }
    let mut end = 1;
    while let Some(b) = byte_at(bytes, end) {
        if b.is_ascii_alphanumeric() || b == b'_' {
            end += 1;
        } else {
            break;
        }
    }
    if byte_at(bytes, end) != Some(b' ') {
        return None;
    }
    wiki_at(bytes, end + 1)?;
    body.get(..end)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn date(s: &str) -> NoteDate {
        NoteDate::parse(s).unwrap()
    }

    #[test]
    fn date_shapes() {
        for (text, len) in [
            ("2026", 4),
            ("2026-11", 7),
            ("2026-11-28", 10),
            ("2026-11-28-01", 10),
            ("2026-1", 4),
            ("2026-11-2", 7),
            ("2026-", 4),
            ("20261128", 4),
            ("202", 0),
            ("", 0),
            ("x2026", 0),
            ("２０２６", 0),
            ("9999-99-99", 10),
        ] {
            assert_eq!(date_len(text.as_bytes(), 0), len, "{text:?}");
        }
        assert_eq!(date_len(b"ab2026-11", 2), 7);
        assert_eq!(date_len(b"2026", 4), 0);
        assert_eq!(date_len(b"2026", usize::MAX - 20), 0);
    }

    #[test]
    fn a_date_gives_a_part_back_to_reach_a_boundary() {
        assert_eq!(date_then_boundary("2026-06-10", 0), Some(10));
        assert_eq!(date_then_boundary("2026-06-10 x", 0), Some(10));
        assert_eq!(date_then_boundary("2026-06-10x", 0), Some(7));
        assert_eq!(date_then_boundary("2026-06x", 0), Some(4));
        assert_eq!(date_then_boundary("2026-06-1", 0), Some(7));
        assert_eq!(date_then_boundary("2026x", 0), None);
        assert_eq!(date_then_boundary("20260", 0), None);
        assert_eq!(date_then_boundary("2026_", 0), None);
        assert_eq!(date_then_boundary("2026é", 0), None);
        // `²` is alphanumeric to `char` and not a word character to the pattern; a
        // combining mark is the other way round.
        assert_eq!(date_then_boundary("2026²", 0), Some(4));
        assert_eq!(date_then_boundary("2026\u{301}", 0), None);
        assert_eq!(date_then_boundary("2026-06-10\u{301}", 0), Some(7));
    }

    #[test]
    fn stamps() {
        let s = last_stamp("x (by:claude-code@015ee0e9 2026-11-30) y").unwrap();
        assert_eq!(
            (s.name.as_str(), s.author_id.as_deref(), s.date),
            ("claude-code", Some("015ee0e9"), date("2026-11-30"))
        );
        assert_eq!(last_stamp("(by:a 2026)").unwrap().name, "a");
        // A match with an impossible date is a match: it hides nothing before it, and
        // the scan goes on after it.
        assert_eq!(last_stamp("(by:a 2026) (by:b 2026-99)").unwrap().name, "a");
        assert_eq!(last_stamp("(by:b 2026-99)(by:a 2026)").unwrap().name, "a");
        // A failed start is passed by one character.
        assert_eq!(last_stamp("(by:(by:a 2026)").unwrap().name, "a");
        for bad in [
            "",
            "(by:",
            "(by:a",
            "(by:a ",
            "(by:a 2026",
            "(by:a 202)",
            "(by:a@ 2026)",
            "(by:a@1234567 2026)",
            "(by:a@123456789 2026)",
            "(by:a@1234567g 2026)",
            "(by:a@12345678@12345678 2026)",
            "(by:A 2026)",
            "(by:é 2026)",
            "(by:a\t2026)",
            "(by:a 2026-11-30x)",
            "(by:a 2026-1)",
        ] {
            assert_eq!(last_stamp(bad), None, "{bad:?}");
        }
    }

    #[test]
    fn unsourced_markers_do_not_overlap() {
        assert_eq!(
            last_unsourced("(unsourced - owner fiat,  chat \u{a0})").as_deref(),
            Some("chat")
        );
        assert_eq!(
            last_unsourced("(unsourced - owner fiat, (unsourced - owner fiat, x)").as_deref(),
            Some("(unsourced - owner fiat, x")
        );
        assert_eq!(
            last_unsourced("(unsourced - owner fiat, a) (unsourced - owner fiat, )").as_deref(),
            Some("a")
        );
        assert_eq!(
            last_unsourced("(unsourced - owner fiat, a) (unsourced - owner fiat, b").as_deref(),
            Some("a")
        );
        assert_eq!(last_unsourced("(unsourced - owner fiat, "), None);
        assert_eq!(last_unsourced("(unsourced - owner fiat,)"), None);
        assert_eq!(last_unsourced(""), None);
    }

    #[test]
    fn effective_periods() {
        assert_eq!(
            last_effective("@effective:2026-06-10"),
            Some((date("2026-06-10"), None))
        );
        assert_eq!(
            last_effective("@effective:2026-06-10x"),
            Some((date("2026-06"), None))
        );
        // The part given back must still be a real date: `2026-13` matches and is not.
        assert_eq!(last_effective("@effective:2026-13-10x"), None);
        assert_eq!(
            last_effective("@effective[2026,\t 2027)"),
            Some((date("2026"), Some(date("2027"))))
        );
        assert_eq!(last_effective("@effective[2026,)"), Some((date("2026"), None)));
        assert_eq!(last_effective("@effective[2026, )"), Some((date("2026"), None)));
        assert_eq!(last_effective("@effective[2026,2027-13)"), None);
        assert_eq!(
            last_effective("@effective:2025 @effective[2026,2027-13)"),
            Some((date("2025"), None)),
            "a match with an impossible date hides nothing"
        );
        assert_eq!(
            last_effective("@effective@effective:2025"),
            Some((date("2025"), None))
        );
        for bad in [
            "",
            "@effective",
            "@effective:",
            "@effective[",
            "@effective[2026",
            "@effective[2026,",
            "@effective[2026,2027",
            "@effective[2026 ,2027)",
            "@effective[2026,\u{a0}2027)",
            "@effective[2026,2027 )",
            "@effective:20260",
        ] {
            assert_eq!(last_effective(bad), None, "{bad:?}");
        }
    }

    #[test]
    fn closing_dates() {
        assert_eq!(closing_date("t (2026)"), Some(date("2026")));
        assert_eq!(closing_date("(2026-11)"), Some(date("2026-11")));
        assert_eq!(closing_date("(2026-11-28)"), Some(date("2026-11-28")));
        for bad in [
            "",
            ")",
            "()",
            "2026)",
            "(2026-1)",
            "(2026-11-2)",
            "(2026-11-28-01)",
            "(2026-13)",
            "(2026) ",
            "((2026)x)",
            "(20é)",
        ] {
            assert_eq!(closing_date(bad), None, "{bad:?}");
        }
        assert_eq!(closing_date("((2026)"), Some(date("2026")));
    }

    #[test]
    fn wiki_links() {
        fn all(text: &str) -> Vec<&str> {
            let mut found = Vec::new();
            let mut pos = 0;
            while let Some((start, end)) = next_wiki(text.as_bytes(), pos) {
                found.push(&text[start..end]);
                pos = end;
            }
            found
        }
        assert_eq!(all("[[a]] [[b|c]]"), ["[[a]]", "[[b|c]]"]);
        assert_eq!(all("[[[a]]]"), ["[[a]]"]);
        assert_eq!(all("[[a]][[b]]"), ["[[a]]", "[[b]]"]);
        assert_eq!(all("[[a] ] [[ ]] [[]] [[b"), ["[[ ]]"]);
        assert_eq!(all("[[a[[b]]c]]"), ["[[b]]"]);
        assert_eq!(all("[[日本]]"), ["[[日本]]"]);
        assert!(all("[[").is_empty());
        assert!(all("[[a]").is_empty());
        assert!(all("").is_empty());
    }

    #[test]
    fn citations() {
        let at = |text: &'static str| citation_at(text, 0).map(|(from, to)| &text[from..to]);
        assert_eq!(at(" @m12 x"), Some("m12"));
        assert_eq!(at(" @m12"), Some("m12"));
        assert_eq!(at(" @m12."), Some("m12"));
        assert_eq!(at(" @2026-11-28)"), Some("2026-11-28"));
        assert_eq!(at(" @2026-11-28x"), Some("2026-11"));
        assert_eq!(at(" p.41,"), Some("p.41"));
        assert_eq!(at(" @m4²"), Some("m4"));
        for bad in [
            "",
            " ",
            " @",
            " @m",
            " @m4x",
            " @m4_",
            " @m4\u{301}",
            " @M4",
            "  @m4",
            "@m4",
            " @2026-13-40",
            " @2026-13-40x",
            " @202",
            " p41",
            " p.",
            " p.4x",
            "\tp.4",
        ] {
            assert_eq!(at(bad), None, "{bad:?}");
        }
        assert_eq!(citation_at("ab @m1", 2), Some((4, 6)));
        assert_eq!(citation_at("ab @m1", 99), None);
    }

    #[test]
    fn relation_types() {
        assert_eq!(relation_type("part_of [[X]]"), Some("part_of"));
        assert_eq!(relation_type("a [[X]] more"), Some("a"));
        for bad in [
            "",
            "a",
            "a ",
            "a [[",
            "a [[]]",
            "a  [[X]]",
            "A [[X]]",
            "1a [[X]]",
            "a-b [[X]]",
            "a: [[X]]",
            "é [[X]]",
            "a [[X]",
            "a [X]]",
        ] {
            assert_eq!(relation_type(bad), None, "{bad:?}");
        }
    }
}
