//! `mcp`: the eight tools (contract section 3), and the server that speaks them over
//! stdio.
//!
//! [`call_tool`] is the one entry point for running a tool. The command line, the tests
//! and the evaluation harness call it directly, with no transport in between; [`serve`]
//! is a thin wrapper that reads calls from an MCP client and hands them to it.
//!
//! What happens to a call, in order:
//!
//! 1. The name is one of the eight ([`ToolName`]), and the arguments are a JSON object.
//! 2. The arguments pass the tool's input schema ([`schema`]) and the rules its
//!    descriptions state ([`rules`]). The first violation is `invalid_argument` with the
//!    field's path. Defaults are filled in.
//! 3. The tool runs ([`tools`], one file each) with a [`support::Call`]. A panic inside
//!    it, for example from a library on odd input, becomes an `internal` error.
//! 4. Every location in the response is added to the session's read-set ([`readset`]),
//!    and the call is counted.
//!
//! | File | Holds |
//! |---|---|
//! | [`types`] | The response shapes of contract 3.2 |
//! | [`schema`] | The tool definitions with `$defs` inlined, and the schema validator |
//! | [`rules`] | "Exactly one of" and per-`op` rules |
//! | [`support`] | The validated call, repository selection, `resolved`, paging, the `map` budget |
//! | [`cursor`] | Opaque cursors that expire when an indexed head moves |
//! | [`events`] | Live activity: each tool call recorded under `index/`, read back live for one viewer (issue 34, M4) |
//! | [`anchor`] | Canonical `code://` anchors: [`crate::vault::anchor`], the one implementation, under this name |
//! | [`readset`] | The read-set collector |
//! | [`views`] | Open index files, reopened when they change |
//! | [`tools`] | The eight tools |
//! | [`server`] | The stdio server and its background indexer |
//! | [`http`] | The hosted server: streamable HTTP behind bearer credentials |
//! | [`api`] | The web UI and its JSON API over the eight tools (`exograph ui`, `serve --http --ui`) |
//! | [`clients`] | Registering the stdio server with the MCP clients on a machine (`exograph init`) |
//!
//! **Status.** The server, validation, the read-set, the helpers and all eight tools
//! are implemented. What each tool guesses, and what it cannot do yet, is recorded
//! under its heading in `docs/ASSUMPTIONS.md`.

pub use crate::vault::anchor;
pub mod api;
pub mod clients;
mod commits;
pub mod cursor;
pub mod events;
pub mod http;
pub mod readset;
pub mod rules;
pub mod schema;
pub mod server;
pub mod support;
pub mod tools;
pub mod types;
pub mod views;

use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::Arc;

use serde_json::Value;

use crate::access::{Caller, Reach, VaultId, default_write_vault, reach};
use crate::error::{Error, Result};
use crate::store::{Lease, Root};
use crate::util::NoteDate;
use types::{ReadSet, Role, Verbosity};

pub use api::local::{UiOptions, serve_ui};
pub use http::serve_http;
pub use schema::{ToolDef, served, tool_defs};
pub use server::serve;
pub use views::Views;

/// The MCP server name (KICKOFF.md, Naming).
pub const SERVER_NAME: &str = "exograph";

/// `docs/contract/tools-v2.json`, as it is: the eight tools (contract 7.6).
pub const TOOLS_V2_JSON: &str = include_str!("../../docs/contract/tools-v2.json");

/// The vaults a caller reads, in text order (contract 7.3): the read reach of the
/// caller's chain, and nothing without a caller or for a chain that reaches nothing.
pub fn readable_vaults(root: &Root, caller: Option<&Caller>) -> Vec<VaultId> {
    let Some(reach) = caller.and_then(|c| reach(&root.config, &c.chain).ok()) else {
        return Vec::new();
    };
    let mut vaults: Vec<VaultId> = reach.read.into_iter().collect();
    vaults.sort_by_key(|v| v.to_string());
    vaults
}

/// The vaults a caller may write to (contract 7.3): its default vault first, when it
/// may write there, then the rest in text order.
pub fn writable_vaults(root: &Root, caller: Option<&Caller>) -> Vec<VaultId> {
    let Some(caller) = caller else {
        return Vec::new();
    };
    let Ok(reach) = reach(&root.config, &caller.chain) else {
        return Vec::new();
    };
    let default = default_write_vault(&caller.chain);
    let mut rest: Vec<VaultId> = reach
        .write
        .iter()
        .filter(|v| **v != default)
        .cloned()
        .collect();
    rest.sort_by_key(|v| v.to_string());
    let mut out = Vec::with_capacity(rest.len() + 1);
    if reach.can_write(&default) {
        out.push(default);
    }
    out.extend(rest);
    out
}

/// The eight tools, in the contract's order. `note_append` is the only write.
pub const TOOL_NAMES: [&str; 8] = [
    "search",
    "read",
    "symbol",
    "map",
    "history",
    "links",
    "note_append",
    "status",
];

