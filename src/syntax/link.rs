//! The link step: the references of one tracked head resolved to definitions.
//!
//! No compiler runs here, so every edge says how it was found (contract 2.1):
//!
//! | Resolver | Tier | Rule |
//! |---|---|---|
//! | `import` | 2 | The name is reached through an import in the same file that resolves to a file in the tree, and exactly one definition there has it |
//! | `unique-name` | 3 | Exactly one definition of a compatible kind has the name: in the class the reference is in, by its qualified name, in the whole repository, in the same file, or in the same directory |
//! | `fuzzy` | 4 | Several candidates are left; an edge goes to each of the first [`FUZZY_CAP`] in path order |
//!
//! A relink is full: the indexer deletes a ref's edges whenever its head moves and this
//! module rebuilds them all from the `sym`, `ref` and `dep` rows of the blobs in the
//! ref's tree. Everything is read once into memory; the result depends on those rows
//! alone, never on row ids, map iteration order or the clock.

use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::rc::Rc;

use rusqlite::Connection;

use super::LinkStats;
use super::detect::{basename, dirname, family};
use crate::error::Result;

/// A reference with more candidates than this gets edges to the first ones only, in
/// path and file order.
pub const FUZZY_CAP: usize = 8;

/// How far a re-export or a transitive include is followed.
const FOLLOW_DEPTH: usize = 3;

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
enum Resolver {
    Import,
    UniqueName,
    Fuzzy,
}

