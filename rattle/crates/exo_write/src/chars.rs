//! Which characters a written line and a note path may hold (`src/util.rs`).

/// True for a character that must not appear in a line the server writes into a note:
/// a control character, a Unicode line or paragraph separator, a bidirectional control,
/// and the invisible characters U+200B, U+2060 and U+FEFF. The joiners U+200C and
/// U+200D are allowed.
pub fn unsafe_in_a_line(c: char) -> bool {
    if c.is_control() {
        return true;
    }
    matches!(
        c,
        '\u{2028}' | '\u{2029}'
            | '\u{200E}' | '\u{200F}'
            | '\u{202A}'..='\u{202E}'
            | '\u{2066}'..='\u{2069}'
            | '\u{200B}' | '\u{2060}' | '\u{FEFF}'
    )
}

/// True for a character that must not appear in the path of a note the server writes:
/// everything [`unsafe_in_a_line`] names, and every other invisible or look-alike space.
pub fn unsafe_in_a_path(c: char) -> bool {
    if unsafe_in_a_line(c) {
        return true;
    }
    matches!(
        c,
        '\u{00A0}' | '\u{00AD}' | '\u{034F}' | '\u{061C}' | '\u{115F}' | '\u{1160}'
            | '\u{17B4}' | '\u{17B5}' | '\u{180B}'..='\u{180F}'
            | '\u{2000}'..='\u{200F}'
            | '\u{202F}' | '\u{205F}'..='\u{206F}'
            | '\u{3000}' | '\u{3164}' | '\u{FE00}'..='\u{FE0F}' | '\u{FFA0}'
            | '\u{E0000}'..='\u{E0FFF}'
    )
}

/// True when any character of `text` is [`unsafe_in_a_line`].
pub fn any_unsafe_in_a_line(text: &str) -> bool {
    for c in text.chars() {
        if unsafe_in_a_line(c) {
            return true;
        }
    }
    false
}

/// The number of characters of `text`.
pub fn char_count(text: &str) -> usize {
    let mut n = 0usize;
    for _ in text.chars() {
        n = n.saturating_add(1);
    }
    n
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lines_and_paths() {
        for c in [
            '\n', '\r', '\0', '\t', '\u{7f}', '\u{85}', '\u{2028}', '\u{202E}', '\u{FEFF}',
        ] {
            assert!(unsafe_in_a_line(c), "{c:?}");
            assert!(unsafe_in_a_path(c), "{c:?}");
        }
        for c in ['a', ' ', '\u{200C}', '\u{200D}', 'é', '\u{00A0}'] {
            assert!(!unsafe_in_a_line(c), "{c:?}");
        }
        for c in ['\u{00A0}', '\u{200C}', '\u{3000}', '\u{FE0F}', '\u{E0041}'] {
            assert!(unsafe_in_a_path(c), "{c:?}");
        }
        assert!(!unsafe_in_a_path('Å'));
        assert_eq!(char_count("aé\u{1F600}"), 3);
    }
}
