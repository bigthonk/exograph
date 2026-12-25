//! exo_fetch: clones and fetches bare mirrors over smart HTTP in process or through
//! the Cargo binary's [`Git`] adapter. It does what the reference does with system
//! git in `src/git/mirror.rs`: `Mirror::ensure` (`git clone --bare --no-local` with the
//! remote's notes) and `Mirror::fetch_tracking` (`git fetch --prune` of branches, tags
//! and notes, tracked refs elsewhere on their own, every other ref dropped, HEAD
//! following the remote's default branch).
//!
//! A fetch lists the remote's refs (`exo_smart`), asks for the objects the mirror lacks,
//! indexes the pack (`exo_pack`), writes it with its index, checks that every object the
//! new refs reach is there, and only then writes the refs: all of them in one new
//! `packed-refs`, then removes the loose ones. A failure before the refs are written
//! leaves the mirror's refs as they were. What a killed sync left in the mirror is cleared
//! before anything else ([`clear_refs_lock`], [`remove_write_leftovers`]).

#![allow(clippy::collapsible_if)]

mod connect;
mod layout;
mod leftovers;
mod refs;
mod repack;

pub use layout::{FOREIGN_ENTRIES, init_bare, remove_clone_leftovers};
pub use leftovers::{LockWait, clear_refs_lock, is_write_leftover, remove_write_leftovers};
pub use refs::{packed_refs_text, write_head, write_refs};
pub use repack::merge_small_packs;

use exo_git::{Kind, Oid, Repo, is_safe_ref_name};
use exo_pack::{Indexed, PackError, index_pack};
use exo_smart::{Connector, FetchError, Remote};
use std::collections::HashSet;
use std::path::Path;

/// The namespaces a mirror takes from its remote: branches, tags and notes. A host's
/// other refs (GitHub's `refs/pull/*` above all, which anyone can push to) never reach
/// the mirror.
pub const KEPT_NAMESPACES: [&str; 3] = ["refs/heads/", "refs/tags/", "refs/notes/"];

/// Most haves sent with a fetch: branches first, then other refs, as far as this goes.
/// Fewer haves only mean a larger pack.
const MAX_HAVES: usize = 1000;

/// Why a clone or a fetch failed.
#[derive(Debug)]
pub enum Error {
    /// Talking to the remote failed.
    Fetch(FetchError),
    /// The pack it sent is not sound.
    Pack(PackError),
    /// The mirror could not be read.
    Git(exo_git::Error),
    /// Reading or writing the mirror's files failed.
    Io(String),
    /// The remote or the mirror holds something a mirror may not.
    Refused(String),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::Fetch(e) => write!(f, "{e}"),
            Error::Pack(e) => write!(f, "{e}"),
            Error::Git(e) => write!(f, "{e}"),
            Error::Io(m) => write!(f, "{m}"),
            Error::Refused(m) => write!(f, "{m}"),
        }
    }
}

impl std::error::Error for Error {}

pub type Result<T> = core::result::Result<T, Error>;

fn io(what: &str, path: &Path, e: &std::io::Error) -> Error {
    Error::Io(format!("{what} {}: {e}", path.display()))
}

/// The bounds of one clone or fetch.
#[derive(Clone, Copy, Debug)]
pub struct Options {
    /// The largest pack accepted, in bytes; it is held in memory while it is indexed.
    pub max_pack_bytes: u64,
    pub pack: exo_pack::Limits,
    /// How many packs a mirror may have before a fetch merges its smaller ones
    /// ([`merge_small_packs`]).
    pub merge_packs_at: usize,
}

impl Options {
    /// Packs of up to 2 GiB, `exo_pack`'s default limits, and merging at 50 packs (git's
    /// `gc.autoPackLimit`).
    pub const DEFAULT: Options = Options {
        max_pack_bytes: 2 << 30,
        pack: exo_pack::Limits::DEFAULT,
        merge_packs_at: 50,
    };
}

/// How many annotated tags deep a ref is peeled.
const MAX_PEEL: usize = 64;

/// True when the tracked ref `name`, as the config writes it, lies outside
/// [`KEPT_NAMESPACES`] and is fetched on its own: a full name elsewhere.
pub fn needs_own_refspec(name: &str) -> bool {
    if !name.starts_with("refs/") {
        return false;
    }
    for ns in KEPT_NAMESPACES {
        if name.starts_with(ns) {
            return false;
        }
    }
    true
}

/// Opens the mirror at `path`, cloning `url` into it first when it is not there, and
/// returns whether it was just cloned. The clone is made in a sibling directory
/// `<name>.cloning-<process id>` and renamed into place, so an interrupted clone never
/// leaves a half-filled mirror; leftovers of earlier clones of it are removed first
/// (the caller holds the root's lock, so no other clone of it runs).
pub fn ensure<C: Connector>(
    path: &Path,
    url: &str,
    connector: C,
    tracked: &[String],
    options: &Options,
) -> Result<bool> {
    clone_with(path, |tmp| {
        update(tmp, url, connector, tracked, options, true)
    })
}

