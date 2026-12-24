//! One MCP session as a state machine, with no transport and no IO of its own:
//! [`handle`] takes the state, one message and who is calling, and gives the next state
//! and the messages to send. The tools sit behind [`Tools`].
//!
//! The behaviour is rmcp 3.12.0's server loop as the Rust reference configures it
//! (`ServerCapabilities` with tools only): see NOTES.md, "Sessions".
//!
//! Nothing here can panic on input. A tool's failure is a value ([`ToolError`]); there
//! is no unwinding to catch, so [`Tools::call`] must return its errors.

use std::sync::Arc;

use exo_access::Caller;
use exo_json::{Map, ObjectBuilder, Value};

use crate::error::ToolError;
use crate::jsonrpc::{
    INVALID_PARAMS, Incoming, Outgoing, Request, RequestId, RpcError, UNSUPPORTED_PROTOCOL_VERSION,
};
use crate::rules;
use crate::schema::Catalog;

/// The protocol versions the server speaks, oldest first.
pub const SUPPORTED_VERSIONS: [&str; 5] = [
    "2024-11-05",
    "2025-03-26",
    "2025-06-18",
    "2025-11-25",
    "2026-07-28",
];
/// The first version without an `initialize` handshake: every request carries the
/// version, the client's capabilities and its name in `_meta`.
pub const NO_INITIALIZE: &str = "2026-07-28";
/// What `initialize` answers to a version it cannot echo.
pub const LATEST_WITH_INITIALIZE: &str = "2025-11-25";

pub const META_PROTOCOL_VERSION: &str = "io.modelcontextprotocol/protocolVersion";
pub const META_CLIENT_CAPABILITIES: &str = "io.modelcontextprotocol/clientCapabilities";
pub const META_CLIENT_INFO: &str = "io.modelcontextprotocol/clientInfo";
pub const META_SERVER_INFO: &str = "io.modelcontextprotocol/serverInfo";

/// What the server calls itself in `initialize` and `server/discover`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ServerInfo {
    pub name: String,
    pub version: String,
}

impl ServerInfo {
    pub fn new(name: &str, version: &str) -> ServerInfo {
        ServerInfo {
            name: name.to_string(),
            version: version.to_string(),
        }
    }
}

/// What a client says it is (`clientInfo`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ClientInfo {
    pub name: String,
    pub version: String,
}

impl ClientInfo {
    /// The harness string of an author record: the name and version, trimmed, such as
    /// `claude-code 2.1.332` (contract 5.1). `None` for a client that names nothing.
    pub fn harness(&self) -> Option<String> {
        let name = self.name.trim();
        let version = self.version.trim();
        let mut text = String::from(name);
        if !version.is_empty() {
            text.push(' ');
            text.push_str(version);
        }
        if text.is_empty() { None } else { Some(text) }
    }
}

/// A tool's answer: the response object of contract 3.2, or the error of 3.3.
pub type ToolResult = Result<Value, ToolError>;

/// What a tool call knows besides its arguments.
#[derive(Clone, Copy, Debug)]
pub struct CallContext<'a> {
    /// The arguments as the caller wrote them, before defaults ("given" in the rules).
    pub given: &'a Map,
    /// What the client says it is: the request's own `_meta`, else the last
    /// `initialize`, else what an earlier call of the session said.
    pub client: Option<&'a ClientInfo>,
    /// The protocol version the request is answered under, when one is known.
    pub protocol_version: Option<&'a str>,
    pub request_id: &'a RequestId,
}

/// The tools of one session. Another crate implements the eight.
///
/// One value serves one session, as one `Ctx` does in the reference: it may keep the
/// session's read-set and write count between calls. Shared things (the root, the
/// index) belong behind a pointer inside it.
pub trait Tools {
    /// The tool definitions: [`Catalog::contract`] for the eight of the contract.
    fn catalog(&self) -> &Catalog;

    /// The same catalog, to list the tools while one of them runs. An implementation
    /// that holds it behind an `Arc` gives that one.
    fn shared_catalog(&self) -> Arc<Catalog> {
        Arc::new(self.catalog().clone())
    }

