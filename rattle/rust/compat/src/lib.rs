// The compatibility suite: what the original Rust implementation did, recorded in
// `fixtures/compat/` at the repository's root, against what a binary does now. The
// original is not needed. `fixtures/compat/README.md` describes the fixtures, and this
// crate's program records them. The tests that play them are `tests/reference.rs` of
// `exo_cli` and `exograph`.
//
// Only cargo builds this crate, as it does every integration test: it starts programs.
// The reference tests use include! on this file, which rules out inner doc comments.

mod normal;
pub mod play;
pub mod version;
mod wire;

use std::path::{Path, PathBuf};

use exo_json::Value;
use normal::sha256;
use play::{items, text};
use version::Change;

/// Where the fixtures are.
pub fn fixtures() -> PathBuf {
    // This file builds both in compat/ and as a test module of crates/{exo_cli,exograph}.
    let dir = Path::new(env!("CARGO_MANIFEST_DIR"));
    let root = if dir.ends_with("compat") {
        "../../.."
    } else {
        "../../../.."
    };
    dir.join(root).join("fixtures/compat")
}

/// Reads a JSON file of the suite. One that is missing is a failure, never a skip.
pub fn load(name: &str) -> Value {
    load_from(&fixtures(), name)
}

/// Reads a file of the suite as it is in `dir`.
pub fn load_from(dir: &Path, name: &str) -> Value {
    let path = dir.join(name);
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

/// Every place of a fixture that something is compared at, as JSON pointers: each step
/// that shows something, and each message and request.
pub fn places(fixture: &Value) -> Vec<String> {
    let mut found = Vec::new();
    for (s, scenario) in items(fixture, "scenarios").iter().enumerate() {
        for (n, step) in items(scenario, "steps").iter().enumerate() {
            let at = format!("/scenarios/{s}/steps/{n}");
            for part in ["send", "requests"] {
                for m in 0..items(step, part).len() {
                    found.push(format!("{at}/{part}/{m}"));
                }
            }
            if SHOWING.iter().any(|kind| step.get(kind).is_some()) {
                found.push(at);
            }
        }
    }
    found
}

/// The steps with something to compare.
const SHOWING: &[&str] = &["run", "stdio", "http", "ui", "files", "git"];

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
            let value = node.get(key).unwrap_or(&Value::Null);
            assert!(
                fits(key, value),
                "{group}.json{at}: {key:?} cannot be {value}"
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
        let shows = |step: &Value| SHOWING.iter().any(|kind| step.get(kind).is_some());
        assert!(
            items(scenario, "steps").iter().any(shows),
            "{group}.json{at} compares nothing"
        );
    }
}

/// Whether `value` is of the kind that `key` takes: a word where a list belongs would be
/// played as an empty list, and a call for no page would not be made.
fn fits(key: &str, value: &Value) -> bool {
    let words = || {
        value
            .as_array()
            .is_some_and(|w| w.iter().all(|w| w.as_str().is_some()))
    };
    match key {
        // The arguments of a step, or that a scenario has git.
        "git" => *value == Value::Bool(true) || words(),
        "hold" | "runs" => *value == Value::Bool(true),
        "open" => *value == Value::Bool(false),
        "run" | "stdio" | "http" | "ui" => words(),
        "send" | "requests" | "steps" | "scenarios" => value.as_array().is_some(),
        "text" => value.as_str().is_some() || words(),
        "times" | "pages" | "body_times" => value.as_i64().is_some_and(|n| n >= 1),
        "answers" | "wait" => value.as_i64().is_some_and(|n| n >= 0),
        "differs" => {
            // A mark about one program names the only one there is a name for. Of two
            // marks, the first is the rewrite's.
            let only = |mark: &Value| {
                mark.get("only")
                    .map(|only| only.as_str() == Some("skeleton"))
            };
            match value.as_array() {
                Some([both, skeleton]) => {
                    both.as_object().is_some()
                        && only(both).is_none()
                        && only(skeleton) == Some(true)
                }
                Some(_) => false,
                None => value.as_object().is_some() && only(value) != Some(false),
            }
        }
        "headers" | "save" | "args" => value.as_object().is_some(),
        "body" | "expect" => true,
        _ => value.as_str().is_some(),
    }
}

