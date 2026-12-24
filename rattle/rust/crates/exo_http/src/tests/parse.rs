use crate::parse::{
    Framing, Head, Limits, One, ParseError, Parser, Phase, Request, Version, parse_chunk_size,
    parse_decimal, parse_header_line, parse_request, parse_request_line, trim_ows,
};

const MAX_BODY: usize = 64;

fn small() -> Limits {
    Limits {
        max_request_line: 40,
        max_header_line: 40,
        max_headers: 4,
        max_head_bytes: 120,
    }
}

/// What a connection's bytes come to.
#[derive(Debug, PartialEq, Eq)]
enum Out {
    Request(Request),
    Refused(ParseError),
    /// The input ended inside a request.
    Unfinished(Phase),
}

/// Feeds `pieces` in order, polling after each, and lists every outcome.
fn drive(pieces: &[&[u8]], limits: Limits) -> Vec<Out> {
    let mut parser = Parser::new(limits);
    let mut outs = Vec::new();
    let mut head: Option<Head> = None;
    for piece in pieces {
        parser.feed(piece);
        loop {
            if head.is_none() {
                match parser.poll_head() {
                    Ok(Some(h)) => head = Some(h),
                    Ok(None) => break,
                    Err(e) => {
                        outs.push(Out::Refused(e));
                        return outs;
                    }
                }
            }
            match parser.poll_body(MAX_BODY) {
                Ok(Some(body)) => {
                    if let Some(h) = head.take() {
                        outs.push(Out::Request(Request { head: h, body }));
                    }
                }
                Ok(None) => break,
                Err(e) => {
                    outs.push(Out::Refused(e));
                    return outs;
                }
            }
        }
    }
    if !parser.is_idle() {
        outs.push(Out::Unfinished(parser.phase()));
    }
    outs
}

fn one(input: &[u8]) -> Result<Request, ParseError> {
    match parse_request(input, Limits::standard(), MAX_BODY) {
        Ok(Some((request, used))) => {
            assert_eq!(used, input.len(), "{:?}", String::from_utf8_lossy(input));
            Ok(request)
        }
        Ok(None) => panic!("not a whole request: {:?}", String::from_utf8_lossy(input)),
        Err(e) => Err(e),
    }
}

#[test]
fn a_get_without_a_body() {
    let r = one(
        b"GET /mcp?x=1&y HTTP/1.1\r\nHost: localhost:7000\r\nAccept: text/event-stream\r\n\r\n",
    )
    .unwrap();
    assert_eq!(r.head.method, "GET");
    assert_eq!(r.head.target, "/mcp?x=1&y");
    assert_eq!(r.head.path(), "/mcp");
    assert_eq!(r.head.query(), Some("x=1&y"));
    assert_eq!(r.head.authority(), None);
    assert_eq!(r.head.version, Version::Http11);
    assert_eq!(r.head.framing, Framing::None);
    assert_eq!(r.head.header("host"), Some("localhost:7000"));
    assert_eq!(r.head.header("accept"), Some("text/event-stream"));
    assert_eq!(r.head.header("missing"), None);
    assert!(r.head.keep_alive());
    assert!(r.body.is_empty());
}

#[test]
fn a_post_with_a_length() {
    let r = one(b"POST /mcp HTTP/1.1\r\nHost: x\r\nContent-Length: 5\r\n\r\nhello").unwrap();
    assert_eq!(r.head.framing, Framing::Length(5));
    assert_eq!(r.body, b"hello");
    let r = one(b"POST /mcp HTTP/1.1\r\nContent-Length: 0\r\n\r\n").unwrap();
    assert_eq!(r.head.framing, Framing::Length(0));
    assert!(r.body.is_empty());
    // Leading zeros are digits.
    let r = one(b"POST / HTTP/1.1\r\nContent-Length: 002\r\n\r\nab").unwrap();
    assert_eq!(r.body, b"ab");
}

#[test]
fn a_chunked_post() {
    let r = one(b"POST /mcp HTTP/1.1\r\nTransfer-Encoding: Chunked\r\n\r\n5\r\nhello\r\nA\r\n, world!!!\r\n000\r\n\r\n")
        .unwrap();
    assert_eq!(r.head.framing, Framing::Chunked);
    assert_eq!(r.body, b"hello, world!!!");
    let r = one(b"POST /mcp HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n").unwrap();
    assert!(r.body.is_empty());
}

