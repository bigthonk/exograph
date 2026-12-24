//! Input meant to break things: nothing here may panic, hang or grow without bound.

use exo_json::Value;

use super::http::{fixture_with, send};
use super::{INIT, answer, j, opened, say, server, stub, tool_error};
use crate::limits::SessionCaps;
use crate::session::Session;
use crate::stdio::{End, serve};

#[test]
fn huge_ids() {
    let long = "9".repeat(5000);
    let wide = "9".repeat(30);
    let (_, out, _) = say(
        Session::new(server()),
        &format!(r#"{{"jsonrpc":"2.0","id":{wide},"method":"ping"}}"#),
        &mut stub(),
    );
    assert_eq!(
        out,
        [r#"{"jsonrpc":"2.0","error":{"code":-32600,"message":"Invalid request"}}"#],
        "a number no id can be"
    );
    let (_, out, _) = say(
        Session::new(server()),
        &format!(r#"{{"jsonrpc":"2.0","id":"{long}","method":"ping"}}"#),
        &mut stub(),
    );
    assert_eq!(
        out,
        [format!(
            r#"{{"jsonrpc":"2.0","id":"{long}","result":{{}}}}"#
        )],
        "a string of any length is one"
    );
    for (id, back) in [
        ("-9223372036854775808", "-9223372036854775808"),
        ("9223372036854775807", "9223372036854775807"),
        ("1e15", "1000000000000000"),
        ("-0.0", "0"),
    ] {
        assert_eq!(
            answer(&format!(r#"{{"jsonrpc":"2.0","id":{id},"method":"ping"}}"#)),
            format!(r#"{{"jsonrpc":"2.0","id":{back},"result":{{}}}}"#)
        );
    }
    let (_, out, _) = say(
        Session::new(server()),
        r#"{"jsonrpc":"2.0","id":1e999,"method":"ping"}"#,
        &mut stub(),
    );
    assert!(
        out.is_empty(),
        "a number out of range is not JSON to the reference either"
    );
}

#[test]
fn deep_params() {
    // As deep as JSON may be here: 127 open at once.
    let deep = format!("{}{}", "[".repeat(123), "]".repeat(123));
    let line = format!(
        r#"{{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{{"name":"search","arguments":{{"query":{deep}}}}}}}"#
    );
    assert_eq!(
        tool_error(&answer(&line)),
        ("query".to_string(), "query: must be a string".to_string())
    );
    let nested = format!("{}1{}", r#"{"a":"#.repeat(120), "}".repeat(120));
    let line = format!(
        r#"{{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{{"name":"note_append","arguments":{{"note":"n.md","observations":[{nested}]}}}}}}"#
    );
    assert_eq!(tool_error(&answer(&line)).0, "observations[0].category");
    // One deeper is not JSON, and gets no answer over stdio.
    let too_deep = format!("{}{}", "[".repeat(200), "]".repeat(200));
    let mut tools = stub();
    let state = opened(&mut tools);
    let (_, out, _) = say(
        state,
        &format!(r#"{{"jsonrpc":"2.0","id":1,"method":"ping","params":{{"x":{too_deep}}}}}"#),
        &mut tools,
    );
    assert!(out.is_empty());
    // Deep `_meta`, deep capabilities, deep clientInfo: read, not walked.
    let line = INIT.replace(
        r#""capabilities":{}"#,
        &format!(
            r#""capabilities":{{"experimental":{{"x":{{"y":{}{}}}}}}}"#,
            "[".repeat(110),
            "]".repeat(110)
        ),
    );
    let (state, out, _) = say(Session::new(server()), &line, &mut stub());
    assert!(state.is_open() && out.len() == 1);
}

#[test]
fn invalid_utf8_and_other_bytes() {
    let mut input = Vec::new();
    for line in [
        &b"\xff\xfe\xfd"[..],
        b"{\"jsonrpc\":\"2.0\",\"id\":\"\xc3\x28\",\"method\":\"ping\"}",
        b"\x00\x00\x00",
        b"{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"\xed\xa0\x80\"}",
        b"\xef\xbb\xbf\xef\xbb\xbf{}",
        b"\r\r\r",
    ] {
        input.extend_from_slice(line);
        input.push(b'\n');
    }
    input.extend_from_slice(INIT.as_bytes());
    input.extend_from_slice(b"\n{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{\"name\":\"search\",\"arguments\":{\"query\":\"\\ud83d\\ude00\\u0000\"}}}\n");
    let mut out = Vec::new();
    let mut tools = stub();
    let end = serve(
        &input[..],
        &mut out,
        &mut Vec::new(),
        server(),
        None,
        &mut tools,
    );
    assert!(matches!(end, End::Closed));
    let out = String::from_utf8(out).unwrap();
    let lines: Vec<&str> = out.lines().collect();
    assert_eq!(lines.len(), 2, "{out}");
    let call = j(lines[1]);
    assert_eq!(
        call.get("result")
            .unwrap()
            .get("structuredContent")
            .unwrap()
            .get("given")
            .unwrap()
            .get("query"),
        Some(&Value::from("\u{1f600}\u{0}"))
    );
}

#[test]
fn arguments_meant_to_cost() {
    let many = (0..5000)
        .map(|i| format!(r#""k{i}":{i}"#))
        .collect::<Vec<_>>()
        .join(",");
    let (field, message) = tool_error(&answer(&format!(
        r#"{{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{{"name":"status","arguments":{{{many}}}}}}}"#
    )));
    assert_eq!(field, "k0");
    assert_eq!(
        message,
        "k0: is not a known parameter; the parameters are: repo, verbosity"
    );
    let repeated = vec![r#""a/b""#; 20_000].join(",");
    let (field, _) = tool_error(&answer(&format!(
        r#"{{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{{"name":"search","arguments":{{"query":"q","repo":[{repeated}]}}}}}}"#
    )));
    assert_eq!(field, "repo");
    let long_name = "n".repeat(300_000);
    let text = answer(&format!(
        r#"{{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{{"name":"{long_name}"}}}}"#
    ));
    assert!(
        text.len() < 20_000,
        "an error answer is cut to fit: {}",
        text.len()
    );
    assert_eq!(tool_error(&text).0, "tool");
    let method = "m".repeat(100_000);
    assert_eq!(
        answer(&format!(
            r#"{{"jsonrpc":"2.0","id":1,"method":"{method}"}}"#
        ))
        .len(),
        100_000 + 61
    );
}

#[test]
fn a_thousand_sessions() {
    // With the contract's caps, a thousand tries open thirty-two.
    let capped = fixture_with(|_| {});
    let mut opened = 0;
    for _ in 0..1000 {
        match capped.post(None, INIT).status {
            200 => opened += 1,
            429 => {}
            other => panic!("{other}"),
        }
    }
    assert_eq!(opened, 32);
    assert_eq!(capped.hosted.session_count(), 32);
    // With room for them, a thousand open, each with its own id, and all end.
    let roomy = fixture_with(|settings| {
        settings.caps = SessionCaps {
            total: 1000,
            per_line: 1000,
        }
    });
    let mut ids: Vec<String> = Vec::new();
    for _ in 0..1000 {
        ids.push(roomy.open());
    }
    assert_eq!(roomy.post(None, INIT).status, 429);
    let mut sorted = ids.clone();
    sorted.sort();
    sorted.dedup();
    assert_eq!(sorted.len(), 1000);
    let auth = roomy.auth();
    for (i, id) in ids.iter().enumerate() {
        if i % 97 == 0 {
            let ping = roomy.post(Some(id), r#"{"jsonrpc":"2.0","id":1,"method":"ping"}"#);
            assert_eq!(ping.status, 200);
        }
        let deleted = send(
            &roomy.hosted,
            "DELETE",
            "/mcp",
            &[
                ("Authorization", auth.as_str()),
                ("Mcp-Session-Id", id.as_str()),
            ],
            b"",
        );
        assert_eq!(deleted.status, 202);
    }
    assert_eq!(roomy.hosted.session_count(), 0);
}

#[test]
fn hostile_headers() {
    let fixture = fixture_with(|_| {});
    let auth = fixture.auth();
    let long = "x".repeat(4000);
    let rows: &[(&[(&str, &str)], u16)] = &[
        (&[("Mcp-Session-Id", long.as_str())], 404),
        (&[("Mcp-Session-Id", "../../etc/passwd")], 404),
        (&[("Mcp-Session-Id", "")], 404),
        (&[("MCP-Protocol-Version", long.as_str())], 400),
        (
            &[
                ("MCP-Protocol-Version", "2026-07-28"),
                ("Mcp-Method", long.as_str()),
            ],
            400,
        ),
        (&[("Last-Event-ID", long.as_str())], 400),
        (
            &[(
                "Accept",
                "\"unterminated, application/json, text/event-stream",
            )],
            400,
        ),
    ];
    for (extra, status) in rows {
        let mut headers = vec![
            ("Authorization", auth.as_str()),
            ("Accept", "application/json, text/event-stream"),
            ("Content-Type", "application/json"),
        ];
        headers.extend_from_slice(extra);
        let reply = send(
            &fixture.hosted,
            "POST",
            "/mcp",
            &headers,
            br#"{"jsonrpc":"2.0","id":1,"method":"ping"}"#,
        );
        assert_eq!(reply.status, *status, "{:?}", extra[0].0);
    }
    assert_eq!(fixture.hosted.session_count(), 0);
}
