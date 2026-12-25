//! The MCP server: the eight tools over stdio, and the background work of the process
//! that holds the indexer lease.
//!
//! ```text
//! serve
//! ├── the service loop (rmcp, on a current-thread runtime)
//! │   ├── initialize        the client's name and version, for the session's next call
//! │   ├── tools/list        the eight definitions of docs/contract/tools-v2.json, $defs inlined,
//! │   │                     validation-only keywords left out (schema::served)
//! │   ├── tools/call        call_tool on a blocking thread, one call of a session at a
//! │                         time, the others queued without a thread, and a fixed
//! │                         number of calls of all sessions at once (CallSlots)
//! │   └── ping
//! └── the indexer thread
//!     ├── every tick:       read exograph.toml again; a changed [[repo]] list is in force
//!     ├── with the lease:   sync everything once, then every tick
//!     │   ├── the [[repo]] list changed            -> sync_repo for each repository added
//!     │   │                                           or changed, sync_catalog
//!     │   ├── the vault's files changed            -> sync_vault
//!     │   └── [fetch] poll_seconds have passed     -> poll_remotes, sync_repo for each
//!     │                                               repository that is behind, sync_catalog
//!     └── without it:       try to take the lease, in case its holder went away
//! ```
//!
//! Standard output carries protocol frames and nothing else. Everything the server has
//! to say for itself goes to standard error, one line at a time, prefixed `exograph:`.
//!
//! A tool result is `structuredContent` plus the same JSON in one text block. A failed
//! call, a call to a tool that does not exist included, is a result with `isError: true`
//! and the error body of contract 3.3 in both places, so the model that made the call
//! can read what was wrong with it.
//!
//! The process ends when the client closes standard input, or on SIGTERM or SIGINT,
//! the same way ([`close_running`]): tool calls still running or waiting their turn
//! are waited for, up to [`CALLS_GRACE`]; then the root's writes are closed, so a write
//! that has not begun refuses and one under way is finished. An index pass that is
//! still running then is given a moment to finish its current repository and is
//! otherwise left: every index write is one SQLite transaction, so an interrupted pass
//! leaves the index as it was before, and the next server continues from there.
//!
//! rmcp, the protocol library, writes the answers of calls that end within 5 seconds
//! of the end of input and then stops writing: a call that ends later is finished but
//! not answered, and a client that stops reading standard output when it closes
//! standard input can get a cut answer. A client keeps reading until the process exits.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::future::Future;
use std::io::Write as _;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::task::Poll;
use std::time::{Duration, Instant};

use rmcp::model::{
    CallToolRequestParams, CallToolResponse, CallToolResult, CustomRequest, CustomResult,
    Implementation, InitializeRequestParams, InitializeResult, ListToolsResult,
    PaginatedRequestParams, ServerCapabilities, ServerConfig, Tool, ToolAnnotations,
};
use rmcp::service::{RequestContext, RoleServer, ServerInitializeError};
use rmcp::{ErrorData, ServerHandler, ServiceExt};
use serde_json::Value;
use tokio::sync::{OwnedSemaphorePermit, Semaphore};

use super::{Ctx, SERVER_NAME, call_tool, events, panic_message};
use super::{schema::tool_defs, served};
use crate::access::Caller;
use crate::error::{Error, Result};
use crate::store::{
    CONFIG_SETTLE, Lease, Polled, RepoChanges, RepoConfig, RepoSync, Root, poll_remotes_except,
    sync_catalog, sync_repo, sync_vault,
};

/// How often the indexer looks at the vault's files, at most. A shorter
/// `[fetch] poll_seconds` shortens it further.
pub const VAULT_CHECK_SECONDS: u64 = 5;

/// How long a closing server waits for a running index pass to reach a safe point.
const SHUTDOWN_GRACE: Duration = Duration::from_secs(3);

/// How long a closing server waits for its running tool calls: a write waits up to 30
/// seconds for the root's write lock (`vault::append`), and once it has it, it writes
/// in well under a second.
pub const CALLS_GRACE: Duration = Duration::from_secs(35);

/// How long a closing server waits, once its writes are closed, for a write that was
/// already under way: it holds the write lock and only writes local files.
const WRITE_GRACE: Duration = Duration::from_secs(10);

/// Writes one line to standard error. A closed standard error is not worth a panic.
pub(crate) fn log(message: impl std::fmt::Display) {
    let _ = writeln!(std::io::stderr().lock(), "exograph: {message}");
}

/// The session, shared between tool calls and the indexer thread.
pub(crate) type Shared = Arc<Mutex<Ctx>>;

/// Locks the session. A tool call that panicked leaves the session usable: a panic is
/// caught before it can leave a call half-recorded.
pub(crate) fn lock(shared: &Shared) -> MutexGuard<'_, Ctx> {
    shared
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

// ---------------------------------------------------------------------------
// Tool calls
// ---------------------------------------------------------------------------

/// A tool's answer as an MCP result: the JSON as `structuredContent` and once more as
/// text; for a failure the error body of contract 3.3, with `isError`.
pub(crate) fn tool_result(outcome: Result<Value>) -> CallToolResult {
    match outcome {
        Ok(value) => CallToolResult::structured(value),
        Err(error) => CallToolResult::structured_error(error.to_json()),
    }
}

/// Tool calls other than writes that may run on blocking threads at once, over all the
/// sessions of a process. A call beyond them waits for a place without holding a
/// thread.
pub const MAX_RUNNING_READS: usize = 28;
/// Writes (`note_append`) that may hold a blocking thread at once, over all sessions.
/// Writes run one at a time behind the write lock anyway; a few places let the next
/// ones be ready, and the rest wait without a thread, so waiting writes never take the
/// places of reads.
pub const MAX_RUNNING_WRITES: usize = 4;
/// The tool calls one hosted session may have queued behind its running call. They
/// wait their turn on the runtime, without a thread, so a client that sends several
/// calls at once has them all answered, one after another. A call sent while this many
/// wait is answered at once with `refused`, which keeps what a session holds bounded.
/// Over stdio the one client's calls all wait their turn, as they always have.
pub const MAX_WAITING_CALLS: usize = 32;

/// The blocking threads tool calls may hold, shared by every session of a process.
#[derive(Debug)]
pub(crate) struct CallSlots {
    reads: Arc<Semaphore>,
    writes: Arc<Semaphore>,
}

impl Default for CallSlots {
    fn default() -> CallSlots {
        CallSlots {
            reads: Arc::new(Semaphore::new(MAX_RUNNING_READS)),
            writes: Arc::new(Semaphore::new(MAX_RUNNING_WRITES)),
        }
    }
}

impl CallSlots {
    /// Waits, without holding a thread, for a place for a call of `tool`. The place is
    /// given back when the permit is dropped, which the blocking thread does when the
    /// call has ended, so a client that hangs up does not free it early.
    async fn admit(&self, tool: &str) -> Result<OwnedSemaphorePermit> {
        let places = if tool == "note_append" {
            &self.writes
        } else {
            &self.reads
        };
        places
            .clone()
            .acquire_owned()
            .await
            .map_err(|_| Error::internal("the server is closing"))
    }
}

/// The tool calls of one session: how many are in progress, how many may be, and whose
/// turn it is.
#[derive(Debug)]
pub(crate) struct SessionCalls {
    in_progress: AtomicUsize,
    limit: usize,
    turn: Arc<Semaphore>,
}

impl SessionCalls {
    /// A hosted session's: one running and at most [`MAX_WAITING_CALLS`] waiting.
    pub(crate) fn hosted() -> SessionCalls {
        SessionCalls::with_limit(1 + MAX_WAITING_CALLS)
    }

    /// The stdio session's: its one client's calls all wait their turn.
    pub(crate) fn stdio() -> SessionCalls {
        SessionCalls::with_limit(usize::MAX)
    }

    fn with_limit(limit: usize) -> SessionCalls {
        SessionCalls {
            in_progress: AtomicUsize::new(0),
            limit,
            turn: Arc::new(Semaphore::new(1)),
        }
    }
}

/// One call counted in [`SessionCalls`]; dropping it ends the count.
struct InProgress(Arc<SessionCalls>);

impl Drop for InProgress {
    fn drop(&mut self) {
        self.0.in_progress.fetch_sub(1, Ordering::SeqCst);
    }
}

impl SessionCalls {
    /// Counts one more call, unless the session has its limit in progress already.
    fn enter(self: &Arc<Self>) -> Option<InProgress> {
        self.in_progress
            .try_update(Ordering::SeqCst, Ordering::SeqCst, |n| {
                (n < self.limit).then_some(n + 1)
            })
            .ok()?;
        Some(InProgress(self.clone()))
    }

    /// Waits, without holding a thread, until the session's running call has ended.
    async fn my_turn(&self) -> Result<OwnedSemaphorePermit> {
        self.turn
            .clone()
            .acquire_owned()
            .await
            .map_err(|_| Error::internal("the server is closing"))
    }
}

/// The answer to a call of a session that has [`MAX_WAITING_CALLS`] waiting already.
fn session_busy() -> Error {
    Error::refused(format!(
        "this session already has {MAX_WAITING_CALLS} tool calls waiting behind the one \
         running; send this call again once one of them has been answered"
    ))
}

/// What a call that was cancelled (`notifications/cancelled`) while it waited ends
/// with: it never ran. No client reads it: rmcp drops the answer to a request it saw
/// cancelled, over stdio and HTTP alike.
fn call_cancelled() -> Error {
    Error::refused("the call was cancelled before it ran; nothing was done")
}

/// `work`, unless `cancelled` completes first: then `None`, and `work` is dropped with
/// whatever it held. Neither holds a thread while it waits.
async fn unless<T>(
    work: impl Future<Output = T>,
    cancelled: impl Future<Output = ()>,
) -> Option<T> {
    let mut work = std::pin::pin!(work);
    let mut cancelled = std::pin::pin!(cancelled);
    std::future::poll_fn(|cx| {
        if cancelled.as_mut().poll(cx).is_ready() {
            return Poll::Ready(None);
        }
        work.as_mut().poll(cx).map(Some)
    })
    .await
}

/// What the client last said it is in `initialize`, for the session's next call to
/// record. Its lock is a leaf lock, held only to put or take the value, so `initialize`
/// never waits for the session's lock and takes no thread (audit P1, S-1 and S-5).
#[derive(Debug, Default)]
pub(crate) struct Announced(Mutex<Option<Implementation>>);

impl Announced {
    fn guard(&self) -> MutexGuard<'_, Option<Implementation>> {
        self.0
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// Keeps what `initialize` said, in place of anything said before.
    pub(crate) fn set(&self, client: Implementation) {
        *self.guard() = Some(client);
    }

    /// What was said since the last call took it.
    fn take(&self) -> Option<Implementation> {
        self.guard().take()
    }
}

/// Runs one tool call against the shared session. Never panics: a panic that escapes
/// [`call_tool`]'s own guard is an `internal` error like any other.
#[cfg(test)]
pub(crate) fn run_tool(shared: &Shared, name: &str, arguments: &Value) -> Result<Value> {
    run_tool_prepared(shared, name, arguments, |_| {})
}

/// Runs one tool call against the shared session, with `prepare` run on the session
/// under the same lock just before the tool. Never panics: a panic that escapes
/// [`call_tool`]'s own guard is an `internal` error like any other.
pub(crate) fn run_tool_prepared(
    shared: &Shared,
    name: &str,
    arguments: &Value,
    prepare: impl FnOnce(&mut Ctx),
) -> Result<Value> {
    let outcome = catch_unwind(AssertUnwindSafe(|| {
        let mut ctx = lock(shared);
        prepare(&mut ctx);
        call_tool(&mut ctx, name, arguments)
    }));
    outcome.unwrap_or_else(|panic| {
        Err(Error::internal(format!(
            "tool {name} panicked: {}",
            panic_message(panic.as_ref())
        )))
    })
}

/// Locks the session, runs `prepare` and then `job`. A panic is `internal`, as a
/// tool panic is.
pub(crate) fn run_prepared_job(
    shared: &Shared,
    name: &str,
    job: impl FnOnce(&mut Ctx) -> Result<Value>,
) -> Result<Value> {
    let outcome = catch_unwind(AssertUnwindSafe(|| {
        let mut ctx = lock(shared);
        job(&mut ctx)
    }));
    outcome.unwrap_or_else(|panic| {
        Err(Error::internal(format!(
            "{name} panicked: {}",
            panic_message(panic.as_ref())
        )))
    })
}

/// Records a call that ran in the session `shared` as a live activity event
/// ([`events::record`]): who called (read from the session in the call's own turn, so
/// an HTTP call is recorded with its request's caller), the tool, what it served and
/// how long it took. Never waits on the event file and never fails the call.
fn record_call(
    shared: &Shared,
    tool: &str,
    arguments: &Value,
    outcome: &Result<Value>,
    (transport, via_ui): (events::Transport, bool),
    started: Instant,
) {
    let elapsed = started.elapsed();
    let ctx = lock(shared);
    events::record(
        &ctx.root,
        &events::Call {
            tool,
            args: arguments,
            outcome: outcome.as_ref(),
            caller: ctx.caller.as_ref(),
            session: &ctx.session,
            client: ctx.client.as_deref(),
            transport,
            via_ui,
            elapsed,
            finished: std::time::SystemTime::now(),
        },
    );
}

/// The eight tools as the protocol lists them.
pub(crate) fn mcp_tools() -> Result<Vec<Tool>> {
    tool_defs()?
        .into_iter()
        .map(|def| {
            let Value::Object(schema) = served(&def.input_schema) else {
                return Err(Error::internal(format!(
                    "the input schema of {} is not an object",
                    def.name
                )));
            };
            let mut tool = Tool::new(def.name, def.description, Arc::new(schema));
            if !def.annotations.is_null() {
                let annotations: ToolAnnotations = serde_json::from_value(def.annotations)?;
                tool = tool.with_annotations(annotations);
            }
            Ok(tool)
        })
        .collect()
}

/// The tool calls of a server that are not finished: counted from when the call
/// arrives, while it waits its turn, until its blocking thread has finished it, even
/// when the protocol library has stopped waiting for its answer. Once the server stops
/// taking requests, a call that arrives is not counted and does not run. From the end
/// of input on, and once the server stops taking requests, a waiting call is no longer
/// taken out of its queue by a cancel: the server waits for it.
#[derive(Debug, Default)]
pub(crate) struct Calls {
    running: Mutex<usize>,
    changed: Condvar,
    /// Set, under the lock of `running`, when the server takes no more requests.
    closing: AtomicBool,
    /// Set when standard input has ended: no request comes after it, and the cancels
    /// rmcp sends for the requests it has not answered are not the client's.
    input_ended: AtomicBool,
}

/// One running tool call; dropping it ends the call.
pub(crate) struct CallTurn {
    calls: Arc<Calls>,
}

impl Calls {
    fn running(&self) -> MutexGuard<'_, usize> {
        self.running
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// Counts one more call, unless the server takes no more requests.
    pub(crate) fn enter(self: &Arc<Self>) -> Option<CallTurn> {
        let mut running = self.running();
        if self.closing.load(Ordering::SeqCst) {
            return None;
        }
        *running += 1;
        Some(CallTurn {
            calls: self.clone(),
        })
    }

    /// From now on no call is taken, and the calls counted already are waited for.
    pub(crate) fn stop_taking(&self) {
        let _running = self.running();
        self.closing.store(true, Ordering::SeqCst);
    }

    /// Whether the server takes no more requests.
    pub(crate) fn closing(&self) -> bool {
        self.closing.load(Ordering::SeqCst)
    }

    /// Standard input has ended. Calls read before it still run: only the cancels that
    /// follow are ignored ([`Calls::keeps_waiting_calls`]).
    fn input_ended(&self) {
        self.input_ended.store(true, Ordering::SeqCst);
    }

    /// Whether a cancel leaves a waiting call in its queue: from the end of input on,
    /// and once the server takes no more requests.
    fn keeps_waiting_calls(&self) -> bool {
        self.closing() || self.input_ended.load(Ordering::SeqCst)
    }

    /// Waits up to `within` for every running call to end; how many still run.
    pub(crate) fn wait_idle(&self, within: Duration) -> usize {
        let deadline = Instant::now() + within;
        let mut running = self.running();
        while *running > 0 {
            let now = Instant::now();
            if now >= deadline {
                break;
            }
            running = self
                .changed
                .wait_timeout(running, deadline - now)
                .map(|(guard, _)| guard)
                .unwrap_or_else(|poisoned| poisoned.into_inner().0);
        }
        *running
    }
}

impl Drop for CallTurn {
    fn drop(&mut self) {
        let mut running = self.calls.running();
        *running = running.saturating_sub(1);
        self.calls.changed.notify_all();
    }
}

/// What a server does once it takes no more requests, at the end of input or on
/// SIGTERM or SIGINT: waits up to `calls_grace` for its tool calls, running or
/// waiting their turn, then closes the writes of `root`, so that a write that has
/// not begun refuses before it writes anything, and waits for one that is under
/// way. After this the process may exit without leaving a write half made.
pub(crate) fn close(root: &Root, calls: &Calls, calls_grace: Duration) {
    let running = *calls.running();
    if running > 0 {
        log(format!(
            "waiting up to {} seconds for {running} running tool call(s) to finish",
            calls_grace.as_secs()
        ));
    }
    let left = calls.wait_idle(calls_grace);
    if left > 0 {
        log(format!(
            "{left} tool call(s) still running; a write among them that has not begun will not be made"
        ));
    }
    let writing = root.writes().close(WRITE_GRACE);
    if writing > 0 {
        log(format!(
            "{writing} write(s) still under way after {} seconds; exiting anyway",
            WRITE_GRACE.as_secs()
        ));
    }
}

