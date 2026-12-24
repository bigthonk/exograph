//! The matcher: the reference's tests of `src/text/verify.rs` and of
//! `Pattern::regexes` (`src/text/mod.rs`), and the literal fast path against the
//! engine.

use exo_regex::{Regex, escape};
use exo_text::plan::{MAX_QUERY_BYTES, MAX_QUERY_WORDS, Pattern, SearchMode};
use exo_text::verify::{
    LineMatch, LineMatcher, TextMatch, count_lines, match_by_line, terms_matching,
};

use crate::matcher::{Matcher, SearchError, engine_config, regex_literal, required_literals};
use crate::needle::Needle;
use crate::testkit::{Rng, pattern};

fn try_matcher(
    query: &str,
    mode: SearchMode,
    case_sensitive: bool,
) -> Result<Matcher, SearchError> {
    Matcher::new(&pattern(query, mode, case_sensitive))
}

/// Both matchers of a pattern: with the literal fast path, and through the VM alone.
/// Every expectation below is held against both.
fn both(query: &str, mode: SearchMode, case_sensitive: bool) -> [Matcher; 2] {
    let p = pattern(query, mode, case_sensitive);
    [
        Matcher::with_options(&p, true).unwrap(),
        Matcher::with_options(&p, false).unwrap(),
    ]
}

fn lines_of(query: &str, mode: SearchMode, case_sensitive: bool, text: &str) -> Vec<u32> {
    let [fast, vm] = both(query, mode, case_sensitive);
    let found = fast.match_text(text);
    assert_eq!(
        found,
        vm.match_text(text),
        "{query:?}: the fast path and the VM"
    );
    assert_eq!(found, match_by_line(&vm, text), "{query:?}: the definition");
    assert_eq!(
        found,
        match_by_line(&fast, text),
        "{query:?}: the definition, fast"
    );
    match found {
        Some(found) => found.lines.iter().map(|l| l.line).collect(),
        None => Vec::new(),
    }
}

fn matched(query: &str, mode: SearchMode, case_sensitive: bool, text: &str) -> Option<TextMatch> {
    let [fast, vm] = both(query, mode, case_sensitive);
    let found = fast.match_text(text);
    assert_eq!(found, vm.match_text(text), "{query:?}");
    found
}

const TEXT: &str = "fn price() {}\r\n\nstruct Quote;\n  let price = quote(price);\nlast price";

#[test]
fn literal_lines() {
    assert_eq!(
        lines_of("price", SearchMode::Literal, true, TEXT),
        [1, 4, 5]
    );
    assert_eq!(
        matched("price", SearchMode::Literal, true, TEXT)
            .unwrap()
            .term_lines,
        [3],
        "lines, not occurrences"
    );
    assert_eq!(lines_of("QUOTE", SearchMode::Literal, false, TEXT), [3, 4]);
    assert_eq!(matched("QUOTE", SearchMode::Literal, true, TEXT), None);
    assert_eq!(matched("price", SearchMode::Literal, true, ""), None);
}

#[test]
fn a_match_never_spans_lines() {
    assert_eq!(
        matched("{}\r\n\nstruct", SearchMode::Literal, true, TEXT),
        None
    );
    assert_eq!(matched("Quote;\n", SearchMode::Literal, true, TEXT), None);
    assert_eq!(
        matched(r"Quote;\s+let", SearchMode::Regex, true, TEXT),
        None,
        "\\s does not reach over the line feed"
    );
    assert_eq!(
        lines_of(r"[^x]+", SearchMode::Regex, true, "ab\ncd\n"),
        [1, 2]
    );
    // A regular expression that is a literal with a line feed in it is still tried on
    // single lines.
    assert_eq!(
        matched(r"Quote;\nlet", SearchMode::Regex, true, "Quote;\nlet"),
        None
    );
    assert_eq!(matched("a\\\nb", SearchMode::Regex, true, "a\nb"), None);
}

