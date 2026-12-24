//! Odd, broken and hostile input: the reference's cases for Rust and Python, and more.
//! Nothing here may panic, hang or use stack in proportion to the input.

use super::{FIXTURES, check_invariants, check_nesting, doc, python, refs, rust, sym, syms};
use crate::{
    Error, Extracted, LANGUAGES, MAX_LINE_BYTES, MAX_MEAN_LINE_BYTES, MAX_NAME_BYTES, MAX_NESTING,
    MAX_PARSE_BYTES, MAX_QNAME_BYTES, MAX_SIGNATURE_BYTES, MEAN_LINE_MIN_BYTES, RefKind, SUPPORTED,
    extract, extract_capped, has_very_long_lines, nests_too_deep,
};

/// Extracts, checks every invariant, and checks that a second run gives the same.
pub(crate) fn checked(language: &str, name: &str, source: &[u8]) -> Option<Extracted> {
    let first = extract(language, source);
    assert_eq!(
        first,
        extract(language, source),
        "{name}: not the same twice"
    );
    match first {
        Ok(x) => {
            check_invariants(name, source, &x);
            check_nesting(name, &x);
            Some(x)
        }
        Err(_) => None,
    }
}

#[test]
fn a_language_is_known_supported_or_neither() {
    assert_eq!(extract("cobol", b"x"), Err(Error::UnknownLanguage));
    assert_eq!(extract("", b""), Err(Error::UnknownLanguage));
    assert_eq!(extract("Rust", b""), Err(Error::UnknownLanguage));
    let mut scanners = 0;
    for language in LANGUAGES {
        match extract(language, b"") {
            Ok(x) => {
                assert!(x.syms.is_empty() && x.refs.is_empty() && !x.partial);
                assert!(SUPPORTED.contains(&language));
                scanners += 1;
            }
            Err(error) => assert_eq!(error, Error::Unsupported(language)),
        }
    }
    assert_eq!(scanners, SUPPORTED.len());
    assert_eq!(format!("{}", Error::Unsupported("go")), "no scanner for go");
}

#[test]
fn syntax_errors_give_a_partial_result_that_keeps_what_was_read() {
    let cases = [
        ("rust", "fn ok() {}\nfn broken( {\n", "ok"),
        (
            "python",
            "def ok():\n    pass\n\ndef broken(:\n    pass\n",
            "ok",
        ),
        (
            "rust",
            "struct Ok1 { a: u32 }\nfn tail() { let s = \"never closed; }\n",
            "Ok1",
        ),
        (
            "rust",
            "mod m { fn inner() {} \n/* never closed\nfn lost() {}\n",
            "m.inner",
        ),
        (
            "python",
            "class K:\n    def m(self): pass\nx = '''never closed\n",
            "K.m",
        ),
    ];
    for (language, source, kept) in cases {
        let x = match checked(language, source, source.as_bytes()) {
            Some(x) => x,
            None => panic!("{source}: no rows"),
        };
        assert!(x.partial, "{source}");
        assert!(
            x.syms.iter().any(|s| s.qname == kept),
            "{source}: {:?}",
            syms(&x)
        );
    }
}

#[test]
fn empty_and_blank_files_have_nothing() {
    for language in SUPPORTED {
        for source in [
            "",
            "\n",
            "   \n\t\n",
            "\u{feff}",
            "\u{feff}\n\n",
            "\r\n\r\n",
        ] {
            let x = match extract(language, source.as_bytes()) {
                Ok(x) => x,
                Err(error) => panic!("{language} {source:?}: {error}"),
            };
            assert!(
                x.syms.is_empty() && x.refs.is_empty(),
                "{language} {source:?}"
            );
            assert!(!x.partial, "{language} {source:?}");
        }
    }
}