impl Resolver {
    fn label(self) -> (&'static str, i64) {
        match self {
            Resolver::Import => ("import", 2),
            Resolver::UniqueName => ("unique-name", 3),
            Resolver::Fuzzy => ("fuzzy", 4),
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Kind {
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
    fn parse(kind: &str) -> Kind {
        match kind {
            "function" => Kind::Function,
            "method" => Kind::Method,
            "class" => Kind::Class,
            "struct" => Kind::Struct,
            "enum" => Kind::Enum,
            "interface" => Kind::Interface,
            "trait" => Kind::Trait,
            "module" => Kind::Module,
            "type" => Kind::Type,
            "const" => Kind::Const,
            "var" => Kind::Var,
            "field" => Kind::Field,
            "macro" => Kind::Macro,
            _ => Kind::Other,
        }
    }

    fn is_type(self) -> bool {
        matches!(
            self,
            Kind::Class | Kind::Struct | Kind::Enum | Kind::Interface | Kind::Trait | Kind::Type
        )
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum RefKind {
    Call,
    Import,
    Type,
}

struct FileRow {
    tree_id: i64,
    path: String,
    blob: i64,
    lang: String,
    family: &'static str,
    /// Index into `World::sym_lists`: the symbols of this file's content.
    slot: usize,
    /// A number per directory, for comparing directories without comparing strings.
    dir: u32,
}

struct SymRow {
    kind: Kind,
    name: String,
    qname: String,
}

struct RefRow {
    local_id: u32,
    kind: RefKind,
    name: String,
    enclosing: Option<u32>,
}

/// A definition at a path: an index into the files and a `sym.local_id`.
type DefId = (u32, u32);

/// What a name brought in by an import stands for.
#[derive(Clone, Debug)]
enum Target {
    /// A named thing defined in one of these files.
    Item(Vec<u32>, String),
    /// The files themselves: `local.x` is `x` in them.
    Module(Vec<u32>),
}

/// The imports of one file, resolved against the tree.
#[derive(Default)]
struct Imports {
    /// Local name (possibly dotted, as in Python's `import a.b`) and what it stands for.
    named: Vec<(String, Target)>,
    /// Files whose definitions are visible without a qualifier.
    globs: Vec<u32>,
    /// Local names bound by imports that lead outside the tree. A reference through one
    /// of them is to code this repository does not hold, and gets no edge.
    external: BTreeSet<String>,
    /// For each import reference (by `local_id`): what it names.
    edges: Vec<(u32, EdgeTarget)>,
}

/// What an import reference points at. Looked up after every file's imports are known,
/// so that building one file's imports never needs another's.
enum EdgeTarget {
    /// The definitions of this name in these files.
    Item(Vec<u32>, String),
    /// The `module` symbol of this name in these files: where a module is declared.
    ModuleDecl(Vec<u32>, String),
    Defs(Vec<DefId>),
}

struct World {
    /// In path order.
    files: Vec<FileRow>,
    /// The symbols of each distinct content, in `local_id` order. Slot 0 is empty and
    /// serves every content without symbols.
    sym_lists: Vec<Vec<SymRow>>,
    refs: HashMap<i64, Vec<RefRow>>,
    by_path: HashMap<String, u32>,
    /// Files directly in a directory, in path order.
    by_dir: BTreeMap<String, Vec<u32>>,
    by_base: HashMap<String, Vec<u32>>,
    /// Definitions by name, in path and file order.
    by_name: HashMap<String, Vec<DefId>>,
    /// Definitions by the last two parts of their qualified name: `Client.price`.
    by_tail: HashMap<String, Vec<DefId>>,
    /// Packages the tree's own manifests provide: (name, directory of the manifest).
    cargo: Vec<(String, String)>,
    go: Vec<(String, String)>,
    npm: Vec<(String, String)>,
    imports: RefCell<HashMap<u32, Rc<Imports>>>,
}

pub(crate) fn link(conn: &Connection, ref_id: i64) -> Result<LinkStats> {
    // The cross-repository pass reads client URL literals of every shard each time a
    // default head moves; without an index that is a scan of the whole `ref` table.
    // Contract 2: adding an index is not a contract change.
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS ref_client_url ON ref(blob_id) WHERE kind = 'client_url'",
    )?;
    // `callees` asks for the references inside one symbol. Without an index that is a
    // scan of every reference, or every edge, of the symbol's file, once per symbol
    // walked (`query::out_edges_sql`). The index holds every column that query reads
    // from `ref`, so the planner picks it without being told to and a shard that does
    // not have it yet is still answered, only slower.
    conn.execute_batch(
        "CREATE INDEX IF NOT EXISTS ref_enclosing ON ref(blob_id, enclosing, line, start_byte)",
    )?;
    let world = World::load(conn, ref_id)?;
    let mut edges: BTreeMap<(i64, u32, i64, u32), (RefKind, Resolver)> = BTreeMap::new();
    for (index, file) in world.files.iter().enumerate() {
        let Some(refs) = world.refs.get(&file.blob) else {
            continue;
        };
        let index = index as u32;
        let imports = world.imports_of(index);
        for reference in refs {
            let found = match reference.kind {
                RefKind::Import => imports
                    .edges
                    .iter()
                    .find(|(local_id, _)| *local_id == reference.local_id)
                    .map(|(_, target)| {
                        let defs = match target {
                            EdgeTarget::Item(files, name) => world.find(files, name),
                            EdgeTarget::ModuleDecl(files, name) => world
                                .find(files, name)
                                .into_iter()
                                .filter(|d| world.sym(*d).kind == Kind::Module)
                                .collect(),
                            EdgeTarget::Defs(defs) => defs.clone(),
                        };
                        world.labelled(defs, Resolver::Import)
                    })
                    .unwrap_or_default(),
                _ if file.family.is_empty() => Vec::new(),
                _ => world.resolve(index, reference, &imports),
            };
            for (def, resolver) in found {
                let key = (
                    file.tree_id,
                    reference.local_id,
                    world.files[def.0 as usize].tree_id,
                    def.1,
                );
                // One edge per pair; the stronger label wins.
                edges
                    .entry(key)
                    .and_modify(|(_, old)| *old = (*old).min(resolver))
                    .or_insert((reference.kind, resolver));
            }
        }
    }
    let mut insert = conn.prepare_cached(
        "INSERT INTO edge (ref_id, src_tree, src_ref, dst_tree, dst_sym, kind, resolver, tier)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
    )?;
    // The map iterates in primary-key order.
    for ((src_tree, src_ref, dst_tree, dst_sym), (kind, resolver)) in &edges {
        let kind = match kind {
            RefKind::Call => "call",
            RefKind::Import => "import",
            RefKind::Type => "type",
        };
        let (resolver, tier) = resolver.label();
        insert.execute((
            ref_id, src_tree, src_ref, dst_tree, dst_sym, kind, resolver, tier,
        ))?;
    }
    Ok(LinkStats {
        edges: edges.len() as u64,
    })
}

/// `a/b` + `../c/./d` = `a/c/d`. `None` when the path climbs out of the tree.
fn join(dir: &str, rel: &str) -> Option<String> {
    let mut parts: Vec<&str> = dir.split('/').filter(|s| !s.is_empty()).collect();
    for part in rel.split('/') {
        match part {
            "" | "." => {}
            ".." => {
                parts.pop()?;
            }
            _ => parts.push(part),
        }
    }
    Some(parts.join("/"))
}

fn child(dir: &str, name: &str) -> String {
    if dir.is_empty() {
        name.to_string()
    } else {
        format!("{dir}/{name}")
    }
}

/// The parts of a reference name: `a::b.c->d` gives `a`, `b`, `c`, `d`; and whether it
/// is a macro call (`name!`).
fn name_parts(name: &str) -> (Vec<&str>, bool) {
    let is_macro = name.ends_with('!');
    let name = name.trim_end_matches('!');
    let parts = name
        .split(['.', ':', '>', '-', '?'])
        .filter(|p| !p.is_empty())
        .collect();
    (parts, is_macro)
}

/// `path as alias` split.
fn split_alias(name: &str) -> (&str, Option<&str>) {
    match name.split_once(" as ") {
        Some((path, alias)) => (path.trim(), Some(alias.trim())),
        None => (name.trim(), None),
    }
}

/// True when the last two parts of `qname` are `owner` and `name`.
fn qname_has_tail(qname: &str, owner: &str, name: &str) -> bool {
    let Some(rest) = qname.strip_suffix(name) else {
        return false;
    };
    let Some(rest) = rest.strip_suffix('.') else {
        return false;
    };
    rest == owner || rest.ends_with(&format!(".{owner}"))
}

impl World {
    fn load(conn: &Connection, ref_id: i64) -> Result<World> {
        let mut files: Vec<FileRow> = Vec::new();
        {
            let mut stmt = conn.prepare(
                "SELECT t.id, t.path, t.blob_id, b.lang FROM tree t JOIN blob b ON b.id = t.blob_id
                 WHERE t.ref_id = ?1 ORDER BY t.path",
            )?;
            let rows = stmt.query_map([ref_id], |r| {
                Ok((
                    r.get::<_, i64>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, i64>(2)?,
                    r.get::<_, Option<String>>(3)?,
                ))
            })?;
            for row in rows {
                let (tree_id, path, blob, lang) = row?;
                let lang = lang.unwrap_or_default();
                files.push(FileRow {
                    tree_id,
                    path,
                    blob,
                    family: family(&lang),
                    lang,
                    slot: 0,
                    dir: 0,
                });
            }
        }
        let in_tree = "(SELECT blob_id FROM tree WHERE ref_id = ?1)";
        let mut syms: HashMap<i64, Vec<SymRow>> = HashMap::new();
        {
            let mut stmt = conn.prepare(&format!(
                "SELECT blob_id, local_id, kind, name, qname FROM sym
                 WHERE blob_id IN {in_tree} ORDER BY blob_id, local_id"
            ))?;
            let rows = stmt.query_map([ref_id], |r| {
                Ok((
                    r.get::<_, i64>(0)?,
                    r.get::<_, i64>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                    r.get::<_, String>(4)?,
                ))
            })?;
            for row in rows {
                let (blob, local_id, kind, name, qname) = row?;
                let list = syms.entry(blob).or_default();
                // `local_id` is the position; a gap would break every lookup below.
                if local_id as usize == list.len() {
                    list.push(SymRow {
                        kind: Kind::parse(&kind),
                        name,
                        qname,
                    });
                }
            }
        }
        let mut refs: HashMap<i64, Vec<RefRow>> = HashMap::new();
        {
            let mut stmt = conn.prepare(&format!(
                "SELECT blob_id, local_id, kind, name, enclosing FROM ref
                 WHERE kind IN ('call', 'import', 'type') AND blob_id IN {in_tree}
                 ORDER BY blob_id, local_id"
            ))?;
            let rows = stmt.query_map([ref_id], |r| {
                Ok((
                    r.get::<_, i64>(0)?,
                    r.get::<_, u32>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                    r.get::<_, Option<u32>>(4)?,
                ))
            })?;
            for row in rows {
                let (blob, local_id, kind, name, enclosing) = row?;
                let kind = match kind.as_str() {
                    "call" => RefKind::Call,
                    "import" => RefKind::Import,
                    _ => RefKind::Type,
                };
                refs.entry(blob).or_default().push(RefRow {
                    local_id,
                    kind,
                    name,
                    enclosing,
                });
            }
        }
        let (mut cargo, mut go, mut npm) = (Vec::new(), Vec::new(), Vec::new());
        {
            let mut stmt = conn.prepare(
                "SELECT t.path, d.ecosystem, d.package FROM dep d JOIN tree t ON t.blob_id = d.blob_id
                 WHERE t.ref_id = ?1 AND d.role = 'provides'
                 ORDER BY t.path, d.local_id",
            )?;
            let rows = stmt.query_map([ref_id], |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                ))
            })?;
            for row in rows {
                let (path, ecosystem, package) = row?;
                let dir = dirname(&path).to_string();
                match ecosystem.as_str() {
                    "cargo" => cargo.push((package.replace('-', "_"), dir)),
                    "go" => go.push((package, dir)),
                    "npm" => npm.push((package, dir)),
                    _ => {}
                }
            }
        }
        // Lookups by position from here on: a slot per content, a number per directory.
        let mut sym_lists: Vec<Vec<SymRow>> = vec![Vec::new()];
        let mut slots: HashMap<i64, usize> = HashMap::new();
        let mut dirs: HashMap<String, u32> = HashMap::new();
        for file in &mut files {
            file.slot = match slots.get(&file.blob) {
                Some(slot) => *slot,
                None => {
                    let slot = match syms.remove(&file.blob) {
                        Some(list) => {
                            sym_lists.push(list);
                            sym_lists.len() - 1
                        }
                        None => 0,
                    };
                    slots.insert(file.blob, slot);
                    slot
                }
            };
            let next = dirs.len() as u32;
            file.dir = *dirs.entry(dirname(&file.path).to_string()).or_insert(next);
        }
        let mut world = World {
            files,
            sym_lists,
            refs,
            by_path: HashMap::new(),
            by_dir: BTreeMap::new(),
            by_base: HashMap::new(),
            by_name: HashMap::new(),
            by_tail: HashMap::new(),
            cargo,
            go,
            npm,
            imports: RefCell::new(HashMap::new()),
        };
        for (index, file) in world.files.iter().enumerate() {
            let index = index as u32;
            world.by_path.insert(file.path.clone(), index);
            world
                .by_dir
                .entry(dirname(&file.path).to_string())
                .or_default()
                .push(index);
            world
                .by_base
                .entry(basename(&file.path).to_string())
                .or_default()
                .push(index);
            for (local, sym) in world.sym_lists[file.slot].iter().enumerate() {
                let def = (index, local as u32);
                world.by_name.entry(sym.name.clone()).or_default().push(def);
                if let Some(owner_end) = sym.qname.len().checked_sub(sym.name.len() + 1)
                    && sym.qname.ends_with(&sym.name)
                    && sym.qname.as_bytes().get(owner_end) == Some(&b'.')
                {
                    let owner = &sym.qname[..owner_end];
                    let owner = owner.rsplit('.').next().unwrap_or(owner);
                    world
                        .by_tail
                        .entry(format!("{owner}.{}", sym.name))
                        .or_default()
                        .push(def);
                }
            }
        }
        Ok(world)
    }

    fn syms_of(&self, file: u32) -> &[SymRow] {
        &self.sym_lists[self.files[file as usize].slot]
    }

    fn sym(&self, def: DefId) -> &SymRow {
        &self.syms_of(def.0)[def.1 as usize]
    }

    fn file(&self, path: &str) -> Option<u32> {
        self.by_path.get(path).copied()
    }

    fn first_file(&self, candidates: &[String]) -> Vec<u32> {
        candidates.iter().filter_map(|p| self.file(p)).collect()
    }

    /// The definitions named `name` in `files`. When there is none, names those files
    /// import or re-export themselves are followed, up to [`FOLLOW_DEPTH`] files away.
    fn find(&self, files: &[u32], name: &str) -> Vec<DefId> {
        let mut seen: BTreeSet<u32> = BTreeSet::new();
        let mut frontier: Vec<(u32, String)> =
            files.iter().map(|f| (*f, name.to_string())).collect();
        for _ in 0..=FOLLOW_DEPTH {
            let mut found: Vec<DefId> = Vec::new();
            for (file, name) in &frontier {
                if let Some(defs) = self.by_name.get(name) {
                    let start = defs.partition_point(|d| d.0 < *file);
                    found.extend(defs[start..].iter().take_while(|d| d.0 == *file));
                }
            }
            if !found.is_empty() {
                found.sort_unstable();
                found.dedup();
                return found;
            }
            let mut next: Vec<(u32, String)> = Vec::new();
            for (file, name) in &frontier {
                if !seen.insert(*file) || seen.len() > 64 {
                    continue;
                }
                let imports = self.imports_of(*file);
                for (local, target) in &imports.named {
                    if local == name
                        && let Target::Item(files, item) = target
                    {
                        next.extend(files.iter().map(|f| (*f, item.clone())));
                    }
                }
                next.extend(imports.globs.iter().map(|f| (*f, name.clone())));
            }
            if next.is_empty() {
                break;
            }
            frontier = next;
        }
        Vec::new()
    }

    fn labelled(&self, mut defs: Vec<DefId>, single: Resolver) -> Vec<(DefId, Resolver)> {
        defs.sort_unstable();
        defs.dedup();
        match defs.len() {
            0 => Vec::new(),
            1 => vec![(defs[0], single)],
            _ => defs
                .into_iter()
                .take(FUZZY_CAP)
                .map(|d| (d, Resolver::Fuzzy))
                .collect(),
        }
    }

    /// Among the definitions of one name that `fits` accepts: the one in the reference's
    /// file, else the only one in the repository, else the one in its directory. Where
    /// the narrowest of those that has any candidate has several, they are fuzzy.
    ///
    /// `defs` is in file order, so the reference's own file is found by binary search
    /// before the whole list is read: a name every file defines costs one lookup.
    fn narrow(
        &self,
        file: u32,
        defs: Option<&Vec<DefId>>,
        fits: impl Fn(&DefId) -> bool,
    ) -> Vec<(DefId, Resolver)> {
        let Some(defs) = defs else {
            return Vec::new();
        };
        let start = defs.partition_point(|d| d.0 < file);
        let same_file: Vec<DefId> = defs[start..]
            .iter()
            .take_while(|d| d.0 == file)
            .copied()
            .filter(&fits)
            .collect();
        if !same_file.is_empty() {
            return self.labelled(same_file, Resolver::UniqueName);
        }
        let all: Vec<DefId> = defs.iter().copied().filter(&fits).collect();
        if all.len() <= 1 {
            return self.labelled(all, Resolver::UniqueName);
        }
        let dir = self.files[file as usize].dir;
        let same_dir: Vec<DefId> = all
            .iter()
            .copied()
            .filter(|d| self.files[d.0 as usize].dir == dir)
            .collect();
        if !same_dir.is_empty() {
            return self.labelled(same_dir, Resolver::UniqueName);
        }
        self.labelled(all, Resolver::UniqueName)
    }

    fn resolve(&self, file: u32, reference: &RefRow, imports: &Imports) -> Vec<(DefId, Resolver)> {
        let (parts, is_macro) = name_parts(&reference.name);
        let Some((last, qualifier)) = parts.split_last() else {
            return Vec::new();
        };
        let family = self.files[file as usize].family;
        let implicit_this = matches!(family, "java" | "c_sharp" | "c" | "ruby");
        let self_like = matches!(qualifier, ["self"] | ["this"]);
        // Which definitions a reference of this shape can mean.
        let fits = |def: &DefId, qualified: bool| -> bool {
            if self.files[def.0 as usize].family != family {
                return false;
            }
            let kind = self.sym(*def).kind;
            match reference.kind {
                RefKind::Type => kind.is_type(),
                RefKind::Import => true,
                RefKind::Call if is_macro => kind == Kind::Macro,
                RefKind::Call => match kind {
                    Kind::Function | Kind::Class | Kind::Struct | Kind::Macro | Kind::Type => true,
                    Kind::Method => qualified || implicit_this,
                    Kind::Const => qualified,
                    _ => false,
                },
            }
        };
        let keep = |defs: Vec<DefId>, qualified: bool| -> Vec<DefId> {
            defs.into_iter().filter(|d| fits(d, qualified)).collect()
        };

        // Tier 2: through an import of this file.
        if !self_like && let Some(defs) = self.through_imports(file, imports, qualifier, last) {
            let defs = keep(defs, true);
            if !defs.is_empty() {
                return self.labelled(defs, Resolver::Import);
            }
        }
        // A name that an import binds to something outside the tree is not ours.
        let head = qualifier.first().copied().unwrap_or(last);
        if !self_like && imports.external.contains(head) {
            return Vec::new();
        }

        // Tier 3 and 4 from here on.
        let member_call = reference.name.starts_with('.');
        if reference.kind == RefKind::Call
            && !member_call
            && (self_like || (qualifier.is_empty() && implicit_this))
        {
            let defs = keep(self.in_owner(file, reference.enclosing, last), true);
            if !defs.is_empty() {
                return self.labelled(defs, Resolver::UniqueName);
            }
        }
        let family_is = |d: &DefId| self.files[d.0 as usize].family == family;
        let is_method = |d: &DefId| family_is(d) && self.sym(*d).kind == Kind::Method;
        if self_like || member_call {
            // `self.name()` not found in its own type (inherited, or a trait's), and
            // `expr.name()`: a method, whichever type has it.
            return match reference.kind {
                RefKind::Call => self.narrow(file, self.by_name.get(*last), is_method),
                _ => Vec::new(),
            };
        }
        if let Some(owner) = qualifier.last().copied() {
            let found = self.narrow(file, self.by_tail.get(&format!("{owner}.{last}")), |d| {
                fits(d, true)
            });
            if !found.is_empty() {
                return found;
            }
            if reference.kind != RefKind::Call {
                // A type qualified by a namespace this tree does not define.
                return Vec::new();
            }
            // `Type::new(...)` and `Type.new(...)` where no `new` is written out.
            if *last == "new" {
                let found = self.narrow(file, self.by_name.get(owner), |d| {
                    family_is(d) && matches!(self.sym(*d).kind, Kind::Class | Kind::Struct)
                });
                if !found.is_empty() {
                    return found;
                }
            }
            // A receiver that reads like a variable or a field (`client.price()`): only a
            // method can be meant. A path (`a::b()`) or a capitalised name (`Math.round()`)
            // that matched nothing above names something this tree does not define.
            let variable = owner.starts_with(|c: char| c.is_lowercase() || c == '_');
            if variable && !reference.name.contains("::") {
                return self.narrow(file, self.by_name.get(*last), is_method);
            }
            return Vec::new();
        }
        self.narrow(file, self.by_name.get(*last), |d| fits(d, false))
    }

    /// Definitions named `name` in the class, struct or trait the reference sits in: its
    /// enclosing symbol's qualified name, tried from the innermost owner outwards.
    fn in_owner(&self, file: u32, enclosing: Option<u32>, name: &str) -> Vec<DefId> {
        let Some(enclosing) = enclosing else {
            return Vec::new();
        };
        let Some(sym) = self.syms_of(file).get(enclosing as usize) else {
            return Vec::new();
        };
        let Some(defs) = self.by_name.get(name) else {
            return Vec::new();
        };
        let mut owner = sym.qname.as_str();
        // The enclosing symbol is a method: its owner is one part up. Try at most a few
        // levels, for a function nested in a method.
        for _ in 0..4 {
            let wanted = format!("{owner}.{name}");
            let same_file: Vec<DefId> = defs
                .iter()
                .copied()
                .filter(|d| d.0 == file && self.sym(*d).qname == wanted)
                .collect();
            if !same_file.is_empty() {
                return same_file;
            }
            // `impl Type` in another file of the same language.
            let family = self.files[file as usize].family;
            let anywhere: Vec<DefId> = defs
                .iter()
                .copied()
                .filter(|d| {
                    self.files[d.0 as usize].family == family && self.sym(*d).qname == wanted
                })
                .collect();
            if !anywhere.is_empty() {
                return anywhere;
            }
            match owner.rsplit_once('.') {
                Some((up, _)) => owner = up,
                None => break,
            }
        }
        Vec::new()
    }

    /// The definitions a name reaches through the file's imports. `None` when no import
    /// applies; `Some` (possibly empty) when one does.
    fn through_imports(
        &self,
        file: u32,
        imports: &Imports,
        qualifier: &[&str],
        last: &str,
    ) -> Option<Vec<DefId>> {
        if qualifier.is_empty() {
            for (local, target) in &imports.named {
                if local == last {
                    return Some(match target {
                        Target::Item(files, item) => self.find(files, item),
                        Target::Module(files) => self.find(files, last),
                    });
                }
            }
            if imports.globs.is_empty() {
                return None;
            }
            let found = self.find(&imports.globs, last);
            return (!found.is_empty()).then_some(found);
        }
        let dotted = qualifier.join(".");
        let binding = imports
            .named
            .iter()
            .find(|(local, _)| *local == dotted)
            .or_else(|| {
                imports
                    .named
                    .iter()
                    .find(|(local, _)| local == qualifier[0])
            });
        match binding {
            Some((_, Target::Module(files))) => Some(self.find(files, last)),
            Some((_, Target::Item(files, item))) => Some(
                self.find(files, last)
                    .into_iter()
                    .filter(|d| qname_has_tail(&self.sym(*d).qname, item, last))
                    .collect(),
            ),
            None if self.files[file as usize].family == "rust" => {
                // A path written out in full: `crate::util::round(x)`, `child::f()`.
                let mut path: Vec<&str> = qualifier.to_vec();
                path.push(last);
                match self.rust_path(file, &path) {
                    Some(RustPath::Item(files, name)) => Some(self.find(&files, &name)),
                    _ => None,
                }
            }
            None if !imports.globs.is_empty() => {
                // `Helper.round` where a required or included file defines `Helper`.
                let owner = qualifier[qualifier.len() - 1];
                let found: Vec<DefId> = self
                    .find(&imports.globs, last)
                    .into_iter()
                    .filter(|d| qname_has_tail(&self.sym(*d).qname, owner, last))
                    .collect();
                (!found.is_empty()).then_some(found)
            }
            None => None,
        }
    }

    fn imports_of(&self, file: u32) -> Rc<Imports> {
        if let Some(known) = self.imports.borrow().get(&file) {
            return known.clone();
        }
        // Building reads paths and names only, never another file's imports.
        let built = Rc::new(self.build_imports(file));
        self.imports.borrow_mut().insert(file, built.clone());
        built
    }

    fn build_imports(&self, file: u32) -> Imports {
        let mut imports = Imports::default();
        let row = &self.files[file as usize];
        let Some(refs) = self.refs.get(&row.blob) else {
            return imports;
        };
        for reference in refs.iter().filter(|r| r.kind == RefKind::Import) {
            match row.family {
                "rust" => self.import_rust(file, reference, &mut imports),
                "python" => self.import_python(file, reference, &mut imports),
                "js" => self.import_js(file, reference, &mut imports),
                "go" => self.import_go(file, reference, &mut imports),
                "java" => self.import_java(reference, &mut imports),
                "c" => self.import_c(file, reference, &mut imports),
                "c_sharp" => self.import_csharp(reference, &mut imports),
                "ruby" => self.import_ruby(file, reference, &mut imports),
                _ => {}
            }
        }
        if row.family == "c_sharp" {
            // Files of the same namespace see each other without a `using`.
            for sym in self.syms_of(file).iter().filter(|s| s.kind == Kind::Module) {
                for def in self.by_name.get(&sym.name).into_iter().flatten() {
                    if self.sym(*def).kind == Kind::Module && def.0 != file {
                        imports.globs.push(def.0);
                    }
                }
            }
        }
        imports.globs.sort_unstable();
        imports.globs.dedup();
        imports
    }

    // ---- Rust ----

    /// The `src` directory of the crate a file belongs to.
    fn rust_src_root(&self, file: u32) -> String {
        let path = &self.files[file as usize].path;
        let mut dir = dirname(path);
        loop {
            if self.file(&child(dir, "Cargo.toml")).is_some() {
                return child(dir, "src");
            }
            if dir.is_empty() {
                break;
            }
            dir = dirname(dir);
        }
        // No manifest in the tree: the outermost `src` directory on the path.
        let mut prefix = String::new();
        for part in dirname(path).split('/') {
            prefix = child(&prefix, part);
            if part == "src" {
                return prefix;
            }
        }
        dirname(path).to_string()
    }

    /// The directory that holds a file's child modules.
    fn rust_self_dir(&self, file: u32) -> String {
        let path = &self.files[file as usize].path;
        match basename(path) {
            "mod.rs" | "lib.rs" | "main.rs" => dirname(path).to_string(),
            name => child(dirname(path), name.strip_suffix(".rs").unwrap_or(name)),
        }
    }

    /// The files of the module whose children live in `dir`.
    fn rust_module_files(&self, dir: &str, src_root: &str) -> Vec<u32> {
        if dir == src_root {
            self.first_file(&[child(dir, "lib.rs"), child(dir, "main.rs")])
        } else {
            self.first_file(&[format!("{dir}.rs"), child(dir, "mod.rs")])
        }
    }

    fn rust_path(&self, file: u32, parts: &[&str]) -> Option<RustPath> {
        let (first, mut rest) = parts.split_first()?;
        let mut src_root = self.rust_src_root(file);
        let mut dir = match *first {
            "crate" => src_root.clone(),
            "self" => self.rust_self_dir(file),
            "super" => {
                let mut dir = dirname(&self.rust_self_dir(file)).to_string();
                while let Some((&"super", after)) = rest.split_first() {
                    rest = after;
                    dir = dirname(&dir).to_string();
                }
                dir
            }
            name => {
                let own = self.rust_self_dir(file);
                if self.file(&format!("{}.rs", child(&own, name))).is_some()
                    || self.file(&child(&child(&own, name), "mod.rs")).is_some()
                {
                    // A child module of this file.
                    rest = parts;
                    own
                } else if let Some((_, package_dir)) =
                    self.cargo.iter().find(|(package, _)| package == name)
                {
                    // Another crate of the same tree.
                    src_root = child(package_dir, "src");
                    src_root.clone()
                } else {
                    return None;
                }
            }
        };
        // Descend through module files as far as the path goes.
        let mut used = 0;
        for part in rest {
            let next = child(&dir, part);
            if self.file(&format!("{next}.rs")).is_some()
                || self.file(&child(&next, "mod.rs")).is_some()
            {
                dir = next;
                used += 1;
            } else {
                break;
            }
        }
        let left = &rest[used..];
        match left {
            [] => {
                let files = self.rust_module_files(&dir, &src_root);
                // Where the module is declared: `mod name;` in its parent.
                let declared = match rest.last() {
                    Some(name) if used > 0 => Some((
                        self.rust_module_files(dirname(&dir), &src_root),
                        name.to_string(),
                    )),
                    _ => None,
                };
                (!files.is_empty()).then_some(RustPath::Module(files, declared))
            }
            ["*"] => {
                let files = self.rust_module_files(&dir, &src_root);
                (!files.is_empty()).then_some(RustPath::Glob(files))
            }
            [.., name] if left.len() <= 2 => {
                let files = self.rust_module_files(&dir, &src_root);
                (!files.is_empty()).then(|| RustPath::Item(files, name.to_string()))
            }
            _ => None,
        }
    }

    fn import_rust(&self, file: u32, reference: &RefRow, imports: &mut Imports) {
        let (path, alias) = split_alias(&reference.name);
        let parts: Vec<&str> = path.split("::").filter(|p| !p.is_empty()).collect();
        let Some(last) = parts.last().copied() else {
            return;
        };
        let local = alias.unwrap_or(last).to_string();
        match self.rust_path(file, &parts) {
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
            Some(RustPath::Glob(files)) => imports.globs.extend(files),
            None => {
                if last != "*" {
                    imports.external.insert(local);
                }
                if !matches!(parts[0], "crate" | "self" | "super") {
                    imports.external.insert(parts[0].to_string());
                }
            }
        }
    }

    // ---- Python ----

    /// The file of the module `parts` under `root`: `root/a/b.py` or
    /// `root/a/b/__init__.py`.
    fn python_module(&self, root: &str, parts: &[&str]) -> Option<u32> {
        if parts.is_empty() {
            return self.file(&child(root, "__init__.py"));
        }
        let path = child(root, &parts.join("/"));
        self.file(&format!("{path}.py"))
            .or_else(|| self.file(&child(&path, "__init__.py")))
    }

    fn import_python(&self, file: u32, reference: &RefRow, imports: &mut Imports) {
        let (path, alias) = split_alias(&reference.name);
        let dots = path.len() - path.trim_start_matches('.').len();
        let parts: Vec<&str> = path[dots..].split('.').filter(|p| !p.is_empty()).collect();
        let own_dir = dirname(&self.files[file as usize].path);
        // Where the first part may live: a relative import says exactly; an absolute
        // one is tried from the file's own directory outwards, then under `src`.
        let mut roots: Vec<String> = Vec::new();
        if dots > 0 {
            let mut dir = own_dir.to_string();
            for _ in 1..dots {
                dir = dirname(&dir).to_string();
            }
            roots.push(dir);
        } else {
            let mut dir = own_dir;
            loop {
                roots.push(dir.to_string());
                if dir.is_empty() {
                    break;
                }
                dir = dirname(dir);
            }
            roots.push("src".to_string());
        }
        let Some((last, module)) = parts.split_last() else {
            return;
        };
        for root in &roots {
            if *last == "*" {
                if let Some(found) = self.python_module(root, module) {
                    imports.globs.push(found);
                    return;
                }
                continue;
            }
            // `from a import b` where `b` is a module, or `import a.b`.
            if let Some(found) = self.python_module(root, &parts) {
                let local = match alias {
                    Some(alias) => alias.to_string(),
                    None => parts.join("."),
                };
                imports.named.push((local, Target::Module(vec![found])));
                // The bare last part is also how `from a import b` names it.
                if alias.is_none() && parts.len() > 1 {
                    imports
                        .named
                        .push((last.to_string(), Target::Module(vec![found])));
                }
                return;
            }
            // `from a.b import c` where `c` is defined in the module `a.b`.
            if (dots > 0 || !module.is_empty())
                && let Some(found) = self.python_module(root, module)
            {
                let local = alias.unwrap_or(last).to_string();
                imports.edges.push((
                    reference.local_id,
                    EdgeTarget::Item(vec![found], last.to_string()),
                ));
                imports
                    .named
                    .push((local, Target::Item(vec![found], last.to_string())));
                return;
            }
        }
        if *last != "*" {
            imports.external.insert(alias.unwrap_or(last).to_string());
        }
        if let Some(first) = parts.first()
            && alias.is_none()
        {
            imports.external.insert(first.to_string());
        }
    }

    // ---- JavaScript and TypeScript ----

    fn js_file(&self, path: &str) -> Option<u32> {
        const EXTENSIONS: [&str; 9] = [
            ".ts", ".tsx", ".d.ts", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs",
        ];
        if let Some(found) = self.file(path) {
            return Some(found);
        }
        // `./x.js` in TypeScript source names `x.ts`.
        for (written, real) in [
            (".js", ".ts"),
            (".js", ".tsx"),
            (".mjs", ".mts"),
            (".cjs", ".cts"),
            (".jsx", ".tsx"),
        ] {
            if let Some(stem) = path.strip_suffix(written)
                && let Some(found) = self.file(&format!("{stem}{real}"))
            {
                return Some(found);
            }
        }
        EXTENSIONS
            .iter()
            .find_map(|ext| self.file(&format!("{path}{ext}")))
            .or_else(|| {
                EXTENSIONS
                    .iter()
                    .find_map(|ext| self.file(&format!("{}{ext}", child(path, "index"))))
            })
    }

    fn js_module(&self, file: u32, specifier: &str) -> Option<u32> {
        let own_dir = dirname(&self.files[file as usize].path);
        if specifier.starts_with("./")
            || specifier.starts_with("../")
            || specifier == "."
            || specifier == ".."
        {
            return self.js_file(&join(own_dir, specifier)?);
        }
        // A package of the same tree, by the name its package.json provides.
        let (name, dir) = self
            .npm
            .iter()
            .filter(|(name, _)| {
                specifier == name
                    || specifier
                        .strip_prefix(name.as_str())
                        .is_some_and(|rest| rest.starts_with('/'))
            })
            .max_by_key(|(name, _)| name.len())?;
        let rest = specifier[name.len()..].trim_start_matches('/');
        if rest.is_empty() {
            ["index", "src/index", "lib/index"]
                .iter()
                .find_map(|entry| self.js_file(&child(dir, entry)))
        } else {
            self.js_file(&child(dir, rest))
                .or_else(|| self.js_file(&child(&child(dir, "src"), rest)))
        }
    }

    fn import_js(&self, file: u32, reference: &RefRow, imports: &mut Imports) {
        let (path, alias) = split_alias(&reference.name);
        let (specifier, item) = match path.rsplit_once('#') {
            Some((specifier, item)) => (specifier, Some(item)),
            None => (path, None),
        };
        let local = alias.or(item).filter(|l| *l != "*" && *l != "default");
        let Some(found) = self.js_module(file, specifier) else {
            if let Some(local) = local {
                imports.external.insert(local.to_string());
            }
            return;
        };
        match (item, local) {
            // A namespace or default import: `ns.name` is `name` in that file.
            (Some("*" | "default"), Some(local)) => {
                imports
                    .named
                    .push((local.to_string(), Target::Module(vec![found])));
            }
            (Some(item), Some(local)) => {
                imports.edges.push((
                    reference.local_id,
                    EdgeTarget::Item(vec![found], item.to_string()),
                ));
                imports.named.push((
                    local.to_string(),
                    Target::Item(vec![found], item.to_string()),
                ));
            }
            // `export * from "./x"`: everything there is visible through this file.
            (Some("*"), None) => imports.globs.push(found),
            _ => {}
        }
    }

    // ---- Go ----

    fn go_package_files(&self, import_path: &str) -> Vec<u32> {
        let go_files = |dir: &str| -> Vec<u32> {
            self.by_dir
                .get(dir)
                .map(|files| {
                    files
                        .iter()
                        .copied()
                        .filter(|f| self.files[*f as usize].lang == "go")
                        .collect()
                })
                .unwrap_or_default()
        };
        // Inside a module the tree declares.
        if let Some((module, dir)) = self
            .go
            .iter()
            .filter(|(module, _)| {
                import_path == module
                    || import_path
                        .strip_prefix(module.as_str())
                        .is_some_and(|rest| rest.starts_with('/'))
            })
            .max_by_key(|(module, _)| module.len())
        {
            let rest = import_path[module.len()..].trim_start_matches('/');
            return go_files(&child(dir, rest));
        }
        // No go.mod in the tree: the longest tail of the import path that is a
        // directory with Go files, at least two parts long so `fmt` is never a match.
        let parts: Vec<&str> = import_path.split('/').collect();
        for start in 0..parts.len().saturating_sub(1) {
            let files = go_files(&parts[start..].join("/"));
            if !files.is_empty() {
                return files;
            }
        }
        Vec::new()
    }

    fn import_go(&self, _file: u32, reference: &RefRow, imports: &mut Imports) {
        let (path, alias) = split_alias(&reference.name);
        let files = self.go_package_files(path);
        // The package clause is what the import points at, and gives the local name.
        let package: Option<DefId> = files.iter().find_map(|f| {
            self.syms_of(*f)
                .iter()
                .position(|s| s.kind == Kind::Module)
                .map(|local| (*f, local as u32))
        });
        let declared = package.map(|d| self.sym(d).name.clone());
        let local = match alias {
            Some("_") => return,
            Some(".") => {
                imports.globs.extend(files);
                return;
            }
            Some(alias) => alias.to_string(),
            None => declared.unwrap_or_else(|| basename(path).to_string()),
        };
        if files.is_empty() {
            imports.external.insert(local);
            return;
        }
        if let Some(package) = package {
            imports
                .edges
                .push((reference.local_id, EdgeTarget::Defs(vec![package])));
        }
        imports.named.push((local, Target::Module(files)));
    }

    // ---- Java ----

    /// Files whose path ends with the given path, at a directory boundary.
    fn files_ending_with(&self, tail: &str) -> Vec<u32> {
        self.by_base
            .get(basename(tail))
            .map(|files| {
                files
                    .iter()
                    .copied()
                    .filter(|f| {
                        let path = &self.files[*f as usize].path;
                        path == tail || path.ends_with(&format!("/{tail}"))
                    })
                    .collect()
            })
            .unwrap_or_default()
    }

    fn import_java(&self, reference: &RefRow, imports: &mut Imports) {
        let parts: Vec<&str> = reference
            .name
            .split('.')
            .filter(|p| !p.is_empty())
            .collect();
        let Some((last, package)) = parts.split_last() else {
            return;
        };
        if *last == "*" {
            // Every class of the package: the files of any directory that ends with it.
            let tail = package.join("/");
            for (dir, files) in &self.by_dir {
                if *dir == tail || dir.ends_with(&format!("/{tail}")) {
                    imports.globs.extend(
                        files
                            .iter()
                            .copied()
                            .filter(|f| self.files[*f as usize].lang == "java"),
                    );
                }
            }
            return;
        }
        let files = self.files_ending_with(&format!("{}.java", parts.join("/")));
        if !files.is_empty() {
            imports.edges.push((
                reference.local_id,
                EdgeTarget::Item(files.clone(), last.to_string()),
            ));
            imports
                .named
                .push((last.to_string(), Target::Item(files, last.to_string())));
            return;
        }
        // `import static a.b.C.member;`
        if package.len() >= 2 {
            let files = self.files_ending_with(&format!("{}.java", package.join("/")));
            if !files.is_empty() {
                imports.edges.push((
                    reference.local_id,
                    EdgeTarget::Item(files.clone(), last.to_string()),
                ));
                imports
                    .named
                    .push((last.to_string(), Target::Item(files, last.to_string())));
                return;
            }
        }
        imports.external.insert(last.to_string());
    }

    // ---- C and C++ ----

    fn import_c(&self, file: u32, reference: &RefRow, imports: &mut Imports) {
        let name = reference.name.trim_start_matches('<').trim_end_matches('>');
        let own_dir = dirname(&self.files[file as usize].path);
        if let Some(found) = join(own_dir, name).and_then(|p| self.file(&p)) {
            imports.globs.push(found);
            return;
        }
        // Through an include path the tree does not spell out: by the path's tail.
        let Some(tail) = join("", name) else { return };
        let mut found = self.files_ending_with(&tail);
        found.truncate(4);
        imports.globs.extend(found);
    }

    // ---- C# ----

    fn import_csharp(&self, reference: &RefRow, imports: &mut Imports) {
        let (path, alias) = split_alias(&reference.name);
        let namespace_files = |namespace: &str| -> Vec<u32> {
            let mut files: Vec<u32> = self
                .by_name
                .get(namespace)
                .into_iter()
                .flatten()
                .filter(|d| self.sym(**d).kind == Kind::Module)
                .map(|d| d.0)
                .collect();
            files.dedup();
            files
        };
        let files = namespace_files(path);
        if !files.is_empty() {
            match alias {
                Some(alias) => imports
                    .named
                    .push((alias.to_string(), Target::Module(files))),
                None => imports.globs.extend(files),
            }
            return;
        }
        // `using Alias = Namespace.Type;` and `using static Namespace.Type;`
        if let Some((namespace, item)) = path.rsplit_once('.') {
            let files = namespace_files(namespace);
            if !files.is_empty() {
                imports.edges.push((
                    reference.local_id,
                    EdgeTarget::Item(files.clone(), item.to_string()),
                ));
                imports.named.push((
                    alias.unwrap_or(item).to_string(),
                    Target::Item(files, item.to_string()),
                ));
            }
        }
    }

    // ---- Ruby ----

    fn import_ruby(&self, file: u32, reference: &RefRow, imports: &mut Imports) {
        let name = reference.name.as_str();
        let with_extension = if name.ends_with(".rb") {
            name.to_string()
        } else {
            format!("{name}.rb")
        };
        if name.starts_with('.') {
            let own_dir = dirname(&self.files[file as usize].path);
            if let Some(found) = join(own_dir, &with_extension).and_then(|p| self.file(&p)) {
                imports.globs.push(found);
            }
            return;
        }
        // On the load path: `lib/` first, then any file the path's tail names.
        if let Some(found) = self
            .file(&child("lib", &with_extension))
            .or_else(|| self.file(&with_extension))
        {
            imports.globs.push(found);
            return;
        }
        let mut found = self.files_ending_with(&with_extension);
        found.truncate(4);
        imports.globs.extend(found);
    }
}

enum RustPath {
    /// A named item in one of these module files.
    Item(Vec<u32>, String),
    /// A module: its files, and where it is declared (the parent's files and its name).
    Module(Vec<u32>, Option<(Vec<u32>, String)>),
    /// Everything in these module files.
    Glob(Vec<u32>),
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::store::db::{self, NewBlob};
    use crate::syntax::index::index_blob;
    use crate::util::Oid;

