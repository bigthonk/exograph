//! Tests. `reference_cases` holds what the Rust reference binary answered; the rest
//! are tables for each module, the stdio transport over byte buffers, and the HTTP
//! transport both at the handler and over loopback.

mod contract;
mod hostile;
mod http;
mod http_cases;
mod jsonrpc;
mod limits;
mod reference_cases;
mod rules;
mod schema;
mod serde_cases;
mod serde_text;
mod session;
mod stdio;

use exo_access::Caller;
use exo_json::{Map, ObjectBuilder, Value};

use crate::error::ToolError;
use crate::schema::Catalog;
use crate::session::{CallContext, ServerInfo, Session, ToolResult, Tools};

pub fn j(text: &str) -> Value {
    match exo_json::parse(text) {
        Ok(value) => value,
        Err(e) => panic!("{text}: {e}"),
    }
}

pub fn server() -> ServerInfo {
    ServerInfo::new("exograph", "0.1.0")
}

/// Tools that answer with what they were asked.
pub struct Stub {
    pub catalog: Catalog,
    pub calls: usize,
    /// A tool of this name fails with `not_found`.
    pub failing: Option<String>,
    pub gate: CallGate,
}

type GateState = (std::sync::Mutex<(bool, Vec<String>)>, std::sync::Condvar);

/// Lets a test keep the calls of its tools from ending, and see which ones ran.
#[derive(Clone, Default)]
pub struct CallGate(std::sync::Arc<GateState>);

impl CallGate {
    fn at(&self) -> std::sync::MutexGuard<'_, (bool, Vec<String>)> {
        self.0.0.lock().unwrap()
    }

    pub fn shut(&self) {
        self.at().0 = true;
    }

    pub fn open(&self) {
        self.at().0 = false;
        self.0.1.notify_all();
    }

    /// The names of the tools called so far.
    pub fn called(&self) -> Vec<String> {
        self.at().1.clone()
    }

    fn pass(&self, name: &str) {
        let mut at = self.at();
        at.1.push(name.to_string());
        while at.0 {
            at = self.0.1.wait(at).unwrap();
        }
    }
}

pub fn stub() -> Stub {
    Stub {
        catalog: Catalog::contract().unwrap(),
        calls: 0,
        failing: None,
        gate: CallGate::default(),
    }
}

impl Tools for Stub {
    fn catalog(&self) -> &Catalog {
        &self.catalog
    }

    fn call(
        &mut self,
        name: &str,
        args: &Map,
        caller: Option<&Caller>,
        context: &CallContext<'_>,
    ) -> ToolResult {
        self.calls = self.calls.saturating_add(1);
        self.gate.pass(name);
        if self.failing.as_deref() == Some(name) {
            return Err(ToolError::not_found("no such thing").with("candidates", j(r#"["b","a"]"#)));
        }
        let who = match caller {
            Some(caller) => Value::from(caller.chain.to_string()),
            None => Value::Null,
        };
        let client = match context.client.and_then(|client| client.harness()) {
            Some(harness) => Value::from(harness),
            None => Value::Null,
        };
        Ok(ObjectBuilder::new()
            .field("tool", name)
            .field("args", Value::Object(args.clone()))
            .field("given", Value::Object(context.given.clone()))
            .field("caller", who)
            .field("client", client)
            .build())
    }
}

pub const INIT: &str = r#"{"jsonrpc":"2.0","id":0,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"claude-code","version":"2.1.332"}}}"#;

/// One line to a session; the lines it answers.
pub fn say(state: Session, line: &str, tools: &mut Stub) -> (Session, Vec<String>, Option<String>) {
    let step = crate::stdio::on_line(state, line.as_bytes(), None, tools);
    (step.state, step.out, step.fatal)
}

/// A session that has been through `initialize`.
pub fn opened(tools: &mut Stub) -> Session {
    let (state, out, fatal) = say(Session::new(server()), INIT, tools);
    assert_eq!(out.len(), 1);
    assert!(fatal.is_none());
    assert!(state.is_open());
    state
}

/// The one answer to one request on an open session.
pub fn answer(line: &str) -> String {
    let mut tools = stub();
    let state = opened(&mut tools);
    let (_, mut out, fatal) = say(state, line, &mut tools);
    assert!(fatal.is_none());
    assert_eq!(out.len(), 1, "{line}");
    out.remove(0)
}

/// The `structuredContent.error` of a failed tool call's answer: field and message.
pub fn tool_error(answer: &str) -> (String, String) {
    let value = j(answer);
    let result = value.get("result").unwrap();
    assert_eq!(result.get("isError"), Some(&Value::Bool(true)), "{answer}");
    let error = result
        .get("structuredContent")
        .unwrap()
        .get("error")
        .unwrap();
    let field = error
        .get("field")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let message = error
        .get("message")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    (field, message)
}
