//! `exograph serve`: the stdio server and the HTTP server, wired to `exo_mcp`.
//!
//! Both give `exo_mcp` a [`SessionTools`] over whatever [`ToolSource`] the program was
//! started with. What the reference's servers do besides (the indexer thread, the
//! commit timer of hosted mode) belongs to the crates that index and write; see
//! NOTES.md.

use std::io::{Read, Write};
use std::net::{SocketAddr, ToSocketAddrs};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use exo_access::{Caller, DirStore, Error, Org, OsRandom, Result};
use exo_config::Config;
use exo_http::policy::AllowedHost;
use exo_http::{Server, Stopper};
use exo_json::Map;
use exo_mcp::http::{Host, Hosted, Settings};
use exo_mcp::stdio::{self, End};
use exo_mcp::{CallContext, Catalog, ServerInfo, ToolError, ToolResult, Tools};

use crate::follow::Follow;
use crate::status::VERSION;
use crate::tools::{SessionTools, ToolSet, ToolSource, root_texts, without_root};

/// The name of `serverInfo`.
pub const SERVER_NAME: &str = "exograph";

/// How often the expired exchanged credentials are removed (the reference's
/// `PRUNE_EVERY`).
pub const PRUNE_EVERY: Duration = Duration::from_secs(600);

/// The time, in Unix seconds.
pub fn now_unix() -> i64 {
    match std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH) {
        Ok(since) => i64::try_from(since.as_secs()).unwrap_or(i64::MAX),
        Err(_) => 0,
    }
}

/// The eight tools of the contract, shared by every session.
pub fn contract_catalog() -> Result<Arc<Catalog>> {
    match Catalog::contract() {
        Ok(catalog) => Ok(Arc::new(catalog)),
        Err(e) => Err(Error::internal(format!(
            "the tool schemas could not be read: {}",
            e.message
        ))),
    }
}

/// What `serverInfo` says.
pub fn server_info() -> ServerInfo {
    ServerInfo::new(SERVER_NAME, VERSION)
}

/// A writer that puts `exograph: ` before each line it is given, and writes a line
/// only when it is whole.
pub struct Prefixed<'a, W: Write> {
    inner: &'a mut W,
    line: Vec<u8>,
}

impl<'a, W: Write> Prefixed<'a, W> {
    pub fn new(inner: &'a mut W) -> Prefixed<'a, W> {
        Prefixed {
            inner,
            line: Vec::new(),
        }
    }
}

impl<W: Write> Write for Prefixed<'_, W> {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        for byte in bytes {
            self.line.push(*byte);
            if *byte == b'\n' {
                let mut whole = Vec::with_capacity(self.line.len().saturating_add(10));
                whole.extend_from_slice(b"exograph: ");
                whole.extend_from_slice(&self.line);
                self.line.clear();
                self.inner.write_all(&whole)?;
            }
        }
        Ok(bytes.len())
    }

    fn flush(&mut self) -> std::io::Result<()> {
        self.inner.flush()
    }
}

/// Serves the eight tools to one MCP client over `input` and `output` until the input
/// ends. `caller` is fixed for the whole session. One line per event goes to `log`,
/// each starting `exograph: `.
///
/// `shutdown` stops it: the input counts as ended from then on, whatever the client has
/// sent that was not read yet, and the call that runs gets
/// [`CALLS_GRACE`](exo_mcp::limits::CALLS_GRACE) to end. A read that waits for the client
/// cannot be interrupted, so the thread that waits for `shutdown` then ends the process
/// ([`Shutdown::exit`]).
///
/// `Ok` when the client closed the input, and after any stop. A client that opens with anything but a
/// request ends the session with `internal: the MCP handshake failed: ...`.
pub fn serve_stdio<S: ToolSource, R: Read, W: Write, L: Write, D: Shutdown>(
    root_dir: &Path,
    config: Config,
    caller: Option<Caller>,
    source: Arc<S>,
    input: R,
    output: &mut W,
    log: &mut L,
    shutdown: D,
) -> Result<()> {
    serve_stdio_within(
        root_dir,
        config,
        caller,
        source,
        input,
        output,
        log,
        shutdown,
        exo_mcp::limits::CALLS_GRACE,
    )
}

