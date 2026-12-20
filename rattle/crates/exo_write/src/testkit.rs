//! What the tests share: a root in a temporary directory, the config of the
//! reference's `tests/vault_append.rs`, callers, a writer with a fixed clock, and
//! stand-ins for randomness and `git init`.

use std::collections::BTreeMap;
use std::os::unix::fs::PermissionsExt as _;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

use exo_access::{Caller, OrgBuilder, RandomSource, caller_from_flags};
use exo_vault::{NoteDate, Provenance};

use crate::error::{Error, Result};
use crate::fsio::VaultInit;
use crate::store::{AgentMeta, Config, Root, RootState};
use crate::types::{
    AppendRequest, AppendResult, AuthorKind, NewObservation, NewRelation, NewSource, ReadSet,
    Writer,
};

pub const SESSION: &str = "5e5510000001";
pub const COMMIT: &str = "4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";
pub const SOURCE: &str = "sources/reviews/pricing-review-2026-11-28.md";
pub const SOURCE_TEXT: &str = "---\ntitle: Pricing review 2026-11-28\ntype: meeting\n---\n# Pricing review 2026-11-28\n\nm4 Alex: every price lookup goes through the pricing client.\nm9 Alex: until late July quotes came from the legacy cache.\n";
/// 2026-11-30T21:00:00Z
pub const SESSION_STARTED: i64 = 1_796_072_400;
/// 2026-11-30T22:14:05Z
pub const NOW: i64 = 1_796_076_845;

static NEXT_DIR: AtomicU64 = AtomicU64::new(0);

/// A directory that is removed when the value is dropped.
pub struct TempDir {
    path: PathBuf,
}

impl TempDir {
    pub fn new() -> TempDir {
        let n = NEXT_DIR.fetch_add(1, Ordering::SeqCst);
        let base = std::env::temp_dir().join(format!("exo_write-{}-{n}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        std::fs::create_dir_all(&base).unwrap();
        // The path without links on the way, as the code under test resolves it.
        let path = std::fs::canonicalize(&base).unwrap();
        TempDir { path }
    }

    pub fn path(&self) -> &Path {
        &self.path
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        // Directories a test made unreadable are opened again first.
        open_up(&self.path);
        let _ = std::fs::remove_dir_all(&self.path);
    }
}

fn open_up(dir: &Path) {
    if let Ok(meta) = std::fs::symlink_metadata(dir) {
        if meta.is_dir() {
            let _ = std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700));
            if let Ok(entries) = std::fs::read_dir(dir) {
                for entry in entries.flatten() {
                    open_up(&entry.path());
                }
            }
        }
    }
}

/// Random bytes that are the same in every run: a counter, hashed.
pub struct SeqRandom(pub u64);

impl RandomSource for SeqRandom {
    fn fill(&mut self, bytes: &mut [u8]) -> exo_access::Result<()> {
        for b in bytes.iter_mut() {
            self.0 = self
                .0
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            *b = (self.0 >> 33) as u8;
        }
        Ok(())
    }
}

/// A random source that fails.
pub struct NoRandom;

impl RandomSource for NoRandom {
    fn fill(&mut self, _bytes: &mut [u8]) -> exo_access::Result<()> {
        Err(exo_access::Error::internal("no entropy".to_string()))
    }
}

/// Stands in for `git init`: makes `.git/HEAD`, and counts its calls.
#[derive(Default)]
pub struct GitMark {
    pub calls: Vec<PathBuf>,
    pub fail: bool,
}

impl VaultInit for GitMark {
    fn init_working_tree(&mut self, dir: &Path) -> Result<()> {
        self.calls.push(dir.to_path_buf());
        if self.fail {
            return Err(Error::Git("init failed".to_string()));
        }
        let git = dir.join(".git");
        if let Err(e) = std::fs::create_dir_all(&git) {
            return Err(Error::io("create .git".to_string(), e));
        }
        if let Err(e) = std::fs::write(git.join("HEAD"), "ref: refs/heads/main\n") {
            return Err(Error::io("write HEAD".to_string(), e));
        }
        Ok(())
    }
}

