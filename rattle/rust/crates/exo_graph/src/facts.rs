//! What the graph is built from: the facts of each file content, and a snapshot of the
//! tree they are linked for.
//!
//! The records mirror the reference's rows column for column (`docs/contract/shard-v1.sql`):
//! [`SymFact`] is a `sym` row, [`RefFact`] a `ref` row and [`DepFact`] a `dep` row, each
//! without its `blob_id`, which is the [`BlobFacts`] they are in. A [`TreeEntry`] is a
//! `tree` row joined with `blob.lang`.

/// What names one file content. The caller chooses the numbers; they are stored and
/// handed back, and never ordered by or counted with.
pub type BlobId = u64;

/// A definition: one `sym` row.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct SymFact {
    /// Position in file order, from 0.
    pub local_id: u32,
    /// `local_id` of the enclosing symbol.
    pub parent: Option<u32>,
    /// `function`, `method`, `class`, `struct`, `enum`, `interface`, `trait`, `module`,
    /// `type`, `const`, `var`, `field` or `macro`.
    pub kind: String,
    pub name: String,
    /// Names of the enclosing symbols, outermost first, joined with `.`.
    pub qname: String,
    pub start_line: u32,
    pub end_line: u32,
    pub start_byte: u32,
    pub end_byte: u32,
    /// The declaration, whitespace collapsed.
    pub signature: Option<String>,
    pub doc_start: Option<u32>,
    pub doc_end: Option<u32>,
}

/// An unresolved reference: one `ref` row.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RefFact {
    pub local_id: u32,
    /// `call`, `import`, `type`, `route` or `client_url`. Only the first three are linked.
    pub kind: String,
    /// The name or literal as written.
    pub name: String,
    /// `SymFact::local_id` of the symbol that contains it.
    pub enclosing: Option<u32>,
    pub line: u32,
    pub start_byte: u32,
    pub end_byte: u32,
}

/// A package named by a manifest: one `dep` row. The linker reads the `provides` rows of
/// `cargo`, `go` and `npm` to find the packages the tree itself holds.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct DepFact {
    pub local_id: u32,
    pub ecosystem: String,
    /// `provides` or `requires`.
    pub role: String,
    pub package: String,
    pub version: Option<String>,
    pub scope: Option<String>,
    pub line: Option<u32>,
}

/// An interface a file declares: one `api` row. The graph does not link these; the
/// tools read them for `map`'s routes and the edges between repositories.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ApiFact {
    pub local_id: u32,
    /// `route` or `rpc`.
    pub kind: String,
    /// `provides`.
    pub role: String,
    /// A normalised route (`/v1/users/{}`) or `package.Service/Method`.
    pub name: String,
    /// The HTTP method in upper case.
    pub method: Option<String>,
    /// `annotation`, `openapi` or `proto`.
    pub source: String,
    /// `local_id` of the handling symbol.
    pub sym: Option<u32>,
    pub line: Option<u32>,
}

/// Everything extracted from one file content.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct BlobFacts {
    pub blob: BlobId,
    pub syms: Vec<SymFact>,
    pub refs: Vec<RefFact>,
    pub deps: Vec<DepFact>,
    /// The `api` rows, in `local_id` order. Not part of the link.
    pub apis: Vec<ApiFact>,
}

/// One file of the tree.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct TreeEntry {
    pub path: String,
    pub blob: BlobId,
    /// The parser's name (`rust`, `typescript`, ...); `None` when no language was
    /// recognised.
    pub lang: Option<String>,
}

/// The files at one head.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Snapshot {
    pub entries: Vec<TreeEntry>,
}

/// Why an input cannot be linked. The reference's tables rule each of these out with a
/// key or a type.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum InputError {
    /// Two entries of the snapshot have this path (`UNIQUE (ref_id, path)`).
    DuplicatePath(String),
    /// Two `BlobFacts` are for this content.
    DuplicateBlob(BlobId),
    /// Two symbols, two references or two packages of this content have one `local_id`
    /// (`PRIMARY KEY (blob_id, local_id)`).
    DuplicateLocalId(BlobId),
    /// More than `u32::MAX - 1` files, symbols, references or strings, or more than
    /// `u32::MAX` bytes of strings.
    TooLarge,
    /// A `doc_start` or `doc_end` of this content is `u32::MAX`, which the graph keeps
    /// for "none".
    Reserved(BlobId),
}

/// The facts of one content, in `local_id` order.
pub(crate) struct NormalBlob<'a> {
    pub(crate) blob: BlobId,
    /// A symbol's place is its `local_id`: the list stops at the first gap, as the
    /// reference's loader does.
    pub(crate) syms: Vec<&'a SymFact>,
    pub(crate) refs: Vec<&'a RefFact>,
    pub(crate) deps: Vec<&'a DepFact>,
}

