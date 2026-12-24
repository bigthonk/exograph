//! The parser and the lowering: the shape of the trees, and syntax the table of
//! matches does not show.

use super::spans;
use crate::ast::{
    AssertionKind, Ast, ClassSetItem, ClassSetNode, ClassSetOpKind, ClassUnicodeKind, Flag,
    FlagItem, GroupKind, LiteralKind, RepetitionKind, flag_state,
};
use crate::{Config, ErrorKind, Hir, Look, Regex, lower, lower_with, parse, parse_with};

fn literal_of(ast: &Ast) -> Option<char> {
    match ast {
        Ast::Literal(literal) => Some(literal.c),
        _ => None,
    }
}

#[test]
fn the_tree_mirrors_the_syntax() {
    assert_eq!(parse("").unwrap(), Ast::Empty);
    assert_eq!(literal_of(&parse("a").unwrap()), Some('a'));
    match parse("ab|c").unwrap() {
        Ast::Alternation(branches) => {
            assert_eq!(branches.len(), 2);
            match &branches[0] {
                Ast::Concat(items) => {
                    assert_eq!(literal_of(&items[0]), Some('a'));
                    assert_eq!(literal_of(&items[1]), Some('b'));
                }
                other => panic!("{other:?}"),
            }
            assert_eq!(literal_of(&branches[1]), Some('c'));
        }
        other => panic!("{other:?}"),
    }
    assert_eq!(
        parse("a|").unwrap(),
        Ast::Alternation(vec![parse("a").unwrap(), Ast::Empty])
    );
    match parse("a{2,5}?").unwrap() {
        Ast::Repetition(repetition) => {
            assert_eq!(repetition.kind, RepetitionKind::Bounded(2, 5));
            assert_eq!(repetition.kind.bounds(), (2, Some(5)));
            assert!(!repetition.greedy);
            assert_eq!(literal_of(&repetition.ast), Some('a'));
        }
        other => panic!("{other:?}"),
    }
    for (pattern, kind) in [
        ("a?", RepetitionKind::ZeroOrOne),
        ("a*", RepetitionKind::ZeroOrMore),
        ("a+", RepetitionKind::OneOrMore),
        ("a{3}", RepetitionKind::Exactly(3)),
        ("a{3,}", RepetitionKind::AtLeast(3)),
    ] {
        match parse(pattern).unwrap() {
            Ast::Repetition(repetition) => {
                assert_eq!(repetition.kind, kind);
                assert!(repetition.greedy);
            }
            other => panic!("{other:?}"),
        }
    }
}

#[test]
fn groups_flags_and_names() {
    match parse("(a)(?P<n>b)(?<m.x[0]>c)(?:d)(?i-s:e)").unwrap() {
        Ast::Concat(items) => {
            let kinds: Vec<&GroupKind> = items
                .iter()
                .map(|item| match item {
                    Ast::Group(group) => &group.kind,
                    other => panic!("{other:?}"),
                })
                .collect();
            assert_eq!(*kinds[0], GroupKind::Capture(1));
            assert_eq!(
                *kinds[1],
                GroupKind::CaptureName {
                    index: 2,
                    name: "n".to_string()
                }
            );
            assert_eq!(
                *kinds[2],
                GroupKind::CaptureName {
                    index: 3,
                    name: "m.x[0]".to_string()
                }
            );
            assert_eq!(*kinds[3], GroupKind::NonCapturing(vec![]));
            let flags = vec![
                FlagItem::Flag(Flag::CaseInsensitive),
                FlagItem::Negation,
                FlagItem::Flag(Flag::DotMatchesNewLine),
            ];
            assert_eq!(flag_state(&flags, Flag::CaseInsensitive), Some(true));
            assert_eq!(flag_state(&flags, Flag::DotMatchesNewLine), Some(false));
            assert_eq!(flag_state(&flags, Flag::MultiLine), None);
            assert_eq!(*kinds[4], GroupKind::NonCapturing(flags));
        }
        other => panic!("{other:?}"),
    }
    match parse("(?im)a").unwrap() {
        Ast::Concat(items) => assert_eq!(
            items[0],
            Ast::Flags(vec![
                FlagItem::Flag(Flag::CaseInsensitive),
                FlagItem::Flag(Flag::MultiLine)
            ])
        ),
        other => panic!("{other:?}"),
    }
    // A group name is letters, digits and `_ . [ ]`, not starting with a digit.
    assert!(parse("(?P<é1>a)").is_ok());
    for pattern in [
        "(?P<1a>a)",
        "(?P<a-b>a)",
        "(?P<a b>a)",
        "(?P<>a)",
        "(?P<a>a)(?<a>b)",
    ] {
        assert!(parse(pattern).is_err(), "{pattern}");
    }
}

