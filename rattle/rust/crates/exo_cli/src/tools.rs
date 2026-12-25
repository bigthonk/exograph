//! The tools of a session, and the seam the crate that implements them plugs into.
//!
//! `exo_mcp` validates a call and asks an [`exo_mcp::Tools`] to run it. This module's
//! [`SessionTools`] is that value for every session of this program. It does what
//! `exo_mcp` leaves to the binary (the 256 KiB cut of an answer, taking the root's path
//! out of an error) and hands the call itself to a [`ToolSet`]:
//!
//! - a set that answers gives the answer;
//! - a set that answers `None` for `status` gets this crate's own [`crate::status`];
//! - a set that answers `None` for any other tool gets [`not_built`].
//!
//! [`NoTools`] answers `None` for everything: it is what `src/main.rs` runs with today.
//! The crate that implements the eight tools writes a [`ToolSource`] and its own
//! three-line `main` calling [`crate::run_process`]; nothing here changes.

use std::path::{Path, PathBuf};
use std::sync::Arc;

use exo_access::Caller;
use exo_config::Config;
use exo_json::{Map, Value};
use exo_mcp::{CallContext, Catalog, ToolError, ToolResult, Tools};

use crate::fit;
use crate::follow::Follow;
use crate::status;

/// What a [`ToolSet`] is told about the session a call belongs to.
#[derive(Clone, Copy, Debug)]
pub struct SessionInfo<'a> {
    /// The root, absolute.
    pub root_dir: &'a Path,
    /// The config in force for this call. MCP sessions keep the opening settings
    /// with the current `[[repo]]` list ([`crate::follow`]). For MCP over HTTP,
    /// people, agents and organisation come from this request`s credential check.
    pub config: &'a Config,
    /// Why the `exograph.toml` on disk is not in force, when the server goes on with the
    /// last good one and this session may say so: what `status` reports as
    /// `server.config_error`.
    pub config_error: Option<&'a str>,
}

/// The tools of one session, behind the seam. One value serves one session and may
/// keep what a session keeps between calls (the read set, the write count).
pub trait ToolSet: Send + 'static {
    /// Runs a tool or Inspector route, returning `None` for unsupported names.
    /// The eight MCP tools receive validated arguments with defaults applied.
    /// Inspector aggregates (graph, activity, review) and review/* actions
    /// validate their own arguments and handle their own answer size and ordering.
    /// Must not panic.
    fn call(
        &mut self,
        name: &str,
        args: &Map,
        caller: Option<&Caller>,
        context: &CallContext<'_>,
        session: &SessionInfo<'_>,
    ) -> Option<ToolResult>;

    /// Identifier from the write log, shared by calls of the same session.
    fn session_id(&self) -> Option<&str> {
        None
    }

    /// `indexer` when this process keeps the index current, else `reader`: what
    /// `status` reports as `server.role`.
    fn role(&self) -> &'static str {
        "reader"
    }
}

