//! The plan of `examples/import/plan`, version 1. The file may have been edited or come
//! from somewhere else, so nothing in it is trusted to name a path until it is checked.

use std::collections::BTreeSet;

use exo_hash::is_lower_hex;
use exo_write::chars::unsafe_in_a_path;
use serde::Deserialize;

const VERSION: u32 = 1;

#[derive(Debug, Deserialize)]
pub struct Plan {
    /// `sources/<name>`: where the collection goes in the vault.
    pub subtree: String,
    pub files: Vec<PlannedFile>,
    pub ignored: Vec<Ignored>,
}

#[derive(Debug, Deserialize)]
pub struct PlannedFile {
    /// Relative to the collection, `/`-separated.
    pub source: String,
    /// Relative to the vault: the subtree, then `source`.
    pub destination: String,
    pub size: u64,
    pub sha256: String,
    pub status: Status,
    pub reason: Option<String>,
}

/// What the planner saw. Whether a file can be copied is decided again when it is.
#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Status {
    Copy,
    Identical,
    Changed,
    CaseCollision,
    Blocked,
}

#[derive(Debug, Deserialize)]
pub struct Ignored {
    pub source: String,
    pub reason: String,
    /// The bytes of a name that is not UTF-8, which `source` cannot give.
    pub source_hex: Option<String>,
}

impl Plan {
    pub fn parse(text: &str) -> Result<Plan, String> {
        /// Read first, so that a plan of another version is named as one.
        #[derive(Deserialize)]
        struct Version {
            version: u32,
        }
        let not_a_plan = |e| format!("the plan is not one examples/import/plan printed: {e}");
        let Version { version } = serde_json::from_str(text).map_err(not_a_plan)?;
        if version != VERSION {
            return Err(format!(
                "the plan has version {version}; this program reads version {VERSION}"
            ));
        }
        let plan: Plan = serde_json::from_str(text).map_err(not_a_plan)?;
        plan.check()?;
        Ok(plan)
    }

    fn check(&self) -> Result<(), String> {
        let name = self.subtree.strip_prefix("sources/").unwrap_or_default();
        if name.trim().is_empty()
            || name.starts_with('.')
            || name.contains(['/', '\\'])
            || name.chars().any(unsafe_in_a_path)
        {
            return Err(format!(
                "the plan names {:?}; files go into sources/<one directory name>",
                self.subtree
            ));
        }
        let mut seen = BTreeSet::new();
        for file in &self.files {
            let (dirs, note) = file.source.rsplit_once('/').unwrap_or(("", &file.source));
            let clean_dirs = file.source == note
                || dirs
                    .split('/')
                    .all(|dir| !dir.is_empty() && !dir.starts_with('.'));
            if !clean_dirs || !note.ends_with(".md") || file.source.contains('\0') {
                return Err(format!(
                    "the plan names {:?}, which is not a note inside the collection",
                    file.source
                ));
            }
            if file.destination != format!("{}/{}", self.subtree, file.source) {
                return Err(format!(
                    "the plan sends {:?} to {:?}, not to the same path under {}",
                    file.source, file.destination, self.subtree
                ));
            }
            if file.sha256.len() != 64 || !is_lower_hex(&file.sha256) {
                return Err(format!("the plan has no checksum for {:?}", file.source));
            }
            if !seen.insert(&file.source) {
                return Err(format!("the plan names {:?} twice", file.source));
            }
        }
        Ok(())
    }
}