    /// A shard with one ref whose tree holds the given files, indexed and linked.
    pub(crate) fn shard(files: &[(&str, &str)]) -> Connection {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(db::SHARD_SQL).unwrap();
        conn.execute(
            "INSERT INTO head VALUES (1, 'refs/heads/main', x'aa', 0)",
            [],
        )
        .unwrap();
        add_files(&conn, files);
        link(&conn, 1).unwrap();
        conn
    }

    pub(crate) fn add_files(conn: &Connection, files: &[(&str, &str)]) {
        let mut sorted: Vec<&(&str, &str)> = files.iter().collect();
        sorted.sort();
        for (path, content) in sorted {
            let oid = Oid::from_bytes(&crate::util::sha256(content.as_bytes())[..20]).unwrap();
            let blob = match db::blob_id(conn, &oid).unwrap() {
                Some(id) => id,
                None => {
                    let id = db::insert_blob(
                        conn,
                        &NewBlob {
                            oid,
                            lang: None,
                            bytes: content.len() as u64,
                            lines: content.lines().count() as u64,
                            text: true,
                            parse: "none",
                        },
                    )
                    .unwrap();
                    index_blob(conn, id, path, content.as_bytes()).unwrap();
                    id
                }
            };
            conn.execute(
                "INSERT INTO tree (ref_id, path, blob_id, mode) VALUES (1, ?1, ?2, 33188)",
                (path, blob),
            )
            .unwrap();
        }
    }

