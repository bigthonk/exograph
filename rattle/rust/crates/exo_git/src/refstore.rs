//! Refs on disk: `HEAD`, loose refs under `refs/`, and `packed-refs`.

use std::path::PathBuf;
use std::time::Instant;

use crate::error::{Error, Result};
use crate::id::Oid;
use crate::io::{io_error, read_file};
use crate::refs::{RefValue, is_safe_ref_name, parse_packed_refs, parse_ref_file, ref_candidates};
use crate::repo::{PackedCache, Repo};
use crate::stamp::{FileStamp, clock_seconds, has_waited};

/// The largest loose ref file read. `FETCH_HEAD` holds a line per fetched ref.
const MAX_REF_FILE: u64 = 4 * 1024 * 1024;

/// What `HEAD` holds.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Head {
    /// `ref: <name>`. `target` is `None` while the branch has no commit (an empty
    /// repository) or cannot be followed.
    Branch { name: String, target: Option<Oid> },
    /// An object id: a detached `HEAD`.
    Detached(Oid),
}

impl Repo {
    /// Parses `packed-refs` again when the file may have changed: a ref that moved
    /// leaves its length as it was, and a mirror can be copied with its times.
    fn load_packed(&mut self) -> Result<()> {
        let path = self.git_dir.join("packed-refs");
        let (began, now) = (Instant::now(), clock_seconds());
        let stamp = match std::fs::metadata(&path) {
            Ok(m) => FileStamp::of(&m),
            Err(_) => {
                self.packed = None;
                return Ok(());
            }
        };
        let mut since = Instant::now();
        let mut held = None;
        if let Some(cache) = self.packed.take()
            && cache.stamp == stamp
        {
            if cache.unsettled.is_none() {
                self.packed = Some(cache);
                return Ok(());
            }
            since = cache.since;
            held = Some(cache);
        }
        let Some(data) = read_file(&path, self.limits.max_packed_refs_bytes)? else {
            return Ok(());
        };
        let refs = match held {
            Some(cache) if cache.unsettled.as_ref() == Some(&data) => cache.refs,
            _ => parse_packed_refs(&data)?,
        };
        let settled = stamp.is_settled(now) || has_waited(since, began);
        let unsettled = if settled {
            None
        } else {
            Some(data)
        };
        self.packed = Some(PackedCache {
            stamp,
            unsettled,
            since,
            refs,
        });
        Ok(())
    }

    /// What the ref with exactly this name holds: the loose file when there is one,
    /// else its line in `packed-refs`. `None` when there is no such ref.
    pub fn read_ref(&mut self, name: &str) -> Result<Option<RefValue>> {
        if !is_safe_ref_name(name) {
            return Ok(None);
        }
        if let Some(data) = read_file(&self.git_dir.join(name), MAX_REF_FILE)? {
            return Ok(Some(parse_ref_file(&data)?));
        }
        if !name.starts_with("refs/") {
            return Ok(None);
        }
        self.load_packed()?;
        if let Some(cache) = &self.packed {
            for r in &cache.refs {
                if r.name == name {
                    return Ok(Some(RefValue::Direct(r.oid)));
                }
            }
        }
        Ok(None)
    }

    /// The object the ref with exactly this name points at, following symbolic refs.
    /// `None` when the ref, or one it names, does not exist.
    pub fn ref_target(&mut self, name: &str) -> Result<Option<Oid>> {
        let mut cur = name.to_string();
        let mut depth = 0usize;
        loop {
            match self.read_ref(&cur)? {
                None => return Ok(None),
                Some(RefValue::Direct(id)) => return Ok(Some(id)),
                Some(RefValue::Symbolic(next)) => cur = next,
            }
            depth += 1;
            if depth > self.limits.max_symref_depth {
                return Err(Error::Limit(format!(
                    "ref {name}: more than {} symbolic refs in a row",
                    self.limits.max_symref_depth
                )));
            }
        }
    }

