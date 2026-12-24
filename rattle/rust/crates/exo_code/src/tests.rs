//! Tests that need no repository: detection (the reference's cases), classification,
//! the record codec with hostile bytes, and the pipeline over contents held in memory.

use std::path::PathBuf;

use exo_git::{FileEntry, Kind, MODE_GITLINK, Oid, TreeListing, hash_object};

use crate::codec::{CacheError, decode_record, encode_record};
use crate::detect::{Lang, ManifestKind, basename, detect_lang, extension_lang, recipe};
use crate::index::{
    BlobSource, Indexed, Inputs, Listed, MemCache, NoCache, RecordCache, blob_id, build, snapshot,
    update,
};
use crate::record::{Options, Parse, Record, TextClass, analyze, classify, count_lines};
use crate::repo::listing_of;
use crate::report::summary;
use crate::store::CacheDir;

fn lang(name: &str) -> Option<Lang> {
    Some(Lang::from_name(name).unwrap())
}

// ---- detection -------------------------------------------------------------------

#[test]
fn the_tables_are_the_siblings_tables() {
    for (i, name) in exo_syntax::LANGUAGES.iter().enumerate() {
        let found = Lang::from_name(name).unwrap();
        assert_eq!(found.code() as usize, i + 1);
        assert_eq!(found.name(), *name);
        assert_eq!(Lang::from_code(found.code()), Some(found));
    }
    assert_eq!(Lang::from_code(0), None);
    assert_eq!(Lang::from_code(12), None);
    assert_eq!(Lang::from_name("cobol"), None);
    // Every manifest format exo_syntax names has a code here.
    let paths = [
        ("Cargo.toml", "cargo"),
        ("web/package.json", "npm"),
        ("pyproject.toml", "pyproject"),
        ("setup.cfg", "setup.cfg"),
        ("go.mod", "go.mod"),
        ("pom.xml", "pom"),
        ("Gemfile", "gemfile"),
        ("a/App.csproj", "csproj"),
        ("x.gemspec", "gemspec"),
        ("requirements-dev.txt", "requirements"),
        ("requirements/base.txt", "requirements"),
    ];
    for (path, name) in paths {
        assert_eq!(exo_syntax::manifest_kind(path), Some(name), "{path}");
        let kind = ManifestKind::of_path(path).unwrap();
        assert_eq!(kind.name(), name);
        assert_eq!(ManifestKind::from_code(kind.code()), Some(kind));
    }
    assert_eq!(ManifestKind::of_path("src/lib.rs"), None);
    assert_eq!(ManifestKind::from_code(0), None);
    assert_eq!(ManifestKind::from_code(11), None);
}

#[test]
fn extensions_name_the_ten_grammars() {
    let cases: &[(&str, Option<&str>)] = &[
        ("src/lib.rs", Some("rust")),
        ("a/b/tool.py", Some("python")),
        ("stubs/x.pyi", Some("python")),
        ("web/app.js", Some("javascript")),
        ("web/App.jsx", Some("javascript")),
        ("web/app.mjs", Some("javascript")),
        ("web/app.cjs", Some("javascript")),
        ("web/app.ts", Some("typescript")),
        ("web/types.d.ts", Some("typescript")),
        ("web/App.tsx", Some("tsx")),
        ("cmd/main.go", Some("go")),
        ("src/A.java", Some("java")),
        ("ext/fast.c", Some("c")),
        ("ext/fast.h", Some("c")),
        ("ext/fast.cc", Some("cpp")),
        ("ext/fast.cpp", Some("cpp")),
        ("ext/fast.hpp", Some("cpp")),
        ("ext/FAST.CPP", Some("cpp")),
        ("ext/fast.h++", Some("cpp")),
        ("src/A.cs", Some("c_sharp")),
        ("lib/a.rb", Some("ruby")),
        ("a.gemspec", Some("ruby")),
        ("Gemfile", Some("ruby")),
        ("Rakefile", Some("ruby")),
        ("README.md", None),
        ("Cargo.toml", None),
        ("package.json", None),
        ("api.proto", None),
        ("Makefile", None),
        ("LICENSE", None),
        (".gitignore", None),
        ("weird.", None),
        ("Gemfile.lock", None),
        ("a.b/Gemfile", Some("ruby")),
        ("x.r\u{17f}", None),
        ("", None),
    ];
    for (path, want) in cases {
        let want = want.map(|name| Lang::from_name(name).unwrap());
        assert_eq!(detect_lang(path, b""), want, "{path}");
    }
}

#[test]
fn a_shebang_decides_only_without_an_extension() {
    assert_eq!(
        detect_lang("bin/run", b"#!/usr/bin/env python3\nprint(1)\n"),
        lang("python")
    );
    assert_eq!(
        detect_lang("bin/run", b"#!/usr/bin/python3.12\n"),
        lang("python")
    );
    assert_eq!(
        detect_lang("bin/cli", b"#!/usr/bin/env -S node --no-warnings\n"),
        lang("javascript")
    );
    assert_eq!(
        detect_lang("bin/cli", b"#!/usr/bin/env A=1 B=2 pypy3\n"),
        lang("python")
    );
    assert_eq!(detect_lang("bin/tool", b"#!/usr/bin/ruby\n"), lang("ruby"));
    assert_eq!(
        detect_lang("bin/tool", b"#! \t /usr/bin/ruby3.3 -w"),
        lang("ruby")
    );
    assert_eq!(
        detect_lang("bin/tool", b"#!\xc2\xa0/usr/bin/nodejs\n"),
        lang("javascript")
    );
    assert_eq!(detect_lang("bin/dev", b"#!/bin/sh\nexec node x\n"), None);
    assert_eq!(detect_lang("bin/dev.sh", b"#!/usr/bin/env python\n"), None);
    assert_eq!(detect_lang("notes.txt", b"#!/usr/bin/env python\n"), None);
    assert_eq!(detect_lang("bin/x", b"#!"), None);
    assert_eq!(detect_lang("bin/x", b"#"), None);
    assert_eq!(detect_lang("bin/x", b""), None);
    assert_eq!(detect_lang("bin/x", b"#!/usr/bin/env"), None);
    assert_eq!(detect_lang("bin/x", b"#!/usr/bin/env -S\n"), None);
    assert_eq!(detect_lang("bin/x", b"#!/usr/bin/\n"), None);
    assert_eq!(detect_lang("bin/x", b"\xff\xfe#!python"), None);
    assert_eq!(detect_lang("bin/x", b"#!/usr/bin/\xff\xfe\n"), None);
    assert_eq!(detect_lang("bin/x", b"#!python\xff\n"), None);
    // Only the first 256 bytes of the line are read.
    let mut long = b"#!".to_vec();
    long.extend(std::iter::repeat_n(b' ', 250));
    long.extend_from_slice(b"python\n");
    assert_eq!(detect_lang("bin/x", &long), lang("python"));
    long.insert(2, b' ');
    assert_eq!(detect_lang("bin/x", &long), None, "cut to `pytho`");
    // A well-known name wins over the content.
    assert_eq!(
        detect_lang("Rakefile", b"#!/usr/bin/env python\n"),
        lang("ruby")
    );
}

/// The reference's shebang reader, as it is written there, to compare with on many
/// lines.
fn reference_shebang(bytes: &[u8]) -> Option<&'static str> {
    let rest = bytes.strip_prefix(b"#!")?;
    let end = rest
        .iter()
        .position(|b| *b == b'\n')
        .unwrap_or(rest.len())
        .min(256);
    let line = std::str::from_utf8(&rest[..end]).ok()?;
    let mut words = line.split_whitespace();
    let first = basename(words.next()?);
    let interpreter = if first != "env" {
        first
    } else {
        words
            .find(|w| !w.starts_with('-') && !w.contains('='))
            .map(basename)?
    };
    let stem = interpreter.trim_end_matches(|c: char| c.is_ascii_digit() || c == '.');
    match stem {
        "python" | "pypy" => Some("python"),
        "node" | "nodejs" => Some("javascript"),
        "ruby" => Some("ruby"),
        _ => None,
    }
}

struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }

    fn below(&mut self, n: usize) -> usize {
        (self.next() % n as u64) as usize
    }
}