/// One of the eight tools.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum ToolName {
    Search,
    Read,
    Symbol,
    Map,
    History,
    Links,
    NoteAppend,
    Status,
}

impl ToolName {
    /// Every tool, in [`TOOL_NAMES`] order.
    pub const ALL: [ToolName; 8] = [
        ToolName::Search,
        ToolName::Read,
        ToolName::Symbol,
        ToolName::Map,
        ToolName::History,
        ToolName::Links,
        ToolName::NoteAppend,
        ToolName::Status,
    ];

    /// The name a client calls the tool by.
    pub const fn name(&self) -> &'static str {
        match self {
            ToolName::Search => "search",
            ToolName::Read => "read",
            ToolName::Symbol => "symbol",
            ToolName::Map => "map",
            ToolName::History => "history",
            ToolName::Links => "links",
            ToolName::NoteAppend => "note_append",
            ToolName::Status => "status",
        }
    }

    /// The tool of a name, or `None` when there is no such tool.
    pub fn parse(name: &str) -> Option<ToolName> {
        ToolName::ALL.into_iter().find(|tool| tool.name() == name)
    }
}

impl std::fmt::Display for ToolName {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self.name())
    }
}

/// A tool's error as a client may see it: wherever its message names the root by its
/// place on this machine, it says `<root>` instead. A client is told which file under
/// the root is meant, and not where the owner keeps the root. Every vault lies under
/// the root, so its path is covered too.
pub fn without_root_paths(root: &Root, error: Error) -> Error {
    let mut replace: Vec<(String, &str)> = Vec::new();
    let mut add = |dir: std::path::PathBuf, name: &'static str| {
        for path in [std::fs::canonicalize(&dir).ok(), Some(dir)]
            .into_iter()
            .flatten()
        {
            let text = path
                .to_string_lossy()
                .trim_end_matches(['/', '\\'])
                .to_string();
            if text.len() > 1 && !replace.iter().any(|(known, _)| *known == text) {
                replace.push((text, name));
            }
        }
    };
    add(root.dir().to_path_buf(), "<root>");
    replace.sort_by_key(|(path, _)| std::cmp::Reverse(path.len()));
    error.without_paths(&replace)
}

/// The harness string of an author record, from what an MCP client reports about
/// itself: its name and version, such as `claude-code 2.1.332` (contract 5.1).
pub fn harness_from_client(client: &rmcp::model::Implementation) -> String {
    let name = client.name.trim();
    let version = client.version.trim();
    if version.is_empty() {
        name.to_string()
    } else {
        format!("{name} {version}")
    }
}

/// One server session: everything a tool call needs besides its arguments.
///
/// A session belongs to one client and one caller. Both are fixed when the process
/// starts; no tool argument can change them (contract sections 1 and 7.4).
pub struct Ctx {
    pub root: Root,
    /// Who is calling (`--as` and `--for`, or `--agent`). Without one, or with a chain
    /// that reaches nothing, the session reads code and no notes, and cannot write.
    /// Ask [`Ctx::reach`] for the vaults it reaches.
    pub caller: Option<Caller>,
    /// Twelve random hex digits: the write-log session (contract 5.2).
    pub session: String,
    /// Unix time the session started.
    pub session_started: i64,
    /// `Indexer` when this process holds the lease, else `Reader`.
    pub role: Role,
    /// The client's reported name and version ([`harness_from_client`]), once known.
    pub client: Option<String>,
    /// Everything served to this session so far, recorded by the server from its own
    /// responses (contract 5.2): [`call_tool`] adds to it after every call that
    /// succeeds, and `note_append` logs it. A tool does not write to it.
    pub read_set: ReadSet,
    /// Number of `note_append` calls that succeeded in this session.
    pub writes: u32,
    /// The index files this session has open. A tool asks it for a repository
    /// (`ctx.views.repo(&ctx.root, id)`) or the catalog (`ctx.views.catalog(&ctx.root)`)
    /// and gets a connection that follows the indexer's writes.
    pub views: Views,
    seen: readset::Seen,
    lease: Option<Arc<Lease>>,
    /// Over HTTP, the state of the hosted commits (contract 7.7), which `status`
    /// reports; set for each call. `None` over stdio, which never commits.
    pub(crate) commits: Option<Arc<commits::Pending>>,
}

impl Ctx {
    /// Starts a session on `root` for `caller`. The caller is not checked here: a
    /// server that must refuse a chain that reaches nothing checks it with
    /// [`crate::access::reach`] before it opens the session.
    ///
    /// With `take_lease`, tries to become the root's indexer; when another process
    /// already is, this session is a reader, which is not an error. A one-shot command
    /// passes `false` so that it never takes the lease away from a server.
    pub fn open_as(root: Root, caller: Option<Caller>, take_lease: bool) -> Result<Ctx> {
        let lease = if take_lease {
            Lease::try_acquire(&root)?.map(Arc::new)
        } else {
            None
        };
        Ok(Ctx {
            role: if lease.is_some() {
                Role::Indexer
            } else {
                Role::Reader
            },
            root,
            caller,
            session: crate::util::random_session_id(),
            session_started: crate::util::now_unix(),
            client: None,
            read_set: ReadSet::default(),
            writes: 0,
            views: Views::new(),
            seen: readset::Seen::default(),
            lease,
            commits: None,
        })
    }

