//! The four tests of the reference that `exo_text` left owed because they need a regex
//! engine: the planner against the engine (`src/text/plan.rs`), and the fold against
//! the engine's case-insensitive matching (`src/text/fold.rs`).

use std::collections::BTreeSet;

use exo_regex::{Regex, RegexBuilder, case_fold_partners};
use exo_text::fold::fold_char;
use exo_text::plan::{Pattern, SearchMode, plan, regex_query};

use crate::matcher::{Matcher, engine_config};
use crate::testkit::Rng;

/// The reference's `Pattern::regexes()[0]` for a regular expression: the engine with
/// the search's flags, and no fast path in the way.
fn engine(p: &Pattern) -> Option<Regex> {
    assert_eq!(p.mode, SearchMode::Regex);
    Regex::with_config(&p.query, &engine_config(p.case_sensitive)).ok()
}

/// Random expressions over random lines: whenever the engine finds a match in a line,
/// the planned requirement accepts that line. This is the property that makes the
/// index safe to use for regex search.
#[test]
fn a_planned_requirement_never_rejects_a_matching_line() {
    const PIECES: &[&str] = &[
        "abc",
        "abcd",
        "price",
        "Quote",
        "x",
        "ab",
        "_id",
        "é",
        "größe",
        "σοφός",
        "k",
        "s",
        r"\.",
        r"\(",
        r"\)",
        r"\[",
        r"\\",
        r"\{",
        r"\}",
        r"\t",
        " ",
        "::",
        "->",
        r"\+",
        ".",
        r"\w",
        r"\d",
        r"\s",
        r"\S",
        "[a-c]",
        "[^x]",
        r"[\]a]",
        "[]x]",
        r"\pL",
        r"\p{Lu}",
        "^",
        "$",
        r"\b",
        r"\B",
        r"\A",
        r"\z",
        r"\<",
        r"\>",
        "(?i)",
        "(?s)",
        "(?m)",
        "(?U)",
        "(?-i)",
    ];
    const REPS: &[&str] = &[
        "", "", "", "", "*", "+", "?", "{2}", "{0,2}", "{1,}", "*?", "+?", "{1}",
    ];

    fn gen_concat(rng: &mut Rng, depth: usize) -> String {
        let mut out = String::new();
        for _ in 0..1 + rng.below(4) {
            if depth < 3 && rng.below(5) == 0 {
                let open = *rng.pick(&["(", "(?:", "(?P<n>", "(?i:"]);
                // A capture name may be used once, so nested groups stay unnamed.
                let open = if open == "(?P<n>" && depth > 0 {
                    "("
                } else {
                    open
                };
                out.push_str(open);
                out.push_str(&gen_alt(rng, depth + 1));
                out.push(')');
                out.push_str(rng.pick(REPS));
            } else {
                let piece = *rng.pick(PIECES);
                out.push_str(piece);
                let is_item = !piece.starts_with("(?")
                    && !matches!(
                        piece,
                        "^" | "$" | r"\b" | r"\B" | r"\A" | r"\z" | r"\<" | r"\>"
                    );
                if is_item {
                    out.push_str(rng.pick(REPS));
                }
            }
        }
        out
    }

    fn gen_alt(rng: &mut Rng, depth: usize) -> String {
        let mut out = gen_concat(rng, depth);
        while rng.below(4) == 0 {
            out.push('|');
            out.push_str(&gen_concat(rng, depth));
        }
        out
    }

    const WORDS: &[&str] = &[
        "abc",
        "abcd",
        "ABC",
        "price",
        "PRICE",
        "quote",
        "Quote",
        "x",
        "ab",
        "_id",
        "é",
        "É",
        "GRÖSSE",
        "größe",
        "Größe",
        "σοφός",
        "ΣΟΦΌΣ",
        "σοφόσ",
        "k",
        "\u{212A}",
        "s",
        "ſ",
        ".",
        "(",
        ")",
        "[",
        "\\",
        "{",
        "}",
        "\t",
        " ",
        "::",
        "->",
        "+",
        "7",
        "abcabc",
        "xx",
    ];

    let mut rng = Rng(0x1234_5678_9ABC_DEF1);
    let lines: Vec<String> = (0..400)
        .map(|_| {
            (0..rng.below(8))
                .map(|_| *rng.pick(WORDS))
                .collect::<String>()
        })
        .collect();
    let (mut compiled, mut selective, mut matched) = (0, 0, 0);
    for _ in 0..3000 {
        let source = gen_alt(&mut rng, 0);
        for case_sensitive in [true, false] {
            let p = Pattern {
                query: source.clone(),
                mode: SearchMode::Regex,
                case_sensitive,
            };
            let Some(regex) = engine(&p) else {
                continue;
            };
            compiled += 1;
            let query = plan(&p);
            if !query.is_all() {
                selective += 1;
            }
            // The fast path must agree with the engine wherever it steps in.
            let fast = Matcher::new(&p).unwrap();
            let mut scratch = exo_regex::Scratch::new();
            for line in &lines {
                let is_match = regex.is_match_with(&mut scratch, line);
                if fast.literal_terms() == 1 && !line.contains(['\n', '\r']) {
                    assert_eq!(
                        fast.terms_matching(line) == 1,
                        is_match,
                        "{source:?} on {line:?}"
                    );
                }
                if is_match {
                    matched += 1;
                    assert!(
                        query.accepts(line),
                        "{source:?} matches {line:?}, and the plan {query:?} rejects it"
                    );
                }
            }
        }
    }
    assert!(
        compiled > 3000,
        "most generated expressions compile ({compiled})"
    );
    assert!(
        selective > 500,
        "many plans require something ({selective})"
    );
    assert!(matched > 10_000, "matches were checked ({matched})");
}

