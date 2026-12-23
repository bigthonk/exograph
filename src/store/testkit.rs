//! Test support: a throwaway root on disk.
//!
//! Pairs with [`crate::git::testkit`]. It writes an `exograph.toml` into a directory the
//! test owns and opens it; like the git test kit it panics on any failure.
//!
//! The root of [`TestRoot::new`] is an organisation of one person, [`PRINCIPAL`], and
//! one agent that person owns, [`AGENT`] ([`CONFIG_HEAD`]). Notes written with
//! [`TestRoot::write_note`] go to `vaults/person/alex`, where a write by either of them
//! lands too; [`TestRoot::vault`] is the root narrowed to that vault, for the paths a
//! test looks at. [`open`] starts a session for a caller named by one word.
//!
//! ```no_run
//! use exograph::git::testkit::TestRepo;
//! use exograph::store::testkit::TestRoot;
//! use exograph::store::{SyncOptions, sync_all};
//!
//! let tmp = std::env::temp_dir().join("example-root");
//! let mut repo = TestRepo::init(tmp.join("upstream"));
//! repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
//! repo.commit("Add price");
//!
//! let t = TestRoot::new(tmp.join("root"), &[("example.test/acme/payments", &repo)]);
//! let lease = t.lease();
//! let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
//! assert!(report.ok());
//! ```

use std::path::Path;

use crate::access::{Caller, VaultId, caller_from_flags};
use crate::error::Result;
use crate::git::testkit::TestRepo;
use crate::mcp::Ctx;
use crate::store::{Lease, Root};
use crate::util::NoteDate;

/// The person of every test root made by [`TestRoot::new`], and the name of its
/// organisation. Implicit authors (contract 5.1) are hashed under the organisation, and
/// `status` reports it as `server.principal`.
pub const PRINCIPAL: &str = "alex";

/// The agent every test root allows to write: of kind `ai`, owned by
/// `person:`[`PRINCIPAL`], with nothing pinned.
pub const AGENT: &str = "test-agent";

/// The first lines of the `exograph.toml` of [`TestRoot::new`]: an organisation of one
/// person, [`PRINCIPAL`], and one agent that person owns, [`AGENT`]. A test that needs
/// more tables appends them and calls [`TestRoot::with_config`].
pub const CONFIG_HEAD: &str = "schema = 2\norganisation = \"alex\"\n\n[people.alex]\n\n[agents.test-agent]\nowner = \"person:alex\"\n";

#[cfg(test)]
thread_local! {
    static BEFORE_LEASE: std::cell::RefCell<Option<Box<dyn FnOnce()>>> =
        const { std::cell::RefCell::new(None) };
}

/// Runs `then` right before this thread next asks for a lease.
#[cfg(test)]
pub(crate) fn before_next_lease(then: impl FnOnce() + 'static) {
    BEFORE_LEASE.set(Some(Box::new(then)));
}

#[cfg(test)]
pub(super) fn about_to_ask() {
    if let Some(then) = BEFORE_LEASE.take() {
        then();
    }
}

#[cfg(all(test, unix))]
thread_local! {
    /// How many calls of `Lease::check` on this thread are left until the lease is lost.
    static LOSE_IN: std::cell::Cell<Option<u32>> = const { std::cell::Cell::new(None) };
}

/// From now on, the `nth` check of a lease on this thread (1 is the next) finds that the
/// lock file was replaced, as after `rm -rf index/` and a new holder.
#[cfg(all(test, unix))]
pub(crate) fn lose_lease_at(nth: u32) {
    LOSE_IN.set(Some(nth));
}

/// Forgets [`lose_lease_at`]; true when the lease was lost by it.
#[cfg(all(test, unix))]
pub(crate) fn lease_was_lost() -> bool {
    LOSE_IN.take() == Some(0)
}

#[cfg(all(test, unix))]
pub(super) fn maybe_lose(lock_file: &Path) {
    match LOSE_IN.get() {
        None | Some(0) => {}
        Some(1) => {
            // Made before the old one goes, so that it is another file for certain.
            let new = lock_file.with_extension("new");
            std::fs::write(&new, "").unwrap();
            std::fs::rename(&new, lock_file).unwrap();
            LOSE_IN.set(Some(0));
        }
        Some(left) => LOSE_IN.set(Some(left - 1)),
    }
}