#[test]
fn content_that_is_not_utf8_or_too_large_fails_without_rows() {
    assert_eq!(
        extract("rust", b"fn a() {}\n\xff\xfe\n"),
        Err(Error::NotUtf8)
    );
    assert_eq!(
        extract("python", b"def a(): pass\n\xc3"),
        Err(Error::NotUtf8)
    );
    // An overlong encoding and a surrogate are not UTF-8 either.
    assert_eq!(
        extract("rust", b"fn a() {} // \xc0\x80"),
        Err(Error::NotUtf8)
    );
    assert_eq!(
        extract("python", b"x = '\xed\xa0\x80'"),
        Err(Error::NotUtf8)
    );

    let mut big = Vec::with_capacity(MAX_PARSE_BYTES + 64);
    while big.len() <= MAX_PARSE_BYTES {
        for byte in b"fn f() {}\n" {
            big.push(*byte);
        }
    }
    assert_eq!(extract("rust", &big), Err(Error::TooLarge));
    assert_eq!(extract("python", &big), Err(Error::TooLarge));
}

#[test]
fn nul_bytes_control_characters_and_crlf_are_read_through() {
    let x = python("def a():\n    return '\x00\x01'\n\ndef b():\n    pass\n");
    assert_eq!(syms(&x), ["function a 1-2", "function b 4-5"]);

    let source = "// Doc.\r\nfn a() {\r\n    b();\r\n}\r\n\r\nfn b() {}\r\n";
    let x = rust(source);
    assert!(!x.partial);
    assert_eq!(syms(&x), ["function a 2-4", "function b 6-6"]);
    assert_eq!(refs(&x), ["call b @3 in a"]);
    assert_eq!(doc(source, &x, "a"), Some("// Doc."));
    check_invariants("a.rs", source.as_bytes(), &x);

    let source = "# Doc.\r\ndef a():\r\n    b()\r\n\r\ndef b():\r\n    pass\r\n";
    let x = python(source);
    assert!(!x.partial);
    assert_eq!(syms(&x), ["function a 2-3", "function b 5-6"]);
    assert_eq!(refs(&x), ["call b @3 in a"]);
    assert_eq!(doc(source, &x, "a"), Some("# Doc."));
    check_invariants("a.py", source.as_bytes(), &x);

    // A byte-order mark does not shift lines or hide the first declaration.
    let x = rust("\u{feff}fn main() {}\n\nfn other() {}\n");
    assert_eq!(syms(&x), ["function main 1-1", "function other 3-3"]);
    assert_eq!(x.syms[0].start_byte, 3);
    let x = python("\u{feff}def main(): pass\n\nX = 1\n");
    assert_eq!(syms(&x), ["function main 1-1", "const X 3-3"]);
}

fn nested_modules(n: usize) -> String {
    format!(
        "{} fn inner() {{}} {}\n",
        "mod m {\n".repeat(n),
        "}\n".repeat(n)
    )
}

