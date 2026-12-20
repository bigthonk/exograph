//! The link step: the references of one snapshot resolved to definitions. A port of the
//! reference's `src/syntax/link.rs`, as a pure function of the facts.
//!
//! No compiler runs here, so every edge says how it was found (contract 2.1):
//!
//! | Resolver | Tier | Rule |
//! |---|---|---|
//! | `import` | 2 | The name is reached through an import in the same file that resolves to a file in the tree, and exactly one definition there has it |
//! | `unique-name` | 3 | Exactly one definition of a compatible kind has the name: in the class the reference is in, by its qualified name, in the whole repository, in the same file, or in the same directory |
//! | `fuzzy` | 4 | Several candidates are left; an edge goes to each of the first [`FUZZY_CAP`] in path order |
//!
//! The result depends on the facts alone, never on the order they were given in. The
//! rules are written out in `NOTES.md`; the per-language import rules are in
//! `imports.rs`.

use crate::facts::{BlobFacts, InputError, Normal, Snapshot, normalise};
use crate::imports::RustPath;
use crate::imports::{EdgeTarget, Imports, Target, build_imports, rust_path};
use crate::text::{
    contains_seq, join_parts, name_parts, owned, qname_has_tail, rfind_byte,
    starts_like_a_variable, sub,
};
use crate::world::{Def, Family, Kind, LinkRef, RefKind, World, defs_in_file};

/// A reference with more candidates than this gets edges to the first ones only, in
/// path and file order.
pub const FUZZY_CAP: usize = 8;

/// How far a re-export or a transitive include is followed.
const FOLLOW_DEPTH: usize = 3;

/// Files whose imports one lookup reads when it follows re-exports.
const FOLLOW_FILES: usize = 64;

/// How an edge was found. The order is from the strongest to the weakest.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Resolver {
    Import,
    UniqueName,
    Fuzzy,
}

impl Resolver {
    /// The `edge.resolver` text.
    pub fn label(self) -> &'static str {
        match self {
            Resolver::Import => "import",
            Resolver::UniqueName => "unique-name",
            Resolver::Fuzzy => "fuzzy",
        }
    }

    /// The `edge.tier` number: 2, 3 or 4.
    pub fn tier(self) -> u8 {
        match self {
            Resolver::Import => 2,
            Resolver::UniqueName => 3,
            Resolver::Fuzzy => 4,
        }
    }

    pub fn from_tier(tier: u8) -> Option<Resolver> {
        match tier {
            2 => Some(Resolver::Import),
            3 => Some(Resolver::UniqueName),
            4 => Some(Resolver::Fuzzy),
            _ => None,
        }
    }
}

/// One resolved reference: an `edge` row. Files are numbered in path order where the
/// reference has tree ids; the derived order is the order of the row's primary key.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Edge {
    /// The file holding the reference: its place among the snapshot's paths in order.
    pub src_file: u32,
    /// `RefFact::local_id` in that file's content.
    pub src_ref: u32,
    /// The file holding the definition.
    pub dst_file: u32,
    /// `SymFact::local_id` in that file's content.
    pub dst_sym: u32,
    pub resolver: Resolver,
}

/// The edges of a snapshot, in key order, one per reference and definition.
pub fn link(snapshot: &Snapshot, facts: &[BlobFacts]) -> Result<Vec<Edge>, InputError> {
    let normal = normalise(snapshot, facts)?;
    Ok(link_normal(&normal))
}

