//! C#: the reference's own case, sources with errors, and input meant to break the
//! scanner.

use super::odd::checked;
use super::{check_invariants, extract_ok, refs, syms};

const SAMPLE_CS: &str = include_str!("fixtures/Sample.cs");

/// The reference's `c_sharp` test (`src/syntax/extract_tests.rs`), row for row.
#[test]
fn the_reference_fixture() {
    let x = extract_ok("c_sharp", SAMPLE_CS);
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        [
            "module Acme.Pricing 6-62",
            "class Acme.Pricing.QuoteController 9-43 < Acme.Pricing",
            "field Acme.Pricing.QuoteController._client 13-13 < Acme.Pricing.QuoteController",
            "field Acme.Pricing.QuoteController.Limit 14-14 < Acme.Pricing.QuoteController",
            "field Acme.Pricing.QuoteController.Count 15-15 < Acme.Pricing.QuoteController",
            "field Acme.Pricing.QuoteController.Changed 16-16 < Acme.Pricing.QuoteController",
            "method Acme.Pricing.QuoteController.QuoteController 18-21 < Acme.Pricing.QuoteController",
            "method Acme.Pricing.QuoteController.Get 23-31 < Acme.Pricing.QuoteController",
            "method Acme.Pricing.QuoteController.Audit 33-37 < Acme.Pricing.QuoteController",
            "function Acme.Pricing.QuoteController.Audit.Twice 35-35 < Acme.Pricing.QuoteController.Audit",
            "class Acme.Pricing.QuoteController.Cache 39-42 < Acme.Pricing.QuoteController",
            "method Acme.Pricing.QuoteController.Cache.Clear 41-41 < Acme.Pricing.QuoteController.Cache",
            "interface Acme.Pricing.IHandler 45-49 < Acme.Pricing",
            "method Acme.Pricing.IHandler.Handle 47-47 < Acme.Pricing.IHandler",
            "field Acme.Pricing.IHandler.Priority 48-48 < Acme.Pricing.IHandler",
            "struct Acme.Pricing.Point 51-55 < Acme.Pricing",
            "field Acme.Pricing.Point.X 53-53 < Acme.Pricing.Point",
            "field Acme.Pricing.Point.Y 54-54 < Acme.Pricing.Point",
            "enum Acme.Pricing.Tier 57-57 < Acme.Pricing",
            "const Acme.Pricing.Tier.Free 57-57 < Acme.Pricing.Tier",
            "const Acme.Pricing.Tier.Paid 57-57 < Acme.Pricing.Tier",
            "class Acme.Pricing.Money 59-59 < Acme.Pricing",
            "type Acme.Pricing.Visitor 61-61 < Acme.Pricing",
        ]
    );
    assert_eq!(
        refs(&x),
        [
            "import System @1 in -",
            "import System.Collections.Generic @2 in -",
            "import System.Math @3 in -",
            "import Acme.Core.PricingClient as Client @4 in -",
            "type ControllerBase @11 in Acme.Pricing.QuoteController",
            "type IHandler @11 in Acme.Pricing.QuoteController",
            "type PricingClient @13 in Acme.Pricing.QuoteController",
            "type EventHandler @16 in Acme.Pricing.QuoteController",
            "type PricingClient @18 in Acme.Pricing.QuoteController.QuoteController",
            "type Task @24 in Acme.Pricing.QuoteController.Get",
            "type Quote @24 in Acme.Pricing.QuoteController.Get",
            "call Audit @26 in Acme.Pricing.QuoteController.Get",
            "call _client.Price @27 in Acme.Pricing.QuoteController.Get",
            "call Quote @28 in Acme.Pricing.QuoteController.Get",
            "call Math.Round @29 in Acme.Pricing.QuoteController.Get",
            "call quote.WithTier @30 in Acme.Pricing.QuoteController.Get",
            "call .Normalise @30 in Acme.Pricing.QuoteController.Get",
            "call Twice @36 in Acme.Pricing.QuoteController.Audit",
        ]
    );
}

