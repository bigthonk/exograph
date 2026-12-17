//! Extraction, language by language, against the fixtures in `fixtures/`: invented
//! source in each of the ten grammars, written to exercise what real code does (nested
//! classes, impl blocks, generics, decorators, overloads). The expected lists are whole,
//! so any change to what a rule extracts shows up here.

use super::walk::{self, Walker};
use super::{Extracted, ParseStatus, extract};

/// `kind qname first-last` and, when it has one, ` < parent's qname`.
fn syms(x: &Extracted) -> Vec<String> {
    x.syms
        .iter()
        .map(|s| {
            let parent = s
                .parent
                .map(|p| format!(" < {}", x.syms[p as usize].qname))
                .unwrap_or_default();
            format!(
                "{} {} {}-{}{parent}",
                s.kind, s.qname, s.start_line, s.end_line
            )
        })
        .collect()
}

/// `kind name @line in enclosing-qname`, `-` for none.
fn refs(x: &Extracted) -> Vec<String> {
    x.refs
        .iter()
        .map(|r| {
            let enclosing = r
                .enclosing
                .map(|p| x.syms[p as usize].qname.as_str())
                .unwrap_or("-");
            format!("{} {} @{} in {enclosing}", r.kind, r.name, r.line)
        })
        .collect()
}

/// `kind method name source @line by handler-qname`, `-` for none.
fn apis(x: &Extracted) -> Vec<String> {
    x.apis
        .iter()
        .map(|a| {
            let handler = a
                .sym
                .map(|p| x.syms[p as usize].qname.as_str())
                .unwrap_or("-");
            format!(
                "{} {} {} {} @{} by {handler}",
                a.kind,
                a.method.as_deref().unwrap_or("-"),
                a.name,
                a.source,
                a.line.unwrap_or(0)
            )
        })
        .collect()
}

fn sym<'a>(x: &'a Extracted, qname: &str) -> &'a super::Sym {
    x.syms
        .iter()
        .find(|s| s.qname == qname)
        .unwrap_or_else(|| panic!("no symbol {qname}"))
}

fn text(source: &str, span: (u32, u32)) -> &str {
    &source[span.0 as usize..span.1 as usize]
}

const FIXTURES: &[(&str, &str)] = &[
    ("sample.rs", include_str!("fixtures/sample.rs")),
    ("sample.py", include_str!("fixtures/sample.py")),
    ("sample.js", include_str!("fixtures/sample.js")),
    ("sample.ts", include_str!("fixtures/sample.ts")),
    ("sample.tsx", include_str!("fixtures/sample.tsx")),
    ("sample.go", include_str!("fixtures/sample.go")),
    ("Sample.java", include_str!("fixtures/Sample.java")),
    ("sample.c", include_str!("fixtures/sample.c")),
    ("sample.cpp", include_str!("fixtures/sample.cpp")),
    ("Sample.cs", include_str!("fixtures/Sample.cs")),
    (
        "sample_scoped.cs",
        include_str!("fixtures/sample_scoped.cs"),
    ),
    ("sample.rb", include_str!("fixtures/sample.rb")),
];

fn fixture(name: &str) -> &'static str {
    FIXTURES
        .iter()
        .find(|(n, _)| *n == name)
        .map(|(_, source)| *source)
        .unwrap()
}

/// Rust: modules, impl blocks, generics, a trait with a default method, enum variants, a macro, route attributes.
#[test]
fn rust() {
    let x = extract("src/sample.rs", fixture("sample.rs").as_bytes());
    assert_eq!(x.lang, Some("rust"));
    assert_eq!(x.parse, ParseStatus::Ok);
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
    assert_eq!(
        apis(&x),
        [
            "route GET /v1/quotes/{} annotation @51 by PricingClient.quote",
            "route GET /v1/claims/{} annotation @87 by show_claim",
            "route POST /v1/claims/{} annotation @87 by -",
            "route GET /v1/health annotation @88 by health",
        ]
    );
}

/// Python: decorators, a docstring, nested classes and functions, every import form.
#[test]
fn python() {
    let x = extract("src/sample.py", fixture("sample.py").as_bytes());
    assert_eq!(x.lang, Some("python"));
    assert_eq!(x.parse, ParseStatus::Ok);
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
    assert_eq!(
        apis(&x),
        [
            "route GET /v1/quotes/{} annotation @15 by quote",
            "route POST /v1/quotes/{} annotation @15 by quote",
            "route GET /v1/health annotation @25 by health",
        ]
    );
}

/// JavaScript: a class with fields, arrow functions, CommonJS, Express routes and JSX.
#[test]
fn javascript() {
    let x = extract("src/sample.js", fixture("sample.js").as_bytes());
    assert_eq!(x.lang, Some("javascript"));
    assert_eq!(x.parse, ParseStatus::Ok);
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
    assert_eq!(
        apis(&x),
        [
            "route GET /v1/quotes/{} annotation @42 by showQuote",
            "route POST /v1/quotes annotation @43 by createQuote",
        ]
    );
}

/// TypeScript: an interface, a type alias, an enum, overloads, an abstract class, a namespace.
#[test]
fn typescript() {
    let x = extract("src/sample.ts", fixture("sample.ts").as_bytes());
    assert_eq!(x.lang, Some("typescript"));
    assert_eq!(x.parse, ParseStatus::Ok);
    assert_eq!(
        syms(&x),
        [
            "interface Price 9-13",
            "field Price.sku 10-10 < Price",
            "field Price.cents 11-11 < Price",
            "method Price.total 12-12 < Price",
            "type PriceMap 15-15",
            "enum Tier 17-20",
            "const Tier.Free 18-18 < Tier",
            "const Tier.Paid 19-19 < Tier",
            "function lookup 22-22",
            "function lookup 23-23",
            "function lookup 25-27",
            "class PriceView 29-47",
            "field PriceView.sku 30-30 < PriceView",
            "field PriceView.shown 31-31 < PriceView",
            "method PriceView.onClick 32-34 < PriceView",
            "method PriceView.constructor 36-38 < PriceView",
            "method PriceView.render 40-42 < PriceView",
            "method PriceView.value 44-46 < PriceView",
            "class Shape 49-51",
            "method Shape.area 50-50 < Shape",
            "module Geometry 53-57",
            "function Geometry.distance 54-56 < Geometry",
            "function double 59-59",
            "function named 60-62",
            "var counter 63-63",
            "var other 64-64",
        ]
    );
    assert_eq!(
        refs(&x),
        [
            "import ./pricing#default as fmt @1 in -",
            "import ./pricing#quote @1 in -",
            "import ./pricing#Money as Cents @1 in -",
            "import ../lib/rates#* as rates @2 in -",
            "import @acme/pricing-client#Quote @3 in -",
            "import ./polyfill @4 in -",
            "import ./convert#convert @5 in -",
            "import ./types#* @6 in -",
            "type Base @9 in Price",
            "type Map @15 in -",
            "type Price @15 in -",
            "type Price @22 in lookup",
            "type Price @23 in lookup",
            "type Price @25 in lookup",
            "call rates.find @26 in lookup",
            "call String @26 in lookup",
            "type View @29 in PriceView",
            "type Props @29 in PriceView",
            "type Renderable @29 in PriceView",
            "type rates.Sink @29 in PriceView",
            "type Event @32 in PriceView.onClick",
            "type Promise @32 in PriceView.onClick",
            "call fetch @33 in PriceView.onClick",
            "client_url /v1/quotes/{} @33 in PriceView.onClick",
            "type ApiClient @36 in PriceView.constructor",
            "call fmt @41 in PriceView.render",
            "call quote @41 in PriceView.render",
            "type Cents @44 in PriceView.value",
            "call this.api.get @45 in PriceView.value",
            "type Cents @45 in PriceView.value",
            "client_url /v1/value @45 in PriceView.value",
            "type Shape @54 in Geometry.distance",
            "type Shape @54 in Geometry.distance",
        ]
    );
    assert!(apis(&x).is_empty());
}