#[test]
fn literals_escapes_and_assertions() {
    let kinds: &[(&str, char, LiteralKind)] = &[
        ("a", 'a', LiteralKind::Verbatim),
        (r"\.", '.', LiteralKind::Escaped),
        (r"\%", '%', LiteralKind::Escaped),
        (r"\ ", ' ', LiteralKind::Escaped),
        (r"\n", '\n', LiteralKind::Special),
        (r"\t", '\t', LiteralKind::Special),
        (r"\a", '\u{7}', LiteralKind::Special),
        (r"\f", '\u{c}', LiteralKind::Special),
        (r"\v", '\u{b}', LiteralKind::Special),
        (r"\r", '\r', LiteralKind::Special),
        (r"\x41", 'A', LiteralKind::HexByte),
        (r"\xe9", 'é', LiteralKind::HexByte),
        (r"\x{41}", 'A', LiteralKind::Hex),
        (r"\u0041", 'A', LiteralKind::Hex),
        (r"\u{1F600}", '\u{1F600}', LiteralKind::Hex),
        (r"\U0001F600", '\u{1F600}', LiteralKind::Hex),
        (r"\x{10FFFF}", '\u{10FFFF}', LiteralKind::Hex),
    ];
    for (pattern, c, kind) in kinds {
        match parse(pattern).unwrap() {
            Ast::Literal(literal) => {
                assert_eq!(literal.c, *c, "{pattern}");
                assert_eq!(literal.kind, *kind, "{pattern}");
                assert_eq!((literal.span.start, literal.span.end), (0, pattern.len()));
            }
            other => panic!("{other:?}"),
        }
    }
    let assertions: &[(&str, AssertionKind)] = &[
        ("^", AssertionKind::StartLine),
        ("$", AssertionKind::EndLine),
        (r"\A", AssertionKind::StartText),
        (r"\z", AssertionKind::EndText),
        (r"\b", AssertionKind::WordBoundary),
        (r"\B", AssertionKind::NotWordBoundary),
        (r"\<", AssertionKind::WordStart),
        (r"\>", AssertionKind::WordEnd),
        (r"\b{start}", AssertionKind::WordStart),
        (r"\b{end}", AssertionKind::WordEnd),
        (r"\b{start-half}", AssertionKind::WordStartHalf),
        (r"\b{end-half}", AssertionKind::WordEndHalf),
    ];
    for (pattern, kind) in assertions {
        assert_eq!(parse(pattern).unwrap(), Ast::Assertion(*kind), "{pattern}");
    }
    // `\b{2}` is a repetition of `\b`, not a named boundary.
    match parse(r"\b{2}").unwrap() {
        Ast::Repetition(repetition) => {
            assert_eq!(repetition.kind, RepetitionKind::Exactly(2));
            assert_eq!(*repetition.ast, Ast::Assertion(AssertionKind::WordBoundary));
        }
        other => panic!("{other:?}"),
    }
    assert!(crate::is_meta_character('~') && !crate::is_meta_character('%'));
    assert!(crate::is_escapeable_character('%') && !crate::is_escapeable_character('<'));
    assert!(!crate::is_escapeable_character('q') && !crate::is_escapeable_character('é'));
}