#[test]
fn syntax_errors_keep_what_was_read() {
    let cases = [
        (
            "class Ok { void M() {} }\nclass Broken { void N( {\n",
            "Ok.M",
        ),
        (
            "class Ok { int a; }\nclass B { string s = \"never closed\n  void After() {} }\n",
            "Ok.a",
        ),
        (
            "class Ok { void M() {} }\n/* never closed\nclass Lost {}\n",
            "Ok.M",
        ),
        (
            "class Ok { void M() {} }\n}}}\n)\n]\nclass After { int x; }\n",
            "After.x",
        ),
        (
            "class Ok { void M() { var t = \"\"\"\n never closed\n",
            "Ok.M",
        ),
        ("class Ok { void M() { var t = $\"{a + \n", "Ok.M"),
        (
            "class Ok { List<Dictionary<string, x; void M() {} }\n",
            "Ok.M",
        ),
        (
            "class Ok { void M() {} }\n#if A\nclass P {\n#else\nclass Q {\n#endif\n}\n",
            "Ok.M",
        ),
        (
            "namespace N;\nclass Ok { void M(bool async) { Use(async); } }\n",
            "N.Ok.M",
        ),
    ];
    for (source, kept) in cases {
        let x = match checked("c_sharp", source, source.as_bytes()) {
            Some(x) => x,
            None => panic!("{source}: no rows"),
        };
        assert!(
            x.syms.iter().any(|s| s.qname == kept),
            "{source}: {:?}",
            syms(&x)
        );
    }
}

/// Nesting costs heap and not stack, or is cut at a fixed depth; long lists cost no
/// more than their length.
#[test]
fn deep_nesting_and_long_lists_are_bounded() {
    for open in [
        "(",
        "[",
        "{",
        "new A<",
        "List<",
        "(Foo) (",
        "a.b(",
        "x => {",
        "new { A = ",
        "class A { class B {",
        "[A(",
        "o is { P: ",
        "o switch { ",
        "if (x) {",
        "A<B<",
        "(A, ",
        "$\"{",
        "$\"{$\"",
        "delegate*<",
        "new A<B>(",
        "(T)a.B<C>(",
        "namespace N {",
        "#if A\n",
        "x ? ",
        "a?.",
    ] {
        let mut deep = String::from("class C { void M() { object v = ");
        for round in 0..3000 {
            deep.push_str(open);
            if round % 10 == 9 {
                deep.push('\n');
            }
        }
        let _ = checked("c_sharp", open, deep.as_bytes());
    }
    let mut wide = String::from("class Wide {\n");
    for i in 0..5000 {
        wide.push_str(&format!("  T{i} f{i} = G{i}();\n"));
    }
    wide.push_str("}\n");
    let x = extract_ok("c_sharp", &wide);
    assert_eq!(x.syms.len(), 5001);
    assert_eq!(x.refs.len(), 10000);
}