    /// Wait for shared HTTP capacity after obtaining the session turn. An explicit
    /// cancellation can still withdraw the call until it is admitted.
    fn with_http_admission(
        &mut self,
        _name: &str,
        cancelled: &std::sync::atomic::AtomicBool,
        run: impl FnOnce(&mut Self) -> Outgoing,
    ) -> Option<Outgoing>
    where
        Self: Sized,
    {
        if cancelled.load(std::sync::atomic::Ordering::Acquire) {
            None
        } else {
            Some(run(self))
        }
    }

    /// Run the entire operation, including validation and outcome recording.
    fn dispatch(
        &mut self,
        name: &str,
        args: &Map,
        caller: Option<&Caller>,
        context: &CallContext<'_>,
    ) -> ToolResult
    where
        Self: Sized,
    {
        run_admitted(self, name, args, caller, context)
    }

    /// Observe the final outcome, including unknown names and invalid arguments.
    fn completed(
        &self,
        _name: &str,
        _who: Option<&Caller>,
        _context: &CallContext<'_>,
        _result: &ToolResult,
        _elapsed: std::time::Duration,
    ) {
    }

    /// Runs one tool. `name` is a tool of the catalog; `args` passed the tool's schema
    /// and rules and has every default filled in. `caller` is who the transport says
    /// is calling; no argument can change it.
    ///
    /// Must not panic: a panic ends the process. Every failure is a [`ToolError`]. The
    /// answer is printed with its keys sorted, as the reference prints it.
    fn call(
        &mut self,
        name: &str,
        args: &Map,
        caller: Option<&Caller>,
        context: &CallContext<'_>,
    ) -> ToolResult;
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Phase {
    /// Nothing but `ping` and `server/discover` has been answered yet.
    Start,
    Open,
    /// The first message was not a request; the session is over.
    Failed,
}

/// The state of one session.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Session {
    phase: Phase,
    /// The session opened on a request with per-request metadata, without
    /// `initialize`: every later request needs the metadata too.
    inline: bool,
    /// The version of the last `initialize`: negotiated for the one that opened the
    /// session, as the client wrote it for a later one (rmcp's behaviour).
    peer_version: Option<String>,
    client: Option<ClientInfo>,
    server: ServerInfo,
}

impl Session {
    /// A session that has seen no message.
    pub fn new(server: ServerInfo) -> Session {
        Session {
            phase: Phase::Start,
            inline: false,
            peer_version: None,
            client: None,
            server,
        }
    }

    /// A session that is open without a handshake, under `version`: what one request
    /// of the stateless HTTP lifecycle is served in.
    pub fn direct(server: ServerInfo, version: &str) -> Session {
        Session {
            phase: Phase::Open,
            inline: false,
            peer_version: Some(version.to_string()),
            client: None,
            server,
        }
    }

    pub fn is_open(&self) -> bool {
        self.phase == Phase::Open
    }

    pub fn has_failed(&self) -> bool {
        self.phase == Phase::Failed
    }

    /// What the client last said it is.
    pub fn client(&self) -> Option<&ClientInfo> {
        self.client.as_ref()
    }

    pub fn peer_version(&self) -> Option<&str> {
        self.peer_version.as_deref()
    }

    pub fn server(&self) -> &ServerInfo {
        &self.server
    }
}

/// What one message did.
#[derive(Clone, Debug, PartialEq)]
pub struct Step {
    pub state: Session,
    /// The messages to send, in order. At most one today: the answer to a request.
    pub out: Vec<Outgoing>,
    /// Set when the session cannot go on: the transport stops and reports it.
    pub fatal: Option<String>,
}

/// Handles one message of a session.
pub fn handle<T: Tools>(
    state: Session,
    message: Incoming,
    caller: Option<&Caller>,
    tools: &mut T,
) -> Step {
    match begin(state, message, tools.catalog()) {
        Begun::Done(step) => step,
        Begun::Call(state, call) => {
            let mut state = state;
            let client = call.announce(&mut state);
            let out = call.run(client.as_ref(), caller, tools);
            Step {
                state,
                out: vec![out],
                fatal: None,
            }
        }
    }
}

/// What [`begin`] made of a message.
#[derive(Clone, Debug, PartialEq)]
pub enum Begun {
    /// It is handled.
    Done(Step),
    /// It is a tool call, which has yet to run.
    Call(Session, ToolCall),
}