#[test]
fn regex_anchors_are_line_ends_and_a_carriage_return_is_not_text() {
    assert_eq!(
        lines_of(r"\{\}$", SearchMode::Regex, true, TEXT),
        [1],
        "the \\r of a \\r\\n ending is not part of the line"
    );
    assert_eq!(lines_of(r"^$", SearchMode::Regex, true, TEXT), [2]);
    assert_eq!(lines_of(r"^\s+let", SearchMode::Regex, true, TEXT), [4]);
    assert_eq!(
        lines_of(r"\Alast", SearchMode::Regex, true, TEXT),
        [5],
        "each line is a text of its own"
    );
    assert!(
        Matcher::new(&Pattern::default()).is_err(),
        "an empty query is refused before it gets here"
    );
    assert_eq!(
        lines_of("x*", SearchMode::Regex, true, "a\n\nb"),
        [1, 2, 3],
        "an expression that matches the empty string matches every line"
    );
    assert_eq!(matched("x*", SearchMode::Regex, true, ""), None);
    // A lone carriage return is content.
    assert_eq!(
        lines_of("a\rb", SearchMode::Literal, true, "a\rb\nab\r\n"),
        [1]
    );
    assert_eq!(
        lines_of("b\r", SearchMode::Literal, true, "ab\r\nab\r"),
        [2],
        "kept at the very end, where no line feed follows"
    );
}

#[test]
fn words_need_every_word_in_the_file_and_mark_lines_with_any() {
    let m = matched("QUOTE price", SearchMode::Words, false, TEXT).unwrap();
    assert_eq!(
        m.lines,
        [
            LineMatch {
                line: 1,
                terms: 0b10
            },
            LineMatch {
                line: 3,
                terms: 0b01
            },
            LineMatch {
                line: 4,
                terms: 0b11
            },
            LineMatch {
                line: 5,
                terms: 0b10
            },
        ]
    );
    assert_eq!(m.term_lines, [2, 3]);
    assert_eq!(m.lines[2].distinct_terms(), 2);
    assert_eq!(
        matched("price absent", SearchMode::Words, false, TEXT),
        None
    );
    assert_eq!(
        matched("quote price", SearchMode::Words, true, TEXT)
            .unwrap()
            .term_lines,
        [1, 3]
    );
}

#[test]
fn many_words_share_the_last_bit() {
    let words: Vec<String> = (0..40).map(|i| format!("w{i:02}x")).collect();
    let text = words.join("\n");
    let m = matched(&words.join(" "), SearchMode::Words, true, &text).unwrap();
    assert_eq!(m.lines.len(), 40);
    assert_eq!(m.lines[5].terms, 1 << 5);
    assert_eq!(m.lines[31].terms, 1 << 31);
    assert_eq!(m.lines[39].terms, 1 << 31);
    assert_eq!(m.term_lines.len(), 40);
}

#[test]
fn path_terms() {
    for m in both("price quote", SearchMode::Words, false) {
        assert_eq!(Matcher::terms(&m), 2);
        assert_eq!(m.terms_matching("src/Price.rs"), 1);
        assert_eq!(m.terms_matching("src/price_quote.rs"), 2);
        assert_eq!(m.terms_matching("README.md"), 0);
        assert_eq!(
            terms_matching(&m, "src/price_quote.rs"),
            2,
            "through the trait"
        );
        assert!(!LineMatcher::is_match(&m, 7, "price"), "no such expression");
    }
}