    /// Edges as `from-path:line name -> to-path qname [kind resolver tier]`.
    pub(crate) fn edges(conn: &Connection) -> Vec<String> {
        let mut stmt = conn
            .prepare(
                "SELECT st.path, r.line, r.name, dt.path, s.qname, e.kind, e.resolver, e.tier
                 FROM edge e
                 JOIN tree st ON st.id = e.src_tree
                 JOIN ref r ON r.blob_id = st.blob_id AND r.local_id = e.src_ref
                 JOIN tree dt ON dt.id = e.dst_tree
                 JOIN sym s ON s.blob_id = dt.blob_id AND s.local_id = e.dst_sym
                 ORDER BY st.path, r.line, r.start_byte, dt.path, s.local_id",
            )
            .unwrap();
        stmt.query_map([], |r| {
            Ok(format!(
                "{}:{} {} -> {} {} [{} {} {}]",
                r.get::<_, String>(0)?,
                r.get::<_, i64>(1)?,
                r.get::<_, String>(2)?,
                r.get::<_, String>(3)?,
                r.get::<_, String>(4)?,
                r.get::<_, String>(5)?,
                r.get::<_, String>(6)?,
                r.get::<_, i64>(7)?,
            ))
        })
        .unwrap()
        .collect::<rusqlite::Result<_>>()
        .unwrap()
    }