/// A tool call read from a request: what is left to do is to run the tool.
#[derive(Clone, Debug, PartialEq)]
pub struct ToolCall {
    id: RequestId,
    pub(crate) name: String,
    arguments: Map,
    /// What the request's own `_meta` says the client is.
    client: Option<ClientInfo>,
    /// The protocol version the request is answered under, when one is known.
    version: Option<String>,
    modern: bool,
}

impl ToolCall {
    /// Notes in the session what the request says the client is; what the session then
    /// knows of it. For the call's own turn, so that calls say it in the order they run.
    pub fn announce(&self, state: &mut Session) -> Option<ClientInfo> {
        if let Some(client) = &self.client {
            state.client = Some(client.clone());
        }
        state.client.clone()
    }

    /// Validates and runs the call ([`run_tool`]); the answer to the request.
    pub fn run<T: Tools>(
        &self,
        client: Option<&ClientInfo>,
        caller: Option<&Caller>,
        tools: &mut T,
    ) -> Outgoing {
        let context = CallContext {
            given: &self.arguments,
            client,
            protocol_version: self.version.as_deref(),
            request_id: &self.id,
        };
        self.answer(run_tool(
            tools,
            &self.name,
            &self.arguments,
            caller,
            &context,
        ))
    }

    /// The answer to the request when the call ended with `outcome`.
    pub fn answer(&self, outcome: ToolResult) -> Outgoing {
        Outgoing::Result {
            id: self.id.clone(),
            result: tool_result(outcome, self.modern),
        }
    }
}

/// What a request gets before any tool runs.
enum Reply {
    Out(Outgoing),
    Call(ToolCall),
}

impl Reply {
    fn begun(self, state: Session) -> Begun {
        match self {
            Reply::Out(out) => Begun::Done(Step {
                state,
                out: vec![out],
                fatal: None,
            }),
            Reply::Call(call) => Begun::Call(state, call),
        }
    }
}

/// [`handle`] up to the point where a tool would run: everything but a tool call is
/// answered here, without the session's tools, so also while one of them runs.
pub fn begin(state: Session, message: Incoming, catalog: &Catalog) -> Begun {
    let mut state = state;
    match state.phase {
        Phase::Failed => Begun::Done(Step {
            state,
            out: Vec::new(),
            fatal: None,
        }),
        Phase::Start => match message {
            Incoming::Request(request) => {
                let reply = start(&mut state, &request, catalog);
                reply.begun(state)
            }
            other => {
                state.phase = Phase::Failed;
                let what = match other {
                    Incoming::Notification(n) => format!("the notification {:?}", n.method),
                    Incoming::Response { .. } => "a response".to_string(),
                    Incoming::Error { .. } => "an error response".to_string(),
                    Incoming::Request(_) => "a request".to_string(),
                };
                Begun::Done(Step {
                    state,
                    out: Vec::new(),
                    fatal: Some(format!(
                        "the MCP handshake failed: expect initialized request, but received {what}"
                    )),
                })
            }
        },
        Phase::Open => match message {
            Incoming::Request(request) => {
                let reply = dispatch(&mut state, &request, catalog, false);
                reply.begun(state)
            }
            // A session handles no notification: `initialized`, `progress` and unknown
            // ones change nothing, and `cancelled` is the transport's, which knows the
            // calls that wait (over stdio a request is answered before the next message
            // is read, so there is never one left to cancel). It makes no request, so a
            // response answers nothing.
            Incoming::Notification(_) | Incoming::Response { .. } | Incoming::Error { .. } => {
                Begun::Done(Step {
                    state,
                    out: Vec::new(),
                    fatal: None,
                })
            }
        },
    }
}

/// The id of the request that `message` cancels, when it is a `notifications/cancelled`.
pub fn cancels(message: &Incoming) -> Option<RequestId> {
    let Incoming::Notification(notification) = message else {
        return None;
    };
    if notification.method != "notifications/cancelled" {
        return None;
    }
    let params = notification.params.as_ref()?;
    // As rmcp reads it: a reason that is no text makes the whole no cancel.
    match params.get("reason") {
        None | Some(Value::Null) | Some(Value::String(_)) => {}
        Some(_) => return None,
    }
    RequestId::from_value(params.get("requestId")?)
}

