use exo_json::Value;

use super::j;
use crate::jsonrpc::{
    DecodeError, Incoming, Outgoing, RequestId, RpcError, decode, is_standard_method,
};

fn request(text: &str) -> crate::jsonrpc::Request {
    match decode(text.as_bytes()) {
        Ok(Incoming::Request(request)) => request,
        other => panic!("{text}: {other:?}"),
    }
}

#[derive(Debug, PartialEq)]
enum Kind {
    Request,
    Notification,
    Response,
    Error,
    Syntax,
    Shape,
    Ignored,
    ShapeThenMore,
}

fn kind(text: &str) -> Kind {
    match decode(text.as_bytes()) {
        Ok(Incoming::Request(_)) => Kind::Request,
        Ok(Incoming::Notification(_)) => Kind::Notification,
        Ok(Incoming::Response { .. }) => Kind::Response,
        Ok(Incoming::Error { .. }) => Kind::Error,
        Err(DecodeError::Syntax(_)) => Kind::Syntax,
        Err(DecodeError::Shape {
            ignorable: false, ..
        }) => Kind::Shape,
        Err(DecodeError::Shape {
            ignorable: true, ..
        }) => Kind::Ignored,
        Err(DecodeError::ShapeThenMore) => Kind::ShapeThenMore,
    }
}

