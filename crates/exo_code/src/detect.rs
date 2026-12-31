//! Which parser a file gets: by extension first, by a few well-known file names second,
//! and by a `#!` line last (the reference's `src/syntax/detect.rs`); and which manifest
//! reader, by file name.

/// Parser names of the reference (`blob.lang`). A language's code is its place here
/// plus one; the codes are written into cache records, so the order never changes.
const LANG_NAMES: [&str; 11] = [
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

/// Manifest formats of the reference (`manifest.rs`), by the names `exo_syntax` gives
/// them. Codes as for languages.
const MANIFEST_NAMES: [&str; 10] = [
    "cargo",
    "npm",
    "pyproject",
    "setup.cfg",
    "go.mod",
    "pom",
    "gemfile",
    "csproj",
    "gemspec",
    "requirements",
];

const EXTENSIONS: [(&str, &str); 31] = [
    ("rs", "rust"),
    ("py", "python"),
    ("pyi", "python"),
    ("pyw", "python"),
    ("js", "javascript"),
    ("jsx", "javascript"),
    ("mjs", "javascript"),
    ("cjs", "javascript"),
    ("ts", "typescript"),
    ("mts", "typescript"),
    ("cts", "typescript"),
    ("tsx", "tsx"),
    ("go", "go"),
    ("java", "java"),
    ("c", "c"),
    ("h", "c"),
    ("cc", "cpp"),
    ("cpp", "cpp"),
    ("cxx", "cpp"),
    ("c++", "cpp"),
    ("hpp", "cpp"),
    ("hh", "cpp"),
    ("hxx", "cpp"),
    ("h++", "cpp"),
    ("ipp", "cpp"),
    ("tpp", "cpp"),
    ("inl", "cpp"),
    ("cs", "c_sharp"),
    ("rb", "ruby"),
    ("rake", "ruby"),
    ("gemspec", "ruby"),
];

const RUBY_FILE_NAMES: [&str; 4] = ["Gemfile", "Rakefile", "Guardfile", "Vagrantfile"];

fn code_of(names: &[&str], name: &str) -> u8 {
    let mut i = 0;
    while i < names.len() {
        if names[i] == name {
            return (i + 1) as u8;
        }
        i += 1;
    }
    0
}

/// A parser name of the reference.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Lang(u8);

impl Lang {
    pub fn from_name(name: &str) -> Option<Lang> {
        Lang::from_code(code_of(&LANG_NAMES, name))
    }

    /// From a code of 1 to 11.
    pub fn from_code(code: u8) -> Option<Lang> {
        if code >= 1 && (code as usize) <= LANG_NAMES.len() {
            Some(Lang(code))
        } else {
            None
        }
    }

    pub fn code(self) -> u8 {
        self.0
    }

    pub fn name(self) -> &'static str {
        match LANG_NAMES.get((self.0 as usize).wrapping_sub(1)) {
            Some(name) => name,
            None => "",
        }
    }
}

/// A manifest format.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct ManifestKind(u8);

impl ManifestKind {
    pub fn from_name(name: &str) -> Option<ManifestKind> {
        ManifestKind::from_code(code_of(&MANIFEST_NAMES, name))
    }

    /// From a code of 1 to 10.
    pub fn from_code(code: u8) -> Option<ManifestKind> {
        if code >= 1 && (code as usize) <= MANIFEST_NAMES.len() {
            Some(ManifestKind(code))
        } else {
            None
        }
    }

    pub fn code(self) -> u8 {
        self.0
    }

    pub fn name(self) -> &'static str {
        match MANIFEST_NAMES.get((self.0 as usize).wrapping_sub(1)) {
            Some(name) => name,
            None => "",
        }
    }

    /// The format of the manifest at `path`, by its file name.
    pub fn of_path(path: &str) -> Option<ManifestKind> {
        match exo_syntax::manifest_kind(path) {
            Some(name) => ManifestKind::from_name(name),
            None => None,
        }
    }
}

/// The last path segment.
pub fn basename(path: &str) -> &str {
    let bytes = path.as_bytes();
    let mut i = bytes.len();
    while i > 0 {
        if bytes[i - 1] == b'/' {
            break;
        }
        i -= 1;
    }
    match path.get(i..) {
        Some(name) => name,
        None => path,
    }
}