#[test]
fn classes_in_the_tree() {
    match parse(r"[^a-c\d[:alpha:]\pL[x]&&y--z]").unwrap() {
        Ast::ClassBracketed(class) => {
            assert!(class.negated);
            assert_eq!((class.span.start, class.span.end), (0, 29));
            // Left to right: ((.. && y) -- z).
            match class.set {
                ClassSetNode::BinaryOp { kind, lhs, rhs } => {
                    assert_eq!(kind, ClassSetOpKind::Difference);
                    assert!(
                        matches!(*rhs, ClassSetNode::Item(ClassSetItem::Literal(l)) if l.c == 'z')
                    );
                    match *lhs {
                        ClassSetNode::BinaryOp { kind, lhs, .. } => {
                            assert_eq!(kind, ClassSetOpKind::Intersection);
                            match *lhs {
                                ClassSetNode::Item(ClassSetItem::Union(items)) => {
                                    assert_eq!(items.len(), 5);
                                    assert!(
                                        matches!(&items[0], ClassSetItem::Range(a, c) if a.c == 'a' && c.c == 'c')
                                    );
                                    assert!(matches!(&items[1], ClassSetItem::Perl(_)));
                                    assert!(matches!(
                                        &items[2],
                                        ClassSetItem::Ascii { negated: false, .. }
                                    ));
                                    assert!(
                                        matches!(&items[3], ClassSetItem::Unicode(u) if u.kind == ClassUnicodeKind::OneLetter('L'))
                                    );
                                    assert!(matches!(&items[4], ClassSetItem::Bracketed(_)));
                                }
                                other => panic!("{other:?}"),
                            }
                        }
                        other => panic!("{other:?}"),
                    }
                }
                other => panic!("{other:?}"),
            }
        }
        other => panic!("{other:?}"),
    }
    match parse(r"\P{sc!=Greek}").unwrap() {
        Ast::ClassUnicode(class) => {
            assert!(class.negated);
            assert!(!class.is_negated(), "two negations");
            assert_eq!(
                class.kind,
                ClassUnicodeKind::NamedValue {
                    name: "sc".to_string(),
                    value: "Greek".to_string(),
                    not_equal: true
                }
            );
        }
        other => panic!("{other:?}"),
    }
    match parse(r"\p{gc:Lu}").unwrap() {
        Ast::ClassUnicode(class) => assert!(matches!(
            class.kind,
            ClassUnicodeKind::NamedValue {
                not_equal: false,
                ..
            }
        )),
        other => panic!("{other:?}"),
    }
}

#[test]
fn the_x_flag_changes_how_a_pattern_is_read() {
    let verbose = Config {
        ignore_whitespace: true,
        ..Config::default()
    };
    assert_eq!(
        lower_with("a b\n# note\n c", &verbose).unwrap(),
        lower("abc").unwrap()
    );
    assert_eq!(
        parse_with(r"a\ b", &verbose).map(|a| format!("{a:?}").contains("' '")),
        Ok(true)
    );
    assert_ne!(parse("a b").unwrap(), parse("ab").unwrap());
    // Set and unset inside the pattern; a group restores what was before it.
    let regex = Regex::new("(?x) a (?-x: b) c (?x:d e) f").unwrap();
    assert!(regex.is_match("a bcdef"));
    assert!(!regex.is_match("abcdef"));
    let regex = Regex::new("a(?x: b c )d e").unwrap();
    assert!(regex.is_match("abcd e"));
    assert!(!regex.is_match("abcde"));
    // In a class too, and a comment runs to the end of the line.
    assert_eq!(
        spans(&Regex::new("(?x)[a b]+ # [c]\n d").unwrap(), "abd a d"),
        [(0, 3)]
    );
    assert!(Regex::new("(?x)a{ 2 , 3 }").unwrap().is_match("aa"));
    assert!(Regex::new("(?x)a # (").is_ok());
}