/// [`close`] on a blocking thread while `runtime` goes on running: a call still waiting
/// its turn when the server stopped taking requests gets it, and runs, within the wait.
/// The server takes no more requests from here on. The tasks of requests already
/// received are run up to their count first, so a call read just before the stop is
/// counted and run, not refused.
pub(crate) fn close_running(
    runtime: &tokio::runtime::Runtime,
    root: &Root,
    calls: &Arc<Calls>,
    calls_grace: Duration,
) {
    let (root, waited) = (root.clone(), calls.clone());
    let closed = runtime.block_on(async move {
        for _ in 0..SETTLE_TURNS {
            tokio::task::yield_now().await;
        }
        waited.stop_taking();
        tokio::task::spawn_blocking(move || close(&root, &waited, calls_grace)).await
    });
    if let Err(e) = closed {
        log(format!("closing the server failed: {e}"));
    }
    // The calls are done: their events go to the file before the process ends.
    if !events::flush(EVENTS_GRACE) {
        log("live activity: the last calls' events were not all written before exit");
    }
}

/// How long a closing server waits for the events of its calls to be written.
const EVENTS_GRACE: Duration = Duration::from_secs(2);

/// Turns of the runtime a closing server gives the tasks of requests it has received,
/// so that each reaches its count before the server stops taking calls. A task gets one
/// poll each turn; a call is counted on its first.
const SETTLE_TURNS: usize = 16;

/// Standard input, for rmcp: at its end, or when it cannot be read, cancels stop taking
/// a waiting call out of its queue ([`Calls::input_ended`]) before rmcp cancels the
/// requests it has not answered. Calls read before the end still run.
struct Input<R> {
    inner: R,
    calls: Arc<Calls>,
}

impl<R: tokio::io::AsyncRead + Unpin> tokio::io::AsyncRead for Input<R> {
    fn poll_read(
        mut self: std::pin::Pin<&mut Self>,
        cx: &mut std::task::Context<'_>,
        buf: &mut tokio::io::ReadBuf<'_>,
    ) -> Poll<std::io::Result<()>> {
        let before = buf.filled().len();
        let read = std::pin::Pin::new(&mut self.inner).poll_read(cx, buf);
        let ended = match &read {
            Poll::Ready(Ok(())) => buf.filled().len() == before && buf.remaining() > 0,
            Poll::Ready(Err(_)) => true,
            Poll::Pending => false,
        };
        if ended {
            self.calls.input_ended();
        }
        read
    }
}

/// SIGTERM and SIGINT, as one stream: what stops a server the way the end of input
/// does. Elsewhere than on Unix, Ctrl-C.
pub(crate) struct Stop {
    #[cfg(unix)]
    term: tokio::signal::unix::Signal,
    #[cfg(unix)]
    int: tokio::signal::unix::Signal,
}

impl Stop {
    /// Installs the handlers. Run inside the runtime, before the server starts work
    /// that a stop must clean up, such as a first clone: from now on SIGTERM and SIGINT
    /// no longer end the process on the spot.
    pub(crate) fn listen() -> Result<Stop> {
        #[cfg(unix)]
        {
            use tokio::signal::unix::{SignalKind, signal};
            let listen = |kind, name: &str| {
                signal(kind).map_err(|e| Error::io(format!("listen for {name}"), e))
            };
            Ok(Stop {
                term: listen(SignalKind::terminate(), "SIGTERM")?,
                int: listen(SignalKind::interrupt(), "SIGINT")?,
            })
        }
        #[cfg(not(unix))]
        {
            Ok(Stop {})
        }
    }

    /// Waits for the next stop signal; its name.
    async fn next(&mut self) -> &'static str {
        #[cfg(unix)]
        {
            std::future::poll_fn(|cx| {
                if self.term.poll_recv(cx).is_ready() {
                    return std::task::Poll::Ready("SIGTERM");
                }
                if self.int.poll_recv(cx).is_ready() {
                    return std::task::Poll::Ready("SIGINT");
                }
                std::task::Poll::Pending
            })
            .await
        }
        #[cfg(not(unix))]
        {
            match tokio::signal::ctrl_c().await {
                Ok(()) => "Ctrl-C",
                Err(_) => std::future::pending().await,
            }
        }
    }

    /// Runs `work` until it ends, or until a stop signal comes first: then `work` is
    /// dropped, the signal is logged, and the answer is `None`.
    pub(crate) async fn run_until<T>(&mut self, work: impl Future<Output = T>) -> Option<T> {
        let mut work = std::pin::pin!(work);
        let stopped = {
            let mut signal = std::pin::pin!(self.next());
            std::future::poll_fn(|cx| {
                if let std::task::Poll::Ready(done) = work.as_mut().poll(cx) {
                    return std::task::Poll::Ready(Ok(done));
                }
                signal.as_mut().poll(cx).map(Err)
            })
            .await
        };
        match stopped {
            Ok(done) => Some(done),
            Err(name) => {
                log(format!("{name}: stopping"));
                None
            }
        }
    }
}

/// What rmcp calls into.
///
/// The session's lock is never taken on the runtime thread: a call that waits for it
/// would stop every other request of the process. Everything that needs the session
/// runs on a blocking thread.
#[derive(Clone)]
pub(crate) struct Handler {
    pub(crate) shared: Shared,
    /// The root, for what the error path needs without the session.
    pub(crate) root: Root,
    pub(crate) tools: Arc<Vec<Tool>>,
    pub(crate) signal: Arc<Signal>,
    /// The running tool calls of the process, which a closing server waits for.
    pub(crate) running: Arc<Calls>,
    /// Over HTTP, the process's own session, which holds the indexer lease; `shared` is
    /// then one MCP session's, and each call takes its caller from the request
    /// ([`super::http::run_call`]). `None` over stdio.
    pub(crate) base: Option<Shared>,
    /// The blocking threads of the process's tool calls.
    pub(crate) slots: Arc<CallSlots>,
    /// This session's calls in progress.
    pub(crate) calls: Arc<SessionCalls>,
    /// What `initialize` said the client is, until the next call records it.
    pub(crate) announced: Arc<Announced>,
}

/// How a UI curation call is queued and recorded.
#[derive(Clone, Copy)]
pub(crate) struct JobKind {
    /// `note_append` for a write, `read` for a draft.
    pub slot: &'static str,
    /// The tool name the activity record uses.
    pub record_as: &'static str,
    /// A successful write nudges the indexer.
    pub write: bool,
}

impl Handler {
    /// Runs one tool call: queued behind the session's running call (at most
    /// [`MAX_WAITING_CALLS`] waiting over HTTP), then given a place of [`CallSlots`],
    /// then run on a blocking thread. Until it has its place it holds no thread, and if
    /// `cancelled` completes first it gives up its place in the queue and ends without
    /// running, with an error no client reads ([`call_cancelled`]); once the server
    /// takes no more requests, `cancelled` no longer takes it out ([`Calls`]). `client`
    /// is what the request says the client is, recorded in the session on that thread
    /// before the tool runs, after what `initialize` said.
    pub(crate) async fn run(
        &self,
        name: String,
        arguments: Value,
        client: Option<Implementation>,
        access: Option<super::http::RequestAccess>,
        cancelled: impl Future<Output = ()>,
    ) -> Result<Value> {
        let outcome = self
            .run_blocking(&name, arguments, client, access, cancelled)
            .await;
        if outcome.as_ref().is_err_and(Error::is_damaged_index) {
            // The indexer of this process, if it is one, deletes the damaged file and
            // builds it again; the call is answered with the error meanwhile.
            self.signal.report_damage();
        }
        if name == "note_append" && outcome.is_ok() {
            // New lines are in the vault: have the indexer look now, not at its next tick.
            self.signal.nudge();
        }
        // What the client reads names files under the root, not where the root is.
        outcome.map_err(|e| crate::mcp::without_root_paths(&self.root, e))
    }

    async fn run_blocking(
        &self,
        name: &str,
        arguments: Value,
        client: Option<Implementation>,
        access: Option<super::http::RequestAccess>,
        cancelled: impl Future<Output = ()>,
    ) -> Result<Value> {
        let Some(counted) = self.calls.enter() else {
            return Err(session_busy());
        };
        // Counted among the process's calls from now until its blocking thread is done,
        // or until it leaves the queue: a closing server waits for a call that is still
        // waiting its turn, as for one that runs, and goes on running the runtime so
        // that its turn comes.
        let Some(running) = self.running.enter() else {
            return Err(Error::internal(
                "the server is stopping; the call was not run",
            ));
        };
        // At the end of input rmcp cancels every request it has not answered. That is
        // no cancel by the client: from the end of input on, and once the server is
        // closing, a waiting call keeps its place. A client's cancel read together with
        // the end of input may come too late to be acted on; the call then runs, as a
        // call the client did not cancel would.
        let closing = self.running.clone();
        let cancelled = async move {
            cancelled.await;
            if closing.keeps_waiting_calls() {
                std::future::pending::<()>().await;
            }
        };
        // The session's turn first, and only then a place among every session's calls:
        // a call that waits for its session holds no place another session could use.
        let admitted = async {
            let turn = self.calls.my_turn().await?;
            let place = self.slots.admit(name).await?;
            Ok::<_, Error>((turn, place))
        };
        let (turn, place) = match unless(admitted, cancelled).await {
            Some(admitted) => admitted?,
            // Dropping `counted` gives the call's place in the queue back.
            None => return Err(call_cancelled()),
        };
        let shared = self.shared.clone();
        let announced = self.announced.clone();
        let tool = name.to_string();
        let base = self.base.clone();
        // Index reads block; they run off the reactor so that a long call does not stop
        // the server from answering a ping. The thread holds the session's turn and its
        // place until the call has ended.
        let outcome = tokio::task::spawn_blocking(move || {
            let _held = (counted, turn, place, running);
            // What the request says wins over what `initialize` said before it; taken
            // here, in the session's turn, so calls record it in the order they run.
            let announced = announced.take();
            let client = client.or(announced);
            // Set by the web UI's API only: a client cannot claim it.
            let via_ui = access
                .as_ref()
                .is_some_and(super::http::RequestAccess::is_ui);
            let transport = match base {
                Some(_) => events::Transport::Http,
                None => events::Transport::Stdio,
            };
            let started = Instant::now();
            let outcome = match base {
                Some(base) => super::http::run_call(
                    &base,
                    &shared,
                    access,
                    client.as_ref(),
                    &tool,
                    &arguments,
                ),
                None => run_tool_prepared(&shared, &tool, &arguments, |ctx| {
                    // Over HTTP the config is read for each request; here for each call.
                    // The indexer thread logs what changed.
                    ctx.follow_repos();
                    if let Some(client) = &client {
                        ctx.set_client(client);
                    }
                }),
            };
            record_call(
                &shared,
                &tool,
                &arguments,
                &outcome,
                (transport, via_ui),
                started,
            );
            outcome
        })
        .await;
        outcome.unwrap_or_else(|join| {
            Err(Error::internal(format!(
                "tool {name} did not finish: {join}"
            )))
        })
    }

    /// Runs one UI curation call on this session: queued like a tool call, prepared
    /// like an HTTP tool call, recorded as `record_as`, and, when `write` succeeds,
    /// followed by an indexer nudge. `slot` is `note_append` for a write and `read`
    /// for a draft, so the call takes the same place a tool call of that kind takes.
    pub(crate) async fn run_job<F>(
        &self,
        kind: JobKind,
        arguments: Value,
        client: Option<Implementation>,
        access: Option<super::http::RequestAccess>,
        job: F,
    ) -> Result<Value>
    where
        F: FnOnce(&mut Ctx) -> Result<Value> + Send + 'static,
    {
        let outcome = self
            .run_job_blocking(kind, arguments, client, access, job)
            .await;
        if outcome.as_ref().is_err_and(Error::is_damaged_index) {
            self.signal.report_damage();
        }
        if kind.write && outcome.is_ok() {
            self.signal.nudge();
        }
        outcome.map_err(|e| crate::mcp::without_root_paths(&self.root, e))
    }

    async fn run_job_blocking<F>(
        &self,
        kind: JobKind,
        arguments: Value,
        client: Option<Implementation>,
        access: Option<super::http::RequestAccess>,
        job: F,
    ) -> Result<Value>
    where
        F: FnOnce(&mut Ctx) -> Result<Value> + Send + 'static,
    {
        let Some(counted) = self.calls.enter() else {
            return Err(session_busy());
        };
        let Some(running) = self.running.enter() else {
            return Err(Error::internal(
                "the server is stopping; the call was not run",
            ));
        };
        let admitted = async {
            let turn = self.calls.my_turn().await?;
            let place = self.slots.admit(kind.slot).await?;
            Ok::<_, Error>((turn, place))
        };
        let (turn, place) = admitted.await?;
        let shared = self.shared.clone();
        let announced = self.announced.clone();
        let base = self.base.clone();
        let outcome = tokio::task::spawn_blocking(move || {
            let _held = (counted, turn, place, running);
            let announced = announced.take();
            let client = client.or(announced);
            let via_ui = access
                .as_ref()
                .is_some_and(super::http::RequestAccess::is_ui);
            let transport = match base {
                Some(_) => events::Transport::Http,
                None => events::Transport::Stdio,
            };
            let started = Instant::now();
            let outcome = match base {
                Some(base) => super::http::run_prepared(
                    &base,
                    &shared,
                    access,
                    client.as_ref(),
                    kind.write,
                    job,
                ),
                None => run_prepared_job(&shared, kind.record_as, |ctx| {
                    if let Some(client) = &client {
                        ctx.set_client(client);
                    }
                    job(ctx)
                }),
            };
            record_call(
                &shared,
                kind.record_as,
                &arguments,
                &outcome,
                (transport, via_ui),
                started,
            );
            outcome
        })
        .await;
        outcome.unwrap_or_else(|join| {
            Err(Error::internal(format!(
                "{} did not finish: {join}",
                kind.record_as
            )))
        })
    }
}

impl ServerHandler for Handler {
    fn get_info(&self) -> ServerConfig {
        ServerConfig::new(ServerCapabilities::builder().enable_tools().build())
            .with_server_info(Implementation::new(SERVER_NAME, env!("CARGO_PKG_VERSION")))
    }

    async fn initialize(
        &self,
        request: InitializeRequestParams,
        context: RequestContext<RoleServer>,
    ) -> std::result::Result<InitializeResult, ErrorData> {
        // Up to protocol 2025-11-25 this is where a client says what it is. It is kept
        // for the session's next call, which records it on its own thread: waiting here
        // for the session's lock, or for a thread, would let a flood of `initialize`
        // requests in a busy session hold the runtime or every blocking thread.
        self.announced.set(request.client_info.clone());
        context.peer.set_peer_info(request.clone());
        self.negotiate_initialize(&request)
    }

    async fn list_tools(
        &self,
        _request: Option<PaginatedRequestParams>,
        _context: RequestContext<RoleServer>,
    ) -> std::result::Result<ListToolsResult, ErrorData> {
        Ok(ListToolsResult::with_all_items(self.tools.as_ref().clone()))
    }

    async fn call_tool(
        &self,
        request: CallToolRequestParams,
        context: RequestContext<RoleServer>,
    ) -> std::result::Result<CallToolResponse, ErrorData> {
        // From protocol 2026-07-28 the client names itself in each request's `_meta`.
        let client = context.client_info();
        let name = request.name.into_owned();
        let arguments = Value::Object(request.arguments.unwrap_or_default());
        let access = super::http::RequestAccess::of(&context);
        // A waiting call gives up its place when the client cancels it
        // (`notifications/cancelled`). A connection that closes is no cancel (MCP
        // 2025-06-18): over HTTP rmcp keeps the request, and the client may resume its
        // stream with `Last-Event-ID` and read the answer.
        let ct = context.ct.clone();
        let cancelled = async move { ct.cancelled().await };
        let outcome = self.run(name, arguments, client, access, cancelled).await;
        Ok(tool_result(outcome).into())
    }

    /// A request the protocol library could not read as one it knows. A `tools/call`
    /// whose `params` are malformed arrives here: it is answered as a failed tool call
    /// (contract 3.3), not as a method the server does not have.
    async fn on_custom_request(
        &self,
        request: CustomRequest,
        _context: RequestContext<RoleServer>,
    ) -> std::result::Result<CustomResult, ErrorData> {
        if request.method == "tools/call" {
            let failed = tool_result(Err(malformed_call(request.params.as_ref())));
            return serde_json::to_value(failed)
                .map(CustomResult)
                .map_err(|e| ErrorData::internal_error(e.to_string(), None));
        }
        Err(ErrorData::new(
            rmcp::model::ErrorCode::METHOD_NOT_FOUND,
            request.method,
            None,
        ))
    }
}

/// What is wrong with the `params` of a `tools/call` request that the protocol library
/// could not read: the field, and the reason.
pub(crate) fn malformed_call(params: Option<&Value>) -> Error {
    let Some(Value::Object(params)) = params else {
        return Error::invalid("tool", "a tools/call request needs params with a tool name");
    };
    match params.get("name") {
        Some(Value::String(_)) => {}
        Some(_) => return Error::invalid("tool", "the tool name must be a string"),
        None => return Error::invalid("tool", "a tools/call request needs the name of a tool"),
    }
    match params.get("arguments") {
        None | Some(Value::Null | Value::Object(_)) => {
            Error::invalid("arguments", "the request could not be read as a tool call")
        }
        Some(_) => Error::invalid(
            "arguments",
            "arguments must be a JSON object of the tool's parameters",
        ),
    }
}

// ---------------------------------------------------------------------------
// The indexer thread
// ---------------------------------------------------------------------------

#[derive(Default)]
struct SignalState {
    stop: bool,
    nudged: bool,
}

/// How the server talks to its indexer thread: stop, or look at the vault now.
#[derive(Default)]
pub(crate) struct Signal {
    state: Mutex<SignalState>,
    changed: Condvar,
    /// True once the server is closing: git subprocesses of the indexer are ended.
    closing: Arc<AtomicBool>,
    /// Set when a tool call or an index pass met a damaged index file.
    damaged: AtomicBool,
}

