//! [`Mirror`]: clone and fetch with system git, read with `gix`.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::ffi::OsStr;
use std::path::{Path, PathBuf};

use gix::ObjectId;
use gix::bstr::{BStr, ByteSlice};

use super::{
    BlameHunk, Change, ChangeStatus, CommitInfo, FirstParentChain, LOCAL_LIMIT, LineHunk, Mirror,
    ObjectFormat, RefTarget, Signature, TreeEntry, TreeListing, ls_remote, remote_default_branch,
    run_git, run_git_input, transfer_limit,
};
use crate::error::{Error, Result};
use crate::util::Oid;

/// Bytes of decoded objects each mirror keeps in memory, mostly commits and trees that
/// walks and diffs read again and again.
const OBJECT_CACHE_BYTES: usize = 16 * 1024 * 1024;

/// The most entries (files, directories and submodules, each counted at every path it
/// appears under) one tree listing may expand to. A tree diff may visit twice as many,
/// one budget per side. Trees that share subtrees can name far more paths than they
/// take bytes (a "git bomb"): such a tree is measured, without being expanded, and
/// refused with `not_indexed` when it passes this. The largest public repositories hold
/// well under a million files.
pub const MAX_TREE_ENTRIES: u64 = 2_000_000;

/// The most bytes of paths one tree listing may build, counted as for
/// [`MAX_TREE_ENTRIES`]. Deep nesting makes paths long even when entries are few.
pub const MAX_TREE_PATH_BYTES: u64 = 256 * 1024 * 1024;

/// The most lines one blame may hand to its line diffs, both sides of each diff
/// counted (GC-3): the work of a blame is about the sum of its diffs, and a few
/// commits rewriting a million-line file took half a minute. Past it the blame stops
/// at the commit where the limit was reached, and the lines left are marked `cut`.
pub const BLAME_MAX_DIFF_LINES: u64 = 1_000_000;

/// The most commits one blame may walk, with the same effect as
/// [`BLAME_MAX_DIFF_LINES`] when it is reached.
pub const BLAME_MAX_COMMITS: u64 = 100_000;

/// What a mirror takes from its remote: branches, tags and notes (`refs/notes/ai`).
/// Nothing else, so a host's other refs (GitHub's `refs/pull/*` above all, which anyone
/// can push to by opening a pull request) never reach the mirror, and their commits are
/// never served.
const FETCH_REFSPECS: [&str; 3] = [
    "+refs/heads/*:refs/heads/*",
    "+refs/tags/*:refs/tags/*",
    "+refs/notes/*:refs/notes/*",
];

/// The ref namespaces [`FETCH_REFSPECS`] fill.
const KEPT_NAMESPACES: [&str; 3] = ["refs/heads/", "refs/tags/", "refs/notes/"];

/// Entries a mirror exograph made never holds, through which git would take the
/// repository from somewhere else: a `commondir` file names a directory whose `config`,
/// refs and objects git (and gix) read instead of the mirror's own; a `.git` file or
/// directory inside the mirror is a repository `git -C <mirror>` finds before the
/// mirror itself; a `gitdir` file belongs to a linked worktree's directory. Naming the
/// mirror explicitly to git (`--git-dir`) would stop the `.git` lookup, but it also
/// turns off git's check that the repository belongs to the user the server runs as.
const FOREIGN_ENTRIES: [&str; 3] = ["commondir", ".git", "gitdir"];

/// Refuses a mirror that is itself a link, one that holds one of [`FOREIGN_ENTRIES`],
/// whatever its type, one that git would not take for a repository
/// ([`is_git_directory`]), and one with a link where git reads or writes in place
/// ([`find_link`]).
fn check_layout(path: &Path) -> Result<()> {
    // Only the mirror's own directory: a `mirrors` directory above it that is a link,
    // to another disk say, is the operator's to make.
    match std::fs::symlink_metadata(path) {
        Ok(meta) if meta.file_type().is_symlink() => {
            return Err(Error::git(format!(
                "{}: the mirror is a link, which a mirror exograph made never is and through which git would read and write another directory; remove the link to have the mirror cloned again",
                path.display()
            )));
        }
        Ok(_) => {}
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(Error::io(format!("inspect {}", path.display()), e)),
    }
    for name in FOREIGN_ENTRIES {
        let entry = path.join(name);
        match std::fs::symlink_metadata(&entry) {
            Ok(_) => {
                return Err(Error::git(format!(
                    "{}: the mirror holds `{name}`, which a mirror exograph made never has and through which git would read another repository; remove the mirror to have it cloned again",
                    path.display()
                )));
            }
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(Error::io(format!("inspect {}", entry.display()), e)),
        }
    }
    if let Err(why) = is_git_directory(path) {
        return Err(Error::git(format!(
            "{}: the mirror's {why}, so git would not take it for a repository; remove the mirror to have it cloned again",
            path.display()
        )));
    }
    let found = find_link(path).map_err(|e| Error::io(format!("inspect {}", path.display()), e))?;
    if let Some(link) = found {
        return Err(Error::git(format!(
            "{}: `{}` in the mirror is a link, which a mirror exograph made never holds and through which git would read or write another directory or file; remove the mirror to have it cloned again",
            path.display(),
            link.display()
        )));
    }
    Ok(())
}

/// Files of a mirror that git reads, or writes in place, when it runs there: a link at
/// one would send what git reads or writes to another file. `FETCH_HEAD` is rewritten
/// through whatever is at its name by every fetch.
const UNLINKED_FILES: [&str; 5] = [
    "config",
    "HEAD",
    "packed-refs",
    "FETCH_HEAD",
    "objects/info/alternates",
];

/// The first link, as a path inside the mirror at `path`, among [`UNLINKED_FILES`], the
/// entries directly in `objects` (`info`, `pack` and the directories loose objects go
/// in) and every entry under `refs`, at any depth. Through a linked directory there git
/// would write refs, packs or objects into another repository; `git clone --bare` makes
/// no link in any of them. `objects` and `refs` themselves are checked by
/// [`is_git_directory`].
///
/// The walk goes into directories only, and learns what each entry is from the
/// directory listing: no loose object and no ref file is opened or looked at on its
/// own.
fn find_link(path: &Path) -> std::io::Result<Option<PathBuf>> {
    for name in UNLINKED_FILES {
        match std::fs::symlink_metadata(path.join(name)) {
            Ok(meta) if meta.file_type().is_symlink() => return Ok(Some(PathBuf::from(name))),
            Ok(_) => {}
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(e),
        }
    }
    // In name order, so the refusal names the same link on every file system.
    for entry in crate::util::sorted_dir(&path.join("objects"))? {
        if entry.file_type()?.is_symlink() {
            return Ok(Some(Path::new("objects").join(entry.file_name())));
        }
    }
    let mut dirs = vec![PathBuf::from("refs")];
    while let Some(dir) = dirs.pop() {
        for entry in crate::util::sorted_dir(&path.join(&dir))? {
            let kind = entry.file_type()?;
            let inside = dir.join(entry.file_name());
            if kind.is_symlink() {
                return Ok(Some(inside));
            }
            if kind.is_dir() {
                dirs.push(inside);
            }
        }
    }
    Ok(None)
}

/// git's own test for a repository directory (`is_git_directory` in git's `setup.c`),
/// a little stricter: `HEAD` is a regular file that holds `ref: refs/...` or a whole
/// object id in hex, and `objects` and `refs` are directories, not links. A directory
/// git does not accept is one git would look past, for a repository further up, and a
/// link would send its reads and writes to another directory. Every mirror git clones
/// passes. `Err` says what is wrong.
fn is_git_directory(path: &Path) -> std::result::Result<(), &'static str> {
    let is_dir = |name: &str| std::fs::symlink_metadata(path.join(name)).is_ok_and(|m| m.is_dir());
    if !is_dir("objects") {
        return Err("`objects` is not a directory");
    }
    if !is_dir("refs") {
        return Err("`refs` is not a directory");
    }
    let head = path.join("HEAD");
    if !std::fs::symlink_metadata(&head).is_ok_and(|m| m.is_file()) {
        return Err("`HEAD` is not a regular file");
    }
    // git reads no more than this of `HEAD` when it decides.
    let mut text = Vec::new();
    let read = std::fs::File::open(&head).and_then(|file| {
        use std::io::Read;
        file.take(256).read_to_end(&mut text)
    });
    if read.is_err() {
        return Err("`HEAD` cannot be read");
    }
    let text = String::from_utf8_lossy(&text);
    let text = text.trim_end();
    let sound = match text.strip_prefix("ref:") {
        Some(name) => name.trim_start().starts_with("refs/"),
        None => {
            (text.len() == 40 || text.len() == 64) && text.bytes().all(|b| b.is_ascii_hexdigit())
        }
    };
    if sound {
        Ok(())
    } else {
        Err("`HEAD` holds neither `ref: refs/...` nor an object id")
    }
}

/// Numbers the temporary files [`Mirror::reset_config`] writes, so that each is unique
/// to this process and this call: two threads may fetch at once.
static CONFIG_WRITES: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

/// Writes `bytes` to a file created at `path`, with the permissions of the regular file
/// at `like`, or 0600 when there is none. Nothing that is already at `path` is written
/// through, a link included: the file is opened with `create_new`, which refuses any
/// existing entry and follows no link, and an entry found there is removed (a link
/// itself, not what it names) before the one retry.
fn write_new_file(path: &Path, bytes: &[u8], like: &Path) -> std::io::Result<()> {
    use std::io::Write;
    let mut options = std::fs::OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    let mode = {
        use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
        let mode = std::fs::symlink_metadata(like)
            .ok()
            .filter(|m| m.is_file())
            .map_or(0o600, |m| m.permissions().mode() & 0o777);
        options.mode(mode);
        mode
    };
    #[cfg(not(unix))]
    let _ = like;
    let mut file = match options.open(path) {
        Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {
            std::fs::remove_file(path)?;
            options.open(path)?
        }
        opened => opened?,
    };
    // The mode given at creation is narrowed by the umask; this one is not.
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        file.set_permissions(std::fs::Permissions::from_mode(mode))?;
    }
    file.write_all(bytes)
}

/// The mode bits git stores for a submodule entry (0160000).
const MODE_GITLINK: u32 = 0o160000;
/// The mode bits git stores for a symbolic link (0120000).
const MODE_SYMLINK: u32 = 0o120000;

fn to_gix(oid: &Oid) -> Result<ObjectId> {
    ObjectId::try_from(oid.as_bytes()).map_err(|_| {
        Error::git(format!(
            "object id {oid} has a length this build cannot read"
        ))
    })
}

fn from_gix(id: &gix::hash::oid) -> Oid {
    // gix ids are 20 or 32 bytes, which is exactly what Oid accepts.
    Oid::from_bytes(id.as_bytes()).expect("a gix object id is 20 or 32 bytes")
}

fn lossy(bytes: &BStr) -> String {
    bytes.to_str_lossy().into_owned()
}

/// One entry of one tree object, owned.
#[derive(Clone)]
struct RawEntry {
    name: Vec<u8>,
    mode: u32,
    id: ObjectId,
    is_tree: bool,
}

impl RawEntry {
    fn is_gitlink(&self) -> bool {
        self.mode == MODE_GITLINK
    }

    fn is_symlink(&self) -> bool {
        self.mode == MODE_SYMLINK
    }

    /// False for a name git itself never writes into a tree, because it would make a
    /// path that means something else: empty, `.`, `..`, or one that holds a `/`.
    fn has_sound_name(&self) -> bool {
        !(self.name.is_empty()
            || self.name == b"."
            || self.name == b".."
            || self.name.contains(&b'/'))
    }
}

/// Trees read during one listing or one diff, and the size each expands to, so that a
/// subtree that appears under many names is read and measured once.
#[derive(Default)]
struct TreeWalk {
    trees: HashMap<ObjectId, Vec<RawEntry>>,
    /// Entries held in `trees`, bounded so that memory stays bounded too.
    held: u64,
    /// For each measured tree: (entries, path bytes) it expands to, relative to itself.
    sizes: HashMap<ObjectId, (u64, u64)>,
    /// What this walk has spent, against `limit`.
    spent_entries: u64,
    spent_bytes: u64,
    /// How many times [`MAX_TREE_ENTRIES`] and [`MAX_TREE_PATH_BYTES`] this walk may use.
    sides: u64,
}

impl TreeWalk {
    fn new(sides: u64) -> TreeWalk {
        TreeWalk {
            sides,
            ..TreeWalk::default()
        }
    }

    fn too_large(what: &str) -> Error {
        Error::not_indexed(format!(
            "{what} expands to more than {MAX_TREE_ENTRIES} entries or {} MiB of paths, \
             counting each shared subtree at every path it appears under; it is not listed",
            MAX_TREE_PATH_BYTES / (1024 * 1024)
        ))
    }

    /// The entries of tree `id`, read once.
    fn entries(&mut self, mirror: &Mirror, id: ObjectId, what: &str) -> Result<&[RawEntry]> {
        if !self.trees.contains_key(&id) {
            let entries = mirror.read_tree(id)?;
            self.held = self.held.saturating_add(entries.len() as u64);
            if self.held > MAX_TREE_ENTRIES.saturating_mul(self.sides) {
                return Err(TreeWalk::too_large(what));
            }
            self.trees.insert(id, entries);
        }
        Ok(&self.trees[&id])
    }

    /// Counts `entries` entries and `bytes` bytes of paths against the walk's budget.
    fn spend(&mut self, entries: u64, bytes: u64, what: &str) -> Result<()> {
        self.spent_entries = self.spent_entries.saturating_add(entries);
        self.spent_bytes = self.spent_bytes.saturating_add(bytes);
        if self.spent_entries > MAX_TREE_ENTRIES.saturating_mul(self.sides)
            || self.spent_bytes > MAX_TREE_PATH_BYTES.saturating_mul(self.sides)
        {
            return Err(TreeWalk::too_large(what));
        }
        Ok(())
    }

    /// The entries and path bytes tree `root` expands to, relative to itself, worked out
    /// from each distinct subtree once: the cost is that of the distinct trees, not of
    /// the paths. Fails as soon as any subtree passes the limits.
    fn measure(&mut self, mirror: &Mirror, root: ObjectId, what: &str) -> Result<(u64, u64)> {
        // (tree, whether its subtrees have been measured)
        let mut stack: Vec<(ObjectId, bool)> = vec![(root, false)];
        while let Some((id, children_done)) = stack.pop() {
            if self.sizes.contains_key(&id) {
                continue;
            }
            if !children_done {
                stack.push((id, true));
                let entries = self.entries(mirror, id, what)?;
                let pending: Vec<ObjectId> = entries
                    .iter()
                    .filter(|e| e.is_tree && e.has_sound_name())
                    .map(|e| e.id)
                    .collect();
                stack.extend(
                    pending
                        .into_iter()
                        .filter(|sub| !self.sizes.contains_key(sub))
                        .map(|sub| (sub, false)),
                );
                continue;
            }
            let (mut n, mut b) = (0u64, 0u64);
            for e in self.trees[&id].iter().filter(|e| e.has_sound_name()) {
                let name = e.name.len() as u64;
                n = n.saturating_add(1);
                b = b.saturating_add(name);
                if e.is_tree {
                    // Measured above, unless the tree contains itself, which no
                    // object id can do.
                    let &(sub_n, sub_b) = self.sizes.get(&e.id).ok_or_else(|| {
                        Error::git(format!("tree {id} contains itself through {}", e.id))
                    })?;
                    n = n.saturating_add(sub_n);
                    b = b
                        .saturating_add(1)
                        .saturating_add(sub_n.saturating_mul(name + 1))
                        .saturating_add(sub_b);
                }
            }
            if n > MAX_TREE_ENTRIES.saturating_mul(self.sides)
                || b > MAX_TREE_PATH_BYTES.saturating_mul(self.sides)
            {
                return Err(TreeWalk::too_large(what));
            }
            self.sizes.insert(id, (n, b));
        }
        Ok(self.sizes[&root])
    }
}

/// Removes every temporary clone directory of the mirror at `path` from `parent`:
/// `<name>.cloning-<process id>`, whatever the process. A clone that was interrupted
/// (its server stopped by a signal, killed, or the machine losing power) can leave
/// one, and the git it ran may even have finished into it after its server was gone.
/// Only the indexer lease holder clones, so none of them belongs to a clone that is
/// still wanted. A name whose part after `.cloning-` is not all digits is another
/// entry's and stays.
fn remove_clone_leftovers(parent: &Path, path: &Path) -> Result<()> {
    let Some(name) = path.file_name().and_then(OsStr::to_str) else {
        return Ok(());
    };
    let prefix = format!("{name}.cloning-");
    let Ok(listing) = std::fs::read_dir(parent) else {
        return Ok(());
    };
    for entry in listing.flatten() {
        let entry_name = entry.file_name();
        let is_leftover = entry_name
            .to_str()
            .and_then(|n| n.strip_prefix(&prefix))
            .is_some_and(|pid| !pid.is_empty() && pid.bytes().all(|b| b.is_ascii_digit()));
        if !is_leftover {
            continue;
        }
        let leftover = entry.path();
        // A link is removed as a link: its target is never followed.
        let removed = if entry.file_type().is_ok_and(|t| t.is_dir()) {
            std::fs::remove_dir_all(&leftover)
        } else {
            std::fs::remove_file(&leftover)
        };
        removed.map_err(|e| Error::io(format!("remove {}", leftover.display()), e))?;
    }
    Ok(())
}