/// TSX: components used as tags are calls.
#[test]
fn tsx() {
    let x = extract("src/sample.tsx", fixture("sample.tsx").as_bytes());
    assert_eq!(x.lang, Some("tsx"));
    assert_eq!(x.parse, ParseStatus::Ok);
    assert_eq!(
        syms(&x),
        [
            "interface Props 4-6",
            "field Props.sku 5-5 < Props",
            "function QuoteCard 8-16",
            "function Empty 18-18",
        ]
    );
    assert_eq!(
        refs(&x),
        [
            "import react#default as React @1 in -",
            "import ./sample#PriceView @2 in -",
            "type Props @8 in QuoteCard",
            "type JSX.Element @8 in QuoteCard",
            "call useLabel @9 in QuoteCard",
            "call Card @11 in QuoteCard",
            "call PriceView @12 in QuoteCard",
            "call Card.Body @18 in Empty",
        ]
    );
    assert!(apis(&x).is_empty());
}

/// Go: methods by receiver, generics, struct and interface members, grouped declarations.
#[test]
fn go() {
    let x = extract("src/sample.go", fixture("sample.go").as_bytes());
    assert_eq!(x.lang, Some("go"));
    assert_eq!(x.parse, ParseStatus::Ok);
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
        apis(&x),
        [
            "route - /v1/quotes annotation @62 by handleQuotes",
            "route GET /v1/quotes/{} annotation @63 by handleQuotes",
            "route POST /v1/claims/{} annotation @64 by -",
        ]
    );
}

/// Java: nested types, overloads, an enum with constructors, a record, Spring mappings.
#[test]
fn java() {
    let x = extract("src/Sample.java", fixture("Sample.java").as_bytes());
    assert_eq!(x.lang, Some("java"));
    assert_eq!(x.parse, ParseStatus::Ok);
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
    assert_eq!(
        apis(&x),
        [
            "route GET /v1/quotes/{} annotation @22 by QuoteController.get",
            "route POST /v1/quotes/create annotation @27 by QuoteController.create",
            "route GET /v1/quotes/all annotation @37 by QuoteController.all",
        ]
    );
}

/// C: prototypes and definitions, typedefs, struct, union, enum, macros, includes.
#[test]
fn c() {
    let x = extract("src/sample.c", fixture("sample.c").as_bytes());
    assert_eq!(x.lang, Some("c"));
    assert_eq!(x.parse, ParseStatus::Ok);
    assert_eq!(
        syms(&x),
        [
            "macro MAX_UNITS 4-4",
            "macro SQUARE 5-5",
            "type point_t 7-10",
            "struct point 7-10",
            "field point.x 8-8 < point",
            "field point.y 9-9 < point",
            "type cents_t 12-12",
            "type visitor 13-13",
            "struct node 15-18",
            "field node.next 16-16 < node",
            "field node.at 17-17 < node",
            "struct value 20-23",
            "field value.whole 21-21 < value",
            "field value.part 22-22 < value",
            "enum tier 25-25",
            "const tier.TIER_FREE 25-25 < tier",
            "const tier.TIER_PAID 25-25 < tier",
            "var requests 27-27",
            "var shared_total 28-28",
            "function fast_total 30-30",
            "function last_total 31-31",
            "function fast_total 34-41",
            "function last_total 43-45",
            "function main 47-49",
        ]
    );
    assert_eq!(
        refs(&x),
        [
            "import <stdio.h> @1 in -",
            "import fast.h @2 in -",
            "type node @16 in node",
            "type point_t @17 in node",
            "type node @35 in fast_total",
            "type point_t @36 in fast_total",
            "call make_point @36 in fast_total",
            "call SQUARE @37 in fast_total",
            "call hooks->audit @38 in fast_total",
            "call printf @39 in fast_total",
            "call fast_total @48 in main",
        ]
    );
    assert!(apis(&x).is_empty());
}

/// C++: namespaces, a class with inline and out-of-class methods, templates.
#[test]
fn cpp() {
    let x = extract("src/sample.cpp", fixture("sample.cpp").as_bytes());
    assert_eq!(x.lang, Some("cpp"));
    assert_eq!(x.parse, ParseStatus::Ok);
    assert_eq!(
        syms(&x),
        [
            "module acme 4-52",
            "module acme.pricing 5-51 < acme",
            "class acme.pricing.Client 8-25 < acme.pricing",
            "method acme.pricing.Client.Client 10-10 < acme.pricing.Client",
            "method acme.pricing.Client.~Client 11-11 < acme.pricing.Client",
            "method acme.pricing.Client.price 13-13 < acme.pricing.Client",
            "method acme.pricing.Client.total 14-14 < acme.pricing.Client",
            "field acme.pricing.Client.created 15-15 < acme.pricing.Client",
            "method acme.pricing.Client.convert 17-20 < acme.pricing.Client",
            "field acme.pricing.Client.base_ 23-23 < acme.pricing.Client",
            "field acme.pricing.Client.history_ 24-24 < acme.pricing.Client",
            "method acme.pricing.Client.discounted 27-29 < acme.pricing.Client",
            "method acme.pricing.Client.Client 31-31 < acme.pricing.Client",
            "class acme.pricing.Box 33-36 < acme.pricing",
            "field acme.pricing.Box.value 35-35 < acme.pricing.Box",
            "function acme.pricing.max_of 38-41 < acme.pricing",
            "type acme.pricing.Quotes 43-43 < acme.pricing",
            "type acme.pricing.cents_t 44-44 < acme.pricing",
            "enum acme.pricing.Tier 45-45 < acme.pricing",
            "const acme.pricing.Tier.Free 45-45 < acme.pricing.Tier",
            "const acme.pricing.Tier.Paid 45-45 < acme.pricing.Tier",
            "struct acme.pricing.Point 47-49 < acme.pricing",
            "field acme.pricing.Point.x 48-48 < acme.pricing.Point",
            "module acme.billing 54-61",
            "function acme.billing.charge 55-60 < acme.billing",
            "function main 63-66",
        ]
    );
    assert_eq!(
        refs(&x),
        [
            "import fast.h @1 in -",
            "import <vector> @2 in -",
            "type Base @8 in acme.pricing.Client",
            "type Cache @8 in acme.pricing.Client",
            "call round @13 in acme.pricing.Client.price",
            "type T @18 in acme.pricing.Client.convert",
            "type T @18 in acme.pricing.Client.convert",
            "type vector @24 in acme.pricing.Client",
            "call this->price @28 in acme.pricing.Client.discounted",
            "call helper::scale @28 in acme.pricing.Client.discounted",
            "type T @35 in acme.pricing.Box",
            "type T @39 in acme.pricing.max_of",
            "type T @39 in acme.pricing.max_of",
            "type T @39 in acme.pricing.max_of",
            "type vector @43 in acme.pricing",
            "type Client @43 in acme.pricing",
            "call acme::pricing::Client @56 in acme.billing.charge",
            "type Client @56 in acme.billing.charge",
            "call client->price @57 in acme.billing.charge",
            "call std::make_unique @58 in acme.billing.charge",
            "type Point @58 in acme.billing.charge",
            "type Box @59 in acme.billing.charge",
            "type Client @64 in main",
            "call client.price @65 in main",
        ]
    );
    assert!(apis(&x).is_empty());
}