    #[track_caller]
    fn assert_has(found: &[String], wanted: &str) {
        assert!(
            found.iter().any(|e| e == wanted),
            "missing edge: {wanted}\nfound:\n{}",
            found.join("\n")
        );
    }

    #[track_caller]
    fn assert_none_from(found: &[String], prefix: &str) {
        let hits: Vec<&String> = found.iter().filter(|e| e.starts_with(prefix)).collect();
        assert!(hits.is_empty(), "unexpected edges: {hits:?}");
    }

    #[test]
    fn helpers() {
        assert_eq!(join("a/b", "../c/./d").as_deref(), Some("a/c/d"));
        assert_eq!(join("", "x").as_deref(), Some("x"));
        assert_eq!(join("a", "../../x"), None);
        assert_eq!(name_parts("a::b.c->d"), (vec!["a", "b", "c", "d"], false));
        assert_eq!(name_parts("println!"), (vec!["println"], true));
        assert_eq!(name_parts("a?.b"), (vec!["a", "b"], false));
        assert_eq!(split_alias("a::b as c"), ("a::b", Some("c")));
        assert_eq!(split_alias("a::b"), ("a::b", None));
        assert!(qname_has_tail("Client.price", "Client", "price"));
        assert!(qname_has_tail("acme.Client.price", "Client", "price"));
        assert!(!qname_has_tail("MyClient.price", "Client", "price"));
        assert!(!qname_has_tail("price", "Client", "price"));
    }