    /// What `HEAD` holds.
    pub fn head(&mut self) -> Result<Head> {
        match self.read_ref("HEAD")? {
            None => Err(Error::NotFound(format!(
                "{}: no HEAD",
                self.git_dir.display()
            ))),
            Some(RefValue::Direct(id)) => Ok(Head::Detached(id)),
            Some(RefValue::Symbolic(name)) => {
                let target = self.ref_target(&name)?;
                Ok(Head::Branch { name, target })
            }
        }
    }

    /// Finds a ref by a name as a person writes it, by git's rules: `main`,
    /// `heads/main` and `refs/heads/main` are the same ref (see
    /// [`crate::ref_candidates`]). Returns the full name found and the object it
    /// points at, symbolic refs followed. `None` when no candidate exists.
    pub fn find_ref(&mut self, name: &str) -> Result<Option<(String, Oid)>> {
        for full in ref_candidates(name) {
            if let Some(id) = self.ref_target(&full)? {
                return Ok(Some((full, id)));
            }
        }
        Ok(None)
    }

    /// Resolves a ref to its full name and the commit it leads to, peeling annotated
    /// tags: the reference's `resolve_ref`. `HEAD` is the branch `HEAD` names, so a
    /// detached or unborn `HEAD` is `NotFound`, as is a ref that leads to no commit.
    pub fn resolve_ref(&mut self, name: &str) -> Result<(String, Oid)> {
        let found = if name == "HEAD" {
            match self.head()? {
                Head::Branch {
                    name,
                    target: Some(id),
                } => Some((name, id)),
                _ => None,
            }
        } else {
            self.find_ref(name)?
        };
        let Some((full, id)) = found else {
            return Err(Error::NotFound(format!(
                "no ref {name} in {}",
                self.git_dir.display()
            )));
        };
        match self.peel_to_commit(&id) {
            Ok(commit) => Ok((full, commit)),
            Err(e) => Err(Error::NotFound(format!(
                "ref {full} does not lead to a commit: {e}"
            ))),
        }
    }

    /// Every ref whose full name starts with `prefix` (`refs/` for all), with the
    /// object it points at, sorted by name. A loose ref hides the packed one of the
    /// same name. Refs that cannot be read or followed are left out.
    pub fn list_refs(&mut self, prefix: &str) -> Result<Vec<(String, Oid)>> {
        let mut names: Vec<String> = Vec::new();
        // (directory, the ref name of that directory with its closing `/`, depth)
        let mut stack: Vec<(PathBuf, String, usize)> =
            vec![(self.git_dir.join("refs"), "refs/".to_string(), 0)];
        while let Some((dir, base, depth)) = stack.pop() {
            let listing = match std::fs::read_dir(&dir) {
                Ok(l) => l,
                Err(_) => continue,
            };
            for entry in listing {
                let entry = entry.map_err(|e| io_error("list", &dir, &e))?;
                let file_name = entry.file_name();
                let Some(part) = file_name.to_str() else {
                    continue;
                };
                let name = format!("{base}{part}");
                let Ok(kind) = entry.file_type() else {
                    continue;
                };
                if kind.is_dir() {
                    // Ref names nest as deep as a path may; 64 is far past any real one.
                    if depth < 64 {
                        stack.push((entry.path(), format!("{name}/"), depth + 1));
                    }
                } else if name.starts_with(prefix) {
                    names.push(name);
                }
                if names.len() > self.limits.max_refs {
                    return Err(Error::Limit(format!(
                        "more than {} refs",
                        self.limits.max_refs
                    )));
                }
            }
        }
        self.load_packed()?;
        if let Some(cache) = &self.packed {
            if names.len().saturating_add(cache.refs.len()) > self.limits.max_refs {
                return Err(Error::Limit(format!(
                    "more than {} refs",
                    self.limits.max_refs
                )));
            }
            for r in &cache.refs {
                if r.name.starts_with(prefix) {
                    names.push(r.name.clone());
                }
            }
        }
        names.sort();
        names.dedup();
        let mut out: Vec<(String, Oid)> = Vec::new();
        for name in names {
            if let Ok(Some(id)) = self.ref_target(&name) {
                out.push((name, id));
            }
        }
        Ok(out)
    }
}