/// C#: a block namespace, properties, generics, a local function, a record, a delegate.
#[test]
fn csharp() {
    let x = extract("src/Sample.cs", fixture("Sample.cs").as_bytes());
    assert_eq!(x.lang, Some("c_sharp"));
    assert_eq!(x.parse, ParseStatus::Ok);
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
    assert!(apis(&x).is_empty());
}

/// C#: a file-scoped namespace covers the rest of the file.
#[test]
fn csharp_file_scoped_namespace() {
    let x = extract(
        "src/sample_scoped.cs",
        fixture("sample_scoped.cs").as_bytes(),
    );
    assert_eq!(x.lang, Some("c_sharp"));
    assert_eq!(x.parse, ParseStatus::Ok);
    assert_eq!(
        syms(&x),
        [
            "module Acme.Web 3-11",
            "class Acme.Web.Program 5-11 < Acme.Web",
            "method Acme.Web.Program.Main 7-10 < Acme.Web.Program",
        ]
    );
    assert_eq!(
        refs(&x),
        [
            "import Acme.Pricing @1 in -",
            "call QuoteController @9 in Acme.Web.Program.Main",
        ]
    );
    assert!(apis(&x).is_empty());
}

/// Ruby: modules, a class with a superclass, singleton methods, attr fields, requires, a route.
#[test]
fn ruby() {
    let x = extract("src/sample.rb", fixture("sample.rb").as_bytes());
    assert_eq!(x.lang, Some("ruby"));
    assert_eq!(x.parse, ParseStatus::Ok);
    assert_eq!(
        syms(&x),
        [
            "module Acme 5-45",
            "const Acme.DEFAULT_CURRENCY 6-6 < Acme",
            "class Acme.Client 9-38 < Acme",
            "field Acme.Client.base 11-11 < Acme.Client",
            "field Acme.Client.currency 11-11 < Acme.Client",
            "field Acme.Client.id 12-12 < Acme.Client",
            "method Acme.Client.initialize 14-16 < Acme.Client",
            "method Acme.Client.price 19-27 < Acme.Client",
            "method Acme.Client.build 29-29 < Acme.Client",
            "method Acme.Client.default 32-32 < Acme.Client",
            "method Acme.Client.audit 37-37 < Acme.Client",
            "module Acme.Rates 40-44 < Acme",
            "method Acme.Rates.convert 41-43 < Acme.Rates",
            "class Acme.Billing.Invoice 47-49",
            "method Acme.Billing.Invoice.total 48-48 < Acme.Billing.Invoice",
            "function run 51-53",
        ]
    );
    assert_eq!(
        refs(&x),
        [
            "import json @1 in -",
            "import ./lib/rates @2 in -",
            "type Base::Resource @9 in Acme.Client",
            "type Comparable @10 in Acme.Client",
            "call audit @20 in Acme.Client.price",
            "call self.round @21 in Acme.Client.price",
            "call Rates.convert @22 in Acme.Client.price",
            "call Acme::Money.new @23 in Acme.Client.price",
            "call .cents @23 in Acme.Client.price",
            "call puts @24 in Acme.Client.price",
            "call HTTP.get @25 in Acme.Client.price",
            "client_url https://rates.example.test/v1/rates @25 in Acme.Client.price",
            "call response.body @26 in Acme.Client.price",
            "call new @29 in Acme.Client.build",
            "call Acme::Client.new @52 in run",
            "call .price @52 in run",
            "route /v1/quotes/:id @55 in -",
        ]
    );
    assert_eq!(apis(&x), ["route GET /v1/quotes/{} annotation @55 by -",]);
}

// ---------------------------------------------------------------------------
// Signatures and doc comments
// ---------------------------------------------------------------------------