/// A request before the session is open.
fn start(state: &mut Session, request: &Request, catalog: &Catalog) -> Reply {
    if request.method == "ping" {
        return Reply::Out(Outgoing::Result {
            id: request.id.clone(),
            result: Value::Object(Map::new()),
        });
    }
    if initialize_params(request).is_some() {
        state.phase = Phase::Open;
        return dispatch(state, request, catalog, true);
    }
    let missing = missing_meta(&request.meta);
    let requested = match (meta_version(&request.meta), missing.is_empty()) {
        (Some(version), true) => version,
        _ => {
            return Reply::Out(Outgoing::Error {
                id: Some(request.id.clone()),
                error: missing_meta_error(&missing),
            });
        }
    };
    if is_discover(request) {
        return dispatch(state, request, catalog, false);
    }
    if !SUPPORTED_VERSIONS.contains(&requested) {
        return Reply::Out(Outgoing::Error {
            id: Some(request.id.clone()),
            error: unsupported_version(requested),
        });
    }
    state.phase = Phase::Open;
    state.inline = true;
    dispatch(state, request, catalog, false)
}

/// A request of an open session (and `initialize` or `server/discover` before it).
/// `opening` is true for the `initialize` that opens the session.
fn dispatch(state: &mut Session, request: &Request, catalog: &Catalog, opening: bool) -> Reply {
    let id = request.id.clone();
    let requested = meta_version(&request.meta);
    let version: Option<String> = match requested {
        Some(version) => Some(version.to_string()),
        None => state.peer_version.clone(),
    };
    let modern = match &version {
        Some(version) => version.as_str() >= NO_INITIALIZE,
        None => false,
    };
    let initialize = initialize_params(request);
    let discover = is_discover(request);
    let mut needs_meta = false;
    if initialize.is_none() {
        if let Some(requested) = requested
            && !SUPPORTED_VERSIONS.contains(&requested)
        {
            return Reply::Out(Outgoing::Error {
                id: Some(id),
                error: unsupported_version(requested),
            });
        }
        needs_meta = discover
            || state.inline
            || match requested {
                Some(requested) => requested >= NO_INITIALIZE,
                None => false,
            };
        if needs_meta {
            let missing = missing_meta(&request.meta);
            if !missing.is_empty() {
                return Reply::Out(Outgoing::Error {
                    id: Some(id),
                    error: missing_meta_error(&missing),
                });
            }
        }
    }
    let legacy = !needs_meta && !modern;

    if let Some(params) = initialize {
        let negotiated = negotiate(&params.version);
        state.peer_version = Some(if opening {
            negotiated.to_string()
        } else {
            params.version
        });
        state.client = Some(params.client);
        let result = ObjectBuilder::new()
            .field("protocolVersion", negotiated)
            .field("capabilities", capabilities())
            .field("serverInfo", server_info(&state.server))
            .build();
        return Reply::Out(Outgoing::Result { id, result });
    }
    if discover {
        let mut versions = Vec::with_capacity(SUPPORTED_VERSIONS.len());
        for version in SUPPORTED_VERSIONS {
            versions.push(Value::from(version));
        }
        let meta = ObjectBuilder::new()
            .field(META_SERVER_INFO, server_info(&state.server))
            .build();
        let result = ObjectBuilder::new()
            .field("resultType", "complete")
            .field("supportedVersions", Value::Array(versions))
            .field("capabilities", capabilities())
            .field("ttlMs", 0u64)
            .field("cacheScope", "private")
            .field("_meta", meta)
            .build();
        return Reply::Out(Outgoing::Result { id, result });
    }
    let out = match request.method.as_str() {
        "ping" => {
            if legacy {
                Outgoing::Result {
                    id,
                    result: Value::Object(Map::new()),
                }
            } else {
                Outgoing::Error {
                    id: Some(id),
                    error: RpcError::method_not_found("ping"),
                }
            }
        }
        "tools/list" => {
            let listed = catalog.listed().clone();
            let result = if modern {
                ObjectBuilder::new()
                    .field("resultType", "complete")
                    .field("ttlMs", 0u64)
                    .field("cacheScope", "private")
                    .field("tools", listed)
                    .build()
            } else {
                ObjectBuilder::new().field("tools", listed).build()
            };
            Outgoing::Result { id, result }
        }
        "tools/call" => {
            let result = match tool_call(request) {
                Some((name, arguments)) => {
                    return Reply::Call(ToolCall {
                        id,
                        name: name.to_string(),
                        arguments,
                        client: meta_client(&request.meta),
                        version,
                        modern,
                    });
                }
                // rmcp could not read the params as a call: a failed call that names
                // the field, printed through a `serde_json::Value` and so with its keys
                // sorted and `resultType` under every version.
                None => {
                    let body = malformed_call(request).to_json();
                    let mut result = ObjectBuilder::new()
                        .field("content", text_content(&body, true))
                        .field("isError", true)
                        .field("resultType", "complete")
                        .field("structuredContent", body)
                        .build();
                    result.sort_all_keys();
                    result
                }
            };
            Outgoing::Result { id, result }
        }
        method => Outgoing::Error {
            id: Some(id),
            error: RpcError::method_not_found(method),
        },
    };
    Reply::Out(out)
}

