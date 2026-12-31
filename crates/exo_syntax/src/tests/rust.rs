//! Rust: the reference's fixture test, signatures, docs, and the lexer's hard cases.

use super::{SAMPLE_RS, doc, refs, rust, sym, syms};

/// Rust: modules, impl blocks, generics, a trait with a default method, enum variants,
/// a macro, route attributes.
#[test]
fn the_reference_s_rust_fixture() {
    let x = rust(SAMPLE_RS);
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        [
            "module limits 8-11",
            "const limits.MAX_UNITS 9-9 < limits",
            "var limits.DEFAULT_CURRENCY 10-10 < limits",
            "module rates 13-13",
            "struct PricingClient 17-20",
            "field PricingClient.base 18-18 < PricingClient",
            "field PricingClient.cache 19-19 < PricingClient",
            "struct Cents 22-22",
            "enum Tier 24-28",
            "const Tier.Free 25-25 < Tier",
            "const Tier.Paid 26-26 < Tier",
            "const Tier.Custom 27-27 < Tier",
            "trait Priced 30-38",
            "type Priced.Output 31-31 < Priced",
            "method Priced.price 33-33 < Priced",
            "method Priced.doubled 35-37 < Priced",
            "type Quotes 40-40",
            "method PricingClient.new 44-49 < PricingClient",
            "method PricingClient.quote 52-60 < PricingClient",
            "type PricingClient.Output 64-64 < PricingClient",
            "method PricingClient.price 66-68 < PricingClient",
            "macro cents 71-75",
            "function describe 77-83",
            "function router 85-89",
            "function show_claim 91-91",
            "function health 93-97",
            "function legacy_total 100-100",
        ]
    );
    assert_eq!(
        refs(&x),
        [
            "import std::collections::BTreeMap as Map @3 in -",
            "import std::collections::HashMap @3 in -",
            "import crate::store::db::* @4 in -",
            "import super::util @5 in -",
            "import super::util::round @5 in -",
            "type Clone @17 in PricingClient",
            "type HashMap @19 in PricingClient",
            "type String @19 in PricingClient",
            "type T @19 in PricingClient",
            "call self.price @36 in Priced.doubled",
            "type Map @40 in -",
            "type String @40 in -",
            "type Cents @40 in -",
            "type Clone @42 in -",
            "type PricingClient @42 in -",
            "type T @42 in -",
            "type PricingClient @45 in PricingClient.new",
            "call HashMap::new @47 in PricingClient.new",
            "route /v1/quotes/{sku} @51 in -",
            "type Tier @52 in PricingClient.quote",
            "type Result @52 in PricingClient.quote",
            "type Cents @52 in PricingClient.quote",
            "type crate::Error @52 in PricingClient.quote",
            "call round @54 in PricingClient.quote",
            "call util::audit @55 in PricingClient.quote",
            "call Ok @57 in PricingClient.quote",
            "call Cents @57 in PricingClient.quote",
            "call Err @58 in PricingClient.quote",
            "call crate::Error::refused @58 in PricingClient.quote",
            "call format! @58 in PricingClient.quote",
            "call describe @58 in PricingClient.quote",
            "type Priced @63 in -",
            "type PricingClient @63 in -",
            "type Cents @64 in -",
            "type D @77 in describe",
            "type String @77 in describe",
            "type D @79 in describe",
            "type std::fmt::Debug @79 in describe",
            "call name.to_uppercase @81 in describe",
            "call label @82 in describe",
            "call format! @82 in describe",
            "type Router @85 in router",
            "call Router::new @86 in router",
            "call .route @87 in router",
            "route /v1/claims/:id @87 in router",
            "call get @87 in router",
            "call .post @87 in router",
            "call .route @88 in router",
            "route /v1/health @88 in router",
            "call get @88 in router",
            "call reqwest::get @94 in health",
            "client_url https://rates.example.test/v1/rates @94 in health",
            "call cents! @95 in health",
        ]
    );
}

#[test]
fn signatures_are_the_declaration_without_its_body() {
    let cases = [
        ("PricingClient", "pub struct PricingClient<T: Clone>"),
        (
            "PricingClient.quote",
            "pub async fn quote(&self, tier: Tier) -> Result<Cents, crate::Error>",
        ),
        ("Priced.price", "fn price(&self) -> u32;"),
        (
            "describe",
            "fn describe<D>(tier: &D) -> String where D: std::fmt::Debug,",
        ),
        ("limits.MAX_UNITS", "pub const MAX_UNITS: u32 = 500;"),
        ("Tier.Custom", "Custom { floor: u32 }"),
    ];
    let x = rust(SAMPLE_RS);
    for (qname, wanted) in cases {
        assert_eq!(sym(&x, qname).signature.as_deref(), Some(wanted), "{qname}");
    }
}