/// [`serve_stdio`] with another grace for the call that runs at a stop.
pub(crate) fn serve_stdio_within<S: ToolSource, R: Read, W: Write, L: Write, D: Shutdown>(
    root_dir: &Path,
    config: Config,
    caller: Option<Caller>,
    source: Arc<S>,
    input: R,
    output: &mut W,
    log: &mut L,
    shutdown: D,
    grace: Duration,
) -> Result<()> {
    let catalog = contract_catalog()?;
    let mut shutdown = shutdown;
    shutdown.listen()?;
    let turn = Arc::new(StdioTurn {
        at: Mutex::new(StdioAt::default()),
        changed: Condvar::new(),
    });
    let stop = StdioStop {
        turn: turn.clone(),
        source: source.clone(),
        root_dir: root_dir.to_path_buf(),
        config: config.clone(),
    };
    std::thread::spawn(move || {
        if let Some(name) = shutdown.wait() {
            StderrLog.line(&format!("{name}: stopping"));
            if stop.stop(grace) {
                shutdown.exit();
            }
        }
    });
    // One list of repositories for the session and the indexer thread (issue #329).
    let follow = Arc::new(Follow::new(root_dir, &config));
    source.start_serving(root_dir, &config, &follow);
    let set = source.open(root_dir, &config);
    let mut log = Prefixed::new(log);
    let _ = writeln!(log, "serving {} as {}", root_dir.display(), set.role());
    let tools = SessionTools::new(catalog, root_dir, config, set)
        .via("stdio")
        .following(follow, true);
    let input = StoppableInput {
        inner: input,
        turn: turn.clone(),
    };
    let mut tools = StdioTools {
        inner: tools,
        turn: turn.clone(),
    };
    let ended = stdio::serve(
        input,
        output,
        &mut log,
        server_info(),
        caller.as_ref(),
        &mut tools,
    );
    let stopped = turn.settle();
    source.stop_serving();
    crate::events::flush();
    match ended {
        // As the reference: once it is told to stop, a client that is gone is no failure.
        _ if stopped => Ok(()),
        End::Closed => Ok(()),
        End::Fatal(why) => Err(Error::internal(why)),
        End::Io(e) => Err(Error::internal(format!("the MCP service stopped: {e}"))),
    }
}

/// What the thread that serves over stdio is doing, for the one that stops it.
struct StdioTurn {
    at: Mutex<StdioAt>,
    changed: Condvar,
}

#[derive(Default)]
struct StdioAt {
    /// Waiting for input: nothing runs.
    reading: bool,
    /// A tool call runs.
    calling: bool,
    /// A stop was asked for: no more input is given out.
    stopping: bool,
    /// The session is over: the serving thread ends the server itself.
    over: bool,
    /// The stop does not wait for the serving thread any more, and ends the server.
    taken: bool,
    /// It has done so, but for the end of the process.
    stopped: bool,
}

impl StdioTurn {
    /// The session is over. Returns when the serving thread may end the process: when a
    /// stop has taken that over, not before the stop is done. True when a stop was asked for.
    fn settle(&self) -> bool {
        let mut at = lock(&self.at);
        at.over = true;
        self.changed.notify_all();
        while at.taken && !at.stopped {
            at = match self.changed.wait(at) {
                Ok(at) => at,
                Err(poisoned) => poisoned.into_inner(),
            };
        }
        at.stopping
    }
}

/// Standard input that ends when the server is told to stop.
struct StoppableInput<R> {
    inner: R,
    turn: Arc<StdioTurn>,
}

impl<R: Read> Read for StoppableInput<R> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        {
            let mut at = lock(&self.turn.at);
            if at.stopping {
                return Ok(0);
            }
            at.reading = true;
        }
        let read = self.inner.read(buf);
        let mut at = lock(&self.turn.at);
        if at.stopping {
            // What came too late is not served.
            return Ok(0);
        }
        at.reading = false;
        read
    }
}

/// The session's tools, which say when one of them runs.
struct StdioTools<T> {
    inner: T,
    turn: Arc<StdioTurn>,
}

