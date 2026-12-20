//! Where credential files live. The rules of [`crate::credential`] are written against
//! [`CredentialStore`], so they can be tested, and later proved, without a file system.
//! [`DirStore`] is `<root>/credentials/` on disk, as the reference keeps it;
//! [`MemStore`] holds the same texts in memory.

use std::fs;
use std::io::Write as _;
use std::os::unix::fs::{DirBuilderExt as _, MetadataExt as _, OpenOptionsExt as _};
use std::os::unix::fs::PermissionsExt as _;
use std::path::{Path, PathBuf};

use crate::error::{Error, Result};
use crate::token::is_id;

/// A set of credential files, each named by a credential id ([`is_id`]).
pub trait CredentialStore {
    /// The text of file `id`. `Ok(None)` when there is no such file; an error when
    /// there is one and it cannot be read.
    fn read(&self, id: &str) -> Result<Option<String>>;

    /// Writes file `id` whole, so that a reader never sees half of it. With `create`,
    /// fails when the file exists already.
    fn write(&mut self, id: &str, text: &str, create: bool) -> Result<()>;

    /// The name of every file, without its `.json`, in any order. Names that are not
    /// ids may be among them. Empty when the store does not exist yet; an error when it
    /// cannot be listed.
    fn names(&self) -> Result<Vec<String>>;

    /// Removes file `id`. False when there was none.
    fn remove(&mut self, id: &str) -> Result<bool>;

    /// What to call file `id` in a message: its path.
    fn describe(&self, id: &str) -> String;
}

/// `<root>/credentials`.
pub fn credentials_dir(root_dir: &Path) -> PathBuf {
    root_dir.join("credentials")
}

/// The credentials of a root on disk: `<root>/credentials/<id>.json`, the directory
/// with mode 0700 and each file with mode 0600.
#[derive(Clone, Debug)]
pub struct DirStore {
    dir: PathBuf,
    /// A directory that must not contain `credentials/`: the vault of a schema-1 root.
    vault_dir: Option<PathBuf>,
}

fn not_an_id(id: &str) -> Error {
    Error::internal(format!("{id:?} is not a credential id"))
}

impl DirStore {
    /// The credentials under `root_dir`.
    pub fn new(root_dir: &Path) -> DirStore {
        DirStore {
            dir: credentials_dir(root_dir),
            vault_dir: None,
        }
    }

    /// The same, for a root whose vault is at `vault_dir`: writing is refused when
    /// `credentials/` would be inside it.
    pub fn with_vault(root_dir: &Path, vault_dir: &Path) -> DirStore {
        DirStore {
            dir: credentials_dir(root_dir),
            vault_dir: Some(vault_dir.to_path_buf()),
        }
    }

    /// `<root>/credentials`.
    pub fn dir(&self) -> &Path {
        &self.dir
    }

    fn path(&self, id: &str) -> PathBuf {
        self.dir.join(format!("{id}.json"))
    }

    /// Creates `credentials/` with mode 0700 if it is missing, and tightens it to 0700
    /// if it is looser. Refuses a root whose vault would contain it.
    fn ensure_dir(&self) -> Result<()> {
        let dir = &self.dir;
        if let Some(vault) = &self.vault_dir {
            if dir.starts_with(vault) {
                return Err(Error::config(format!(
                    "credentials/ would be inside the vault at {}; move the vault",
                    vault.display()
                )));
            }
        }
        if !dir.exists() {
            let mut builder = fs::DirBuilder::new();
            builder.mode(0o700);
            if let Err(e) = builder.create(dir) {
                if e.kind() != std::io::ErrorKind::AlreadyExists {
                    return Err(Error::io(format!("create {}", dir.display()), e));
                }
            }
        }
        let meta = match fs::metadata(dir) {
            Ok(meta) => meta,
            Err(e) => return Err(Error::io(format!("read {}", dir.display()), e)),
        };
        if meta.mode() & 0o077 != 0 {
            if let Err(e) = fs::set_permissions(dir, fs::Permissions::from_mode(0o700)) {
                return Err(Error::io(format!("restrict {}", dir.display()), e));
            }
        }
        Ok(())
    }
}

impl CredentialStore for DirStore {
    fn read(&self, id: &str) -> Result<Option<String>> {
        // The id becomes a file name: nothing but an id is ever joined to the path.
        if !is_id(id) {
            return Ok(None);
        }
        let path = self.path(id);
        match fs::read_to_string(&path) {
            Ok(text) => Ok(Some(text)),
            Err(e) => {
                if e.kind() == std::io::ErrorKind::NotFound {
                    Ok(None)
                } else {
                    Err(Error::io(format!("read {}", path.display()), e))
                }
            }
        }
    }

