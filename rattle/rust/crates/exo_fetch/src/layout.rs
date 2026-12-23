//! The mirror's directory: a new bare repository, the checks made before anything is
//! written into one, files written through new temporary files, and leftovers of
//! interrupted clones.

use crate::{Error, Result, io};
use std::io::Write;
use std::path::{Path, PathBuf};

/// Entries a mirror exograph made never holds, through which git would take the
/// repository from somewhere else (the reference's list): `commondir` names another
/// repository's directory, a `.git` inside is a repository git finds first, and
/// `gitdir` belongs to a linked worktree.
pub const FOREIGN_ENTRIES: [&str; 3] = ["commondir", ".git", "gitdir"];

/// Files git reads, or writes in place, that must not be links (the reference's
/// `UNLINKED_FILES`).
const UNLINKED_FILES: [&str; 5] = [
    "config",
    "HEAD",
    "packed-refs",
    "FETCH_HEAD",
    "objects/info/alternates",
];

/// How deep `refs/` may nest: `exo_git` reads refs no deeper, so a loose ref below
/// would hide a packed value from git but not from this crate.
pub const MAX_REF_DEPTH: usize = 64;

/// Directories a fetch writes into, which must be directories and not links, so that
/// nothing is written outside the mirror.
const WRITTEN_DIRS: [&str; 4] = ["objects", "objects/pack", "refs", "refs/heads"];

/// Makes a new bare repository at `path`, which must not exist: the files and
/// directories `git init --bare` makes that git needs to take it for a repository.
pub fn init_bare(path: &Path) -> Result<()> {
    if let Err(e) = std::fs::create_dir(path) {
        return Err(io("create", path, &e));
    }
    // Once the directory is made, a failure removes it again.
    let filled = fill_bare(path);
    if filled.is_err() {
        let _ = std::fs::remove_dir_all(path);
    }
    filled
}

pub const BARE_CONFIG: &[u8] =
    b"[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = true\n";

fn fill_bare(path: &Path) -> Result<()> {
    for dir in [
        "objects",
        "objects/pack",
        "objects/info",
        "refs",
        "refs/heads",
        "refs/tags",
    ] {
        let p = path.join(dir);
        if let Err(e) = std::fs::create_dir(&p) {
            return Err(io("create", &p, &e));
        }
    }
    let files: [(&str, &[u8]); 2] = [
        ("HEAD", b"ref: refs/heads/master\n"),
        ("config", BARE_CONFIG),
    ];
    for (name, bytes) in files {
        write_new(path, &path.join(name), bytes)?;
    }
    Ok(())
}

fn is_link(path: &Path) -> Result<bool> {
    match std::fs::symlink_metadata(path) {
        Ok(m) => Ok(m.file_type().is_symlink()),
        Err(e) => {
            if e.kind() == std::io::ErrorKind::NotFound {
                return Ok(false);
            }
            Err(io("read", path, &e))
        }
    }
}

fn link_refused(git_dir: &Path, inside: &Path) -> Error {
    Error::Refused(format!(
        "{}: `{}` in the mirror is a link, which a mirror exograph made never holds and through which git would read or write another directory or file; remove the mirror to have it cloned again",
        git_dir.display(),
        inside.display()
    ))
}

