//! Tests: the reference's Rust and Python cases (`src/syntax/extract_tests.rs` at the
//! repository root), rows the reference itself wrote for the fixtures, and input meant
//! to break a scanner.
//!
//! `fixtures/sample.rs`, `fixtures/sample.py` and `fixtures/sample.go` are the
//! reference's own fixtures, as is `fixtures/sample.js`; `fixtures/edge.go`,
//! `fixtures/edge.js` and `fixtures/modules.js` were written for this crate.
//! `fixtures/edge.rs`, `fixtures/edge.py`, `fixtures/more.py`, `fixtures/lex.rs`,
//! `fixtures/lex.py` and `fixtures/splat.py` were written for this crate, one hard case
//! a line. Each has a `.syms.txt` and a `.refs.txt` beside it: the
//! `sym` and `ref` rows the reference stored for the file, read from its SQLite shard.

mod c;
mod cpp;
mod cs;
mod followup;
mod go;
mod iface;
mod java;
mod js;
mod manifest;
mod manifest_more;
mod odd;
mod python;
mod rb;
mod rust;
mod ts;
mod tsx;

use crate::{Extracted, MAX_NAME_BYTES, MAX_QNAME_BYTES, MAX_SIGNATURE_BYTES, Sym, extract};

pub(crate) const SAMPLE_RS: &str = include_str!("fixtures/sample.rs");
pub(crate) const SAMPLE_PY: &str = include_str!("fixtures/sample.py");
pub(crate) const SAMPLE_GO: &str = include_str!("fixtures/sample.go");
pub(crate) const SAMPLE_JS: &str = include_str!("fixtures/sample.js");
pub(crate) const SAMPLE_TS: &str = include_str!("fixtures/sample.ts");
pub(crate) const SAMPLE_TSX: &str = include_str!("fixtures/sample.tsx");