    #[test]
    fn rust_use_paths_are_followed_to_files() {
        let conn = shard(&[
            (
                "Cargo.toml",
                "[package]\nname = \"app\"\nversion = \"0.1.0\"\n",
            ),
            (
                "src/main.rs",
                "mod util;\nmod store;\nuse crate::store::db::open;\nuse util::round as r;\nuse store::Shard;\nuse std::collections::HashMap;\n\nfn main() {\n    let s: Shard = open();\n    r(1);\n    util::round(2);\n    crate::store::db::open();\n    HashMap::new();\n    helper();\n}\n\nfn helper() {}\n",
            ),
            ("src/util.rs", "pub fn round(x: u32) -> u32 { x }\n"),
            ("src/store/mod.rs", "pub mod db;\npub struct Shard;\n"),
            (
                "src/store/db.rs",
                "pub fn open() -> super::Shard { super::Shard }\n",
            ),
            // A second `round` and `open` elsewhere: only the import tells them apart.
            ("tools/src/lib.rs", "pub fn round() {}\npub fn open() {}\n"),
        ]);
        let found = edges(&conn);
        assert_has(
            &found,
            "src/main.rs:3 crate::store::db::open -> src/store/db.rs open [import import 2]",
        );
        assert_has(
            &found,
            "src/main.rs:4 util::round as r -> src/util.rs round [import import 2]",
        );
        assert_has(
            &found,
            "src/main.rs:5 store::Shard -> src/store/mod.rs Shard [import import 2]",
        );
        assert_has(
            &found,
            "src/main.rs:9 Shard -> src/store/mod.rs Shard [type import 2]",
        );
        assert_has(
            &found,
            "src/main.rs:9 open -> src/store/db.rs open [call import 2]",
        );
        assert_has(
            &found,
            "src/main.rs:10 r -> src/util.rs round [call import 2]",
        );
        assert_has(
            &found,
            "src/main.rs:11 util::round -> src/util.rs round [call import 2]",
        );
        assert_has(
            &found,
            "src/main.rs:12 crate::store::db::open -> src/store/db.rs open [call import 2]",
        );
        assert_has(
            &found,
            "src/main.rs:14 helper -> src/main.rs helper [call unique-name 3]",
        );
        // `HashMap` came from outside the tree: no edge, though nothing else is named so.
        assert_none_from(&found, "src/main.rs:13");
        assert_none_from(&found, "src/main.rs:6");
        // `super::Shard` written out in a type position and in an expression.
        assert_has(
            &found,
            "src/store/db.rs:1 super::Shard -> src/store/mod.rs Shard [type import 2]",
        );
    }

    #[test]
    fn rust_methods_resolve_through_self_and_type_names() {
        let conn = shard(&[(
            "src/lib.rs",
            "pub struct Client { base: u32 }\nimpl Client {\n    pub fn new() -> Self { Client { base: 1 } }\n    pub fn price(&self) -> u32 { self.round() }\n    fn round(&self) -> u32 { round(self.base) }\n}\npub struct Other;\nimpl Other {\n    pub fn new() -> Self { Other }\n    fn round(&self) -> u32 { 0 }\n}\nfn round(v: u32) -> u32 { v }\nfn run(c: &Client) -> u32 { let o = Other::new(); Client::new().price() + c.price() }\nmacro_rules! twice { ($e:expr) => { $e + $e } }\nfn m() -> u32 { twice!(round(1)) }\n",
        )]);
        let found = edges(&conn);
        // `self.round()` is the method of the same impl, not the other type's.
        assert_has(
            &found,
            "src/lib.rs:4 self.round -> src/lib.rs Client.round [call unique-name 3]",
        );
        // An unqualified call cannot be a method in Rust.
        assert_has(
            &found,
            "src/lib.rs:5 round -> src/lib.rs round [call unique-name 3]",
        );
        assert_has(
            &found,
            "src/lib.rs:13 Other::new -> src/lib.rs Other.new [call unique-name 3]",
        );
        assert_has(
            &found,
            "src/lib.rs:13 Client::new -> src/lib.rs Client.new [call unique-name 3]",
        );
        assert_has(
            &found,
            "src/lib.rs:13 .price -> src/lib.rs Client.price [call unique-name 3]",
        );
        assert_has(
            &found,
            "src/lib.rs:13 c.price -> src/lib.rs Client.price [call unique-name 3]",
        );
        assert_has(
            &found,
            "src/lib.rs:15 twice! -> src/lib.rs twice [call unique-name 3]",
        );
        // A call inside a macro's arguments is still found.
        assert_has(
            &found,
            "src/lib.rs:15 round -> src/lib.rs round [call unique-name 3]",
        );
        assert_has(
            &found,
            "src/lib.rs:13 Client -> src/lib.rs Client [type unique-name 3]",
        );
    }

    #[test]
    fn several_candidates_are_fuzzy_and_capped() {
        let mut files: Vec<(String, String)> = (0..12)
            .map(|i| {
                (
                    format!("pkg{i:02}/a.py"),
                    "def handle():\n    pass\n".to_string(),
                )
            })
            .collect();
        files.push((
            "app/main.py".to_string(),
            "def run():\n    handle()\n".to_string(),
        ));
        let borrowed: Vec<(&str, &str)> = files
            .iter()
            .map(|(p, c)| (p.as_str(), c.as_str()))
            .collect();
        let conn = shard(&borrowed);
        let found = edges(&conn);
        assert_eq!(found.len(), FUZZY_CAP);
        for (i, edge) in found.iter().enumerate() {
            assert_eq!(
                *edge,
                format!("app/main.py:2 handle -> pkg{i:02}/a.py handle [call fuzzy 4]")
            );
        }
    }