/// Which implementation a binary is.
#[derive(Clone, Copy, PartialEq)]
pub enum Program {
    /// Expected to do what the fixtures record, everywhere.
    Original,
    /// Expected to do the same, but where a fixture marks a difference (`differs`).
    Rewrite,
    /// The same rewrite with the built Inspector in place of the build instructions.
    Embedded,
    /// The rewrite as Rattle builds it, without the seams that only cargo's build fills:
    /// expected to do what the rewrite does, but where a mark is `"only": "skeleton"`.
    Skeleton,
}

impl Program {
    /// The version this program has to say it is. The original is the one recorded.
    fn version(self) -> &'static str {
        match self {
            Program::Original => version::RECORDED,
            _ => version::BUILT,
        }
    }

    /// The mark of a place that is about this program. The skeleton's own goes first.
    pub fn mark_in(self, node: &Value) -> Option<&Value> {
        let marks = marks(node);
        let common = marks.iter().find(|mark| mark.get("only").is_none());
        match self {
            Program::Original => None,
            Program::Rewrite | Program::Embedded => common,
            Program::Skeleton => marks
                .iter()
                .find(|mark| mark.get("only").is_some())
                .or(common),
        }
    }
}

/// The differences a mark is about: its `why`, and those of `also` that the same place
/// shows too.
pub fn reasons(mark: &Value) -> Vec<&str> {
    let mut ids = Vec::new();
    ids.extend(text(mark, "why"));
    for id in items(mark, "also") {
        ids.push(id.as_str().expect("the id of a difference"));
    }
    ids
}

/// The ids a mark gives that `differences` (`differences.json`) does not list. A mark
/// without `why` gives the empty id, which is never listed: a difference that nothing
/// explains is reported like one that names an unknown reason.
fn unlisted<'a>(mark: &'a Value, differences: &Value) -> Vec<&'a str> {
    let mut ids = vec![text(mark, "why").unwrap_or("")];
    for id in items(mark, "also") {
        ids.push(id.as_str().expect("the id of a difference"));
    }
    ids.retain(|id| differences["differences"].get(id).is_none());
    ids
}

/// Whether the mark says what the rewrite does by what it changes in what is recorded
/// (`after_usage`, `lines`, `after`), and not by a whole `rewrite`.
pub fn is_compact(mark: &Value) -> bool {
    COMPACT.iter().any(|key| mark.get(key).is_some())
}

/// What `differs` holds: one mark, or the rewrite's and then the skeleton's.
pub fn marks(node: &Value) -> &[Value] {
    match node.get("differs") {
        Some(Value::Array(marks)) => marks,
        Some(mark) => std::slice::from_ref(mark),
        None => &[],
    }
}

/// The keys of a mark that says what the rewrite does by what it changes in what is
/// recorded, where `rewrite` would repeat all the rest.
const COMPACT: [&str; 3] = ["after_usage", "lines", "after"];