/// `Pattern::regexes` of the reference, through the matcher.
#[test]
fn patterns_compile_per_mode() {
    let text = "struct Quote;\nFn Price(a.b) {}\n";
    for lit in both("price(a.b)", SearchMode::Literal, false) {
        assert_eq!(Matcher::terms(&lit), 1);
        assert!(
            lit.match_text(text).is_some(),
            "the dot and the brackets are literal, the case is folded"
        );
        assert_eq!(lit.terms_matching("price(aXb)"), 0);
    }
    assert_eq!(matched("price(a.b)", SearchMode::Literal, true, text), None);
    assert_eq!(
        lines_of("^fn price", SearchMode::Regex, false, text),
        [2],
        "^ matches at a line start"
    );

    let err = try_matcher("(unclosed", SearchMode::Regex, false).unwrap_err();
    assert_eq!(err.code, "invalid_argument");
    assert_eq!(err.field, Some("query"));
    assert_eq!(
        err.message,
        "query: not a valid regular expression: regex parse error:\n    (unclosed\n    ^\nerror: unclosed group"
    );

    let words = try_matcher("quote  price", SearchMode::Words, false).unwrap();
    assert_eq!(Matcher::terms(&words), 2);
    assert_eq!(words.match_text(text).unwrap().term_lines, [1, 1]);
    // A repeated word is one expression; more words or bytes than the limits are
    // refused before anything is compiled or scanned.
    assert_eq!(
        Matcher::terms(&try_matcher("price Price  price total", SearchMode::Words, false).unwrap()),
        2
    );
    assert_eq!(
        Matcher::terms(&try_matcher("price Price", SearchMode::Words, true).unwrap()),
        2
    );
    let many: String = (0..=MAX_QUERY_WORDS).map(|i| format!("w{i} ")).collect();
    let err = try_matcher(&many, SearchMode::Words, false).unwrap_err();
    assert_eq!(
        err.message,
        "query: the query has 65 different words; at most 64 are searched for in one call"
    );
    let same: String = "e ".repeat(2000);
    assert_eq!(
        Matcher::terms(&try_matcher(&same, SearchMode::Words, false).unwrap()),
        1
    );
    let long = "a".repeat(MAX_QUERY_BYTES + 1);
    for mode in [SearchMode::Literal, SearchMode::Regex, SearchMode::Words] {
        let err = try_matcher(&long, mode, false).unwrap_err();
        assert_eq!(err.code, "invalid_argument", "{mode:?}");
        assert_eq!(
            err.message,
            "query: the query is 4097 bytes long; at most 4096 are searched for (a query is matched within single lines)"
        );
    }
    for empty in ["", "   ", "\u{0}", "\t\n"] {
        let err = try_matcher(empty, SearchMode::Words, false).unwrap_err();
        assert_eq!(err.message, "query: the query is empty", "{empty:?}");
    }
    // Control characters separate words.
    assert_eq!(
        Matcher::terms(&try_matcher("wid\u{0}get", SearchMode::Words, false).unwrap()),
        2
    );
}

/// The fast path is an optimisation of the definition and nothing else (the
/// reference's `the_whole_text_pass_equals_the_line_by_line_definition`, with the
/// substring search and the VM's whole-text pass both held against the definition).
#[test]
fn the_whole_text_pass_equals_the_line_by_line_definition() {
    let pieces = [
        "price",
        "Price",
        "quote",
        "x",
        "é",
        "É",
        "ſ",
        "s",
        " ",
        "\t",
        "\n",
        "\n",
        "\r\n",
        "\r",
        "",
        "(",
        ".",
        "pricequote",
        "\n\n",
        "k",
        "\u{212A}",
        "K",
        "S",
    ];
    let queries = [
        "price",
        "PRICE",
        "x",
        "é",
        "s",
        " ",
        "(",
        ".",
        "price quote",
        "x é",
        "quote x price",
        "pricequote",
        "e\tq",
        "\t",
        "k",
        "\u{212A}",
        "ſ",
        "K s",
        "ce\rq",
        "e\nq",
        "\r",
    ];
    let mut rng = Rng(7);
    let mut hits = 0;
    for _ in 0..500 {
        let text: String = (0..rng.below(30)).map(|_| *rng.pick(&pieces)).collect();
        assert_eq!(
            exo_text::verify::split_lines(&text).len() as u64,
            count_lines(text.as_bytes()),
            "the line rule is the one blob.lines uses: {text:?}"
        );
        assert_eq!(text.lines().count() as u64, count_lines(text.as_bytes()));
        for query in queries {
            for mode in [SearchMode::Literal, SearchMode::Words] {
                for case_sensitive in [true, false] {
                    let p = pattern(query, mode, case_sensitive);
                    // A query of nothing but whitespace has no words.
                    let Ok(fast) = Matcher::with_options(&p, true) else {
                        assert!(query.trim().is_empty() && mode == SearchMode::Words);
                        continue;
                    };
                    let vm = Matcher::with_options(&p, false).unwrap();
                    assert_eq!(fast.literal_terms(), Matcher::terms(&fast));
                    assert_eq!(vm.literal_terms(), 0);
                    let found = fast.match_text(&text);
                    let by_line = match_by_line(&vm, &text);
                    assert_eq!(
                        found, by_line,
                        "{query:?} {mode:?} {case_sensitive} in {text:?}"
                    );
                    assert_eq!(
                        vm.match_text(&text),
                        by_line,
                        "{query:?} {mode:?} in {text:?} (VM)"
                    );
                    hits += found.map_or(0, |f| f.lines.len());
                }
            }
        }
    }
    assert!(hits > 5000, "{hits}");
}