/// Opens a [`ToolSet`] for each session: one for a stdio server or a `call`, one per
/// MCP session over HTTP.
pub trait ToolSource: Send + Sync + 'static {
    type Set: ToolSet;

    fn open(&self, root_dir: &Path, config: &Config) -> Self::Set;

    /// No write of the sessions it opened may begin after this, and one under way is
    /// waited for a moment. A stdio server that gave up waiting for its call asks for it
    /// before the process ends; over HTTP, [`ToolSource::stop_hosting`] does as much.
    /// Nothing to do by default.
    fn end_writes(&self, _root_dir: &Path, _config: &Config) {}

    /// `exograph sync` for a root already opened: `fetch` is false under
    /// `--no-fetch`, `repo` is `--repo`. `None` (the default) for a source that does not
    /// index: the command is then refused as not built. `Some(Err(e))` is a failure that
    /// stops the whole run (printed as `exograph: <message>`, exit 1); `Some(Ok(done))`
    /// prints `done.notes` to standard error, then the report, and exits 0 when the
    /// report's `ok` is true, else 1.
    fn sync(
        &self,
        _root_dir: &Path,
        _config: &Config,
        _fetch: bool,
        _repo: Option<&str>,
    ) -> Option<Result<SyncDone, ToolError>> {
        None
    }

    /// Asks the remote at `url` about `names`, each a ref as `exograph.toml` writes
    /// one (`HEAD`, `main`, `refs/tags/v1`): `exograph repo add` warns about a remote
    /// that does not answer and a ref that is not there. It asks as the next sync will
    /// fetch. `None` (the default) for a source that asks no remote; `Some(Err(why))`
    /// when the remote did not answer.
    fn remote_refs(&self, _url: &str, _names: &[&str]) -> Option<Result<RemoteRefs, String>> {
        None
    }

    /// `exograph serve` (stdio or HTTP) starts on `root_dir`, before it opens its first
    /// session: a source that indexes takes the indexer lease here when no other
    /// process holds it, so that the sessions it opens next report the role, and keeps
    /// the index current in the background from then on. Nothing for a source that does
    /// not index (the default). [`ToolSource::stop_serving`] follows when the server
    /// ends. `exograph call` calls neither: a one-shot command never indexes.
    ///
    /// `follow` is the `[[repo]]` list of this server process, which its sessions follow
    /// too: the background work reads `exograph.toml` through it, so that all of them
    /// take one list.
    fn start_serving(&self, _root_dir: &Path, _config: &Config, _follow: &Arc<Follow>) {}

    /// The server that [`ToolSource::start_serving`] started is over: background work
    /// stops (a pass under way gets a moment to finish) and the lease is given back.
    fn stop_serving(&self) {}

    /// `exograph serve --http` starts on `root_dir`, after [`ToolSource::start_serving`]
    /// and before any session opens: a source that writes commits what its sessions
    /// write from here on (contract 7.7). Nothing by default, and never called over
    /// stdio, where the vault is the owner's to commit.
    fn start_hosting(&self, _root_dir: &Path, _config: &Config) {}

    /// The HTTP server has waited for its calls and is about to end, before
    /// [`ToolSource::stop_serving`]: a call that still runs may begin no write from here
    /// on, and what was written is committed. The server's log says so to the operator
    /// (`exo_mcp`'s `Hosted::shutdown`), so a source that writes must do it.
    fn stop_hosting(&self) {}
}

/// What a remote said of the refs it was asked about ([`ToolSource::remote_refs`]).
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RemoteRefs {
    /// For each name asked about, in order: whether the remote has a ref it names, by
    /// the rule a sync resolves a configured ref with.
    pub has: Vec<bool>,
    /// The branch the remote's `HEAD` names, in full (`refs/heads/main`), when it says.
    pub default_branch: Option<String>,
}

/// What a [`ToolSource::sync`] that ran gives back.
#[derive(Clone, Debug, PartialEq)]
pub struct SyncDone {
    /// The report, an object with a boolean `ok` member.
    pub report: Value,
    /// Lines for standard error, each printed as `exograph: <line>`.
    pub notes: Vec<String>,
}

/// No tools: `status` is answered by this crate, the other seven are [`not_built`].
#[derive(Clone, Copy, Debug, Default)]
pub struct NoTools;

impl ToolSet for NoTools {
    fn call(
        &mut self,
        _name: &str,
        _args: &Map,
        _caller: Option<&Caller>,
        _context: &CallContext<'_>,
        _session: &SessionInfo<'_>,
    ) -> Option<ToolResult> {
        None
    }
}

impl ToolSource for NoTools {
    type Set = NoTools;

    fn open(&self, _root_dir: &Path, _config: &Config) -> NoTools {
        NoTools
    }
}

/// The refusal for a tool no [`ToolSet`] answered: code `refused`, with
/// `"not_built": true` and the tool's name under `"tool"`, so that a client can tell it
/// from a refusal of the contract.
pub fn not_built(name: &str) -> ToolError {
    ToolError::refused(&format!(
        "the {name} tool is not built into this exograph binary yet: this build answers status and nothing else"
    ))
    .with("not_built", Value::Bool(true))
    .with("tool", Value::from(name))
}

/// A failure of one of the lower crates, as a tool's error: the same code and text.
pub fn tool_error(e: &exo_access::Error) -> ToolError {
    match e {
        exo_access::Error::InvalidArgument { field, message } => ToolError::invalid(field, message),
        other => ToolError::new(other.code(), &other.to_string()),
    }
}

/// The texts the root's directory is known by, longest first: as given and as the
/// file system resolves it, without a trailing separator. An error to a client says
/// `<root>` instead (the reference's `without_root_paths`).
pub fn root_texts(root_dir: &Path) -> Vec<String> {
    let mut texts: Vec<String> = Vec::new();
    let resolved = std::fs::canonicalize(root_dir).ok();
    for path in [resolved, Some(root_dir.to_path_buf())] {
        if let Some(path) = path {
            let lossy = path.to_string_lossy();
            let text = lossy.trim_end_matches(['/', '\\']).to_string();
            if text.len() > 1 && !texts.contains(&text) {
                texts.push(text);
            }
        }
    }
    // Longest first; equal lengths keep their order.
    let mut i = 1;
    while i < texts.len() {
        let mut j = i;
        while j > 0 && texts[j - 1].len() < texts[j].len() {
            texts.swap(j - 1, j);
            j -= 1;
        }
        i += 1;
    }
    texts
}