/// Deep nesting must not overflow the stack: the scanners are loops. Run on a thread
/// with a small stack so that recursion would be caught.
#[test]
fn deep_nesting_does_not_overflow_the_stack() {
    // As deep as content is read at all.
    let depth = MAX_NESTING as usize - 10;
    // One opener a line, so that no line is long: content with long lines is not read.
    let open = |text: &str, n: usize| format!("{text}\n").repeat(n);
    let cases: Vec<(&str, String)> = vec![
        (
            "rust",
            format!(
                "fn f() {{ let x = {}1{}; }}\n",
                open("(", depth),
                open(")", depth)
            ),
        ),
        (
            "rust",
            format!(
                "fn f() {{ {}g(){} }}\n",
                open("g(", depth),
                open(")", depth)
            ),
        ),
        ("rust", nested_modules(2_000)),
        (
            "rust",
            format!("fn f() {{ {}1{} }}\n", open("{", depth), open("}", depth)),
        ),
        (
            "rust",
            format!("type T = {}u8{};\n", open("Vec<", depth), open(">", depth)),
        ),
        (
            "rust",
            format!(
                "fn f(x: {}u8{}) {{}}\n",
                open("&[", depth),
                open("]", depth)
            ),
        ),
        (
            "rust",
            format!(
                "fn f() {{ let {}x{} = y; }}\n",
                open("(", depth),
                open(")", depth)
            ),
        ),
        (
            "rust",
            format!(
                "fn f() {{ m!{}x{}; }}\n",
                open("(", depth),
                open(")", depth)
            ),
        ),
        (
            "rust",
            format!(
                "fn f() {{ {} 1 {} }}\n",
                open("match x { _ => ", depth),
                open("}", depth)
            ),
        ),
        (
            "rust",
            format!(
                "fn f() {{ {} 1 {}; }}\n",
                open("|a| (", depth),
                open(")", depth)
            ),
        ),
        (
            "rust",
            format!("use a::{}b{};\n", open("{c::", depth), open("}", depth)),
        ),
        (
            "rust",
            format!("fn f() {{ {} }}\n", open("if a { b(); } else", depth)),
        ),
        (
            "rust",
            format!(
                "{} fn inner() {{}} {}\n",
                open("impl A { fn f() {", 2_000),
                open("} }", 2_000)
            ),
        ),
        ("rust", open("f(", depth)),
        ("rust", open("impl A {", depth)),
        ("rust", open("fn f<T: A<", 2_000)),
        ("rust", open("x.y(|", depth)),
        (
            "python",
            format!("x = {}1{}\n", open("[", depth), open("]", depth)),
        ),
        (
            "python",
            format!("x = {}g(){}\n", open("f(", depth), open(")", depth)),
        ),
        (
            "python",
            format!(
                "def f(a: {}int{}): pass\n",
                open("List[", depth),
                open("]", depth)
            ),
        ),
        ("python", format!("x = f'{}'\n", "{f\"{f'".repeat(100))),
        ("python", open("f(", depth)),
        ("python", open("@a(", depth)),
    ];
    let worker = std::thread::Builder::new()
        .stack_size(256 * 1024)
        .spawn(move || {
            for (language, source) in &cases {
                let name = &source[..source.len().min(40)];
                let x = checked(language, name, source.as_bytes());
                assert!(x.is_some(), "{name}");
            }
            // 300 nested modules are 300 symbols, each the parent of the next.
            let x = rust(&nested_modules(300));
            assert_eq!(x.syms.len(), 301);
            assert_eq!(x.syms[300].parent, Some(299));
            assert_eq!(x.syms[300].qname.len(), 300 * 2 + "inner".len());
            assert_eq!((x.syms[0].start_line, x.syms[0].end_line), (1, 600));
            // A qualified name that would grow past the cap is not a row, so nesting
            // cannot make the rows of one file grow quadratically.
            let x = rust(&nested_modules(2_000));
            assert!(x.syms.len() < 2_001);
            assert!(x.syms.iter().all(|s| s.qname.len() <= MAX_QNAME_BYTES));
            // Python blocks nest by indentation: 150 functions, one inside another.
            let mut nested = String::new();
            let mut level = 0;
            while level < 150 {
                nested.push_str(&" ".repeat(level));
                nested.push_str("def f():\n");
                level += 1;
            }
            nested.push_str(&" ".repeat(level));
            nested.push_str("pass\n");
            let x = python(&nested);
            assert_eq!(x.syms.len(), 150);
            assert_eq!(x.syms[149].parent, Some(148));
            assert_eq!(x.syms[0].end_line, 151);
            check_invariants("nested.py", nested.as_bytes(), &x);
        })
        .unwrap();
    worker.join().unwrap();
}

#[test]
fn content_that_nests_too_deep_is_not_read() {
    let deep = MAX_NESTING as usize + 1;
    let template = format!("type A = B{}{};\n", "<B".repeat(deep), ">".repeat(deep));
    let brackets = format!("x = {}1{}\n", "[".repeat(deep), "]".repeat(deep));
    let calls = "f(".repeat(deep);
    for source in [&template, &brackets, &calls] {
        assert!(nests_too_deep(source.as_bytes()));
        assert_eq!(extract("rust", source.as_bytes()), Err(Error::NestsTooDeep));
        assert_eq!(
            extract("python", source.as_bytes()),
            Err(Error::NestsTooDeep)
        );
    }
    // Ordinary code is far from the limit: a long file of comparisons, generics and
    // calls, none of which nests.
    let mut ordinary = String::new();
    let mut i = 0;
    while i < 20_000 {
        ordinary.push_str(&format!(
            "fn f{i}(a: u32, b: Vec<Option<u32>>) -> bool {{ a < {i} && g(h(a), [b.len()]) }}\n"
        ));
        i += 1;
    }
    assert!(!nests_too_deep(ordinary.as_bytes()));
    let x = rust(&ordinary);
    assert!(!x.partial);
    assert_eq!(x.syms.len(), 20_000);
    assert_eq!(x.refs.len(), 20_000 * 5);
    // Comparisons that are never closed do not add up across statements.
    let comparisons = "if (a < b) { x = a < c; }\n".repeat(20_000);
    assert!(!nests_too_deep(comparisons.as_bytes()));
}

