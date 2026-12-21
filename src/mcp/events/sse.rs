//! Server-sent events (`text/event-stream`) for `GET /api/events`.
//!
//! [`SseStream`] turns a [`Subscription`] into the frames of an event stream, and
//! [`SseBody`] is that stream as a hyper response body, which the route mounts with
//! [`response`]. The page reads it with `fetch`, not `EventSource`, so that it can send
//! its credential in `Authorization` (`docs/ui/DESIGN.md`, section 14).
//!
//! ```text
//! retry: 1000                      once, first
//! : exograph live activity
//!
//! id: 3f9a0c21b7d4e8aa-42          each event the viewer may see; the id is its cursor
//! event: call
//! data: {"seq":42,"t":"...","tool":"search",...}
//!
//! id: 51c2...-0                    the event file was made anew: drop what you show
//! event: reset
//! data: {"cursor":"51c2...-0"}
//!
//! id: 3f9a...-990                  events were pruned before this stream read them
//! event: gap
//! data: {"cursor":"3f9a...-990"}
//!
//! : heartbeat                      every 15 s, after the viewer is checked again
//!
//! event: denied                    the viewer may no longer watch; the stream ends
//! data: {"error":{"code":"refused","message":"..."}}
//! ```
//!
//! A client that reconnects sends the last id it read as `Last-Event-ID`
//! ([`Start::from_last_event_id`]) and resumes after it, as long as the event is still
//! kept.
//!
//! [`Start::from_last_event_id`]: super::Start::from_last_event_id

use std::convert::Infallible;
use std::future::Future;
use std::pin::Pin;
use std::sync::Mutex;
use std::task::{Context, Poll};
use std::time::Duration;

use http::{HeaderValue, Response, header};
use hyper::body::{Body, Bytes, Frame};
use serde_json::json;

use super::Event;
use super::hub::{Cursor, Item, Subscription};
use crate::error::Error;

/// The `Content-Type` of an event stream.
pub const CONTENT_TYPE: &str = "text/event-stream; charset=utf-8";
/// How often a heartbeat is sent, and the viewer checked again, at most this long apart.
pub const HEARTBEAT: Duration = Duration::from_secs(15);
/// The reconnect delay the stream suggests, in milliseconds.
pub const RETRY_MS: u64 = 1_000;

/// The first frame of every stream.
pub fn opening() -> Bytes {
    Bytes::from(format!("retry: {RETRY_MS}\n: exograph live activity\n\n"))
}

/// A heartbeat: a comment line, which a client ignores.
pub fn heartbeat() -> Bytes {
    Bytes::from_static(b": heartbeat\n\n")
}

/// One event, with its cursor as the id.
pub fn event_frame(event: &Event, cursor: &Cursor) -> Bytes {
    let data = serde_json::to_string(event).unwrap_or_else(|_| "{}".into());
    frame(Some(cursor), "call", &data)
}

/// One item of a subscription.
pub fn item_frame(item: &Item) -> Bytes {
    match item {
        Item::Event { event, cursor } => event_frame(event, cursor),
        Item::Reset { cursor } => frame(
            Some(cursor),
            "reset",
            &json!({ "cursor": cursor.to_string() }).to_string(),
        ),
        Item::Gap { cursor } => frame(
            Some(cursor),
            "gap",
            &json!({ "cursor": cursor.to_string() }).to_string(),
        ),
    }
}

/// The last frame of a stream that ends because of `error`: `denied` when the viewer
/// may no longer watch, `error` for anything else. Either way the body is the error
/// body of contract 3.3.
pub fn end_frame(error: &Error) -> Bytes {
    let name = if matches!(error, Error::Refused(_)) {
        "denied"
    } else {
        "error"
    };
    frame(None, name, &error.to_json().to_string())
}

/// `id:`, `event:` and `data:` lines and the blank line that ends an event. A line
/// break inside `data` (JSON from this module has none) becomes a `data:` line of its
/// own, as the format says.
fn frame(id: Option<&Cursor>, name: &str, data: &str) -> Bytes {
    let mut out = String::with_capacity(data.len() + 64);
    if let Some(id) = id {
        out.push_str("id: ");
        out.push_str(&id.to_string());
        out.push('\n');
    }
    out.push_str("event: ");
    out.push_str(name);
    out.push('\n');
    for line in data.split('\n') {
        out.push_str("data: ");
        out.push_str(line.strip_suffix('\r').unwrap_or(line));
        out.push('\n');
    }
    out.push('\n');
    Bytes::from(out)
}