#[test]
fn odd_input_is_read_through() {
    for source in [
        "class",
        "class A",
        "class A {",
        "class A :",
        "class A<",
        "class A<T> where",
        "class A<T> where T :",
        "interface",
        "struct",
        "enum",
        "enum E {",
        "enum E { A =",
        "enum E { A, [",
        "record",
        "record R(",
        "record R(int a",
        "record struct",
        "record struct R(int a) {",
        "using",
        "using static",
        "using A =",
        "using A.",
        "using global::",
        "global using",
        "extern alias",
        "namespace",
        "namespace A",
        "namespace A.B;",
        "namespace A {",
        "[",
        "[A",
        "[A(",
        "[assembly:",
        "[assembly: A(x =",
        "class A { int",
        "class A { int x",
        "class A { int x =",
        "class A { int x, y",
        "class A { void",
        "class A { void M",
        "class A { void M(",
        "class A { void M(int",
        "class A { void M() where",
        "class A { void M<T",
        "class A { A(",
        "class A { A() :",
        "class A { A() : base(",
        "class A { ~A(",
        "class A { static A() {",
        "class A { int P {",
        "class A { int P { get",
        "class A { int P { get; } =",
        "class A { int P =>",
        "class A { int this[",
        "class A { int this[int i] {",
        "class A { event",
        "class A { event E F {",
        "class A { public static A operator",
        "class A { public static A operator +(",
        "class A { public static implicit operator",
        "class A { public static implicit operator B(",
        "class A { delegate",
        "class A { delegate void D(",
        "class A { void M() { new",
        "class A { void M() { new B(",
        "class A { void M() { new B {",
        "class A { void M() { new B[",
        "class A { void M() { new(",
        "class A { void M() { new[] {",
        "class A { void M() { new B<",
        "class A { void M() { new B<C>(",
        "class A { void M() { new B<C>(d) {",
        "class A { void M() { a.",
        "class A { void M() { a?.",
        "class A { void M() { a?[",
        "class A { void M() { a.B<",
        "class A { void M() { a.B<C>",
        "class A { void M() { a.B<C>(",
        "class A { void M() { (",
        "class A { void M() { (A",
        "class A { void M() { (A)",
        "class A { void M() { (A) b",
        "class A { void M() { (A)b.C<D>(",
        "class A { void M() { x is",
        "class A { void M() { x is B b",
        "class A { void M() { x is {",
        "class A { void M() { x is B(",
        "class A { void M() { x is not",
        "class A { void M() { x as",
        "class A { void M() { x as B?",
        "class A { void M() { x switch {",
        "class A { void M() { x switch { A a =>",
        "class A { void M() { x switch { A(",
        "class A { void M() { for (",
        "class A { void M() { foreach (",
        "class A { void M() { foreach (A a",
        "class A { void M() { foreach (A<B> a in",
        "class A { void M() { using (",
        "class A { void M() { using var",
        "class A { void M() { await using",
        "class A { void M() { fixed (",
        "class A { void M() { catch (",
        "class A { void M() { catch (A a) when (",
        "class A { void M() { switch (x) { case",
        "class A { void M() { switch (x) { case A a",
        "class A { void M() { switch (x) { case A a when",
        "class A { void M() { typeof(",
        "class A { void M() { typeof(A<",
        "class A { void M() { default(",
        "class A { void M() { nameof(",
        "class A { void M() { stackalloc",
        "class A { void M() { from a in",
        "class A { void M() { from A a in b select",
        "class A { void M() { (a, b) =>",
        "class A { void M() { (A a) =>",
        "class A { void M() { async",
        "class A { void M() { async (",
        "class A { void M() { static A (",
        "class A { void M() { delegate (",
        "class A { void M() { delegate {",
        "class A { void M() { int L(",
        "class A { void M() { int L(int a) =>",
        "class A { void M() { A b = c, d",
        "class A { void M() { (A a, B b) =",
        "class A { void M() { F(out",
        "class A { void M() { F(out A a",
        "class A { void M() { F(a * b",
        "class A { void M() { F(a < b, c >",
        "class A { void M() { &a.B(",
        "class A { void M() { a[..",
        "\"",
        "@\"",
        "@\"\"\"",
        "$\"",
        "$\"{",
        "$\"{a:",
        "$\"{a,",
        "$@\"{",
        "$\"\"\"",
        "$$\"\"\"{{",
        "$$\"\"\"{{a}",
        "\"\"\"",
        "\"a\"u8",
        "\"a\"u",
        "'",
        "'\\",
        "0x",
        "1e",
        "1_0.0e+",
        "@class",
        "@",
        "#",
        "#if",
        "#if A",
        "#else",
        "#endif",
        "#endif\n#endif\n#else",
        "#region",
        "# if A\nnamespace N;\n# endif",
        "#if A\nnamespace N;",
        "#if A\n#else\nnamespace N;",
        "#if A\n[B]",
        "#if A\n[B]\n#endif",
        "#if A\n[B]\n#endif\nclass",
        "delegate*",
        "delegate* unmanaged",
        "delegate* unmanaged[",
        "delegate*<",
        "where",
        "global::",
        "a::",
        "﻿class 名前 { 型 値; }",
        "﻿// c\nclass A { }",
        "﻿#if A\nclass A { }",
    ] {
        let x = checked("c_sharp", source, source.as_bytes());
        if let Some(x) = x {
            check_invariants(source, source.as_bytes(), &x);
        }
    }
}
