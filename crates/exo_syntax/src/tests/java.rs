//! Java: the reference's own case, sources with errors, and input meant to break the
//! scanner.

use super::odd::checked;
use super::{check_invariants, extract_ok, refs, syms};

const SAMPLE_JAVA: &str = include_str!("fixtures/Sample.java");

/// The reference's `java` test (`src/syntax/extract_tests.rs`), row for row.
#[test]
fn the_reference_fixture() {
    let x = extract_ok("java", SAMPLE_JAVA);
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        [
            "class QuoteController 11-81",
            "field QuoteController.LIMIT 14-14 < QuoteController",
            "field QuoteController.client 15-15 < QuoteController",
            "field QuoteController.fallback 15-15 < QuoteController",
            "method QuoteController.QuoteController 17-19 < QuoteController",
            "method QuoteController.get 22-25 < QuoteController",
            "method QuoteController.create 27-35 < QuoteController",
            "method QuoteController.all 37-40 < QuoteController",
            "method QuoteController.audit 42-42 < QuoteController",
            "method QuoteController.log 44-44 < QuoteController",
            "method QuoteController.log 46-46 < QuoteController",
            "class QuoteController.Cache 48-52 < QuoteController",
            "field QuoteController.Cache.size 49-49 < QuoteController.Cache",
            "method QuoteController.Cache.clear 51-51 < QuoteController.Cache",
            "interface QuoteController.Listener 54-58 < QuoteController",
            "const QuoteController.Listener.PRIORITY 55-55 < QuoteController.Listener",
            "method QuoteController.Listener.changed 57-57 < QuoteController.Listener",
            "enum QuoteController.Tier 60-70 < QuoteController",
            "const QuoteController.Tier.FREE 61-61 < QuoteController.Tier",
            "const QuoteController.Tier.PAID 61-61 < QuoteController.Tier",
            "method QuoteController.Tier.Tier 63-63 < QuoteController.Tier",
            "method QuoteController.Tier.Tier 65-65 < QuoteController.Tier",
            "method QuoteController.Tier.weight 67-69 < QuoteController.Tier",
            "class QuoteController.Point 72-76 < QuoteController",
            "method QuoteController.Point.sum 73-75 < QuoteController.Point",
            "interface QuoteController.Audited 78-80 < QuoteController",
            "method QuoteController.Audited.value 79-79 < QuoteController.Audited",
        ]
    );
    assert_eq!(
        refs(&x),
        [
            "import java.util.List @3 in -",
            "import java.util.* @4 in -",
            "import com.acme.core.Money.round @5 in -",
            "import com.acme.core.PricingClient @6 in -",
            "type Base @13 in QuoteController",
            "type BaseController @13 in QuoteController",
            "type Handler @13 in QuoteController",
            "type java.io.Serializable @13 in QuoteController",
            "type PricingClient @15 in QuoteController",
            "type PricingClient @17 in QuoteController.QuoteController",
            "route /{id} @22 in QuoteController.get",
            "type Quote @23 in QuoteController.get",
            "type String @23 in QuoteController.get",
            "call client.price @24 in QuoteController.get",
            "route /create @27 in QuoteController.create",
            "type Quote @28 in QuoteController.create",
            "type Quote @28 in QuoteController.create",
            "call round @29 in QuoteController.create",
            "call audit @30 in QuoteController.create",
            "call this.audit @31 in QuoteController.create",
            "call Money.round @32 in QuoteController.create",
            "type List @33 in QuoteController.create",
            "type Quote @33 in QuoteController.create",
            "call ArrayList @33 in QuoteController.create",
            "call Quote @34 in QuoteController.create",
            "call quote.sku @34 in QuoteController.create",
            "call .withTier @34 in QuoteController.create",
            "call .normalise @34 in QuoteController.create",
            "route /all @37 in QuoteController.all",
            "type List @38 in QuoteController.all",
            "type Quote @38 in QuoteController.all",
            "call restTemplate.getForObject @39 in QuoteController.all",
            "client_url https://rates.example.test/v1/all @39 in QuoteController.all",
            "type List @39 in QuoteController.all",
            "type String @46 in QuoteController.log",
            "type String @79 in QuoteController.Audited.value",
        ]
    );
}

