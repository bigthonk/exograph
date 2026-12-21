//! The review inbox's writes (design spec, sections 8.4 and 8.5): draft a
//! correction, then accept, correct or dismiss one item.
//!
//! | Route | Does |
//! |---|---|
//! | `POST /api/review/draft` | Drafts the `[supersedes]` line for one observation. Reads the note; writes nothing |
//! | `POST /api/review/accept` | Appends an `[endorsed]` line that accepts the item |
//! | `POST /api/review/correct` | Appends the confirmed `[supersedes]` line |
//! | `POST /api/review/dismiss` | Appends an `[endorsed]` line whose text records the dismissal |
//!
//! Every write is [`crate::vault::curation::triage`], which appends through
//! `note_append` only, as the signed-in person, with `#stated`. The call runs on
//! the credential's API session, so the read-set of a draft is the read-set of
//! the write that follows. `Exograph-Session` is accepted when the client sends
//! it. Until the write-session routes land, a present header does not select
//! another session: the credential session is used either way, and a missing
//! header is not an error.
//!
//! The body is JSON. A vault the caller cannot read is `not_found`, as `read`
//! answers. A caller that is not a person chain of one is `refused` on a write.
//! The checksum the person was shown is required; a note that changed since then
//! is `stale_checksum`.

use http::{Method, Request, StatusCode};
use hyper::body::Incoming;
use serde::Deserialize;
use serde_json::{Value, json};

use super::super::http::Body;
use super::{
    Api, ApiCaller, UI_CLIENT_NAME, api_error, is_json, json_answer, not_allowed, status_of,
};
use crate::error::{Error, Result};
use crate::mcp::Ctx;
use crate::vault::NewSource;
use crate::vault::curation::{
    CorrectionDraft, Evidence, LineRef, Triage, TriageAction, draft_correction, triage,
};
use rmcp::model::Implementation;

/// The header a write session is named by, once those routes land.
const SESSION_HEADER: &str = "exograph-session";

/// One curation route.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Route {
    Draft,
    Accept,
    Correct,
    Dismiss,
}

impl Route {
    /// The path segment after `/api/`.
    pub fn name(self) -> &'static str {
        match self {
            Route::Draft => "review/draft",
            Route::Accept => "review/accept",
            Route::Correct => "review/correct",
            Route::Dismiss => "review/dismiss",
        }
    }

    fn write(self) -> bool {
        !matches!(self, Route::Draft)
    }

    fn action(self) -> Option<TriageAction> {
        match self {
            Route::Draft => None,
            Route::Accept => Some(TriageAction::Accept),
            Route::Correct => Some(TriageAction::Correct),
            Route::Dismiss => Some(TriageAction::Dismiss),
        }
    }
}

/// The line a draft names.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct DraftRequest {
    vault: String,
    note: String,
    line_id: String,
}

/// One source the person confirms.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct SourceRequest {
    title: String,
    #[serde(default)]
    at: Option<String>,
}

/// A triage write.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct TriageRequest {
    vault: String,
    note: String,
    line_id: String,
    expected_checksum: String,
    #[serde(default)]
    text: Option<String>,
    #[serde(default)]
    sources: Vec<SourceRequest>,
    #[serde(default)]
    unsourced: Option<String>,
}

/// Answers one curation route.
pub(super) async fn serve(
    api: &Api,
    route: Route,
    request: Request<Incoming>,
    caller: ApiCaller,
) -> http::Response<Body> {
    if request.method() != Method::POST {
        return not_allowed("POST");
    }
    if !is_json(&request) {
        return api_error(
            StatusCode::UNSUPPORTED_MEDIA_TYPE,
            &Error::invalid(
                "body",
                "send the arguments as Content-Type: application/json",
            ),
        );
    }
    // Optional until the write-session routes land. A present value is kept so a
    // client that already sends the header is not refused; the credential session
    // still runs the call.
    let _session = request
        .headers()
        .get(SESSION_HEADER)
        .and_then(|value| value.to_str().ok())
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(str::to_string);
    let declared = request
        .headers()
        .get(http::header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok()?.parse::<u64>().ok());
    let arguments = match super::arguments_of(request.into_body(), declared).await {
        Ok(arguments) => arguments,
        Err(refused) => return refused,
    };
    let Some(handler) = api.session_handler(&caller.session) else {
        return api_error(
            StatusCode::SERVICE_UNAVAILABLE,
            &Error::refused(format!(
                "the server has {} API sessions open, the most it keeps; try again later",
                super::MAX_API_SESSIONS
            )),
        );
    };
    let client = Implementation::new(UI_CLIENT_NAME, env!("CARGO_PKG_VERSION"));
    let recorded = recorded_args(&arguments);
    let write = route.write();
    let kind = crate::mcp::server::JobKind {
        slot: if write { "note_append" } else { "read" },
        record_as: if write { "note_append" } else { "read" },
        write,
    };
    let outcome = handler
        .run_job(
            kind,
            recorded,
            Some(client),
            Some(caller.access.for_ui()),
            move |ctx| answer(ctx, route, &arguments),
        )
        .await;
    match outcome {
        Ok(answer) => json_answer(StatusCode::OK, &answer),
        Err(error) => api_error(status_of(error.code()), &error),
    }
}

