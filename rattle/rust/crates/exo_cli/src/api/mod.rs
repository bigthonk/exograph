//! Brain Inspector on the existing HTTP transport. Only pages and /api permit a
//! same-origin browser. Hosted MCP and credential requests stay with Hosted.
mod assets;
#[cfg(test)]
mod fixture;
pub(crate) mod local;
mod routes;
mod session;
#[cfg(test)]
mod tests;

pub(crate) use session::{CallSlots, Sessions};

use std::net::SocketAddr;
use std::sync::Arc;
use std::time::Duration;

use exo_access::Caller;
use exo_config::Config;
use exo_http::{Admission, Body, EventStream, Handler, Head, Next, Request, Response, policy};
use exo_json::Value;
use exo_mcp::http::{self, Host, Hosted};
use exo_mcp::{ToolError, ToolResult, Tools};

use crate::events;
use crate::follow::one_line;
use crate::serve::{CliHost, Log};
use crate::{SessionTools, ToolSource};

const BODY_LIMIT: usize = 4 * 1024 * 1024;

pub(crate) struct Inspector<S: ToolSource, L: Log> {
    server: Arc<Hosted<CliHost<S, L>>>,
    local: Option<local::Local>,
    reaper: std::sync::Once,
}

#[allow(
    clippy::large_enum_variant,
    reason = "keep event streams inline to avoid an extra allocation in the dialect server"
)]
pub(crate) enum Stream<T: Tools> {
    Mcp(http::Stream<T>),
    Activity(events::Stream),
}

impl<T: Tools> EventStream for Stream<T> {
    fn next(&mut self, wait: Duration) -> Next {
        match self {
            Stream::Mcp(stream) => stream.next(wait),
            Stream::Activity(stream) => stream.next(wait),
        }
    }
}

fn mcp<T: Tools>(response: Response<http::Stream<T>>) -> Response<Stream<T>> {
    let body = match response.body {
        Body::Full(bytes) => Body::Full(bytes),
        Body::Events(stream) => Body::Events(Stream::Mcp(stream)),
    };
    Response {
        status: response.status,
        headers: response.headers,
        body,
    }
}

pub(crate) enum Ticket {
    Mcp(http::Ticket),
    Api(Access),
}

pub(crate) struct Access {
    caller: Caller,
    owner: String,
    line: String,
}

fn status_of(code: &str) -> u16 {
    match code {
        "invalid_argument" => 400,
        "invalid_line" => 422,
        "not_found" => 404,
        "review_conflict" | "ambiguous" | "stale_checksum" | "not_indexed" => 409,
        "cursor_expired" | "case_expired" => 410,
        "case_unavailable" => 503,
        "refused" => 403,
        _ => 500,
    }
}

fn json<S>(status: u16, body: &Value) -> Response<S> {
    Response::json(status, exo_json::to_vec(body))
        .header("cache-control", "no-store")
        .header("x-content-type-options", "nosniff")
}

// Transport refusals precede API routing and have the same headers as MCP.
fn refused<S>(status: u16, message: &str) -> Response<S> {
    Response::json(
        status,
        exo_json::to_vec(&ToolError::refused(message).to_json()),
    )
}

fn error<S>(status: u16, e: ToolError) -> Response<S> {
    json(status, &e.to_json())
}

fn answer<S>(outcome: ToolResult) -> Response<S> {
    match outcome {
        Ok(body) => json(200, &body),
        Err(e) => error(status_of(&e.code), e),
    }
}

fn under(path: &str, prefix: &str) -> bool {
    path == prefix
        || path
            .strip_prefix(prefix)
            .is_some_and(|tail| tail.starts_with('/'))
}

type Reply<S> = Response<Stream<SessionTools<<S as ToolSource>::Set>>>;

impl<S: ToolSource, L: Log> Inspector<S, L> {
    pub(crate) fn new(server: Arc<Hosted<CliHost<S, L>>>, local: Option<local::Local>) -> Self {
        if !assets::embedded() {
            server.host().log("the web UI is not built into this binary (built without the `ui` feature); its API is served, and its pages say how to build it");
        }
        Self {
            server,
            local,
            reaper: std::sync::Once::new(),
        }
    }

    fn start_reaper(&self) {
        self.reaper.call_once(|| {
            let weak = Arc::downgrade(&self.server);
            std::thread::spawn(move || {
                loop {
                    std::thread::sleep(Duration::from_secs(60));
                    let Some(server) = weak.upgrade() else { break };
                    server.host().api.reap();
                }
            });
        });
    }

    fn access(&self, head: &Head, peer: SocketAddr) -> Result<Access, Box<Reply<S>>> {
        match &self.local {
            Some(local) => {
                let valid = policy::bearer(head).is_some_and(|token| {
                    exo_hash::ct_eq(&exo_hash::sha256(token.as_bytes()), &local.digest)
                });
                if !valid {
                    return Err(Box::new(
                        refused(401, "unauthorized").header("www-authenticate", "Bearer"),
                    ));
                }
                Ok(Access {
                    caller: local.caller.clone(),
                    owner: "local".to_string(),
                    line: "local".to_string(),
                })
            }
            None => {
                let (credential, line, _, _) = self.server.authenticate(head, peer)?;
                Ok(Access {
                    caller: credential.caller(),
                    owner: credential.id.clone(),
                    line,
                })
            }
        }
    }

