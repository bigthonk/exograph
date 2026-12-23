//! The compatibility suite: what the original Rust implementation did, recorded in
//! `fixtures/compat/` at the repository's root, against what a binary does now. The
//! original is not needed. `fixtures/compat/README.md` describes the fixtures, and this
//! crate's program records them. The tests that play them are `tests/reference.rs` of
//! `exo_cli` and `exograph`.
//!
//! Only cargo builds this crate, as it does every integration test: it starts programs.

mod normal;
pub mod play;
mod wire;

use std::path::{Path, PathBuf};

use exo_json::Value;
use play::{items, text};

/// Where the fixtures are.
pub fn fixtures() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../fixtures/compat")
}

/// Reads a JSON file of the suite. One that is missing is a failure, never a skip.
pub fn load(name: &str) -> Value {
    let path = fixtures().join(name);
    let bytes = std::fs::read(&path).unwrap_or_else(|e| {
        panic!(
            "the compatibility fixture {} cannot be read: {e}",
            path.display()
        )
    });
    exo_json::parse_bytes(&bytes)
        .unwrap_or_else(|e| panic!("{} is not JSON: {e:?}", path.display()))
}

/// The groups `manifest.json` lists, and for each the number of things it expects.
pub fn manifest() -> Vec<(String, i64)> {
    let manifest = load("manifest.json");
    let groups = manifest["groups"]
        .as_object()
        .expect("manifest.json has groups");
    groups
        .iter()
        .map(|(name, n)| (name.to_string(), n.as_i64().expect("a number")))
        .collect()
}

/// Every place of a fixture that expects something, as JSON pointers.
pub fn expecting(fixture: &Value) -> Vec<String> {
    let mut found = Vec::new();
    for (s, scenario) in items(fixture, "scenarios").iter().enumerate() {
        for (n, step) in items(scenario, "steps").iter().enumerate() {
            let at = format!("/scenarios/{s}/steps/{n}");
            for part in ["send", "requests"] {
                for (m, node) in items(step, part).iter().enumerate() {
                    if node.get("expect").is_some() {
                        found.push(format!("{at}/{part}/{m}"));
                    }
                }
            }
            if step.get("expect").is_some() {
                found.push(at);
            }
        }
    }
    found
}

/// What a step of each kind may hold beside what it is, and the same for what is sent in
/// one. A name that is not here is a slip that would leave something unplayed.
const STEPS: &[(&str, &[&str])] = &[
    ("run", &["save"]),
    ("stdio", &["open", "send"]),
    ("http", &["headers", "requests", "stop"]),
    ("ui", &["headers", "requests", "stop"]),
    ("files", &[]),
    ("git", &["in"]),
    ("file", &["text", "runs"]),
    ("dir", &[]),
    ("remove", &[]),
    ("upstream", &["at"]),
    ("hold", &[]),
    ("wait", &[]),
];
const MESSAGES: &[(&str, &[&str])] = &[
    ("line", &["times", "answers"]),
    ("call", &["args", "pages"]),
];
const REQUESTS: &[(&str, &[&str])] = &[
    ("call", &["args", "pages", "headers"]),
    (
        "",
        &[
            "method",
            "path",
            "headers",
            "body",
            "body_times",
            "times",
            "until",
            "save",
        ],
    ),
];

