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

use std::collections::BTreeMap;
use std::path::PathBuf;

use http::{Method, Request, Response, StatusCode, header};
use http_body_util::BodyExt;

use super::super::events::{Cursor, EventHub, Start, Viewer, sse};
use super::super::http::Body;
use super::{ApiCaller, api_error, not_allowed, query_args};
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
    let args = match query_args(request.uri().query(), &["from", "own"]) {
        Ok(args) => args,
        Err(e) => return api_error(StatusCode::BAD_REQUEST, &e),
    };
    let own_calls = match own_calls(&args) {
        Ok(own) => own,
        Err(e) => return api_error(StatusCode::BAD_REQUEST, &e),
    };
    let last_event_id = request
        .headers()
        .get("last-event-id")
        .and_then(|v| v.to_str().ok());
    let start = match (last_event_id, args.get("from").map(String::as_str)) {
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

/// `own=1` (or `true`): the caller's own calls through the API are shown too. Any
/// other value is refused, as an unknown parameter is.
pub(super) fn own_calls(args: &BTreeMap<String, String>) -> Result<bool> {
    match args.get("own").map(String::as_str) {
        None => Ok(false),
        Some("1" | "true") => Ok(true),
        Some(_) => Err(Error::invalid("own", "own is 1 or true, or left out")),
    }
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeMap;

    use super::own_calls;

    fn args(pairs: &[(&str, &str)]) -> BTreeMap<String, String> {
        pairs
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect()
    }

    #[test]
    fn own_is_1_or_true_or_left_out() {
        assert!(!own_calls(&args(&[])).unwrap());
        assert!(own_calls(&args(&[("own", "1")])).unwrap());
        assert!(own_calls(&args(&[("own", "true")])).unwrap());
        for value in ["0", "yes", "TRUE"] {
            let refused = own_calls(&args(&[("own", value)])).unwrap_err();
            assert_eq!(refused.code(), "invalid_argument", "{value}");
        }
    }
}
