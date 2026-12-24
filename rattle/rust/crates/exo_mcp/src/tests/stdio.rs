//! The stdio transport over byte buffers.

use std::io::Read;

use super::{INIT, server, stub};
use crate::stdio::{End, Line, LineReader, serve, serve_with};

/// Serves `input`; what was written, what was logged, how it ended.
fn run(input: &[u8]) -> (String, String, End) {
    let mut out = Vec::new();
    let mut log = Vec::new();
    let mut tools = stub();
    let end = serve(input, &mut out, &mut log, server(), None, &mut tools);
    (
        String::from_utf8(out).unwrap(),
        String::from_utf8(log).unwrap(),
        end,
    )
}

#[test]
fn a_client_speaks_mcp_over_lines() {
    let input = format!(
        "{INIT}\n{}\n{}\r\n\n{}\n",
        r#"{"jsonrpc":"2.0","method":"notifications/initialized"}"#,
        r#"{"jsonrpc":"2.0","id":1,"method":"ping"}"#,
        r#"{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"nope"}}"#
    );
    let (out, log, end) = run(input.as_bytes());
    let lines: Vec<&str> = out.lines().collect();
    assert_eq!(lines.len(), 3);
    assert!(
        lines[0].starts_with(r#"{"jsonrpc":"2.0","id":0,"result":{"protocolVersion":"2025-06-18""#)
    );
    assert_eq!(lines[1], r#"{"jsonrpc":"2.0","id":1,"result":{}}"#);
    assert!(lines[2].contains(r#""isError":true"#));
    assert!(out.ends_with('\n') && !out.contains('\r'));
    assert!(log.is_empty());
    assert!(matches!(end, End::Closed));
}

#[test]
fn a_client_that_leaves_before_saying_anything_is_not_an_error() {
    for input in [
        &b""[..],
        b"\n\n",
        b"{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"ping\"}",
    ] {
        let (out, _, end) = run(input);
        assert!(
            out.is_empty(),
            "a last line without its end is an unfinished message"
        );
        assert!(matches!(end, End::Closed));
    }
}

#[test]
fn lines_that_are_not_messages() {
    let mut input = Vec::new();
    input.extend_from_slice(b"\xef\xbb\xbf");
    input.extend_from_slice(INIT.as_bytes());
    input.extend_from_slice(b"\nnot json\n\xff\xfe\n{\"a\":\"\x00\"}\n[]\n{} trailing\n{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"ping\"} x\n\xef\xbb\xbf\n{\"jsonrpc\":\"2.0\",\"id\":4,\"method\":\"ping\"}\n");
    let (out, _, end) = run(&input);
    let lines: Vec<&str> = out.lines().collect();
    let refusal = r#"{"jsonrpc":"2.0","error":{"code":-32600,"message":"Invalid request"}}"#;
    assert_eq!(lines.len(), 4, "{out}");
    assert!(
        lines[0].contains("serverInfo"),
        "a byte order mark may start a line"
    );
    assert_eq!(lines[1], refusal, "a batch");
    assert_eq!(
        lines[2], refusal,
        "a value that is no message, whatever follows it"
    );
    assert_eq!(lines[3], r#"{"jsonrpc":"2.0","id":4,"result":{}}"#);
    assert!(matches!(end, End::Closed));
}

#[test]
fn the_handshake_can_fail() {
    let (out, _, end) = run(b"{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}\n{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"ping\"}\n");
    assert!(out.is_empty());
    match end {
        End::Fatal(why) => assert_eq!(
            why,
            "the MCP handshake failed: expect initialized request, but received the notification \"notifications/initialized\""
        ),
        other => panic!("{other:?}"),
    }
}

#[test]
fn a_line_over_the_limit_is_dropped_whole() {
    let mut input = Vec::new();
    input.extend_from_slice(b"{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"ping\"}\n");
    let ping_len = input.len();
    input.extend_from_slice(b"{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"ping\",\"pad\":\"");
    input.extend(std::iter::repeat_n(b'a', 300));
    input.extend_from_slice(b"\"}\n{\"jsonrpc\":\"2.0\",\"id\":3,\"method\":\"ping\"}\n");
    let mut out = Vec::new();
    let mut log = Vec::new();
    let mut tools = stub();
    // The limit counts the line end: a line of exactly the limit is read.
    let end = serve_with(
        &input[..],
        &mut out,
        &mut log,
        server(),
        None,
        &mut tools,
        ping_len,
    );
    assert!(matches!(end, End::Closed));
    assert_eq!(
        String::from_utf8(out).unwrap(),
        "{\"jsonrpc\":\"2.0\",\"id\":1,\"result\":{}}\n{\"jsonrpc\":\"2.0\",\"id\":3,\"result\":{}}\n"
    );
    assert_eq!(
        String::from_utf8(log).unwrap(),
        format!("an incoming line was longer than {ping_len} bytes and was dropped\n")
    );
}

/// A reader that gives one byte at a time, then fails.
struct Trickle<'a> {
    bytes: &'a [u8],
    fail: bool,
}

impl Read for Trickle<'_> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        match (self.bytes.split_first(), buf.first_mut()) {
            (Some((first, rest)), Some(slot)) => {
                *slot = *first;
                self.bytes = rest;
                Ok(1)
            }
            _ => {
                if self.fail {
                    Err(std::io::Error::other("gone"))
                } else {
                    Ok(0)
                }
            }
        }
    }
}

#[test]
fn lines_come_out_whole_however_the_bytes_arrive() {
    let text = b"ab\n\ncdefgh\nijk\nlast";
    let mut reader = LineReader::new(
        Trickle {
            bytes: text,
            fail: false,
        },
        4,
    );
    let mut seen = Vec::new();
    loop {
        match reader.next() {
            Line::Whole(line) => seen.push(String::from_utf8(line).unwrap()),
            Line::TooLong => seen.push("<too long>".to_string()),
            Line::End => break,
            Line::Failed(e) => panic!("{e}"),
        }
    }
    assert_eq!(seen, ["ab\n", "\n", "<too long>", "ijk\n"]);
    let mut failing = LineReader::new(
        Trickle {
            bytes: b"a\nb",
            fail: true,
        },
        10,
    );
    assert!(matches!(failing.next(), Line::Whole(_)));
    assert!(matches!(failing.next(), Line::Failed(_)));
    let mut tools = stub();
    let end = serve(
        Trickle {
            bytes: b"\n",
            fail: true,
        },
        &mut Vec::new(),
        &mut Vec::new(),
        server(),
        None,
        &mut tools,
    );
    assert!(matches!(end, End::Io(_)));
}

/// A writer that refuses everything.
struct Closed;

impl std::io::Write for Closed {
    fn write(&mut self, _: &[u8]) -> std::io::Result<usize> {
        Err(std::io::Error::from(std::io::ErrorKind::BrokenPipe))
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

#[test]
fn a_reader_that_went_away_ends_the_server() {
    let mut tools = stub();
    let input = format!("{INIT}\n{INIT}\n");
    let end = serve(
        input.as_bytes(),
        &mut Closed,
        &mut Vec::new(),
        server(),
        None,
        &mut tools,
    );
    assert!(matches!(end, End::Io(_)));
}