/// Fails unless a fixture has scenarios, each of them steps, and each step only what
/// [`play`] knows: what is misspelt would be passed over, and compared with nothing.
pub fn validate(fixture: &Value, group: &str) {
    let list = |value: &Value, key: &str, at: &str| {
        let items = value.get(key).and_then(Value::as_array);
        assert!(
            items.is_some_and(|items| !items.is_empty()),
            "{group}.json{at} has no {key}"
        );
    };
    let known = |node: &Value, kinds: &[(&str, &[&str])], at: &str| {
        let node = node
            .as_object()
            .unwrap_or_else(|| panic!("{group}.json{at} is no object"));
        let (kind, others) = kinds
            .iter()
            .find(|(kind, _)| kind.is_empty() || node.contains_key(kind))
            .unwrap_or_else(|| panic!("{group}.json{at} is of no known kind"));
        for key in node.keys() {
            assert!(
                key == *kind || others.contains(&key) || matches!(key, "expect" | "differs"),
                "{group}.json{at}: {key:?} means nothing there"
            );
        }
    };
    known(fixture, &[("scenarios", &["about"])], "");
    list(fixture, "scenarios", "");
    for (s, scenario) in items(fixture, "scenarios").iter().enumerate() {
        let at = format!("/scenarios/{s}");
        known(
            scenario,
            &[("name", &["steps", "user", "root", "git"])],
            &at,
        );
        list(scenario, "steps", &at);
        for (n, step) in items(scenario, "steps").iter().enumerate() {
            let at = format!("{at}/steps/{n}");
            known(step, STEPS, &at);
            for (part, kinds) in [("send", MESSAGES), ("requests", REQUESTS)] {
                if step.get(part).is_some() {
                    list(step, part, &at);
                }
                for (m, node) in items(step, part).iter().enumerate() {
                    known(node, kinds, &format!("{at}/{part}/{m}"));
                }
            }
        }
    }
}

/// Which implementation a binary is.
#[derive(Clone, Copy, PartialEq)]
pub enum Program {
    /// Expected to do what the fixtures record, everywhere.
    Original,
    /// Expected to do the same, but where a fixture marks a difference (`differs`).
    Rewrite,
}

/// Plays every scenario of `group` with `binary` and says where it does something else
/// than the fixture expects; empty when it does not.
pub fn compare(binary: &Path, program: Program, group: &str) -> Vec<String> {
    let fixture = load(&format!("{group}.json"));
    validate(&fixture, group);
    let differences = load("differences.json");
    let mut wrong = Vec::new();
    let places = expecting(&fixture);
    let listed = manifest()
        .into_iter()
        .find(|(name, _)| name == group)
        .map(|(_, n)| n);
    if places.is_empty() || listed != Some(places.len() as i64) {
        wrong.push(format!(
            "{group}.json expects {} things and manifest.json says {listed:?}",
            places.len()
        ));
    }
    let mut seen = Vec::new();
    for (n, scenario) in items(&fixture, "scenarios").iter().enumerate() {
        seen.extend(play::play(
            binary,
            &fixtures().join("inputs"),
            scenario,
            &format!("/scenarios/{n}"),
        ));
    }
    for (at, _) in &seen {
        if !places.contains(at) {
            wrong.push(format!(
                "{}: nothing is recorded for it",
                describe(&fixture, group, at)
            ));
        }
    }
    for at in &places {
        let node = fixture.pointer(at).expect("it was just found");
        let place = || describe(&fixture, group, at);
        let marked = node.get("differs").filter(|_| program == Program::Rewrite);
        let found = seen.iter().find(|(a, _)| a == at).map(|(_, v)| v);
        let Some(found) = found else {
            if program == Program::Original || !server_is_marked(&fixture, at) {
                wrong.push(format!("{}: nothing was seen", place()));
            }
            continue;
        };
        let Some(marked) = marked else {
            if let Some(how) = first_difference(&node["expect"], found, "") {
                wrong.push(format!("{}: {how}", place()));
            }
            continue;
        };
        let why = text(marked, "why").unwrap_or("");
        if differences["differences"].get(why).is_none() {
            wrong.push(format!("{}: differences.json has no {why:?}", place()));
        }
        if first_difference(&node["expect"], found, "").is_none() {
            wrong.push(format!(
                "{}: marked {why:?}, but it does what the original did: take the mark away",
                place()
            ));
        } else if let Some(how) = first_difference(&marked["rewrite"], found, "") {
            wrong.push(format!(
                "{}: not the difference recorded for {why:?}: {how}",
                place()
            ));
        }
    }
    wrong
}

