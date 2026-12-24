//! JavaScript: the reference's own case, the readings of its grammar that the scanner
//! follows, and input meant to break it.

use super::odd::checked;
use super::{SAMPLE_JS, check_invariants, doc, javascript, refs, sym, syms};

/// The reference's `javascript` test (`src/syntax/extract_tests.rs`), row for row.
#[test]
fn the_reference_fixture() {
    let x = javascript(SAMPLE_JS);
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        [
            "const app 5-5",
            "const LIMIT 6-6",
            "var requests 7-7",
            "class QuoteView 12-29",
            "field QuoteView.count 13-13 < QuoteView",
            "field QuoteView.#secret 14-14 < QuoteView",
            "method QuoteView.format 15-15 < QuoteView",
            "method QuoteView.constructor 17-20 < QuoteView",
            "method QuoteView.render 22-24 < QuoteView",
            "method QuoteView.label 26-28 < QuoteView",
            "function showQuote 32-35",
            "function createQuote 37-40",
            "function pages 45-45",
            "function helper 47-49",
            "method QuoteView.reset 50-50 < QuoteView",
            "function Page 53-60",
        ]
    );
    assert_eq!(
        refs(&x),
        [
            "import express#* as express @1 in -",
            "import ./pricing#PricingClient @2 in -",
            "import ./pricing#round as roundCents @2 in -",
            "import axios#* as axios @3 in -",
            "call express @5 in -",
            "type BaseView @12 in QuoteView",
            "call this.format @23 in QuoteView.render",
            "call roundCents @23 in QuoteView.render",
            "call PricingClient @23 in QuoteView.render",
            "call .price @23 in QuoteView.render",
            "call axios.get @33 in showQuote",
            "client_url https://rates.example.test/v1/rates/{} @33 in showQuote",
            "call res.json @34 in showQuote",
            "call QuoteView @34 in showQuote",
            "call .render @34 in showQuote",
            "call fetch @38 in createQuote",
            "client_url /v1/audit @38 in createQuote",
            "call res.status @39 in createQuote",
            "call .end @39 in createQuote",
            "call app.get @42 in -",
            "route /v1/quotes/:id @42 in -",
            "call app.post @43 in -",
            "route /v1/quotes @43 in -",
            "call Layout @55 in Page",
            "call QuoteView @56 in Page",
        ]
    );
    assert_eq!(doc(SAMPLE_JS, &x, "showQuote"), Some("// Shows one quote."));
    assert_eq!(
        sym(&x, "createQuote").signature.as_deref(),
        Some("const createQuote = async (req, res) =>")
    );
}

#[test]
fn statements_end_at_line_ends_without_semicolons() {
    let source = "const a = 1\nlet b\nvar c = f(\n  2\n)\nfunction d() {}\nclass E {\n  x = 1\n  y\n  m() {}\n}\nconst g = () => a\nb = a\n(c)\n";
    let x = javascript(source);
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        [
            "const a 1-1",
            "var b 2-2",
            "var c 3-5",
            "function d 6-6",
            "class E 7-11",
            "field E.x 8-8 < E",
            "field E.y 9-9 < E",
            "method E.m 10-10 < E",
            "function g 12-12",
        ]
    );
    assert_eq!(refs(&x), ["call f @3 in -", "call a @13 in -"]);
}

#[test]
fn a_slash_divides_or_starts_a_regular_expression() {
    let source = "const a = b / c / d\nconst r = /[/'\"`]{2}/.test(s)\nconst q = x ? /'/ : y / 2 / z\nfunction after() {}\n";
    let x = javascript(source);
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        [
            "const a 1-1",
            "const r 2-2",
            "const q 3-3",
            "function after 4-4"
        ]
    );
    assert_eq!(refs(&x), ["call .test @2 in -"]);
}

#[test]
fn templates_hold_code_and_jsx_holds_text() {
    let source = "const t = `it's ${f(`n ${g()}`)} \"x\"`\nconst el = <p title=\"it's\">don't {h()} <Quote text='\"' /></p>\nfunction after() {}\n";
    let x = javascript(source);
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        ["const t 1-1", "const el 2-2", "function after 3-3"]
    );
    assert_eq!(
        refs(&x),
        [
            "call f @1 in -",
            "call g @1 in -",
            "call h @2 in -",
            "call Quote @2 in -"
        ]
    );
}

#[test]
fn a_brace_opens_a_block_or_an_object() {
    let source = "if (a) { b() } else { c() }\nconst o = { m() { d() }, n: function () { e() }, p: () => { f() } }\nfor (const k of ks) { g(k) }\nx = { get v() { return h() } }\nlabel: { i() }\nswitch (s) { case 1: { j() } }\n";
    let x = javascript(source);
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        ["const o 2-2", "function m 2-2", "function v 4-4"]
    );
    assert_eq!(x.refs.len(), 9);
}