#[test]
fn header_names_are_lowered_and_values_trimmed() {
    let r = one(b"GET / HTTP/1.1\r\nX-Thing: \t a b \t \r\nx-thing:second\r\nEmpty:\r\nHigh: caf\xc3\xa9\r\n\r\n").unwrap();
    let h = &r.head.headers;
    assert_eq!(h.len(), 4);
    assert!(!h.is_empty());
    assert_eq!(h.get("x-thing"), Some(&b"a b"[..]));
    assert_eq!(h.count("x-thing"), 2);
    assert_eq!(h.one("x-thing"), One::Multiple);
    assert_eq!(h.one("empty"), One::Single(b""));
    assert_eq!(h.one("nope"), One::Missing);
    assert_eq!(h.get("high"), Some(&b"caf\xc3\xa9"[..]));
    // Not visible ASCII, so not text.
    assert_eq!(h.get_str("high"), None);
    assert_eq!(h.entries()[1], ("x-thing".to_string(), b"second".to_vec()));
}

#[test]
fn the_forms_of_a_target() {
    let head = |target: &str| {
        let text = format!("GET {target} HTTP/1.1\r\n\r\n");
        one(text.as_bytes()).unwrap().head
    };
    let abs = head("http://Localhost:7000/mcp?a=b");
    assert_eq!(abs.path(), "/mcp");
    assert_eq!(abs.query(), Some("a=b"));
    assert_eq!(abs.authority(), Some("Localhost:7000"));
    let bare = head("HTTPS://user@host");
    assert_eq!(bare.path(), "/");
    assert_eq!(bare.authority(), Some("user@host"));
    let queried = head("http://host?q");
    assert_eq!(queried.path(), "/");
    assert_eq!(queried.query(), Some("q"));
    assert_eq!(queried.authority(), Some("host"));
    let star = head("*");
    assert_eq!(star.path(), "*");
    assert_eq!(star.authority(), None);
    // "://" in a path is not a scheme.
    let origin = head("/a://b/c");
    assert_eq!(origin.path(), "/a://b/c");
    assert_eq!(origin.authority(), None);
}

#[test]
fn keep_alive_and_expect() {
    let head = |text: &str| one(text.as_bytes()).unwrap().head;
    assert!(head("GET / HTTP/1.1\r\n\r\n").keep_alive());
    assert!(!head("GET / HTTP/1.1\r\nConnection: close\r\n\r\n").keep_alive());
    assert!(!head("GET / HTTP/1.1\r\nConnection: keep-alive, CLOSE\r\n\r\n").keep_alive());
    assert!(!head("GET / HTTP/1.1\r\nConnection: te\r\nConnection: close\r\n\r\n").keep_alive());
    assert!(head("GET / HTTP/1.1\r\nConnection: closed\r\n\r\n").keep_alive());
    assert!(!head("GET / HTTP/1.0\r\n\r\n").keep_alive());
    assert!(head("GET / HTTP/1.0\r\nConnection: Keep-Alive\r\n\r\n").keep_alive());
    assert!(
        head("POST / HTTP/1.1\r\nExpect: 100-Continue\r\nContent-Length: 0\r\n\r\n")
            .expects_continue()
    );
    assert!(
        !head("POST / HTTP/1.1\r\nExpect: other\r\nContent-Length: 0\r\n\r\n").expects_continue()
    );
    assert!(
        !head("POST / HTTP/1.0\r\nExpect: 100-continue\r\nContent-Length: 0\r\n\r\n")
            .expects_continue()
    );
    assert!(!head("GET / HTTP/1.1\r\n\r\n").expects_continue());
}

#[test]
fn empty_lines_before_a_request_are_skipped() {
    let r = one(b"\r\n\r\nGET / HTTP/1.1\r\n\r\n").unwrap();
    assert_eq!(r.head.method, "GET");
}

