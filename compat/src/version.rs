//! The one thing a release changes in what the fixtures record: the version. They were
//! recorded from the original at [`RECORDED`], and stay as they are. A build of another
//! version has to show its own in the fields that carry one, and in them alone:
//!
//! * `exograph --version`, all it prints;
//! * `server.version` in the answer of `status` and of the web UI's `/api/session`;
//! * `serverInfo.version` in the answers of MCP to `initialize` and `server/discover`;
//! * the name the web UI's own writes go under, `exograph-ui <version>`: `author.harness`
//!   of an answer, `client` of an event, and `harness` in the author's record on disk.
//!   An author's id is a hash of its record, so it is worked out anew (contract 7.5), and
//!   is another wherever the author is named: in the answer, the record and its name, the
//!   log of writes, and `(by:<name>@<id>` in a line of a note.
//!
//! What is expected is changed, never what was seen: a program that says another version
//! than its own, or the recorded one still, differs. `0.1.0` anywhere else, such as in a
//! note, a file or a tag, is text like any other.

use exo_json::Value;

use super::play::{items, text};
use super::{places, sha256};

/// What the original said when the fixtures were recorded.
pub const RECORDED: &str = "0.1.0";

/// What the programs of this workspace were built with.
pub const BUILT: &str = env!("CARGO_PKG_VERSION");

/// The web UI's name for itself, before its version.
const UI: &str = "exograph-ui ";

/// How far the name of a client is trusted that the client gave itself, as the web UI
/// does. One that is configured is the same at every version.
const REPORTED: &str = "client-reported";

/// Puts one version in the place of another.
pub struct Change {
    from: String,
    to: String,
    /// The ids of the web UI's authors, and what each becomes.
    ids: Vec<(String, String)>,
}

impl Change {
    /// From what is recorded in `fixture` to what a program of version `to` shows.
    pub fn new(fixture: &Value, to: &str) -> Change {
        let mut ids = Vec::new();
        for at in places(fixture) {
            let author = fixture
                .pointer(&at)
                .filter(|node| is_ui(node))
                .and_then(|node| node.pointer("/expect/json/author"));
            // An id that is not the hash of what is recorded stays.
            if let Some(author) = author
                && text(author, "harness") == Some(&format!("{UI}{RECORDED}"))
                && text(author, "harness_trust") == Some(REPORTED)
                && let Some(id) = text(author, "id")
                && author_id(author, RECORDED) == id
                && !ids.iter().any(|(known, _)| known == id)
            {
                ids.push((id.to_string(), author_id(author, to)));
            }
        }
        Change {
            from: RECORDED.to_string(),
            to: to.to_string(),
            ids,
        }
    }

    /// From what such a program shows to what would be recorded of it.
    pub fn back(&self) -> Change {
        let turned = |(from, to): &(String, String)| (to.clone(), from.clone());
        Change {
            from: self.to.clone(),
            to: self.from.clone(),
            ids: self.ids.iter().map(turned).collect(),
        }
    }

    /// What is at `node`, a place of the fixture, with the version changed in it. `value`
    /// is what the place expects, or what was seen there.
    pub fn apply(&self, node: &Value, value: &Value) -> Value {
        let mut value = value.clone();
        if self.from != self.to {
            walk(node, &mut value, &mut |field, said| match field {
                Field::Version => (said == self.from).then(|| self.to.clone()),
                Field::Author => {
                    let known = self.ids.iter().find(|(from, _)| from == said);
                    known.map(|(_, to)| to.clone())
                }
            });
        }
        value
    }
}

/// Every version that `value` says at `node`, in the fields that carry the program's own,
/// and in the record of any client that gave the web UI's name: which of them is the web
/// UI's cannot be told when it says a version of its own.
pub fn said(node: &Value, value: &Value) -> Vec<String> {
    let mut versions = Vec::new();
    walk(node, &mut value.clone(), &mut |field, said| {
        if let Field::Version = field {
            versions.push(said.to_string());
        }
        Some(said.to_string())
    });
    versions
}

/// Whether `value`, seen at `node`, holds a version where none is known to stand: the
/// recorded one or this one, more often than what is recorded there with the change.
/// However it is written, it would be kept as it is for every later version.
pub fn strays(change: &Change, node: &Value, value: &Value) -> bool {
    let recorded = &node["expect"];
    let more = |version: &str, value: &Value, than: &Value| {
        let count = |value: &Value| exo_json::to_string(value).matches(version).count();
        count(value) > count(than)
    };
    change.from != change.to
        && (more(&change.from, value, &change.apply(node, recorded))
            || more(&change.to, &change.back().apply(node, value), recorded))
}

