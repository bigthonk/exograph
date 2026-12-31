//! exo_syntax: definitions and unresolved references found in source code, without a
//! grammar library.
//!
//! The Rust reference (`src/syntax` at the repository root) parses with tree-sitter and
//! its C grammars. Rattle has no C, so each language here is a hand-written lexer and a
//! scanner on top of it that produce the reference's `sym` and `ref` rows (and `dep` rows
//! for a `Cargo.toml`, a `go.mod` and a `package.json`):
//!
//! | File | Holds |
//! |---|---|
//! | `model.rs` | [`Sym`], [`Ref`], [`Dep`], [`Extracted`], [`Error`]: the rows, field for field |
//! | `manifest.rs` | `Cargo.toml` into `dep` rows, with the TOML it needs |
//! | `npm.rs` | `package.json` into `dep` rows, with the JSON it needs |
//! | `gomod.rs` | `go.mod` into `dep` rows |
//! | `text.rs` | bytes to text, whitespace, signatures, string literals, binary search |
//! | `route.rs` | the route and HTTP-client vocabulary (from the reference's `iface.rs`) |
//! | `out.rs` | what every language shares: scopes, qualified names, caps, row order |
//! | `rust_lex.rs`, `rust_scan.rs`, `rust_item.rs`, `rust_type.rs` | Rust |
//! | `py_lex.rs`, `py_scan.rs`, `py_stmt.rs` | Python |
//! | `brace.rs` | tokens and bracket pairing shared by Go, JavaScript, Java, C#, C and C++ |
//! | `go_lex.rs`, `go_scan.rs` | Go |
//! | `js_lex.rs`, `js_scan.rs`, `ts_scan.rs` | JavaScript, TypeScript and TSX |
//! | `java_lex.rs`, `java_scan.rs` | Java |
//! | `cs_lex.rs`, `cs_scan.rs` | C# |
//! | `c_lex.rs`, `c_scan.rs` | C |
//! | `cpp_scan.rs` | C++, over the tokens of `c_lex.rs` |
//! | `rb_lex.rs`, `rb_scan.rs` | Ruby |
//!
//! One entry point for source, [`extract`], and one for manifests, [`manifest`]. A language is added as a module with one function of
//! the shape `fn scan(out: &mut Out)`, and one arm in [`extract`]. `NOTES.md` lists what
//! is done, what differs from the tree-sitter output, and what the other languages need.

mod brace;
mod c_lex;
mod c_scan;
mod cpp_scan;
mod cs_lex;
mod cs_scan;
mod gem;
mod go_lex;
mod go_scan;
mod gomod;
mod iface;
mod java_lex;
mod java_scan;
mod js_lex;
mod js_scan;
mod manifest;
mod model;
mod npm;
mod out;
mod py_lex;
mod py_scan;
mod py_stmt;
mod pypi;
mod rb_lex;
mod rb_scan;
mod route;
mod rust_item;
mod rust_lex;
mod rust_scan;
mod rust_type;
mod text;
mod ts_scan;
mod xmlman;

#[cfg(test)]
mod tests;

pub use iface::iface;
pub use manifest::{
    MAX_DEPS_PER_FILE, MAX_FIELD_BYTES, MAX_MANIFEST_NESTING, manifest, manifest_kind,
};
pub use model::{Api, Dep, Error, Extracted, Ref, RefKind, Sym, SymKind};
pub use out::{
    MAX_NAME_BYTES, MAX_QNAME_BYTES, MAX_REFS_PER_FILE, MAX_SIGNATURE_BYTES, MAX_SYMS_PER_FILE,
};
pub use route::{grpc_method, normalized_route, route_is_specific, routes_match};
pub use text::signature_text;

/// Parser names of the reference (`blob.lang`), in its order.
pub const LANGUAGES: [&str; 11] = [
    "c",
    "c_sharp",
    "cpp",
    "go",
    "java",
    "javascript",
    "python",
    "ruby",
    "rust",
    "tsx",
    "typescript",
];

/// The languages this crate extracts today.
pub const SUPPORTED: [&str; 11] = [
    "c",
    "c_sharp",
    "cpp",
    "go",
    "java",
    "javascript",
    "python",
    "ruby",
    "rust",
    "tsx",
    "typescript",
];

/// Larger contents are not read at all.
pub const MAX_PARSE_BYTES: usize = 4 * 1024 * 1024;
/// Content whose brackets nest deeper than this is not read.
pub const MAX_NESTING: u32 = 5_000;
/// Content with a line longer than this is not read: it is minified or generated.
pub const MAX_LINE_BYTES: usize = 4_096;
/// Content of at least [`MEAN_LINE_MIN_BYTES`] whose lines average more than this is not
/// read either.
pub const MAX_MEAN_LINE_BYTES: usize = 200;
pub const MEAN_LINE_MIN_BYTES: usize = 4_096;