#[test]
fn shebang_lines_read_as_the_reference_reads_them() {
    let parts: &[&str] = &[
        "#!",
        "/usr/bin/",
        "env",
        " ",
        "\t",
        "\u{a0}",
        "\u{2003}",
        "\u{3000}",
        "\u{85}",
        "\u{1680}",
        "\u{200b}",
        "python",
        "python3",
        "pypy",
        "node",
        "nodejs",
        "ruby",
        "3.12",
        ".",
        "-S",
        "-",
        "A=1",
        "=",
        "/",
        "sh",
        "\n",
        "\r",
        "\u{c}",
        "é",
        "x",
        "\u{2028}",
        "\u{205f}",
        "\u{202f}",
    ];
    let mut rng = Rng(0x9e37_79b9_7f4a_7c15);
    for _ in 0..20_000 {
        let mut line = String::from("#!");
        for _ in 0..rng.below(8) {
            line.push_str(parts[rng.below(parts.len())]);
        }
        let want = reference_shebang(line.as_bytes()).map(|n| Lang::from_name(n).unwrap());
        assert_eq!(
            crate::detect::shebang_lang(line.as_bytes()),
            want,
            "{line:?}"
        );
    }
    // Raw bytes too, cut anywhere.
    for _ in 0..20_000 {
        let mut line = b"#!".to_vec();
        for _ in 0..rng.below(12) {
            line.push(
                [
                    b' ', b'/', b'e', b'n', b'v', 0xc2, 0xa0, 0xe2, 0x80, 0x83, b'r', b'u', b'b',
                    b'y', b'3',
                ][rng.below(15)],
            );
        }
        let want = reference_shebang(&line).map(|n| Lang::from_name(n).unwrap());
        assert_eq!(crate::detect::shebang_lang(&line), want, "{line:?}");
    }
}

#[test]
fn path_helpers_and_recipes() {
    assert_eq!(basename("a/b/c.rs"), "c.rs");
    assert_eq!(basename("c.rs"), "c.rs");
    assert_eq!(basename("a/"), "");
    assert_eq!(extension_lang("a/b.tar.GZ"), Some(None));
    assert_eq!(extension_lang("a.b/c"), None);
    assert_eq!(extension_lang("a.rs/c"), None);
    assert_eq!(extension_lang("x.RS"), Some(lang("rust")));
    let cargo = recipe("crates/a/Cargo.toml", lang("python"));
    assert_eq!(cargo.lang, None, "an extension is final");
    assert_eq!(cargo.manifest.unwrap().name(), "cargo");
    let gemfile = recipe("Gemfile", None);
    assert_eq!(gemfile.lang, lang("ruby"));
    assert_eq!(gemfile.manifest.unwrap().name(), "gemfile");
    let script = recipe("bin/run", lang("python"));
    assert_eq!((script.lang, script.manifest), (lang("python"), None));
}

// ---- classification and extraction ------------------------------------------------

#[test]
fn contents_are_classified_as_the_reference_does() {
    assert_eq!(classify(b"0123456789", 9), TextClass::Oversize);
    assert_eq!(classify(b"0123456789", 10), TextClass::Text);
    assert_eq!(classify(b"\x00\x01\x02", 100), TextClass::Binary);
    assert_eq!(classify(b"caf\xe9\n", 100), TextClass::NotUtf8);
    assert_eq!(
        classify(b"\x00\x01\x02", 2),
        TextClass::Oversize,
        "the first reason wins"
    );
    assert_eq!(classify(b"", 0), TextClass::Text);
    // Only the first 8000 bytes are looked at for a NUL.
    let mut late = vec![b'a'; 8000];
    late.push(0);
    assert_eq!(classify(&late, 1 << 20), TextClass::Text);
    late[7999] = 0;
    assert_eq!(classify(&late, 1 << 20), TextClass::Binary);
    assert_eq!(count_lines(b""), 0);
    assert_eq!(count_lines(b"a"), 1);
    assert_eq!(count_lines(b"a\n"), 1);
    assert_eq!(count_lines(b"a\nb"), 2);
    assert_eq!(count_lines(b"\n\n"), 2);
}

const RUST_A: &[u8] =
    b"/// Doc.\npub struct A;\nimpl A {\n    fn m(&self) { helper(); }\n}\nfn helper() {}\n";
const CARGO: &[u8] = b"[package]\nname = \"a\"\nversion = \"1.0.0\"\n\n[dependencies]\nb = \"2\"\n";

#[test]
fn a_content_gets_its_rows_its_language_and_its_parse_status() {
    // The reference's `index.rs` test, row for row.
    let record = analyze("src/a.rs", RUST_A, &Options::DEFAULT);
    assert_eq!(record.meta.lang, lang("rust"));
    assert_eq!(record.meta.parse, Parse::Ok);
    assert_eq!(
        (record.meta.size, record.meta.lines),
        (RUST_A.len() as u64, 6)
    );
    let syms: Vec<_> = record
        .syms
        .iter()
        .map(|s| {
            (
                s.local_id,
                s.parent,
                s.kind.as_str(),
                s.qname.as_str(),
                s.start_line,
                s.end_line,
                s.doc_start,
            )
        })
        .collect();
    assert_eq!(
        syms,
        vec![
            (0, None, "struct", "A", 2, 2, Some(0)),
            (1, Some(0), "method", "A.m", 4, 4, None),
            (2, None, "function", "helper", 6, 6, None),
        ]
    );
    assert_eq!(record.syms[0].doc_end, Some(8));
    let refs: Vec<_> = record
        .refs
        .iter()
        .map(|r| {
            (
                r.local_id,
                r.kind.as_str(),
                r.name.as_str(),
                r.enclosing,
                r.line,
            )
        })
        .collect();
    assert_eq!(
        refs,
        vec![(0, "type", "A", None, 3), (1, "call", "helper", Some(1), 4)]
    );
    assert!(record.deps.is_empty());
}

#[test]
fn manifests_text_and_odd_bytes() {
    let cargo = analyze("Cargo.toml", CARGO, &Options::DEFAULT);
    assert_eq!((cargo.meta.lang, cargo.meta.parse), (None, Parse::None));
    assert!(cargo.meta.manifest_read);
    let deps: Vec<_> = cargo
        .deps
        .iter()
        .map(|d| {
            (
                d.local_id,
                d.ecosystem.as_str(),
                d.role.as_str(),
                d.package.as_str(),
                d.version.as_deref(),
                d.line,
            )
        })
        .collect();
    assert_eq!(
        deps,
        vec![
            (0, "cargo", "provides", "a", Some("1.0.0"), Some(2)),
            (1, "cargo", "requires", "b", Some("2"), Some(6)),
        ]
    );
    // The same bytes at a path that names no manifest have no rows.
    let plain = analyze("notes/Cargo.toml.txt", CARGO, &Options::DEFAULT);
    assert!(plain.deps.is_empty() && plain.meta.manifest.is_none());

    let npm = analyze("package.json", b"{\"name\": \"x\"}\n", &Options::DEFAULT);
    assert_eq!(npm.meta.manifest.unwrap().name(), "npm");
    // exo_syntax reads package.json since its npm reader landed: one `provides` row.
    assert!(npm.meta.manifest_read && npm.deps.len() == 1);

    let js = analyze(
        "web/app.js",
        b"function f() { return 1; }\n",
        &Options::DEFAULT,
    );
    // exo_syntax reads JavaScript since rules version 3: one symbol, `f`.
    assert_eq!(
        (js.meta.lang, js.meta.parse),
        (lang("javascript"), Parse::Ok)
    );
    assert_eq!(js.syms.len(), 1);

    // C++ was the last language to gain an extractor (rules version 5).
    let cpp = analyze("web/app.cpp", b"int f() { return 1; }\n", &Options::DEFAULT);
    assert_eq!((cpp.meta.lang, cpp.meta.parse), (lang("cpp"), Parse::Ok));
    assert_eq!(cpp.syms.len(), 1);

    let broken = analyze("a.rs", b"fn ok() {}\nfn broken( {\n", &Options::DEFAULT);
    assert!(matches!(broken.meta.parse, Parse::Ok | Parse::Partial));
    assert!(broken.syms.iter().any(|s| s.name == "ok"));

    let not_utf8 = analyze("b.rs", b"fn a() {}\n\xff\xfe", &Options::DEFAULT);
    assert_eq!(not_utf8.meta.class, TextClass::NotUtf8);
    assert_eq!(
        (not_utf8.meta.lang, not_utf8.meta.parse),
        (None, Parse::None)
    );
    assert!(not_utf8.syms.is_empty());

    let binary = analyze("c.rs", b"fn a() {}\0", &Options::DEFAULT);
    assert_eq!(
        (binary.meta.class, binary.meta.lang),
        (TextClass::Binary, None)
    );

    let text = analyze("notes.txt", b"just words\n", &Options::DEFAULT);
    assert_eq!(
        (text.meta.class, text.meta.lang, text.meta.parse),
        (TextClass::Text, None, Parse::None)
    );

    // Generated code: a parser was chosen and nothing was read (the reference's `failed`).
    let mut minified = b"x = [".to_vec();
    minified.extend(std::iter::repeat_n(b'1', 5000));
    minified.extend_from_slice(b"]\n");
    let failed = analyze("gen.py", &minified, &Options::DEFAULT);
    assert_eq!(failed.meta.parse, Parse::FailedLongLines);
    assert_eq!(failed.meta.parse.reference_text(), Some("failed"));
    assert_eq!(failed.meta.lang, lang("python"));
    assert!(failed.syms.is_empty());

    let script = analyze(
        "bin/run",
        b"#!/usr/bin/env python3\ndef main():\n    pass\n",
        &Options::DEFAULT,
    );
    assert_eq!(
        (script.meta.shebang, script.meta.lang),
        (lang("python"), lang("python"))
    );
    assert_eq!(script.syms.len(), 1);
    // The shebang is remembered even where the extension decides.
    let named = analyze(
        "run.txt",
        b"#!/usr/bin/env python3\ndef main():\n    pass\n",
        &Options::DEFAULT,
    );
    assert_eq!(
        (named.meta.shebang, named.meta.lang),
        (lang("python"), None)
    );
}