/// Each fixture: language, source, and the reference's `sym` and `ref` rows.
pub(crate) const FIXTURES: [(&str, &str, &str, &str); 41] = [
    (
        "rust",
        SAMPLE_RS,
        include_str!("fixtures/sample.rs.syms.txt"),
        include_str!("fixtures/sample.rs.refs.txt"),
    ),
    (
        "python",
        SAMPLE_PY,
        include_str!("fixtures/sample.py.syms.txt"),
        include_str!("fixtures/sample.py.refs.txt"),
    ),
    (
        "rust",
        include_str!("fixtures/edge.rs.txt"),
        include_str!("fixtures/edge.rs.syms.txt"),
        include_str!("fixtures/edge.rs.refs.txt"),
    ),
    (
        "python",
        include_str!("fixtures/edge.py"),
        include_str!("fixtures/edge.py.syms.txt"),
        include_str!("fixtures/edge.py.refs.txt"),
    ),
    (
        "rust",
        include_str!("fixtures/lex.rs.txt"),
        include_str!("fixtures/lex.rs.syms.txt"),
        include_str!("fixtures/lex.rs.refs.txt"),
    ),
    (
        "python",
        include_str!("fixtures/lex.py"),
        include_str!("fixtures/lex.py.syms.txt"),
        include_str!("fixtures/lex.py.refs.txt"),
    ),
    (
        "python",
        include_str!("fixtures/splat.py"),
        include_str!("fixtures/splat.py.syms.txt"),
        include_str!("fixtures/splat.py.refs.txt"),
    ),
    (
        "python",
        include_str!("fixtures/more.py"),
        include_str!("fixtures/more.py.syms.txt"),
        include_str!("fixtures/more.py.refs.txt"),
    ),
    (
        "rust",
        include_str!("fixtures/quirk.rs"),
        include_str!("fixtures/quirk.rs.syms.txt"),
        include_str!("fixtures/quirk.rs.refs.txt"),
    ),
    (
        "python",
        include_str!("fixtures/typestmt.py"),
        include_str!("fixtures/typestmt.py.syms.txt"),
        include_str!("fixtures/typestmt.py.refs.txt"),
    ),
    (
        "go",
        SAMPLE_GO,
        include_str!("fixtures/sample.go.syms.txt"),
        include_str!("fixtures/sample.go.refs.txt"),
    ),
    (
        "go",
        include_str!("fixtures/edge.go"),
        include_str!("fixtures/edge.go.syms.txt"),
        include_str!("fixtures/edge.go.refs.txt"),
    ),
    (
        "java",
        include_str!("fixtures/Sample.java"),
        include_str!("fixtures/Sample.java.syms.txt"),
        include_str!("fixtures/Sample.java.refs.txt"),
    ),
    (
        "java",
        include_str!("fixtures/Edge.java"),
        include_str!("fixtures/Edge.java.syms.txt"),
        include_str!("fixtures/Edge.java.refs.txt"),
    ),
    (
        "java",
        include_str!("fixtures/Patterns.java"),
        include_str!("fixtures/Patterns.java.syms.txt"),
        include_str!("fixtures/Patterns.java.refs.txt"),
    ),
    (
        "c_sharp",
        include_str!("fixtures/Sample.cs"),
        include_str!("fixtures/Sample.cs.syms.txt"),
        include_str!("fixtures/Sample.cs.refs.txt"),
    ),
    (
        "c_sharp",
        include_str!("fixtures/Edge.cs"),
        include_str!("fixtures/Edge.cs.syms.txt"),
        include_str!("fixtures/Edge.cs.refs.txt"),
    ),
    (
        "c_sharp",
        include_str!("fixtures/Shapes.cs"),
        include_str!("fixtures/Shapes.cs.syms.txt"),
        include_str!("fixtures/Shapes.cs.refs.txt"),
    ),
    (
        "c_sharp",
        include_str!("fixtures/Probe.cs"),
        include_str!("fixtures/Probe.cs.syms.txt"),
        include_str!("fixtures/Probe.cs.refs.txt"),
    ),
    (
        "c_sharp",
        include_str!("fixtures/Scoped.cs"),
        include_str!("fixtures/Scoped.cs.syms.txt"),
        include_str!("fixtures/Scoped.cs.refs.txt"),
    ),
    (
        "c_sharp",
        include_str!("fixtures/Directives.cs"),
        include_str!("fixtures/Directives.cs.syms.txt"),
        include_str!("fixtures/Directives.cs.refs.txt"),
    ),
    (
        "c",
        include_str!("fixtures/sample.c"),
        include_str!("fixtures/sample.c.syms.txt"),
        include_str!("fixtures/sample.c.refs.txt"),
    ),
    (
        "c",
        include_str!("fixtures/edge.c"),
        include_str!("fixtures/edge.c.syms.txt"),
        include_str!("fixtures/edge.c.refs.txt"),
    ),
    (
        "c",
        include_str!("fixtures/exprs.c"),
        include_str!("fixtures/exprs.c.syms.txt"),
        include_str!("fixtures/exprs.c.refs.txt"),
    ),
    (
        "c",
        include_str!("fixtures/preproc.h"),
        include_str!("fixtures/preproc.h.syms.txt"),
        include_str!("fixtures/preproc.h.refs.txt"),
    ),
    (
        "ruby",
        include_str!("fixtures/sample.rb"),
        include_str!("fixtures/sample.rb.syms.txt"),
        include_str!("fixtures/sample.rb.refs.txt"),
    ),
    (
        "ruby",
        include_str!("fixtures/edge.rb"),
        include_str!("fixtures/edge.rb.syms.txt"),
        include_str!("fixtures/edge.rb.refs.txt"),
    ),
    (
        "ruby",
        include_str!("fixtures/calls.rb"),
        include_str!("fixtures/calls.rb.syms.txt"),
        include_str!("fixtures/calls.rb.refs.txt"),
    ),
    (
        "ruby",
        include_str!("fixtures/strings.rb"),
        include_str!("fixtures/strings.rb.syms.txt"),
        include_str!("fixtures/strings.rb.refs.txt"),
    ),
    (
        "cpp",
        include_str!("fixtures/sample.cpp"),
        include_str!("fixtures/sample.cpp.syms.txt"),
        include_str!("fixtures/sample.cpp.refs.txt"),
    ),
    (
        "cpp",
        include_str!("fixtures/edge.cpp"),
        include_str!("fixtures/edge.cpp.syms.txt"),
        include_str!("fixtures/edge.cpp.refs.txt"),
    ),
    (
        "cpp",
        include_str!("fixtures/exprs.cpp"),
        include_str!("fixtures/exprs.cpp.syms.txt"),
        include_str!("fixtures/exprs.cpp.refs.txt"),
    ),
    (
        "cpp",
        include_str!("fixtures/modern.hpp"),
        include_str!("fixtures/modern.hpp.syms.txt"),
        include_str!("fixtures/modern.hpp.refs.txt"),
    ),
    (
        "javascript",
        SAMPLE_JS,
        include_str!("fixtures/sample.js.syms.txt"),
        include_str!("fixtures/sample.js.refs.txt"),
    ),
    (
        "typescript",
        SAMPLE_TS,
        include_str!("fixtures/sample.ts.syms.txt"),
        include_str!("fixtures/sample.ts.refs.txt"),
    ),
    (
        "typescript",
        include_str!("fixtures/edge.ts"),
        include_str!("fixtures/edge.ts.syms.txt"),
        include_str!("fixtures/edge.ts.refs.txt"),
    ),
    (
        "typescript",
        include_str!("fixtures/types.ts"),
        include_str!("fixtures/types.ts.syms.txt"),
        include_str!("fixtures/types.ts.refs.txt"),
    ),
    (
        "tsx",
        SAMPLE_TSX,
        include_str!("fixtures/sample.tsx.syms.txt"),
        include_str!("fixtures/sample.tsx.refs.txt"),
    ),
    (
        "tsx",
        include_str!("fixtures/edge.tsx"),
        include_str!("fixtures/edge.tsx.syms.txt"),
        include_str!("fixtures/edge.tsx.refs.txt"),
    ),
    (
        "javascript",
        include_str!("fixtures/edge.js"),
        include_str!("fixtures/edge.js.syms.txt"),
        include_str!("fixtures/edge.js.refs.txt"),
    ),
    (
        "javascript",
        include_str!("fixtures/modules.js"),
        include_str!("fixtures/modules.js.syms.txt"),
        include_str!("fixtures/modules.js.refs.txt"),
    ),
];

