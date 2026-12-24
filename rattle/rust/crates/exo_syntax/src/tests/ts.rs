//! TypeScript: the reference's own case, the readings of its grammar that the scanner
//! follows, and input meant to break it.

use super::odd::checked;
use super::{SAMPLE_TS, check_invariants, refs, syms, typescript};

/// The reference's `typescript` test (`src/syntax/extract_tests.rs`), row for row.
#[test]
fn the_reference_fixture() {
    let x = typescript(SAMPLE_TS);
    assert!(!x.partial);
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
}

/// Declarations that only TypeScript has. The expected rows are the reference's.
#[test]
fn declarations_of_types() {
    let source = "interface Shape<T> extends Base<T>, Other {\n  readonly name: string;\n  area?(scale: number): T;\n  (x: Callable): void;\n  new (x: Built): Shape<T>;\n  [key: string]: Indexed;\n  nested: { inner(): Deep; value: Plain };\n}\ntype Alias<K extends keyof Shape<K>> = { [P in K]: Shape<P> } | (K extends infer U ? U : never);\nenum Color { Red = 1, \"green\" = f(), Blue }\ndeclare namespace Outer.Inner { function f(x: A): B; const c: C; }\ndeclare module \"pkg\" { export function g(): void; }\ndeclare global { interface Window { extra: Extra } }\nabstract class Box<T> extends Base<T> implements One, Two.Three {\n  abstract size(): number;\n  private readonly items: T[] = [];\n  static of<U>(x: U): Box<U> { return make<Box<U>>(x); }\n  constructor(private store: Store, public label?: string) { super(); }\n}\nfunction over(a: string): void;\nfunction over(a: number): void;\nfunction over(a: any) {}\n";
    let x = typescript(source);
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        [
            "interface Shape 1-8",
            "field Shape.name 2-2 < Shape",
            "method Shape.area 3-3 < Shape",
            "field Shape.nested 7-7 < Shape",
            "method Shape.inner 7-7 < Shape",
            "type Alias 9-9",
            "enum Color 10-10",
            "const Color.Red 10-10 < Color",
            "const Color.\"green\" 10-10 < Color",
            "const Color.Blue 10-10 < Color",
            "module Outer.Inner 11-11",
            "function Outer.Inner.f 11-11 < Outer.Inner",
            "const Outer.Inner.c 11-11 < Outer.Inner",
            "module pkg 12-12",
            "function pkg.g 12-12 < pkg",
            "interface Window 13-13",
            "field Window.extra 13-13 < Window",
            "class Box 14-19",
            "method Box.size 15-15 < Box",
            "field Box.items 16-16 < Box",
            "method Box.of 17-17 < Box",
            "method Box.constructor 18-18 < Box",
            "function over 20-20",
            "function over 21-21",
            "function over 22-22",
        ]
    );
    assert_eq!(
        refs(&x),
        [
            "type Base @1 in Shape",
            "type T @1 in Shape",
            "type Other @1 in Shape",
            "type T @3 in Shape.area",
            "type Callable @4 in Shape",
            "type Built @5 in Shape",
            "type Shape @5 in Shape",
            "type T @5 in Shape",
            "type Indexed @6 in Shape",
            "type Deep @7 in Shape.inner",
            "type Plain @7 in Shape",
            "type Shape @9 in -",
            "type K @9 in -",
            "type P @9 in -",
            "type K @9 in -",
            "type Shape @9 in -",
            "type P @9 in -",
            "type K @9 in -",
            "type U @9 in -",
            "type U @9 in -",
            "call f @10 in Color",
            "type A @11 in Outer.Inner.f",
            "type B @11 in Outer.Inner.f",
            "type C @11 in Outer.Inner",
            "type Extra @13 in Window",
            "type Base @14 in Box",
            "type T @14 in Box",
            "type One @14 in Box",
            "type Two.Three @14 in Box",
            "type T @16 in Box",
            "type U @17 in Box.of",
            "type Box @17 in Box.of",
            "type U @17 in Box.of",
            "call make @17 in Box.of",
            "type Box @17 in Box.of",
            "type U @17 in Box.of",
            "type Store @18 in Box.constructor",
        ]
    );
}

