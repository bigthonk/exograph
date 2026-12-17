//! Which parser a file gets: by extension first, by a few well-known file names second,
//! and by a `#!` line last. Everything else has no language and is indexed as text only.

/// The last path segment.
pub(crate) fn basename(path: &str) -> &str {
    path.rsplit('/').next().unwrap_or(path)
}

/// The directory of a path, without a trailing slash; empty for a top-level file.
pub(crate) fn dirname(path: &str) -> &str {
    match path.rfind('/') {
        Some(at) => &path[..at],
        None => "",
    }
}

/// The extension of a file name, lowercased, without the dot. A leading dot (`.bashrc`)
/// is not an extension.
pub(crate) fn extension(path: &str) -> Option<String> {
    let name = basename(path);
    let at = name.rfind('.')?;
    if at == 0 || at + 1 == name.len() {
        return None;
    }
    Some(name[at + 1..].to_ascii_lowercase())
}

fn by_extension(ext: &str) -> Option<&'static str> {
    Some(match ext {
        "rs" => "rust",
        "py" | "pyi" | "pyw" => "python",
        "js" | "jsx" | "mjs" | "cjs" => "javascript",
        "ts" | "mts" | "cts" => "typescript",
        "tsx" => "tsx",
        "go" => "go",
        "java" => "java",
        "c" | "h" => "c",
        "cc" | "cpp" | "cxx" | "c++" | "hpp" | "hh" | "hxx" | "h++" | "ipp" | "tpp" | "inl" => {
            "cpp"
        }
        "cs" => "c_sharp",
        "rb" | "rake" | "gemspec" => "ruby",
        _ => return None,
    })
}

fn by_name(name: &str) -> Option<&'static str> {
    match name {
        "Gemfile" | "Rakefile" | "Guardfile" | "Vagrantfile" => Some("ruby"),
        _ => None,
    }
}

/// The interpreter named by a `#!` line: `/usr/bin/env python3` and `/usr/bin/python3`
/// both give `python3`.
fn shebang_interpreter(bytes: &[u8]) -> Option<&str> {
    let rest = bytes.strip_prefix(b"#!")?;
    let end = rest
        .iter()
        .position(|b| *b == b'\n')
        .unwrap_or(rest.len())
        .min(256);
    let line = std::str::from_utf8(&rest[..end]).ok()?;
    let mut words = line.split_whitespace();
    let first = basename(words.next()?);
    if first != "env" {
        return Some(first);
    }
    // `env -S node --flag`, `env VAR=1 python`: skip options and assignments.
    words
        .find(|w| !w.starts_with('-') && !w.contains('='))
        .map(basename)
}

fn by_shebang(bytes: &[u8]) -> Option<&'static str> {
    let interpreter = shebang_interpreter(bytes)?;
    // `python3.12` and `ruby3.3` name the same parsers as the bare names.
    let stem = interpreter.trim_end_matches(|c: char| c.is_ascii_digit() || c == '.');
    match stem {
        "python" | "pypy" => Some("python"),
        "node" | "nodejs" => Some("javascript"),
        "ruby" => Some("ruby"),
        _ => None,
    }
}

pub(crate) fn detect_lang(path: &str, bytes: &[u8]) -> Option<&'static str> {
    if let Some(ext) = extension(path) {
        // A file with an extension is what its extension says, or nothing: a `.txt` that
        // starts with `#!` stays text.
        return by_extension(&ext);
    }
    by_name(basename(path)).or_else(|| by_shebang(bytes))
}

/// Languages that can refer to each other's definitions. References are only linked to
/// definitions in the same family.
pub(crate) fn family(lang: &str) -> &'static str {
    match lang {
        "javascript" | "typescript" | "tsx" => "js",
        "c" | "cpp" => "c",
        "rust" => "rust",
        "python" => "python",
        "go" => "go",
        "java" => "java",
        "c_sharp" => "c_sharp",
        "ruby" => "ruby",
        _ => "",
    }
}

#[cfg(test)]
mod tests {
    use super::*;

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
            ("", None),
        ];
        for (path, want) in cases {
            assert_eq!(detect_lang(path, b""), *want, "{path}");
        }
    }

    #[test]
    fn a_shebang_decides_only_without_an_extension() {
        assert_eq!(
            detect_lang("bin/run", b"#!/usr/bin/env python3\nprint(1)\n"),
            Some("python")
        );
        assert_eq!(
            detect_lang("bin/run", b"#!/usr/bin/python3.12\n"),
            Some("python")
        );
        assert_eq!(
            detect_lang("bin/cli", b"#!/usr/bin/env -S node --no-warnings\n"),
            Some("javascript")
        );
        assert_eq!(detect_lang("bin/tool", b"#!/usr/bin/ruby\n"), Some("ruby"));
        assert_eq!(detect_lang("bin/dev", b"#!/bin/sh\nexec node x\n"), None);
        assert_eq!(detect_lang("bin/dev.sh", b"#!/usr/bin/env python\n"), None);
        assert_eq!(detect_lang("notes.txt", b"#!/usr/bin/env python\n"), None);
        assert_eq!(detect_lang("bin/x", b"#!"), None);
        assert_eq!(detect_lang("bin/x", b"#!/usr/bin/env"), None);
        assert_eq!(detect_lang("bin/x", b"\xff\xfe#!python"), None);
        assert_eq!(detect_lang("bin/x", b"#!/usr/bin/\xff\xfe\n"), None);
    }

    #[test]
    fn path_helpers() {
        assert_eq!(basename("a/b/c.rs"), "c.rs");
        assert_eq!(basename("c.rs"), "c.rs");
        assert_eq!(dirname("a/b/c.rs"), "a/b");
        assert_eq!(dirname("c.rs"), "");
        assert_eq!(extension("a/b.tar.GZ").as_deref(), Some("gz"));
        assert_eq!(extension("a.b/c"), None);
        assert_eq!(family("tsx"), family("javascript"));
        assert_ne!(family("python"), family("ruby"));
        assert_eq!(family("cobol"), "");
    }
}