#[test]
fn content_with_very_long_lines_is_not_read() {
    let max = MAX_LINE_BYTES;
    // A line of exactly the limit is read; one byte more is not, wherever it is. The
    // comment lines keep the mean line length low.
    let line = |n: usize| format!("static S: &str = \"{}\";", "x".repeat(n - 20));
    assert_eq!(line(max).len(), max);
    let pad = "// c\n".repeat(100);
    let cases = [
        (format!("{}\nfn f() {{}}\n{pad}", line(max)), false),
        (format!("{}\nfn f() {{}}\n{pad}", line(max + 1)), true),
        (format!("{pad}fn f() {{}}\n{}", line(max + 1)), true),
        (format!("fn f() {{}}\r\n{}\r\n{pad}", line(max)), true),
    ];
    for (source, long) in cases {
        assert_eq!(has_very_long_lines(source.as_bytes()), long);
        if long {
            assert_eq!(extract("rust", source.as_bytes()), Err(Error::LongLines));
            assert_eq!(extract("python", source.as_bytes()), Err(Error::LongLines));
        } else {
            assert_eq!(syms(&rust(&source)), ["var S 1-1", "function f 2-2"]);
        }
    }

    // The mean, newlines counted: judged from MEAN_LINE_MIN_BYTES on; a trailing newline
    // does not start a line.
    let mean = MAX_MEAN_LINE_BYTES;
    let lines = |count: usize, len: usize| format!("{}\n", "x".repeat(len - 1)).repeat(count);
    // Each line is `mean` bytes with its newline: the mean is `mean`, not more.
    let at_mean = lines(MEAN_LINE_MIN_BYTES / mean + 1, mean);
    assert!(at_mean.len() >= MEAN_LINE_MIN_BYTES);
    assert!(!has_very_long_lines(at_mean.as_bytes()));
    let over = lines(MEAN_LINE_MIN_BYTES / mean + 1, mean + 1);
    assert!(has_very_long_lines(over.as_bytes()));
    // Under MEAN_LINE_MIN_BYTES a high mean is allowed: one long string in a short file.
    let short = format!("let s = \"{}\";\nfn f() {{}}\n", "x".repeat(3000));
    assert!(short.len() < MEAN_LINE_MIN_BYTES);
    assert!(!has_very_long_lines(short.as_bytes()));
    assert_eq!(syms(&rust(&short)), ["function f 2-2"]);
    assert!(!has_very_long_lines(b""));
}

#[test]
fn overlong_names_and_signatures_are_dropped_or_cut() {
    let long = "a".repeat(MAX_NAME_BYTES + 1);
    let source = format!("fn {long}() {{}}\nfn short() {{ {long}(); short(); }}\n");
    let x = rust(&source);
    assert_eq!(syms(&x), ["function short 2-2"]);
    assert_eq!(refs(&x), ["call short @2 in short"]);
    let source = format!("def {long}(): pass\ndef short():\n    {long}()\n    short()\n");
    let x = python(&source);
    assert_eq!(syms(&x), ["function short 2-4"]);
    assert_eq!(refs(&x), ["call short @4 in short"]);

    let mut params = String::new();
    let mut i = 0;
    while i < 200 {
        if i > 0 {
            params.push_str(", ");
        }
        params.push_str(&format!("p{i}: u32"));
        i += 1;
    }
    let source = format!("fn wide({params}) {{}}\n");
    let x = rust(&source);
    let signature = sym(&x, "wide").signature.as_deref().unwrap_or("");
    assert!(signature.starts_with("fn wide(p0: u32, p1: u32"));
    assert!(signature.ends_with('…'));
    assert!(signature.len() <= MAX_SIGNATURE_BYTES + '…'.len_utf8());
    // The cut falls on a character boundary.
    let source = format!(
        "fn wide(a: [u8; 1]) -> &'static str {{ \"\" }}\nconst S: &str = \"{}\";\n",
        "é".repeat(400)
    );
    let x = rust(&source);
    let signature = sym(&x, "S").signature.as_deref().unwrap_or("");
    assert!(signature.ends_with('…') && signature.len() <= MAX_SIGNATURE_BYTES + 3);
}