/// Whether `node` is a request to the web UI's API, whose answers name the web UI.
fn is_ui(node: &Value) -> bool {
    text(node, "path").is_some_and(|path| path.starts_with("/api/"))
}

/// What a field holds.
#[derive(Clone, Copy)]
enum Field {
    /// The program's own version.
    Version,
    /// The id of an author, whoever it is.
    Author,
}

/// Is shown what a field holds, and says what to put there, if it is something else.
type See<'a> = &'a mut dyn FnMut(Field, &str) -> Option<String>;

/// Shows `see` every field of `value`, which is what the program showed at `node`.
fn walk(node: &Value, value: &mut Value, see: See) {
    if node.get("files").is_some() {
        files(value, see);
    } else if let [arg] = items(node, "run")
        && matches!(arg.as_str(), Some("--version" | "-V"))
    {
        // One line, and a list of lines when it ends in a line feed.
        let mut print = |line: &mut Value| visit(line, "exograph ", Field::Version, see);
        match value.get_mut("stdout") {
            Some(Value::Array(lines)) => lines.iter_mut().for_each(print),
            Some(line) => print(line),
            None => {}
        }
    } else if node.get("git").is_none() {
        shown(value, is_ui(node), see);
    }
}

/// What one step, message or request shows, or a list of them; `ui`, of the web UI's API.
fn shown(value: &mut Value, ui: bool, see: See) {
    match value {
        Value::String(_) => line(value, ui, see),
        Value::Array(list) => {
            list.iter_mut().for_each(|one| shown(one, ui, see));
            laid_out(list, ui, see);
        }
        Value::Object(map) => {
            for key in ["json", "answer"] {
                if let Some(body) = map.get_mut(key) {
                    answer(body, ui, see);
                }
            }
            for key in ["opened", "body", "line", "stdout"] {
                if let Some(lines) = map.get_mut(key) {
                    shown(lines, ui, see);
                }
            }
            if let Some(earlier) = map.get_mut("earlier").and_then(Value::as_array_mut) {
                for one in earlier {
                    if let Some(answer) = one.get_mut("answer") {
                        shown(answer, ui, see);
                    }
                }
            }
        }
        _ => {}
    }
}

/// JSON over several lines, with or without other text around it. The program prints none
/// that would be kept as text, so it is only looked at, and stays.
fn laid_out(lines: &[Value], ui: bool, see: See) {
    let lines: Vec<&str> = lines.iter().filter_map(Value::as_str).collect();
    let text = lines.join("\n");
    if let Some(start) = text.find('{')
        && let Some(end) = text.rfind('}')
        && let Some(json) = text.get(start..=end)
        && json.contains('\n')
    {
        line(&mut Value::from(json), ui, see);
    }
}

/// The body of an answer, of a tool or, with `ui`, of the web UI.
fn answer(body: &mut Value, ui: bool, see: See) {
    at(body, "/server/version", "", Field::Version, see);
    if !ui {
        return;
    }
    if let Some(author) = body.get("author") {
        if text(author, "harness_trust") == Some(REPORTED) {
            at(body, "/author/harness", UI, Field::Version, see);
        }
        at(body, "/author/id", "", Field::Author, see);
        // The lines that `note_append` wrote.
        each(body, "text", &mut |line| note_line(line, see));
    }
    each(body, "events", &mut |event| {
        at(event, "/client", UI, Field::Version, see);
    });
}

/// A line that is a message of MCP or an event of the web UI, on its own or as the data
/// of a stream, or an answer that is not all of what came. Any other line stays as it is.
fn line(value: &mut Value, ui: bool, see: See) {
    let Some(line) = value.as_str() else { return };
    let (data, json) = match line.strip_prefix("data: ") {
        Some(json) => ("data: ", json),
        None => ("", line),
    };
    // `"ms": 12` is seen as `"ms":{ms} 12`, which no program of ours prints.
    let mut parts = json.split("\"ms\":{ms}");
    let mut close = parts.next().unwrap_or("").to_string();
    for part in parts {
        let part = part.trim_start_matches(|c: char| c.is_whitespace() || c.is_ascii_digit());
        close.push_str("\"ms\":{ms}");
        close.push_str(part);
    }
    let as_printed = close == json;
    let json = close;
    // How long a call took is recorded as no JSON. What stands in for it is not in the line.
    let mut stand_in = "ms".to_string();
    while json.contains(&stand_in) {
        stand_in.push('_');
    }
    let ms = ["\"ms\":{ms}", &format!("\"ms\":\"{stand_in}\"")];
    let changed = within(&json.replace(ms[0], ms[1]), |message| {
        for info in [
            "/result/serverInfo/version",
            "/result/_meta/io.modelcontextprotocol~1serverInfo/version",
        ] {
            at(message, info, "", Field::Version, see);
        }
        if ui {
            at(message, "/client", UI, Field::Version, see);
        }
        answer(message, ui, see);
        if let Some(body) = message.pointer_mut("/result/structuredContent") {
            answer(body, ui, see);
            // The same body again, as text.
            if let Some(content) = message.pointer_mut("/result/content/0/text")
                && let Some(text) = content
                    .as_str()
                    .and_then(|text| within(text, |body| answer(body, ui, see)))
            {
                *content = Value::from(text);
            }
        }
    });
    if let Some(json) = changed.filter(|_| as_printed) {
        *value = Value::from(format!("{data}{}", json.replace(ms[1], ms[0])));
    }
}

