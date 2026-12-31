//! API v1 methods, content types, query parameters and response shapes.
use std::fs;
use std::io::{ErrorKind, Write};
use std::path::Path;

use exo_access::{Caller, OsRandom};
use exo_config::Config;
use exo_http::{Body, Framing, Head, Request, Response, policy};
use exo_json::{Map, ObjectBuilder, Value};
use exo_mcp::{CallContext, ClientInfo, RequestId, TOOL_NAMES, ToolError, ToolResult};

use super::{Access, Inspector, Reply, Stream, answer, error, json, session};
use crate::events;
use crate::serve::{Log, SERVER_NAME};
use crate::{SessionTools, ToolSource, VERSION, status};

/// A root can move, or be replaced at the same path. Keep a random marker
/// with it, outside the disposable index. A copy including it is the same root.
/// Failure (including a concurrent partial creation) disables recovery only.
fn root_id(root: &Path) -> Option<String> {
    let path = root.join(".exograph-root-id");
    match exo_write::fsio::new_private_file(&path) {
        Ok(mut file) => {
            let id = exo_write::fsio::random_hex(&mut OsRandom, 16).ok()?;
            file.write_all(id.as_bytes()).ok()?;
            Some(id)
        }
        Err(e) if e.kind() == ErrorKind::AlreadyExists => {
            let meta = fs::symlink_metadata(&path).ok()?;
            if !meta.is_file() || meta.len() != 32 {
                return None;
            }
            let id = fs::read_to_string(path).ok()?;
            if id.len() == 32 && exo_hash::is_lower_hex(&id) {
                Some(id)
            } else {
                None
            }
        }
        Err(_) => None,
    }
}

fn session_info(config: &Config, caller: &Caller, mode: &str) -> Value {
    let strings = |items: Vec<String>| Value::Array(items.into_iter().map(Value::String).collect());
    let server = ObjectBuilder::new()
        .field("name", SERVER_NAME)
        .field("version", VERSION)
        .build();
    let who = ObjectBuilder::new()
        .field("actor", caller.actor().to_string())
        .field("chain", strings(caller.chain.to_strings()))
        .field("identity_trust", caller.trust.as_str())
        .build();
    let vaults = ObjectBuilder::new()
        .field(
            "read",
            strings(status::readable_vaults(config, Some(caller))),
        )
        .field(
            "write",
            strings(status::writable_vaults(config, Some(caller))),
        )
        .build();
    let mut session = ObjectBuilder::new()
        .field("api", 1u64)
        .field("server", server)
        .field("mode", mode)
        .field("caller", who)
        .field("vaults", vaults)
        .field(
            "tools",
            Value::Array(TOOL_NAMES.iter().map(|n| Value::from(*n)).collect()),
        )
        .build();
    session.sort_all_keys();
    session
}

fn not_allowed<S>(allow: &str) -> Response<S> {
    error(
        405,
        ToolError::invalid("method", &format!("this route takes {allow}")),
    )
    .header("allow", allow)
}

fn is_json(head: &Head) -> bool {
    head.header("content-type")
        .and_then(|v| v.split(';').next())
        .is_some_and(|media| media.trim().eq_ignore_ascii_case("application/json"))
}

fn is_triage(name: &str) -> bool {
    matches!(
        name,
        "review/draft" | "review/accept" | "review/correct" | "review/dismiss"
    )
}

pub(super) fn takes_body(head: &Head) -> bool {
    let name = head.path().strip_prefix("/api/").unwrap_or("");
    head.method == "POST"
        && is_json(head)
        && (name == "session/new"
            || name == "cases/review"
            || ((is_triage(name) || TOOL_NAMES.contains(&name))
                && (head.headers.get("exograph-session").is_none()
                    || head.header("exograph-session").is_some())))
}

pub(super) fn arguments(bytes: &[u8]) -> ToolResult {
    if bytes.iter().all(u8::is_ascii_whitespace) {
        return Ok(Value::Object(Map::new()));
    }
    exo_json::parse_bytes(bytes).map_err(|e| {
        let message = exo_mcp::serde_text::error_text(bytes).unwrap_or_else(|| e.to_string());
        ToolError::invalid("arguments", &format!("not valid JSON: {message}"))
    })
}

fn parameters(name: &str) -> Option<&'static [&'static str]> {
    match name {
        "graph" => Some(&["as_of", "vault", "folder", "cursor"]),
        "review" => Some(&["kind", "cursor", "limit"]),
        "cases" => Some(&["event", "cursor", "limit"]),
        "cases/reviews" => Some(&["event"]),
        "activity" => Some(&[
            "agent",
            "vault",
            "provenance",
            "since",
            "until",
            "cursor",
            "limit",
        ]),
        "trace" => Some(&["before", "limit", "own"]),
        "events" => Some(&["from", "own"]),
        _ => None,
    }
}

