//! Regression tests for what a run over a held-out corpus found: Rust and Python the
//! reference's grammar reads in its own way, the `partial` flag, and the `go.mod` and
//! `package.json` readers. Every expected row here was taken from the reference binary.

use super::manifest::{Row, check, rows};
use super::odd::{Rng, damage};
use super::{PARTIAL_RS, lines, python, ref_rows, refs, rust, sym, sym_rows, syms};
use crate::{MAX_DEPS_PER_FILE, manifest};

// ---------------------------------------------------------------------------
// Rust
// ---------------------------------------------------------------------------

/// `try!(expr)`: the grammar knows `try` as a keyword, steps over `try!` as an error,
/// and reads the group as an expression. No row for `try`; a method call has its
/// receiver; a path call has its whole path and span.
#[test]
fn try_macro_is_stepped_over_and_its_group_is_an_expression() {
    let source = "fn f(rustc: R, dir: D, x: &[u8]) -> R {\n    let v = try!(rustc.version());\n    let m = try!(fs::metadata(&dir));\n    let s = try!(str::from_utf8(x));\n    try!(volume_path(dir, v));\n    if try!(size(m)) < 3 {\n        g(try!(a.b()), try!(c::d()));\n    }\n    Ok(s)\n}\n";
    let x = rust(source);
    assert!(x.partial);
    assert_eq!(
        refs(&x),
        [
            "type R @1 in f",
            "type D @1 in f",
            "type R @1 in f",
            "call rustc.version @2 in f",
            "call fs::metadata @3 in f",
            "call str::from_utf8 @4 in f",
            "call volume_path @5 in f",
            "call size @6 in f",
            "call g @7 in f",
            "call a.b @7 in f",
            "call c::d @7 in f",
            "call Ok @9 in f",
        ]
    );
    // The span of a path call is the whole path.
    let call = x.refs.iter().find(|r| r.name == "fs::metadata");
    match call {
        Some(r) => assert_eq!(
            &source[r.start_byte as usize..r.end_byte as usize],
            "fs::metadata"
        ),
        None => panic!("no call of fs::metadata"),
    }
    // A macro that only starts with `try` is a macro, and so is `r#try!`.
    let other = rust("fn f() { try_it!(a.b()); r#try!(c.d()); }\n");
    assert!(!other.partial);
    assert_eq!(
        refs(&other),
        [
            "call try_it! @1 in f",
            "call .b @1 in f",
            "call r#try! @1 in f",
            "call .d @1 in f",
        ]
    );
}

/// `<const N: T = { expr }>`: the calls in the block are calls; no type references
/// come from a constant's default.
#[test]
fn a_block_as_a_constant_parameter_s_default_keeps_its_calls() {
    let x = rust(
        "pub struct Iso<const CONFIG: EncodedConfig = { Config::DEFAULT.encode() }>;\nstruct B<const N: usize = { size_of(K::get()) }, const M: usize = 4>;\n",
    );
    assert!(!x.partial);
    assert_eq!(
        refs(&x),
        [
            "type EncodedConfig @1 in Iso",
            "call .encode @1 in Iso",
            "call size_of @2 in B",
            "call K::get @2 in B",
        ]
    );
}

/// `safe fn` in an `unsafe extern` block: the grammar does not know `safe`; the symbol
/// starts at `fn` and the signature has no `safe`. After `pub` the word stays inside.
#[test]
fn a_safe_function_of_an_extern_block_starts_at_fn() {
    let source = "unsafe extern \"C\" {\n    #[link_name = \"get-random-u64\"]\n    safe fn get_random_u64() -> u64;\n    pub safe fn other(x: u32) -> u32;\n    unsafe fn raw(p: *const u8);\n}\n";
    let x = rust(source);
    assert!(x.partial);
    assert_eq!(
        syms(&x),
        [
            "function get_random_u64 3-3",
            "function other 4-4",
            "function raw 5-5"
        ]
    );
    let f = sym(&x, "get_random_u64");
    assert_eq!(
        &source[f.start_byte as usize..f.end_byte as usize],
        "fn get_random_u64() -> u64;"
    );
    assert_eq!(f.signature.as_deref(), Some("fn get_random_u64() -> u64;"));
    assert_eq!(
        sym(&x, "other").signature.as_deref(),
        Some("pub safe fn other(x: u32) -> u32;")
    );
    // Without `safe` nothing is wrong, and a variable named `safe` is a variable.
    assert!(!rust("unsafe extern \"C\" {\n    fn f() -> u64;\n}\n").partial);
    assert!(!rust("fn f() { let safe = 1; g(safe); }\n").partial);
}

/// An attribute on a later element of a tuple is an error in the grammar: `partial`.
/// What the grammar recovers there differs from case to case (in one corpus file it
/// reads `#[expect(..)]` as a call of `expect`); the calls of the elements are kept and
/// no call is made up.
#[test]
fn an_attribute_on_a_later_tuple_element_is_partial() {
    let x = rust(
        "fn f(s: &S, i: usize) -> (u8, u8) {\n    (\n        #[expect(clippy::unwrap_used)]\n        s.keys.get(i).unwrap(),\n        #[expect(clippy::unwrap_used)]\n        s.values.get(i).unwrap(),\n    )\n}\n",
    );
    assert!(x.partial);
    let calls: Vec<String> = refs(&x)
        .into_iter()
        .filter(|r| r.starts_with("call"))
        .collect();
    assert_eq!(
        calls,
        [
            "call s.keys.get @4 in f",
            "call .unwrap @4 in f",
            "call s.values.get @6 in f",
            "call .unwrap @6 in f",
        ]
    );
    // On the first element, in the arguments of a call and in an array it is allowed.
    assert!(!rust("fn f() -> (u8, u8) { (#[a] g(), h()) }\n").partial);
    assert!(!rust("fn f() { g(a, #[allow(x)] b()); let v = [a, #[cfg(x)] b()]; }\n").partial);
    assert!(rust("fn f() -> (u8, u8) { (g(), #[cfg(x)] h()) }\n").partial);
}

