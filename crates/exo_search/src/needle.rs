//! Substring search for literal expressions: the fast path beside the regex VM.
//!
//! The reference hands a literal to the regex engine escaped, with the search's case
//! flag. Escaped, every character matches itself; case-insensitively, it matches
//! every character that Unicode *simple case folding* equates with it (`k`, `K` and
//! the Kelvin sign; `s`, `S` and `ſ`; not `ß` and `ss`). A [`Needle`] is that, spelled
//! out: per character of the literal, the UTF-8 spellings that match it. A match is one
//! spelling per position, in sequence, which is exactly what the engine accepts; the
//! tests check it against `exo_regex`.
//!
//! No two spellings at one position are a prefix of one another (they are different
//! characters in UTF-8), so matching at an offset never backtracks.

use exo_regex::case_fold_partners;

/// A literal, compiled for searching.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Needle {
    /// The spellings, concatenated.
    bytes: Vec<u8>,
    /// Per spelling, where it ends in `bytes` (it starts where the one before ends).
    spell_ends: Vec<usize>,
    /// Per character of the literal, the index after its last spelling.
    position_ends: Vec<usize>,
    /// Which position is looked for first, and how many bytes lie before it in every
    /// match.
    anchor: usize,
    anchor_offset: usize,
    /// The first bytes of the anchor's spellings.
    anchor_first: Vec<bool>,
    /// When the anchor has one spelling of one byte: that byte.
    anchor_byte: Option<u8>,
    /// True when the literal holds a line feed or a carriage return.
    breaks: bool,
}

/// How common a byte is in source text, roughly; the anchor is the rarest position.
fn byte_weight(b: u8) -> u32 {
    match b {
        b' ' => 200,
        b'e' | b't' | b'a' | b'o' | b'i' | b'n' | b's' | b'r' => 90,
        b'l' | b'c' | b'd' | b'u' | b'p' | b'm' | b'f' | b'h' => 50,
        b'\n' | b'_' | b'(' | b')' | b',' | b'.' | b':' | b';' | b'"' => 40,
        b'a'..=b'z' => 20,
        b'0'..=b'9' => 15,
        b'A'..=b'Z' => 8,
        0x80..=0xFF => 2,
        _ => 10,
    }
}

impl Needle {
    /// Compiles `literal`. With `case_sensitive` false, every character also matches
    /// its simple case folding partners.
    pub fn new(literal: &str, case_sensitive: bool) -> Needle {
        let mut bytes: Vec<u8> = Vec::new();
        let mut spell_ends: Vec<usize> = Vec::new();
        let mut position_ends: Vec<usize> = Vec::new();
        let mut breaks = false;
        let mut buffer = [0u8; 4];
        for c in literal.chars() {
            if c == '\n' || c == '\r' {
                breaks = true;
            }
            bytes.extend_from_slice(c.encode_utf8(&mut buffer).as_bytes());
            spell_ends.push(bytes.len());
            if !case_sensitive {
                for partner in case_fold_partners(c) {
                    bytes.extend_from_slice(partner.encode_utf8(&mut buffer).as_bytes());
                    spell_ends.push(bytes.len());
                }
            }
            position_ends.push(spell_ends.len());
        }
        let mut needle = Needle {
            bytes,
            spell_ends,
            position_ends,
            anchor: 0,
            anchor_offset: 0,
            anchor_first: vec![false; 256],
            anchor_byte: None,
            breaks,
        };
        needle.choose_anchor();
        needle
    }

    /// The number of characters of the literal.
    pub fn len(&self) -> usize {
        self.position_ends.len()
    }

    pub fn is_empty(&self) -> bool {
        self.position_ends.is_empty()
    }

    /// True when the literal holds a line feed or a carriage return, so that a search
    /// over a whole text could match across a line end.
    pub fn has_line_break(&self) -> bool {
        self.breaks
    }

    fn spellings(&self, position: usize) -> (usize, usize) {
        let start = match position.checked_sub(1) {
            Some(before) => self.position_ends.get(before).copied().unwrap_or(0),
            None => 0,
        };
        let end = self.position_ends.get(position).copied().unwrap_or(start);
        (start, end)
    }

