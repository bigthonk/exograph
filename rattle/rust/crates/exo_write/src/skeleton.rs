//! Look-alike checks of path segments (FS-4): whether a directory name is `sources`,
//! or starts with a dot, to a person or to a file system that folds names.
//!
//! The reference computes `path_skeleton(segment)` (`src/util.rs`): full case folding
//! (upper case, then lower case), canonical decomposition (the `unicode-normalization`
//! crate), a table of look-alikes, combining marks dropped. It uses the skeleton for two
//! questions only: is it exactly `sources`, and does it start with `.`. Both depend only
//! on the characters of the skeleton that are letters of `sources` or `.`, so this
//! module keeps, for every character that is not ASCII, one of three answers, taken
//! from the reference itself (`skeleton_table.rs`, generated outside the tree):
//!
//! - its skeleton is empty (a combining mark);
//! - its skeleton is a text over `s o u r c e .`;
//! - anything else, which no reserved name holds.
//!
//! The skeleton of a segment is the skeletons of its characters in order: folding and
//! decomposition work a character at a time, and the reordering of combining marks that
//! decomposition makes moves only characters that are dropped (or `.`, U+1D16D, which
//! is the same wherever it lands among them).

use crate::skeleton_table::{DROPPED, MAPPED};

/// What the skeleton of one character is.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Skel {
    /// Nothing: the character is dropped.
    Empty,
    /// A text over the letters of `sources` and `.`.
    Text(&'static str),
    /// A text that holds some other character, and does not start with `.`.
    Other,
}

const ASCII_KEPT: [&str; 7] = ["s", "o", "u", "r", "c", "e", "."];

fn ascii_skel(b: u8) -> Skel {
    let lower = b.to_ascii_lowercase();
    for kept in ASCII_KEPT {
        if kept.as_bytes().first().copied() == Some(lower) {
            return Skel::Text(kept);
        }
    }
    Skel::Other
}

/// True when `cp` is in one of the sorted inclusive `ranges`.
fn in_ranges(ranges: &[(u32, u32)], cp: u32) -> bool {
    let mut lo = 0usize;
    let mut hi = ranges.len();
    while lo < hi {
        let mid = lo + (hi - lo) / 2;
        let (first, last) = match ranges.get(mid) {
            Some(range) => *range,
            None => return false,
        };
        if cp < first {
            hi = mid;
        } else if cp > last {
            lo = mid + 1;
        } else {
            return true;
        }
    }
    false
}

fn mapped(cp: u32) -> Option<&'static str> {
    let mut lo = 0usize;
    let mut hi = MAPPED.len();
    while lo < hi {
        let mid = lo + (hi - lo) / 2;
        let (at, text) = match MAPPED.get(mid) {
            Some(entry) => *entry,
            None => return None,
        };
        if cp < at {
            hi = mid;
        } else if cp > at {
            lo = mid + 1;
        } else {
            return Some(text);
        }
    }
    None
}

/// The skeleton of one character.
pub fn skel_of(c: char) -> Skel {
    let cp = c as u32;
    if cp < 0x80 {
        return ascii_skel(cp as u8);
    }
    if in_ranges(&DROPPED, cp) {
        return Skel::Empty;
    }
    match mapped(cp) {
        Some(text) => Skel::Text(text),
        None => Skel::Other,
    }
}

/// True for a directory name that is `sources` or passes for it: in another case, in a
/// form a case-insensitive file system folds to it (`ſources`), or spelled with
/// look-alike characters (`ѕources`). The reference's `path_skeleton(s) == "sources"`.
pub fn looks_like_sources(segment: &str) -> bool {
    const WANTED: &[u8] = b"sources";
    let mut at = 0usize;
    for c in segment.chars() {
        match skel_of(c) {
            Skel::Empty => {}
            Skel::Other => return false,
            Skel::Text(text) => {
                for b in text.as_bytes() {
                    if WANTED.get(at).copied() != Some(*b) {
                        return false;
                    }
                    at += 1;
                }
            }
        }
    }
    at == WANTED.len()
}

/// True for a directory name that starts with a dot or with a character that passes for
/// one. The reference's `path_skeleton(s).starts_with('.')`.
pub fn looks_hidden(segment: &str) -> bool {
    for c in segment.chars() {
        match skel_of(c) {
            Skel::Empty => {}
            Skel::Other => return false,
            Skel::Text(text) => return text.as_bytes().first().copied() == Some(b'.'),
        }
    }
    false
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_tables_are_sorted_and_over_the_alphabet() {
        let mut last = 0x7Fu32;
        for (first, end) in DROPPED {
            assert!(first > last && end >= first, "{first:X}");
            last = end;
        }
        let mut last = 0x7Fu32;
        for (cp, text) in MAPPED {
            assert!(cp > last, "{cp:X}");
            last = cp;
            assert!(!text.is_empty());
            assert!(text.chars().all(|c| "source.".contains(c)), "{cp:X} {text}");
            assert!(!in_ranges(&DROPPED, cp));
        }
    }

    #[test]
    fn sources_and_its_twins() {
        for yes in [
            "sources",
            "Sources",
            "SOURCES",
            "\u{017F}ources",
            "\u{0455}ources",
            "s\u{043E}urces",
            "\u{1E61}ources",
            "\u{015D}ources",
            "s\u{00F3}urces",
            "\u{0282}ources",
            "\u{A7A9}ources",
            "\u{A645}ources",
            "s\u{00F8}urces",
            "sou\u{024D}ces",
            "sour\u{023C}es",
            "sourc\u{0247}s",
            "so\u{0289}rces",
            "s\u{0301}ources",
            "\u{FF53}ources",
            "\u{1D42C}ources",
            "sources\u{0300}",
        ] {
            assert!(looks_like_sources(yes), "{yes:?}");
        }
        for no in [
            "",
            "source",
            "sourcess",
            "sources2",
            "my sources",
            "sources-old",
            "s ources",
            "\u{00F8}l",
            "na\u{00EF}ve",
            "\u{015D}ource",
            "x",
            "\u{4E2D}",
        ] {
            assert!(!looks_like_sources(no), "{no:?}");
        }
    }

    #[test]
    fn dots_and_their_twins() {
        for yes in [
            ".git",
            ".",
            "..",
            "\u{FE52}git",
            "\u{2024}x",
            "\u{0300}.x",
            "\u{FF0E}a",
            "\u{0660}",
        ] {
            assert!(looks_hidden(yes), "{yes:?}");
        }
        for no in ["", "a.b", "git", "\u{00F8}.", "-.", "\u{4E2D}."] {
            assert!(!looks_hidden(no), "{no:?}");
        }
    }
}