/// A mark's complete expected output: its `rewrite`, or what is recorded with the
/// changes the mark names. The demo came after the freeze: `after_usage` and
/// `root_default` pin both of its changes to the help. `lines` holds pairs of a
/// recorded line and the rewrite's line in its place, wherever it stands; `after`
/// holds pairs of a recorded line and the lines the rewrite prints after it. Every
/// line a pair names has to be in what is recorded.
pub fn rewrite<'a>(original: &Value, mark: &'a Value) -> std::borrow::Cow<'a, Value> {
    if !is_compact(mark) {
        return std::borrow::Cow::Borrowed(&mark["rewrite"]);
    }
    assert!(mark.get("rewrite").is_none());
    let mut expected = original.clone();
    if let Some(extra) = mark.get("after_usage") {
        let lines = expected.get_mut("stdout").unwrap().as_array_mut().unwrap();
        assert_eq!(lines[2].as_str(), Some("Usage:"));
        let root = lines
            .iter_mut()
            .find(|line| {
                line.as_str()
                    .is_some_and(|s| s.starts_with("Without --root "))
            })
            .expect("default root in frozen help");
        *root = mark["root_default"].clone();
        lines.splice(3..3, extra.as_array().unwrap().iter().cloned());
    }
    for pair in items(mark, "lines") {
        let (recorded, now) = (&pair[0], &pair[1]);
        assert!(recorded.is_string() && now.is_string(), "{pair}");
        assert!(
            change_lines(&mut expected, recorded, std::slice::from_ref(now), false) > 0,
            "nothing recorded has the line {recorded}"
        );
    }
    for pair in items(mark, "after") {
        let recorded = &pair[0];
        let added = pair[1].as_array().expect("the lines to add");
        assert!(recorded.is_string() && !added.is_empty(), "{pair}");
        assert!(
            change_lines(&mut expected, recorded, added, true) > 0,
            "nothing recorded has the line {recorded}"
        );
    }
    std::borrow::Cow::Owned(expected)
}

/// Puts `lines` in the place of each `recorded` in a list of `value`, or after it when
/// it is to `stay`; how many times.
fn change_lines(value: &mut Value, recorded: &Value, lines: &[Value], stay: bool) -> usize {
    let mut changed = 0;
    match value {
        Value::Array(list) => {
            let mut n = 0;
            while n < list.len() {
                if list[n] == *recorded {
                    let from = if stay { n + 1 } else { n };
                    list.splice(from..n + 1, lines.iter().cloned());
                    n = from + lines.len();
                    changed += 1;
                } else {
                    changed += change_lines(&mut list[n], recorded, lines, stay);
                    n += 1;
                }
            }
        }
        Value::Object(map) => {
            for member in map.values_mut() {
                changed += change_lines(member, recorded, lines, stay);
            }
        }
        _ => {}
    }
    changed
}

/// Plays every scenario of `group` with `binary` and says where it does something else
/// than the fixture expects; empty when it does not. A rewrite has to be of the version
/// that this crate was built with ([`version`]).
pub fn compare(binary: &Path, program: Program, group: &str) -> Vec<String> {
    let mut fixture = load(&format!("{group}.json"));
    validate(&fixture, group);
    if matches!(group, "ui" | "ui-tools") && program == Program::Embedded {
        embedded_pages(&mut fixture);
    }
    let mut wrong = Vec::new();
    let places = places(&fixture);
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
    wrong.extend(judge(&fixture, program, program.version(), group, &seen));
    wrong
}

/// Where what was `seen` of a program of this `version` is not what `fixture` expects.
pub fn judge(
    fixture: &Value,
    program: Program,
    version: &str,
    group: &str,
    seen: &play::Seen,
) -> Vec<String> {
    let differences = load("differences.json");
    let change = Change::new(fixture, version);
    let mut wrong = Vec::new();
    for at in &places(fixture) {
        let node = fixture.pointer(at).expect("it was just found");
        let place = || describe(fixture, group, at);
        let Some(recorded) = node.get("expect") else {
            wrong.push(format!("{}: nothing is recorded for it", place()));
            continue;
        };
        let marked = program.mark_in(node);
        let found = seen.iter().find(|(a, _)| a == at).map(|(_, v)| v);
        let Some(found) = found else {
            if !server_is_marked(fixture, at, program) {
                wrong.push(format!("{}: nothing was seen", place()));
            }
            continue;
        };
        if play::broken(found) {
            wrong.push(format!("{}: {}", place(), clip(found)));
            continue;
        }
        let original = change.apply(node, recorded);
        let Some(marked) = marked else {
            if let Some(how) = first_difference(&original, found, "") {
                wrong.push(format!("{}: {how}", place()));
            }
            continue;
        };
        let why = text(marked, "why").unwrap_or("");
        for id in unlisted(marked, &differences) {
            wrong.push(format!("{}: differences.json has no {id:?}", place()));
        }
        if first_difference(&original, found, "").is_none() {
            wrong.push(format!(
                "{}: marked {why:?}, but it does what the original did: take the mark away",
                place()
            ));
            continue;
        }
        let expected = change.apply(node, &rewrite(recorded, marked));
        if let Some(how) = first_difference(&expected, found, "") {
            wrong.push(format!(
                "{}: not the difference recorded for {why:?}: {how}",
                place()
            ));
        }
    }
    wrong
}

