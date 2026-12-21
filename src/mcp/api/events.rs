//! `GET /api/events`: the root's live activity as server-sent events, cut for the
//! caller ([`crate::mcp::events`]; `docs/ui/DESIGN.md`, sections 8.6 and 16).
//!
//! ```text
//! GET /api/events                    from now on
//! GET /api/events?from=oldest        every event still kept, then live
//! GET /api/events?from=<cursor>      the events after a cursor, then live
//! Last-Event-ID: <cursor>            the same, and wins over `from` (a reconnect)
//! ?own=1                             the caller's own calls through this API too (`via: "ui"`)
//! ```
//!
//! The request is authenticated as every API request is. The stream then asks again,
//! before each batch of events, before any event when the last answer is more than a
//! second old ([`crate::mcp::events::hub::RECHECK`]), and at each heartbeat, as
//! [`Recheck`] says: the hosted credential and its parents are read from their files
//! and the config is read anew, so a revoked credential, a person who left or a
//! narrowed reach ends the stream (`event: denied`) or cuts what it shows from the
//! next event on. `GET /api/trace` ([`super::trace`]) pages back from where a
//! stream starts.

use std::path::PathBuf;

use http::{Method, Request, Response, StatusCode, header};
use http_body_util::BodyExt;

use super::super::events::{Cursor, EventHub, Start, Viewer, sse};
use super::super::http::Body;
use super::{ApiCaller, api_error, not_allowed};
use crate::access::{Caller, credential};
use crate::error::{Error, Result};
use crate::store::Config;
use crate::util::now_unix;

/// How a stream checks its caller again while it is open.
#[derive(Clone)]
pub(crate) enum Recheck {
    /// `exograph ui`: the person the server was started as, under the config as it
    /// is now.
    Local { root_dir: PathBuf, caller: Caller },
    /// `serve --http --ui`: the bearer token, authenticated anew (its credential live,
    /// unrevoked, and every parent too), under the config as it is now.
    Hosted { root_dir: PathBuf, token: String },
}

impl Recheck {
    /// The viewer as of now, or `refused` when the caller may no longer watch.
    pub(super) fn viewer(&self, own_calls: bool) -> Result<Viewer> {
        let viewer = match self {
            Recheck::Local { root_dir, caller } => {
                let config = Config::load(root_dir)?;
                Viewer::of_caller(&config, caller)
            }
            Recheck::Hosted { root_dir, token } => {
                let Some((credential, _)) =
                    credential::authenticate_line(root_dir, token, now_unix())
                else {
                    return Err(Error::refused(
                        "the credential is no longer valid: revoked, expired, or a parent of it is",
                    ));
                };
                let config = Config::load(root_dir)?;
                Viewer::of_caller(&config, &credential.caller())
            }
        };
        Ok(viewer?.with_ui_calls(own_calls))
    }
}

/// Answers `/api/events` for `caller`, whose request passed the API's checks.
pub(super) async fn serve<B>(
    hub: &EventHub,
    request: &Request<B>,
    caller: ApiCaller,
) -> Response<Body> {
    if request.method() != Method::GET {
        return not_allowed("GET");
    }
    let query = request.uri().query().unwrap_or("");
    let own_calls = own_calls(query);
    let last_event_id = request
        .headers()
        .get("last-event-id")
        .and_then(|v| v.to_str().ok());
    let start = match (last_event_id, param(query, "from")) {
        (Some(id), _) => Start::from_last_event_id(Some(id)),
        (None, Some("oldest")) => Start::Oldest,
        (None, Some(text)) => match Cursor::parse(text) {
            Some(cursor) => Start::After(cursor),
            None => {
                return api_error(
                    StatusCode::BAD_REQUEST,
                    &Error::invalid("from", "from is `oldest` or a cursor, `<epoch>-<seq>`"),
                );
            }
        },
        (None, None) => Start::Now,
    };
    let recheck = caller.recheck;
    let hub = hub.clone();
    // The first check before any byte of the stream, so a caller who may not watch
    // gets a plain error answer. The subscription is made on the same blocking thread
    // (it reads the file to fix `Start::Now`), before the answer's head: any call the
    // client makes once it has the head is on the stream.
    let subscribed = tokio::task::spawn_blocking(move || {
        recheck.viewer(own_calls)?;
        let source = move || recheck.viewer(own_calls);
        hub.subscribe(source, start)
    })
    .await
    .unwrap_or_else(|e| Err(Error::internal(format!("checking the caller: {e}"))));
    let subscription = match subscribed {
        Ok(subscription) => subscription,
        Err(e) => return api_error(super::status_of(e.code()), &e),
    };
    let stream = sse::SseStream::new(subscription);
    let response = sse::response(sse::SseBody::new(stream));
    let (mut parts, body) = response.into_parts();
    parts.headers.insert(
        header::REFERRER_POLICY,
        http::HeaderValue::from_static("no-referrer"),
    );
    Response::from_parts(parts, body.boxed())
}

/// `own=1` (or `true`): the caller's own calls through the API are shown too.
pub(super) fn own_calls(query: &str) -> bool {
    param(query, "own").is_some_and(|v| v == "1" || v == "true")
}

/// The value of `name` in a query string, as it is (cursors, numbers and flags need
/// no decoding).
pub(super) fn param<'a>(query: &'a str, name: &str) -> Option<&'a str> {
    query
        .split('&')
        .filter_map(|pair| pair.split_once('=').or(Some((pair, ""))))
        .find(|(key, _)| *key == name)
        .map(|(_, value)| value)
}

#[cfg(test)]
mod tests {
    use super::{own_calls, param};

    #[test]
    fn query_parameters_are_found_by_name() {
        assert_eq!(param("own=1&from=oldest", "own"), Some("1"));
        assert_eq!(param("own=1&from=oldest", "from"), Some("oldest"));
        assert_eq!(param("from=ab-3", "from"), Some("ab-3"));
        assert_eq!(param("own", "own"), Some(""));
        assert_eq!(param("", "own"), None);
        assert_eq!(param("owner=1", "own"), None);
        assert!(own_calls("own=1") && own_calls("from=oldest&own=true"));
        assert!(!own_calls("own=0") && !own_calls("own") && !own_calls(""));
    }
}
