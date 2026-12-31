//! Sets, case folding and the Unicode tables.

use super::spans;
use crate::tables::{CASE_FOLD, GC_VALUES, GENERAL_CATEGORY, SCRIPT, SCRIPT_VALUES};
use crate::{ClassSet, ErrorKind, MAX_CODE_POINT, Regex, case_fold_partners};

fn set(ranges: &[(u32, u32)]) -> ClassSet {
    ClassSet::from_ranges(ranges)
}

#[test]
fn sets_are_kept_sorted_and_joined() {
    assert_eq!(set(&[]).ranges(), []);
    assert!(set(&[]).is_empty());
    assert_eq!(
        set(&[(5, 9), (1, 2), (3, 3), (8, 12), (20, 20)]).ranges(),
        [(1, 3), (5, 12), (20, 20)]
    );
    assert_eq!(set(&[(9, 5)]).ranges(), [], "a backwards range is empty");
    assert_eq!(set(&[(0, 0), (0, 0)]).ranges(), [(0, 0)]);
    assert_eq!(
        set(&[(0, MAX_CODE_POINT), (5, 6)]).ranges(),
        [(0, MAX_CODE_POINT)]
    );
    assert_eq!(
        set(&[(u32::MAX, u32::MAX), (u32::MAX - 1, u32::MAX)]).ranges(),
        [(u32::MAX - 1, u32::MAX)]
    );
    let mut s = set(&[(10, 20)]);
    s.add(21, 30);
    s.add(0, 3);
    assert_eq!(s.ranges(), [(0, 3), (10, 30)]);
    assert!(
        s.contains('\u{0}') && s.contains('\u{1e}') && !s.contains('\u{4}') && !s.contains('a')
    );
    assert_eq!(s.max(), Some(30));
    assert_eq!(ClassSet::single('x').as_single(), Some('x'));
    assert_eq!(s.as_single(), None);
    assert_eq!(ClassSet::new().max(), None);
}

#[test]
fn set_operations() {
    let mut a = set(&[(1, 5), (10, 15)]);
    a.negate(20);
    assert_eq!(a.ranges(), [(0, 0), (6, 9), (16, 20)]);
    a.negate(20);
    assert_eq!(a.ranges(), [(1, 5), (10, 15)]);
    let mut all = ClassSet::new();
    all.negate(MAX_CODE_POINT);
    assert_eq!(all.ranges(), [(0, MAX_CODE_POINT)]);
    all.negate(MAX_CODE_POINT);
    assert!(all.is_empty());
    let mut clipped = set(&[(0, 300)]);
    clipped.negate(0xFF);
    assert!(clipped.is_empty());
    let mut above = set(&[(300, 400)]);
    above.negate(0xFF);
    assert_eq!(above.ranges(), [(0, 0xFF)]);

    let mut i = set(&[(1, 5), (10, 15)]);
    i.intersect(&set(&[(4, 11), (15, 30)]));
    assert_eq!(i.ranges(), [(4, 5), (10, 11), (15, 15)]);
    let mut d = set(&[(1, 5), (10, 15)]);
    d.difference(&set(&[(4, 11), (15, 30)]));
    assert_eq!(d.ranges(), [(1, 3), (12, 14)]);
    let mut x = set(&[(1, 5), (10, 15)]);
    x.symmetric_difference(&set(&[(4, 11), (15, 30)]));
    assert_eq!(x.ranges(), [(1, 3), (6, 9), (12, 14), (16, 30)]);
    let mut u = set(&[(1, 5)]);
    u.union(&set(&[(6, 7), (0, 0)]));
    assert_eq!(u.ranges(), [(0, 7)]);

    // Against a plain model on a small universe.
    let mut rng = super::Rng(7);
    for _ in 0..300 {
        let pick = |rng: &mut super::Rng| -> (ClassSet, Vec<bool>) {
            let mut ranges = Vec::new();
            let mut model = vec![false; 64];
            for _ in 0..rng.below(5) {
                let lo = rng.below(64) as u32;
                let hi = (lo + rng.below(10) as u32).min(63);
                ranges.push((lo, hi));
                for c in lo..=hi {
                    model[c as usize] = true;
                }
            }
            (ClassSet::from_ranges(&ranges), model)
        };
        let (a, model_a) = pick(&mut rng);
        let (b, model_b) = pick(&mut rng);
        let check = |result: &ClassSet, f: fn(bool, bool) -> bool, what: &str| {
            for c in 0..64u32 {
                let expected = f(model_a[c as usize], model_b[c as usize]);
                assert_eq!(
                    result.contains(char::from_u32(c).unwrap()),
                    expected,
                    "{what} {a:?} {b:?} at {c}"
                );
            }
            for pair in result.ranges().windows(2) {
                assert!(pair[0].1 + 1 < pair[1].0, "{what}: ranges touch");
            }
        };
        let mut r = a.clone();
        r.union(&b);
        check(&r, |x, y| x || y, "union");
        let mut r = a.clone();
        r.intersect(&b);
        check(&r, |x, y| x && y, "intersection");
        let mut r = a.clone();
        r.difference(&b);
        check(&r, |x, y| x && !y, "difference");
        let mut r = a.clone();
        r.symmetric_difference(&b);
        check(&r, |x, y| x != y, "symmetric difference");
        let mut r = a.clone();
        r.negate(63);
        check(&r, |x, _| !x, "negation");
    }
}

