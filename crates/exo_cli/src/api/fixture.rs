//! A host for testing one handler on its own: a real root, credentials and dispatcher,
//! with tools that only say how they were called. No socket is opened and nothing is
//! indexed, so a route can be tested without the modules behind the others.

use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use exo_access::{Caller, Chain, DirStore, OsRandom, credential};
use exo_config::Config;
use exo_http::{Admission, Body, Handler, Limits, Response};
use exo_json::{Map, ObjectBuilder, Value};
use exo_mcp::http::{Hosted, Settings};
use exo_mcp::{CallContext, ToolResult};

use super::{Inspector, Stream, local};
use crate::serve::{CliHost, Log, contract_catalog, now_unix, server_info};
use crate::{SessionInfo, SessionTools, ToolSet, ToolSource};

const CONFIG: &str = r#"schema = 2
organisation = "fixture"

[people.alice]

[people.bob]

[agents.juno]
kind = "ai"
owner = "person:alice"
"#;

/// The token of the local person's tab.
pub(crate) const TAB: &str = "exgui_fixture";

/// One call that reached the tools: its name, its session's number and its caller.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct Seen {
    pub name: String,
    pub session: u32,
    pub caller: String,
}

/// Tools that answer every call with its name, its arguments and their session.
#[derive(Clone, Default)]
pub(crate) struct Echo {
    opened: Arc<AtomicU32>,
    seen: Arc<Mutex<Vec<Seen>>>,
}

pub(crate) struct EchoSet {
    session: u32,
    /// What the event log keeps the calls under.
    id: String,
    seen: Arc<Mutex<Vec<Seen>>>,
}

impl ToolSource for Echo {
    type Set = EchoSet;

    fn open(&self, _root_dir: &Path, _config: &Config) -> EchoSet {
        let session = self.opened.fetch_add(1, Ordering::SeqCst);
        EchoSet {
            session,
            id: format!("echo-{session}"),
            seen: self.seen.clone(),
        }
    }
}

impl ToolSet for EchoSet {
    fn session_id(&self) -> Option<&str> {
        Some(&self.id)
    }

    fn call(
        &mut self,
        name: &str,
        args: &Map,
        caller: Option<&Caller>,
        _context: &CallContext<'_>,
        _session: &SessionInfo<'_>,
    ) -> Option<ToolResult> {
        let caller = match caller {
            Some(caller) => caller.chain.to_string(),
            None => String::new(),
        };
        self.seen.lock().unwrap().push(Seen {
            name: name.to_string(),
            session: self.session,
            caller,
        });
        Some(Ok(ObjectBuilder::new()
            .field("ran", name)
            .field("session", u64::from(self.session))
            .field("args", Value::Object(args.clone()))
            .build()))
    }
}

/// A log that keeps nothing.
pub(crate) struct Quiet;

impl Log for Quiet {
    fn line(&self, _text: &str) {}
}

pub(crate) struct Fixture {
    root: PathBuf,
    tools: Echo,
    inspector: Inspector<Echo, Quiet>,
}

/// What a request was answered.
#[derive(Debug)]
pub(crate) struct Answer {
    pub status: u16,
    pub headers: Vec<(String, String)>,
    pub body: String,
    /// Whether an event stream was opened, which is then left unread.
    pub stream: bool,
}

impl Answer {
    pub fn header(&self, name: &str) -> Option<&str> {
        for (key, value) in &self.headers {
            if key == name {
                return Some(value.as_str());
            }
        }
        None
    }

    pub fn json(&self) -> Value {
        exo_json::parse(&self.body).unwrap()
    }

    /// The code of an error body.
    pub fn code(&self) -> String {
        self.json()
            .pointer("/error/code")
            .unwrap()
            .as_str()
            .unwrap()
            .to_string()
    }
}

