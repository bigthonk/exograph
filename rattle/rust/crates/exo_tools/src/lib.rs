//! exo_tools: the eight tools of the contract over the indexes of the sibling crates,
//! behind `exo_cli`'s seam, and `sync`, which writes those indexes.
//!
//! | File | Holds |
//! |---|---|
//! | `store.rs` | where the index lives on disk; a repository opened for reading |
//! | `sync.rs` | [`sync::sync`]: mirrors and vaults to index files |
//! | `remote.rs` | what the remotes were last seen at (`lag_seconds`), and asking them |
//! | `commits.rs` | the git commits of hosted writes, and the end of writing at a stop |
//! | `indexer.rs` | the background work of a server: the lease, polls, passes |
//! | `notes.rs` | the notes of a session: the index and the bytes it is bound to |
//! | `call.rs`, `support.rs`, `cursor.rs`, `err.rs`, `out.rs` | what the tools share |
//! | `readset.rs` | the read set of a session |
//! | `noteline.rs` | an observation line as `read` and `search` serve it |
//! | `drift.rs` | whether the code an anchor pins is still what the head has |
//! | `localtime.rs` | the server's local date (TZif and POSIX TZ rules), for a stamp |
//! | `status.rs` ... `note_append.rs` | one tool each |
//!
//! See `NOTES.md`.

// Style the conventions ask for (indices, plain `match`, no `if let` chains) and
// clippy would rewrite.
#![allow(clippy::collapsible_if)]
#![allow(clippy::manual_map)]
#![allow(clippy::needless_range_loop)]
#![allow(clippy::question_mark)]
#![allow(clippy::too_many_arguments)]

pub mod activity;
pub mod call;
mod capture;
pub mod cases;
pub mod commits;
pub mod cursor;
pub mod drift;
pub mod err;
pub mod graph;
pub mod history;
pub mod indexer;
pub mod links;
pub mod localtime;
pub mod map;
pub mod note_append;
pub mod noteline;
pub mod notes;
pub mod out;
pub mod read;
pub mod readset;
pub mod remote;
pub mod review;
pub mod search;
pub mod status;
pub mod store;
pub mod support;
pub mod symbol;
pub mod sync;
pub mod triage;

use std::path::Path;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::SystemTime;

use exo_access::{Caller, Reach};
use exo_config::Config;
use exo_json::Map;
use exo_mcp::{CallContext, ToolError, ToolResult};

use crate::call::Call;
use crate::drift::DriftCache;
use crate::err::Result;
use crate::notes::NotesState;
use crate::readset::SessionReads;
use crate::store::{RepoView, Views};

/// What one call works with: the root, the caller, and what the session keeps.
pub struct Ctx<'a> {
    pub root_dir: &'a Path,
    pub config: &'a Config,
    pub caller: Option<&'a Caller>,
    /// The client's reported name and version, when it gave one.
    pub client: Option<String>,
    /// `indexer` or `reader`.
    pub role: &'static str,
    pub views: &'a mut Views,
    pub notes: &'a mut NotesState,
    /// The anchors the session has checked for drift.
    pub drift: &'a mut DriftCache,
    /// What the session was served before this call.
    pub reads: &'a mut SessionReads,
    /// Twelve hex digits chosen when the session opened.
    pub session: &'a str,
    pub session_started: i64,
    /// Writes of this session that landed.
    pub writes: &'a mut u32,
    /// What the session's writes share: how far each vault's write log was read.
    pub root_state: &'a exo_write::store::RootState,
    /// In hosted mode, what the server commits; `None` when it commits nothing.
    pub pending: Option<&'a commits::Pending>,
    /// Why the `exograph.toml` on disk is not in force, when the server goes on with
    /// the last good one and the session may say so.
    pub config_error: Option<&'a str>,
}

impl<'a> Ctx<'a> {
    /// The view of a configured repository.
    pub fn repo(&mut self, repo_id: &str) -> Result<&mut RepoView> {
        self.views.repo(self.root_dir, self.config, repo_id)
    }

    /// What the caller may read and write; nothing for a session without a caller or
    /// with a chain the organisation does not accept.
    pub fn reach(&self) -> Reach {
        match self.caller {
            Some(caller) => exo_access::reach(&self.config.org, &caller.chain).unwrap_or_default(),
            None => Reach::default(),
        }
    }

    /// The vaults the caller may read, as text, sorted.
    pub fn readable_vaults(&self) -> Vec<String> {
        exo_cli::status::readable_vaults(self.config, self.caller)
    }

