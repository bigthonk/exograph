//! The facts of one snapshot as the linker reads them: files in path order, the
//! symbols and references of each, and the lookups by path, directory, file name, name
//! and qualified-name tail. Everything is a sorted list searched by bisection; nothing
//! is hashed, so nothing depends on an iteration order.

use crate::facts::Normal;
use crate::text::{basename, dirname, lower_bound, owned, qname_tail};

/// Languages that can refer to each other's definitions. References are only linked to
/// definitions in the same family.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Family {
    None,
    Js,
    C,
    Rust,
    Python,
    Go,
    Java,
    CSharp,
    Ruby,
}

/// The reference's `detect::family`.
pub(crate) fn family(lang: &[u8]) -> Family {
    if lang == b"javascript" || lang == b"typescript" || lang == b"tsx" {
        Family::Js
    } else if lang == b"c" || lang == b"cpp" {
        Family::C
    } else if lang == b"rust" {
        Family::Rust
    } else if lang == b"python" {
        Family::Python
    } else if lang == b"go" {
        Family::Go
    } else if lang == b"java" {
        Family::Java
    } else if lang == b"c_sharp" {
        Family::CSharp
    } else if lang == b"ruby" {
        Family::Ruby
    } else {
        Family::None
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Kind {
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
    Other,
}

impl Kind {
    pub(crate) fn parse(kind: &[u8]) -> Kind {
        if kind == b"function" {
            Kind::Function
        } else if kind == b"method" {
            Kind::Method
        } else if kind == b"class" {
            Kind::Class
        } else if kind == b"struct" {
            Kind::Struct
        } else if kind == b"enum" {
            Kind::Enum
        } else if kind == b"interface" {
            Kind::Interface
        } else if kind == b"trait" {
            Kind::Trait
        } else if kind == b"module" {
            Kind::Module
        } else if kind == b"type" {
            Kind::Type
        } else if kind == b"const" {
            Kind::Const
        } else if kind == b"var" {
            Kind::Var
        } else if kind == b"field" {
            Kind::Field
        } else if kind == b"macro" {
            Kind::Macro
        } else {
            Kind::Other
        }
    }

    pub(crate) fn is_type(self) -> bool {
        matches!(
            self,
            Kind::Class | Kind::Struct | Kind::Enum | Kind::Interface | Kind::Trait | Kind::Type
        )
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum RefKind {
    Call,
    Import,
    Type,
}

/// A definition at a path: a file's place in path order and a `sym.local_id`. The
/// derived order is path order, then file order.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub(crate) struct Def {
    pub(crate) file: u32,
    pub(crate) local: u32,
}

pub(crate) struct LinkFile<'a> {
    pub(crate) path: &'a [u8],
    pub(crate) lang: &'a [u8],
    pub(crate) family: Family,
    /// Index into `World::syms` and `World::refs`: this file's content.
    pub(crate) slot: usize,
    /// A number per directory, for comparing directories without comparing strings.
    pub(crate) dir: u32,
}

pub(crate) struct LinkSym<'a> {
    pub(crate) kind: Kind,
    pub(crate) name: &'a [u8],
    pub(crate) qname: &'a [u8],
}

/// A `call`, `import` or `type` reference. The other kinds are not linked.
pub(crate) struct LinkRef<'a> {
    pub(crate) local_id: u32,
    pub(crate) kind: RefKind,
    pub(crate) name: &'a [u8],
    pub(crate) enclosing: Option<u32>,
}

/// Values by key: the keys in order, and for each the run of its values in order.
pub(crate) struct Index<'a> {
    pub(crate) keys: Vec<&'a [u8]>,
    starts: Vec<usize>,
    values: Vec<Def>,
}