#[test]
fn requests_follow_each_other_on_one_connection() {
    let input: &[u8] = b"POST /a HTTP/1.1\r\nContent-Length: 2\r\n\r\nhiGET /b HTTP/1.1\r\n\r\nPOST /c HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n1\r\nx\r\n0\r\n\r\n";
    let outs = drive(&[input], Limits::standard());
    assert_eq!(outs.len(), 3);
    let targets: Vec<&str> = outs
        .iter()
        .map(|o| match o {
            Out::Request(r) => r.head.target.as_str(),
            _ => "?",
        })
        .collect();
    assert_eq!(targets, ["/a", "/b", "/c"]);
    // One at a time through the one-shot function: it says how much it took.
    let (first, used) = parse_request(input, Limits::standard(), MAX_BODY)
        .unwrap()
        .unwrap();
    assert_eq!(first.body, b"hi");
    assert_eq!(&input[used..used + 6], b"GET /b");
}

/// Every refusal, with an input that gets it.
fn refusals() -> Vec<(&'static [u8], ParseError)> {
    vec![
        // The request line.
        (b"GET /\r\n\r\n", ParseError::BadRequestLine),
        (b"GET\r\n\r\n", ParseError::BadRequestLine),
        (b"GET / HTTP/1.1 extra\r\n\r\n", ParseError::BadRequestLine),
        (b"GET  / HTTP/1.1\r\n\r\n", ParseError::BadRequestLine),
        (b" GET / HTTP/1.1\r\n\r\n", ParseError::BadRequestLine),
        (b" / HTTP/1.1\r\n\r\n", ParseError::BadMethod),
        (b"G(T / HTTP/1.1\r\n\r\n", ParseError::BadMethod),
        (b"GET\t/ HTTP/1.1\r\n\r\n", ParseError::BadRequestLine),
        (b"GET mcp HTTP/1.1\r\n\r\n", ParseError::BadTarget),
        (b"GET /a#b HTTP/1.1\r\n\r\n", ParseError::BadTarget),
        (b"GET /caf\xc3\xa9 HTTP/1.1\r\n\r\n", ParseError::BadTarget),
        (b"GET /a\x00b HTTP/1.1\r\n\r\n", ParseError::BadTarget),
        (b"GET http:/// HTTP/1.1\r\n\r\n", ParseError::BadTarget),
        (b"GET ftp://host/ HTTP/1.1\r\n\r\n", ParseError::BadTarget),
        (b"CONNECT host:443 HTTP/1.1\r\n\r\n", ParseError::BadTarget),
        (b"GET / HTTP/2.0\r\n\r\n", ParseError::BadVersion),
        (b"GET / http/1.1\r\n\r\n", ParseError::BadVersion),
        (b"GET / HTTP/1.1 \r\n\r\n", ParseError::BadRequestLine),
        (b"GET / HTTP/0.9\r\n\r\n", ParseError::BadVersion),
        // Line endings.
        (b"GET / HTTP/1.1\n\r\n", ParseError::BareLf),
        (b"GET / HTTP/1.1\r\nHost: x\n\r\n", ParseError::BareLf),
        (b"GET / HTTP/1.1\r\nHost: x\r\n\n", ParseError::BareLf),
        (b"\nGET / HTTP/1.1\r\n\r\n", ParseError::BareLf),
        (b"GET / HTTP/1.1\r\nA: b\rc\r\n\r\n", ParseError::BareCr),
        (b"GET /\rx HTTP/1.1\r\n\r\n", ParseError::BareCr),
        (b"GET / HTTP/1.1\r\nA: b\r\r\n\r\n", ParseError::BareCr),
        // Header lines.
        (b"GET / HTTP/1.1\r\nA: b\r\n c\r\n\r\n", ParseError::ObsFold),
        (b"GET / HTTP/1.1\r\n\tA: b\r\n\r\n", ParseError::ObsFold),
        (b"GET / HTTP/1.1\r\n A: b\r\n\r\n", ParseError::ObsFold),
        (b"GET / HTTP/1.1\r\nNoColon\r\n\r\n", ParseError::BadHeaderLine),
        (b"GET / HTTP/1.1\r\n: empty\r\n\r\n", ParseError::BadHeaderName),
        (b"GET / HTTP/1.1\r\nHost : x\r\n\r\n", ParseError::BadHeaderName),
        (b"GET / HTTP/1.1\r\nContent-Length : 3\r\n\r\nabc", ParseError::BadHeaderName),
        (b"GET / HTTP/1.1\r\nA(b): x\r\n\r\n", ParseError::BadHeaderName),
        (b"GET / HTTP/1.1\r\nN\xc3\xa4me: x\r\n\r\n", ParseError::BadHeaderName),
        (b"GET / HTTP/1.1\r\nA: b\x00c\r\n\r\n", ParseError::BadHeaderValue),
        (b"GET / HTTP/1.1\r\nA: b\x7fc\r\n\r\n", ParseError::BadHeaderValue),
        (b"GET / HTTP/1.1\r\nA: b\x0bc\r\n\r\n", ParseError::BadHeaderValue),
        // Framing.
        (b"POST / HTTP/1.1\r\nContent-Length: 3\r\nContent-Length: 4\r\n\r\nabcd", ParseError::DuplicateContentLength),
        (b"POST / HTTP/1.1\r\nContent-Length: 3\r\nContent-Length: 3\r\n\r\nabc", ParseError::DuplicateContentLength),
        (b"POST / HTTP/1.1\r\nContent-Length: 3, 3\r\n\r\nabc", ParseError::BadContentLength),
        (b"POST / HTTP/1.1\r\nContent-Length: +3\r\n\r\nabc", ParseError::BadContentLength),
        (b"POST / HTTP/1.1\r\nContent-Length: -1\r\n\r\n", ParseError::BadContentLength),
        (b"POST / HTTP/1.1\r\nContent-Length: 0x3\r\n\r\nabc", ParseError::BadContentLength),
        (b"POST / HTTP/1.1\r\nContent-Length: 3 3\r\n\r\nabc", ParseError::BadContentLength),
        (b"POST / HTTP/1.1\r\nContent-Length:\r\n\r\n", ParseError::BadContentLength),
        (b"POST / HTTP/1.1\r\nContent-Length: 99999999999999999999\r\n\r\n", ParseError::BadContentLength),
        (b"POST / HTTP/1.1\r\nContent-Length: 3\r\nTransfer-Encoding: chunked\r\n\r\n", ParseError::ContentLengthWithTransferEncoding),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\nContent-Length: 3\r\n\r\n", ParseError::ContentLengthWithTransferEncoding),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: gzip\r\n\r\n", ParseError::BadTransferEncoding),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: gzip, chunked\r\n\r\n", ParseError::BadTransferEncoding),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked, chunked\r\n\r\n", ParseError::BadTransferEncoding),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\nTransfer-Encoding: chunked\r\n\r\n", ParseError::BadTransferEncoding),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: xchunked\r\n\r\n", ParseError::BadTransferEncoding),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding:\r\n\r\n", ParseError::BadTransferEncoding),
        (b"POST / HTTP/1.0\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n", ParseError::BadTransferEncoding),
        // Bodies.
        (b"POST / HTTP/1.1\r\nContent-Length: 65\r\n\r\n", ParseError::BodyTooLarge),
        (b"POST / HTTP/1.1\r\nContent-Length: 18446744073709551615\r\n\r\n", ParseError::BodyTooLarge),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n41\r\n", ParseError::BodyTooLarge),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n20\r\n0123456789abcdef0123456789abcdef\r\n21\r\n", ParseError::BodyTooLarge),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\nffffffffffffffff\r\n", ParseError::BodyTooLarge),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n\r\n", ParseError::BadChunkSize),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\nxyz\r\n", ParseError::BadChunkSize),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n 5\r\nhello\r\n0\r\n\r\n", ParseError::BadChunkSize),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n5 \r\nhello\r\n0\r\n\r\n", ParseError::BadChunkSize),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0x5\r\nhello\r\n0\r\n\r\n", ParseError::BadChunkSize),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n-5\r\nhello\r\n0\r\n\r\n", ParseError::BadChunkSize),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n00000000000000005\r\nhello\r\n", ParseError::BadChunkSize),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n5\nhello\r\n0\r\n\r\n", ParseError::BareLf),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n5;a=b\r\nhello\r\n0\r\n\r\n", ParseError::ChunkExtension),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhelloX\r\n0\r\n\r\n", ParseError::BadChunkEnd),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\rX0\r\n\r\n", ParseError::BadChunkEnd),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\n0\r\n\r\n", ParseError::BadChunkEnd),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\nX-Trailer: 1\r\n\r\n", ParseError::Trailers),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\n", ParseError::BareLf),
    ]
}