impl<T: Tools> Tools for StdioTools<T> {
    fn catalog(&self) -> &Catalog {
        self.inner.catalog()
    }

    fn dispatch(
        &mut self,
        name: &str,
        args: &Map,
        caller: Option<&Caller>,
        context: &CallContext<'_>,
    ) -> ToolResult {
        {
            let mut at = lock(&self.turn.at);
            // Read together with the call that ran at the stop.
            if at.stopping {
                return Err(ToolError::refused(
                    "the call was cancelled before it ran; nothing was done",
                ));
            }
            at.calling = true;
        }
        // The session's own tools admit, validate and record it.
        let result = self.inner.dispatch(name, args, caller, context);
        lock(&self.turn.at).calling = false;
        result
    }

    fn call(
        &mut self,
        name: &str,
        args: &Map,
        caller: Option<&Caller>,
        context: &CallContext<'_>,
    ) -> ToolResult {
        self.inner.call(name, args, caller, context)
    }
}

/// What a stop of a stdio server needs.
struct StdioStop<S> {
    turn: Arc<StdioTurn>,
    source: Arc<S>,
    root_dir: PathBuf,
    config: Config,
}

impl<S: ToolSource> StdioStop<S> {
    /// Stops the server: waits up to `grace` for what it is doing. True when the process
    /// has yet to be ended, false when the serving thread ends it by returning.
    fn stop(&self, grace: Duration) -> bool {
        let started = Instant::now();
        let mut at = lock(&self.turn.at);
        at.stopping = true;
        if at.calling {
            StderrLog.line(&format!(
                "waiting up to {} seconds for 1 running tool call(s) to finish",
                grace.as_secs()
            ));
        }
        while !at.reading && !at.over {
            let left = grace.saturating_sub(started.elapsed());
            if left.is_zero() {
                break;
            }
            at = match self.turn.changed.wait_timeout(at, left) {
                Ok((at, _)) => at,
                Err(poisoned) => poisoned.into_inner().0,
            };
        }
        if at.over {
            return false;
        }
        at.taken = true;
        let (late, calling) = (!at.reading, at.calling);
        drop(at);
        if calling {
            StderrLog.line("1 tool call(s) still running; a write among them that has not begun will not be made");
        }
        if late {
            self.source.end_writes(&self.root_dir, &self.config);
        }
        self.source.stop_serving();
        crate::events::flush();
        lock(&self.turn.at).stopped = true;
        self.turn.changed.notify_all();
        true
    }
}

// ---------------------------------------------------------------------------
// HTTP
// ---------------------------------------------------------------------------

/// Where the lines of a running HTTP server go. Many threads write to one.
pub trait Log: Send + Sync + 'static {
    /// One line, without `exograph: ` and without a line end.
    fn line(&self, text: &str);
}

/// Standard error, each line starting `exograph: `. A line that cannot be written is
/// dropped.
#[derive(Clone, Copy, Debug, Default)]
pub struct StderrLog;

impl Log for StderrLog {
    fn line(&self, text: &str) {
        let mut whole = String::with_capacity(text.len().saturating_add(11));
        whole.push_str("exograph: ");
        whole.push_str(text);
        whole.push('\n');
        let _ = std::io::stderr().lock().write_all(whole.as_bytes());
    }
}

/// What tells a running server to stop: SIGTERM and SIGINT in the reference.
///
/// Rust's std cannot wait for a signal, and Rattle's can only through its own
/// `std::signal::Signals`, which must be made before any thread starts. So the value
/// is made by `main` and handed in. See NOTES.md, "Signals".
pub trait Shutdown: Send + 'static {
    /// Starts to listen, before the server starts any work a stop must clean up: what
    /// asks from now on is told by [`Shutdown::wait`] instead of ending the process.
    /// [`serve_http`], [`serve_stdio`] and the CLI launchers for `serve --http` and `ui`
    /// each call it once. Direct callers of [`HttpServer::run`] must call it themselves.
    /// Nothing to do by default.
    fn listen(&mut self) -> Result<()> {
        Ok(())
    }

    /// Blocks until the server should stop, and gives the name of what asked, such as
    /// `SIGTERM`. `None` when nothing will ever ask: the server then runs until the
    /// process is killed.
    fn wait(&mut self) -> Option<String>;

    /// Ends the process with status 0. A stdio server is stopped with it while its main
    /// thread still waits for input, which nothing can interrupt. Whoever's
    /// [`Shutdown::wait`] gives a name must do it; by default nothing happens.
    fn exit(&self) {}
}