impl Signal {
    fn state(&self) -> MutexGuard<'_, SignalState> {
        self.state
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    pub(crate) fn stop(&self) {
        self.closing.store(true, Ordering::Relaxed);
        self.state().stop = true;
        self.changed.notify_all();
    }

    /// Says that an index file was found damaged, and wakes the indexer.
    pub(crate) fn report_damage(&self) {
        self.damaged.store(true, Ordering::Relaxed);
        self.nudge();
    }

    /// Whether damage was reported since the last call.
    fn take_damage(&self) -> bool {
        self.damaged.swap(false, Ordering::Relaxed)
    }

    /// The flag [`crate::git::cancel_when`] takes.
    fn closing(&self) -> Arc<AtomicBool> {
        self.closing.clone()
    }

    pub(crate) fn nudge(&self) {
        self.state().nudged = true;
        self.changed.notify_all();
    }

    pub(crate) fn stopped(&self) -> bool {
        self.state().stop
    }

    /// Sleeps for `timeout`, or until a nudge or a stop. Returns true when stopped.
    pub(crate) fn wait(&self, timeout: Duration) -> bool {
        let deadline = Instant::now() + timeout;
        let mut state = self.state();
        loop {
            if state.stop {
                return true;
            }
            if state.nudged {
                state.nudged = false;
                return false;
            }
            let now = Instant::now();
            if now >= deadline {
                return false;
            }
            state = self
                .changed
                .wait_timeout(state, deadline - now)
                .map(|(guard, _)| guard)
                .unwrap_or_else(|poisoned| poisoned.into_inner().0);
        }
    }
}

/// True when the catalog holds a vault pass of the vaults as they are now: the summary
/// the last pass stored equals the one the files give now. False when there is no
/// catalog, or it cannot be read: a pass then makes it.
fn vault_is_current(root: &Root) -> bool {
    let Ok(catalog) = crate::store::Catalog::open_ro(root) else {
        return false;
    };
    let indexed = crate::vault::indexed_summary(&catalog.conn).ok().flatten();
    indexed.is_some_and(|summary| summary == crate::vault::vaults_summary(root))
}

/// The background work of one server process.
struct Indexer {
    root: Root,
    shared: Shared,
    signal: Arc<Signal>,
    lease: Option<Arc<Lease>>,
    /// True once this process, while it held the lease, found its list of repositories
    /// to be that of the file on disk. Before that another holder may have indexed by a
    /// newer list, and a pass would delete what this one lacks.
    confirmed: bool,
    /// True once every repository and the catalog went through a first pass.
    synced: bool,
    last_poll: Option<Instant>,
    /// True when a full pass that is owed does not wait for the poll: files of the index
    /// went, or the config changed. Any such pass that begins, even one that then fails,
    /// has answered it.
    at_once: bool,
    /// Repositories whose last sync or remote check failed.
    failing: HashMap<String, Failing>,
    /// Repositories that were synced and the catalog was not told yet, because the pass
    /// could not write it, and when their remotes were asked, in Unix seconds. One that has
    /// failed since is in `failing` too.
    recovered: BTreeMap<String, Option<i64>>,
    /// When to look for damaged files again, and after how many repairs in a row that
    /// could not look at one or delete it.
    repair_again: Option<(Instant, u32)>,
    /// The failing repository that is being tried again right now, on a thread of its
    /// own, and where its result will arrive.
    retrying: Option<(String, std::sync::mpsc::Receiver<RepoSync>)>,
    /// The URL that retry asks.
    retry_url: Option<String>,
    /// Set when the config drops or replaces the entry that retry runs for: the retry
    /// then ends early and leaves the shard as it was, unless it had replaced it by an
    /// empty one ([`sync_repo`]). Each retry has one of its own.
    given_up: Arc<crate::git::GiveUp>,
    /// Repositories `exograph.toml` added or changed since the last pass over them.
    changed: BTreeSet<String>,
    /// True when `exograph.toml` stopped listing a repository whose rows and shard may
    /// still be in the index.
    unlisted: bool,
}

/// What is known of a repository that failed.
#[derive(Debug)]
struct Failing {
    /// How often in a row.
    times: u32,
    /// When to try again.
    retry_at: Instant,
    /// When the first of them was, in Unix seconds.
    since: i64,
    /// What went wrong the last time.
    error: String,
}

/// The longest a repository that keeps failing waits for its next try.
const LONGEST_BACKOFF: Duration = Duration::from_secs(15 * 60);

/// Syncs one repository; a failure is reported and returned as that repository's
/// result, as `store::sync_all` does.
fn sync_one(root: &Root, lease: &Lease, repo: &RepoConfig) -> RepoSync {
    match sync_repo(root, lease, repo, true) {
        Ok(done) => {
            let moved = done.refs.iter().filter(|r| r.moved()).count();
            if moved > 0 || done.cloned {
                log(format!(
                    "indexed {}: {moved} ref(s) moved, {} new file content(s)",
                    repo.id, done.new_blobs
                ));
            }
            done
        }
        Err(e) => {
            log(format!("could not sync {}: {e}", repo.id));
            RepoSync {
                repo_id: repo.id.clone(),
                error: Some(e.to_string()),
                // Now, not when the pass it is part of ends.
                failing_since: Some(crate::util::now_unix()),
                ..Default::default()
            }
        }
    }
}

impl Indexer {
    /// The pause between two ticks.
    fn tick_length(&self) -> Duration {
        Duration::from_secs(
            self.root
                .config
                .poll_seconds
                .clamp(1, VAULT_CHECK_SECONDS.max(1)),
        )
    }

    /// The indexer beside `ctx`, the process's own session. The lease that one may have
    /// is the indexer's alone until its list is confirmed, which it is here already
    /// unless the config changes or goes bad at this moment.
    fn start(root: Root, mut ctx: Ctx) -> (Indexer, Shared, Arc<Signal>) {
        let lease = ctx.shared_lease();
        ctx.give_up_lease();
        let shared: Shared = Arc::new(Mutex::new(ctx));
        let signal = Arc::new(Signal::default());
        let mut indexer = Indexer {
            root,
            shared: shared.clone(),
            signal: signal.clone(),
            lease,
            confirmed: false,
            synced: false,
            last_poll: None,
            at_once: false,
            failing: HashMap::new(),
            recovered: BTreeMap::new(),
            repair_again: None,
            retrying: None,
            retry_url: None,
            given_up: Arc::default(),
            changed: BTreeSet::new(),
            unlisted: false,
        };
        if let Some(lease) = indexer.lease.clone() {
            indexer.confirm_for(&lease);
        }
        (indexer, shared, signal)
    }

    fn poll_due(&self) -> bool {
        let every = Duration::from_secs(self.root.config.poll_seconds.max(1));
        self.last_poll.is_none_or(|at| at.elapsed() >= every)
    }

    fn run(mut self) {
        loop {
            if self.signal.stopped() {
                return;
            }
            // A panic in one pass, from a library on odd input, must not end indexing
            // for the life of the process.
            if let Err(panic) = catch_unwind(AssertUnwindSafe(|| self.tick())) {
                log(format!(
                    "an index pass panicked: {}",
                    panic_message(panic.as_ref())
                ));
            }
            if self.signal.wait(self.tick_length()) {
                return;
            }
        }
    }

    fn tick(&mut self) {
        if self.lease.as_ref().is_some_and(|lease| !lease.still_held()) {
            // `index/` was deleted under this process, lock file included. Whoever
            // locks the new file is the indexer now; this process asks like any other.
            log("the lock file of the indexer lease is gone; giving the lease up and asking again");
            lock(&self.shared).give_up_lease();
            self.lease = None;
            self.synced = false;
            self.at_once = true;
            // What a retry finds now is the new holder's to index. Should that be this
            // process, it builds everything again, whatever failed before; and should it
            // be another, this one does not see which of them recover.
            self.given_up.give_up();
            self.retry_url = None;
            self.failing.clear();
            self.recovered.clear();
        }
        self.follow_config();
        if self.lease.is_none() {
            match Lease::try_acquire(&self.root) {
                Ok(Some(lease)) => {
                    self.lease = Some(Arc::new(lease));
                    // Read under the lease: from now on nobody else indexes.
                    self.confirmed = false;
                    self.follow_config();
                }
                Ok(None) => {
                    // Its holder catches up; a full pass comes first if this process
                    // ever takes over.
                    self.caught_up();
                    return;
                }
                Err(e) => {
                    self.caught_up();
                    log(format!("could not ask for the indexer lease: {e}"));
                    return;
                }
            }
        }
        let Some(lease) = self.lease.clone() else {
            return;
        };
        // Not even a repair or a vault pass before that: each may delete an index file,
        // which could not be built again yet. Another process may be able to read the
        // file, so the lease is free until the next tick.
        if !self.confirmed {
            if !self.confirm_for(&lease) {
                self.lease = None;
                self.caught_up();
                return;
            }
            log("took the indexer lease; this process indexes now");
        }
        let again = self
            .repair_again
            .is_some_and(|(at, _)| at <= Instant::now());
        if self.signal.take_damage() || again {
            self.repair(&lease);
        }
        self.collect_retry(&lease);
        if !self.synced {
            // A first pass that failed is tried again at the pace of the poll, not at
            // every tick: it fetches every repository.
            // One with a very long poll does not wait as long for what is owed.
            let long = |at: Instant| at.elapsed() >= LONGEST_BACKOFF;
            if self.at_once || self.poll_due() || self.last_poll.is_some_and(long) {
                self.first_sync(&lease);
            }
            // The vault does not wait for a first pass that keeps failing.
            if !self.synced && !self.signal.stopped() {
                self.check_vault(&lease);
            }
            return;
        }
        self.sync_changed(&lease);
        // Unless that failed and a full pass is owed: a later tick does it.
        if self.synced && self.poll_due() {
            self.poll(&lease);
        }
        self.start_retry(&lease);
        self.check_vault(&lease);
    }

    /// Confirms the list under `lease`. Only then do the sessions have the lease too, and
    /// index what they write.
    fn confirm_for(&mut self, lease: &Arc<Lease>) -> bool {
        if self.confirm(|| std::thread::sleep(CONFIG_SETTLE)) {
            // The pause, and a call that has the session, leave time to lose it.
            let mut session = lock(&self.shared);
            if lease.still_held() {
                session.adopt_lease(lease.clone());
                self.confirmed = true;
            }
        }
        self.confirmed
    }

    /// Whether the list in force is that of the file, now and again after `pause`: a file
    /// that is being saved can hold, for a moment, just what this process knew before.
    /// What it found before it had the lease counts for neither look.
    fn confirm(&mut self, pause: impl FnOnce()) -> bool {
        self.follow_config();
        if !self.root.config_is_current() {
            return false;
        }
        let list = self.root.config.repos.clone();
        pause();
        self.follow_config();
        self.root.config_is_current() && self.root.config.repos == list
    }

    /// Reads `exograph.toml` again ([`Root::refresh_repos`]) and notes what the passes of
    /// this tick have to catch up with. A process without the lease does it too: its
    /// list is current when it takes the lease over.
    fn follow_config(&mut self) {
        let refused = self.root.config_refused().map(str::to_string);
        let before = self.root.config.repos.clone();
        let RepoChanges { changed, removed } = self.root.refresh_repos();
        if self.root.config_refused() != refused.as_deref() {
            log(match self.root.config_refused() {
                Some(why) => format!(
                    "exograph.toml changed and cannot be used, so the last good one stays in force: {why}"
                ),
                None => "exograph.toml can be used again".to_string(),
            });
        }
        if changed.is_empty() && removed.is_empty() {
            return;
        }
        log(format!(
            "the repositories of exograph.toml changed: {} added or changed, {} removed",
            changed.len(),
            removed.len()
        ));
        for id in changed.iter().chain(&removed) {
            let old = before.iter().find(|repo| repo.id == *id);
            let new = self.root.config.repo(id);
            if old.map(|repo| &repo.url) != new.map(|repo| &repo.url) {
                // What is known of it was of another remote, or nobody asks. That a failure
                // was over by then stays true until the catalog has it.
                self.failing.remove(id);
                if let Some(asked_at) = self.recovered.get_mut(id) {
                    *asked_at = None;
                }
            } else if let Some(failing) = self.failing.get_mut(id) {
                // The same remote is asked for other refs: at once, and if it fails
                // again, it has failed since then.
                failing.times = 0;
                failing.retry_at = Instant::now();
            }
        }
        // A pass that failed waits for the poll; one over a new list does not.
        self.at_once = true;
        if self
            .being_retried()
            .is_some_and(|id| removed.contains(id) || changed.contains(id))
        {
            self.given_up.give_up();
        }
        self.unlisted |= !removed.is_empty();
        for id in &removed {
            self.changed.remove(id);
        }
        self.changed.extend(changed);
    }

    /// The id of the repository a retry is running for.
    fn being_retried(&self) -> Option<&String> {
        self.retrying.as_ref().map(|(id, _)| id)
    }

    /// Forgets the config changes a pass has caught up with: all but the repository
    /// that a retry still runs for, with the entry it had before.
    fn caught_up(&mut self) {
        let retried = self.being_retried().cloned();
        self.changed.retain(|id| Some(id) == retried.as_ref());
        self.unlisted = false;
    }

    /// Syncs what `exograph.toml` added or changed, and drops from the index what it no
    /// longer lists, without waiting for the next poll.
    fn sync_changed(&mut self, lease: &Lease) {
        let root = self.root.clone();
        let repos: Vec<&RepoConfig> = self
            .changed
            .iter()
            .filter(|id| Some(*id) != self.being_retried())
            .filter_map(|id| root.config.repo(id))
            .collect();
        if repos.is_empty() && !self.unlisted {
            return;
        }
        self.at_once = false;
        // Unless this pass does its work, a full one is owed, at the pace of the poll, as
        // after a first pass that failed. Noted first: a panic does not come back here.
        self.caught_up();
        self.synced = false;
        let polled = self.last_poll.replace(Instant::now());
        if self.sync(lease, &repos) {
            self.synced = true;
            self.last_poll = polled;
        }
    }

    /// Tries one failing repository again, when one is due and none is being tried: on
    /// a thread of its own, so that a remote which stalls every time costs the other
    /// repositories nothing. Its result is picked up by [`Indexer::collect_retry`].
    fn start_retry(&mut self, lease: &Arc<Lease>) {
        if self.retrying.is_some() || self.signal.stopped() {
            return;
        }
        let now = Instant::now();
        let mut due: Vec<&String> = self
            .failing
            .iter()
            .filter(|(_, failing)| failing.retry_at <= now)
            .map(|(id, _)| id)
            .collect();
        due.sort();
        let Some(repo) = due
            .first()
            .and_then(|id| self.root.config.repo(id))
            .cloned()
        else {
            return;
        };
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        let (root, lease, signal) = (self.root.clone(), lease.clone(), self.signal.clone());
        let id = repo.id.clone();
        self.retry_url = Some(repo.url.clone());
        self.given_up = Arc::default();
        let given_up = self.given_up.clone();
        let started = std::thread::Builder::new()
            .name("exograph-retry".into())
            .spawn(move || {
                crate::git::cancel_when(signal.closing());
                crate::git::give_up_when(given_up);
                let done = sync_one(&root, &lease, &repo);
                let _ = done_tx.send(done);
                // The indexer picks the result up now, not at its next tick.
                signal.nudge();
            });
        match started {
            Ok(_) => self.retrying = Some((id, done_rx)),
            Err(e) => log(format!("could not start a thread to sync {id} again: {e}")),
        }
    }

    /// Takes the result of a retry that has finished: the repository has recovered or
    /// waits longer, and the catalog learns what happened.
    fn collect_retry(&mut self, lease: &Lease) {
        let Some((id, result)) = &self.retrying else {
            return;
        };
        let done = match result.try_recv() {
            Ok(done) => done,
            Err(std::sync::mpsc::TryRecvError::Empty) => return,
            Err(std::sync::mpsc::TryRecvError::Disconnected) => RepoSync {
                repo_id: id.clone(),
                error: Some("the retry ended without a result".to_string()),
                ..Default::default()
            },
        };
        self.retrying = None;
        if self.given_up.given_up() || !lease.still_held() {
            // The config dropped or replaced its entry, or the lease was lost: the
            // result counts for nothing, and the passes after this see to what is
            // listed now, a full pass that is owed at once.
            let listed = self.root.config.repo(&done.repo_id);
            // One that had committed before that, under this lease, was the end of the
            // failure. What its remote answered holds if that is still the one to ask.
            if let Some(asked) = self.retry_url.take()
                && done.error.is_none()
                && lease.still_held()
            {
                let same = listed.is_some_and(|repo| repo.url == asked);
                if same {
                    self.failing.remove(&done.repo_id);
                }
                let asked_at = done.asked_at.filter(|_| same);
                self.recovered.insert(done.repo_id.clone(), asked_at);
            }
            if listed.is_some() {
                self.changed.insert(done.repo_id);
            } else {
                self.unlisted = true;
            }
            self.at_once = true;
            return;
        }
        self.note_outcome(&done);
        if let Err(e) = self.write_catalog(lease, vec![done]) {
            log(format!("could not update the catalog: {e}"));
            // The poll finds a repository whose shard is current in order, so a full
            // pass brings the catalog up to date. One that is owed already is not put off.
            if self.synced {
                self.synced = false;
                self.last_poll = Some(Instant::now());
            }
            if e.is_damaged_index() {
                self.signal.report_damage();
            }
        }
    }

    /// Runs `work` on a thread of its own and keeps the vault index current while it
    /// runs, so that a long fetch or a large repository does not hold back new notes.
    /// `None` when the work panicked.
    fn beside_the_vault<T: Send>(
        &mut self,
        lease: &Lease,
        work: impl FnOnce() -> T + Send,
    ) -> Option<T> {
        let closing = self.signal.closing();
        let pause = self.tick_length();
        std::thread::scope(|scope| {
            let (done_tx, done_rx) = std::sync::mpsc::channel::<()>();
            let worker = scope.spawn(move || {
                crate::git::cancel_when(closing);
                let result = work();
                let _ = done_tx.send(());
                result
            });
            // Until the worker says it is done, or went away without saying so.
            while let Err(std::sync::mpsc::RecvTimeoutError::Timeout) = done_rx.recv_timeout(pause)
            {
                if !self.signal.stopped() {
                    self.check_vault(lease);
                }
            }
            match worker.join() {
                Ok(result) => Some(result),
                Err(panic) => {
                    log(format!(
                        "an index pass panicked: {}",
                        panic_message(panic.as_ref())
                    ));
                    None
                }
            }
        })
    }