#[test]
fn signatures_are_the_declaration_without_its_body() {
    let cases: &[(&str, &str, &str)] = &[
        (
            "sample.rs",
            "PricingClient",
            "pub struct PricingClient<T: Clone>",
        ),
        (
            "sample.rs",
            "PricingClient.quote",
            "pub async fn quote(&self, tier: Tier) -> Result<Cents, crate::Error>",
        ),
        ("sample.rs", "Priced.price", "fn price(&self) -> u32;"),
        (
            "sample.rs",
            "describe",
            "fn describe<D>(tier: &D) -> String where D: std::fmt::Debug,",
        ),
        (
            "sample.rs",
            "limits.MAX_UNITS",
            "pub const MAX_UNITS: u32 = 500;",
        ),
        ("sample.rs", "Tier.Custom", "Custom { floor: u32 }"),
        (
            "sample.py",
            "quote",
            "def quote(quote_id: int, currency: Optional[str] = None) -> Dict[str, Money]",
        ),
        ("sample.py", "health", "async def health()"),
        (
            "sample.py",
            "Catalog",
            "class Catalog(Base, metaclass=Registry)",
        ),
        ("sample.js", "QuoteView", "class QuoteView extends BaseView"),
        (
            "sample.js",
            "createQuote",
            "const createQuote = async (req, res) =>",
        ),
        ("sample.js", "QuoteView.label", "get label()"),
        (
            "sample.ts",
            "Price",
            "export interface Price<T> extends Base",
        ),
        (
            "sample.ts",
            "PriceView",
            "export default class PriceView extends View<Props> implements Renderable, rates.Sink",
        ),
        ("sample.ts", "PriceView.render", "render(): string"),
        (
            "sample.ts",
            "PriceMap",
            "export type PriceMap = Map<string, Price<number>>;",
        ),
        ("sample.go", "Client", "type Client struct"),
        ("sample.go", "Pricer", "type Pricer interface"),
        (
            "sample.go",
            "Client.Price",
            "func (c *Client) Price(sku string) (int, error)",
        ),
        (
            "sample.go",
            "Total",
            "func Total[T any](cents int, units ...T) int",
        ),
        (
            "Sample.java",
            "QuoteController.get",
            "@GetMapping(\"/{id}\") public Quote get(@PathVariable String id)",
        ),
        ("Sample.java", "QuoteController.Tier", "enum Tier"),
        (
            "Sample.java",
            "QuoteController.Point",
            "record Point(int x, int y)",
        ),
        ("sample.c", "SQUARE", "#define SQUARE(x)"),
        ("sample.c", "node", "struct node"),
        (
            "sample.cpp",
            "acme.pricing.Client",
            "class Client : public Base, private Cache<int>",
        ),
        (
            "sample.cpp",
            "acme.pricing.Client.discounted",
            "int Client::discounted(int percent) const",
        ),
        (
            "sample.cpp",
            "acme.pricing.max_of",
            "template <typename T> T max_of(T a, T b)",
        ),
        (
            "Sample.cs",
            "Acme.Pricing.QuoteController.Count",
            "public int Count",
        ),
        (
            "Sample.cs",
            "Acme.Pricing.IHandler.Handle",
            "void Handle(int id);",
        ),
        ("sample.rb", "Acme.Client", "class Client < Base::Resource"),
        (
            "sample.rb",
            "Acme.Client.price",
            "def price(sku, opts = {})",
        ),
        ("sample.rb", "Acme.Client.audit", "def audit(sku)"),
    ];
    for (file, qname, wanted) in cases {
        let x = extract(file, fixture(file).as_bytes());
        // An overloaded name has several rows; the first is meant.
        assert_eq!(
            sym(&x, qname).signature.as_deref(),
            Some(*wanted),
            "{file} {qname}"
        );
    }
}

#[test]
fn the_comment_block_above_a_declaration_is_its_doc() {
    let cases: &[(&str, &str, Option<&str>)] = &[
        (
            "sample.rs",
            "limits",
            Some("/// Limits that apply to every quote."),
        ),
        // An attribute may stand between the comment and the declaration.
        (
            "sample.rs",
            "PricingClient",
            Some("/// A client for price lookups."),
        ),
        (
            "sample.rs",
            "PricingClient.new",
            Some("/// A client with nothing cached."),
        ),
        // The crate's inner doc comment describes the file, not the first item.
        ("sample.rs", "rates", None),
        ("sample.rs", "Cents", None),
        // A docstring wins over the comment above the decorators.
        ("sample.py", "quote", Some("\"\"\"Return one quote.\"\"\"")),
        (
            "sample.py",
            "Catalog",
            Some("\"\"\"Every price we know.\"\"\""),
        ),
        ("sample.py", "health", None),
        (
            "sample.js",
            "QuoteView",
            Some("/**\n * Renders one quote.\n */"),
        ),
        ("sample.js", "showQuote", Some("// Shows one quote.")),
        ("sample.js", "createQuote", None),
        (
            "sample.ts",
            "Price",
            Some("/** A price in one currency. */"),
        ),
        (
            "sample.go",
            "pricing",
            Some("// Package pricing answers price lookups."),
        ),
        ("sample.go", "Client", Some("// Client looks prices up.")),
        (
            "sample.go",
            "Client.Price",
            Some("// Price is the price of one unit."),
        ),
        ("sample.go", "ID", None),
        (
            "Sample.java",
            "QuoteController",
            Some("/**\n * Serves quotes.\n */"),
        ),
        (
            "Sample.java",
            "QuoteController.get",
            Some("/** One quote. */"),
        ),
        ("sample.c", "fast_total", None),
        (
            "sample.cpp",
            "acme.pricing.Client",
            Some("/// Looks prices up."),
        ),
        (
            "Sample.cs",
            "Acme.Pricing.QuoteController",
            Some("/// <summary>Serves quotes.</summary>"),
        ),
        ("sample.rb", "Acme", Some("# Prices for Ruby callers.")),
        (
            "sample.rb",
            "Acme.Client.price",
            Some("# The price of one unit."),
        ),
    ];
    for (file, qname, wanted) in cases {
        let source = fixture(file);
        let x = extract(file, source.as_bytes());
        let doc = sym(&x, qname).doc.map(|span| text(source, span));
        assert_eq!(doc, *wanted, "{file} {qname}");
    }
    // The prototype has no comment; the definition below it has.
    let source = fixture("sample.c");
    let x = extract("sample.c", source.as_bytes());
    let docs: Vec<Option<&str>> = x
        .syms
        .iter()
        .filter(|s| s.name == "fast_total")
        .map(|s| s.doc.map(|span| text(source, span)))
        .collect();
    assert_eq!(docs, [None, Some("/* The price of a number of units. */")]);
}

#[test]
fn a_comment_at_the_end_of_a_line_or_after_a_gap_is_not_a_doc() {
    let source =
        "int a; // about a\nint b;\n\n// stray\n\nint c;\n// about d\n// more about d\nint d;\n";
    let x = extract("x.c", source.as_bytes());
    let docs: Vec<(&str, Option<&str>)> = x
        .syms
        .iter()
        .map(|s| (s.name.as_str(), s.doc.map(|span| text(source, span))))
        .collect();
    assert_eq!(
        docs,
        [
            ("a", None),
            ("b", None),
            ("c", None),
            ("d", Some("// about d\n// more about d")),
        ]
    );
}

// ---------------------------------------------------------------------------
// What every extraction must satisfy
// ---------------------------------------------------------------------------