/// The first link among [`UNLINKED_FILES`], the entries of `objects` and of
/// `objects/pack`, and every entry under `refs` at any depth (a ref nested deeper than
/// [`MAX_REF_DEPTH`] is refused too). Directories are walked with an explicit stack and
/// no link is followed.
fn check_links(git_dir: &Path) -> Result<()> {
    for name in UNLINKED_FILES {
        if is_link(&git_dir.join(name))? {
            return Err(link_refused(git_dir, Path::new(name)));
        }
    }
    for dir in ["objects", "objects/pack"] {
        let listing = match std::fs::read_dir(git_dir.join(dir)) {
            Ok(l) => l,
            Err(e) => return Err(io("list", &git_dir.join(dir), &e)),
        };
        for entry in listing {
            let entry = match entry {
                Ok(e) => e,
                Err(e) => return Err(io("list", &git_dir.join(dir), &e)),
            };
            if is_link(&entry.path())? {
                return Err(link_refused(
                    git_dir,
                    &Path::new(dir).join(entry.file_name()),
                ));
            }
        }
    }
    let mut stack: Vec<(PathBuf, usize)> = vec![(PathBuf::from("refs"), 0)];
    while let Some((dir, depth)) = stack.pop() {
        let listing = match std::fs::read_dir(git_dir.join(&dir)) {
            Ok(l) => l,
            Err(e) => return Err(io("list", &git_dir.join(&dir), &e)),
        };
        for entry in listing {
            let entry = match entry {
                Ok(e) => e,
                Err(e) => return Err(io("list", &git_dir.join(&dir), &e)),
            };
            let inside = dir.join(entry.file_name());
            let meta = match std::fs::symlink_metadata(entry.path()) {
                Ok(m) => m,
                Err(e) => return Err(io("read", &entry.path(), &e)),
            };
            if meta.file_type().is_symlink() {
                return Err(link_refused(git_dir, &inside));
            }
            if meta.is_dir() {
                if depth >= MAX_REF_DEPTH {
                    return Err(Error::Refused(format!(
                        "{}: `{}` nests refs deeper than {MAX_REF_DEPTH} directories",
                        git_dir.display(),
                        inside.display()
                    )));
                }
                stack.push((inside, depth + 1));
            }
        }
    }
    Ok(())
}

/// git's own test for a repository directory, as the reference makes it
/// (`is_git_directory`): `objects` and `refs` are directories, not links, and `HEAD` is
/// a regular file that holds `ref: refs/...` or a whole object id. git looks past a
/// directory it does not accept, for a repository further up; and a fetch would move
/// the refs and then fail to write HEAD.
fn check_repository(git_dir: &Path) -> Result<()> {
    let refused = |why: &str| {
        Err(Error::Refused(format!(
            "{} is not a repository git would take: {why}",
            git_dir.display()
        )))
    };
    for dir in ["objects", "refs"] {
        if !std::fs::symlink_metadata(git_dir.join(dir)).is_ok_and(|m| m.is_dir()) {
            return refused(&format!("`{dir}` is not a directory"));
        }
    }
    let head = git_dir.join("HEAD");
    if !std::fs::symlink_metadata(&head).is_ok_and(|m| m.is_file()) {
        return refused("`HEAD` is not a regular file");
    }
    // git reads no more than this of HEAD when it decides.
    let mut buf = [0u8; 256];
    let mut len = 0usize;
    match std::fs::File::open(&head) {
        Ok(mut f) => {
            use std::io::Read;
            while len < buf.len() {
                match f.read(&mut buf[len..]) {
                    Ok(0) => break,
                    Ok(n) => len += n,
                    Err(e) => return Err(io("read", &head, &e)),
                }
            }
        }
        Err(e) => return Err(io("open", &head, &e)),
    }
    let text = String::from_utf8_lossy(&buf[..len]);
    let text = text.trim_end();
    let sound = match text.strip_prefix("ref:") {
        Some(name) => name.trim_start().starts_with("refs/"),
        None => text.len() == 40 && text.bytes().all(|b| b.is_ascii_hexdigit()),
    };
    if !sound {
        return refused("`HEAD` holds neither `ref: refs/...` nor an object id");
    }
    Ok(())
}