/// The original was recorded without assets. For a build with assets, require
/// the exact built document, its entity tag, the page policy and the same
/// remaining headers. The local server no longer prints the missing-UI warning.
fn embedded_pages(fixture: &mut Value) {
    let dist = fixtures().join("../../ui/dist");
    let html = std::fs::read_to_string(dist.join("index.html")).expect("built Inspector page");
    let tag = exo_hash::sha256_hex_prefix(html.as_bytes(), 16);
    for at in places(fixture) {
        let node = fixture.pointer_mut(&at).unwrap();
        if node.get("ui").is_some() {
            let lines = node
                .pointer_mut("/expect/serves")
                .unwrap()
                .as_array_mut()
                .unwrap();
            assert!(
                lines[0]
                    .as_str()
                    .unwrap()
                    .starts_with("exograph: the web UI is not built")
            );
            lines.remove(0);
        }
        if node.pointer("/differs/why").and_then(Value::as_str) != Some("exograph/fallback") {
            continue;
        }
        let page = node.pointer_mut("/differs/rewrite").unwrap();
        *page.get_mut("body").unwrap() = Value::Array(html.split('\n').map(Value::from).collect());
        let headers = page.get_mut("headers").unwrap().as_array_mut().unwrap();
        headers[1] = Value::from(
            "content-security-policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
        );
        let cache = headers
            .iter()
            .position(|h| h.as_str() == Some("cache-control: no-cache"))
            .unwrap();
        headers.insert(cache, Value::from(format!("etag: \"{tag}\"")));
        if dist.join("index.html.gz").exists() {
            headers.insert(headers.len() - 1, Value::from("vary: Accept-Encoding"));
        }
    }
}

