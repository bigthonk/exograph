//! What tells a file that changed from one that did not, without reading it.
//!
//! Length and modification time are not enough: `cp -p`, `rsync -t` and `tar` put a
//! time back, and an edit can keep the length. No program can set the change time, and
//! a file renamed into place has another inode.
//!
//! What is left is a second write within one tick of the file system's clock: it gives
//! the file the times it had. So a stamp says that a file is as it was read only when
//! its times were already old when the reader looked ([`FileStamp::is_settled`], the
//! rule of git's index). Until then the file has to be read again.

use std::fs::Metadata;
use std::os::unix::fs::MetadataExt;
use std::time::Instant;

/// How many whole seconds a file's times must lie behind the clock, and then some. The
/// coarsest clock in use counts by two seconds (FAT). With it, a file system's clock may
/// still be two seconds behind this machine's.
pub const SETTLE_SECONDS: i64 = 3;

/// How many whole seconds a process waits by its own clock ([`has_waited`]).
pub const OWN_WAIT_SECONDS: u64 = 3;

/// The length, the times and the place of a file, as the system gives them.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct FileStamp {
    pub len: u64,
    /// The modification time: seconds since 1970, and nanoseconds.
    pub modified: (i64, i64),
    /// The change time, which follows every write, rename and change of mode.
    pub changed: (i64, i64),
    pub device: u64,
    pub inode: u64,
}

impl FileStamp {
    pub fn of(meta: &Metadata) -> FileStamp {
        FileStamp {
            len: meta.len(),
            modified: (meta.mtime(), meta.mtime_nsec()),
            changed: (meta.ctime(), meta.ctime_nsec()),
            device: meta.dev(),
            inode: meta.ino(),
        }
    }

    /// True when a write after `now` gives the file another stamp than this one. `now`
    /// is [`clock_seconds`] from before the stamp was taken. The later of the two times
    /// counts: a file system without a change time still moves the other one.
    pub fn is_settled(&self, now: i64) -> bool {
        self.modified
            .0
            .max(self.changed.0)
            .saturating_add(SETTLE_SECONDS)
            < now
    }
}

/// Whole seconds since 1970, or the earliest number when the clock is before that:
/// nothing is settled then.
pub fn clock_seconds() -> i64 {
    match std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH) {
        Ok(d) => i64::try_from(d.as_secs()).unwrap_or(i64::MIN),
        Err(_) => i64::MIN,
    }
}

/// True when a process that first met a stamp before `since` trusts it at a look that
/// began at `began`, whatever the times in the stamp say: by then the file system's clock
/// has moved on from them. They can lie ahead of this machine's clock, and then
/// [`FileStamp::is_settled`] would be false for as long.
pub fn has_waited(since: Instant, began: Instant) -> bool {
    began.saturating_duration_since(since).as_secs() >= OWN_WAIT_SECONDS
}
