//! The file IO of the facts cache, and nothing else: one file per content under a
//! directory, named by the content's id, holding the bytes of `codec.rs`.
//!
//! ```text
//! <root>/r<RULES_VERSION>/<first two hex digits>/<the other digits>
//! ```
//!
//! A record is written to `<name>.tmp` and renamed into place, so a reader sees a whole
//! record or none. The cache is part of a root's index, so the directories made here
//! are open to their owner only (0700) and the records too (0600), however open the umask
//! (`docs/CONTRACT.md`, section 1). A file that does not decode, or holds another id,
//! is a miss and is written again. Records of other rule versions sit in their own
//! directory and can be deleted with it.

use std::fs;
use std::io::Write as _;
use std::path::{Path, PathBuf};

use exo_git::Oid;

use crate::codec::{RULES_VERSION, decode_record, encode_record};
use crate::index::RecordCache;
use crate::record::Record;

/// A cache directory and what was asked of it.
#[derive(Clone, Debug)]
pub struct CacheDir {
    dir: PathBuf,
    pub hits: u64,
    /// No file for the id.
    pub misses: u64,
    /// A file that could not be read as the id's record.
    pub rejected: u64,
    pub written: u64,
    pub bytes_written: u64,
    /// Writes the file system refused. The run goes on without the record.
    pub write_errors: u64,
}

impl CacheDir {
    /// The cache under `root`. Nothing is read or made until a record is asked for.
    pub fn new(root: &Path) -> CacheDir {
        CacheDir {
            dir: root.join(format!("r{RULES_VERSION}")),
            hits: 0,
            misses: 0,
            rejected: 0,
            written: 0,
            bytes_written: 0,
            write_errors: 0,
        }
    }

    /// The directory and the file of a record.
    fn place(&self, oid: &Oid) -> Option<(PathBuf, PathBuf)> {
        let hex = oid.to_hex();
        let (fan, rest) = (hex.get(..2)?, hex.get(2..)?);
        let dir = self.dir.join(fan);
        let file = dir.join(rest);
        Some((dir, file))
    }

    /// Records and bytes under this cache's directory now.
    pub fn disk_usage(&self) -> (u64, u64) {
        let mut files: u64 = 0;
        let mut bytes: u64 = 0;
        let Ok(fans) = fs::read_dir(&self.dir) else {
            return (0, 0);
        };
        for fan in fans {
            let Ok(fan) = fan else { continue };
            let Ok(records) = fs::read_dir(fan.path()) else {
                continue;
            };
            for record in records {
                let Ok(record) = record else { continue };
                let Ok(meta) = record.metadata() else {
                    continue;
                };
                if meta.is_file() {
                    files += 1;
                    bytes += meta.len();
                }
            }
        }
        (files, bytes)
    }
}

/// `create_dir_all`, with every directory it makes open to its owner only (0700 on
/// Unix).
fn create_private_dir_all(dir: &Path) -> std::io::Result<()> {
    let mut builder = fs::DirBuilder::new();
    builder.recursive(true);
    #[cfg(unix)]
    std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
    builder.create(dir)
}

/// A new file at `path` that only its owner can read and write (0600 on Unix). What
/// a run that was stopped left there is removed first, so the file is this call's own
/// (`O_EXCL`): it never keeps an older mode, and is never opened through a link.
fn new_private_file(path: &Path) -> std::io::Result<fs::File> {
    let _ = fs::remove_file(path);
    let mut options = fs::OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    options.open(path)
}

impl RecordCache for CacheDir {
    fn load(&mut self, oid: &Oid) -> Option<Record> {
        let (_, file) = self.place(oid)?;
        let bytes = match fs::read(&file) {
            Ok(bytes) => bytes,
            Err(_) => {
                self.misses += 1;
                return None;
            }
        };
        match decode_record(&bytes) {
            Ok((key, record)) => {
                if key == oid.to_hex() {
                    self.hits += 1;
                    Some(record)
                } else {
                    self.rejected += 1;
                    None
                }
            }
            Err(_) => {
                self.rejected += 1;
                None
            }
        }
    }

    fn save(&mut self, oid: &Oid, record: &Record) {
        let Some((dir, file)) = self.place(oid) else {
            return;
        };
        let bytes = encode_record(&oid.to_hex(), record);
        let mut temporary = file.clone().into_os_string();
        temporary.push(".tmp");
        let temporary = PathBuf::from(temporary);
        let mut done = false;
        if create_private_dir_all(&dir).is_ok() {
            if let Ok(mut made) = new_private_file(&temporary) {
                // The temporary file is this call's from here on: renamed, or removed.
                done = made.write_all(&bytes).is_ok() && fs::rename(&temporary, &file).is_ok();
                if !done {
                    let _ = fs::remove_file(&temporary);
                }
            }
        }
        if done {
            self.written += 1;
            self.bytes_written += bytes.len() as u64;
        } else {
            self.write_errors += 1;
        }
    }
}