/// What rmcp makes of each line; every row was a line sent to the reference binary.
#[test]
fn the_shape_of_a_message() {
    let rows: &[(&str, Kind)] = &[
        (r#"{"jsonrpc":"2.0","id":1,"method":"ping"}"#, Kind::Request),
        (
            r#"{"method":"ping","id":"a","jsonrpc":"2.0","extra":[1]}"#,
            Kind::Request,
        ),
        (r#"{"jsonrpc":"2.0","id":1,"method":""}"#, Kind::Request),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"ping","params":null}"#,
            Kind::Request,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"ping","params":{"_meta":null}}"#,
            Kind::Request,
        ),
        (
            r#"{"jsonrpc":"2.0","method":"notifications/initialized"}"#,
            Kind::Notification,
        ),
        (
            r#"{"jsonrpc":"2.0","method":"anything/at/all","params":{}}"#,
            Kind::Notification,
        ),
        (r#"{"jsonrpc":"2.0","id":1,"result":{}}"#, Kind::Response),
        (
            r#"{"jsonrpc":"2.0","id":"x","result":[1,2]}"#,
            Kind::Response,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":-1,"message":"m","data":[1]}}"#,
            Kind::Error,
        ),
        (
            r#"{"jsonrpc":"2.0","error":{"code":-1,"message":"m"}}"#,
            Kind::Error,
        ),
        (
            r#"{"jsonrpc":"2.0","id":null,"error":{"code":-1,"message":"m"}}"#,
            Kind::Error,
        ),
        // Not JSON.
        ("", Kind::Syntax),
        ("nope", Kind::Syntax),
        (r#"{"jsonrpc":"2.0","id":1,"method":"ping""#, Kind::Syntax),
        (
            r#"{"jsonrpc":"2.0","id":1e400,"method":"ping"}"#,
            Kind::Syntax,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"ping"} x"#,
            Kind::Syntax,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"ping"}{"jsonrpc":"2.0","id":2,"method":"ping"}"#,
            Kind::Syntax,
        ),
        // JSON, then more: rmcp judges the first value alone.
        (r#"{"a":1}x"#, Kind::ShapeThenMore),
        ("1 2", Kind::ShapeThenMore),
        ("truex", Kind::ShapeThenMore),
        (r#"{"method":"foo/bar"} x"#, Kind::ShapeThenMore),
        // JSON that is no message.
        ("{}", Kind::Shape),
        ("[]", Kind::Shape),
        ("null", Kind::Shape),
        ("7", Kind::Shape),
        (r#"[{"jsonrpc":"2.0","id":1,"method":"ping"}]"#, Kind::Shape),
        (r#"{"id":1,"method":"ping"}"#, Kind::Shape),
        (r#"{"jsonrpc":"1.0","id":1,"method":"ping"}"#, Kind::Shape),
        (r#"{"jsonrpc":2.0,"id":1,"method":"ping"}"#, Kind::Shape),
        (r#"{"jsonrpc":"2.0","id":1,"method":7}"#, Kind::Shape),
        (r#"{"jsonrpc":"2.0","id":1}"#, Kind::Shape),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"ping","params":[1]}"#,
            Kind::Shape,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"ping","params":"x"}"#,
            Kind::Shape,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"ping","params":{"_meta":3}}"#,
            Kind::Shape,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"ping","result":{}}"#,
            Kind::Shape,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"result":{},"error":{"code":1,"message":"m"}}"#,
            Kind::Shape,
        ),
        (r#"{"jsonrpc":"2.0","result":{}}"#, Kind::Shape),
        (
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":"x","message":"m"}}"#,
            Kind::Shape,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":1}}"#,
            Kind::Shape,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":2147483648,"message":"m"}}"#,
            Kind::Shape,
        ),
        (r#"{"jsonrpc":"2.0","id":1,"error":"x"}"#, Kind::Shape),
        (
            r#"{"jsonrpc":"2.0","id":true,"error":{"code":1,"message":"m"}}"#,
            Kind::Shape,
        ),
        // A key given twice.
        (
            r#"{"jsonrpc":"2.0","id":1,"id":1,"method":"ping"}"#,
            Kind::Shape,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"ping","method":"ping"}"#,
            Kind::Shape,
        ),
        (
            r#"{"jsonrpc":"2.0","jsonrpc":"2.0","id":1,"method":"ping"}"#,
            Kind::Shape,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"ping","params":{},"params":{}}"#,
            Kind::Shape,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"ping","params":{"_meta":{},"_meta":{}}}"#,
            Kind::Shape,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"result":1,"result":2}"#,
            Kind::Shape,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1,"method":"ping","x":1,"x":2}"#,
            Kind::Request,
        ),
        // rmcp drops what looks like a notification from outside MCP.
        (r#"{"jsonrpc":"1.0","method":"foo/bar"}"#, Kind::Ignored),
        (r#"{"method":"foo/bar"}"#, Kind::Ignored),
        (
            r#"{"jsonrpc":"2.0","method":"foo/bar","params":7}"#,
            Kind::Ignored,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1.5,"method":"notifications/unheard"}"#,
            Kind::Ignored,
        ),
        (
            r#"{"jsonrpc":"2.0","method":"notifications/initialized","params":7}"#,
            Kind::Shape,
        ),
        (
            r#"{"jsonrpc":"2.0","method":"ping","params":7}"#,
            Kind::Shape,
        ),
        (
            r#"{"jsonrpc":"2.0","id":1.5,"method":"foo/bar"}"#,
            Kind::Shape,
        ),
    ];
    for (text, expected) in rows {
        assert_eq!(&kind(text), expected, "{text}");
    }
}

#[test]
fn ids() {
    let id = |text: &str| RequestId::from_value(&j(text));
    assert_eq!(id("1"), Some(RequestId::Number(1)));
    assert_eq!(
        id("-9223372036854775808"),
        Some(RequestId::Number(i64::MIN))
    );
    assert_eq!(id("9223372036854775807"), Some(RequestId::Number(i64::MAX)));
    assert_eq!(id("1.0"), Some(RequestId::Number(1)));
    assert_eq!(id("1e2"), Some(RequestId::Number(100)));
    assert_eq!(id("-0"), Some(RequestId::Number(0)));
    assert_eq!(id("-0.0"), Some(RequestId::Number(0)));
    assert_eq!(
        id("9007199254740991.0"),
        Some(RequestId::Number(9_007_199_254_740_991))
    );
    assert_eq!(id(r#""""#), Some(RequestId::String(String::new())));
    assert_eq!(id(r#""1""#), Some(RequestId::String("1".to_string())));
    for refused in [
        "9223372036854775808",
        "18446744073709551615",
        "1.5",
        "9007199254740992.0",
        "1e30",
        "-1e30",
        "null",
        "true",
        "[1]",
        "{}",
    ] {
        assert_eq!(id(refused), None, "{refused}");
    }
    assert_eq!(RequestId::Number(-7).to_value(), j("-7"));
    assert_eq!(RequestId::String("a".to_string()).to_value(), j(r#""a""#));
    // The id of JSON that is no message, for the HTTP refusal.
    match decode(br#"{"jsonrpc":"1.0","id":"a","method":"ping"}"#) {
        Err(DecodeError::Shape { id, .. }) => {
            assert_eq!(id, Some(RequestId::String("a".to_string())))
        }
        other => panic!("{other:?}"),
    }
    match decode(br#"{"jsonrpc":"1.0","id":true,"method":"ping"}"#) {
        Err(DecodeError::Shape { id, .. }) => assert_eq!(id, None),
        other => panic!("{other:?}"),
    }
}

#[test]
fn params_meta_and_repeated_keys() {
    let got = request(
        r#" { "jsonrpc" : "2.0" , "id" : 1 , "method" : "tools/call" , "params" : { "name" : "a\"}" , "_meta" : { "k" : 1 } , "name" : "b" , "arguments" : { "name" : 1 , "name" : 2 } } } "#,
    );
    assert_eq!(got.method, "tools/call");
    assert_eq!(got.meta.get("k"), Some(&j("1")));
    let params = got.params.unwrap();
    assert!(!params.contains_key("_meta"));
    assert_eq!(params.get("name"), Some(&j(r#""b""#)));
    assert_eq!(got.repeated, ["name"], "only the keys of params itself");
    let plain = request(r#"{"jsonrpc":"2.0","id":1,"method":"ping"}"#);
    assert_eq!(plain.params, None);
    assert!(plain.meta.is_empty());
    assert!(plain.repeated.is_empty());
    // An escaped key is the key it spells.
    assert!(matches!(
        decode(br#"{"jsonrpc":"2.0","id":1,"\u0069d":2,"method":"ping"}"#),
        Err(DecodeError::Shape { .. })
    ));
    // A byte order mark and white space before the object do not hide a repeat.
    assert!(matches!(
        decode(b"\n\t {\"jsonrpc\":\"2.0\",\"id\":1,\"id\":2,\"method\":\"ping\"}"),
        Err(DecodeError::Shape { .. })
    ));
}

#[test]
fn what_the_server_writes() {
    let result = Outgoing::Result {
        id: RequestId::Number(7),
        result: j("{}"),
    };
    assert_eq!(result.to_json(), r#"{"jsonrpc":"2.0","id":7,"result":{}}"#);
    assert!(!result.is_error());
    assert_eq!(result.id(), Some(&RequestId::Number(7)));
    let error = Outgoing::error(Some(RequestId::String("a".to_string())), -32601, "nope");
    assert_eq!(
        error.to_json(),
        r#"{"jsonrpc":"2.0","id":"a","error":{"code":-32601,"message":"nope"}}"#
    );
    let no_id = Outgoing::error(None, -32600, "Invalid request");
    assert_eq!(
        no_id.to_json(),
        r#"{"jsonrpc":"2.0","error":{"code":-32600,"message":"Invalid request"}}"#
    );
    assert_eq!(no_id.id(), None);
    let with_data = Outgoing::Error {
        id: Some(RequestId::Number(1)),
        error: RpcError {
            code: -32022,
            message: "m".to_string(),
            data: Some(Value::from(vec![1u32, 2])),
        },
    };
    assert_eq!(
        with_data.to_json(),
        r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32022,"message":"m","data":[1,2]}}"#
    );
    assert_eq!(
        RpcError::method_not_found("a\"b").to_value(),
        j(r#"{"code":-32601,"message":"a\"b"}"#)
    );
}

#[test]
fn the_methods_of_mcp() {
    for method in [
        "initialize",
        "ping",
        "tools/list",
        "tools/call",
        "server/discover",
        "notifications/cancelled",
    ] {
        assert!(is_standard_method(method), "{method}");
    }
    for method in [
        "",
        "Ping",
        "tools/List",
        "foo/bar",
        "notifications/unheard",
        "tasks/get",
    ] {
        assert!(!is_standard_method(method), "{method}");
    }
}