/// Spans lie inside the file and agree with their lines, parents and enclosing symbols
/// exist, and rows are in file order.
fn check_invariants(name: &str, source: &[u8], x: &Extracted) {
    let mut starts: Vec<u32> = vec![0];
    starts.extend(
        source
            .iter()
            .enumerate()
            .filter(|(_, b)| **b == b'\n')
            .map(|(i, _)| i as u32 + 1),
    );
    let line_of = |byte: u32| starts.partition_point(|start| *start <= byte) as u32;
    let len = source.len() as u32;
    for (id, s) in x.syms.iter().enumerate() {
        let what = format!("{name}: symbol {} ({})", s.qname, s.kind);
        assert!(
            s.start_byte < s.end_byte && s.end_byte <= len,
            "{what}: bytes"
        );
        assert!(
            s.start_line >= 1 && s.start_line <= s.end_line,
            "{what}: lines"
        );
        assert_eq!(line_of(s.start_byte), s.start_line, "{what}: start line");
        assert!(line_of(s.end_byte - 1) == s.end_line, "{what}: end line");
        assert!(
            !s.name.is_empty() && s.qname.ends_with(&s.name),
            "{what}: names"
        );
        assert!(
            matches!(
                s.kind.as_str(),
                "function"
                    | "method"
                    | "class"
                    | "struct"
                    | "enum"
                    | "interface"
                    | "trait"
                    | "module"
                    | "type"
                    | "const"
                    | "var"
                    | "field"
                    | "macro"
            ),
            "{what}: kind"
        );
        if let Some(parent) = s.parent {
            assert!(
                (parent as usize) < x.syms.len() && parent as usize != id,
                "{what}: parent"
            );
            let parent = &x.syms[parent as usize];
            assert_eq!(
                s.qname,
                format!("{}.{}", parent.qname, s.name),
                "{what}: qname"
            );
        }
        if let Some((start, end)) = s.doc {
            assert!(start < end && end <= len, "{what}: doc span");
        }
        if let Some(signature) = &s.signature {
            assert!(
                !signature.is_empty() && !signature.contains('\n'),
                "{what}: signature"
            );
            assert!(
                signature.len() <= walk::MAX_SIGNATURE_BYTES + 4,
                "{what}: signature length"
            );
        }
        if id > 0 {
            assert!(
                x.syms[id - 1].start_byte <= s.start_byte,
                "{what}: file order"
            );
        }
    }
    for (id, r) in x.refs.iter().enumerate() {
        let what = format!("{name}: reference {} ({})", r.name, r.kind);
        assert!(
            r.start_byte < r.end_byte && r.end_byte <= len,
            "{what}: bytes"
        );
        assert_eq!(line_of(r.start_byte), r.line, "{what}: line");
        assert!(
            !r.name.is_empty() && r.name.len() <= walk::MAX_NAME_BYTES,
            "{what}: name"
        );
        assert!(
            matches!(
                r.kind.as_str(),
                "call" | "import" | "type" | "route" | "client_url"
            ),
            "{what}: kind"
        );
        if let Some(enclosing) = r.enclosing {
            let s = &x.syms[enclosing as usize];
            assert!(
                s.start_byte <= r.start_byte && r.end_byte <= s.end_byte,
                "{what}: enclosing"
            );
        }
        if id > 0 {
            assert!(
                x.refs[id - 1].start_byte <= r.start_byte,
                "{what}: file order"
            );
        }
    }
    for a in &x.apis {
        assert!(
            a.sym.is_none_or(|s| (s as usize) < x.syms.len()),
            "{name}: api handler"
        );
        assert!(
            matches!(a.kind.as_str(), "route" | "rpc" | "topic"),
            "{name}: api kind"
        );
        assert!(
            matches!(a.role.as_str(), "provides" | "consumes"),
            "{name}: api role"
        );
    }
}

#[test]
fn every_fixture_satisfies_the_invariants_and_extracts_the_same_twice() {
    for (name, source) in FIXTURES {
        let first = extract(name, source.as_bytes());
        check_invariants(name, source.as_bytes(), &first);
        assert_eq!(first, extract(name, source.as_bytes()), "{name}");
        assert!(!first.syms.is_empty(), "{name}");
    }
}

#[test]
fn this_crate_s_own_source_satisfies_the_invariants() {
    let sources: &[(&str, &str)] = &[
        ("src/syntax/walk.rs", include_str!("walk.rs")),
        ("src/syntax/link.rs", include_str!("link.rs")),
        ("src/syntax/manifest.rs", include_str!("manifest.rs")),
        ("src/syntax/lang_rust.rs", include_str!("lang_rust.rs")),
        ("src/store/indexer.rs", include_str!("../store/indexer.rs")),
        ("src/util.rs", include_str!("../util.rs")),
    ];
    for (name, source) in sources {
        let x = extract(name, source.as_bytes());
        assert_eq!(x.parse, ParseStatus::Ok, "{name}");
        check_invariants(name, source.as_bytes(), &x);
        assert_eq!(x, extract(name, source.as_bytes()), "{name}");
        assert!(x.syms.len() > 5 && x.refs.len() > 50, "{name}");
    }
}

// ---------------------------------------------------------------------------
// Odd input
// ---------------------------------------------------------------------------

#[test]
fn syntax_errors_give_a_partial_parse_that_keeps_what_was_read() {
    let cases: &[(&str, &str, &str)] = &[
        ("a.rs", "fn ok() {}\nfn broken( {\n", "ok"),
        (
            "a.py",
            "def ok():\n    pass\n\ndef broken(:\n    pass\n",
            "ok",
        ),
        ("a.js", "function ok() {}\nfunction broken( {\n", "ok"),
        ("a.ts", "function ok(): void {}\ninterface { x: ;\n", "ok"),
        (
            "a.tsx",
            "function ok() { return <a />; }\nfunction broken( {\n",
            "ok",
        ),
        (
            "a.go",
            "package p\n\nfunc ok() {}\n\nfunc broken( {\n",
            "ok",
        ),
        (
            "A.java",
            "class A { void ok() {} void broken( { }\n",
            "A.ok",
        ),
        ("a.c", "int ok(void) { return 0; }\nint broken( {\n", "ok"),
        (
            "a.cpp",
            "class A { int ok() { return 0; } };\nint broken( {\n",
            "A.ok",
        ),
        ("A.cs", "class A { void Ok() {} void Broken( { }\n", "A.Ok"),
        (
            "a.rb",
            "def ok\nend\n\ndef broken(\n  1 +\nend end end\n",
            "ok",
        ),
    ];
    for (path, source, kept) in cases {
        let x = extract(path, source.as_bytes());
        assert_eq!(x.parse, ParseStatus::Partial, "{path}");
        assert!(
            x.syms.iter().any(|s| s.qname == *kept),
            "{path}: {:?}",
            syms(&x)
        );
        check_invariants(path, source.as_bytes(), &x);
    }
}

#[test]
fn empty_and_blank_files_parse_to_nothing() {
    for path in [
        "a.rs", "a.py", "a.js", "a.ts", "a.tsx", "a.go", "A.java", "a.c", "a.cpp", "A.cs", "a.rb",
    ] {
        for source in ["", "\n", "   \n\t\n", "\u{feff}"] {
            let x = extract(path, source.as_bytes());
            assert!(x.lang.is_some(), "{path}");
            assert!(x.syms.is_empty() && x.refs.is_empty(), "{path} {source:?}");
            assert_ne!(x.parse, ParseStatus::Failed, "{path} {source:?}");
            assert_ne!(x.parse, ParseStatus::None, "{path} {source:?}");
        }
    }
    let x = extract("notes.txt", b"");
    assert_eq!((x.lang, x.parse), (None, ParseStatus::None));
}