// ---- the record codec -------------------------------------------------------------

fn sample_records() -> Vec<Record> {
    let big_python = "import os\n\nclass A(Base):\n    \"\"\"Doc.\"\"\"\n    LIMIT: int = 3\n\n    def m(self, x: int) -> str:\n        return os.path.join(str(x), f\"{helper(x)}\")\n\n\ndef helper(x):\n    return x\n";
    let mut records = vec![
        analyze("src/a.rs", RUST_A, &Options::DEFAULT),
        analyze("Cargo.toml", CARGO, &Options::DEFAULT),
        analyze("a.py", big_python.as_bytes(), &Options::DEFAULT),
        analyze(
            "bin/run",
            b"#!/usr/bin/env ruby\nputs 1\n",
            &Options::DEFAULT,
        ),
        analyze("x.bin", b"\0\0", &Options::DEFAULT),
        analyze("empty.rs", b"", &Options::DEFAULT),
        Record::not_text(u64::MAX, TextClass::Oversize),
        Record::not_text(0, TextClass::Unreadable),
    ];
    // Rows no extractor gives: ids out of order, kinds the reference does not have, and
    // the largest numbers.
    let mut odd = analyze("src/a.rs", RUST_A, &Options::DEFAULT);
    odd.syms[0].local_id = 7;
    odd.syms[1].kind = String::from("gadget");
    odd.syms[1].parent = Some(u32::MAX);
    odd.syms[2].doc_start = Some(u32::MAX);
    odd.syms[2].end_byte = u32::MAX;
    odd.refs[1].local_id = 0;
    odd.refs[0].kind = String::new();
    odd.refs[0].enclosing = Some(u32::MAX);
    odd.meta.lines = u64::MAX;
    odd.deps = analyze("Cargo.toml", CARGO, &Options::DEFAULT).deps;
    odd.deps[0].local_id = 9;
    odd.deps[1].line = None;
    odd.deps[1].scope = Some(String::from("dev"));
    odd.apis = analyze("api.proto", PROTO, &Options::DEFAULT).apis;
    odd.apis[0].local_id = 4;
    odd.apis[1].sym = Some(u32::MAX);
    odd.apis[1].method = Some(String::from("BREW"));
    odd.apis[1].line = None;
    records.push(odd);
    records.push(analyze("api.proto", PROTO, &Options::DEFAULT));
    records.push(analyze("srv.py", ROUTES_PY, &Options::DEFAULT));
    records
}

const PROTO: &[u8] = b"package p.v1;\nimport \"common/m.proto\";\nservice S {\n  rpc A (X) returns (Y);\n  rpc B (X) returns (Y);\n}\n";
const ROUTES_PY: &[u8] =
    b"@app.route(\"/a/<id>\", methods=[\"GET\", \"POST\"])\ndef a(id):\n    pass\n";

/// Routes in code, then the interfaces of an OpenAPI document or a `.proto` file, whose
/// imports follow the walk's references.
#[test]
fn interfaces_are_read_after_the_walk() {
    let py = analyze("srv.py", ROUTES_PY, &Options::DEFAULT);
    let mut got = Vec::new();
    for a in &py.apis {
        got.push((
            a.local_id,
            a.kind.as_str(),
            a.name.as_str(),
            a.method.as_deref(),
            a.source.as_str(),
            a.sym,
            a.line,
        ));
    }
    assert_eq!(
        got,
        [
            (
                0,
                "route",
                "/a/{}",
                Some("GET"),
                "annotation",
                Some(0),
                Some(1)
            ),
            (
                1,
                "route",
                "/a/{}",
                Some("POST"),
                "annotation",
                Some(0),
                Some(1)
            ),
        ]
    );
    let proto = analyze("api.proto", PROTO, &Options::DEFAULT);
    assert_eq!(proto.meta.lang, None);
    let mut names = Vec::new();
    for a in &proto.apis {
        names.push((a.local_id, a.name.as_str(), a.line));
    }
    assert_eq!(names, [(0, "p.v1.S/A", Some(4)), (1, "p.v1.S/B", Some(5))]);
    assert_eq!(proto.refs.len(), 1);
    assert_eq!(
        (
            proto.refs[0].local_id,
            proto.refs[0].kind.as_str(),
            proto.refs[0].name.as_str()
        ),
        (0, "import", "common/m.proto")
    );
    let yaml = analyze(
        "openapi.yaml",
        b"openapi: 3\npaths:\n  /v1/x:\n    get: {}\n",
        &Options::DEFAULT,
    );
    assert_eq!(yaml.apis.len(), 1);
    assert_eq!(
        (yaml.apis[0].source.as_str(), yaml.apis[0].line),
        ("openapi", Some(4))
    );
    // Not text: nothing.
    assert!(
        analyze(
            "api.proto",
            b"service S {\0 rpc A (X) returns (Y); }",
            &Options::DEFAULT
        )
        .apis
        .is_empty()
    );
}

#[test]
fn records_round_trip_and_the_bytes_are_canonical() {
    for record in sample_records() {
        let key = "0123456789abcdef0123456789abcdef01234567";
        let bytes = encode_record(key, &record);
        let (found_key, found) = decode_record(&bytes).unwrap();
        assert_eq!(found_key, key);
        assert_eq!(found, record);
        assert_eq!(encode_record(&found_key, &found), bytes);
    }
    // A key that cannot be kept is stored empty, never cut.
    let record = Record::not_text(1, TextClass::Binary);
    let long = "a".repeat(65);
    assert_eq!(decode_record(&encode_record(&long, &record)).unwrap().0, "");
    assert_eq!(decode_record(&encode_record("é", &record)).unwrap().0, "");
}

fn fnv(bytes: &[u8]) -> u64 {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for byte in bytes {
        hash ^= *byte as u64;
        hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    }
    hash
}

/// Gives a damaged payload a true length and checksum, so that the reader behind them
/// is what gets tested.
fn reseal(bytes: &mut [u8]) {
    let len = (bytes.len() - 32) as u64;
    let sum = fnv(&bytes[32..]);
    bytes[16..24].copy_from_slice(&len.to_le_bytes());
    bytes[24..32].copy_from_slice(&sum.to_le_bytes());
}

#[test]
fn damaged_records_are_refused_and_never_panic() {
    let record = analyze("src/a.rs", RUST_A, &Options::DEFAULT);
    let good = encode_record("ab", &record);
    assert_eq!(decode_record(&[]), Err(CacheError::Length));
    assert_eq!(decode_record(&good[..31]), Err(CacheError::Length));
    // Every shorter length, and every single damaged byte.
    for len in 0..good.len() {
        assert!(decode_record(&good[..len]).is_err(), "cut at {len}");
    }
    for at in 0..good.len() {
        for bit in 0..8 {
            let mut bad = good.clone();
            bad[at] ^= 1 << bit;
            assert!(decode_record(&bad).is_err(), "bit {bit} of byte {at}");
        }
    }
    let mut longer = good.clone();
    longer.push(0);
    assert_eq!(decode_record(&longer), Err(CacheError::Length));
    let mut other = good.clone();
    other[0] = b'X';
    assert_eq!(decode_record(&other), Err(CacheError::Magic));
    // Format 1, before records said how the rest of their path read them.
    let mut other = good.clone();
    other[8] = 1;
    assert_eq!(decode_record(&other), Err(CacheError::Version));
    let mut other = good.clone();
    other[12] ^= 0xff;
    assert_eq!(decode_record(&other), Err(CacheError::Rules));
    let mut other = good.clone();
    other[24] ^= 1;
    assert_eq!(decode_record(&other), Err(CacheError::Checksum));

    // Behind a true checksum: whatever decodes must encode to the same bytes, and
    // nothing may panic or allocate for a count the bytes do not hold.
    let mut rng = Rng(0x1234_5678_9abc_def1);
    let mut accepted = 0;
    for record in sample_records() {
        let good = encode_record("ab", &record);
        for _ in 0..4000 {
            let mut bad = good.clone();
            for _ in 0..1 + rng.below(3) {
                let at = 32 + rng.below(bad.len() - 32);
                match rng.below(4) {
                    0 => bad[at] = rng.next() as u8,
                    1 => bad[at] = 0xff,
                    2 => {
                        bad.remove(at);
                    }
                    _ => bad.insert(at, rng.next() as u8),
                }
                if bad.len() <= 32 {
                    break;
                }
            }
            if bad.len() < 32 {
                continue;
            }
            reseal(&mut bad);
            if let Ok((key, found)) = decode_record(&bad) {
                accepted += 1;
                assert_eq!(encode_record(&key, &found), bad);
            }
        }
    }
    assert!(accepted > 0, "some damage is only another record");

    // Counts and lengths far past the payload.
    for at in 32..good.len() {
        let mut bad = good[..at].to_vec();
        bad.extend_from_slice(&[0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x01]);
        bad.extend_from_slice(&good[at..]);
        reseal(&mut bad);
        assert!(decode_record(&bad).is_err(), "2^64 - 1 at {at}");
    }
    // Varints that are too long or not in shortest form.
    let payloads: &[&[u8]] = &[
        &[0x80, 0x00],
        &[0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x02],
        &[
            0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x81, 0x00,
        ],
        &[0x80],
        &[],
    ];
    for payload in payloads {
        let mut bad = good[..32].to_vec();
        bad.extend_from_slice(payload);
        reseal(&mut bad);
        assert!(decode_record(&bad).is_err(), "{payload:?}");
    }
    // The reading byte: found where two records that differ only in it differ, it
    // takes the five codes and refuses the next.
    let mut moved = record.clone();
    moved.meta.reading = crate::detect::READS_DEV_REQUIREMENTS;
    let other = encode_record("ab", &moved);
    assert_eq!(other.len(), good.len());
    let differ: Vec<usize> = (32..good.len()).filter(|&i| good[i] != other[i]).collect();
    assert_eq!(differ.len(), 1, "the reading byte");
    let at = differ[0];
    for code in 0..=255u8 {
        let mut bad = good.clone();
        bad[at] = code;
        reseal(&mut bad);
        match decode_record(&bad) {
            Ok((_, found)) => {
                assert!(code <= crate::detect::READS_DEV_REQUIREMENTS, "{code}");
                assert_eq!(found.meta.reading, code);
            }
            Err(error) => {
                assert!(code > crate::detect::READS_DEV_REQUIREMENTS, "{code}");
                assert_eq!(error, CacheError::Value);
            }
        }
    }
}