    fn write(&mut self, id: &str, text: &str, create: bool) -> Result<()> {
        if !is_id(id) {
            return Err(not_an_id(id));
        }
        self.ensure_dir()?;
        let path = self.path(id);
        if create && path.exists() {
            return Err(Error::internal(
                "a new credential id is already taken".to_string(),
            ));
        }
        let tmp = self.dir.join(format!(".{id}.json.tmp"));
        let _ = fs::remove_file(&tmp);
        let mut options = fs::OpenOptions::new();
        options.write(true).create_new(true);
        options.mode(0o600);
        let mut file = match options.open(&tmp) {
            Ok(file) => file,
            Err(e) => return Err(Error::io(format!("write {}", tmp.display()), e)),
        };
        if let Err(e) = file.write_all(text.as_bytes()) {
            return Err(Error::io(format!("write {}", tmp.display()), e));
        }
        if let Err(e) = file.sync_all() {
            return Err(Error::io(format!("write {}", tmp.display()), e));
        }
        drop(file);
        match fs::rename(&tmp, &path) {
            Ok(()) => Ok(()),
            Err(e) => Err(Error::io(format!("write {}", path.display()), e)),
        }
    }

    fn names(&self) -> Result<Vec<String>> {
        let entries = match fs::read_dir(&self.dir) {
            Ok(entries) => entries,
            Err(e) => {
                if e.kind() == std::io::ErrorKind::NotFound {
                    return Ok(Vec::new());
                }
                return Err(Error::io(format!("read {}", self.dir.display()), e));
            }
        };
        let mut names = Vec::new();
        for entry in entries {
            let entry = match entry {
                Ok(entry) => entry,
                Err(e) => return Err(Error::io(format!("read {}", self.dir.display()), e)),
            };
            // A name that is not UTF-8 is no credential's.
            if let Ok(name) = entry.file_name().into_string() {
                if let Some(stem) = name.strip_suffix(".json") {
                    names.push(stem.to_string());
                }
            }
        }
        Ok(names)
    }

    fn remove(&mut self, id: &str) -> Result<bool> {
        if !is_id(id) {
            return Ok(false);
        }
        let path = self.path(id);
        match fs::remove_file(&path) {
            Ok(()) => Ok(true),
            Err(e) => {
                if e.kind() == std::io::ErrorKind::NotFound {
                    Ok(false)
                } else {
                    Err(Error::io(format!("remove {}", path.display()), e))
                }
            }
        }
    }

    fn describe(&self, id: &str) -> String {
        format!("{}", self.path(id).display())
    }
}

/// Credential files held in memory, in name order. For tests, here and in the crates
/// that build on this one.
#[derive(Clone, Debug, Default)]
pub struct MemStore {
    files: Vec<(String, String)>,
}

impl MemStore {
    pub fn new() -> MemStore {
        MemStore::default()
    }

    fn find(&self, name: &str) -> Option<usize> {
        for i in 0..self.files.len() {
            if self.files[i].0 == name {
                return Some(i);
            }
        }
        None
    }

    /// Puts `text` under `name` whatever the name is, as someone with access to the
    /// directory could: for tests of files that no credential wrote.
    pub fn plant(&mut self, name: &str, text: &str) {
        match self.find(name) {
            Some(i) => self.files[i].1 = text.to_string(),
            None => {
                let mut at = 0;
                while at < self.files.len() && self.files[at].0.as_str() < name {
                    at += 1;
                }
                self.files.insert(at, (name.to_string(), text.to_string()));
            }
        }
    }

    /// How many files there are.
    pub fn len(&self) -> usize {
        self.files.len()
    }

    pub fn is_empty(&self) -> bool {
        self.files.is_empty()
    }
}

impl CredentialStore for MemStore {
    fn read(&self, id: &str) -> Result<Option<String>> {
        match self.find(id) {
            Some(i) => Ok(Some(self.files[i].1.clone())),
            None => Ok(None),
        }
    }

    fn write(&mut self, id: &str, text: &str, create: bool) -> Result<()> {
        if !is_id(id) {
            return Err(not_an_id(id));
        }
        if create && self.find(id).is_some() {
            return Err(Error::internal(
                "a new credential id is already taken".to_string(),
            ));
        }
        self.plant(id, text);
        Ok(())
    }

    fn names(&self) -> Result<Vec<String>> {
        let mut names = Vec::with_capacity(self.files.len());
        for file in &self.files {
            names.push(file.0.clone());
        }
        Ok(names)
    }

    fn remove(&mut self, id: &str) -> Result<bool> {
        match self.find(id) {
            Some(i) => {
                self.files.remove(i);
                Ok(true)
            }
            None => Ok(false),
        }
    }

    fn describe(&self, id: &str) -> String {
        format!("credentials/{id}.json")
    }
}