/// A block where a condition's operand is due is the operand, not the body: the path
/// before the real body is no struct literal.
#[test]
fn a_block_that_starts_a_condition_is_its_operand() {
    let x = rust(
        "fn f(h: &H) -> Option<u8> {\n    if { h.signature } != types::Local::SIGNATURE {\n        return None;\n    }\n    if h.ok() && { h.n } == K::N { g(); }\n    Some(1)\n}\n",
    );
    assert!(!x.partial);
    assert_eq!(
        refs(&x),
        [
            "type H @1 in f",
            "type Option @1 in f",
            "call h.ok @5 in f",
            "call g @5 in f",
            "call Some @6 in f",
        ]
    );
}

/// The rules behind the reference's `partial` that are a matter of the text alone.
#[test]
fn the_grammar_s_errors_that_can_be_told_from_the_text_are_partial() {
    let partial = [
        // `try!`.
        "fn f() { let a = try!(g()); }\n",
        // `safe` before a declaration.
        "unsafe extern \"C\" { safe static X: u8; }\n",
        // In a macro definition, `$` wants a name directly after it, or `(`.
        "macro_rules! m { ($ name : ident) => { 1 }; }\n",
        "macro_rules! m { ($name:ident) => { $ name }; }\n",
        "macro_rules! m { ($($t:tt)*) => { $crate::n!(@d[$] $($t)*) }; }\n",
        "macro_rules! m { ($a:tt) => { $$ }; }\n",
        "macro_rules! m { ($a:tt) => { $1 }; }\n",
        "macro_rules! m { ($a:tt) => { $'a }; }\n",
        // A negative number as a generic argument.
        "type Hours = RangedI8<-25, 25>;\n",
        "struct S { offset: OptionRangedI8<-23, 23> }\n",
        "fn f() { let x = g::<-4>(); }\n",
        // `Name::<T>` as a whole type.
        "fn f() -> HashMap::<usize, usize> { g() }\n",
        "fn f(a: Vec::<u8>) {}\n",
        "struct S { a: Vec::<u8> }\n",
        // Escapes the grammar does not know.
        "fn f() { g(\"\\u{4_e}\"); }\n",
        "fn f() { g(\"\\u{}\"); }\n",
        "fn f() { g(\"\\x4\"); }\n",
        "fn f() { g(\"\\u12\"); }\n",
        "fn f() { g('\\u{4_e}'); }\n",
        "fn f() { m!(\"\\u{4_e}\"); }\n",
        // An attribute on a later element of a tuple.
        "fn f() { (a, #[x] b) }\n",
        // Characters that are no token of the grammar, in a macro's tokens or anywhere.
        "fn f() { m!(a ~ b); }\n",
        "macro_rules! m { (~ $a:tt) => { 1 }; }\n",
        "fn f() { m!(`); }\n",
        "fn f() { m!(a \\ b); }\n",
    ];
    for source in partial {
        assert!(rust(source).partial, "{source}");
    }
    let whole = [
        "fn f() { let a = g()?; }\n",
        "macro_rules! m { ($name:ident, $( $t:tt )*) => { $name $crate $($t)* $ ($t)* }; }\n",
        "macro_rules! m { ($fn:tt, $_:tt, $r#x:tt, $self:tt) => { $fn $_ $r#x $self }; }\n",
        // In the tokens of an invocation `$` is a token like any other.
        "fn f() { m!(@d[$] x); m!($ x); m!($); }\n",
        "type Hours = RangedI8<{ -25 }, 25>;\n",
        "struct A<const N: i32 = -1>;\n",
        "fn f() { let a = H::<u8>::new(); let b: a::H::<u8>::Y = 1; let c = x - 1; }\n",
        "fn f() { g(\"\\u{4e}\\x4E\\0\\q\\u1234 \\\\x4 \\\\u{}\"); }\n",
        "fn f() { g(r\"\\u{4_e}\\x4\", br\"\\x\", r#\"\\u\"#, b\"\\x41\", c\"\\u{41}\"); }\n",
        "fn f() { g('\\u{4e}', '\\x41', b'\\x41', '\\''); }\n",
        "fn f() { (#[x] a, b) }\n",
        "fn f() { m!(\"~`\\\\\" /* ~ ` */, '~', b'`'); } // ~\n",
        "fn f() { m!(@ # $ % ^ & * - + = | : ; , . ? / < > !); }\n",
    ];
    for source in whole {
        assert!(!rust(source).partial, "{source}");
    }
}

/// A file of all of the above: the rows are the reference's, and the parse is partial.
#[test]
fn the_partial_fixture_gives_the_reference_s_rows() {
    let (source, want_syms, want_refs) = PARTIAL_RS;
    let x = rust(source);
    assert!(x.partial);
    assert_eq!(sym_rows(&x), lines(want_syms));
    assert_eq!(ref_rows(&x), lines(want_refs));
    super::check_invariants("partial.rs", source.as_bytes(), &x);
}

/// Found by damaging the fixture: a closer where the name of a constant parameter
/// should stand ends the list, so that no declaration reaches past the block it is in.
#[test]
fn a_closer_in_a_generic_parameter_list_ends_it() {
    let sources = [
        "impl C {\n    fn e(&self) -> u8 {\n        g();\npub struct S<const} N: usize = { make() }, const M: usize = 3>;\n",
        "fn e() {\n    struct S<const N: i8 = -} >;\n    struct T<const>;\n",
        "mod m {\n    fn f<const) N: u8>() {}\n}\nfn g<const] N: u8>() {}\n",
    ];
    for source in sources {
        let x = rust(source);
        super::check_invariants(source, source.as_bytes(), &x);
        super::check_nesting(source, &x);
    }
}