/// The config of `tests/vault_append.rs`: organisation `alex`, one repository, the
/// person `alex`, and the agents `claude-code` and `pinned` (model and harness pinned).
pub fn config() -> Config {
    let mut org = OrgBuilder::new();
    org.person("alex", &[]).unwrap();
    org.agent("claude-code", Some("person:alex"), &[], None)
        .unwrap();
    org.agent("pinned", Some("person:alex"), &[], None).unwrap();
    let mut config = Config::new("alex", org.finish().unwrap());
    config.repo_ids = vec!["github.com/acme/payments".to_string()];
    config.agent_meta.insert(
        "pinned".to_string(),
        AgentMeta {
            kind: AuthorKind::Ai,
            model: Some("example/pinned-1".to_string()),
            harness: Some("house".to_string()),
        },
    );
    config
}

/// A config with teams: `alice` (platform), `bob`, and agents owned by a team and by a
/// person. The organisation of the reference's author tests.
pub fn team_config() -> Config {
    let mut org = OrgBuilder::new();
    org.person("alice", &["platform"]).unwrap();
    org.person("bob", &[]).unwrap();
    org.agent("juno", Some("team:platform"), &["platform"], None)
        .unwrap();
    org.agent("review-bot", Some("team:platform"), &["platform"], None)
        .unwrap();
    org.agent("alice-assistant", Some("person:alice"), &[], None)
        .unwrap();
    Config::new("larkspur", org.finish().unwrap())
}

/// A root in a temporary directory.
pub struct Kit {
    pub tmp: TempDir,
    pub config: Config,
    pub state: RootState,
}

impl Kit {
    /// A root with [`config`], the vault `person/alex` made as a plain directory, and
    /// one source note in it.
    pub fn new() -> Kit {
        let kit = Kit::with(config());
        kit.make_vault("person/alex");
        kit.write("person/alex", SOURCE, SOURCE_TEXT);
        kit
    }

    /// A root with `config` and no vault.
    pub fn with(config: Config) -> Kit {
        Kit {
            tmp: TempDir::new(),
            config,
            state: RootState::new(),
        }
    }

    pub fn dir(&self) -> PathBuf {
        self.tmp.path().join("root")
    }

    /// The root as a server opens it.
    pub fn root(&self) -> Root<'_> {
        std::fs::create_dir_all(self.dir()).unwrap();
        Root::open(&self.dir(), &self.config, &self.state).unwrap()
    }

    /// The root narrowed to `vault`.
    pub fn vault(&self, vault: &str) -> Root<'_> {
        self.root()
            .for_vault(&exo_access::VaultId::parse(vault).unwrap())
            .unwrap()
    }

    /// The directory of `vault`.
    pub fn vault_dir(&self, vault: &str) -> PathBuf {
        self.dir().join("vaults").join(vault)
    }

    /// Creates the directory of `vault`, open to others as a hand-made one is.
    pub fn make_vault(&self, vault: &str) {
        let dir = self.vault_dir(vault);
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o755)).unwrap();
    }

    /// Writes a file into `vault`, creating its directories.
    pub fn write(&self, vault: &str, rel: &str, content: &str) {
        let path = self.vault_dir(vault).join(rel);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, content).unwrap();
    }

    pub fn read(&self, vault: &str, rel: &str) -> String {
        std::fs::read_to_string(self.vault_dir(vault).join(rel)).unwrap()
    }

    pub fn checksum(&self, vault: &str, rel: &str) -> String {
        exo_hash::note_checksum(&std::fs::read(self.vault_dir(vault).join(rel)).unwrap())
    }

    /// Every file under `vaults/`, by path, with its bytes. Links are named `-> link`.
    pub fn files(&self) -> BTreeMap<String, Vec<u8>> {
        let mut out = BTreeMap::new();
        files_into(&self.dir().join("vaults"), "", &mut out);
        out
    }

    /// The lines of every write-log file of `vault`, in file order.
    pub fn log_lines(&self, vault: &str) -> Vec<String> {
        let mut out = Vec::new();
        let prefix = format!("{vault}/.exograph/writes/");
        for (path, bytes) in self.files() {
            if path.starts_with(&prefix) {
                for line in String::from_utf8(bytes).unwrap().lines() {
                    out.push(line.to_string());
                }
            }
        }
        out
    }

    /// Appends as `writer`, with no read-set, the deterministic random source and no
    /// git.
    pub fn append(&self, writer: &Writer<'_>, request: &AppendRequest) -> Result<AppendResult> {
        let mut random = SeqRandom(u64::from(writer.seq));
        crate::append::append(
            &self.root(),
            writer,
            request,
            &ReadSet::default(),
            false,
            &mut crate::fsio::NoGit,
            &mut random,
        )
    }

    /// Asserts that `request` is refused with `code` and that no file changed.
    pub fn refused(&self, writer: &Writer<'_>, request: &AppendRequest, code: &str) -> Error {
        let before = self.files();
        let error = match self.append(writer, request) {
            Ok(result) => panic!("accepted: {result:?}"),
            Err(error) => error,
        };
        assert_eq!(error.code(), code, "{error}");
        assert_eq!(
            self.files(),
            before,
            "a refused write changed a file: {error}"
        );
        error
    }
}