/// Validates and runs one tool call: the name, the schema, the rules, then the tool.
/// The answer has its keys sorted at every level, as the reference's `Value` prints.
pub fn run_tool<T: Tools>(
    tools: &mut T,
    name: &str,
    arguments: &Map,
    caller: Option<&Caller>,
    context: &CallContext<'_>,
) -> ToolResult {
    tools.dispatch(name, arguments, caller, context)
}

/// Validate, run and record a call after session admission.
pub fn run_admitted<T: Tools>(
    tools: &mut T,
    name: &str,
    arguments: &Map,
    caller: Option<&Caller>,
    context: &CallContext<'_>,
) -> ToolResult {
    let started = std::time::Instant::now();
    let result = validated_call(tools, name, arguments, caller, context);
    tools.completed(name, caller, context, &result, started.elapsed());
    result
}

fn validated_call<T: Tools>(
    tools: &mut T,
    name: &str,
    arguments: &Map,
    caller: Option<&Caller>,
    context: &CallContext<'_>,
) -> ToolResult {
    let validated = {
        let catalog = tools.catalog();
        if catalog.find(name).is_none() {
            let mut names = String::new();
            for (i, def) in catalog.defs().iter().enumerate() {
                if i > 0 {
                    names.push_str(", ");
                }
                names.push_str(&def.name);
            }
            return Err(ToolError::invalid(
                "tool",
                &format!("no tool named {name:?}; the tools are {names}"),
            ));
        }
        catalog.validate_arguments(name, &Value::Object(arguments.clone()))?
    };
    let Value::Object(validated) = validated else {
        return Err(ToolError::internal("validated arguments are not an object"));
    };
    rules::check(name, arguments)?;
    let mut answer = tools.call(name, &validated, caller, context)?;
    answer.sort_all_keys();
    Ok(answer)
}

/// A tool's answer as an MCP result: the JSON as `structuredContent` and once more as
/// text; for a failure the error body of contract 3.3, with `isError`. Under protocol
/// 2026-07-28 it starts with `resultType`.
pub fn tool_result(outcome: ToolResult, modern: bool) -> Value {
    let (body, failed) = match outcome {
        Ok(body) => (body, false),
        Err(error) => (error.to_json(), true),
    };
    ObjectBuilder::new()
        .field_if(modern, "resultType", "complete")
        .field("content", text_content(&body, false))
        .field("structuredContent", body)
        .field("isError", failed)
        .build()
}

/// `[{"type":"text","text":<the JSON>}]`; `sorted` puts `text` first, as a
/// `serde_json::Value` prints it.
fn text_content(body: &Value, sorted: bool) -> Value {
    let text = exo_json::to_string(body);
    let block = if sorted {
        ObjectBuilder::new()
            .field("text", text)
            .field("type", "text")
            .build()
    } else {
        ObjectBuilder::new()
            .field("type", "text")
            .field("text", text)
            .build()
    };
    Value::Array(vec![block])
}

fn capabilities() -> Value {
    ObjectBuilder::new()
        .field("tools", Value::Object(Map::new()))
        .build()
}

fn server_info(server: &ServerInfo) -> Value {
    ObjectBuilder::new()
        .field("name", server.name.as_str())
        .field("version", server.version.as_str())
        .build()
}

/// The version `initialize` answers: the client's when the server speaks it and it has
/// a handshake, else the newest that has one.
pub fn negotiate(requested: &str) -> &'static str {
    for version in SUPPORTED_VERSIONS {
        if version == requested && version < NO_INITIALIZE {
            return version;
        }
    }
    LATEST_WITH_INITIALIZE
}