// ---- the pipeline over contents in memory -------------------------------------------

#[derive(Default)]
struct MemSource {
    blobs: Vec<(Oid, Vec<u8>)>,
    /// Ids whose content cannot be read.
    broken: Vec<Oid>,
    sizes: u64,
    reads: Vec<Oid>,
}

impl MemSource {
    fn add(&mut self, bytes: &[u8]) -> Oid {
        let oid = hash_object(Kind::Blob, bytes);
        if !self.blobs.iter().any(|b| b.0 == oid) {
            self.blobs.push((oid, bytes.to_vec()));
        }
        oid
    }
}

impl BlobSource for MemSource {
    fn size(&mut self, oid: &Oid) -> Result<u64, String> {
        self.sizes += 1;
        match self.blobs.iter().find(|b| b.0 == *oid) {
            Some(blob) => Ok(blob.1.len() as u64),
            None => Err(format!("no object {oid}")),
        }
    }

    fn read(&mut self, oid: &Oid) -> Result<Vec<u8>, String> {
        self.reads.push(*oid);
        if self.broken.contains(oid) {
            return Err(String::from("corrupt: bad delta"));
        }
        match self.blobs.iter().find(|b| b.0 == *oid) {
            Some(blob) => Ok(blob.1.clone()),
            None => Err(format!("no object {oid}")),
        }
    }
}

const SMALL: Options = Options {
    max_text_bytes: 4096,
};

const MAIN_RS: &str = "mod util;\nuse crate::util::round;\n\nfn main() {\n    let x = round(2);\n    helper(x);\n}\n\nfn helper(n: u32) -> u32 {\n    n\n}\n";
const UTIL_RS: &str = "/// Rounds.\npub fn round(n: u32) -> u32 {\n    n\n}\n\npub struct Price {\n    pub cents: u32,\n}\n";
const APP_PY: &str = "from helpers import double\n\n\ndef run():\n    return double(2)\n";
const HELPERS_PY: &str = "def double(n):\n    return n * 2\n";
const RUN: &str = "#!/usr/bin/env python3\nimport os\n\n\ndef main():\n    return os.getcwd()\n";
const MINI_CARGO: &str =
    "[package]\nname = \"mini\"\nversion = \"0.1.0\"\n\n[dependencies]\nserde = \"1\"\n";

fn tree(source: &mut MemSource, files: &[(&str, &[u8])]) -> Vec<Listed> {
    let mut listed = Vec::new();
    for (path, bytes) in files {
        listed.push(Listed {
            path: path.to_string(),
            oid: source.add(bytes),
        });
    }
    listed
}

fn mini(source: &mut MemSource) -> Vec<Listed> {
    let big = vec![b'x'; 5000];
    tree(
        source,
        &[
            ("src/main.rs", MAIN_RS.as_bytes()),
            ("src/util.rs", UTIL_RS.as_bytes()),
            ("old/util_copy.rs", UTIL_RS.as_bytes()),
            ("Cargo.toml", MINI_CARGO.as_bytes()),
            ("py/app.py", APP_PY.as_bytes()),
            ("py/helpers.py", HELPERS_PY.as_bytes()),
            ("bin/run", RUN.as_bytes()),
            ("web/app.js", b"function f() { return 1; }\n"),
            ("web/package.json", b"{\"name\": \"web\"}\n"),
            ("logo.png", b"\x89PNG\x00\x00binary"),
            ("latin.txt", b"caf\xe9\n"),
            ("big.txt", &big),
            ("README.md", b"# mini\n"),
        ],
    )
}

fn scratch(source: &mut MemSource, files: &[Listed], options: &Options) -> Indexed {
    update(Inputs::default(), files, source, &mut NoCache, options)
}

fn check_inputs(inputs: &Inputs) {
    assert_eq!(inputs.oids.len(), inputs.metas.len());
    assert_eq!(inputs.oids.len(), inputs.facts.len());
    assert!(inputs.files.windows(2).all(|w| w[0].path < w[1].path));
    assert!(inputs.oids.windows(2).all(|w| w[0] < w[1]));
    for (i, oid) in inputs.oids.iter().enumerate() {
        assert_eq!(inputs.facts[i].blob, blob_id(oid));
        assert!(
            inputs.files.iter().any(|f| f.oid == *oid),
            "a content no file holds"
        );
    }
    for file in &inputs.files {
        assert!(inputs.blob_index(&file.oid).is_some());
    }
}

#[test]
fn a_small_tree_becomes_a_linked_graph() {
    let mut source = MemSource::default();
    let files = mini(&mut source);
    let indexed = scratch(&mut source, &files, &SMALL);
    check_inputs(&indexed.inputs);
    assert_eq!(indexed.run.errors, vec![]);
    assert_eq!(indexed.run.extracted, 12, "13 files, one content twice");
    assert_eq!(source.sizes, 12);
    assert_eq!(source.reads.len(), 11, "the oversize content is never read");
    assert_eq!(
        (indexed.run.reused_previous, indexed.run.reused_cache),
        (0, 0)
    );

    let snap = snapshot(&indexed.inputs);
    let langs: Vec<(&str, Option<&str>)> = snap
        .entries
        .iter()
        .map(|e| (e.path.as_str(), e.lang.as_deref()))
        .collect();
    assert_eq!(
        langs,
        vec![
            ("Cargo.toml", None),
            ("README.md", None),
            ("big.txt", None),
            ("bin/run", Some("python")),
            ("latin.txt", None),
            ("logo.png", None),
            ("old/util_copy.rs", Some("rust")),
            ("py/app.py", Some("python")),
            ("py/helpers.py", Some("python")),
            ("src/main.rs", Some("rust")),
            ("src/util.rs", Some("rust")),
            ("web/app.js", Some("javascript")),
            ("web/package.json", None),
        ]
    );

    let report = summary(&indexed.inputs);
    assert_eq!((report.files, report.contents), (13, 12));
    assert_eq!(report.files_without_language, 6);
    assert_eq!(
        (
            report.skipped_oversize,
            report.skipped_binary,
            report.skipped_not_utf8,
            report.unreadable
        ),
        (1, 1, 1, 0)
    );
    let by_lang: Vec<_> = report
        .langs
        .iter()
        .map(|l| {
            (
                l.lang.as_str(),
                l.files,
                l.contents,
                l.ok,
                l.unsupported,
                l.failed,
            )
        })
        .collect();
    assert_eq!(
        by_lang,
        vec![
            ("javascript", 1, 1, 1, 0, 0),
            ("python", 3, 3, 3, 0, 0),
            ("rust", 3, 2, 2, 0, 0)
        ]
    );
    let manifests: Vec<_> = report
        .manifests
        .iter()
        .map(|m| (m.kind.as_str(), m.files, m.read, m.deps))
        .collect();
    assert_eq!(manifests, vec![("cargo", 1, true, 2), ("npm", 1, true, 1)]);
    assert_eq!(report.deps, 3);
    assert_eq!(
        report.langs[2].syms, 6,
        "main, helper; round, Price, cents: once per content"
    );
    assert_eq!(
        report.file_syms,
        report.syms + 3,
        "the copied file's three symbols"
    );

    let graph = build(&indexed.inputs).unwrap();
    assert_eq!(graph.file_count(), 13);
    assert_eq!(graph.symbol_count() as u64, report.file_syms);
    assert_eq!(graph.site_count() as u64, report.file_refs);
    // `round(2)` in main.rs reaches `round` in src/util.rs through the `use`.
    let main = graph.file_by_path("src/main.rs").unwrap();
    let util = graph.file_by_path("src/util.rs").unwrap();
    let rounds = graph.definitions("round", &[], 10).unwrap();
    assert_eq!(rounds.len(), 2, "src/util.rs and its copy");
    let target = *rounds
        .iter()
        .find(|n| graph.symbol(**n).unwrap().file == util)
        .unwrap();
    let callers = graph.references(&[target], 10);
    assert!(
        callers
            .iter()
            .any(|e| graph.site(e.site).unwrap().file == main)
    );
    // And the Python call through `from helpers import double`.
    let doubles = graph.definitions("double", &[], 10).unwrap();
    assert_eq!(doubles.len(), 1);
    let app = graph.file_by_path("py/app.py").unwrap();
    assert!(
        graph
            .references(&doubles, 10)
            .iter()
            .any(|e| graph.site(e.site).unwrap().file == app)
    );
    assert_eq!(
        exo_graph::decode(&exo_graph::encode(&graph)).unwrap(),
        graph
    );
}