    /// True when this session holds the indexer lease.
    pub fn is_indexer(&self) -> bool {
        self.lease.is_some()
    }

    /// The indexer lease, when this session holds it: the proof the functions of
    /// [`crate::store::indexer`] ask for.
    pub fn lease(&self) -> Option<&Lease> {
        self.lease.as_deref()
    }

    /// The lease as the server's indexer thread holds it, beside the session.
    pub(crate) fn shared_lease(&self) -> Option<Arc<Lease>> {
        self.lease.clone()
    }

    /// Makes this session the indexer: a reader took the lease after the process that
    /// held it went away.
    /// Makes this session a reader again: its lease no longer names the lock file,
    /// because `index/` was deleted under it.
    pub(crate) fn give_up_lease(&mut self) {
        self.lease = None;
        self.role = Role::Reader;
    }

    pub(crate) fn adopt_lease(&mut self, lease: Arc<Lease>) {
        self.lease = Some(lease);
        self.role = Role::Indexer;
    }

    /// The vaults this session's caller reaches. `refused` when there is no caller or
    /// its chain reaches nothing.
    pub fn reach(&self) -> Result<Reach> {
        match &self.caller {
            Some(caller) => reach(&self.root.config, &caller.chain),
            None => Err(Error::refused("this session has no caller")),
        }
    }

    /// True when the caller may write to the vault a `note_append` without `vault`
    /// writes to: the chain's own private vault (contract 7.3).
    pub fn may_write(&self) -> bool {
        let Some(caller) = &self.caller else {
            return false;
        };
        let default = default_write_vault(&caller.chain);
        self.root.for_vault(&default).is_some()
            && self.reach().is_ok_and(|reach| reach.can_write(&default))
    }

    /// The vaults this session reads, in text order ([`readable_vaults`]).
    pub fn vaults(&self) -> Vec<VaultId> {
        readable_vaults(&self.root, self.caller.as_ref())
    }

    /// [`Ctx::vaults`], as the vault module takes them.
    pub fn reachable(&self) -> crate::vault::Vaults {
        crate::vault::Vaults::Only(self.vaults())
    }

    /// Takes over the `[[repo]]` list in force ([`Root::refresh_repos`]) before a call,
    /// and closes the views of repositories it no longer lists: an open file keeps its
    /// space on the disk after it was deleted.
    pub(crate) fn follow_repos(&mut self) {
        self.root.refresh_repos();
        self.views.keep_listed(&self.root);
    }

    /// Records what the client says it is (`clientInfo`), for the harness field of an
    /// author record.
    pub fn set_client(&mut self, client: &rmcp::model::Implementation) {
        let harness = harness_from_client(client);
        self.client = (!harness.is_empty()).then_some(harness);
    }

    /// Who is writing, for `vault::append`: this session's caller, session id and client,
    /// and the number the next write gets. The clock comes from the caller, so a test
    /// can fix it.
    pub fn writer(&self, now: i64, today: NoteDate) -> crate::vault::Writer<'_> {
        crate::vault::Writer {
            caller: self.caller.as_ref(),
            session: &self.session,
            session_started: self.session_started,
            seq: self.writes + 1,
            client: self.client.as_deref(),
            now,
            today,
        }
    }

    /// Adds what a response served to the read-set, and counts the call.
    fn record_served(&mut self, tool: ToolName, response: &Value) {
        readset::record(&mut self.read_set, &mut self.seen, tool.name(), response);
    }
}

/// Runs one tool with JSON arguments and returns its JSON result: one of the response
/// shapes in [`types`], serialised.
///
/// This is the whole tool surface. It:
/// - rejects an unknown tool, arguments that break the tool's schema, a broken "exactly
///   one of" rule and an argument that does not apply to the chosen `op` with
///   `invalid_argument`, naming the field;
/// - fills in the schema's defaults, so a tool reads `verbosity`, `limit` and the rest
///   without knowing them;
/// - turns a panic inside the tool into an `internal` error;
/// - keeps the response under [`support::ANSWER_MAX_BYTES`] ([`support::fit_answer`]);
/// - adds every location in a successful response to `ctx.read_set`, and counts the
///   call in `read_set.tools`. A failed call serves nothing and is not counted.
///
/// Errors are the codes of contract 3.3 ([`Error::to_json`] gives the body).
pub fn call_tool(ctx: &mut Ctx, name: &str, args: &Value) -> Result<Value> {
    call_with(ctx, name, args, tools::dispatch)
}