/// `text` with every occurrence of the root's directory replaced by `<root>`.
pub fn without_root(text: &str, roots: &[String]) -> String {
    let mut out = text.to_string();
    for root in roots {
        if !root.is_empty() {
            out = out.replace(root.as_str(), "<root>");
        }
    }
    out
}

/// A tool's error as a client may see it: wherever its message, or a text member
/// beside it, names the root by its place on this machine, it says `<root>`.
pub fn public_error(error: ToolError, roots: &[String]) -> ToolError {
    let mut extra = Map::new();
    for (key, value) in error.extra.entries() {
        let value = match value {
            Value::String(text) => Value::String(without_root(text, roots)),
            other => other.clone(),
        };
        extra.insert(key.clone(), value);
    }
    ToolError {
        code: error.code,
        message: without_root(&error.message, roots),
        extra,
    }
}

/// What every session of this program gives `exo_mcp`.
pub struct SessionTools<S: ToolSet> {
    catalog: Arc<Catalog>,
    root_dir: PathBuf,
    roots: Vec<String>,
    /// The session's current config and the tools opened for it, or why the
    /// config could not be read.
    open: Result<(Config, S), String>,
    via: Option<&'static str>,
    slots: Option<Arc<crate::api::CallSlots>>,
    /// The `[[repo]]` list of the server this session belongs to, and whether the
    /// session says why a file on disk is not in force. `None` for a one-shot command.
    follow: Option<(Arc<Follow>, bool)>,
}

impl<S: ToolSet> SessionTools<S> {
    /// A session over `root_dir` with `config` already read.
    pub fn new(catalog: Arc<Catalog>, root_dir: &Path, config: Config, set: S) -> SessionTools<S> {
        SessionTools {
            catalog,
            root_dir: root_dir.to_path_buf(),
            roots: root_texts(root_dir),
            via: None,
            slots: None,
            follow: None,
            open: Ok((config, set)),
        }
    }

    /// A session of a root whose config could not be read: every call is answered
    /// with `why`, as `internal`.
    pub fn broken(catalog: Arc<Catalog>, root_dir: &Path, why: &str) -> SessionTools<S> {
        SessionTools {
            catalog,
            root_dir: root_dir.to_path_buf(),
            roots: root_texts(root_dir),
            open: Err(why.to_string()),
            via: None,
            slots: None,
            follow: None,
        }
    }

    pub(crate) fn via(mut self, transport: &'static str) -> Self {
        self.via = Some(transport);
        self
    }

    /// The same session, following the `[[repo]]` list of its server: each call runs on
    /// the list in force then. With `report`, `status` says why a file on disk is not
    /// in force (`server.config_error`). A hosted server does not: it refuses requests
    /// while the file is bad, so a call that runs was let in under a good one.
    pub fn following(mut self, follow: Arc<Follow>, report: bool) -> Self {
        self.follow = Some((follow, report));
        self
    }

    pub(crate) fn with_slots(mut self, slots: Arc<crate::api::CallSlots>) -> Self {
        self.slots = Some(slots);
        self
    }

    pub(crate) fn refresh(&mut self, config: &Config) {
        if let Ok((current, _)) = &mut self.open {
            *current = config.clone();
        }
    }

    /// UI calls share permits with MCP. Aggregates and curation jobs have their own schemas and answer limits.
    pub(crate) fn ui_route(
        &mut self,
        name: &str,
        args: &Map,
        caller: &Caller,
        context: &CallContext<'_>,
        invalid: Option<ToolError>,
    ) -> ToolResult {
        let slots = self.slots.clone();
        let _permit = slots.as_ref().and_then(|s| s.admit_ui(name));
        if invalid.is_none() && exo_mcp::TOOL_NAMES.contains(&name) {
            return exo_mcp::session::run_tool(self, name, args, Some(caller), context);
        }
        let started = std::time::Instant::now();
        let outcome = match invalid {
            Some(error) => Err(error),
            None => self.run(name, args, Some(caller), context),
        }
        .map_err(|e| public_error(e, &self.roots));
        let tool = match name {
            "review/draft" => "read",
            "review/accept" | "review/correct" | "review/dismiss" => "note_append",
            // Ordinary tools arrive here only for a non-object JSON body.
            // They still use a permit and record the failed call.
            _ if exo_mcp::TOOL_NAMES.contains(&name) => {
                self.completed(name, Some(caller), context, &outcome, started.elapsed());
                return outcome;
            }
            _ => return outcome,
        };
        // The review operation records only the underlying note location, even
        // when malformed input contains additional fields.
        let mut location = Map::new();
        for key in ["vault", "note"] {
            if let Some(value) = args.get(key) {
                location.insert(key, value.clone());
            }
        }
        let recorded = CallContext {
            given: &location,
            client: context.client,
            protocol_version: context.protocol_version,
            request_id: context.request_id,
        };
        self.completed(tool, Some(caller), &recorded, &outcome, started.elapsed());
        outcome
    }

