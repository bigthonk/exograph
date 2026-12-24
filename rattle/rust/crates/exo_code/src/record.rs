//! Everything kept about one file content, and the pure function that makes it from the
//! content's bytes: the reference's `text::classify` and `syntax::extract`, joined, with
//! `exo_syntax`'s rows adapted to `exo_graph`'s fact types.

use exo_graph::{ApiFact, DepFact, RefFact, SymFact};

use crate::detect::{Lang, ManifestKind, recipe, shebang_lang};

/// Default of the reference's `[index] max_text_bytes`.
pub const DEFAULT_MAX_TEXT_BYTES: u64 = 2_097_152;

/// What a run may be told.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Options {
    /// A larger content is not read at all (`skipped oversize`).
    pub max_text_bytes: u64,
}

impl Options {
    pub const DEFAULT: Options = Options {
        max_text_bytes: DEFAULT_MAX_TEXT_BYTES,
    };
}

/// Whether a content is text, and if not, why (the reference's `TextSkip`, first
/// reason in this order), or that it could not be read.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TextClass {
    Text,
    /// Larger than `max_text_bytes`.
    Oversize,
    /// A NUL byte in the first 8000 bytes.
    Binary,
    NotUtf8,
    /// The object could not be read. Never cached; the next run tries again.
    Unreadable,
}

/// What the parser made of a text content: the reference's `blob.parse`, with its
/// `failed` split by reason and one value more for a language without a scanner here.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Parse {
    /// No parser for this content.
    None,
    Ok,
    /// Rows were extracted and the scanner saw that something was wrong.
    Partial,
    /// A language of the reference that `exo_syntax` does not read yet: no rows.
    Unsupported,
    /// The reference's `failed`, no rows: larger than 4 MiB,
    FailedTooLarge,
    /// brackets nested deeper than 5000,
    FailedNesting,
    /// very long lines (minified or generated),
    FailedLongLines,
    /// or not UTF-8 (cannot happen for a content classed as text).
    FailedNotUtf8,
}

impl Parse {
    /// The reference's `blob.parse` column; `None` for [`Parse::Unsupported`], which the
    /// reference does not have.
    pub fn reference_text(self) -> Option<&'static str> {
        match self {
            Parse::None => Some("none"),
            Parse::Ok => Some("ok"),
            Parse::Partial => Some("partial"),
            Parse::Unsupported => None,
            Parse::FailedTooLarge
            | Parse::FailedNesting
            | Parse::FailedLongLines
            | Parse::FailedNotUtf8 => Some("failed"),
        }
    }
}

/// The facts about one content that are not rows: a `blob` row of the reference and
/// what this pipeline needs to reuse the rows at another path.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct BlobMeta {
    /// Bytes of content.
    pub size: u64,
    /// The reference's `blob.lines`; 0 when not text.
    pub lines: u64,
    pub class: TextClass,
    /// The parser the content's `#!` line names. Only asked when the path has no
    /// extension, and kept so that a new path needs no second read.
    pub shebang: Option<Lang>,
    /// The parser chosen (`blob.lang`); `None` when not text.
    pub lang: Option<Lang>,
    /// The manifest format the content was read as, by its path.
    pub manifest: Option<ManifestKind>,
    pub parse: Parse,
    /// True when `manifest` names a format that was read (rows may still be none).
    pub manifest_read: bool,
    /// What the rest of the path decided ([`crate::detect::path_reading`]); 0 when not
    /// text.
    pub reading: u8,
}

/// One content: its meta facts and its rows, in `local_id` order from 0 without gaps.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Record {
    pub meta: BlobMeta,
    pub syms: Vec<SymFact>,
    pub refs: Vec<RefFact>,
    pub deps: Vec<DepFact>,
    /// The `api` rows: the routes the code declares, then those of an OpenAPI document
    /// or a `.proto` file.
    pub apis: Vec<ApiFact>,
}

impl Record {
    /// A record without rows for a content that is not text.
    pub fn not_text(size: u64, class: TextClass) -> Record {
        Record {
            meta: BlobMeta {
                size,
                lines: 0,
                class,
                shebang: None,
                lang: None,
                manifest: None,
                parse: Parse::None,
                manifest_read: false,
                reading: 0,
            },
            syms: Vec::new(),
            refs: Vec::new(),
            deps: Vec::new(),
            apis: Vec::new(),
        }
    }
}

/// The reference's `git::is_binary`: a NUL byte in the first 8000 bytes.
pub fn is_binary(bytes: &[u8]) -> bool {
    let mut i = 0;
    while i < bytes.len() && i < 8000 {
        if bytes[i] == 0 {
            return true;
        }
        i += 1;
    }
    false
}

/// The reference's `text::classify`.
pub fn classify(bytes: &[u8], max_text_bytes: u64) -> TextClass {
    if bytes.len() as u64 > max_text_bytes {
        TextClass::Oversize
    } else if is_binary(bytes) {
        TextClass::Binary
    } else if core::str::from_utf8(bytes).is_err() {
        TextClass::NotUtf8
    } else {
        TextClass::Text
    }
}

