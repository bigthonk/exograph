//! What a process that is killed in the middle of a sync leaves in a mirror, and nothing
//! else would remove: `packed-refs.lock`, on which every later sync would fail, and the
//! temporary files of `layout::write_new`. The caller holds the root's sync lease, so no
//! other exograph writes this mirror. A git may: 0.1.0 runs `git fetch --prune` in the
//! same mirrors, under a lease of its own.

use crate::{Error, Result, io};
use std::path::Path;
use std::time::{Duration, Instant, SystemTime};

/// How long a sync waits for a `packed-refs.lock` it finds in a mirror.
#[derive(Clone, Copy, Debug)]
pub struct LockWait {
    /// The lock was left by a process that is gone when it, and the `packed-refs.new`
    /// that git writes under it, stay as they are for this long.
    pub quiet: Duration,
    /// The longest wait while they keep changing. Then the sync fails, and leaves them.
    pub most: Duration,
}

impl LockWait {
    /// git itself waits one second for this lock (`core.packedRefsTimeout`), and holds it
    /// for as long as it writes one file.
    pub const DEFAULT: LockWait = LockWait {
        quiet: Duration::from_secs(10),
        most: Duration::from_secs(60),
    };
}

/// How often the lock is looked at.
const LOOK_EVERY: Duration = Duration::from_millis(20);

/// What tells that a file is being written: its length and when it last changed.
type Stamp = Option<(u64, Option<SystemTime>)>;

/// The stamp of `path`, a link not followed, or `None` when nothing is there.
fn stamp(path: &Path) -> Result<Stamp> {
    match std::fs::symlink_metadata(path) {
        Ok(m) => Ok(Some((m.len(), m.modified().ok()))),
        Err(e) => {
            if e.kind() == std::io::ErrorKind::NotFound {
                return Ok(None);
            }
            Err(io("read", path, &e))
        }
    }
}

/// Returns once the mirror at `git_dir` has no `packed-refs.lock`. One that a git holds
/// is waited for. One that nothing writes under for `wait.quiet` is removed, with the
/// `packed-refs.new` of a git that was killed. The wait is timed by watching and not by
/// the file's date, which says nothing after the computer slept or its clock was set.
/// `stopped` ends it early, with an error.
pub fn clear_refs_lock(
    git_dir: &Path,
    wait: &LockWait,
    stopped: Option<&dyn Fn() -> bool>,
) -> Result<()> {
    let lock = git_dir.join("packed-refs.lock");
    let new = git_dir.join("packed-refs.new");
    let began = Instant::now();
    let mut since = began;
    let mut seen: (Stamp, Stamp) = (None, None);
    loop {
        let now = (stamp(&lock)?, stamp(&new)?);
        if now.0.is_none() {
            return Ok(());
        }
        if stopped.is_some_and(|check| check()) {
            return Err(Error::Refused("server is stopping".to_string()));
        }
        if now != seen {
            seen = now;
            since = Instant::now();
        } else if since.elapsed() >= wait.quiet {
            break;
        }
        if began.elapsed() >= wait.most {
            return Err(Error::Io(format!(
                "another git has been writing the mirror's refs for {} seconds (it holds {})",
                wait.most.as_secs(),
                lock.display()
            )));
        }
        std::thread::sleep(LOOK_EVERY);
    }
    // The lock goes last: until then it keeps every git from starting a new file there.
    let _ = std::fs::remove_file(&new);
    match std::fs::remove_file(&lock) {
        Ok(()) => Ok(()),
        Err(e) => {
            if e.kind() == std::io::ErrorKind::NotFound {
                return Ok(());
            }
            Err(io("remove", &lock, &e))
        }
    }
}

/// Whether `name` is a temporary file of `layout::write_new` for one of the files a sync
/// writes that way: `tmp_<file>_<process id>_<try>`, where the file is `HEAD`, `config`, or a
/// pack or its index. Those of git (`tmp_pack_<random>`, `tmp_idx_<random>`) are not.
pub fn is_write_leftover(name: &str) -> bool {
    let digits = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
    let rest = match name.strip_prefix("tmp_") {
        Some(rest) => rest,
        None => return false,
    };
    let (rest, attempt) = match rest.rsplit_once('_') {
        Some(parts) => parts,
        None => return false,
    };
    let (file, pid) = match rest.rsplit_once('_') {
        Some(parts) => parts,
        None => return false,
    };
    let pack = file.starts_with("pack-") && (file.ends_with(".pack") || file.ends_with(".idx"));
    digits(attempt) && digits(pid) && (file == "HEAD" || file == "config" || pack)
}

/// Removes the temporary files that killed syncs left in the mirror at `git_dir`. A pack
/// can be 2 GiB, and `write_new` gives up once a process id has a hundred of them. Best
/// effort: a sync does not need them gone.
pub fn remove_write_leftovers(git_dir: &Path) {
    for dir in [git_dir.to_path_buf(), git_dir.join("objects").join("pack")] {
        let listing = match std::fs::read_dir(&dir) {
            Ok(listing) => listing,
            Err(_) => continue,
        };
        for entry in listing {
            let entry = match entry {
                Ok(entry) => entry,
                Err(_) => continue,
            };
            let name = entry.file_name();
            if name.to_str().is_some_and(is_write_leftover) {
                let _ = std::fs::remove_file(entry.path());
            }
        }
    }
}
