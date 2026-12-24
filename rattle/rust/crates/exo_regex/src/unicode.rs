//! Unicode properties from the tables: the Perl classes `\d` `\s` `\w` and the classes
//! `\p{..}` names (general categories, scripts and four boolean properties).

use crate::class::{ClassSet, MAX_CODE_POINT};
use crate::tables::{
    GC_SHORT, GC_VALUES, GENERAL_CATEGORY, OTHER_ALPHABETIC, OTHER_LOWERCASE, OTHER_UPPERCASE,
    SCRIPT, SCRIPT_VALUES, WHITE_SPACE,
};

// Ids of the general categories, as in `tables::GC_SHORT`.
const GC_LU: u32 = 1 << 0;
const GC_LL: u32 = 1 << 1;
const GC_LT: u32 = 1 << 2;
const GC_LM: u32 = 1 << 3;
const GC_LO: u32 = 1 << 4;
const GC_MN: u32 = 1 << 5;
const GC_MC: u32 = 1 << 6;
const GC_ME: u32 = 1 << 7;
const GC_ND: u32 = 1 << 8;
const GC_NL: u32 = 1 << 9;
const GC_NO: u32 = 1 << 10;
const GC_PC: u32 = 1 << 11;
const GC_CN: u32 = 1 << 28;
const GC_LETTER: u32 = GC_LU | GC_LL | GC_LT | GC_LM | GC_LO;

/// Why a `\p{..}` class has no meaning.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum PropertyError {
    NotFound,
    ValueNotFound,
}