pub fn unsupported_version(requested: &str) -> RpcError {
    let mut supported = Vec::with_capacity(SUPPORTED_VERSIONS.len());
    for version in SUPPORTED_VERSIONS {
        supported.push(Value::from(version));
    }
    RpcError {
        code: UNSUPPORTED_PROTOCOL_VERSION,
        message: "Unsupported protocol version".to_string(),
        data: Some(
            ObjectBuilder::new()
                .field("requested", requested)
                .field("supported", Value::Array(supported))
                .build(),
        ),
    }
}

/// The message of rmcp's "missing metadata" error, without a prefix.
pub fn missing_meta_message(missing: &[&str]) -> String {
    format!(
        "request _meta is missing or has malformed required fields: {}",
        missing.join(", ")
    )
}

fn missing_meta_error(missing: &[&str]) -> RpcError {
    RpcError {
        code: INVALID_PARAMS,
        message: missing_meta_message(missing),
        data: None,
    }
}

/// `_meta`'s protocol version, when it is a string.
pub fn meta_version(meta: &Map) -> Option<&str> {
    meta.get(META_PROTOCOL_VERSION).and_then(Value::as_str)
}

/// The keys protocol 2026-07-28 requires in a request's `_meta` that are absent or
/// malformed: the protocol version and the client's capabilities.
pub fn missing_meta(meta: &Map) -> Vec<&'static str> {
    let mut missing = Vec::new();
    if meta_version(meta).is_none() {
        missing.push(META_PROTOCOL_VERSION);
    }
    let capabilities = match meta.get(META_CLIENT_CAPABILITIES) {
        Some(value) => capabilities_ok(value),
        None => false,
    };
    if !capabilities {
        missing.push(META_CLIENT_CAPABILITIES);
    }
    missing
}

fn meta_client(meta: &Map) -> Option<ClientInfo> {
    client_info(meta.get(META_CLIENT_INFO)?)
}

// ---------------------------------------------------------------------------
// Typed readings of a request, as rmcp's structs accept them
// ---------------------------------------------------------------------------

struct InitializeParams {
    version: String,
    client: ClientInfo,
}

/// The params of an `initialize` request that rmcp reads as one. A request that fails
/// here is, to rmcp, a request of an unknown method called `initialize`.
fn initialize_params(request: &Request) -> Option<InitializeParams> {
    if request.method != "initialize" {
        return None;
    }
    let params = request.params.as_ref()?;
    for key in ["protocolVersion", "capabilities", "clientInfo"] {
        if request.repeated.iter().any(|name| name == key) {
            return None;
        }
    }
    let version = params.get("protocolVersion")?.as_str()?.to_string();
    if !capabilities_ok(params.get("capabilities")?) {
        return None;
    }
    let client = client_info(params.get("clientInfo")?)?;
    Some(InitializeParams { version, client })
}

/// The `protocolVersion` of a request that rmcp reads as `initialize`.
pub fn initialize_version(request: &Request) -> Option<String> {
    match initialize_params(request) {
        Some(params) => Some(params.version),
        None => None,
    }
}

/// `server/discover` as rmcp reads it: params that are an object with nothing in it
/// but `_meta`.
pub fn is_discover(request: &Request) -> bool {
    if request.method != "server/discover" {
        return false;
    }
    match &request.params {
        Some(params) => params.is_empty(),
        None => false,
    }
}

/// The name and arguments of a `tools/call` that rmcp reads as one.
fn tool_call(request: &Request) -> Option<(&str, Map)> {
    let params = request.params.as_ref()?;
    for key in ["name", "arguments", "inputResponses", "requestState"] {
        if request.repeated.iter().any(|name| name == key) {
            return None;
        }
    }
    let name = params.get("name")?.as_str()?;
    let arguments = match params.get("arguments") {
        None | Some(Value::Null) => Map::new(),
        Some(Value::Object(arguments)) => arguments.clone(),
        Some(_) => return None,
    };
    match params.get("inputResponses") {
        None | Some(Value::Null) | Some(Value::Object(_)) => {}
        Some(_) => return None,
    }
    match params.get("requestState") {
        None | Some(Value::Null) | Some(Value::String(_)) => {}
        Some(_) => return None,
    }
    Some((name, arguments))
}