impl Mirror {
    /// Opens the mirror at `path`, cloning `url` into it first when it is not there:
    /// `git clone --bare --no-local`, with the remote's notes as well as its branches and
    /// tags ([`FETCH_REFSPECS`]); no other ref is taken, and only the objects those refs
    /// reach. Returns the mirror and whether it was just cloned.
    ///
    /// The clone lands in a temporary sibling directory and is renamed into place, so an
    /// interrupted clone never leaves a half-filled mirror behind. Before it starts,
    /// every temporary directory an earlier clone of this mirror left, in any process,
    /// is removed: the caller holds the indexer lease, so no other clone of it runs.
    pub fn ensure(path: &Path, url: &str) -> Result<(Mirror, bool)> {
        if path.join("HEAD").exists() {
            return Ok((Mirror::open(path)?, false));
        }
        let parent = path
            .parent()
            .ok_or_else(|| Error::git(format!("mirror path {} has no parent", path.display())))?;
        std::fs::create_dir_all(parent)
            .map_err(|e| Error::io(format!("create {}", parent.display()), e))?;
        let mut tmp_name = path
            .file_name()
            .ok_or_else(|| Error::git(format!("mirror path {} has no name", path.display())))?
            .to_owned();
        tmp_name.push(format!(".cloning-{}", std::process::id()));
        // git runs the clone in a directory of its own (`git_command`), so it is given
        // an absolute path.
        let tmp = std::path::absolute(parent.join(tmp_name))
            .map_err(|e| Error::io(format!("resolve {}", parent.display()), e))?;
        remove_clone_leftovers(parent, path)?;
        let cloned = run_git(
            None,
            [
                OsStr::new("clone"),
                OsStr::new("--bare"),
                // A local path is cloned through git's transport like any remote, so
                // objects no fetched ref reaches are not copied either.
                OsStr::new("--no-local"),
                OsStr::new("--quiet"),
                OsStr::new("-c"),
                OsStr::new("remote.origin.fetch=+refs/notes/*:refs/notes/*"),
                OsStr::new("--"),
                OsStr::new(url),
                tmp.as_os_str(),
            ],
            Some(url),
            transfer_limit(),
        );
        if let Err(e) = cloned {
            let _ = std::fs::remove_dir_all(&tmp);
            return Err(e);
        }
        std::fs::rename(&tmp, path)
            .map_err(|e| Error::io(format!("move the clone to {}", path.display()), e))?;
        Ok((Mirror::open(path)?, true))
    }

    /// Opens an existing bare mirror for reading. The user's and the system's git
    /// configuration are not read, so results do not depend on the machine.
    ///
    /// A mirror that names another repository ([`FOREIGN_ENTRIES`]) is refused.
    pub fn open(path: &Path) -> Result<Mirror> {
        check_layout(path)?;
        let mut repo = gix::open_opts(path, gix::open::Options::isolated()).map_err(|e| {
            // This build reads SHA-1 repositories only, and the library's own message
            // for a SHA-256 one ("configuration could not be loaded") does not say so.
            let sha256 = std::fs::read_to_string(path.join("config")).is_ok_and(|config| {
                config.lines().any(|line| {
                    let setting: String = line.split_whitespace().collect();
                    setting.eq_ignore_ascii_case("objectformat=sha256")
                })
            });
            if sha256 {
                Error::git(format!(
                    "open {}: the repository names its objects with SHA-256, and this build reads SHA-1 repositories only",
                    path.display()
                ))
            } else {
                Error::git(format!("open {}: {e}", path.display()))
            }
        })?;
        repo.object_cache_size_if_unset(OBJECT_CACHE_BYTES);
        Ok(Mirror {
            path: path.to_path_buf(),
            repo,
        })
    }

    /// The mirror's directory.
    pub fn path(&self) -> &Path {
        &self.path
    }

    /// Brings the branches, tags and notes of `url` into the mirror and drops those the
    /// remote deleted: `git fetch --prune <url>` with [`FETCH_REFSPECS`]. Then reopens the
    /// mirror, so later reads see the new objects and refs. Same as
    /// [`Mirror::fetch_tracking`] with no tracked refs outside those namespaces.
    pub fn fetch(&mut self, url: &str) -> Result<()> {
        self.fetch_tracking(url, &[])
    }

    /// [`Mirror::fetch`], also fetching each tracked ref of `tracked` (as the config
    /// writes them) that is a full name outside branches, tags and notes, such as
    /// `refs/changes/1/1`. Such a ref the remote does not have is not an error: it is
    /// then missing from the mirror, as an untracked deleted branch would be.
    ///
    /// git's fetch of such a ref fails both when the remote does not have it and when
    /// the transfer fails. The ref is taken for deleted only when the remote, asked
    /// with `git ls-remote`, answers without it. Any other failure is an error, and the
    /// mirror keeps the ref at the commit it last fetched.
    ///
    /// Any other ref in the mirror is deleted: a mirror cloned by an earlier version
    /// took every ref of the remote, `refs/pull/*` included.
    ///
    /// The mirror's `HEAD` follows the remote's default branch: when the remote names
    /// another branch as its `HEAD` than the mirror does, and the mirror now has that
    /// branch, the mirror's `HEAD` is pointed at it. A remote that does not say which
    /// branch its `HEAD` is leaves the mirror's `HEAD` as it was.
    ///
    /// Maintenance that git starts after a fetch runs before the command returns and
    /// not in a detached process, so nothing repacks the mirror while it is read.
    ///
    /// The mirror's own git configuration is first replaced by one the server writes
    /// ([`Mirror::reset_config`]), so the fetch goes to `url` and nothing the mirror's
    /// `config` says (a `url.*.insteadOf`, a credential helper, an ssh command) is used.
    /// A mirror that names another repository ([`FOREIGN_ENTRIES`]) is refused before
    /// git runs in it.
    pub fn fetch_tracking(&mut self, url: &str, tracked: &[String]) -> Result<()> {
        check_layout(&self.path)?;
        self.reset_config()?;
        let quiet_fetch = |refspecs: &[&str], prune: bool| {
            let mut args: Vec<&str> = vec![
                "-c",
                "gc.autoDetach=false",
                "-c",
                "maintenance.autoDetach=false",
                "fetch",
            ];
            if prune {
                args.push("--prune");
            }
            args.extend(["--quiet", "--", url]);
            args.extend(refspecs);
            run_git(Some(&self.path), args, Some(url), transfer_limit())
        };
        quiet_fetch(&FETCH_REFSPECS, true)?;
        let mut kept: Vec<&str> = Vec::new();
        for name in tracked.iter().filter(|n| Mirror::needs_own_refspec(n)) {
            match quiet_fetch(&[&format!("+{name}:{name}")], false) {
                Ok(_) => kept.push(name),
                Err(fetch_error) => {
                    let gone = ls_remote(url, &[name.as_str()])
                        .is_ok_and(|listed| listed.iter().all(|r| r.name != *name));
                    if !gone {
                        // Returned before any ref is dropped: the mirror keeps this one.
                        return Err(Error::git(format!(
                            "could not fetch the tracked ref {name}, and the remote did \
                             not confirm it is gone: {fetch_error}"
                        )));
                    }
                }
            }
        }
        self.drop_other_refs(&kept)?;
        *self = Mirror::open(&self.path)?;
        if let Ok(Some(branch)) = remote_default_branch(url) {
            self.point_head_at(&branch)?;
        }
        Ok(())
    }

    /// Replaces the mirror's `config` file with the few settings a bare mirror needs:
    /// `core.repositoryformatversion` and `core.bare`, and the extensions that say how
    /// its objects and refs are stored (`extensions.objectformat`,
    /// `extensions.refstorage`), carried over. Every other setting is dropped. The
    /// mirror is the server's: git reads its `config` in every command run there, and
    /// nothing in it is the operator's to set (fetch credentials and proxies belong in
    /// the user's or the system's git configuration). The file is replaced, not written
    /// through, so a `config` that is a link is not followed, and the temporary file is
    /// made new ([`write_new_file`]), so a link planted at its name is not followed either.
    fn reset_config(&self) -> Result<()> {
        let snapshot = self.repo.config_snapshot();
        let version = snapshot
            .integer("core.repositoryFormatVersion")
            .unwrap_or(0);
        let mut text = format!("[core]\n\trepositoryformatversion = {version}\n\tbare = true\n");
        let mut extensions = String::new();
        for key in ["objectformat", "refstorage"] {
            let Some(value) = snapshot.string(format!("extensions.{key}").as_str()) else {
                continue;
            };
            let value = value.to_string();
            if value.is_empty() || !value.chars().all(|c| c.is_ascii_alphanumeric()) {
                return Err(Error::git(format!(
                    "{}: extensions.{key} has a value exograph does not understand",
                    self.path.display()
                )));
            }
            extensions.push_str(&format!("\t{key} = {value}\n"));
        }
        if !extensions.is_empty() {
            text.push_str("[extensions]\n");
            text.push_str(&extensions);
        }
        let config = self.path.join("config");
        if std::fs::symlink_metadata(&config).is_ok_and(|m| m.is_file())
            && std::fs::read(&config).is_ok_and(|now| now == text.as_bytes())
        {
            return Ok(());
        }
        let n = CONFIG_WRITES.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let tmp = self
            .path
            .join(format!("config.exograph-{}-{n}", std::process::id()));
        let written = write_new_file(&tmp, text.as_bytes(), &config);
        if let Err(e) = written {
            let _ = std::fs::remove_file(&tmp);
            return Err(Error::io(format!("write {}", tmp.display()), e));
        }
        std::fs::rename(&tmp, &config).map_err(|e| {
            let _ = std::fs::remove_file(&tmp);
            Error::io(format!("replace {}", config.display()), e)
        })
    }

    /// True when the tracked ref `name`, as the config writes it, is not fetched by
    /// [`FETCH_REFSPECS`] and needs a refspec of its own: a full name elsewhere.
    pub fn needs_own_refspec(name: &str) -> bool {
        name.starts_with("refs/") && !KEPT_NAMESPACES.iter().any(|ns| name.starts_with(ns))
    }

    /// Deletes every ref outside [`KEPT_NAMESPACES`] but those named in `keep`, with
    /// system git: `git update-ref --stdin`.
    fn drop_other_refs(&self, keep: &[&str]) -> Result<()> {
        let listed = run_git(
            Some(&self.path),
            ["for-each-ref", "--format=%(refname)"],
            None,
            LOCAL_LIMIT,
        )?;
        let mut commands = String::new();
        for name in String::from_utf8_lossy(&listed).lines() {
            if !KEPT_NAMESPACES.iter().any(|ns| name.starts_with(ns)) && !keep.contains(&name) {
                commands.push_str(&format!("delete {name}\n"));
            }
        }
        if commands.is_empty() {
            return Ok(());
        }
        run_git_input(
            Some(&self.path),
            ["update-ref", "--stdin"],
            None,
            LOCAL_LIMIT,
            Some(commands.into_bytes()),
        )?;
        Ok(())
    }

    /// The full name of the branch the mirror's `HEAD` names, or `None` when `HEAD` is
    /// not a reference to a branch.
    pub fn head_branch(&self) -> Option<String> {
        let head = std::fs::read_to_string(self.path.join("HEAD")).ok()?;
        head.trim()
            .strip_prefix("ref: ")
            .map(|name| name.trim().to_string())
    }

    /// Makes the mirror's `HEAD` name `branch` (a full ref name), when the mirror has
    /// that ref and `HEAD` names another: `git symbolic-ref HEAD <branch>`.
    fn point_head_at(&mut self, branch: &str) -> Result<()> {
        if self.head_branch().as_deref() == Some(branch) {
            return Ok(());
        }
        let has = self
            .repo
            .try_find_reference(branch)
            .map_err(|e| Error::git(format!("look up ref {branch}: {e}")))?
            .is_some();
        if !has {
            return Ok(());
        }
        run_git(
            Some(&self.path),
            [
                OsStr::new("symbolic-ref"),
                // `branch` is what the remote said: never an option.
                OsStr::new("--end-of-options"),
                OsStr::new("HEAD"),
                OsStr::new(branch),
            ],
            None,
            LOCAL_LIMIT,
        )?;
        *self = Mirror::open(&self.path)?;
        Ok(())
    }

    /// The hash this repository names objects with.
    pub fn object_format(&self) -> ObjectFormat {
        match self.repo.object_hash() {
            gix::hash::Kind::Sha1 => ObjectFormat::Sha1,
            // Only reachable once gix is built with its `sha256` feature.
            _ => ObjectFormat::Sha256,
        }
    }

    /// Resolves a tracked ref as the config writes it to its full name and the commit it
    /// points at, peeling annotated tags.
    ///
    /// `"HEAD"` is the branch the mirror's `HEAD` names: the remote's default branch.
    /// Other names follow git's lookup rules, so `main`, `heads/main` and
    /// `refs/heads/main` are the same ref. `not_found` when there is no such ref, or the
    /// repository has no commits.
    pub fn resolve_ref(&self, name: &str) -> Result<RefTarget> {
        let missing = || Error::not_found(format!("no ref {name} in {}", self.path.display()));
        let mut reference = if name == "HEAD" {
            self.repo.head_ref()?.ok_or_else(missing)?
        } else {
            self.repo
                .try_find_reference(name)
                .map_err(|e| Error::git(format!("look up ref {name}: {e}")))?
                .ok_or_else(missing)?
        };
        let full = lossy(reference.name().as_bstr());
        let commit = reference
            .peel_to_commit()
            .map_err(|e| Error::not_found(format!("ref {full} does not lead to a commit: {e}")))?;
        Ok(RefTarget {
            name: full,
            commit: from_gix(&commit.id),
        })
    }

    /// Resolves what a caller typed to a commit: a full object id, an abbreviated one of
    /// 7 or more hex digits, a ref name or a tag. `not_found` when nothing matches or an
    /// abbreviation matches more than one object.
    pub fn resolve_rev(&self, rev: &str) -> Result<Oid> {
        let rev = rev.trim();
        if rev.is_empty() {
            return Err(Error::not_found("an empty revision names nothing"));
        }
        if let Some(oid) = Oid::from_hex(rev) {
            if self.has_commit(&oid) {
                return Ok(oid);
            }
            // The full id of an annotated tag names the commit it tags, as an
            // abbreviation of it does below. Any other object is not a commit.
            return self
                .repo
                .try_find_object(to_gix(&oid)?)
                .ok()
                .flatten()
                .filter(|object| object.kind == gix::object::Kind::Tag)
                .and_then(|object| object.peel_to_commit().ok())
                .map(|commit| from_gix(&commit.id))
                .ok_or_else(|| Error::not_found(format!("no commit {rev}")));
        }
        if rev.len() < 7 && crate::util::is_lower_hex(rev) && self.resolve_ref(rev).is_err() {
            return Err(Error::not_found(format!(
                "{rev} is too short for a commit id (7 hex digits or more) and is not a ref"
            )));
        }
        let id = self
            .repo
            .rev_parse_single(rev.as_bytes().as_bstr())
            .map_err(|e| Error::not_found(format!("cannot resolve {rev}: {e}")))?;
        let commit = id
            .object()
            .and_then(|o| o.peel_to_commit())
            .map_err(|e| Error::not_found(format!("{rev} does not name a commit: {e}")))?;
        Ok(from_gix(&commit.id))
    }

    /// True when `oid` is a commit in this mirror.
    pub fn has_commit(&self, oid: &Oid) -> bool {
        let Ok(id) = to_gix(oid) else {
            return false;
        };
        matches!(
            self.repo.try_find_header(id),
            Ok(Some(h)) if h.kind() == gix::object::Kind::Commit
        )
    }

    /// True when `tip` reaches `ancestor` (or is it): `git merge-base --is-ancestor`.
    ///
    /// Ancestry between two commit ids never changes, so answers are kept in a small
    /// process-wide cache; a walk is paid once per pair.
    pub fn is_ancestor(&self, ancestor: &Oid, tip: &Oid) -> Result<bool> {
        use std::sync::{Mutex, OnceLock};
        static KNOWN: OnceLock<Mutex<HashMap<(Oid, Oid), bool>>> = OnceLock::new();
        const KEEP: usize = 4096;
        if ancestor == tip {
            return Ok(true);
        }
        let known = KNOWN.get_or_init(Default::default);
        if let Some(answer) = known
            .lock()
            .ok()
            .and_then(|k| k.get(&(*ancestor, *tip)).copied())
        {
            return Ok(answer);
        }
        let base = self
            .repo
            .merge_base(to_gix(ancestor)?, to_gix(tip)?)
            .map_err(|e| Error::git(format!("merge base of {ancestor} and {tip}: {e}")))?;
        let answer = base.is_some_and(|base| from_gix(&base.detach()) == *ancestor);
        if let Ok(mut k) = known.lock() {
            if k.len() >= KEEP {
                k.clear();
            }
            k.insert((*ancestor, *tip), answer);
        }
        Ok(answer)
    }

