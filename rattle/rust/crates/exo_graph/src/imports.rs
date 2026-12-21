//! What each file's imports bring into scope, resolved against the paths of the tree:
//! the per-language half of the reference's `src/syntax/link.rs`. Building one file's
//! imports reads paths, names and manifests only, never another file's imports.

use crate::text::{
    basename, child, concat, dirname, join, join_parts, owned, rfind_byte, split_alias, split_all,
    split_colons, split_parts, sub, trim_end_byte, trim_start_byte,
};
use crate::world::{Def, Family, Kind, LinkRef, RefKind, World};

/// What a name brought in by an import stands for.
pub(crate) enum Target {
    /// A named thing defined in one of these files.
    Item(Vec<u32>, Vec<u8>),
    /// The files themselves: `local.x` is `x` in them.
    Module(Vec<u32>),
}

/// What an import reference points at. Looked up after every file's imports are known.
pub(crate) enum EdgeTarget {
    /// The definitions of this name in these files.
    Item(Vec<u32>, Vec<u8>),
    /// The `module` symbol of this name in these files: where a module is declared.
    ModuleDecl(Vec<u32>, Vec<u8>),
    Defs(Vec<Def>),
}

/// The imports of one file, resolved against the tree.
pub(crate) struct Imports {
    /// Local name (possibly dotted, as in Python's `import a.b`) and what it stands for.
    pub(crate) named: Vec<(Vec<u8>, Target)>,
    /// Files whose definitions are visible without a qualifier, in order, each once.
    pub(crate) globs: Vec<u32>,
    /// Local names bound by imports that lead outside the tree, in order. A reference
    /// through one of them is to code this repository does not hold, and gets no edge.
    external: Vec<Vec<u8>>,
    /// For each import reference (by `local_id`): what it names.
    pub(crate) edges: Vec<(u32, EdgeTarget)>,
}

impl Imports {
    pub(crate) fn is_external(&self, name: &[u8]) -> bool {
        let mut low = 0;
        let mut high = self.external.len();
        while low < high {
            let mid = low + (high - low) / 2;
            if self.external[mid].as_slice() < name {
                low = mid + 1;
            } else {
                high = mid;
            }
        }
        match self.external.get(low) {
            Some(found) => found.as_slice() == name,
            None => false,
        }
    }
}

pub(crate) enum RustPath {
    /// A named item in one of these module files.
    Item(Vec<u32>, Vec<u8>),
    /// A module: its files, and where it is declared (the parent's files and its name).
    Module(Vec<u32>, Option<(Vec<u32>, Vec<u8>)>),
    /// Everything in these module files.
    Glob(Vec<u32>),
}

pub(crate) fn build_imports(world: &World<'_>, file: u32) -> Imports {
    let mut imports = Imports {
        named: Vec::new(),
        globs: Vec::new(),
        external: Vec::new(),
        edges: Vec::new(),
    };
    let refs = world.refs_of(file);
    // A content without a linked reference has no imports at all.
    if refs.is_empty() {
        return imports;
    }
    let family = world.family_of(file);
    for reference in refs {
        if reference.kind != RefKind::Import {
            continue;
        }
        match family {
            Family::Rust => import_rust(world, file, reference, &mut imports),
            Family::Python => import_python(world, file, reference, &mut imports),
            Family::Js => import_js(world, file, reference, &mut imports),
            Family::Go => import_go(world, reference, &mut imports),
            Family::Java => import_java(world, reference, &mut imports),
            Family::C => import_c(world, file, reference, &mut imports),
            Family::CSharp => import_csharp(world, reference, &mut imports),
            Family::Ruby => import_ruby(world, file, reference, &mut imports),
            Family::None => {}
        }
    }
    if family == Family::CSharp {
        // Files of the same namespace see each other without a `using`.
        for sym in world.syms_of(file) {
            if sym.kind != Kind::Module {
                continue;
            }
            for def in world.by_name.get(sym.name) {
                if world.kind_of(*def) == Kind::Module && def.file != file {
                    imports.globs.push(def.file);
                }
            }
        }
    }
    imports.globs.sort_unstable();
    imports.globs.dedup();
    imports.external.sort_unstable();
    imports.external.dedup();
    imports
}

