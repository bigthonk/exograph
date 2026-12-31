//! C: the reference's own case, sources with errors, and input meant to break the
//! scanner.

use super::odd::checked;
use super::{check_invariants, extract_ok, refs, syms};

const SAMPLE_C: &str = include_str!("fixtures/sample.c");

/// The reference's `c` test (`src/syntax/extract_tests.rs`), row for row.
#[test]
fn the_reference_fixture() {
    let x = extract_ok("c", SAMPLE_C);
    assert!(!x.partial);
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
}

#[test]
fn syntax_errors_keep_what_was_read() {
    let cases = [
        ("int ok(void) { return 1; }\nint broken(int a, {\n", "ok"),
        (
            "int ok(void);\nchar *s = \"never closed\nint after(void);\n",
            "ok",
        ),
        ("int ok(void);\n/* never closed\nint lost(void);\n", "ok"),
        ("int ok(void);\n}}}\n)\n]\nint after(void);\n", "after"),
        ("struct ok { int a; };\nstruct broken { int b\n", "ok.a"),
        (
            "#define OK 1\n#if A\nvoid p(void) {\n#else\nvoid q(void) {\n#endif\n}\n",
            "OK",
        ),
        ("int ok(void);\n#define BAD(\nint after(void);\n", "after"),
        (
            "EXPORT int ok(void);\nstatic void *CDECL named(int a) { return 0; }\n",
            "named",
        ),
        ("enum e { A, M(B, C), D };\n", "e.B"),
        ("int ok(void) { for_each(x) { g(); } }\n", "ok"),
    ];
    for (source, kept) in cases {
        let x = match checked("c", source, source.as_bytes()) {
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
        "f(",
        "(T)(",
        "sizeof(",
        "int (*",
        "struct s { ",
        "x = { ",
        "a ? ",
        "if (x) {",
        "for (;;) ",
        "(a)",
        "*",
        "#if A\n",
        "int f(int (",
        "typedef int (*(",
        "enum { A = (",
        "case 1: ",
        "else ",
        "M(a, { ",
        "({ ",
        "_Generic(x, T: ",
        "a.b->c(",
        "\"s\" ",
    ] {
        let mut deep = String::from("void f(void) { x = ");
        for round in 0..3000 {
            deep.push_str(open);
            if round % 10 == 9 {
                deep.push('\n');
            }
        }
        let _ = checked("c", open, deep.as_bytes());
    }
    let mut wide = String::from("struct wide {\n");
    for i in 0..5000 {
        wide.push_str(&format!("  T{i} f{i};\n"));
    }
    wide.push_str("};\n");
    for i in 0..5000 {
        wide.push_str(&format!(
            "#define M{i}(x) g{i}(x)\nint v{i} = (T{i})h{i}(1);\n"
        ));
    }
    let x = extract_ok("c", &wide);
    assert!(!x.partial);
    assert_eq!(x.syms.len(), 15001);
    assert_eq!(x.refs.len(), 15000);
}

#[test]
fn odd_input_is_read_through() {
    for source in [
        "struct",
        "struct s",
        "struct s {",
        "struct s { int",
        "struct s { int a",
        "struct s { int a :",
        "union",
        "enum",
        "enum e",
        "enum e {",
        "enum e { A",
        "enum e { A =",
        "enum e { A,",
        "enum e :",
        "typedef",
        "typedef int",
        "typedef struct",
        "typedef struct {",
        "typedef int (*",
        "typedef int (*f)(",
        "int",
        "int x",
        "int x =",
        "int x = {",
        "int x[",
        "int f(",
        "int f(int",
        "int f(int a,",
        "int f(void)",
        "int f(void) {",
        "int f(a, b) int a;",
        "static",
        "extern",
        "extern \"C\"",
        "extern \"C\" {",
        "#",
        "#define",
        "#define X",
        "#define X(",
        "#define X(a",
        "#define X(a) \\",
        "#include",
        "#include <",
        "#include \"",
        "#if",
        "#if X(",
        "#ifdef",
        "#else",
        "#endif",
        "#elif",
        "# ",
        "#define A /* x",
        "#define A 1 \\\n",
        "__attribute__",
        "__attribute__((",
        "int x __attribute__((a));",
        "(",
        "(T)",
        "(T)(",
        "(a)(b)",
        "sizeof",
        "sizeof(",
        "sizeof(a)-",
        "_Generic(",
        "_Generic(x,",
        "offsetof(",
        "offsetof(T,",
        "a.",
        "a->",
        "a->b(",
        "f(",
        "f(\"",
        "f('",
        "\"a\" b(",
        "L\"",
        "u8'",
        "0x",
        "1e+",
        "1'0",
        ".5",
        "x ? y :",
        "case",
        "case 1",
        "default",
        "goto",
        "label:",
        "else",
        "else x",
        "do",
        "while (",
        "for (",
        "for (int",
        "for (T i",
        "if (x) (y)z",
        "return (",
        "{",
        "}",
        ")",
        "]",
        "{{{",
        "}}}",
        "*",
        "* *",
        "&",
        "a *",
        "a * b",
        "a * b =",
        "a b",
        "a b c",
        "a b c d",
        "a(b) c",
        "a(b) *c",
        "A B C;",
        "MACRO(x)",
        "MACRO(x) {",
        "MACRO(a, b) {",
        "X(a) Y(b) Z(c)",
        "int (",
        "int (*",
        "int (*)(",
        "int ((((",
        "void f(int (*)(",
        "void (*f(int))(",
        "struct { struct { struct {",
        "enum { enum {",
        "\\",
        "\\\n",
        "a \\\n b",
        "//",
        "// \\\n more",
        "/*",
        "/* *",
        "/**/",
        "'",
        "\"",
        "'\\",
        "\"\\",
        "﻿",
        "﻿// c\nint a;",
        "﻿int a;",
        "int é;",
        "int a\r\n;",
        "#define A\r\n",
        "#define A \r\nint b;",
        "#include \"a.h\" ",
        "??=",
        "$x",
        "int $;",
        "@",
        "`",
        "int a = 'ab';",
        "__extension__",
        "__extension__ (",
        "_Atomic(",
        "_Atomic(int) x;",
        "alignas(",
        "__declspec(",
        "asm(",
        "__asm__ volatile (",
        "va_arg(ap, int *)",
        "f(a, ==, b)",
        "f(const",
        "if (a)\n#endif\n",
        "else\n#if\n",
        "#if 1\n#if 2\n#endif",
        "#endif\n#endif\n#else\n",
    ] {
        let x = checked("c", source, source.as_bytes());
        if let Some(x) = x {
            check_invariants(source, source.as_bytes(), &x);
        }
    }
}

/// Small sources with what the reference stores for each: whether it parsed with
/// errors, and how many symbols and references it found (the rows themselves were
/// compared when the cases were collected).
#[test]
fn readings_of_the_grammar() {
    let cases: [(&str, bool, usize, usize); 130] = [
        ("EXPORT int f(void);\n", true, 1, 1),
        ("EXPORT int f(void) { return 1; }\n", true, 1, 1),
        ("FOO(x);\nint y;\n", false, 1, 1),
        ("void f(void) NOEX { g(); }\n", false, 1, 1),
        (
            "int f(void) __attribute__((format(printf, 1, 2)));\n",
            false,
            1,
            1,
        ),
        (
            "__attribute__((unused)) static int f(void) { return 0; }\n",
            false,
            1,
            0,
        ),
        (
            "#if FOO(1) && defined(BAR)\nint a;\n#elif defined BAZ\nint b;\n#else\nint c;\n#endif\n",
            false,
            3,
            1,
        ),
        ("/* doc */\n#define X 1\nint f(void);\n", false, 2, 0),
        ("/* doc */\n#ifdef X\nint f(void);\n#endif\n", false, 1, 0),
        (
            "#ifdef X\n/* doc */\nint f(void);\n/* d2 */\n#else\nint g(void);\n#endif\n",
            false,
            2,
            0,
        ),
        (
            "#define A 1 // trailing\n#define B 2 /* c */\n#define C(x) \\\n   ((x) + \\\n    1)\n#define D\n#define E(a, ...) f(a)\n# define F 3\n#undef F\n#pragma once\n#include MAC\n#include \"a/b.h\" // c\n#include <sys/x.h>\n#error nope\nint z;\n",
            false,
            7,
            2,
        ),
        (
            "/* doc */\ntypedef struct p { int x; } p_t, *pp;\n/* d2 */\nstatic struct q { int y; } v1, v2;\n/* d3 */\nstruct r { /* fx */ int x, y; /* fz */ int z; };\n/* d4 */\nenum e { /* da */ A, /* db */\n  B, C };\n/* d5 */\nint g1, g2;\n// l1\n\n// l2\nint h(void);\nint k(void); /* trailing */\nint m(void);\n",
            false,
            21,
            0,
        ),
        (
            "typedef int (*fn_t)(int a, T b);\ntypedef struct s s_t;\ntypedef enum { A1 } e_t;\ntypedef T arr_t[4], *ptr_t;\ntypedef void fv(int);\nextern int (*signal(int, void (*)(int)))(int);\nint (*fp)(void) = 0;\nint *(*get(void))[3];\nstatic int (*const tbl[])(int) = { f1 };\nextern \"C\" { int cf(void); }\nextern \"C\" int cg(void);\nint;\nstruct s;\n",
            false,
            13,
            4,
        ),
        (
            "void f(void) {\n    x = (a)-1;\n    x = (b)+1;\n    x = (c)-d;\n    x = (e)*1;\n    x = (g)&1;\n    x = (h) - 1;\n    x = (i)[1];\n    x = (j[3])k;\n    x = (l(m))n;\n    x = (o)(p)q;\n    x = (r)++s;\n    x = (t)--u;\n    x = (v)'c';\n    x = (w)NULL;\n    x = (y)true;\n}\n",
            false,
            1,
            10,
        ),
        ("X;\n", false, 0, 0),
        ("X Y;\n", false, 1, 1),
        ("TEST(a, b) { g(); }\n", true, 0, 2),
        ("FOO(x) { g(); }\n", false, 0, 2),
        ("static FOO(x) y;\n", false, 1, 1),
        (
            "void f(unsigned a, T, U u, const V, W *, X x[], Y (*)(Z), unsigned b c) {\n    unsigned d * e;\n    unsigned g, h;\n}\n",
            false,
            1,
            9,
        ),
        (
            "void f(void) {\n    x = sizeof(a[3]);\n    x = sizeof(b(c));\n    x = sizeof(d) + 1;\n    x = sizeof(e *);\n    x = sizeof g;\n    x = sizeof(struct s);\n    x = sizeof (h){1};\n    x = sizeof(i)(j);\n    x = sizeof(k const);\n    x = sizeof(l*)*2;\n}\n",
            false,
            1,
            7,
        ),
        ("#define X 1 /* c */ 2\nint a;\n", true, 1, 0),
        (
            "#define X 1 /* c\n  more */\n/* doc */\nint a;\n",
            false,
            2,
            0,
        ),
        ("int a;\n#define LAST 1\n", false, 2, 0),
        (
            "void f(void) {\n#define IN 1\n    g();\n#undef IN\n}\nstruct s {\n#define FLD 2\n    int a;\n#if X\n    int b;\n#endif\n};\nenum e {\n    A,\n#ifdef Y\n    B,\n#endif\n    C\n};\nint arr[] = {\n    1,\n#ifdef Z\n    2,\n#endif\n};\n",
            true,
            10,
            1,
        ),
        (
            "struct s { int a; } __attribute__((packed));\nstruct __attribute__((packed)) t { int b; };\ntypedef struct { int c; } __attribute__((aligned(8))) u_t;\n",
            false,
            6,
            1,
        ),
        (
            "void f(void) {\n    __typeof__(x) y = z;\n    a = va_arg(ap, T);\n}\n",
            false,
            1,
            2,
        ),
        (
            "void f(void) {\n    a = va_arg(ap, int);\n    g();\n}\n",
            false,
            1,
            2,
        ),
        (
            "void f(void) {\n    a = va_arg(ap, char *);\n    g();\n}\n",
            true,
            1,
            2,
        ),
        (
            "void f(void) {\n    switch (x) {\n    case A: a * b; break;\n    case (B): T c; g(); break;\n    default: h(); \n    }\n    x = p ? (b)c : (d)e;\n    lbl: T v;\n    if (q) T2 * w;\n    while (q) r(s);\n    do t(); while (u(v));\n    if (a) (b)c; else (d)e;\n}\n",
            false,
            1,
            12,
        ),
        (
            "enum e {\n    /* da */\n    A = 1 << 2,\n    // db\n    B = f(3),\n    C\n};\n",
            false,
            4,
            1,
        ),
        (
            "struct s {\n    T;\n    T2 a : 3, b;\n    int : 3;\n    T3 (*cb)(U u);\n    int fn(V);\n    struct in { int z; } m;\n    struct { int w; };\n    union { int q; } un;\n};\n",
            true,
            11,
            5,
        ),
        ("int k(a, b) { return g(a); }\n", false, 1, 3),
        ("void f(void) MAC(x) { g(); }\n", false, 1, 2),
        (
            "/* d0 */\nextern \"C\" {\n/* d1 */\nint cf(void);\n}\n/* d2 */\nextern \"C\" int cg(void);\n",
            false,
            2,
            0,
        ),
        (
            "void f(void) {\n    x = ({ a * b; g(x); });\n    M(a, { h(); T y; });\n    s = L\"x\" u8\"y\" \"a\\\nb\";\n    c = '\\'' + L'x';\n    z = (struct s){ .a = k(1) };\n    z = (T[]){ 1, 2 };\n    z = (T *){ 0 };\n}\n",
            false,
            1,
            9,
        ),
        (
            "__extension__ typedef long long ll_t;\nvoid f(void) { x = __extension__ (y)z; __extension__ T v; }\n",
            false,
            2,
            2,
        ),
        (
            "struct s {\n    int a;\n#if X\n    int b;\n#else\n    /* dc */\n    int c;\n#endif\n};\n",
            false,
            2,
            0,
        ),
        (
            "enum e {\n    A,\n#ifdef Y\n    B,\n#endif\n    C\n};\n",
            false,
            4,
            0,
        ),
        ("int a;\n#define LAST 1\n", false, 2, 0),
        (
            "void f(void) {\n#if X\n    g();\n#else\n    T v;\n#endif\n    x = sizeof(a)-1;\n    x = sizeof(b)*c;\n    x = (int)(d);\n    x = (T*)(e)(f);\n    x = (h)(i)*j;\n    x = (k)(l)(m)n;\n    x = (o)sizeof(p);\n    x = (q)-r;\n    x = -(s)t;\n    x = !(u)v;\n    w((y)z, (aa)(bb), (cc)*dd);\n    return (ee)(ff);\n}\n",
            false,
            1,
            11,
        ),
        ("int a = 1\n", true, 1, 0),
        ("struct s { int a; }\nint h(void);\n", true, 3, 0),
        (
            "#include \"x.h\"\n#  include <y.h>\n#include\"z.h\"\n#include <a b.h> /* c */\n#import \"obj.h\"\n#include_next <n.h>\nint f(void);\n",
            false,
            1,
            4,
        ),
        (
            "static const char *names[] = { \"a\", \"b\" };\nstatic struct s tbl[] = { { .name = \"x\", .fn = go }, { \"y\", stop } };\nint (*handlers[3])(int);\nchar *p, **q, r[3][4], (*s)[3];\nvoid (*signal2(int sig, void (*func)(int)))(int) { return 0; }\nT *alloc(void), x1, *x2;\nint f(void), g(int a);\n",
            false,
            13,
            2,
        ),
        (
            "const T f1(void);\nT const *f2(const struct s *restrict p);\nstatic inline unsigned long f3(void) { return 0; }\nunsigned f4(void);\nlong long unsigned f5(void);\nunsigned T f6(void);\n_Bool f7(void);\nstruct s f8(void) { }\nenum e f9(void);\nvoid f10(int n, int a[static n]);\nvoid f11(int, ...);\nvoid f12();\nT f13(a, b) T2 a; T3 b; { return a; }\n",
            false,
            13,
            10,
        ),
        (
            "#ifndef H\n#define H\n#ifdef __cplusplus\nextern \"C\" {\n#endif\n/* doc */\nint f(T a);\nstruct s { int x; };\n#define M 1\n/* d2 */\ntypedef struct { int y; } t_t;\n#ifdef __cplusplus\n}\n#endif\n#endif\n",
            true,
            7,
            1,
        ),
        ("#define X 1\n", false, 1, 0),
        ("#define X 1\nint a;\n#define Y\n", false, 3, 0),
        (
            "void f(void) {\n    if (a) {\n#ifdef X\n    } else if (b) {\n#endif\n        g();\n    }\n    h();\n}\nint k(void);\n",
            true,
            2,
            2,
        ),
        ("X (*b)(c);\n", false, 0, 1),
        ("X (*b)(c) = 0;\n", false, 0, 1),
        ("X (b);\n", false, 0, 1),
        ("X (b) = 1;\n", false, 0, 1),
        ("X (*b);\n", false, 0, 1),
        (
            "void f(void) { X (*b)(c) = 0; Y (d) = 1; Z (*e) = 2; }\n",
            false,
            1,
            3,
        ),
        (
            "typedef void (name_t)(int);\ntypedef void (*ptr_t)(int);\ntypedef int (arr_t)[3];\nint (var);\nvoid g(void (cb)(int), int (x), T (y));\n",
            false,
            5,
            6,
        ),
        ("void f(void) { x = sizeof(a)-1; }\n", false, 1, 0),
        ("void f(void) { x = (T)(sizeof(a)-1); }\n", false, 1, 2),
        ("void f(void) { x = y < (T)(sizeof(a)-1); }\n", false, 1, 2),
        ("void f(void) { x = (a)-1; }\n", false, 1, 0),
        ("void f(void) { x = (T)(b); }\n", false, 1, 0),
        ("void f(void) { g((a)-1); }\n", false, 1, 1),
        ("void f(void) { x = sizeof(a)+1; }\n", false, 1, 0),
        ("void f(void) { x = sizeof(a) - 1; }\n", false, 1, 0),
        (
            "void f(void) { if(len > sizeof(buf)-1) g(); }\n",
            false,
            1,
            1,
        ),
        ("void f(void) { x = (T)(sizeof(a) - 1); }\n", false, 1, 0),
        ("void f(void) { x = (T)(a - 1); }\n", false, 1, 0),
        ("void f(void) { x = (T)(a-1); }\n", false, 1, 0),
        ("void f(void) { x = (T)(-1); }\n", false, 1, 0),
        ("void f(void) { x = (T)(b)-1; }\n", false, 1, 0),
        ("void f(void) { x = (T)(b)+c; }\n", false, 1, 0),
        ("void f(void) { x = (T)(b) + c; }\n", false, 1, 0),
        ("void f(void) { x = (T)(sizeof(a)); }\n", false, 1, 0),
        ("void f(void) { x = (T)(sizeof(a)*2); }\n", false, 1, 0),
        ("void f(void) { x = (T)(b)*2; }\n", false, 1, 0),
        ("void f(void) { x = (T)(b), y = 2; }\n", false, 1, 0),
        ("void f(void) { x = (T)(b) ? 1 : 2; }\n", false, 1, 0),
        ("void f(void) { x = (T)(b)->c; }\n", false, 1, 0),
        ("void f(void) { x = (T)(b).c; }\n", false, 1, 0),
        ("void f(void) { x = (T)(b)[1]; }\n", false, 1, 0),
        ("void f(void) { x = y + (T)(b); }\n", false, 1, 0),
        ("void f(void) { x = y < (T)(b); }\n", false, 1, 0),
        ("void f(void) { x = (T)(b) < y; }\n", false, 1, 0),
        ("void f(void) { return (T)(b); }\n", false, 1, 0),
        ("void f(void) { g((T)(b)); }\n", false, 1, 1),
        ("void f(void) { x = (T)(b + 1); }\n", false, 1, 0),
        ("void f(void) { x = (T)(b, c); }\n", false, 1, 0),
        ("void f(void) { x = (T)(*b); }\n", false, 1, 0),
        ("void f(void) { x = (T)(&b); }\n", false, 1, 0),
        ("void f(void) { x = (T)(b->c); }\n", false, 1, 0),
        ("void f(void) { x = (T)(g(b)); }\n", false, 1, 1),
        ("void f(void) { x = (T)(1); }\n", false, 1, 0),
        ("void f(void) { x = (T)(\"s\"); }\n", false, 1, 0),
        ("void f(void) { x = (T)((U)b); }\n", false, 1, 1),
        (
            "void f(void) { x = (T)(sizeof(a)-1); y = (a)-1; z = sizeof(q)-1; }\n",
            false,
            1,
            2,
        ),
        ("void f(void) { x = (T)((a)-1); }\n", false, 1, 2),
        ("void f(void) { x = (T)(b-1); }\n", false, 1, 0),
        ("void f(void) { x = (T)(sizeof(a)+1); }\n", false, 1, 2),
        ("void f(void) { x = (T)(sizeof(a)-b); }\n", false, 1, 0),
        ("void f(void) { x = (T)(2*sizeof(a)-1); }\n", false, 1, 2),
        ("void f(void) { x = (T)(sizeof(a)-1+c); }\n", false, 1, 2),
        ("void f(void) { x = (T)(sizeof a-1); }\n", false, 1, 0),
        (
            "void f(void) { x = (T)(sizeof(struct s)-1); }\n",
            false,
            1,
            1,
        ),
        ("void f(void) { g(sizeof(a)-1); }\n", false, 1, 1),
        ("void f(void) { x = (int)(sizeof(a)-1); }\n", false, 1, 0),
        ("void f(void) { x = (T)(c, sizeof(a)-1); }\n", false, 1, 2),
        ("void f(void) { x = (T)(sizeof(a[0])-1); }\n", false, 1, 2),
        ("void f(void) { x = (T)(d(a)-1); }\n", false, 1, 1),
        ("void f(void) { x = (T)(sizeof(a) -1); }\n", false, 1, 2),
        ("void f(void) { x = (T*)(sizeof(a)-1); }\n", false, 1, 1),
        ("void f(void) { x = y[(T)(sizeof(a)-1)]; }\n", false, 1, 2),
        ("void f(void) { x = (T)(sizeof(a)-1) + 2; }\n", false, 1, 2),
        ("void f(void) { x = (T)(sizeof(a)-1u); }\n", false, 1, 2),
        (
            "void f(void) { x = (T)(sizeof(a)*sizeof(b)-1); }\n",
            false,
            1,
            2,
        ),
        ("void f(void) { x = (T)(sizeof(a)-1)-1; }\n", false, 1, 2),
        (
            "void f(void) { x = (int)(sizeof(a)-1) < (T)(sizeof(b)-1); }\n",
            false,
            1,
            2,
        ),
        ("void f(void) { x = (T)(c + sizeof(a)-1); }\n", false, 1, 2),
        (
            "void f(void) { x = (T)(sizeof(a)/sizeof(a[0])-1); }\n",
            false,
            1,
            2,
        ),
        ("void f(void) { x = (T)(sizeof(a)-1 > 2); }\n", false, 1, 2),
        ("void f(void) { x = (T)((sizeof(a)-1)); }\n", false, 1, 0),
        (
            "void f(void) { x = (T)(sizeof(a)-sizeof(b)); }\n",
            false,
            1,
            0,
        ),
        (
            "void f(void) { x = (T)(sizeof(a)+1); y = (T)(sizeof(a)-0x10); }\n",
            false,
            1,
            4,
        ),
        (
            "typedef void (__cdecl *sig_handler_t)(int);\nstruct sigaction {\n\tsig_handler_t sa_handler;\n};\n",
            false,
            2,
            1,
        ),
        (
            "struct r {\n\tenum {\n\t\tA = 0x3,\n#define NR 4\n\t} value_type;\n\tunion {\n\t\tunsigned char val1[3];\n\t} value;\n};\n",
            false,
            5,
            0,
        ),
        ("int a;\n#endif\n", false, 1, 0),
        ("#ifdef X\nint a;\n", true, 1, 0),
        ("int a;\n#else\nint b;\n#endif\n", false, 2, 0),
        ("#if X\nint a;\n#else\nint b;\n", true, 2, 0),
        ("enum e { A, M(B, C, 1), D };\n", true, 5, 0),
    ];
    for (source, partial, sym_count, ref_count) in cases {
        let x = extract_ok("c", source);
        assert_eq!(x.partial, partial, "{source}");
        assert_eq!(x.syms.len(), sym_count, "{source}: {:?}", syms(&x));
        assert_eq!(x.refs.len(), ref_count, "{source}: {:?}", refs(&x));
        check_invariants(source, source.as_bytes(), &x);
    }
}