#[test]
fn simple_case_folding() {
    assert_eq!(case_fold_partners('k'), ['K', '\u{212A}']);
    assert_eq!(case_fold_partners('K'), ['k', '\u{212A}']);
    assert_eq!(case_fold_partners('\u{212A}'), ['K', 'k']);
    assert_eq!(case_fold_partners('s'), ['S', 'ſ']);
    assert_eq!(case_fold_partners('σ'), ['Σ', 'ς']);
    assert_eq!(case_fold_partners('é'), ['É']);
    assert_eq!(
        case_fold_partners('ß'),
        ['\u{1E9E}'],
        "no fold to two characters"
    );
    assert_eq!(case_fold_partners('ǆ'), ['Ǆ', 'ǅ']);
    assert_eq!(case_fold_partners('\u{1FD3}'), ['\u{390}']);
    assert_eq!(case_fold_partners('\u{FB05}'), ['\u{FB06}']);
    assert_eq!(
        case_fold_partners('\u{1C80}'),
        ['В', 'в'],
        "letters given case after Unicode 8"
    );
    for c in ['7', '_', ' ', '語', 'ı', 'İ', '\u{1F600}', '\u{0}'] {
        assert_eq!(case_fold_partners(c), [] as [char; 0], "{c:?}");
    }
    // Being partners is symmetric and transitive: classes, each listed in full.
    for code in 0..0x20000u32 {
        let c = match char::from_u32(code) {
            Some(c) => c,
            None => continue,
        };
        let partners = case_fold_partners(c);
        for p in &partners {
            let mut back = case_fold_partners(*p);
            back.push(*p);
            back.retain(|x| *x != c);
            back.sort_unstable();
            assert_eq!(back, partners, "{c:?} and {p:?}");
        }
    }
    let mut folded = ClassSet::from_ranges(&[(0x61, 0x7A)]);
    folded.case_fold();
    assert_eq!(
        folded.ranges(),
        [(0x41, 0x5A), (0x61, 0x7A), (0x17F, 0x17F), (0x212A, 0x212A)]
    );
    let before = folded.clone();
    folded.case_fold();
    assert_eq!(folded, before, "folding twice changes nothing");
    let mut ascii = ClassSet::from_ranges(&[(0x58, 0x62), (0x17F, 0x17F)]);
    ascii.case_fold_ascii();
    assert_eq!(
        ascii.ranges(),
        [(0x41, 0x42), (0x58, 0x62), (0x78, 0x7A), (0x17F, 0x17F)]
    );
}