#[test]
fn a_file_over_the_row_caps_is_partial() {
    let mut source = String::new();
    let mut i = 0;
    while i < 10 {
        source.push_str(&format!("fn f{i}() {{ g{i}(); }}\n"));
        i += 1;
    }
    let capped = extract_capped("rust", source.as_bytes(), 3, 5);
    match capped {
        Ok(x) => {
            assert!(x.partial);
            assert_eq!((x.syms.len(), x.refs.len()), (3, 5));
            check_invariants("capped.rs", source.as_bytes(), &x);
        }
        Err(error) => panic!("{error}"),
    }
    // Under the caps the same source is whole.
    let x = rust(&source);
    assert_eq!((x.partial, x.syms.len(), x.refs.len()), (false, 10, 10));
}

#[test]
fn a_grpc_method_name_in_a_string_is_a_client_url() {
    let x = python(
        "class PricingStub:\n    def __init__(self, channel):\n        self.Quote = channel.unary_unary('/pricing.Pricing/Quote')\n",
    );
    assert!(
        refs(&x)
            .contains(&"client_url /pricing.Pricing/Quote @3 in PricingStub.__init__".to_string())
    );
    let x = rust("fn quote(c: C) { c.unary(\"/pricing.Pricing/Quote\", 1); }\n");
    assert!(refs(&x).contains(&"client_url /pricing.Pricing/Quote @1 in quote".to_string()));
    // A path that merely has a dot in it is not one.
    let x = python("def f():\n    open('/etc/app.d/config')\n");
    assert!(x.refs.iter().all(|r| r.kind != RefKind::ClientUrl));
}

#[test]
fn hostile_rust_is_read_as_far_as_it_goes() {
    let cases = [
        "fn a() { \"never closed",
        "fn a() { r#\"never closed\" }",
        "fn a() { r####",
        "fn a() { b'",
        "fn a() { '",
        "fn a() { '\\",
        "/* never closed /* nested */",
        "/*",
        "//",
        "fn",
        "fn (",
        "fn a",
        "fn a(",
        "fn a() ->",
        "fn a<",
        "fn a<T: ",
        "impl",
        "impl<",
        "impl A for",
        "impl A { fn",
        "struct",
        "struct A {",
        "struct A(",
        "enum E { A(",
        "enum E { A = ",
        "trait T { type",
        "mod",
        "mod m {",
        "use",
        "use a::{",
        "use a::{b, c::{",
        "const",
        "const A",
        "const A: u32 =",
        "static mut",
        "type",
        "type A =",
        "macro_rules!",
        "macro_rules! m",
        "macro_rules! m {",
        "#",
        "#[",
        "#![",
        "#[a(b(c(",
        "}}}}))))]]]]",
        ")(][}{",
        "<<<<>>>>",
        "fn a() { x.",
        "fn a() { x::",
        "fn a() { x::<",
        "fn a() { |",
        "fn a() { ||",
        "fn a() { match",
        "fn a() { match x {",
        "fn a() { match x { A |",
        "fn a() { match x { A if",
        "fn a() { match x { A =>",
        "fn a() { if let",
        "fn a() { for",
        "fn a() { let",
        "fn a() { let x:",
        "fn a() { x as",
        "fn a() { <",
        "fn a() { <T as",
        "fn a() { S {",
        "fn a() { m!",
        "fn a() { m!(",
        "fn a() { a(b(c(",
        "pub(",
        "pub(crate",
        "pub(in a::b) fn",
        "extern",
        "extern \"C\"",
        "extern \"C\" {",
        "unsafe",
        "async",
        "where",
        "fn a() where",
        "r#",
        "r#fn",
        "'a",
        "0x",
        "1e",
        "1.",
        "\u{0}\u{1}\u{7f}",
        "é日本",
        "fn é() {}",
        "fn a() { let é = '日'; \"本\" }",
        "impl impl impl fn fn fn struct struct enum enum",
        "fn a() {} } } } fn b() {}",
        "fn a() { ( } ) fn b() {}",
        "fn a() { [ ) ] fn b() {}",
        "struct A { a: ( } fn b() {}",
    ];
    for source in cases {
        let x = checked("rust", source, source.as_bytes());
        assert!(x.is_some(), "{source}");
        // With something read before it and after it.
        let wrapped = format!("fn before() {{}}\n{source}\nfn after() {{}}\n");
        let x = match checked("rust", &wrapped, wrapped.as_bytes()) {
            Some(x) => x,
            None => panic!("{wrapped}"),
        };
        assert_eq!(x.syms[0].qname, "before", "{wrapped}");
    }
    // What stands after a stray closer is still read.
    let x = rust("fn a() {} } } } fn b() {}");
    assert_eq!(syms(&x), ["function a 1-1", "function b 1-1"]);
    assert!(x.partial);
}