/// Rust the reference's grammar reads with an error, and the rows it recovers.
pub(crate) const PARTIAL_RS: (&str, &str, &str) = (
    include_str!("fixtures/partial.rs.txt"),
    include_str!("fixtures/partial.rs.syms.txt"),
    include_str!("fixtures/partial.rs.refs.txt"),
);

pub(crate) fn rust(source: &str) -> Extracted {
    match extract("rust", source.as_bytes()) {
        Ok(x) => x,
        Err(error) => panic!("rust: {error}"),
    }
}

pub(crate) fn go(source: &str) -> Extracted {
    match extract("go", source.as_bytes()) {
        Ok(x) => x,
        Err(error) => panic!("go: {error}"),
    }
}

pub(crate) fn javascript(source: &str) -> Extracted {
    match extract("javascript", source.as_bytes()) {
        Ok(x) => x,
        Err(error) => panic!("javascript: {error}"),
    }
}

pub(crate) fn typescript(source: &str) -> Extracted {
    match extract("typescript", source.as_bytes()) {
        Ok(x) => x,
        Err(error) => panic!("typescript: {error}"),
    }
}

pub(crate) fn tsx(source: &str) -> Extracted {
    match extract("tsx", source.as_bytes()) {
        Ok(x) => x,
        Err(error) => panic!("tsx: {error}"),
    }
}

pub(crate) fn extract_ok(language: &str, source: &str) -> Extracted {
    match extract(language, source.as_bytes()) {
        Ok(x) => x,
        Err(error) => panic!("{language}: {error}"),
    }
}