impl<'a> Index<'a> {
    fn build(mut pairs: Vec<(&'a [u8], Def)>) -> Index<'a> {
        pairs.sort_unstable();
        let mut keys: Vec<&'a [u8]> = Vec::new();
        let mut starts: Vec<usize> = Vec::new();
        let mut values: Vec<Def> = Vec::with_capacity(pairs.len());
        for (key, value) in pairs {
            let new_key = match keys.last() {
                Some(last) => *last != key,
                None => true,
            };
            if new_key {
                keys.push(key);
                starts.push(values.len());
            }
            values.push(value);
        }
        starts.push(values.len());
        Index {
            keys,
            starts,
            values,
        }
    }

    /// The values of the key at `position` in `keys`.
    pub(crate) fn at(&self, position: usize) -> &[Def] {
        let start = match self.starts.get(position) {
            Some(start) => *start,
            None => return &[],
        };
        let end = match self.starts.get(position + 1) {
            Some(end) => *end,
            None => return &[],
        };
        match self.values.get(start..end) {
            Some(values) => values,
            None => &[],
        }
    }

    pub(crate) fn get(&self, key: &[u8]) -> &[Def] {
        let position = lower_bound(&self.keys, key);
        match self.keys.get(position) {
            Some(found) => {
                if *found == key {
                    self.at(position)
                } else {
                    &[]
                }
            }
            None => &[],
        }
    }
}

/// The part of a list in file order that is in `file`.
pub(crate) fn defs_in_file(defs: &[Def], file: u32) -> &[Def] {
    let mut low = 0;
    let mut high = defs.len();
    while low < high {
        let mid = low + (high - low) / 2;
        if defs[mid].file < file {
            low = mid + 1;
        } else {
            high = mid;
        }
    }
    let mut end = low;
    while end < defs.len() && defs[end].file == file {
        end += 1;
    }
    match defs.get(low..end) {
        Some(part) => part,
        None => &[],
    }
}

pub(crate) struct World<'a> {
    /// In path order.
    pub(crate) files: Vec<LinkFile<'a>>,
    /// The symbols of each content, in `local_id` order.
    syms: Vec<Vec<LinkSym<'a>>>,
    /// The linked references of each content, in `local_id` order.
    refs: Vec<Vec<LinkRef<'a>>>,
    /// Files directly in a directory, in path order; `Def::local` is 0.
    pub(crate) by_dir: Index<'a>,
    /// Files by their last path segment.
    pub(crate) by_base: Index<'a>,
    /// Definitions by name, in path and file order.
    pub(crate) by_name: Index<'a>,
    /// Definitions by the last two parts of their qualified name: `Client.price`.
    pub(crate) by_tail: Index<'a>,
    /// Packages the tree's own manifests provide: (name, directory of the manifest).
    pub(crate) cargo: Vec<(Vec<u8>, &'a [u8])>,
    pub(crate) go: Vec<(Vec<u8>, &'a [u8])>,
    pub(crate) npm: Vec<(Vec<u8>, &'a [u8])>,
}

impl<'a> World<'a> {
    pub(crate) fn new(normal: &Normal<'a>) -> World<'a> {
        let mut syms: Vec<Vec<LinkSym<'a>>> = Vec::with_capacity(normal.blobs.len());
        let mut refs: Vec<Vec<LinkRef<'a>>> = Vec::with_capacity(normal.blobs.len());
        for blob in &normal.blobs {
            let mut list = Vec::with_capacity(blob.syms.len());
            for sym in &blob.syms {
                list.push(LinkSym {
                    kind: Kind::parse(sym.kind.as_bytes()),
                    name: sym.name.as_bytes(),
                    qname: sym.qname.as_bytes(),
                });
            }
            syms.push(list);
            let mut list = Vec::new();
            for reference in &blob.refs {
                let kind = reference.kind.as_bytes();
                let kind = if kind == b"call" {
                    RefKind::Call
                } else if kind == b"import" {
                    RefKind::Import
                } else if kind == b"type" {
                    RefKind::Type
                } else {
                    continue;
                };
                list.push(LinkRef {
                    local_id: reference.local_id,
                    kind,
                    name: reference.name.as_bytes(),
                    enclosing: reference.enclosing,
                });
            }
            refs.push(list);
        }

        let mut dir_pairs: Vec<(&'a [u8], Def)> = Vec::with_capacity(normal.files.len());
        let mut base_pairs: Vec<(&'a [u8], Def)> = Vec::with_capacity(normal.files.len());
        let mut name_pairs: Vec<(&'a [u8], Def)> = Vec::new();
        let mut tail_pairs: Vec<(&'a [u8], Def)> = Vec::new();
        let (mut cargo, mut go, mut npm) = (Vec::new(), Vec::new(), Vec::new());
        let mut index = 0;
        while index < normal.files.len() {
            let file = &normal.files[index];
            let path = file.path.as_bytes();
            let here = Def {
                file: index as u32,
                local: 0,
            };
            dir_pairs.push((dirname(path), here));
            base_pairs.push((basename(path), here));
            let mut local = 0;
            let list: &[LinkSym<'a>] = match syms.get(file.slot) {
                Some(list) => list,
                None => &[],
            };
            while local < list.len() {
                let def = Def {
                    file: index as u32,
                    local: local as u32,
                };
                name_pairs.push((list[local].name, def));
                if let Some(tail) = qname_tail(list[local].qname, list[local].name) {
                    tail_pairs.push((tail, def));
                }
                local += 1;
            }
            // In path order, then in the manifest's own order.
            if let Some(blob) = normal.blobs.get(file.slot) {
                for dep in &blob.deps {
                    if dep.role != "provides" {
                        continue;
                    }
                    let package = dep.package.as_bytes();
                    let dir = dirname(path);
                    if dep.ecosystem == "cargo" {
                        cargo.push((dashes_to_underscores(package), dir));
                    } else if dep.ecosystem == "go" {
                        go.push((owned(package), dir));
                    } else if dep.ecosystem == "npm" {
                        npm.push((owned(package), dir));
                    }
                }
            }
            index += 1;
        }
        let by_dir = Index::build(dir_pairs);
        let mut files: Vec<LinkFile<'a>> = Vec::with_capacity(normal.files.len());
        for file in &normal.files {
            let path = file.path.as_bytes();
            let lang: &'a [u8] = match file.lang {
                Some(lang) => lang.as_bytes(),
                None => &[],
            };
            files.push(LinkFile {
                path,
                lang,
                family: family(lang),
                slot: file.slot,
                dir: lower_bound(&by_dir.keys, dirname(path)) as u32,
            });
        }
        World {
            files,
            syms,
            refs,
            by_dir,
            by_base: Index::build(base_pairs),
            by_name: Index::build(name_pairs),
            by_tail: Index::build(tail_pairs),
            cargo,
            go,
            npm,
        }
    }

    pub(crate) fn syms_of(&self, file: u32) -> &[LinkSym<'a>] {
        let slot = match self.files.get(file as usize) {
            Some(file) => file.slot,
            None => return &[],
        };
        match self.syms.get(slot) {
            Some(list) => list,
            None => &[],
        }
    }

    pub(crate) fn refs_of(&self, file: u32) -> &[LinkRef<'a>] {
        let slot = match self.files.get(file as usize) {
            Some(file) => file.slot,
            None => return &[],
        };
        match self.refs.get(slot) {
            Some(list) => list,
            None => &[],
        }
    }

    pub(crate) fn kind_of(&self, def: Def) -> Kind {
        match self.syms_of(def.file).get(def.local as usize) {
            Some(sym) => sym.kind,
            None => Kind::Other,
        }
    }

    pub(crate) fn qname_of(&self, def: Def) -> &'a [u8] {
        match self.syms_of(def.file).get(def.local as usize) {
            Some(sym) => sym.qname,
            None => &[],
        }
    }

    pub(crate) fn family_of(&self, file: u32) -> Family {
        match self.files.get(file as usize) {
            Some(file) => file.family,
            None => Family::None,
        }
    }

    pub(crate) fn path_of(&self, file: u32) -> &'a [u8] {
        match self.files.get(file as usize) {
            Some(file) => file.path,
            None => &[],
        }
    }

    /// The file at a path.
    pub(crate) fn file(&self, path: &[u8]) -> Option<u32> {
        let mut low = 0;
        let mut high = self.files.len();
        while low < high {
            let mid = low + (high - low) / 2;
            if self.files[mid].path < path {
                low = mid + 1;
            } else {
                high = mid;
            }
        }
        match self.files.get(low) {
            Some(file) => {
                if file.path == path {
                    Some(low as u32)
                } else {
                    None
                }
            }
            None => None,
        }
    }

    /// Those of `candidates` that are files, in the order given.
    pub(crate) fn existing(&self, candidates: &[Vec<u8>]) -> Vec<u32> {
        let mut found = Vec::new();
        for path in candidates {
            if let Some(file) = self.file(path) {
                found.push(file);
            }
        }
        found
    }

    /// Files whose path ends with the given path, at a directory boundary.
    pub(crate) fn files_ending_with(&self, tail: &[u8]) -> Vec<u32> {
        let mut found = Vec::new();
        for def in self.by_base.get(basename(tail)) {
            let path = self.path_of(def.file);
            let at_boundary = path.len() > tail.len()
                && path.ends_with(tail)
                && path[path.len() - tail.len() - 1] == b'/';
            if path == tail || at_boundary {
                found.push(def.file);
            }
        }
        found
    }
}

fn dashes_to_underscores(name: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(name.len());
    for byte in name {
        out.push(if *byte == b'-' { b'_' } else { *byte });
    }
    out
}