fn one(file: u32) -> Vec<u32> {
    let mut files = Vec::with_capacity(1);
    files.push(file);
    files
}

fn or_alias(alias: Option<&[u8]>, name: &[u8]) -> Vec<u8> {
    match alias {
        Some(alias) => owned(alias),
        None => owned(name),
    }
}

/// The package whose name is the import path or a prefix of it at a `/`: the longest,
/// and of several equally long the last.
fn package_for<'w, 'a>(
    packages: &'w [(Vec<u8>, &'a [u8])],
    path: &[u8],
) -> Option<&'w (Vec<u8>, &'a [u8])> {
    let mut best: Option<&'w (Vec<u8>, &'a [u8])> = None;
    for package in packages {
        let name = package.0.as_slice();
        let matches = path == name
            || (path.len() > name.len() && path.starts_with(name) && path[name.len()] == b'/');
        if !matches {
            continue;
        }
        let longer = match best {
            Some(best) => name.len() >= best.0.len(),
            None => true,
        };
        if longer {
            best = Some(package);
        }
    }
    best
}

// ---- Rust ----

/// The `src` directory of the crate a file belongs to.
fn rust_src_root(world: &World<'_>, file: u32) -> Vec<u8> {
    let path = world.path_of(file);
    let mut dir = dirname(path);
    loop {
        if world.file(&child(dir, b"Cargo.toml")).is_some() {
            return child(dir, b"src");
        }
        if dir.is_empty() {
            break;
        }
        dir = dirname(dir);
    }
    // No manifest in the tree: the outermost `src` directory on the path.
    let mut prefix: Vec<u8> = Vec::new();
    for part in split_all(dirname(path), b'/') {
        prefix = child(&prefix, part);
        if part == b"src" {
            return prefix;
        }
    }
    owned(dirname(path))
}

/// The directory that holds a file's child modules.
fn rust_self_dir(world: &World<'_>, file: u32) -> Vec<u8> {
    let path = world.path_of(file);
    let name = basename(path);
    if name == b"mod.rs" || name == b"lib.rs" || name == b"main.rs" {
        return owned(dirname(path));
    }
    let stem = if name.ends_with(b".rs") {
        sub(name, 0, name.len() - 3)
    } else {
        name
    };
    child(dirname(path), stem)
}

/// True when `dir` has a module file: `dir.rs` or `dir/mod.rs`.
fn rust_is_module(world: &World<'_>, dir: &[u8]) -> bool {
    world.file(&concat(dir, b".rs")).is_some() || world.file(&child(dir, b"mod.rs")).is_some()
}

/// The files of the module whose children live in `dir`.
fn rust_module_files(world: &World<'_>, dir: &[u8], src_root: &[u8]) -> Vec<u32> {
    let mut candidates = Vec::with_capacity(2);
    if dir == src_root {
        candidates.push(child(dir, b"lib.rs"));
        candidates.push(child(dir, b"main.rs"));
    } else {
        candidates.push(concat(dir, b".rs"));
        candidates.push(child(dir, b"mod.rs"));
    }
    world.existing(&candidates)
}