#[test]
fn lowering_applies_the_flags() {
    assert_eq!(lower("").unwrap().hir, Hir::Empty);
    assert_eq!(lower("a").unwrap().hir, Hir::Char('a'));
    assert_eq!(
        lower("ab").unwrap().hir,
        Hir::Concat(vec![Hir::Char('a'), Hir::Char('b')])
    );
    // A letter under (?i) is a class; a digit stays a character.
    let lowered = lower("(?i)k7").unwrap();
    match &lowered.hir {
        Hir::Concat(parts) => {
            assert_eq!(parts[1], Hir::Char('7'));
            match parts[0] {
                Hir::Class(index) => assert_eq!(
                    lowered.classes[index].ranges(),
                    [(0x4B, 0x4B), (0x6B, 0x6B), (0x212A, 0x212A)]
                ),
                ref other => panic!("{other:?}"),
            }
        }
        other => panic!("{other:?}"),
    }
    // The scope of a flag: to the end of its group, across `|`.
    let scoped = lower("a(?i)b|c").unwrap();
    match &scoped.hir {
        Hir::Alt(branches) => {
            assert!(matches!(&branches[0], Hir::Concat(parts) if parts[0] == Hir::Char('a')));
            assert!(matches!(branches[1], Hir::Class(_)), "c is folded too");
        }
        other => panic!("{other:?}"),
    }
    assert_eq!(
        lower("(?:(?i)a)b").unwrap().hir,
        match lower("(?i:a)b").unwrap().hir {
            Hir::Concat(parts) => Hir::Concat(parts),
            other => panic!("{other:?}"),
        }
    );
    assert!(
        matches!(&lower("(?:(?i)a)b").unwrap().hir, Hir::Concat(parts) if parts[1] == Hir::Char('b'))
    );

    // Assertions by flag.
    let multi_line = Config {
        multi_line: true,
        ..Config::default()
    };
    assert_eq!(lower("^").unwrap().hir, Hir::Look(Look::Start));
    assert_eq!(lower("$").unwrap().hir, Hir::Look(Look::End));
    assert_eq!(
        lower_with("^", &multi_line).unwrap().hir,
        Hir::Look(Look::StartLf)
    );
    assert_eq!(
        lower_with("$", &multi_line).unwrap().hir,
        Hir::Look(Look::EndLf)
    );
    assert_eq!(
        lower_with(r"\A", &multi_line).unwrap().hir,
        Hir::Look(Look::Start)
    );
    assert_eq!(
        lower("(?mR)^").unwrap().hir,
        Hir::Concat(vec![Hir::Look(Look::StartCrlf)]).clone_first()
    );
    assert_eq!(
        lower(r"\b").unwrap().hir,
        Hir::Look(Look::Word { unicode: true })
    );
    assert_eq!(
        lower(r"(?-u:\b)").unwrap().hir,
        Hir::Look(Look::Word { unicode: false })
    );

    // Repetitions, greed, groups.
    assert_eq!(
        lower("a*?").unwrap().hir,
        Hir::Repeat {
            min: 0,
            max: None,
            greedy: false,
            sub: Box::new(Hir::Char('a'))
        }
    );
    assert!(matches!(
        lower("(?U)a*?").unwrap().hir,
        Hir::Repeat { greedy: true, .. }
    ));
    assert!(matches!(
        lower("(?U)a{2,3}").unwrap().hir,
        Hir::Repeat {
            min: 2,
            max: Some(3),
            greedy: false,
            ..
        }
    ));
    assert_eq!(
        lower("(?P<n>a)").unwrap().hir,
        Hir::Capture {
            index: 1,
            name: Some("n".to_string()),
            sub: Box::new(Hir::Char('a'))
        }
    );
    assert_eq!(lower("(?:a)").unwrap().hir, Hir::Char('a'));

    // Classes: one entry for a set written twice; `.` by flag.
    let twice = lower(r"\w+\s\w+").unwrap();
    assert_eq!(twice.classes.len(), 2);
    let dot = lower(".").unwrap();
    assert_eq!(dot.classes[0].ranges(), [(0, 9), (11, 0x10FFFF)]);
    assert_eq!(lower("(?s).").unwrap().classes[0].ranges(), [(0, 0x10FFFF)]);
    assert_eq!(
        lower("(?R).").unwrap().classes[0].ranges(),
        [(0, 9), (11, 12), (14, 0x10FFFF)]
    );
    assert_eq!(
        lower("[a]").unwrap().hir,
        Hir::Char('a'),
        "a class of one is a character"
    );
    let empty = lower("[a&&b]").unwrap();
    assert!(matches!(empty.hir, Hir::Class(i) if empty.classes[i].is_empty()));
    assert!(
        !Regex::new("[a&&b]").unwrap().is_match("ab"),
        "an empty class matches nothing"
    );
    assert!(
        !Regex::new("x[a&&b]*")
            .unwrap()
            .find("xab")
            .map(|m| m.end())
            .is_none()
    );
}

trait CloneFirst {
    fn clone_first(self) -> Hir;
}