pub(crate) fn python(source: &str) -> Extracted {
    match extract("python", source.as_bytes()) {
        Ok(x) => x,
        Err(error) => panic!("python: {error}"),
    }
}

/// `kind qname first-last` and, when it has one, ` < parent's qname`.
pub(crate) fn syms(x: &Extracted) -> Vec<String> {
    let mut out = Vec::new();
    for s in &x.syms {
        let mut line = format!(
            "{} {} {}-{}",
            s.kind.as_str(),
            s.qname,
            s.start_line,
            s.end_line
        );
        if let Some(parent) = s.parent {
            line.push_str(" < ");
            line.push_str(&x.syms[parent as usize].qname);
        }
        out.push(line);
    }
    out
}

/// `kind name @line in enclosing-qname`, `-` for none.
pub(crate) fn refs(x: &Extracted) -> Vec<String> {
    let mut out = Vec::new();
    for r in &x.refs {
        let enclosing = match r.enclosing {
            Some(id) => x.syms[id as usize].qname.as_str(),
            None => "-",
        };
        out.push(format!(
            "{} {} @{} in {enclosing}",
            r.kind.as_str(),
            r.name,
            r.line
        ));
    }
    out
}

pub(crate) fn sym<'a>(x: &'a Extracted, qname: &str) -> &'a Sym {
    for s in &x.syms {
        if s.qname == qname {
            return s;
        }
    }
    panic!("no symbol {qname}");
}

pub(crate) fn doc<'a>(source: &'a str, x: &Extracted, qname: &str) -> Option<&'a str> {
    match sym(x, qname).doc {
        Some((start, end)) => Some(&source[start as usize..end as usize]),
        None => None,
    }
}

fn dash(value: Option<u32>) -> String {
    match value {
        Some(value) => value.to_string(),
        None => String::from("-"),
    }
}

/// The `sym` rows as the fixtures' `.syms.txt` have them:
/// `local_id|parent|kind|qname|lines|bytes|doc|signature`.
pub(crate) fn sym_rows(x: &Extracted) -> Vec<String> {
    let mut out = Vec::new();
    for (id, s) in x.syms.iter().enumerate() {
        let doc = match s.doc {
            Some((start, end)) => format!("{start}..{end}"),
            None => String::from("-"),
        };
        let signature = match &s.signature {
            Some(signature) => signature.as_str(),
            None => "-",
        };
        out.push(format!(
            "{id}|{}|{}|{}|{}-{}|{}..{}|{doc}|{signature}",
            dash(s.parent),
            s.kind.as_str(),
            s.qname,
            s.start_line,
            s.end_line,
            s.start_byte,
            s.end_byte
        ));
    }
    out
}

/// The `ref` rows as the fixtures' `.refs.txt` have them:
/// `kind|name|enclosing|line|bytes`.
pub(crate) fn ref_rows(x: &Extracted) -> Vec<String> {
    let mut out = Vec::new();
    for r in &x.refs {
        out.push(format!(
            "{}|{}|{}|{}|{}..{}",
            r.kind.as_str(),
            r.name,
            dash(r.enclosing),
            r.line,
            r.start_byte,
            r.end_byte
        ));
    }
    out
}

pub(crate) fn lines(text: &str) -> Vec<String> {
    let mut out = Vec::new();
    for line in text.split('\n') {
        if !line.is_empty() {
            out.push(String::from(line));
        }
    }
    out
}