fn files_into(dir: &Path, rel: &str, out: &mut BTreeMap<String, Vec<u8>>) {
    let entries = match std::fs::read_dir(dir) {
        Ok(entries) => entries,
        Err(_) => return,
    };
    for entry in entries.flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        let rel = if rel.is_empty() {
            name
        } else {
            format!("{rel}/{name}")
        };
        let meta = std::fs::symlink_metadata(entry.path()).unwrap();
        if meta.file_type().is_symlink() {
            out.insert(rel, b"-> link".to_vec());
        } else if meta.is_dir() {
            files_into(&entry.path(), &rel, out);
        } else {
            out.insert(rel, std::fs::read(entry.path()).unwrap_or_default());
        }
    }
}

/// The caller a test names with one word on [`config`]: `alex` is `--as person:alex`,
/// any other name is that agent acting for alex.
pub fn caller(config: &Config, name: &str) -> Option<Caller> {
    let caller = if config.org.has_person(name) {
        caller_from_flags(&config.org, &format!("person:{name}"), None)
    } else {
        caller_from_flags(&config.org, &format!("agent:{name}"), Some("person:alex"))
    };
    caller.ok()
}

pub fn date(text: &str) -> NoteDate {
    NoteDate::parse(text).unwrap()
}

/// The writer of the reference's tests: `claude-code` for alex, write `seq` of
/// [`SESSION`], at 2026-11-30T22:14:05Z.
pub fn writer(caller: Option<&Caller>, seq: u32) -> Writer<'_> {
    Writer {
        caller,
        session: SESSION,
        session_started: SESSION_STARTED,
        seq,
        client: Some("claude-code 2.1.332"),
        now: NOW,
        today: date("2026-11-30"),
    }
}

/// One valid observation, citing the source note.
pub fn observation(text: &str) -> NewObservation {
    NewObservation {
        category: "fact".to_string(),
        text: text.to_string(),
        provenance: Provenance::Stated,
        sources: vec![NewSource {
            title: "Pricing review 2026-11-28".to_string(),
            at: Some("m4".to_string()),
        }],
        unsourced: None,
        date: None,
        effective_from: None,
        effective_to: None,
    }
}

/// One valid observation with the unsourced marker in place of a source.
pub fn unsourced(text: &str) -> NewObservation {
    NewObservation {
        sources: Vec::new(),
        unsourced: Some("standup".to_string()),
        ..observation(text)
    }
}

pub fn relation(type_: &str, target: &str) -> NewRelation {
    NewRelation {
        type_: type_.to_string(),
        target: target.to_string(),
    }
}

/// A request that creates `note` with `title` and one observation.
pub fn create(note: &str, title: &str) -> AppendRequest {
    AppendRequest {
        note: note.to_string(),
        title: Some(title.to_string()),
        observations: vec![observation("A first line")],
        ..AppendRequest::default()
    }
}

/// A request that appends one observation to `note`, which has `checksum`.
pub fn add(note: &str, checksum: &str, text: &str) -> AppendRequest {
    AppendRequest {
        note: note.to_string(),
        expected_checksum: Some(checksum.to_string()),
        observations: vec![observation(text)],
        ..AppendRequest::default()
    }
}

/// True when the tests run as the superuser, whom no permission stops.
pub fn is_superuser() -> bool {
    let probe = TempDir::new();
    let dir = probe.path().join("closed");
    std::fs::create_dir(&dir).unwrap();
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o000)).unwrap();
    std::fs::read_dir(&dir).is_ok()
}
