//! Facts and edges taken from the Rust reference: each constant is the `sym`, `ref` and
//! `dep` rows its extractor wrote for the files of one of its own tests
//! (`src/syntax/link.rs`, `src/syntax/query.rs`), and the `edge` rows its linker made of
//! them, shown as `from-path:line name -> to-path qname [kind resolver tier]` in the
//! order `st.path, r.line, r.start_byte, dt.path, s.local_id`. Written out by a copy of
//! the reference with a dump added to its test helper `shard`; not edited by hand.

/// `sym`: local_id, parent, kind, name, qname, start_line, end_line, start_byte,
/// end_byte, signature, doc_start, doc_end.
pub(crate) type FxSym = (
    u32,
    Option<u32>,
    &'static str,
    &'static str,
    &'static str,
    u32,
    u32,
    u32,
    u32,
    Option<&'static str>,
    Option<u32>,
    Option<u32>,
);
/// `ref`: local_id, kind, name, enclosing, line, start_byte, end_byte.
pub(crate) type FxRef = (u32, &'static str, &'static str, Option<u32>, u32, u32, u32);
/// `dep`: local_id, ecosystem, role, package, version, scope, line.
pub(crate) type FxDep = (
    u32,
    &'static str,
    &'static str,
    &'static str,
    Option<&'static str>,
    Option<&'static str>,
    Option<u32>,
);

pub(crate) struct Ff {
    pub(crate) path: &'static str,
    pub(crate) blob: u64,
    pub(crate) lang: Option<&'static str>,
    pub(crate) syms: &'static [FxSym],
    pub(crate) refs: &'static [FxRef],
    pub(crate) deps: &'static [FxDep],
}

pub(crate) struct Fx {
    pub(crate) files: &'static [Ff],
    pub(crate) edges: &'static [&'static str],
}