#[test]
fn hostile_python_is_read_as_far_as_it_goes() {
    let cases = [
        "x = 'never closed",
        "x = \"\"\"never closed",
        "x = f'{never closed",
        "x = f'{a!r:{b",
        "x = f'{f\"{f'{f\"{f'{x}'}\"}'}\"}'",
        "x = rb'",
        "def",
        "def (",
        "def f",
        "def f(",
        "def f(a:",
        "def f() ->",
        "def f():",
        "def f():\n",
        "class",
        "class A(",
        "class A(B,",
        "class A:",
        "@",
        "@a",
        "@a.b(",
        "@a\n@b\n",
        "@a\nx = 1\n",
        "import",
        "import a.",
        "import a as",
        "from",
        "from .",
        "from . import",
        "from a import (",
        "from a import (b,",
        "from a import *",
        "x =",
        "x: ",
        "x: int =",
        "= 1",
        ": int",
        "lambda",
        "lambda:",
        "x = lambda a: lambda b: lambda c:",
        "type",
        "type X",
        "type X =",
        "match",
        "match x:",
        "match x:\n    case",
        "match x:\n    case A(",
        "if",
        "if x:",
        "else:",
        "    indented_first_line = 1",
        "\tdef f(): pass",
        "def f():\n        pass\n    pass\n  pass\npass",
        "def f():\n\tpass\n        pass\n\t\tpass",
        "\\",
        "x = 1 \\",
        "x = 1 \\\n",
        "x = (\\\n",
        ")]}",
        "([{",
        "(]",
        "a.b.c.d.e.f.g.h(",
        ".a(",
        "a.(",
        "a..b()",
        "f()()()()",
        "\u{0}\u{1}\u{7f}",
        "é = '日本'",
        "def é(): pass",
        "#",
        "# only a comment",
        "    # indented comment\n# comment\n\t# tab comment",
        "\x0c\x0cdef f(): pass",
        "def f(): pass;;;; def g(): pass",
        "class A: x = 1; y: int = 2; def",
    ];
    for source in cases {
        let x = checked("python", source, source.as_bytes());
        assert!(x.is_some(), "{source}");
        let wrapped = format!("def before(): pass\n{source}\ndef after(): pass\n");
        let x = match checked("python", &wrapped, wrapped.as_bytes()) {
            Some(x) => x,
            None => panic!("{wrapped}"),
        };
        assert_eq!(x.syms[0].qname, "before", "{wrapped}");
    }
}