    #[test]
    fn the_same_file_and_the_same_directory_decide_between_candidates() {
        let conn = shard(&[
            (
                "a/one.py",
                "def helper():\n    pass\n\ndef run():\n    helper()\n",
            ),
            ("a/two.py", "def other():\n    shared()\n"),
            ("a/three.py", "def shared():\n    pass\n"),
            (
                "b/one.py",
                "def helper():\n    pass\n\ndef shared():\n    pass\n",
            ),
        ]);
        let found = edges(&conn);
        assert_has(
            &found,
            "a/one.py:5 helper -> a/one.py helper [call unique-name 3]",
        );
        assert_has(
            &found,
            "a/two.py:2 shared -> a/three.py shared [call unique-name 3]",
        );
        assert_eq!(found.len(), 2);
    }

    #[test]
    fn python_imports() {
        let conn = shard(&[
            ("acme/__init__.py", "def quote(sku):\n    return 1\n"),
            ("acme/pricing/__init__.py", ""),
            (
                "acme/pricing/rates.py",
                "class Rate:\n    def apply(self):\n        return self.base()\n    def base(self):\n        return 1\n\ndef lookup():\n    return Rate()\n",
            ),
            (
                "acme/report.py",
                "import os\nimport acme.pricing.rates\nfrom acme import quote\nfrom acme.pricing import rates as r\nfrom .pricing.rates import Rate, lookup as find\nimport requests\n\ndef report():\n    quote(1)\n    r.lookup()\n    find()\n    acme.pricing.rates.lookup()\n    os.path.join('a')\n    requests.get('https://x.test')\n    Rate().apply()\n",
            ),
            (
                "other/quote.py",
                "def quote():\n    pass\n\ndef lookup():\n    pass\n\ndef join():\n    pass\n\ndef get():\n    pass\n",
            ),
        ]);
        let found = edges(&conn);
        assert_has(
            &found,
            "acme/report.py:3 acme.quote -> acme/__init__.py quote [import import 2]",
        );
        assert_has(
            &found,
            "acme/report.py:5 .pricing.rates.Rate -> acme/pricing/rates.py Rate [import import 2]",
        );
        assert_has(
            &found,
            "acme/report.py:5 .pricing.rates.lookup as find -> acme/pricing/rates.py lookup [import import 2]",
        );
        assert_has(
            &found,
            "acme/report.py:9 quote -> acme/__init__.py quote [call import 2]",
        );
        assert_has(
            &found,
            "acme/report.py:10 r.lookup -> acme/pricing/rates.py lookup [call import 2]",
        );
        assert_has(
            &found,
            "acme/report.py:11 find -> acme/pricing/rates.py lookup [call import 2]",
        );
        assert_has(
            &found,
            "acme/report.py:12 acme.pricing.rates.lookup -> acme/pricing/rates.py lookup [call import 2]",
        );
        assert_has(
            &found,
            "acme/report.py:15 Rate -> acme/pricing/rates.py Rate [call import 2]",
        );
        assert_has(
            &found,
            "acme/report.py:15 .apply -> acme/pricing/rates.py Rate.apply [call unique-name 3]",
        );
        assert_has(
            &found,
            "acme/pricing/rates.py:3 self.base -> acme/pricing/rates.py Rate.base [call unique-name 3]",
        );
        // `os` and `requests` are not in the tree, so `join` and `get` are not ours.
        assert_none_from(&found, "acme/report.py:13");
        assert_none_from(&found, "acme/report.py:14");
    }

    #[test]
    fn javascript_and_typescript_imports() {
        let conn = shard(&[
            ("package.json", "{ \"name\": \"web\" }\n"),
            (
                "packages/client/package.json",
                "{ \"name\": \"@acme/pricing-client\" }\n",
            ),
            (
                "packages/client/src/index.ts",
                "export function quote(sku: string): number { return 1; }\nexport interface Quote { sku: string }\n",
            ),
            (
                "src/quote.ts",
                "import { quote, Quote } from \"@acme/pricing-client\";\nimport { fmt as format } from \"./util/fmt\";\nimport * as all from \"./util\";\nimport axios from \"axios\";\n\nexport function showQuote(q: Quote): string {\n  axios.get(\"/x\");\n  all.fmt(1);\n  return format(quote(q.sku));\n}\nexport class QuoteView {\n  render(): string { return this.label(); }\n  label(): string { return \"\"; }\n}\n",
            ),
            (
                "src/util/fmt.ts",
                "export function fmt(n: number): string { return String(n); }\n",
            ),
            (
                "src/util/index.ts",
                "export * from \"./fmt\";\nexport { get } from \"./http\";\n",
            ),
            ("src/util/http.ts", "export function get(): void {}\n"),
            (
                "src/app.js",
                "const { QuoteView } = require(\"./quote\");\nconst { get } = require(\"./util\");\nfunction main() {\n  get();\n  return new QuoteView().render();\n}\n",
            ),
        ]);
        let found = edges(&conn);
        assert_has(
            &found,
            "src/quote.ts:1 @acme/pricing-client#quote -> packages/client/src/index.ts quote [import import 2]",
        );
        assert_has(
            &found,
            "src/quote.ts:2 ./util/fmt#fmt as format -> src/util/fmt.ts fmt [import import 2]",
        );
        assert_has(
            &found,
            "src/quote.ts:6 Quote -> packages/client/src/index.ts Quote [type import 2]",
        );
        // A namespace import, and behind it a re-export.
        assert_has(
            &found,
            "src/quote.ts:8 all.fmt -> src/util/fmt.ts fmt [call import 2]",
        );
        assert_has(
            &found,
            "src/quote.ts:9 format -> src/util/fmt.ts fmt [call import 2]",
        );
        assert_has(
            &found,
            "src/quote.ts:9 quote -> packages/client/src/index.ts quote [call import 2]",
        );
        assert_has(
            &found,
            "src/quote.ts:12 this.label -> src/quote.ts QuoteView.label [call unique-name 3]",
        );
        // CommonJS, across the JavaScript and TypeScript grammars.
        assert_has(
            &found,
            "src/app.js:1 ./quote#QuoteView -> src/quote.ts QuoteView [import import 2]",
        );
        assert_has(
            &found,
            "src/app.js:4 get -> src/util/http.ts get [call import 2]",
        );
        assert_has(
            &found,
            "src/app.js:5 QuoteView -> src/quote.ts QuoteView [call import 2]",
        );
        assert_has(
            &found,
            "src/app.js:5 .render -> src/quote.ts QuoteView.render [call unique-name 3]",
        );
        // `axios.get` is a package outside the tree, although a `get` exists here.
        assert_none_from(&found, "src/quote.ts:7");
    }

    #[test]
    fn go_packages() {
        let conn = shard(&[
            ("go.mod", "module example.test/acme/svc\n\ngo 1.22\n"),
            (
                "main.go",
                "package main\n\nimport (\n\t\"fmt\"\n\tu \"example.test/acme/svc/internal/util\"\n\t\"example.test/acme/svc/store\"\n)\n\nfunc main() {\n\tfmt.Println(u.Round(1))\n\ts := store.Open()\n\ts.Close()\n\thelper()\n}\n",
            ),
            ("helper.go", "package main\n\nfunc helper() {}\n"),
            (
                "internal/util/round.go",
                "package util\n\nfunc Round(x int) int { return x }\n",
            ),
            (
                "store/store.go",
                "package store\n\ntype Shard struct{}\n\nfunc Open() *Shard { return &Shard{} }\n\nfunc (s *Shard) Close() {}\n",
            ),
            (
                "other/x.go",
                "package other\n\nfunc Round() {}\nfunc Println() {}\nfunc helper() {}\n",
            ),
        ]);
        let found = edges(&conn);
        assert_has(
            &found,
            "main.go:5 example.test/acme/svc/internal/util as u -> internal/util/round.go util [import import 2]",
        );
        assert_has(
            &found,
            "main.go:6 example.test/acme/svc/store -> store/store.go store [import import 2]",
        );
        assert_has(
            &found,
            "main.go:10 u.Round -> internal/util/round.go Round [call import 2]",
        );
        assert_has(
            &found,
            "main.go:11 store.Open -> store/store.go Open [call import 2]",
        );
        assert_has(
            &found,
            "main.go:12 s.Close -> store/store.go Shard.Close [call unique-name 3]",
        );
        // The same package is the same directory.
        assert_has(
            &found,
            "main.go:13 helper -> helper.go helper [call unique-name 3]",
        );
        // `fmt` is the standard library.
        assert_none_from(&found, "main.go:10 fmt");
        assert_has(
            &found,
            "store/store.go:5 Shard -> store/store.go Shard [type unique-name 3]",
        );
    }