#[test]
fn content_that_is_not_utf8_or_too_large_fails_without_rows() {
    let x = extract("a.rs", b"fn a() {}\n\xff\xfe\n");
    assert_eq!((x.lang, x.parse), (Some("rust"), ParseStatus::Failed));
    assert!(x.syms.is_empty());
    // Without a parser there is nothing to fail.
    let x = extract("Cargo.toml", b"[package]\nname = \"\xff\"\n");
    assert_eq!((x.lang, x.parse), (None, ParseStatus::None));
    assert!(x.deps.is_empty());

    let mut big = Vec::with_capacity(walk::MAX_PARSE_BYTES + 64);
    while big.len() <= walk::MAX_PARSE_BYTES {
        big.extend_from_slice(b"fn f() {}\n");
    }
    let x = extract("big.rs", &big);
    assert_eq!(x.parse, ParseStatus::Failed);
    assert!(x.syms.is_empty());
    let x = extract("big/package.json", &big);
    assert_eq!(x.parse, ParseStatus::None);
}

#[test]
fn nul_bytes_control_characters_and_crlf_are_read_through() {
    let x = extract(
        "a.py",
        b"def a():\n    return '\x00\x01'\n\ndef b():\n    pass\n",
    );
    assert_eq!(syms(&x), ["function a 1-2", "function b 4-5"]);

    let source = "// Doc.\r\nfn a() {\r\n    b();\r\n}\r\n\r\nfn b() {}\r\n";
    let x = extract("a.rs", source.as_bytes());
    assert_eq!(x.parse, ParseStatus::Ok);
    assert_eq!(syms(&x), ["function a 2-4", "function b 6-6"]);
    assert_eq!(refs(&x), ["call b @3 in a"]);
    assert_eq!(
        sym(&x, "a").doc.map(|span| text(source, span)),
        Some("// Doc.")
    );
    check_invariants("a.rs", source.as_bytes(), &x);

    // A byte-order mark does not shift lines or hide the first declaration.
    let source = "\u{feff}package main\n\nfunc main() {}\n";
    let x = extract("main.go", source.as_bytes());
    assert_eq!(syms(&x), ["module main 1-1", "function main 3-3"]);
}

/// Deep nesting must not overflow the stack: the parser and the walk are both loops.
/// Run on a thread with a small stack so that recursion would be caught.
#[test]
fn deep_nesting_does_not_overflow_the_stack() {
    // As deep as content is parsed at all ([`walk::MAX_NESTING`]).
    let depth = walk::MAX_NESTING as usize - 10;
    let cases: Vec<(&str, String)> = vec![
        (
            "a.rs",
            format!(
                "fn f() {{ let x = {}1{}; }}\n",
                "(".repeat(depth),
                ")".repeat(depth)
            ),
        ),
        (
            "b.rs",
            format!(
                "fn f() {{ {}g(){} }}\n",
                "g(".repeat(depth),
                ")".repeat(depth)
            ),
        ),
        (
            "c.rs",
            format!(
                "{} fn inner() {{}} {}\n",
                "mod m {".repeat(2_000),
                "}".repeat(2_000)
            ),
        ),
        (
            "a.py",
            format!("x = {}1{}\n", "[".repeat(depth), "]".repeat(depth)),
        ),
        (
            "a.js",
            format!("x = {}1{};\n", "[".repeat(depth), "]".repeat(depth)),
        ),
        ("b.js", "f(".repeat(depth)),
        (
            "a.ts",
            format!(
                "type T = {}number{};\n",
                "Array<".repeat(depth),
                ">".repeat(depth)
            ),
        ),
        (
            "a.go",
            format!(
                "package p\nvar x = {}1{}\n",
                "(".repeat(depth),
                ")".repeat(depth)
            ),
        ),
        (
            "A.java",
            format!(
                "class A {{ int x = {}1{}; }}\n",
                "(".repeat(depth),
                ")".repeat(depth)
            ),
        ),
        (
            "a.c",
            format!("int x = {}1{};\n", "(".repeat(depth), ")".repeat(depth)),
        ),
        (
            "a.cpp",
            format!(
                "{} int x; {}\n",
                "namespace n {".repeat(2_000),
                "}".repeat(2_000)
            ),
        ),
        (
            "A.cs",
            format!(
                "class A {{ int x = {}1{}; }}\n",
                "(".repeat(depth),
                ")".repeat(depth)
            ),
        ),
        (
            "a.rb",
            format!("x = {}1{}\n", "[".repeat(depth), "]".repeat(depth)),
        ),
    ];
    let worker = std::thread::Builder::new()
        .stack_size(256 * 1024)
        .spawn(move || {
            for (path, source) in &cases {
                let x = extract(path, source.as_bytes());
                assert!(x.lang.is_some(), "{path}");
                check_invariants(path, source.as_bytes(), &x);
            }
            // 300 nested modules are 300 symbols, each the parent of the next.
            let nested = |n: usize| {
                format!(
                    "{} fn inner() {{}} {}\n",
                    "mod m {".repeat(n),
                    "}".repeat(n)
                )
            };
            let x = extract("c.rs", nested(300).as_bytes());
            assert_eq!(x.syms.len(), 301);
            assert_eq!(x.syms[300].parent, Some(299));
            assert_eq!(x.syms[300].qname.len(), 300 * 2 + "inner".len());
            // A qualified name that would grow past the cap is not a row, so nesting
            // cannot make the rows of one file grow quadratically.
            let x = extract("c.rs", nested(2_000).as_bytes());
            assert!(x.syms.len() < 2_001);
            assert!(
                x.syms
                    .iter()
                    .all(|s| s.qname.len() <= walk::MAX_QNAME_BYTES)
            );
        })
        .unwrap();
    worker.join().unwrap();
}

