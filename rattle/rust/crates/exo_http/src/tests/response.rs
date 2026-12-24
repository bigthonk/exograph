use crate::parse::Version;
use crate::response::{
    Delimit, Event, HeadOptions, LAST_CHUNK, NoStream, PING, Response, ResponseError, bodiless,
    encode_chunk, encode_event, encode_full, encode_head, http_date, push_decimal, reason,
};

const KEEP: HeadOptions<'static> = HeadOptions {
    version: Version::Http11,
    keep_alive: true,
    date: None,
};
const CLOSE: HeadOptions<'static> = HeadOptions {
    version: Version::Http11,
    keep_alive: false,
    date: None,
};

fn text(bytes: Vec<u8>) -> String {
    String::from_utf8(bytes).unwrap()
}

fn full(response: &Response, head_only: bool, options: HeadOptions<'_>) -> String {
    let body = match &response.body {
        crate::response::Body::Full(bytes) => bytes.clone(),
        crate::response::Body::Events(_) => Vec::new(),
    };
    text(
        encode_full(
            response.status,
            &response.headers,
            &body,
            head_only,
            options,
        )
        .unwrap(),
    )
}

#[test]
fn a_response_of_known_length() {
    let ok: Response = Response::text(200, "ok\n");
    assert_eq!(
        full(&ok, false, KEEP),
        "HTTP/1.1 200 OK\r\ncontent-type: text/plain; charset=utf-8\r\ncontent-length: 3\r\n\r\nok\n"
    );
    let json: Response = Response::json(401, b"{}".to_vec()).header("WWW-Authenticate", "Bearer");
    assert_eq!(
        full(&json, false, CLOSE),
        "HTTP/1.1 401 Unauthorized\r\ncontent-type: application/json\r\nwww-authenticate: Bearer\r\n\
         content-length: 2\r\nconnection: close\r\n\r\n{}"
    );
    let accepted: Response = Response::new(202);
    assert_eq!(
        full(&accepted, false, KEEP),
        "HTTP/1.1 202 Accepted\r\ncontent-length: 0\r\n\r\n"
    );
}

#[test]
fn the_date_comes_last() {
    let ok: Response = Response::new(200);
    let options = HeadOptions {
        version: Version::Http11,
        keep_alive: false,
        date: Some("Sun, 06 Nov 1994 08:49:37 GMT"),
    };
    assert_eq!(
        full(&ok, false, options),
        "HTTP/1.1 200 OK\r\ncontent-length: 0\r\nconnection: close\r\ndate: Sun, 06 Nov 1994 08:49:37 GMT\r\n\r\n"
    );
}

#[test]
fn head_and_bodiless_statuses_carry_no_body() {
    let ok: Response = Response::text(200, "hello");
    assert_eq!(
        full(&ok, true, KEEP),
        "HTTP/1.1 200 OK\r\ncontent-type: text/plain; charset=utf-8\r\ncontent-length: 5\r\n\r\n"
    );
    let none: Response = Response::new(204).body(b"ignored".to_vec());
    assert_eq!(full(&none, false, KEEP), "HTTP/1.1 204 No Content\r\n\r\n");
    let same: Response = Response::new(304).body(b"ignored".to_vec());
    assert_eq!(
        full(&same, false, KEEP),
        "HTTP/1.1 304 Not Modified\r\n\r\n"
    );
    assert!(bodiless(100));
    assert!(!bodiless(200));
}

#[test]
fn http_1_0_says_when_it_keeps_the_connection() {
    let ok: Response = Response::new(200);
    let keep = HeadOptions {
        version: Version::Http10,
        keep_alive: true,
        date: None,
    };
    assert_eq!(
        full(&ok, false, keep),
        "HTTP/1.0 200 OK\r\ncontent-length: 0\r\nconnection: keep-alive\r\n\r\n"
    );
    let close = HeadOptions {
        version: Version::Http10,
        keep_alive: false,
        date: None,
    };
    assert_eq!(
        full(&ok, false, close),
        "HTTP/1.0 200 OK\r\ncontent-length: 0\r\nconnection: close\r\n\r\n"
    );
}