/// The index of the entry of a `(start, id)` partition that covers `c`.
fn partition_id(table: &[(u32, u8)], c: u32) -> u8 {
    let mut lo = 0usize;
    let mut hi = table.len();
    // The last entry with `start <= c`.
    while lo < hi {
        let mid = lo + (hi - lo) / 2;
        if table[mid].0 <= c {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    if lo == 0 {
        return 0;
    }
    table[lo - 1].1
}

fn in_ranges(table: &[(u32, u32)], c: u32) -> bool {
    let mut lo = 0usize;
    let mut hi = table.len();
    while lo < hi {
        let mid = lo + (hi - lo) / 2;
        let (start, end) = table[mid];
        if c < start {
            hi = mid;
        } else if c > end {
            lo = mid + 1;
        } else {
            return true;
        }
    }
    false
}

/// The mask (one bit, by category id) of the general category of `c`.
fn gc_bit(c: char) -> u32 {
    let id = partition_id(GENERAL_CATEGORY, c as u32);
    if id >= 32 {
        return 0;
    }
    1u32 << id
}

/// The two-letter name of the general category of `c`, as `"Lu"` or `"Nd"`.
pub fn general_category(c: char) -> &'static str {
    let id = partition_id(GENERAL_CATEGORY, c as u32) as usize;
    match GC_SHORT.get(id) {
        Some(name) => name,
        None => "Cn",
    }
}

/// The Alphabetic property.
pub fn is_alphabetic(c: char) -> bool {
    gc_bit(c) & (GC_LETTER | GC_NL) != 0 || in_ranges(OTHER_ALPHABETIC, c as u32)
}

/// Alphabetic, or a number of any kind (Nd, Nl, No): `char::is_alphanumeric`.
pub fn is_alphanumeric(c: char) -> bool {
    gc_bit(c) & (GC_LETTER | GC_ND | GC_NL | GC_NO) != 0 || in_ranges(OTHER_ALPHABETIC, c as u32)
}

/// The White_Space property: `char::is_whitespace`.
pub fn is_whitespace(c: char) -> bool {
    in_ranges(WHITE_SPACE, c as u32)
}

/// Whether `c` is a word character in the sense of `\w` without `(?-u)`.
pub fn is_word(c: char) -> bool {
    let code = c as u32;
    if code < 0x80 {
        return is_word_ascii(c);
    }
    gc_bit(c) & (GC_LETTER | GC_NL | GC_MN | GC_MC | GC_ME | GC_ND | GC_PC) != 0
        || in_ranges(OTHER_ALPHABETIC, code)
        || code == 0x200C
        || code == 0x200D
}

/// Whether `c` is one of `[0-9A-Za-z_]`.
pub fn is_word_ascii(c: char) -> bool {
    c.is_ascii_alphanumeric() || c == '_'
}

/// The code points whose entry in a `(start, id)` partition is selected by `wanted`.
fn partition_class(table: &[(u32, u8)], mask: u32, script: Option<u8>) -> Vec<(u32, u32)> {
    let mut out: Vec<(u32, u32)> = Vec::new();
    for i in 0..table.len() {
        let (start, id) = table[i];
        let selected = match script {
            Some(wanted) => id == wanted,
            None => id < 32 && mask & (1u32 << id) != 0,
        };
        if !selected {
            continue;
        }
        let end = if i + 1 < table.len() {
            table[i + 1].0.saturating_sub(1)
        } else {
            MAX_CODE_POINT
        };
        out.push((start, end));
    }
    out
}

fn gc_class(mask: u32) -> ClassSet {
    ClassSet::from_vec(partition_class(GENERAL_CATEGORY, mask, None))
}

/// `\d`: the decimal digits (Nd).
pub fn perl_digit() -> ClassSet {
    gc_class(GC_ND)
}

/// `\s`: White_Space.
pub fn perl_space() -> ClassSet {
    ClassSet::from_ranges(WHITE_SPACE)
}

/// `\w`: Alphabetic, marks (M), decimal digits (Nd), connector punctuation (Pc) and the
/// two join controls.
pub fn perl_word() -> ClassSet {
    let mut ranges = partition_class(
        GENERAL_CATEGORY,
        GC_LETTER | GC_NL | GC_MN | GC_MC | GC_ME | GC_ND | GC_PC,
        None,
    );
    ranges.extend_from_slice(OTHER_ALPHABETIC);
    ranges.push((0x200C, 0x200D));
    ClassSet::from_vec(ranges)
}

/// A property name as UAX44-LM3 compares it: without case, spaces, `_`, `-`, anything
/// that is not ASCII, and a leading `is`.
fn normalize(name: &str) -> String {
    let bytes = name.as_bytes();
    let mut start = 0usize;
    let mut starts_with_is = false;
    if bytes.len() >= 2 {
        let first = bytes[0];
        let second = bytes[1];
        starts_with_is = (first == b'i' || first == b'I') && (second == b's' || second == b'S');
        if starts_with_is {
            start = 2;
        }
    }
    let mut out = String::new();
    for i in start..bytes.len() {
        let b = bytes[i];
        if b == b' ' || b == b'_' || b == b'-' {
            continue;
        }
        if b <= 0x7F {
            out.push(b.to_ascii_lowercase() as char);
        }
    }
    // "isc" is the abbreviation of ISO_Comment, not "c" with a prefix.
    if starts_with_is && out == "c" {
        return "isc".to_string();
    }
    out
}

fn gc_value(normalized: &str) -> Option<ClassSet> {
    if normalized == "any" {
        return Some(ClassSet::from_ranges(&[(0, MAX_CODE_POINT)]));
    }
    if normalized == "ascii" {
        return Some(ClassSet::from_ranges(&[(0, 0x7F)]));
    }
    if normalized == "assigned" {
        let mut set = gc_class(GC_CN);
        set.negate(MAX_CODE_POINT);
        return Some(set);
    }
    for entry in GC_VALUES {
        if entry.0 == normalized {
            return Some(gc_class(entry.1));
        }
    }
    None
}

fn script_value(normalized: &str) -> Option<ClassSet> {
    for entry in SCRIPT_VALUES {
        if entry.0 == normalized {
            return Some(ClassSet::from_vec(partition_class(
                SCRIPT,
                0,
                Some(entry.1),
            )));
        }
    }
    None
}

fn boolean_property(normalized: &str) -> Option<ClassSet> {
    match normalized {
        "alpha" | "alphabetic" => {
            let mut ranges = partition_class(GENERAL_CATEGORY, GC_LETTER | GC_NL, None);
            ranges.extend_from_slice(OTHER_ALPHABETIC);
            Some(ClassSet::from_vec(ranges))
        }
        "lower" | "lowercase" => {
            let mut ranges = partition_class(GENERAL_CATEGORY, GC_LL, None);
            ranges.extend_from_slice(OTHER_LOWERCASE);
            Some(ClassSet::from_vec(ranges))
        }
        "upper" | "uppercase" => {
            let mut ranges = partition_class(GENERAL_CATEGORY, GC_LU, None);
            ranges.extend_from_slice(OTHER_UPPERCASE);
            Some(ClassSet::from_vec(ranges))
        }
        "space" | "whitespace" | "wspace" => Some(perl_space()),
        _ => None,
    }
}

/// The class of `\p{name}` (`value` is `None`) or `\p{name=value}`.
///
/// A lone name is looked up as a boolean property, then as a general category, then as
/// a script, as the `regex` crate does; `cf`, `sc` and `lc` are general categories.
pub(crate) fn property_class(name: &str, value: Option<&str>) -> Result<ClassSet, PropertyError> {
    let normalized = normalize(name);
    match value {
        None => {
            if normalized != "cf" && normalized != "sc" && normalized != "lc" {
                if let Some(set) = boolean_property(&normalized) {
                    return Ok(set);
                }
            }
            if let Some(set) = gc_value(&normalized) {
                return Ok(set);
            }
            if let Some(set) = script_value(&normalized) {
                return Ok(set);
            }
            // Values Unicode names and that have no members to list.
            match normalized.as_str() {
                "cs" | "surrogate" | "zzzz" | "unknown" | "hrkt" | "katakanaorhiragana" => {
                    Err(PropertyError::ValueNotFound)
                }
                _ => Err(PropertyError::NotFound),
            }
        }
        Some(value) => {
            let value = normalize(value);
            match normalized.as_str() {
                "gc" | "generalcategory" => match gc_value(&value) {
                    Some(set) => Ok(set),
                    None => Err(PropertyError::ValueNotFound),
                },
                "sc" | "script" => match script_value(&value) {
                    Some(set) => Ok(set),
                    None => Err(PropertyError::ValueNotFound),
                },
                _ => Err(PropertyError::NotFound),
            }
        }
    }
}