/// Nothing asks: the default disposition of SIGTERM and SIGINT ends the process.
#[derive(Clone, Copy, Debug, Default)]
pub struct NoSignals;

impl Shutdown for NoSignals {
    fn wait(&mut self) -> Option<String> {
        None
    }
}

/// The addresses `addr` names. `refused` when one is not a loopback address and
/// `allow_remote` is false.
pub fn bind_addresses(addr: &str, allow_remote: bool) -> Result<Vec<SocketAddr>> {
    let mut addrs: Vec<SocketAddr> = Vec::new();
    match addr.to_socket_addrs() {
        Ok(found) => {
            for one in found {
                addrs.push(one);
            }
        }
        Err(e) => {
            return Err(Error::invalid(
                "http",
                format!("{addr:?} is not an address: {e}"),
            ));
        }
    }
    if addrs.is_empty() {
        return Err(Error::invalid("http", format!("{addr:?} names no address")));
    }
    if !allow_remote {
        for one in &addrs {
            if !one.ip().is_loopback() {
                return Err(Error::refused(format!(
                    "{one} is not a loopback address; pass --allow-remote to serve on it, and terminate TLS in front of the server"
                )));
            }
        }
    }
    Ok(addrs)
}

/// The values of `--allowed-host`.
pub fn allowed_hosts(values: &[String]) -> Result<Vec<AllowedHost>> {
    let mut hosts = Vec::with_capacity(values.len());
    for value in values {
        match AllowedHost::parse(value.trim()) {
            Some(host) => hosts.push(host),
            None => {
                return Err(Error::invalid(
                    "allowed-host",
                    format!("{value:?} is not a host name, IP address or host:port"),
                ));
            }
        }
    }
    Ok(hosts)
}

/// What `exo_mcp`'s HTTP transport needs from this program: the clock, the
/// credentials of the root, `exograph.toml` read again for each request, and the tools
/// of each new session.
pub struct CliHost<S: ToolSource, L: Log> {
    pub(crate) root_dir: PathBuf,
    pub(crate) api: crate::api::Sessions<S::Set>,
    roots: Vec<String>,
    catalog: Arc<Catalog>,
    pub(crate) source: S,
    log: L,
    /// The `[[repo]]` list every session of this server follows, and its indexer thread.
    pub(crate) follow: Arc<Follow>,
}

impl<S: ToolSource, L: Log> CliHost<S, L> {
    pub(crate) fn ui_tools(&self, config: &Config) -> SessionTools<S::Set> {
        let set = self.source.open(&self.root_dir, config);
        SessionTools::new(self.catalog.clone(), &self.root_dir, config.clone(), set)
            .via("ui")
            .with_slots(self.api.calls.clone())
            .following(self.follow.clone(), false)
    }

    /// The host of a server that starts on `root_dir` with `config`.
    pub fn new(
        root_dir: &Path,
        config: &Config,
        catalog: Arc<Catalog>,
        source: S,
        log: L,
    ) -> CliHost<S, L> {
        CliHost {
            api: crate::api::Sessions::new(),
            root_dir: root_dir.to_path_buf(),
            roots: root_texts(root_dir),
            catalog,
            source,
            log,
            follow: Arc::new(Follow::new(root_dir, config)),
        }
    }
}

impl<S: ToolSource, L: Log> Host for CliHost<S, L> {
    type Tools = SessionTools<S::Set>;
    type Store = DirStore;
    type Random = OsRandom;

    fn write_sessions(&self, line: &str) -> (usize, usize) {
        self.api.count(line)
    }

    fn now(&self) -> i64 {
        now_unix()
    }

    fn store(&self) -> DirStore {
        DirStore::new(&self.root_dir)
    }

    fn random(&self) -> OsRandom {
        OsRandom
    }