#[test]
fn the_transport_owns_the_framing_headers() {
    let sly: Response = Response::new(200)
        .header("Content-Length", "999")
        .header("Transfer-Encoding", "chunked")
        .header("Connection", "keep-alive")
        .header("Date", "yesterday")
        .header("x-kept", "1")
        .body(b"ab".to_vec());
    assert_eq!(
        full(&sly, false, KEEP),
        "HTTP/1.1 200 OK\r\nx-kept: 1\r\ncontent-length: 2\r\n\r\nab"
    );
    assert!(!sly.asks_close());
    let closing: Response = Response::new(200).header("Connection", " Close ");
    assert!(closing.asks_close());
}

#[test]
fn a_header_that_would_split_the_response_is_refused() {
    let bad = |name: &str, value: &str| {
        let headers = [(name.to_string(), value.to_string())];
        encode_head(200, &headers, Delimit::Length(0), KEEP)
    };
    assert_eq!(
        bad("x", "a\r\nset-cookie: b"),
        Err(ResponseError::BadHeader)
    );
    assert_eq!(bad("x", "a\nb"), Err(ResponseError::BadHeader));
    assert_eq!(bad("x", "a\rb"), Err(ResponseError::BadHeader));
    assert_eq!(bad("x", "a\x00b"), Err(ResponseError::BadHeader));
    assert_eq!(bad("x", "a\x7fb"), Err(ResponseError::BadHeader));
    assert_eq!(bad("x y", "a"), Err(ResponseError::BadHeader));
    assert_eq!(bad("x:", "a"), Err(ResponseError::BadHeader));
    assert_eq!(bad("", "a"), Err(ResponseError::BadHeader));
    assert_eq!(bad("x\r\n", "a"), Err(ResponseError::BadHeader));
    assert!(bad("x", "tab\tand caf\u{e9}").is_ok());
    assert_eq!(
        encode_head(99, &[], Delimit::Length(0), KEEP),
        Err(ResponseError::BadStatus)
    );
    assert_eq!(
        encode_head(1000, &[], Delimit::Length(0), KEEP),
        Err(ResponseError::BadStatus)
    );
    assert_eq!(
        text(encode_head(799, &[], Delimit::Length(0), KEEP).unwrap()),
        "HTTP/1.1 799 Unknown\r\ncontent-length: 0\r\n\r\n"
    );
}

#[test]
fn the_head_of_an_event_stream() {
    let stream = Response::events(NoStream);
    assert_eq!(
        text(encode_head(stream.status, &stream.headers, Delimit::Chunked, KEEP).unwrap()),
        "HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ncache-control: no-cache\r\n\
         x-accel-buffering: no\r\ntransfer-encoding: chunked\r\n\r\n"
    );
    let old = HeadOptions {
        version: Version::Http10,
        keep_alive: false,
        date: None,
    };
    assert_eq!(
        text(encode_head(stream.status, &stream.headers, Delimit::UntilClose, old).unwrap()),
        "HTTP/1.0 200 OK\r\ncontent-type: text/event-stream\r\ncache-control: no-cache\r\n\
         x-accel-buffering: no\r\nconnection: close\r\n\r\n"
    );
}

fn event(e: &Event) -> String {
    let mut out = Vec::new();
    encode_event(e, &mut out);
    text(out)
}

#[test]
fn named_inspector_events_lead_with_the_cursor() {
    let call = Event {
        event: Some("call".into()),
        id: Some("a-1".into()),
        ..Event::data("{}")
    };
    assert_eq!(event(&call), "id: a-1\nevent: call\ndata: {}\n\n");
}

#[test]
fn comments_do_not_dispatch_messages_or_inject_fields() {
    let mut opening = Event {
        comment: Some("live".into()),
        retry: Some(1000),
        ..Event::default()
    };
    assert_eq!(event(&opening), "retry: 1000\n: live\n\n");
    opening.comment = Some("live\ndata: injected".into());
    assert_eq!(event(&opening), "retry: 1000\n\n");
}