#[test]
fn syntax_errors_keep_what_was_read() {
    let cases = [
        (
            "class Ok { void m() {} }\nclass Broken { void n( {\n",
            "Ok.m",
        ),
        (
            "class Ok { int a; }\nclass B { String s = \"never closed\n  void after() {} }\n",
            "Ok.a",
        ),
        (
            "class Ok { void m() {} }\n/* never closed\nclass Lost {}\n",
            "Ok.m",
        ),
        (
            "class Ok { void m() {} }\n}}}\n)\n]\nclass After { int x; }\n",
            "After.x",
        ),
        (
            "class Ok { void m() { String t = \"\"\"\n never closed\n",
            "Ok.m",
        ),
        ("class Ok { List<Map<String, x; void m() {} }\n", "Ok.m"),
        ("class Ok { void m() {} @interface }\n", "Ok.m"),
    ];
    for (source, kept) in cases {
        let x = match checked("java", source, source.as_bytes()) {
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
        "x -> {",
        "new Object() { void m() {",
        "class A { class B {",
        "@A(@B(",
        "case A -> {",
        "if (x) {",
        "A<B<",
    ] {
        let mut deep = String::from("class C { void m() { Object v = ");
        for round in 0..3000 {
            deep.push_str(open);
            if round % 10 == 9 {
                deep.push('\n');
            }
        }
        let _ = checked("java", open, deep.as_bytes());
    }
    let mut wide = String::from("class Wide {\n");
    for i in 0..5000 {
        wide.push_str(&format!("  T{i} f{i} = g{i}();\n"));
    }
    wide.push_str("}\n");
    let x = extract_ok("java", &wide);
    assert_eq!(x.syms.len(), 5001);
    assert_eq!(x.refs.len(), 10000);
}

#[test]
fn odd_input_is_read_through() {
    for source in [
        "class",
        "class A",
        "class A {",
        "class A extends",
        "class A<",
        "class A<T extends",
        "interface",
        "@interface",
        "@interface A {",
        "enum",
        "enum E {",
        "enum E { A(",
        "enum E { A {",
        "enum E { A, B; int",
        "record",
        "record R(",
        "record R(int a",
        "record R<T>(T a) {",
        "import",
        "import static",
        "import a.",
        "import a.*",
        "package",
        "package a.b",
        "@",
        "@A",
        "@A(",
        "@A(x =",
        "class A { int",
        "class A { int x",
        "class A { int x =",
        "class A { int x, y",
        "class A { void",
        "class A { void m",
        "class A { void m(",
        "class A { void m(int",
        "class A { void m() throws",
        "class A { <T",
        "class A { <T>",
        "class A { <T> T",
        "class A { A(",
        "class A { static {",
        "class A { { new",
        "class A { { new B(",
        "class A { { new B() {",
        "class A { { new B[",
        "class A { { a.",
        "class A { { a.<",
        "class A { { a.<T>",
        "class A { { a.<T>b(",
        "class A { { (",
        "class A { { (A",
        "class A { { (A)",
        "class A { { (A) b",
        "class A { { x instanceof",
        "class A { { x instanceof B b",
        "class A { { for (",
        "class A { { for (A a",
        "class A { { for (A a :",
        "class A { { try (",
        "class A { { try (A a =",
        "class A { { catch (",
        "class A { { catch (A |",
        "class A { { switch (x) { case",
        "class A { { switch (x) { case A a",
        "class A { { A::",
        "class A { { A::<",
        "class A { { A[]::",
        "class A { { A.class",
        "class A { { A<",
        "class A { { A<B>",
        "class A { { A<B> c",
        "class A { { yield",
        "class A { { (a, b) ->",
        "class A { { (A a) ->",
        "\"",
        "\"\"\"",
        "'",
        "'\\",
        "0x",
        "1e",
        "@interface A { int v() default",
        "non-sealed",
        "sealed interface A permits",
        "module a {",
        "open module a.b { requires",
        "﻿class 名前 { 型 値; }",
    ] {
        let x = checked("java", source, source.as_bytes());
        if let Some(x) = x {
            check_invariants(source, source.as_bytes(), &x);
        }
    }
}