impl CloneFirst for Hir {
    /// The only part of a concatenation of one.
    fn clone_first(self) -> Hir {
        match self {
            Hir::Concat(mut parts) => parts.pop().unwrap_or(Hir::Empty),
            other => other,
        }
    }
}

#[test]
fn without_unicode_only_what_stays_valid_utf8_is_accepted() {
    for pattern in [
        r"(?-u:a)",
        r"(?-u:\w\d\s)",
        r"(?-u:[a-z])",
        r"(?-u:\x61)",
        r"(?-u:é)",
        r"(?-u:\b)",
        r"(?-u:\B)",
        r"(?-u:[[:alpha:]])",
        r"(?-u:[\x00-\x7F])",
        r"(?i-u:k)",
    ] {
        assert!(Regex::new(pattern).is_ok(), "{pattern}");
    }
    let cases: &[(&str, ErrorKind)] = &[
        (r"(?-u:.)", ErrorKind::InvalidUtf8),
        (r"(?-u:\W)", ErrorKind::InvalidUtf8),
        (r"(?-u:\D)", ErrorKind::InvalidUtf8),
        (r"(?-u:\S)", ErrorKind::InvalidUtf8),
        (r"(?-u:[^a])", ErrorKind::InvalidUtf8),
        (r"(?-u:\xE9)", ErrorKind::InvalidUtf8),
        (r"(?-u:[\xE9])", ErrorKind::InvalidUtf8),
        (r"(?-u:[[:^alpha:]])", ErrorKind::InvalidUtf8),
        (r"(?-u:[a&&[^b]])", ErrorKind::InvalidUtf8),
        (r"(?-u:[é])", ErrorKind::UnicodeNotAllowed),
        (r"(?-u:\pL)", ErrorKind::UnicodeNotAllowed),
        (r"(?-u:[\pL])", ErrorKind::UnicodeNotAllowed),
    ];
    for (pattern, kind) in cases {
        match Regex::new(pattern) {
            Ok(_) => panic!("{pattern} compiled"),
            Err(e) => assert_eq!(e.kind(), kind, "{pattern}"),
        }
    }
    // ASCII only: the Kelvin sign is not `k`, `é` is not a word character.
    assert!(!Regex::new(r"(?i-u:k)").unwrap().is_match("\u{212A}"));
    assert!(Regex::new(r"(?i)k").unwrap().is_match("\u{212A}"));
    assert_eq!(
        spans(&Regex::new(r"(?-u:\w+)").unwrap(), "héllo"),
        [(0, 1), (3, 6)]
    );
    assert_eq!(spans(&Regex::new(r"(?-u:\b)\w").unwrap(), "éa"), [(2, 3)]);
    assert_eq!(spans(&Regex::new(r"\b\w").unwrap(), "éa"), [(0, 2)]);
}

#[test]
fn error_positions_and_multi_line_patterns() {
    let e = parse("ab(cd").unwrap_err();
    assert_eq!(*e.kind(), ErrorKind::GroupUnclosed);
    assert_eq!(e.span(), (2, 3));
    assert_eq!(e.message(), "unclosed group");
    assert_eq!(
        e.to_string(),
        "regex parse error:\n    ab(cd\n      ^\nerror: unclosed group"
    );
    // A span after a character of several bytes is counted in characters.
    let e = parse("é語(").unwrap_err();
    assert_eq!(e.span(), (5, 6));
    assert_eq!(
        e.to_string(),
        "regex parse error:\n    é語(\n      ^\nerror: unclosed group"
    );
    // Two places: the duplicate and the original.
    let e = parse("(?P<n>a)(?P<n>b)").unwrap_err();
    assert_eq!(*e.kind(), ErrorKind::GroupNameDuplicate);
    assert_eq!(
        e.to_string(),
        "regex parse error:\n    (?P<n>a)(?P<n>b)\n        ^       ^\nerror: duplicate capture group name"
    );
    // A pattern of several lines is numbered.
    let e = parse("a\nb(\nc").unwrap_err();
    let divider = "~".repeat(79);
    assert_eq!(
        e.to_string(),
        format!(
            "regex parse error:\n{divider}\n1: a\n2: b(\n    ^\n3: c\n{divider}\nerror: unclosed group"
        )
    );
    let dyn_error: &dyn std::error::Error = &e;
    assert!(dyn_error.to_string().contains("unclosed group"));
}