    fn spelling(&self, index: usize) -> &[u8] {
        let start = match index.checked_sub(1) {
            Some(before) => self.spell_ends.get(before).copied().unwrap_or(0),
            None => 0,
        };
        let end = self.spell_ends.get(index).copied().unwrap_or(start);
        self.bytes.get(start..end).unwrap_or(&[])
    }

    /// The width in bytes that every spelling of `position` has, if they agree.
    fn width(&self, position: usize) -> Option<usize> {
        let (start, end) = self.spellings(position);
        let mut width: Option<usize> = None;
        for index in start..end {
            let len = self.spelling(index).len();
            match width {
                Some(known) => {
                    if known != len {
                        return None;
                    }
                }
                None => width = Some(len),
            }
        }
        width
    }

    /// The anchor is the position with the rarest first bytes among those whose
    /// offset from the start of a match is the same in every match.
    fn choose_anchor(&mut self) {
        let mut best: Option<(u32, usize, usize)> = None;
        let mut offset = 0;
        for position in 0..self.len() {
            let (start, end) = self.spellings(position);
            let mut weight = 0;
            for index in start..end {
                if let Some(first) = self.spelling(index).first() {
                    weight += byte_weight(*first);
                }
            }
            let better = match best {
                Some((known, _, _)) => weight < known,
                None => true,
            };
            if better {
                best = Some((weight, position, offset));
            }
            match self.width(position) {
                Some(width) => offset += width,
                None => break,
            }
        }
        if let Some((_, position, offset)) = best {
            self.anchor = position;
            self.anchor_offset = offset;
            let (start, end) = self.spellings(position);
            for index in start..end {
                let first = self.spelling(index).first().copied();
                if let Some(first) = first {
                    if let Some(slot) = self.anchor_first.get_mut(first as usize) {
                        *slot = true;
                    }
                }
            }
            if end - start == 1 && self.spelling(start).len() == 1 {
                self.anchor_byte = self.spelling(start).first().copied();
            }
        }
    }

    /// Whether a match starts at byte `at` of `hay`.
    fn matches_at(&self, hay: &[u8], at: usize) -> bool {
        let mut pos = at;
        let mut spell = 0;
        let mut spell_start = 0;
        for position_end in &self.position_ends {
            let mut advanced = false;
            while spell < *position_end {
                let spell_end = self.spell_ends[spell];
                if !advanced {
                    let want = &self.bytes[spell_start..spell_end];
                    let end = pos + want.len();
                    if end <= hay.len() && &hay[pos..end] == want {
                        pos = end;
                        advanced = true;
                    }
                }
                spell_start = spell_end;
                spell += 1;
            }
            if !advanced {
                return false;
            }
        }
        true
    }

    /// The byte offset of the first match that starts at or after `from`.
    pub fn find(&self, hay: &[u8], from: usize) -> Option<usize> {
        if self.is_empty() {
            return if from <= hay.len() { Some(from) } else { None };
        }
        let mut i = from.checked_add(self.anchor_offset)?;
        match self.anchor_byte {
            Some(byte) => {
                while i < hay.len() {
                    // A plain loop over one byte value, which the compiler vectorises.
                    let rest = &hay[i..];
                    let mut skip = rest.len();
                    for (k, b) in rest.iter().enumerate() {
                        if *b == byte {
                            skip = k;
                            break;
                        }
                    }
                    i += skip;
                    if i >= hay.len() {
                        return None;
                    }
                    if self.matches_at(hay, i - self.anchor_offset) {
                        return Some(i - self.anchor_offset);
                    }
                    i += 1;
                }
                None
            }
            None => {
                while i < hay.len() {
                    if self.anchor_first[hay[i] as usize]
                        && self.matches_at(hay, i - self.anchor_offset)
                    {
                        return Some(i - self.anchor_offset);
                    }
                    i += 1;
                }
                None
            }
        }
    }

    /// Whether the literal occurs in `hay`.
    pub fn is_match(&self, hay: &str) -> bool {
        self.find(hay.as_bytes(), 0).is_some()
    }
}