    /// How long to wait after a failure that `before` others came before.
    fn backoff(&self, before: u32) -> Duration {
        // At most a year, which can still be added to the time it is now.
        let poll = Duration::from_secs(self.root.config.poll_seconds.clamp(1, 365 * 86_400));
        poll.saturating_mul(1u32 << before.min(10))
            .min(LONGEST_BACKOFF.max(poll))
    }

    /// Notes which repositories failed and which recovered. A repository that keeps
    /// failing is tried less and less often, so that one remote which stalls every
    /// time does not take a share of every pass.
    fn note_outcome(&mut self, done: &RepoSync) {
        let repo_id = &done.repo_id;
        let Some(error) = &done.error else {
            self.failing.remove(repo_id);
            self.recovered.insert(repo_id.clone(), done.asked_at);
            return;
        };
        let (count, since) = match self.failing.get(repo_id) {
            Some(failing) => (failing.times, failing.since),
            None => (0, done.failing_since.unwrap_or_else(crate::util::now_unix)),
        };
        let failing = Failing {
            times: count + 1,
            retry_at: Instant::now() + self.backoff(count),
            since,
            error: error.clone(),
        };
        self.failing.insert(repo_id.clone(), failing);
    }

    /// Repositories that failed lately and are not due for another try yet.
    #[cfg(test)]
    fn backing_off(&self) -> Vec<String> {
        let now = Instant::now();
        self.failing
            .iter()
            .filter(|(_, failing)| failing.retry_at > now)
            .map(|(id, _)| id.clone())
            .collect()
    }

    /// Syncs the given repositories and then the catalog, which also indexes the vault.
    /// Returns false when it was stopped or the catalog could not be written.
    fn sync(&mut self, lease: &Lease, repos: &[&RepoConfig]) -> bool {
        let root = self.root.clone();
        let signal = self.signal.clone();
        // A repository that is being tried again on its own thread is left to it.
        let elsewhere = self.retrying.as_ref().map(|(id, _)| id.clone());
        let repos: Vec<&RepoConfig> = repos
            .iter()
            .copied()
            .filter(|repo| elsewhere.as_ref() != Some(&repo.id))
            .collect();
        let synced = self.beside_the_vault(lease, || {
            let mut synced = Vec::with_capacity(repos.len());
            for repo in &repos {
                if signal.stopped() {
                    break;
                }
                synced.push(sync_one(&root, lease, repo));
            }
            synced
        });
        let Some(synced) = synced else {
            return false;
        };
        if !lease.still_held() {
            // What failed may have failed for that alone: the next tick starts over.
            return false;
        }
        for done in &synced {
            self.note_outcome(done);
        }
        if self.signal.stopped() {
            return false;
        }
        match self.write_catalog(lease, synced) {
            // The pass stored the vault summary it started from in the catalog, so a
            // file that changed during it is seen as a change on the next tick.
            Ok(_) => true,
            Err(e) => {
                log(format!("could not update the catalog: {e}"));
                if e.is_damaged_index() {
                    // A shard the catalog reads is damaged: found and rebuilt at the
                    // next tick.
                    self.signal.report_damage();
                }
                false
            }
        }
    }

    /// Brings the catalog up to date after repositories were synced. It is told of every
    /// failure that lasts and every recovery, not only of these: the pass that met one
    /// may have been unable to write it down.
    fn write_catalog(
        &mut self,
        lease: &Lease,
        mut synced: Vec<RepoSync>,
    ) -> Result<crate::vault::VaultStats> {
        for (repo_id, failing) in &self.failing {
            let recovered = self.recovered.contains_key(repo_id);
            let asked_at = self.recovered.get(repo_id).copied().flatten();
            match synced.iter_mut().find(|done| done.repo_id == *repo_id) {
                Some(done) => {
                    done.failing_since = Some(failing.since);
                    done.recovered = recovered;
                    done.asked_at = done.asked_at.or(asked_at);
                }
                None => synced.push(RepoSync {
                    repo_id: repo_id.clone(),
                    error: Some(failing.error.clone()),
                    failing_since: Some(failing.since),
                    recovered,
                    asked_at,
                    ..Default::default()
                }),
            }
        }
        for (repo_id, asked_at) in &self.recovered {
            if synced.iter().all(|done| done.repo_id != *repo_id) {
                synced.push(RepoSync {
                    repo_id: repo_id.clone(),
                    recovered: true,
                    asked_at: *asked_at,
                    ..Default::default()
                });
            }
        }
        let vault = sync_catalog(&self.root, lease, &synced)?;
        self.recovered.clear();
        Ok(vault)
    }

    /// Deletes every index file SQLite finds damaged and has the next pass build them
    /// again. Run when a tool call or an index pass met a damaged file.
    fn repair(&mut self, lease: &Lease) {
        let (removed, done) = crate::store::db::remove_damaged(&self.root, lease);
        // What could not be looked at may be damaged, and nobody need report it again.
        let failed = self.repair_again.take().map_or(0, |(_, times)| times);
        if let Err(e) = done {
            log(format!("could not check or remove an index file: {e}"));
            self.repair_again = Some((Instant::now() + self.backoff(failed), failed + 1));
        }
        if removed.is_empty() {
            return;
        }
        if removed.catalog {
            log("the catalog was damaged; it was deleted and is being rebuilt");
        }
        for repo_id in &removed.shards {
            log(format!(
                "the index of {repo_id} was damaged; it was deleted and is being rebuilt"
            ));
            // Not left out of that pass, even if it failed lately.
            if let Some(failing) = self.failing.get_mut(repo_id) {
                failing.retry_at = Instant::now();
            }
            // Whatever a retry of it did or met was before that.
            if self.being_retried() == Some(repo_id) {
                self.given_up.give_up();
            }
        }
        // A full pass: unchanged repositories cost a fetch and nothing more.
        self.synced = false;
        self.at_once = true;
    }

    fn first_sync(&mut self, lease: &Lease) {
        self.at_once = false;
        self.last_poll = Some(Instant::now());
        let root = self.root.clone();
        // One that failed lately waits for its turn, so that a remote which stalls does
        // not hold up a pass that is owed for another reason. It is not left to
        // [`Indexer::start_retry`] alone, which runs only once a full pass is done.
        let now = Instant::now();
        let repos: Vec<&RepoConfig> = root
            .config
            .repos
            .iter()
            .filter(|repo| {
                let failing = self.failing.get(&repo.id);
                failing.is_none_or(|failing| failing.retry_at <= now)
            })
            .collect();
        if self.sync(lease, &repos) {
            self.caught_up();
            self.synced = true;
            self.last_poll = Some(Instant::now());
        }
    }

    fn poll(&mut self, lease: &Lease) {
        self.last_poll = Some(Instant::now());
        let root = self.root.clone();
        // A repository that failed is not asked here at all: it is tried again on a
        // thread of its own ([`Indexer::start_retry`]), so that asking it cannot hold
        // up the ones that answer.
        let mut skip: Vec<String> = self.failing.keys().cloned().collect();
        skip.extend(self.being_retried().cloned());
        skip.sort();
        let polled = self.beside_the_vault(lease, || poll_remotes_except(&root, lease, &skip));
        let Polled { behind, failed } = match polled {
            Some(Ok(polled)) => polled,
            Some(Err(e)) => {
                log(format!("could not poll the remotes: {e}"));
                return;
            }
            None => return,
        };
        for done in &failed {
            let message = done.error.as_deref().unwrap_or_default();
            log(format!(
                "could not ask the remote of {}: {message}",
                done.repo_id
            ));
            self.note_outcome(done);
        }
        if behind.is_empty() {
            return;
        }
        let repos: Vec<&RepoConfig> = behind
            .iter()
            .filter_map(|id| root.config.repo(id))
            .collect();
        // A catalog that could not be written is owed a full pass, at the next poll. The
        // next answer of a remote may be what the catalog still has, and the shard not.
        self.synced = self.sync(lease, &repos);
    }

