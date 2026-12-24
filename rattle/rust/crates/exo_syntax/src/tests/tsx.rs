//! TSX: the reference's own case, where `<` opens an element and where it opens
//! types, and input meant to break the choice.

use super::odd::checked;
use super::{SAMPLE_TSX, refs, syms, tsx};

/// The reference's `tsx` test (`src/syntax/extract_tests.rs`), row for row.
#[test]
fn the_reference_fixture() {
    let x = tsx(SAMPLE_TSX);
    assert!(!x.partial);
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
}

/// After an operand `<` compares or opens type arguments; where a value is due it
/// opens an element, unless what follows can only be type parameters.
#[test]
fn an_angle_opens_an_element_or_types() {
    let source = "const a = <T,>(x: T): T => x;\nconst b = <T extends Row>(x: T) => x;\nconst c = <Grid<Row, Cell> rows={rows} />;\nconst d = useState<Flag>(false);\nconst e = n < m ? <Low /> : <ui.High />;\nfunction after() {}\n";
    let x = tsx(source);
    assert!(!x.partial);
    assert_eq!(
        syms(&x),
        [
            "function a 1-1",
            "function b 2-2",
            "const c 3-3",
            "const d 4-4",
            "const e 5-5",
            "function after 6-6"
        ]
    );
    assert_eq!(
        refs(&x),
        [
            "type T @1 in a",
            "type T @1 in a",
            "type Row @2 in b",
            "type T @2 in b",
            "call Grid @3 in -",
            "type Row @3 in -",
            "type Cell @3 in -",
            "call useState @4 in -",
            "type Flag @4 in -",
            "call Low @5 in -",
        ]
    );
}

#[test]
fn syntax_errors_keep_what_was_read() {
    let cases = [
        (
            "function Ok(): JSX.Element { return <a /> }\nconst e = <Grid<Row\n",
            "Ok",
        ),
        (
            "function Ok() {}\nconst e = <div><Grid<Row> x={1}>never closed\n",
            "Ok",
        ),
        ("function Ok() {}\nconst f = <T,>(x: T\n", "Ok"),
        ("function Ok() {}\nconst e = <a b={<c d={\n", "Ok"),
    ];
    for (source, kept) in cases {
        let x = match checked("tsx", source, source.as_bytes()) {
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

#[test]
fn deep_elements_and_odd_input_are_read_through() {
    for open in [
        "<A<B>>\n",
        "<A<",
        "<A<B<",
        "<T,>(",
        "<A b={<C<D> e={",
        "<A<B> c=\"",
        "<>{`${<A<",
    ] {
        let mut deep = String::from("const v = ");
        for _ in 0..1500 {
            deep.push_str(open);
        }
        let _ = checked("tsx", open, deep.as_bytes());
    }
    for source in [
        "<",
        "<A",
        "<A<",
        "<A<B",
        "<A<B>",
        "<A<B>>",
        "<A<B> c",
        "<A<B> c=",
        "<A<B> c={",
        "<A<B>/",
        "<A<B => C>",
        "<A<B = C>",
        "<A<B;C>",
        "<T,",
        "<T,>",
        "<T,>(",
        "<T extends",
        "<T extends U",
        "<T extends U>",
        "<const T",
        "<T>(x)",
        "<T>(x) =>",
        "x = <T>y",
        "x = a < b > c",
        "x = a<b>(c)",
        "x = <a.b<C> />",
        "x = <a:b />",
        "x = <a-b<C> />",
        "</A<B>>",
        "<A<B>></A>",
    ] {
        let _ = checked("tsx", source, source.as_bytes());
    }
}
