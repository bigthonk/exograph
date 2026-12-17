//! Case folding for the trigram index.
//!
//! The index is case-folded (contract 2.1), and a search may be case-insensitive, so the
//! index and the regex engine have to agree on which characters are "the same letter".
//! They do not agree by themselves. With `(?i)` the regex crate matches by Unicode
//! simple case folding, with the tables of a current Unicode version. The trigram
//! tokenizer of SQLite folds with a table of its own, made from an older version, and
//! does not know the letters that were given case since: Cherokee lower case, Georgian
//! Mtavruli, the rounded Cyrillic ve (U+1C80, equal to `в`) and others. A trigram index
//! folded only by SQLite misses files that the regex engine accepts. The integration
//! test `tests/text.rs` fails on exactly those letters when the fold below is removed.
//!
//! So this module owns the fold. [`fold_char`] maps every character of a regex
//! equivalence class to one key, the text is folded with it before it is handed to the
//! index, and so is every trigram of a query. Whatever the index does on top (SQLite
//! folds again) is applied to both sides alike and cannot separate them.
//!
//! The fold only has to be *coarse enough*: two characters the regex engine treats as
//! equal must share a key. Folding two characters together that the engine keeps apart
//! (dotless `ı` and `i`, for example) merely adds candidates, and every candidate is
//! verified against the text. The tests at the bottom check the first property against
//! the regex engine itself.

use std::borrow::Cow;

/// The fold key of one character: the same for every character that the regex crate's
/// case-insensitive matching treats as equal to `c`.
///
/// ASCII letters are lowercased, NUL becomes a space (the SQLite tokenizer drops NUL
/// and its query parser stops at one), and everything else goes to upper case and back
/// to lower case with the standard library's tables, which brings `ſ` to `s`, `ς` to
/// `σ` and the Kelvin sign to `k`. A mapping to more than one character is not followed.
pub fn fold_char(c: char) -> char {
    if c.is_ascii() {
        return if c == '\0' {
            ' '
        } else {
            c.to_ascii_lowercase()
        };
    }
    // Simple case folding pairs that the standard library's mappings do not connect,
    // because the upper case of the target is several characters.
    match c {
        '\u{1FD3}' => return '\u{0390}',
        '\u{1FE3}' => return '\u{03B0}',
        '\u{FB05}' => return '\u{FB06}',
        _ => {}
    }
    let upper = single(c.to_uppercase()).unwrap_or(c);
    single(upper.to_lowercase())
        .or_else(|| single(c.to_lowercase()))
        .unwrap_or(c)
}

/// The only character of a case mapping, or `None` when it maps to several.
fn single(mut mapped: impl Iterator<Item = char>) -> Option<char> {
    let first = mapped.next()?;
    match mapped.next() {
        None => Some(first),
        Some(_) => None,
    }
}

/// A whole string folded character by character. The number of characters is unchanged,
/// so the three-character windows of the result are the folded windows of the input.
pub fn fold_str(text: &str) -> String {
    text.chars().map(fold_char).collect()
}