pub(crate) fn link_normal(normal: &Normal<'_>) -> Vec<Edge> {
    let world = World::new(normal);
    // Every file's imports, before any reference is resolved: building one file's reads
    // paths and names only, never another file's imports.
    let mut imports: Vec<Imports> = Vec::with_capacity(world.files.len());
    let mut file = 0;
    while file < world.files.len() {
        imports.push(build_imports(&world, file as u32));
        file += 1;
    }
    let linker = Linker {
        world: &world,
        imports: &imports,
    };
    let mut edges: Vec<Edge> = Vec::new();
    let mut file = 0;
    while file < world.files.len() {
        linker.link_file(file as u32, &mut edges);
        file += 1;
    }
    edges.sort_unstable();
    // One edge per pair; the stronger label sorts first and wins.
    let mut kept: Vec<Edge> = Vec::with_capacity(edges.len());
    for edge in edges {
        let same = match kept.last() {
            Some(last) => {
                last.src_file == edge.src_file
                    && last.src_ref == edge.src_ref
                    && last.dst_file == edge.dst_file
                    && last.dst_sym == edge.dst_sym
            }
            None => false,
        };
        if !same {
            kept.push(edge);
        }
    }
    kept
}

/// Which definitions a reference of one shape can mean.
#[derive(Clone, Copy)]
struct Shape {
    family: Family,
    kind: RefKind,
    is_macro: bool,
    /// The language calls a method of the enclosing class without `this.`.
    implicit_this: bool,
}

/// What [`Linker::narrow`] keeps.
#[derive(Clone, Copy)]
enum Filter {
    /// What the shape allows, for a qualified or an unqualified name.
    Fits(Shape, bool),
    /// A method of the family.
    Method(Family),
    /// A class or a struct of the family.
    Constructed(Family),
}

struct Linker<'w, 'a> {
    world: &'w World<'a>,
    imports: &'w [Imports],
}

impl<'w, 'a> Linker<'w, 'a> {
    fn link_file(&self, file: u32, edges: &mut Vec<Edge>) {
        let world = self.world;
        let imports = match self.imports.get(file as usize) {
            Some(imports) => imports,
            None => return,
        };
        let family = world.files[file as usize].family;
        for reference in world.refs_of(file) {
            let found = match reference.kind {
                RefKind::Import => self.import_edges(imports, reference),
                _ => {
                    if family == Family::None {
                        Vec::new()
                    } else {
                        self.resolve(file, reference, imports)
                    }
                }
            };
            for (def, resolver) in found {
                edges.push(Edge {
                    src_file: file,
                    src_ref: reference.local_id,
                    dst_file: def.file,
                    dst_sym: def.local,
                    resolver,
                });
            }
        }
    }

    /// What an import reference itself points at: the first target its file's imports
    /// recorded for it.
    fn import_edges(&self, imports: &Imports, reference: &LinkRef<'_>) -> Vec<(Def, Resolver)> {
        for (local_id, target) in &imports.edges {
            if *local_id != reference.local_id {
                continue;
            }
            let defs = match target {
                EdgeTarget::Item(files, name) => self.find(files, name),
                EdgeTarget::ModuleDecl(files, name) => {
                    let mut modules = Vec::new();
                    for def in self.find(files, name) {
                        if self.world.kind_of(def) == Kind::Module {
                            modules.push(def);
                        }
                    }
                    modules
                }
                EdgeTarget::Defs(defs) => defs.clone(),
            };
            return labelled(defs, Resolver::Import);
        }
        Vec::new()
    }

    /// The definitions named `name` in `files`. When there is none, names those files
    /// import or re-export themselves are followed, up to [`FOLLOW_DEPTH`] files away.
    fn find(&self, files: &[u32], name: &[u8]) -> Vec<Def> {
        let world = self.world;
        // Files whose imports were read, in order.
        let mut seen: Vec<u32> = Vec::new();
        let mut frontier: Vec<(u32, Vec<u8>)> = Vec::with_capacity(files.len());
        for file in files {
            frontier.push((*file, owned(name)));
        }
        let mut round = 0;
        while round <= FOLLOW_DEPTH {
            round += 1;
            let mut found: Vec<Def> = Vec::new();
            for (file, name) in &frontier {
                for def in defs_in_file(world.by_name.get(name), *file) {
                    found.push(*def);
                }
            }
            if !found.is_empty() {
                found.sort_unstable();
                found.dedup();
                return found;
            }
            let mut next: Vec<(u32, Vec<u8>)> = Vec::new();
            for (file, name) in &frontier {
                if !insert_sorted(&mut seen, *file) || seen.len() > FOLLOW_FILES {
                    continue;
                }
                let imports = match self.imports.get(*file as usize) {
                    Some(imports) => imports,
                    None => continue,
                };
                for (local, target) in &imports.named {
                    if local != name {
                        continue;
                    }
                    if let Target::Item(files, item) = target {
                        for f in files {
                            next.push((*f, item.clone()));
                        }
                    }
                }
                for f in &imports.globs {
                    next.push((*f, name.clone()));
                }
            }
            if next.is_empty() {
                break;
            }
            frontier = next;
        }
        Vec::new()
    }