#[test]
fn the_comment_block_above_a_declaration_is_its_doc() {
    let cases = [
        ("limits", Some("/// Limits that apply to every quote.")),
        // An attribute may stand between the comment and the declaration.
        ("PricingClient", Some("/// A client for price lookups.")),
        (
            "PricingClient.new",
            Some("/// A client with nothing cached."),
        ),
        // The crate's inner doc comment describes the file, not the first item.
        ("rates", None),
        ("Cents", None),
    ];
    let x = rust(SAMPLE_RS);
    for (qname, wanted) in cases {
        assert_eq!(doc(SAMPLE_RS, &x, qname), wanted, "{qname}");
    }
}

#[test]
fn a_comment_at_the_end_of_a_line_or_after_a_gap_is_not_a_doc() {
    let source = "fn a() {} // about a\nfn b() {}\n\n// stray\n\nfn c() {}\n// about d\n// more about d\nfn d() {}\n/* block */\n#[inline]\n#[cold]\nfn e() {}\n";
    let x = rust(source);
    assert_eq!(doc(source, &x, "a"), None);
    assert_eq!(doc(source, &x, "b"), None);
    assert_eq!(doc(source, &x, "c"), None);
    assert_eq!(doc(source, &x, "d"), Some("// about d\n// more about d"));
    assert_eq!(doc(source, &x, "e"), Some("/* block */"));
}

#[test]
fn comments_and_literals_hide_what_is_in_them() {
    let source = "\
/* a /* nested */ fn in_comment() {} */
fn one() { let _ = r#\"fn in_raw() {} \" \"#; }
fn two() { let _ = (b\"fn in_bytes() {}\", br##\"\"# fn in_raw_bytes() {}\"##, c\"fn in_c() {}\"); }
fn three<'a>(x: &'a str) -> char { let _ = ('{', '\\'', '\"', b'}'); 'x' }
// fn in_line() {}
fn four() { let _ = \"fn in_str() {} \\\" fn still() {}\"; }
";
    let x = rust(source);
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        [
            "function one 2-2",
            "function two 3-3",
            "function three 4-4",
            "function four 6-6"
        ]
    );
    // `str` and `char` are not references, and nothing in a literal is.
    assert!(refs(&x).is_empty());
}

#[test]
fn attributes_and_macros() {
    let source = "\
#[derive(Clone)]
#[cfg_attr(test, derive(Debug))]
pub struct S { #[serde(rename = \"fn x() {}\")] pub a: u32 }
macro_rules! make { ($n:ident) => { fn $n() {} }; }
make!(made);
fn user() { make!(inner); let v = vec![helper(1), 2]; println!(\"{}\", v.len()); }
fn helper(x: u32) -> u32 { x }
";
    let x = rust(source);
    assert_eq!(
        syms(&x),
        [
            // An attribute is not part of what it is on.
            "struct S 3-3",
            "field S.a 3-3 < S",
            "macro make 4-4",
            "function user 6-6",
            "function helper 7-7",
        ]
    );
    assert_eq!(
        refs(&x),
        [
            "call make! @5 in -",
            "call make! @6 in user",
            "call vec! @6 in user",
            "call helper @6 in user",
            "call println! @6 in user",
            "call .len @6 in user",
        ]
    );
    assert_eq!(
        sym(&x, "make").signature.as_deref(),
        Some("macro_rules! make { ($n:ident) => { fn $n() {} }; }")
    );
}

#[test]
fn impl_blocks_give_methods_to_their_type() {
    let source = "\
struct A;
mod m { pub struct B; impl B { fn inside(&self) {} } }
impl A { fn new() -> Self { A } const K: u32 = 1; type T = u32; }
impl<T> Tr for Vec<T> { fn on_vec(&self) {} }
impl Tr for &mut A { fn by_ref(&self) {} }
impl Tr for (A, A) { fn on_tuple(&self) {} }
";
    let x = rust(source);
    assert_eq!(
        syms(&x),
        [
            "struct A 1-1",
            "module m 2-2",
            "struct m.B 2-2 < m",
            "method m.B.inside 2-2 < m.B",
            "method A.new 3-3 < A",
            "const A.K 3-3 < A",
            "type A.T 3-3 < A",
            "method Vec.on_vec 4-4",
            "method A.by_ref 5-5 < A",
            "function on_tuple 6-6",
        ]
    );
}