/// The agreement the reference's index relies on (src/text/fold.rs): its `fold_char`
/// key is the same for every pair of characters this engine equates. The key is
/// recomputed here from the standard library as the reference computes it.
#[test]
fn equated_characters_share_the_reference_fold_key() {
    fn single(mut mapped: impl Iterator<Item = char>) -> Option<char> {
        let first = mapped.next()?;
        match mapped.next() {
            None => Some(first),
            Some(_) => None,
        }
    }
    fn fold_char(c: char) -> char {
        if c.is_ascii() {
            return c.to_ascii_lowercase();
        }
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
    let mut pairs = 0usize;
    for code in 0..=MAX_CODE_POINT {
        let c = match char::from_u32(code) {
            Some(c) => c,
            None => continue,
        };
        for p in case_fold_partners(c) {
            pairs += 1;
            assert_eq!(fold_char(c), fold_char(p), "{c:?} (U+{code:04X}) and {p:?}");
        }
    }
    assert!(pairs > 2900, "{pairs}");
}

#[test]
fn case_insensitive_matching() {
    let cases: &[(&str, &str, &[(usize, usize)])] = &[
        ("(?i)kelvin", "\u{212A}ELVIN kelvin", &[(0, 8), (9, 15)]),
        ("(?i)\u{212A}", "kK", &[(0, 1), (1, 2)]),
        ("(?i)straße", "STRASSE Straße STRAẞE", &[(8, 15), (16, 24)]),
        ("(?i)σοφός", "ΣΟΦΌΣ σοφόσ", &[(0, 10), (11, 21)]),
        ("(?i)[^k]", "kK\u{212A}x", &[(5, 6)]),
        ("(?i)[a-z]+", "abcſ\u{212A}é", &[(0, 8)]),
        (r"(?i)\p{Lu}+", "aB1", &[(0, 2)]),
        (r"(?i)\P{Lu}+", "aB1", &[(2, 3)]),
        ("(?i)i", "iIıİ", &[(0, 1), (1, 2)]),
        ("(?i)[[:upper:]]", "aſ1", &[(0, 1), (1, 3)]),
        ("(?i)é", "É", &[(0, 2)]),
        ("(?i:a)a", "Aa AA", &[(0, 2)]),
    ];
    for (pattern, text, expected) in cases {
        let regex = Regex::new(pattern).unwrap();
        assert_eq!(
            spans(&regex, text).as_slice(),
            *expected,
            "{pattern} on {text}"
        );
    }
}

#[test]
fn perl_classes_and_word_boundaries_are_unicode() {
    let word = Regex::new(r"\w+").unwrap();
    assert_eq!(
        spans(&word, "größe e\u{301}t_1 ٣\u{200D}x 語-"),
        [(0, 7), (8, 14), (15, 21), (22, 25)]
    );
    assert_eq!(
        spans(&Regex::new(r"\d+").unwrap(), "12 ٣٤ ½ ²"),
        [(0, 2), (3, 7)]
    );
    assert_eq!(
        spans(
            &Regex::new(r"\s+").unwrap(),
            "a \t\u{a0}\u{2028}\u{3000}b\u{200b}"
        ),
        [(1, 11)]
    );
    assert_eq!(spans(&Regex::new(r"\W+").unwrap(), "é-語"), [(2, 3)]);
    assert_eq!(
        spans(&Regex::new(r"\b").unwrap(), "é 語"),
        [(0, 0), (2, 2), (3, 3), (6, 6)]
    );
    assert_eq!(
        spans(&Regex::new(r"\B").unwrap(), "é 語"),
        [] as [(usize, usize); 0]
    );
    assert_eq!(
        spans(&Regex::new(r"\<\w").unwrap(), "ab cd"),
        [(0, 1), (3, 4)]
    );
    assert_eq!(
        spans(&Regex::new(r"\w\>").unwrap(), "ab cd"),
        [(1, 2), (4, 5)]
    );
    assert_eq!(
        spans(&Regex::new(r"\b{start-half}.").unwrap(), "ab-"),
        [(0, 1)]
    );
    assert_eq!(
        spans(&Regex::new(r".\b{end-half}").unwrap(), "ab-"),
        [(1, 2), (2, 3)]
    );
    for (c, word, alphabetic, alphanumeric, space) in [
        ('a', true, true, true, false),
        ('_', true, false, false, false),
        ('7', true, false, true, false),
        ('٣', true, false, true, false),
        ('½', false, false, true, false),
        ('\u{301}', true, false, false, false),
        ('\u{200D}', true, false, false, false),
        ('語', true, true, true, false),
        ('Ⅷ', true, true, true, false),
        (' ', false, false, false, true),
        ('\u{2028}', false, false, false, true),
        ('-', false, false, false, false),
        ('\u{1F600}', false, false, false, false),
    ] {
        assert_eq!(crate::is_word(c), word, "{c:?}");
        assert_eq!(crate::is_alphabetic(c), alphabetic, "{c:?}");
        assert_eq!(crate::is_alphanumeric(c), alphanumeric, "{c:?}");
        assert_eq!(crate::is_whitespace(c), space, "{c:?}");
    }
    assert!(crate::is_word_ascii('_') && !crate::is_word_ascii('é'));
}

#[test]
fn unicode_classes_by_name() {
    let cases: &[(&str, &str, &[(usize, usize)])] = &[
        (r"\pL+", "ab1é", &[(0, 2), (3, 5)]),
        (r"\p{Lu}", "aBc", &[(1, 2)]),
        (r"\p{Uppercase_Letter}", "aBc", &[(1, 2)]),
        (r"\p{ lowercase-LETTER }", "aB", &[(0, 1)]),
        (r"\p{isLu}", "aB", &[(1, 2)]),
        (r"\p{gc=Nd}+", "a12٣", &[(1, 5)]),
        (r"\p{General_Category:Decimal_Number}+", "a12", &[(1, 3)]),
        (r"\p{Greek}+", "abc σοφός", &[(4, 14)]),
        (r"\p{sc=Grek}+", "abc σοφός", &[(4, 14)]),
        (r"\p{Script=Han}+", "a語言b", &[(1, 7)]),
        (r"\p{sc!=Latin}+", "ab語cd", &[(2, 5)]),
        (r"\P{sc!=Latin}+", "ab語cd", &[(0, 2), (5, 7)]),
        (r"\PL+", "ab1 c", &[(2, 4)]),
        (r"\p{Alphabetic}+", "aⅧ1", &[(0, 4)]),
        (r"\p{Lowercase}+", "aªB", &[(0, 3)]),
        (r"\p{Upper}+", "aBⒶ", &[(1, 5)]),
        (r"\p{White_Space}+", "a \u{a0}b", &[(1, 4)]),
        (r"\p{Any}+", "a語", &[(0, 4)]),
        (r"\p{ASCII}+", "a語b", &[(0, 1), (4, 5)]),
        (r"\p{Assigned}+", "a\u{378}b", &[(0, 1), (3, 4)]),
        (r"\p{Cn}+", "a\u{378}b", &[(1, 3)]),
        (r"\p{Sc}+", "a$€", &[(1, 5)]),
        (r"\p{cf}+", "a\u{200d}b", &[(1, 4)]),
        (r"\p{lc}+", "aB1", &[(0, 2)]),
        (r"[\p{Greek}&&\p{Lu}]+", "Σσ", &[(0, 2)]),
        (r"[\pL--\p{Latin}]+", "aσb", &[(1, 3)]),
    ];
    for (pattern, text, expected) in cases {
        let regex = match Regex::new(pattern) {
            Ok(regex) => regex,
            Err(e) => panic!("{pattern}: {e}"),
        };
        assert_eq!(
            spans(&regex, text).as_slice(),
            *expected,
            "{pattern} on {text}"
        );
    }
    let errors: &[(&str, ErrorKind)] = &[
        (r"\p{NoSuchClass}", ErrorKind::UnicodePropertyNotFound),
        (r"\pé", ErrorKind::UnicodePropertyNotFound),
        (r"\p{gc=Nope}", ErrorKind::UnicodePropertyValueNotFound),
        (r"\p{sc=Nope}", ErrorKind::UnicodePropertyValueNotFound),
        (r"\p{Cs}", ErrorKind::UnicodePropertyValueNotFound),
        (r"\p{Unknown}", ErrorKind::UnicodePropertyValueNotFound),
        (r"\p{foo=bar}", ErrorKind::UnicodePropertyNotFound),
        // Properties of Unicode this engine has no table for (see NOTES.md).
        (r"\p{Emoji}", ErrorKind::UnicodePropertyNotFound),
        (r"\p{scx=Greek}", ErrorKind::UnicodePropertyNotFound),
        (r"\p{Age=6.0}", ErrorKind::UnicodePropertyNotFound),
        (
            r"\p{Changes_When_Casemapped}",
            ErrorKind::UnicodePropertyNotFound,
        ),
    ];
    for (pattern, kind) in errors {
        match Regex::new(pattern) {
            Ok(_) => panic!("{pattern} compiled"),
            Err(e) => assert_eq!(e.kind(), kind, "{pattern}"),
        }
    }
}

#[test]
fn general_categories() {
    for (c, name) in [
        ('A', "Lu"),
        ('a', "Ll"),
        ('ǅ', "Lt"),
        ('ʰ', "Lm"),
        ('語', "Lo"),
        ('\u{301}', "Mn"),
        ('7', "Nd"),
        ('Ⅷ', "Nl"),
        ('½', "No"),
        ('_', "Pc"),
        ('-', "Pd"),
        ('(', "Ps"),
        (')', "Pe"),
        ('!', "Po"),
        ('+', "Sm"),
        ('$', "Sc"),
        ('^', "Sk"),
        ('©', "So"),
        (' ', "Zs"),
        ('\u{2028}', "Zl"),
        ('\u{2029}', "Zp"),
        ('\n', "Cc"),
        ('\u{200D}', "Cf"),
        ('\u{E000}', "Co"),
        ('\u{378}', "Cn"),
        ('\u{10FFFF}', "Cn"),
    ] {
        assert_eq!(crate::general_category(c), name, "{c:?}");
    }
    assert_eq!(crate::UNICODE_VERSION, (16, 0, 0));
}

#[test]
fn the_tables_are_well_formed() {
    for table in [GENERAL_CATEGORY, SCRIPT] {
        assert_eq!(table[0].0, 0, "a partition starts at 0");
        for pair in table.windows(2) {
            assert!(pair[0].0 < pair[1].0, "sorted by start");
            assert_ne!(pair[0].1, pair[1].1, "neighbours differ");
        }
        assert!(table[table.len() - 1].0 <= MAX_CODE_POINT);
    }
    for entry in GENERAL_CATEGORY {
        assert!(entry.1 < 30);
    }
    for pair in GC_VALUES.windows(2) {
        assert!(pair[0].0 < pair[1].0);
    }
    for pair in SCRIPT_VALUES.windows(2) {
        assert!(pair[0].0 < pair[1].0);
    }
    for pair in CASE_FOLD.windows(2) {
        assert!(pair[0].0 <= pair[1].0, "sorted by lo");
    }
    for (lo, hi, stride, delta) in CASE_FOLD {
        assert!(lo <= hi && (*stride == 1 || *stride == 2) && *delta != 0);
        assert_eq!((hi - lo) % stride, 0);
        assert!(
            *lo as i64 + *delta as i64 >= 0 && *hi as i64 + *delta as i64 <= MAX_CODE_POINT as i64
        );
    }
}