/// Fails, with the first places, when [`compare`] finds any.
pub fn check(binary: &Path, program: Program, group: &str) {
    let wrong = compare(binary, program, group);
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
fn server_is_marked(fixture: &Value, at: &str, program: Program) -> bool {
    let step = at
        .rsplit_once("/requests/")
        .and_then(|(step, _)| fixture.pointer(step));
    step.is_some_and(|s| {
        // It ended by itself; one that was stopped has answered first.
        program
            .mark_in(s)
            .and_then(|d| d.pointer("/rewrite/exit"))
            .and_then(Value::as_i64)
            .is_some_and(|exit| exit != 0)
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
    fn the_help_mark_pins_line_order_and_the_root_sentence() {
        let json = |s| exo_json::parse(s).unwrap();
        let original = json(r#"{"stdout":["header","","Usage:","init","Without --root ...",""]}"#);
        let expected =
            json(r#"{"stdout":["header","","Usage:","demo","details","init","default",""]}"#);
        let mark = json(r#"{"after_usage":["demo","details"],"root_default":"default"}"#);
        assert_eq!(*rewrite(&original, &mark), expected);
        for wrong in [
            r#"{"after_usage":["details","demo"],"root_default":"default"}"#,
            r#"{"after_usage":["demo","details"]}"#,
        ] {
            assert!(first_difference(&rewrite(&original, &json(wrong)), &expected, "").is_some());
        }
    }

    #[test]
    fn a_mark_changes_the_lines_it_names_and_no_other() {
        let json = |s| exo_json::parse(s).unwrap();
        let original =
            json(r#"{"exit":0,"a/":"","a/f":["one","two","two","three"],"g":"two","h":["two"]}"#);
        let mark = json(
            r#"{"why":"a/1","also":["a/2"],"lines":[["two","2"]],"after":[["one",["1a","1b"]]]}"#,
        );
        let expected = json(
            r#"{"exit":0,"a/":"","a/f":["one","1a","1b","2","2","three"],"g":"two","h":["2"]}"#,
        );
        assert_eq!(*rewrite(&original, &mark), expected);
        assert_eq!(reasons(&mark), ["a/1", "a/2"]);
        // A full mark is taken as it is.
        let full = json(r#"{"why":"a/1","rewrite":{"exit":1}}"#);
        assert_eq!(*rewrite(&original, &full), json(r#"{"exit":1}"#));
        assert_eq!(reasons(&full), ["a/1"]);
        assert!(is_compact(&mark) && !is_compact(&full));
        // Each id a mark gives has to be listed, and a mark that gives no `why` is
        // reported too, whatever else it holds.
        let listed = json(r#"{"differences":{"a/1":{}}}"#);
        assert_eq!(unlisted(&full, &listed), [""; 0]);
        assert_eq!(unlisted(&mark, &listed), ["a/2"]);
        for nameless in [r#"{"lines":[["two","2"]]}"#, r#"{"rewrite":{"exit":1}}"#] {
            assert_eq!(unlisted(&json(nameless), &listed), [""], "{nameless}");
        }
        let both = json(r#"{"also":["a/1","a/3"],"lines":[["two","2"]]}"#);
        assert_eq!(unlisted(&both, &listed), ["", "a/3"]);
        // A line that is not recorded, and a mark that is of both kinds.
        for wrong in [
            r#"{"lines":[["four","4"]]}"#,
            r#"{"after":[["four",["4"]]]}"#,
            r#"{"after":[["one",[]]]}"#,
            r#"{"lines":[["two","2"]],"rewrite":{"exit":1}}"#,
        ] {
            let mark = json(wrong);
            let made = std::panic::catch_unwind(|| rewrite(&original, &mark).into_owned());
            assert!(made.is_err(), "{wrong}");
        }
    }

    #[test]
    fn a_place_has_a_mark_for_each_program() {
        let node =
            |differs: &str| exo_json::parse(&format!(r#"{{"differs":{differs}}}"#)).expect("JSON");
        let why = |program: Program, differs: &str| {
            let node = node(differs);
            program
                .mark_in(&node)
                .and_then(|mark| text(mark, "why"))
                .map(str::to_string)
        };
        let (both, own) = (r#"{"why":"a/1"}"#, r#"{"why":"a/2","only":"skeleton"}"#);
        let two = format!("[{both},{own}]");
        for (differs, rewrite, skeleton) in [
            (both, Some("a/1"), Some("a/1")),
            (own, None, Some("a/2")),
            (&two, Some("a/1"), Some("a/2")),
        ] {
            assert_eq!(why(Program::Original, differs), None);
            assert_eq!(why(Program::Rewrite, differs).as_deref(), rewrite);
            assert_eq!(why(Program::Embedded, differs).as_deref(), rewrite);
            assert_eq!(why(Program::Skeleton, differs).as_deref(), skeleton);
            assert!(fits("differs", &node(differs)["differs"]));
        }
        for wrong in [
            format!("[{own},{both}]"),
            format!("[{both},{both}]"),
            format!("[{both}]"),
            "[]".to_string(),
        ] {
            assert!(!fits("differs", &node(&wrong)["differs"]), "{wrong}");
        }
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
            r#"{"scenarios":[{"name":"a","steps":[{"wait":0}]}]}"#,
            r#"{"scenarios":[{"name":"a","steps":[{"run":"x"}]}]}"#,
            r#"{"scenarios":[{"name":"a","steps":[{"stdio":[],"send":[{"call":"read","args":{},"pages":0}]}]}]}"#,
            r#"{"scenarios":[{"name":"a","steps":[{"run":["x"],"differs":{"why":"a/1","only":"rewrite"}}]}]}"#,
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