/// A needle finds exactly what the engine finds for the escaped literal, at the same
/// place, in either case mode, with every character that folds oddly in play.
#[test]
fn a_needle_is_the_escaped_literal() {
    let alphabet: Vec<char> = "abkKsS \u{212A}\u{17F}σςΣéÉßẞ.(語\u{1F600}ǅǆǄ\u{130}iI\tµΜμ"
        .chars()
        .collect();
    let mut rng = Rng(99);
    let (mut found_some, mut folded) = (0, 0);
    for round in 0..4000 {
        let text: String = (0..rng.below(24)).map(|_| *rng.pick(&alphabet)).collect();
        let chars: Vec<char> = text.chars().collect();
        // A piece of the text (often with the case changed), or anything at all.
        let literal: String = if !chars.is_empty() && rng.below(4) > 0 {
            let start = rng.below(chars.len());
            let len = 1 + rng.below((chars.len() - start).min(5));
            let piece: String = chars[start..start + len].iter().collect();
            match rng.below(3) {
                0 => piece.to_uppercase(),
                1 => piece.to_lowercase(),
                _ => piece,
            }
        } else {
            (0..1 + rng.below(3))
                .map(|_| *rng.pick(&alphabet))
                .collect()
        };
        for case_sensitive in [true, false] {
            let needle = Needle::new(&literal, case_sensitive);
            let regex =
                Regex::with_config(&escape(&literal), &engine_config(case_sensitive)).unwrap();
            assert_eq!(needle.len(), literal.chars().count());
            let mut at = 0;
            loop {
                let want = regex.find_at(&text, at).map(|m| m.start());
                assert_eq!(
                    needle.find(text.as_bytes(), at),
                    want,
                    "round {round}: {literal:?} in {text:?} from {at}, case_sensitive {case_sensitive}"
                );
                match want {
                    Some(start) => {
                        found_some += 1;
                        if !case_sensitive && !text[start..].starts_with(&literal) {
                            folded += 1;
                        }
                        // On from the next character.
                        at = start + text[start..].chars().next().map_or(1, char::len_utf8);
                    }
                    None => break,
                }
            }
            assert_eq!(needle.is_match(&text), regex.is_match(&text));
        }
    }
    assert!(found_some > 5000, "{found_some}");
    assert!(folded > 500, "{folded}");
    // The corners.
    let empty = Needle::new("", false);
    assert!(empty.is_empty());
    assert_eq!(empty.find(b"ab", 0), Some(0));
    assert_eq!(empty.find(b"ab", 2), Some(2));
    assert_eq!(empty.find(b"ab", 3), None);
    let n = Needle::new("ab", true);
    assert_eq!(n.find(b"ab", usize::MAX), None);
    assert_eq!(n.find(b"", 0), None);
    assert_eq!(n.find(b"a", 0), None);
    assert_eq!(n.find(b"xxab", 3), None);
    assert!(Needle::new("a\nb", true).has_line_break());
    assert!(Needle::new("a\r", true).has_line_break());
    assert!(!Needle::new("a b", true).has_line_break());
    // The Kelvin sign is three bytes and `k` one: the anchor is found all the same.
    assert_eq!(
        Needle::new("xkz", false).find("..x\u{212A}z".as_bytes(), 0),
        Some(2)
    );
    assert_eq!(Needle::new("x\u{212A}z", false).find(b"..xKz", 0), Some(2));
    assert_eq!(
        Needle::new("xkz", true).find("..x\u{212A}z".as_bytes(), 0),
        None
    );
}