    fn org(&self) -> std::result::Result<Org, String> {
        match Config::load(&self.root_dir) {
            Ok(config) => Ok(config.org),
            Err(e) => Err(e.to_string()),
        }
    }

    fn open(&self) -> SessionTools<S::Set> {
        let tools = match Config::load(&self.root_dir) {
            Ok(config) => {
                let set = self.source.open(&self.root_dir, &config);
                // The caller of each request is judged by the file as it is then, and a
                // bad file refuses the request, so nothing refused is ever reported here.
                SessionTools::new(self.catalog.clone(), &self.root_dir, config, set)
                    .following(self.follow.clone(), false)
            }
            Err(e) => SessionTools::broken(self.catalog.clone(), &self.root_dir, &e.to_string()),
        };
        // Even a failed reload after authentication must wait for admission before validation.
        tools.via("http").with_slots(self.api.calls.clone())
    }

    fn log(&self, line: &str) {
        self.log.line(line);
    }

    fn public_text(&self, text: &str) -> String {
        without_root(text, &self.roots)
    }
}

pub(crate) fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    match mutex.lock() {
        Ok(guard) => guard,
        Err(poisoned) => poisoned.into_inner(),
    }
}

/// Set when the server is over, so that the prune timer ends with it.
struct Over {
    done: Mutex<bool>,
    changed: Condvar,
}

/// Waits `period`, or until the server is over. True when it is over.
fn wait_over(over: &Over, period: Duration) -> bool {
    let started = std::time::Instant::now();
    let mut done = lock(&over.done);
    loop {
        if *done {
            return true;
        }
        let left = period.saturating_sub(started.elapsed());
        if left.is_zero() {
            return false;
        }
        done = match over.changed.wait_timeout(done, left) {
            Ok((guard, _)) => guard,
            Err(poisoned) => poisoned.into_inner().0,
        };
    }
}

/// A bound HTTP server that has not started to serve.
pub struct HttpServer<S: ToolSource, L: Log> {
    server: Server,
    hosted: Arc<Hosted<CliHost<S, L>>>,
    allow_remote: bool,
    root_dir: PathBuf,
    config: Config,
}

impl<S: ToolSource, L: Log> HttpServer<S, L> {
    /// Checks `addr` and the allowed hosts, removes the exchanged credentials that are
    /// over, and binds. Nothing is served yet.
    pub fn bind(
        root_dir: &Path,
        config: &Config,
        addr: &str,
        allow_remote: bool,
        allowed: &[String],
        source: S,
        log: L,
    ) -> Result<HttpServer<S, L>> {
        let addrs = bind_addresses(addr, allow_remote)?;
        let extra = allowed_hosts(allowed)?;
        let catalog = contract_catalog()?;
        let mut bound: Option<Server> = None;
        let mut failure: Option<std::io::Error> = None;
        for one in &addrs {
            match Server::bind(*one) {
                Ok(server) => {
                    bound = Some(server);
                    break;
                }
                Err(e) => failure = Some(e),
            }
        }
        let server = match bound {
            Some(server) => server,
            None => {
                let e = match failure {
                    Some(e) => e,
                    None => std::io::Error::other("no address"),
                };
                return Err(Error::io(format!("listen on {addr}"), e));
            }
        };
        let host = CliHost::new(root_dir, config, catalog, source, log);
        let mut settings = Settings::contract(server_info(), server.local_addr().ip(), &extra);
        // Reserve half the spare descriptors for connections, indexing and
        // requests. Measure once, before server threads can contend for them.
        use exo_mcp::limits::{DESCRIPTORS_PER_SESSION, MAX_SESSIONS, SessionCaps};
        let mut held = Vec::new();
        while held.len() < 2 * DESCRIPTORS_PER_SESSION * MAX_SESSIONS {
            match std::fs::File::open("/dev/null") {
                Ok(file) => held.push(file),
                Err(_) => break,
            }
        }
        settings.caps = SessionCaps::for_free_descriptors(held.len());
        drop(held);
        let hosted = Arc::new(Hosted::new(host, settings));
        let removed = hosted.prune();
        if removed > 0 {
            hosted
                .host()
                .log
                .line(&format!("removed {removed} expired exchanged credentials"));
        }
        Ok(HttpServer {
            server,
            hosted,
            allow_remote,
            root_dir: root_dir.to_path_buf(),
            config: config.clone(),
        })
    }

