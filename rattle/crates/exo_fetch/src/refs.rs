//! Writing refs: the whole set in one new `packed-refs`, then the loose ref files
//! removed (they would hide it), and HEAD.

use crate::layout::{MAX_REF_DEPTH, write_new};
use crate::{Error, Result, io};
use exo_git::Oid;
use std::path::{Path, PathBuf};

/// `packed-refs` for `refs` (sorted by name, each with its object and, for an annotated
/// tag, the object it peels to), in the form git writes: the traits line, then
/// `<id> <name>` lines, each annotated tag followed by `^<peeled id>`.
pub fn packed_refs_text(refs: &[(String, Oid, Option<Oid>)]) -> String {
    let mut out = String::from("# pack-refs with: peeled fully-peeled sorted \n");
    for (name, oid, peeled) in refs {
        out.push_str(&oid.to_hex());
        out.push(' ');
        out.push_str(name);
        out.push('\n');
        if let Some(p) = peeled {
            out.push('^');
            out.push_str(&p.to_hex());
            out.push('\n');
        }
    }
    out
}

/// Makes `refs` the mirror's refs: a new `packed-refs` holding exactly them (through
/// `packed-refs.lock`, which, as for git, must not exist already), then HEAD pointed at
/// `head` if given, then every loose ref file under `refs/` removed. A reader in
/// between sees an old loose value for a few refs, never a ref without its objects; and
/// HEAD moves while the loose file of the branch it named is still there, so it names
/// a branch that exists before and after (but for the instant between the new
/// `packed-refs` and HEAD, when HEAD's old branch was only packed and is gone).
pub fn write_refs(
    git_dir: &Path,
    refs: &[(String, Oid, Option<Oid>)],
    head: Option<&str>,
) -> Result<()> {
    let lock = git_dir.join("packed-refs.lock");
    let text = packed_refs_text(refs);
    match std::fs::File::create_new(&lock) {
        Ok(mut f) => {
            use std::io::Write;
            let written = f.write_all(text.as_bytes()).and_then(|_| f.flush());
            drop(f);
            if let Err(e) = written {
                let _ = std::fs::remove_file(&lock);
                return Err(io("write", &lock, &e));
            }
        }
        Err(e) => {
            return Err(Error::Io(format!(
                "create {}: {e} (another git may be writing the mirror's refs)",
                lock.display()
            )));
        }
    }
    let packed = git_dir.join("packed-refs");
    if let Err(e) = std::fs::rename(&lock, &packed) {
        let _ = std::fs::remove_file(&lock);
        return Err(io("rename to", &packed, &e));
    }
    let headed = match head {
        Some(branch) => write_head(git_dir, branch),
        None => Ok(()),
    };
    // The loose refs go even when HEAD could not be written: they would hide the new
    // values.
    let removed = remove_loose_refs(git_dir);
    headed.and(removed)
}

/// Removes every regular file under `refs/` but lock files, walking with an explicit
/// stack. Directories stay, as git leaves them.
fn remove_loose_refs(git_dir: &Path) -> Result<()> {
    let mut stack: Vec<(PathBuf, usize)> = vec![(git_dir.join("refs"), 0)];
    while let Some((dir, depth)) = stack.pop() {
        let listing = match std::fs::read_dir(&dir) {
            Ok(l) => l,
            Err(e) => return Err(io("list", &dir, &e)),
        };
        for entry in listing {
            let entry = match entry {
                Ok(e) => e,
                Err(e) => return Err(io("list", &dir, &e)),
            };
            let path = entry.path();
            let meta = match std::fs::symlink_metadata(&path) {
                Ok(m) => m,
                Err(e) => return Err(io("read", &path, &e)),
            };
            if meta.is_dir() {
                if depth < MAX_REF_DEPTH {
                    stack.push((path, depth + 1));
                }
                continue;
            }
            let is_lock = entry
                .file_name()
                .to_str()
                .is_some_and(|n| n.ends_with(".lock"));
            if is_lock {
                continue;
            }
            if let Err(e) = std::fs::remove_file(&path) {
                return Err(io("remove", &path, &e));
            }
        }
    }
    Ok(())
}

/// Points HEAD at `branch` (a full name), or detaches it at an object when `branch` is
/// an object id, unless it already says so.
pub fn write_head(git_dir: &Path, branch: &str) -> Result<()> {
    let path = git_dir.join("HEAD");
    let text = if exo_smart::is_oid(branch) {
        format!("{branch}\n")
    } else {
        format!("ref: {branch}\n")
    };
    if std::fs::read(&path).is_ok_and(|now| now == text.as_bytes()) {
        return Ok(());
    }
    write_new(git_dir, &path, text.as_bytes())
}