#[test]
fn events_are_framed_as_rmcp_frames_them() {
    // A priming event of a session's POST stream, and of a standalone stream.
    let priming = Event {
        comment: None,
        event: None,
        data: Some(String::new()),
        id: Some("0/3".into()),
        retry: Some(3000),
    };
    assert_eq!(event(&priming), "data: \nid: 0/3\nretry: 3000\n\n");
    // A message.
    let message = Event {
        comment: None,
        event: None,
        data: Some("{\"jsonrpc\":\"2.0\"}".into()),
        id: Some("1/3".into()),
        retry: None,
    };
    assert_eq!(event(&message), "data: {\"jsonrpc\":\"2.0\"}\nid: 1/3\n\n");
    assert_eq!(event(&Event::data("x")), "data: x\n\n");
    assert_eq!(event(&Event::default()), "\n");
    let named = Event {
        comment: None,
        event: Some("message".into()),
        data: Some("x".into()),
        id: None,
        retry: Some(0),
    };
    assert_eq!(event(&named), "event: message\ndata: x\nretry: 0\n\n");
    assert_eq!(PING, b":\n\n");
}

#[test]
fn data_cannot_end_an_event_or_add_a_field() {
    assert_eq!(event(&Event::data("a\nb")), "data: a\ndata: b\n\n");
    assert_eq!(
        event(&Event::data("a\r\nb\rc\n")),
        "data: a\ndata: b\ndata: c\ndata: \n\n"
    );
    assert_eq!(
        event(&Event::data("a\n\nid: 9")),
        "data: a\ndata: \ndata: id: 9\n\n"
    );
    assert_eq!(
        event(&Event::data("a\r\rb")),
        "data: a\ndata: \ndata: b\n\n"
    );
    let sly = Event {
        comment: None,
        event: Some("a\nb".into()),
        data: Some("x".into()),
        id: Some("1\r2".into()),
        retry: None,
    };
    assert_eq!(event(&sly), "data: x\n\n");
    let nul = Event {
        comment: None,
        event: None,
        data: None,
        id: Some("1\u{0}".into()),
        retry: None,
    };
    assert_eq!(event(&nul), "\n");
}

#[test]
fn chunks() {
    let mut out = Vec::new();
    encode_chunk(b"hello", &mut out);
    encode_chunk(b"", &mut out);
    encode_chunk(&[b'x'; 26], &mut out);
    out.extend_from_slice(LAST_CHUNK);
    assert_eq!(
        text(out),
        format!("5\r\nhello\r\n1a\r\n{}\r\n0\r\n\r\n", "x".repeat(26))
    );
}

#[test]
fn what_is_written_chunked_parses_back() {
    // The request parser reads the same chunk grammar the writer writes.
    let mut wire = b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n".to_vec();
    let mut expected = Vec::new();
    for size in [1usize, 15, 16, 17, 255, 256, 4097] {
        let data = vec![b'a' + (size % 26) as u8; size];
        encode_chunk(&data, &mut wire);
        expected.extend_from_slice(&data);
    }
    wire.extend_from_slice(LAST_CHUNK);
    let (request, used) =
        crate::parse::parse_request(&wire, crate::parse::Limits::standard(), 1 << 20)
            .unwrap()
            .unwrap();
    assert_eq!(used, wire.len());
    assert_eq!(request.body, expected);
}

#[test]
fn numbers() {
    let decimal = |n: u64| {
        let mut out = Vec::new();
        push_decimal(n, &mut out);
        text(out)
    };
    assert_eq!(decimal(0), "0");
    assert_eq!(decimal(4194304), "4194304");
    assert_eq!(decimal(u64::MAX), "18446744073709551615");
    assert_eq!(reason(413), "Payload Too Large");
    assert_eq!(reason(431), "Request Header Fields Too Large");
}

#[test]
fn dates() {
    assert_eq!(http_date(0), "Thu, 01 Jan 1970 00:00:00 GMT");
    assert_eq!(http_date(784_111_777), "Sun, 06 Nov 1994 08:49:37 GMT");
    assert_eq!(http_date(951_782_400), "Tue, 29 Feb 2000 00:00:00 GMT");
    assert_eq!(http_date(951_868_799), "Tue, 29 Feb 2000 23:59:59 GMT");
    assert_eq!(http_date(1_797_552_000), "Fri, 18 Dec 2026 00:00:00 GMT");
    assert_eq!(http_date(4_107_542_399), "Sun, 28 Feb 2100 23:59:59 GMT");
    assert_eq!(http_date(4_107_542_400), "Mon, 01 Mar 2100 00:00:00 GMT");
    assert_eq!(http_date(253_402_300_799), "Fri, 31 Dec 9999 23:59:59 GMT");
    assert_eq!(http_date(u64::MAX), "Fri, 31 Dec 9999 23:59:59 GMT");
}