fn query_args(query: Option<&str>, allowed: &[&str]) -> Result<Map, ToolError> {
    let mut out = Map::new();
    for pair in query.unwrap_or("").split('&').filter(|p| !p.is_empty()) {
        let (key, value) = pair.split_once('=').unwrap_or((pair, ""));
        let key = percent_decode(key).ok_or_else(|| {
            ToolError::invalid("query", &format!("{key:?} is not percent-encoded UTF-8"))
        })?;
        let value = percent_decode(value)
            .ok_or_else(|| ToolError::invalid(&key, "is not percent-encoded UTF-8"))?;
        if !allowed.contains(&key.as_str()) {
            return Err(ToolError::invalid(
                &key,
                &format!(
                    "is not a parameter of this route; it takes {}",
                    allowed.join(", ")
                ),
            ));
        }
        if value.is_empty() {
            return Err(ToolError::invalid(&key, "is empty; leave it out instead"));
        }
        if out.insert(key.clone(), value).is_some() {
            return Err(ToolError::invalid(&key, "is given more than once"));
        }
    }
    Ok(out)
}

fn percent_decode(text: &str) -> Option<String> {
    let mut bytes = text.bytes();
    let mut out = Vec::with_capacity(text.len());
    while let Some(byte) = bytes.next() {
        out.push(match byte {
            b'%' => {
                let pair = [bytes.next()?, bytes.next()?];
                u8::from_str_radix(std::str::from_utf8(&pair).ok()?, 16).ok()?
            }
            b'+' => b' ',
            other => other,
        });
    }
    String::from_utf8(out).ok()
}

impl<S: ToolSource, L: Log> Inspector<S, L> {
    pub(super) fn route(
        &self,
        access: Access,
        request: Request,
        mut value: Value,
        config: Config,
    ) -> Reply<S> {
        let head = &request.head;
        let host = self.server.host();
        let path = head.path();
        let name = path.strip_prefix("/api/").unwrap_or("");
        let caller = &access.caller;
        let mode = if self.local.is_some() {
            "local"
        } else {
            "hosted"
        };
        let create = || host.ui_tools(&config);
        if name == "session" {
            return match head.method.as_str() {
                "GET" | "HEAD" => {
                    let reply = json(200, &session_info(&config, caller, mode));
                    // Keep the ordinary API v1 response unchanged.
                    if head.header("exograph-root-id") != Some("request") {
                        return reply;
                    }
                    match root_id(&host.root_dir) {
                        Some(id) => reply.header("exograph-root-id", &id),
                        None => reply,
                    }
                }
                _ => not_allowed("GET, HEAD"),
            };
        }
        if name == "session/new" {
            if head.method != "POST" {
                return not_allowed("POST");
            }
            if head.framing != Framing::Length(0) && !is_json(head) {
                return error(
                    415,
                    ToolError::invalid(
                        "body",
                        "send an empty JSON object, {}, as application/json",
                    ),
                );
            }
            self.start_reaper();
            return match self.server.open_write_session(&access.line, || {
                host.api.open(&access.owner, &access.line, create())
            }) {
                Ok(outcome) => answer(outcome),
                Err(full) => {
                    use exo_mcp::limits::NoRoom;
                    let message = match full {
                        NoRoom::Line(cap) => format!(
                            "this credential, and those exchanged from the same issued credential, have {cap} sessions open (MCP sessions and the UI's write sessions together), the most they may; end one (DELETE /api/session/<id>) or wait until one has had no request for five minutes"
                        ),
                        NoRoom::Server(cap) => format!(
                            "the server has {cap} sessions open (MCP sessions and the UI's write sessions together), the most it serves at once; try again later"
                        ),
                    };
                    error(full.status(), ToolError::refused(&message))
                }
            };
        }
        if let Some(id) = name.strip_prefix("session/") {
            return if head.method == "DELETE" {
                answer(host.api.close(&access.owner, id))
            } else {
                not_allowed("DELETE")
            };
        }
        if let Some(keys) = parameters(name) {
            if head.method != "GET" {
                return not_allowed("GET");
            }
            if matches!(name, "cases" | "cases/reviews") {
                return answer(host.api.read(name, || {
                    let args = match query_args(head.query(), keys) {
                        Ok(args) => args,
                        Err(e) => {
                            let mut deferred = Map::new();
                            deferred.insert("_query_error_field", e.field().unwrap_or("query"));
                            deferred.insert("_query_error_message", e.message);
                            deferred
                        }
                    };
                    run(&mut create(), name, Ok(&args), caller)
                }));
            }
            if name != "trace" && name != "events" {
                return answer(host.api.read(name, || {
                    let args = query_args(head.query(), keys)?;
                    run(&mut create(), name, Ok(&args), caller)
                }));
            }
            let args = match query_args(head.query(), keys) {
                Ok(args) => args,
                Err(e) => return error(400, e),
            };
            let token = if self.local.is_none() {
                policy::bearer(head)
            } else {
                None
            };
            if name == "events" {
                let last = head.header("last-event-id");
                return match events::subscribe(&host.root_dir, caller, token, &args, last) {
                    Ok(stream) => Response {
                        status: 200,
                        headers: Vec::new(),
                        body: Body::Events(Stream::Activity(stream)),
                    }
                    .header("content-type", "text/event-stream; charset=utf-8")
                    .header("cache-control", "no-store")
                    .header("x-accel-buffering", "no")
                    .header("x-content-type-options", "nosniff")
                    .header("referrer-policy", "no-referrer"),
                    Err(e) => answer(Err(e)),
                };
            }
            return answer(events::trace(&host.root_dir, caller, token, &args));
        }
        // A verdict has no browsing read set and never consumes a note composer.
        if name == "cases/review" {
            if head.method != "POST" {
                return not_allowed("POST");
            }
            if !is_json(head) {
                return error(415, ToolError::invalid("body", "send application/json"));
            }
            // A non-object has no event. Report that only after checking the grants.
            let empty = Map::new();
            let args = value.as_object().unwrap_or(&empty);
            return answer(run(&mut create(), name, Ok(args), caller));
        }
        let triage = is_triage(name);
        if !triage && !TOOL_NAMES.contains(&name) {
            return error(
                404,
                ToolError::not_found(&format!(
                    "no API route {path}; the routes are /api/session, /api/session/new, /api/session/<id>, \
                 /api/events, /api/trace, /api/review/draft, /api/review/accept, /api/review/correct, \
                 /api/review/dismiss, /api/{{activity,graph,review}} and /api/<tool> for the tools {}",
                    TOOL_NAMES.join(", ")
                )),
            );
        }
        if head.method != "POST" {
            return not_allowed("POST");
        }
        if !is_json(head) {
            return error(
                415,
                ToolError::invalid(
                    "body",
                    "send the arguments as Content-Type: application/json",
                ),
            );
        }
        let id = head.header("exograph-session");
        if id.is_none() && head.headers.get("exograph-session").is_some() {
            return error(404, session::missing());
        }
        let write = name == "note_append" || (triage && name != "review/draft");
        let checked = if name == "note_append" {
            session::check_writer(caller).and_then(|()| match value.as_object_mut() {
                Some(args) => session::ui_write(args),
                None => Ok(()),
            })
        } else {
            Ok(())
        };
        let result = host
            .api
            .run(&access.owner, id, write, checked, create, |tools| {
                tools.refresh(&config);
                match value {
                    Value::Object(args) => run(tools, name, Ok(&args), caller),
                    other if triage => run(tools, name, Err(triage_shape(name, &other)), caller),
                    _ => run(
                        tools,
                        name,
                        Err(ToolError::invalid(
                            "arguments",
                            "tool arguments must be a JSON object",
                        )),
                        caller,
                    ),
                }
            });
        match result {
            Ok(body) => json(200, &body),
            Err((status, e)) => error(status, e),
        }
    }
}

