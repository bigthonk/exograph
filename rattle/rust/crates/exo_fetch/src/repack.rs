//! Keeping the number of packs down. Each fetch that brings objects writes a pack, and
//! nothing here runs `git gc`; `exo_git` refuses a repository with more than 4096 packs.
//! Once a mirror has [`Options::merge_packs_at`] packs, the smaller ones are merged into
//! one, as git's automatic gc repacks at `gc.autoPackLimit` (50) packs.

use crate::{Error, Options, Result, io, write_pack};
use exo_pack::{concatenate, index_merged_pack};
use std::path::{Path, PathBuf};

/// Files next to a pack that say it must stay as it is: a `.keep` (git was asked to keep
/// it), a `.promisor` (a partial clone's) or `.mtimes` (a cruft pack's). Such a pack is
/// not merged.
const KEEP_AS_IS: [&str; 3] = ["keep", "promisor", "mtimes"];

/// Files next to a pack that git derives from it (its reverse index, a bitmap), which go
/// with it when it is merged away, as `git repack -d` removes them.
const DERIVED: [&str; 2] = ["rev", "bitmap"];

/// A pack this module may merge: `pack-<name>.pack` and `.idx`, regular files, none of
/// [`KEEP_AS_IS`] beside them.
struct Candidate {
    stem: String,
    size: u64,
}

fn is_regular(path: &Path) -> Option<u64> {
    match std::fs::symlink_metadata(path) {
        Ok(m) => {
            if m.is_file() {
                Some(m.len())
            } else {
                None
            }
        }
        Err(_) => None,
    }
}

/// Lists the packs of `pack_dir`: how many there are, and those that may be merged.
fn list(pack_dir: &Path) -> Result<(usize, Vec<Candidate>)> {
    let listing = match std::fs::read_dir(pack_dir) {
        Ok(l) => l,
        Err(e) => return Err(io("list", pack_dir, &e)),
    };
    let mut count = 0usize;
    let mut candidates: Vec<Candidate> = Vec::new();
    for entry in listing {
        let entry = match entry {
            Ok(e) => e,
            Err(e) => return Err(io("list", pack_dir, &e)),
        };
        let name = match entry.file_name().to_str() {
            Some(n) => n.to_string(),
            None => continue,
        };
        let stem = match name.strip_suffix(".idx") {
            Some(s) => s.to_string(),
            None => continue,
        };
        if !stem.starts_with("pack-") {
            continue;
        }
        count += 1;
        let idx_ok = is_regular(&pack_dir.join(&name)).is_some();
        let size = is_regular(&pack_dir.join(format!("{stem}.pack")));
        let mut alone = true;
        for c in KEEP_AS_IS {
            if std::fs::symlink_metadata(pack_dir.join(format!("{stem}.{c}"))).is_ok() {
                alone = false;
            }
        }
        if let Some(size) = size {
            if idx_ok && alone {
                candidates.push(Candidate { stem, size });
            }
        }
    }
    Ok((count, candidates))
}

/// Once the mirror at `git_dir` has `options.merge_packs_at` packs or more, merges its
/// smaller packs into one: every pack this module may merge but the largest (a clone's
/// pack, usually), smallest first, up to half of `options.max_pack_bytes` together (the
/// packs and the merged pack are held in memory at once). The merged
/// pack is indexed and written before any pack it replaces is removed (index first, then
/// the derived files, then the pack), so every object stays readable throughout. Returns how many packs were
/// merged (0 when none were).
pub fn merge_small_packs(git_dir: &Path, options: &Options) -> Result<usize> {
    let pack_dir = git_dir.join("objects").join("pack");
    let (count, mut candidates) = list(&pack_dir)?;
    if count < options.merge_packs_at || candidates.len() < 3 {
        return Ok(0);
    }
    candidates.sort_by(|a, b| a.size.cmp(&b.size).then(a.stem.cmp(&b.stem)));
    candidates.pop();
    let mut chosen: Vec<PathBuf> = Vec::new();
    let mut stems: Vec<String> = Vec::new();
    let mut total = 0u64;
    for c in &candidates {
        let next = total.saturating_add(c.size);
        if next > options.max_pack_bytes / 2 {
            break;
        }
        total = next;
        chosen.push(pack_dir.join(format!("{}.pack", c.stem)));
        stems.push(c.stem.clone());
    }
    if chosen.len() < 2 {
        return Ok(0);
    }
    let mut bytes: Vec<Vec<u8>> = Vec::new();
    for path in &chosen {
        match std::fs::read(path) {
            Ok(b) => bytes.push(b),
            Err(e) => return Err(io("read", path, &e)),
        }
    }
    let mut slices: Vec<&[u8]> = Vec::new();
    for b in &bytes {
        slices.push(b.as_slice());
    }
    let merged = concatenate(&slices).map_err(Error::Pack)?;
    drop(slices);
    drop(bytes);
    let indexed = index_merged_pack(&merged, &options.pack).map_err(Error::Pack)?;
    let name = indexed.name();
    write_pack(git_dir, &merged, &indexed)?;
    for stem in &stems {
        if *stem == name {
            continue;
        }
        let path = pack_dir.join(format!("{stem}.idx"));
        if let Err(e) = std::fs::remove_file(&path) {
            return Err(io("remove", &path, &e));
        }
        for ext in DERIVED {
            let path = pack_dir.join(format!("{stem}.{ext}"));
            if std::fs::symlink_metadata(&path).is_ok() {
                if let Err(e) = std::fs::remove_file(&path) {
                    return Err(io("remove", &path, &e));
                }
            }
        }
        let path = pack_dir.join(format!("{stem}.pack"));
        if let Err(e) = std::fs::remove_file(&path) {
            return Err(io("remove", &path, &e));
        }
    }
    Ok(stems.len())
}
