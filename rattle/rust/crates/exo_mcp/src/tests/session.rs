//! The session state machine, as a table of conversations. Every expected line is
//! what the reference binary wrote for the same lines over stdio.

use exo_access::{Caller, Chain};
use exo_json::Value;

use super::{INIT, answer, j, opened, say, server, stub, tool_error};
use crate::jsonrpc::{Incoming, decode};
use crate::session::{ClientInfo, Session, handle, negotiate};

pub const META_2026: &str = r#""_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{}}"#;
const SUPPORTED: &str = r#"["2024-11-05","2025-03-26","2025-06-18","2025-11-25","2026-07-28"]"#;

/// Runs lines through one session; the answers, in order, and whether it is open.
fn talk(lines: &[&str]) -> (Vec<String>, Session, Option<String>) {
    let mut tools = stub();
    let mut state = Session::new(server());
    let mut all = Vec::new();
    let mut fatal = None;
    for line in lines {
        let (next, out, end) = say(state, line, &mut tools);
        state = next;
        all.extend(out);
        if end.is_some() {
            fatal = end;
        }
    }
    (all, state, fatal)
}

#[test]
fn initialize_negotiates_the_version() {
    for (asked, answered) in [
        ("2024-11-05", "2024-11-05"),
        ("2025-03-26", "2025-03-26"),
        ("2025-06-18", "2025-06-18"),
        ("2025-11-25", "2025-11-25"),
        ("2026-07-28", "2025-11-25"),
        ("1999-01-01", "2025-11-25"),
        ("", "2025-11-25"),
    ] {
        assert_eq!(negotiate(asked), answered);
        let line = INIT.replace("2025-06-18", asked);
        let (out, state, fatal) = talk(&[&line]);
        assert_eq!(
            out,
            [format!(
                r#"{{"jsonrpc":"2.0","id":0,"result":{{"protocolVersion":"{answered}","capabilities":{{"tools":{{}}}},"serverInfo":{{"name":"exograph","version":"0.1.0"}}}}}}"#
            )]
        );
        assert!(state.is_open());
        assert_eq!(state.peer_version(), Some(answered));
        assert_eq!(
            state.client(),
            Some(&ClientInfo {
                name: "claude-code".to_string(),
                version: "2.1.332".to_string()
            })
        );
        assert!(fatal.is_none());
    }
}