/// Refuses a mirror that is a link, that git would not take for a repository
/// ([`check_repository`]), that holds one of [`FOREIGN_ENTRIES`] or an alternates file,
/// or that has a link where git or a fetch reads or writes ([`check_links`]).
pub fn check(git_dir: &Path) -> Result<()> {
    match std::fs::symlink_metadata(git_dir) {
        Ok(m) => {
            if !m.is_dir() {
                return Err(Error::Refused(format!(
                    "{} is not a directory (a link is not followed)",
                    git_dir.display()
                )));
            }
        }
        Err(e) => return Err(io("read", git_dir, &e)),
    }
    check_repository(git_dir)?;
    for name in FOREIGN_ENTRIES {
        if std::fs::symlink_metadata(git_dir.join(name)).is_ok() {
            return Err(Error::Refused(format!(
                "{} holds `{name}`, which would make git read another repository; exograph never makes one",
                git_dir.display()
            )));
        }
    }
    // Objects found through alternates would pass the connectivity check without being
    // in the mirror; `git clone --bare` writes none.
    let alternates = git_dir.join("objects/info/alternates");
    if std::fs::symlink_metadata(&alternates).is_ok() {
        return Err(Error::Refused(format!(
            "{} has `objects/info/alternates`, which would make objects of another repository count as the mirror's; exograph never writes one",
            git_dir.display()
        )));
    }
    for dir in WRITTEN_DIRS {
        let p = git_dir.join(dir);
        match std::fs::symlink_metadata(&p) {
            Ok(m) => {
                if !m.is_dir() {
                    return Err(Error::Refused(format!(
                        "{} is not a directory (a link is not followed)",
                        p.display()
                    )));
                }
            }
            Err(_) => {
                if let Err(e) = std::fs::create_dir_all(&p) {
                    return Err(io("create", &p, &e));
                }
            }
        }
    }
    check_links(git_dir)
}

/// Writes `bytes` to `path` through a temporary file in `dir` that is new (so a link at
/// its name is not followed), then renamed over `path` (so a link at `path` is
/// replaced, not followed).
pub fn write_new(dir: &Path, path: &Path, bytes: &[u8]) -> Result<()> {
    let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("file");
    let mut n = 0u32;
    loop {
        let tmp = dir.join(format!("tmp_{name}_{}_{n}", std::process::id()));
        match std::fs::File::create_new(&tmp) {
            Ok(mut f) => {
                let written = f.write_all(bytes).and_then(|_| f.flush());
                drop(f);
                if let Err(e) = written {
                    let _ = std::fs::remove_file(&tmp);
                    return Err(io("write", &tmp, &e));
                }
                if let Err(e) = std::fs::rename(&tmp, path) {
                    let _ = std::fs::remove_file(&tmp);
                    return Err(io("rename to", path, &e));
                }
                return Ok(());
            }
            Err(e) => {
                if e.kind() != std::io::ErrorKind::AlreadyExists || n >= 100 {
                    return Err(io("create", &tmp, &e));
                }
                n += 1;
            }
        }
    }
}

/// Removes from `parent` every temporary clone directory of the mirror `name`:
/// `<name>.cloning-<digits>`, from any process (as the reference does). A link is
/// removed as a link. Another entry's name, whose part after `.cloning-` is not all
/// digits, stays.
pub fn remove_clone_leftovers(parent: &Path, name: &str) -> Result<()> {
    let prefix = format!("{name}.cloning-");
    let listing = match std::fs::read_dir(parent) {
        Ok(l) => l,
        Err(_) => return Ok(()),
    };
    for entry in listing {
        let entry = match entry {
            Ok(e) => e,
            Err(_) => continue,
        };
        let file_name = entry.file_name();
        let pid = match file_name.to_str().and_then(|n| n.strip_prefix(&prefix)) {
            Some(p) => p,
            None => continue,
        };
        if pid.is_empty() || !pid.bytes().all(|b| b.is_ascii_digit()) {
            continue;
        }
        let path = entry.path();
        let is_dir = match std::fs::symlink_metadata(&path) {
            Ok(m) => m.is_dir(),
            Err(_) => false,
        };
        let removed = if is_dir {
            std::fs::remove_dir_all(&path)
        } else {
            std::fs::remove_file(&path)
        };
        if let Err(e) = removed {
            return Err(io("remove", &path, &e));
        }
    }
    Ok(())
}