impl Fixture {
    fn new(local: bool) -> Fixture {
        let name = exo_write::fsio::random_hex(&mut OsRandom, 8).unwrap();
        let root = std::env::temp_dir().join(format!("exo_api-{name}"));
        // Fails if it exists, so the directory removed at the end is this fixture's.
        std::fs::create_dir(&root).unwrap();
        std::fs::write(root.join("exograph.toml"), CONFIG).unwrap();
        let tools = Echo::default();
        let config = Config::load(&root).unwrap();
        let host = CliHost::new(
            &root,
            &config,
            contract_catalog().unwrap(),
            tools.clone(),
            Quiet,
        );
        let mut settings = Settings::contract(server_info(), "127.0.0.1".parse().unwrap(), &[]);
        settings.refusal_floor = Duration::ZERO;
        let person = if local {
            Some(local::Local {
                caller: Caller::local(Chain::parse("person:alice").unwrap()),
                digest: exo_hash::sha256(TAB.as_bytes()),
            })
        } else {
            None
        };
        let inspector = Inspector::new(Arc::new(Hosted::new(host, settings)), person);
        Fixture {
            root,
            tools,
            inspector,
        }
    }

    /// `exograph ui` for `person:alice`, whose token is [`TAB`].
    pub fn local() -> Fixture {
        Fixture::new(true)
    }

    /// `exograph serve --http --ui`.
    pub fn hosted() -> Fixture {
        Fixture::new(false)
    }

    /// A new credential for `chain`: its token.
    pub fn token(&self, chain: &str) -> String {
        let org = Config::load(&self.root).unwrap().org;
        let chain = Chain::parse(chain).unwrap();
        let mut store = DirStore::new(&self.root);
        credential::issue(&mut store, &mut OsRandom, &org, chain, None, now_unix())
            .unwrap()
            .token
    }

    /// Replaces `exograph.toml`. With `None` it is put back as it was at the start.
    pub fn write_config(&self, text: Option<&str>) {
        std::fs::write(self.root.join("exograph.toml"), text.unwrap_or(CONFIG)).unwrap();
    }

    /// Takes `exograph.toml` away.
    pub fn remove_config(&self) {
        std::fs::remove_file(self.root.join("exograph.toml")).unwrap();
    }

    /// The directory of the root, as the server was given it.
    pub fn root(&self) -> &Path {
        &self.root
    }

    /// The calls that reached the tools, in order.
    pub fn seen(&self) -> Vec<Seen> {
        self.tools.seen.lock().unwrap().clone()
    }

    /// Sends one request through the dispatcher, as a connection's thread does.
    /// `token` empty sends none.
    pub fn send(
        &self,
        method: &str,
        target: &str,
        token: &str,
        headers: &[(&str, &str)],
        body: &str,
    ) -> Answer {
        let mut text = format!(
            "{method} {target} HTTP/1.1\r\nhost: 127.0.0.1\r\ncontent-length: {}\r\n",
            body.len()
        );
        if !token.is_empty() {
            text.push_str(&format!("authorization: Bearer {token}\r\n"));
        }
        for (name, value) in headers {
            text.push_str(&format!("{name}: {value}\r\n"));
        }
        text.push_str("\r\n");
        text.push_str(body);
        let parsed =
            exo_http::parse::parse_request(text.as_bytes(), Limits::standard(), usize::MAX);
        let (request, _) = parsed.unwrap().unwrap();
        let peer: SocketAddr = "127.0.0.1:50000".parse().unwrap();
        match self.inspector.admit(&request.head, peer) {
            Admission::Reject(response) => read(response),
            Admission::Accept { ticket, max_body } => {
                if request.body.len() > max_body {
                    read(self.inspector.too_large(ticket, &request.head, max_body))
                } else {
                    read(self.inspector.handle(ticket, request, peer))
                }
            }
        }
    }

    /// A `POST` of JSON.
    pub fn post(&self, target: &str, token: &str, headers: &[(&str, &str)], body: &str) -> Answer {
        let mut all = vec![("content-type", "application/json")];
        all.extend_from_slice(headers);
        self.send("POST", target, token, &all, body)
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.root);
    }
}

fn read(response: Response<Stream<SessionTools<EchoSet>>>) -> Answer {
    let (body, stream) = match response.body {
        Body::Full(bytes) => (String::from_utf8(bytes).unwrap(), false),
        Body::Events(_) => (String::new(), true),
    };
    Answer {
        status: response.status,
        headers: response.headers,
        body,
        stream,
    }
}
