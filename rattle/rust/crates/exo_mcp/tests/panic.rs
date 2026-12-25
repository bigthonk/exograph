//! A tool that panics. Cargo only: a panic ends the process of a Rattle build.

use std::net::SocketAddr;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

use exo_access::{Caller, Chain, DirStore, OsRandom, credential};
use exo_config::Config;
use exo_http::parse::{Limits, parse_request};
use exo_http::{Admission, Body, EventStream, Handler, Next};
use exo_json::{Map, Value};
use exo_mcp::http::{Host, Hosted, Settings};
use exo_mcp::{CallContext, Catalog, ServerInfo, ToolResult, Tools};

struct Fragile(Catalog);

impl exo_mcp::http::HostedTools for Fragile {
    fn refresh_access(&mut self, _config: &Config) {}
}

impl Tools for Fragile {
    fn catalog(&self) -> &Catalog {
        &self.0
    }

    fn call(&mut self, name: &str, _: &Map, _: Option<&Caller>, _: &CallContext<'_>) -> ToolResult {
        assert_ne!(name, "status", "a tool that panics");
        Ok(Value::Object(Map::new()))
    }
}

struct TestHost(PathBuf);

impl Host for TestHost {
    type Tools = Fragile;
    type Store = DirStore;
    type Random = OsRandom;

    fn now(&self) -> i64 {
        1_800_000_000
    }
    fn store(&self) -> DirStore {
        DirStore::new(&self.0)
    }
    fn random(&self) -> OsRandom {
        OsRandom
    }
    fn config(&self) -> Result<Config, String> {
        Ok(Config::parse("schema = 2\norganisation = \"acme\"\n[people.alex]\n").unwrap())
    }
    fn open(&self, _config: Config) -> Fragile {
        Fragile(Catalog::contract().unwrap())
    }
}

/// The session's id and the events of the answer to one message.
fn post(
    hosted: &Hosted<TestHost>,
    token: &str,
    session: Option<&str>,
    body: &str,
) -> (Option<String>, String) {
    let session = session
        .map(|id| format!("Mcp-Session-Id: {id}\r\n"))
        .unwrap_or_default();
    let bytes = format!(
        "POST /mcp HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer {token}\r\nAccept: application/json, text/event-stream\r\nContent-Type: application/json\r\n{session}Content-Length: {}\r\n\r\n{body}",
        body.len()
    );
    let (request, _) = parse_request(bytes.as_bytes(), Limits::standard(), usize::MAX)
        .unwrap()
        .unwrap();
    let peer: SocketAddr = "127.0.0.1:50000".parse().unwrap();
    let Admission::Accept { ticket, .. } = hosted.admit(&request.head, peer) else {
        panic!("refused")
    };
    let response = hosted.handle(ticket, request, peer);
    let id = response
        .headers
        .iter()
        .find(|(name, _)| name == "mcp-session-id")
        .map(|(_, id)| id.clone());
    let Body::Events(mut events) = response.body else {
        panic!("no stream")
    };
    let mut said = String::new();
    loop {
        match events.next(Duration::from_secs(20)) {
            Next::Event(event) => said.push_str(&event.data.unwrap_or_default()),
            Next::Idle => panic!("no answer after {said}"),
            Next::End => return (id, said),
        }
    }
}

#[test]
fn a_tool_that_panics_is_answered_and_gives_its_turn_on() {
    let dir = std::env::temp_dir().join(format!("exo_mcp-panic-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let host = TestHost(dir.clone());
    let chain = Chain::parse("person:alex").unwrap();
    let issued = credential::issue(
        &mut host.store(),
        &mut OsRandom,
        &host.config().unwrap().org,
        chain,
        None,
        host.now(),
    )
    .unwrap();
    let server = ServerInfo {
        name: "exograph".to_string(),
        version: "0".to_string(),
    };
    let hosted = Arc::new(Hosted::new(
        host,
        Settings::contract(server, "127.0.0.1".parse().unwrap(), &[]),
    ));
    let (id, _) = post(
        &hosted,
        &issued.token,
        None,
        r#"{"jsonrpc":"2.0","id":0,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"t","version":"1"}}}"#,
    );
    let call = |tool: &str, args: &str| {
        let body = format!(
            r#"{{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{{"name":"{tool}","arguments":{args}}}}}"#
        );
        post(&hosted, &issued.token, id.as_deref(), &body).1
    };
    let failed = call("status", "{}");
    assert!(
        failed.contains(r#""code":"internal","message":"internal: the call did not finish""#),
        "{failed}"
    );
    let next = call("read", r#"{"note":"a"}"#);
    assert!(next.contains(r#""isError":false"#), "{next}");
    assert!(hosted.wait_idle(Duration::from_secs(20)));
    std::fs::remove_dir_all(dir).unwrap();
}
