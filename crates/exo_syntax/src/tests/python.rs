//! Python: the reference's fixture test, signatures, docs, and the lexer's hard cases.

use super::{SAMPLE_PY, doc, python, refs, sym, syms};

/// Python: decorators, a docstring, nested classes and functions, every import form.
#[test]
fn the_reference_s_python_fixture() {
    let x = python(SAMPLE_PY);
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        [
            "const DEFAULT_CURRENCY 10-10",
            "var retries 11-11",
            "function quote 15-22",
            "function health 25-27",
            "class Catalog 30-48",
            "field Catalog.kind 33-33 < Catalog",
            "field Catalog.size 34-34 < Catalog",
            "method Catalog.__init__ 36-37 < Catalog",
            "method Catalog.build 39-44 < Catalog",
            "function Catalog.build.keep 41-42 < Catalog.build",
            "class Catalog.Entry 46-48 < Catalog",
            "method Catalog.Entry.cents 47-48 < Catalog.Entry",
            "function self_check 51-52",
        ]
    );
    assert_eq!(
        refs(&x),
        [
            "import os @3 in -",
            "import json as j @4 in -",
            "import acme.pricing.rates @5 in -",
            "import .sibling @6 in -",
            "import ..core.models.Quote as QuoteModel @7 in -",
            "import ..core.models.Money @7 in -",
            "import flask.* @8 in -",
            "type int @11 in -",
            "call app.route @15 in -",
            "route /v1/quotes/<int:quote_id> @15 in -",
            "type int @17 in quote",
            "type Optional @17 in quote",
            "type str @17 in quote",
            "type Dict @17 in quote",
            "type str @17 in quote",
            "type Money @17 in quote",
            "call QuoteModel.load @19 in quote",
            "call self_check @20 in quote",
            "call requests.get @21 in quote",
            "client_url https://rates.example.test/v1/rates/{} @21 in quote",
            "call acme.pricing.rates.convert @22 in quote",
            "call response.json @22 in quote",
            "call router.get @25 in -",
            "route /v1/health @25 in -",
            "type Base @30 in Catalog",
            "type int @34 in Catalog",
            "call Catalog @44 in Catalog.build",
            "call filter @44 in Catalog.build",
            "type Money @46 in Catalog.Entry",
            "call super @48 in Catalog.Entry.cents",
            "call .cents @48 in Catalog.Entry.cents",
            "call self.parent.lookup @48 in Catalog.Entry.cents",
            "call quote @56 in -",
        ]
    );
}

#[test]
fn signatures_are_the_declaration_without_its_body() {
    let cases = [
        (
            "quote",
            "def quote(quote_id: int, currency: Optional[str] = None) -> Dict[str, Money]",
        ),
        ("health", "async def health()"),
        ("Catalog", "class Catalog(Base, metaclass=Registry)"),
    ];
    let x = python(SAMPLE_PY);
    for (qname, wanted) in cases {
        assert_eq!(sym(&x, qname).signature.as_deref(), Some(wanted), "{qname}");
    }
}

#[test]
fn a_docstring_is_the_doc() {
    let x = python(SAMPLE_PY);
    // A docstring wins over the comment above the decorators.
    assert_eq!(
        doc(SAMPLE_PY, &x, "quote"),
        Some("\"\"\"Return one quote.\"\"\"")
    );
    assert_eq!(
        doc(SAMPLE_PY, &x, "Catalog"),
        Some("\"\"\"Every price we know.\"\"\"")
    );
    assert_eq!(doc(SAMPLE_PY, &x, "health"), None);
    // Without a docstring the comment above is the doc.
    let source = "# About f.\n# More.\ndef f():\n    return 1\n\n# stray\n\ndef g(): pass\nx = 1  # about x\ndef h(): pass\n";
    let x = python(source);
    assert_eq!(doc(source, &x, "f"), Some("# About f.\n# More."));
    assert_eq!(doc(source, &x, "g"), None);
    assert_eq!(doc(source, &x, "h"), None);
}

#[test]
fn indentation_with_tabs_spaces_and_continuations() {
    let source = "def a():\n\tif x:\n\t\ty = 1\n\treturn y\ndef b():\n    z = [\n1,\n  2,\n]\n    w = 1 + \\\n2\n    def c(): pass\n    return z\nclass K:\n  def m(self):\n        pass\n  n = 1\n";
    let x = python(source);
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        [
            "function a 1-4",
            "function b 5-13",
            "function b.c 12-12 < b",
            "class K 14-17",
            "method K.m 15-16 < K",
            "field K.n 17-17 < K",
        ]
    );
}

#[test]
fn strings_hide_what_is_in_them() {
    let source = "def a():\n    \"\"\"doc\ndef in_doc(): pass\n\"\"\"\n    x = '''\ndef in_triple(): pass\n'''\n    y = r'\\d' + b\"def in_bytes(): pass\" + f\"{call(1)} def in_f(): pass\"\n    return '# not a comment'  # def in_comment(): pass\ndef b(): pass\n";
    let x = python(source);
    assert!(!x.partial);
    assert_eq!(syms(&x), ["function a 1-9", "function b 10-10"]);
    assert_eq!(refs(&x), ["call call @8 in a"]);
    assert_eq!(
        doc(source, &x, "a"),
        Some("\"\"\"doc\ndef in_doc(): pass\n\"\"\"")
    );
}

#[test]
fn decorators_and_async_definitions() {
    let source = "@first\n@second(arg())\nasync def f(x: T) -> U:\n    await g(x)\n\nclass C:\n    @staticmethod\n    def s(): pass\n    @app.post('/v1/x')\n    async def p(self): pass\n";
    let x = python(source);
    assert_eq!(
        syms(&x),
        [
            "function f 1-4",
            "class C 6-10",
            "method C.s 7-8 < C",
            "method C.p 9-10 < C",
        ]
    );
    assert_eq!(
        sym(&x, "f").signature.as_deref(),
        Some("async def f(x: T) -> U")
    );
    assert_eq!(
        refs(&x),
        [
            "call second @2 in -",
            "call arg @2 in -",
            "type T @3 in f",
            "type U @3 in f",
            "call g @4 in f",
            "call app.post @9 in C",
            "route /v1/x @9 in C",
        ]
    );
}

/// Checked against the reference: a comment that ends a block takes the carriage
/// return of its line with it; a doc span does not.
#[test]
fn carriage_returns_at_the_end_of_a_block() {
    let source = "# Doc.\r\n# More.\r\ndef a():\r\n    b()  # t1\r\n\r\ndef c(): pass  # t2\r\nclass K:\r\n    x = 1\r\n    # tail\r\n# top\r\n@dec\r\n# inner\r\ndef d():\r\n    return 1 # t3\r\n# after\r\n";
    let x = python(source);
    let mut spans = Vec::new();
    for s in &x.syms {
        spans.push((s.qname.as_str(), s.start_byte, s.end_byte, s.doc));
    }
    assert_eq!(
        spans,
        [
            ("a", 17, 41, Some((0, 15))),
            ("c", 44, 64, None),
            ("K", 65, 97, None),
            ("K.x", 79, 84, None),
            ("d", 105, 148, Some((111, 118))),
        ]
    );
}