/// What is wrong with the `params` of a `tools/call` request that could not be read as
/// one: the field, and the reason.
pub fn malformed_call(request: &Request) -> ToolError {
    let Some(params) = &request.params else {
        return ToolError::invalid("tool", "a tools/call request needs params with a tool name");
    };
    match params.get("name") {
        Some(Value::String(_)) => {}
        Some(_) => return ToolError::invalid("tool", "the tool name must be a string"),
        None => return ToolError::invalid("tool", "a tools/call request needs the name of a tool"),
    }
    match params.get("arguments") {
        None | Some(Value::Null) | Some(Value::Object(_)) => {
            ToolError::invalid("arguments", "the request could not be read as a tool call")
        }
        Some(_) => ToolError::invalid(
            "arguments",
            "arguments must be a JSON object of the tool's parameters",
        ),
    }
}

fn opt_is(value: Option<&Value>, accepts: fn(&Value) -> bool) -> bool {
    match value {
        None | Some(Value::Null) => true,
        Some(value) => accepts(value),
    }
}

fn is_string_list(value: &Value) -> bool {
    match value.as_array() {
        Some(items) => items.iter().all(Value::is_string),
        None => false,
    }
}

fn is_object_of_objects(value: &Value) -> bool {
    match value.as_object() {
        Some(map) => map.entries().iter().all(|(_, inner)| inner.is_object()),
        None => false,
    }
}

fn roots_ok(value: &Value) -> bool {
    match value.as_object() {
        Some(map) => opt_is(map.get("listChanged"), Value::is_bool),
        None => false,
    }
}

fn sampling_ok(value: &Value) -> bool {
    match value.as_object() {
        Some(map) => {
            opt_is(map.get("tools"), Value::is_object)
                && opt_is(map.get("context"), Value::is_object)
        }
        None => false,
    }
}

fn form_ok(value: &Value) -> bool {
    match value.as_object() {
        Some(map) => opt_is(map.get("schemaValidation"), Value::is_bool),
        None => false,
    }
}

fn elicitation_ok(value: &Value) -> bool {
    match value.as_object() {
        Some(map) => opt_is(map.get("form"), form_ok) && opt_is(map.get("url"), Value::is_object),
        None => false,
    }
}

/// rmcp's `ClientCapabilities`: an object whose known members have their shapes;
/// anything else in it is kept and not looked at.
pub fn capabilities_ok(value: &Value) -> bool {
    let Some(map) = value.as_object() else {
        return false;
    };
    opt_is(map.get("experimental"), is_object_of_objects)
        && opt_is(map.get("extensions"), is_object_of_objects)
        && opt_is(map.get("roots"), roots_ok)
        && opt_is(map.get("sampling"), sampling_ok)
        && opt_is(map.get("elicitation"), elicitation_ok)
}

fn icon_ok(value: &Value) -> bool {
    let Some(map) = value.as_object() else {
        return false;
    };
    let src = match map.get("src") {
        Some(src) => src.is_string(),
        None => false,
    };
    let theme = match map.get("theme") {
        None | Some(Value::Null) => true,
        Some(theme) => matches!(theme.as_str(), Some("light") | Some("dark")),
    };
    src && theme
        && opt_is(map.get("mimeType"), Value::is_string)
        && opt_is(map.get("sizes"), is_string_list)
}

fn icons_ok(value: &Value) -> bool {
    match value.as_array() {
        Some(items) => items.iter().all(icon_ok),
        None => false,
    }
}

/// rmcp's `Implementation`: `name` and `version` are strings; `title`, `description`,
/// `websiteUrl` and `icons` have their shapes when given.
pub fn client_info(value: &Value) -> Option<ClientInfo> {
    let map = value.as_object()?;
    let name = map.get("name")?.as_str()?;
    let version = map.get("version")?.as_str()?;
    let rest = opt_is(map.get("title"), Value::is_string)
        && opt_is(map.get("description"), Value::is_string)
        && opt_is(map.get("websiteUrl"), Value::is_string)
        && opt_is(map.get("icons"), icons_ok);
    if !rest {
        return None;
    }
    Some(ClientInfo {
        name: name.to_string(),
        version: version.to_string(),
    })
}