    /// Reads a commit. `not_found` when the mirror has no such commit.
    pub fn commit(&self, oid: &Oid) -> Result<CommitInfo> {
        let commit = self.find_commit(oid)?;
        let decoded = commit
            .decode()
            .map_err(|e| Error::git(format!("decode commit {oid}: {e}")))?;
        let signature = |sig: gix::Result<gix::actor::SignatureRef<'_>>| match sig {
            Ok(sig) => {
                let sig = sig.trim();
                Signature {
                    name: lossy(sig.name),
                    email: lossy(sig.email),
                    time: sig.seconds(),
                }
            }
            Err(_) => Signature {
                name: String::new(),
                email: String::new(),
                time: 0,
            },
        };
        Ok(CommitInfo {
            oid: *oid,
            tree: from_gix(&decoded.tree()),
            parents: decoded.parents().map(|p| from_gix(&p)).collect(),
            author: signature(decoded.author()),
            committer: signature(decoded.committer()),
            message: lossy(decoded.message),
        })
    }

    /// The bytes of a blob. `not_found` when the mirror has no such blob.
    pub fn blob(&self, oid: &Oid) -> Result<Vec<u8>> {
        let object = self
            .repo
            .try_find_object(to_gix(oid)?)
            .map_err(|e| Error::git(format!("read object {oid}: {e}")))?
            .ok_or_else(|| Error::not_found(format!("no object {oid}")))?;
        if object.kind != gix::object::Kind::Blob {
            return Err(Error::not_found(format!("object {oid} is not a blob")));
        }
        Ok(object.detach().data)
    }

    /// The size of a blob in bytes, read from its header without inflating the content.
    pub fn blob_size(&self, oid: &Oid) -> Result<u64> {
        let header = self
            .repo
            .try_find_header(to_gix(oid)?)
            .map_err(|e| Error::git(format!("read header of {oid}: {e}")))?
            .ok_or_else(|| Error::not_found(format!("no object {oid}")))?;
        Ok(header.size())
    }

    /// Every file in a commit's tree, recursively, sorted by path. Submodules are skipped
    /// and counted. So are files whose path is not UTF-8, and files of a malformed tree
    /// (a bad name, or a path listed twice), which keep only the first of a path.
    ///
    /// A tree that expands to more than [`MAX_TREE_ENTRIES`] entries or
    /// [`MAX_TREE_PATH_BYTES`] of paths is `not_indexed`, found out by reading each
    /// distinct subtree once and before any path is built.
    pub fn tree(&self, commit: &Oid) -> Result<TreeListing> {
        let root = self.tree_id(commit)?;
        let what = format!("the tree of commit {commit}");
        let mut walk = TreeWalk::new(1);
        walk.measure(self, root, &what)?;
        let mut listing = TreeListing::default();
        // (tree, path prefix; None once a directory name on the way was not UTF-8)
        let mut stack: Vec<(ObjectId, Option<String>)> = vec![(root, Some(String::new()))];
        while let Some((tree_id, prefix)) = stack.pop() {
            for entry in walk.entries(self, tree_id, &what)? {
                if !entry.has_sound_name() {
                    listing.skipped_malformed += 1;
                    continue;
                }
                let path = match (&prefix, std::str::from_utf8(&entry.name)) {
                    (Some(prefix), Ok(name)) => Some(format!("{prefix}{name}")),
                    _ => None,
                };
                if entry.is_tree {
                    stack.push((entry.id, path.map(|p| format!("{p}/"))));
                } else if entry.is_gitlink() {
                    listing.submodules += 1;
                } else if let Some(path) = path {
                    listing.entries.push(TreeEntry {
                        path,
                        oid: from_gix(&entry.id),
                        mode: entry.mode,
                    });
                } else {
                    listing.skipped_non_utf8 += 1;
                }
            }
        }
        listing.entries.sort();
        let listed = listing.entries.len();
        // Sorted by path, then id and mode: the copy kept does not depend on tree order.
        listing
            .entries
            .dedup_by(|later, kept| later.path == kept.path);
        listing.skipped_malformed += (listed - listing.entries.len()) as u64;
        Ok(listing)
    }

    /// The file at `path` in a commit's tree. `None` when the path is absent, or names a
    /// directory or a submodule.
    pub fn entry_at(&self, commit: &Oid, path: &str) -> Result<Option<TreeEntry>> {
        let mut tree_id = self.tree_id(commit)?;
        let segments: Vec<&str> = path.split('/').filter(|s| !s.is_empty()).collect();
        let Some((last, dirs)) = segments.split_last() else {
            return Ok(None);
        };
        for dir in dirs {
            let next = self
                .read_tree(tree_id)?
                .into_iter()
                .find(|e| e.is_tree && e.name == dir.as_bytes());
            match next {
                Some(entry) => tree_id = entry.id,
                None => return Ok(None),
            }
        }
        Ok(self
            .read_tree(tree_id)?
            .into_iter()
            .find(|e| e.name == last.as_bytes() && !e.is_tree && !e.is_gitlink())
            .map(|e| TreeEntry {
                path: segments.join("/"),
                oid: from_gix(&e.id),
                mode: e.mode,
            }))
    }

    /// The first-parent history of `head`, head first, back to the root commit, or back
    /// to `stop` when it is given and lies on the chain (`stop` itself is left out).
    ///
    /// With `stop` set to the previously indexed head this yields exactly the commits a
    /// push added; `reached_stop == false` then means history was rewritten.
    pub fn first_parent_chain(&self, head: &Oid, stop: Option<&Oid>) -> Result<FirstParentChain> {
        let mut commits = Vec::new();
        let mut next = Some(*head);
        while let Some(oid) = next {
            if stop == Some(&oid) {
                return Ok(FirstParentChain {
                    commits,
                    reached_stop: true,
                });
            }
            let commit = self.find_commit(&oid)?;
            commits.push(oid);
            next = commit.parent_ids().next().map(|id| from_gix(&id));
        }
        Ok(FirstParentChain {
            commits,
            reached_stop: false,
        })
    }

    /// Every commit reachable from `tips` and not reachable from `hidden`, newest
    /// committer time first. The order among commits with the same time is not defined;
    /// sort by id where the contract asks for a total order.
    pub fn reachable(&self, tips: &[Oid], hidden: &[Oid]) -> Result<Vec<Oid>> {
        let tips: Vec<ObjectId> = tips.iter().map(to_gix).collect::<Result<_>>()?;
        let hidden: Vec<ObjectId> = hidden
            .iter()
            .filter(|h| self.has_commit(h))
            .map(to_gix)
            .collect::<Result<_>>()?;
        if tips.is_empty() {
            return Ok(Vec::new());
        }
        let walk = self
            .repo
            .rev_walk(tips)
            .with_hidden(hidden)
            .sorting(gix::revision::walk::Sorting::ByCommitTime(
                gix::traverse::commit::simple::CommitTimeOrder::NewestFirst,
            ))
            .all()
            .map_err(|e| Error::git(format!("start a commit walk: {e}")))?;
        let mut out = Vec::new();
        for info in walk {
            let info = info.map_err(|e| Error::git(format!("walk commits: {e}")))?;
            out.push(from_gix(&info.id));
        }
        Ok(out)
    }

    /// What `commit` changed against its first parent; a root commit is compared with
    /// the empty tree. Sorted by path. No rename detection.
    ///
    /// Submodule entries are ignored, as in [`Mirror::tree`], and so are paths that are
    /// not UTF-8. A change of the executable bit alone is `Modified` with equal ids.
    pub fn changes(&self, commit: &Oid) -> Result<Vec<Change>> {
        let c = self.find_commit(commit)?;
        let new_tree = c
            .tree_id()
            .map_err(|e| Error::git(format!("commit {commit} has no tree: {e}")))?
            .detach();
        let old_tree = match c.parent_ids().next() {
            Some(parent) => Some(self.tree_id(&from_gix(&parent))?),
            None => None,
        };
        self.diff_tree_ids(old_tree, Some(new_tree))
    }

    /// What changed between the trees of two commits, `old` to `new`, in the same form
    /// as [`Mirror::changes`]. `old == None` compares with the empty tree.
    pub fn diff_commits(&self, old: Option<&Oid>, new: &Oid) -> Result<Vec<Change>> {
        let old_tree = match old {
            Some(old) => Some(self.tree_id(old)?),
            None => None,
        };
        self.diff_tree_ids(old_tree, Some(self.tree_id(new)?))
    }

    /// The note attached to `commit` under `notes_ref` (for example `refs/notes/ai`), as
    /// `git notes` stores it. `None` when the ref does not exist or holds no note for
    /// that commit.
    pub fn note(&self, notes_ref: &str, commit: &Oid) -> Result<Option<Vec<u8>>> {
        let Ok(target) = self.resolve_ref(notes_ref) else {
            return Ok(None);
        };
        let hex = commit.to_hex();
        // git stores a note at the commit's hex, optionally fanned out into directories
        // of two hex digits once there are many notes.
        for candidate in [
            hex.clone(),
            format!("{}/{}", &hex[..2], &hex[2..]),
            format!("{}/{}/{}", &hex[..2], &hex[2..4], &hex[4..]),
        ] {
            if let Some(entry) = self.entry_at(&target.commit, &candidate)? {
                return self.blob(&entry.oid).map(Some);
            }
        }
        Ok(None)
    }

    /// For each line of `path` as of `commit`, the commit that last changed it, in line
    /// order. `lines` limits the answer to `[first, last]`, 1-based and inclusive. No
    /// rename following. `not_found` when the path is not a file at that commit.
    pub fn blame(
        &self,
        commit: &Oid,
        path: &str,
        lines: Option<[u32; 2]>,
    ) -> Result<Vec<BlameHunk>> {
        let Some(entry) = self.entry_at(commit, path)? else {
            return Err(Error::not_found(format!(
                "no file {path} at commit {commit}"
            )));
        };
        // The span is checked here, against the file itself: gix panics on a span that
        // is empty or lies wholly outside the file.
        let total = crate::text::count_lines(&self.blob(&entry.oid)?);
        if total == 0 && lines.is_none() {
            return Ok(Vec::new());
        }
        let ranges = match lines {
            Some([first, last]) => {
                if first == 0 || first > last {
                    return Err(Error::invalid(
                        "lines",
                        format!(
                            "[{first}, {last}] is not a span: lines count from 1 and first must not be after last"
                        ),
                    ));
                }
                if u64::from(first) > total {
                    return Err(Error::invalid(
                        "lines",
                        format!("line {first} is past the end of {path}, which has {total} lines"),
                    ));
                }
                let last = u64::from(last).min(total) as u32;
                gix::blame::BlameRanges::from_one_based_inclusive_range(first..=last)
                    .map_err(|e| Error::invalid("lines", e.to_string()))?
            }
            None => gix::blame::BlameRanges::default(),
        };
        let since = self.blame_since(commit, path)?;
        let options = gix::repository::blame_file::Options {
            diff_algorithm: Some(gix::diff::blob::Algorithm::Histogram),
            ranges,
            since: since.map(|seconds| gix::date::Time::new(seconds, 0)),
            rewrites: None,
        };
        let outcome = self
            .repo
            .blame_file(path.as_bytes().as_bstr(), to_gix(commit)?, options)
            .map_err(|e| Error::git(format!("blame {path} at {commit}: {e}")))?;
        let mut hunks: Vec<BlameHunk> = outcome
            .entries
            .iter()
            .map(|e| {
                let first = e.start_in_blamed_file + 1;
                BlameHunk {
                    lines: [first, first + e.len.get() - 1],
                    commit: from_gix(&e.commit_id),
                    source_first: e.start_in_source_file + 1,
                    cut: false,
                }
            })
            .collect();
        hunks.sort_by_key(|h| h.lines[0]);
        if let Some(since) = since {
            // A run gix put on a commit older than the limit is where the walk stopped,
            // not where the lines were written.
            let mut times: HashMap<Oid, i64> = HashMap::new();
            for hunk in &mut hunks {
                let time = match times.get(&hunk.commit) {
                    Some(time) => *time,
                    None => {
                        let time = self.commit_time(&hunk.commit)?;
                        times.insert(hunk.commit, time);
                        time
                    }
                };
                hunk.cut = time < since;
            }
        }
        Ok(hunks)
    }

    fn commit_time(&self, oid: &Oid) -> Result<i64> {
        self.find_commit(oid)?
            .time()
            .map(|t| t.seconds)
            .map_err(|e| Error::git(format!("read the time of commit {oid}: {e}")))
    }

    /// The `since` that keeps a blame of `path` at `commit` within
    /// [`BLAME_MAX_DIFF_LINES`] and [`BLAME_MAX_COMMITS`]; `None` when the whole
    /// history fits.
    ///
    /// It walks the history as gix's blame does, newest commit time first, and counts
    /// the lines of both sides of every diff that blame could make: a parent holding
    /// the same blob passes the file on without a diff (and gix then follows that
    /// parent alone); a parent holding another blob costs both. At the commit where a
    /// limit is passed it answers that commit's time plus one: gix then walks only
    /// commits newer than it, none of which this walk left out, so its work is at most
    /// what was counted. The count is an upper bound, since gix stops as soon as every
    /// line is placed.
    fn blame_since(&self, commit: &Oid, path: &str) -> Result<Option<i64>> {
        let mut lines_of: HashMap<Oid, u64> = HashMap::new();
        let mut lines = |oid: &Oid| -> Result<u64> {
            if let Some(n) = lines_of.get(oid) {
                return Ok(*n);
            }
            let n = crate::text::count_lines(&self.blob(oid)?);
            lines_of.insert(*oid, n);
            Ok(n)
        };
        let mut queue: std::collections::BinaryHeap<(i64, Oid)> =
            std::collections::BinaryHeap::new();
        let mut seen: HashSet<Oid> = HashSet::from([*commit]);
        queue.push((self.commit_time(commit)?, *commit));
        let (mut spent, mut walked) = (0u64, 0u64);
        while let Some((time, oid)) = queue.pop() {
            walked += 1;
            if walked > BLAME_MAX_COMMITS {
                return Ok(Some(time.saturating_add(1)));
            }
            let Some(entry) = self.entry_at(&oid, path)? else {
                continue;
            };
            let mut parents: Vec<(Oid, Oid)> = Vec::new();
            let mut same: Option<Oid> = None;
            for parent in self.find_commit(&oid)?.parent_ids() {
                let parent = from_gix(&parent);
                match self.entry_at(&parent, path) {
                    Ok(Some(found)) if found.oid == entry.oid => {
                        same = Some(parent);
                        break;
                    }
                    Ok(Some(found)) => parents.push((parent, found.oid)),
                    Ok(None) | Err(Error::NotFound(_)) => {}
                    Err(e) => return Err(e),
                }
            }
            let next: Vec<Oid> = match same {
                Some(parent) => vec![parent],
                None => {
                    for (_, blob) in &parents {
                        spent = spent
                            .saturating_add(lines(&entry.oid)?)
                            .saturating_add(lines(blob)?);
                    }
                    if spent > BLAME_MAX_DIFF_LINES {
                        return Ok(Some(time.saturating_add(1)));
                    }
                    parents.into_iter().map(|(parent, _)| parent).collect()
                }
            };
            for parent in next {
                if seen.insert(parent) {
                    queue.push((self.commit_time(&parent)?, parent));
                }
            }
        }
        Ok(None)
    }

    fn find_commit(&self, oid: &Oid) -> Result<gix::Commit<'_>> {
        let object = self
            .repo
            .try_find_object(to_gix(oid)?)
            .map_err(|e| Error::git(format!("read object {oid}: {e}")))?
            .ok_or_else(|| Error::not_found(format!("no commit {oid}")))?;
        object
            .try_into_commit()
            .map_err(|_| Error::not_found(format!("object {oid} is not a commit")))
    }

    fn tree_id(&self, commit: &Oid) -> Result<ObjectId> {
        Ok(self
            .find_commit(commit)?
            .tree_id()
            .map_err(|e| Error::git(format!("commit {commit} has no tree: {e}")))?
            .detach())
    }

    fn read_tree(&self, id: ObjectId) -> Result<Vec<RawEntry>> {
        let tree = self
            .repo
            .find_tree(id)
            .map_err(|e| Error::git(format!("read tree {id}: {e}")))?;
        let mut entries = Vec::new();
        for entry in tree.iter() {
            let entry = entry.map_err(|e| Error::git(format!("decode tree {id}: {e}")))?;
            let mode = entry.mode();
            entries.push(RawEntry {
                name: entry.filename().to_vec(),
                mode: u32::from(mode.value()),
                id: entry.object_id(),
                is_tree: mode.is_tree(),
            });
        }
        Ok(entries)
    }

    /// Walks two trees side by side, descending only where they differ.
    ///
    /// The walk may spend twice the budget of [`Mirror::tree`], one for each side. A
    /// directory only one side has is measured before it is walked, so a "git bomb"
    /// added or deleted in one commit is `not_indexed` at once.
    fn diff_tree_ids(&self, old: Option<ObjectId>, new: Option<ObjectId>) -> Result<Vec<Change>> {
        let what = "the change between the two trees";
        let mut walk = TreeWalk::new(2);
        let mut out = Vec::new();
        // (old, new, prefix, whether the budget was already charged for all below)
        let mut stack: Vec<(Option<ObjectId>, Option<ObjectId>, String, bool)> =
            vec![(old, new, String::new(), false)];
        // Pairs of directories walked side by side. A pair met again under another path
        // gives the same rows again: it is charged for both its sides whole when it is
        // met, before it is walked, so shared subtrees on both sides cannot multiply the
        // work either.
        let mut pairs: HashSet<(ObjectId, ObjectId)> = HashSet::new();
        while let Some((old, new, prefix, paid)) = stack.pop() {
            if old == new {
                continue;
            }
            let mut load = |id: Option<ObjectId>| -> Result<BTreeMap<Vec<u8>, RawEntry>> {
                Ok(match id {
                    Some(id) => walk
                        .entries(self, id, what)?
                        .iter()
                        .filter(|e| !e.is_gitlink() && e.has_sound_name())
                        .map(|e| (e.name.clone(), e.clone()))
                        .collect(),
                    None => BTreeMap::new(),
                })
            };
            let mut old_entries = load(old)?;
            let new_entries = load(new)?;
            if !paid {
                let count = (old_entries.len() + new_entries.len()) as u64;
                let bytes: u64 = old_entries
                    .keys()
                    .chain(new_entries.keys())
                    .map(|name| (prefix.len() + name.len()) as u64)
                    .sum();
                walk.spend(count, bytes, what)?;
            }
            let mut names: Vec<Vec<u8>> = old_entries.keys().cloned().collect();
            names.extend(
                new_entries
                    .keys()
                    .filter(|n| !old_entries.contains_key(*n))
                    .cloned(),
            );
            for name in names {
                let Ok(name_str) = std::str::from_utf8(&name) else {
                    continue;
                };
                let path = format!("{prefix}{name_str}");
                let o = old_entries.remove(&name);
                let n = new_entries.get(&name);
                // A directory on either side is walked; a file on either side is a row.
                let old_tree = o.as_ref().filter(|e| e.is_tree).map(|e| e.id);
                let new_tree = n.filter(|e| e.is_tree).map(|e| e.id);
                let dir = format!("{path}/");
                match (old_tree, new_tree) {
                    (None, None) => {}
                    (Some(only), None) | (None, Some(only)) if !paid => {
                        // Everything below is listed: charge it whole, before walking.
                        let (n, b) = walk.measure(self, only, what)?;
                        walk.spend(
                            n,
                            b.saturating_add(n.saturating_mul(dir.len() as u64)),
                            what,
                        )?;
                        stack.push((old_tree, new_tree, dir, true));
                    }
                    (Some(a), Some(b)) if !paid && a != b && !pairs.insert((a, b)) => {
                        let (old_n, old_b) = walk.measure(self, a, what)?;
                        let (new_n, new_b) = walk.measure(self, b, what)?;
                        let n = old_n.saturating_add(new_n);
                        let bytes = old_b
                            .saturating_add(new_b)
                            .saturating_add(n.saturating_mul(dir.len() as u64));
                        walk.spend(n, bytes, what)?;
                        stack.push((old_tree, new_tree, dir, true));
                    }
                    _ => stack.push((old_tree, new_tree, dir, paid)),
                }
                let old_file = o.as_ref().filter(|e| !e.is_tree);
                let new_file = n.filter(|e| !e.is_tree);
                let status = match (old_file, new_file) {
                    (None, None) => continue,
                    (None, Some(_)) => ChangeStatus::Added,
                    (Some(_), None) => ChangeStatus::Deleted,
                    (Some(a), Some(b)) if a.id == b.id && a.mode == b.mode => continue,
                    (Some(a), Some(b)) if a.is_symlink() != b.is_symlink() => {
                        ChangeStatus::TypeChanged
                    }
                    (Some(_), Some(_)) => ChangeStatus::Modified,
                };
                out.push(Change {
                    path,
                    status,
                    old: old_file.map(|e| from_gix(&e.id)),
                    new: new_file.map(|e| from_gix(&e.id)),
                    old_mode: old_file.map(|e| e.mode),
                    new_mode: new_file.map(|e| e.mode),
                });
            }
        }
        out.sort();
        Ok(out)
    }
}