#[test]
fn the_order_of_the_file_list_does_not_matter() {
    let mut source = MemSource::default();
    let mut files = mini(&mut source);
    let a = scratch(&mut source, &files, &SMALL);
    files.reverse();
    files.swap(1, 5);
    let b = scratch(&mut source, &files, &SMALL);
    assert_eq!(a.inputs, b.inputs);
}

/// Commit B of the small tree: one file changed, one added, one deleted, one moved,
/// one content now at a path that asks for another parser.
fn mini_b(source: &mut MemSource) -> Vec<Listed> {
    let main_b = MAIN_RS.replace("helper(x);", "helper(x);\n    extra();");
    let big = vec![b'x'; 5000];
    tree(
        source,
        &[
            ("src/main.rs", main_b.as_bytes()),
            ("src/util.rs", UTIL_RS.as_bytes()),
            ("src/extra.rs", b"pub fn extra() {}\n"),
            ("Cargo.toml", MINI_CARGO.as_bytes()),
            ("py/app.py", APP_PY.as_bytes()),
            ("lib/helpers.py", HELPERS_PY.as_bytes()),
            ("bin/start", RUN.as_bytes()),
            ("web/app.js", b"function f() { return 1; }\n"),
            ("logo.png", b"\x89PNG\x00\x00binary"),
            ("latin.txt", b"caf\xe9\n"),
            ("big.txt", &big),
            ("README.md", b"# mini\n"),
        ],
    )
}

#[test]
fn an_update_reads_only_new_contents_and_gives_the_bytes_of_a_first_index() {
    let mut source = MemSource::default();
    let files_a = mini(&mut source);
    let files_b = mini_b(&mut source);
    let a = scratch(&mut source, &files_a, &SMALL);

    source.reads.clear();
    source.sizes = 0;
    let b = update(
        a.inputs.clone(),
        &files_b,
        &mut source,
        &mut NoCache,
        &SMALL,
    );
    check_inputs(&b.inputs);
    assert_eq!(
        b.run.extracted, 2,
        "the changed main.rs and the new extra.rs"
    );
    assert_eq!(b.run.reused_previous, 10);
    assert_eq!(source.reads.len(), 2);
    assert_eq!(source.sizes, 2);

    let fresh = scratch(&mut source, &files_b, &SMALL);
    assert_eq!(b.inputs, fresh.inputs);
    let (graph_b, graph_fresh) = (build(&b.inputs).unwrap(), build(&fresh.inputs).unwrap());
    assert_eq!(exo_graph::encode(&graph_b), exo_graph::encode(&graph_fresh));
    assert_eq!(summary(&b.inputs), summary(&fresh.inputs));
    // The graph did change: A's bytes are others.
    assert_ne!(
        exo_graph::encode(&build(&a.inputs).unwrap()),
        exo_graph::encode(&graph_b)
    );

    // And back again, from B to A.
    let back = update(b.inputs, &files_a, &mut source, &mut NoCache, &SMALL);
    assert_eq!(back.inputs, a.inputs);
}

#[test]
fn a_cache_serves_a_second_run_and_a_new_commit() {
    let mut source = MemSource::default();
    let files_a = mini(&mut source);
    let files_b = mini_b(&mut source);
    let mut cache = MemCache::default();
    let first = update(Inputs::default(), &files_a, &mut source, &mut cache, &SMALL);
    assert_eq!(first.run.extracted, 12);
    assert_eq!(cache.entries.len(), 12);
    assert!(cache.bytes() > 0);

    source.reads.clear();
    let again = update(Inputs::default(), &files_a, &mut source, &mut cache, &SMALL);
    assert_eq!((again.run.extracted, again.run.reused_cache), (0, 12));
    assert!(source.reads.is_empty());
    assert_eq!(again.inputs, first.inputs);

    let b = update(Inputs::default(), &files_b, &mut source, &mut cache, &SMALL);
    assert_eq!((b.run.extracted, b.run.reused_cache), (2, 10));
    assert_eq!(b.inputs, scratch(&mut source, &files_b, &SMALL).inputs);
    assert_eq!(cache.entries.len(), 14);

    // A damaged record, and one filed under another content's id, are misses.
    let victim = b.inputs.oids[0];
    let other = cache
        .entries
        .iter()
        .find(|e| e.0 != victim)
        .unwrap()
        .1
        .clone();
    for entry in &mut cache.entries {
        if entry.0 == victim {
            entry.1 = other.clone();
        } else if entry.0 == b.inputs.oids[1] {
            let last = entry.1.len() - 1;
            entry.1[last] ^= 1;
        }
    }
    let healed = update(Inputs::default(), &files_b, &mut source, &mut cache, &SMALL);
    assert_eq!((healed.run.extracted, healed.run.reused_cache), (2, 10));
    assert_eq!(healed.inputs, b.inputs);
    let after = update(Inputs::default(), &files_b, &mut source, &mut cache, &SMALL);
    assert_eq!(after.run.extracted, 0, "the misses were written again");
}

#[test]
fn a_record_is_reused_only_where_the_path_asks_for_the_same_reading() {
    let mut source = MemSource::default();
    let script = b"#!/usr/bin/env python3\ndef main():\n    pass\n";
    let a = tree(
        &mut source,
        &[
            ("bin/run", script),
            ("Cargo.toml", MINI_CARGO.as_bytes()),
            ("x.rs", b"fn x() {}\n"),
        ],
    );
    let first = scratch(&mut source, &a, &SMALL);
    assert_eq!(
        first
            .inputs
            .metas
            .iter()
            .filter(|m| m.lang == lang("python"))
            .count(),
        1
    );

    // Moved to another name without an extension: the remembered `#!` line answers.
    source.reads.clear();
    let b = tree(
        &mut source,
        &[
            ("tools/go", script),
            ("sub/Cargo.toml", MINI_CARGO.as_bytes()),
            ("y.rs", b"fn x() {}\n"),
        ],
    );
    let moved = update(first.inputs.clone(), &b, &mut source, &mut NoCache, &SMALL);
    assert!(source.reads.is_empty());
    assert_eq!(moved.inputs, scratch(&mut source, &b, &SMALL).inputs);

    // Given an extension, a manifest that is one no more, and Rust under a Python name:
    // each is read again, and the result is that of a first index.
    source.reads.clear();
    let c = tree(
        &mut source,
        &[
            ("bin/run.rs", script),
            ("Cargo.toml.bak", MINI_CARGO.as_bytes()),
            ("x.py", b"fn x() {}\n"),
        ],
    );
    let renamed = update(first.inputs.clone(), &c, &mut source, &mut NoCache, &SMALL);
    assert_eq!(source.reads.len(), 3);
    let fresh = scratch(&mut source, &c, &SMALL);
    assert_eq!(renamed.inputs, fresh.inputs);
    assert_eq!(summary(&renamed.inputs).deps, 0);
    let snap = snapshot(&renamed.inputs);
    let script_entry = snap
        .entries
        .iter()
        .find(|e| e.path == "bin/run.rs")
        .unwrap();
    assert_eq!(script_entry.lang.as_deref(), Some("rust"));

    // One content at two paths that ask for different parsers: the smallest path
    // decides for both, as in the reference.
    let d = tree(
        &mut source,
        &[
            ("b.rs", b"def f():\n    pass\n"),
            ("a.py", b"def f():\n    pass\n"),
        ],
    );
    let both = scratch(&mut source, &d, &SMALL);
    let snap = snapshot(&both.inputs);
    assert_eq!(snap.entries[0].lang.as_deref(), Some("python"));
    assert_eq!(snap.entries[1].lang.as_deref(), Some("python"));
    assert_eq!(both.run.extracted, 1);
    assert_eq!(build(&both.inputs).unwrap().symbol_count(), 2);

    // A size limit that changed is honoured without trusting old records.
    let wide = Options {
        max_text_bytes: 1 << 20,
    };
    let files = mini(&mut source);
    let narrow_run = scratch(&mut source, &files, &SMALL);
    let widened = update(
        narrow_run.inputs.clone(),
        &files,
        &mut source,
        &mut NoCache,
        &wide,
    );
    assert_eq!(widened.run.extracted, 1, "big.txt is text now");
    assert_eq!(widened.inputs, scratch(&mut source, &files, &wide).inputs);
    let tiny = Options { max_text_bytes: 10 };
    let narrowed = update(widened.inputs, &files, &mut source, &mut NoCache, &tiny);
    assert_eq!(narrowed.inputs, scratch(&mut source, &files, &tiny).inputs);
}