/// The fixture of grammar errors, damaged: no panic, and the invariants hold.
#[test]
fn the_damaged_partial_fixture_keeps_the_invariants() {
    let mut rng = Rng(0x243f_6a88_85a3_08d3);
    let mut round = 0;
    while round < 600 {
        let text = damage(PARTIAL_RS.0, &mut rng);
        let name = format!("partial.rs round {round}");
        let _ = super::odd::checked("rust", &name, text.as_bytes());
        round += 1;
    }
}

// ---------------------------------------------------------------------------
// Python
// ---------------------------------------------------------------------------

/// `type(mock)._mock_check_sig = checksig` assigns to an attribute of the class of
/// `mock`. The reference's grammar reads a `type` statement (`type X = Y`), so the
/// reference gives two type references and no call of `type`. The reference is wrong
/// about the meaning; its rows are what is matched.
#[test]
fn python_assignment_to_an_attribute_of_type_x_is_read_as_a_type_statement() {
    let x = python(
        "def f(mock, sig):\n    type(mock)._mock_check_sig = checksig\n    type(mock).__signature__ = sig\n    type(x).a = b.c(d).e\n    type(x)[1] = 3\n    type(self).count = type(self).count + 1\n",
    );
    assert!(!x.partial);
    assert_eq!(
        refs(&x),
        [
            "type (mock)._mock_check_sig @2 in f",
            "type checksig @2 in f",
            "type (mock).__signature__ @3 in f",
            "type sig @3 in f",
            "type (x).a @4 in f",
            "type b.c(d).e @4 in f",
            "type x @5 in f",
            "type (self).count @6 in f",
            "type type(self).count @6 in f",
        ]
    );
    // Not a `type` statement: a bare call, an augmented or chained assignment, a
    // tuple, and `type` on the right.
    let y = python(
        "def f(x, y):\n    type(x)\n    type(x).a\n    type(x).a += y\n    type(x).a = b = y\n    type(x).a = b, y\n    z = type(x)\n",
    );
    assert!(!y.partial);
    assert_eq!(
        refs(&y),
        [
            "call type @2 in f",
            "call type @3 in f",
            "call type @4 in f",
            "call type @5 in f",
            "call type @6 in f",
            "call type @7 in f",
        ]
    );
    // The real statement is as before.
    let z = python("type Pair[T] = tuple[T, T]\ntype Name = str\n");
    assert_eq!(
        refs(&z),
        [
            "type Pair @1 in -",
            "type T @1 in -",
            "type tuple @1 in -",
            "type T @1 in -",
            "type T @1 in -",
            "type Name @2 in -",
            "type str @2 in -",
        ]
    );
}

/// In an annotation an attribute is one reference with all that stands before it.
#[test]
fn python_attribute_of_a_call_in_an_annotation_is_one_reference() {
    let x = python("def f(a: reg.get(K).Item, b: m.T[m.K], c: g(h).x[i]) -> (p).q:\n    pass\n");
    assert_eq!(
        refs(&x),
        [
            "type reg.get(K).Item @1 in f",
            "type m.T @1 in f",
            "type m.K @1 in f",
            "type g(h).x @1 in f",
            "type i @1 in f",
            "type (p).q @1 in f",
        ]
    );
}

// ---------------------------------------------------------------------------
// go.mod
// ---------------------------------------------------------------------------

#[test]
fn go_mod_manifest() {
    check(
        "go.mod",
        "module example.com/shop\n\ngo 1.21\n\nrequire (\n\tgithub.com/x/y v1.2.3\n\tgithub.com/z/w v0.0.1 // indirect\n)\n\nrequire golang.org/x/sync v0.7.0 // indirect\n\nreplace github.com/x/y => ../y\n",
        &[
            ("go", "provides", "example.com/shop", None, None, 1),
            (
                "go",
                "requires",
                "github.com/x/y",
                Some("v1.2.3"),
                Some("runtime"),
                6,
            ),
            (
                "go",
                "requires",
                "github.com/z/w",
                Some("v0.0.1"),
                Some("runtime"),
                7,
            ),
            (
                "go",
                "requires",
                "golang.org/x/sync",
                Some("v0.7.0"),
                Some("runtime"),
                10,
            ),
        ],
    );
    check(
        "services/api/go.mod",
        "module \"quoted/name\"\n",
        &[("go", "provides", "quoted/name", None, None, 1)],
    );
    check("go.mod", "", &[]);
}

#[test]
fn go_mod_texts_give_the_rows_the_reference_gives() {
    for (text, wanted) in GO_CASES {
        check("go.mod", text, wanted);
    }
}

#[test]
fn go_mod_overlong_fields_are_dropped_and_rows_are_capped() {
    let long = "m".repeat(201);
    let fits = "r".repeat(200);
    let text = format!("module {long}\nrequire {fits} {long}\nrequire {fits} v1\n");
    check(
        "go.mod",
        &text,
        &[(
            "go",
            "requires",
            fits.as_str(),
            Some("v1"),
            Some("runtime"),
            3,
        )],
    );
    let mut big = String::from("module a\nrequire (\n");
    for n in 0..MAX_DEPS_PER_FILE + 50 {
        big.push_str(&format!("\tm{n} v1\n"));
    }
    big.push_str(")\n");
    let deps = rows("go.mod", &big);
    assert_eq!(deps.len(), MAX_DEPS_PER_FILE);
    assert_eq!(deps[0].role, "provides");
    assert_eq!(
        deps[MAX_DEPS_PER_FILE - 1].line,
        Some(MAX_DEPS_PER_FILE as u32 + 1)
    );
    // Not text: no rows.
    assert_eq!(manifest("go.mod", b"module a\xff\n"), Ok(Vec::new()));
}

