//! Case folding for the trigram index.
//!
//! The index is case-folded, and a search may be case-insensitive, so the index and the
//! matcher have to agree on which characters are "the same letter". [`fold_char`] maps
//! every character of a case-insensitive equivalence class to one key; a text is folded
//! with it before its trigrams are taken, and so is every trigram of a query.
//!
//! The fold only has to be *coarse enough*: two characters the matcher treats as equal
//! must share a key. Folding two characters together that the matcher keeps apart
//! (dotless `ı` and `i`, for example) merely adds candidates, and every candidate is
//! verified against the text.
//!
//! The fold depends on the standard library's case tables. An index file records
//! [`FOLD_VERSION`]; raise it whenever this function or those tables change.

/// Recorded in every index file. A file written under another value is refused.
pub const FOLD_VERSION: u32 = 1;

/// The fold key of one character.
///
/// ASCII letters are lowercased, NUL becomes a space (the reference's index could not
/// hold a NUL, and queries rely on it), and everything else goes to upper case and back
/// to lower case with the standard library's tables, which brings `ſ` to `s`, `ς` to
/// `σ` and the Kelvin sign to `k`. A mapping to more than one character is not followed.
pub fn fold_char(c: char) -> char {
    if c.is_ascii() {
        if c == '\0' {
            return ' ';
        }
        return c.to_ascii_lowercase();
    }
    // Simple case folding pairs that the standard library's mappings do not connect,
    // because the upper case of the target is several characters.
    if c == '\u{1FD3}' {
        return '\u{0390}';
    }
    if c == '\u{1FE3}' {
        return '\u{03B0}';
    }
    if c == '\u{FB05}' {
        return '\u{FB06}';
    }
    let upper = match single(c.to_uppercase()) {
        Some(u) => u,
        None => c,
    };
    if let Some(lower) = single(upper.to_lowercase()) {
        return lower;
    }
    match single(c.to_lowercase()) {
        Some(lower) => lower,
        None => c,
    }
}

/// The only character of a case mapping, or `None` when it maps to several.
fn single<I: Iterator<Item = char>>(mut mapped: I) -> Option<char> {
    let first = mapped.next()?;
    match mapped.next() {
        None => Some(first),
        Some(_) => None,
    }
}

/// A whole string folded character by character. The number of characters is unchanged,
/// so the three-character windows of the result are the folded windows of the input.
pub fn fold_str(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for c in text.chars() {
        out.push(fold_char(c));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ascii_and_the_known_odd_pairs() {
        assert_eq!(fold_char('A'), 'a');
        assert_eq!(fold_char('z'), 'z');
        assert_eq!(fold_char('_'), '_');
        assert_eq!(fold_char('\0'), ' ');
        assert_eq!(fold_char('\n'), '\n');
        assert_eq!(fold_char('\u{17F}'), 's', "long s");
        assert_eq!(fold_char('\u{212A}'), 'k', "Kelvin sign");
        assert_eq!(fold_char('\u{212B}'), '\u{E5}', "Angstrom sign");
        assert_eq!(fold_char('É'), 'é');
        assert_eq!(fold_char('é'), 'é');
        assert_eq!(fold_char('Σ'), 'σ');
        assert_eq!(fold_char('ς'), 'σ', "final sigma");
        assert_eq!(fold_char('σ'), 'σ');
        assert_eq!(fold_char('ß'), 'ß', "no fold to two characters");
        assert_eq!(fold_char('\u{1E9E}'), 'ß', "capital sharp s");
        assert_eq!(fold_char('\u{130}'), '\u{130}', "dotted capital I stays");
        assert_eq!(fold_char('Д'), 'д');
        assert_eq!(fold_char('語'), '語');
        assert_eq!(fold_char('\u{1F600}'), '\u{1F600}');
        assert_eq!(fold_char('\u{1FD3}'), '\u{390}');
        assert_eq!(fold_char('\u{1FE3}'), '\u{3B0}');
        assert_eq!(fold_char('\u{FB05}'), '\u{FB06}');
    }

    #[test]
    fn folding_is_idempotent_and_keeps_the_character_count() {
        for c in ('\0'..='\u{2FFF}').chain('\u{A640}'..='\u{ABFF}') {
            assert_eq!(fold_char(fold_char(c)), fold_char(c), "{c:?}");
        }
        let s = "Straße ΣΟΦΟΣ ſ\u{212A}\0x";
        assert_eq!(fold_str(s).chars().count(), s.chars().count());
        assert_eq!(fold_str(s), "straße σοφοσ sk x");
        assert_eq!(fold_str(""), "");
        assert_eq!(fold_str("Größe"), "größe");
    }

    /// Upper and lower case of one letter share a key wherever the mapping is one to
    /// one: the part of the reference's regex-engine check that needs no engine.
    #[test]
    fn single_character_case_pairs_share_a_key() {
        let mut pairs = 0;
        for c in '\0'..=char::MAX {
            if let Some(u) = single(c.to_uppercase()) {
                if u != c && single(u.to_lowercase()) == Some(c) {
                    assert_eq!(fold_char(u), fold_char(c), "{c:?} {u:?}");
                    pairs += 1;
                }
            }
        }
        assert!(pairs > 1000, "{pairs}");
    }
}