/// The tick budget bounds the parser's work, not its memory, and memory grows with
/// nesting (3.5 GB for 690,000 nested template brackets). Content that nests deeper
/// than any real source is not handed to the parser.
#[test]
fn content_that_nests_too_deep_is_not_parsed() {
    let deep = walk::MAX_NESTING as usize + 1;
    let template = format!("A{}{} x;\n", "<A".repeat(deep), ">".repeat(deep));
    let brackets = format!("x = {}1{};\n", "[".repeat(deep), "]".repeat(deep));
    let calls = "f(".repeat(deep);
    for (path, source) in [
        ("a/tmpl.cpp", &template),
        ("a.js", &brackets),
        ("b.js", &calls),
    ] {
        assert!(walk::nests_too_deep(source.as_bytes()), "{path}");
        let lang = super::detect_lang(path, source.as_bytes()).unwrap();
        assert!(walk::parse(lang, source.as_bytes()).is_none(), "{path}");
        let x = extract(path, source.as_bytes());
        assert_eq!(x.parse, ParseStatus::Failed, "{path}");
        assert!(x.syms.is_empty() && x.refs.is_empty(), "{path}");
    }
    // The size the review measured, 2 MB of nested template brackets, is refused by
    // reading it once: no parse, no gigabytes.
    let huge = format!("A{}{} x;\n", "<A".repeat(690_000), ">".repeat(690_000));
    // The depth check refuses it, so the parser never sees it: counted by that check,
    // not timed. The time is only a backstop; generous, so that a loaded machine cannot
    // fail it (audit P1, T-2).
    assert!(walk::nests_too_deep(huge.as_bytes()));
    let started = std::time::Instant::now();
    assert_eq!(
        extract("a/tmpl.cpp", huge.as_bytes()).parse,
        ParseStatus::Failed
    );
    assert!(started.elapsed() < std::time::Duration::from_secs(60));

    // Ordinary code is far from the limit: a long file of comparisons, generics and
    // calls, none of which nests.
    let mut ordinary = String::new();
    for i in 0..20_000 {
        ordinary.push_str(&format!(
            "fn f{i}(a: u32, b: Vec<Option<u32>>) -> bool {{ a < {i} && g(h(a), [b.len()]) }}\n"
        ));
    }
    assert!(!walk::nests_too_deep(ordinary.as_bytes()));
    // Comparisons that are never closed do not add up across statements.
    let comparisons = "if (a < b) { x = a < c; }\n".repeat(20_000);
    assert!(!walk::nests_too_deep(comparisons.as_bytes()));
    let x = extract("cmp.js", comparisons.as_bytes());
    assert_ne!(x.parse, ParseStatus::Failed);
}

#[test]
fn content_with_very_long_lines_is_not_parsed() {
    let max = walk::MAX_LINE_BYTES;
    // A line of exactly the limit is parsed; one byte more is not, wherever it is. The
    // comment lines keep the mean line length low.
    let line = |n: usize| format!("var s = \"{}\";", "x".repeat(n - 11));
    assert_eq!(line(max).len(), max);
    let pad = "// c\n".repeat(100);
    for (source, long) in [
        (format!("{}\nfunction f() {{}}\n{pad}", line(max)), false),
        (format!("{}\nfunction f() {{}}\n{pad}", line(max + 1)), true),
        (format!("{pad}function f() {{}}\n{}", line(max + 1)), true),
        (format!("function f() {{}}\r\n{}\r\n{pad}", line(max)), true),
    ] {
        assert_eq!(walk::has_very_long_lines(source.as_bytes()), long);
        let x = extract("a.js", source.as_bytes());
        if long {
            assert_eq!(x.parse, ParseStatus::Failed);
            assert!(x.syms.is_empty() && x.refs.is_empty());
        } else {
            assert_eq!(syms(&x), ["var s 1-1", "function f 2-2"]);
        }
    }

    // The mean, newlines counted: judged from MEAN_LINE_MIN_BYTES on; a trailing newline
    // does not start a line.
    let mean = walk::MAX_MEAN_LINE_BYTES;
    let lines = |count: usize, len: usize| format!("{}\n", "x".repeat(len - 1)).repeat(count);
    // Each line is `mean` bytes with its newline: the mean is `mean`, not more.
    let at_mean = lines(walk::MEAN_LINE_MIN_BYTES / mean + 1, mean);
    assert!(at_mean.len() >= walk::MEAN_LINE_MIN_BYTES);
    assert!(!walk::has_very_long_lines(at_mean.as_bytes()));
    let over = lines(walk::MEAN_LINE_MIN_BYTES / mean + 1, mean + 1);
    assert!(walk::has_very_long_lines(over.as_bytes()));
    // Under MEAN_LINE_MIN_BYTES a high mean is allowed: one long string in a short file.
    let short = format!("let s = \"{}\";\nfn f() {{}}\n", "x".repeat(3000));
    assert!(short.len() < walk::MEAN_LINE_MIN_BYTES);
    assert!(!walk::has_very_long_lines(short.as_bytes()));
    assert_eq!(syms(&extract("a.rs", short.as_bytes())), ["function f 2-2"]);
    assert!(!walk::has_very_long_lines(b""));
}

#[test]
fn overlong_names_and_signatures_are_dropped_or_cut() {
    let long = "a".repeat(walk::MAX_NAME_BYTES + 1);
    let source = format!("fn {long}() {{}}\nfn short() {{ {long}(); short(); }}\n");
    let x = extract("a.rs", source.as_bytes());
    assert_eq!(syms(&x), ["function short 2-2"]);
    assert_eq!(refs(&x), ["call short @2 in short"]);

    let params = (0..200)
        .map(|i| format!("p{i}: u32"))
        .collect::<Vec<_>>()
        .join(", ");
    let source = format!("fn wide({params}) {{}}\n");
    let x = extract("a.rs", source.as_bytes());
    let signature = sym(&x, "wide").signature.as_deref().unwrap();
    assert!(signature.starts_with("fn wide(p0: u32, p1: u32"));
    assert!(signature.ends_with('…'));
    assert!(signature.len() <= walk::MAX_SIGNATURE_BYTES + '…'.len_utf8());
}

#[test]
fn a_file_over_the_row_caps_is_partial() {
    let source: String = (0..10)
        .map(|i| format!("fn f{i}() {{ g{i}(); }}\n"))
        .collect();
    let tree = walk::parse("rust", source.as_bytes()).unwrap();
    let mut walker = Walker::new(source.as_bytes(), "rust");
    walker.max_syms = 3;
    walker.max_refs = 5;
    let walked = walker.run(&tree, super::rules("rust").unwrap());
    assert_eq!(walked.parse, ParseStatus::Partial);
    assert_eq!(walked.syms.len(), 3);
    assert_eq!(walked.refs.len(), 5);
    // Under the caps the same source is whole.
    let x = extract("a.rs", source.as_bytes());
    assert_eq!(
        (x.parse, x.syms.len(), x.refs.len()),
        (ParseStatus::Ok, 10, 10)
    );
}

#[test]
fn a_gemfile_is_ruby_and_a_manifest_and_a_proto_file_is_neither() {
    let x = extract(
        "Gemfile",
        b"source \"https://rubygems.org\"\n\ngem \"rails\", \"~> 7.1\"\n",
    );
    assert_eq!((x.lang, x.parse), (Some("ruby"), ParseStatus::Ok));
    assert_eq!(x.deps.len(), 1);
    assert_eq!(x.deps[0].package, "rails");
    assert!(refs(&x).contains(&"call gem @3 in -".to_string()));

    let x = extract("api/pricing.proto", b"package pricing;\nimport \"money.proto\";\nservice Pricing { rpc Quote (A) returns (B); }\n");
    assert_eq!((x.lang, x.parse), (None, ParseStatus::None));
    assert_eq!(apis(&x), ["rpc - pricing.Pricing/Quote proto @3 by -"]);
    assert_eq!(refs(&x), ["import money.proto @2 in -"]);

    let x = extract(
        "openapi.yaml",
        b"openapi: 3.0.0\npaths:\n  /v1/x/{id}:\n    get: {}\n",
    );
    assert_eq!(apis(&x), ["route GET /v1/x/{} openapi @4 by -"]);
}