fn clone_with<F: FnOnce(&Path) -> Result<()>>(path: &Path, fill: F) -> Result<bool> {
    if path.join("HEAD").exists() {
        return Ok(false);
    }
    let (parent, name) = match (path.parent(), path.file_name().and_then(|n| n.to_str())) {
        (Some(p), Some(n)) => (p, n),
        _ => {
            return Err(Error::Refused(format!(
                "mirror path {} has no parent or name",
                path.display()
            )));
        }
    };
    if let Err(e) = std::fs::create_dir_all(parent) {
        return Err(io("create", parent, &e));
    }
    remove_clone_leftovers(parent, name)?;
    let tmp = parent.join(format!("{name}.cloning-{}", std::process::id()));
    init_bare(&tmp)?;
    if let Err(e) = fill(&tmp) {
        let _ = std::fs::remove_dir_all(&tmp);
        return Err(e);
    }
    if let Err(e) = std::fs::rename(&tmp, path) {
        let _ = std::fs::remove_dir_all(&tmp);
        return Err(io("move the clone to", path, &e));
    }
    Ok(true)
}

/// Brings the mirror at `path` in line with `url`: its branches, tags and notes, and
/// each tracked ref outside those namespaces that the remote has. Every other ref is
/// dropped; HEAD follows the remote's default branch when the mirror has it.
pub fn fetch<C: Connector>(
    path: &Path,
    url: &str,
    connector: C,
    tracked: &[String],
    options: &Options,
) -> Result<()> {
    update(path, url, connector, tracked, options, false)
}

/// The refs a mirror should hold after a fetch: those the remote lists in
/// [`KEPT_NAMESPACES`], and the tracked refs elsewhere it lists, each with its object
/// (the peeled object is left `None`: it is read from the objects once they are in the
/// mirror, never taken from the server); the branch the remote's HEAD names, if any,
/// and whether that branch is unborn (an empty repository); or the object a detached
/// HEAD names.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct Wanted {
    pub refs: Vec<(String, Oid, Option<Oid>)>,
    pub head: Option<String>,
    pub head_unborn: bool,
    pub head_detached: Option<Oid>,
}

/// Chooses [`Wanted`] from what the remote listed. A name git would refuse fails the
/// fetch: it would be read as a path under the mirror.
pub fn choose(listed: &[exo_smart::RemoteRef], tracked: &[String]) -> Result<Wanted> {
    let mut out = Wanted::default();
    for r in listed {
        if r.name == "HEAD" {
            match &r.symref_target {
                Some(target) => {
                    if target.starts_with("refs/heads/") && is_safe_ref_name(target) {
                        out.head = Some(target.clone());
                        out.head_unborn = r.oid.is_none();
                    }
                }
                None => {
                    if let Some(hex) = &r.oid {
                        out.head_detached = Some(parse_oid(hex)?);
                    }
                }
            }
            continue;
        }
        let mut kept = false;
        for ns in KEPT_NAMESPACES {
            if r.name.starts_with(ns) {
                kept = true;
            }
        }
        if !kept && !(needs_own_refspec(&r.name) && tracked.contains(&r.name)) {
            continue;
        }
        if !is_safe_ref_name(&r.name) {
            return Err(Error::Refused(format!(
                "the remote lists a ref name git does not allow: {:?}",
                r.name
            )));
        }
        let oid = match &r.oid {
            Some(hex) => parse_oid(hex)?,
            None => continue,
        };
        out.refs.push((r.name.clone(), oid, None));
    }
    out.refs.sort_by(|a, b| a.0.cmp(&b.0));
    let mut i = 1;
    while i < out.refs.len() {
        if out.refs[i].0 == out.refs[i - 1].0 {
            return Err(Error::Refused(format!(
                "the remote lists {} twice",
                out.refs[i].0
            )));
        }
        i += 1;
    }
    Ok(out)
}

fn parse_oid(hex: &str) -> Result<Oid> {
    match Oid::from_hex(hex) {
        Some(o) => Ok(o),
        None => Err(Error::Refused(format!("{hex} is not an object id"))),
    }
}

/// The prefixes `ls-refs` is asked for: the kept namespaces and each tracked ref
/// elsewhere (a prefix; `choose` keeps only exact names).
fn prefixes(tracked: &[String]) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for ns in KEPT_NAMESPACES {
        out.push(ns.to_string());
    }
    for name in tracked {
        if needs_own_refspec(name) && !out.contains(name) {
            out.push(name.clone());
        }
    }
    out
}