#[test]
fn every_refusal() {
    let mut wrong = Vec::new();
    for (input, expected) in refusals() {
        let got = one(input);
        if got != Err(expected) {
            wrong.push((
                String::from_utf8_lossy(input).into_owned(),
                got.err(),
                expected,
            ));
        }
    }
    assert!(wrong.is_empty(), "{wrong:#?}");
}

#[test]
fn smuggling_shapes_never_give_two_requests() {
    // Each of these is read as one request by some servers and as two by others. Here
    // each is refused whole: nothing after the refusal is parsed.
    let shapes: [&[u8]; 5] = [
        b"POST / HTTP/1.1\r\nContent-Length: 4\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\nGET /admin HTTP/1.1\r\n\r\n",
        b"POST / HTTP/1.1\r\nContent-Length: 0\r\nContent-Length: 28\r\n\r\nGET /admin HTTP/1.1\r\n\r\n",
        b"POST / HTTP/1.1\r\nTransfer-Encoding : chunked\r\nContent-Length: 4\r\n\r\n0\r\n\r\nGET /admin HTTP/1.1\r\n\r\n",
        b"POST / HTTP/1.1\r\nContent-Length: 4\r\n Transfer-Encoding: chunked\r\n\r\n0\r\n\r\nGET /admin HTTP/1.1\r\n\r\n",
        b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\nGET /admin HTTP/1.1\r\n\r\n",
    ];
    for shape in shapes {
        let outs = drive(&[shape], Limits::standard());
        assert_eq!(outs.len(), 1, "{:?}", String::from_utf8_lossy(shape));
        assert!(matches!(outs[0], Out::Refused(_)), "{outs:?}");
    }
}