const PRICING_PROTO: &[u8] = b"syntax = \"proto3\";\npackage acme.v1;\nservice Pricing {\n  rpc Get (A) returns (B);\n}\nmessage A { int64 n = 1; }\n";
const OPENAPI_YAML: &[u8] = b"openapi: 3.0.0\npaths:\n  /v1/users/{id}:\n    get: {}\n";
const OPENAPI_JSON: &[u8] =
    b"{\"openapi\": \"3.0.0\", \"paths\": {\"/v1/users/{id}\": {\"get\": {}}}}\n";
const REQUIREMENTS: &[u8] = b"flask==2.0\nrequests>=2\n";

/// What the rest of the path decides: the interface reader by extension, and the
/// scope of a requirements file by its name.
#[test]
fn the_path_reading_follows_the_extension_and_the_requirements_name() {
    use crate::detect::{
        READS_DEV_REQUIREMENTS, READS_NOTHING_MORE, READS_OPENAPI_JSON, READS_OPENAPI_YAML,
        READS_PROTO, path_reading,
    };
    let cases: &[(&str, u8)] = &[
        ("api/pricing.proto", READS_PROTO),
        ("API/P.PROTO", READS_PROTO),
        ("openapi.yaml", READS_OPENAPI_YAML),
        ("a/b.YML", READS_OPENAPI_YAML),
        ("spec.json", READS_OPENAPI_JSON),
        ("web/package.json", READS_NOTHING_MORE),
        ("web/Package.json", READS_OPENAPI_JSON),
        ("requirements.txt", READS_NOTHING_MORE),
        ("requirements-dev.txt", READS_DEV_REQUIREMENTS),
        ("requirements/base.txt", READS_NOTHING_MORE),
        ("requirements/Test.txt", READS_DEV_REQUIREMENTS),
        ("docs-requirements.txt", READS_DEV_REQUIREMENTS),
        ("notes/dev.txt", READS_NOTHING_MORE),
        ("src/main.rs", READS_NOTHING_MORE),
        (".proto", READS_NOTHING_MORE),
        ("x.proto.", READS_NOTHING_MORE),
    ];
    for (path, want) in cases {
        assert_eq!(path_reading(path), *want, "{path}");
        assert_eq!(recipe(path, None).reading, *want, "{path}");
    }
}

/// A record is kept at a new path only if the path reads it the same way, interfaces
/// and requirements scope included; otherwise it is read again, and every run equals a
/// first index of its tree. Before, a record made at `api/pricing.proto` was kept at
/// `notes/pricing.txt` with the proto's rows, and one made at `requirements.txt` kept
/// `runtime` at `requirements-dev.txt`.
#[test]
fn a_record_is_read_again_where_the_path_reads_interfaces_or_scope_differently() {
    let moves: &[(&str, &str, &[u8], bool)] = &[
        (
            "api/pricing.proto",
            "notes/pricing.txt",
            PRICING_PROTO,
            false,
        ),
        (
            "notes/pricing.txt",
            "api/pricing.proto",
            PRICING_PROTO,
            false,
        ),
        ("api/pricing.proto", "v2/Pricing.PROTO", PRICING_PROTO, true),
        ("openapi.yaml", "openapi.txt", OPENAPI_YAML, false),
        ("openapi.yaml", "openapi.yml", OPENAPI_YAML, true),
        ("openapi.json", "openapi.yaml", OPENAPI_JSON, false),
        ("openapi.json", "spec/package.json", OPENAPI_JSON, false),
        (
            "requirements.txt",
            "requirements-dev.txt",
            REQUIREMENTS,
            false,
        ),
        (
            "requirements/dev.txt",
            "requirements/base.txt",
            REQUIREMENTS,
            false,
        ),
        (
            "requirements/base.txt",
            "requirements/prod.txt",
            REQUIREMENTS,
            true,
        ),
        (
            "requirements-test.txt",
            "requirements-lint.txt",
            REQUIREMENTS,
            true,
        ),
    ];
    for (from, to, bytes, reused) in moves {
        let mut source = MemSource::default();
        let a = tree(&mut source, &[(from, bytes)]);
        let first = scratch(&mut source, &a, &SMALL);
        let b = tree(&mut source, &[(to, bytes)]);
        let fresh = scratch(&mut source, &b, &SMALL);
        // Through the previous inputs.
        let kept = update(first.inputs.clone(), &b, &mut source, &mut NoCache, &SMALL);
        assert_eq!(kept.inputs, fresh.inputs, "{from} -> {to}");
        assert_eq!(
            kept.run.reused_previous,
            u64::from(*reused),
            "{from} -> {to}"
        );
        // Through the cache alone.
        let mut cache = MemCache::default();
        update(Inputs::default(), &a, &mut source, &mut cache, &SMALL);
        let cached = update(Inputs::default(), &b, &mut source, &mut cache, &SMALL);
        assert_eq!(cached.inputs, fresh.inputs, "{from} -> {to} (cache)");
        assert_eq!(
            cached.run.reused_cache,
            u64::from(*reused),
            "{from} -> {to} (cache)"
        );
    }
    // The rows that differed.
    let mut source = MemSource::default();
    let proto_tree = tree(&mut source, &[("api/pricing.proto", PRICING_PROTO)]);
    let txt_tree = tree(&mut source, &[("notes/pricing.txt", PRICING_PROTO)]);
    let at_proto = scratch(&mut source, &proto_tree, &SMALL);
    let at_txt = scratch(&mut source, &txt_tree, &SMALL);
    assert_eq!(at_proto.inputs.facts[0].apis.len(), 1);
    assert!(at_txt.inputs.facts[0].apis.is_empty());
    let runtime = analyze("requirements.txt", REQUIREMENTS, &SMALL);
    let dev = analyze("requirements-dev.txt", REQUIREMENTS, &SMALL);
    assert_eq!(runtime.deps[0].scope.as_deref(), Some("runtime"));
    assert_eq!(dev.deps[0].scope.as_deref(), Some("dev"));
}

#[test]
fn trouble_with_one_file_is_reported_and_the_run_goes_on() {
    let mut source = MemSource::default();
    let mut files = mini(&mut source);
    // A content the source cannot give, and one it has never heard of.
    let broken = files.iter().find(|f| f.path == "src/util.rs").unwrap().oid;
    source.broken.push(broken);
    let missing = hash_object(Kind::Blob, b"never stored");
    files.push(Listed {
        path: String::from("gone.rs"),
        oid: missing,
    });
    // A path listed twice.
    let readme = files
        .iter()
        .find(|f| f.path == "README.md")
        .unwrap()
        .clone();
    files.push(readme);

    let mut cache = MemCache::default();
    let indexed = update(Inputs::default(), &files, &mut source, &mut cache, &SMALL);
    check_inputs(&indexed.inputs);
    assert_eq!(indexed.run.duplicate_paths, 1);
    let errors: Vec<_> = indexed
        .run
        .errors
        .iter()
        .map(|e| (e.path.as_str(), e.message.as_str()))
        .collect();
    assert_eq!(errors.len(), 2);
    assert!(
        errors.contains(&("old/util_copy.rs", "corrupt: bad delta")),
        "{errors:?}"
    );
    assert!(
        errors
            .iter()
            .any(|e| e.0 == "gone.rs" && e.1.starts_with("no object"))
    );
    let report = summary(&indexed.inputs);
    assert_eq!(report.unreadable, 2);
    assert_eq!(report.files, 14);
    // Unreadable files are listed, without a parser and without rows.
    let snap = snapshot(&indexed.inputs);
    let util = snap
        .entries
        .iter()
        .find(|e| e.path == "src/util.rs")
        .unwrap();
    assert_eq!(util.lang, None);
    assert!(build(&indexed.inputs).is_ok());
    assert_eq!(cache.entries.len(), 11, "nothing is cached for them");

    // The next run tries again, from the earlier inputs or from the cache.
    source.broken.clear();
    let retried = update(indexed.inputs, &files, &mut source, &mut cache, &SMALL);
    assert_eq!(retried.run.extracted, 1);
    assert_eq!(retried.run.errors.len(), 1);
    assert_eq!(
        summary(&retried.inputs)
            .langs
            .iter()
            .find(|l| l.lang == "rust")
            .unwrap()
            .files,
        3
    );
}