pub(crate) struct NormalFile<'a> {
    pub(crate) path: &'a str,
    pub(crate) lang: Option<&'a str>,
    pub(crate) blob: BlobId,
    /// Index into [`Normal::blobs`]. Slot 0 is empty and serves every content without
    /// facts.
    pub(crate) slot: usize,
}

/// An input checked and put in order: files by path, facts by `local_id`. Two inputs
/// that differ only in the order of their lists have the same `Normal`.
pub(crate) struct Normal<'a> {
    pub(crate) files: Vec<NormalFile<'a>>,
    pub(crate) blobs: Vec<NormalBlob<'a>>,
}

/// The positions of `ids` in ascending order of id. `None` when two are equal.
fn order_by_id(ids: &[u32]) -> Option<Vec<usize>> {
    let mut keyed: Vec<(u32, usize)> = Vec::with_capacity(ids.len());
    let mut i = 0;
    while i < ids.len() {
        keyed.push((ids[i], i));
        i += 1;
    }
    keyed.sort_unstable();
    let mut order = Vec::with_capacity(keyed.len());
    let mut k = 0;
    while k < keyed.len() {
        if k > 0 && keyed[k - 1].0 == keyed[k].0 {
            return None;
        }
        order.push(keyed[k].1);
        k += 1;
    }
    Some(order)
}

fn normal_blob(facts: &BlobFacts) -> Result<NormalBlob<'_>, InputError> {
    let duplicate = InputError::DuplicateLocalId(facts.blob);
    let mut ids = Vec::with_capacity(facts.syms.len());
    for sym in &facts.syms {
        if sym.doc_start == Some(u32::MAX) || sym.doc_end == Some(u32::MAX) {
            return Err(InputError::Reserved(facts.blob));
        }
        ids.push(sym.local_id);
    }
    let order = match order_by_id(&ids) {
        Some(order) => order,
        None => return Err(duplicate),
    };
    let mut syms = Vec::new();
    for at in order {
        let sym = &facts.syms[at];
        // `local_id` is the position; a gap would break every lookup by it.
        if sym.local_id as usize != syms.len() {
            break;
        }
        syms.push(sym);
    }

    ids.clear();
    for reference in &facts.refs {
        ids.push(reference.local_id);
    }
    let order = match order_by_id(&ids) {
        Some(order) => order,
        None => return Err(duplicate),
    };
    let mut refs = Vec::with_capacity(order.len());
    for at in order {
        refs.push(&facts.refs[at]);
    }

    ids.clear();
    for dep in &facts.deps {
        ids.push(dep.local_id);
    }
    let order = match order_by_id(&ids) {
        Some(order) => order,
        None => return Err(duplicate),
    };
    let mut deps = Vec::with_capacity(order.len());
    for at in order {
        deps.push(&facts.deps[at]);
    }
    Ok(NormalBlob {
        blob: facts.blob,
        syms,
        refs,
        deps,
    })
}