    /// The address bound, with the port the system chose for port 0.
    pub fn local_addr(&self) -> SocketAddr {
        self.server.local_addr()
    }

    /// Asks a running [`HttpServer::run`] to return, as a signal would: new requests
    /// are refused, the calls in flight get their grace, the accept loop ends.
    pub fn stopper(&self) -> HttpStopper<S, L> {
        HttpStopper {
            hosted: self.hosted.clone(),
            stopper: self.server.stopper(),
        }
    }

    /// Serves on this thread until `shutdown` says to stop (or a [`HttpStopper`] does).
    /// Beside it run the thread that waits for `shutdown`, the ten-minute timer that
    /// removes expired exchanged credentials, and whatever the tool source keeps
    /// running while it serves ([`ToolSource::start_serving`]).
    pub fn run<D: Shutdown>(self, shutdown: D) {
        self.run_with_ui(shutdown, false);
    }

    pub(crate) fn run_with_ui<D: Shutdown>(self, shutdown: D, ui: bool) {
        let local = self.server.local_addr();
        let source = &self.hosted.host().source;
        source.start_serving(&self.root_dir, &self.config, &self.hosted.host().follow);
        source.start_hosting(&self.root_dir, &self.config);
        let role = source.open(&self.root_dir, &self.config).role();
        self.hosted.host().log.line(&format!(
            "serving {} as {role} over HTTP at http://{local}/mcp",
            self.root_dir.display(),
        ));
        let over = Arc::new(Over {
            done: Mutex::new(false),
            changed: Condvar::new(),
        });

        let waiting = HttpStopper {
            hosted: self.hosted.clone(),
            stopper: self.server.stopper(),
        };
        let mut shutdown = shutdown;
        std::thread::spawn(move || {
            if let Some(name) = shutdown.wait() {
                waiting.hosted.host().log.line(&format!("{name}: stopping"));
                waiting.stop();
            }
        });

        let pruned = self.hosted.clone();
        let timer_over = over.clone();
        let timer = std::thread::spawn(move || {
            while !wait_over(&timer_over, PRUNE_EVERY) {
                let removed = pruned.prune();
                if removed > 0 {
                    pruned
                        .host()
                        .log
                        .line(&format!("removed {removed} expired exchanged credentials"));
                }
            }
        });

        let config = exo_http::Config::contract(self.allow_remote);
        if ui {
            let handler = crate::api::Inspector::new(self.hosted.clone(), None);
            self.server.serve(config, Arc::new(handler));
        } else {
            self.server.serve(config, self.hosted.clone());
        }

        // First: no write may begin from here on.
        self.hosted.host().source.stop_hosting();
        *lock(&over.done) = true;
        over.changed.notify_all();
        let _ = timer.join();
        crate::events::flush();
        self.hosted.host().source.stop_serving();
    }
}

/// Stops one [`HttpServer`].
pub struct HttpStopper<S: ToolSource, L: Log> {
    hosted: Arc<Hosted<CliHost<S, L>>>,
    stopper: Stopper,
}

impl<S: ToolSource, L: Log> HttpStopper<S, L> {
    /// True when every call in flight finished within its grace.
    pub fn stop(&self) -> bool {
        self.hosted.shutdown(&self.stopper)
    }
}

/// `exograph serve --http`: binds, serves, and returns when `shutdown` stops it.
pub fn serve_http<S: ToolSource, L: Log, D: Shutdown>(
    root_dir: &Path,
    config: &Config,
    addr: &str,
    allow_remote: bool,
    allowed: &[String],
    source: S,
    log: L,
    shutdown: D,
) -> Result<()> {
    let mut shutdown = shutdown;
    // First, as the reference does: from here on a stop is a clean one.
    shutdown.listen()?;
    let server = HttpServer::bind(root_dir, config, addr, allow_remote, allowed, source, log)?;
    server.run(shutdown);
    Ok(())
}