#[test]
fn two_contents_with_one_short_id_do_not_meet_in_the_graph() {
    let mut a = [7u8; 20];
    let mut b = [7u8; 20];
    a[19] = 1;
    b[19] = 2;
    let (a, b) = (Oid::from_bytes(&a).unwrap(), Oid::from_bytes(&b).unwrap());
    assert_eq!(blob_id(&a), blob_id(&b));
    assert_eq!(blob_id(&a), 0x0707_0707_0707_0707);
    let mut source = MemSource::default();
    source.blobs.push((a, b"fn a() {}\n".to_vec()));
    source.blobs.push((b, b"fn b() {}\n".to_vec()));
    let files = vec![
        Listed {
            path: String::from("1.rs"),
            oid: b,
        },
        Listed {
            path: String::from("2.rs"),
            oid: a,
        },
        Listed {
            path: String::from("3.rs"),
            oid: b,
        },
    ];
    let indexed = scratch(&mut source, &files, &SMALL);
    check_inputs(&indexed.inputs);
    assert_eq!(indexed.run.id_collisions, 2);
    assert_eq!(indexed.run.errors.len(), 2);
    assert_eq!(indexed.inputs.files.len(), 1);
    assert_eq!(indexed.inputs.files[0].path, "2.rs", "the smaller id stays");
    let graph = build(&indexed.inputs).unwrap();
    assert_eq!((graph.file_count(), graph.symbol_count()), (1, 1));
}

#[test]
fn an_empty_list_is_an_empty_graph() {
    let mut source = MemSource::default();
    let indexed = scratch(&mut source, &[], &SMALL);
    assert_eq!(indexed, Indexed::default());
    let graph = build(&indexed.inputs).unwrap();
    assert_eq!((graph.file_count(), graph.edge_count()), (0, 0));
    assert_eq!(summary(&indexed.inputs).files, 0);
    // Leaving a commit for an empty one keeps nothing.
    let files = mini(&mut source);
    let full = scratch(&mut source, &files, &SMALL);
    assert_eq!(
        update(full.inputs, &[], &mut source, &mut NoCache, &SMALL).inputs,
        Inputs::default()
    );
}

// ---- the edges: a tree listing, and the cache directory -------------------------------

#[test]
fn a_listing_leaves_out_submodules_and_paths_that_are_not_text() {
    let oid = hash_object(Kind::Blob, b"x");
    let listing = TreeListing {
        entries: vec![
            FileEntry {
                path: b"a.rs".to_vec(),
                mode: 0o100644,
                oid,
            },
            FileEntry {
                path: b"bad\xff.rs".to_vec(),
                mode: 0o100644,
                oid,
            },
            FileEntry {
                path: b"link".to_vec(),
                mode: 0o120000,
                oid,
            },
            FileEntry {
                path: b"vendor/lib".to_vec(),
                mode: MODE_GITLINK,
                oid,
            },
        ],
        skipped_malformed: 3,
    };
    let listed = listing_of(&listing);
    let paths: Vec<&str> = listed.files.iter().map(|f| f.path.as_str()).collect();
    assert_eq!(paths, ["a.rs", "link"]);
    assert_eq!(
        (
            listed.skipped_non_utf8,
            listed.submodules,
            listed.skipped_malformed
        ),
        (1, 1, 3)
    );
}

fn temp_dir(name: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("exo_code-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

/// The permission bits of what is at `path`.
#[cfg(unix)]
fn mode_of(path: &std::path::Path) -> u32 {
    use std::os::unix::fs::PermissionsExt as _;
    std::fs::symlink_metadata(path)
        .unwrap()
        .permissions()
        .mode()
        & 0o777
}

#[test]
fn the_cache_directory_keeps_one_file_per_content() {
    let root = temp_dir("cache");
    let record = analyze("src/a.rs", RUST_A, &Options::DEFAULT);
    let oid = hash_object(Kind::Blob, RUST_A);
    let other = hash_object(Kind::Blob, CARGO);
    let mut cache = CacheDir::new(&root);
    assert_eq!(cache.disk_usage(), (0, 0));
    assert_eq!(cache.load(&oid), None);
    assert_eq!(cache.misses, 1);
    cache.save(&oid, &record);
    cache.save(&oid, &record);
    assert_eq!((cache.written, cache.write_errors), (2, 0));
    assert_eq!(cache.load(&oid), Some(record.clone()));
    assert_eq!(cache.hits, 1);
    let bytes = encode_record(&oid.to_hex(), &record);
    assert_eq!(cache.disk_usage(), (1, bytes.len() as u64));

    // The layout, and no temporary file left behind.
    let hex = oid.to_hex();
    let file = root
        .join(format!("r{}", crate::codec::RULES_VERSION))
        .join(&hex[..2])
        .join(&hex[2..]);
    assert_eq!(std::fs::read(&file).unwrap(), bytes);
    assert_eq!(
        std::fs::read_dir(file.parent().unwrap()).unwrap().count(),
        1
    );
    // The cache is its owner's alone, however open the umask: directories 0700, records 0600.
    #[cfg(unix)]
    {
        assert_eq!(mode_of(&file), 0o600);
        assert_eq!(mode_of(file.parent().unwrap()), 0o700);
        assert_eq!(
            mode_of(&root.join(format!("r{}", crate::codec::RULES_VERSION))),
            0o700
        );
    }

    // A second handle on the same directory sees it; damage and a record under another
    // content's name are refused, then replaced.
    let mut second = CacheDir::new(&root);
    assert_eq!(second.load(&oid), Some(record.clone()));
    std::fs::write(&file, &bytes[..bytes.len() - 1]).unwrap();
    assert_eq!(second.load(&oid), None);
    std::fs::write(&file, encode_record(&other.to_hex(), &record)).unwrap();
    assert_eq!(second.load(&oid), None);
    assert_eq!(second.rejected, 2);
    // A looser record, and a looser temporary file that a stopped run left, as an
    // earlier build made them: neither lends its mode to the record written now.
    let left = file.with_extension("tmp");
    std::fs::write(&left, b"half a record").unwrap();
    #[cfg(unix)]
    for path in [&file, &left] {
        use std::os::unix::fs::PermissionsExt as _;
        std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o644)).unwrap();
    }
    second.save(&oid, &record);
    assert_eq!(second.load(&oid), Some(record.clone()));
    #[cfg(unix)]
    assert_eq!(mode_of(&file), 0o600);
    assert!(!left.exists());

    // A directory that cannot be made: the write is counted and the run goes on.
    let blocked = root.join("file");
    std::fs::write(&blocked, b"x").unwrap();
    let mut broken = CacheDir::new(&blocked);
    broken.save(&oid, &record);
    assert_eq!((broken.written, broken.write_errors), (0, 1));
    assert_eq!(broken.load(&oid), None);
    std::fs::remove_dir_all(&root).unwrap();
}

#[test]
fn the_pipeline_runs_over_the_cache_directory() {
    let root = temp_dir("pipeline");
    let mut source = MemSource::default();
    let files_a = mini(&mut source);
    let files_b = mini_b(&mut source);
    let mut cache = CacheDir::new(&root);
    let a = update(Inputs::default(), &files_a, &mut source, &mut cache, &SMALL);
    assert_eq!((a.run.extracted, cache.written, cache.misses), (12, 12, 12));
    let mut cache = CacheDir::new(&root);
    let b = update(Inputs::default(), &files_b, &mut source, &mut cache, &SMALL);
    assert_eq!(
        (b.run.extracted, b.run.reused_cache, cache.hits),
        (2, 10, 10)
    );
    assert_eq!(b.inputs, scratch(&mut source, &files_b, &SMALL).inputs);
    assert_eq!(cache.disk_usage().0, 14);
    std::fs::remove_dir_all(&root).unwrap();
}

// ---- edges between repositories (the reference's `xedge.rs` cases) ---------------

/// Derives the edges between repositories given as (id, files), and prints them.
fn xedges(repos: &[(&str, &[(&str, &str)])]) -> Vec<String> {
    let mut facts = Vec::new();
    for (name, files) in repos {
        let mut source = MemSource::default();
        let mut bytes: Vec<(&str, &[u8])> = Vec::new();
        for (path, text) in *files {
            bytes.push((path, text.as_bytes()));
        }
        let listed = tree(&mut source, &bytes);
        let indexed = update(
            Inputs::default(),
            &listed,
            &mut source,
            &mut NoCache,
            &Options::DEFAULT,
        );
        facts.push(crate::xedge::RepoFacts::from_inputs(name, &indexed.inputs));
    }
    let mut out = Vec::new();
    for x in crate::xedge::derive(&facts) {
        out.push(format!(
            "{} -> {} {} {} at {}:{} to {}:{} [{} {}]",
            x.src,
            x.dst,
            x.kind,
            x.name,
            x.src_path,
            x.src_line,
            x.dst_path,
            x.dst_line,
            x.resolver,
            x.tier
        ));
    }
    out
}