/// The frames of one subscription: the opening, then each item as it comes, with a
/// heartbeat whenever [`HEARTBEAT`] passes without one. Before each heartbeat the
/// viewer is checked again ([`Subscription::check`]), and before each batch of events
/// by the subscription itself; a viewer that may no longer watch ends the stream with
/// [`end_frame`].
pub struct SseStream {
    subscription: Subscription,
    heartbeat: Duration,
    next_beat: Option<tokio::time::Instant>,
    opened: bool,
    done: bool,
}

impl SseStream {
    pub fn new(subscription: Subscription) -> SseStream {
        SseStream {
            subscription,
            heartbeat: HEARTBEAT,
            next_beat: None,
            opened: false,
            done: false,
        }
    }

    /// The same stream with heartbeats `every` apart (tests use a short one).
    pub fn with_heartbeat(mut self, every: Duration) -> SseStream {
        self.heartbeat = every.max(Duration::from_millis(10));
        self
    }

    /// The next frame, waiting for it; `None` once the stream has ended.
    pub async fn next_frame(&mut self) -> Option<Bytes> {
        if self.done {
            return None;
        }
        if !self.opened {
            self.opened = true;
            self.next_beat = Some(tokio::time::Instant::now() + self.heartbeat);
            return Some(opening());
        }
        loop {
            let beat = self
                .next_beat
                .unwrap_or_else(|| tokio::time::Instant::now() + self.heartbeat);
            if tokio::time::Instant::now() >= beat {
                self.next_beat = Some(tokio::time::Instant::now() + self.heartbeat);
                return match self.subscription.check().await {
                    Ok(()) => Some(heartbeat()),
                    Err(e) => {
                        self.done = true;
                        Some(end_frame(&e))
                    }
                };
            }
            // `next` is cancel-safe: one the timer cuts short loses nothing.
            match tokio::time::timeout_at(beat, self.subscription.next()).await {
                Err(_) => continue,
                Ok(Some(Ok(item))) => return Some(item_frame(&item)),
                Ok(Some(Err(e))) => {
                    self.done = true;
                    return Some(end_frame(&e));
                }
                Ok(None) => {
                    self.done = true;
                    return None;
                }
            }
        }
    }
}

type Pending = Pin<Box<dyn Future<Output = (Box<SseStream>, Option<Bytes>)> + Send>>;

enum BodyState {
    Idle(Box<SseStream>),
    Busy(Pending),
    Done,
}

/// An [`SseStream`] as a response body: data frames only, never an error, ended when
/// the stream ends. Dropping it (the client hung up) drops the subscription.
pub struct SseBody {
    // A mutex only so that the body is `Sync`, as hyper's boxed bodies must be; it is
    // reached through `&mut self` and never contended.
    state: Mutex<BodyState>,
}

impl SseBody {
    pub fn new(stream: SseStream) -> SseBody {
        SseBody {
            state: Mutex::new(BodyState::Idle(Box::new(stream))),
        }
    }
}

impl Body for SseBody {
    type Data = Bytes;
    type Error = Infallible;

    fn poll_frame(
        self: Pin<&mut Self>,
        cx: &mut Context<'_>,
    ) -> Poll<Option<Result<Frame<Bytes>, Infallible>>> {
        let state = self
            .get_mut()
            .state
            .get_mut()
            .unwrap_or_else(|p| p.into_inner());
        loop {
            match std::mem::replace(state, BodyState::Done) {
                BodyState::Idle(mut stream) => {
                    *state = BodyState::Busy(Box::pin(async move {
                        let frame = stream.next_frame().await;
                        (stream, frame)
                    }));
                }
                BodyState::Busy(mut pending) => {
                    return match pending.as_mut().poll(cx) {
                        Poll::Pending => {
                            *state = BodyState::Busy(pending);
                            Poll::Pending
                        }
                        Poll::Ready((stream, Some(bytes))) => {
                            *state = BodyState::Idle(stream);
                            Poll::Ready(Some(Ok(Frame::data(bytes))))
                        }
                        Poll::Ready((_, None)) => Poll::Ready(None),
                    };
                }
                BodyState::Done => return Poll::Ready(None),
            }
        }
    }

    fn is_end_stream(&self) -> bool {
        matches!(
            *self.state.lock().unwrap_or_else(|p| p.into_inner()),
            BodyState::Done
        )
    }
}

/// A `200` response that streams `body`: the event-stream type, never stored by a
/// cache or held back by a proxy.
pub fn response(body: SseBody) -> Response<SseBody> {
    let mut response = Response::new(body);
    let headers = response.headers_mut();
    headers.insert(header::CONTENT_TYPE, HeaderValue::from_static(CONTENT_TYPE));
    headers.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    headers.insert("x-accel-buffering", HeaderValue::from_static("no"));
    headers.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    response
}