/// [`call_tool`] with the step that runs the tool passed in, so that a test can put a
/// tool of its own behind the same validation, panic guard and read-set recording.
pub(crate) fn call_with(
    ctx: &mut Ctx,
    name: &str,
    args: &Value,
    run: impl FnOnce(&mut Ctx, &support::Call<'_>) -> Result<Value>,
) -> Result<Value> {
    let Some(tool) = ToolName::parse(name) else {
        return Err(Error::invalid(
            "tool",
            format!(
                "no tool named {name:?}; the tools are {}",
                TOOL_NAMES.join(", ")
            ),
        ));
    };
    let Some(given) = args.as_object() else {
        return Err(Error::invalid(
            "arguments",
            "tool arguments must be a JSON object",
        ));
    };
    let validated = schema::validate_arguments(tool, args)?;
    let Value::Object(validated) = validated else {
        return Err(Error::internal("validated arguments are not an object"));
    };
    rules::check(tool, given)?;
    let verbosity = validated
        .get("verbosity")
        .and_then(Value::as_str)
        .and_then(Verbosity::parse)
        .unwrap_or_default();
    let call = support::Call {
        tool,
        args: &validated,
        given,
        verbosity,
    };

    let outcome = catch_unwind(AssertUnwindSafe(|| run(ctx, &call)));
    let response = match outcome {
        Ok(result) => result?,
        Err(panic) => {
            // Whatever the tool had open may be half-changed; the next call opens anew.
            ctx.views.clear();
            return Err(Error::internal(format!(
                "tool {tool} panicked: {}",
                panic_message(panic.as_ref())
            )));
        }
    };
    let mut response = response;
    // Bounded in bytes (rule 5 and contract 3.2): only what is served is recorded.
    support::fit_answer(&mut response, support::ANSWER_MAX_BYTES);
    let size = serde_json::to_vec(&response).map_or(usize::MAX, |bytes| bytes.len());
    if size > support::ANSWER_MAX_BYTES {
        // Nothing left to cut: locations alone fill the cap. Nothing is served.
        return Err(Error::invalid(
            "arguments",
            format!(
                "the answer is {size} bytes of JSON even with its text and lists cut, more than the {} an answer holds; ask for less: a narrower range, a smaller limit, or verbosity concise",
                support::ANSWER_MAX_BYTES
            ),
        ));
    }
    ctx.record_served(tool, &response);
    Ok(response)
}

/// The message of a caught panic, when it carries one.
pub(crate) fn panic_message(panic: &(dyn std::any::Any + Send)) -> String {
    if let Some(text) = panic.downcast_ref::<&'static str>() {
        (*text).to_string()
    } else if let Some(text) = panic.downcast_ref::<String>() {
        text.clone()
    } else {
        "no message".to_string()
    }
}

/// Installs the process's panic hook: every panic, caught or not, writes one line to
/// standard error, prefixed `exograph:` like everything else the server says there
/// ([`panic_line`]). The binary installs it first thing; the library never does.
pub fn install_panic_hook() {
    std::panic::set_hook(Box::new(|info| {
        let thread = std::thread::current();
        let line = panic_line(
            thread.name().unwrap_or("unnamed"),
            info.location().map(|l| (l.file(), l.line())),
            info.payload_as_str().unwrap_or("no message"),
        );
        let _ = std::io::Write::write_all(&mut std::io::stderr().lock(), line.as_bytes());
    }));
}