/// Takes the indexer lease of `root`, trying again for a few seconds while it is held.
/// Panics when it is still held after that.
///
/// A test that has just dropped a lease cannot count on the next attempt succeeding at
/// once. Tests run on several threads, and many of them start `git`: a child process
/// being started on another thread holds a copy of every open file of this process until
/// it runs its own program, and for that instant the dropped lease is still locked.
pub fn wait_for_lease(root: &Root) -> Lease {
    for _ in 0..500 {
        if let Some(lease) = Lease::try_acquire(root).expect("lock the lease file") {
            return lease;
        }
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    panic!("the lease of a test root is still held after five seconds");
}

/// The caller a test names with one word, as the start-up flags would give it
/// (contract 7.4):
///
/// - a name under `[people]`, such as [`PRINCIPAL`]: that person, `--as person:<name>`;
/// - any other name, such as [`AGENT`]: that agent acting for [`PRINCIPAL`],
///   `--as agent:<name> --for person:alex`.
///
/// `None` for no name, and for a chain the config refuses: an agent that is not listed,
/// or one that may not act for [`PRINCIPAL`]. A test that needs any other chain builds
/// it with `Caller::local(Chain::parse(..))`.
pub fn caller(root: &Root, who: Option<&str>) -> Option<Caller> {
    let name = who?;
    let config = &root.config;
    if config.people.contains_key(name) {
        return caller_from_flags(config, &format!("person:{name}"), None).ok();
    }
    let for_ = format!("person:{PRINCIPAL}");
    caller_from_flags(config, &format!("agent:{name}"), Some(&for_)).ok()
}

/// Starts a session on `root` for the caller `who` names ([`caller`]). Without a
/// caller the session reads code and no notes, and cannot write.
///
/// `take_lease` is as in [`Ctx::open_as`].
pub fn open(root: Root, who: Option<String>, take_lease: bool) -> Result<Ctx> {
    let caller = caller(&root, who.as_deref());
    Ctx::open_as(root, caller, take_lease)
}

/// [`crate::mcp::call_tool`] with the date a `note_append` writes fixed at `today`: the
/// date of its stamps, of `created` in a new note's frontmatter and of the author
/// record. Everything else, the log time included, is as `call_tool` runs it.
///
/// For a test that compares the writes of two roots: the server stamps its local date,
/// so a run that crossed midnight between a write on one root and the same write on
/// the other would see different bytes, checksums and line ids.
pub fn call_tool_on(
    ctx: &mut Ctx,
    name: &str,
    args: &serde_json::Value,
    today: NoteDate,
) -> Result<serde_json::Value> {
    use crate::mcp::tools::{dispatch, note_append};
    use crate::mcp::{ToolName, call_with, support::to_value};
    call_with(ctx, name, args, |ctx, call| match call.tool {
        ToolName::NoteAppend => to_value(&note_append::run_at(
            ctx,
            call,
            crate::util::now_unix(),
            today,
        )?),
        _ => dispatch(ctx, call),
    })
}

/// Creates the vault directory `dir` as a person makes one by hand: a plain directory,
/// not a git working tree, open to others to read (mode 0755 on Unix) whatever the
/// umask. A private empty vault is what a writer killed before `git init` leaves, and
/// the next write makes it a repository (`create_vault` in `vault::append`).
fn create_test_vault(dir: &Path) {
    std::fs::create_dir_all(dir).expect("create the test vault");
    #[cfg(unix)]
    std::fs::set_permissions(
        dir,
        <std::fs::Permissions as std::os::unix::fs::PermissionsExt>::from_mode(0o755),
    )
    .expect("open the test vault to others");
}

/// A root in a directory the test owns.
#[derive(Debug)]
pub struct TestRoot {
    pub root: Root,
    /// The vault [`TestRoot::write_note`] writes into and [`TestRoot::vault`] names.
    vault: VaultId,
}

impl TestRoot {
    /// Creates `dir` and a root in it that tracks `HEAD` of each given repository under
    /// the given id. Its config starts with [`CONFIG_HEAD`]: [`PRINCIPAL`] is its one
    /// person and [`AGENT`] that person's agent.
    ///
    /// The vault of the root is `person/alex`, the vault a write by [`PRINCIPAL`] or by
    /// [`AGENT`] acting for that person goes to when it names none (contract 7.3). It
    /// is created as a plain directory, so no write has to create it with `git init`.
    /// `vaults/org` is created too, empty.
    pub fn new(dir: impl AsRef<Path>, repos: &[(&str, &TestRepo)]) -> TestRoot {
        let mut config = CONFIG_HEAD.to_string();
        for (id, repo) in repos {
            config.push_str(&format!(
                "\n[[repo]]\nurl = {:?}\nid = {id:?}\nrefs = [\"HEAD\"]\n",
                repo.url()
            ));
        }
        TestRoot::with_config(dir, &config).in_vault(&format!("person/{PRINCIPAL}"))
    }

    /// Creates `dir`, writes `config` as its `exograph.toml`, creates an empty
    /// `vaults/org/` and opens the root. The vault of the root is `org` until
    /// [`TestRoot::in_vault`] names another.
    pub fn with_config(dir: impl AsRef<Path>, config: &str) -> TestRoot {
        let dir = dir.as_ref();
        std::fs::create_dir_all(dir).expect("create the test root");
        std::fs::write(dir.join("exograph.toml"), config).expect("write exograph.toml");
        let root = Root::open(dir).expect("open the test root");
        create_test_vault(&root.vault_dir());
        let vault = root.vault_id();
        TestRoot { root, vault }
    }

    /// Makes `id` (`org`, `person/alex`, `team/platform`, ...) the vault of the root:
    /// [`TestRoot::write_note`] writes there and [`TestRoot::vault`] names it. Its
    /// directory is created, as a plain directory and not a git working tree.
    pub fn in_vault(mut self, id: &str) -> TestRoot {
        let vault = VaultId::parse(id).expect("a vault id");
        let dir = self
            .root
            .vault_dir_of(&vault)
            .expect("the root holds this vault");
        create_test_vault(&dir);
        self.vault = vault;
        self
    }

    /// The root narrowed to its vault ([`Root::for_vault`]): its `vault_dir()`,
    /// `vault_id()`, `authors_dir()` and `writes_dir()` are those of the vault
    /// [`TestRoot::write_note`] writes into. `self.root` is the root as a server opens
    /// it, and those paths of it name `vaults/org`.
    pub fn vault(&self) -> Root {
        self.root
            .for_vault(&self.vault)
            .expect("the root holds its test vault")
    }

    /// The caller `who` names on this root ([`caller`]).
    pub fn caller(&self, who: Option<&str>) -> Option<Caller> {
        caller(&self.root, who)
    }

    /// Takes the indexer lease of the root. Panics when it stays held ([`wait_for_lease`]).
    pub fn lease(&self) -> Lease {
        wait_for_lease(&self.root)
    }

    /// Writes a file into the vault of the root ([`TestRoot::vault`]), creating its
    /// directories.
    pub fn write_note(&self, rel: &str, content: &str) -> &Self {
        let path = self.vault().vault_dir().join(rel);
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent).expect("create the note's directories");
        }
        std::fs::write(&path, content).expect("write a note");
        self
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::access::VaultKind;

    #[test]
    fn a_test_root_opens_with_its_repositories() {
        let tmp = tempfile::tempdir().unwrap();
        let repo = TestRepo::init(tmp.path().join("up"));
        let t = TestRoot::new(tmp.path().join("root"), &[("example.test/a/b", &repo)]);
        assert_eq!(t.root.config.principal, PRINCIPAL);
        assert!(t.root.config.people.contains_key(PRINCIPAL));
        assert_eq!(
            t.root.config.agents[AGENT].owner.to_string(),
            format!("person:{PRINCIPAL}")
        );
        assert_eq!(t.root.config.repos[0].id, "example.test/a/b");
        assert_eq!(t.root.config.repos[0].url, repo.url());
        assert!(t.root.vault_dir().is_dir(), "vaults/org");
        assert_eq!(t.vault().vault_id().to_string(), "person/alex");
        assert!(t.vault().vault_dir().is_dir());
        assert!(
            !t.vault().vault_dir().join(".git").exists(),
            "a plain directory"
        );
        t.write_note("projects/pricing.md", "# Pricing\n");
        assert!(
            t.root
                .dir()
                .join("vaults/person/alex/projects/pricing.md")
                .is_file()
        );
        let _lease = t.lease();
    }

    /// The kit's vault is the one a write without `vault` goes to, for both callers a
    /// test names by one word.
    #[test]
    fn the_test_vault_is_the_default_write_vault_of_the_kits_callers() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let person = t.caller(Some(PRINCIPAL)).unwrap();
        assert_eq!(person.chain.to_string(), "person:alex");
        let agent = t.caller(Some(AGENT)).unwrap();
        assert_eq!(agent.chain.to_string(), "person:alex > agent:test-agent");
        for caller in [&person, &agent] {
            assert_eq!(
                crate::access::default_write_vault(&caller.chain),
                t.vault().vault_id()
            );
        }
        assert_eq!(t.caller(None), None);
        assert_eq!(t.caller(Some("ghost")), None, "not listed under [agents]");

        let ctx = open(t.root.clone(), Some(AGENT.to_string()), false).unwrap();
        assert_eq!(ctx.caller, Some(agent));
        assert!(ctx.may_write());
        let ctx = open(t.root.clone(), None, false).unwrap();
        assert_eq!(ctx.caller, None);
        assert!(ctx.vaults().is_empty(), "no caller reads no notes");
    }

    #[test]
    fn a_root_with_its_own_config_writes_into_org_until_told_otherwise() {
        let tmp = tempfile::tempdir().unwrap();
        let config = format!("{CONFIG_HEAD}\n[people.bob]\nteams = [\"platform\"]\n");
        let t = TestRoot::with_config(tmp.path().join("root"), &config);
        assert_eq!(t.vault().vault_id(), VaultId::org());
        t.write_note("handbook.md", "# Handbook\n");
        assert!(t.root.dir().join("vaults/org/handbook.md").is_file());
        assert_eq!(
            t.caller(Some("bob")).unwrap().chain.to_string(),
            "person:bob",
            "a name under [people] is that person"
        );

        let t = t.in_vault("team/platform");
        assert_eq!(
            t.vault().vault_id(),
            VaultId::unchecked(VaultKind::Team, "platform")
        );
        t.write_note("runbook.md", "# Runbook\n");
        assert!(
            t.root
                .dir()
                .join("vaults/team/platform/runbook.md")
                .is_file()
        );
    }
}