#[test]
fn a_failed_parser_stays_failed() {
    let mut parser = Parser::new(Limits::standard());
    parser.feed(b"GET / HTTP/3\r\n");
    assert_eq!(parser.poll_head(), Err(ParseError::BadVersion));
    assert_eq!(parser.phase(), Phase::Failed);
    parser.feed(b"GET / HTTP/1.1\r\n\r\n");
    assert_eq!(parser.poll_head(), Err(ParseError::BadVersion));
    assert_eq!(parser.poll_body(10), Err(ParseError::BadVersion));
}

#[test]
fn polls_out_of_turn_give_nothing() {
    let mut parser = Parser::new(Limits::standard());
    assert!(parser.is_idle());
    assert_eq!(parser.poll_body(10), Ok(None));
    parser.feed(b"POST / HTTP/1.1\r\nContent-Length: 2\r\n\r\na");
    assert_eq!(parser.phase(), Phase::Head);
    assert!(parser.poll_head().unwrap().is_some());
    assert_eq!(parser.phase(), Phase::Body);
    assert_eq!(parser.poll_head(), Ok(None));
    assert_eq!(parser.poll_body(10), Ok(None));
    assert_eq!(parser.buffered(), 0);
    parser.feed(b"bGET");
    assert_eq!(parser.poll_body(10), Ok(Some(b"ab".to_vec())));
    assert_eq!(parser.buffered(), 3);
    assert!(!parser.is_idle());
    assert_eq!(parser.phase(), Phase::Head);
}