    fn fits(&self, shape: Shape, def: Def, qualified: bool) -> bool {
        let world = self.world;
        if world.family_of(def.file) != shape.family {
            return false;
        }
        let kind = world.kind_of(def);
        match shape.kind {
            RefKind::Type => kind.is_type(),
            RefKind::Import => true,
            RefKind::Call => {
                if shape.is_macro {
                    return kind == Kind::Macro;
                }
                match kind {
                    Kind::Function | Kind::Class | Kind::Struct | Kind::Macro | Kind::Type => true,
                    Kind::Method => qualified || shape.implicit_this,
                    Kind::Const => qualified,
                    _ => false,
                }
            }
        }
    }

    fn accepts(&self, filter: Filter, def: Def) -> bool {
        let world = self.world;
        match filter {
            Filter::Fits(shape, qualified) => self.fits(shape, def, qualified),
            Filter::Method(family) => {
                world.family_of(def.file) == family && world.kind_of(def) == Kind::Method
            }
            Filter::Constructed(family) => {
                let kind = world.kind_of(def);
                world.family_of(def.file) == family && (kind == Kind::Class || kind == Kind::Struct)
            }
        }
    }

    fn keep(&self, defs: Vec<Def>, shape: Shape, qualified: bool) -> Vec<Def> {
        let mut kept = Vec::with_capacity(defs.len());
        for def in defs {
            if self.fits(shape, def, qualified) {
                kept.push(def);
            }
        }
        kept
    }

    /// Among the definitions of one name that `filter` accepts: the one in the
    /// reference's file, else the only one in the repository, else the one in its
    /// directory. Where the narrowest of those that has any candidate has several, they
    /// are fuzzy.
    fn narrow(&self, file: u32, defs: &[Def], filter: Filter) -> Vec<(Def, Resolver)> {
        let world = self.world;
        let mut same_file: Vec<Def> = Vec::new();
        for def in defs_in_file(defs, file) {
            if self.accepts(filter, *def) {
                same_file.push(*def);
            }
        }
        if !same_file.is_empty() {
            return labelled(same_file, Resolver::UniqueName);
        }
        let mut all: Vec<Def> = Vec::new();
        for def in defs {
            if self.accepts(filter, *def) {
                all.push(*def);
            }
        }
        if all.len() <= 1 {
            return labelled(all, Resolver::UniqueName);
        }
        let dir = world.files[file as usize].dir;
        let mut same_dir: Vec<Def> = Vec::new();
        for def in &all {
            if world.files[def.file as usize].dir == dir {
                same_dir.push(*def);
            }
        }
        if !same_dir.is_empty() {
            return labelled(same_dir, Resolver::UniqueName);
        }
        labelled(all, Resolver::UniqueName)
    }

