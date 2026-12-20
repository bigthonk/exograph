//! The file reads everything else is built on: a whole small file, and a range of a
//! large one by seek and read. No `mmap`.

use std::fs::File;
use std::io::{ErrorKind, Read, Seek, SeekFrom};
use std::path::Path;

use crate::error::{Error, Result};

pub(crate) fn io_error(what: &str, path: &Path, e: &std::io::Error) -> Error {
    Error::Io(format!("{what} {}: {e}", path.display()))
}

/// The bytes of the regular file at `path`; `None` when there is no file there (nothing,
/// or a directory). A file of more than `max` bytes is `TooLarge`.
pub(crate) fn read_file(path: &Path, max: u64) -> Result<Option<Vec<u8>>> {
    let mut file = match File::open(path) {
        Ok(f) => f,
        Err(e) => {
            return match e.kind() {
                ErrorKind::NotFound | ErrorKind::NotADirectory => Ok(None),
                _ => Err(io_error("open", path, &e)),
            };
        }
    };
    let meta = file.metadata().map_err(|e| io_error("inspect", path, &e))?;
    if !meta.is_file() {
        return Ok(None);
    }
    if meta.len() > max {
        return Err(Error::TooLarge(format!(
            "{} holds {} bytes, more than the {max} allowed",
            path.display(),
            meta.len()
        )));
    }
    let mut out: Vec<u8> = Vec::new();
    let mut buf = vec![0u8; 64 * 1024];
    loop {
        let n = match file.read(&mut buf) {
            Ok(n) => n,
            Err(e) => {
                if e.kind() == ErrorKind::Interrupted {
                    continue;
                }
                return Err(io_error("read", path, &e));
            }
        };
        if n == 0 {
            return Ok(Some(out));
        }
        let Some(chunk) = buf.get(..n) else {
            return Err(Error::Io(format!("read {}: bad count", path.display())));
        };
        // The file may have grown since it was measured.
        if (out.len() as u64).saturating_add(n as u64) > max {
            return Err(Error::TooLarge(format!(
                "{} holds more than the {max} bytes allowed",
                path.display()
            )));
        }
        out.extend_from_slice(chunk);
    }
}

/// Exactly `len` bytes of `file` from `offset`. A file that ends before that is
/// `Corrupt`: only packs are read this way, and their index said the bytes were there.
pub(crate) fn read_range(file: &mut File, path: &Path, offset: u64, len: usize) -> Result<Vec<u8>> {
    file.seek(SeekFrom::Start(offset))
        .map_err(|e| io_error("seek in", path, &e))?;
    let mut out = vec![0u8; len];
    let mut filled = 0usize;
    while filled < len {
        let Some(rest) = out.get_mut(filled..) else {
            break;
        };
        let n = match file.read(rest) {
            Ok(n) => n,
            Err(e) => {
                if e.kind() == ErrorKind::Interrupted {
                    continue;
                }
                return Err(io_error("read", path, &e));
            }
        };
        if n == 0 {
            return Err(Error::Corrupt(format!(
                "{} ends before byte {}",
                path.display(),
                offset.saturating_add(len as u64)
            )));
        }
        filled = filled.saturating_add(n);
    }
    Ok(out)
}