/// The slot of a content among blobs sorted by id (slot 0 aside), or 0.
fn slot_of(blobs: &[NormalBlob<'_>], blob: BlobId) -> usize {
    let mut low = 1;
    let mut high = blobs.len();
    while low < high {
        let mid = low + (high - low) / 2;
        if blobs[mid].blob < blob {
            low = mid + 1;
        } else {
            high = mid;
        }
    }
    if low < blobs.len() && blobs[low].blob == blob {
        low
    } else {
        0
    }
}

pub(crate) fn normalise<'a>(
    snapshot: &'a Snapshot,
    facts: &'a [BlobFacts],
) -> Result<Normal<'a>, InputError> {
    // Contents by id, for finding each file's facts. The order decides nothing else.
    let mut by_blob: Vec<(BlobId, usize)> = Vec::with_capacity(facts.len());
    let mut i = 0;
    while i < facts.len() {
        by_blob.push((facts[i].blob, i));
        i += 1;
    }
    by_blob.sort_unstable();
    let mut blobs: Vec<NormalBlob<'a>> = Vec::with_capacity(facts.len().saturating_add(1));
    blobs.push(NormalBlob {
        blob: 0,
        syms: Vec::new(),
        refs: Vec::new(),
        deps: Vec::new(),
    });
    let mut k = 0;
    while k < by_blob.len() {
        if k > 0 && by_blob[k - 1].0 == by_blob[k].0 {
            return Err(InputError::DuplicateBlob(by_blob[k].0));
        }
        blobs.push(normal_blob(&facts[by_blob[k].1])?);
        k += 1;
    }

    let mut by_path: Vec<(&str, usize)> = Vec::with_capacity(snapshot.entries.len());
    let mut i = 0;
    while i < snapshot.entries.len() {
        by_path.push((snapshot.entries[i].path.as_str(), i));
        i += 1;
    }
    by_path.sort_unstable();
    let limit = (u32::MAX - 1) as usize;
    if by_path.len() > limit {
        return Err(InputError::TooLarge);
    }
    let mut files = Vec::with_capacity(by_path.len());
    let mut syms: usize = 0;
    let mut refs: usize = 0;
    let mut k = 0;
    while k < by_path.len() {
        if k > 0 && by_path[k - 1].0 == by_path[k].0 {
            return Err(InputError::DuplicatePath(String::from(by_path[k].0)));
        }
        let entry = &snapshot.entries[by_path[k].1];
        let slot = slot_of(&blobs, entry.blob);
        syms = syms.saturating_add(blobs[slot].syms.len());
        refs = refs.saturating_add(blobs[slot].refs.len());
        if syms > limit || refs > limit {
            return Err(InputError::TooLarge);
        }
        let lang = match &entry.lang {
            Some(lang) => Some(lang.as_str()),
            None => None,
        };
        files.push(NormalFile {
            path: entry.path.as_str(),
            lang,
            blob: entry.blob,
            slot,
        });
        k += 1;
    }
    Ok(Normal { files, blobs })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sym(local_id: u32) -> SymFact {
        SymFact {
            local_id,
            kind: "function".to_string(),
            name: format!("f{local_id}"),
            qname: format!("f{local_id}"),
            ..SymFact::default()
        }
    }

    fn entry(path: &str, blob: BlobId) -> TreeEntry {
        TreeEntry {
            path: path.to_string(),
            blob,
            lang: None,
        }
    }

    #[test]
    fn files_are_put_in_path_order_and_share_facts() {
        let snapshot = Snapshot {
            entries: vec![entry("b.py", 7), entry("a.py", 7), entry("c.py", 9)],
        };
        let facts = vec![BlobFacts {
            blob: 7,
            syms: vec![sym(1), sym(0)],
            ..BlobFacts::default()
        }];
        let normal = normalise(&snapshot, &facts).unwrap();
        let paths: Vec<&str> = normal.files.iter().map(|f| f.path).collect();
        assert_eq!(paths, ["a.py", "b.py", "c.py"]);
        assert_eq!(normal.files[0].slot, normal.files[1].slot);
        assert_eq!(normal.files[2].slot, 0);
        let ids: Vec<u32> = normal.blobs[normal.files[0].slot]
            .syms
            .iter()
            .map(|s| s.local_id)
            .collect();
        assert_eq!(ids, [0, 1]);
    }

    #[test]
    fn symbols_stop_at_the_first_gap() {
        let snapshot = Snapshot {
            entries: vec![entry("a.py", 1)],
        };
        let facts = vec![BlobFacts {
            blob: 1,
            syms: vec![sym(3), sym(0), sym(1), sym(4)],
            ..BlobFacts::default()
        }];
        let normal = normalise(&snapshot, &facts).unwrap();
        assert_eq!(normal.blobs[1].syms.len(), 2);
    }

    #[test]
    fn what_a_key_forbids_is_an_error() {
        let two_paths = Snapshot {
            entries: vec![entry("a.py", 1), entry("a.py", 2)],
        };
        assert_eq!(
            normalise(&two_paths, &[]).err(),
            Some(InputError::DuplicatePath("a.py".to_string()))
        );
        let snapshot = Snapshot::default();
        let twice = vec![
            BlobFacts {
                blob: 4,
                ..BlobFacts::default()
            };
            2
        ];
        assert_eq!(
            normalise(&snapshot, &twice).err(),
            Some(InputError::DuplicateBlob(4))
        );
        let same_id = vec![BlobFacts {
            blob: 5,
            syms: vec![sym(0), sym(0)],
            ..BlobFacts::default()
        }];
        assert_eq!(
            normalise(&snapshot, &same_id).err(),
            Some(InputError::DuplicateLocalId(5))
        );
        let same_ref = vec![BlobFacts {
            blob: 5,
            refs: vec![RefFact::default(), RefFact::default()],
            ..BlobFacts::default()
        }];
        assert_eq!(
            normalise(&snapshot, &same_ref).err(),
            Some(InputError::DuplicateLocalId(5))
        );
        let same_dep = vec![BlobFacts {
            blob: 6,
            deps: vec![DepFact::default(), DepFact::default()],
            ..BlobFacts::default()
        }];
        assert_eq!(
            normalise(&snapshot, &same_dep).err(),
            Some(InputError::DuplicateLocalId(6))
        );
        let mut reserved = sym(0);
        reserved.doc_end = Some(u32::MAX);
        let facts = vec![BlobFacts {
            blob: 8,
            syms: vec![reserved],
            ..BlobFacts::default()
        }];
        assert_eq!(
            normalise(&snapshot, &facts).err(),
            Some(InputError::Reserved(8))
        );
    }
}