/// Noise instead of expressions: strings of the characters that mean something in the
/// syntax, most of them invalid. Reading one must never panic, and for those that do
/// compile the requirement must still hold.
#[test]
fn noise_is_read_without_panic_and_without_a_wrong_requirement() {
    let alphabet: Vec<char> = r"aabbc(|)[]{}*+?\.^$-,:<>!=#&~ 0123PpxiUusmdwSbBAzté"
        .chars()
        .collect();
    let lines = [
        "", "a", "ab", "abc", "aabb", "abab", "a.b", "a(b)c", "[ab]", "a{2}", "a\\b", "ab c",
        "aab bc", "abcabc", "xabcx", "é", "abé", "tab\tc", "a-b,c", "<a>", "a|b", "a*b+c?",
    ];
    let mut rng = Rng(0xDEAD_BEEF_0BAD_F00D);
    let (mut compiled, mut selective) = (0, 0);
    for _ in 0..30_000 {
        let source: String = (0..1 + rng.below(10))
            .map(|_| *rng.pick(&alphabet))
            .collect();
        let query = regex_query(&source);
        let p = Pattern {
            query: source.clone(),
            mode: SearchMode::Regex,
            case_sensitive: rng.below(2) == 0,
        };
        let Some(regex) = engine(&p) else {
            assert!(Matcher::new(&p).is_err(), "{source:?}");
            continue;
        };
        compiled += 1;
        selective += usize::from(!query.is_all());
        let fast = Matcher::new(&p).unwrap();
        for line in lines {
            let is_match = regex.is_match(line);
            assert_eq!(
                fast.terms_matching(line) == 1,
                is_match,
                "{source:?} on {line:?}"
            );
            if is_match {
                assert!(
                    query.accepts(line),
                    "{source:?} matches {line:?}, and the plan {query:?} rejects it"
                );
            }
        }
    }
    assert!(compiled > 3000, "{compiled}");
    assert!(selective > 50, "{selective}");
    // Longer than any real query, and deeply nested: still no panic.
    let _ = regex_query(&"(a|".repeat(5000));
    let _ = regex_query(&"[".repeat(5000));
    let _ = regex_query(&"\\".repeat(5000));
    let _ = regex_query(&"a{".repeat(5000));
    let _ = plan(&Pattern {
        query: "\u{1F600}".repeat(4000),
        mode: SearchMode::Literal,
        case_sensitive: false,
    });
}