    fn configuration(&self, access: &Access) -> Result<Config, Box<Reply<S>>> {
        let host = self.server.host();
        let config = match Config::load(&host.root_dir) {
            Ok(config) => config,
            Err(e) => {
                host.log(&format!(
                    "cannot read exograph.toml, refusing requests: {e}"
                ));
                let mut message = "the server's config cannot be read".to_string();
                // The one person of `exograph ui` started this server and owns the file.
                // Whoever holds a credential of a hosted server may not run it, so there
                // the reason stays in the log.
                if self.local.is_some() {
                    let why = one_line(&host.public_text(&e.to_string()));
                    message.push_str(": ");
                    message.push_str(why.strip_prefix("config: ").unwrap_or(&why));
                }
                let error = ToolError::internal(&message);
                return Err(Box::new(Response::json(
                    503,
                    exo_json::to_vec(&error.to_json()),
                )));
            }
        };
        if let Err(e) = exo_access::reach(&config.org, &access.caller.chain) {
            let reason = format!(
                "{} may no longer act under exograph.toml: {e}",
                access.caller.actor()
            );
            return Err(Box::new(refused(403, &host.public_text(&reason))));
        }
        Ok(config)
    }

    fn api(&self, access: Access, request: Request) -> Reply<S> {
        // Report malformed JSON before rechecking a slow upload. Never
        // execute a well-formed operation using stale configuration.
        let body = match routes::arguments(&request.body) {
            Ok(value) => value,
            Err(e) => return error(400, e),
        };
        if request.head.method == "POST"
            && request.head.path() == "/api/session/new"
            && !body.as_object().is_some_and(|map| map.is_empty())
        {
            return error(
                400,
                ToolError::invalid("body", "a write session takes no arguments: send {}"),
            );
        }
        match self.configuration(&access) {
            Ok(config) => self.route(access, request, body, config),
            Err(response) => *response,
        }
    }
}

impl<S: ToolSource, L: Log> Handler for Inspector<S, L> {
    type Ticket = Ticket;
    type Stream = Stream<SessionTools<S::Set>>;

    fn admit(&self, head: &Head, peer: SocketAddr) -> Admission<Ticket, Self::Stream> {
        if self.server.is_stopping() {
            return Admission::Reject(Response::text(503, "the server is stopping"));
        }
        let path = head.path();
        if under(path, "/mcp") || under(path, "/credential") {
            if self.local.is_some() {
                return Admission::Reject(Response::text(404, "not found\n"));
            }
            return match self.server.admit(head, peer) {
                Admission::Reject(response) => Admission::Reject(mcp(response)),
                Admission::Accept { ticket, max_body } => Admission::Accept {
                    ticket: Ticket::Mcp(ticket),
                    max_body,
                },
            };
        }
        let access = if under(path, "/api") {
            match self.access(head, peer) {
                Ok(access) => Some(access),
                Err(response) => return Admission::Reject(*response),
            }
        } else {
            None
        };
        if let Some(refusal) = policy::refused_host_or_foreign_origin(head, self.server.hosts()) {
            let reason = match refusal {
                policy::Refusal::Origin => "a request from a page of another origin is not served",
                policy::Refusal::Host => refusal.message(),
            };
            return Admission::Reject(refused(403, reason));
        }
        match access {
            None => Admission::Reject(assets::serve(head)),
            // Only collect a body after route, method and media checks.
            // All other routes answer from the head, even with Expect: 100-continue.
            Some(access) if !routes::takes_body(head) => {
                Admission::Reject(self.server.during_call(|| {
                    self.api(
                        access,
                        Request {
                            head: head.clone(),
                            body: Vec::new(),
                        },
                    )
                }))
            }
            Some(access) => {
                if self.local.is_some() {
                    if let Err(response) = self.configuration(&access) {
                        return Admission::Reject(*response);
                    }
                }
                Admission::Accept {
                    ticket: Ticket::Api(access),
                    max_body: BODY_LIMIT,
                }
            }
        }
    }

    fn handle(&self, ticket: Ticket, request: Request, peer: SocketAddr) -> Reply<S> {
        match ticket {
            Ticket::Mcp(ticket) => mcp(self.server.handle(ticket, request, peer)),
            Ticket::Api(access) => self.server.during_call(|| self.api(access, request)),
        }
    }

    fn too_large(&self, ticket: Ticket, head: &Head, limit: usize) -> Reply<S> {
        match ticket {
            Ticket::Mcp(ticket) => mcp(self.server.too_large(ticket, head, limit)),
            Ticket::Api(_) => error(
                413,
                ToolError::invalid(
                    "body",
                    &format!("the body could not be read, or is larger than {limit} bytes"),
                ),
            ),
        }
    }
}
