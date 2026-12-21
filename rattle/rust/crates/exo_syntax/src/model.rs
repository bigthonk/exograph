//! The rows: one [`Sym`] per `sym` row and one [`Ref`] per `ref` row of
//! `docs/contract/shard-v1.sql`, with the same fields as the reference's `Sym` and `Ref`
//! (`src/syntax/mod.rs`). A row's `local_id` is its position in its list.

/// The `kind` of a `sym` row. [`SymKind::as_str`] is the stored text.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum SymKind {
    Function,
    Method,
    Class,
    Struct,
    Enum,
    Interface,
    Trait,
    Module,
    Type,
    Const,
    Var,
    Field,
    Macro,
}

impl SymKind {
    pub fn as_str(self) -> &'static str {
        match self {
            SymKind::Function => "function",
            SymKind::Method => "method",
            SymKind::Class => "class",
            SymKind::Struct => "struct",
            SymKind::Enum => "enum",
            SymKind::Interface => "interface",
            SymKind::Trait => "trait",
            SymKind::Module => "module",
            SymKind::Type => "type",
            SymKind::Const => "const",
            SymKind::Var => "var",
            SymKind::Field => "field",
            SymKind::Macro => "macro",
        }
    }

    /// A kind that an `impl` block or an out-of-class method can name as its parent.
    pub fn is_container(self) -> bool {
        match self {
            SymKind::Class
            | SymKind::Struct
            | SymKind::Enum
            | SymKind::Interface
            | SymKind::Trait
            | SymKind::Type
            | SymKind::Module => true,
            SymKind::Function
            | SymKind::Method
            | SymKind::Const
            | SymKind::Var
            | SymKind::Field
            | SymKind::Macro => false,
        }
    }
}

/// The `kind` of a `ref` row. The variants are in the order of their stored texts, so
/// the derived order is the reference's order of `kind` strings.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum RefKind {
    Call,
    ClientUrl,
    Import,
    Route,
    Type,
}

impl RefKind {
    pub fn as_str(self) -> &'static str {
        match self {
            RefKind::Call => "call",
            RefKind::ClientUrl => "client_url",
            RefKind::Import => "import",
            RefKind::Route => "route",
            RefKind::Type => "type",
        }
    }
}

/// A definition: one `sym` row.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Sym {
    /// Position in [`Extracted::syms`], from 0: the row's key within its file content.
    pub local_id: u32,
    /// `local_id` of the enclosing symbol.
    pub parent: Option<u32>,
    pub kind: SymKind,
    pub name: String,
    /// Names of the enclosing symbols in this file, outermost first, joined with `.`.
    pub qname: String,
    /// 1-based, inclusive.
    pub start_line: u32,
    pub end_line: u32,
    /// Byte offsets into the file content; `end_byte` is exclusive.
    pub start_byte: u32,
    pub end_byte: u32,
    /// The declaration, whitespace collapsed.
    pub signature: Option<String>,
    /// Byte span of the doc comment (`doc_start`, `doc_end`).
    pub doc: Option<(u32, u32)>,
}

impl Sym {
    /// The `doc_start` column.
    pub fn doc_start(&self) -> Option<u32> {
        match self.doc {
            Some((start, _)) => Some(start),
            None => None,
        }
    }

    /// The `doc_end` column.
    pub fn doc_end(&self) -> Option<u32> {
        match self.doc {
            Some((_, end)) => Some(end),
            None => None,
        }
    }
}

/// An unresolved reference: one `ref` row.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Ref {
    /// Position in [`Extracted::refs`], from 0.
    pub local_id: u32,
    pub kind: RefKind,
    /// The name or literal as written, without whitespace. A call is the callee when it
    /// is a plain path (`round`, `util::round`, `self.price`), `.name` for a method of
    /// any other expression, and `name!` for a Rust macro. An import is one imported
    /// thing (`a::b::c`, `a.b.c as d`). A route is the path literal; a client URL is the
    /// literal with interpolations written `{}`.
    pub name: String,
    /// `local_id` of the symbol that contains it.
    pub enclosing: Option<u32>,
    pub line: u32,
    pub start_byte: u32,
    pub end_byte: u32,
}

/// A package named by a manifest: one `dep` row.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Dep {
    /// Position in the manifest's rows, from 0.
    pub local_id: u32,
    /// `cargo` here; the reference also has `npm`, `pypi`, `go`, `maven`, `nuget` and
    /// `gem`.
    pub ecosystem: String,
    /// `provides` or `requires`.
    pub role: String,
    pub package: String,
    /// The version as written.
    pub version: Option<String>,
    /// For `requires`: `runtime`, `dev`, `build` or `optional`.
    pub scope: Option<String>,
    /// 1-based line of the key that names the package.
    pub line: Option<u32>,
}

/// A declared interface: one `api` row.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Api {
    /// Position in its list, from 0.
    pub local_id: u32,
    /// `route` or `rpc`.
    pub kind: &'static str,
    /// `provides` (the only role the reference writes).
    pub role: &'static str,
    /// A route: the path normalised (`/v1/users/{}`); an rpc: `package.Service/Method`.
    pub name: String,
    /// The HTTP method in upper case, when the declaration says one.
    pub method: Option<&'static str>,
    /// `annotation` (a route in code), `openapi` or `proto`.
    pub source: &'static str,
    /// `local_id` of the symbol that handles the route, when known.
    pub sym: Option<u32>,
    pub line: Option<u32>,
}

/// Everything found in one file content, in file order.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Extracted {
    pub syms: Vec<Sym>,
    pub refs: Vec<Ref>,
    /// The routes the code declares (`api` rows of source `annotation`).
    pub apis: Vec<Api>,
    /// The scanner saw broken source (an unterminated literal or comment, brackets that
    /// do not pair, a declaration without its end) or reached a row cap. The reference
    /// stores `partial` for a tree with any syntax error; this flag is set for fewer
    /// files, because the scanners do not check expressions.
    pub partial: bool,
}

/// Why nothing was extracted. Each is a `failed` parse of the reference, except
/// [`Error::UnknownLanguage`].
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Error {
    /// Not a parser name of the reference.
    UnknownLanguage,
    /// A parser name of the reference with no scanner here yet.
    Unsupported(&'static str),
    NotUtf8,
    TooLarge,
    NestsTooDeep,
    LongLines,
}

impl core::fmt::Display for Error {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        match self {
            Error::UnknownLanguage => f.write_str("unknown language"),
            Error::Unsupported(lang) => {
                match f.write_str("no scanner for ") {
                    Ok(()) => f.write_str(lang),
                    Err(error) => Err(error),
                }
            }
            Error::NotUtf8 => f.write_str("content is not UTF-8"),
            Error::TooLarge => f.write_str("content is too large"),
            Error::NestsTooDeep => f.write_str("content nests too deep"),
            Error::LongLines => f.write_str("content has very long lines"),
        }
    }
}