// ---------------------------------------------------------------------------
// package.json
// ---------------------------------------------------------------------------

#[test]
fn package_json_manifest() {
    check(
        "package.json",
        "{\n  \"name\": \"@shop/web\",\n  \"version\": \"2.1.0\",\n  \"scripts\": { \"build\": \"tsc\" },\n  \"dependencies\": {\n    \"react\": \"^18.2.0\",\n    \"left-pad\": \"1.3.0\"\n  },\n  \"devDependencies\": {\n    \"typescript\": \"~5.4\"\n  },\n  \"peerDependencies\": {\n    \"react-dom\": \">=18\"\n  },\n  \"optionalDependencies\": {\n    \"fsevents\": \"*\"\n  }\n}\n",
        &[
            ("npm", "provides", "@shop/web", Some("2.1.0"), None, 2),
            (
                "npm",
                "requires",
                "react",
                Some("^18.2.0"),
                Some("runtime"),
                6,
            ),
            (
                "npm",
                "requires",
                "left-pad",
                Some("1.3.0"),
                Some("runtime"),
                7,
            ),
            (
                "npm",
                "requires",
                "typescript",
                Some("~5.4"),
                Some("dev"),
                10,
            ),
            (
                "npm",
                "requires",
                "react-dom",
                Some(">=18"),
                Some("runtime"),
                13,
            ),
            (
                "npm",
                "requires",
                "fsevents",
                Some("*"),
                Some("optional"),
                16,
            ),
        ],
    );
    // On one line the rows of a section come in the order of the package names.
    check(
        "web/package.json",
        "{\"name\":\"a\",\"optionalDependencies\":{\"b-x64\":\"1\",\"a-arm64\":\"2\",\"c\":\"3\"}}",
        &[
            ("npm", "provides", "a", None, None, 1),
            ("npm", "requires", "a-arm64", Some("2"), Some("optional"), 1),
            ("npm", "requires", "b-x64", Some("1"), Some("optional"), 1),
            ("npm", "requires", "c", Some("3"), Some("optional"), 1),
        ],
    );
}

#[test]
fn package_json_texts_give_the_rows_the_reference_gives() {
    for (text, wanted) in JSON_CASES {
        check("package.json", text, wanted);
    }
}