    fn resolve(
        &self,
        file: u32,
        reference: &LinkRef<'_>,
        imports: &Imports,
    ) -> Vec<(Def, Resolver)> {
        let world = self.world;
        let (parts, is_macro) = name_parts(reference.name);
        let (last, qualifier) = match parts.split_last() {
            Some((last, qualifier)) => (*last, qualifier),
            None => return Vec::new(),
        };
        let family = world.files[file as usize].family;
        let implicit_this = matches!(
            family,
            Family::Java | Family::CSharp | Family::C | Family::Ruby
        );
        let self_like =
            qualifier.len() == 1 && (qualifier[0] == b"self" || qualifier[0] == b"this");
        let shape = Shape {
            family,
            kind: reference.kind,
            is_macro,
            implicit_this,
        };

        // Tier 2: through an import of this file.
        if !self_like {
            if let Some(defs) = self.through_imports(file, imports, qualifier, last) {
                let defs = self.keep(defs, shape, true);
                if !defs.is_empty() {
                    return labelled(defs, Resolver::Import);
                }
            }
            // A name that an import binds to something outside the tree is not ours.
            let head = match qualifier.first() {
                Some(head) => *head,
                None => last,
            };
            if imports.is_external(head) {
                return Vec::new();
            }
        }

        // Tier 3 and 4 from here on.
        let member_call = reference.name.first() == Some(&b'.');
        let is_call = reference.kind == RefKind::Call;
        if is_call && !member_call && (self_like || (qualifier.is_empty() && implicit_this)) {
            let defs = self.keep(self.in_owner(file, reference.enclosing, last), shape, true);
            if !defs.is_empty() {
                return labelled(defs, Resolver::UniqueName);
            }
        }
        if self_like || member_call {
            // `self.name()` not found in its own type (inherited, or a trait's), and
            // `expr.name()`: a method, whichever type has it.
            if !is_call {
                return Vec::new();
            }
            return self.narrow(file, world.by_name.get(last), Filter::Method(family));
        }
        let owner = match qualifier.last() {
            Some(owner) => *owner,
            None => {
                return self.narrow(file, world.by_name.get(last), Filter::Fits(shape, false));
            }
        };
        let tail = join_parts(&[owner, last], b'.');
        let found = self.narrow(file, world.by_tail.get(&tail), Filter::Fits(shape, true));
        if !found.is_empty() {
            return found;
        }
        if !is_call {
            // A type qualified by a namespace this tree does not define.
            return Vec::new();
        }
        // `Type::new(...)` and `Type.new(...)` where no `new` is written out.
        if last == b"new" {
            let found = self.narrow(file, world.by_name.get(owner), Filter::Constructed(family));
            if !found.is_empty() {
                return found;
            }
        }
        // A receiver that reads like a variable or a field (`client.price()`): only a
        // method can be meant. A path (`a::b()`) or a capitalised name (`Math.round()`)
        // that matched nothing above names something this tree does not define.
        if starts_like_a_variable(owner) && !contains_seq(reference.name, b"::") {
            return self.narrow(file, world.by_name.get(last), Filter::Method(family));
        }
        Vec::new()
    }

    /// Definitions named `name` in the class, struct or trait the reference sits in: its
    /// enclosing symbol's qualified name, tried from the innermost owner outwards.
    fn in_owner(&self, file: u32, enclosing: Option<u32>, name: &[u8]) -> Vec<Def> {
        let world = self.world;
        let enclosing = match enclosing {
            Some(enclosing) => enclosing,
            None => return Vec::new(),
        };
        let sym = match world.syms_of(file).get(enclosing as usize) {
            Some(sym) => sym,
            None => return Vec::new(),
        };
        let defs = world.by_name.get(name);
        if defs.is_empty() {
            return Vec::new();
        }
        let family = world.files[file as usize].family;
        let mut owner: &[u8] = sym.qname;
        // The enclosing symbol is a method: its owner is one part up. Try at most a few
        // levels, for a function nested in a method.
        let mut level = 0;
        while level < 4 {
            level += 1;
            let wanted = join_parts(&[owner, name], b'.');
            let mut same_file: Vec<Def> = Vec::new();
            let mut anywhere: Vec<Def> = Vec::new();
            for def in defs {
                if world.qname_of(*def) != wanted.as_slice() {
                    continue;
                }
                if def.file == file {
                    same_file.push(*def);
                }
                // `impl Type` in another file of the same language.
                if world.family_of(def.file) == family {
                    anywhere.push(*def);
                }
            }
            if !same_file.is_empty() {
                return same_file;
            }
            if !anywhere.is_empty() {
                return anywhere;
            }
            owner = match rfind_byte(owner, b'.') {
                Some(dot) => sub(owner, 0, dot),
                None => break,
            };
        }
        Vec::new()
    }

