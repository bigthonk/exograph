//! What the tests share: the two organisations of the reference's tests, a random
//! source that repeats, and a directory that is removed afterwards.

use std::path::{Path, PathBuf};

use crate::token::RandomSource;
use crate::{Chain, Error, Org, OrgBuilder, Result, VaultId};

/// The organisation of `src/access/tests.rs` (and of `eval/compare/facts.py`): team
/// `platform` is alice, juno and review-bot; juno and review-bot are owned by the team,
/// alice-assistant by alice; bob is in no team. Then `narrow` (a ceiling), `heir` (an
/// owner who left, with a team), `orphan` (an owner who left, with no team) and
/// `ops-bot` (owned by a team juno is not in). `juno_teams` is juno's `teams`.
pub fn org_with(juno_teams: &[&str]) -> Org {
    let mut b = OrgBuilder::new();
    b.person("alice", &["platform"]).unwrap();
    b.person("bob", &[]).unwrap();
    b.agent("juno", Some("team:platform"), juno_teams, None)
        .unwrap();
    b.agent("review-bot", Some("team:platform"), &["platform"], None)
        .unwrap();
    b.agent("alice-assistant", Some("person:alice"), &[], None)
        .unwrap();
    b.agent(
        "narrow",
        Some("team:platform"),
        &[],
        Some(&["org", "team"]),
    )
    .unwrap();
    b.agent("heir", Some("person:carol"), &["platform"], None)
        .unwrap();
    b.agent("orphan", Some("person:carol"), &[], None).unwrap();
    b.agent("ops-bot", Some("team:ops"), &["ops"], None).unwrap();
    b.finish().unwrap()
}

pub fn org() -> Org {
    org_with(&["platform"])
}

/// The organisation of the tests in `src/access/credential.rs`.
pub fn small_org() -> Org {
    let mut b = OrgBuilder::new();
    b.person("alice", &["platform"]).unwrap();
    b.person("bob", &[]).unwrap();
    b.agent("alice-assistant", Some("person:alice"), &[], None)
        .unwrap();
    b.agent("review-bot", Some("team:platform"), &[], None)
        .unwrap();
    b.finish().unwrap()
}

pub fn chain(text: &str) -> Chain {
    Chain::parse(text).unwrap()
}

pub fn vault(text: &str) -> VaultId {
    VaultId::parse(text).unwrap()
}

/// The vaults named, in order and once each: what a `Reach` lists.
pub fn vaults(list: &[&str]) -> Vec<VaultId> {
    let mut out: Vec<VaultId> = list.iter().map(|v| vault(v)).collect();
    out.sort();
    out.dedup();
    out
}

pub const NOW: i64 = 1_796_076_845;

/// Bytes that look random and are the same on every run.
pub struct SeqRandom(pub u64);

impl RandomSource for SeqRandom {
    fn fill(&mut self, bytes: &mut [u8]) -> Result<()> {
        for b in bytes.iter_mut() {
            self.0 = self
                .0
                .wrapping_mul(6_364_136_223_846_793_005)
                .wrapping_add(1_442_695_040_888_963_407);
            *b = (self.0 >> 33) as u8;
        }
        Ok(())
    }
}

/// Every byte the same: two credentials from it get one id.
pub struct SameRandom(pub u8);

impl RandomSource for SameRandom {
    fn fill(&mut self, bytes: &mut [u8]) -> Result<()> {
        for b in bytes.iter_mut() {
            *b = self.0;
        }
        Ok(())
    }
}

/// A source that is broken.
pub struct NoRandom;

impl RandomSource for NoRandom {
    fn fill(&mut self, _bytes: &mut [u8]) -> Result<()> {
        Err(Error::internal(
            "the system's random source failed: test".to_string(),
        ))
    }
}

/// A fresh directory under the system's temporary directory, removed when dropped.
pub struct TempRoot {
    dir: PathBuf,
}

impl TempRoot {
    pub fn new(name: &str) -> TempRoot {
        let dir = std::env::temp_dir().join(format!(
            "exo_access-test-{}-{name}",
            std::process::id()
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        TempRoot { dir }
    }

    pub fn dir(&self) -> &Path {
        &self.dir
    }
}

impl Drop for TempRoot {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}