/// The extension of a file name, without the dot, as written. A leading dot
/// (`.bashrc`) is not an extension, nor is a trailing one.
fn extension(path: &str) -> Option<&[u8]> {
    let name = basename(path).as_bytes();
    let mut at = name.len();
    while at > 0 {
        if name[at - 1] == b'.' {
            break;
        }
        at -= 1;
    }
    // `at` is one past the last dot, or 0 without one.
    if at <= 1 || at == name.len() {
        return None;
    }
    name.get(at..)
}

fn by_extension(ext: &[u8]) -> Option<Lang> {
    let mut i = 0;
    while i < EXTENSIONS.len() {
        let (known, lang) = EXTENSIONS[i];
        if ext.eq_ignore_ascii_case(known.as_bytes()) {
            return Lang::from_name(lang);
        }
        i += 1;
    }
    None
}

/// What the path alone says: `Some(answer)` when the file has an extension (the answer
/// is then final, a parser or none) or a well-known name; `None` when only the content
/// can say (a `#!` line).
pub fn extension_lang(path: &str) -> Option<Option<Lang>> {
    if let Some(ext) = extension(path) {
        return Some(by_extension(ext));
    }
    let name = basename(path);
    let mut i = 0;
    while i < RUBY_FILE_NAMES.len() {
        if RUBY_FILE_NAMES[i] == name {
            return Some(Lang::from_name("ruby"));
        }
        i += 1;
    }
    None
}

/// The length of the white space character (Unicode `White_Space`, what Rust's
/// `split_whitespace` splits at) that starts at `i`, or 0.
fn ws_len(b: &[u8], i: usize) -> usize {
    let Some(&first) = b.get(i) else { return 0 };
    if (first >= 0x09 && first <= 0x0d) || first == b' ' {
        return 1;
    }
    let second = match b.get(i + 1) {
        Some(byte) => *byte,
        None => return 0,
    };
    if first == 0xc2 && (second == 0x85 || second == 0xa0) {
        return 2;
    }
    let third = match b.get(i + 2) {
        Some(byte) => *byte,
        None => return 0,
    };
    let three = match (first, second) {
        (0xe1, 0x9a) => third == 0x80,
        (0xe2, 0x80) => {
            (third >= 0x80 && third <= 0x8a) || third == 0xa8 || third == 0xa9 || third == 0xaf
        }
        (0xe2, 0x81) => third == 0x9f,
        (0xe3, 0x80) => third == 0x80,
        _ => false,
    };
    if three { 3 } else { 0 }
}

/// The next word of `line` at or after `from`: its start and end, or `None` at the end.
fn next_word(line: &[u8], from: usize) -> Option<(usize, usize)> {
    let mut start = from;
    loop {
        let skip = ws_len(line, start);
        if skip == 0 {
            break;
        }
        start += skip;
    }
    if start >= line.len() {
        return None;
    }
    let mut end = start;
    while end < line.len() && ws_len(line, end) == 0 {
        end += 1;
    }
    Some((start, end))
}

/// The part of a word after its last `/`.
fn word_basename(word: &[u8]) -> &[u8] {
    let mut i = word.len();
    while i > 0 {
        if word[i - 1] == b'/' {
            break;
        }
        i -= 1;
    }
    match word.get(i..) {
        Some(name) => name,
        None => word,
    }
}

fn contains_byte(word: &[u8], byte: u8) -> bool {
    let mut i = 0;
    while i < word.len() {
        if word[i] == byte {
            return true;
        }
        i += 1;
    }
    false
}

/// The interpreter named by a `#!` line: `/usr/bin/env python3` and `/usr/bin/python3`
/// both give `python3`.
fn shebang_interpreter(bytes: &[u8]) -> Option<&[u8]> {
    if bytes.len() < 2 || bytes[0] != b'#' || bytes[1] != b'!' {
        return None;
    }
    let mut end = 2;
    while end < bytes.len() && bytes[end] != b'\n' && end - 2 < 256 {
        end += 1;
    }
    let line = bytes.get(2..end)?;
    // The reference reads the line as text: a line that is not UTF-8 names nothing.
    if core::str::from_utf8(line).is_err() {
        return None;
    }
    let (start, stop) = next_word(line, 0)?;
    let first = word_basename(line.get(start..stop)?);
    if first != b"env" {
        return Some(first);
    }
    // `env -S node --flag`, `env VAR=1 python`: skip options and assignments.
    let mut at = stop;
    loop {
        let (start, stop) = next_word(line, at)?;
        let word = line.get(start..stop)?;
        if word.first() != Some(&b'-') && !contains_byte(word, b'=') {
            return Some(word_basename(word));
        }
        at = stop;
    }
}