/// Fails, with the first places, when [`compare`] finds any.
pub fn check(binary: &Path, group: &str) {
    let wrong = compare(binary, Program::Rewrite, group);
    let shown = wrong
        .iter()
        .take(20)
        .map(String::as_str)
        .collect::<Vec<_>>()
        .join("\n");
    assert!(
        wrong.is_empty(),
        "{} places of {group}.json differ:\n{shown}",
        wrong.len()
    );
}

/// Whether the requests at `at` belong to a server that is marked as not starting.
fn server_is_marked(fixture: &Value, at: &str) -> bool {
    let step = at
        .rsplit_once("/requests/")
        .and_then(|(step, _)| fixture.pointer(step));
    step.is_some_and(|s| {
        s.pointer("/differs/rewrite")
            .is_some_and(|r| r.get("serves").is_none())
    })
}

/// A place in words: the scenario's name, and what is sent there.
pub fn describe(fixture: &Value, group: &str, at: &str) -> String {
    let scenario = at
        .split('/')
        .nth(2)
        .and_then(|n| fixture.pointer(&format!("/scenarios/{n}/name")));
    let mut node = fixture.pointer(at).cloned().unwrap_or(Value::Null);
    if let Some(map) = node.as_object_mut() {
        for key in ["expect", "differs", "send", "requests"] {
            map.remove(key);
        }
    }
    format!(
        "{group}{at} ({}) {}",
        scenario.and_then(Value::as_str).unwrap_or("?"),
        clip(&node)
    )
}

/// Where two values first differ, or `None`. Objects are compared key by key, in order:
/// the order of keys is part of an answer.
fn first_difference(expected: &Value, found: &Value, at: &str) -> Option<String> {
    let inside = match (expected, found) {
        (Value::Array(a), Value::Array(b)) => a
            .iter()
            .zip(b)
            .enumerate()
            .find_map(|(n, (x, y))| first_difference(x, y, &format!("{at}/{n}"))),
        (Value::Object(a), Value::Object(b)) if a.keys().eq(b.keys()) => a
            .iter()
            .zip(b.iter())
            .find_map(|((k, x), (_, y))| first_difference(x, y, &format!("{at}/{k}"))),
        _ => None,
    };
    if inside.is_some() {
        return inside;
    }
    let same = exo_json::to_string(expected) == exo_json::to_string(found);
    (!same).then(|| {
        format!(
            "at {at:?}\n    expected {}\n    found    {}",
            clip(expected),
            clip(found)
        )
    })
}

fn clip(value: &Value) -> String {
    let text = exo_json::to_string(value);
    match text.char_indices().nth(600) {
        Some((end, _)) => format!("{}...", &text[..end]),
        None => text,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn refused(text: &str) -> bool {
        let fixture = exo_json::parse(text).expect("JSON");
        std::panic::catch_unwind(|| validate(&fixture, "g")).is_err()
    }

    #[test]
    fn a_fixture_that_would_play_nothing_is_refused() {
        assert!(!refused(
            r#"{"scenarios":[{"name":"a","steps":[{"run":["x"]},{"stdio":[],"send":[{"call":"read","args":{}}]}]}]}"#
        ));
        for wrong in [
            r#"{"scenario":[{"name":"a","steps":[{"run":["x"]}]}]}"#,
            r#"{"scenarios":[]}"#,
            r#"{"scenarios":{"name":"a"}}"#,
            r#"{"scenarios":[{"name":"a","steps":[]}]}"#,
            r#"{"scenarios":[{"name":"a","step":[{"run":["x"]}]}]}"#,
            r#"{"scenarios":[{"name":"a","steps":[{"runs":["x"]}]}]}"#,
            r#"{"scenarios":[{"name":"a","steps":[{"stdio":[],"sends":[{"line":"x"}]}]}]}"#,
            r#"{"scenarios":[{"name":"a","steps":[{"stdio":[],"send":[]}]}]}"#,
            r#"{"scenarios":[{"name":"a","steps":[{"stdio":[],"send":[{"line":"x","time":2}]}]}]}"#,
        ] {
            assert!(refused(wrong), "{wrong}");
        }
    }
}