/// Spans lie inside the file, on character boundaries, and agree with their lines,
/// parents and enclosing symbols; names are the source's; rows are in file order.
pub(crate) fn check_invariants(name: &str, source: &[u8], x: &Extracted) {
    let text = match core::str::from_utf8(source) {
        Ok(text) => text,
        Err(_) => panic!("{name}: rows for content that is not UTF-8"),
    };
    let mut starts: Vec<u32> = vec![0];
    let mut i = 0;
    while i < source.len() {
        if source[i] == b'\n' {
            starts.push(i as u32 + 1);
        }
        i += 1;
    }
    let line_of = |byte: u32| starts.partition_point(|start| *start <= byte) as u32;
    let len = source.len() as u32;
    for (id, s) in x.syms.iter().enumerate() {
        let what = format!("{name}: symbol {} ({})", s.qname, s.kind.as_str());
        assert_eq!(s.local_id as usize, id, "{what}: local id");
        assert!(
            s.start_byte < s.end_byte && s.end_byte <= len,
            "{what}: bytes"
        );
        assert!(
            text.is_char_boundary(s.start_byte as usize)
                && text.is_char_boundary(s.end_byte as usize),
            "{what}: character boundaries"
        );
        assert!(
            s.start_line >= 1 && s.start_line <= s.end_line,
            "{what}: lines"
        );
        assert_eq!(line_of(s.start_byte), s.start_line, "{what}: start line");
        assert_eq!(line_of(s.end_byte - 1), s.end_line, "{what}: end line");
        assert!(
            !s.name.is_empty() && s.name.len() <= MAX_NAME_BYTES && s.qname.ends_with(&s.name),
            "{what}: names"
        );
        assert!(s.qname.len() <= MAX_QNAME_BYTES, "{what}: qname length");
        // The name is written in the symbol's span.
        let span = &text[s.start_byte as usize..s.end_byte as usize];
        let written = match s.name.strip_prefix("r#") {
            Some(raw) => raw,
            None => s.name.as_str(),
        };
        // (A quoted TypeScript module name is stored without its white space.)
        // (And a C++ `namespace a::b` is the module `a.b`.)
        let found = span.contains(written) || {
            let squeezed: String = span.chars().filter(|c| !c.is_whitespace()).collect();
            squeezed.contains(written) || squeezed.contains(&written.replace('.', "::"))
        };
        assert!(found, "{what}: name in source");
        if let Some(parent) = s.parent {
            // An `impl` block may stand above its type, so a parent may come later.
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
            assert!(
                text.is_char_boundary(start as usize) && text.is_char_boundary(end as usize),
                "{what}: doc boundaries"
            );
        }
        if let Some(signature) = &s.signature {
            assert!(
                !signature.is_empty() && !signature.contains('\n'),
                "{what}: signature"
            );
            assert!(
                signature.len() <= MAX_SIGNATURE_BYTES + 4,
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
        let what = format!("{name}: reference {} ({})", r.name, r.kind.as_str());
        assert_eq!(r.local_id as usize, id, "{what}: local id");
        assert!(
            r.start_byte < r.end_byte && r.end_byte <= len,
            "{what}: bytes"
        );
        assert!(
            text.is_char_boundary(r.start_byte as usize)
                && text.is_char_boundary(r.end_byte as usize),
            "{what}: character boundaries"
        );
        assert_eq!(line_of(r.start_byte), r.line, "{what}: line");
        assert!(
            !r.name.is_empty() && r.name.len() <= MAX_NAME_BYTES,
            "{what}: name"
        );
        if let Some(enclosing) = r.enclosing {
            assert!((enclosing as usize) < x.syms.len(), "{what}: enclosing id");
            let s = &x.syms[enclosing as usize];
            assert!(
                s.start_byte <= r.start_byte && r.end_byte <= s.end_byte,
                "{what}: enclosing"
            );
        }
        if id > 0 {
            let before = &x.refs[id - 1];
            assert!(before.start_byte <= r.start_byte, "{what}: file order");
            assert!(before != r, "{what}: twice");
        }
    }
}

/// Symbols nest: one that starts inside another ends inside it, when the other is its
/// parent or holds its parent.
pub(crate) fn check_nesting(name: &str, x: &Extracted) {
    for s in &x.syms {
        let mut up = s.parent;
        let mut steps = 0;
        while let Some(id) = up {
            let outer = &x.syms[id as usize];
            // An `impl` block's methods are children of the type, which is elsewhere.
            if outer.start_byte <= s.start_byte && s.start_byte < outer.end_byte {
                assert!(
                    s.end_byte <= outer.end_byte,
                    "{name}: {} ends outside {}",
                    s.qname,
                    outer.qname
                );
            }
            up = outer.parent;
            steps += 1;
            assert!(steps <= x.syms.len(), "{name}: parents form a loop");
        }
    }
}

#[test]
fn every_fixture_gives_the_reference_s_rows() {
    for (language, source, want_syms, want_refs) in FIXTURES {
        let x = match extract(language, source.as_bytes()) {
            Ok(x) => x,
            Err(error) => panic!("{language}: {error}"),
        };
        assert!(!x.partial);
        let got = sym_rows(&x);
        let want = lines(want_syms);
        let mut i = 0;
        while i < got.len() && i < want.len() {
            assert_eq!(got[i], want[i], "{language} symbol {i}");
            i += 1;
        }
        assert_eq!(got.len(), want.len(), "{language} symbols");
        let got = ref_rows(&x);
        let want = lines(want_refs);
        let mut i = 0;
        while i < got.len() && i < want.len() {
            assert_eq!(got[i], want[i], "{language} reference {i}");
            i += 1;
        }
        assert_eq!(got.len(), want.len(), "{language} references");
    }
}

#[test]
fn every_fixture_satisfies_the_invariants_and_extracts_the_same_twice() {
    for (language, source, _, _) in FIXTURES {
        let first = extract(language, source.as_bytes());
        let x = match &first {
            Ok(x) => x,
            Err(error) => panic!("{language}: {error}"),
        };
        check_invariants(language, source.as_bytes(), x);
        check_nesting(language, x);
        assert_eq!(first, extract(language, source.as_bytes()), "{language}");
        assert!(!x.syms.is_empty(), "{language}");
    }
}

#[test]
fn this_crate_s_own_source_satisfies_the_invariants() {
    let sources: [(&str, &str); 12] = [
        ("lib.rs", include_str!("../lib.rs")),
        ("model.rs", include_str!("../model.rs")),
        ("text.rs", include_str!("../text.rs")),
        ("route.rs", include_str!("../route.rs")),
        ("out.rs", include_str!("../out.rs")),
        ("manifest.rs", include_str!("../manifest.rs")),
        ("rust_lex.rs", include_str!("../rust_lex.rs")),
        ("rust_scan.rs", include_str!("../rust_scan.rs")),
        ("rust_item.rs", include_str!("../rust_item.rs")),
        ("rust_type.rs", include_str!("../rust_type.rs")),
        ("py_scan.rs", include_str!("../py_scan.rs")),
        ("tests/mod.rs", include_str!("mod.rs")),
    ];
    let mut all_syms = 0;
    let mut all_refs = 0;
    for (name, source) in sources {
        let x = rust(source);
        assert!(!x.partial, "{name}");
        check_invariants(name, source.as_bytes(), &x);
        check_nesting(name, &x);
        assert_eq!(x, rust(source), "{name}");
        assert!(x.syms.len() > 5 && x.refs.len() > 20, "{name}");
        all_syms += x.syms.len();
        all_refs += x.refs.len();
    }
    assert!(all_syms > 300 && all_refs > 2_000);
    // What is known to be in them.
    let x = rust(include_str!("../model.rs"));
    let names = syms(&x);
    assert!(names.iter().any(|s| s.starts_with("enum SymKind ")));
    assert!(
        names
            .iter()
            .any(|s| s.starts_with("method SymKind.as_str "))
    );
    assert!(names.iter().any(|s| s.starts_with("field Sym.qname ")));
    assert!(names.iter().any(|s| s.starts_with("const Error.NotUtf8 ")));
    let x = rust(include_str!("../lib.rs"));
    assert_eq!(
        sym(&x, "extract").signature.as_deref(),
        Some("pub fn extract(language: &str, source: &[u8]) -> Result<Extracted, Error>")
    );
    let mut calls = false;
    for line in refs(&x) {
        if line.starts_with("call extract_capped @") && line.ends_with(" in extract") {
            calls = true;
        }
    }
    assert!(calls);
}