/// Every prefix of a fixture is a file someone is in the middle of typing.
#[test]
fn every_prefix_of_a_fixture_keeps_the_invariants() {
    for (language, source, _, _) in FIXTURES {
        let mut end = 0;
        while end <= source.len() {
            if source.is_char_boundary(end) {
                let x = checked(language, "prefix", &source.as_bytes()[..end]);
                assert!(x.is_some(), "{language} prefix {end}");
            }
            // Every prefix of a short fixture; every seventh byte of a long one.
            end += if source.len() > 6_000 { 7 } else { 1 };
        }
    }
}

/// A small deterministic generator, so that the damage done below is the same on every
/// run.
pub(crate) struct Rng(pub u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }

    fn below(&mut self, n: usize) -> usize {
        (self.next() % n.max(1) as u64) as usize
    }
}

/// Cuts, repeats and splices a text at character boundaries.
pub(crate) fn damage(source: &str, rng: &mut Rng) -> String {
    const SPLICES: [&str; 20] = [
        "{",
        "}",
        "(",
        ")",
        "\"",
        "'",
        "<",
        ">",
        "é",
        "日本",
        "\u{feff}",
        "\0",
        "\r\n",
        "/*",
        "#",
        "https://é.test/ü/{x}",
        "\"\"\"",
        "\t",
        "\\\n",
        "r#\"",
    ];
    let mut text = source.to_string();
    let mut round = 1 + rng.below(4);
    while round > 0 {
        round -= 1;
        let mut boundaries: Vec<usize> = Vec::new();
        let mut at = 0;
        while at <= text.len() {
            if text.is_char_boundary(at) {
                boundaries.push(at);
            }
            at += 1;
        }
        let i = rng.below(boundaries.len());
        let j = rng.below(boundaries.len());
        let (i, j) = (i.min(j), i.max(j));
        // A stretch of at most 40 characters for a cut, 200 for a repeat.
        let a = boundaries[i];
        let short = boundaries[j.min(i + 40)];
        let long = boundaries[j.min(i + 200)];
        match rng.below(4) {
            0 => text.replace_range(a..short, ""),
            1 => {
                let piece = text[a..long].to_string();
                text.insert_str(a, &piece);
            }
            2 => text.insert_str(a, SPLICES[rng.below(SPLICES.len())]),
            _ => text.truncate(a),
        }
    }
    text
}

#[test]
fn damaged_source_never_panics_and_keeps_the_invariants() {
    let mut rng = Rng(0x9e37_79b9_7f4a_7c15);
    for (language, source, _, _) in FIXTURES {
        let mut round = 0;
        while round < 300 {
            let text = damage(source, &mut rng);
            let name = format!("{language} round {round}");
            // Damage may make a line too long; then there are no rows, and no panic.
            let _ = checked(language, &name, text.as_bytes());
            round += 1;
        }
    }
}

/// Every byte value, alone and between two declarations, and every pair of ASCII
/// punctuation.
#[test]
fn any_bytes_at_the_api_boundary() {
    let mut byte = 0u16;
    while byte < 256 {
        let b = byte as u8;
        for language in SUPPORTED {
            let alone = [b];
            let _ = extract(language, &alone);
            let mut between: Vec<u8> = Vec::new();
            for c in b"fn a() {}\ndef b(): pass\n" {
                between.push(*c);
            }
            between.push(b);
            for c in b"\nfn c() {}\ndef d(): pass\n" {
                between.push(*c);
            }
            match extract(language, &between) {
                Ok(x) => {
                    assert!(b < 0x80);
                    check_invariants("between", &between, &x);
                }
                Err(error) => assert_eq!(error, Error::NotUtf8),
            }
        }
        byte += 1;
    }
    let punctuation = b"!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~ \n\t";
    for a in punctuation {
        for b in punctuation {
            for c in punctuation {
                let source = [b'x', *a, *b, *c, b'y', *a, b'(', *b, b'\n', b'z'];
                for language in SUPPORTED {
                    if let Ok(x) = extract(language, &source) {
                        check_invariants("punctuation", &source, &x);
                    }
                }
            }
        }
    }
}