    /// The configured repository ids, as `Snapshot::bind` takes them.
    pub fn repo_ids(&self) -> Vec<&'a str> {
        let mut ids = Vec::with_capacity(self.config.repos.len());
        for repo in &self.config.repos {
            ids.push(repo.id.as_str());
        }
        ids
    }
}

/// Opens the tools of a session: what `exo_cli::run_process` takes. While a server
/// runs, it holds the server's background work ([`indexer::start`]), which the
/// sessions it opens ask for their role, and while an HTTP server runs, what its
/// sessions share to write and commit ([`commits::Hosting`]).
#[derive(Clone, Default)]
pub struct Source {
    git: Option<&'static dyn exo_fetch::Git>,
    /// With it, when this process started, as far as the source knows.
    vault_git: Option<(commits::VaultGit, SystemTime)>,
    /// Every session it opens writes through this one gate.
    root_state: Arc<exo_write::store::RootState>,
    hosting: Arc<Mutex<Option<Arc<commits::Hosting>>>>,
    serving: Arc<Mutex<Option<Arc<indexer::Background>>>>,
}

impl Source {
    pub fn new() -> Source {
        Source::default()
    }

    /// Use system Git for both sync and the server's remote checks.
    pub fn with_git(mut self, git: &'static dyn exo_fetch::Git) -> Source {
        self.git = Some(git);
        self
    }

    /// The same source, committing hosted writes with `git`. Without it an HTTP server
    /// commits nothing. A program calls this before it starts anything: a vault's git
    /// lock older than this call is a stale one ([`commits::remove_stale_index_locks`]).
    pub fn with_vault_git(mut self, git: commits::VaultGit) -> Source {
        self.vault_git = Some((git, SystemTime::now()));
        self
    }

    fn hosting(&self) -> MutexGuard<'_, Option<Arc<commits::Hosting>>> {
        match self.hosting.lock() {
            Ok(guard) => guard,
            Err(poisoned) => poisoned.into_inner(),
        }
    }

    fn running(&self) -> Option<Arc<indexer::Background>> {
        match self.serving.lock() {
            Ok(guard) => guard.clone(),
            Err(poisoned) => poisoned.into_inner().clone(),
        }
    }

    fn replace(&self, with: Option<Arc<indexer::Background>>) -> Option<Arc<indexer::Background>> {
        let mut guard = match self.serving.lock() {
            Ok(guard) => guard,
            Err(poisoned) => poisoned.into_inner(),
        };
        core::mem::replace(&mut *guard, with)
    }
}

/// The tools of one session.
pub struct Tools {
    views: Views,
    notes: NotesState,
    drift: DriftCache,
    reads: SessionReads,
    session: String,
    session_started: i64,
    writes: u32,
    root_state: Arc<exo_write::store::RootState>,
    pending: Option<Arc<commits::Pending>>,
    /// The background work of the server this session belongs to; `None` for a
    /// one-shot command, which is a reader.
    background: Option<Arc<indexer::Background>>,
    /// What the next call reports as `server.config_error` ([`Tools::refused_config`]).
    config_error: Option<String>,
}

fn session_id() -> String {
    let mut random = exo_access::OsRandom;
    match exo_write::fsio::random_hex(&mut random, 6) {
        Ok(hex) => hex,
        // No random source: the clock and the process id still tell sessions apart.
        Err(_) => {
            let nanos = match std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH) {
                Ok(d) => d.as_nanos(),
                Err(_) => 0,
            };
            let mut seed = nanos.to_le_bytes().to_vec();
            seed.extend_from_slice(&std::process::id().to_le_bytes());
            exo_hash::sha256_hex_prefix(&seed, 12)
        }
    }
}

impl Default for Tools {
    fn default() -> Tools {
        Tools::new()
    }
}

impl Tools {
    pub fn new() -> Tools {
        Tools {
            views: Views::new(),
            notes: NotesState::new(),
            drift: DriftCache::new(),
            reads: SessionReads::new(),
            session: session_id(),
            session_started: store::now_unix(),
            writes: 0,
            root_state: Arc::new(exo_write::store::RootState::new()),
            pending: None,
            background: None,
            config_error: None,
        }
    }

    /// How many repositories this session has open.
    #[cfg(test)]
    pub(crate) fn open_repos(&self) -> usize {
        self.views.open_repos()
    }