const XCORE: &[(&str, &str)] = &[
    (
        "Cargo.toml",
        "[package]\nname = \"pricing-core\"\nversion = \"0.1.0\"\n",
    ),
    (
        "py/pyproject.toml",
        "[project]\nname = \"Acme_Pricing\"\nversion = \"0.1.0\"\n",
    ),
    (
        "clients/ts/package.json",
        "{\n  \"name\": \"@acme/pricing-client\",\n  \"version\": \"0.1.0\"\n}\n",
    ),
    (
        "proto/pricing.proto",
        "syntax = \"proto3\";\npackage pricing;\nservice Pricing {\n  rpc Quote (A) returns (B);\n  rpc Watch (A) returns (B);\n}\n",
    ),
    (
        "proto/money.proto",
        "syntax = \"proto3\";\nmessage Money { int64 cents = 1; }\n",
    ),
];

#[test]
fn a_required_package_points_at_the_repository_that_provides_it() {
    let found = xedges(&[
        ("example.test/acme/core", XCORE),
        (
            "example.test/acme/payments",
            &[(
                "Cargo.toml",
                "[package]\nname = \"payments\"\nversion = \"0.3.0\"\n\n[dependencies]\npricing_core = \"0.1\"\nserde = \"1\"\n",
            )],
        ),
        (
            "example.test/acme/web",
            &[
                (
                    "package.json",
                    "{\n  \"name\": \"@acme/web\",\n  \"dependencies\": {\n    \"@acme/pricing-client\": \"^0.1.0\",\n    \"react\": \"^18\"\n  }\n}\n",
                ),
                ("tools/requirements.txt", "acme-pricing>=0.1\nrequests\n"),
            ],
        ),
    ]);
    assert_eq!(
        found,
        vec![
            "example.test/acme/payments -> example.test/acme/core package pricing-core at Cargo.toml:6 to Cargo.toml:2 [manifest 1]",
            "example.test/acme/web -> example.test/acme/core package @acme/pricing-client at package.json:4 to clients/ts/package.json:2 [manifest 1]",
            "example.test/acme/web -> example.test/acme/core package Acme_Pricing at tools/requirements.txt:1 to py/pyproject.toml:2 [manifest 1]",
        ]
    );
}

#[test]
fn packages_of_other_ecosystems_and_of_the_same_repository_do_not_match() {
    let found = xedges(&[
        (
            "a",
            &[
                (
                    "package.json",
                    "{ \"name\": \"shared\", \"dependencies\": { \"left\": \"1\" } }\n",
                ),
                ("left/package.json", "{ \"name\": \"left\" }\n"),
            ],
        ),
        (
            "b",
            &[(
                "Cargo.toml",
                "[package]\nname = \"left\"\nversion = \"1.0.0\"\n\n[dependencies]\nshared = \"1\"\n",
            )],
        ),
    ]);
    assert!(found.is_empty(), "{found:?}");
}

#[test]
fn package_names_are_compared_the_way_their_ecosystem_does() {
    use crate::xedge::package_key;
    assert_eq!(package_key("pypi", "Acme_Pricing"), "acme-pricing");
    assert_eq!(package_key("pypi", "acme.-_pricing"), "acme-pricing");
    assert_eq!(package_key("pypi", "_x__Y_"), "x-y");
    assert_eq!(package_key("pypi", "Ünï_Code"), "Ünï-code");
    assert_eq!(package_key("cargo", "pricing_core"), "pricing-core");
    assert_eq!(package_key("nuget", "Acme.Core"), "acme.core");
    assert_eq!(package_key("npm", "@Acme/Web"), "@Acme/Web");
}

#[test]
fn a_proto_import_and_a_grpc_method_literal_point_at_the_schema() {
    let found = xedges(&[
        ("example.test/acme/core", XCORE),
        (
            "example.test/acme/gateway",
            &[
                (
                    "api/gateway.proto",
                    "syntax = \"proto3\";\nimport \"proto/pricing.proto\";\nimport \"money.proto\";\nimport \"google/protobuf/empty.proto\";\nimport \"local.proto\";\n",
                ),
                ("api/local.proto", "syntax = \"proto3\";\n"),
                (
                    "client.go",
                    "package main\n\nfunc quote(cc Conn) error {\n\treturn cc.Invoke(ctx, \"/pricing.Pricing/Quote\", in, out)\n}\n",
                ),
            ],
        ),
    ]);
    assert_eq!(
        found,
        vec![
            "example.test/acme/gateway -> example.test/acme/core schema money.proto at api/gateway.proto:3 to proto/money.proto:0 [proto 2]",
            "example.test/acme/gateway -> example.test/acme/core schema pricing.Pricing at api/gateway.proto:2 to proto/pricing.proto:4 [proto 2]",
            "example.test/acme/gateway -> example.test/acme/core schema pricing.Pricing/Quote at client.go:4 to proto/pricing.proto:4 [proto 2]",
        ]
    );
}

#[test]
fn a_client_url_points_at_the_repository_that_serves_the_route() {
    let api: &[(&str, &str)] = &[
        (
            "openapi.yaml",
            "openapi: 3.0.3\npaths:\n  /v1/payments:\n    post:\n      x: 1\n  /v1/payments/{id}:\n    get:\n      x: 1\n",
        ),
        (
            "app.py",
            "@app.get(\"/v1/health\")\ndef health():\n    return requests.get(\"http://self.test/v1/health\")\n",
        ),
    ];
    let web: &[(&str, &str)] = &[(
        "src/api.ts",
        "export async function load(id: string) {\n  await fetch(`/v1/payments/${id}`);\n  await axios.post(\"https://pay.example.test/v1/payments?x=1\");\n  await fetch(\"/v1/unknown\");\n  await fetch(\"/\");\n}\n",
    )];
    let found = xedges(&[
        ("example.test/acme/payments", api),
        ("example.test/acme/web", web),
    ]);
    assert_eq!(
        found,
        vec![
            "example.test/acme/web -> example.test/acme/payments route /v1/payments at src/api.ts:3 to openapi.yaml:4 [route-literal 4]",
            "example.test/acme/web -> example.test/acme/payments route /v1/payments/{} at src/api.ts:2 to openapi.yaml:7 [route-literal 4]",
        ]
    );
}

#[test]
fn a_route_served_by_many_repositories_is_capped() {
    let server: &[(&str, &str)] = &[(
        "app.py",
        "@app.get(\"/v1/health\")\ndef health():\n    pass\n",
    )];
    let client: &[(&str, &str)] = &[(
        "c.py",
        "def check():\n    requests.get(\"http://x.test/v1/health\")\n",
    )];
    let names: Vec<String> = (0..12).map(|i| format!("example.test/s/{i:02}")).collect();
    let mut repos: Vec<(&str, &[(&str, &str)])> =
        names.iter().map(|n| (n.as_str(), server)).collect();
    repos.push(("example.test/client", client));
    let found = xedges(&repos);
    assert_eq!(found.len(), crate::xedge::ROUTE_PROVIDER_CAP);
    for (i, edge) in found.iter().enumerate() {
        assert!(
            edge.starts_with(&format!(
                "example.test/client -> example.test/s/{i:02} route /v1/health "
            )),
            "{edge}"
        );
    }
}

#[test]
fn deriving_in_another_order_gives_the_same_rows() {
    let repos: &[(&str, &[(&str, &str)])] = &[
        ("example.test/acme/core", XCORE),
        (
            "example.test/acme/payments",
            &[(
                "Cargo.toml",
                "[package]\nname = \"payments\"\nversion = \"0.3.0\"\n\n[dependencies]\npricing-core = \"0.1\"\n",
            )],
        ),
    ];
    let first = xedges(repos);
    let reversed: Vec<(&str, &[(&str, &str)])> = repos.iter().rev().copied().collect();
    assert_eq!(first.len(), 1);
    assert_eq!(first, xedges(&reversed));
}

#[test]
fn no_repositories_and_empty_repositories_give_no_rows() {
    assert!(xedges(&[]).is_empty());
    assert!(xedges(&[("a", &[]), ("b", &[("README.md", "# x\n")])]).is_empty());
    // An upper-case extension is a proto file, as SQL's LIKE has it.
    let found = xedges(&[
        (
            "a",
            &[(
                "x/API.PROTO",
                "package p;\nservice S { rpc M (A) returns (B); }\n",
            )],
        ),
        ("b", &[("c.proto", "import \"x/API.PROTO\";\n")]),
    ]);
    assert_eq!(
        found,
        vec!["b -> a schema p.S at c.proto:1 to x/API.PROTO:2 [proto 2]"]
    );
}