    fn run(
        &mut self,
        name: &str,
        args: &Map,
        caller: Option<&Caller>,
        context: &CallContext<'_>,
    ) -> ToolResult {
        let (config, set) = match &mut self.open {
            Ok((config, set)) => (config, set),
            Err(why) => return Err(ToolError::new("internal", why)),
        };
        // Before each call, as the reference's `Ctx::follow_repos`: the list in force
        // now, whatever this session knew before.
        let mut config_error: Option<String> = None;
        if let Some((follow, report)) = &self.follow {
            let looked = follow.refresh(&mut config.repos);
            if *report {
                config_error = looked.refused;
            }
        }
        let session = SessionInfo {
            root_dir: &self.root_dir,
            config,
            config_error: config_error.as_deref(),
        };
        if let Some(outcome) = set.call(name, args, caller, context, &session) {
            return outcome;
        }
        if name != "status" {
            return Err(not_built(name));
        }
        let client = match context.client {
            Some(client) => client.harness(),
            None => None,
        };
        let who = status::Session {
            role: set.role(),
            caller,
            client: client.as_deref(),
            config_error: session.config_error,
        };
        status::run(config, &who, args)
    }
}

impl<S: ToolSet> exo_mcp::http::HostedTools for SessionTools<S> {
    fn refresh_access(&mut self, config: &Config) {
        if let Ok((current, _)) = &mut self.open {
            current.people = config.people.clone();
            current.agents = config.agents.clone();
            current.org = config.org.clone();
        }
    }
}

impl<S: ToolSet> Tools for SessionTools<S> {
    fn with_http_admission(
        &mut self,
        name: &str,
        cancelled: &std::sync::atomic::AtomicBool,
        run: impl FnOnce(&mut Self) -> exo_mcp::Outgoing,
    ) -> Option<exo_mcp::Outgoing> {
        let slots = self.slots.clone();
        let _permit = match &slots {
            Some(slots) => Some(slots.admit_http(name, cancelled)?),
            None => None,
        };
        Some(run(self))
    }

    fn completed(
        &self,
        name: &str,
        caller: Option<&Caller>,
        context: &CallContext<'_>,
        result: &ToolResult,
        elapsed: std::time::Duration,
    ) {
        if let (Some(via), Ok((_, set))) = (self.via, &self.open) {
            if let Some(id) = set.session_id() {
                let client = context.client.and_then(|client| client.harness());
                crate::events::record(
                    &self.root_dir,
                    caller,
                    client.as_deref(),
                    via,
                    id,
                    name,
                    context.given,
                    result,
                    elapsed,
                );
            }
        }
    }

    fn catalog(&self) -> &Catalog {
        &self.catalog
    }

    fn shared_catalog(&self) -> Arc<Catalog> {
        self.catalog.clone()
    }

    fn call(
        &mut self,
        name: &str,
        args: &Map,
        caller: Option<&Caller>,
        context: &CallContext<'_>,
    ) -> ToolResult {
        let mut answer = match self.run(name, args, caller, context) {
            Ok(answer) => answer,
            Err(e) => return Err(public_error(e, &self.roots)),
        };
        // Sorted first: the cut walks the answer in key order, as the reference does.
        answer.sort_all_keys();
        match fit::fit_or_size(&mut answer) {
            Ok(()) => Ok(answer),
            // Nothing left to cut: locations alone fill the cap. Nothing is served.
            Err(size) => Err(ToolError::invalid(
                "arguments",
                &format!(
                    "the answer is {size} bytes of JSON even with its text and lists cut, more than the {} an answer holds; ask for less: a narrower range, a smaller limit, or verbosity concise",
                    fit::ANSWER_MAX_BYTES
                ),
            )),
        }
    }
}