    /// Says why the `exograph.toml` on disk is not in force, for the calls from now
    /// on: `status` reports it as `server.config_error`. `None` when it is in force.
    pub fn refused_config(&mut self, why: Option<&str>) {
        self.config_error = why.map(str::to_string);
    }

    /// The tools of a session of a server whose background work is `background`.
    pub fn serving(background: Option<Arc<indexer::Background>>) -> Tools {
        let mut tools = Tools::new();
        tools.background = background;
        tools
    }

    /// The same tools as a session of the HTTP server that `hosting` belongs to.
    pub fn hosted(mut self, hosting: &commits::Hosting) -> Tools {
        self.root_state = hosting.root_state.clone();
        self.pending = hosting.pending.clone();
        self
    }

    /// `indexer` while this process holds the indexer lease, else `reader`.
    pub fn role(&self) -> &'static str {
        match &self.background {
            Some(background) if background.is_indexer() => "indexer",
            _ => "reader",
        }
    }

    /// The read set of the session so far.
    pub fn read_set(&self) -> &exo_write::types::ReadSet {
        &self.reads.read_set
    }

    /// Runs one validated call: the tool, then the sort and the 256 KiB cut, then the
    /// read set, which records what was served after the cut.
    pub fn run(
        &mut self,
        name: &str,
        args: &Map,
        given: &Map,
        caller: Option<&Caller>,
        client: Option<String>,
        root_dir: &Path,
        config: &Config,
    ) -> Option<ToolResult> {
        let call = Call {
            tool: name,
            args,
            given,
        };
        let role = self.role();
        // A repository the config stopped listing is closed: its files may be deleted.
        self.views.keep_listed(config);
        let mut ctx = Ctx {
            root_dir,
            config,
            caller,
            client,
            role,
            views: &mut self.views,
            notes: &mut self.notes,
            drift: &mut self.drift,
            reads: &mut self.reads,
            session: &self.session,
            session_started: self.session_started,
            writes: &mut self.writes,
            root_state: &self.root_state,
            pending: self.pending.as_deref(),
            config_error: self.config_error.as_deref(),
        };
        // Only the UI router invokes these jobs. They share the session's caller,
        // reads and writer, but they are not announced or dispatched as MCP tools.
        let result = match name {
            "graph" => return Some(graph::answer(&mut ctx, args)),
            "activity" => return Some(activity::answer(&mut ctx, args)),
            "review" => return Some(review::answer(&mut ctx, args)),
            "cases" => return Some(cases::answer(&mut ctx, args)),
            "cases/reviews" | "cases/review" => {
                let mut result = cases::reviews::answer(&ctx, args, name == "cases/review");
                if let Ok(body) = &mut result {
                    body.sort_all_keys();
                }
                return Some(result);
            }
            "review/draft" | "review/accept" | "review/correct" | "review/dismiss" => {
                return Some(triage::answer(&mut ctx, name, args));
            }
            "status" => status::run(&mut ctx, &call),
            "read" => read::run(&mut ctx, &call),
            "symbol" => symbol::run(&mut ctx, &call),
            "map" => map::run(&mut ctx, &call),
            "history" => history::run(&mut ctx, &call),
            "links" => links::run(&mut ctx, &call),
            "search" => search::run(&mut ctx, &call),
            "note_append" => note_append::run(&mut ctx, &call),
            _ => return None,
        };
        let mut answer = match result {
            Ok(answer) => answer,
            Err(e) => return Some(Err(e)),
        };
        answer.sort_all_keys();
        if let Err(size) = exo_cli::fit::fit_or_size(&mut answer) {
            return Some(Err(ToolError::invalid(
                "arguments",
                &format!(
                    "the answer is {size} bytes of JSON even with its text and lists cut, more than the {} an answer holds; ask for less: a narrower range, a smaller limit, or verbosity concise",
                    exo_cli::fit::ANSWER_MAX_BYTES
                ),
            )));
        }
        self.reads.record(name, &answer);
        Some(Ok(answer))
    }
}

impl exo_cli::ToolSet for Tools {
    fn call(
        &mut self,
        name: &str,
        args: &Map,
        caller: Option<&Caller>,
        context: &CallContext<'_>,
        session: &exo_cli::SessionInfo<'_>,
    ) -> Option<ToolResult> {
        let client = match context.client {
            Some(client) => client.harness(),
            None => None,
        };
        self.refused_config(session.config_error);
        self.run(
            name,
            args,
            context.given,
            caller,
            client,
            session.root_dir,
            session.config,
        )
    }