/// The line [`install_panic_hook`] writes for a panic on `thread` at `location` with
/// `message`: one line, whatever the message holds, ending in a newline.
pub(crate) fn panic_line(thread: &str, location: Option<(&str, u32)>, message: &str) -> String {
    let place = location
        .map(|(file, line)| format!(" at {file}:{line}"))
        .unwrap_or_default();
    let text = format!("thread '{thread}' panicked{place}: {message}");
    let one_line: String = text
        .chars()
        .map(|c| if c.is_control() { ' ' } else { c })
        .collect();
    format!("exograph: {one_line}\n")
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::store::testkit;
    use serde_json::json;

    /// The smallest schema-2 config: an organisation and one person.
    const ALEX: &str = "schema = 2\norganisation = \"alex\"\n[people.alex]\n";
    /// [`ALEX`] and an agent that person owns.
    const ALEX_AND_AGENT: &str = "schema = 2\norganisation = \"alex\"\n[people.alex]\n[agents.claude-code]\nowner = \"person:alex\"\n";

    fn test_root(config: &str) -> (tempfile::TempDir, Root) {
        let tmp = tempfile::tempdir().unwrap();
        std::fs::write(tmp.path().join("exograph.toml"), config).unwrap();
        let root = Root::open(tmp.path()).unwrap();
        (tmp, root)
    }

    #[test]
    fn the_contract_file_holds_the_eight_tools() {
        let file: Value = serde_json::from_str(TOOLS_V2_JSON).unwrap();
        let mut names: Vec<&str> = file["tools"]
            .as_object()
            .unwrap()
            .keys()
            .map(String::as_str)
            .collect();
        names.sort_unstable();
        let mut expected = TOOL_NAMES.to_vec();
        expected.sort_unstable();
        assert_eq!(names, expected);
    }

    #[test]
    fn tool_names() {
        let names: Vec<&str> = ToolName::ALL.iter().map(ToolName::name).collect();
        assert_eq!(names, TOOL_NAMES);
        for tool in ToolName::ALL {
            assert_eq!(ToolName::parse(tool.name()), Some(tool));
            assert_eq!(tool.to_string(), tool.name());
        }
        assert_eq!(ToolName::parse("sql"), None);
        assert_eq!(ToolName::parse("Search"), None);
        assert_eq!(ToolName::parse(""), None);
    }

    #[test]
    fn harness_strings() {
        let client = rmcp::model::Implementation::new("claude-code", "2.1.332");
        assert_eq!(harness_from_client(&client), "claude-code 2.1.332");
        let bare = rmcp::model::Implementation::new("some-client", "");
        assert_eq!(harness_from_client(&bare), "some-client");
    }

    #[test]
    fn sessions() {
        let (_tmp, root) = test_root(ALEX_AND_AGENT);
        let indexer = testkit::open(root.clone(), Some("claude-code".into()), true).unwrap();
        assert_eq!(indexer.role, Role::Indexer);
        assert!(indexer.is_indexer());
        assert!(indexer.may_write());
        assert_eq!(indexer.session.len(), 12);
        assert_eq!(indexer.writes, 0);

        // A server refuses to start for a chain that may not act; a session that is
        // handed one all the same cannot write.
        let unlisted =
            Caller::local(crate::access::Chain::parse("person:alex > agent:someone-else").unwrap());
        let reader = Ctx::open_as(root.clone(), Some(unlisted), true).unwrap();
        assert_eq!(reader.role, Role::Reader, "the lease is taken");
        assert!(
            !reader.may_write(),
            "an agent the config does not list cannot write"
        );
        assert_ne!(reader.session, indexer.session);

        let one_shot = testkit::open(root.clone(), None, false).unwrap();
        assert_eq!(one_shot.role, Role::Reader);
        assert!(!one_shot.may_write());

        drop(indexer);
        // Released with the session. See `store::testkit::wait_for_lease` for why the
        // test waits for it instead of asking once.
        drop(crate::store::testkit::wait_for_lease(&root));
        let next = (0..500)
            .find_map(|_| {
                let ctx = testkit::open(root.clone(), None, true).unwrap();
                if ctx.role == Role::Reader {
                    std::thread::sleep(std::time::Duration::from_millis(10));
                }
                (ctx.role == Role::Indexer).then_some(ctx)
            })
            .expect("the lease was released with the session");
        assert!(next.is_indexer());
        assert!(next.lease().is_some());
        assert!(one_shot.lease().is_none());
    }

    /// A session's caller, and the vaults it reaches, are what the server was started
    /// with; `status` reports them.
    #[test]
    fn a_session_has_a_caller_and_its_reach() {
        let (_tmp, root) = test_root(
            "schema = 2\norganisation = \"larkspur\"\n[people.alice]\nteams = [\"platform\"]\n[agents.juno]\nowner = \"team:platform\"\nteams = [\"platform\"]\n[agents.narrow]\nowner = \"team:platform\"\nceiling = [\"team\"]\n",
        );
        let chain = |text: &str| crate::access::Chain::parse(text).unwrap();
        let caller = Caller::local(chain("person:alice > agent:juno"));
        let mut ctx = Ctx::open_as(root.clone(), Some(caller.clone()), false).unwrap();
        assert_eq!(ctx.caller.as_ref(), Some(&caller));
        let reach = ctx.reach().unwrap();
        assert!(reach.can_write(&crate::access::VaultId::parse("person/alice").unwrap()));
        assert!(
            ctx.may_write(),
            "it writes into org, the vault of the single-vault paths"
        );
        let status = call_tool(&mut ctx, "status", &json!({"verbosity": "detailed"})).unwrap();
        assert_eq!(status["server"]["principal"], "larkspur");
        assert_eq!(status["server"]["agent"], "juno");
        assert_eq!(
            status["server"]["chain"],
            json!(["person:alice", "agent:juno"])
        );
        assert_eq!(status["server"]["identity_trust"], "local");
        assert_eq!(
            status["author"]["chain"],
            json!(["person:alice", "agent:juno"])
        );
        assert_eq!(
            status["author"]["owners"],
            json!({"agent:juno": "team:platform"})
        );

        // A ceiling without org: it reaches its team and may not write into org.
        let narrow = Ctx::open_as(
            root.clone(),
            Some(Caller::local(chain("person:alice > agent:narrow"))),
            false,
        )
        .unwrap();
        assert!(narrow.reach().is_ok() && !narrow.may_write());
        // No caller: no reach.
        let nobody = Ctx::open_as(root, None, false).unwrap();
        assert_eq!(nobody.reach().unwrap_err().code(), "refused");
        assert!(!nobody.may_write());
    }

    #[test]
    fn a_reader_becomes_the_indexer_when_it_is_given_the_lease() {
        let (_tmp, root) = test_root(ALEX);
        let mut ctx = testkit::open(root.clone(), None, false).unwrap();
        assert_eq!(ctx.role, Role::Reader);
        assert!(ctx.shared_lease().is_none());
        let lease = Arc::new(crate::store::testkit::wait_for_lease(&root));
        ctx.adopt_lease(lease.clone());
        assert_eq!(ctx.role, Role::Indexer);
        assert!(ctx.is_indexer() && ctx.lease().is_some());
        assert!(Arc::ptr_eq(&ctx.shared_lease().unwrap(), &lease));
    }

    #[test]
    fn the_client_and_the_writer_of_a_session() {
        let (_tmp, root) = test_root(ALEX_AND_AGENT);
        let mut ctx = testkit::open(root, Some("claude-code".into()), false).unwrap();
        assert_eq!(ctx.client, None);
        ctx.set_client(&rmcp::model::Implementation::new("claude-code", "2.1.332"));
        assert_eq!(ctx.client.as_deref(), Some("claude-code 2.1.332"));
        ctx.set_client(&rmcp::model::Implementation::new(" ", ""));
        assert_eq!(
            ctx.client, None,
            "a client that names nothing reports nothing"
        );
        ctx.set_client(&rmcp::model::Implementation::new("claude-code", "2.1.332"));

        ctx.writes = 2;
        let today = NoteDate::parse("2026-11-30").unwrap();
        let writer = ctx.writer(1_796_076_845, today);
        assert_eq!(
            writer.caller.map(|c| c.chain.to_string()).as_deref(),
            Some("person:alex > agent:claude-code")
        );
        assert_eq!(writer.session, ctx.session);
        assert_eq!(writer.session_started, ctx.session_started);
        assert_eq!(writer.seq, 3, "the next write of the session");
        assert_eq!(writer.client, Some("claude-code 2.1.332"));
        assert_eq!(writer.now, 1_796_076_845);
        assert_eq!(writer.today, today);
    }

    #[test]
    fn call_tool_checks_the_name_the_shape_and_the_arguments() {
        let (_tmp, root) = test_root(ALEX);
        let mut ctx = testkit::open(root, None, false).unwrap();
        let field = |e: Error| {
            assert_eq!(e.code(), "invalid_argument", "{e}");
            e.to_json()["error"]["field"].as_str().unwrap().to_string()
        };
        assert_eq!(
            field(call_tool(&mut ctx, "sql", &json!({})).unwrap_err()),
            "tool"
        );
        assert_eq!(
            field(call_tool(&mut ctx, "status", &json!([])).unwrap_err()),
            "arguments"
        );
        assert_eq!(
            field(call_tool(&mut ctx, "status", &json!("x")).unwrap_err()),
            "arguments"
        );
        // The schema, then the rules it cannot state.
        assert_eq!(
            field(call_tool(&mut ctx, "search", &json!({})).unwrap_err()),
            "query"
        );
        assert_eq!(
            field(call_tool(&mut ctx, "status", &json!({"verbose": true})).unwrap_err()),
            "verbose"
        );
        assert_eq!(
            field(call_tool(&mut ctx, "read", &json!({})).unwrap_err()),
            "anchor|repo|note"
        );
        assert_eq!(
            field(call_tool(&mut ctx, "history", &json!({"op": "activity"})).unwrap_err()),
            "group_by"
        );
        // A schema violation is reported before a rule.
        assert_eq!(
            field(call_tool(&mut ctx, "read", &json!({"max_lines": 0})).unwrap_err()),
            "max_lines"
        );
        // Nothing was served, so nothing was recorded.
        assert_eq!(ctx.read_set, ReadSet::default());
    }

    /// In hosted mode `status` shows the failed commit ticks of the vaults the caller
    /// reads, and leaves the field out when there are none or nothing commits.
    #[test]
    fn status_shows_the_failed_hosted_commits_of_the_vaults_it_reads() {
        let (_tmp, root) = test_root(&format!("{ALEX}[people.blake]\n"));
        let mut ctx = testkit::open(root, Some("alex".into()), false).unwrap();
        let status = call_tool(&mut ctx, "status", &json!({})).unwrap();
        assert!(status["vault"].get("failed_commits").is_none(), "{status}");

        let pending = Arc::new(commits::Pending::default());
        ctx.commits = Some(pending.clone());
        let status = call_tool(&mut ctx, "status", &json!({})).unwrap();
        assert!(status["vault"].get("failed_commits").is_none(), "{status}");

        let alex = VaultId::person("alex").unwrap();
        let blake = VaultId::person("blake").unwrap();
        pending.note_commit(&alex, true);
        pending.note_commit(&alex, true);
        pending.note_commit(&blake, true);
        let status = call_tool(&mut ctx, "status", &json!({})).unwrap();
        assert_eq!(
            status["vault"]["failed_commits"], 2,
            "blake's vault is not read"
        );

        pending.note_commit(&alex, false);
        let status = call_tool(&mut ctx, "status", &json!({})).unwrap();
        assert!(status["vault"].get("failed_commits").is_none(), "{status}");
    }

    #[test]
    fn status_answers_and_is_counted() {
        let (_tmp, root) = test_root(&format!(
            "{ALEX_AND_AGENT}[[repo]]\nurl = \"https://example.test/acme/payments.git\"\n"
        ));
        let mut ctx = testkit::open(root, Some("claude-code".into()), false).unwrap();
        let status = call_tool(&mut ctx, "status", &json!({})).unwrap();
        assert_eq!(status["server"]["version"], env!("CARGO_PKG_VERSION"));
        assert_eq!(status["server"]["schema"], 1);
        assert_eq!(status["server"]["role"], "reader");
        assert_eq!(status["server"]["principal"], "alex");
        assert_eq!(status["server"]["agent"], "claude-code");
        assert_eq!(
            status["totals"],
            json!({"repos": 1, "behind": 1, "max_lag_seconds": 0})
        );
        assert_eq!(
            status["repos"],
            json!([{"repo": "example.test/acme/payments", "ref": "HEAD", "lag_seconds": null}])
        );
        assert_eq!(
            status["vault"],
            json!({"notes": 0, "lines": 0, "defects": 0, "drifted": 0, "rejected_authors": 0,
                   "skipped": {"oversize": 0, "unreadable": 0}})
        );
        assert!(status.get("author").is_none(), "concise has no author");

        let named = call_tool(
            &mut ctx,
            "status",
            &json!({"repo": ["example.test/*/*"], "verbosity": "detailed"}),
        )
        .unwrap();
        assert_eq!(named["repos"].as_array().unwrap().len(), 1);
        let err = call_tool(
            &mut ctx,
            "status",
            &json!({"repo": ["example.test/acme/none"]}),
        )
        .unwrap_err();
        assert_eq!(err.code(), "not_found");

        // Two calls succeeded and one failed: the count is 2, and status serves no
        // location.
        assert_eq!(ctx.read_set.tools.get("status"), Some(&2));
        assert_eq!(ctx.read_set.tools.len(), 1);
        assert!(ctx.read_set.code.is_empty() && ctx.read_set.commits.is_empty());
        assert!(ctx.read_set.notes.is_empty());
    }

    /// On a root with no repository, no vault and no index, every tool answers or
    /// fails with a contract code of its own: never because this test's call is
    /// malformed, never with a panic, and a failed call serves nothing.
    #[test]
    fn every_tool_answers_for_itself_on_an_empty_root() {
        let (_tmp, root) = test_root(ALEX);
        let mut ctx = testkit::open(root, None, false).unwrap();
        let calls = [
            ("search", json!({"query": "price"})),
            ("read", json!({"note": "projects/pricing.md"})),
            (
                "symbol",
                json!({"op": "definitions", "name": "PricingClient"}),
            ),
            ("map", json!({})),
            ("history", json!({"op": "log"})),
            ("links", json!({"repo": "example.test/acme/web"})),
            (
                "note_append",
                json!({"note": "a.md", "title": "A",
                       "relations": [{"type": "depends_on", "target": "B"}]}),
            ),
        ];
        for (tool, args) in calls {
            match call_tool(&mut ctx, tool, &args) {
                Ok(_) => assert_eq!(ctx.read_set.tools.get(tool), Some(&1), "{tool}"),
                Err(e) => {
                    assert!(
                        ["not_found", "not_indexed", "refused"].contains(&e.code()),
                        "{tool}: {e}"
                    );
                    assert!(
                        !e.to_string().contains("not implemented"),
                        "{tool} is still a placeholder: {e}"
                    );
                    assert!(
                        !ctx.read_set.tools.contains_key(tool),
                        "{tool} failed, so it served nothing"
                    );
                }
            }
        }
    }

    #[test]
    fn a_panic_inside_a_tool_is_an_internal_error() {
        let (_tmp, root) = test_root(ALEX);
        let mut ctx = testkit::open(root, None, false).unwrap();
        let err = call_with(&mut ctx, "history", &json!({"op": "log"}), |_, _| {
            panic!("hunks are never empty")
        })
        .unwrap_err();
        assert_eq!(err.code(), "internal");
        assert_eq!(
            err.to_json()["error"]["message"],
            "internal: tool history panicked: hunks are never empty"
        );
        assert!(
            ctx.read_set.tools.is_empty(),
            "a failed call is not counted"
        );
        // The session goes on.
        assert!(call_tool(&mut ctx, "status", &json!({})).is_ok());
        // An error a tool returns passes through as it is.
        let err = call_with(&mut ctx, "map", &json!({}), |_, _| {
            Err(Error::not_found("no such repository: x"))
        })
        .unwrap_err();
        assert_eq!(err.code(), "not_found");
        assert_eq!(ctx.read_set.tools.len(), 1);
    }

    #[test]
    fn an_answer_that_cannot_be_cut_to_the_cap_is_refused() {
        let (_tmp, root) = test_root(ALEX);
        let mut ctx = testkit::open(root, None, false).unwrap();
        let err = call_with(&mut ctx, "map", &json!({}), |_, _| {
            Ok(json!({"node": "n".repeat(support::ANSWER_MAX_BYTES), "children": []}))
        })
        .unwrap_err();
        assert_eq!(err.code(), "invalid_argument");
        assert_eq!(err.to_json()["error"]["field"], "arguments");
        assert!(ctx.read_set.tools.is_empty(), "nothing was served");
    }

    #[test]
    fn a_tool_sees_validated_arguments_and_its_response_is_recorded() {
        let (_tmp, root) = test_root(ALEX);
        let mut ctx = testkit::open(root, None, false).unwrap();
        let commit = "4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";
        let checksum = format!("sha256:{}", "ab".repeat(32));
        let response = json!({
            "more": false,
            "hits": [
                {"loc": {"repo": "github.com/acme/payments", "path": "src/price.rs", "commit": commit,
                         "lines": [3, 9], "symbol": "PricingClient.price"}, "scope": "code", "score": 2.0},
                {"loc": {"note": "projects/pricing.md", "checksum": checksum, "lines": [4, 4]},
                 "scope": "notes", "score": 1.0},
                {"loc": {"repo": "github.com/acme/payments", "commit": commit}, "scope": "commits", "score": 0.5}
            ]
        });
        let served = response.clone();
        let out = call_with(
            &mut ctx,
            "search",
            &json!({"query": "price", "limit": 5.0, "verbosity": "detailed"}),
            move |_, call| {
                assert_eq!(call.tool, ToolName::Search);
                assert!(call.detailed());
                assert_eq!(call.limit(), 5);
                assert_eq!(call.str("mode"), Some("words"), "defaults are filled in");
                assert_eq!(call.strings("scope").unwrap(), ["code", "notes"]);
                assert!(!call.was_given("scope") && call.was_given("limit"));
                Ok(served)
            },
        )
        .unwrap();
        assert_eq!(out, response);
        // Twice: nothing is recorded twice, and the call is counted twice.
        let served = response.clone();
        call_with(
            &mut ctx,
            "search",
            &json!({"query": "price"}),
            move |_, _| Ok(served),
        )
        .unwrap();
        assert_eq!(
            ctx.read_set.code,
            [format!(
                "code://github.com/acme/payments/src/price.rs#PricingClient.price@{commit}"
            )]
        );
        assert_eq!(
            ctx.read_set.commits,
            [format!("code://github.com/acme/payments@{commit}")]
        );
        assert_eq!(ctx.read_set.notes.len(), 1);
        assert_eq!(ctx.read_set.notes[0].path, "projects/pricing.md");
        assert_eq!(ctx.read_set.notes[0].checksum, checksum);
        assert_eq!(ctx.read_set.tools.get("search"), Some(&2));
        // The read-set serialises in the shape of the write log (contract 5.2).
        let logged = serde_json::to_value(&ctx.read_set).unwrap();
        assert_eq!(logged["tools"], json!({"search": 2}));
        assert_eq!(
            logged["notes"][0],
            json!({"path": "projects/pricing.md", "checksum": checksum})
        );
    }

    #[test]
    fn panic_messages() {
        let text = catch_unwind(|| panic!("hunks are never empty")).unwrap_err();
        assert_eq!(panic_message(text.as_ref()), "hunks are never empty");
        let formatted = catch_unwind(|| panic!("bad span {}", 3)).unwrap_err();
        assert_eq!(panic_message(formatted.as_ref()), "bad span 3");
        let other = catch_unwind(|| std::panic::panic_any(7u8)).unwrap_err();
        assert_eq!(panic_message(other.as_ref()), "no message");
    }

    #[test]
    fn a_panic_is_one_line_on_standard_error() {
        assert_eq!(
            panic_line("exograph-indexer", Some(("src/a.rs", 7)), "bad span 3"),
            "exograph: thread 'exograph-indexer' panicked at src/a.rs:7: bad span 3\n"
        );
        let line = panic_line("main", None, "two\nlines\r\tand more");
        assert_eq!(
            line,
            "exograph: thread 'main' panicked: two lines  and more\n"
        );
        assert_eq!(line.matches('\n').count(), 1);
    }
}