/// The parser a `#!` line names, whatever the path. `python3.12` and `ruby3.3` name the
/// same parsers as the bare names.
pub fn shebang_lang(bytes: &[u8]) -> Option<Lang> {
    let interpreter = shebang_interpreter(bytes)?;
    let mut end = interpreter.len();
    while end > 0 && (interpreter[end - 1].is_ascii_digit() || interpreter[end - 1] == b'.') {
        end -= 1;
    }
    let stem = interpreter.get(..end)?;
    if stem == b"python" || stem == b"pypy" {
        Lang::from_name("python")
    } else if stem == b"node" || stem == b"nodejs" {
        Lang::from_name("javascript")
    } else if stem == b"ruby" {
        Lang::from_name("ruby")
    } else {
        None
    }
}

/// The reference's `detect_lang`: the parser for a file from its path first and its
/// first bytes second.
pub fn detect_lang(path: &str, bytes: &[u8]) -> Option<Lang> {
    match extension_lang(path) {
        Some(answer) => answer,
        None => shebang_lang(bytes),
    }
}

/// [`path_reading`]: the path asks for nothing beyond the parser and the manifest reader.
pub const READS_NOTHING_MORE: u8 = 0;
/// [`path_reading`]: a `.proto` file, read for its services and imports.
pub const READS_PROTO: u8 = 1;
/// [`path_reading`]: a `.yaml` or `.yml` file, read as an OpenAPI document.
pub const READS_OPENAPI_YAML: u8 = 2;
/// [`path_reading`]: a `.json` file other than `package.json`, read as an OpenAPI
/// document.
pub const READS_OPENAPI_JSON: u8 = 3;
/// [`path_reading`]: a requirements file whose name makes its packages `dev` ones.
pub const READS_DEV_REQUIREMENTS: u8 = 4;

/// What the rest of the path decides about the rows, beyond the parser and the
/// manifest format: which interface reader `exo_syntax::iface` runs (by the extension,
/// in any case), and whether a requirements file's packages are `dev` (its name holds
/// `dev`, `test`, `lint` or `doc`, in any case). One of the `READS_*` codes.
pub fn path_reading(path: &str) -> u8 {
    if let Some(ext) = extension(path) {
        if ext.eq_ignore_ascii_case(b"proto") {
            return READS_PROTO;
        }
        if ext.eq_ignore_ascii_case(b"yaml") || ext.eq_ignore_ascii_case(b"yml") {
            return READS_OPENAPI_YAML;
        }
        if ext.eq_ignore_ascii_case(b"json") && basename(path) != "package.json" {
            return READS_OPENAPI_JSON;
        }
    }
    if ManifestKind::of_path(path) == ManifestKind::from_name("requirements")
        && is_dev_name(basename(path))
    {
        return READS_DEV_REQUIREMENTS;
    }
    READS_NOTHING_MORE
}

/// A requirements file name that `exo_syntax` reads as `dev`.
fn is_dev_name(name: &str) -> bool {
    let lower = name.to_ascii_lowercase();
    lower.contains("dev")
        || lower.contains("test")
        || lower.contains("lint")
        || lower.contains("doc")
}

/// How the content at a path is read: with which parser, which manifest reader, and
/// what else the path decides ([`path_reading`]).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Recipe {
    pub lang: Option<Lang>,
    pub manifest: Option<ManifestKind>,
    pub reading: u8,
}

/// The recipe for `path`, given what the content's `#!` line names. A function of the
/// path and of one fact about the content, so a cached record can be checked against a
/// new path without reading the content again.
pub fn recipe(path: &str, shebang: Option<Lang>) -> Recipe {
    let lang = match extension_lang(path) {
        Some(answer) => answer,
        None => shebang,
    };
    Recipe {
        lang,
        manifest: ManifestKind::of_path(path),
        reading: path_reading(path),
    }
}
