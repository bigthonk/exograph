//! The reference's unit tests of `src/mcp/schema.rs`, ported.

use exo_json::Value;

use super::j;
use crate::schema::{Catalog, inline_refs, served};

fn empty() -> Catalog {
    Catalog::from_json(r#"{"$defs":{},"tools":{}}"#, &[]).unwrap()
}

fn ok(schema: &str, value: &str) -> Value {
    match empty().validate(&j(schema), &j(value)) {
        Ok(value) => value,
        Err(e) => panic!("{schema} refused {value}: {}", e.message),
    }
}

fn err(schema: &str, value: &str) -> (String, String) {
    match empty().validate(&j(schema), &j(value)) {
        Ok(_) => panic!("{schema} accepted {value}"),
        Err(e) => {
            if schema.starts_with('{') && !schema.contains("tuple") {
                assert_eq!(e.code, "invalid_argument", "{}", e.message);
            }
            (e.field().unwrap_or("").to_string(), e.message.clone())
        }
    }
}

fn lint(schema: &str) -> bool {
    empty().lint(&j(schema), "x").is_ok()
}

#[test]
fn served_schemas_drop_only_validation_keywords() {
    let schema = j(
        r#"{"type":"object","additionalProperties":false,"minProperties":1,"required":["q"],
        "properties":{"q":{"type":"string","minLength":1,"maxLength":9,"description":"d"},
                      "n":{"type":"array","minItems":1,"maxItems":3,"uniqueItems":true,
                           "items":{"type":"string","minLength":2,"pattern":"^a"}},
                      "o":{"type":"object","additionalProperties":true,"minProperties":2}}}"#,
    );
    assert_eq!(
        served(&schema),
        j(r#"{"type":"object","required":["q"],
        "properties":{"q":{"type":"string","maxLength":9,"description":"d"},
                      "n":{"type":"array","maxItems":3,"items":{"type":"string","minLength":2,"pattern":"^a"}},
                      "o":{"type":"object","additionalProperties":true,"minProperties":2}}}"#)
    );
    // A property may be called like a keyword.
    let named = j(r#"{"type":"object","properties":{"minLength":{"type":"integer"}}}"#);
    assert_eq!(served(&named), named);
}

#[test]
fn inlining_rejects_what_it_cannot_resolve() {
    let defs = j(
        r##"{"A":{"$ref":"#/$defs/B"},"B":{"$ref":"#/$defs/A"},"C":{"type":"string","description":"c"}}"##,
    );
    let defs = defs.as_object().unwrap();
    assert!(inline_refs(&j(r##"{"$ref":"#/$defs/A"}"##), defs, 0).is_err());
    assert!(inline_refs(&j(r##"{"$ref":"#/$defs/Missing"}"##), defs, 0).is_err());
    assert!(inline_refs(&j(r##"{"$ref":"other.json#/x"}"##), defs, 0).is_err());
    assert!(inline_refs(&j(r##"{"$ref":7}"##), defs, 0).is_err());
    // A key beside the reference wins over the definition's.
    assert_eq!(
        inline_refs(
            &j(r##"{"a":[{"$ref":"#/$defs/C","description":"mine"}]}"##),
            defs,
            0
        )
        .unwrap(),
        j(r#"{"a":[{"type":"string","description":"mine"}]}"#)
    );
}

#[test]
fn the_contract_file_uses_only_supported_keywords() {
    assert!(!lint(r#"{"type":"string","format":"date"}"#));
    assert!(!lint(r#"{"oneOf":[]}"#));
    assert!(!lint(r#"{"type":["string","null"]}"#));
    assert!(!lint(r#"{"type":"string","pattern":"("}"#));
    assert!(!lint(r#"{"type":"integer","default":"three"}"#));
    assert!(!lint(r#"{"type":"object","properties":{"a":{"const":1}}}"#));
    assert!(!lint(r#"{"type":"array","items":{"if":{}}}"#));
    assert!(!lint(r#"{"type":"object","additionalProperties":{}}"#));
    assert!(!lint("[]"));
    assert!(lint(
        r#"{"type":"integer","minimum":1,"default":3,"description":"d"}"#
    ));
}

#[test]
fn types() {
    let s = r#"{"type":"string"}"#;
    assert_eq!(ok(s, r#""a""#), j(r#""a""#));
    assert_eq!(err(s, "1").1, "arguments: must be a string");
    err(s, "null");

    let b = r#"{"type":"boolean"}"#;
    assert_eq!(ok(b, "false"), Value::Bool(false));
    assert_eq!(err(b, r#""false""#).1, "arguments: must be true or false");
    err(b, "0");

    let n = r#"{"type":"number","minimum":0.5,"maximum":2}"#;
    assert_eq!(ok(n, "1.5"), j("1.5"));
    assert_eq!(err(n, "0.25").1, "arguments: must be at least 0.5");
    assert_eq!(err(n, "3").1, "arguments: must be at most 2");
    assert_eq!(err(n, r#""1""#).1, "arguments: must be a number");

    let a = r#"{"type":"array"}"#;
    assert_eq!(ok(a, r#"[1,"x"]"#), j(r#"[1,"x"]"#));
    assert_eq!(err(a, "{}").1, "arguments: must be an array");

    let o = r#"{"type":"object"}"#;
    assert_eq!(ok(o, r#"{"k":1}"#), j(r#"{"k":1}"#));
    assert_eq!(err(o, "[]").1, "arguments: must be an object");

    err(r#"{"type":"tuple"}"#, "1");
    err(r#""string""#, "1");
    assert_eq!(ok("{}", "[1]"), j("[1]"));
}

#[test]
fn integers() {
    let s = r#"{"type":"integer","minimum":1,"maximum":200}"#;
    assert_eq!(ok(s, "20"), j("20"));
    let whole = ok(s, "20.0");
    assert_eq!(exo_json::to_string(&whole), "20");
    assert!(whole.as_u64().is_some());
    assert_eq!(err(s, "0").1, "arguments: must be at least 1");
    assert_eq!(err(s, "201").1, "arguments: must be at most 200");
    assert_eq!(err(s, "-5").1, "arguments: must be at least 1");
    assert_eq!(
        err(s, "1.5").1,
        "arguments: must be a whole number in range"
    );
    assert_eq!(err(s, r#""3""#).1, "arguments: must be an integer");
    err(s, "true");
    err(s, "null");

    let open = r#"{"type":"integer","minimum":1}"#;
    assert_eq!(
        exo_json::to_string(&ok(open, "9007199254740992")),
        "9007199254740992"
    );
    assert_eq!(
        exo_json::to_string(&ok(open, "9007199254740992.0")),
        "9007199254740992"
    );
    err(open, "18446744073709551615");
    err(open, "1e300");
    err(open, "9007199254740994.0");
    ok(r#"{"type":"integer"}"#, "-3");
    assert_eq!(
        exo_json::to_string(&ok(r#"{"type":"integer"}"#, "-0.0")),
        "0"
    );
}

#[test]
fn strings() {
    let s = r#"{"type":"string","minLength":1,"maxLength":3}"#;
    ok(s, r#""abc""#);
    assert_eq!(err(s, r#""""#).1, "arguments: must not be empty");
    assert_eq!(
        err(s, r#""abcd""#).1,
        "arguments: must be at most 3 characters long, and is 4"
    );
    ok(s, r#""ééé""#);
    err(s, r#""éééé""#);
    let two = r#"{"type":"string","minLength":2}"#;
    assert_eq!(
        err(two, r#""a""#).1,
        "arguments: must be at least 2 characters long"
    );

    let p = r#"{"type":"string","pattern":"^[0-9a-f]{8}$"}"#;
    ok(p, r#""015ee0e9""#);
    assert_eq!(
        err(p, r#""015EE0E9""#).1,
        "arguments: must match the pattern ^[0-9a-f]{8}$"
    );
    err(p, r#""015ee0e9\n""#);
    err(p, r#""015ee0e""#);
    let md = r#"{"type":"string","pattern":"\\.md$"}"#;
    ok(md, r#""projects/pricing.md""#);
    err(md, r#""projects/pricing.md.bak""#);

    let e = r#"{"type":"string","enum":["concise","detailed"]}"#;
    ok(e, r#""detailed""#);
    assert_eq!(
        err(e, r#""verbose""#).1,
        "arguments: must be one of \"concise\", \"detailed\""
    );
}

#[test]
fn arrays() {
    let s = r#"{"type":"array","minItems":1,"maxItems":3,"uniqueItems":true,"items":{"type":"string","minLength":1}}"#;
    assert_eq!(ok(s, r#"["a","b"]"#), j(r#"["a","b"]"#));
    assert_eq!(err(s, "[]").1, "arguments: must have at least 1 item(s)");
    assert_eq!(
        err(s, r#"["a","b","c","d"]"#).1,
        "arguments: must have at most 3 item(s), and has 4"
    );
    assert_eq!(
        err(s, r#"["a","b","a"]"#).1,
        "arguments: must not repeat an item: \"a\""
    );
    assert_eq!(
        err(s, r#"["c","b","b"]"#).1,
        "arguments: must not repeat an item: \"b\""
    );
    let wrapped = format!(r#"{{"type":"object","properties":{{"repo":{s}}}}}"#);
    let (field, message) = err(&wrapped, r#"{"repo":["a",""]}"#);
    assert_eq!(field, "repo[1]");
    assert_eq!(message, "repo[1]: must not be empty");

    let objects = r#"{"type":"array","uniqueItems":true,"items":{"type":"object"}}"#;
    err(objects, r#"[{"a":1,"b":2},{"b":2,"a":1}]"#);
    let ints = r#"{"type":"array","items":{"type":"integer","minimum":1}}"#;
    assert_eq!(exo_json::to_string(&ok(ints, "[1.0,2]")), "[1,2]");
    let lines = format!(r#"{{"type":"object","properties":{{"lines":{ints}}}}}"#);
    assert_eq!(err(&lines, r#"{"lines":[3,0]}"#).0, "lines[1]");
}

const QUERY: &str = r#"{
    "type":"object","additionalProperties":false,"required":["query"],"minProperties":1,
    "properties":{
        "query":{"type":"string","minLength":1},
        "limit":{"type":"integer","minimum":1,"default":20},
        "scope":{"type":"array","items":{"type":"string"},"default":["code","notes"]},
        "author":{"type":"object","additionalProperties":false,"minProperties":1,
                  "properties":{"kind":{"type":"string","enum":["human","ai"]},
                                "exact":{"type":"boolean","default":false}}}
    }}"#;

#[test]
fn objects() {
    let s = QUERY;
    assert_eq!(
        ok(s, r#"{"query":"x","author":{"kind":"ai"}}"#),
        j(
            r#"{"query":"x","limit":20,"scope":["code","notes"],"author":{"kind":"ai","exact":false}}"#
        )
    );
    assert_eq!(
        ok(s, r#"{"query":"x","limit":5}"#).get("limit"),
        Some(&j("5"))
    );
    assert_eq!(
        err(s, "{}"),
        ("query".to_string(), "query: is required".to_string())
    );
    let (field, message) = err(s, r#"{"query":"x","limt":5}"#);
    assert_eq!(field, "limt");
    assert_eq!(
        message,
        "limt: is not a known parameter; the parameters are: author, limit, query, scope"
    );
    assert_eq!(
        err(s, r#"{"query":"x","author":{}}"#),
        (
            "author".to_string(),
            "author: must have at least 1 field(s)".to_string()
        )
    );
    assert_eq!(
        err(s, r#"{"query":"x","author":{"kind":"robot"}}"#).0,
        "author.kind"
    );
    assert_eq!(
        err(s, r#"{"query":"x","author":{"name":"x"}}"#).0,
        "author.name"
    );
    assert_eq!(err(s, r#""x""#).0, "arguments");
    assert_eq!(err(s, r#"{"query":5}"#).0, "query");
    assert_eq!(err(s, r#"{"query":"x","limit":null}"#).0, "limit");
    // The first violation does not depend on the order the caller wrote the keys in.
    assert_eq!(err(s, r#"{"query":"x","zz":1,"aa":2}"#).0, "aa");
    assert_eq!(err(s, r#"{"aa":2,"zz":1,"query":"x"}"#).0, "aa");
    // The answer's keys are sorted, as the reference's map sorts them.
    assert_eq!(
        exo_json::to_string(&ok(s, r#"{"query":"x","author":{"kind":"ai"}}"#)),
        r#"{"author":{"exact":false,"kind":"ai"},"limit":20,"query":"x","scope":["code","notes"]}"#
    );
    let open = r#"{"type":"object","properties":{"a":{"type":"integer"}}}"#;
    assert_eq!(
        ok(open, r#"{"a":1,"b":"kept"}"#),
        j(r#"{"a":1,"b":"kept"}"#)
    );
}

fn call(tool: &str, args: &str) -> Value {
    match Catalog::contract()
        .unwrap()
        .validate_arguments(tool, &j(args))
    {
        Ok(value) => value,
        Err(e) => panic!("{tool} {args}: {}", e.message),
    }
}

#[test]
fn every_tool_accepts_a_plain_call_and_gets_its_defaults() {
    assert_eq!(
        call("search", r#"{"query":"price"}"#),
        j(
            r#"{"query":"price","mode":"words","scope":["code","notes"],"case_sensitive":false,"limit":20,"verbosity":"concise"}"#
        )
    );
    assert_eq!(
        call("read", r#"{"note":"projects/pricing.md"}"#).get("max_lines"),
        Some(&j("400"))
    );
    assert_eq!(
        call("symbol", r#"{"op":"callers","name":"price"}"#).get("depth"),
        Some(&j("1"))
    );
    assert_eq!(
        call("map", "{}"),
        j(r#"{"node":"","budget_tokens":2000,"verbosity":"concise"}"#)
    );
    let history = call("history", r#"{"op":"log"}"#);
    assert!(
        history.get("first_parent").is_none(),
        "its default depends on op and path, so the tool sets it"
    );
    assert_eq!(history.get("mode"), Some(&j(r#""literal""#)));
    let links = call("links", r#"{"repo":"a/b/c"}"#);
    assert_eq!(links.get("direction"), Some(&j(r#""both""#)));
    assert_eq!(links.get("depth"), Some(&j("1")));
    let append = call(
        "note_append",
        r#"{"note":"a.md","relations":[{"type":"depends_on","target":"B"}]}"#,
    );
    assert_eq!(append.get("verbosity"), Some(&j(r#""concise""#)));
    assert!(append.get("observations").is_none(), "no default, no key");
    assert_eq!(call("status", "{}"), j(r#"{"verbosity":"concise"}"#));
    assert_eq!(
        Catalog::contract()
            .unwrap()
            .validate_arguments("nope", &j("{}"))
            .unwrap_err()
            .code,
        "internal"
    );
}

#[test]
fn the_real_schemas_name_the_offending_field() {
    let catalog = Catalog::contract().unwrap();
    for (tool, args, field) in [
        ("search", r#"{}"#, "query"),
        ("search", r#"{"query":""}"#, "query"),
        ("search", r#"{"query":"x","limit":0}"#, "limit"),
        ("search", r#"{"query":"x","limit":201}"#, "limit"),
        (
            "search",
            r#"{"query":"x","scope":["code","prs"]}"#,
            "scope[1]",
        ),
        (
            "search",
            r#"{"query":"x","scope":["code","code"]}"#,
            "scope",
        ),
        ("search", r#"{"query":"x","repo":[]}"#, "repo"),
        (
            "search",
            r#"{"query":"x","author":{"id":"xyz"}}"#,
            "author.id",
        ),
        ("search", r#"{"query":"x","verbosity":"full"}"#, "verbosity"),
        ("search", r#"{"query":"x","agent":"me"}"#, "agent"),
        ("read", r#"{"anchor":"github.com/a/b"}"#, "anchor"),
        ("read", r#"{"note":"a","lines":[1]}"#, "lines"),
        (
            "note_append",
            r#"{"note":"a.md","observations":[{"category":"fact","text":"t","sources":[{"type":"web","at":"x"}]}]}"#,
            "observations[0].provenance",
        ),
    ] {
        let e = catalog.validate_arguments(tool, &j(args)).unwrap_err();
        assert_eq!(e.code, "invalid_argument", "{tool} {args}");
        assert_eq!(e.field(), Some(field), "{tool} {args}: {}", e.message);
    }
}