    fn session_id(&self) -> Option<&str> {
        Some(&self.session)
    }

    fn role(&self) -> &'static str {
        Tools::role(self)
    }
}

impl exo_cli::ToolSource for Source {
    type Set = Tools;

    fn open(&self, _root_dir: &Path, _config: &Config) -> Tools {
        let mut tools = Tools::serving(self.running());
        tools.root_state = self.root_state.clone();
        let hosting = self.hosting().clone();
        match hosting {
            Some(hosting) => tools.hosted(&hosting),
            None => tools,
        }
    }

    fn end_writes(&self, root_dir: &Path, config: &Config) {
        commits::end_writes(
            root_dir,
            &config.write_config(),
            &self.root_state,
            commits::WRITE_GRACE,
            indexer::log_stderr,
        );
    }

    /// Starts committing hosted writes ([`commits::start`]).
    fn start_hosting(&self, root_dir: &Path, config: &Config) {
        let started = Arc::new(commits::start(
            root_dir,
            config,
            self.vault_git,
            indexer::log_stderr,
        ));
        let earlier = self.hosting().replace(started);
        if let Some(earlier) = earlier {
            earlier.stop(commits::WRITE_GRACE);
        }
    }

    /// Ends writing and commits once more ([`commits::Hosting::stop`]).
    /// The closed gate stays, so a session opened after this cannot write either.
    fn stop_hosting(&self) {
        let running = self.hosting().clone();
        if let Some(running) = running {
            running.stop(commits::WRITE_GRACE);
        }
    }

    /// Takes the indexer lease when it is free and starts the indexer thread
    /// ([`indexer::start`]), which follows `follow` as the server's sessions do.
    fn start_serving(&self, root_dir: &Path, config: &Config, follow: &Arc<exo_cli::Follow>) {
        let started = indexer::start_with(
            root_dir,
            config,
            sync::Fetcher::with_git(self.git),
            follow.clone(),
        );
        if let Some(earlier) = self.replace(Some(started)) {
            earlier.stop(indexer::SHUTDOWN_GRACE);
        }
    }

    /// Stops the indexer thread, giving a running pass [`indexer::SHUTDOWN_GRACE`].
    fn stop_serving(&self) {
        if let Some(running) = self.replace(None) {
            running.stop(indexer::SHUTDOWN_GRACE);
        }
    }

    /// Indexes the root (`repo` limits the run to one repository), cloning and fetching
    /// mirrors first when `fetch` is asked for. A repository whose URL this build cannot
    /// fetch from is indexed as it is, and its note follows the report. An error carries
    /// the bare message the reference prints.
    fn sync(
        &self,
        root_dir: &Path,
        config: &Config,
        fetch: bool,
        repo: Option<&str>,
    ) -> Option<core::result::Result<exo_cli::SyncDone, ToolError>> {
        let options = SyncOptions {
            repo: repo.map(str::to_string),
            fetch,
        };
        let report = match sync::sync_with(
            root_dir,
            config,
            &options,
            sync::Fetcher::with_git(self.git),
        ) {
            Ok(report) => report,
            Err(e) => return Some(Err(ToolError::new(&e.code, &sync::failure_text(&e)))),
        };
        let mut notes = Vec::new();
        for r in &report.repos {
            if let Some(note) = &r.unfetched {
                notes.push(note.clone());
            }
        }
        Some(Ok(exo_cli::SyncDone {
            report: report.to_json(),
            notes,
        }))
    }

    /// Asks the remote as a sync would fetch from it: with system git when the source
    /// has it, else over HTTP in process.
    fn remote_refs(
        &self,
        url: &str,
        names: &[&str],
    ) -> Option<core::result::Result<exo_cli::RemoteRefs, String>> {
        let mut fetcher = sync::Fetcher::with_git(self.git);
        match remote::asked(&mut fetcher, url, names) {
            Ok(Some(answer)) => Some(Ok(answer)),
            Ok(None) => Some(Err(NO_TRANSPORT.to_string())),
            Err(e) => Some(Err(e)),
        }
    }
}

/// What a remote is said to answer when this build cannot ask one at such a URL (a
/// local path, ssh), which only a build without system git meets.
pub const NO_TRANSPORT: &str = "this build of exograph asks a remote over http and https only";

pub use sync::{SyncOptions, SyncReport, default_root};

#[cfg(test)]
mod testkit;
#[cfg(test)]
mod tests;