#[test]
fn the_limits_of_a_head() {
    let limits = small();
    let ok = |input: &[u8]| drive(&[input], limits);
    // A request line of exactly 40 bytes, then of 41.
    let line40 = format!("GET /{} HTTP/1.1\r\n\r\n", "a".repeat(26));
    assert!(matches!(ok(line40.as_bytes())[0], Out::Request(_)));
    let line41 = format!("GET /{} HTTP/1.1\r\n\r\n", "a".repeat(27));
    assert_eq!(
        ok(line41.as_bytes()),
        [Out::Refused(ParseError::RequestLineTooLong)]
    );
    // Too long with no end in sight is refused without waiting for one.
    let endless = "GET /".to_string() + &"a".repeat(37);
    assert_eq!(endless.len(), 42);
    assert_eq!(
        ok(endless.as_bytes()),
        [Out::Refused(ParseError::RequestLineTooLong)]
    );
    assert_eq!(
        ok(&endless.as_bytes()[..41]),
        [Out::Unfinished(Phase::Head)]
    );
    // A header line of 40 bytes, then of 41.
    let header40 = format!("GET / HTTP/1.1\r\nA: {}\r\n\r\n", "b".repeat(37));
    assert!(matches!(ok(header40.as_bytes())[0], Out::Request(_)));
    let header41 = format!("GET / HTTP/1.1\r\nA: {}\r\n\r\n", "b".repeat(38));
    assert_eq!(
        ok(header41.as_bytes()),
        [Out::Refused(ParseError::HeaderLineTooLong)]
    );
    // Four headers, then five.
    assert!(matches!(
        ok(b"GET / HTTP/1.1\r\na:1\r\nb:2\r\nc:3\r\nd:4\r\n\r\n")[0],
        Out::Request(_)
    ));
    assert_eq!(
        ok(b"GET / HTTP/1.1\r\na:1\r\nb:2\r\nc:3\r\nd:4\r\ne:5\r\n\r\n"),
        [Out::Refused(ParseError::TooManyHeaders)]
    );
    // A head of 120 bytes, then of 121: 16 + 3 * 34 + 2, and one byte more.
    let head = |last: usize| {
        format!(
            "GET / HTTP/1.1\r\na: {}\r\nb: {}\r\nc: {}\r\n\r\n",
            "x".repeat(29),
            "x".repeat(29),
            "x".repeat(last)
        )
    };
    assert_eq!(head(29).len(), 120);
    assert!(matches!(ok(head(29).as_bytes())[0], Out::Request(_)));
    assert_eq!(
        ok(head(30).as_bytes()),
        [Out::Refused(ParseError::HeadTooLarge)]
    );
    // Empty lines before a request count against its head.
    let padded = "\r\n".repeat(61);
    assert_eq!(
        ok(padded.as_bytes()),
        [Out::Refused(ParseError::HeadTooLarge)]
    );
    // The head's size is counted afresh for the next request.
    let twice = head(29) + &head(29);
    assert_eq!(ok(twice.as_bytes()).len(), 2);
}

#[test]
fn a_too_long_line_is_too_long_whatever_else_is_wrong_with_it() {
    let limits = small();
    let bare = format!("GET /{} HTTP/1.1\n", "a".repeat(40));
    assert_eq!(
        drive(&[bare.as_bytes()], limits),
        [Out::Refused(ParseError::RequestLineTooLong)]
    );
    let bad = format!("GET / HTTP/1.1\r\n bad\x00{}\r\n\r\n", "b".repeat(40));
    assert_eq!(
        drive(&[bad.as_bytes()], limits),
        [Out::Refused(ParseError::HeaderLineTooLong)]
    );
}

#[test]
fn the_body_limit_is_exact() {
    let at = format!(
        "POST / HTTP/1.1\r\nContent-Length: 64\r\n\r\n{}",
        "x".repeat(64)
    );
    assert_eq!(one(at.as_bytes()).unwrap().body.len(), 64);
    let chunked = format!(
        "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n20\r\n{}\r\n20\r\n{}\r\n0\r\n\r\n",
        "x".repeat(32),
        "y".repeat(32)
    );
    assert_eq!(one(chunked.as_bytes()).unwrap().body.len(), 64);
    let over = format!(
        "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n20\r\n{}\r\n20\r\n{}\r\n1\r\n",
        "x".repeat(32),
        "y".repeat(32)
    );
    assert_eq!(one(over.as_bytes()), Err(ParseError::BodyTooLarge));
}

/// Inputs whose outcome must not depend on how they are split.
fn samples() -> Vec<Vec<u8>> {
    let mut all = vec![
        b"GET /mcp?x=1 HTTP/1.1\r\nHost: localhost\r\nAccept: a, b\r\n\r\n".to_vec(),
        b"\r\n\r\nPOST /a HTTP/1.1\r\nContent-Length: 2\r\n\r\nhiGET /b HTTP/1.0\r\n\r\nPOST /c HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n1\r\nx\r\n0a\r\n0123456789\r\n0\r\n\r\nDELETE /d HTTP/1.1\r\nMcp-Session-Id: s\r\n\r\n".to_vec(),
        // Whole requests, then a refusal, then more that must never be read.
        b"GET /ok HTTP/1.1\r\n\r\nGET / HTTP/1.1\r\nA: b\rc\r\n\r\nGET /never HTTP/1.1\r\n\r\n".to_vec(),
        // An unfinished head, and an unfinished body of each kind.
        b"GET /ok HTTP/1.1\r\n\r\nPOST /cut HTTP/1.1\r\nContent-Le".to_vec(),
        b"POST /cut HTTP/1.1\r\nContent-Length: 9\r\n\r\nabc".to_vec(),
        b"POST /cut HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r".to_vec(),
        b"POST /cut HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r".to_vec(),
    ];
    for (input, _) in refusals() {
        all.push(input.to_vec());
    }
    all
}