#[test]
fn a_comment_above_a_statement_goes_to_the_first_symbol_inside() {
    let source = "// Above the call.\nregister(function () {\n  var inner = 1;\n});\n// Above the block.\n{\n  var other = 2;\n}\n";
    let x = javascript(source);
    assert_eq!(doc(source, &x, "inner"), Some("// Above the call."));
    assert_eq!(doc(source, &x, "other"), None);
}

#[test]
fn syntax_errors_keep_what_was_read() {
    let cases = [
        ("function ok() {}\nfunction broken( {\n", "ok"),
        (
            "class Ok { m() {} }\nconst s = 'never closed\nfunction after() {}\n",
            "Ok.m",
        ),
        ("function ok() {}\nconst t = `never ${closed\n", "ok"),
        (
            "function ok() {}\n}}}\n)\n]\nfunction after() {}\n",
            "after",
        ),
        (
            "function ok() {}\nconst e = <div><span>never closed\n",
            "ok",
        ),
        (
            "function ok() {}\n/* never closed\nfunction lost() {}\n",
            "ok",
        ),
    ];
    for (source, kept) in cases {
        let x = match checked("javascript", source, source.as_bytes()) {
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

/// Nesting costs heap and not stack, and long chains cost no more than their length.
#[test]
fn deep_nesting_and_long_lists_are_bounded() {
    let mut nested = String::from("const v =\n");
    for round in 0..3000 {
        nested.push_str(match round % 4 {
            0 => "[",
            1 => "(",
            2 => "{a:",
            _ => "`${",
        });
        if round % 30 == 29 {
            nested.push('\n');
        }
    }
    let _ = checked("javascript", "nested", nested.as_bytes());

    let mut tags = String::new();
    for round in 0..2000 {
        tags.push_str("<A b={");
        if round % 20 == 19 {
            tags.push('\n');
        }
    }
    let _ = checked("javascript", "tags", tags.as_bytes());

    let mut classes = String::new();
    for _ in 0..1500 {
        classes.push_str("class A { m() { return class B extends\n");
    }
    let _ = checked("javascript", "classes", classes.as_bytes());

    let mut wide = String::from("const first = 0");
    for i in 0..5000 {
        wide.push_str(&format!(",\n  v{i} = f{i}()"));
    }
    wide.push_str(";\n");
    let x = javascript(&wide);
    assert_eq!(x.syms.len(), 5001);
    assert_eq!(x.refs.len(), 5000);

    let mut arrows = String::from("const f =\n");
    for _ in 0..4000 {
        arrows.push_str("a =>\n");
    }
    arrows.push_str("1\n");
    let x = javascript(&arrows);
    assert_eq!(syms(&x), ["function f 1-4002"]);
}

#[test]
fn odd_input_is_read_through() {
    let source = "#!/usr/bin/env node\r\n\u{feff}// Doc.\r\nfunction a() {\r\n  b('\\x00', \"\\\r\n\", `\r\n`)\r\n}\r\n\r\nconst 名前 = (世界) => 世界\r\n";
    let x = javascript(source);
    assert_eq!(syms(&x), ["function a 3-7", "function 名前 9-9"]);
    assert_eq!(refs(&x), ["call b @4 in a"]);
    check_invariants("odd.js", source.as_bytes(), &x);
    for source in [
        "import",
        "import {",
        "import x from",
        "export",
        "export {",
        "export default",
        "export * from",
        "class",
        "class {",
        "class A extends",
        "class A { static",
        "class A { get",
        "class A { [",
        "function",
        "function (",
        "function* ",
        "async",
        "async function",
        "const",
        "const {",
        "const [",
        "const a =",
        "const a = (",
        "const a = async",
        "let",
        "new",
        "new (",
        "a?.",
        "a?.(",
        "`${",
        "`${`${",
        "<",
        "<a",
        "<a b=",
        "<a b={",
        "<a>",
        "<a></",
        "</a>",
        "<>",
        "/",
        "/=",
        "/[",
        "a = /",
        "@",
        "@a.b(",
        "x = { get",
        "x = { async *",
        "x = { [",
        "exports.a =",
        "A.prototype.b = function",
        "=>",
        "() =>",
        "require(",
        "require('",
        "await (",
        "for (const",
        "0x",
        "1e",
        ".5.",
        "#",
        "#!",
        "\\",
        "'\\",
    ] {
        let _ = checked("javascript", source, source.as_bytes());
    }
}