    /// Runs a vault pass when the vault summary differs from the one the last pass
    /// stored in the catalog. The catalog holds it, not this process: a catalog that was
    /// deleted, or made again, has none, and is filled again at once.
    fn check_vault(&mut self, lease: &Lease) {
        if vault_is_current(&self.root) {
            return;
        }
        match sync_vault(&self.root, lease) {
            Ok(_) => {}
            Err(e) => {
                log(format!("could not index the vault: {e}"));
                if e.is_damaged_index() {
                    self.signal.report_damage();
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------
// serve
// ---------------------------------------------------------------------------

/// Serves the eight tools to one MCP client over stdio until the client disconnects.
///
/// The process takes the indexer lease if it is free and then keeps the index current
/// in the background: one full sync at start, a poll of the remotes every
/// `[fetch] poll_seconds` with a sync of each repository that is behind, and a pass over
/// the vault whenever its files change. A process that does not get the lease serves
/// from the index the holder maintains, and asks for the lease again at every tick, so
/// that indexing goes on when the holder exits.
///
/// A tool result is returned as `structuredContent` with the same JSON repeated in one
/// text block, and a failed call as `isError: true` with [`Error::to_json`] (contract
/// sections 3 and 3.3). The client's name and version go into [`Ctx::client`].
///
/// `caller` is fixed for the whole session; the handler reads it, and the vaults it
/// reaches, from [`Ctx::caller`] and [`Ctx::reach`].
pub fn serve(root: Root, caller: Option<Caller>) -> Result<()> {
    let tools = Arc::new(mcp_tools()?);
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .map_err(|e| Error::io("start the async runtime", e))?;
    // Before the indexer starts: a stop during its first clone is a clean shutdown.
    let mut stop = {
        let _inside = runtime.enter();
        Stop::listen()?
    };
    let ctx = Ctx::open_as(root.clone(), caller, true)?;
    let background = start_background(root.clone(), ctx)?;
    log(format!(
        "serving {} as {}",
        root.dir().display(),
        lock(&background.shared).role.as_str()
    ));
    let handler = Handler {
        shared: background.shared.clone(),
        root: root.clone(),
        tools,
        signal: background.signal.clone(),
        running: background.calls.clone(),
        base: None,
        slots: Arc::new(CallSlots::default()),
        calls: Arc::new(SessionCalls::stdio()),
        announced: Arc::default(),
    };
    let served = runtime
        .block_on(stop.run_until(serve_stdio(handler)))
        .unwrap_or(Ok(()));
    close_running(&runtime, &root, &background.calls, CALLS_GRACE);
    background.stop();
    // A read of standard input that is still pending cannot be cancelled; the runtime
    // is left behind and not waited for.
    runtime.shutdown_background();
    served
}

/// The session a server process opened, and the indexer thread beside it.
pub(crate) struct Background {
    pub(crate) shared: Shared,
    pub(crate) signal: Arc<Signal>,
    /// The tool calls of the process that are running.
    pub(crate) calls: Arc<Calls>,
    done: std::sync::mpsc::Receiver<()>,
}

impl Background {
    /// Tells the indexer to stop, and gives a running pass a moment to finish.
    pub(crate) fn stop(self) {
        self.signal.stop();
        let _ = self.done.recv_timeout(SHUTDOWN_GRACE);
    }
}

/// Starts the indexer thread for `ctx`, the process's own session.
pub(crate) fn start_background(root: Root, ctx: Ctx) -> Result<Background> {
    let (indexer, shared, signal) = Indexer::start(root, ctx);
    let (done_tx, done_rx) = std::sync::mpsc::channel::<()>();
    std::thread::Builder::new()
        .name("exograph-indexer".into())
        .spawn(move || {
            indexer.run();
            let _ = done_tx.send(());
        })
        .map_err(|e| Error::io("start the indexer thread", e))?;
    Ok(Background {
        shared,
        signal,
        calls: Arc::default(),
        done: done_rx,
    })
}

async fn serve_stdio(handler: Handler) -> Result<()> {
    let input = Input {
        inner: tokio::io::stdin(),
        calls: handler.running.clone(),
    };
    let running = match handler.serve((input, tokio::io::stdout())).await {
        Ok(running) => running,
        // The client went away before it said anything: nothing to serve.
        Err(ServerInitializeError::ConnectionClosed(_)) => return Ok(()),
        Err(e) => return Err(Error::internal(format!("the MCP handshake failed: {e}"))),
    };
    match running.waiting().await {
        Ok(_) => Ok(()),
        Err(e) => Err(Error::internal(format!("the MCP service stopped: {e}"))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::git::testkit::TestRepo;
    use crate::mcp::TOOL_NAMES;
    use crate::mcp::types::Role;
    use crate::store::testkit::{self, TestRoot};
    use crate::store::{Shard, heads};
    use serde_json::json;

    fn find_key(value: &Value, wanted: &[&str]) -> Option<String> {
        match value {
            Value::Object(map) => map.iter().find_map(|(k, v)| {
                if wanted.contains(&k.as_str()) {
                    Some(k.clone())
                } else {
                    find_key(v, wanted)
                }
            }),
            Value::Array(items) => items.iter().find_map(|v| find_key(v, wanted)),
            _ => None,
        }
    }

    #[test]
    fn the_tools_are_listed_as_the_contract_file_has_them() {
        let tools = mcp_tools().unwrap();
        let names: Vec<&str> = tools.iter().map(|t| t.name.as_ref()).collect();
        assert_eq!(names, TOOL_NAMES);
        // What a client receives: the serialised list.
        let listed = serde_json::to_value(ListToolsResult::with_all_items(tools)).unwrap();
        let contract: Value = serde_json::from_str(crate::mcp::TOOLS_V2_JSON).unwrap();
        for tool in listed["tools"].as_array().unwrap() {
            let name = tool["name"].as_str().unwrap();
            let source = &contract["tools"][name];
            assert_eq!(tool["description"], source["description"], "{name}");
            assert_eq!(tool["annotations"], source["annotations"], "{name}");
            let schema = &tool["inputSchema"];
            assert_eq!(schema["type"], "object", "{name}");
            assert_eq!(
                find_key(
                    schema,
                    &["additionalProperties", "uniqueItems", "minProperties"]
                ),
                None,
                "{name}: validation-only keywords are not announced"
            );
            assert_eq!(
                find_key(schema, &["$ref", "oneOf", "anyOf", "allOf", "$defs"]),
                None,
                "{name}: no reference or combinator reaches a client"
            );
            assert!(tool.get("outputSchema").is_none(), "{name}");
        }
        let append = listed["tools"]
            .as_array()
            .unwrap()
            .iter()
            .find(|t| t["name"] == "note_append")
            .unwrap();
        assert_eq!(
            append["annotations"],
            json!({"readOnlyHint": false, "destructiveHint": false,
                   "idempotentHint": false, "openWorldHint": false})
        );
    }

    #[test]
    fn the_server_names_itself() {
        let (_tmp, t) = bare_root();
        let handler = Handler {
            shared: Arc::new(Mutex::new(
                testkit::open(t.root.clone(), None, false).unwrap(),
            )),
            root: t.root.clone(),
            tools: Arc::new(mcp_tools().unwrap()),
            signal: Arc::new(Signal::default()),
            running: Arc::default(),
            base: None,
            slots: Arc::new(CallSlots::default()),
            calls: Arc::new(SessionCalls::stdio()),
            announced: Arc::default(),
        };
        let info = serde_json::to_value(handler.get_info()).unwrap();
        assert_eq!(info["serverInfo"]["name"], "exograph");
        assert_eq!(info["serverInfo"]["version"], env!("CARGO_PKG_VERSION"));
        assert!(info["capabilities"]["tools"].is_object());
        assert!(info["capabilities"].get("resources").is_none());
        assert!(info["capabilities"].get("prompts").is_none());

        // What `initialize` said is recorded by the next call.
        handler
            .announced
            .set(Implementation::new("claude-code", "2.1.332"));
        let answer = current_thread().block_on(handler.run(
            "status".into(),
            json!({}),
            None,
            None,
            std::future::pending(),
        ));
        assert!(answer.is_ok(), "{answer:?}");
        assert_eq!(
            lock(&handler.shared).client.as_deref(),
            Some("claude-code 2.1.332")
        );
        // A client the call names itself wins over what `initialize` said.
        handler.announced.set(Implementation::new("other", "1"));
        let named = Implementation::new("named", "2");
        let answer = current_thread().block_on(handler.run(
            "status".into(),
            json!({}),
            Some(named),
            None,
            std::future::pending(),
        ));
        assert!(answer.is_ok(), "{answer:?}");
        assert_eq!(lock(&handler.shared).client.as_deref(), Some("named 2"));
        assert!(handler.announced.take().is_none(), "the call took it");
    }

    fn handler_of(t: &TestRoot) -> Handler {
        Handler {
            shared: Arc::new(Mutex::new(
                testkit::open(t.root.clone(), None, false).unwrap(),
            )),
            root: t.root.clone(),
            tools: Arc::new(mcp_tools().unwrap()),
            signal: Arc::new(Signal::default()),
            running: Arc::default(),
            base: None,
            slots: Arc::new(CallSlots::default()),
            calls: Arc::new(SessionCalls::hosted()),
            announced: Arc::default(),
        }
    }

    fn current_thread() -> tokio::runtime::Runtime {
        tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap()
    }

    /// A current-thread runtime that counts the threads it starts: its blocking threads,
    /// since the runtime's own thread is the caller's.
    fn counting_threads() -> (tokio::runtime::Runtime, Arc<AtomicUsize>) {
        let started = Arc::new(AtomicUsize::new(0));
        let counter = started.clone();
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .on_thread_start(move || {
                counter.fetch_add(1, Ordering::SeqCst);
            })
            .build()
            .unwrap();
        (runtime, started)
    }

    /// The calls a hosted session may have in progress: one running, the rest queued.
    const SESSION_LIMIT: usize = 1 + MAX_WAITING_CALLS;

    /// Waits on the runtime, yielding, until `calls` has `n` in progress.
    async fn until_in_progress(calls: &SessionCalls, n: usize) {
        while calls.in_progress.load(Ordering::SeqCst) != n {
            tokio::task::yield_now().await;
        }
    }

    /// Waits until a call has taken what `announced` held. The call does so on a thread
    /// of its own, so this sleeps between looks and leaves it the processor.
    async fn until_taken(announced: &Announced) {
        while announced.guard().is_some() {
            tokio::time::sleep(Duration::from_millis(1)).await;
        }
    }

    /// Calls sent at once in one session are queued, not refused, and all answered once
    /// the running one ends, as an MCP client that sends parallel calls needs. While the
    /// session's lock is held, the queued calls hold neither the runtime's one thread
    /// nor a blocking thread: only the running call has one. A call past
    /// [`MAX_WAITING_CALLS`] is refused at once (audit P1 S-1, S-5).
    #[test]
    fn parallel_calls_of_a_session_are_queued_without_a_thread_and_all_answered() {
        let (_tmp, t) = bare_root();
        let handler = handler_of(&t);
        let busy = lock(&handler.shared);
        let (tx, rx) = std::sync::mpsc::channel();
        let h = handler.clone();
        let runner = std::thread::spawn(move || {
            let (runtime, started) = counting_threads();
            runtime.block_on(async move {
                h.announced.set(Implementation::new("before", "1"));
                let client = Implementation::new("claude-code", "2.1.332");
                let mut calls = Vec::new();
                for n in 0..SESSION_LIMIT {
                    let h = h.clone();
                    let client = (n == 0).then(|| client.clone());
                    calls.push(tokio::spawn(async move {
                        h.run(
                            "status".into(),
                            json!({}),
                            client,
                            None,
                            std::future::pending(),
                        )
                        .await
                    }));
                }
                until_in_progress(&h.calls, SESSION_LIMIT).await;
                // The running call takes what was announced on its blocking thread, which
                // may start late: the flood comes after that, so it is left for the next
                // call.
                until_taken(&h.announced).await;
                // A flood of what `initialize` does, while the session is busy: none of
                // it waits for the session.
                for n in 0..10_000 {
                    h.announced.set(Implementation::new("flood", n.to_string()));
                }
                let past = h
                    .run(
                        "status".into(),
                        json!({}),
                        None,
                        None,
                        std::future::pending(),
                    )
                    .await;
                tx.send(Err((past, started.load(Ordering::SeqCst))))
                    .unwrap();
                for call in calls {
                    tx.send(Ok(call.await.unwrap())).unwrap();
                }
            });
        });
        let Err((past, threads)) = rx
            .recv_timeout(Duration::from_secs(60))
            .expect("the runtime thread waited for the session's lock")
        else {
            panic!("a queued call was answered while the session was busy");
        };
        let refused = past.unwrap_err();
        assert_eq!(refused.code(), "refused");
        assert!(refused.to_string().contains("waiting"), "{refused}");
        assert!(
            threads <= 1,
            "{SESSION_LIMIT} calls of one busy session started {threads} threads"
        );
        drop(busy);
        for _ in 0..SESSION_LIMIT {
            let answer = rx.recv_timeout(Duration::from_secs(60)).unwrap().unwrap();
            assert!(answer.is_ok(), "{answer:?}");
        }
        runner.join().unwrap();
        assert_eq!(handler.calls.in_progress.load(Ordering::SeqCst), 0);
        // The first call recorded the client it named; the next one to run, what the
        // flood of `initialize` said last.
        assert_eq!(lock(&handler.shared).client.as_deref(), Some("flood 9999"));
        assert!(handler.announced.take().is_none());
    }

    /// A queued call that is cancelled (`notifications/cancelled`), or whose future is
    /// dropped (its task aborted), gives its place in the queue back at once, while the
    /// running call still runs; the place is then free for another call. A connection
    /// that closes is neither: the call keeps its place (`tests/mcp_http.rs`,
    /// `a_waiting_call_whose_client_hangs_up_keeps_its_place_and_is_answered_on_resume`).
    #[test]
    fn a_waiting_call_that_is_cancelled_or_dropped_gives_up_its_place() {
        let (_tmp, t) = bare_root();
        let handler = handler_of(&t);
        let busy = lock(&handler.shared);
        let (tx, rx) = std::sync::mpsc::channel();
        let h = handler.clone();
        let runner = std::thread::spawn(move || {
            current_thread().block_on(async move {
                let (cancel, cancelled) = tokio::sync::watch::channel(false);
                let call = |cancellable: bool| {
                    let h = h.clone();
                    let mut cancelled = cancelled.clone();
                    tokio::spawn(async move {
                        let cancelled = async move {
                            if cancellable {
                                let _ = cancelled.wait_for(|c| *c).await;
                            } else {
                                std::future::pending::<()>().await;
                            }
                        };
                        h.run("status".into(), json!({}), None, None, cancelled)
                            .await
                    })
                };
                let mut calls: Vec<_> = (0..SESSION_LIMIT - 2).map(|_| call(false)).collect();
                let to_cancel = call(true);
                let to_drop = call(false);
                until_in_progress(&h.calls, SESSION_LIMIT).await;
                cancel.send(true).unwrap();
                let gave_up = to_cancel.await.unwrap();
                tx.send(Some(gave_up)).unwrap();
                until_in_progress(&h.calls, SESSION_LIMIT - 1).await;
                // The place is free again: the next call is queued, not refused.
                calls.push(call(false));
                until_in_progress(&h.calls, SESSION_LIMIT).await;
                to_drop.abort();
                let _ = to_drop.await;
                until_in_progress(&h.calls, SESSION_LIMIT - 1).await;
                calls.push(call(false));
                until_in_progress(&h.calls, SESSION_LIMIT).await;
                tx.send(None).unwrap();
                for call in calls {
                    let answer = call.await.unwrap();
                    assert!(answer.is_ok(), "{answer:?}");
                }
            });
        });
        let gave_up = rx
            .recv_timeout(Duration::from_secs(60))
            .expect("a cancelled call kept waiting for the session")
            .unwrap();
        let error = gave_up.unwrap_err();
        assert_eq!(error.code(), "refused");
        assert!(error.to_string().contains("cancelled"), "{error}");
        assert!(
            rx.recv_timeout(Duration::from_secs(60))
                .expect("a dropped call kept its place")
                .is_none()
        );
        drop(busy);
        runner.join().unwrap();
        assert_eq!(handler.calls.in_progress.load(Ordering::SeqCst), 0);
    }

    /// A call waiting its turn is counted among the process's calls from when it
    /// arrives, so a closing server waits for it. Once the server takes no more
    /// requests, a cancel (rmcp cancels every unanswered request at the end of input)
    /// no longer takes it out of its queue, and a call that arrives then is not run.
    /// When the running call ends, the waiting one runs and is answered.
    #[test]
    fn a_closing_server_waits_for_a_call_waiting_its_turn() {
        let (_tmp, t) = bare_root();
        let handler = handler_of(&t);
        let busy = lock(&handler.shared);
        let (tx, rx) = std::sync::mpsc::channel();
        let h = handler.clone();
        let runner = std::thread::spawn(move || {
            current_thread().block_on(async move {
                let (cancel, cancelled) = tokio::sync::watch::channel(false);
                let call = || {
                    let h = h.clone();
                    let mut cancelled = cancelled.clone();
                    tokio::spawn(async move {
                        let cancelled = async move {
                            let _ = cancelled.wait_for(|c| *c).await;
                        };
                        h.run("status".into(), json!({}), None, None, cancelled)
                            .await
                    })
                };
                let running = call();
                until_in_progress(&h.calls, 1).await;
                let waiting = call();
                until_in_progress(&h.calls, 2).await;
                assert_eq!(*h.running.running(), 2, "the waiting call is counted");
                h.running.stop_taking();
                cancel.send(true).unwrap();
                tokio::time::sleep(Duration::from_millis(200)).await;
                assert_eq!(
                    h.calls.in_progress.load(Ordering::SeqCst),
                    2,
                    "a cancel took a waiting call out of a closing server's queue"
                );
                let late = h
                    .run(
                        "status".into(),
                        json!({}),
                        None,
                        None,
                        std::future::pending(),
                    )
                    .await;
                let error = late.unwrap_err();
                assert!(error.to_string().contains("stopping"), "{error}");
                tx.send(()).unwrap();
                for call in [running, waiting] {
                    let answer = call.await.unwrap();
                    assert!(answer.is_ok(), "{answer:?}");
                }
            });
        });
        rx.recv_timeout(Duration::from_secs(60))
            .expect("the calls were not queued in time");
        drop(busy);
        runner.join().unwrap();
        assert_eq!(*handler.running.running(), 0);
    }

    /// A call read before the end of input runs and is answered, even when the end of
    /// input is read at once after it, before the call's task has run. The pipe holds
    /// the requests and the end together, as a fast client's stdin can.
    #[test]
    fn a_call_read_just_before_the_end_of_input_is_run() {
        use tokio::io::{AsyncBufReadExt, AsyncWriteExt};
        let (_tmp, t) = bare_root();
        let handler = handler_of(&t);
        let h = handler.clone();
        let answer = current_thread().block_on(async move {
            let (client_end, server_end) = tokio::io::duplex(1 << 20);
            let (server_read, server_write) = tokio::io::split(server_end);
            let input = Input {
                inner: server_read,
                calls: h.running.clone(),
            };
            let (client_read, mut client_write) = tokio::io::split(client_end);
            let mut send = Vec::new();
            for message in [
                json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                    "protocolVersion": "2025-06-18", "capabilities": {},
                    "clientInfo": {"name": "eof", "version": "1"}}}),
                json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json!({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                       "params": {"name": "status", "arguments": {}}}),
            ] {
                send.extend_from_slice(format!("{message}\n").as_bytes());
            }
            client_write.write_all(&send).await.unwrap();
            client_write.shutdown().await.unwrap();
            let served = h.clone();
            tokio::spawn(async move {
                if let Ok(running) = served.serve((input, server_write)).await {
                    let _ = running.waiting().await;
                }
            });
            let mut lines = tokio::io::BufReader::new(client_read).lines();
            loop {
                let line = lines.next_line().await.unwrap()?;
                let message: Value = serde_json::from_str(&line).unwrap();
                if message["id"] == 2 {
                    return Some(message);
                }
            }
        });
        let answer = answer.expect("the call read before the end of input was not answered");
        assert_eq!(answer["result"]["isError"], false, "{answer}");
    }

    /// Through the protocol library, over an in-memory pipe: while a call holds the
    /// session, a flood of `initialize` requests is answered without waiting for the
    /// session and without starting a thread, and `notifications/cancelled` for a
    /// waiting call takes it out of the queue (audit P1 S-1, S-5).
    #[test]
    fn a_flood_of_initialize_in_a_busy_session_takes_no_thread() {
        use tokio::io::{AsyncBufReadExt, AsyncWriteExt};
        const FLOOD: u64 = 300;
        let (_tmp, t) = bare_root();
        let handler = handler_of(&t);
        let busy = lock(&handler.shared);
        let (tx, rx) = std::sync::mpsc::channel();
        let h = handler.clone();
        let runner = std::thread::spawn(move || {
            let (runtime, started) = counting_threads();
            runtime.block_on(async move {
                let (client_end, server_end) = tokio::io::duplex(1 << 20);
                let (server_read, server_write) = tokio::io::split(server_end);
                let served = h.clone();
                tokio::spawn(async move {
                    if let Ok(running) = served.serve((server_read, server_write)).await {
                        let _ = running.waiting().await;
                    }
                });
                let (client_read, mut client_write) = tokio::io::split(client_end);
                let mut lines = tokio::io::BufReader::new(client_read).lines();
                let initialize = |id: u64, name: &str| {
                    json!({"jsonrpc": "2.0", "id": id, "method": "initialize", "params": {
                        "protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": name, "version": "1"}}})
                };
                let mut send = Vec::new();
                for message in [
                    initialize(1, "first"),
                    json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                    json!({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                           "params": {"name": "status", "arguments": {}}}),
                    json!({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                           "params": {"name": "status", "arguments": {}}}),
                ] {
                    send.extend_from_slice(format!("{message}\n").as_bytes());
                }
                client_write.write_all(&send).await.unwrap();
                until_in_progress(&h.calls, 2).await;
                let mut flood = Vec::new();
                for id in 100..100 + FLOOD {
                    flood.extend_from_slice(format!("{}\n", initialize(id, "flood")).as_bytes());
                }
                client_write.write_all(&flood).await.unwrap();
                let mut answered = 0;
                while answered < FLOOD {
                    let line = lines.next_line().await.unwrap().unwrap();
                    let message: Value = serde_json::from_str(&line).unwrap();
                    if message["id"].as_u64().is_some_and(|id| id >= 100) {
                        answered += 1;
                    }
                }
                let cancel = json!({"jsonrpc": "2.0", "method": "notifications/cancelled",
                                    "params": {"requestId": 3, "reason": "test"}});
                client_write
                    .write_all(format!("{cancel}\n").as_bytes())
                    .await
                    .unwrap();
                until_in_progress(&h.calls, 1).await;
                tx.send(started.load(Ordering::SeqCst)).unwrap();
                // Call 2 is answered once the session is free. The cancelled call 3 is
                // answered never: rmcp drops the answer of a request it saw cancelled.
                loop {
                    let line = lines.next_line().await.unwrap().unwrap();
                    let message: Value = serde_json::from_str(&line).unwrap();
                    assert_ne!(message["id"], 3, "a cancelled call was answered: {message}");
                    if message["id"] == 2 {
                        tx.send(usize::from(message["result"]["isError"] == false))
                            .unwrap();
                        break;
                    }
                }
            });
        });
        let threads = rx
            .recv_timeout(Duration::from_secs(60))
            .expect("initialize, or a cancel, waited for the busy session");
        assert!(
            threads <= 1,
            "{FLOOD} initialize requests in a busy session started {threads} threads"
        );
        drop(busy);
        let ok = rx.recv_timeout(Duration::from_secs(60)).unwrap();
        assert_eq!(ok, 1, "the running call was answered");
        runner.join().unwrap();
        assert_eq!(handler.calls.in_progress.load(Ordering::SeqCst), 0);
    }

    /// Writes beyond [`MAX_RUNNING_WRITES`] wait for a place without a thread, and never
    /// take a place of a read (audit P1 S-5).
    #[test]
    fn waiting_writes_take_no_place_of_a_read() {
        current_thread().block_on(async {
            let slots = Arc::new(CallSlots::default());
            let admitted = Arc::new(AtomicUsize::new(0));
            let (release, released) = tokio::sync::watch::channel(false);
            let mut writes = Vec::new();
            for _ in 0..100 {
                let (slots, admitted, mut released) =
                    (slots.clone(), admitted.clone(), released.clone());
                writes.push(tokio::spawn(async move {
                    let _place = slots.admit("note_append").await.unwrap();
                    admitted.fetch_add(1, Ordering::SeqCst);
                    let _ = released.wait_for(|done| *done).await;
                }));
            }
            for _ in 0..100 {
                tokio::task::yield_now().await;
            }
            assert_eq!(admitted.load(Ordering::SeqCst), MAX_RUNNING_WRITES);
            let mut reads = Vec::new();
            for _ in 0..MAX_RUNNING_READS {
                let read = tokio::time::timeout(Duration::from_secs(10), slots.admit("status"));
                reads.push(read.await.expect("a read waited behind writes").unwrap());
            }
            assert_eq!(slots.reads.available_permits(), 0);
            drop(reads);
            release.send(true).unwrap();
            for write in writes {
                write.await.unwrap();
            }
            assert_eq!(admitted.load(Ordering::SeqCst), 100);
            assert_eq!(slots.writes.available_permits(), MAX_RUNNING_WRITES);
        });
    }

    #[test]
    fn a_session_counts_its_calls_in_progress() {
        let calls = Arc::new(SessionCalls::hosted());
        let mut entered: Vec<_> = (0..SESSION_LIMIT).map(|_| calls.enter().unwrap()).collect();
        assert!(calls.enter().is_none(), "a call past the bound");
        entered.pop();
        entered.push(calls.enter().unwrap());
        drop(entered);
        assert_eq!(calls.in_progress.load(Ordering::SeqCst), 0);
        // Over stdio every call of the one client waits its turn.
        let stdio = Arc::new(SessionCalls::stdio());
        let many: Vec<_> = (0..100).map(|_| stdio.enter().unwrap()).collect();
        assert_eq!(stdio.in_progress.load(Ordering::SeqCst), 100);
        drop(many);
    }

    fn bare_root() -> (tempfile::TempDir, TestRoot) {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::with_config(
            tmp.path().join("root"),
            "schema = 2\norganisation = \"alex\"\n",
        );
        (tmp, t)
    }

    #[test]
    fn results_carry_the_json_twice_and_errors_are_flagged() {
        let ok = serde_json::to_value(tool_result(Ok(json!({"more": false, "hits": []})))).unwrap();
        assert_eq!(ok["isError"], false);
        assert_eq!(ok["structuredContent"], json!({"more": false, "hits": []}));
        let content = ok["content"].as_array().unwrap();
        assert_eq!(content.len(), 1);
        assert_eq!(content[0]["type"], "text");
        let text: Value = serde_json::from_str(content[0]["text"].as_str().unwrap()).unwrap();
        assert_eq!(text, ok["structuredContent"]);

        let failed = serde_json::to_value(tool_result(Err(Error::invalid(
            "limit",
            "must be at most 200",
        ))))
        .unwrap();
        assert_eq!(failed["isError"], true);
        assert_eq!(
            failed["structuredContent"],
            json!({"error": {"code": "invalid_argument", "message": "limit: must be at most 200", "field": "limit"}})
        );
        let content = failed["content"].as_array().unwrap();
        assert_eq!(content.len(), 1);
        let text: Value = serde_json::from_str(content[0]["text"].as_str().unwrap()).unwrap();
        assert_eq!(text, failed["structuredContent"]);
    }

    #[test]
    fn tool_calls_run_against_the_shared_session() {
        let (_tmp, t) = bare_root();
        let shared: Shared = Arc::new(Mutex::new(
            testkit::open(t.root.clone(), None, false).unwrap(),
        ));
        let status = run_tool(&shared, "status", &json!({})).unwrap();
        assert_eq!(status["server"]["role"], "reader");
        let err = run_tool(&shared, "frobnicate", &json!({})).unwrap_err();
        assert_eq!(err.to_json()["error"]["field"], "tool");
        let err = run_tool(&shared, "search", &json!({})).unwrap_err();
        assert_eq!(err.to_json()["error"]["field"], "query");
        assert_eq!(lock(&shared).read_set.tools.get("status"), Some(&1));

        // A session whose lock was poisoned by a panic elsewhere still answers.
        let poisoner = shared.clone();
        let _ = std::thread::spawn(move || {
            let _guard = poisoner.lock().unwrap();
            panic!("poison the session lock");
        })
        .join();
        assert!(shared.is_poisoned());
        assert!(run_tool(&shared, "status", &json!({})).is_ok());
    }

    #[test]
    fn the_signal_wakes_and_stops() {
        let signal = Arc::new(Signal::default());
        assert!(!signal.stopped());
        // Nothing happens: the wait runs out.
        let started = Instant::now();
        assert!(!signal.wait(Duration::from_millis(30)));
        assert!(started.elapsed() >= Duration::from_millis(30));
        // A nudge ends the wait early, once.
        signal.nudge();
        let started = Instant::now();
        assert!(!signal.wait(Duration::from_secs(30)));
        assert!(started.elapsed() < Duration::from_secs(10));
        // A stop ends it for good, also from another thread.
        let other = signal.clone();
        let waiter = std::thread::spawn(move || other.wait(Duration::from_secs(30)));
        std::thread::sleep(Duration::from_millis(20));
        signal.stop();
        assert!(waiter.join().unwrap());
        assert!(signal.stopped());
        assert!(signal.wait(Duration::from_secs(30)));
    }

    fn indexer_for(root: &Root, take_lease: bool) -> (Indexer, Shared, Arc<Signal>) {
        let ctx = testkit::open(root.clone(), None, take_lease).unwrap();
        Indexer::start(root.clone(), ctx)
    }

    /// The vault summary the last vault pass stored in the catalog.
    fn stored_summary(root: &Root) -> Option<String> {
        let catalog = crate::store::Catalog::open_ro(root).ok()?;
        crate::vault::indexed_summary(&catalog.conn).unwrap()
    }

    fn indexed_head(root: &Root, repo_id: &str) -> Option<crate::util::Oid> {
        let shard = Shard::open_ro(root, repo_id).ok()?;
        heads(&shard.conn).ok()?.first().map(|h| h.commit)
    }

    #[test]
    fn the_indexer_syncs_at_start_and_follows_a_push() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("src/a.rs", "fn a() {}\n");
        let first = repo.commit("Add a");
        let id = "example.test/acme/payments";
        let t = TestRoot::new(tmp.path().join("root"), &[(id, &repo)]);
        // Wait for the lease the way every test does, then hand it to the session.
        drop(t.lease());
        let (mut indexer, shared, _signal) = (0..500)
            .find_map(|_| {
                let made = indexer_for(&t.root, true);
                if made.0.lease.is_none() {
                    std::thread::sleep(Duration::from_millis(10));
                }
                made.0.lease.is_some().then_some(made)
            })
            .expect("the lease is free");
        assert_eq!(lock(&shared).role, Role::Indexer);

        // First tick: everything is cloned and indexed, and the catalog written.
        indexer.tick();
        assert!(indexer.synced);
        assert_eq!(indexed_head(&t.root, id), Some(first));
        assert!(t.root.catalog_path().is_file());
        assert!(stored_summary(&t.root).is_some());
        let status = run_tool(&shared, "status", &json!({"repo": [id]})).unwrap();
        assert_eq!(status["repos"][0]["indexed"], first.to_hex());
        assert_eq!(status["repos"][0]["lag_seconds"], 0);
        assert_eq!(status["server"]["role"], "indexer");

        // No poll is due yet: a push is not seen by the next tick.
        repo.write("src/b.rs", "fn b() {}\n");
        let second = repo.commit("Add b");
        assert!(!indexer.poll_due());
        indexer.tick();
        assert_eq!(indexed_head(&t.root, id), Some(first));
        // When the poll is due the repository is found behind and synced.
        indexer.last_poll = None;
        assert!(indexer.poll_due());
        indexer.tick();
        assert_eq!(indexed_head(&t.root, id), Some(second));
        assert!(!indexer.poll_due(), "the poll was just made");
        let status = run_tool(&shared, "status", &json!({"repo": [id]})).unwrap();
        assert_eq!(status["repos"][0]["indexed"], second.to_hex());
        assert_eq!(status["repos"][0]["lag_seconds"], 0);

        // A vault change is noticed at the next tick, and only once.
        let seen = stored_summary(&t.root);
        indexer.tick();
        assert_eq!(stored_summary(&t.root), seen);
        t.write_note("projects/pricing.md", "# Pricing\n");
        indexer.tick();
        assert_ne!(stored_summary(&t.root), seen);
    }

    #[test]
    fn a_reader_takes_the_lease_over_when_its_holder_goes() {
        let (_tmp, t) = bare_root();
        let holder = t.lease();
        let (mut indexer, shared, _signal) = indexer_for(&t.root, true);
        assert!(indexer.lease.is_none());
        assert_eq!(lock(&shared).role, Role::Reader);
        indexer.tick();
        assert!(indexer.lease.is_none(), "the lease is held elsewhere");
        assert!(!indexer.synced);
        assert_eq!(
            run_tool(&shared, "status", &json!({})).unwrap()["server"]["role"],
            "reader"
        );

        drop(holder);
        for _ in 0..500 {
            indexer.tick();
            if indexer.lease.is_some() {
                break;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        assert!(indexer.lease.is_some());
        let ctx = lock(&shared);
        assert_eq!(ctx.role, Role::Indexer);
        assert!(ctx.is_indexer());
        drop(ctx);
        assert_eq!(
            run_tool(&shared, "status", &json!({})).unwrap()["server"]["role"],
            "indexer"
        );
        // With no repository configured the first pass is the catalog alone.
        assert!(
            indexer.synced || {
                indexer.tick();
                indexer.synced
            }
        );
        assert!(t.root.catalog_path().is_file());
    }

    #[test]
    fn a_stopped_indexer_does_no_more_work() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.txt", "a\n");
        repo.commit("Add a");
        let id = "example.test/acme/payments";
        let t = TestRoot::new(tmp.path().join("root"), &[(id, &repo)]);
        drop(t.lease());
        let (indexer, _shared, signal) = (0..500)
            .find_map(|_| {
                let made = indexer_for(&t.root, true);
                if made.0.lease.is_none() {
                    std::thread::sleep(Duration::from_millis(10));
                }
                made.0.lease.is_some().then_some(made)
            })
            .expect("the lease is free");
        signal.stop();
        // `run` returns at once, and a pass that is asked to stop before a repository
        // leaves it alone.
        let mut stopped = Indexer {
            root: indexer.root.clone(),
            shared: indexer.shared.clone(),
            signal: indexer.signal.clone(),
            lease: indexer.lease.clone(),
            confirmed: false,
            synced: false,
            last_poll: None,
            at_once: false,
            failing: HashMap::new(),
            recovered: BTreeMap::new(),
            repair_again: None,
            retrying: None,
            retry_url: None,
            given_up: Arc::default(),
            changed: BTreeSet::new(),
            unlisted: false,
        };
        indexer.run();
        stopped.tick();
        assert!(!stopped.synced);
        // A first pass that did not finish is tried again at the pace of the poll.
        assert!(!stopped.poll_due());
        assert_eq!(indexed_head(&t.root, id), None);
        assert!(!t.root.mirror_path(id).exists());
    }

    fn leased_indexer(root: &Root) -> (Indexer, Shared, Arc<Signal>) {
        (0..500)
            .find_map(|_| {
                let made = indexer_for(root, true);
                if made.0.lease.is_none() {
                    std::thread::sleep(Duration::from_millis(10));
                }
                made.0.lease.is_some().then_some(made)
            })
            .expect("the lease is free")
    }

    /// C-7: the catalog deleted under a running indexer, in a root without
    /// repositories, is filled again at the next tick: the vault summary of the last
    /// pass went with it. C-8: a rewrite that keeps the size and the modification time
    /// is indexed at the next tick.
    #[test]
    fn a_deleted_catalog_is_filled_again_and_a_same_size_rewrite_is_seen() {
        let (_tmp, t) = bare_root();
        t.write_note("one.md", "# One\n\nzebrafish\n");
        drop(t.lease());
        let (mut indexer, _shared, _signal) = leased_indexer(&t.root);
        indexer.tick();
        assert!(indexer.synced);
        let hits = |word: &str| {
            let found = crate::store::Catalog::open_ro(&t.root).ok().map(|catalog| {
                catalog
                    .conn
                    .query_row(
                        "SELECT count(*) FROM note_text WHERE note_text MATCH ?1",
                        [word],
                        |r| r.get::<_, i64>(0),
                    )
                    .unwrap()
            });
            found.unwrap_or(0)
        };
        assert_eq!(hits("zebrafish"), 1);

        crate::store::db::remove_index_files(&t.root.catalog_path()).unwrap();
        indexer.tick();
        assert_eq!(hits("zebrafish"), 1, "the deleted catalog was filled again");

        let path = t.vault().vault_dir().join("one.md");
        let mtime = std::fs::metadata(&path).unwrap().modified().unwrap();
        std::thread::sleep(Duration::from_millis(20));
        std::fs::write(&path, "# One\n\nquokkafin\n").unwrap();
        std::fs::File::options()
            .write(true)
            .open(&path)
            .unwrap()
            .set_modified(mtime)
            .unwrap();
        indexer.tick();
        assert_eq!(hits("quokkafin"), 1, "the same-size rewrite was indexed");
        assert_eq!(hits("zebrafish"), 0);
    }

    #[test]
    fn the_vault_is_indexed_while_a_repository_pass_is_still_running() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::with_config(
            tmp.path().join("root"),
            "schema = 2\norganisation = \"alex\"\n\n[fetch]\npoll_seconds = 1\n",
        );
        drop(t.lease());
        let (mut indexer, _shared, _signal) = leased_indexer(&t.root);
        indexer.tick();
        assert!(indexer.synced);
        let lease = indexer.lease.clone().unwrap();

        t.write_note("projects/pricing.md", "# Pricing\n");
        let root = t.root.clone();
        // The pass ends only once the note is in the catalog, or gives up.
        let indexed_meanwhile = indexer.beside_the_vault(&lease, move || {
            let deadline = Instant::now() + Duration::from_secs(60);
            while Instant::now() < deadline {
                let seen = crate::store::Catalog::open_ro(&root)
                    .ok()
                    .and_then(|catalog| {
                        catalog
                            .conn
                            .query_row(
                                "SELECT count(*) FROM note WHERE path = 'projects/pricing.md'",
                                [],
                                |r| r.get::<_, i64>(0),
                            )
                            .ok()
                    });
                if seen == Some(1) {
                    return true;
                }
                std::thread::sleep(Duration::from_millis(20));
            }
            false
        });
        assert_eq!(indexed_meanwhile, Some(true));
    }

    #[test]
    fn a_remote_that_cannot_be_asked_is_behind_in_status_and_tried_less_often() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.txt", "a\n");
        repo.commit("Add a");
        let id = "example.test/acme/payments";
        let t = TestRoot::new(tmp.path().join("root"), &[(id, &repo)]);
        drop(t.lease());
        let (mut indexer, shared, _signal) = leased_indexer(&t.root);
        indexer.tick();
        let status = run_tool(&shared, "status", &json!({})).unwrap();
        assert_eq!(status["totals"]["behind"], 0);
        assert_eq!(status["repos"], json!([]));

        // The remote goes away.
        std::fs::rename(tmp.path().join("upstream"), tmp.path().join("gone")).unwrap();
        let before = crate::util::now_unix();
        let lease = indexer.lease.clone().unwrap();
        let failed = sync_one(&t.root, &lease, t.root.config.repo(id).unwrap());
        let polled = poll_remotes_except(&t.root, &lease, &[]).unwrap().failed;
        for done in [&failed, &polled[0]] {
            let at = done.failing_since.expect("the time it failed at");
            assert!((before..=crate::util::now_unix()).contains(&at));
        }
        let conn = crate::store::Catalog::open_ro(&t.root).unwrap().conn;
        let recorded = crate::store::db::sync_errors(&conn).unwrap()[id].0;
        assert_eq!(polled[0].failing_since, Some(recorded));
        drop(conn);
        indexer.last_poll = None;
        indexer.tick();
        assert_eq!(indexer.backing_off(), vec![id.to_string()]);
        let status = run_tool(&shared, "status", &json!({})).unwrap();
        assert_eq!(status["totals"]["behind"], 1, "{status}");
        assert_eq!(status["repos"][0]["repo"], id);
        assert!(status["repos"][0]["lag_seconds"].as_u64().unwrap() >= 1);
        // While it backs off, a poll leaves it alone.
        indexer.last_poll = None;
        indexer.tick();
        assert_eq!(indexer.failing[id].times, 1);

        // It comes back, and its turn comes round: it is tried again on a thread of its
        // own, and a later tick picks the result up.
        std::fs::rename(tmp.path().join("gone"), tmp.path().join("upstream")).unwrap();
        indexer.failing.get_mut(id).unwrap().retry_at = Instant::now();
        indexer.last_poll = None;
        for _ in 0..3000 {
            indexer.tick();
            if indexer.failing.is_empty() {
                break;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        assert!(indexer.failing.is_empty());
        assert!(indexer.retrying.is_none());
        let status = run_tool(&shared, "status", &json!({})).unwrap();
        assert_eq!(status["totals"]["behind"], 0, "{status}");
        assert_eq!(status["repos"], json!([]));
    }

    /// Issue #329: the next tick of the lease holder syncs what the config added or
    /// changed and drops what it no longer lists, without a poll being due.
    #[test]
    fn a_tick_catches_up_with_the_repositories_of_the_config() {
        let tmp = tempfile::tempdir().unwrap();
        let mut one = TestRepo::init(tmp.path().join("one"));
        one.write("a.txt", "a\n");
        one.commit("Add a");
        one.git(&["branch", "dev"]);
        let dev = one.head();
        one.write("a.txt", "a, and more\n");
        one.commit("Change a");
        let mut two = TestRepo::init(tmp.path().join("two"));
        two.write("b.txt", "b\n");
        two.commit("Add b");
        let table = |id: &str, url: String, refs: &str| {
            format!("\n[[repo]]\nurl = {url:?}\nid = {id:?}\nrefs = {refs}\n")
        };
        let head = testkit::CONFIG_HEAD;
        let first = table("x/one", one.url(), "[\"HEAD\"]");
        let t = TestRoot::with_config(tmp.path().join("root"), &format!("{head}{first}"));
        drop(t.lease());
        let (mut indexer, shared, _signal) = leased_indexer(&t.root);
        indexer.tick();
        assert!(indexer.synced && !indexer.poll_due());
        let write = |text: String| std::fs::write(t.root.config_path(), text).unwrap();
        let refs = |id: &str| {
            Shard::open_ro(&t.root, id).map_or(0, |shard| heads(&shard.conn).unwrap().len())
        };
        assert_eq!((refs("x/one"), refs("x/two")), (1, 0));

        // A repository is added, and the other one tracks one more ref.
        let more = table("x/one", one.url(), "[\"dev\", \"HEAD\"]");
        let second = table("x/two", two.url(), "[\"HEAD\"]");
        write(format!("{head}{more}{second}"));
        indexer.tick();
        assert_eq!((refs("x/one"), refs("x/two")), (2, 1));
        assert!(indexer.changed.is_empty());

        // A bad file changes nothing.
        write(format!("{head}{more}[[repo]]\n"));
        indexer.tick();
        assert_eq!((refs("x/one"), refs("x/two")), (2, 1));

        // One is removed while a retry of it runs. The retry gives up before it commits,
        // so nothing it does brings the index back, whoever looks and whenever.
        let lease = indexer.lease.clone().unwrap();
        let entry = RepoConfig {
            id: "x/two".into(),
            url: two.url(),
            refs: vec!["HEAD".into()],
        };
        let retry_of_two = |given_up: &Arc<crate::git::GiveUp>| {
            std::thread::scope(|scope| {
                scope
                    .spawn(|| {
                        crate::git::give_up_when(given_up.clone());
                        sync_one(&t.root, &lease, &entry)
                    })
                    .join()
                    .unwrap()
            })
        };
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        indexer.retrying = Some(("x/two".into(), done_rx));
        assert_eq!(retry_of_two(&indexer.given_up).error, None);
        write(format!("{head}{more}"));
        indexer.tick();
        assert_eq!((refs("x/one"), refs("x/two")), (2, 0));
        let done = retry_of_two(&indexer.given_up);
        assert!(done.error.is_some());
        assert_eq!(refs("x/two"), 0);
        // One that was past its fetch does not touch the shard, not even to replace one
        // made under other settings, as opening it for writing does.
        let one_entry = indexer.root.config.repo("x/one").unwrap().clone();
        let mut other = t.root.clone();
        other.config.max_text_bytes += 1;
        std::thread::scope(|scope| {
            scope.spawn(|| {
                crate::git::give_up_when(indexer.given_up.clone());
                for (root, entry) in [(&t.root, &entry), (&other, &one_entry)] {
                    let e = sync_repo(root, &lease, entry, false).unwrap_err();
                    assert!(e.to_string().contains("the sync was given up"), "{e}");
                }
            });
        });
        assert_eq!((refs("x/one"), refs("x/two")), (2, 0));

        // It is listed again, with a URL that does not answer, before the retry's end
        // is seen.
        let gone = tmp.path().join("gone").to_str().unwrap().to_string();
        let elsewhere = table("x/two", gone.clone(), "[\"HEAD\"]");
        write(format!("{head}{more}{elsewhere}"));
        indexer.tick();
        assert!(indexer.failing.is_empty(), "waits for the retry to end");
        done_tx.send(done).unwrap();
        indexer.tick();
        assert_eq!(refs("x/two"), 0);
        assert_eq!(
            indexer.failing["x/two"].times, 1,
            "only the new entry failed"
        );

        // One is removed when the catalog cannot be written. That pass waits for the
        // poll, unless the list changes again. A retry that ends meanwhile is seen.
        write(format!("{head}{more}{second}"));
        indexer.tick();
        assert_eq!(refs("x/two"), 1);
        let (catalog, aside) = (t.root.catalog_path(), tmp.path().join("aside"));
        std::fs::rename(&catalog, &aside).unwrap();
        std::fs::create_dir(&catalog).unwrap();
        write(format!("{head}{more}"));
        indexer.tick();
        assert!(!indexer.synced && !indexer.poll_due());
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        indexer.given_up = Arc::default();
        indexer.retrying = Some(("x/one".into(), done_rx));
        drop(done_tx);
        indexer.tick();
        assert!(indexer.retrying.is_none() && !indexer.synced);
        indexer.failing.clear();
        std::fs::remove_dir(&catalog).unwrap();
        std::fs::rename(&aside, &catalog).unwrap();
        indexer.tick();
        assert!(!indexer.synced, "waits for the poll");
        // The end of a retry that was given up does not wait: another entry does.
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        indexer.given_up.give_up();
        indexer.retrying = Some(("x/one".into(), done_rx));
        drop(done_tx);
        indexer.tick();
        assert!(indexer.synced);
        // One whose catalog pass fails owes a full pass.
        std::fs::rename(&catalog, &aside).unwrap();
        std::fs::create_dir(&catalog).unwrap();
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        indexer.given_up = Arc::default();
        indexer.retrying = Some(("x/one".into(), done_rx));
        done_tx
            .send(RepoSync {
                repo_id: "x/one".into(),
                ..Default::default()
            })
            .unwrap();
        indexer.tick();
        assert!(!indexer.synced && !indexer.poll_due());
        // Unless the config changed too, since the tick before: that does not wait.
        assert_eq!(refs("x/two"), 0);
        write(format!("{head}{more}{second}"));
        indexer.synced = true;
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        indexer.retrying = Some(("x/one".into(), done_rx));
        done_tx
            .send(RepoSync {
                repo_id: "x/one".into(),
                ..Default::default()
            })
            .unwrap();
        indexer.tick();
        assert!(!indexer.synced);
        assert_eq!(refs("x/two"), 1, "indexed in the same tick");
        std::fs::remove_dir(&catalog).unwrap();
        std::fs::rename(&aside, &catalog).unwrap();
        // The full pass leaves out a repository that is backing off.
        let backing_off = Failing {
            times: 3,
            retry_at: Instant::now() + Duration::from_secs(3600),
            since: 0,
            error: "it stalls".into(),
        };
        indexer.failing.insert("x/one".into(), backing_off);
        write(format!("{head}{more}"));
        indexer.tick();
        assert_eq!(indexer.failing.remove("x/one").unwrap().times, 3);
        assert!(indexer.synced && indexer.failing.is_empty());
        assert_eq!(refs("x/two"), 0);

        // One is changed while a retry of its old entry runs: the old entry's result
        // counts for nothing, and the new entry is synced once the retry ends.
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        indexer.given_up = Arc::default();
        indexer.retrying = Some(("x/one".into(), done_rx));
        write(format!(
            "{head}{}",
            table("x/one", gone.clone(), "[\"HEAD\"]")
        ));
        indexer.tick();
        assert_eq!(refs("x/one"), 2);
        done_tx
            .send(RepoSync {
                repo_id: "x/one".into(),
                error: Some("the old entry".into()),
                ..Default::default()
            })
            .unwrap();
        indexer.tick();
        assert_eq!(
            indexer.failing["x/one"].times, 1,
            "only the new entry failed"
        );
        // Until the new entry has been synced, the index of the old one is served, with
        // the refs that one had and their default.
        let now = Root::open(t.root.dir()).unwrap();
        assert_eq!(now.config.repo("x/one").unwrap().refs, ["HEAD"]);
        let view = crate::store::RepoView::open(&now, "x/one").unwrap();
        assert_eq!(view.default_head().commit, dev);
        // So do the tools of a session that was open all the time, and say it is behind.
        let call = |tool: &str, arguments: Value| {
            run_tool_prepared(&shared, tool, &arguments, Ctx::follow_repos).unwrap()
        };
        let read = call("read", json!({"repo": "x/one", "path": "a.txt"})).to_string();
        let session = lock(&shared).root.config.repo("x/one").unwrap().clone();
        assert_eq!((session.url, session.refs), (gone, vec!["HEAD".into()]));
        assert!(read.contains(&dev.to_string()), "{read}");
        assert!(!read.contains("and more"), "{read}");
        let status = call("status", json!({"repo": ["x/one"]}));
        assert_eq!(status["totals"]["behind"], 1, "{status}");

        // Another repository under the same id: the next tick serves that one.
        write(format!("{head}{}", table("x/one", two.url(), "[\"HEAD\"]")));
        indexer.tick();
        assert!(indexer.failing.is_empty());
        assert_eq!(indexed_head(&t.root, "x/one"), Some(two.head()));
        // And so does the session, which had the other one open.
        let read = call("read", json!({"repo": "x/one", "path": "b.txt"})).to_string();
        assert!(read.contains(&two.head().to_string()), "{read}");
        let old = json!({"repo": "x/one", "path": "a.txt"});
        let old = run_tool_prepared(&shared, "read", &old, Ctx::follow_repos);
        assert_eq!(old.unwrap_err().code(), "not_found");

        // What a remote answered and the catalog was not told outlives a change of the
        // refs, and not one of the URL.
        indexer.recovered.insert("x/one".into(), Some(2000));
        write(format!(
            "{head}{}",
            table("x/one", two.url(), "[\"HEAD\", \"dev\"]")
        ));
        indexer.follow_config();
        assert_eq!(indexer.recovered.get("x/one"), Some(&Some(2000)));
        // So does the time since when it has failed; it is due at once.
        indexer.recovered.clear();
        let stalls = Failing {
            times: 5,
            retry_at: Instant::now() + Duration::from_secs(3600),
            since: 1000,
            error: "it stalls".into(),
        };
        indexer.failing.insert("x/one".into(), stalls);
        // And so does the answer to a retry that ended before the change was seen.
        two.write("b.txt", "b, and more\n");
        two.commit("Change b");
        indexer.failing.get_mut("x/one").unwrap().retry_at = Instant::now();
        let lease = indexer.lease.clone().unwrap();
        indexer.start_retry(&lease);
        let conn = crate::store::Catalog::open_rw(&t.root).unwrap().conn;
        crate::store::db::record_sync_error(&conn, "x/one", 1000, "it stalls").unwrap();
        drop(conn);
        let (id, result) = indexer.retrying.take().unwrap();
        let mut done = result.recv().unwrap();
        assert_eq!((&done.error, done.asked_at.is_some()), (&None, true));
        done.asked_at = Some(3000);
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        done_tx.send(done).unwrap();
        indexer.retrying = Some((id, done_rx));
        let failing = indexer.failing.get_mut("x/one").unwrap();
        failing.retry_at = Instant::now() + Duration::from_secs(3600);
        write(format!("{head}{}", table("x/one", two.url(), "[\"HEAD\"]")));
        let (upstream, gone) = (tmp.path().join("two"), tmp.path().join("two-gone"));
        let newest = two.head();
        std::fs::rename(&upstream, &gone).unwrap();
        indexer.tick();
        std::fs::rename(&gone, &upstream).unwrap();
        // That answer was the end of the old failure.
        let failing = &indexer.failing["x/one"];
        assert!(failing.times == 1 && failing.since > 3000);
        let conn = crate::store::Catalog::open_ro(&t.root).unwrap().conn;
        let sql = "SELECT remote_head, checked_at FROM repo_ref WHERE ref_name = 'refs/heads/main'";
        let told: (Option<crate::util::Oid>, Option<i64>) = conn
            .query_row(sql, [], |r| Ok((r.get(0)?, r.get(1)?)))
            .unwrap();
        assert_eq!(told, (Some(newest), Some(3000)));
        let recorded = crate::store::db::sync_errors(&conn).unwrap()["x/one"].0;
        assert_eq!(recorded, indexer.failing["x/one"].since);
        drop(conn);
        // Without one, the failure goes on over a change of the refs.
        let failing = indexer.failing.get_mut("x/one").unwrap();
        (failing.times, failing.since) = (5, 1000);
        write(format!(
            "{head}{}",
            table("x/one", two.url(), "[\"HEAD\", \"dev\"]")
        ));
        std::fs::rename(&upstream, &gone).unwrap();
        indexer.tick();
        std::fs::rename(&gone, &upstream).unwrap();
        let failing = &indexer.failing["x/one"];
        assert_eq!((failing.times, failing.since), (1, 1000));
        indexer.recovered.insert("x/one".into(), Some(2000));
        write(format!(
            "{head}{}",
            table("x/one", one.url(), "[\"HEAD\", \"dev\"]")
        ));
        indexer.follow_config();
        assert_eq!(indexer.recovered.get("x/one"), Some(&None));
        // That there was one is kept even when the repository is not listed for a while,
        // until the catalog knows.
        write(head.to_string());
        indexer.follow_config();
        assert_eq!(indexer.recovered.get("x/one"), Some(&None));
        indexer.tick();
        assert!(indexer.synced && indexer.recovered.is_empty());

        // A retry that had committed when the URL changed ended the failure as well.
        write(format!("{head}{first}"));
        indexer.tick();
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        indexer.given_up = Arc::default();
        indexer.retrying = Some(("x/one".into(), done_rx));
        indexer.retry_url = Some(one.url());
        let conn = crate::store::Catalog::open_rw(&t.root).unwrap().conn;
        crate::store::db::record_sync_error(&conn, "x/one", 1000, "it stalls").unwrap();
        let done = RepoSync {
            repo_id: "x/one".into(),
            fetched: true,
            asked_at: Some(2000),
            ..Default::default()
        };
        done_tx.send(done).unwrap();
        let nowhere = tmp.path().join("nowhere").to_str().unwrap().to_string();
        write(format!("{head}{}", table("x/one", nowhere, "[\"HEAD\"]")));
        indexer.tick();
        let recorded = crate::store::db::sync_errors(&conn).unwrap()["x/one"].0;
        assert_eq!(recorded, indexer.failing["x/one"].since);
        assert!(recorded > 2000);
        // The new remote has not answered, and what the old one did is not its answer.
        let sql = "SELECT count(*), count(remote_head), count(checked_at) FROM repo_ref";
        let told: (i64, i64, i64) = conn
            .query_row(sql, [], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))
            .unwrap();
        assert_eq!(told, (1, 0, 0));
        let status = call(
            "status",
            json!({"repo": ["x/one"], "verbosity": "detailed"}),
        );
        assert_eq!(status["totals"]["behind"], 1, "{status}");

        // Nor is it when the catalog could not be written after the URL changed.
        write(format!("{head}{first}"));
        indexer.tick();
        assert_eq!(call("status", json!({}))["totals"]["behind"], 0);
        conn.execute_batch(
            "CREATE TRIGGER no BEFORE UPDATE ON repo BEGIN SELECT RAISE(ABORT, 'no'); END",
        )
        .unwrap();
        let nowhere = tmp.path().join("nowhere").to_str().unwrap().to_string();
        write(format!("{head}{}", table("x/one", nowhere, "[\"HEAD\"]")));
        indexer.tick();
        assert!(!indexer.synced);
        let status = call(
            "status",
            json!({"repo": ["x/one"], "verbosity": "detailed"}),
        );
        assert_eq!(status["totals"]["behind"], 1, "{status}");
        assert!(status["repos"][0].get("remote").is_none(), "{status}");
        assert!(status["repos"][0].get("checked_at").is_none(), "{status}");
        // A retry that cannot write it either does not put off the pass that is owed.
        let owed_since = indexer.last_poll;
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        indexer.given_up = Arc::default();
        indexer.retrying = Some(("x/one".into(), done_rx));
        done_tx
            .send(RepoSync {
                repo_id: "x/one".into(),
                ..Default::default()
            })
            .unwrap();
        indexer.collect_retry(&lease);
        assert!(!indexer.synced && indexer.last_poll == owed_since);
        conn.execute_batch("DROP TRIGGER no").unwrap();

        // The longest pace the config takes does not overflow a time to try again.
        indexer.root.config.poll_seconds = i64::MAX as u64;
        assert!(Instant::now().checked_add(indexer.backoff(20)).is_some());
        // Nor does a pass that is owed wait for such a poll.
        std::fs::remove_file(t.root.shard_path("x/one")).unwrap();
        indexer.failing.clear();
        indexer.synced = false;
        indexer.at_once = false;
        indexer.last_poll = Some(Instant::now());
        indexer.tick();
        assert!(!indexer.synced);
        if let Some(earlier) = Instant::now().checked_sub(LONGEST_BACKOFF) {
            indexer.last_poll = Some(earlier);
            indexer.tick();
            assert!(indexer.synced);
        }
    }

    /// A repository that failed while the catalog could not be written: the next pass that
    /// can write it says so, and the repository is tried again when its turn comes.
    #[test]
    fn a_failure_the_catalog_missed_is_neither_forgotten_nor_final() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.txt", "a\n");
        repo.commit("Add a");
        let id = "example.test/acme/payments";
        let t = TestRoot::new(tmp.path().join("root"), &[(id, &repo)]);
        drop(t.lease());
        let (mut indexer, _shared, _signal) = leased_indexer(&t.root);
        let (catalog, aside) = (t.root.catalog_path(), tmp.path().join("aside"));
        let (upstream, gone) = (tmp.path().join("upstream"), tmp.path().join("gone"));
        indexer.tick();
        assert!(indexer.synced);
        let full_pass = |indexer: &mut Indexer| {
            indexer.synced = false;
            indexer.last_poll = None;
            indexer.tick();
        };

        std::fs::rename(&upstream, &gone).unwrap();
        std::fs::rename(&catalog, &aside).unwrap();
        std::fs::create_dir(&catalog).unwrap();
        full_pass(&mut indexer);
        assert!(!indexer.synced);
        std::fs::remove_dir(&catalog).unwrap();
        std::fs::rename(&aside, &catalog).unwrap();
        // It is written down with the time of the failure, by whichever pass comes first:
        // the end of another repository's retry, or a full pass.
        indexer.failing.get_mut(id).unwrap().since = 1000;
        let lease = indexer.lease.clone().unwrap();
        let recorded = || {
            let conn = crate::store::Catalog::open_ro(&t.root).unwrap().conn;
            let errors = crate::store::db::sync_errors(&conn).unwrap();
            errors.get(id).map(|(since, _)| *since)
        };
        let forget = || {
            let conn = crate::store::Catalog::open_rw(&t.root).unwrap().conn;
            crate::store::db::clear_sync_error(&conn, id).unwrap();
        };
        assert_eq!(recorded(), None);
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        indexer.retrying = Some(("x/other".into(), done_rx));
        done_tx
            .send(RepoSync {
                repo_id: "x/other".into(),
                ..Default::default()
            })
            .unwrap();
        indexer.collect_retry(&lease);
        assert_eq!(recorded(), Some(1000));
        forget();
        full_pass(&mut indexer);
        assert!(indexer.synced);
        assert_eq!(indexer.failing[id].times, 1, "it was not tried again yet");
        assert_eq!(recorded(), Some(1000));

        // Its turn comes while the catalog cannot be written again.
        std::fs::rename(&gone, &upstream).unwrap();
        std::fs::rename(&catalog, &aside).unwrap();
        std::fs::create_dir(&catalog).unwrap();
        repo.write("b.txt", "b\n");
        repo.commit("Add b");
        indexer.failing.get_mut(id).unwrap().retry_at = Instant::now();
        full_pass(&mut indexer);
        assert!(!indexer.synced && indexer.failing.is_empty());
        let shard = Shard::open_ro(&t.root, id).unwrap();
        assert_eq!(heads(&shard.conn).unwrap()[0].commit, repo.head());
        // The recovery is written down by whichever pass comes first, too.
        std::fs::remove_dir(&catalog).unwrap();
        std::fs::rename(&aside, &catalog).unwrap();
        assert_eq!(recorded(), Some(1000));
        let asked = || {
            let conn = crate::store::Catalog::open_ro(&t.root).unwrap().conn;
            let sql = "SELECT remote_head, checked_at FROM repo_ref";
            conn.query_row(sql, [], |r| Ok((r.get(0)?, r.get(1)?)))
                .unwrap()
        };
        // It also says what the remote answered then, and when that was, even if that was
        // in the same second as the answer before it.
        let set_checked = |at: i64| {
            let conn = crate::store::Catalog::open_rw(&t.root).unwrap().conn;
            conn.execute("UPDATE repo_ref SET checked_at = ?1", [at])
                .unwrap();
        };
        let before: (Option<crate::util::Oid>, Option<i64>) = asked();
        assert_ne!(before.0, Some(repo.head()));
        assert!(indexer.recovered[id].is_some());
        indexer.recovered.insert(id.into(), Some(2000));
        let recovered = indexer.recovered.clone();
        set_checked(2000);
        indexer.write_catalog(&lease, Vec::new()).unwrap();
        assert_eq!(recorded(), None);
        assert_eq!(asked(), (Some(repo.head()), Some(2000)));
        // Nor is it forgotten when the remote fails before a pass can write it.
        let conn = crate::store::Catalog::open_rw(&t.root).unwrap().conn;
        conn.execute("UPDATE repo_ref SET remote_head = ?1", [before.0])
            .unwrap();
        drop(conn);
        set_checked(1000);
        indexer.recovered = recovered;
        let head = repo.head();
        std::fs::rename(&upstream, &gone).unwrap();
        full_pass(&mut indexer);
        assert!(indexer.synced && indexer.failing.contains_key(id));
        assert!(recorded().is_some());
        assert_eq!(asked(), (Some(head), Some(2000)));
        assert!(indexer.recovered.is_empty());
    }

    /// A damaged file that cannot be deleted holds up nothing else: not the repair of the
    /// others, not a change of the config, and no repository's back-off is lost to it.
    #[test]
    fn a_repair_that_fails_for_one_file_does_the_rest() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.txt", "a\n");
        repo.commit("Add a");
        let ids = ["x/one", "x/three", "x/stuck", "x/zed"];
        let t = TestRoot::new(tmp.path().join("root"), &ids.map(|id| (id, &repo)));
        drop(t.lease());
        let (mut indexer, _shared, signal) = leased_indexer(&t.root);
        indexer.tick();
        let later = Instant::now() + Duration::from_secs(3600);
        for id in ["x/one", "x/three"] {
            indexer.note_outcome(&RepoSync {
                repo_id: id.into(),
                error: Some("it stalls".into()),
                failing_since: Some(1000),
                ..Default::default()
            });
            indexer.failing.get_mut(id).unwrap().retry_at = later;
        }
        let damage = |id: &str| {
            let shard = t.root.shard_path(id);
            crate::store::db::remove_index_files(&shard).unwrap();
            std::fs::write(&shard, "no database").unwrap();
        };
        // Damaged shards go. One between them is no file, so it cannot be deleted as one.
        damage("x/one");
        damage("x/zed");
        let stuck = t.root.shard_path("x/stuck");
        crate::store::db::remove_index_files(&stuck).unwrap();
        std::fs::create_dir(&stuck).unwrap();
        let config = std::fs::read_to_string(t.root.config_path()).unwrap();
        let second = format!("\n[[repo]]\nurl = {:?}\nid = \"x/two\"\n", repo.url());
        std::fs::write(t.root.config_path(), format!("{config}{second}")).unwrap();
        signal.report_damage();
        assert!(!indexer.poll_due());
        // A retry of one of them has failed just now.
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        indexer.retrying = Some(("x/one".into(), done_rx));
        done_tx
            .send(RepoSync {
                repo_id: "x/one".into(),
                error: Some("it stalls".into()),
                ..Default::default()
            })
            .unwrap();
        indexer.tick();
        indexer.given_up = Arc::default();
        assert!(!indexer.synced && stuck.is_dir());
        for id in ["x/one", "x/two", "x/zed"] {
            assert_eq!(indexed_head(&t.root, id), Some(repo.head()), "{id}");
        }
        assert!(
            !indexer.failing.contains_key("x/one"),
            "tried and recovered"
        );
        let waits = &indexer.failing["x/three"];
        assert_eq!((waits.times, waits.since, waits.retry_at), (1, 1000, later));
        // The same damage again does not try everything again before the poll.
        signal.report_damage();
        indexer.tick();
        assert_eq!(indexer.failing["x/stuck"].times, 1);

        // A repair has its pass at once, even when a retry that ended before it could not
        // write the catalog. This one runs because the last could not do all, and nobody
        // reports the damage again.
        std::fs::remove_dir(&stuck).unwrap();
        damage("x/stuck");
        let lease = indexer.lease.clone().unwrap();
        let (at, times) = indexer.repair_again.unwrap();
        assert!(times >= 2 && at > Instant::now());
        indexer.repair_again = Some((Instant::now(), times));
        indexer.synced = true;
        indexer.last_poll = Some(Instant::now());
        assert!(!signal.damaged.load(Ordering::Relaxed));
        indexer.tick();
        assert_eq!(indexed_head(&t.root, "x/stuck"), Some(repo.head()));
        assert!(indexer.repair_again.is_none());
        damage("x/stuck");
        indexer.repair(&lease);
        assert!(!stuck.exists());
        let (catalog, aside) = (t.root.catalog_path(), tmp.path().join("aside"));
        std::fs::rename(&catalog, &aside).unwrap();
        std::fs::create_dir(&catalog).unwrap();
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        indexer.retrying = Some(("x/two".into(), done_rx));
        done_tx
            .send(RepoSync {
                repo_id: "x/two".into(),
                ..Default::default()
            })
            .unwrap();
        indexer.collect_retry(&lease);
        assert!(!indexer.poll_due());
        std::fs::remove_dir(&catalog).unwrap();
        std::fs::rename(&aside, &catalog).unwrap();
        indexer.tick();
        assert!(indexer.synced);
        assert_eq!(indexed_head(&t.root, "x/stuck"), Some(repo.head()));

        // Nor does it wait when the retry of it still ran, and fails after the pass.
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        indexer.given_up = Arc::default();
        indexer.retrying = Some(("x/stuck".into(), done_rx));
        damage("x/stuck");
        signal.report_damage();
        indexer.tick();
        assert!(!stuck.exists(), "left to the retry");
        done_tx
            .send(RepoSync {
                repo_id: "x/stuck".into(),
                error: Some("it stalls".into()),
                ..Default::default()
            })
            .unwrap();
        indexer.tick();
        assert!(!indexer.failing.contains_key("x/stuck"));
        assert_eq!(indexed_head(&t.root, "x/stuck"), Some(repo.head()));
    }