#[rustfmt::skip]
pub(crate) const A_RELINK_GIVES_THE_SAME_ROWS_WHATEVER_THE_IDS: Fx = Fx {
    files: &[
        Ff {
            path: "src/a.rs",
            blob: 1,
            lang: Some("rust"),
            syms: &[
                (0, None, "function", "a", "a", 1, 1, 0, 34, Some("pub fn a()"), None, None),
                (1, None, "function", "c", "c", 2, 2, 35, 44, Some("fn c()"), None, None),
            ],
            refs: &[
                (0, "call", "crate::b::b", Some(0), 1, 13, 24),
                (1, "call", "c", Some(0), 1, 28, 29),
            ],
            deps: &[],
        },
        Ff {
            path: "src/b.rs",
            blob: 2,
            lang: Some("rust"),
            syms: &[
                (0, None, "function", "b", "b", 1, 1, 0, 29, Some("pub fn b()"), None, None),
            ],
            refs: &[
                (0, "call", "super::a::a", Some(0), 1, 13, 24),
            ],
            deps: &[],
        },
        Ff {
            path: "src/lib.rs",
            blob: 3,
            lang: Some("rust"),
            syms: &[
                (0, None, "module", "a", "a", 1, 1, 0, 10, Some("pub mod a;"), None, None),
                (1, None, "module", "b", "b", 2, 2, 11, 21, Some("pub mod b;"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "x/one.py",
            blob: 4,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "dup", "dup", 1, 2, 0, 19, Some("def dup()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "y/one.py",
            blob: 4,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "dup", "dup", 1, 2, 0, 19, Some("def dup()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "z/use.py",
            blob: 5,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "run", "run", 1, 2, 0, 20, Some("def run()"), None, None),
            ],
            refs: &[
                (0, "call", "dup", Some(0), 2, 15, 18),
            ],
            deps: &[],
        },
    ],
    edges: &[
        "src/a.rs:1 crate::b::b -> src/b.rs b [call import 2]",
        "src/a.rs:1 c -> src/a.rs c [call unique-name 3]",
        "src/b.rs:1 super::a::a -> src/a.rs a [call import 2]",
        "z/use.py:2 dup -> x/one.py dup [call fuzzy 4]",
        "z/use.py:2 dup -> y/one.py dup [call fuzzy 4]",
    ],
};

#[rustfmt::skip]
pub(crate) const AN_EMPTY_TREE_AND_A_TREE_WITHOUT_SYMBOLS_LINK_TO_NOTHING: Fx = Fx {
    files: &[
        Ff {
            path: "README.md",
            blob: 1,
            lang: None,
            syms: &[],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "a.proto",
            blob: 2,
            lang: None,
            syms: &[],
            refs: &[
                (0, "import", "b.proto", None, 1, 7, 16),
            ],
            deps: &[],
        },
    ],
    edges: &[],
};

#[rustfmt::skip]
pub(crate) const C_INCLUDES_LEAD_TO_THE_HEADER: Fx = Fx {
    files: &[
        Ff {
            path: "ext/fast.c",
            blob: 1,
            lang: Some("c"),
            syms: &[
                (0, None, "function", "fast_total", "fast_total", 3, 5, 19, 85, Some("int fast_total(int cents, int units)"), None, None),
            ],
            refs: &[
                (0, "import", "fast.h", None, 1, 9, 17),
            ],
            deps: &[],
        },
        Ff {
            path: "ext/fast.h",
            blob: 2,
            lang: Some("c"),
            syms: &[
                (0, None, "macro", "FAST_H", "FAST_H", 2, 2, 15, 30, Some("#define FAST_H"), None, None),
                (1, None, "function", "fast_total", "fast_total", 3, 3, 30, 67, Some("int fast_total(int cents, int units);"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "src/main.c",
            blob: 3,
            lang: Some("c"),
            syms: &[
                (0, None, "function", "twice", "twice", 4, 4, 45, 86, Some("static int twice(int x)"), None, None),
                (1, None, "function", "main", "main", 6, 9, 88, 163, Some("int main(void)"), None, None),
            ],
            refs: &[
                (0, "import", "<stdio.h>", None, 1, 9, 18),
                (1, "import", "../ext/fast.h", None, 2, 28, 43),
                (2, "call", "printf", Some(1), 7, 109, 115),
                (3, "call", "twice", Some(1), 7, 122, 127),
                (4, "call", "fast_total", Some(1), 7, 128, 138),
            ],
            deps: &[],
        },
    ],
    edges: &[
        "src/main.c:7 twice -> src/main.c twice [call unique-name 3]",
        "src/main.c:7 fast_total -> ext/fast.h fast_total [call import 2]",
    ],
};

#[rustfmt::skip]
pub(crate) const CSHARP_NAMESPACES_AND_RUBY_REQUIRES: Fx = Fx {
    files: &[
        Ff {
            path: "Core/Client.cs",
            blob: 1,
            lang: Some("c_sharp"),
            syms: &[
                (0, None, "module", "Acme.Core", "Acme.Core", 1, 8, 0, 153, Some("namespace Acme.Core"), None, None),
                (1, Some(0), "class", "PricingClient", "Acme.Core.PricingClient", 3, 7, 26, 151, Some("public class PricingClient"), None, None),
                (2, Some(1), "method", "Price", "Acme.Core.PricingClient.Price", 5, 5, 67, 106, Some("public int Price()"), None, None),
                (3, Some(1), "method", "Round", "Acme.Core.PricingClient.Round", 6, 6, 115, 145, Some("int Round(int x)"), None, None),
            ],
            refs: &[
                (0, "call", "Round", Some(2), 5, 95, 100),
            ],
            deps: &[],
        },
        Ff {
            path: "Web/Program.cs",
            blob: 2,
            lang: Some("c_sharp"),
            syms: &[
                (0, None, "module", "Acme.Web", "Acme.Web", 2, 10, 17, 160, Some("namespace Acme.Web;"), None, None),
                (1, Some(0), "class", "Program", "Acme.Web.Program", 3, 10, 37, 159, Some("public class Program"), None, None),
                (2, Some(1), "method", "Main", "Acme.Web.Program.Main", 5, 9, 64, 157, Some("public static void Main()"), None, None),
            ],
            refs: &[
                (0, "import", "Acme.Core", None, 1, 0, 16),
                (1, "call", "PricingClient", Some(2), 7, 116, 129),
                (2, "call", "c.Price", Some(2), 8, 141, 148),
            ],
            deps: &[],
        },
        Ff {
            path: "app.rb",
            blob: 3,
            lang: Some("ruby"),
            syms: &[
                (0, None, "class", "Client", "Client", 2, 10, 30, 130, Some("class Client"), None, None),
                (1, Some(0), "method", "price", "Client.price", 3, 5, 45, 83, Some("def price"), None, None),
                (2, Some(0), "method", "total", "Client.total", 6, 9, 86, 126, Some("def total"), None, None),
            ],
            refs: &[
                (0, "import", "./lib/helper", None, 1, 17, 29),
                (1, "call", "Helper.round", Some(1), 4, 66, 71),
                (2, "call", "self.price", Some(2), 8, 115, 120),
            ],
            deps: &[],
        },
        Ff {
            path: "lib/helper.rb",
            blob: 4,
            lang: Some("ruby"),
            syms: &[
                (0, None, "module", "Helper", "Helper", 1, 5, 0, 49, Some("module Helper"), None, None),
                (1, Some(0), "method", "round", "Helper.round", 2, 4, 16, 45, Some("def self.round(x)"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
    ],
    edges: &[
        "Core/Client.cs:5 Round -> Core/Client.cs Acme.Core.PricingClient.Round [call unique-name 3]",
        "Web/Program.cs:7 PricingClient -> Core/Client.cs Acme.Core.PricingClient [call import 2]",
        "Web/Program.cs:8 c.Price -> Core/Client.cs Acme.Core.PricingClient.Price [call unique-name 3]",
        "app.rb:4 Helper.round -> lib/helper.rb Helper.round [call import 2]",
        "app.rb:8 self.price -> app.rb Client.price [call unique-name 3]",
    ],
};

#[rustfmt::skip]
pub(crate) const EXTRA_C_CALL_TREE: Fx = Fx {
    files: &[
        Ff {
            path: "parse.c",
            blob: 1,
            lang: Some("c"),
            syms: &[
                (0, None, "function", "new_item", "new_item", 3, 6, 20, 63, Some("static int new_item(void)"), None, None),
                (1, None, "function", "parse_with_length", "parse_with_length", 8, 11, 65, 173, Some("int parse_with_length(const char *text, int length, int strict)"), None, None),
                (2, None, "function", "parse_with_opts", "parse_with_opts", 13, 16, 175, 275, Some("int parse_with_opts(const char *text, int strict)"), None, None),
                (3, None, "function", "parse", "parse", 18, 21, 277, 345, Some("int parse(const char *text)"), None, None),
            ],
            refs: &[
                (0, "import", "parse.h", None, 1, 9, 18),
                (1, "call", "new_item", Some(1), 10, 142, 150),
                (2, "call", "parse_with_length", Some(2), 15, 238, 255),
                (3, "call", "parse_with_opts", Some(3), 20, 318, 333),
            ],
            deps: &[],
        },
        Ff {
            path: "parse.h",
            blob: 2,
            lang: Some("c"),
            syms: &[
                (0, None, "macro", "PARSE_H", "PARSE_H", 2, 2, 16, 32, Some("#define PARSE_H"), None, None),
                (1, None, "function", "parse", "parse", 3, 3, 32, 60, Some("int parse(const char *text);"), None, None),
                (2, None, "function", "parse_with_opts", "parse_with_opts", 4, 4, 61, 111, Some("int parse_with_opts(const char *text, int strict);"), None, None),
                (3, None, "function", "parse_with_length", "parse_with_length", 5, 5, 112, 176, Some("int parse_with_length(const char *text, int length, int strict);"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
    ],
    edges: &[
        "parse.c:10 new_item -> parse.c new_item [call unique-name 3]",
        "parse.c:15 parse_with_length -> parse.h parse_with_length [call import 2]",
        "parse.c:20 parse_with_opts -> parse.h parse_with_opts [call import 2]",
    ],
};

#[rustfmt::skip]
pub(crate) const EXTRA_TWO_CALLS_ON_ONE_LINE: Fx = Fx {
    files: &[
        Ff {
            path: "src/lib.rs",
            blob: 1,
            lang: Some("rust"),
            syms: &[
                (0, None, "function", "one", "one", 1, 3, 0, 25, Some("fn one() -> u32"), None, None),
                (1, None, "function", "other", "other", 5, 7, 27, 54, Some("fn other() -> u32"), None, None),
                (2, None, "function", "twice", "twice", 9, 11, 56, 105, Some("fn twice() -> u32"), None, None),
            ],
            refs: &[
                (0, "call", "one", Some(2), 10, 80, 83),
                (1, "call", "other", Some(2), 10, 88, 93),
                (2, "call", "one", Some(2), 10, 98, 101),
            ],
            deps: &[],
        },
    ],
    edges: &[
        "src/lib.rs:10 one -> src/lib.rs one [call unique-name 3]",
        "src/lib.rs:10 other -> src/lib.rs other [call unique-name 3]",
        "src/lib.rs:10 one -> src/lib.rs one [call unique-name 3]",
    ],
};

#[rustfmt::skip]
pub(crate) const GO_PACKAGES: Fx = Fx {
    files: &[
        Ff {
            path: "go.mod",
            blob: 1,
            lang: None,
            syms: &[],
            refs: &[],
            deps: &[
                (0, "go", "provides", "example.test/acme/svc", None, None, Some(1)),
            ],
        },
        Ff {
            path: "helper.go",
            blob: 2,
            lang: Some("go"),
            syms: &[
                (0, None, "module", "main", "main", 1, 1, 0, 12, Some("package main"), None, None),
                (1, None, "function", "helper", "helper", 3, 3, 14, 30, Some("func helper()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "internal/util/round.go",
            blob: 3,
            lang: Some("go"),
            syms: &[
                (0, None, "module", "util", "util", 1, 1, 0, 12, Some("package util"), None, None),
                (1, None, "function", "Round", "Round", 3, 3, 14, 48, Some("func Round(x int) int"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "main.go",
            blob: 4,
            lang: Some("go"),
            syms: &[
                (0, None, "module", "main", "main", 1, 1, 0, 12, Some("package main"), None, None),
                (1, None, "function", "main", "main", 9, 14, 105, 185, Some("func main()"), None, None),
            ],
            refs: &[
                (0, "import", "fmt", None, 4, 24, 29),
                (1, "import", "example.test/acme/svc/internal/util as u", None, 5, 31, 70),
                (2, "import", "example.test/acme/svc/store", None, 6, 72, 101),
                (3, "call", "fmt.Println", Some(1), 10, 120, 131),
                (4, "call", "u.Round", Some(1), 10, 132, 139),
                (5, "call", "store.Open", Some(1), 11, 150, 160),
                (6, "call", "s.Close", Some(1), 12, 164, 171),
                (7, "call", "helper", Some(1), 13, 175, 181),
            ],
            deps: &[],
        },
        Ff {
            path: "other/x.go",
            blob: 5,
            lang: Some("go"),
            syms: &[
                (0, None, "module", "other", "other", 1, 1, 0, 13, Some("package other"), None, None),
                (1, None, "function", "Round", "Round", 3, 3, 15, 30, Some("func Round()"), None, None),
                (2, None, "function", "Println", "Println", 4, 4, 31, 48, Some("func Println()"), None, None),
                (3, None, "function", "helper", "helper", 5, 5, 49, 65, Some("func helper()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "store/store.go",
            blob: 6,
            lang: Some("go"),
            syms: &[
                (0, None, "module", "store", "store", 1, 1, 0, 13, Some("package store"), None, None),
                (1, None, "struct", "Shard", "Shard", 3, 3, 15, 34, Some("type Shard struct"), None, None),
                (2, None, "function", "Open", "Open", 5, 5, 36, 74, Some("func Open() *Shard"), None, None),
                (3, Some(1), "method", "Close", "Shard.Close", 7, 7, 76, 102, Some("func (s *Shard) Close()"), None, None),
            ],
            refs: &[
                (0, "type", "Shard", Some(2), 5, 49, 54),
                (1, "type", "Shard", Some(2), 5, 65, 70),
                (2, "type", "Shard", Some(3), 7, 85, 90),
            ],
            deps: &[],
        },
    ],
    edges: &[
        "main.go:5 example.test/acme/svc/internal/util as u -> internal/util/round.go util [import import 2]",
        "main.go:6 example.test/acme/svc/store -> store/store.go store [import import 2]",
        "main.go:10 u.Round -> internal/util/round.go Round [call import 2]",
        "main.go:11 store.Open -> store/store.go Open [call import 2]",
        "main.go:12 s.Close -> store/store.go Shard.Close [call unique-name 3]",
        "main.go:13 helper -> helper.go helper [call unique-name 3]",
        "store/store.go:5 Shard -> store/store.go Shard [type unique-name 3]",
        "store/store.go:5 Shard -> store/store.go Shard [type unique-name 3]",
        "store/store.go:7 Shard -> store/store.go Shard [type unique-name 3]",
    ],
};

#[rustfmt::skip]
pub(crate) const IMPORTS_THAT_LEAD_NOWHERE_RESOLVE_TO_NOTHING: Fx = Fx {
    files: &[
        Ff {
            path: "E.java",
            blob: 1,
            lang: Some("java"),
            syms: &[
                (0, None, "class", "E", "E", 4, 4, 43, 79, Some("class E"), None, None),
                (1, Some(0), "method", "f", "E.f", 4, 4, 53, 77, Some("void f()"), None, None),
            ],
            refs: &[
                (0, "import", "a.*", None, 1, 0, 11),
                (1, "import", "b", None, 2, 12, 28),
                (2, "import", "c.d.E", None, 3, 29, 42),
                (3, "call", "g", Some(1), 4, 64, 65),
                (4, "call", "E.f", Some(1), 4, 71, 72),
            ],
            deps: &[],
        },
        Ff {
            path: "G.cs",
            blob: 2,
            lang: Some("c_sharp"),
            syms: &[
                (0, None, "module", "E", "E", 4, 5, 40, 90, Some("namespace E;"), None, None),
                (1, Some(0), "class", "G", "E.G", 5, 5, 53, 89, Some("class G"), None, None),
                (2, Some(1), "method", "F", "E.G.F", 5, 5, 63, 87, Some("void F()"), None, None),
            ],
            refs: &[
                (0, "import", "B as A", None, 1, 0, 12),
                (1, "import", "C.D", None, 2, 13, 30),
                (2, "import", "E", None, 3, 31, 39),
                (3, "call", "H", Some(2), 5, 74, 75),
                (4, "call", "A.I", Some(2), 5, 79, 82),
            ],
            deps: &[],
        },
        Ff {
            path: "a.rs",
            blob: 3,
            lang: Some("rust"),
            syms: &[
                (0, None, "function", "f", "f", 5, 5, 90, 152, Some("fn f()"), None, None),
            ],
            refs: &[
                (0, "import", "super::super::super::x::y", None, 1, 4, 29),
                (1, "import", "crate::*", None, 2, 35, 43),
                (2, "import", "self::a", None, 3, 59, 63),
                (3, "import", "self::a::b as c", None, 3, 65, 71),
                (4, "import", "::std::fmt", None, 4, 78, 88),
                (5, "call", "super::super::g", Some(0), 5, 99, 114),
                (6, "call", "crate::h", Some(0), 5, 118, 126),
                (7, "call", "self::a::i", Some(0), 5, 130, 140),
                (8, "call", "j", Some(0), 5, 144, 147),
            ],
            deps: &[],
        },
        Ff {
            path: "c.ts",
            blob: 4,
            lang: Some("typescript"),
            syms: &[
                (0, None, "function", "f", "f", 6, 6, 111, 151, Some("export function f()"), None, None),
            ],
            refs: &[
                (0, "import", "../../../../x#a", None, 1, 9, 10),
                (1, "import", ".#default as b", None, 2, 42, 43),
                (2, "import", "..#* as c", None, 3, 61, 67),
                (3, "import", "./c#*", None, 5, 104, 109),
                (4, "call", "a", Some(0), 6, 133, 134),
                (5, "call", "b", Some(0), 6, 138, 139),
                (6, "call", "c.d", Some(0), 6, 143, 146),
            ],
            deps: &[],
        },
        Ff {
            path: "d.go",
            blob: 5,
            lang: Some("go"),
            syms: &[
                (0, None, "module", "d", "d", 1, 1, 0, 9, Some("package d"), None, None),
                (1, None, "function", "f", "f", 9, 9, 45, 63, Some("func f()"), None, None),
            ],
            refs: &[
                (0, "import", "../.. as .", None, 5, 25, 34),
                (1, "import", "/ as x", None, 6, 36, 41),
                (2, "call", "x.Y", Some(1), 9, 56, 59),
            ],
            deps: &[],
        },
        Ff {
            path: "deep/b.py",
            blob: 6,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "f", "f", 6, 8, 69, 95, Some("def f()"), None, None),
            ],
            refs: &[
                (0, "import", ".......x", None, 1, 20, 21),
                (1, "import", ".*", None, 2, 22, 37),
                (2, "import", "..b", None, 3, 53, 54),
                (3, "import", "é.ü", None, 4, 62, 67),
                (4, "call", "x", Some(0), 7, 82, 83),
                (5, "call", "b.f", Some(0), 8, 90, 93),
            ],
            deps: &[],
        },
        Ff {
            path: "f.c",
            blob: 7,
            lang: Some("c"),
            syms: &[
                (0, None, "function", "f", "f", 5, 5, 66, 93, Some("int f(void)"), None, None),
            ],
            refs: &[
                (0, "import", "../../../../x.h", None, 1, 9, 26),
                (1, "import", "f.c", None, 2, 36, 41),
                (2, "import", "<>", None, 3, 51, 53),
                (3, "call", "g", Some(0), 5, 87, 88),
            ],
            deps: &[],
        },
        Ff {
            path: "h.rb",
            blob: 8,
            lang: Some("ruby"),
            syms: &[
                (0, None, "function", "f", "f", 5, 7, 72, 88, Some("def f"), None, None),
            ],
            refs: &[
                (0, "import", "../../..", None, 1, 17, 27),
                (1, "import", "./h", None, 2, 45, 48),
                (2, "import", "h", None, 4, 68, 71),
                (3, "call", "g", Some(0), 6, 80, 81),
            ],
            deps: &[],
        },
    ],
    edges: &[],
};

#[rustfmt::skip]
pub(crate) const JAVA_IMPORTS_AND_IMPLICIT_THIS: Fx = Fx {
    files: &[
        Ff {
            path: "src/main/java/com/acme/core/PricingClient.java",
            blob: 1,
            lang: Some("java"),
            syms: &[
                (0, None, "class", "PricingClient", "PricingClient", 2, 5, 23, 137, Some("public class PricingClient"), None, None),
                (1, Some(0), "method", "price", "PricingClient.price", 3, 3, 54, 102, Some("public int price(String id)"), None, None),
                (2, Some(0), "method", "round", "PricingClient.round", 4, 4, 105, 135, Some("int round(int x)"), None, None),
            ],
            refs: &[
                (0, "type", "String", Some(1), 3, 71, 77),
                (1, "call", "round", Some(1), 3, 91, 96),
            ],
            deps: &[],
        },
        Ff {
            path: "src/main/java/com/acme/core/Util.java",
            blob: 2,
            lang: Some("java"),
            syms: &[
                (0, None, "class", "Util", "Util", 2, 4, 23, 91, Some("public class Util"), None, None),
                (1, Some(0), "method", "round", "Util.round", 3, 3, 45, 89, Some("public static int round(int x)"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "src/main/java/com/acme/web/Controller.java",
            blob: 3,
            lang: Some("java"),
            syms: &[
                (0, None, "class", "Controller", "Controller", 5, 9, 121, 324, Some("public class Controller"), None, None),
                (1, Some(0), "field", "client", "Controller.client", 6, 6, 149, 206, Some("private final PricingClient client = new PricingClient();"), None, None),
                (2, Some(0), "method", "get", "Controller.get", 7, 7, 209, 293, Some("int get()"), None, None),
                (3, Some(0), "method", "helper", "Controller.helper", 8, 8, 296, 322, Some("int helper()"), None, None),
            ],
            refs: &[
                (0, "import", "com.acme.core.PricingClient", None, 2, 22, 57),
                (1, "import", "com.acme.core.Util.round", None, 3, 58, 97),
                (2, "import", "java.util.List", None, 4, 98, 120),
                (3, "type", "PricingClient", Some(0), 6, 163, 176),
                (4, "call", "PricingClient", Some(0), 6, 190, 203),
                (5, "type", "List", Some(2), 7, 221, 225),
                (6, "type", "String", Some(2), 7, 226, 232),
                (7, "call", "client.price", Some(2), 7, 258, 263),
                (8, "call", "round", Some(2), 7, 271, 276),
                (9, "call", "helper", Some(2), 7, 282, 288),
            ],
            deps: &[],
        },
    ],
    edges: &[
        "src/main/java/com/acme/core/PricingClient.java:3 round -> src/main/java/com/acme/core/PricingClient.java PricingClient.round [call unique-name 3]",
        "src/main/java/com/acme/web/Controller.java:2 com.acme.core.PricingClient -> src/main/java/com/acme/core/PricingClient.java PricingClient [import import 2]",
        "src/main/java/com/acme/web/Controller.java:3 com.acme.core.Util.round -> src/main/java/com/acme/core/Util.java Util.round [import import 2]",
        "src/main/java/com/acme/web/Controller.java:6 PricingClient -> src/main/java/com/acme/core/PricingClient.java PricingClient [type import 2]",
        "src/main/java/com/acme/web/Controller.java:6 PricingClient -> src/main/java/com/acme/core/PricingClient.java PricingClient [call import 2]",
        "src/main/java/com/acme/web/Controller.java:7 client.price -> src/main/java/com/acme/core/PricingClient.java PricingClient.price [call unique-name 3]",
        "src/main/java/com/acme/web/Controller.java:7 round -> src/main/java/com/acme/core/Util.java Util.round [call import 2]",
        "src/main/java/com/acme/web/Controller.java:7 helper -> src/main/java/com/acme/web/Controller.java Controller.helper [call unique-name 3]",
    ],
};

#[rustfmt::skip]
pub(crate) const JAVASCRIPT_AND_TYPESCRIPT_IMPORTS: Fx = Fx {
    files: &[
        Ff {
            path: "package.json",
            blob: 1,
            lang: None,
            syms: &[],
            refs: &[],
            deps: &[
                (0, "npm", "provides", "web", None, None, Some(1)),
            ],
        },
        Ff {
            path: "packages/client/package.json",
            blob: 2,
            lang: None,
            syms: &[],
            refs: &[],
            deps: &[
                (0, "npm", "provides", "@acme/pricing-client", None, None, Some(1)),
            ],
        },
        Ff {
            path: "packages/client/src/index.ts",
            blob: 3,
            lang: Some("typescript"),
            syms: &[
                (0, None, "function", "quote", "quote", 1, 1, 0, 56, Some("export function quote(sku: string): number"), None, None),
                (1, None, "interface", "Quote", "Quote", 2, 2, 57, 95, Some("export interface Quote"), None, None),
                (2, Some(1), "field", "sku", "Quote.sku", 2, 2, 82, 93, Some("sku: string"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "src/app.js",
            blob: 4,
            lang: Some("javascript"),
            syms: &[
                (0, None, "function", "main", "main", 3, 6, 77, 140, Some("function main()"), None, None),
            ],
            refs: &[
                (0, "import", "./quote#QuoteView", None, 1, 8, 17),
                (1, "import", "./util#get", None, 2, 50, 53),
                (2, "call", "get", Some(0), 4, 97, 100),
                (3, "call", "QuoteView", Some(0), 5, 117, 126),
                (4, "call", ".render", Some(0), 5, 129, 135),
            ],
            deps: &[],
        },
        Ff {
            path: "src/quote.ts",
            blob: 5,
            lang: Some("typescript"),
            syms: &[
                (0, None, "function", "showQuote", "showQuote", 6, 10, 156, 267, Some("export function showQuote(q: Quote): string"), None, None),
                (1, None, "class", "QuoteView", "QuoteView", 11, 14, 268, 371, Some("export class QuoteView"), None, None),
                (2, Some(1), "method", "render", "QuoteView.render", 12, 12, 295, 336, Some("render(): string"), None, None),
                (3, Some(1), "method", "label", "QuoteView.label", 13, 13, 339, 369, Some("label(): string"), None, None),
            ],
            refs: &[
                (0, "import", "@acme/pricing-client#quote", None, 1, 9, 14),
                (1, "import", "@acme/pricing-client#Quote", None, 1, 16, 21),
                (2, "import", "./util/fmt#fmt as format", None, 2, 62, 75),
                (3, "import", "./util#* as all", None, 3, 104, 112),
                (4, "import", "axios#default as axios", None, 4, 135, 140),
                (5, "type", "Quote", Some(0), 6, 185, 190),
                (6, "call", "axios.get", Some(0), 7, 204, 213),
                (7, "client_url", "/x", Some(0), 7, 214, 218),
                (8, "call", "all.fmt", Some(0), 8, 223, 230),
                (9, "call", "format", Some(0), 9, 244, 250),
                (10, "call", "quote", Some(0), 9, 251, 256),
                (11, "call", "this.label", Some(2), 12, 321, 331),
            ],
            deps: &[],
        },
        Ff {
            path: "src/util/fmt.ts",
            blob: 6,
            lang: Some("typescript"),
            syms: &[
                (0, None, "function", "fmt", "fmt", 1, 1, 0, 60, Some("export function fmt(n: number): string"), None, None),
            ],
            refs: &[
                (0, "call", "String", Some(0), 1, 48, 54),
            ],
            deps: &[],
        },
        Ff {
            path: "src/util/http.ts",
            blob: 7,
            lang: Some("typescript"),
            syms: &[
                (0, None, "function", "get", "get", 1, 1, 0, 30, Some("export function get(): void"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "src/util/index.ts",
            blob: 8,
            lang: Some("typescript"),
            syms: &[],
            refs: &[
                (0, "import", "./fmt#*", None, 1, 14, 21),
                (1, "import", "./http#get", None, 2, 32, 35),
            ],
            deps: &[],
        },
    ],
    edges: &[
        "src/app.js:1 ./quote#QuoteView -> src/quote.ts QuoteView [import import 2]",
        "src/app.js:2 ./util#get -> src/util/http.ts get [import import 2]",
        "src/app.js:4 get -> src/util/http.ts get [call import 2]",
        "src/app.js:5 QuoteView -> src/quote.ts QuoteView [call import 2]",
        "src/app.js:5 .render -> src/quote.ts QuoteView.render [call unique-name 3]",
        "src/quote.ts:1 @acme/pricing-client#quote -> packages/client/src/index.ts quote [import import 2]",
        "src/quote.ts:1 @acme/pricing-client#Quote -> packages/client/src/index.ts Quote [import import 2]",
        "src/quote.ts:2 ./util/fmt#fmt as format -> src/util/fmt.ts fmt [import import 2]",
        "src/quote.ts:6 Quote -> packages/client/src/index.ts Quote [type import 2]",
        "src/quote.ts:8 all.fmt -> src/util/fmt.ts fmt [call import 2]",
        "src/quote.ts:9 format -> src/util/fmt.ts fmt [call import 2]",
        "src/quote.ts:9 quote -> packages/client/src/index.ts quote [call import 2]",
        "src/quote.ts:12 this.label -> src/quote.ts QuoteView.label [call unique-name 3]",
        "src/util/index.ts:2 ./http#get -> src/util/http.ts get [import import 2]",
    ],
};

#[rustfmt::skip]
pub(crate) const LANGUAGES_DO_NOT_LINK_TO_EACH_OTHER: Fx = Fx {
    files: &[
        Ff {
            path: "a.py",
            blob: 1,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "run", "run", 1, 2, 0, 23, Some("def run()"), None, None),
            ],
            refs: &[
                (0, "call", "render", Some(0), 2, 15, 21),
            ],
            deps: &[],
        },
        Ff {
            path: "b.js",
            blob: 2,
            lang: Some("javascript"),
            syms: &[
                (0, None, "function", "render", "render", 1, 1, 0, 20, Some("function render()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "c.rb",
            blob: 3,
            lang: Some("ruby"),
            syms: &[
                (0, None, "function", "render", "render", 1, 1, 0, 15, Some("def render"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
    ],
    edges: &[],
};

#[rustfmt::skip]
pub(crate) const ONE_CONTENT_AT_TWO_PATHS_GIVES_EDGES_FROM_BOTH: Fx = Fx {
    files: &[
        Ff {
            path: "a/x.py",
            blob: 1,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "f", "f", 1, 2, 0, 16, Some("def f()"), None, None),
                (1, None, "function", "g", "g", 4, 5, 18, 35, Some("def g()"), None, None),
            ],
            refs: &[
                (0, "call", "g", Some(0), 2, 13, 14),
            ],
            deps: &[],
        },
        Ff {
            path: "b/x.py",
            blob: 1,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "f", "f", 1, 2, 0, 16, Some("def f()"), None, None),
                (1, None, "function", "g", "g", 4, 5, 18, 35, Some("def g()"), None, None),
            ],
            refs: &[
                (0, "call", "g", Some(0), 2, 13, 14),
            ],
            deps: &[],
        },
    ],
    edges: &[
        "a/x.py:2 g -> a/x.py g [call unique-name 3]",
        "b/x.py:2 g -> b/x.py g [call unique-name 3]",
    ],
};

#[rustfmt::skip]
pub(crate) const PYTHON_IMPORTS: Fx = Fx {
    files: &[
        Ff {
            path: "acme/__init__.py",
            blob: 1,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "quote", "quote", 1, 2, 0, 28, Some("def quote(sku)"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "acme/pricing/__init__.py",
            blob: 2,
            lang: Some("python"),
            syms: &[],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "acme/pricing/rates.py",
            blob: 3,
            lang: Some("python"),
            syms: &[
                (0, None, "class", "Rate", "Rate", 1, 5, 0, 96, Some("class Rate"), None, None),
                (1, Some(0), "method", "apply", "Rate.apply", 2, 3, 16, 59, Some("def apply(self)"), None, None),
                (2, Some(0), "method", "base", "Rate.base", 4, 5, 64, 96, Some("def base(self)"), None, None),
                (3, None, "function", "lookup", "lookup", 7, 8, 98, 129, Some("def lookup()"), None, None),
            ],
            refs: &[
                (0, "call", "self.base", Some(1), 3, 48, 57),
                (1, "call", "Rate", Some(3), 8, 123, 127),
            ],
            deps: &[],
        },
        Ff {
            path: "acme/report.py",
            blob: 4,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "report", "report", 8, 15, 160, 320, Some("def report()"), None, None),
            ],
            refs: &[
                (0, "import", "os", None, 1, 7, 9),
                (1, "import", "acme.pricing.rates", None, 2, 17, 35),
                (2, "import", "acme.quote", None, 3, 53, 58),
                (3, "import", "acme.pricing.rates as r", None, 4, 84, 94),
                (4, "import", ".pricing.rates.Rate", None, 5, 122, 126),
                (5, "import", ".pricing.rates.lookup as find", None, 5, 128, 142),
                (6, "import", "requests", None, 6, 150, 158),
                (7, "call", "quote", Some(0), 9, 178, 183),
                (8, "call", "r.lookup", Some(0), 10, 191, 199),
                (9, "call", "find", Some(0), 11, 206, 210),
                (10, "call", "acme.pricing.rates.lookup", Some(0), 12, 217, 242),
                (11, "call", "os.path.join", Some(0), 13, 249, 261),
                (12, "call", "requests.get", Some(0), 14, 271, 283),
                (13, "client_url", "https://x.test", Some(0), 14, 284, 300),
                (14, "call", "Rate", Some(0), 15, 306, 310),
                (15, "call", ".apply", Some(0), 15, 313, 318),
            ],
            deps: &[],
        },
        Ff {
            path: "other/quote.py",
            blob: 5,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "quote", "quote", 1, 2, 0, 21, Some("def quote()"), None, None),
                (1, None, "function", "lookup", "lookup", 4, 5, 23, 45, Some("def lookup()"), None, None),
                (2, None, "function", "join", "join", 7, 8, 47, 67, Some("def join()"), None, None),
                (3, None, "function", "get", "get", 10, 11, 69, 88, Some("def get()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
    ],
    edges: &[
        "acme/pricing/rates.py:3 self.base -> acme/pricing/rates.py Rate.base [call unique-name 3]",
        "acme/pricing/rates.py:8 Rate -> acme/pricing/rates.py Rate [call unique-name 3]",
        "acme/report.py:3 acme.quote -> acme/__init__.py quote [import import 2]",
        "acme/report.py:5 .pricing.rates.Rate -> acme/pricing/rates.py Rate [import import 2]",
        "acme/report.py:5 .pricing.rates.lookup as find -> acme/pricing/rates.py lookup [import import 2]",
        "acme/report.py:9 quote -> acme/__init__.py quote [call import 2]",
        "acme/report.py:10 r.lookup -> acme/pricing/rates.py lookup [call import 2]",
        "acme/report.py:11 find -> acme/pricing/rates.py lookup [call import 2]",
        "acme/report.py:12 acme.pricing.rates.lookup -> acme/pricing/rates.py lookup [call import 2]",
        "acme/report.py:15 Rate -> acme/pricing/rates.py Rate [call import 2]",
        "acme/report.py:15 .apply -> acme/pricing/rates.py Rate.apply [call unique-name 3]",
    ],
};

#[rustfmt::skip]
pub(crate) const RUST_METHODS_RESOLVE_THROUGH_SELF_AND_TYPE_NAMES: Fx = Fx {
    files: &[
        Ff {
            path: "src/lib.rs",
            blob: 1,
            lang: Some("rust"),
            syms: &[
                (0, None, "struct", "Client", "Client", 1, 1, 0, 31, Some("pub struct Client"), None, None),
                (1, Some(0), "field", "base", "Client.base", 1, 1, 20, 29, Some("base: u32"), None, None),
                (2, Some(0), "method", "new", "Client.new", 3, 3, 50, 93, Some("pub fn new() -> Self"), None, None),
                (3, Some(0), "method", "price", "Client.price", 4, 4, 98, 141, Some("pub fn price(&self) -> u32"), None, None),
                (4, Some(0), "method", "round", "Client.round", 5, 5, 146, 189, Some("fn round(&self) -> u32"), None, None),
                (5, None, "struct", "Other", "Other", 7, 7, 192, 209, Some("pub struct Other;"), None, None),
                (6, Some(5), "method", "new", "Other.new", 9, 9, 227, 257, Some("pub fn new() -> Self"), None, None),
                (7, Some(5), "method", "round", "Other.round", 10, 10, 262, 290, Some("fn round(&self) -> u32"), None, None),
                (8, None, "function", "round", "round", 12, 12, 293, 322, Some("fn round(v: u32) -> u32"), None, None),
                (9, None, "function", "run", "run", 13, 13, 323, 408, Some("fn run(c: &Client) -> u32"), None, None),
                (10, None, "macro", "twice", "twice", 14, 14, 409, 456, Some("macro_rules! twice { ($e:expr) => { $e + $e } }"), None, None),
                (11, None, "function", "m", "m", 15, 15, 457, 491, Some("fn m() -> u32"), None, None),
            ],
            refs: &[
                (0, "type", "Client", None, 2, 37, 43),
                (1, "type", "Client", Some(2), 3, 73, 79),
                (2, "call", "self.round", Some(3), 4, 127, 137),
                (3, "call", "round", Some(4), 5, 171, 176),
                (4, "type", "Other", None, 8, 215, 220),
                (5, "type", "Client", Some(9), 13, 334, 340),
                (6, "call", "Other::new", Some(9), 13, 359, 369),
                (7, "call", "Client::new", Some(9), 13, 373, 384),
                (8, "call", ".price", Some(9), 13, 387, 392),
                (9, "call", "c.price", Some(9), 13, 397, 404),
                (10, "call", "twice!", Some(11), 15, 473, 478),
                (11, "call", "round", Some(11), 15, 480, 485),
            ],
            deps: &[],
        },
    ],
    edges: &[
        "src/lib.rs:2 Client -> src/lib.rs Client [type unique-name 3]",
        "src/lib.rs:3 Client -> src/lib.rs Client [type unique-name 3]",
        "src/lib.rs:4 self.round -> src/lib.rs Client.round [call unique-name 3]",
        "src/lib.rs:5 round -> src/lib.rs round [call unique-name 3]",
        "src/lib.rs:8 Other -> src/lib.rs Other [type unique-name 3]",
        "src/lib.rs:13 Client -> src/lib.rs Client [type unique-name 3]",
        "src/lib.rs:13 Other::new -> src/lib.rs Other.new [call unique-name 3]",
        "src/lib.rs:13 Client::new -> src/lib.rs Client.new [call unique-name 3]",
        "src/lib.rs:13 .price -> src/lib.rs Client.price [call unique-name 3]",
        "src/lib.rs:13 c.price -> src/lib.rs Client.price [call unique-name 3]",
        "src/lib.rs:15 twice! -> src/lib.rs twice [call unique-name 3]",
        "src/lib.rs:15 round -> src/lib.rs round [call unique-name 3]",
    ],
};

#[rustfmt::skip]
pub(crate) const RUST_USE_PATHS_ARE_FOLLOWED_TO_FILES: Fx = Fx {
    files: &[
        Ff {
            path: "Cargo.toml",
            blob: 1,
            lang: None,
            syms: &[],
            refs: &[],
            deps: &[
                (0, "cargo", "provides", "app", Some("0.1.0"), None, Some(2)),
            ],
        },
        Ff {
            path: "src/main.rs",
            blob: 2,
            lang: Some("rust"),
            syms: &[
                (0, None, "module", "util", "util", 1, 1, 0, 9, Some("mod util;"), None, None),
                (1, None, "module", "store", "store", 2, 2, 10, 20, Some("mod store;"), None, None),
                (2, None, "function", "main", "main", 8, 15, 121, 255, Some("fn main()"), None, None),
                (3, None, "function", "helper", "helper", 17, 17, 257, 271, Some("fn helper()"), None, None),
            ],
            refs: &[
                (0, "import", "crate::store::db::open", None, 3, 25, 47),
                (1, "import", "util::round as r", None, 4, 53, 69),
                (2, "import", "store::Shard", None, 5, 75, 87),
                (3, "import", "std::collections::HashMap", None, 6, 93, 118),
                (4, "type", "Shard", Some(2), 9, 144, 149),
                (5, "call", "open", Some(2), 9, 152, 156),
                (6, "call", "r", Some(2), 10, 164, 165),
                (7, "call", "util::round", Some(2), 11, 174, 185),
                (8, "call", "crate::store::db::open", Some(2), 12, 194, 216),
                (9, "call", "HashMap::new", Some(2), 13, 224, 236),
                (10, "call", "helper", Some(2), 14, 244, 250),
            ],
            deps: &[],
        },
        Ff {
            path: "src/store/db.rs",
            blob: 3,
            lang: Some("rust"),
            syms: &[
                (0, None, "function", "open", "open", 1, 1, 0, 46, Some("pub fn open() -> super::Shard"), None, None),
            ],
            refs: &[
                (0, "type", "super::Shard", Some(0), 1, 17, 29),
            ],
            deps: &[],
        },
        Ff {
            path: "src/store/mod.rs",
            blob: 4,
            lang: Some("rust"),
            syms: &[
                (0, None, "module", "db", "db", 1, 1, 0, 11, Some("pub mod db;"), None, None),
                (1, None, "struct", "Shard", "Shard", 2, 2, 12, 29, Some("pub struct Shard;"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "src/util.rs",
            blob: 5,
            lang: Some("rust"),
            syms: &[
                (0, None, "function", "round", "round", 1, 1, 0, 33, Some("pub fn round(x: u32) -> u32"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "tools/src/lib.rs",
            blob: 6,
            lang: Some("rust"),
            syms: &[
                (0, None, "function", "round", "round", 1, 1, 0, 17, Some("pub fn round()"), None, None),
                (1, None, "function", "open", "open", 2, 2, 18, 34, Some("pub fn open()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
    ],
    edges: &[
        "src/main.rs:3 crate::store::db::open -> src/store/db.rs open [import import 2]",
        "src/main.rs:4 util::round as r -> src/util.rs round [import import 2]",
        "src/main.rs:5 store::Shard -> src/store/mod.rs Shard [import import 2]",
        "src/main.rs:9 Shard -> src/store/mod.rs Shard [type import 2]",
        "src/main.rs:9 open -> src/store/db.rs open [call import 2]",
        "src/main.rs:10 r -> src/util.rs round [call import 2]",
        "src/main.rs:11 util::round -> src/util.rs round [call import 2]",
        "src/main.rs:12 crate::store::db::open -> src/store/db.rs open [call import 2]",
        "src/main.rs:14 helper -> src/main.rs helper [call unique-name 3]",
        "src/store/db.rs:1 super::Shard -> src/store/mod.rs Shard [type import 2]",
    ],
};

#[rustfmt::skip]
pub(crate) const SEVERAL_CANDIDATES_ARE_FUZZY_AND_CAPPED: Fx = Fx {
    files: &[
        Ff {
            path: "app/main.py",
            blob: 1,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "run", "run", 1, 2, 0, 23, Some("def run()"), None, None),
            ],
            refs: &[
                (0, "call", "handle", Some(0), 2, 15, 21),
            ],
            deps: &[],
        },
        Ff {
            path: "pkg00/a.py",
            blob: 2,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "handle", "handle", 1, 2, 0, 22, Some("def handle()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "pkg01/a.py",
            blob: 2,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "handle", "handle", 1, 2, 0, 22, Some("def handle()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "pkg02/a.py",
            blob: 2,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "handle", "handle", 1, 2, 0, 22, Some("def handle()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "pkg03/a.py",
            blob: 2,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "handle", "handle", 1, 2, 0, 22, Some("def handle()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "pkg04/a.py",
            blob: 2,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "handle", "handle", 1, 2, 0, 22, Some("def handle()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "pkg05/a.py",
            blob: 2,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "handle", "handle", 1, 2, 0, 22, Some("def handle()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "pkg06/a.py",
            blob: 2,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "handle", "handle", 1, 2, 0, 22, Some("def handle()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "pkg07/a.py",
            blob: 2,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "handle", "handle", 1, 2, 0, 22, Some("def handle()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "pkg08/a.py",
            blob: 2,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "handle", "handle", 1, 2, 0, 22, Some("def handle()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "pkg09/a.py",
            blob: 2,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "handle", "handle", 1, 2, 0, 22, Some("def handle()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "pkg10/a.py",
            blob: 2,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "handle", "handle", 1, 2, 0, 22, Some("def handle()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "pkg11/a.py",
            blob: 2,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "handle", "handle", 1, 2, 0, 22, Some("def handle()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
    ],
    edges: &[
        "app/main.py:2 handle -> pkg00/a.py handle [call fuzzy 4]",
        "app/main.py:2 handle -> pkg01/a.py handle [call fuzzy 4]",
        "app/main.py:2 handle -> pkg02/a.py handle [call fuzzy 4]",
        "app/main.py:2 handle -> pkg03/a.py handle [call fuzzy 4]",
        "app/main.py:2 handle -> pkg04/a.py handle [call fuzzy 4]",
        "app/main.py:2 handle -> pkg05/a.py handle [call fuzzy 4]",
        "app/main.py:2 handle -> pkg06/a.py handle [call fuzzy 4]",
        "app/main.py:2 handle -> pkg07/a.py handle [call fuzzy 4]",
    ],
};

#[rustfmt::skip]
pub(crate) const THE_SAME_FILE_AND_THE_SAME_DIRECTORY_DECIDE_BETWEEN_CANDIDATES: Fx = Fx {
    files: &[
        Ff {
            path: "a/one.py",
            blob: 1,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "helper", "helper", 1, 2, 0, 22, Some("def helper()"), None, None),
                (1, None, "function", "run", "run", 4, 5, 24, 47, Some("def run()"), None, None),
            ],
            refs: &[
                (0, "call", "helper", Some(1), 5, 39, 45),
            ],
            deps: &[],
        },
        Ff {
            path: "a/three.py",
            blob: 2,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "shared", "shared", 1, 2, 0, 22, Some("def shared()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "a/two.py",
            blob: 3,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "other", "other", 1, 2, 0, 25, Some("def other()"), None, None),
            ],
            refs: &[
                (0, "call", "shared", Some(0), 2, 17, 23),
            ],
            deps: &[],
        },
        Ff {
            path: "b/one.py",
            blob: 4,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "helper", "helper", 1, 2, 0, 22, Some("def helper()"), None, None),
                (1, None, "function", "shared", "shared", 4, 5, 24, 46, Some("def shared()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
    ],
    edges: &[
        "a/one.py:5 helper -> a/one.py helper [call unique-name 3]",
        "a/two.py:2 shared -> a/three.py shared [call unique-name 3]",
    ],
};

#[rustfmt::skip]
pub(crate) const QUERY_CALL_CYCLE: Fx = Fx {
    files: &[
        Ff {
            path: "a.py",
            blob: 1,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "ping", "ping", 1, 2, 0, 22, Some("def ping()"), None, None),
                (1, None, "function", "pong", "pong", 4, 5, 24, 46, Some("def pong()"), None, None),
            ],
            refs: &[
                (0, "call", "pong", Some(0), 2, 16, 20),
                (1, "call", "ping", Some(1), 5, 40, 44),
            ],
            deps: &[],
        },
    ],
    edges: &[
        "a.py:2 pong -> a.py pong [call unique-name 3]",
        "a.py:5 ping -> a.py ping [call unique-name 3]",
    ],
};

#[rustfmt::skip]
pub(crate) const QUERY_FILES: Fx = Fx {
    files: &[
        Ff {
            path: "Cargo.toml",
            blob: 1,
            lang: None,
            syms: &[],
            refs: &[],
            deps: &[
                (0, "cargo", "provides", "app", Some("0.1.0"), None, Some(2)),
            ],
        },
        Ff {
            path: "README.md",
            blob: 2,
            lang: None,
            syms: &[],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "api/pricing.proto",
            blob: 3,
            lang: None,
            syms: &[],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "src/main.rs",
            blob: 4,
            lang: Some("rust"),
            syms: &[
                (0, None, "module", "price", "price", 1, 1, 0, 10, Some("mod price;"), None, None),
                (1, None, "function", "main", "main", 4, 7, 31, 87, Some("fn main()"), None, None),
                (2, None, "function", "report", "report", 9, 12, 89, 158, Some("fn report(c: &Client)"), None, None),
                (3, None, "function", "audit", "audit", 14, 14, 160, 173, Some("fn audit()"), None, None),
            ],
            refs: &[
                (0, "import", "price::Client", None, 2, 15, 28),
                (1, "call", "Client::new", Some(1), 5, 55, 66),
                (2, "call", "report", Some(1), 6, 74, 80),
                (3, "type", "Client", Some(2), 9, 103, 109),
                (4, "call", "println!", Some(2), 10, 117, 124),
                (5, "call", ".price", Some(2), 10, 134, 139),
                (6, "call", "audit", Some(2), 11, 148, 153),
            ],
            deps: &[],
        },
        Ff {
            path: "src/price.rs",
            blob: 5,
            lang: Some("rust"),
            syms: &[
                (0, None, "struct", "Client", "Client", 2, 4, 14, 50, Some("pub struct Client"), Some(0), Some(13)),
                (1, Some(0), "field", "base", "Client.base", 3, 3, 38, 47, Some("base: u32"), None, None),
                (2, Some(0), "method", "new", "Client.new", 7, 9, 70, 125, Some("pub fn new() -> Self"), None, None),
                (3, Some(0), "method", "price", "Client.price", 12, 14, 150, 205, Some("pub fn price(&self) -> u32"), Some(131), Some(145)),
                (4, Some(0), "method", "round", "Client.round", 16, 18, 211, 259, Some("fn round(&self) -> u32"), None, None),
            ],
            refs: &[
                (0, "type", "Client", None, 6, 57, 63),
                (1, "type", "Client", Some(2), 8, 101, 107),
                (2, "call", "self.round", Some(3), 13, 187, 197),
            ],
            deps: &[],
        },
        Ff {
            path: "tools/__main__.py",
            blob: 6,
            lang: Some("python"),
            syms: &[
                (0, None, "function", "run", "run", 1, 2, 0, 19, Some("def run()"), None, None),
            ],
            refs: &[],
            deps: &[],
        },
        Ff {
            path: "web/bin/cli.js",
            blob: 7,
            lang: Some("javascript"),
            syms: &[
                (0, None, "function", "main", "main", 2, 2, 20, 38, Some("function main()"), None, None),
            ],
            refs: &[
                (0, "call", "main", None, 3, 39, 43),
            ],
            deps: &[],
        },
        Ff {
            path: "web/package.json",
            blob: 8,
            lang: None,
            syms: &[],
            refs: &[],
            deps: &[
                (0, "npm", "provides", "web", None, None, Some(1)),
            ],
        },
        Ff {
            path: "web/src/index.js",
            blob: 9,
            lang: Some("javascript"),
            syms: &[
                (0, None, "const", "app", "app", 2, 2, 36, 58, Some("const app = express();"), None, None),
                (1, None, "function", "show", "show", 4, 4, 92, 118, Some("function show(req, res)"), None, None),
            ],
            refs: &[
                (0, "import", "express#* as express", None, 1, 6, 13),
                (1, "call", "express", None, 2, 48, 55),
                (2, "call", "app.get", None, 3, 59, 66),
                (3, "route", "/v1/quotes/:id", None, 3, 67, 83),
            ],
            deps: &[],
        },
    ],
    edges: &[
        "src/main.rs:2 price::Client -> src/price.rs Client [import import 2]",
        "src/main.rs:5 Client::new -> src/price.rs Client.new [call import 2]",
        "src/main.rs:6 report -> src/main.rs report [call unique-name 3]",
        "src/main.rs:9 Client -> src/price.rs Client [type import 2]",
        "src/main.rs:10 .price -> src/price.rs Client.price [call unique-name 3]",
        "src/main.rs:11 audit -> src/main.rs audit [call unique-name 3]",
        "src/price.rs:6 Client -> src/price.rs Client [type unique-name 3]",
        "src/price.rs:8 Client -> src/price.rs Client [type unique-name 3]",
        "src/price.rs:13 self.round -> src/price.rs Client.round [call unique-name 3]",
        "web/bin/cli.js:3 main -> web/bin/cli.js main [call unique-name 3]",
    ],
};

/// Every fixture.
pub(crate) const ALL: &[(&str, &Fx)] = &[
    (
        "a_relink_gives_the_same_rows_whatever_the_ids",
        &A_RELINK_GIVES_THE_SAME_ROWS_WHATEVER_THE_IDS,
    ),
    (
        "an_empty_tree_and_a_tree_without_symbols_link_to_nothing",
        &AN_EMPTY_TREE_AND_A_TREE_WITHOUT_SYMBOLS_LINK_TO_NOTHING,
    ),
    (
        "c_includes_lead_to_the_header",
        &C_INCLUDES_LEAD_TO_THE_HEADER,
    ),
    (
        "csharp_namespaces_and_ruby_requires",
        &CSHARP_NAMESPACES_AND_RUBY_REQUIRES,
    ),
    ("extra_c_call_tree", &EXTRA_C_CALL_TREE),
    ("extra_two_calls_on_one_line", &EXTRA_TWO_CALLS_ON_ONE_LINE),
    ("go_packages", &GO_PACKAGES),
    (
        "imports_that_lead_nowhere_resolve_to_nothing",
        &IMPORTS_THAT_LEAD_NOWHERE_RESOLVE_TO_NOTHING,
    ),
    (
        "java_imports_and_implicit_this",
        &JAVA_IMPORTS_AND_IMPLICIT_THIS,
    ),
    (
        "javascript_and_typescript_imports",
        &JAVASCRIPT_AND_TYPESCRIPT_IMPORTS,
    ),
    (
        "languages_do_not_link_to_each_other",
        &LANGUAGES_DO_NOT_LINK_TO_EACH_OTHER,
    ),
    (
        "one_content_at_two_paths_gives_edges_from_both",
        &ONE_CONTENT_AT_TWO_PATHS_GIVES_EDGES_FROM_BOTH,
    ),
    ("python_imports", &PYTHON_IMPORTS),
    (
        "rust_methods_resolve_through_self_and_type_names",
        &RUST_METHODS_RESOLVE_THROUGH_SELF_AND_TYPE_NAMES,
    ),
    (
        "rust_use_paths_are_followed_to_files",
        &RUST_USE_PATHS_ARE_FOLLOWED_TO_FILES,
    ),
    (
        "several_candidates_are_fuzzy_and_capped",
        &SEVERAL_CANDIDATES_ARE_FUZZY_AND_CAPPED,
    ),
    (
        "the_same_file_and_the_same_directory_decide_between_candidates",
        &THE_SAME_FILE_AND_THE_SAME_DIRECTORY_DECIDE_BETWEEN_CANDIDATES,
    ),
    ("query_call_cycle", &QUERY_CALL_CYCLE),
    ("query_files", &QUERY_FILES),
];