fn single(mut mapped: impl Iterator<Item = char>) -> Option<char> {
    let first = mapped.next()?;
    match mapped.next() {
        None => Some(first),
        Some(_) => None,
    }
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

/// The property the index relies on, checked against the regex engine: whenever `(?i)`
/// makes a character match another one, the two share a fold key.
///
/// The reference runs `(?i)\x{..}` over a text of all cased characters. The same is
/// done here with `exo_regex`, and the engine's answer is also held against its own
/// table (`case_fold_partners`), so that the two cannot drift apart.
#[test]
fn characters_the_regex_engine_equates_share_a_key() {
    let cased = cased();
    assert!(cased.len() > 2000, "the standard library knows case pairs");
    let haystack: String = cased.iter().collect();
    let mut pairs = 0;
    let mut scratch = exo_regex::Scratch::new();
    for c in &cased {
        let re = Regex::new(&format!("(?i)\\x{{{:X}}}", *c as u32)).unwrap();
        let mut equated: Vec<char> = Vec::new();
        let mut at = 0;
        while let Some(m) = re.find_at_with(&mut scratch, &haystack, at) {
            let d = m.as_str().chars().next().unwrap();
            assert_eq!(
                fold_char(d),
                fold_char(*c),
                "(?i) equates {c:?} (U+{:04X}) and {d:?} (U+{:04X})",
                *c as u32,
                d as u32
            );
            equated.push(d);
            pairs += 1;
            at = m.end();
        }
        let mut table: Vec<char> = case_fold_partners(*c)
            .into_iter()
            .filter(|d| cased.contains(d))
            .collect();
        table.push(*c);
        table.sort();
        assert_eq!(equated, table, "U+{:04X}", *c as u32);
    }
    assert!(pairs > cased.len(), "the pairs were really compared");
}

/// No character outside the set just checked is equated with one inside it, and the
/// regex engine knows no case-mapped character the standard library lacks. Together
/// with the test above this covers every character.
///
/// The reference asks the engine for `\p{Changes_When_Casemapped}`, a property
/// `exo_regex` has no table for. What it stood for is asked of the engine's folding
/// table directly: every character with a folding partner (the characters `(?i)` can
/// change the meaning of) is in the checked set, and so is each partner; and each pair
/// shares a fold key.
#[test]
fn no_case_pair_reaches_outside_the_checked_set() {
    let cased = cased();
    let mut with_partners = 0;
    for d in '\0'..=char::MAX {
        let partners = case_fold_partners(d);
        if partners.is_empty() {
            continue;
        }
        with_partners += 1;
        assert!(
            cased.contains(&d),
            "the regex engine case-maps {d:?} (U+{:04X}) and the standard library does not",
            d as u32
        );
        for partner in partners {
            assert!(
                cased.contains(&partner),
                "{partner:?} (U+{:04X}) is equated with a cased character and was not checked",
                partner as u32
            );
            assert_eq!(
                fold_char(partner),
                fold_char(d),
                "U+{:04X} and U+{:04X}",
                d as u32,
                partner as u32
            );
        }
    }
    assert!(with_partners > 2000, "{with_partners}");
    // The reference's first half as it stands: a case-insensitive class of every cased
    // character matches nothing outside the set. One class of some 2,900 ranges.
    let mut class = String::from("[");
    let mut run: Option<(u32, u32)> = None;
    for c in &cased {
        let v = *c as u32;
        run = match run {
            Some((a, b)) if b + 1 == v => Some((a, v)),
            Some((a, b)) => {
                class.push_str(&format!("\\x{{{a:X}}}-\\x{{{b:X}}}"));
                Some((v, v))
            }
            None => Some((v, v)),
        };
    }
    if let Some((a, b)) = run {
        class.push_str(&format!("\\x{{{a:X}}}-\\x{{{b:X}}}"));
    }
    class.push(']');
    let closure = RegexBuilder::new(&class)
        .case_insensitive(true)
        .build()
        .unwrap();
    let mut scratch = exo_regex::Scratch::new();
    let mut outside = 0u32;
    let mut buffer = [0u8; 4];
    for d in '\0'..=char::MAX {
        if closure.is_match_with(&mut scratch, d.encode_utf8(&mut buffer)) {
            assert!(
                cased.contains(&d),
                "{d:?} (U+{:04X}) is equated with a cased character and was not checked",
                d as u32
            );
        } else {
            outside += 1;
        }
    }
    assert!(outside > 1_000_000);
    // `single` is what the fold uses; a character it maps one to one is cased.
    assert_eq!(single('ß'.to_uppercase()), None);
}