#[test]
fn any_split_in_two_gives_what_one_feed_gives() {
    for limits in [Limits::standard(), small()] {
        for sample in samples() {
            let whole = drive(&[&sample], limits);
            for cut in 0..=sample.len() {
                let (a, b) = sample.split_at(cut);
                assert_eq!(
                    drive(&[a, b], limits),
                    whole,
                    "cut at {cut} of {:?}",
                    String::from_utf8_lossy(&sample)
                );
            }
        }
    }
}

#[test]
fn a_byte_at_a_time_gives_what_one_feed_gives() {
    for limits in [Limits::standard(), small()] {
        for sample in samples() {
            let whole = drive(&[&sample], limits);
            let bytes: Vec<&[u8]> = sample.chunks(1).collect();
            assert_eq!(
                drive(&bytes, limits),
                whole,
                "{:?}",
                String::from_utf8_lossy(&sample)
            );
            let threes: Vec<&[u8]> = sample.chunks(3).collect();
            assert_eq!(
                drive(&threes, limits),
                whole,
                "{:?}",
                String::from_utf8_lossy(&sample)
            );
        }
    }
}

#[test]
fn any_bytes_at_all_are_parsed_or_refused() {
    // A small generator, so the test is the same every run: no input may panic, and
    // splitting may not change the outcome.
    let mut state = 0x2545_f491_4f6c_dd1du64;
    let alphabet: &[u8] = b"GET POST/ HTTP/1.1\r\n\r\n:;, \t0123456789abcdefContent-Length Transfer-Encoding chunked\x00\xff";
    for _ in 0..400 {
        let mut input = Vec::new();
        for _ in 0..48 {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            input.push(alphabet[(state % alphabet.len() as u64) as usize]);
        }
        let whole = drive(&[&input], small());
        let bytes: Vec<&[u8]> = input.chunks(1).collect();
        assert_eq!(
            drive(&bytes, small()),
            whole,
            "{:?}",
            String::from_utf8_lossy(&input)
        );
    }
}

#[test]
fn the_pure_pieces() {
    assert_eq!(
        parse_request_line(b"POST /mcp HTTP/1.1"),
        Ok(("POST".to_string(), "/mcp".to_string(), Version::Http11))
    );
    assert_eq!(parse_request_line(b""), Err(ParseError::BadRequestLine));
    assert_eq!(
        parse_request_line(b" / HTTP/1.1"),
        Err(ParseError::BadMethod)
    );
    assert_eq!(
        parse_request_line(b"GET  HTTP/1.1"),
        Err(ParseError::BadTarget)
    );
    assert_eq!(
        parse_header_line(b"Name:  value "),
        Ok(("name".to_string(), b"value".to_vec()))
    );
    assert_eq!(parse_header_line(b""), Err(ParseError::BadHeaderLine));
    assert_eq!(parse_decimal(b"0"), Some(0));
    assert_eq!(parse_decimal(b"18446744073709551615"), Some(u64::MAX));
    assert_eq!(parse_decimal(b"18446744073709551616"), None);
    assert_eq!(parse_decimal(b""), None);
    assert_eq!(parse_decimal(b"1 "), None);
    assert_eq!(parse_chunk_size(b"fF"), Ok(255));
    assert_eq!(parse_chunk_size(b"ffffffffffffffff"), Ok(u64::MAX));
    assert_eq!(
        parse_chunk_size(b"10000000000000000"),
        Err(ParseError::BadChunkSize)
    );
    assert_eq!(parse_chunk_size(b""), Err(ParseError::BadChunkSize));
    assert_eq!(trim_ows(b" \t a b\t "), b"a b");
    assert_eq!(trim_ows(b" \t "), b"");
    assert_eq!(ParseError::RequestLineTooLong.status(), 414);
    assert_eq!(ParseError::TooManyHeaders.status(), 431);
    assert_eq!(ParseError::HeaderLineTooLong.status(), 431);
    assert_eq!(ParseError::HeadTooLarge.status(), 431);
    assert_eq!(ParseError::BodyTooLarge.status(), 413);
    assert_eq!(ParseError::BareLf.status(), 400);
}
