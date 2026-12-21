//! `GET /api/trace`: the newest calls the caller may see, newest first, a page at a
//! time, for the Trace tab ([`crate::mcp::events`]; `docs/ui/DESIGN.md`, sections 8.6 and 16).
//!
//! ```text
//! GET /api/trace                    the newest page
//! GET /api/trace?before=<cursor>    the page before a cursor: the last page's `older`
//! ?limit=<n>                           events a page, 1 to 1000 (100 when absent)
//! ?own=1                               the caller's own calls through this API too (`via: "ui"`)
//! ```
//!
//! The answer, `$defs/TracePage` of `docs/contract/api-v1.json`:
//!
//! ```text
//! { "events": [Event, ...],   newest first, each cut for the caller as the stream cuts it
//!   "older": "<cursor>",      the next page's `before`; absent when no older call is kept
//!   "newest": "<cursor>",     where the file was: `GET /api/events?from=<newest>` goes on
//!                             live from the top of this page, nothing missed or twice;
//!                             absent while the root has no event file
//!   "reset": true }           `before` named a file that is gone (the index was deleted):
//!                             this page is of the new file, from its newest call
//! ```
//!
//! The caller is decided as for the stream ([`super::events::Recheck`]): the same
//! viewer, so a page and a stream from the same caller hold the same events, cut alike.
//! Calls the caller may not see do not count against `limit`.

use http::{Method, Request, Response, StatusCode};
use serde_json::{Map, Value};

use super::super::events::hub::MAX_REPLAY;
use super::super::events::{Cursor, EventHub};
use super::super::http::Body;
use super::events::own_calls;
use super::{ApiCaller, api_error, json_answer, not_allowed, query_args, status_of};
use crate::error::Error;

/// Events a page when the request says no `limit`.
pub const DEFAULT_LIMIT: usize = 100;

/// Answers `/api/trace` for `caller`, whose request passed the API's checks.
pub(super) async fn serve<B>(
    hub: &EventHub,
    request: &Request<B>,
    caller: ApiCaller,
) -> Response<Body> {
    if request.method() != Method::GET {
        return not_allowed("GET");
    }
    let args = match query_args(request.uri().query(), &["before", "limit", "own"]) {
        Ok(args) => args,
        Err(e) => return api_error(StatusCode::BAD_REQUEST, &e),
    };
    let own = match own_calls(&args) {
        Ok(own) => own,
        Err(e) => return api_error(StatusCode::BAD_REQUEST, &e),
    };
    let before = match args.get("before") {
        None => None,
        Some(text) => match Cursor::parse(text) {
            Some(cursor) => Some(cursor),
            None => {
                return api_error(
                    StatusCode::BAD_REQUEST,
                    &Error::invalid("before", "before is a cursor, `<epoch>-<seq>`"),
                );
            }
        },
    };
    let limit = match args.get("limit") {
        None => DEFAULT_LIMIT,
        Some(text) => match text.parse::<usize>() {
            Ok(n) if (1..=MAX_REPLAY).contains(&n) => n,
            _ => {
                return api_error(
                    StatusCode::BAD_REQUEST,
                    &Error::invalid(
                        "limit",
                        format!("limit is a whole number from 1 to {MAX_REPLAY}"),
                    ),
                );
            }
        },
    };
    let hub = hub.clone();
    let recheck = caller.recheck;
    let page = tokio::task::spawn_blocking(move || {
        let viewer = recheck.viewer(own)?;
        hub.recent(&viewer, before.as_ref(), limit)
    })
    .await
    .unwrap_or_else(|e| Err(Error::internal(format!("reading the trace: {e}"))));
    let page = match page {
        Ok(page) => page,
        Err(e) => return api_error(status_of(e.code()), &e),
    };
    let mut body = Map::new();
    let events = page
        .events
        .iter()
        .map(serde_json::to_value)
        .collect::<Result<Vec<Value>, _>>();
    let events = match events {
        Ok(events) => events,
        Err(e) => {
            let e = Error::internal(format!("writing the trace: {e}"));
            return api_error(status_of(e.code()), &e);
        }
    };
    body.insert("events".into(), Value::Array(events));
    if let Some(older) = page.older {
        body.insert("older".into(), Value::String(older.to_string()));
    }
    if let Some(newest) = page.newest {
        body.insert("newest".into(), Value::String(newest.to_string()));
    }
    if page.reset {
        body.insert("reset".into(), Value::Bool(true));
    }
    json_answer(StatusCode::OK, &Value::Object(body))
}