// The route receives any JSON value. A shape error still belongs to
// the recorded draft or curation operation, even without a note location.
fn triage_shape(name: &str, value: &Value) -> ToolError {
    let request = if name == "review/draft" {
        "DraftRequest"
    } else {
        "TriageRequest"
    };
    let found = match value {
        Value::Null => "null".to_string(),
        Value::Bool(b) => format!("boolean `{b}`"),
        Value::Number(n) if n.is_f64() => format!("floating point `{n}`"),
        Value::Number(n) => format!("integer `{n}`"),
        Value::String(s) => format!("string {s:?}"),
        Value::Array(_) => "sequence".to_string(),
        Value::Object(_) => "map".to_string(),
    };
    ToolError::invalid(
        "arguments",
        &format!(
            "the body is not the request this route takes: invalid type: {found}, expected struct {request}"
        ),
    )
}

fn run<T: crate::ToolSet>(
    tools: &mut SessionTools<T>,
    name: &str,
    input: Result<&Map, ToolError>,
    caller: &Caller,
) -> ToolResult {
    let empty = Map::new();
    let (args, invalid) = match input {
        Ok(args) => (args, None),
        Err(error) => (&empty, Some(error)),
    };
    let client = ClientInfo {
        name: "exograph-ui".to_string(),
        version: VERSION.to_string(),
    };
    let context = CallContext {
        given: args,
        client: Some(&client),
        protocol_version: None,
        request_id: &RequestId::Number(0),
    };
    tools.ui_route(name, args, caller, &context, invalid)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn query_values_are_decoded_once_and_duplicate_keys_rejected() {
        let args = query_args(Some("folder=two+words%2F%25"), &["folder"]).unwrap();
        assert_eq!(
            args.get("folder").and_then(Value::as_str),
            Some("two words/%")
        );
        for query in [
            "folder",
            "folder=%",
            "folder=%ff",
            "folder=x&%66older=y",
            "other=x",
        ] {
            assert!(query_args(Some(query), &["folder"]).is_err(), "{query}");
        }
    }
}