pub(crate) fn rust_path(world: &World<'_>, file: u32, parts: &[&[u8]]) -> Option<RustPath> {
    let (first, after_first) = match parts.split_first() {
        Some((first, rest)) => (*first, rest),
        None => return None,
    };
    let mut rest: &[&[u8]] = after_first;
    let mut src_root = rust_src_root(world, file);
    let mut dir: Vec<u8>;
    if first == b"crate" {
        dir = owned(&src_root);
    } else if first == b"self" {
        dir = rust_self_dir(world, file);
    } else if first == b"super" {
        dir = owned(dirname(&rust_self_dir(world, file)));
        loop {
            match rest.split_first() {
                Some((next, after)) => {
                    if *next != b"super" {
                        break;
                    }
                    rest = after;
                    dir = owned(dirname(&dir));
                }
                None => break,
            }
        }
    } else {
        let own = rust_self_dir(world, file);
        if rust_is_module(world, &child(&own, first)) {
            // A child module of this file.
            rest = parts;
            dir = own;
        } else {
            let mut package_dir: Option<&[u8]> = None;
            for (package, at) in &world.cargo {
                if package.as_slice() == first {
                    package_dir = Some(at);
                    break;
                }
            }
            match package_dir {
                Some(at) => {
                    // Another crate of the same tree.
                    src_root = child(at, b"src");
                    dir = owned(&src_root);
                }
                None => return None,
            }
        }
    }
    // Descend through module files as far as the path goes.
    let mut used = 0;
    while used < rest.len() {
        let next = child(&dir, rest[used]);
        if !rust_is_module(world, &next) {
            break;
        }
        dir = next;
        used += 1;
    }
    let left = match rest.get(used..) {
        Some(left) => left,
        None => return None,
    };
    let files = rust_module_files(world, &dir, &src_root);
    let last = match left.last() {
        Some(last) => *last,
        None => {
            if files.is_empty() {
                return None;
            }
            // Where the module is declared: `mod name;` in its parent.
            let declared = match rest.last() {
                Some(name) => {
                    if used > 0 {
                        Some((
                            rust_module_files(world, dirname(&dir), &src_root),
                            owned(name),
                        ))
                    } else {
                        None
                    }
                }
                None => None,
            };
            return Some(RustPath::Module(files, declared));
        }
    };
    if files.is_empty() {
        return None;
    }
    if left.len() == 1 && last == b"*" {
        return Some(RustPath::Glob(files));
    }
    if left.len() <= 2 {
        return Some(RustPath::Item(files, owned(last)));
    }
    None
}

fn import_rust(world: &World<'_>, file: u32, reference: &LinkRef<'_>, imports: &mut Imports) {
    let (path, alias) = split_alias(reference.name);
    let parts = split_colons(path);
    let last = match parts.last() {
        Some(last) => *last,
        None => return,
    };
    let local = or_alias(alias, last);
    match rust_path(world, file, &parts) {
        Some(RustPath::Item(files, name)) => {
            imports.edges.push((
                reference.local_id,
                EdgeTarget::Item(files.clone(), name.clone()),
            ));
            imports.named.push((local, Target::Item(files, name)));
        }
        Some(RustPath::Module(files, declared)) => {
            if let Some((parent_files, name)) = declared {
                imports.edges.push((
                    reference.local_id,
                    EdgeTarget::ModuleDecl(parent_files, name),
                ));
            }
            imports.named.push((local, Target::Module(files)));
        }
        Some(RustPath::Glob(files)) => {
            imports.globs.extend_from_slice(&files);
        }
        None => {
            if last != b"*" {
                imports.external.push(local);
            }
            let first = parts[0];
            if first != b"crate" && first != b"self" && first != b"super" {
                imports.external.push(owned(first));
            }
        }
    }
}

// ---- Python ----

/// The file of the module `parts` under `root`: `root/a/b.py` or
/// `root/a/b/__init__.py`.
fn python_module(world: &World<'_>, root: &[u8], parts: &[&[u8]]) -> Option<u32> {
    if parts.is_empty() {
        return world.file(&child(root, b"__init__.py"));
    }
    let path = child(root, &join_parts(parts, b'/'));
    match world.file(&concat(&path, b".py")) {
        Some(found) => Some(found),
        None => world.file(&child(&path, b"__init__.py")),
    }
}