/// A tree of files, which is in the order of their names.
fn files(tree: &mut Value, see: See) {
    let Value::Object(map) = tree else { return };
    let mut renamed = false;
    let mut entries = Vec::new();
    for (name, text) in map.iter() {
        let (mut name, mut text) = (name.to_string(), text.clone());
        let lines = text.as_array_mut().map_or(&mut [][..], |lines| lines);
        let (path, private) = match name.strip_suffix(" (private)") {
            Some(path) => (path, " (private)"),
            None => (name.as_str(), ""),
        };
        let (dir, file) = path.rsplit_once('/').unwrap_or(("", path));
        let within_dir = |dir: &str, last: &str| dir == last || dir.ends_with(&format!("/{last}"));
        if within_dir(dir, ".exograph/authors") {
            // A client's own name, in a record that this run made.
            let made = [&format!("harness_trust: {REPORTED}"), "created: {today}"]
                .iter()
                .all(|field| lines.iter().any(|line| line.as_str() == Some(field)));
            // Another client may give the web UI's name, but gets another id by it.
            if made
                && let Some(id) = file.strip_suffix(".md")
                && let Some(id) = see(Field::Author, id)
            {
                for line in lines {
                    visit(line, &format!("harness: {UI}"), Field::Version, see);
                    record_id(line, see);
                }
                name = format!("{dir}/{id}.md{private}");
                renamed = true;
            }
        } else if within_dir(dir, ".exograph/writes/{month}") && file.starts_with("{session") {
            // The log of a session of this run.
            for line in lines {
                let changed = line.as_str().and_then(|text| {
                    within(text, |write| {
                        at(write, "/author", "", Field::Author, see);
                        each(write, "lines", &mut |line| note_line(line, see));
                    })
                });
                if let Some(changed) = changed {
                    *line = Value::from(changed);
                }
            }
        } else if file.ends_with(".md") {
            lines.iter_mut().for_each(|line| note_line(line, see));
        }
        entries.push((name, text));
    }
    *map = exo_json::Map::from_entries(entries);
    if renamed {
        map.sort_keys();
    }
}

/// The id in an author's record, which is YAML: one that reads as a number, such as
/// `11689252` or `1234e567`, is in quotes.
fn record_id(line: &mut Value, see: See) {
    if let Some(id) = line.as_str().and_then(|line| line.strip_prefix("id: "))
        && let Some(id) = see(Field::Author, id.trim_matches('"'))
    {
        let quote = if id.parse::<f64>().is_ok() { "\"" } else { "" };
        *line = Value::from(format!("id: {quote}{id}{quote}"));
    }
}

/// The author of a line of a note that this run wrote: `(by:<name>@<id> {today})`.
fn note_line(line: &mut Value, see: See) {
    let Some(text) = line.as_str().filter(|text| text.starts_with("- [")) else {
        return;
    };
    if let Some((before, after)) = text.rsplit_once(" (by:")
        && let Some((by, rest)) = after.split_once(" {today})")
        && let Some((name, id)) = by.split_once('@')
        && let Some(id) = see(Field::Author, id)
    {
        *line = Value::from(format!("{before} (by:{name}@{id} {{today}}){rest}"));
    }
}

/// Shows what comes after `before` in a string that starts with it.
fn visit(value: &mut Value, before: &str, field: Field, see: See) {
    if let Some(said) = value.as_str().and_then(|text| text.strip_prefix(before))
        && let Some(new) = see(field, said)
    {
        *value = Value::from(format!("{before}{new}"));
    }
}

fn at(value: &mut Value, pointer: &str, before: &str, field: Field, see: See) {
    if let Some(value) = value.pointer_mut(pointer) {
        visit(value, before, field, see);
    }
}

fn each(value: &mut Value, key: &str, one: &mut dyn FnMut(&mut Value)) {
    let list = value.get_mut(key).and_then(Value::as_array_mut);
    list.into_iter().flatten().for_each(one);
}