impl std::fmt::Debug for Mirror {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Mirror").field("path", &self.path).finish()
    }
}

/// Git's own test for binary content: a NUL byte in the first 8000 bytes.
pub fn is_binary(bytes: &[u8]) -> bool {
    bytes[..bytes.len().min(8000)].contains(&0)
}

/// The line diff from `old` to `new`, as the changed stretches in order, using the
/// histogram algorithm with git's indent heuristic. Lines are split at `\n`.
///
/// The sums of `new_lines` and of `old_lines` are the `change.added` and
/// `change.deleted` counts. Callers decide what is binary ([`is_binary`]) before calling.
///
/// The work is capped (GC-3): the histogram diff grows faster than linearly on lines
/// drawn from a few values, and a pair of 1 M-line files of `a` to `d` took seconds.
/// When the lines between the common start and the common end of the two sides number
/// more than 200,000 in all, those lines are reported as one stretch replaced whole,
/// without diffing them. That is still a correct diff, only not a minimal one, so the
/// counts are an upper bound, as `git diff --break-rewrites` counts a rewrite.
pub fn diff_lines(old: &[u8], new: &[u8]) -> Vec<LineHunk> {
    use gix::diff::blob::{Algorithm, InternedInput, diff_with_slider_heuristics};
    /// Lines, on both sides together, past which the middle is not diffed.
    const MAX_DIFFED_LINES: usize = 200_000;
    let input = InternedInput::new(old, new);
    let (before, after) = (&input.before, &input.after);
    let prefix = before.iter().zip(after).take_while(|(a, b)| a == b).count();
    let suffix = before[prefix..]
        .iter()
        .rev()
        .zip(after[prefix..].iter().rev())
        .take_while(|(a, b)| a == b)
        .count();
    let (old_mid, new_mid) = (
        before.len() - prefix - suffix,
        after.len() - prefix - suffix,
    );
    if old_mid + new_mid > MAX_DIFFED_LINES {
        let at = u32::try_from(prefix + 1).unwrap_or(u32::MAX);
        return vec![LineHunk {
            old_start: at,
            old_lines: u32::try_from(old_mid).unwrap_or(u32::MAX),
            new_start: at,
            new_lines: u32::try_from(new_mid).unwrap_or(u32::MAX),
        }];
    }
    let diff = diff_with_slider_heuristics(Algorithm::Histogram, &input);
    diff.hunks()
        .map(|h| LineHunk {
            old_start: h.before.start + 1,
            old_lines: h.before.end - h.before.start,
            new_start: h.after.start + 1,
            new_lines: h.after.end - h.after.start,
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::git::testkit;
    use crate::git::testkit::TestRepo;

    /// With several links, the refusal names the first by name, whatever order the file
    /// system lists the directory in (audit P1, check 1.11, hypothesis 46).
    #[cfg(unix)]
    #[test]
    fn find_link_names_the_first_link_by_name() {
        let tmp = tempfile::tempdir().unwrap();
        let path = tmp.path().join("m.git");
        std::fs::create_dir_all(path.join("objects/pack")).unwrap();
        std::fs::create_dir_all(path.join("refs/heads")).unwrap();
        let elsewhere = tmp.path().join("elsewhere");
        std::fs::create_dir(&elsewhere).unwrap();
        // Created last name first, so a listing in creation order does not pass by luck.
        for n in (1..=8).rev() {
            let link = path.join(format!("refs/heads/r{n}"));
            std::os::unix::fs::symlink(&elsewhere, link).unwrap();
        }
        assert_eq!(
            find_link(&path).unwrap(),
            Some(PathBuf::from("refs/heads/r1"))
        );
        for n in (1..=8).rev() {
            let link = path.join(format!("objects/l{n}"));
            std::os::unix::fs::symlink(&elsewhere, link).unwrap();
        }
        assert_eq!(find_link(&path).unwrap(), Some(PathBuf::from("objects/l1")));
    }

    /// A small history with a branch, a merge, a tag, a symlink and a note:
    ///
    /// ```text
    /// c1 --- c2 --- c4 (merge of side) --- c5   main, tag v1 at c2
    ///          \   /
    ///           c3                              side
    /// ```
    struct Fixture {
        _tmp: tempfile::TempDir,
        repo: TestRepo,
        mirror: Mirror,
        c: [Oid; 5],
    }

    fn fixture() -> Fixture {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("work"));
        repo.write("README.md", "# Payments\n");
        repo.write("src/price.rs", "fn price() -> u32 {\n    1\n}\n");
        let c1 = repo.commit("Add the price function");
        repo.write("src/price.rs", "fn price() -> u32 {\n    2\n}\n");
        repo.write("src/quote.rs", "struct Quote;\n");
        let c2 = repo
            .commit("Raise the price\n\nIt was too low.\n\nCo-Authored-By: Bot <bot@example.test>");
        repo.tag("v1", Some("first release"));
        repo.branch("side");
        repo.checkout("side");
        repo.write("src/side.rs", "fn side() {}\n");
        let c3 = repo.commit_as("Add side", "Grace Fixture", "grace@example.test");
        repo.checkout("main");
        let c4 = repo.merge("side", "Merge side");
        repo.remove("README.md");
        repo.symlink("link", "src/price.rs");
        repo.write("bin/tool", "#!/bin/sh\n");
        repo.set_executable("bin/tool");
        let c5 = repo.commit("Drop the readme, add a link and a tool");
        repo.add_note("refs/notes/ai", &c2, "model: example/model-1\n");
        let (mirror, cloned) =
            Mirror::ensure(&tmp.path().join("mirrors/x.git"), &repo.url()).unwrap();
        assert!(cloned);
        Fixture {
            _tmp: tmp,
            repo,
            mirror,
            c: [c1, c2, c3, c4, c5],
        }
    }

    #[test]
    fn a_sha256_repository_is_refused_with_a_message_that_says_why() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path().join("s.git");
        let made = std::process::Command::new("git")
            .args(["init", "--quiet", "--bare", "--object-format=sha256"])
            .arg(&dir)
            .env("GIT_CONFIG_GLOBAL", "/dev/null")
            .env("GIT_CONFIG_SYSTEM", "/dev/null")
            .output()
            .unwrap();
        assert!(
            made.status.success(),
            "{}",
            String::from_utf8_lossy(&made.stderr)
        );
        let message = match Mirror::open(&dir) {
            Ok(_) => panic!("a SHA-256 repository was opened"),
            Err(e) => e.to_string(),
        };
        assert!(message.contains("SHA-256"), "{message}");
    }

    /// A clone interrupted in another process (any process id) left its temporary
    /// directory, possibly a whole repository; the next clone of that mirror removes
    /// every one of them, and nothing else beside it.
    #[test]
    fn a_clone_removes_the_leftovers_of_every_interrupted_clone_of_its_mirror() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = testkit::TestRepo::init(tmp.path().join("up"));
        repo.write("a.txt", "one\n");
        repo.commit("First");
        let mirrors = tmp.path().join("mirrors");
        let gone = [
            "m.git.cloning-1",
            "m.git.cloning-4194303",
            &format!("m.git.cloning-{}", std::process::id()),
        ];
        for name in gone {
            std::fs::create_dir_all(mirrors.join(name).join("objects/pack")).unwrap();
            std::fs::write(mirrors.join(name).join("HEAD"), "ref: refs/heads/main\n").unwrap();
        }
        std::fs::write(mirrors.join("m.git.cloning-2"), "a file left the same way").unwrap();
        // Entries that are not temporary clones of m.git.
        let kept = [
            "m.git.cloning-7.git",
            "m.git.cloning-",
            "n.git.cloning-1",
            "m.git.cloning-1x",
        ];
        for name in kept {
            std::fs::create_dir_all(mirrors.join(name)).unwrap();
        }
        let (_, cloned) = Mirror::ensure(&mirrors.join("m.git"), &repo.url()).unwrap();
        assert!(cloned);
        let mut left: Vec<String> = std::fs::read_dir(&mirrors)
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
            .collect();
        left.sort();
        let mut wanted: Vec<String> = kept.iter().map(|k| k.to_string()).collect();
        wanted.push("m.git".to_string());
        wanted.sort();
        assert_eq!(left, wanted);
    }

    #[test]
    fn a_default_branch_renamed_on_the_remote_is_followed_by_the_next_fetch() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = testkit::TestRepo::init(tmp.path().join("up"));
        repo.write("a.txt", "one\n");
        repo.commit("First");
        let (mut mirror, _) = Mirror::ensure(&tmp.path().join("m.git"), &repo.url()).unwrap();
        assert_eq!(mirror.resolve_ref("HEAD").unwrap().name, "refs/heads/main");

        repo.git(&["branch", "-m", "main", "trunk"]);
        repo.write("a.txt", "two\n");
        let second = repo.commit("Second");
        mirror.fetch(&repo.url()).unwrap();

        let head = mirror.resolve_ref("HEAD").unwrap();
        assert_eq!(head.name, "refs/heads/trunk");
        assert_eq!(head.commit, second);
        assert_eq!(mirror.head_branch().as_deref(), Some("refs/heads/trunk"));
        assert_eq!(
            remote_default_branch(&repo.url()).unwrap().as_deref(),
            Some("refs/heads/trunk")
        );
    }

    /// Audit P0, G-2: a fetch goes to the URL it is given and uses nothing the
    /// mirror's own `config` says, which is replaced by one the server writes.
    #[test]
    fn a_fetch_replaces_the_mirrors_own_config() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = testkit::TestRepo::init(tmp.path().join("up"));
        repo.write("a.txt", "one\n");
        repo.commit("First");
        let path = tmp.path().join("m.git");
        let (mut mirror, _) = Mirror::ensure(&path, &repo.url()).unwrap();
        let config = path.join("config");
        let mut text = std::fs::read_to_string(&config).unwrap();
        text.push_str(&format!(
            "[url \"{}\"]\n\tinsteadOf = {}\n[credential]\n\thelper = {}\n",
            tmp.path().join("nowhere.git").display(),
            repo.url(),
            tmp.path().join("helper").display(),
        ));
        std::fs::write(&config, text).unwrap();
        repo.write("a.txt", "two\n");
        let second = repo.commit("Second");
        mirror.fetch(&repo.url()).unwrap();
        assert_eq!(mirror.resolve_ref("HEAD").unwrap().commit, second);
        assert_eq!(
            std::fs::read_to_string(&config).unwrap(),
            "[core]\n\trepositoryformatversion = 0\n\tbare = true\n"
        );
        let names: Vec<String> = std::fs::read_dir(&path)
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
            .collect();
        assert!(!names.iter().any(|n| n.starts_with("config.")), "{names:?}");
    }

    /// Audit P0, G-2: git also takes a repository's configuration, refs and objects
    /// from another directory when the mirror holds a `commondir` file, a `.git` (file
    /// or directory) or a `gitdir` file. A mirror with one is neither opened nor
    /// fetched into, and a fetch never reaches the repository it names.
    #[test]
    fn a_mirror_that_names_another_repository_is_refused() {
        for entry in ["commondir", ".git", ".git/", "gitdir"] {
            let tmp = tempfile::tempdir().unwrap();
            let mut repo = testkit::TestRepo::init(tmp.path().join("up"));
            repo.write("a.txt", "one\n");
            let first = repo.commit("First");
            let path = tmp.path().join("m.git");
            let (mut mirror, _) = Mirror::ensure(&path, &repo.url()).unwrap();
            let mut other = testkit::TestRepo::init(tmp.path().join("other"));
            other.write("a.txt", "planted\n");
            other.commit("Planted");
            let evil = tmp.path().join("evil.git");
            Mirror::ensure(&evil, &repo.url()).unwrap();
            std::fs::write(
                evil.join("config"),
                format!(
                    "[core]\n\trepositoryformatversion = 0\n\tbare = true\n[url \"{}\"]\n\tinsteadOf = {}\n",
                    other.url(),
                    repo.url()
                ),
            )
            .unwrap();
            let name = entry.trim_end_matches('/');
            match entry {
                "commondir" => {
                    std::fs::write(path.join(name), format!("{}\n", evil.display())).unwrap()
                }
                ".git/" => {
                    std::fs::create_dir(path.join(name)).unwrap();
                    std::fs::write(path.join(".git/HEAD"), "ref: refs/heads/main\n").unwrap();
                }
                _ => std::fs::write(path.join(name), format!("gitdir: {}\n", evil.display()))
                    .unwrap(),
            }
            repo.write("a.txt", "two\n");
            repo.commit("Second");

            let err = mirror.fetch(&repo.url()).unwrap_err().to_string();
            assert!(err.contains(&format!("`{name}`")), "{entry}: {err}");
            let err = match Mirror::open(&path) {
                Ok(_) => panic!("{entry}: the mirror was opened"),
                Err(e) => e.to_string(),
            };
            assert!(err.contains(&format!("`{name}`")), "{entry}: {err}");
            let main = std::fs::read_to_string(path.join("refs/heads/main"))
                .or_else(|_| std::fs::read_to_string(path.join("packed-refs")))
                .unwrap();
            assert!(main.contains(&first.to_hex()), "{entry}: the mirror moved");
        }
    }

    /// Audit P0, G-2 (second review): a mirror git does not take for a repository, here
    /// one whose `HEAD` says `ref: main` (gix reads it; git does not), would make
    /// `git -C <mirror>` walk up into the repository the mirror sits in, read that
    /// repository's configuration and fetch into its branches. The mirror is refused
    /// when it is opened and when it is fetched, and a git command run in it all the
    /// same (`drop_other_refs`, which does not check the layout) finds no repository:
    /// the outer repository's refs, `HEAD` and configuration are as they were.
    #[test]
    fn a_mirror_git_does_not_take_for_a_repository_never_reaches_the_repository_above() {
        let broken = [
            "HEAD without refs/",
            "HEAD of no sense",
            "short object id",
            "refs is a file",
            "objects is missing",
        ];
        let break_it = |what: &str, m: &Path| match what {
            "HEAD without refs/" => std::fs::write(m.join("HEAD"), "ref: main\n").unwrap(),
            "HEAD of no sense" => std::fs::write(m.join("HEAD"), "nothing\n").unwrap(),
            "short object id" => std::fs::write(m.join("HEAD"), "0123abcd\n").unwrap(),
            "refs is a file" => {
                std::fs::rename(m.join("refs"), m.join("refs.x")).unwrap();
                std::fs::write(m.join("refs"), "").unwrap();
            }
            _ => std::fs::rename(m.join("objects"), m.join("objects.x")).unwrap(),
        };
        for what in broken {
            let tmp = tempfile::tempdir().unwrap();
            let mut up = TestRepo::init(tmp.path().join("up"));
            up.write("a.txt", "one\n");
            up.commit("First");
            // The repository the root sits in: two branches, a ref outside the
            // namespaces a mirror keeps, and `HEAD` detached, so that git would fetch
            // into its `main` rather than refuse to.
            let mut outer = TestRepo::init(tmp.path().join("outer"));
            outer.write("o.txt", "outer\n");
            let own = outer.commit("Outer");
            outer.branch("work");
            outer.git(&["update-ref", "refs/pull/1/head", &own.to_hex()]);
            outer.git(&["checkout", "--quiet", "--detach"]);
            let path = outer.path().join("mirrors/m.git");
            let (mut mirror, _) = Mirror::ensure(&path, &up.url()).unwrap();
            up.write("a.txt", "two\n");
            up.commit("Second");
            let refs = |r: &TestRepo| r.git(&["for-each-ref", "--format=%(refname) %(objectname)"]);
            let outer_refs = refs(&outer);
            let outer_head = outer.head();
            let outer_config = std::fs::read(outer.path().join(".git/config")).unwrap();
            break_it(what, &path);

            let err = mirror.fetch(&up.url()).unwrap_err().to_string();
            assert!(
                err.contains("would not take it for a repository"),
                "{what}: {err}"
            );
            let err = match Mirror::open(&path) {
                Ok(_) => panic!("{what}: the mirror was opened"),
                Err(e) => e.to_string(),
            };
            assert!(
                err.contains("would not take it for a repository"),
                "{what}: {err}"
            );
            let err = mirror.drop_other_refs(&[]).unwrap_err().to_string();
            assert!(err.contains("not a git repository"), "{what}: {err}");

            assert_eq!(refs(&outer), outer_refs, "{what}");
            assert!(outer_refs.contains("refs/pull/1/head"), "{outer_refs}");
            assert_eq!(outer.head(), outer_head, "{what}");
            assert_eq!(
                std::fs::read(outer.path().join(".git/config")).unwrap(),
                outer_config,
                "{what}"
            );
            assert!(!outer.path().join(".git/FETCH_HEAD").exists(), "{what}");
        }
    }

    /// Every file under `dir`, at any depth and without following links, with its
    /// bytes, and every directory and link: what a test compares to see that nothing
    /// under `dir` changed.
    #[cfg(unix)]
    fn snapshot(dir: &Path) -> BTreeMap<String, Vec<u8>> {
        let mut seen = BTreeMap::new();
        let mut dirs = vec![dir.to_path_buf()];
        while let Some(at) = dirs.pop() {
            for entry in std::fs::read_dir(&at).unwrap() {
                let entry = entry.unwrap();
                let kind = entry.file_type().unwrap();
                let name = entry
                    .path()
                    .strip_prefix(dir)
                    .unwrap()
                    .to_string_lossy()
                    .into_owned();
                if kind.is_dir() {
                    dirs.push(entry.path());
                    seen.insert(format!("{name}/"), Vec::new());
                } else if kind.is_symlink() {
                    let target = std::fs::read_link(entry.path()).unwrap();
                    seen.insert(
                        format!("{name}@"),
                        target.to_string_lossy().into_owned().into_bytes(),
                    );
                } else {
                    seen.insert(name, std::fs::read(entry.path()).unwrap());
                }
            }
        }
        seen
    }

    /// Audit P0, G-2 (third review): git follows a link inside the mirror, so a
    /// directory under `refs` or `objects` that is a link to another repository's would
    /// have a fetch prune and move that repository's refs, or write objects into it; a
    /// link at `config`, `HEAD`, `packed-refs`, `FETCH_HEAD` or `objects/info/alternates`
    /// would have git read or write another file; and a mirror that is itself a link
    /// would be reset and fetched into whole. Each is planted here, pointing into
    /// another repository: the mirror is neither opened nor fetched, and nothing in the
    /// other repository changes.
    #[cfg(unix)]
    #[test]
    fn a_mirror_with_a_link_inside_its_refs_or_objects_is_refused() {
        // What is planted, as a path inside the mirror, and whether its target is a
        // directory. "" is the mirror itself.
        let planted: [(&str, bool); 13] = [
            ("", true),
            ("refs/heads", true),
            ("refs/tags", true),
            ("refs/notes", true),
            ("refs/heads/team", true),
            ("objects/info", true),
            ("objects/pack", true),
            ("objects/ab", true),
            ("config", false),
            ("HEAD", false),
            ("packed-refs", false),
            ("FETCH_HEAD", false),
            ("objects/info/alternates", false),
        ];
        for (inside, is_dir) in planted {
            let tmp = tempfile::tempdir().unwrap();
            let mut up = TestRepo::init(tmp.path().join("up"));
            up.write("a.txt", "one\n");
            let first = up.commit("First");
            up.branch("keepme");
            let path = tmp.path().join("mirrors/m.git");
            let (mut mirror, _) = Mirror::ensure(&path, &up.url()).unwrap();
            // The repository the link points into, a mirror of `up` too, with a loose
            // ref and a ref of its own the remote does not have.
            let victim = tmp.path().join("victim.git");
            Mirror::ensure(&victim, &up.url()).unwrap();
            for dir in ["refs/heads/team", "refs/notes", "objects/ab"] {
                std::fs::create_dir_all(victim.join(dir)).unwrap();
            }
            std::fs::write(
                victim.join("refs/heads/team/own"),
                format!("{}\n", first.to_hex()),
            )
            .unwrap();
            std::fs::write(victim.join("objects/info/alternates"), "/nowhere/objects\n").unwrap();
            std::fs::write(victim.join("FETCH_HEAD"), "precious\n").unwrap();
            let before = snapshot(&victim);

            if inside.is_empty() {
                std::fs::rename(&path, tmp.path().join("aside.git")).unwrap();
                std::os::unix::fs::symlink(&victim, &path).unwrap();
            } else {
                let at = path.join(inside);
                if is_dir {
                    let _ = std::fs::remove_dir_all(&at);
                } else {
                    let _ = std::fs::remove_file(&at);
                }
                std::os::unix::fs::symlink(victim.join(inside), &at).unwrap();
            }
            up.write("a.txt", "two\n");
            up.commit("Second");
            up.git(&["branch", "-D", "keepme"]);

            let expected = if inside.is_empty() {
                "the mirror is a link".to_owned()
            } else {
                format!("`{inside}`")
            };
            let err = mirror.fetch(&up.url()).unwrap_err().to_string();
            assert!(err.contains(&expected), "{inside}: {err}");
            assert!(err.contains("cloned again"), "{inside}: {err}");
            let err = match Mirror::open(&path) {
                Ok(_) => panic!("{inside}: the mirror was opened"),
                Err(e) => e.to_string(),
            };
            assert!(err.contains(&expected), "{inside}: {err}");
            assert_eq!(
                snapshot(&victim),
                before,
                "{inside}: the link's target changed"
            );
        }
    }

    /// The checks of [`find_link`] pass a mirror with many refs, nested in directories
    /// and some of them loose, and a mirror that sits under a `mirrors` directory that
    /// is itself a link.
    #[test]
    fn a_mirror_with_many_refs_passes_the_layout_check() {
        let tmp = tempfile::tempdir().unwrap();
        let mut up = TestRepo::init(tmp.path().join("up"));
        up.write("a.txt", "one\n");
        let first = up.commit("First");
        // Branches nested two directories deep, and tags, all at `first`.
        fn create(up: &TestRepo, at: &Oid, from: usize, to: usize) {
            let hex = at.to_hex();
            let mut lines = String::new();
            for n in from..to {
                lines.push_str(&format!("create refs/heads/team/{}/b{n} {hex}\n", n % 40));
                lines.push_str(&format!("create refs/tags/v{n} {hex}\n"));
            }
            up.git_stdin(&["update-ref", "--stdin"], lines.as_bytes());
        }
        create(&up, &first, 0, 600);
        up.add_note("refs/notes/ai", &first, "model: example/model-1\n");
        let mirrors = tmp.path().join("mirrors");
        #[cfg(unix)]
        {
            let real = tmp.path().join("real-mirrors");
            std::fs::create_dir(&real).unwrap();
            std::os::unix::fs::symlink(&real, &mirrors).unwrap();
        }
        let path = mirrors.join("m.git");
        let (mut mirror, cloned) = Mirror::ensure(&path, &up.url()).unwrap();
        assert!(cloned);
        // Fetched after the clone, these may be written loose or packed.
        create(&up, &first, 600, 800);
        up.write("a.txt", "two\n");
        let second = up.commit("Second");
        mirror.fetch(&up.url()).unwrap();
        // Whether a fetch leaves refs loose or packs them depends on git's version (the
        // CI runner's git packed them), so loose refs nested in directories are written
        // here as git writes them: one file per ref, holding the object id.
        let loose = path.join("refs/heads/team/0/deep");
        std::fs::create_dir_all(&loose).unwrap();
        for n in 0..50 {
            std::fs::write(loose.join(format!("l{n}")), format!("{}\n", first.to_hex())).unwrap();
        }
        check_layout(&path).unwrap();
        assert_eq!(find_link(&path).unwrap(), None);
        let mirror = Mirror::open(&path).unwrap();
        assert_eq!(
            mirror
                .resolve_ref("refs/heads/team/0/deep/l49")
                .unwrap()
                .commit,
            first
        );
        assert_eq!(mirror.resolve_ref("HEAD").unwrap().commit, second);
        assert_eq!(
            mirror.resolve_ref("refs/heads/team/7/b647").unwrap().commit,
            first
        );
        assert_eq!(mirror.resolve_ref("refs/tags/v799").unwrap().commit, first);
    }

    /// Audit P0, G-2 (second review): the temporary file `reset_config` writes is made
    /// new, so a link planted at its name is removed rather than written through, and
    /// the new `config` keeps the old one's permissions.
    #[test]
    fn a_link_at_the_temporary_name_of_the_config_is_not_followed() {
        let tmp = tempfile::tempdir().unwrap();
        let mut up = TestRepo::init(tmp.path().join("up"));
        up.write("a.txt", "one\n");
        up.commit("First");
        let path = tmp.path().join("m.git");
        let (mut mirror, _) = Mirror::ensure(&path, &up.url()).unwrap();
        let victim = tmp.path().join("victim.txt");
        std::fs::write(&victim, "precious\n").unwrap();
        let config = path.join("config");
        let mut text = std::fs::read_to_string(&config).unwrap();
        text.push_str("[core]\n\tsshCommand = x\n");
        std::fs::write(&config, text).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&config, std::fs::Permissions::from_mode(0o640)).unwrap();
            // The names this process will try next, with room for other tests' fetches.
            let next = CONFIG_WRITES.load(std::sync::atomic::Ordering::Relaxed);
            for n in next..next + 256 {
                let name = path.join(format!("config.exograph-{}-{n}", std::process::id()));
                let _ = std::os::unix::fs::symlink(&victim, name);
            }
        }
        mirror.fetch(&up.url()).unwrap();
        assert_eq!(std::fs::read_to_string(&victim).unwrap(), "precious\n");
        let meta = std::fs::symlink_metadata(&config).unwrap();
        assert!(meta.is_file());
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(meta.permissions().mode() & 0o777, 0o640);
        }
        assert_eq!(
            std::fs::read_to_string(&config).unwrap(),
            "[core]\n\trepositoryformatversion = 0\n\tbare = true\n"
        );
    }

    /// The settings that say how a mirror's objects and refs are stored survive the
    /// reset; a value that is not a plain word is refused rather than written.
    #[test]
    fn a_mirrors_storage_extensions_are_kept() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = testkit::TestRepo::init(tmp.path().join("up"));
        repo.write("a.txt", "one\n");
        repo.commit("First");
        let path = tmp.path().join("m.git");
        Mirror::ensure(&path, &repo.url()).unwrap();
        let config = path.join("config");
        let kept = "[core]\n\trepositoryformatversion = 1\n\tbare = true\n[extensions]\n\tobjectformat = sha1\n\trefstorage = files\n";
        std::fs::write(
            &config,
            "[core]\n\trepositoryformatversion = 1\n\tbare = true\n\tsshCommand = x\n[extensions]\n\tobjectFormat = sha1\n\trefStorage = files\n\tworktreeConfig = true\n",
        )
        .unwrap();
        Mirror::open(&path).unwrap().reset_config().unwrap();
        assert_eq!(std::fs::read_to_string(&config).unwrap(), kept);
        std::fs::write(
            &config,
            "[core]\n\trepositoryformatversion = 1\n\tbare = true\n[extensions]\n\trefstorage = \"files x\"\n",
        )
        .unwrap();
        let err = Mirror::open(&path).unwrap().reset_config().unwrap_err();
        assert!(err.to_string().contains("extensions.refstorage"), "{err}");
    }

    /// The branch the remote names as its `HEAD` is passed to `git symbolic-ref` as a
    /// name, never as an option: a name that begins with `-` is refused by git instead
    /// of being read as `-q`.
    #[test]
    fn a_default_branch_that_looks_like_an_option_is_not_one() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = testkit::TestRepo::init(tmp.path().join("up"));
        repo.write("a.txt", "one\n");
        let first = repo.commit("First");
        let path = tmp.path().join("m.git");
        Mirror::ensure(&path, &repo.url()).unwrap();
        std::fs::write(path.join("refs/heads/-q"), format!("{}\n", first.to_hex())).unwrap();
        let mut mirror = Mirror::open(&path).unwrap();
        let err = mirror.point_head_at("-q").unwrap_err();
        assert!(err.to_string().contains("symbolic-ref"), "{err}");
        assert_eq!(mirror.head_branch().as_deref(), Some("refs/heads/main"));
    }

    #[test]
    fn a_mirror_can_move_to_another_thread() {
        fn assert_send<T: Send>() {}
        assert_send::<Mirror>();
    }

    #[test]
    fn fixture_ids_are_deterministic() {
        let a = fixture();
        let b = fixture();
        assert_eq!(
            a.c, b.c,
            "fixed names, emails and dates give fixed object ids"
        );
    }

    #[test]
    fn ensure_clones_once_then_opens() {
        let f = fixture();
        let (again, cloned) = Mirror::ensure(f.mirror.path(), &f.repo.url()).unwrap();
        assert!(!cloned);
        assert_eq!(again.path(), f.mirror.path());
        assert_eq!(f.mirror.object_format(), ObjectFormat::Sha1);
        assert!(f.mirror.path().join("HEAD").exists());
        // No leftover temporary clone.
        let siblings: Vec<_> = std::fs::read_dir(f.mirror.path().parent().unwrap())
            .unwrap()
            .map(|e| e.unwrap().file_name())
            .collect();
        assert_eq!(siblings.len(), 1);
    }

    #[test]
    fn ensure_reports_a_failed_clone() {
        let tmp = tempfile::tempdir().unwrap();
        let missing = tmp.path().join("no-such-repo");
        let target = tmp.path().join("mirrors/x.git");
        let err = Mirror::ensure(&target, missing.to_str().unwrap()).unwrap_err();
        assert!(matches!(err, Error::Git(_)));
        assert!(!target.exists());
        assert_eq!(
            std::fs::read_dir(tmp.path().join("mirrors"))
                .unwrap()
                .count(),
            0
        );
    }

    #[test]
    fn refs_resolve_to_full_names_and_commits() {
        let f = fixture();
        let head = f.mirror.resolve_ref("HEAD").unwrap();
        assert_eq!(head.name, "refs/heads/main");
        assert_eq!(head.commit, f.c[4]);
        for name in ["main", "heads/main", "refs/heads/main"] {
            assert_eq!(f.mirror.resolve_ref(name).unwrap(), head, "{name}");
        }
        let side = f.mirror.resolve_ref("side").unwrap();
        assert_eq!(side.name, "refs/heads/side");
        assert_eq!(side.commit, f.c[2]);
        let tag = f.mirror.resolve_ref("v1").unwrap();
        assert_eq!(tag.name, "refs/tags/v1");
        assert_eq!(tag.commit, f.c[1], "an annotated tag peels to its commit");
        assert!(matches!(
            f.mirror.resolve_ref("nope"),
            Err(Error::NotFound(_))
        ));
    }

    #[test]
    fn an_empty_repository_has_no_head() {
        let tmp = tempfile::tempdir().unwrap();
        let repo = TestRepo::init(tmp.path().join("work"));
        let (mirror, _) = Mirror::ensure(&tmp.path().join("m.git"), &repo.url()).unwrap();
        assert!(matches!(
            mirror.resolve_ref("HEAD"),
            Err(Error::NotFound(_))
        ));
    }

    #[test]
    fn revs_resolve_to_commits() {
        let f = fixture();
        let hex = f.c[1].to_hex();
        assert_eq!(f.mirror.resolve_rev(&hex).unwrap(), f.c[1]);
        assert_eq!(f.mirror.resolve_rev(&hex[..7]).unwrap(), f.c[1]);
        assert_eq!(f.mirror.resolve_rev(&hex[..12]).unwrap(), f.c[1]);
        assert_eq!(f.mirror.resolve_rev("main").unwrap(), f.c[4]);
        assert_eq!(f.mirror.resolve_rev("refs/heads/side").unwrap(), f.c[2]);
        assert_eq!(f.mirror.resolve_rev("v1").unwrap(), f.c[1]);
        assert_eq!(f.mirror.resolve_rev("refs/tags/v1").unwrap(), f.c[1]);
        assert_eq!(f.mirror.resolve_rev("HEAD").unwrap(), f.c[4]);
        for bad in ["", "nope", &hex[..4], "0000000", &"0".repeat(40)] {
            assert!(
                matches!(f.mirror.resolve_rev(bad), Err(Error::NotFound(_))),
                "{bad:?}"
            );
        }
        // A blob id is an object, but not a commit.
        let blob = f
            .mirror
            .entry_at(&f.c[4], "src/quote.rs")
            .unwrap()
            .unwrap()
            .oid;
        assert!(matches!(
            f.mirror.resolve_rev(&blob.to_hex()),
            Err(Error::NotFound(_))
        ));
        assert!(f.mirror.has_commit(&f.c[0]));
        assert!(!f.mirror.has_commit(&blob));
    }

    #[test]
    fn commits_decode() {
        let f = fixture();
        let c1 = f.mirror.commit(&f.c[0]).unwrap();
        assert!(c1.parents.is_empty());
        assert_eq!(c1.subject(), "Add the price function");
        assert_eq!(c1.author.name, testkit::AUTHOR_NAME);
        assert_eq!(c1.author.email, testkit::AUTHOR_EMAIL);
        assert_eq!(c1.author.time, testkit::BASE_TIME);
        assert_eq!(c1.committer.time, testkit::BASE_TIME);

        let c2 = f.mirror.commit(&f.c[1]).unwrap();
        assert_eq!(c2.parents, [f.c[0]]);
        assert_eq!(c2.subject(), "Raise the price");
        assert_eq!(
            c2.body(),
            "It was too low.\n\nCo-Authored-By: Bot <bot@example.test>"
        );
        assert_eq!(
            c2.committer.time,
            testkit::BASE_TIME + testkit::STEP_SECONDS
        );

        let c3 = f.mirror.commit(&f.c[2]).unwrap();
        assert_eq!(c3.author.name, "Grace Fixture");
        assert_eq!(c3.author.email, "grace@example.test");
        assert_eq!(
            c3.committer.name,
            testkit::AUTHOR_NAME,
            "only the author was overridden"
        );

        let c4 = f.mirror.commit(&f.c[3]).unwrap();
        assert_eq!(c4.parents, [f.c[1], f.c[2]], "first parent first");
        assert_ne!(c4.tree, c2.tree);

        let blob = f
            .mirror
            .entry_at(&f.c[4], "src/quote.rs")
            .unwrap()
            .unwrap()
            .oid;
        assert!(matches!(f.mirror.commit(&blob), Err(Error::NotFound(_))));
        let absent = Oid::from_bytes(&[9; 20]).unwrap();
        assert!(matches!(f.mirror.commit(&absent), Err(Error::NotFound(_))));
    }

    #[test]
    fn trees_list_files_recursively() {
        let f = fixture();
        let t = f.mirror.tree(&f.c[4]).unwrap();
        let listed: Vec<(&str, u32)> = t
            .entries
            .iter()
            .map(|e| (e.path.as_str(), e.mode))
            .collect();
        assert_eq!(
            listed,
            [
                ("bin/tool", 0o100755),
                ("link", 0o120000),
                ("src/price.rs", 0o100644),
                ("src/quote.rs", 0o100644),
                ("src/side.rs", 0o100644),
            ]
        );
        assert_eq!(t.skipped_non_utf8, 0);
        assert_eq!(t.submodules, 0);
        assert_eq!(0o100644, 33188, "the mode the contract's example names");

        let first = f.mirror.tree(&f.c[0]).unwrap();
        let paths: Vec<&str> = first.entries.iter().map(|e| e.path.as_str()).collect();
        assert_eq!(paths, ["README.md", "src/price.rs"]);
    }

    #[test]
    fn blobs_and_entries() {
        let f = fixture();
        let entry = f.mirror.entry_at(&f.c[4], "src/price.rs").unwrap().unwrap();
        assert_eq!(entry.path, "src/price.rs");
        assert_eq!(entry.mode, 0o100644);
        let bytes = f.mirror.blob(&entry.oid).unwrap();
        assert_eq!(bytes, b"fn price() -> u32 {\n    2\n}\n");
        assert_eq!(f.mirror.blob_size(&entry.oid).unwrap(), bytes.len() as u64);

        let old = f.mirror.entry_at(&f.c[0], "src/price.rs").unwrap().unwrap();
        assert_ne!(old.oid, entry.oid);
        assert_eq!(
            f.mirror.blob(&old.oid).unwrap(),
            b"fn price() -> u32 {\n    1\n}\n"
        );

        let link = f.mirror.entry_at(&f.c[4], "link").unwrap().unwrap();
        assert_eq!(
            f.mirror.blob(&link.oid).unwrap(),
            b"src/price.rs",
            "a link's blob is its target"
        );

        assert!(
            f.mirror.entry_at(&f.c[4], "src").unwrap().is_none(),
            "a directory"
        );
        assert!(
            f.mirror.entry_at(&f.c[4], "README.md").unwrap().is_none(),
            "deleted"
        );
        assert!(f.mirror.entry_at(&f.c[4], "src/nope.rs").unwrap().is_none());
        assert!(f.mirror.entry_at(&f.c[4], "").unwrap().is_none());
        assert!(
            matches!(f.mirror.blob(&f.c[0]), Err(Error::NotFound(_))),
            "a commit is not a blob"
        );
        let absent = Oid::from_bytes(&[9; 20]).unwrap();
        assert!(matches!(f.mirror.blob(&absent), Err(Error::NotFound(_))));
    }

    #[test]
    fn first_parent_chains() {
        let f = fixture();
        let [c1, c2, c3, c4, c5] = f.c;
        let all = f.mirror.first_parent_chain(&c5, None).unwrap();
        assert_eq!(
            all.commits,
            [c5, c4, c2, c1],
            "the side commit is not on the chain"
        );
        assert!(!all.reached_stop);

        let since = f.mirror.first_parent_chain(&c5, Some(&c2)).unwrap();
        assert_eq!(since.commits, [c5, c4]);
        assert!(since.reached_stop);

        let none = f.mirror.first_parent_chain(&c5, Some(&c5)).unwrap();
        assert!(none.commits.is_empty() && none.reached_stop);

        // c3 is not on main's first-parent chain: the walk runs to the root and says so.
        let rewritten = f.mirror.first_parent_chain(&c5, Some(&c3)).unwrap();
        assert_eq!(rewritten.commits.len(), 4);
        assert!(!rewritten.reached_stop);
    }

    #[test]
    fn reachable_walks() {
        let f = fixture();
        let [c1, c2, c3, c4, c5] = f.c;
        let all = f.mirror.reachable(&[c5], &[]).unwrap();
        assert_eq!(all, [c5, c4, c3, c2, c1], "newest committer time first");
        let new = f.mirror.reachable(&[c5], &[c2]).unwrap();
        assert_eq!(new, [c5, c4, c3]);
        assert!(f.mirror.reachable(&[c5], &[c5]).unwrap().is_empty());
        assert!(f.mirror.reachable(&[], &[]).unwrap().is_empty());
        // A hidden commit the mirror does not have is ignored rather than fatal.
        let absent = Oid::from_bytes(&[9; 20]).unwrap();
        assert_eq!(f.mirror.reachable(&[c2], &[absent]).unwrap(), [c2, c1]);
    }

    fn brief(changes: &[Change]) -> Vec<(String, &'static str)> {
        changes
            .iter()
            .map(|c| (c.path.clone(), c.status.as_str()))
            .collect()
    }

    #[test]
    fn changes_against_the_first_parent() {
        let f = fixture();
        let [c1, c2, _c3, c4, c5] = f.c;

        let root = f.mirror.changes(&c1).unwrap();
        assert_eq!(
            brief(&root),
            [
                ("README.md".to_string(), "A"),
                ("src/price.rs".to_string(), "A")
            ],
            "a root commit is compared with the empty tree"
        );
        assert!(root.iter().all(|c| c.old.is_none() && c.new.is_some()));

        let second = f.mirror.changes(&c2).unwrap();
        assert_eq!(
            brief(&second),
            [
                ("src/price.rs".to_string(), "M"),
                ("src/quote.rs".to_string(), "A")
            ]
        );
        let modified = &second[0];
        assert_eq!(
            modified.old,
            Some(f.mirror.entry_at(&c1, "src/price.rs").unwrap().unwrap().oid)
        );
        assert_eq!(
            modified.new,
            Some(f.mirror.entry_at(&c2, "src/price.rs").unwrap().unwrap().oid)
        );
        assert_eq!(modified.old_mode, Some(0o100644));

        let merge = f.mirror.changes(&c4).unwrap();
        assert_eq!(
            brief(&merge),
            [("src/side.rs".to_string(), "A")],
            "a merge shows what it brought into the first parent"
        );

        let last = f.mirror.changes(&c5).unwrap();
        assert_eq!(
            brief(&last),
            [
                ("README.md".to_string(), "D"),
                ("bin/tool".to_string(), "A"),
                ("link".to_string(), "A"),
            ]
        );
        assert!(last[0].new.is_none() && last[0].old.is_some());

        let span = f.mirror.diff_commits(Some(&c1), &c5).unwrap();
        assert_eq!(span.len(), 6);
        assert_eq!(f.mirror.diff_commits(Some(&c5), &c5).unwrap(), []);
        assert_eq!(f.mirror.diff_commits(None, &c1).unwrap(), root);
    }

    #[test]
    fn type_and_mode_changes() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("work"));
        repo.write("a", "x\n");
        repo.write("dir/inner", "y\n");
        repo.write("tool", "#!/bin/sh\n");
        let c1 = repo.commit("one");
        repo.remove("a");
        repo.symlink("a", "tool");
        repo.set_executable("tool");
        repo.remove("dir/inner");
        repo.write("dir", "now a file\n");
        let c2 = repo.commit("two");
        let (mirror, _) = Mirror::ensure(&tmp.path().join("m.git"), &repo.url()).unwrap();
        let changes = mirror.changes(&c2).unwrap();
        assert_eq!(
            brief(&changes),
            [
                ("a".to_string(), "T"),
                ("dir".to_string(), "A"),
                ("dir/inner".to_string(), "D"),
                ("tool".to_string(), "M"),
            ]
        );
        let tool = &changes[3];
        assert_eq!(tool.old, tool.new, "only the executable bit changed");
        assert_eq!(
            (tool.old_mode, tool.new_mode),
            (Some(0o100644), Some(0o100755))
        );
        assert_eq!(mirror.changes(&c1).unwrap().len(), 3);
    }

    #[test]
    fn notes_are_read_when_present() {
        let f = fixture();
        let note = f.mirror.note("refs/notes/ai", &f.c[1]).unwrap();
        assert_eq!(note.as_deref(), Some(&b"model: example/model-1\n"[..]));
        assert_eq!(f.mirror.note("refs/notes/ai", &f.c[0]).unwrap(), None);
        assert_eq!(f.mirror.note("refs/notes/absent", &f.c[1]).unwrap(), None);
    }

    #[test]
    fn fetch_brings_new_commits_and_prunes() {
        let mut f = fixture();
        let before = f.mirror.resolve_ref("HEAD").unwrap().commit;
        f.repo.write("src/new.rs", "fn new() {}\n");
        let c6 = f.repo.commit("Add new");
        f.repo.git(&["branch", "-D", "side"]);
        assert_eq!(
            f.mirror.resolve_ref("HEAD").unwrap().commit,
            before,
            "not fetched yet"
        );

        let remote = ls_remote(&f.repo.url(), &["HEAD", "refs/heads/main"]).unwrap();
        assert_eq!(remote.len(), 2);
        assert!(remote.iter().all(|r| r.commit == c6));
        assert!(remote.iter().any(|r| r.name == "HEAD"));
        let tags = ls_remote(&f.repo.url(), &["refs/tags/v1"]).unwrap();
        assert_eq!(tags.len(), 1);
        assert_eq!(
            tags[0].commit, f.c[1],
            "ls-remote reports the peeled commit of a tag"
        );

        f.mirror.fetch(&f.repo.url()).unwrap();
        assert_eq!(f.mirror.resolve_ref("HEAD").unwrap().commit, c6);
        assert!(f.mirror.has_commit(&c6));
        assert!(
            matches!(f.mirror.resolve_ref("side"), Err(Error::NotFound(_))),
            "pruned"
        );
        let chain = f.mirror.first_parent_chain(&c6, Some(&before)).unwrap();
        assert_eq!(chain.commits, [c6]);
        assert!(chain.reached_stop);
    }

    /// GC-6: the mirror takes branches, tags and notes only. A pull request's head
    /// (`refs/pull/*`) is neither cloned nor fetched, its commit is not in the mirror,
    /// and a mirror that already held such refs loses them at the next fetch. A tracked
    /// ref elsewhere, named in full, is still fetched.
    #[test]
    fn only_branches_tags_notes_and_tracked_refs_are_mirrored() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("work"));
        repo.write("a.rs", "fn a() {}\n");
        let base = repo.commit("base");
        repo.tag("v1", None);
        repo.add_note("refs/notes/ai", &base, "note");
        repo.branch("outsider");
        repo.checkout("outsider");
        repo.write("a.rs", "fn a() { steal_tokens() }\n");
        let outsider = repo.commit("outsider");
        repo.git(&["update-ref", "refs/pull/1/head", &outsider.to_hex()]);
        repo.write("b.rs", "fn b() {}\n");
        let custom = repo.commit("custom");
        repo.git(&["update-ref", "refs/custom/x", &custom.to_hex()]);
        repo.checkout("main");
        repo.git(&["branch", "-D", "outsider"]);

        let path = tmp.path().join("m.git");
        let (mut mirror, cloned) = Mirror::ensure(&path, &repo.url()).unwrap();
        assert!(cloned);
        let refs = |m: &Mirror| -> Vec<String> {
            let out = run_git(
                Some(m.path()),
                ["for-each-ref", "--format=%(refname)"],
                None,
                LOCAL_LIMIT,
            )
            .unwrap();
            String::from_utf8(out)
                .unwrap()
                .lines()
                .map(str::to_string)
                .collect()
        };
        assert_eq!(
            refs(&mirror),
            ["refs/heads/main", "refs/notes/ai", "refs/tags/v1"]
        );
        assert!(
            !mirror.has_commit(&outsider),
            "the pull request's commit is not cloned"
        );
        assert_eq!(mirror.resolve_ref("HEAD").unwrap().commit, base);

        // A mirror an earlier version cloned with every ref.
        run_git(
            Some(&path),
            ["fetch", "--quiet", "--", &repo.url(), "+refs/*:refs/*"],
            None,
            LOCAL_LIMIT,
        )
        .unwrap();
        assert!(refs(&mirror).contains(&"refs/pull/1/head".to_string()));
        mirror
            .fetch_tracking(
                &repo.url(),
                &[
                    "HEAD".to_string(),
                    "refs/custom/x".to_string(),
                    "refs/gone/y".to_string(),
                ],
            )
            .unwrap();
        assert_eq!(
            refs(&mirror),
            [
                "refs/custom/x",
                "refs/heads/main",
                "refs/notes/ai",
                "refs/tags/v1"
            ]
        );
        assert_eq!(mirror.resolve_ref("refs/custom/x").unwrap().commit, custom);
        mirror.fetch(&repo.url()).unwrap();
        assert_eq!(
            refs(&mirror),
            ["refs/heads/main", "refs/notes/ai", "refs/tags/v1"]
        );
        assert!(Mirror::needs_own_refspec("refs/pull/1/head"));
        assert!(!Mirror::needs_own_refspec("refs/heads/main"));
        assert!(!Mirror::needs_own_refspec("main"));
    }

    /// H-6: a tracked ref the remote still lists, whose fetch fails (here the remote
    /// lost the object it names), is an error, and the mirror keeps the ref at the
    /// commit it last fetched. A ref the remote no longer lists is still dropped.
    #[test]
    fn a_failed_fetch_of_a_tracked_ref_is_an_error_and_keeps_the_ref() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("work"));
        repo.write("a.rs", "fn a() {}\n");
        let base = repo.commit("base");
        repo.git(&["update-ref", "refs/custom/x", &base.to_hex()]);
        let tracked = ["HEAD".to_string(), "refs/custom/x".to_string()];
        let (mut mirror, _) = Mirror::ensure(&tmp.path().join("m.git"), &repo.url()).unwrap();
        mirror.fetch_tracking(&repo.url(), &tracked).unwrap();
        assert_eq!(mirror.resolve_ref("refs/custom/x").unwrap().commit, base);

        let tree = repo.git(&["rev-parse", "HEAD^{tree}"]);
        let lost = repo.git_stdin(
            &["commit-tree", tree.trim(), "-p", &base.to_hex()],
            b"lost\n",
        );
        let lost = lost.trim();
        repo.git(&["update-ref", "refs/custom/x", lost]);
        std::fs::remove_file(
            repo.path()
                .join(".git/objects")
                .join(&lost[..2])
                .join(&lost[2..]),
        )
        .unwrap();

        let err = mirror.fetch_tracking(&repo.url(), &tracked).unwrap_err();
        assert!(matches!(err, Error::Git(_)), "{err:?}");
        assert!(err.to_string().contains("refs/custom/x"), "{err}");
        let mut mirror = Mirror::open(mirror.path()).unwrap();
        assert_eq!(mirror.resolve_ref("refs/custom/x").unwrap().commit, base);

        repo.git(&["update-ref", "-d", "refs/custom/x"]);
        mirror.fetch_tracking(&repo.url(), &tracked).unwrap();
        assert!(matches!(
            mirror.resolve_ref("refs/custom/x"),
            Err(Error::NotFound(_))
        ));
    }

    #[test]
    fn file_urls_work() {
        let f = fixture();
        let tmp = tempfile::tempdir().unwrap();
        let url = format!("file://{}", f.repo.path().display());
        let (mirror, _) = Mirror::ensure(&tmp.path().join("m.git"), &url).unwrap();
        assert_eq!(mirror.resolve_ref("HEAD").unwrap().commit, f.c[4]);
    }

    #[test]
    fn blame_names_the_last_commit_per_line() {
        let f = fixture();
        let [c1, c2, ..] = f.c;
        let hunks = f.mirror.blame(&f.c[4], "src/price.rs", None).unwrap();
        let spans: Vec<([u32; 2], Oid)> = hunks.iter().map(|h| (h.lines, h.commit)).collect();
        assert_eq!(spans, [([1, 1], c1), ([2, 2], c2), ([3, 3], c1)]);
        let one = f
            .mirror
            .blame(&f.c[4], "src/price.rs", Some([2, 2]))
            .unwrap();
        assert_eq!(one.len(), 1);
        assert_eq!((one[0].lines, one[0].commit), ([2, 2], c2));
        assert!(matches!(
            f.mirror.blame(&f.c[4], "src/absent.rs", None),
            Err(Error::NotFound(_))
        ));
    }

    /// GC-3: blame stops at its limit on work. The lines it could not trace further are
    /// put on the commit where it stopped and marked `cut`; what it traced before is
    /// exact. Two commits of 600 k lines drawn from `a` to `d` (the PoC's pathological
    /// diff) are answered at once instead of after a long histogram diff.
    #[test]
    fn blame_stops_at_its_limit_on_work_and_marks_what_it_could_not_place() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("work"));
        let mut seed: u64 = 0x9e37_79b9_7f4a_7c15;
        let mut random_lines = |n: usize| -> String {
            (0..n)
                .map(|_| {
                    seed = seed
                        .wrapping_mul(6_364_136_223_846_793_005)
                        .wrapping_add(1_442_695_040_888_963_407);
                    format!("{}\n", ["a", "b", "c", "d"][(seed >> 62) as usize])
                })
                .collect()
        };
        repo.write("data.txt", random_lines(600_000));
        repo.commit("first");
        repo.write("data.txt", random_lines(600_000));
        let rewritten = repo.commit("rewrite");

        // 300 k distinct lines, all rewritten, then one line changed: the newest diff
        // fits the limit, the one before does not.
        let numbered =
            |prefix: &str| -> String { (0..300_000).map(|i| format!("{prefix} {i}\n")).collect() };
        repo.write("lines.txt", numbered("old"));
        repo.commit("old lines");
        let new = numbered("new");
        repo.write("lines.txt", &new);
        let renewed = repo.commit("new lines");
        repo.write("lines.txt", new.replacen("new 0\n", "first\n", 1));
        let head = repo.commit("first line");
        let (mirror, _) = Mirror::ensure(&tmp.path().join("m.git"), &repo.url()).unwrap();

        // The work is counted, not timed (audit P1, T-2): the diff of `rewritten`
        // against its parent holds both sides of 600 k lines, past the limit, so the
        // walk stops at that commit and gix is told to walk only commits newer than it.
        // No diff handed to gix is the one past the limit.
        const { assert!(2 * 600_000 > BLAME_MAX_DIFF_LINES) };
        assert_eq!(
            mirror.blame_since(&head, "data.txt").unwrap(),
            Some(mirror.commit_time(&rewritten).unwrap() + 1)
        );
        let hunks = mirror.blame(&head, "data.txt", Some([1, 5])).unwrap();
        assert_eq!(hunks.len(), 1);
        assert_eq!(hunks[0].lines, [1, 5]);
        assert_eq!(hunks[0].commit, rewritten);
        assert!(hunks[0].cut);

        // 2 * 300 k lines for `renewed`, and the newest diff on top: past the limit at
        // `renewed`.
        assert_eq!(
            mirror.blame_since(&head, "lines.txt").unwrap(),
            Some(mirror.commit_time(&renewed).unwrap() + 1)
        );
        let hunks = mirror.blame(&head, "lines.txt", None).unwrap();
        let spans: Vec<([u32; 2], Oid, bool)> =
            hunks.iter().map(|h| (h.lines, h.commit, h.cut)).collect();
        assert_eq!(
            spans,
            [([1, 1], head, false), ([2, 300_000], renewed, true)]
        );
    }

    /// A second commit made from a tree written by hand, so the tree can hold what a
    /// working directory on this machine could not: here a file name and a directory
    /// name that are not UTF-8, and a submodule entry.
    #[test]
    fn non_utf8_paths_and_submodules_are_skipped_and_counted() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("work"));
        repo.write("plain.txt", "plain\n");
        let c1 = repo.commit("one");

        let blob = repo
            .git_stdin(&["hash-object", "-w", "--stdin"], b"odd\n")
            .trim()
            .to_string();
        let plain = repo
            .git(&["rev-parse", "HEAD:plain.txt"])
            .trim()
            .to_string();
        // A directory whose own name is not UTF-8, holding a file with a plain name.
        let inner = repo
            .git_stdin(
                &["mktree", "-z"],
                format!("100644 blob {blob}\tinside.txt\0").as_bytes(),
            )
            .trim()
            .to_string();
        let mut listing: Vec<u8> = Vec::new();
        listing.extend_from_slice(format!("100644 blob {blob}\tcaf").as_bytes());
        listing.extend_from_slice(b"\xe9.txt\0");
        listing.extend_from_slice(format!("040000 tree {inner}\tdir").as_bytes());
        listing.extend_from_slice(b"\xff\0");
        listing.extend_from_slice(format!("100644 blob {plain}\tplain.txt\0").as_bytes());
        // A submodule entry names a commit of another repository; any id will do.
        listing.extend_from_slice(format!("160000 commit {}\tvendor\0", c1.to_hex()).as_bytes());
        let tree = repo
            .git_stdin(&["mktree", "-z", "--missing"], &listing)
            .trim()
            .to_string();
        let c2_hex = repo.git(&[
            "commit-tree",
            &tree,
            "-p",
            &c1.to_hex(),
            "-m",
            "odd names and a submodule",
        ]);
        let c2 = Oid::from_hex(c2_hex.trim()).unwrap();
        repo.git(&["update-ref", "refs/heads/main", &c2.to_hex()]);

        let (mirror, _) = Mirror::ensure(&tmp.path().join("m.git"), &repo.url()).unwrap();
        assert_eq!(mirror.resolve_ref("HEAD").unwrap().commit, c2);
        let t = mirror.tree(&c2).unwrap();
        let paths: Vec<&str> = t.entries.iter().map(|e| e.path.as_str()).collect();
        assert_eq!(paths, ["plain.txt"], "only the UTF-8 path is listed");
        assert_eq!(
            t.skipped_non_utf8, 2,
            "the odd file, and the file under the odd directory"
        );
        assert_eq!(t.submodules, 1);
        assert_eq!(
            mirror.changes(&c2).unwrap(),
            [],
            "neither a submodule nor a non-UTF-8 path gives a change row"
        );
        assert!(mirror.entry_at(&c2, "vendor").unwrap().is_none());
    }

    /// Writes a tree object as given, entry by entry, without the checks `git mktree`
    /// makes: `(mode, name, id)`.
    fn raw_tree(repo: &TestRepo, entries: &[(&str, &[u8], &Oid)]) -> Oid {
        let mut bytes = Vec::new();
        for (mode, name, id) in entries {
            bytes.extend_from_slice(mode.as_bytes());
            bytes.push(b' ');
            bytes.extend_from_slice(name);
            bytes.push(0);
            bytes.extend_from_slice(id.as_bytes());
        }
        let hex = repo.git_stdin(
            &["hash-object", "-t", "tree", "-w", "--literally", "--stdin"],
            &bytes,
        );
        Oid::from_hex(hex.trim()).unwrap()
    }

    /// GC-5: a tree git would never write (a name twice, a name with a slash) is listed
    /// with each path once, and what was left out is counted.
    #[test]
    fn a_malformed_tree_lists_each_path_once() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("work"));
        repo.write("a/b", "real\n");
        let c1 = repo.commit("base");
        let blob = |text: &str| {
            Oid::from_hex(
                repo.git_stdin(&["hash-object", "-w", "--stdin"], text.as_bytes())
                    .trim(),
            )
            .unwrap()
        };
        let hello = blob("hello\n");
        let other = blob("other\n");
        let sub = raw_tree(&repo, &[("100644", b"b", &blob("real\n"))]);
        let tree = raw_tree(
            &repo,
            &[
                ("40000", b"a", &sub),
                ("100644", b"a/b", &other),
                ("100644", b"x.txt", &hello),
                ("100644", b"x.txt", &other),
                ("100644", b"..", &hello),
            ],
        );
        let c2 = Oid::from_hex(
            repo.git(&[
                "commit-tree",
                &tree.to_hex(),
                "-p",
                &c1.to_hex(),
                "-m",
                "dup",
            ])
            .trim(),
        )
        .unwrap();
        repo.git(&["update-ref", "refs/heads/main", &c2.to_hex()]);

        let (mirror, _) = Mirror::ensure(&tmp.path().join("m.git"), &repo.url()).unwrap();
        let t = mirror.tree(&c2).unwrap();
        let paths: Vec<&str> = t.entries.iter().map(|e| e.path.as_str()).collect();
        assert_eq!(paths, ["a/b", "x.txt"]);
        assert_eq!(t.entries[0].oid, sub_blob(&mirror, &c1));
        assert_eq!(t.skipped_malformed, 3, "a/b as a name, .., and x.txt again");
        assert_eq!(t.skipped_paths(), 3);
        let changed = brief(&mirror.changes(&c2).unwrap());
        assert_eq!(changed, [("x.txt".to_string(), "A")]);
    }

    /// A commit of `tree` on top of `parent` (none: a root commit), made `main`.
    fn commit_tree(repo: &TestRepo, tree: &Oid, parent: Option<&Oid>, message: &str) -> Oid {
        let tree = tree.to_hex();
        let parent = parent.map(Oid::to_hex);
        let mut args = vec!["commit-tree", tree.as_str(), "-m", message];
        if let Some(parent) = &parent {
            args.extend(["-p", parent.as_str()]);
        }
        let commit = Oid::from_hex(repo.git(&args).trim()).unwrap();
        repo.git(&["update-ref", "refs/heads/main", &commit.to_hex()]);
        commit
    }

    /// GC-1: a "git bomb" (ten million paths in a few hundred bytes of trees) is
    /// refused by listing and by diff alike, at once and without expanding it; a tree
    /// that shares subtrees within the limits is listed in full as before.
    #[test]
    fn a_git_bomb_is_refused_without_being_expanded() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("work"));
        repo.write("a.txt", "a\n");
        let base = repo.commit("base");
        let small = crate::git::write_git_bomb(&repo, 10, 3, 2);
        let fine = commit_tree(&repo, &small, Some(&base), "a thousand files");
        let bomb = crate::git::write_git_bomb(&repo, 10, 7, 2);
        let root_bomb = commit_tree(&repo, &bomb, None, "bomb as a root commit");
        // The bomb under a directory of an ordinary tree, added on top of `fine`.
        let base_tree = repo.git(&["rev-parse", &format!("{}^{{tree}}", fine.to_hex())]);
        let listing = format!(
            "{}040000 tree {}\tz\n",
            repo.git(&["ls-tree", base_tree.trim()]),
            bomb.to_hex()
        );
        let nested = repo.git_stdin(&["mktree"], listing.as_bytes());
        let nested_bomb = commit_tree(
            &repo,
            &Oid::from_hex(nested.trim()).unwrap(),
            Some(&fine),
            "bomb in a directory",
        );
        // Long names: few entries (a little over a million), but too many bytes of paths.
        let long = crate::git::write_git_bomb(&repo, 10, 6, 200);
        let long_names = commit_tree(&repo, &long, Some(&fine), "long names");

        // Every commit stays reachable, so the clone has it.
        repo.git(&["update-ref", "refs/heads/root-bomb", &root_bomb.to_hex()]);
        repo.git(&[
            "update-ref",
            "refs/heads/nested-bomb",
            &nested_bomb.to_hex(),
        ]);
        let blob_y = repo.git_stdin(&["hash-object", "-w", "--stdin"], b"y\n");
        let x_tree = repo.git(&["ls-tree", &bomb.to_hex()]);
        let listing: String = (0..10)
            .map(|i| format!("100644 blob {}\tf{i}\n", blob_y.trim()))
            .collect();
        let mut other =
            Oid::from_hex(repo.git_stdin(&["mktree"], listing.as_bytes()).trim()).unwrap();
        for _ in 1..7 {
            let listing: String = (0..10)
                .map(|i| format!("040000 tree {}\td{i}\n", other.to_hex()))
                .collect();
            other = Oid::from_hex(repo.git_stdin(&["mktree"], listing.as_bytes()).trim()).unwrap();
        }
        assert!(x_tree.contains("\td0\n"));
        let other_bomb = commit_tree(&repo, &other, Some(&long_names), "the same shape");
        let (mirror, _) = Mirror::ensure(&tmp.path().join("m.git"), &repo.url()).unwrap();
        let listed = mirror.tree(&fine).unwrap();
        assert_eq!(listed.entries.len(), 1000);
        assert_eq!(listed.entries[0].path, "d0/d0/f0");
        assert_eq!(
            mirror.changes(&fine).unwrap().len(),
            1001,
            "1000 added, a.txt deleted"
        );

        let started = std::time::Instant::now();
        for commit in [&root_bomb, &nested_bomb, &long_names] {
            let err = mirror.tree(commit).unwrap_err();
            assert_eq!(err.code(), "not_indexed", "{err}");
            assert!(err.to_string().contains("expands to more than"), "{err}");
            let err = mirror.changes(commit).unwrap_err();
            assert_eq!(err.code(), "not_indexed", "{err}");
        }
        let err = mirror
            .diff_commits(Some(&root_bomb), &long_names)
            .unwrap_err();
        assert_eq!(err.code(), "not_indexed", "{err}");
        // Two bombs of the same shape that differ in every file: both sides are walked
        // together, and the walk stops at its budget.
        let err = mirror
            .diff_commits(Some(&root_bomb), &other_bomb)
            .unwrap_err();
        assert_eq!(err.code(), "not_indexed", "{err}");
        // Each refusal above is the walk's budget at work ("expands to more than"); the
        // time is only a backstop against a walk that expands everything first, which
        // takes minutes. Generous, so that a loaded machine cannot fail it (audit P1,
        // T-2).
        assert!(
            started.elapsed() < std::time::Duration::from_secs(60),
            "refused in {:?}",
            started.elapsed()
        );
    }

    fn sub_blob(mirror: &Mirror, commit: &Oid) -> Oid {
        mirror.entry_at(commit, "a/b").unwrap().unwrap().oid
    }

    #[test]
    fn non_utf8_content_is_read_byte_for_byte() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("work"));
        let latin1 = b"caf\xe9 au lait\nsecond line\n";
        repo.write("menu.txt", latin1);
        repo.write("image.bin", b"\x89PNG\r\n\x00\x00binary");
        let c1 = repo.commit("one");
        let changed = b"caf\xe9 au lait\nthird line\n";
        repo.write("menu.txt", changed);
        let c2 = repo.commit("two");
        let (mirror, _) = Mirror::ensure(&tmp.path().join("m.git"), &repo.url()).unwrap();

        let old = mirror.entry_at(&c1, "menu.txt").unwrap().unwrap();
        let new = mirror.entry_at(&c2, "menu.txt").unwrap().unwrap();
        let old_bytes = mirror.blob(&old.oid).unwrap();
        let new_bytes = mirror.blob(&new.oid).unwrap();
        assert_eq!(old_bytes, latin1);
        assert_eq!(new_bytes, changed);
        assert!(std::str::from_utf8(&old_bytes).is_err());
        assert!(
            !is_binary(&old_bytes),
            "not UTF-8 is not the same as binary"
        );
        assert_eq!(
            crate::text::classify(&old_bytes, 1 << 20),
            Some(crate::text::TextSkip::NotUtf8)
        );
        let image = mirror.entry_at(&c2, "image.bin").unwrap().unwrap();
        assert!(is_binary(&mirror.blob(&image.oid).unwrap()));

        // The line diff works on bytes, so it does not need the text to be UTF-8.
        assert_eq!(
            diff_lines(&old_bytes, &new_bytes),
            [LineHunk {
                old_start: 2,
                old_lines: 1,
                new_start: 2,
                new_lines: 1
            }]
        );
        assert_eq!(
            brief(&mirror.changes(&c2).unwrap()),
            [("menu.txt".to_string(), "M")]
        );
    }

    #[test]
    fn nested_directories_list_and_diff_by_full_path() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("work"));
        repo.write("a/b/c/d/e/deep.txt", "deep\n");
        repo.write("a/b/c/sibling.txt", "sibling\n");
        repo.write("a/b.txt", "file beside the directory a/b\n");
        repo.write("a-b/x.txt", "sorts before a/ bytewise\n");
        repo.write("top.txt", "top\n");
        let c1 = repo.commit("one");
        repo.write("a/b/c/d/e/deep.txt", "deeper\n");
        repo.remove("a/b/c/sibling.txt");
        repo.write("a/b/c/d/new.txt", "new\n");
        let c2 = repo.commit("two");
        repo.remove("a");
        let c3 = repo.commit("three");
        let (mirror, _) = Mirror::ensure(&tmp.path().join("m.git"), &repo.url()).unwrap();

        let paths = |commit: &Oid| -> Vec<String> {
            mirror
                .tree(commit)
                .unwrap()
                .entries
                .into_iter()
                .map(|e| e.path)
                .collect()
        };
        let first = paths(&c1);
        assert_eq!(
            first,
            [
                "a-b/x.txt",
                "a/b.txt",
                "a/b/c/d/e/deep.txt",
                "a/b/c/sibling.txt",
                "top.txt"
            ]
        );
        let mut sorted = first.clone();
        sorted.sort();
        assert_eq!(first, sorted, "bytewise order of the whole path");

        let deep = mirror.entry_at(&c2, "a/b/c/d/e/deep.txt").unwrap().unwrap();
        assert_eq!(mirror.blob(&deep.oid).unwrap(), b"deeper\n");
        assert!(mirror.entry_at(&c2, "a/b/c/d/e").unwrap().is_none());
        assert!(
            mirror
                .entry_at(&c2, "a/b/c/d/e/deep.txt/x")
                .unwrap()
                .is_none()
        );
        assert_eq!(
            mirror
                .entry_at(&c2, "/a//b.txt/")
                .unwrap()
                .map(|e| e.path)
                .as_deref(),
            Some("a/b.txt"),
            "empty segments are ignored"
        );

        assert_eq!(
            brief(&mirror.changes(&c2).unwrap()),
            [
                ("a/b/c/d/e/deep.txt".to_string(), "M"),
                ("a/b/c/d/new.txt".to_string(), "A"),
                ("a/b/c/sibling.txt".to_string(), "D"),
            ]
        );
        assert_eq!(
            brief(&mirror.changes(&c3).unwrap()),
            [
                ("a/b.txt".to_string(), "D"),
                ("a/b/c/d/e/deep.txt".to_string(), "D"),
                ("a/b/c/d/new.txt".to_string(), "D"),
            ],
            "removing a directory is one row per file"
        );
        assert_eq!(paths(&c3), ["a-b/x.txt", "top.txt"]);
    }

    /// Each side of a merge changed its own file, and the merge commit also edited a
    /// third. Against the first parent the merge shows the side's file and its own edit,
    /// and not what main had already changed.
    #[test]
    fn a_merge_is_diffed_against_its_first_parent_only() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("work"));
        repo.write("main.txt", "1\n");
        repo.write("side.txt", "1\n");
        repo.write("both.txt", "1\n");
        repo.commit("base");
        repo.branch("side");
        repo.write("main.txt", "2\n");
        let on_main = repo.commit("main work");
        repo.checkout("side");
        repo.write("side.txt", "2\n");
        let on_side = repo.commit("side work");
        repo.checkout("main");
        repo.git(&["merge", "--quiet", "--no-ff", "--no-commit", "side"]);
        repo.write("both.txt", "merged by hand\n");
        let merge = repo.commit("Merge side, with an edit of its own");
        let (mirror, _) = Mirror::ensure(&tmp.path().join("m.git"), &repo.url()).unwrap();

        assert_eq!(mirror.commit(&merge).unwrap().parents, [on_main, on_side]);
        let changes = mirror.changes(&merge).unwrap();
        assert_eq!(
            brief(&changes),
            [("both.txt".to_string(), "M"), ("side.txt".to_string(), "M")]
        );
        assert_eq!(
            changes,
            mirror.diff_commits(Some(&on_main), &merge).unwrap()
        );
        assert_eq!(
            brief(&mirror.diff_commits(Some(&on_side), &merge).unwrap()),
            [("both.txt".to_string(), "M"), ("main.txt".to_string(), "M")],
            "the other parent gives another answer, which is not the one stored"
        );
    }

    #[test]
    fn head_is_the_default_branch_whatever_its_name() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("work"));
        repo.git(&["symbolic-ref", "HEAD", "refs/heads/trunk"]);
        repo.write("a.txt", "a\n");
        let c1 = repo.commit("one");
        repo.branch("main");
        repo.write("a.txt", "b\n");
        let c2 = repo.commit("two");
        let (mirror, _) = Mirror::ensure(&tmp.path().join("m.git"), &repo.url()).unwrap();

        let head = mirror.resolve_ref("HEAD").unwrap();
        assert_eq!(head.name, "refs/heads/trunk");
        assert_eq!(head.commit, c2);
        assert_eq!(mirror.resolve_ref("main").unwrap().commit, c1);
        assert_eq!(mirror.resolve_rev("HEAD").unwrap(), c2);

        let remote = ls_remote(&repo.url(), &["HEAD"]).unwrap();
        assert_eq!(
            remote,
            [RefTarget {
                name: "HEAD".into(),
                commit: c2
            }]
        );
    }

    #[test]
    fn lightweight_and_annotated_tags_peel_to_commits() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("work"));
        repo.write("a.txt", "a\n");
        let c1 = repo.commit("one");
        repo.tag("light", None);
        repo.tag("heavy", Some("an annotated tag"));
        // A tag of a tag still ends at the commit.
        repo.git(&["tag", "-a", "-m", "nested", "nested", "heavy"]);
        repo.write("a.txt", "b\n");
        let c2 = repo.commit("two");
        let tag_object = repo
            .git(&["rev-parse", "refs/tags/heavy"])
            .trim()
            .to_string();
        assert_ne!(tag_object, c1.to_hex(), "the tag is an object of its own");
        let (mirror, _) = Mirror::ensure(&tmp.path().join("m.git"), &repo.url()).unwrap();

        for name in ["light", "heavy", "nested", "refs/tags/heavy", "tags/light"] {
            let target = mirror.resolve_ref(name).unwrap();
            assert_eq!(target.commit, c1, "{name}");
            assert!(target.name.starts_with("refs/tags/"), "{name}");
            assert_eq!(mirror.resolve_rev(name).unwrap(), c1, "{name}");
        }
        assert_eq!(mirror.resolve_ref("HEAD").unwrap().commit, c2);
        assert_eq!(
            mirror.resolve_rev(&tag_object).unwrap(),
            c1,
            "the id of a tag object names the commit it tags"
        );
        assert_eq!(mirror.resolve_rev(&tag_object[..10]).unwrap(), c1);
        assert!(!mirror.has_commit(&Oid::from_hex(&tag_object).unwrap()));

        let remote = ls_remote(
            &repo.url(),
            &["refs/tags/light", "refs/tags/heavy", "refs/tags/nested"],
        )
        .unwrap();
        let mut seen: Vec<(&str, Oid)> =
            remote.iter().map(|r| (r.name.as_str(), r.commit)).collect();
        seen.sort();
        assert_eq!(
            seen,
            [
                ("refs/tags/heavy", c1),
                ("refs/tags/light", c1),
                ("refs/tags/nested", c1)
            ]
        );
    }

    #[test]
    fn abbreviated_commit_ids() {
        let f = fixture();
        let hex = f.c[3].to_hex();
        for len in [7, 8, 20, 39] {
            assert_eq!(f.mirror.resolve_rev(&hex[..len]).unwrap(), f.c[3], "{len}");
        }
        assert_eq!(
            f.mirror.resolve_rev(&format!("  {}\n", &hex[..9])).unwrap(),
            f.c[3],
            "surrounding whitespace is ignored"
        );
        for len in [1, 4, 6] {
            assert!(
                matches!(f.mirror.resolve_rev(&hex[..len]), Err(Error::NotFound(_))),
                "{len} digits are too few"
            );
        }
        // Seven digits that name nothing, and a tree id, which is not a commit.
        assert!(matches!(
            f.mirror.resolve_rev("abcdef0"),
            Err(Error::NotFound(_))
        ));
        let tree = f.mirror.commit(&f.c[3]).unwrap().tree.to_hex();
        assert!(matches!(
            f.mirror.resolve_rev(&tree[..12]),
            Err(Error::NotFound(_))
        ));
        assert!(matches!(
            f.mirror.resolve_rev(&tree),
            Err(Error::NotFound(_))
        ));
    }

    #[test]
    fn an_unborn_head_becomes_readable_after_the_first_push() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("work"));
        assert!(ls_remote(&repo.url(), &["HEAD"]).unwrap().is_empty());
        let (mut mirror, cloned) = Mirror::ensure(&tmp.path().join("m.git"), &repo.url()).unwrap();
        assert!(cloned);
        assert!(matches!(
            mirror.resolve_ref("HEAD"),
            Err(Error::NotFound(_))
        ));
        assert!(matches!(
            mirror.resolve_rev("HEAD"),
            Err(Error::NotFound(_))
        ));
        assert!(matches!(
            mirror.resolve_ref("main"),
            Err(Error::NotFound(_))
        ));
        assert!(mirror.reachable(&[], &[]).unwrap().is_empty());

        repo.write("a.txt", "a\n");
        let c1 = repo.commit("one");
        mirror.fetch(&repo.url()).unwrap();
        let head = mirror.resolve_ref("HEAD").unwrap();
        assert_eq!(head.name, "refs/heads/main");
        assert_eq!(head.commit, c1);
        let chain = mirror.first_parent_chain(&c1, None).unwrap();
        assert_eq!(chain.commits, [c1]);
        assert_eq!(
            brief(&mirror.changes(&c1).unwrap()),
            [("a.txt".to_string(), "A")]
        );
    }

    #[test]
    fn fetch_follows_new_commits_rewritten_history_and_moved_tags() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("work"));
        repo.write("a.txt", "1\n");
        let c1 = repo.commit("one");
        repo.write("a.txt", "2\n");
        let c2 = repo.commit("two");
        repo.tag("stable", None);
        let (mut mirror, _) = Mirror::ensure(&tmp.path().join("m.git"), &repo.url()).unwrap();
        assert_eq!(mirror.resolve_ref("refs/heads/main").unwrap().commit, c2);

        // New commits: the ref moves forward, and the old head is on the new chain.
        repo.write("a.txt", "3\n");
        let c3 = repo.commit("three");
        assert_eq!(
            mirror.resolve_ref("refs/heads/main").unwrap().commit,
            c2,
            "nothing moves before the fetch"
        );
        assert!(!mirror.has_commit(&c3));
        mirror.fetch(&repo.url()).unwrap();
        assert_eq!(mirror.resolve_ref("refs/heads/main").unwrap().commit, c3);
        assert_eq!(mirror.resolve_ref("HEAD").unwrap().commit, c3);
        let forward = mirror.first_parent_chain(&c3, Some(&c2)).unwrap();
        assert_eq!(forward.commits, [c3]);
        assert!(forward.reached_stop);

        // Rewritten history: the last two commits are replaced by one, and a tag moves.
        repo.git(&["reset", "--quiet", "--hard", &c1.to_hex()]);
        repo.write("a.txt", "rewritten\n");
        let c2b = repo.commit("two, rewritten");
        repo.git(&["tag", "--force", "stable"]);
        repo.branch("extra");
        mirror.fetch(&repo.url()).unwrap();
        assert_eq!(mirror.resolve_ref("refs/heads/main").unwrap().commit, c2b);
        assert_eq!(mirror.resolve_ref("stable").unwrap().commit, c2b);
        assert_eq!(mirror.resolve_ref("extra").unwrap().commit, c2b);
        let rewritten = mirror.first_parent_chain(&c2b, Some(&c3)).unwrap();
        assert_eq!(rewritten.commits, [c2b, c1]);
        assert!(
            !rewritten.reached_stop,
            "the old head is not on the new chain"
        );
        assert_eq!(
            mirror.reachable(&[c2b], &[c3]).unwrap(),
            [c2b],
            "c1 is shared with the old history"
        );
        // A fetch with nothing new changes nothing.
        mirror.fetch(&repo.url()).unwrap();
        assert_eq!(mirror.resolve_ref("HEAD").unwrap().commit, c2b);
    }

    #[test]
    fn blame_of_a_span_outside_the_file_is_an_argument_error() {
        let f = fixture();
        // src/price.rs has three lines.
        let clamped = f
            .mirror
            .blame(&f.c[4], "src/price.rs", Some([2, 9]))
            .unwrap();
        let spans: Vec<[u32; 2]> = clamped.iter().map(|h| h.lines).collect();
        assert_eq!(spans, [[2, 2], [3, 3]], "the span is cut at the last line");
        for bad in [[3, 2], [7, 9], [0, 2], [4, 4]] {
            let err = f
                .mirror
                .blame(&f.c[4], "src/price.rs", Some(bad))
                .unwrap_err();
            assert_eq!(err.code(), "invalid_argument", "{bad:?}: {err}");
            assert_eq!(err.to_json()["error"]["field"], "lines");
        }
        let whole = f
            .mirror
            .blame(&f.c[4], "src/price.rs", Some([1, 3]))
            .unwrap();
        assert_eq!(whole.len(), 3);
    }

    #[test]
    fn blame_of_empty_and_unterminated_files() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("work"));
        repo.write("empty.txt", "");
        repo.write("open.txt", "one\ntwo");
        let c1 = repo.commit("one");
        repo.write("open.txt", "one\ntwo\nthree");
        let c2 = repo.commit("two");
        let (mirror, _) = Mirror::ensure(&tmp.path().join("m.git"), &repo.url()).unwrap();
        assert_eq!(mirror.blame(&c2, "empty.txt", None).unwrap(), []);
        assert_eq!(
            mirror
                .blame(&c2, "empty.txt", Some([1, 1]))
                .unwrap_err()
                .code(),
            "invalid_argument"
        );
        let hunks = mirror.blame(&c2, "open.txt", None).unwrap();
        let spans: Vec<([u32; 2], Oid)> = hunks.iter().map(|h| (h.lines, h.commit)).collect();
        assert_eq!(
            spans,
            [([1, 1], c1), ([2, 3], c2)],
            "a last line with no line feed counts, and gaining one after it changes it"
        );
        assert_eq!(
            mirror.blame(&c2, "open.txt", Some([3, 3])).unwrap().len(),
            1
        );
    }

    #[test]
    fn line_diffs() {
        let old = b"a\nb\nc\nd\n";
        let new = b"a\nB\nc\nd\ne\n";
        let hunks = diff_lines(old, new);
        assert_eq!(
            hunks,
            [
                LineHunk {
                    old_start: 2,
                    old_lines: 1,
                    new_start: 2,
                    new_lines: 1
                },
                LineHunk {
                    old_start: 5,
                    old_lines: 0,
                    new_start: 5,
                    new_lines: 1
                },
            ]
        );
        let added: u32 = hunks.iter().map(|h| h.new_lines).sum();
        let deleted: u32 = hunks.iter().map(|h| h.old_lines).sum();
        assert_eq!((added, deleted), (2, 1));
        assert!(diff_lines(old, old).is_empty());
        assert_eq!(
            diff_lines(b"", b"x\ny\n"),
            [LineHunk {
                old_start: 1,
                old_lines: 0,
                new_start: 1,
                new_lines: 2
            }]
        );
        assert_eq!(
            diff_lines(b"x\ny\n", b""),
            [LineHunk {
                old_start: 1,
                old_lines: 2,
                new_start: 1,
                new_lines: 0
            }]
        );
        assert!(is_binary(b"\x89PNG\x00\x01"));
        assert!(!is_binary(b"plain text\n"));
        assert!(!is_binary(b""));
    }
}
