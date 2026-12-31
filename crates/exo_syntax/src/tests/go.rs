//! Go: the reference's own case, the readings of its grammar that the scanner follows,
//! and input meant to break it.

use super::odd::checked;
use super::{SAMPLE_GO, check_invariants, doc, go, refs, sym, syms};
use crate::extract;

/// The reference's `go` test (`src/syntax/extract_tests.rs`), row for row.
#[test]
fn the_reference_fixture() {
    let x = go(SAMPLE_GO);
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        [
            "module pricing 2-2",
            "const DefaultCurrency 13-13",
            "const Free 16-16",
            "const Paid 16-16",
            "const Custom 17-17",
            "var requests 20-20",
            "struct Client 23-28",
            "field Client.Base 24-24 < Client",
            "field Client.name 25-25 < Client",
            "field Client.label 25-25 < Client",
            "interface Pricer 31-34",
            "method Pricer.Price 32-32 < Pricer",
            "type ID 36-36",
            "type Quotes 38-38",
            "struct Pair 40-43",
            "field Pair.Key 41-41 < Pair",
            "field Pair.Val 42-42 < Pair",
            "method Client.Price 46-48 < Client",
            "method Pair.First 50-52 < Pair",
            "function Total 54-56",
            "function main 58-69",
            "function handleQuotes 71-71",
        ]
    );
    assert_eq!(
        refs(&x),
        [
            "import fmt @5 in -",
            "import net/http @6 in -",
            "import example.test/acme/payments/svc/internal/util as util @8 in -",
            "import strings as . @9 in -",
            "import embed as _ @10 in -",
            "type http.Handler @26 in Client",
            "type Cache @27 in Client",
            "type fmt.Stringer @33 in Pricer",
            "type Client @38 in -",
            "type K @41 in Pair",
            "type V @42 in Pair",
            "type Client @46 in Client.Price",
            "call util.Round @47 in Client.Price",
            "type Pair @50 in Pair.First",
            "type K @50 in Pair.First",
            "type V @50 in Pair.First",
            "type K @50 in Pair.First",
            "type T @54 in Total",
            "call len @55 in Total",
            "type Client @59 in main",
            "call fmt.Println @60 in main",
            "call Total @60 in main",
            "call c.Price @61 in main",
            "call http.HandleFunc @62 in main",
            "route /v1/quotes @62 in main",
            "call mux.HandleFunc @63 in main",
            "route GET /v1/quotes/{id} @63 in main",
            "call r.POST @64 in main",
            "route /v1/claims/:id @64 in main",
            "call http.Get @65 in main",
            "client_url https://rates.example.test/v1/rates @65 in main",
            "call audit @66 in main",
            "call ToUpper @66 in main",
            "type Pricer @67 in main",
            "type http.ResponseWriter @71 in handleQuotes",
            "type http.Request @71 in handleQuotes",
        ]
    );
    assert_eq!(
        doc(SAMPLE_GO, &x, "Client"),
        Some("// Client looks prices up.")
    );
    assert_eq!(
        sym(&x, "Client.Price").signature.as_deref(),
        Some("func (c *Client) Price(sku string) (int, error)")
    );
}

#[test]
fn a_method_finds_its_receiver_declared_later() {
    let x = go(
        "package p\n\nfunc (s *Store) Get() {}\n\ntype Store struct{}\n\nfunc (r pkg.Remote) Far() {}\n",
    );
    assert_eq!(
        syms(&x),
        [
            "module p 1-1",
            "method Store.Get 3-3 < Store",
            "struct Store 5-5",
            "method Far 7-7",
        ]
    );
}

#[test]
fn statement_ends_come_at_line_ends() {
    // No `;` anywhere: each declaration ends at its line.
    let x = go(
        "package p\nvar a = 1\nvar b = f(\n\t2,\n)\nconst c = \"s\"\ntype T int\nfunc g() { return }\n",
    );
    assert_eq!(
        syms(&x),
        [
            "module p 1-1",
            "var a 2-2",
            "var b 3-5",
            "const c 6-6",
            "type T 7-7",
            "function g 8-8",
        ]
    );
    assert_eq!(refs(&x), ["call f @3 in -"]);
    // The same with `;` and on one line.
    let x =
        go("package p; var a = 1; var b = f(2); const c = \"s\"; type T int; func g() { return }");
    assert_eq!(x.syms.len(), 6);
    assert_eq!(sym(&x, "b").signature.as_deref(), Some("var b = f(2)"));
}

#[test]
fn a_brace_in_a_header_opens_the_body_not_a_literal() {
    let source = "package p\nfunc f(v T) {\n\tif v == x {\n\t\tg()\n\t}\n\tfor _, e := range list {\n\t\th(e)\n\t}\n\tswitch k {\n\tcase 1:\n\t}\n\tif v == (T{}) {\n\t}\n\tfor _, e := range []U{{}} {\n\t}\n}\n";
    let x = go(source);
    assert!(!x.partial);
    assert_eq!(
        refs(&x),
        [
            "type T @2 in f",
            "call g @4 in f",
            "call h @7 in f",
            "type T @12 in f",
            "type U @14 in f",
        ]
    );
}