/// The JSON in `text` after `edit`, when that changed it. It is shown any JSON, and text
/// that the program would not write so stays.
fn within(text: &str, edit: impl FnOnce(&mut Value)) -> Option<String> {
    let mut value = exo_json::parse(text).ok()?;
    let whole = exo_json::to_string(&value) == text;
    edit(&mut value);
    let new = exo_json::to_string(&value);
    (whole && new != text).then_some(new)
}

/// The id of the web UI's `author` at `version`, from the fields of its record (contract
/// 7.5).
fn author_id(author: &Value, version: &str) -> String {
    let field = |key: &str| text(author, key).unwrap_or("");
    let chain: Vec<&str> = items(author, "chain")
        .iter()
        .filter_map(Value::as_str)
        .collect();
    let owners: Vec<String> = chain
        .iter()
        .filter_map(|agent| Some(format!("{agent}={}", text(&author["owners"], agent)?)))
        .collect();
    let block = format!(
        "exograph-author/2\nkind={}\nchain={}\nowners={}\nidentity_trust={}\nmodel={}\nmodel_trust={}\nharness={UI}{version}\nharness_trust={}\n",
        field("kind"),
        chain.join(" > "),
        owners.join("; "),
        field("identity_trust"),
        field("model"),
        field("model_trust"),
        field("harness_trust"),
    );
    sha256(block.as_bytes())[..8].to_string()
}

#[cfg(test)]
mod tests {
    use super::super::{Program, judge, load, manifest, play::Seen, rewrite, validate};
    use super::*;

    const RAISED: [&str; 2] = ["0.2.0-rc.1", "0.2.0"];

    /// What the rewrite would show at each place of `fixture` if it were of `version`.
    fn shown(fixture: &Value, version: &str) -> Seen {
        let change = Change::new(fixture, version);
        let show = |at: String| {
            let node = fixture.pointer(&at).unwrap();
            let value = match Program::Rewrite.mark_in(node) {
                Some(mark) => rewrite(&node["expect"], mark).into_owned(),
                None => node["expect"].clone(),
            };
            let value = change.apply(node, &value);
            (at, value)
        };
        places(fixture).into_iter().map(show).collect()
    }

    fn judged(fixture: &Value, built: &str, seen: &Seen) -> Vec<String> {
        judge(fixture, Program::Rewrite, built, "g", seen)
    }

    /// Every string of `value`, keys too, that holds `what`.
    fn holding(value: &Value, what: &str, found: &mut Vec<String>) {
        match value {
            Value::String(text) if text.contains(what) => found.push(text.to_string()),
            Value::Array(list) => list.iter().for_each(|one| holding(one, what, found)),
            Value::Object(map) => {
                for (key, one) in map.iter() {
                    holding(&Value::from(key), what, found);
                    holding(one, what, found);
                }
            }
            _ => {}
        }
    }

    #[test]
    fn a_raise_changes_every_field_with_the_version_and_no_other_text() {
        let mut left = Vec::new();
        let mut without = Vec::new();
        for (group, _) in manifest() {
            let fixture = load(&format!("{group}.json"));
            let change = Change::new(&fixture, RAISED[0]);
            let mut carries = false;
            for (at, value) in shown(&fixture, RAISED[0]) {
                holding(&value, RECORDED, &mut left);
                for (old, _) in &change.ids {
                    holding(&value, old, &mut left);
                }
                let node = fixture.pointer(&at).unwrap();
                assert!(said(node, &value).iter().all(|v| v == RAISED[0]), "{at}");
                let recorded = change.back().apply(node, &value);
                assert_eq!(change.apply(node, &recorded), value, "{group}{at}");
                carries |= recorded != value;
            }
            if !carries {
                without.push(group);
            }
        }
        // A repository's tag, a commit asked for by that tag, and a file of a repository.
        left.iter_mut().for_each(|text| {
            *text = text.lines().find(|l| l.contains(RECORDED)).unwrap().into();
        });
        left.sort();
        assert_eq!(
            left,
            [
                "refs/tags/v0.1.0 4ed5de6df4c681b08518f5696b93ff80d32b64cd",
                "v0.1.0",
                "v0.1.0",
                "version = \"0.1.0\"",
            ]
        );
        assert_eq!(without, ["credential", "init", "sources"]);
    }

    #[test]
    fn a_program_that_says_another_version_differs_wherever_it_says_it() {
        for (group, _) in manifest() {
            let fixture = load(&format!("{group}.json"));
            for built in RAISED {
                let own = shown(&fixture, built);
                assert_eq!(judged(&fixture, built, &own), [""; 0], "{group} at {built}");
                for said in [RECORDED, "0.2.1", "0.2.0-rc.10"] {
                    let seen = shown(&fixture, said);
                    let other = own.iter().zip(&seen).filter(|(a, b)| a != b).count();
                    let wrong = judged(&fixture, built, &seen);
                    assert_eq!(wrong.len(), other, "{group}: {said} for {built}");
                }
            }
        }
    }