/// The object `oid` peels to when it is an annotated tag (through tags of tags), or
/// `None` when it is not a tag: what `packed-refs` records on a `^` line.
fn peel(repo: &mut Repo, oid: &Oid) -> Result<Option<Oid>> {
    let mut current = *oid;
    let mut depth = 0usize;
    loop {
        let kind = match repo.odb().header(&current).map_err(Error::Git)? {
            Some((k, _)) => k,
            None => return Err(missing_object(&current)),
        };
        if kind != Kind::Tag {
            if depth == 0 {
                return Ok(None);
            }
            return Ok(Some(current));
        }
        if depth == MAX_PEEL {
            return Err(Error::Refused(format!(
                "{} is a chain of more than {MAX_PEEL} tags",
                oid.to_hex()
            )));
        }
        current = repo.tag(&current).map_err(Error::Git)?.target;
        depth += 1;
    }
}

fn missing_object(id: &Oid) -> Error {
    Error::Refused(format!(
        "the mirror lacks object {} after the fetch",
        id.to_hex()
    ))
}

fn as_strs(names: &[String]) -> Vec<&str> {
    let mut out = Vec::with_capacity(names.len());
    for name in names {
        out.push(name.as_str());
    }
    out
}

/// The Cargo binary delegates listing and pack transfer to system git.
/// A transfer must return a self-contained pack without installing it in the
/// mirror. Both paths check connectivity before publishing refs. Only a server
/// supplies a stop signal. A foreground sync shares the terminal's signals.
pub trait Git: Sync {
    fn list(
        &self,
        url: &str,
        prefixes: &[&str],
        cloning: bool,
        stopped: Option<&dyn Fn() -> bool>,
    ) -> core::result::Result<Vec<exo_smart::RemoteRef>, String>;
    fn fetch_pack(
        &self,
        dir: &Path,
        url: &str,
        wants: &[String],
        limit: u64,
        stopped: Option<&dyn Fn() -> bool>,
    ) -> core::result::Result<Vec<u8>, String>;
}

/// Clone or update through the process adapter. Returns whether this was a clone.
pub fn sync_with_git(
    path: &Path,
    url: &str,
    tracked: &[String],
    git: &dyn Git,
    stopped: Option<&dyn Fn() -> bool>,
) -> Result<bool> {
    let update = |dir: &Path, cloning: bool| {
        layout::check(dir)?;
        clear_refs_lock(dir, &LockWait::DEFAULT, stopped)?;
        remove_write_leftovers(dir);
        repack::merge_small_packs(dir, &Options::DEFAULT)?;
        let mut repo = Repo::open(dir).map_err(Error::Git)?;
        let asked = prefixes(tracked);
        let listed = git
            .list(url, &as_strs(&asked), cloning, stopped)
            .map_err(Error::Refused)?;
        let wanted = choose(&listed, tracked)?;
        let wants = missing(&mut repo, &wanted, cloning)?;
        if !wants.is_empty() {
            // Never let a mirror's config supply commands, helpers or remotes.
            layout::write_new(dir, &dir.join("config"), layout::BARE_CONFIG)?;
            let options = Options::DEFAULT;
            let pack = git
                .fetch_pack(dir, url, &hex_ids(&wants), options.max_pack_bytes, stopped)
                .map_err(Error::Refused)?;
            install_pack(dir, &mut repo, &wants, pack, &options)?;
        }
        publish(dir, &mut repo, wanted, cloning)
    };
    let cloned = clone_with(path, |tmp| update(tmp, true))?;
    if !cloned {
        update(path, false)?;
    }
    Ok(cloned)
}

/// One fetch into the mirror at `git_dir`. `cloning`: the mirror was just made, so an
/// unborn default branch of the remote is taken for HEAD, as `git clone` takes it.
fn update<C: Connector>(
    git_dir: &Path,
    url: &str,
    connector: C,
    tracked: &[String],
    options: &Options,
    cloning: bool,
) -> Result<()> {
    layout::check(git_dir)?;
    clear_refs_lock(git_dir, &LockWait::DEFAULT, None)?;
    remove_write_leftovers(git_dir);
    repack::merge_small_packs(git_dir, options)?;
    let mut repo = Repo::open(git_dir).map_err(Error::Git)?;
    let mut remote = Remote::open(connector, url).map_err(Error::Fetch)?;
    let asked = prefixes(tracked);
    let listed = remote.ls_refs(&as_strs(&asked)).map_err(Error::Fetch)?;
    let wanted = choose(&listed, tracked)?;

    let wants = missing(&mut repo, &wanted, cloning)?;
    if !wants.is_empty() {
        let haves = haves(&mut repo)?;
        let mut pack = Vec::new();
        remote
            .fetch(&hex_ids(&wants), &haves, &mut pack, options.max_pack_bytes)
            .map_err(Error::Fetch)?;
        install_pack(git_dir, &mut repo, &wants, pack, options)?;
    }
    publish(git_dir, &mut repo, wanted, cloning)
}

