//! The rules of `src/mcp/rules.rs` and, with the schemas, everything the reference
//! binary said to the calls of `reference_cases`.

use exo_json::{Map, Value};

use super::reference_cases::{ACCEPTED, REFUSED};
use super::{answer, j, tool_error};
use crate::rules::{PATH_GLOB_MAX_SEGMENTS, check, path_glob_segments};

fn given(args: &str) -> Map {
    match j(args) {
        Value::Object(map) => map,
        _ => panic!("{args} is not an object"),
    }
}

fn refused(tool: &str, args: &str) -> (String, String) {
    match check(tool, &given(args)) {
        Ok(()) => panic!("{tool} {args} passed"),
        Err(e) => {
            assert_eq!(e.code, "invalid_argument");
            (e.field().unwrap_or("").to_string(), e.message.clone())
        }
    }
}

fn passes(tool: &str, args: &str) {
    if let Err(e) = check(tool, &given(args)) {
        panic!("{tool} {args}: {}", e.message);
    }
}

#[test]
fn tools_without_extra_rules() {
    for tool in ["map", "status", "search", "nothing"] {
        passes(tool, r#"{"anything":1,"op":"x"}"#);
    }
}

#[test]
fn a_path_glob_has_at_most_64_segments() {
    assert_eq!(path_glob_segments(""), 0);
    assert_eq!(path_glob_segments("a/b"), 2);
    assert_eq!(path_glob_segments("/a//./b/"), 2);
    let most = "a/".repeat(PATH_GLOB_MAX_SEGMENTS);
    let over = "a/".repeat(PATH_GLOB_MAX_SEGMENTS + 1);
    for tool in ["search", "symbol", "history"] {
        let base = if tool == "search" {
            r#""query":"q""#
        } else if tool == "symbol" {
            r#""op":"definition","name":"n""#
        } else {
            r#""op":"log""#
        };
        passes(tool, &format!(r#"{{{base},"path":"{most}"}}"#));
        let (field, message) = refused(tool, &format!(r#"{{{base},"path":"{over}"}}"#));
        assert_eq!(field, "path");
        assert_eq!(
            message,
            "path: a path glob has at most 64 segments, and this one has 65"
        );
    }
    passes(
        "search",
        &format!(r#"{{"query":"q","path":"{}a"}}"#, "./".repeat(500)),
    );
}

#[test]
fn read_takes_exactly_one_target() {
    passes("read", r#"{"anchor":"a"}"#);
    passes("read", r#"{"note":"n","vault":"v","lines":[1,1]}"#);
    passes(
        "read",
        r#"{"repo":"r","path":"p","symbol":"s","ref":"main"}"#,
    );
    passes("read", r#"{"repo":"r","commit":"abc1234","path":"p"}"#);
    assert_eq!(refused("read", "{}").0, "anchor|repo|note");
    assert_eq!(
        refused("read", r#"{"anchor":"a","repo":"r"}"#),
        (
            "repo".to_string(),
            "repo: anchor and repo are two targets; give exactly one".to_string()
        )
    );
    assert_eq!(
        refused("read", r#"{"repo":"r","note":"n","anchor":"a"}"#).1,
        "repo: anchor and repo are two targets; give exactly one"
    );
    assert_eq!(
        refused("read", r#"{"anchor":"a","vault":"v"}"#).1,
        "vault: applies to a note target only"
    );
    assert_eq!(refused("read", r#"{"repo":"r"}"#).0, "path|commit");
    assert_eq!(
        refused("read", r#"{"repo":"r","path":"p","lines":[2,1]}"#).1,
        "lines: the first line must not be after the last"
    );
    assert_eq!(
        refused("read", r#"{"repo":"r","path":"p","lines":[1,4294967296]}"#).1,
        "lines: line numbers must fit 32 bits"
    );
    passes("read", r#"{"repo":"r","path":"p","lines":[1,4294967295]}"#);
}

#[test]
fn symbol_needs_a_name_unless_it_outlines_a_file() {
    passes(
        "symbol",
        r#"{"op":"outline","repo":["a"],"path":"p","depth":1}"#,
    );
    passes("symbol", r#"{"op":"callers","name":"n","depth":3}"#);
    assert_eq!(
        refused("symbol", r#"{"op":"outline"}"#).1,
        "repo: op outline needs one repository id"
    );
    assert_eq!(
        refused("symbol", r#"{"op":"outline","repo":["a","b"]}"#).1,
        "repo: op outline reads one file: give exactly one repository id, without '*'"
    );
    assert_eq!(
        refused("symbol", r#"{"op":"outline","repo":["a/*"]}"#).0,
        "repo"
    );
    assert_eq!(
        refused("symbol", r#"{"op":"outline","repo":["a"]}"#).1,
        "path: op outline needs the path of one file"
    );
    assert_eq!(
        refused("symbol", r#"{"op":"definition"}"#).1,
        "name: is required unless op is outline"
    );
    assert_eq!(
        refused("symbol", r#"{"op":"definition","name":"n","depth":2}"#).1,
        "depth: applies to op callers and op callees only"
    );
}

#[test]
fn history_arguments_follow_the_op() {
    passes(
        "history",
        r#"{"op":"log","path":"p","symbol":"s","mode":"literal"}"#,
    );
    passes(
        "history",
        r#"{"op":"blame","repo":["a"],"path":"p","lines":[1,2]}"#,
    );
    passes("history", r#"{"op":"pickaxe","query":"q","mode":"regex"}"#);
    passes("history", r#"{"op":"activity","group_by":"author"}"#);
    assert_eq!(
        refused("history", r#"{"op":"blame","symbol":"s"}"#).1,
        "symbol: applies to op log only"
    );
    assert_eq!(
        refused("history", r#"{"op":"log","symbol":"s"}"#).1,
        "path: symbol is a qualified name inside path: give the path too"
    );
    assert_eq!(
        refused("history", r#"{"op":"blame"}"#).1,
        "repo: op blame needs one repository id"
    );
    assert_eq!(
        refused("history", r#"{"op":"blame","repo":["a"]}"#).1,
        "path: op blame needs the path of one file"
    );
    assert_eq!(
        refused("history", r#"{"op":"log","lines":[1,2]}"#).1,
        "lines: applies to op blame only"
    );
    assert_eq!(
        refused("history", r#"{"op":"pickaxe"}"#).1,
        "query: is required for op pickaxe"
    );
    assert_eq!(
        refused("history", r#"{"op":"log","query":"q"}"#).1,
        "query: applies to op pickaxe only"
    );
    assert_eq!(
        refused("history", r#"{"op":"log","mode":"regex"}"#).1,
        "mode: applies to op pickaxe only"
    );
    assert_eq!(
        refused("history", r#"{"op":"activity"}"#).1,
        "group_by: is required for op activity"
    );
    assert_eq!(
        refused("history", r#"{"op":"log","group_by":"author"}"#).1,
        "group_by: applies to op activity only"
    );
}

#[test]
fn links_take_exactly_one_subject() {
    passes("links", r#"{"repo":"r","path":"p","symbol":"s"}"#);
    passes("links", r#"{"note":"n","line_id":"x","vault":"v"}"#);
    assert_eq!(
        refused("links", "{}").1,
        "repo|note: give exactly one subject: repo, or note"
    );
    assert_eq!(
        refused("links", r#"{"repo":"r","note":"n"}"#).1,
        "note: repo and note are two subjects; give exactly one"
    );
    assert_eq!(
        refused("links", r#"{"repo":"r","line_id":"x"}"#).1,
        "line_id: applies to a note subject only"
    );
    assert_eq!(
        refused("links", r#"{"note":"n","path":"p"}"#).1,
        "path: applies to a repo subject only"
    );
}

#[test]
fn note_append_needs_a_line_and_a_title_only_when_creating() {
    passes(
        "note_append",
        r#"{"note":"n","observations":[{"effective_from":"a","effective_to":"b"}],"title":"t"}"#,
    );
    passes(
        "note_append",
        r#"{"note":"n","relations":[{}],"expected_checksum":"c"}"#,
    );
    assert_eq!(
        refused("note_append", r#"{"note":"n"}"#).1,
        "observations|relations: give at least one observation or relation"
    );
    assert_eq!(
        refused(
            "note_append",
            r#"{"note":"n","observations":[],"relations":[]}"#
        )
        .0,
        "observations|relations"
    );
    assert_eq!(
        refused(
            "note_append",
            r#"{"relations":[{}],"expected_checksum":"c","type":"t"}"#
        )
        .1,
        "type: is for creating a note; expected_checksum says the note already exists"
    );
    assert_eq!(
        refused(
            "note_append",
            r#"{"observations":[{},{"effective_to":"b"}]}"#
        ),
        (
            "observations[1].effective_to".to_string(),
            "observations[1].effective_to: needs effective_from".to_string()
        )
    );
}

/// Every refusal the reference binary gave, through the whole path of a call: the
/// name, the schema, then the rules.
#[test]
fn the_reference_binarys_refusals() {
    assert!(REFUSED.len() > 250);
    for (tool, args, field, message) in REFUSED {
        let line = format!(
            r#"{{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{{"name":{},"arguments":{args}}}}}"#,
            exo_json::to_string(&Value::from(*tool))
        );
        let (found_field, found_message) = tool_error(&answer(&line));
        assert_eq!(
            (found_field.as_str(), found_message.as_str()),
            (*field, *message),
            "{tool} {args}"
        );
    }
}

#[test]
fn what_the_reference_binary_let_through() {
    assert!(ACCEPTED.len() > 50);
    for (tool, args) in ACCEPTED {
        let line = format!(
            r#"{{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{{"name":"{tool}","arguments":{args}}}}}"#
        );
        let value = j(&answer(&line));
        let result = value.get("result").unwrap();
        assert_eq!(
            result.get("isError"),
            Some(&Value::Bool(false)),
            "{tool} {args}"
        );
        assert_eq!(
            result.get("structuredContent").unwrap().get("tool"),
            Some(&Value::from(*tool))
        );
    }
}