/// The vault and note, for the activity record of the underlying read or write.
fn recorded_args(arguments: &Value) -> Value {
    json!({
        "vault": arguments.get("vault").cloned().unwrap_or(Value::Null),
        "note": arguments.get("note").cloned().unwrap_or(Value::Null),
    })
}

/// The answer of `route` for the session's caller.
pub fn answer(ctx: &mut Ctx, route: Route, arguments: &Value) -> Result<Value> {
    match route.action() {
        None => {
            let request: DraftRequest = parse(arguments)?;
            let draft = draft_correction(
                ctx,
                &LineRef {
                    vault: request.vault,
                    note: request.note,
                    line_id: request.line_id,
                },
            )?;
            Ok(draft_json(&draft))
        }
        Some(action) => {
            let request: TriageRequest = parse(arguments)?;
            if action == TriageAction::Correct && request.text.as_deref().is_none_or(str::is_empty)
            {
                return Err(Error::invalid(
                    "text",
                    "a correction sends the draft the person confirmed",
                ));
            }
            let result = triage(
                ctx,
                &Triage {
                    line: LineRef {
                        vault: request.vault,
                        note: request.note,
                        line_id: request.line_id,
                    },
                    action,
                    text: request.text,
                    evidence: Evidence {
                        sources: request
                            .sources
                            .into_iter()
                            .map(|source| NewSource {
                                title: source.title,
                                at: source.at,
                            })
                            .collect(),
                        unsourced: request.unsourced,
                    },
                    expected_checksum: request.expected_checksum,
                },
            )?;
            serde_json::to_value(result).map_err(|e| Error::internal(e.to_string()))
        }
    }
}

fn parse<T: for<'de> Deserialize<'de>>(arguments: &Value) -> Result<T> {
    serde_json::from_value(arguments.clone()).map_err(|e| {
        Error::invalid(
            "arguments",
            format!("the body is not the request this route takes: {e}"),
        )
    })
}

fn draft_json(draft: &CorrectionDraft) -> Value {
    json!({
        "vault": draft.line.vault,
        "note": draft.line.note,
        "line_id": draft.line.line_id,
        "title": draft.title,
        "expected_checksum": draft.expected_checksum,
        "original_category": draft.original_category,
        "original_text": draft.original_text,
        "provenance": draft.provenance.map(|p| p.as_str()),
        "label": draft.label.as_str(),
        "category": draft.category,
        "text": draft.text,
        "offered_sources": draft.offered_sources.iter().map(|source| {
            let mut value = json!({ "title": source.title });
            if let Some(at) = &source.at {
                value["at"] = json!(at);
            }
            value
        }).collect::<Vec<_>>(),
        "offered_unsourced": draft.offered_unsourced,
        "anchors": draft.anchors,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_route_name_is_the_path_after_api() {
        assert_eq!(Route::Draft.name(), "review/draft");
        assert_eq!(Route::Accept.name(), "review/accept");
        assert_eq!(Route::Correct.name(), "review/correct");
        assert_eq!(Route::Dismiss.name(), "review/dismiss");
        assert!(!Route::Draft.write());
        assert!(Route::Accept.write());
    }

    #[test]
    fn a_body_with_an_unknown_field_is_refused() {
        let error = parse::<DraftRequest>(&json!({
            "vault": "org",
            "note": "handbook.md",
            "line_id": "0123456789ab",
            "extra": true,
        }))
        .unwrap_err();
        assert_eq!(error.code(), "invalid_argument");
    }
}