fn hex_ids(wants: &[Oid]) -> Vec<String> {
    let mut out = Vec::with_capacity(wants.len());
    for oid in wants {
        out.push(oid.to_hex());
    }
    out
}

fn install_pack(
    git_dir: &Path,
    repo: &mut Repo,
    wants: &[Oid],
    pack: Vec<u8>,
    options: &Options,
) -> Result<()> {
    let indexed = index_pack(&pack, &options.pack).map_err(Error::Pack)?;
    let written = write_pack(git_dir, &pack, &indexed)?;
    drop(pack);
    let checked = match repo.refresh() {
        Ok(_) => connect::check(repo, &indexed, wants),
        Err(e) => Err(Error::Git(e)),
    };
    if let Err(e) = checked {
        if let Some((pack_path, idx_path)) = written {
            let _ = std::fs::remove_file(idx_path);
            let _ = std::fs::remove_file(pack_path);
        }
        return Err(e);
    }
    Ok(())
}

fn missing(repo: &mut Repo, wanted: &Wanted, cloning: bool) -> Result<Vec<Oid>> {
    // A new clone takes a detached HEAD's object too, as `git clone --bare` does.
    let mut tips: Vec<Oid> = Vec::new();
    for (_, oid, _) in &wanted.refs {
        tips.push(*oid);
    }
    if cloning {
        if let Some(oid) = wanted.head_detached {
            tips.push(oid);
        }
    }
    let mut wants: Vec<Oid> = Vec::new();
    let mut asked: HashSet<Oid> = HashSet::new();
    for oid in tips {
        if asked.insert(oid) && !repo.odb().contains(&oid).map_err(Error::Git)? {
            wants.push(oid);
        }
    }
    Ok(wants)
}

fn publish(git_dir: &Path, repo: &mut Repo, mut wanted: Wanted, cloning: bool) -> Result<()> {
    for r in wanted.refs.iter_mut() {
        r.2 = peel(repo, &r.1)?;
    }
    // HEAD follows the remote's default branch when the mirror has it (the reference's
    // `point_head_at`), or, in a new clone, when the remote's is unborn; a new clone of a
    // remote whose HEAD has no matching branch gets the detached object.
    let mut head: Option<&str> = None;
    let detached;
    if let Some(branch) = &wanted.head {
        let mut has = false;
        for (name, _, _) in &wanted.refs {
            if name == branch {
                has = true;
            }
        }
        if has || (cloning && wanted.head_unborn) {
            head = Some(branch.as_str());
        }
    } else if cloning {
        if let Some(oid) = wanted.head_detached {
            detached = oid.to_hex();
            head = Some(detached.as_str());
        }
    }
    write_refs(git_dir, &wanted.refs, head)
}

/// What the mirror has, for the server to leave out: the objects of its branches, then
/// of its other refs, up to [`MAX_HAVES`], each once.
fn haves(repo: &mut Repo) -> Result<Vec<String>> {
    let mut out: Vec<String> = Vec::new();
    for prefix in ["refs/heads/", "refs/"] {
        for (_, oid) in repo.list_refs(prefix).map_err(Error::Git)? {
            let hex = oid.to_hex();
            if out.len() < MAX_HAVES && !out.contains(&hex) {
                out.push(hex);
            }
        }
    }
    Ok(out)
}

/// Writes `pack` and its index into `objects/pack/` under git's names, each through a
/// new temporary file renamed into place, the index last (readers look for it). A pack
/// already there is left as it is. Returns the paths written, if any.
fn write_pack(
    git_dir: &Path,
    pack: &[u8],
    indexed: &Indexed,
) -> Result<Option<(std::path::PathBuf, std::path::PathBuf)>> {
    let dir = git_dir.join("objects").join("pack");
    let name = indexed.name();
    let pack_path = dir.join(format!("{name}.pack"));
    let idx_path = dir.join(format!("{name}.idx"));
    // Looked at without following links (`check` refuses links in objects/pack too).
    let is_file = |p: &Path| std::fs::symlink_metadata(p).is_ok_and(|m| m.is_file());
    if is_file(&idx_path) && is_file(&pack_path) {
        return Ok(None);
    }
    layout::write_new(&dir, &pack_path, pack)?;
    if let Err(e) = layout::write_new(&dir, &idx_path, &indexed.idx_bytes()) {
        let _ = std::fs::remove_file(&pack_path);
        return Err(e);
    }
    Ok(Some((pack_path, idx_path)))
}

#[cfg(test)]
mod tests;