/// Extracts the definitions and references of one file content.
///
/// `language` is a parser name of [`LANGUAGES`]; `source` is the file's bytes. Pure: the
/// same arguments always give the same value. Never panics and never recurses on the
/// input's nesting; the work is linear in the input, plus a sort of the rows.
///
/// The errors are the reference's `failed` parses (no rows): content that is not UTF-8,
/// is larger than [`MAX_PARSE_BYTES`], nests deeper than [`MAX_NESTING`] or has very
/// long lines. Broken source is not an error: what could be read is returned, with
/// [`Extracted::partial`] set when the scanner saw that something was wrong.
pub fn extract(language: &str, source: &[u8]) -> Result<Extracted, Error> {
    extract_capped(language, source, MAX_SYMS_PER_FILE, MAX_REFS_PER_FILE)
}

/// [`extract`] with its row caps given: at most `max_syms` symbols and `max_refs`
/// references are kept, and a file with more is partial.
pub fn extract_capped(
    language: &str,
    source: &[u8],
    max_syms: usize,
    max_refs: usize,
) -> Result<Extracted, Error> {
    let lang = known_language(language)?;
    let mut supported = false;
    for name in SUPPORTED {
        if name == lang {
            supported = true;
        }
    }
    if !supported {
        return Err(Error::Unsupported(lang));
    }
    if source.len() > MAX_PARSE_BYTES {
        return Err(Error::TooLarge);
    }
    if core::str::from_utf8(source).is_err() {
        return Err(Error::NotUtf8);
    }
    if nests_too_deep(source) {
        return Err(Error::NestsTooDeep);
    }
    if has_very_long_lines(source) {
        return Err(Error::LongLines);
    }
    let mut out = out::Out::new(source);
    out.max_syms = if max_syms < MAX_SYMS_PER_FILE {
        max_syms
    } else {
        MAX_SYMS_PER_FILE
    };
    out.max_refs = if max_refs < MAX_REFS_PER_FILE {
        max_refs
    } else {
        MAX_REFS_PER_FILE
    };
    if lang == "rust" {
        rust_scan::scan(&mut out);
    } else if lang == "go" {
        go_scan::scan(&mut out);
    } else if lang == "c" {
        c_scan::scan(&mut out);
    } else if lang == "cpp" {
        cpp_scan::scan(&mut out);
    } else if lang == "c_sharp" {
        cs_scan::scan(&mut out);
    } else if lang == "ruby" {
        rb_scan::scan(&mut out);
    } else if lang == "java" {
        java_scan::scan(&mut out);
    } else if lang == "javascript" {
        js_scan::scan(&mut out, true, false);
    } else if lang == "tsx" {
        js_scan::scan(&mut out, true, true);
    } else if lang == "typescript" {
        js_scan::scan(&mut out, false, true);
    } else {
        py_scan::scan(&mut out);
    }
    Ok(out.finish())
}

fn known_language(language: &str) -> Result<&'static str, Error> {
    for known in LANGUAGES {
        if known == language {
            return Ok(known);
        }
    }
    Err(Error::UnknownLanguage)
}

/// True when the brackets of `src` nest deeper than [`MAX_NESTING`], counted without
/// parsing: `(`, `[` and `{` against their closers, and `<` against `>`.
///
/// Angle brackets are counted apart and start again at every `;`, `{` and `}`, because
/// `<` is also "less than" and is then never closed. Brackets inside strings and
/// comments are counted too.
pub fn nests_too_deep(src: &[u8]) -> bool {
    let mut depth: u32 = 0;
    let mut angles: u32 = 0;
    for byte in src {
        match *byte {
            b'(' | b'[' => depth = depth.saturating_add(1),
            b')' | b']' => depth = depth.saturating_sub(1),
            b'{' => {
                depth = depth.saturating_add(1);
                angles = 0;
            }
            b'}' => {
                depth = depth.saturating_sub(1);
                angles = 0;
            }
            b';' => angles = 0,
            b'<' => angles = angles.saturating_add(1),
            b'>' => angles = angles.saturating_sub(1),
            _ => {}
        }
        if depth > MAX_NESTING || angles > MAX_NESTING {
            return true;
        }
    }
    false
}

/// True when `src` has a line longer than [`MAX_LINE_BYTES`], or is at least
/// [`MEAN_LINE_MIN_BYTES`] long with lines that average more than
/// [`MAX_MEAN_LINE_BYTES`]. A line's length does not count its `\n`; a final `\n` does
/// not start another line.
pub fn has_very_long_lines(src: &[u8]) -> bool {
    let mut lines: usize = 0;
    let mut current: usize = 0;
    for byte in src {
        if *byte == b'\n' {
            lines += 1;
            current = 0;
        } else {
            current += 1;
            if current > MAX_LINE_BYTES {
                return true;
            }
        }
    }
    if current > 0 {
        lines += 1;
    }
    if lines == 0 {
        lines = 1;
    }
    src.len() >= MEAN_LINE_MIN_BYTES && src.len() / lines >= MAX_MEAN_LINE_BYTES && {
        // `len > mean * lines`, without a product that could overflow.
        let whole = src.len() / lines;
        whole > MAX_MEAN_LINE_BYTES || !src.len().is_multiple_of(lines)
    }
}