    /// The definitions a name reaches through the file's imports. `None` when no import
    /// applies; `Some` (possibly empty) when one does.
    fn through_imports(
        &self,
        file: u32,
        imports: &Imports,
        qualifier: &[&[u8]],
        last: &[u8],
    ) -> Option<Vec<Def>> {
        let world = self.world;
        if qualifier.is_empty() {
            for (local, target) in &imports.named {
                if local.as_slice() == last {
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
            return if found.is_empty() { None } else { Some(found) };
        }
        let dotted = join_parts(qualifier, b'.');
        let mut binding: Option<&Target> = None;
        for (local, target) in &imports.named {
            if *local == dotted {
                binding = Some(target);
                break;
            }
        }
        if binding.is_none() {
            for (local, target) in &imports.named {
                if local.as_slice() == qualifier[0] {
                    binding = Some(target);
                    break;
                }
            }
        }
        match binding {
            Some(Target::Module(files)) => Some(self.find(files, last)),
            Some(Target::Item(files, item)) => {
                Some(self.with_tail(self.find(files, last), item, last))
            }
            None => {
                if world.files[file as usize].family == Family::Rust {
                    // A path written out in full: `crate::util::round(x)`, `child::f()`.
                    let mut path: Vec<&[u8]> = Vec::with_capacity(qualifier.len() + 1);
                    path.extend_from_slice(qualifier);
                    path.push(last);
                    return match rust_path(world, file, &path) {
                        Some(RustPath::Item(files, name)) => Some(self.find(&files, &name)),
                        _ => None,
                    };
                }
                if imports.globs.is_empty() {
                    return None;
                }
                // `Helper.round` where a required or included file defines `Helper`.
                let owner = qualifier[qualifier.len() - 1];
                let found = self.with_tail(self.find(&imports.globs, last), owner, last);
                if found.is_empty() { None } else { Some(found) }
            }
        }
    }

    /// Those of `defs` whose qualified name ends with `owner.name`.
    fn with_tail(&self, defs: Vec<Def>, owner: &[u8], name: &[u8]) -> Vec<Def> {
        let mut kept = Vec::new();
        for def in defs {
            if qname_has_tail(self.world.qname_of(def), owner, name) {
                kept.push(def);
            }
        }
        kept
    }
}

/// One candidate keeps the label it was found with; several are fuzzy, the first
/// [`FUZZY_CAP`] in path and file order.
fn labelled(mut defs: Vec<Def>, single: Resolver) -> Vec<(Def, Resolver)> {
    defs.sort_unstable();
    defs.dedup();
    let mut out = Vec::new();
    if defs.len() == 1 {
        out.push((defs[0], single));
        return out;
    }
    for def in defs {
        if out.len() >= FUZZY_CAP {
            break;
        }
        out.push((def, Resolver::Fuzzy));
    }
    out
}

/// Adds `value` to a sorted list. False when it was there.
fn insert_sorted(sorted: &mut Vec<u32>, value: u32) -> bool {
    let mut low = 0;
    let mut high = sorted.len();
    while low < high {
        let mid = low + (high - low) / 2;
        if sorted[mid] < value {
            low = mid + 1;
        } else {
            high = mid;
        }
    }
    if low < sorted.len() && sorted[low] == value {
        return false;
    }
    sorted.insert(low, value);
    true
}