fn import_python(world: &World<'_>, file: u32, reference: &LinkRef<'_>, imports: &mut Imports) {
    let (path, alias) = split_alias(reference.name);
    let after_dots = trim_start_byte(path, b'.');
    let dots = path.len() - after_dots.len();
    let parts = split_parts(after_dots, b'.');
    let own_dir = dirname(world.path_of(file));
    // Where the first part may live: a relative import says exactly; an absolute one is
    // tried from the file's own directory outwards, then under `src`.
    let mut roots: Vec<&[u8]> = Vec::new();
    if dots > 0 {
        let mut dir = own_dir;
        let mut up = 1;
        while up < dots {
            dir = dirname(dir);
            up += 1;
        }
        roots.push(dir);
    } else {
        let mut dir = own_dir;
        loop {
            roots.push(dir);
            if dir.is_empty() {
                break;
            }
            dir = dirname(dir);
        }
        roots.push(b"src");
    }
    let (last, module) = match parts.split_last() {
        Some((last, module)) => (*last, module),
        None => return,
    };
    for root in &roots {
        if last == b"*" {
            if let Some(found) = python_module(world, root, module) {
                imports.globs.push(found);
                return;
            }
            continue;
        }
        // `from a import b` where `b` is a module, or `import a.b`.
        if let Some(found) = python_module(world, root, &parts) {
            let local = match alias {
                Some(alias) => owned(alias),
                None => join_parts(&parts, b'.'),
            };
            imports.named.push((local, Target::Module(one(found))));
            // The bare last part is also how `from a import b` names it.
            if alias.is_none() && parts.len() > 1 {
                imports
                    .named
                    .push((owned(last), Target::Module(one(found))));
            }
            return;
        }
        // `from a.b import c` where `c` is defined in the module `a.b`.
        if dots > 0 || !module.is_empty() {
            if let Some(found) = python_module(world, root, module) {
                imports.edges.push((
                    reference.local_id,
                    EdgeTarget::Item(one(found), owned(last)),
                ));
                imports
                    .named
                    .push((or_alias(alias, last), Target::Item(one(found), owned(last))));
                return;
            }
        }
    }
    if last != b"*" {
        imports.external.push(or_alias(alias, last));
    }
    if alias.is_none() {
        if let Some(first) = parts.first() {
            imports.external.push(owned(first));
        }
    }
}

// ---- JavaScript and TypeScript ----

const JS_EXTENSIONS: [&[u8]; 9] = [
    b".ts", b".tsx", b".d.ts", b".mts", b".cts", b".js", b".jsx", b".mjs", b".cjs",
];

/// `./x.js` in TypeScript source names `x.ts`: what is written, and what is there.
const JS_REWRITES: [(&[u8], &[u8]); 5] = [
    (b".js", b".ts"),
    (b".js", b".tsx"),
    (b".mjs", b".mts"),
    (b".cjs", b".cts"),
    (b".jsx", b".tsx"),
];

fn js_file(world: &World<'_>, path: &[u8]) -> Option<u32> {
    if let Some(found) = world.file(path) {
        return Some(found);
    }
    for (written, real) in JS_REWRITES {
        if path.ends_with(written) {
            let stem = sub(path, 0, path.len() - written.len());
            if let Some(found) = world.file(&concat(stem, real)) {
                return Some(found);
            }
        }
    }
    for extension in JS_EXTENSIONS {
        if let Some(found) = world.file(&concat(path, extension)) {
            return Some(found);
        }
    }
    let index = child(path, b"index");
    for extension in JS_EXTENSIONS {
        if let Some(found) = world.file(&concat(&index, extension)) {
            return Some(found);
        }
    }
    None
}

fn js_module(world: &World<'_>, file: u32, specifier: &[u8]) -> Option<u32> {
    let own_dir = dirname(world.path_of(file));
    if specifier.starts_with(b"./")
        || specifier.starts_with(b"../")
        || specifier == b"."
        || specifier == b".."
    {
        return match join(own_dir, specifier) {
            Some(path) => js_file(world, &path),
            None => None,
        };
    }
    // A package of the same tree, by the name its package.json provides.
    let (name, dir) = match package_for(&world.npm, specifier) {
        Some(package) => (package.0.as_slice(), package.1),
        None => return None,
    };
    let rest = trim_start_byte(sub(specifier, name.len(), specifier.len()), b'/');
    if rest.is_empty() {
        let entries: [&[u8]; 3] = [b"index", b"src/index", b"lib/index"];
        for entry in entries {
            if let Some(found) = js_file(world, &child(dir, entry)) {
                return Some(found);
            }
        }
        return None;
    }
    match js_file(world, &child(dir, rest)) {
        Some(found) => Some(found),
        None => js_file(world, &child(&child(dir, b"src"), rest)),
    }
}