/// Types inside expressions: type arguments against comparisons, casts, non-null,
/// arrow functions with type parameters, decorators. The expected rows are the
/// reference's.
#[test]
fn types_inside_expressions() {
    let source = "const a = make<Kind>(1);\nconst b = <Cast>value;\nconst c = value as unknown as Wide;\nconst d = list.map<Out>((x: In): Out => conv(x));\nconst e = x < y && y > z;\nconst f = g<A, B>(h);\nconst i = -parse<Num>(s);\nconst j = thing!.run();\nconst k = obj satisfies Shape;\nconst l = async <T,>(x: T): Promise<T> => x;\nfunction m(this: Self, ...rest: Rest[]): asserts rest is Rest[] {}\nlet n: typeof a.b<Arg>;\nlet o: import(\"mod\").Thing;\nlet p: bigint | string | undefined;\n@Component({ selector: \"x\" })\nexport class Deco {\n  @Input() name: string;\n  @HostListener(\"click\") onClick(e: Ev) {}\n}\n";
    let x = typescript(source);
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        [
            "const a 1-1",
            "const b 2-2",
            "const c 3-3",
            "const d 4-4",
            "const e 5-5",
            "const f 6-6",
            "const i 7-7",
            "const j 8-8",
            "const k 9-9",
            "function l 10-10",
            "function m 11-11",
            "var n 12-12",
            "var o 13-13",
            "var p 14-14",
            "class Deco 15-19",
            "field Deco.name 17-17 < Deco",
            "method Deco.onClick 18-18 < Deco",
        ]
    );
    assert_eq!(
        refs(&x),
        [
            "call make @1 in -",
            "type Kind @1 in -",
            "type Cast @2 in -",
            "type Wide @3 in -",
            "call list.map @4 in -",
            "type Out @4 in -",
            "type In @4 in -",
            "type Out @4 in -",
            "call conv @4 in -",
            "call g @6 in -",
            "type A @6 in -",
            "type B @6 in -",
            "type Num @7 in -",
            "call .run @8 in -",
            "type Shape @9 in -",
            "type T @10 in l",
            "type Promise @10 in l",
            "type T @10 in l",
            "type Self @11 in m",
            "type Rest @11 in m",
            "type Rest @11 in m",
            "type Arg @12 in -",
            "import mod @13 in -",
            "type bigint @14 in -",
            "call Component @15 in -",
            "call Input @17 in Deco",
            "call HostListener @18 in Deco",
            "type Ev @18 in Deco.onClick",
        ]
    );
}

/// The TypeScript grammar puts every comment on a declaration's last line inside a
/// declaration that has no `;`; the JavaScript grammar only a `//` comment that no
/// `/* */` comment follows. A `const` with a comment inside is, to the reference, no
/// longer a declaration of one name, so its symbol is the declarator alone.
#[test]
fn a_trailing_comment_is_inside_a_declaration_without_a_semicolon() {
    let source = "const a = 1 // t\n/* b */\nconst b = 2 /* t */\nconst c = 3; // t\ninterface D {} // t\ntype E = 1 // t\n";
    let x = typescript(source);
    let mut ends = Vec::new();
    for s in &x.syms {
        ends.push((s.name.as_str(), s.start_byte, s.end_byte));
    }
    assert_eq!(
        ends,
        [
            ("a", 6, 11),
            ("b", 31, 36),
            ("c", 45, 57),
            ("D", 63, 77),
            ("E", 83, 98)
        ]
    );
    let x = super::javascript("const a = 1 // t\n/* b */\nconst b = 2 // t\nconst c = 3\n");
    let mut ends = Vec::new();
    for s in &x.syms {
        ends.push((s.name.as_str(), s.start_byte, s.end_byte));
    }
    assert_eq!(ends, [("a", 0, 11), ("b", 31, 36), ("c", 42, 53)]);
}