/// Which regular expressions are literals, and that the claim is exact.
#[test]
fn regular_expressions_that_are_literals() {
    let lit = |source: &str, case_sensitive: bool| regex_literal(source, case_sensitive);
    for case_sensitive in [true, false] {
        assert_eq!(
            lit("fold_char", case_sensitive).as_deref(),
            Some("fold_char")
        );
        assert_eq!(lit(r"a\.b\(c\)", case_sensitive).as_deref(), Some("a.b(c)"));
        assert_eq!(lit(r"\x66old", case_sensitive).as_deref(), Some("fold"));
        assert_eq!(lit("x", case_sensitive).as_deref(), Some("x"));
        assert_eq!(lit("größe σ", case_sensitive).as_deref(), Some("größe σ"));
        assert_eq!(
            lit("(?x) fold _ char", case_sensitive).as_deref(),
            Some("fold_char")
        );
        assert_eq!(lit(r"a\tb", case_sensitive).as_deref(), Some("a\tb"));
        for not in [
            "a.c", "a|b", "a*", "^a", "a$", r"\bab", "[ab]c", "(ab)", "a{2}", r"\w", "", "(?:)",
            "(a", "(?i)abc", "a(?i)b", "(?i:a)b",
        ] {
            assert_eq!(lit(not, case_sensitive), None, "{not:?}");
        }
    }
    // An inline flag that changes what a character matches is not a plain literal.
    assert_eq!(lit("(?-i)abc", false), None);
    assert_eq!(lit("(?-i)abc", true).as_deref(), Some("abc"));
    assert_eq!(
        lit("(?-u)k", false),
        None,
        "ASCII folding leaves the Kelvin sign out"
    );
    assert_eq!(
        lit("(?-i)123", false).as_deref(),
        Some("123"),
        "no letter, no difference"
    );
    assert_eq!(lit("(?s)a b", true).as_deref(), Some("a b"));

    // Whatever is called a literal matches as the engine does.
    let sources = [
        "price",
        "Price",
        "k",
        "\u{212A}",
        "s",
        "ſ",
        "(?-i)price",
        "(?x) p r i c e",
        r"\x70rice",
        "a.c",
        "pri|ce",
        "(?i)PRICE",
        "(?-i)K",
        r"\.",
        r"q\(",
        "É",
        "(?m)price",
        "(?U)ice",
        "(?-u)s",
    ];
    let lines = [
        "price", "PRICE", "Price(", "a pri ce", "\u{212A}", "K", "k", "ſ", "S", "q(", "é", "abc",
        "", ".", "pRiCe",
    ];
    let mut literals = 0;
    for source in sources {
        for case_sensitive in [true, false] {
            let p = pattern(source, SearchMode::Regex, case_sensitive);
            let fast = Matcher::with_options(&p, true).unwrap();
            let vm = Matcher::with_options(&p, false).unwrap();
            literals += fast.literal_terms();
            for line in lines {
                assert_eq!(
                    fast.terms_matching(line),
                    vm.terms_matching(line),
                    "{source:?} on {line:?}, case_sensitive {case_sensitive}"
                );
            }
            let text = lines.join("\n");
            assert_eq!(fast.match_text(&text), vm.match_text(&text), "{source:?}");
        }
    }
    assert!(literals >= 20, "{literals}");
}