fn import_js(world: &World<'_>, file: u32, reference: &LinkRef<'_>, imports: &mut Imports) {
    let (path, alias) = split_alias(reference.name);
    let (specifier, item) = match rfind_byte(path, b'#') {
        Some(at) => (sub(path, 0, at), Some(sub(path, at + 1, path.len()))),
        None => (path, None),
    };
    let mut local = match alias {
        Some(alias) => Some(alias),
        None => item,
    };
    if local == Some(b"*") || local == Some(b"default") {
        local = None;
    }
    let found = match js_module(world, file, specifier) {
        Some(found) => found,
        None => {
            if let Some(local) = local {
                imports.external.push(owned(local));
            }
            return;
        }
    };
    let item = match item {
        Some(item) => item,
        None => return,
    };
    let whole = item == b"*" || item == b"default";
    match local {
        Some(local) => {
            if whole {
                // A namespace or default import: `ns.name` is `name` in that file.
                imports
                    .named
                    .push((owned(local), Target::Module(one(found))));
            } else {
                imports.edges.push((
                    reference.local_id,
                    EdgeTarget::Item(one(found), owned(item)),
                ));
                imports
                    .named
                    .push((owned(local), Target::Item(one(found), owned(item))));
            }
        }
        None => {
            // `export * from "./x"`: everything there is visible through this file.
            if item == b"*" {
                imports.globs.push(found);
            }
        }
    }
}

// ---- Go ----

/// The Go files directly in a directory.
fn go_files(world: &World<'_>, dir: &[u8]) -> Vec<u32> {
    let mut files = Vec::new();
    for def in world.by_dir.get(dir) {
        let is_go = match world.files.get(def.file as usize) {
            Some(file) => file.lang == b"go",
            None => false,
        };
        if is_go {
            files.push(def.file);
        }
    }
    files
}

fn go_package_files(world: &World<'_>, import_path: &[u8]) -> Vec<u32> {
    // Inside a module the tree declares.
    if let Some(package) = package_for(&world.go, import_path) {
        let rest = sub(import_path, package.0.len(), import_path.len());
        return go_files(world, &child(package.1, trim_start_byte(rest, b'/')));
    }
    // No go.mod in the tree: the longest tail of the import path that is a directory
    // with Go files, at least two parts long so `fmt` is never a match.
    let parts = split_all(import_path, b'/');
    let mut start = 0;
    while start + 1 < parts.len() {
        let tail = match parts.get(start..) {
            Some(tail) => join_parts(tail, b'/'),
            None => break,
        };
        let files = go_files(world, &tail);
        if !files.is_empty() {
            return files;
        }
        start += 1;
    }
    Vec::new()
}

fn import_go(world: &World<'_>, reference: &LinkRef<'_>, imports: &mut Imports) {
    let (path, alias) = split_alias(reference.name);
    let files = go_package_files(world, path);
    // The package clause is what the import points at, and gives the local name.
    let mut package: Option<Def> = None;
    for file in &files {
        let syms = world.syms_of(*file);
        let mut local = 0;
        while local < syms.len() && package.is_none() {
            if syms[local].kind == Kind::Module {
                package = Some(Def {
                    file: *file,
                    local: local as u32,
                });
            }
            local += 1;
        }
        if package.is_some() {
            break;
        }
    }
    let local = match alias {
        Some(alias) => {
            if alias == b"_" {
                return;
            }
            if alias == b"." {
                imports.globs.extend_from_slice(&files);
                return;
            }
            owned(alias)
        }
        None => match package {
            Some(package) => match world.syms_of(package.file).get(package.local as usize) {
                Some(sym) => owned(sym.name),
                None => owned(basename(path)),
            },
            None => owned(basename(path)),
        },
    };
    if files.is_empty() {
        imports.external.push(local);
        return;
    }
    if let Some(package) = package {
        let mut defs = Vec::with_capacity(1);
        defs.push(package);
        imports
            .edges
            .push((reference.local_id, EdgeTarget::Defs(defs)));
    }
    imports.named.push((local, Target::Module(files)));
}

// ---- Java ----