    /// Changes the one string of what was `seen` that holds `from`, or fails.
    fn plant(seen: &mut Seen, from: &str, to: &str) {
        fn change(value: &mut Value, from: &str, to: &str) -> usize {
            match value {
                Value::String(text) if text.contains(from) => {
                    *text = text.replace(from, to);
                    1
                }
                Value::Array(list) => list.iter_mut().map(|v| change(v, from, to)).sum(),
                Value::Object(map) => map.values_mut().map(|v| change(v, from, to)).sum(),
                _ => 0,
            }
        }
        let changed: usize = seen.iter_mut().map(|(_, v)| change(v, from, to)).sum();
        assert_eq!(changed, 1, "{from}");
    }

    #[test]
    fn the_version_in_other_text_is_no_expected_difference() {
        for (group, from, to) in [
            ("tools-read", "version = \"0.1.0\"", "version = \"0.2.0\""),
            ("sync", "refs/tags/v0.1.0 ", "refs/tags/v0.2.0 "),
        ] {
            let fixture = load(&format!("{group}.json"));
            for built in [RECORDED, "0.2.0"] {
                let mut seen = shown(&fixture, built);
                plant(&mut seen, from, to);
                assert_eq!(
                    judged(&fixture, built, &seen).len(),
                    1,
                    "{group} at {built}"
                );
            }
        }
    }

    fn json(text: &str) -> Value {
        exo_json::parse(text).unwrap_or_else(|e| panic!("{text}: {e:?}"))
    }