/// The text as it is handed to an index that lowercases ASCII itself: unchanged when it
/// is pure ASCII without NUL (the common case, and no copy), folded otherwise.
pub fn fold_for_ascii_folding_index(text: &str) -> Cow<'_, str> {
    if text.is_ascii() && !text.as_bytes().contains(&0) {
        Cow::Borrowed(text)
    } else {
        Cow::Owned(fold_str(text))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::BTreeSet;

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
    }

    #[test]
    fn folding_is_idempotent_and_keeps_the_character_count() {
        for c in ('\0'..='\u{2FFF}').chain('\u{A640}'..='\u{ABFF}') {
            assert_eq!(fold_char(fold_char(c)), fold_char(c), "{c:?}");
        }
        let s = "Straße ΣΟΦΟΣ ſ\u{212A}\0x";
        assert_eq!(fold_str(s).chars().count(), s.chars().count());
        assert_eq!(fold_str(s), "straße σοφοσ sk x");
    }

    #[test]
    fn ascii_text_is_not_copied() {
        assert!(matches!(
            fold_for_ascii_folding_index("Fn Main() {}\n"),
            Cow::Borrowed(_)
        ));
        assert_eq!(fold_for_ascii_folding_index("a\0B"), "a b");
        assert_eq!(fold_for_ascii_folding_index("Größe"), "größe");
        assert_eq!(fold_for_ascii_folding_index(""), "");
    }

    /// Every character the standard library gives a case mapping, closed under those
    /// mappings: the characters that can be part of a case pair.
    fn cased() -> BTreeSet<char> {
        let mut set = BTreeSet::new();
        for c in '\0'..=char::MAX {
            let lower: Vec<char> = c.to_lowercase().collect();
            let upper: Vec<char> = c.to_uppercase().collect();
            if lower != [c] || upper != [c] {
                set.insert(c);
                set.extend(lower);
                set.extend(upper);
                set.insert(fold_char(c));
            }
        }
        set
    }

    fn hex_class(set: &BTreeSet<char>) -> String {
        // Consecutive code points as ranges, each written as an escape.
        let mut out = String::from("[");
        let mut run: Option<(u32, u32)> = None;
        for c in set {
            let v = *c as u32;
            run = match run {
                Some((a, b)) if b + 1 == v => Some((a, v)),
                Some((a, b)) => {
                    out.push_str(&format!("\\x{{{a:X}}}-\\x{{{b:X}}}"));
                    Some((v, v))
                }
                None => Some((v, v)),
            };
        }
        if let Some((a, b)) = run {
            out.push_str(&format!("\\x{{{a:X}}}-\\x{{{b:X}}}"));
        }
        out.push(']');
        out
    }

    /// The property the index relies on, checked against the regex engine: whenever
    /// `(?i)` makes a character match another one, the two share a fold key.
    #[test]
    fn characters_the_regex_engine_equates_share_a_key() {
        let cased = cased();
        assert!(cased.len() > 2000, "the standard library knows case pairs");
        let haystack: String = cased.iter().collect();
        let mut pairs = 0;
        for c in &cased {
            let re = regex::Regex::new(&format!("(?i)\\x{{{:X}}}", *c as u32)).unwrap();
            for m in re.find_iter(&haystack) {
                let d = m.as_str().chars().next().unwrap();
                assert_eq!(
                    fold_char(d),
                    fold_char(*c),
                    "(?i) equates {c:?} (U+{:04X}) and {d:?} (U+{:04X})",
                    *c as u32,
                    d as u32
                );
                pairs += 1;
            }
        }
        assert!(pairs > cased.len(), "the pairs were really compared");
    }

    /// No character outside the set just checked is equated with one inside it, and the
    /// regex engine knows no case-mapped character the standard library lacks. Together
    /// with the test above this covers every character.
    #[test]
    fn no_case_pair_reaches_outside_the_checked_set() {
        let cased = cased();
        let everything: String = ('\0'..=char::MAX).collect();
        let closure = regex::RegexBuilder::new(&format!("(?i){}", hex_class(&cased)))
            .size_limit(1 << 28)
            .build()
            .unwrap();
        for m in closure.find_iter(&everything) {
            let d = m.as_str().chars().next().unwrap();
            assert!(
                cased.contains(&d),
                "{d:?} (U+{:04X}) is equated with a cased character and was not checked",
                d as u32
            );
        }
        let mapped = regex::Regex::new(r"\p{Changes_When_Casemapped}").unwrap();
        for m in mapped.find_iter(&everything) {
            let d = m.as_str().chars().next().unwrap();
            assert!(
                cased.contains(&d),
                "the regex engine case-maps {d:?} (U+{:04X}) and the standard library does not",
                d as u32
            );
        }
    }
}