fn import_java(world: &World<'_>, reference: &LinkRef<'_>, imports: &mut Imports) {
    let parts = split_parts(reference.name, b'.');
    let (last, package) = match parts.split_last() {
        Some((last, package)) => (*last, package),
        None => return,
    };
    if last == b"*" {
        // Every class of the package: the files of any directory that ends with it.
        let tail = join_parts(package, b'/');
        let mut position = 0;
        while position < world.by_dir.keys.len() {
            let dir = world.by_dir.keys[position];
            let at_boundary = dir.len() > tail.len()
                && dir.ends_with(&tail)
                && dir[dir.len() - tail.len() - 1] == b'/';
            if dir == tail.as_slice() || at_boundary {
                for def in world.by_dir.at(position) {
                    let is_java = match world.files.get(def.file as usize) {
                        Some(file) => file.lang == b"java",
                        None => false,
                    };
                    if is_java {
                        imports.globs.push(def.file);
                    }
                }
            }
            position += 1;
        }
        return;
    }
    let files = world.files_ending_with(&concat(&join_parts(&parts, b'/'), b".java"));
    if !files.is_empty() {
        imports.edges.push((
            reference.local_id,
            EdgeTarget::Item(files.clone(), owned(last)),
        ));
        imports
            .named
            .push((owned(last), Target::Item(files, owned(last))));
        return;
    }
    // `import static a.b.C.member;`
    if package.len() >= 2 {
        let files = world.files_ending_with(&concat(&join_parts(package, b'/'), b".java"));
        if !files.is_empty() {
            imports.edges.push((
                reference.local_id,
                EdgeTarget::Item(files.clone(), owned(last)),
            ));
            imports
                .named
                .push((owned(last), Target::Item(files, owned(last))));
            return;
        }
    }
    imports.external.push(owned(last));
}

// ---- C and C++ ----

fn import_c(world: &World<'_>, file: u32, reference: &LinkRef<'_>, imports: &mut Imports) {
    let name = trim_end_byte(trim_start_byte(reference.name, b'<'), b'>');
    let own_dir = dirname(world.path_of(file));
    if let Some(path) = join(own_dir, name) {
        if let Some(found) = world.file(&path) {
            imports.globs.push(found);
            return;
        }
    }
    // Through an include path the tree does not spell out: by the path's tail.
    let tail = match join(b"", name) {
        Some(tail) => tail,
        None => return,
    };
    let mut found = world.files_ending_with(&tail);
    found.truncate(4);
    imports.globs.extend_from_slice(&found);
}

// ---- C# ----

/// The files that declare a namespace, in path order.
fn namespace_files(world: &World<'_>, namespace: &[u8]) -> Vec<u32> {
    let mut files: Vec<u32> = Vec::new();
    for def in world.by_name.get(namespace) {
        if world.kind_of(*def) == Kind::Module {
            files.push(def.file);
        }
    }
    files.dedup();
    files
}

fn import_csharp(world: &World<'_>, reference: &LinkRef<'_>, imports: &mut Imports) {
    let (path, alias) = split_alias(reference.name);
    let files = namespace_files(world, path);
    if !files.is_empty() {
        match alias {
            Some(alias) => imports.named.push((owned(alias), Target::Module(files))),
            None => imports.globs.extend_from_slice(&files),
        }
        return;
    }
    // `using Alias = Namespace.Type;` and `using static Namespace.Type;`
    if let Some(dot) = rfind_byte(path, b'.') {
        let item = sub(path, dot + 1, path.len());
        let files = namespace_files(world, sub(path, 0, dot));
        if !files.is_empty() {
            imports.edges.push((
                reference.local_id,
                EdgeTarget::Item(files.clone(), owned(item)),
            ));
            imports
                .named
                .push((or_alias(alias, item), Target::Item(files, owned(item))));
        }
    }
}

// ---- Ruby ----

fn import_ruby(world: &World<'_>, file: u32, reference: &LinkRef<'_>, imports: &mut Imports) {
    let name = reference.name;
    let with_extension = if name.ends_with(b".rb") {
        owned(name)
    } else {
        concat(name, b".rb")
    };
    if name.first() == Some(&b'.') {
        let own_dir = dirname(world.path_of(file));
        if let Some(path) = join(own_dir, &with_extension) {
            if let Some(found) = world.file(&path) {
                imports.globs.push(found);
            }
        }
        return;
    }
    // On the load path: `lib/` first, then any file the path's tail names.
    let on_path = match world.file(&child(b"lib", &with_extension)) {
        Some(found) => Some(found),
        None => world.file(&with_extension),
    };
    if let Some(found) = on_path {
        imports.globs.push(found);
        return;
    }
    let mut found = world.files_ending_with(&with_extension);
    found.truncate(4);
    imports.globs.extend_from_slice(&found);
}