/// Input made to be awkward: no panic, and the two paths agree.
#[test]
fn hostile_texts_and_queries() {
    let texts = [
        String::new(),
        "\n".repeat(1000),
        "\r".repeat(100),
        "\r\n".repeat(100),
        "a".repeat(100_000),
        "\u{0}\u{0}a\u{0}".to_string(),
        "é".repeat(5000) + "\n" + &"\u{1F600}".repeat(100),
        "no line feed at the end \u{212A}".to_string(),
        "\u{feff}bom\nline".to_string(),
    ];
    let queries = [
        "a",
        "aa",
        "é",
        "\u{0}",
        "\u{1F600}\u{1F600}",
        "k",
        "\r",
        "\n",
        "bom",
        &"a".repeat(4096),
    ];
    for text in &texts {
        for query in queries {
            for mode in [SearchMode::Literal, SearchMode::Words, SearchMode::Regex] {
                for case_sensitive in [true, false] {
                    let p = pattern(query, mode, case_sensitive);
                    let Ok(fast) = Matcher::with_options(&p, true) else {
                        continue;
                    };
                    let vm = Matcher::with_options(&p, false).unwrap();
                    assert_eq!(
                        fast.match_text(text),
                        vm.match_text(text),
                        "{:?} {mode:?} on {} bytes",
                        query.get(..query.len().min(8)),
                        text.len()
                    );
                }
            }
        }
    }
}

/// What a regular expression is asked for before the VM runs.
#[test]
fn literals_every_match_holds() {
    let req = |source: &str| -> Vec<String> { required_literals(source) };
    let none: Vec<String> = Vec::new();
    assert_eq!(req(r"[A-Z][a-z]+Error"), ["Error"]);
    assert_eq!(req(r"fn \w+\("), ["fn "]);
    assert_eq!(
        req(r"\bprice\b.*\bquote_total\b"),
        ["quote_total"],
        "the longer of the two"
    );
    assert_eq!(req(r"files|root"), ["files", "root"]);
    assert_eq!(req(r"(get|set)_price"), ["_price"]);
    assert_eq!(req(r"x(get|set)y"), ["get", "set"]);
    assert_eq!(req(r"(?:abcd)+e"), ["abcd"]);
    assert_eq!(req(r"^use crate::"), ["use crate::"]);
    assert_eq!(req(r"(price){2}"), ["price"]);
    assert_eq!(req(r"ab|ab|ab"), ["ab"]);
    // Nothing is required, or nothing worth a pass.
    assert_eq!(req(r"(price)?"), none);
    assert_eq!(req(r"(price)*x"), none);
    assert_eq!(req(r"price|"), none);
    assert_eq!(req(r"price|\d+"), none);
    assert_eq!(req(r"\w+"), none);
    assert_eq!(req(r"^$"), none);
    assert_eq!(req(r"a.b.c"), none, "single characters");
    assert_eq!(req(r"(?i)price"), none, "a character under (?i) is a class");
    assert_eq!(req(r"(?i)price(?-i)_MAX"), ["_MAX"]);
    assert_eq!(req(r"(unclosed"), none);
    assert_eq!(req(r"a|b|c|d|e|f|g|h|i|j"), none);
    assert_eq!(
        req(r"aa|bb|cc|dd|ee|ff|gg|hh|ii"),
        none,
        "more alternatives than are looked for"
    );
    assert_eq!(req(r"aa|bb|cc|dd|ee|ff|gg|hh").len(), 8);
    // A line end is never part of one: the expression is run on single lines.
    assert_eq!(req("one\\ntwo2"), ["two2"]);
    assert_eq!(req("\\r\\n"), none);
    // Deep nesting gives up instead of descending.
    let deep = format!("{}price{}", "(".repeat(60), ")".repeat(60));
    assert_eq!(req(&deep), none);
    let shallow = format!("{}price{}", "(".repeat(20), ")".repeat(20));
    assert_eq!(req(&shallow), ["price"]);
}