/// The reference's `text::count_lines`: the number of `\n` bytes, plus one when the
/// content does not end with one.
pub fn count_lines(bytes: &[u8]) -> u64 {
    let mut newlines: u64 = 0;
    for byte in bytes {
        if *byte == b'\n' {
            newlines += 1;
        }
    }
    match bytes.last() {
        None => 0,
        Some(b'\n') => newlines,
        Some(_) => newlines + 1,
    }
}

fn sym_fact(sym: exo_syntax::Sym) -> SymFact {
    let (doc_start, doc_end) = match sym.doc {
        Some((start, end)) => (Some(start), Some(end)),
        None => (None, None),
    };
    SymFact {
        local_id: sym.local_id,
        parent: sym.parent,
        kind: String::from(sym.kind.as_str()),
        name: sym.name,
        qname: sym.qname,
        start_line: sym.start_line,
        end_line: sym.end_line,
        start_byte: sym.start_byte,
        end_byte: sym.end_byte,
        signature: sym.signature,
        doc_start,
        doc_end,
    }
}

fn ref_fact(reference: exo_syntax::Ref) -> RefFact {
    RefFact {
        local_id: reference.local_id,
        kind: String::from(reference.kind.as_str()),
        name: reference.name,
        enclosing: reference.enclosing,
        line: reference.line,
        start_byte: reference.start_byte,
        end_byte: reference.end_byte,
    }
}

/// The reference's `MAX_PARSE_BYTES`: larger contents are not read as interfaces.
const MAX_IFACE_BYTES: usize = 4 * 1024 * 1024;

fn api_fact(api: exo_syntax::Api) -> ApiFact {
    ApiFact {
        local_id: api.local_id,
        kind: String::from(api.kind),
        role: String::from(api.role),
        name: api.name,
        method: api.method.map(String::from),
        source: String::from(api.source),
        sym: api.sym,
        line: api.line,
    }
}

fn dep_fact(dep: exo_syntax::Dep) -> DepFact {
    DepFact {
        local_id: dep.local_id,
        ecosystem: dep.ecosystem,
        role: dep.role,
        package: dep.package,
        version: dep.version,
        scope: dep.scope,
        line: dep.line,
    }
}

/// Reads one file content as the file at `path`: the reference's `text::classify`, then
/// `syntax::extract`. Pure and total: the same arguments always give the same record,
/// and no content makes it panic.
///
/// A content that is not text has no parser and no rows, whatever its path. A language
/// or a manifest format that `exo_syntax` does not read is recorded as such, without
/// rows.
pub fn analyze(path: &str, bytes: &[u8], options: &Options) -> Record {
    let size = bytes.len() as u64;
    let class = classify(bytes, options.max_text_bytes);
    if class != TextClass::Text {
        return Record::not_text(size, class);
    }
    let shebang = shebang_lang(bytes);
    let how = recipe(path, shebang);
    let mut record = Record {
        meta: BlobMeta {
            size,
            lines: count_lines(bytes),
            class,
            shebang,
            lang: how.lang,
            manifest: how.manifest,
            parse: Parse::None,
            manifest_read: false,
            reading: how.reading,
        },
        syms: Vec::new(),
        refs: Vec::new(),
        deps: Vec::new(),
        apis: Vec::new(),
    };
    if let Some(lang) = how.lang {
        match exo_syntax::extract(lang.name(), bytes) {
            Ok(extracted) => {
                record.meta.parse = if extracted.partial {
                    Parse::Partial
                } else {
                    Parse::Ok
                };
                for sym in extracted.syms {
                    record.syms.push(sym_fact(sym));
                }
                for reference in extracted.refs {
                    record.refs.push(ref_fact(reference));
                }
                for api in extracted.apis {
                    record.apis.push(api_fact(api));
                }
            }
            Err(exo_syntax::Error::Unsupported(_)) | Err(exo_syntax::Error::UnknownLanguage) => {
                record.meta.parse = Parse::Unsupported;
            }
            Err(exo_syntax::Error::TooLarge) => record.meta.parse = Parse::FailedTooLarge,
            Err(exo_syntax::Error::NestsTooDeep) => record.meta.parse = Parse::FailedNesting,
            Err(exo_syntax::Error::LongLines) => record.meta.parse = Parse::FailedLongLines,
            Err(exo_syntax::Error::NotUtf8) => record.meta.parse = Parse::FailedNotUtf8,
        }
    }
    // The reference reads OpenAPI documents and `.proto` files of up to 4 MiB, after
    // the language walk; their imports follow the walk's references.
    if bytes.len() <= MAX_IFACE_BYTES {
        let (apis, refs) = exo_syntax::iface(path, bytes);
        for mut api in apis {
            api.local_id = record.apis.len() as u32;
            record.apis.push(api_fact(api));
        }
        for mut reference in refs {
            reference.local_id = record.refs.len() as u32;
            record.refs.push(ref_fact(reference));
        }
    }
    if how.manifest.is_some() {
        match exo_syntax::manifest(path, bytes) {
            Ok(deps) => {
                record.meta.manifest_read = true;
                for dep in deps {
                    record.deps.push(dep_fact(dep));
                }
            }
            Err(_) => {}
        }
    }
    record
}