#[test]
fn syntax_errors_keep_what_was_read() {
    let cases = [
        ("function ok(): void {}\ninterface Broken {\n  a: \n", "ok"),
        (
            "class Ok { m(): void {} }\ntype T = Array<Map<string\nfunction after() {}\n",
            "Ok.m",
        ),
        ("function ok() {}\nconst v = f<A, B\n", "ok"),
        ("enum Ok { A }\nenum Broken { B = \n", "Ok.A"),
        (
            "namespace Ok { export const a = 1 }\nnamespace Broken {\n",
            "Ok.a",
        ),
        ("function ok() {}\ntype T = { a: (x: \n", "ok"),
        (
            "function ok() {}\n}}}\n)\n]\nfunction after<T>(x: T): T {}\n",
            "after",
        ),
    ];
    for (source, kept) in cases {
        let x = match checked("typescript", source, source.as_bytes()) {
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

/// Types are read by functions that call each other, to a fixed depth; deeper types
/// are stepped over, and what follows them is still read.
#[test]
fn deep_types_and_long_lists_are_bounded() {
    for (open, close) in [
        ("A<", ">"),
        ("(", ")"),
        ("[", "]"),
        ("{ a: ", " }"),
        ("(x: ", ") => X"),
        ("X extends ", " ? X : X"),
    ] {
        let mut deep = String::from("type Deep =\n");
        for round in 0..1000 {
            deep.push_str(open);
            if round % 10 == 9 {
                deep.push('\n');
            }
        }
        deep.push_str("Leaf");
        for round in 0..1000 {
            deep.push_str(close);
            if round % 10 == 9 {
                deep.push('\n');
            }
        }
        deep.push_str(";\nfunction after(x: Seen): void {}\n");
        let x = match checked("typescript", open, deep.as_bytes()) {
            Some(x) => x,
            None => panic!("{open}: no rows"),
        };
        assert!(
            x.syms.iter().any(|s| s.qname == "after"),
            "{open}: {:?}",
            syms(&x)
        );
        assert!(x.refs.iter().any(|r| r.name == "Seen"), "{open}");
    }

    for open in [
        "A<",
        "(",
        "[",
        "{ a: ",
        "f<",
        "x as A<",
        "<T extends ",
        "(x: ",
    ] {
        let mut never = String::from("const v = ");
        for round in 0..3000 {
            never.push_str(open);
            if round % 40 == 39 {
                never.push('\n');
            }
        }
        let _ = checked("typescript", open, never.as_bytes());
        let mut never = String::from("type T = ");
        for _ in 0..3000 {
            never.push_str(open);
        }
        let _ = checked("typescript", open, never.as_bytes());
    }

    let mut wide = String::from("type Wide =");
    for i in 0..20000 {
        wide.push_str(&format!("\n  | M{i}"));
    }
    wide.push_str(";\n");
    let x = typescript(&wide);
    assert_eq!(syms(&x), ["type Wide 1-20001"]);
    assert_eq!(x.refs.len(), 20000);

    let mut members = String::from("interface Big {\n");
    for i in 0..5000 {
        members.push_str(&format!("  m{i}(x: A{i}): void;\n"));
    }
    members.push_str("}\n");
    let x = typescript(&members);
    assert_eq!(x.syms.len(), 5001);
    assert_eq!(x.refs.len(), 5000);

    // Speculation that fails again and again: every `<` might open type arguments.
    let mut angles = String::from("const v = a");
    for i in 0..4000 {
        angles.push_str(if i % 50 == 49 { " <\n b" } else { " < b" });
    }
    angles.push_str(";\n");
    let x = typescript(&angles);
    assert_eq!(x.syms.len(), 1);
}

#[test]
fn odd_input_is_read_through() {
    let source = "\u{feff}// Doc.\r\ninterface 名前<世界> {\r\n  値: 世界;\r\n}\r\nfunction a(x: 名前<string>): void {}\r\n";
    let x = typescript(source);
    assert_eq!(
        syms(&x),
        [
            "interface 名前 2-4",
            "field 名前.値 3-3 < 名前",
            "function a 5-5"
        ]
    );
    assert_eq!(refs(&x), ["type 世界 @3 in 名前", "type 名前 @5 in a"]);
    check_invariants("odd.ts", source.as_bytes(), &x);
    for source in [
        "interface",
        "interface A",
        "interface A {",
        "interface A extends",
        "interface A { a",
        "interface A { a:",
        "interface A { [",
        "interface A { (",
        "interface A { new",
        "interface A { a?(",
        "type",
        "type A",
        "type A =",
        "type A<",
        "type A = {",
        "type A = [",
        "type A = (",
        "type A = () =>",
        "type A = B extends",
        "type A = B extends C ?",
        "type A = keyof",
        "type A = typeof",
        "type A = import(",
        "type A = `${",
        "type A = { [K in",
        "type A = infer",
        "enum",
        "enum A",
        "enum A {",
        "enum A { B =",
        "const enum",
        "declare",
        "declare module",
        "declare module 'a'",
        "declare global",
        "declare function",
        "declare const",
        "namespace",
        "namespace A.",
        "namespace A {",
        "abstract",
        "abstract class",
        "abstract class A { abstract",
        "class A implements",
        "class A<",
        "class A { private",
        "class A { constructor(private",
        "class A { a:",
        "class A { a?:",
        "class A { a!:",
        "class A { @",
        "class A { @a(",
        "function f<",
        "function f(a:",
        "function f(): ",
        "function f(): a is",
        "function f(this:",
        "const a:",
        "const a = <",
        "const a = <T>",
        "const a = <T>(",
        "const a = b as",
        "const a = b satisfies",
        "const a = b!",
        "const a = f<",
        "const a = f<A>",
        "const a = f<A>(",
        "let a: A<",
        "let a: A[",
        "let a: (",
        "let a: {",
        "import type",
        "import type {",
        "import a = require(",
        "export type",
        "export type {",
        "export =",
        "export as namespace",
        "export declare",
        "@",
        "@a",
        "@a.b(",
        "x ? (a): ",
        "x ? (a): T =>",
        "<T,>",
        "<",
        ">",
        ">>",
        ">>>",
        "a < b > c",
        "a < (b > c)",
        "f<A>`",
        "new A<",
    ] {
        let _ = checked("typescript", source, source.as_bytes());
    }
}