    /// A poll that finds a repository behind and cannot write the catalog: the next one
    /// does not take the shard, which is current, for a sign that all is told.
    #[test]
    fn a_poll_whose_catalog_fails_leaves_a_full_pass_to_do() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.txt", "a\n");
        repo.commit("Add a");
        let id = "x/one";
        let t = TestRoot::new(tmp.path().join("root"), &[(id, &repo)]);
        drop(t.lease());
        let (mut indexer, _shared, _signal) = leased_indexer(&t.root);
        indexer.tick();
        repo.write("b.txt", "b\n");
        repo.commit("Add b");
        // The catalog can be polled, and not take in a new head.
        let conn = crate::store::Catalog::open_rw(&t.root).unwrap().conn;
        conn.execute_batch(
            "CREATE TRIGGER no BEFORE UPDATE OF indexed_head ON repo_ref
             BEGIN SELECT RAISE(ABORT, 'no'); END",
        )
        .unwrap();
        indexer.last_poll = None;
        indexer.tick();
        assert_eq!(indexed_head(&t.root, id), Some(repo.head()));
        assert!(!indexer.synced && !indexer.poll_due());
        conn.execute_batch("DROP TRIGGER no").unwrap();
        indexer.last_poll = None;
        indexer.tick();
        assert!(indexer.synced && indexer.recovered.is_empty());
        let told: crate::util::Oid = conn
            .query_row("SELECT indexed_head FROM repo_ref", [], |r| r.get(0))
            .unwrap();
        assert_eq!(told, repo.head());
    }

    /// A process may not have seen the last good list when the file goes bad. With the
    /// lease, whether it had it from the start or takes it over, it does not index, and
    /// delete what its own list lacks, before it has read the file.
    #[test]
    fn a_holder_that_cannot_read_the_config_deletes_nothing() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.txt", "a\n");
        repo.commit("Add a");
        repo.git(&["branch", "dev"]);
        let t = TestRoot::new(tmp.path().join("root"), &[("x/one", &repo)]);
        let older = std::fs::read_to_string(t.root.config_path()).unwrap();
        // The holder before saw one repository more, and one more ref.
        let table = |id: &str| {
            let url = repo.url();
            format!("\n[[repo]]\nurl = {url:?}\nid = {id:?}\nrefs = [\"HEAD\", \"dev\"]\n")
        };
        let newer = format!(
            "{}{}{}",
            testkit::CONFIG_HEAD,
            table("x/one"),
            table("x/two")
        );
        let refs = |id: &str| {
            Shard::open_ro(&t.root, id).map_or(0, |shard| heads(&shard.conn).unwrap().len())
        };
        for from_the_start in [true, false] {
            std::fs::write(t.root.config_path(), &older).unwrap();
            let old = Root::open(t.root.dir()).unwrap();
            let (path, text) = (t.root.config_path(), newer.clone());
            let index_by_a_newer_list = move || {
                std::fs::write(&path, &text).unwrap();
                let root = Root::open(path.parent().unwrap()).unwrap();
                let lease = testkit::wait_for_lease(&root);
                crate::store::sync_all(&root, &lease, &Default::default()).unwrap();
                std::fs::write(&path, format!("{text}[[repo]]\n")).unwrap();
            };
            let (mut indexer, shared, signal) = if from_the_start {
                index_by_a_newer_list();
                leased_indexer(&old)
            } else {
                let held = t.lease();
                let reader = indexer_for(&old, true);
                drop(held);
                // After this process looked at the file, and before it has the lease.
                testkit::before_next_lease(index_by_a_newer_list);
                reader
            };
            assert_eq!(indexer.lease.is_some(), from_the_start);
            for _ in 0..500 {
                indexer.tick();
                if refs("x/two") == 2 {
                    break;
                }
                std::thread::sleep(Duration::from_millis(10));
            }
            // It leaves the lease to a process that can.
            assert!(indexer.lease.is_none() && !indexer.synced);
            drop(t.lease());
            assert_eq!((refs("x/one"), refs("x/two")), (2, 2));
            // Nor does it delete a damaged shard, which it could not build again, or a
            // catalog another version made.
            let shard = t.root.shard_path("x/one");
            crate::store::db::remove_index_files(&shard).unwrap();
            std::fs::write(&shard, "no database").unwrap();
            signal.report_damage();
            crate::store::Catalog::open_rw(&t.root)
                .unwrap()
                .conn
                .execute(
                    "UPDATE meta SET value = 'other' WHERE key = 'parser_set'",
                    [],
                )
                .unwrap();
            // Neither the indexer nor a write of a session.
            indexer.tick();
            let mut ctx = lock(&shared);
            assert!(ctx.lease().is_none() && ctx.role == Role::Reader);
            ctx.caller = testkit::caller(&t.root, Some(testkit::AGENT));
            let line = json!({"category": "fact", "text": "zebrafish", "provenance": "stated", "unsourced": "the test"});
            let note = format!("{from_the_start}.md");
            crate::mcp::call_tool(
                &mut ctx,
                "note_append",
                &json!({"note": note, "title": note, "observations": [line]}),
            )
            .unwrap();
            drop(ctx);
            assert!(shard.exists() && signal.damaged.load(Ordering::Relaxed));
            // Opened anew: a connection from before would go on reading a deleted file.
            let rows: u32 = rusqlite::Connection::open(t.root.catalog_path())
                .unwrap()
                .query_row("SELECT count(*) FROM repo", [], |r| r.get(0))
                .unwrap();
            assert_eq!(rows, 2);
            // `status` cannot count what is in it, and says what the rebuild waits for; so
            // it does when the catalog cannot be opened at all.
            let status_fails = |code: &str| {
                let e = run_tool_prepared(&shared, "status", &json!({}), Ctx::follow_repos)
                    .unwrap_err();
                assert_eq!(e.code(), code, "{e}");
                assert!(e.to_string().contains("exograph.toml: "), "{e}");
            };
            status_fails("not_indexed");
            let catalog = t.root.catalog_path();
            let aside = catalog.with_extension("aside");
            std::fs::rename(&catalog, &aside).unwrap();
            std::fs::create_dir(&catalog).unwrap();
            status_fails("internal");
            std::fs::remove_dir(&catalog).unwrap();
            std::fs::rename(&aside, &catalog).unwrap();
            // An editor saves the file, and what this process knew is all of it so far.
            std::fs::write(t.root.config_path(), &older).unwrap();
            assert!(!indexer.confirm(|| std::fs::write(t.root.config_path(), &newer).unwrap()));
            // As at a start: the root was opened before there was a lease, and the file
            // holds that older list again only by the second look.
            indexer.root = old;
            assert!(indexer.root.config_is_current());
            assert!(!indexer.confirm(|| std::fs::write(t.root.config_path(), &older).unwrap()));
            std::fs::write(t.root.config_path(), &newer).unwrap();
            assert_eq!(refs("x/two"), 2);
            for _ in 0..500 {
                indexer.tick();
                if indexer.synced {
                    break;
                }
                std::thread::sleep(Duration::from_millis(10));
            }
            assert!(indexer.synced);
            assert_eq!((refs("x/one"), refs("x/two")), (2, 2));
        }
    }

    /// A lease that is lost while a call has the session is not handed to it afterwards.
    #[cfg(unix)]
    #[test]
    fn a_lease_lost_before_the_session_is_free_is_not_adopted() {
        let (_tmp, t) = bare_root();
        let holder = t.lease();
        let (mut indexer, shared, _signal) = indexer_for(&t.root, true);
        drop(holder);
        let lease = Arc::new(t.lease());
        let call = lock(&shared);
        let adopted = std::thread::scope(|scope| {
            let confirming = scope.spawn(|| indexer.confirm_for(&lease));
            std::thread::sleep(CONFIG_SETTLE * 6);
            let new = t.root.lease_path().with_extension("new");
            std::fs::write(&new, "").unwrap();
            std::fs::rename(&new, t.root.lease_path()).unwrap();
            drop(call);
            confirming.join().unwrap()
        });
        assert!(!adopted && !indexer.confirmed);
        assert!(lock(&shared).lease().is_none());
    }

    /// A process without the lease keeps no list of what to catch up with.
    #[test]
    fn a_reader_follows_the_config_and_leaves_the_work_to_the_lease_holder() {
        let (_tmp, t) = bare_root();
        let _holder = t.lease();
        let (mut indexer, shared, _signal) = indexer_for(&t.root, true);
        assert!(indexer.lease.is_none());
        let config = std::fs::read_to_string(t.root.config_path()).unwrap();
        let table = "[[repo]]\nurl = \"/srv/one\"\nid = \"x/one\"\n";
        std::fs::write(t.root.config_path(), format!("{config}{table}")).unwrap();
        indexer.tick();
        assert!(indexer.root.config.repo("x/one").is_some());
        assert!(indexer.changed.is_empty() && !indexer.unlisted);
        // Its sessions know the repository before anything of it is indexed.
        lock(&shared).follow_repos();
        let status = run_tool(&shared, "status", &json!({"repo": ["x/one"]})).unwrap();
        assert_eq!(status["repos"][0]["repo"], "x/one");
        let named = json!({"query": "a", "repo": ["x/one"], "scope": ["code"]});
        let e = run_tool(&shared, "search", &named).unwrap_err();
        assert_eq!(e.code(), "not_indexed", "{e}");
    }

    /// `rm -rf index/` under a running server takes the lock file with it. The holder
    /// must not go on as an indexer beside whoever locks the new file.
    #[test]
    fn an_indexer_whose_lock_file_was_deleted_asks_for_the_lease_again() {
        let (_tmp, t) = bare_root();
        drop(t.lease());
        let (mut indexer, shared, _signal) = leased_indexer(&t.root);
        indexer.tick();
        assert!(indexer.synced);

        indexer.retry_url = Some("/srv/one".into());
        std::fs::remove_dir_all(t.root.index_dir()).unwrap();
        // A second server starts first and takes the lease on the new lock file.
        let second = Lease::try_acquire(&t.root)
            .unwrap()
            .expect("the new file is free");
        indexer.tick();
        assert!(indexer.lease.is_none(), "the first gave its lease up");
        assert!(indexer.given_up.given_up(), "and a retry with it");
        assert_eq!(indexer.retry_url, None, "whatever that one found");
        assert_eq!(lock(&shared).role, Role::Reader);
        assert_eq!(
            run_tool(&shared, "status", &json!({})).unwrap()["server"]["role"],
            "reader"
        );
        // When the second goes, the first takes over again, as any reader would.
        drop(second);
        for _ in 0..500 {
            indexer.tick();
            if indexer.lease.is_some() {
                break;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        assert!(indexer.lease.is_some());
        assert_eq!(lock(&shared).role, Role::Indexer);
    }

    #[test]
    fn an_error_shown_to_a_client_does_not_say_where_the_root_is() {
        let (_tmp, t) = bare_root();
        let inside = t.vault().vault_dir().join("projects").join("x.md");
        let error = Error::io(
            format!("read {}", inside.display()),
            std::io::Error::other("no"),
        );
        let shown = crate::mcp::without_root_paths(&t.root, error);
        assert_eq!(
            shown.to_string(),
            "read <root>/vaults/org/projects/x.md: no"
        );
        let body = shown.to_json().to_string();
        assert!(!body.contains(t.root.dir().to_str().unwrap()), "{body}");
        // An error that names no path is the same error.
        let plain = crate::mcp::without_root_paths(&t.root, Error::not_found("no such note"));
        assert!(matches!(plain, Error::NotFound(m) if m == "no such note"));
    }

    #[test]
    fn tick_lengths() {
        let (_tmp, t) = bare_root();
        let (mut indexer, _, _) = indexer_for(&t.root, false);
        // The default poll is 90 s; the vault is looked at more often than that.
        assert_eq!(
            indexer.tick_length(),
            Duration::from_secs(VAULT_CHECK_SECONDS)
        );
        indexer.root.config.poll_seconds = 1;
        assert_eq!(indexer.tick_length(), Duration::from_secs(1));
        indexer.root.config.poll_seconds = 0;
        assert_eq!(indexer.tick_length(), Duration::from_secs(1));
        assert!(indexer.poll_due());
        indexer.last_poll = Some(Instant::now());
        indexer.root.config.poll_seconds = 3_600;
        assert!(!indexer.poll_due());
    }
}