#[test]
fn a_grpc_method_name_in_a_string_is_a_client_url() {
    let x = extract("client.go", b"package c\n\nfunc quote(cc Conn) error {\n\treturn cc.Invoke(ctx, \"/pricing.Pricing/Quote\", in, out)\n}\n");
    assert!(refs(&x).contains(&"client_url /pricing.Pricing/Quote @4 in quote".to_string()));
    let x = extract("stub.py", b"class PricingStub:\n    def __init__(self, channel):\n        self.Quote = channel.unary_unary('/pricing.Pricing/Quote')\n");
    assert!(
        refs(&x)
            .contains(&"client_url /pricing.Pricing/Quote @3 in PricingStub.__init__".to_string())
    );
    // A path that merely has a dot in it is not one.
    let x = extract("a.py", b"def f():\n    open('/etc/app.d/config')\n");
    assert!(x.refs.iter().all(|r| r.kind != "client_url"));
}

/// A small deterministic generator, so that the damage done below is the same on every
/// run.
struct Rng(u64);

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
fn damage(source: &str, rng: &mut Rng) -> String {
    const SPLICES: [&str; 16] = [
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
    ];
    let mut text = source.to_string();
    for _ in 0..1 + rng.below(4) {
        let boundaries: Vec<usize> = text
            .char_indices()
            .map(|(i, _)| i)
            .chain([text.len()])
            .collect();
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
    for (name, source) in FIXTURES {
        for round in 0..100 {
            let text = damage(source, &mut rng);
            let x = extract(name, text.as_bytes());
            check_invariants(&format!("{name} round {round}"), text.as_bytes(), &x);
            assert_eq!(x, extract(name, text.as_bytes()), "{name} round {round}");
        }
    }
}

#[test]
fn damaged_manifests_and_interface_files_never_panic() {
    let seeds: &[(&str, &str)] = &[
        (
            "Cargo.toml",
            "[package]\nname = \"a\"\nversion = \"1.0.0\"\n\n[dependencies]\nb = { version = \"2\", optional = true }\nc = \"3\"\n\n[dev-dependencies.d]\nversion = \"4\"\n",
        ),
        (
            "pyproject.toml",
            "[project]\nname = \"a\"\ndependencies = [\n  \"b>=1\",\n  \"c[x] (<2) ; os_name == 'nt'\",\n]\n\n[tool.poetry.dependencies]\nd = \"^1\"\n",
        ),
        (
            "package.json",
            "{\n  \"name\": \"a\",\n  \"version\": \"1\",\n  \"main\": \"x.js\",\n  \"dependencies\": { \"b\": \"^1\" },\n  \"devDependencies\": { \"c\": \"~2\" }\n}\n",
        ),
        (
            "requirements-dev.txt",
            "a==1 # x\n-r base.txt\nb[c]>=2 ; python_version > '3'\nhttps://x.test/y.whl\n",
        ),
        (
            "setup.cfg",
            "[metadata]\nname = a\nversion = 1\n\n[options]\ninstall_requires =\n    b>=1\n    c\n",
        ),
        (
            "go.mod",
            "module example.test/a\n\ngo 1.22\n\nrequire (\n\texample.test/b v1.0.0 // indirect\n)\nrequire example.test/c v2.0.0\n",
        ),
        (
            "pom.xml",
            "<project>\n  <groupId>g</groupId>\n  <artifactId>a</artifactId>\n  <version>1</version>\n  <dependencies>\n    <dependency><groupId>h</groupId><artifactId>b</artifactId><scope>test</scope></dependency>\n  </dependencies>\n</project>\n",
        ),
        (
            "a.csproj",
            "<Project>\n  <PropertyGroup><PackageId>A</PackageId><Version>1</Version></PropertyGroup>\n  <ItemGroup>\n    <PackageReference Include=\"B\" Version=\"2\" />\n    <PackageReference Include=\"C\"><Version>3</Version></PackageReference>\n  </ItemGroup>\n</Project>\n",
        ),
        (
            "Gemfile",
            "source \"https://rubygems.org\"\ngem \"a\", \"~> 1\"\ngroup :test do\n  gem 'b', require: false\nend\n",
        ),
        (
            "a.gemspec",
            "Gem::Specification.new do |s|\n  s.name = \"a\"\n  s.version = \"1\"\n  s.add_dependency \"b\", \"~> 2\"\nend\n",
        ),
        (
            "openapi.yaml",
            "openapi: 3.0.0\npaths:\n  /a/{id}:\n    get:\n      x: 1\n    post: {}\n  \"/b\":\n    put: {}\n",
        ),
        (
            "openapi.json",
            "{\n  \"openapi\": \"3.0.0\",\n  \"paths\": {\n    \"/a/{id}\": { \"get\": {}, \"post\": {} }\n  }\n}\n",
        ),
        (
            "a.proto",
            "syntax = \"proto3\";\npackage p.v1;\nimport \"q.proto\";\nservice S {\n  rpc M (A) returns (B) { option x = 1; }\n}\n",
        ),
    ];
    let mut rng = Rng(0x2545_f491_4f6c_dd1d);
    for (name, source) in seeds {
        // Undamaged, every seed gives rows.
        let whole = extract(name, source.as_bytes());
        assert!(!whole.deps.is_empty() || !whole.apis.is_empty(), "{name}");
        for round in 0..300 {
            let text = damage(source, &mut rng);
            let x = extract(name, text.as_bytes());
            assert_eq!(x, extract(name, text.as_bytes()), "{name} round {round}");
            let lines = text.lines().count() as u32 + 1;
            for dep in &x.deps {
                assert!(!dep.package.is_empty(), "{name} round {round}");
                assert!(
                    dep.line.is_some_and(|l| l >= 1 && l <= lines),
                    "{name} round {round}: {dep:?}"
                );
            }
            for api in &x.apis {
                assert!(!api.name.is_empty(), "{name} round {round}");
                assert!(
                    api.line.is_some_and(|l| l >= 1 && l <= lines),
                    "{name} round {round}: {api:?}"
                );
            }
        }
    }
}

#[test]
fn route_helpers_take_any_text() {
    use super::iface::{is_client_call, is_grpc_method, normalize_route};
    // Multi-byte characters where a scheme or a separator is looked for.
    for text in [
        "é",
        "htté://x",
        "https:/é",
        "日本語日本語",
        "/é/ü?ñ",
        "http://é",
        "héttps://x/y",
        "\u{feff}/a",
    ] {
        let _ = normalize_route(text);
        let _ = is_grpc_method(text);
        let _ = is_client_call("client.get", text);
        let _ = is_client_call(text, "/v1/x");
    }
    assert_eq!(normalize_route("/é/ü").as_deref(), Some("/é/ü"));
    assert_eq!(normalize_route("https://é.test/ü").as_deref(), Some("/ü"));
}