    #[test]
    fn java_imports_and_implicit_this() {
        let conn = shard(&[
            (
                "src/main/java/com/acme/core/PricingClient.java",
                "package com.acme.core;\npublic class PricingClient {\n  public int price(String id) { return round(1); }\n  int round(int x) { return x; }\n}\n",
            ),
            (
                "src/main/java/com/acme/core/Util.java",
                "package com.acme.core;\npublic class Util {\n  public static int round(int x) { return x; }\n}\n",
            ),
            (
                "src/main/java/com/acme/web/Controller.java",
                "package com.acme.web;\nimport com.acme.core.PricingClient;\nimport static com.acme.core.Util.round;\nimport java.util.List;\npublic class Controller {\n  private final PricingClient client = new PricingClient();\n  int get() { List<String> l = null; return client.price(\"a\") + round(2) + helper(); }\n  int helper() { return 0; }\n}\n",
            ),
        ]);
        let found = edges(&conn);
        assert_has(
            &found,
            "src/main/java/com/acme/web/Controller.java:2 com.acme.core.PricingClient -> src/main/java/com/acme/core/PricingClient.java PricingClient [import import 2]",
        );
        assert_has(
            &found,
            "src/main/java/com/acme/web/Controller.java:3 com.acme.core.Util.round -> src/main/java/com/acme/core/Util.java Util.round [import import 2]",
        );
        assert_has(
            &found,
            "src/main/java/com/acme/web/Controller.java:6 PricingClient -> src/main/java/com/acme/core/PricingClient.java PricingClient [type import 2]",
        );
        assert_has(
            &found,
            "src/main/java/com/acme/web/Controller.java:6 PricingClient -> src/main/java/com/acme/core/PricingClient.java PricingClient [call import 2]",
        );
        assert_has(
            &found,
            "src/main/java/com/acme/web/Controller.java:7 client.price -> src/main/java/com/acme/core/PricingClient.java PricingClient.price [call unique-name 3]",
        );
        // The static import wins over the other `round`.
        assert_has(
            &found,
            "src/main/java/com/acme/web/Controller.java:7 round -> src/main/java/com/acme/core/Util.java Util.round [call import 2]",
        );
        assert_has(
            &found,
            "src/main/java/com/acme/web/Controller.java:7 helper -> src/main/java/com/acme/web/Controller.java Controller.helper [call unique-name 3]",
        );
        // Inside the class, an unqualified call is to its own method.
        assert_has(
            &found,
            "src/main/java/com/acme/core/PricingClient.java:3 round -> src/main/java/com/acme/core/PricingClient.java PricingClient.round [call unique-name 3]",
        );
        assert_none_from(&found, "src/main/java/com/acme/web/Controller.java:4");
    }

    #[test]
    fn c_includes_lead_to_the_header() {
        let conn = shard(&[
            (
                "ext/fast.h",
                "#ifndef FAST_H\n#define FAST_H\nint fast_total(int cents, int units);\n#endif\n",
            ),
            (
                "ext/fast.c",
                "#include \"fast.h\"\n\nint fast_total(int cents, int units) {\n    return cents * units;\n}\n",
            ),
            (
                "src/main.c",
                "#include <stdio.h>\n#include \"../ext/fast.h\"\n\nstatic int twice(int x) { return x * 2; }\n\nint main(void) {\n    printf(\"%d\", twice(fast_total(1, 2)));\n    return 0;\n}\n",
            ),
        ]);
        let found = edges(&conn);
        assert_has(
            &found,
            "src/main.c:7 fast_total -> ext/fast.h fast_total [call import 2]",
        );
        assert_has(
            &found,
            "src/main.c:7 twice -> src/main.c twice [call unique-name 3]",
        );
        assert_none_from(&found, "src/main.c:7 printf");
    }

    #[test]
    fn csharp_namespaces_and_ruby_requires() {
        let conn = shard(&[
            (
                "Core/Client.cs",
                "namespace Acme.Core\n{\n    public class PricingClient\n    {\n        public int Price() { return Round(1); }\n        int Round(int x) { return x; }\n    }\n}\n",
            ),
            (
                "Web/Program.cs",
                "using Acme.Core;\nnamespace Acme.Web;\npublic class Program\n{\n    public static void Main()\n    {\n        var c = new PricingClient();\n        c.Price();\n    }\n}\n",
            ),
            (
                "lib/helper.rb",
                "module Helper\n  def self.round(x)\n    x\n  end\nend\n",
            ),
            (
                "app.rb",
                "require_relative \"lib/helper\"\nclass Client\n  def price\n    Helper.round(base)\n  end\n  def total\n    price\n    self.price\n  end\nend\n",
            ),
        ]);
        let found = edges(&conn);
        assert_has(
            &found,
            "Web/Program.cs:7 PricingClient -> Core/Client.cs Acme.Core.PricingClient [call import 2]",
        );
        assert_has(
            &found,
            "Web/Program.cs:8 c.Price -> Core/Client.cs Acme.Core.PricingClient.Price [call unique-name 3]",
        );
        assert_has(
            &found,
            "Core/Client.cs:5 Round -> Core/Client.cs Acme.Core.PricingClient.Round [call unique-name 3]",
        );
        assert_has(
            &found,
            "app.rb:4 Helper.round -> lib/helper.rb Helper.round [call import 2]",
        );
        assert_has(
            &found,
            "app.rb:8 self.price -> app.rb Client.price [call unique-name 3]",
        );
    }

    #[test]
    fn languages_do_not_link_to_each_other() {
        let conn = shard(&[
            ("a.py", "def run():\n    render()\n"),
            ("b.js", "function render() {}\n"),
            ("c.rb", "def render; end\n"),
        ]);
        assert!(edges(&conn).is_empty());
    }

    #[test]
    fn one_content_at_two_paths_gives_edges_from_both() {
        let conn = shard(&[
            ("a/x.py", "def f():\n    g()\n\ndef g():\n    pass\n"),
            ("b/x.py", "def f():\n    g()\n\ndef g():\n    pass\n"),
        ]);
        assert_eq!(
            edges(&conn),
            vec![
                "a/x.py:2 g -> a/x.py g [call unique-name 3]",
                "b/x.py:2 g -> b/x.py g [call unique-name 3]",
            ]
        );
    }

    #[test]
    fn a_relink_gives_the_same_rows_whatever_the_ids() {
        let files: &[(&str, &str)] = &[
            (
                "src/a.rs",
                "pub fn a() { crate::b::b(); c(); }\nfn c() {}\n",
            ),
            ("src/b.rs", "pub fn b() { super::a::a(); }\n"),
            ("src/lib.rs", "pub mod a;\npub mod b;\n"),
            ("x/one.py", "def dup():\n    pass\n"),
            ("y/one.py", "def dup():\n    pass\n"),
            ("z/use.py", "def run():\n    dup()\n"),
        ];
        let first = shard(files);
        // The same tree, with rows inserted in another order and other ids.
        let second = Connection::open_in_memory().unwrap();
        second.execute_batch(db::SHARD_SQL).unwrap();
        second
            .execute(
                "INSERT INTO head VALUES (1, 'refs/heads/main', x'aa', 0)",
                [],
            )
            .unwrap();
        second
            .execute("INSERT INTO blob (id, oid, bytes, lines, text, parse) VALUES (900, x'00', 0, 0, 1, 'none')", [])
            .unwrap();
        second
            .execute("INSERT INTO tree (id, ref_id, path, blob_id, mode) VALUES (500, 1, 'zz.txt', 900, 33188)", [])
            .unwrap();
        let reversed: Vec<(&str, &str)> = files.iter().rev().copied().collect();
        for file in &reversed {
            add_files(&second, &[*file]);
        }
        second
            .execute("DELETE FROM tree WHERE id = 500", [])
            .unwrap();
        link(&second, 1).unwrap();
        let (a, b) = (edges(&first), edges(&second));
        assert!(!a.is_empty());
        assert_eq!(a, b);
        // And linking again after deleting gives the same rows once more.
        first.execute("DELETE FROM edge", []).unwrap();
        let stats = link(&first, 1).unwrap();
        assert_eq!(stats.edges as usize, a.len());
        assert_eq!(edges(&first), a);
    }

    #[test]
    fn imports_that_lead_nowhere_resolve_to_nothing() {
        let conn = shard(&[
            (
                "a.rs",
                "use super::super::super::x::y;\nuse crate::*;\nuse self::a::{self, b as c};\nuse ::std::fmt;\nfn f() { super::super::g(); crate::h(); self::a::i(); ::j(); }\n",
            ),
            (
                "deep/b.py",
                "from ....... import x\nfrom . import *\nfrom .. import b\nimport é.ü\n\ndef f():\n    x()\n    b.f()\n",
            ),
            (
                "c.ts",
                "import { a } from \"../../../../x\";\nimport b from \".\";\nimport * as c from \"..\";\nimport \"\";\nexport * from \"./c\";\nexport function f() { a(); b(); c.d(); }\n",
            ),
            (
                "d.go",
                "package d\n\nimport (\n\t\"\"\n\t. \"../..\"\n\tx \"/\"\n)\n\nfunc f() { x.Y() }\n",
            ),
            (
                "E.java",
                "import a.*;\nimport static b;\nimport c.d.E;\nclass E { void f() { g(); E.f(); } }\n",
            ),
            (
                "f.c",
                "#include \"../../../../x.h\"\n#include \"f.c\"\n#include <>\n#include \"\"\nint f(void) { return g(); }\n",
            ),
            (
                "G.cs",
                "using A = B;\nusing static C.D;\nusing E;\nnamespace E;\nclass G { void F() { H(); A.I(); } }\n",
            ),
            (
                "h.rb",
                "require_relative \"../../..\"\nrequire_relative \"h\"\nrequire \"\"\nrequire \"h\"\ndef f\n  g(1)\nend\n",
            ),
        ]);
        // Whatever resolves, resolves inside the tree, and linking twice agrees.
        let first = edges(&conn);
        conn.execute("DELETE FROM edge", []).unwrap();
        link(&conn, 1).unwrap();
        assert_eq!(edges(&conn), first);
    }

    #[test]
    fn an_empty_tree_and_a_tree_without_symbols_link_to_nothing() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(db::SHARD_SQL).unwrap();
        assert_eq!(link(&conn, 1).unwrap().edges, 0);
        let conn = shard(&[
            ("README.md", "# Words\n"),
            ("a.proto", "import \"b.proto\";\n"),
        ]);
        assert!(edges(&conn).is_empty());
    }
}