/// With and without the literals asked for first, a regular expression finds the same
/// lines, whatever the case flags inside and outside it.
#[test]
fn the_required_literal_pass_equals_the_line_by_line_definition() {
    let text = "\
fn price_lookup(q: &Quote) -> u32 {\r
    let Total = PRICE_MAX + price;\r\n\
// STRASSE, Stra\u{df}e, stra\u{17f}\u{17f}e\n\
\n\
ParseError and parseerror and IoError\n\
77 \u{212a}elvin, 77 kelvin, KELVIN\n\
files here\nroot there\nfiles and root\n\
price price price\n\
last line: price_max without an end";
    let sources = [
        r"[A-Z][a-z]+Error",
        r"[a-z]+error",
        r"files|root",
        r"(files|root) (here|there)",
        r"price_(lookup|max)",
        r"\bprice\b",
        r"^fn price",
        r"price$",
        r"max\b.*$",
        r"(?i)KELVIN",
        r"\d+ kelvin",
        r"\d+ (?-i)kelvin",
        r"\d+ (?-i:\u{212a})elvin",
        r"stra(ss|\u{df})e",
        r"stra\w+e",
        r"(price ){2}price",
        r"u32 \{$",
        r"u32 \{\r?$",
        r"end$|^fn",
        r"an\s+end",
        r"PRICE_MAX|Total|nothing_here",
        r"nothing_here|nowhere",
    ];
    let mut prefiltered = 0;
    let mut found_some = 0;
    for source in sources {
        for case_sensitive in [true, false] {
            let p = pattern(source, SearchMode::Regex, case_sensitive);
            let fast = Matcher::with_options(&p, true).unwrap();
            let vm = Matcher::with_options(&p, false).unwrap();
            let want = match_by_line(&vm, text);
            assert_eq!(
                fast.match_text(text),
                want,
                "{source:?} case_sensitive {case_sensitive}"
            );
            assert_eq!(vm.match_text(text), want, "{source:?}");
            prefiltered += usize::from(!required_literals(source).is_empty());
            found_some += usize::from(want.is_some());
        }
    }
    assert!(
        prefiltered >= 30 && found_some >= 30,
        "{prefiltered} {found_some}"
    );

    // Random expressions around random literals of random texts.
    let mut rng = Rng(0xF17E);
    let alphabet = [
        "a", "b", "K", "k", "\u{212a}", "s", "\u{17f}", "S", " ", "\n", "\r\n", "_", "\u{3c3}",
        "\u{3c2}", "\u{3a3}",
    ];
    let mut checked = 0;
    for _ in 0..400 {
        let mut text = String::new();
        for _ in 0..rng.below(120) {
            text.push_str(rng.pick(&alphabet));
        }
        let piece = |rng: &mut Rng| -> String {
            let mut s = String::new();
            for _ in 0..1 + rng.below(3) {
                let c = *rng.pick(&alphabet);
                if c != "\n" && c != "\r\n" {
                    s.push_str(c);
                }
            }
            escape(&s)
        };
        let (a, b) = (piece(&mut rng), piece(&mut rng));
        let source = match rng.below(6) {
            0 => format!("{a}.{b}"),
            1 => format!("{a}|{b}"),
            2 => format!("({a})+{b}?"),
            3 => format!(r"\b{a}\w*"),
            4 => format!("^{a}|{b}$"),
            _ => format!("(?i){a}(?-i){b}"),
        };
        for case_sensitive in [true, false] {
            let p = pattern(&source, SearchMode::Regex, case_sensitive);
            let (Ok(fast), Ok(vm)) = (
                Matcher::with_options(&p, true),
                Matcher::with_options(&p, false),
            ) else {
                continue;
            };
            assert_eq!(
                fast.match_text(&text),
                match_by_line(&vm, &text),
                "{source:?} on {text:?}"
            );
            checked += 1;
        }
    }
    assert!(checked > 600, "{checked}");
}
