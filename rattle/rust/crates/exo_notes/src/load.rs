//! The file-system edge: reading a root into a [`World`], the way the reference's
//! vault pass reads it (`index_notes` and the head of `index_one`). Everything else in
//! the crate is a function of what this module returns.

use std::path::PathBuf;

use exo_access::{VaultId, VaultKind};
use exo_write::authors::{Records, read_records};
use exo_write::error::Error as WriteError;
use exo_write::fsio::{internal_dir, read_dir_entered, walk_notes};
use exo_write::store::{Root, is_plain_dir};
use exo_write::writelog::{Log, MAX_LOG_READ_CHARGE, ReadBudget, read_log};

use crate::build::{BuildError, MAX_NOTE_BYTES, VaultLog, World};

/// What reading a root met besides notes.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct LoadReport {
    /// Entries under `vaults/` that are not a vault.
    pub skipped_vaults: u64,
    /// Kinds whose directory under `vaults/` cannot be listed.
    pub unlistable_kinds: u64,
}

/// Why a root cannot be read.
#[derive(Debug)]
pub enum LoadError {
    Build(BuildError),
    /// The write path's reader failed in a way the pass does not count and go on from.
    Write(String),
}

/// Every vault the root holds on disk, by id in text order, and the number of entries
/// under `vaults/` that are not a vault (the reference's `Root::vaults_on_disk`).
pub fn vaults_on_disk(root: &Root<'_>) -> (Vec<(VaultId, PathBuf)>, u64, u64) {
    let base = root.vaults_dir();
    let mut found: Vec<(String, VaultId, PathBuf)> = Vec::new();
    let mut skipped = 0;
    let mut unlistable = 0;
    let org = base.join("org");
    if is_plain_dir(&org) {
        found.push(("org".to_string(), VaultId::org(), org));
    }
    for kind in [VaultKind::Team, VaultKind::Person, VaultKind::Agent] {
        let dir = base.join(kind.as_str());
        let entries = match read_dir_entered(&dir) {
            Ok(entries) => entries,
            Err(e) => {
                if e.kind() != std::io::ErrorKind::NotFound {
                    unlistable += 1;
                }
                continue;
            }
        };
        for entry in entries {
            let entry = match entry {
                Ok(entry) => entry,
                Err(_) => continue,
            };
            let path = entry.path();
            let name = entry.file_name();
            let name = match name.to_str() {
                Some(name) => name,
                None => {
                    skipped += 1;
                    continue;
                }
            };
            if name.starts_with('.') {
                continue;
            }
            match VaultId::new(kind, name) {
                Ok(id) => {
                    if is_plain_dir(&path) {
                        found.push((id.to_string(), id, path));
                    } else {
                        skipped += 1;
                    }
                }
                Err(_) => skipped += 1,
            }
        }
    }
    found.sort_by(|a, b| a.0.cmp(&b.0));
    let mut out = Vec::with_capacity(found.len());
    for (_, id, path) in found {
        out.push((id, path));
    }
    (out, skipped, unlistable)
}

/// Reads every vault of a root into `world`: notes, write logs and author records. A
/// note or a directory that cannot be read is left out and counted, as the reference
/// counts it.
pub fn load_root(root: &Root<'_>, world: &mut World<'_>) -> Result<LoadReport, LoadError> {
    let (vaults, skipped_vaults, unlistable_kinds) = vaults_on_disk(root);
    let mut budget = ReadBudget {
        left: MAX_LOG_READ_CHARGE,
    };
    for (id, dir) in vaults {
        let name = id.to_string();
        let narrowed = match root.for_vault(&id) {
            Some(narrowed) => narrowed,
            None => continue,
        };
        let mut unreadable: u64 = 0;
        let vault_listable = match read_dir_entered(&dir) {
            Ok(_) => true,
            Err(e) => e.kind() == std::io::ErrorKind::NotFound,
        };
        let internal_listable = match internal_dir(&narrowed, &[], false) {
            Ok(internal) => match read_dir_entered(&internal) {
                Ok(_) => true,
                Err(e) => e.kind() == std::io::ErrorKind::NotFound,
            },
            Err(WriteError::Refused(_)) => true,
            Err(_) => false,
        };
        let mut log = Log::default();
        let mut records = Records::default();
        let walk = walk_notes(&dir);
        // A link at .exograph is already counted, even if its canonical
        // path is too long for the internal directory metadata check.
        if vault_listable && !walk.internal_link {
            if internal_listable {
                log = match read_log(&narrowed, &mut budget) {
                    Ok(log) => log,
                    Err(e) => return Err(LoadError::Write(format!("{e:?}"))),
                };
                records = match read_records(&narrowed) {
                    Ok(records) => records,
                    Err(WriteError::Io { .. }) => {
                        unreadable += 1;
                        Records::default()
                    }
                    Err(e) => return Err(LoadError::Write(format!("{e:?}"))),
                };
            } else {
                unreadable += 1;
            }
        }
        unreadable += log.unreadable;
        unreadable += walk.unreadable;
        if let Err(e) = world.add_vault(&name) {
            return Err(LoadError::Build(e));
        }
        for file in &walk.files {
            match std::fs::metadata(&file.abs) {
                Ok(meta) => {
                    if meta.len() > MAX_NOTE_BYTES {
                        if let Err(e) = world.set_oversize(&name, &file.rel) {
                            return Err(LoadError::Build(e));
                        }
                        continue;
                    }
                }
                Err(e) => {
                    if e.kind() != std::io::ErrorKind::NotFound {
                        unreadable += 1;
                    }
                    continue;
                }
            }
            match std::fs::read(&file.abs) {
                Ok(bytes) => {
                    if let Err(e) = world.set_note(&name, &file.rel, bytes) {
                        return Err(LoadError::Build(e));
                    }
                }
                Err(e) => {
                    if e.kind() != std::io::ErrorKind::NotFound {
                        unreadable += 1;
                    }
                }
            }
        }
        let vault_log = VaultLog {
            entries: log.entries,
            reads: log.reads,
            records: records.valid,
            rejected_authors: records.rejected.len() as u64,
            damaged: log.damaged,
            unreadable,
            skipped: walk.skipped,
        };
        if let Err(e) = world.set_log(&name, vault_log) {
            return Err(LoadError::Build(e));
        }
    }
    Ok(LoadReport {
        skipped_vaults,
        unlistable_kinds,
    })
}