/// What the reference grammar makes of brackets after a name; see `go_scan::generic`.
#[test]
fn brackets_after_a_name_are_an_index_or_type_arguments() {
    let cases: [(&str, &[&str]); 12] = [
        ("m[k]", &[]),
        ("m[k](x)", &["type m", "type k"]),
        ("m[k]()", &[]),
        ("m[k](x, y)", &[]),
        ("F[A, B](x, y)", &["call F", "type A", "type B"]),
        ("F[A, B](x)", &["type F", "type A", "type B"]),
        ("p.F[q.A]()", &["call p.F", "type q.A"]),
        ("F[[]A]()", &["call F", "type A"]),
        ("F[A]{}", &["type F", "type A"]),
        ("a.b[c.d][e.f]", &["type a.b", "type c.d", "type e.f"]),
        ("a.b[c][e.f]", &[]),
        ("a[b[c]][d]", &["type a", "type b", "type c", "type d"]),
    ];
    for (expression, want) in cases {
        let source = format!("package p\nfunc f() {{\n\tv := {expression}\n}}\n");
        let x = go(&source);
        assert!(!x.partial, "{expression}");
        let mut got = Vec::new();
        for r in &x.refs {
            got.push(format!("{} {}", r.kind.as_str(), r.name));
        }
        assert_eq!(got, want, "{expression}");
    }
}

#[test]
fn comments_before_the_first_statement_of_a_block_document_nothing() {
    let source =
        "package p\nfunc f() {\n\t// The block's.\n\ttype A int\n\t// B's.\n\ttype B int\n}\n";
    let x = go(source);
    assert_eq!(doc(source, &x, "f.A"), None);
    assert_eq!(doc(source, &x, "f.B"), Some("// B's."));
}

#[test]
fn a_block_comment_that_never_ends_is_a_division_and_a_star() {
    let x = go("package p\nfunc f() int {\n\treturn a /*b\n}\nfunc g() {}\n");
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        ["module p 1-1", "function f 2-4", "function g 5-5"]
    );
}

#[test]
fn syntax_errors_keep_what_was_read() {
    let cases = [
        ("package p\nfunc ok() {}\nfunc broken( {\n", "ok"),
        (
            "package p\ntype Ok struct { A int }\nfunc tail() { s := \"never closed\n}\n",
            "Ok",
        ),
        (
            "package p\nfunc ok() {}\nvar s = `never closed\nfunc lost() {}\n",
            "ok",
        ),
        (
            "package p\nfunc ok() {}\n}}}\n)\n]\nfunc after() {}\n",
            "after",
        ),
        (
            "package p\nfunc ok() {}\nfunc cut() {\n\tif x {\n\t\tcall(",
            "ok",
        ),
    ];
    for (source, kept) in cases {
        let x = match checked("go", source, source.as_bytes()) {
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
    // A file that ends inside a body: the function ends with its signature.
    let x = go("package p\nfunc cut(a int) int {\n\tb(a)\n");
    assert_eq!(syms(&x), ["module p 1-1", "function cut 2-2"]);
    assert_eq!(refs(&x), ["call b @3 in -"]);
}

/// Types nest through a fixed number of calls; past it the names are still read, as
/// expressions, and nothing overflows the stack.
#[test]
fn deep_types_and_long_lists_are_bounded() {
    let mut deep = String::from("package p\nvar v ");
    for round in 0..3000 {
        deep.push_str("[]*");
        if round % 40 == 39 {
            deep.push('\n');
        }
    }
    deep.push_str("T\n");
    let x = go(&deep);
    assert_eq!(syms(&x), ["module p 1-1", "var v 2-77"]);

    let mut nested = String::from("package p\ntype T ");
    for _ in 0..2000 {
        nested.push_str("struct{ F\n");
    }
    nested.push_str("int");
    for _ in 0..2000 {
        nested.push_str("\n}");
    }
    nested.push('\n');
    let _ = checked("go", "nested structs", nested.as_bytes());

    let mut generic = String::from("package p\nfunc f() {\n\tv := a");
    for round in 0..1500 {
        generic.push_str("[b");
        if round % 40 == 39 {
            generic.push('\n');
        }
    }
    for round in 0..1500 {
        generic.push(']');
        if round % 40 == 39 {
            generic.push('\n');
        }
    }
    generic.push_str("\n}\n");
    let _ = checked("go", "nested brackets", generic.as_bytes());

    let mut wide = String::from("package p\nfunc f(");
    for i in 0..5000 {
        wide.push_str(&format!("a{i} T{i},\n"));
    }
    wide.push_str(") {}\n");
    let x = go(&wide);
    assert_eq!(x.refs.len(), 5000);

    let mut calls = String::from("package p\nfunc f() {\n\tx");
    for _ in 0..3000 {
        calls.push_str(".m()");
    }
    calls.push_str("\n}\n");
    // A line too long to be written by hand is not read.
    assert!(extract("go", calls.as_bytes()).is_err());
}

#[test]
fn odd_bytes_are_read_through() {
    let source = "\u{feff}package p\r\n\r\n// Doc.\r\nfunc a() {\r\n\tb(\"\\x00\", '\\'', `raw\r\n`)\r\n}\r\n\r\nfunc 名前(世界 型) {}\r\n";
    let x = go(source);
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        ["module p 1-1", "function a 4-7", "function 名前 9-9"]
    );
    assert_eq!(refs(&x), ["call b @5 in a", "type 型 @9 in 名前"]);
    assert_eq!(doc(source, &x, "a"), Some("// Doc."));
    check_invariants("odd.go", source.as_bytes(), &x);
    for source in [
        "package",
        "package\n",
        "func",
        "func (",
        "func (a",
        "type",
        "type (",
        "var (",
        "const x",
        "import (",
        "import",
        "x := [",
        "func f() { a.(",
        "type T[",
        "type T interface {",
        "case",
        "} } }",
    ] {
        let _ = checked("go", source, source.as_bytes());
    }
}