/// The reference's JSON library refuses the 128th open bracket, a number too large for
/// a 64-bit float, and anything after the top value.
#[test]
fn package_json_limits_are_the_reference_s() {
    let nested = |depth: usize| {
        format!(
            "{{\"name\":\"a\",\"x\":{}{}}}",
            "[".repeat(depth),
            "]".repeat(depth)
        )
    };
    let one: [Row<'_>; 1] = [("npm", "provides", "a", None, None, 1)];
    check("package.json", &nested(125), &one);
    check("package.json", &nested(126), &one);
    check("package.json", &nested(127), &[]);
    check("package.json", &nested(100_000), &[]);
    check("package.json", &"[".repeat(200_000), &[]);
    check("package.json", &"{\"a\":".repeat(200_000), &[]);
    let number = |n: &str| format!("{{\"name\":\"a\",\"x\":{n}}}");
    check("package.json", &number(&"9".repeat(300)), &one);
    check("package.json", &number(&"9".repeat(400)), &[]);
    check(
        "package.json",
        &number(&format!("0.{}1", "0".repeat(400))),
        &one,
    );
    check(
        "package.json",
        &number(&format!("{}.5", "9".repeat(309))),
        &[],
    );
    check("package.json", &number("1.7976931348623157e308"), &one);
    check("package.json", &number("1.7976931348623159e308"), &[]);
    check("package.json", &number("0.000001e314"), &one);
    check("package.json", &number("0.000001e315"), &[]);
    // Overlong fields.
    let long = "n".repeat(201);
    check("package.json", &format!("{{\"name\":\"{long}\"}}"), &[]);
    let fits = "n".repeat(200);
    check(
        "package.json",
        &format!("{{\"name\":\"{fits}\",\"version\":\"{long}\"}}"),
        &[],
    );
    assert_eq!(
        manifest("package.json", b"{\"name\":\"a\xff\"}"),
        Ok(Vec::new())
    );
}

/// A manifest of a great many dependencies is read in one pass: the lines are found
/// without searching the text for each key.
#[test]
fn package_json_of_many_dependencies_is_read_quickly_and_capped() {
    let mut text = String::from("{\n\"name\": \"big\",\n\"dependencies\": {\n");
    let count = 60_000;
    for n in 0..count {
        let comma = if n + 1 < count { "," } else { "" };
        text.push_str(&format!("\"p{n}\": \"1.{n}\"{comma}\n"));
    }
    text.push_str("}\n}\n");
    let deps = rows("package.json", &text);
    assert_eq!(deps.len(), MAX_DEPS_PER_FILE);
    assert_eq!(deps[0].package, "big");
    assert_eq!(deps[1].package, "p0");
    assert_eq!(deps[1].line, Some(4));
    assert_eq!(
        deps[MAX_DEPS_PER_FILE - 1].line,
        Some(MAX_DEPS_PER_FILE as u32 + 2)
    );
    let mut n = 0;
    while n < deps.len() {
        assert_eq!(deps[n].local_id as usize, n);
        n += 1;
    }
}

/// Damaged manifests: no panic, rows in file order with ids that count up, fields
/// within the caps, and the same rows twice.
#[test]
fn damaged_go_mod_and_package_json_never_panic() {
    let seeds: [(&str, &str); 4] = [
        (
            "go.mod",
            "module example.com/a\n\ngo 1.21\n\nrequire (\n\tgithub.com/x/y v1.2.3\n\tgithub.com/z/w v0.0.1 // indirect\n)\nrequire golang.org/x/sync v0.7.0\n",
        ),
        (
            "package.json",
            "{\n  \"name\": \"a\",\n  \"version\": \"1.0.0\",\n  \"dependencies\": {\n    \"x\": \"^1\",\n    \"y\": \"2\"\n  },\n  \"devDependencies\": {\"z\": \"3\", \"n\": 1e5, \"u\": \"\\u00e9\\ud83d\\ude00\"},\n  \"k\": [1, -2.5e-3, true, false, null, {\"name\": \"inner\"}]\n}\n",
        ),
        (
            "package.json",
            "{\"name\":\"a\",\"dependencies\":{\"a\\/b\":\"1\",\"dependencies\":\"2\"},\"dependencies\":{\"c\":\"3\"}}",
        ),
        (
            "go.mod",
            "module \"q\"\r\nrequire (\r\n\ta v1\r\n)\r\nrequire b v2 // x\r\n",
        ),
    ];
    let mut rng = Rng(0x5eed_9001_7f4a_7c15);
    for (path, seed) in seeds {
        let mut round = 0;
        while round < 1500 {
            let text = damage(seed, &mut rng);
            let first = manifest(path, text.as_bytes());
            let deps = match &first {
                Ok(deps) => deps,
                Err(error) => panic!("{path}: {error}"),
            };
            let mut last_line = 0;
            let mut n = 0;
            while n < deps.len() {
                let d = &deps[n];
                assert_eq!(d.local_id as usize, n);
                assert!(!d.package.is_empty() && d.package.len() <= crate::MAX_FIELD_BYTES);
                if let Some(version) = &d.version {
                    assert!(!version.is_empty() && version.len() <= crate::MAX_FIELD_BYTES);
                }
                let line = d.line.unwrap_or(0);
                assert!(
                    line >= last_line && line >= 1,
                    "{path}: line order in {text:?}"
                );
                last_line = line;
                n += 1;
            }
            assert_eq!(manifest(path, text.as_bytes()), first);
            round += 1;
        }
    }
}

/// Texts and the rows the reference gives for them, taken from the reference binary.
const JSON_CASES: [(&str, &[Row<'_>]); 76] = [
    ("\u{feff}{\"name\":\"a\",\"version\":\"1\"}", &[]),
    ("{\"name\":\"a\",\"version\":\"1\",}", &[]),
    ("{\"name\":\"a\", // c\n\"version\":\"1\"}", &[]),
    (
        "{\"name\":\"a\",\"name\":\"b\",\"version\":\"1\",\"version\":\"2\"}",
        &[("npm", "provides", "b", Some("2"), None, 1)],
    ),
    (
        "{\n\"dependencies\":{\"x\":\"1\"},\n\"dependencies\":{\"y\":\"2\",\n\"y\":\"3\"}\n}",
        &[("npm", "requires", "y", Some("3"), Some("runtime"), 3)],
    ),
    (
        "{\"n\\u0061me\":\"a\",\"version\":\"1\"}",
        &[("npm", "provides", "a", Some("1"), None, 1)],
    ),
    (
        "{\"x\":{\"name\":\"inner\"},\n\"name\":\"a\"}",
        &[("npm", "provides", "a", None, None, 1)],
    ),
    (
        "{\"x\":{\"dependencies\":{\"q\":\"0\"}},\n\"dependencies\":{\n\"q\":\"1\"}}",
        &[("npm", "requires", "q", Some("1"), Some("runtime"), 1)],
    ),
    (
        "{\"name\":5,\"version\":\"1\",\"dependencies\":{\"a\":\"1\"}}",
        &[("npm", "requires", "a", Some("1"), Some("runtime"), 1)],
    ),
    (
        "{\"name\":\"a\",\"version\":5}",
        &[("npm", "provides", "a", None, None, 1)],
    ),
    (
        "{\"dependencies\":{\"a\":1,\n\"b\":{\"version\":\"2\"},\n\"c\":null,\"d\":[\"x\"],\"e\":\"\",\" f \":\" 1 \",\"\":\"9\"}}",
        &[
            ("npm", "requires", "a", None, Some("runtime"), 1),
            ("npm", "requires", "b", None, Some("runtime"), 2),
            ("npm", "requires", "f", Some("1"), Some("runtime"), 3),
            ("npm", "requires", "c", None, Some("runtime"), 3),
            ("npm", "requires", "d", None, Some("runtime"), 3),
            ("npm", "requires", "e", None, Some("runtime"), 3),
        ],
    ),
    ("{\"name\":\"a\",\"x\":1e309}", &[]),
    (
        "{\"name\":\"a\",\"x\":1e308}",
        &[("npm", "provides", "a", None, None, 1)],
    ),
    (
        "{\"name\":\"a\",\"x\":1.7976931348623157e308}",
        &[("npm", "provides", "a", None, None, 1)],
    ),
    ("{\"name\":\"a\",\"x\":1.7976931348623159e308}", &[]),
    (
        "{\"name\":\"a\",\"x\":123456789012345678901234567890}",
        &[("npm", "provides", "a", None, None, 1)],
    ),
    (
        "{\"name\":\"a\",\"x\":-0}",
        &[("npm", "provides", "a", None, None, 1)],
    ),
    ("{\"name\":\"a\",\"x\":01}", &[]),
    ("{\"name\":\"a\",\"x\":1.}", &[]),
    ("{\"name\":\"a\",\"x\":.5}", &[]),
    ("{\"name\":\"a\",\"x\":1e}", &[]),
    ("{\"name\":\"a\",\"x\":+1}", &[]),
    ("{\"name\":\"a\",\"x\":\"\\ud800\"}", &[]),
    (
        "{\"name\":\"a\",\"x\":\"\\ud83d\\ude00\"}",
        &[("npm", "provides", "a", None, None, 1)],
    ),
    ("{\"name\":\"a\",\"x\":\"\\udc00\"}", &[]),
    ("{\"name\":\"a\",\"x\":\"\\ud800\\u0041\"}", &[]),
    ("{\"name\":\"a\u{1}\"}", &[]),
    ("[\"name\"]", &[]),
    ("", &[]),
    ("  \n ", &[]),
    ("{\"name\":\"a\"} x", &[]),
    ("{\"name\":\"a\"}{}", &[]),
    (
        "{\"name\":\" pad \",\"version\":\"  \"}",
        &[("npm", "provides", "pad", None, None, 1)],
    ),
    (
        "{\"name\":\"nnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnnn\"}",
        &[],
    ),
    ("{\"name\":\"\"}", &[]),
    (
        "{\"dependencies\":{\"a/b\":\"1\",\"\u{e9}\":\"2\"},\n\"devDependencies\":{\n\"a/b\":\"3\"}}",
        &[
            ("npm", "requires", "a/b", Some("1"), Some("runtime"), 1),
            ("npm", "requires", "\u{e9}", Some("2"), Some("runtime"), 1),
            ("npm", "requires", "a/b", Some("3"), Some("dev"), 3),
        ],
    ),
    (
        "{\"dependencies\":{\"a\\/b\":\"1\",\n\"\\u00e9\":\"2\",\n\"q\\\"r\":\"3\",\n\"t\\tu\":\"4\"}}",
        &[
            ("npm", "requires", "a/b", Some("1"), Some("runtime"), 1),
            ("npm", "requires", "\u{e9}", Some("2"), Some("runtime"), 1),
            ("npm", "requires", "q\"r", Some("3"), Some("runtime"), 3),
            ("npm", "requires", "t\tu", Some("4"), Some("runtime"), 4),
        ],
    ),
    (
        "{\"dependencies\":{\"dependencies\":\"1\"}}",
        &[(
            "npm",
            "requires",
            "dependencies",
            Some("1"),
            Some("runtime"),
            1,
        )],
    ),
    (
        "{\"name\":\"a\\u0000b\"}",
        &[("npm", "provides", "a\0b", None, None, 1)],
    ),
    ("{\"name\":\"a\",\u{c}\"version\":\"1\"}", &[]),
    (
        "{\r\n\"name\":\"a\",\r\n\"dependencies\":{\r\n\"x\":\"1\"\r\n}\r\n}\r\n",
        &[
            ("npm", "provides", "a", None, None, 2),
            ("npm", "requires", "x", Some("1"), Some("runtime"), 4),
        ],
    ),
    ("{\"name\":\"a\",\"x\":True}", &[]),
    ("{\"name\":\"a\",\"x\":nul}", &[]),
    ("{\"name\":\"a", &[]),
    ("{\"name\":\"a\tb\"}", &[]),
    (
        "{\"name\":\"a\u{7f}b\"}",
        &[("npm", "provides", "a\u{7f}b", None, None, 1)],
    ),
    (
        "{\"name\":\"\\u00E9\\u00e9\"}",
        &[("npm", "provides", "\u{e9}\u{e9}", None, None, 1)],
    ),
    (
        "{\"name\":\"a\",\"x\":[1E5,1e+5,0.0e-0,-1.5]}",
        &[("npm", "provides", "a", None, None, 1)],
    ),
    ("{\"name\":\"a\",\"x\":-}", &[]),
    ("{\"name\":\"a\",\"x\":1e99999999999}", &[]),
    (
        "{\"name\":\"a\",\"x\":0e99999999999}",
        &[("npm", "provides", "a", None, None, 1)],
    ),
    (
        "{\"name\":\"a\",\"x\":1e-99999999999}",
        &[("npm", "provides", "a", None, None, 1)],
    ),
    (
        "{\"name\":\"a\",\"x\":0.000001e314}",
        &[("npm", "provides", "a", None, None, 1)],
    ),
    ("{\"name\":\"a\",\"x\":0.000001e315}", &[]),
    (
        "{\"name\":\"a\",\"x\":18446744073709551616}",
        &[("npm", "provides", "a", None, None, 1)],
    ),
    (
        "{\"name\":\"a\",\"x\":-9223372036854775809}",
        &[("npm", "provides", "a", None, None, 1)],
    ),
    ("{\"name\":\"a\",\"x\":truefalse}", &[]),
    ("{\"name\":\"a\" \"version\":\"1\"}", &[]),
    ("{\"name\" \"a\"}", &[]),
    ("{name:\"a\"}", &[]),
    ("{'name':'a'}", &[]),
    (
        "{\"name\":\"a\",\"peerDependencies\":{\"p\":\"1\"},\"optionalDependencies\":{\"o\":\"1\"},\"devDependencies\":{\"d\":\"1\"},\"dependencies\":{\"r\":\"1\"}}",
        &[
            ("npm", "provides", "a", None, None, 1),
            ("npm", "requires", "r", Some("1"), Some("runtime"), 1),
            ("npm", "requires", "d", Some("1"), Some("dev"), 1),
            ("npm", "requires", "p", Some("1"), Some("runtime"), 1),
            ("npm", "requires", "o", Some("1"), Some("optional"), 1),
        ],
    ),
    (
        "{\"dependencies\":[],\"devDependencies\":\"x\",\"peerDependencies\":null}",
        &[],
    ),
    (
        "{\"dependencies\":{},\"name\":\"z\"}",
        &[("npm", "provides", "z", None, None, 1)],
    ),
    (
        "{\"dependencies\":{\"a\":\"1\"\n,\"b\"\n:\n\"2\"}}",
        &[
            ("npm", "requires", "a", Some("1"), Some("runtime"), 1),
            ("npm", "requires", "b", Some("2"), Some("runtime"), 2),
        ],
    ),
    (
        "{\"dependencies\":{\"version\":\"1\",\"name\":\"2\"},\"name\":\"top\",\"version\":\"9\"}",
        &[
            ("npm", "provides", "top", Some("9"), None, 1),
            ("npm", "requires", "name", Some("2"), Some("runtime"), 1),
            ("npm", "requires", "version", Some("1"), Some("runtime"), 1),
        ],
    ),
    (
        "{\"a\":{\"b\":{\"name\":\"deep\"}},\"dependencies\":{\"name\":\"1\"},\"name\":\"top\"}",
        &[
            ("npm", "provides", "top", None, None, 1),
            ("npm", "requires", "name", Some("1"), Some("runtime"), 1),
        ],
    ),
    ("{\"name\":\"a\",\"x\":\"\\x41\"}", &[]),
    ("{\"name\":\"a\",\"x\":\"\\u12\"}", &[]),
    ("{\"name\":\"a\",\"x\":\"\\\"}", &[]),
    (
        "{\"name\":\"\u{2003}a\u{2003}\"}",
        &[("npm", "provides", "a", None, None, 1)],
    ),
    (
        "{\"dependencies\":{\"a\":\"1\",\"a\":\"2\",\n\"a\":3}}",
        &[("npm", "requires", "a", None, Some("runtime"), 1)],
    ),
    (
        " \t\r\n{\"name\":\"a\"}\n\n",
        &[("npm", "provides", "a", None, None, 2)],
    ),
    ("{\"name\":\"a\"}\u{0}", &[]),
    ("{\"name\":\"a\",\"x\":\"\\ud800\\ud800\"}", &[]),
    ("{\"name\":\"a\",\"x\":\"\\uD83D\\uDE00\\uDE00\"}", &[]),
];

/// Texts and the rows the reference gives for them, taken from the reference binary.
const GO_CASES: [(&str, &[Row<'_>]); 31] = [
    (
        "module example.com/a\n\ngo 1.21\n\nrequire (\n\tgithub.com/x/y v1.2.3\n\tgithub.com/z/w v0.0.1 // indirect\n)\n",
        &[
            ("go", "provides", "example.com/a", None, None, 1),
            (
                "go",
                "requires",
                "github.com/x/y",
                Some("v1.2.3"),
                Some("runtime"),
                6,
            ),
            (
                "go",
                "requires",
                "github.com/z/w",
                Some("v0.0.1"),
                Some("runtime"),
                7,
            ),
        ],
    ),
    (
        "module \"example.com/q\"\nrequire github.com/a/b v1.0.0\nrequire github.com/c/d v2.0.0 // indirect\n",
        &[
            ("go", "provides", "example.com/q", None, None, 1),
            (
                "go",
                "requires",
                "github.com/a/b",
                Some("v1.0.0"),
                Some("runtime"),
                2,
            ),
            (
                "go",
                "requires",
                "github.com/c/d",
                Some("v2.0.0"),
                Some("runtime"),
                3,
            ),
        ],
    ),
    (
        "module example.com/a // comment\nrequire(\n\tgithub.com/x/y v1.2.3\n)\n",
        &[("go", "provides", "example.com/a", None, None, 1)],
    ),
    (
        "module example.com/a\nrequire ( // c\n\tgithub.com/x/y v1.2.3\n\tonlyone\n\n\t// c\n) // end\nrequire github.com/k/l v3\n",
        &[
            ("go", "provides", "example.com/a", None, None, 1),
            (
                "go",
                "requires",
                "github.com/x/y",
                Some("v1.2.3"),
                Some("runtime"),
                3,
            ),
            (
                "go",
                "requires",
                "github.com/k/l",
                Some("v3"),
                Some("runtime"),
                8,
            ),
        ],
    ),
    (
        "module (\n  example.com/a\n)\n",
        &[("go", "provides", "(", None, None, 1)],
    ),
    (
        "module example.com/a\r\nrequire (\r\n\tgithub.com/x/y v1.2.3\r\n)\r\n",
        &[
            ("go", "provides", "example.com/a", None, None, 1),
            (
                "go",
                "requires",
                "github.com/x/y",
                Some("v1.2.3"),
                Some("runtime"),
                3,
            ),
        ],
    ),
    (
        "module example.com/a\nrequire\u{a0}github.com/x/y\u{a0}v1\nrequire\u{3000}github.com/x/z\u{3000}v2\n",
        &[
            ("go", "provides", "example.com/a", None, None, 1),
            (
                "go",
                "requires",
                "github.com/x/y",
                Some("v1"),
                Some("runtime"),
                2,
            ),
            (
                "go",
                "requires",
                "github.com/x/z",
                Some("v2"),
                Some("runtime"),
                3,
            ),
        ],
    ),
    (
        "module example.com/a\nrequire github.com/a//b v1\nrequire http://x v2\n",
        &[("go", "provides", "example.com/a", None, None, 1)],
    ),
    (
        "module example.com/a\nrequire ( github.com/x/y v1\n github.com/q/r v2\n)\n",
        &[
            ("go", "provides", "example.com/a", None, None, 1),
            (
                "go",
                "requires",
                "github.com/q/r",
                Some("v2"),
                Some("runtime"),
                3,
            ),
        ],
    ),
    (
        "module example.com/a\nreplace (\n\tgithub.com/x/y => ../y\n\tgithub.com/x/z v1 => github.com/q/z v2\n)\nexclude github.com/e/e v1\nretract v1.0.0\ntoolchain go1.22\n",
        &[("go", "provides", "example.com/a", None, None, 1)],
    ),
    (
        "module example.com/a\nrequire github.com/only\nrequire\nmodule\n",
        &[("go", "provides", "example.com/a", None, None, 1)],
    ),
    (
        "module \"a b\"\nmodule \"\"x\"\"\nmodule \"\"\n",
        &[
            ("go", "provides", "a", None, None, 1),
            ("go", "provides", "x", None, None, 2),
        ],
    ),
    ("", &[]),
    (
        "\u{feff}module example.com/a\nrequire github.com/x/y v1\n",
        &[(
            "go",
            "requires",
            "github.com/x/y",
            Some("v1"),
            Some("runtime"),
            2,
        )],
    ),
    (
        "module example.com/a\nrequire (\n\tgithub.com/x/y v1.2.3\n",
        &[
            ("go", "provides", "example.com/a", None, None, 1),
            (
                "go",
                "requires",
                "github.com/x/y",
                Some("v1.2.3"),
                Some("runtime"),
                3,
            ),
        ],
    ),
    (
        "module example.com/a\nrequire (\n\tgithub.com/x/y v1\n)x\n\tgithub.com/x/z v2\n ) \n\tgithub.com/x/w v3\n",
        &[
            ("go", "provides", "example.com/a", None, None, 1),
            (
                "go",
                "requires",
                "github.com/x/y",
                Some("v1"),
                Some("runtime"),
                3,
            ),
        ],
    ),
    (
        "module example.com/a\nrequire\t(\n\tgithub.com/x/y v1\n\t)\nrequire github.com/after v9\n",
        &[
            ("go", "provides", "example.com/a", None, None, 1),
            (
                "go",
                "requires",
                "github.com/x/y",
                Some("v1"),
                Some("runtime"),
                3,
            ),
            (
                "go",
                "requires",
                "github.com/after",
                Some("v9"),
                Some("runtime"),
                5,
            ),
        ],
    ),
    (
        "module example.com/a\rrequire github.com/x/y v1\r",
        &[("go", "provides", "example.com/a", None, None, 1)],
    ),
    (
        "module example.com/a\u{c}require x v1\nrequire\u{b}github.com/x/y\u{c}v1\n",
        &[
            ("go", "provides", "example.com/a", None, None, 1),
            (
                "go",
                "requires",
                "github.com/x/y",
                Some("v1"),
                Some("runtime"),
                2,
            ),
        ],
    ),
    (
        "module example.com/a",
        &[("go", "provides", "example.com/a", None, None, 1)],
    ),
    (
        "module example.com/a\r",
        &[("go", "provides", "example.com/a", None, None, 1)],
    ),
    (
        "  module   example.com/a   \n\t require   github.com/x/y    v1.2.3   extra words\n",
        &[
            ("go", "provides", "example.com/a", None, None, 1),
            (
                "go",
                "requires",
                "github.com/x/y",
                Some("v1.2.3"),
                Some("runtime"),
                2,
            ),
        ],
    ),
    (
        "// module commented\n/module x\nmodule x/ /y\nmodule y // z // w\n",
        &[
            ("go", "provides", "x/", None, None, 3),
            ("go", "provides", "y", None, None, 4),
        ],
    ),
    (
        "module a\nmodule b\nrequire (\n) \nrequire (\nmodule c\nrequire d v1\n)\n",
        &[
            ("go", "provides", "a", None, None, 1),
            ("go", "provides", "b", None, None, 2),
            ("go", "requires", "module", Some("c"), Some("runtime"), 6),
            ("go", "requires", "require", Some("d"), Some("runtime"), 7),
        ],
    ),
    (
        "Module a\nREQUIRE b v1\nrequire( b v1 )\nrequire (b v1)\n",
        &[("go", "requires", "(b", Some("v1)"), Some("runtime"), 4)],
    ),
    (
        "module a\nrequire b v1; require c v2\nrequire \"d\" \"v3\"\n",
        &[
            ("go", "provides", "a", None, None, 1),
            ("go", "requires", "b", Some("v1;"), Some("runtime"), 2),
            (
                "go",
                "requires",
                "\"d\"",
                Some("\"v3\""),
                Some("runtime"),
                3,
            ),
        ],
    ),
    (
        "\n\n\nmodule a\n\n\nrequire b v1\n",
        &[
            ("go", "provides", "a", None, None, 4),
            ("go", "requires", "b", Some("v1"), Some("runtime"), 7),
        ],
    ),
    (
        "module\ta\nrequire b\tv1\n",
        &[
            ("go", "provides", "a", None, None, 1),
            ("go", "requires", "b", Some("v1"), Some("runtime"), 2),
        ],
    ),
    (
        "module a\nrequire (\n\tb v1 // indirect\n\t//c v2\n\td/ /e v3\n)\n",
        &[
            ("go", "provides", "a", None, None, 1),
            ("go", "requires", "b", Some("v1"), Some("runtime"), 3),
            ("go", "requires", "d/", Some("/e"), Some("runtime"), 5),
        ],
    ),
    (
        "module a/\nrequire b / v1\nrequire c /\n",
        &[
            ("go", "provides", "a/", None, None, 1),
            ("go", "requires", "b", Some("/"), Some("runtime"), 2),
            ("go", "requires", "c", Some("/"), Some("runtime"), 3),
        ],
    ),
    (
        "module a\nrequire b v1 /\n/ require c v2\n",
        &[
            ("go", "provides", "a", None, None, 1),
            ("go", "requires", "b", Some("v1"), Some("runtime"), 2),
        ],
    ),
];