#[test]
fn before_the_session_is_open() {
    // ping is answered and opens nothing; so is JSON that is no message.
    let (out, state, _) = talk(&[r#"{"jsonrpc":"2.0","id":1,"method":"ping"}"#, "{}", "nope"]);
    assert_eq!(
        out,
        [
            r#"{"jsonrpc":"2.0","id":1,"result":{}}"#,
            r#"{"jsonrpc":"2.0","error":{"code":-32600,"message":"Invalid request"}}"#
        ]
    );
    assert!(!state.is_open());
    // Any other request needs the metadata of the newer protocol.
    let missing = r#"{"jsonrpc":"2.0","id":2,"error":{"code":-32602,"message":"request _meta is missing or has malformed required fields: io.modelcontextprotocol/protocolVersion, io.modelcontextprotocol/clientCapabilities"}}"#;
    for line in [
        r#"{"jsonrpc":"2.0","id":2,"method":"tools/list"}"#,
        r#"{"jsonrpc":"2.0","id":2,"method":"foo/bar"}"#,
        r#"{"jsonrpc":"2.0","id":2,"method":"initialize"}"#,
        r#"{"jsonrpc":"2.0","id":2,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}"#,
        r#"{"jsonrpc":"2.0","id":2,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"n"}}}"#,
        r#"{"jsonrpc":"2.0","id":2,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{"roots":7},"clientInfo":{"name":"n","version":"1"}}}"#,
        r#"{"jsonrpc":"2.0","id":2,"method":"server/discover","params":{}}"#,
        r#"{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{"_meta":{"io.modelcontextprotocol/protocolVersion":7,"io.modelcontextprotocol/clientCapabilities":[]}}}"#,
    ] {
        let (out, state, fatal) = talk(&[line]);
        assert_eq!(out, [missing], "{line}");
        assert!(!state.is_open() && fatal.is_none());
    }
    let (out, _, _) = talk(&[
        r#"{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28"}}}"#,
    ]);
    assert_eq!(
        out,
        [
            r#"{"jsonrpc":"2.0","id":2,"error":{"code":-32602,"message":"request _meta is missing or has malformed required fields: io.modelcontextprotocol/clientCapabilities"}}"#
        ]
    );
    // A version the server does not speak.
    let unknown = META_2026.replace("2026-07-28", "2031-01-01");
    let (out, state, _) = talk(&[&format!(
        r#"{{"jsonrpc":"2.0","id":3,"method":"tools/list","params":{{{unknown}}}}}"#
    )]);
    assert_eq!(
        out,
        [format!(
            r#"{{"jsonrpc":"2.0","id":3,"error":{{"code":-32022,"message":"Unsupported protocol version","data":{{"requested":"2031-01-01","supported":{SUPPORTED}}}}}}}"#
        )]
    );
    assert!(!state.is_open());
}

#[test]
fn a_first_message_that_is_not_a_request_ends_the_session() {
    for line in [
        r#"{"jsonrpc":"2.0","method":"notifications/initialized"}"#,
        r#"{"jsonrpc":"2.0","id":1,"result":{}}"#,
        r#"{"jsonrpc":"2.0","id":1,"error":{"code":1,"message":"m"}}"#,
    ] {
        let (out, state, fatal) = talk(&[line, r#"{"jsonrpc":"2.0","id":2,"method":"ping"}"#]);
        assert!(out.is_empty(), "{line}");
        assert!(state.has_failed());
        assert!(
            fatal
                .unwrap()
                .starts_with("the MCP handshake failed: expect initialized request, but received")
        );
    }
}

#[test]
fn a_client_on_the_newer_protocol_needs_no_initialize() {
    let list =
        format!(r#"{{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{{{META_2026}}}}}"#);
    let ping = format!(r#"{{"jsonrpc":"2.0","id":3,"method":"ping","params":{{{META_2026}}}}}"#);
    let call = format!(
        r#"{{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{{"name":"nope",{META_2026}}}}}"#
    );
    let (out, state, fatal) = talk(&[
        &list,
        r#"{"jsonrpc":"2.0","id":2,"method":"tools/list"}"#,
        &ping,
        &call,
    ]);
    assert!(state.is_open() && fatal.is_none());
    assert!(out[0].starts_with(r#"{"jsonrpc":"2.0","id":1,"result":{"resultType":"complete","ttlMs":0,"cacheScope":"private","tools":[{"name":"search","#));
    assert!(
        out[1].starts_with(
            r#"{"jsonrpc":"2.0","id":2,"error":{"code":-32602,"message":"request _meta is missing"#
        ),
        "every later request needs it too"
    );
    assert_eq!(
        out[2],
        r#"{"jsonrpc":"2.0","id":3,"error":{"code":-32601,"message":"ping"}}"#
    );
    assert!(out[3].starts_with(r#"{"jsonrpc":"2.0","id":4,"result":{"resultType":"complete","content":[{"type":"text","text":"#));
    assert!(out[3].ends_with(r#""isError":true}}"#));
    // An older version with the metadata opens the same way, and keeps the old shapes.
    let old = META_2026.replace("2026-07-28", "2025-06-18");
    let (out, _, _) = talk(&[
        &format!(r#"{{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{{{old}}}}}"#),
        &format!(r#"{{"jsonrpc":"2.0","id":2,"method":"ping","params":{{{old}}}}}"#),
    ]);
    assert!(out[0].starts_with(r#"{"jsonrpc":"2.0","id":1,"result":{"tools":["#));
    assert_eq!(
        out[1], r#"{"jsonrpc":"2.0","id":2,"error":{"code":-32601,"message":"ping"}}"#,
        "metadata was required, so this is not the old lifecycle"
    );
}

#[test]
fn discover() {
    let line = format!(
        r#"{{"jsonrpc":"2.0","id":1,"method":"server/discover","params":{{{META_2026}}}}}"#
    );
    let expected = format!(
        r#"{{"jsonrpc":"2.0","id":1,"result":{{"resultType":"complete","supportedVersions":{SUPPORTED},"capabilities":{{"tools":{{}}}},"ttlMs":0,"cacheScope":"private","_meta":{{"io.modelcontextprotocol/serverInfo":{{"name":"exograph","version":"0.1.0"}}}}}}}}"#
    );
    let (out, state, _) = talk(&[&line]);
    assert_eq!(out.as_slice(), std::slice::from_ref(&expected));
    assert!(!state.is_open(), "discovering opens nothing");
    let (out, _, _) = talk(&[
        INIT,
        &line,
        r#"{"jsonrpc":"2.0","id":2,"method":"server/discover"}"#,
        r#"{"jsonrpc":"2.0","id":3,"method":"server/discover","params":{"x":1}}"#,
    ]);
    assert_eq!(out[1], expected);
    assert_eq!(
        out[2],
        r#"{"jsonrpc":"2.0","id":2,"error":{"code":-32601,"message":"server/discover"}}"#
    );
    assert_eq!(
        out[3],
        r#"{"jsonrpc":"2.0","id":3,"error":{"code":-32601,"message":"server/discover"}}"#
    );
}

#[test]
fn an_open_session() {
    let rows: &[(&str, &str)] = &[
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"ping"}"#,
            r#"{"jsonrpc":"2.0","id":1,"result":{}}"#,
        ),
        (
            r#"{"jsonrpc":"2.0","id":"p","method":"ping","params":{"x":1}}"#,
            r#"{"jsonrpc":"2.0","id":"p","result":{}}"#,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"foo/bar"}"#,
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32601,"message":"foo/bar"}}"#,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":""}"#,
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32601,"message":""}}"#,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"Ping"}"#,
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32601,"message":"Ping"}}"#,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"resources/list"}"#,
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32601,"message":"resources/list"}}"#,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"prompts/list"}"#,
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32601,"message":"prompts/list"}}"#,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"logging/setLevel","params":{"level":"debug"}}"#,
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32601,"message":"logging/setLevel"}}"#,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"notifications/initialized"}"#,
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32601,"message":"notifications/initialized"}}"#,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"initialize"}"#,
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32601,"message":"initialize"}}"#,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"ping","params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2031-01-01"}}}"#,
            &format!(
                r#"{{"jsonrpc":"2.0","id":1,"error":{{"code":-32022,"message":"Unsupported protocol version","data":{{"requested":"2031-01-01","supported":{SUPPORTED}}}}}}}"#
            ),
        ),
    ];
    for (line, expected) in rows {
        assert_eq!(&answer(line), expected, "{line}");
    }
    let listed = answer(r#"{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{"cursor":7}}"#);
    assert!(listed.starts_with(
        r#"{"jsonrpc":"2.0","id":1,"result":{"tools":[{"name":"search","description":""#
    ));
    assert!(listed.ends_with(r#""annotations":{"readOnlyHint":true,"openWorldHint":false}}]}}"#));
    assert_eq!(listed.len(), 12718 + 44);
}

#[test]
fn messages_that_get_no_answer() {
    let mut tools = stub();
    let mut state = opened(&mut tools);
    for line in [
        r#"{"jsonrpc":"2.0","method":"notifications/initialized"}"#,
        r#"{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":0,"reason":"r"}}"#,
        r#"{"jsonrpc":"2.0","method":"notifications/progress","params":{"progressToken":1,"progress":1}}"#,
        r#"{"jsonrpc":"2.0","method":"notifications/roots/list_changed"}"#,
        r#"{"jsonrpc":"2.0","method":"foo/bar"}"#,
        r#"{"jsonrpc":"2.0","id":9,"result":{}}"#,
        r#"{"jsonrpc":"2.0","id":9,"error":{"code":1,"message":"m"}}"#,
        "",
        "   ",
        "\r",
        "nope",
    ] {
        let before = state.clone();
        let (next, out, fatal) = say(state, line, &mut tools);
        assert!(out.is_empty() && fatal.is_none(), "{line}");
        assert_eq!(next, before, "{line}");
        state = next;
    }
    assert_eq!(tools.calls, 0);
}

#[test]
fn initialize_again() {
    let again = INIT
        .replace("2025-06-18", "2026-07-28")
        .replace("claude-code", "other");
    let (out, state, _) = talk(&[INIT, &again, r#"{"jsonrpc":"2.0","id":5,"method":"ping"}"#]);
    assert!(out[1].contains(r#""protocolVersion":"2025-11-25""#));
    // rmcp keeps the version as the client wrote it this time, so the session is now
    // one of the newer protocol's: ping is gone.
    assert_eq!(state.peer_version(), Some("2026-07-28"));
    assert_eq!(state.client().unwrap().name, "other");
    assert_eq!(
        out[2],
        r#"{"jsonrpc":"2.0","id":5,"error":{"code":-32601,"message":"ping"}}"#
    );
}

#[test]
fn a_tool_call() {
    let ok = answer(r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"status"}}"#);
    assert_eq!(
        ok,
        r#"{"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{\"args\":{\"verbosity\":\"concise\"},\"caller\":null,\"client\":\"claude-code 2.1.332\",\"given\":{},\"tool\":\"status\"}"}],"structuredContent":{"args":{"verbosity":"concise"},"caller":null,"client":"claude-code 2.1.332","given":{},"tool":"status"},"isError":false}}"#
    );
    let null_args = answer(
        r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"status","arguments":null}}"#,
    );
    assert_eq!(null_args, ok);
    let unknown =
        answer(r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"nope"}}"#);
    assert_eq!(
        unknown,
        r#"{"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{\"error\":{\"code\":\"invalid_argument\",\"field\":\"tool\",\"message\":\"tool: no tool named \\\"nope\\\"; the tools are search, read, symbol, map, history, links, note_append, status\"}}"}],"structuredContent":{"error":{"code":"invalid_argument","field":"tool","message":"tool: no tool named \"nope\"; the tools are search, read, symbol, map, history, links, note_append, status"}},"isError":true}}"#
    );
    assert_eq!(tool_error(&answer(r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"Search","arguments":{"query":"q"}}}"#)).0, "tool");
    assert_eq!(
        tool_error(&answer(
            r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search","arguments":{}}}"#
        )),
        ("query".to_string(), "query: is required".to_string())
    );
    assert_eq!(tool_error(&answer(r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"read","arguments":{"anchor":"code://a","repo":"r"}}}"#)).0, "repo");
}

/// rmcp could not read the params as a call: the reference answers a failed call, not
/// "method not found".
#[test]
fn a_malformed_tools_call_is_an_invalid_argument_and_not_a_missing_method() {
    let rows = [
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"tools/call"}"#,
            "tool",
            "tool: a tools/call request needs params with a tool name",
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{}}"#,
            "tool",
            "tool: a tools/call request needs the name of a tool",
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":7}}"#,
            "tool",
            "tool: the tool name must be a string",
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search","arguments":[1]}}"#,
            "arguments",
            "arguments: arguments must be a JSON object of the tool's parameters",
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search","arguments":"x"}}"#,
            "arguments",
            "arguments: arguments must be a JSON object of the tool's parameters",
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search","inputResponses":3}}"#,
            "arguments",
            "arguments: the request could not be read as a tool call",
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search","requestState":3}}"#,
            "arguments",
            "arguments: the request could not be read as a tool call",
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search","name":"search"}}"#,
            "arguments",
            "arguments: the request could not be read as a tool call",
        ),
    ];
    for (line, field, message) in rows {
        let text = answer(line);
        assert_eq!(
            tool_error(&text),
            (field.to_string(), message.to_string()),
            "{line}"
        );
        // Printed through a map: keys sorted, and resultType under every version.
        assert!(
            text.starts_with(r#"{"jsonrpc":"2.0","id":1,"result":{"content":[{"text":"{\"error\""#),
            "{text}"
        );
        assert!(text.contains(r#""type":"text"}],"isError":true,"resultType":"complete","structuredContent":{"error":"#), "{text}");
    }
    let mut tools = stub();
    let state = opened(&mut tools);
    say(state, rows[0].0, &mut tools);
    assert_eq!(tools.calls, 0);
}

#[test]
fn a_tool_that_fails_is_an_error_body_not_a_protocol_error() {
    let mut tools = stub();
    tools.failing = Some("status".to_string());
    let state = opened(&mut tools);
    let (_, out, _) = say(
        state,
        r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"status"}}"#,
        &mut tools,
    );
    assert_eq!(
        out,
        [
            r#"{"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{\"error\":{\"candidates\":[\"b\",\"a\"],\"code\":\"not_found\",\"message\":\"no such thing\"}}"}],"structuredContent":{"error":{"candidates":["b","a"],"code":"not_found","message":"no such thing"}},"isError":true}}"#
        ]
    );
}

#[test]
fn the_caller_and_the_client_reach_the_tool() {
    let mut tools = stub();
    let caller = Caller::local(Chain::parse("person:alex > agent:claude-code").unwrap());
    let mut state = Session::new(server());
    let mut last = String::new();
    let with_client = r#"{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"status","_meta":{"io.modelcontextprotocol/clientInfo":{"name":" cursor ","version":""}}}}"#;
    let plain = r#"{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"status","arguments":{"verbosity":"detailed"}}}"#;
    for line in [INIT, with_client, plain] {
        let Ok(message) = decode(line.as_bytes()) else {
            panic!("{line}")
        };
        assert!(matches!(message, Incoming::Request(_)));
        let step = handle(state, message, Some(&caller), &mut tools);
        state = step.state;
        last = step.out[0].to_json();
    }
    let body = j(&last);
    let content = body
        .get("result")
        .unwrap()
        .get("structuredContent")
        .unwrap();
    assert_eq!(
        content.get("caller"),
        Some(&Value::from("person:alex > agent:claude-code"))
    );
    assert_eq!(
        content.get("client"),
        Some(&Value::from("cursor")),
        "the request's own clientInfo stays for the session"
    );
    assert_eq!(
        content.get("given"),
        Some(&j(r#"{"verbosity":"detailed"}"#))
    );
    assert_eq!(
        ClientInfo {
            name: " ".to_string(),
            version: String::new()
        }
        .harness(),
        None
    );
}

#[test]
fn a_long_error_is_cut_to_fit_an_answer() {
    let error = crate::error::ToolError::invalid(&"f".repeat(300_000), &"é".repeat(5000));
    let body = error.to_json();
    let text = exo_json::to_string(&body);
    assert!(text.len() < 16 * 1024, "{}", text.len());
    let message = body
        .get("error")
        .unwrap()
        .get("message")
        .unwrap()
        .as_str()
        .unwrap();
    assert!(message.ends_with("..."));
    assert_eq!(message.len(), 4096 + 3);
    let many = Value::Array(
        (0..40_000u32)
            .map(|i| Value::from(format!("candidate-{i}")))
            .collect(),
    );
    let listed = crate::error::ToolError::new("ambiguous", "which")
        .with("candidates", many)
        .to_json();
    let size = exo_json::to_string(&listed).len();
    assert!(size <= 256 * 1024 && size > 250 * 1024, "{size}");
}