    /// A fixture that expects `expect` of `what`: a step, or what is sent in one. The first
    /// step is a write by the web UI, whose author the ids are worked out for. With where
    /// that place is.
    fn fixture(what: &str, expect: &str) -> (Value, String) {
        let author = format!(
            r#"{{"chain":["person:alex"],"harness":"exograph-ui 0.1.0","harness_trust":"client-reported","id":"{OLD}","identity_trust":"credential","kind":"human"}}"#
        );
        let place = format!(r#"{{{what},"expect":{expect}}}"#);
        let (step, at) = match what.split('"').nth(1) {
            Some("line" | "call") => (format!(r#"{{"stdio":[],"send":[{place}]}}"#), "/send/0"),
            Some("path") => (
                format!(r#"{{"ui":[],"requests":[{place}]}}"#),
                "/requests/0",
            ),
            _ => (place, ""),
        };
        let fixture = json(&format!(
            r#"{{"scenarios":[{{"name":"a","steps":[{{"ui":[],"requests":[{{"path":"/api/note_append","expect":{{"json":{{"author":{author}}}}}}}]}},{step}]}}]}}"#
        ));
        validate(&fixture, "g");
        (fixture, format!("/scenarios/0/steps/1{at}"))
    }

    /// Each field that carries the version, written out as recorded and as a build of
    /// 0.2.0-rc.1 has it. The ids are those of `author_id` in `eval/session.py`.
    #[test]
    fn each_field_is_the_built_versions() {
        let (old, new) = (RECORDED, RAISED[0]);
        let rpc = |v: &str| {
            let body = format!(r#"{{"server":{{"version":"{v}"}},"text":"0.1.0"}}"#);
            let text = Value::from(body.as_str());
            let message = format!(
                r#"data: {{"result":{{"content":[{{"text":{text}}}],"structuredContent":{body}}}}}"#
            );
            format!(r#"{{"body":["id: 1",{}]}}"#, Value::from(message))
        };
        let opened = |v: &str| {
            let message = format!(
                r#"{{"id":1,"result":{{"serverInfo":{{"name":"exograph","version":"{v}"}}}}}}"#
            );
            format!(r#"{{"opened":{}}}"#, Value::from(message))
        };
        let discover = |v: &str| {
            let message = format!(
                r#"{{"result":{{"_meta":{{"io.modelcontextprotocol/serverInfo":{{"version":"{v}"}}}}}}}}"#
            );
            format!("[{}]", Value::from(message))
        };
        let event = |v: &str| {
            let event = format!(
                r#"data: {{"ms":{{ms}},"client":"exograph-ui {v}","args":{{"ms":"{{ms}}","b":{{"ms":"ms"}}}}}}"#
            );
            format!(r#"{{"body":[{}]}}"#, Value::from(event))
        };
        let status = |v: &str| format!(r#"{{"answer":{{"server":{{"version":"{v}"}}}}}}"#);
        let earlier = |v: &str| format!(r#"{{"earlier":[{{"times":2,"answer":{}}}]}}"#, event(v));
        let trace = |v: &str| {
            format!(
                r#"{{"json":{{"events":[{{"client":"exograph-ui {v}"}},{{"client":"t 0.1.0"}}]}}}}"#
            )
        };
        let printed = |v: &str| format!(r#"{{"exit":0,"stdout":["exograph {v}",""]}}"#);
        let wrote = |v: &str, id: &str| {
            format!(
                r#"{{"json":{{"author":{{"harness":"exograph-ui {v}","harness_trust":"client-reported","id":"{id}"}},"text":["- [fact] By {OLD} at 0.1.0, @{OLD} says #stated (by:alex@{id} {{today}}) ({{today}})"]}}}}"#
            )
        };
        let tree = |v: &str, id: &str| {
            let log = format!(
                r#"{{"id":"{{session1}}.1","author":"{id}","lines":["- [fact] x (by:alex@{id} {{today}})"]}}"#
            );
            // `c0000000` comes between the two ids.
            let record = format!(
                r#"".exograph/authors/{id}.md (private)":["---","id: {id}","harness: exograph-ui {v}","harness_trust: client-reported","created: {{today}}",""]"#
            );
            let other = r#"".exograph/authors/c0000000.md":["id: c0000000","harness: exograph-ui 0.1.0","harness_trust: configured","created: {today}",""],".exograph/authors/c0000001.md":["id: c0000001","harness: exograph-ui 0.1.0","harness_trust: client-reported","created: 2026-01-10",""],".exograph/authors/c0000002.md":["id: c0000002","harness: exograph-ui 0.1.0","harness_trust: client-reported","created: {today}",""]"#;
            let records = if id < "c0" {
                format!("{record},{other}")
            } else {
                format!("{other},{record}")
            };
            format!(
                r#"{{{records},".exograph/writes/{{month}}/{{session1}}.jsonl":[{},""],"a.md":["- [fact] x (by:alex@{id} {{today}})",""],"b/.exograph/writes/2026-01/d4d4d4d4d4d4.jsonl":["{{\"author\":\"{OLD}\",\"lines\":[]}}",""],"docs.md/a.txt":["- [fact] x (by:alex@{OLD} {{today}})",""],"not.exograph/authors/{OLD}.md":["id: {OLD}","harness_trust: client-reported","created: {{today}}",""],"old/.exograph/authors/{OLD}.md":["id: {OLD}","harness: exograph-ui 0.1.0","harness_trust: client-reported","created: 2026-01-10",""],"plain.txt":["{OLD}","- [fact] x (by:alex@{OLD} {{today}})"],"prose.md":["See @{OLD} and authors/{OLD}.md","id: {OLD}","- [example] literal (by:alex@{OLD} in documentation","- [fact] old (by:alex@{OLD} 2026-01-10)",""]}}"#,
                Value::from(log)
            )
        };
        for (what, recorded, built, says) in [
            (r#""run":["--version"]"#, printed(old), printed(new), 1),
            (r#""run":["-V"]"#, printed(old), printed(new), 1),
            (r#""stdio":[]"#, opened(old), opened(new), 1),
            (r#""line":"x""#, discover(old), discover(new), 1),
            (r#""path":"/mcp""#, rpc(old), rpc(new), 2),
            (r#""path":"/api/events""#, event(old), event(new), 1),
            (r#""path":"/api/events""#, earlier(old), earlier(new), 1),
            (r#""path":"/api/trace""#, trace(old), trace(new), 1),
            (r#""call":"status""#, status(old), status(new), 1),
            (r#""path":"/api/x""#, wrote(old, OLD), wrote(new, NEW), 1),
            (r#""files":"v""#, tree(old, OLD), tree(new, NEW), 1),
        ] {
            let (fixture, at) = fixture(what, &recorded);
            let node = fixture.pointer(&at).unwrap();
            let change = Change::new(&fixture, new);
            let shown = change.apply(node, &node["expect"]);
            assert_eq!(exo_json::to_string(&shown), built, "{what}");
            let mut versions = said(node, &shown);
            // `c0000002` gave the web UI's name for its own.
            versions.retain(|version| !what.contains("files") || version != old);
            assert_eq!(versions, vec![new; says], "{what}");
            assert_eq!(change.back().apply(node, &shown), node["expect"], "{what}");
        }
    }

    /// The author of the first step of `fixture`, at 0.1.0 and at 0.2.0-rc.1.
    const OLD: &str = "a751f038";
    const NEW: &str = "d6cbf3d7";

    /// A client asks a session for `status` and reads a note that names a version.
    #[test]
    fn a_change_inside_a_notes_text_is_a_difference() {
        let status =
            |v: &str| format!(r#"{{"answer":{{"server":{{"schema":1,"version":"{v}"}}}}}}"#);
        let read = |v: &str| {
            format!(
                r#"{{"answer":{{"note":"plan.md","text":"Release {v} is out.\nexograph {v}"}}}}"#
            )
        };
        let opened = |v: &str| {
            let line = format!(r#"{{"id":1,"result":{{"serverInfo":{{"version":"{v}"}}}}}}"#);
            format!(r#"{{"exit":0,"opened":{}}}"#, Value::from(line))
        };
        let fixture = json(&format!(
            r#"{{"scenarios":[{{"name":"a","steps":[{{"stdio":[],"send":[{{"call":"status","args":{{}},"expect":{}}},{{"call":"read","args":{{"note":"plan.md"}},"expect":{}}}],"expect":{}}}]}}]}}"#,
            status(RECORDED),
            read(RECORDED),
            opened(RECORDED)
        ));
        validate(&fixture, "g");
        for built in RAISED {
            for (said, note, wrong_at) in [
                (built, RECORDED, vec![]),
                (built, built, vec!["/answer/text"]),
                (built, "0.1.1", vec!["/answer/text"]),
                (
                    RECORDED,
                    RECORDED,
                    vec!["/answer/server/version", "/opened"],
                ),
                ("0.2.1", RECORDED, vec!["/answer/server/version", "/opened"]),
            ] {
                let step = "/scenarios/0/steps/0";
                let seen = vec![
                    (format!("{step}/send/0"), json(&status(said))),
                    (format!("{step}/send/1"), json(&read(note))),
                    (step.to_string(), json(&opened(said))),
                ];
                let wrong = judged(&fixture, built, &seen);
                assert_eq!(
                    wrong.len(),
                    wrong_at.len(),
                    "{built}: {said}, {note}: {wrong:?}"
                );
                for (wrong, at) in wrong.iter().zip(wrong_at) {
                    assert!(wrong.contains(&format!("at {at:?}")), "{wrong}");
                }
            }
        }
    }

    #[test]
    fn an_id_that_reads_as_a_number_is_in_quotes_in_the_record() {
        for (id, written) in [
            ("11689252", "id: \"11689252\""),
            ("1234e567", "id: \"1234e567\""),
            ("1234f567", "id: 1234f567"),
        ] {
            let mut line = Value::from(format!("id: {OLD}"));
            record_id(&mut line, &mut |_, said| (said == OLD).then(|| id.into()));
            assert_eq!(line.as_str(), Some(written));
            record_id(&mut line, &mut |_, said| (said == id).then(|| OLD.into()));
            assert_eq!(line, Value::from(format!("id: {OLD}")));
        }
        // As the web UI's author in ui-tools.json has it at 0.2.0.
        let tree = shown(&load("ui-tools.json"), "0.2.0").pop().unwrap().1;
        let record = &tree["person/alice/.exograph/authors/11689252.md (private)"];
        assert_eq!(record.at(2), Some(&Value::from("id: \"11689252\"")));
    }

    /// `mark` asks this before it writes anything down.
    #[test]
    fn a_version_is_seen_however_it_is_printed() {
        let node = json(r#"{"run":["--version"]}"#);
        for stdout in [
            r#"["a warning","exograph 0.2.1",""]"#,
            r#""exograph 0.2.1""#,
            r#"["exograph 0.2.1",""]"#,
            r#"["exograph 0.2.1","x",""]"#,
        ] {
            let shown = json(&format!(r#"{{"exit":0,"stdout":{stdout}}}"#));
            assert_eq!(said(&node, &shown), ["0.2.1"], "{stdout}");
        }
        // JSON with a space, and an envelope whose two copies of the answer differ.
        let node = json(r#"{"call":"status","args":{}}"#);
        let opened = r#"{"id":1, "result":{"serverInfo":{"version":"0.2.1"}}}"#;
        let copies = r#"{"result":{"content":[{"text":"{\"server\":{\"version\":\"0.2.1\"}}"}],"structuredContent":{"server":{"version":"0.2.0"}}}}"#;
        for (key, line, versions) in [
            ("opened", opened, vec!["0.2.1"]),
            ("line", copies, vec!["0.2.0", "0.2.1"]),
        ] {
            let shown = json(&format!(r#"{{"{key}":{}}}"#, Value::from(line)));
            assert_eq!(said(&node, &shown), versions, "{key}");
        }
    }

    /// Text that looks like each of the fields, where a note or a tool's words can stand.
    #[test]
    fn a_note_that_reads_like_a_field_keeps_its_text() {
        let own = r#"{"text":"exograph 0.1.0","harness":"exograph-ui 0.1.0","lines":["harness: exograph-ui 0.1.0","{\"server\":{\"version\":\"0.1.0\"}}"],"serverInfo":{"version":"0.1.0"}}"#;
        let files = r#"{"a.md":["harness: exograph-ui 0.1.0",""],"b/.exograph/writes/l":["{\"client\":\"exograph-ui 0.1.0\"}",""]}"#;
        let message = exo_json::to_string(&json(&format!(
            r#"{{"id":1,"result":{{"content":[{{"type":"text","text":{}}}],"structuredContent":{own}}}}}"#,
            Value::from(own)
        )));
        let event = r#"data: {"args_summary":"\"client\":\"exograph-ui 0.1.0\"","client":"cli 0.1.0","ms":{ms}}"#;
        for (what, value) in [
            (r#""call":"read""#, format!(r#"{{"answer":{own}}}"#)),
            (r#""path":"/api/read""#, format!(r#"{{"json":{own}}}"#)),
            (
                r#""path":"/api/events""#,
                format!(r#"{{"body":[{},"0.1.0"]}}"#, Value::from(event)),
            ),
            (r#""line":"x""#, format!("[{}]", Value::from(message))),
            (
                r#""run":["call","read"]"#,
                r#"{"exit":0,"stdout":["exograph 0.1.0",""]}"#.to_string(),
            ),
            (
                r#""path":"/api/note_append""#,
                r#"{"json":{"author":{"harness":"exograph-ui 0.1.0","harness_trust":"configured"}}}"#
                    .to_string(),
            ),
            // Another client that gives itself the web UI's name.
            (
                r#""call":"note_append""#,
                r#"{"answer":{"author":{"harness":"exograph-ui 0.1.0","harness_trust":"client-reported"},"events":[{"client":"exograph-ui 0.1.0"}]}}"#
                    .to_string(),
            ),
            (
                r#""git":["config","--get","a.b"]"#,
                r#"["{\"server\":{\"version\":\"0.1.0\"}}",""]"#.to_string(),
            ),
            (r#""files":"v""#, files.to_string()),
        ] {
            let (fixture, at) = fixture(what, &value);
            let node = fixture.pointer(&at).unwrap();
            let changed = Change::new(&fixture, "0.2.0").apply(node, &node["expect"]);
            assert_eq!(changed, node["expect"], "{what}");
        }
    }

    /// `mark` keeps none of these: at the next version they would be wrong, or are now.
    #[test]
    fn a_version_in_no_known_field_strays() {
        let recorded = r#"{"json":{"server":{"version":"0.1.0"},"tags":["v0.2.0","v0.1.0"]}}"#;
        let (fixture, at) = fixture(r#""path":"/api/session""#, recorded);
        let node = fixture.pointer(&at).unwrap();
        let change = Change::new(&fixture, "0.2.0");
        for (seen, strays_there) in [
            (
                r#"{"json":{"server":{"version":"0.2.0"},"tags":["v0.2.0","v0.1.0"]}}"#,
                false,
            ),
            (
                r#"{"json":{"server":{"version":"0.2.0"},"more":1,"tags":["v0.2.0"]}}"#,
                false,
            ),
            (
                r#"{"body":["{\"server\":{\"version\":\"0.2.0\"}}",""]}"#,
                false,
            ),
            (
                r#"{"body":["{\"server\": {\"version\":\"0.2.0\"}} v0.2.0",""]}"#,
                true,
            ),
            (
                r#"{"body":["{"," \"version\": \"0.1.0\"","} v0.1.0"]}"#,
                true,
            ),
        ] {
            assert_eq!(strays(&change, node, &json(seen)), strays_there, "{seen}");
        }
        // Nothing can stray before the version is raised.
        let same = Change::new(&fixture, RECORDED);
        assert!(!strays(
            &same,
            node,
            &json(r#"{"x":["0.1.0","0.1.0","0.1.0"]}"#)
        ));
    }

    #[test]
    fn a_mark_that_no_longer_holds_is_found_at_any_version() {
        let fixture = load("tools-status.json");
        let change = Change::new(&fixture, "0.2.0");
        let mut seen = shown(&fixture, "0.2.0");
        let (at, value) = seen
            .iter_mut()
            .find(|(at, _)| fixture.pointer(at).unwrap().get("differs").is_some())
            .expect("a mark");
        let node = fixture.pointer(at).unwrap();
        *value = change.apply(node, &node["expect"]);
        let wrong = judged(&fixture, "0.2.0", &seen);
        assert!(
            wrong.len() == 1 && wrong[0].contains("take the mark away"),
            "{wrong:?}"
        );
    }
}
