//! The one thing a release changes in what the fixtures record: the version. They were
//! recorded from the original at [`RECORDED`], and stay as they are. A build of another
//! version has to show its own in the fields that carry one, and in them alone:
//!
//! * `exograph --version`, all it prints;
//! * `server.version` in the answer of `status` and of the web UI's `/api/session`;
//! * `serverInfo.version` in the answers of MCP to `initialize` and `server/discover`;
//! * the name the web UI's own writes go under, `exograph-ui <version>`: `author.harness`
//!   of an answer, `client` of an event, and `harness` in the author's record on disk.
//!   An author's id is a hash of its record, so it is worked out anew (contract 7.5).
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

/// `"ms":{ms}` stands in a line of JSON for how long a call took, and is no JSON.
const MS: [&str; 2] = ["\"ms\":{ms}", "\"ms\":\"{ms}\""];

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
        let mut change = Change {
            from: RECORDED.to_string(),
            to: to.to_string(),
            ids: Vec::new(),
        };
        for at in places(fixture) {
            let author = fixture
                .pointer(&at)
                .and_then(|node| node.pointer("/expect/json/author"));
            if let Some(ids) = author.and_then(|author| change.id(author))
                && !change.ids.contains(&ids)
            {
                change.ids.push(ids);
            }
        }
        change
    }

    /// From what such a program shows to what would be recorded of it.
    pub fn back(&self) -> Change {
        Change {
            from: self.to.clone(),
            to: self.from.clone(),
            ids: self
                .ids
                .iter()
                .map(|(a, b)| (b.clone(), a.clone()))
                .collect(),
        }
    }

    /// The id of an author who is this web UI's, and the one it has with the new version.
    /// `None` when the recorded id is not the hash of what is recorded.
    fn id(&self, author: &Value) -> Option<(String, String)> {
        let harness = text(author, "harness")?;
        let new = self.client(harness)?;
        let id = text(author, "id")?;
        (author_id(author, harness) == id).then(|| (id.to_string(), author_id(author, &new)))
    }

    /// What is at `node`, a place of the fixture, with the version changed in it. `value`
    /// is what the place expects, or what was seen there.
    pub fn apply(&self, node: &Value, value: &Value) -> Value {
        let mut value = value.clone();
        if self.from == self.to {
            return value;
        }
        if node.get("files").is_some() {
            self.files(&mut value);
        } else {
            self.shown(&mut value);
        }
        self.rename(&mut value);
        value
    }

    /// What one step, message or request shows, or a list of them.
    fn shown(&self, value: &mut Value) {
        match value {
            Value::String(_) => self.line(value),
            Value::Array(list) => list.iter_mut().for_each(|one| self.shown(one)),
            Value::Object(map) => {
                for key in ["json", "answer"] {
                    if let Some(answer) = map.get_mut(key) {
                        self.answer(answer);
                    }
                }
                for key in ["opened", "body"] {
                    if let Some(lines) = map.get_mut(key) {
                        self.shown(lines);
                    }
                }
                if let Some(earlier) = map.get_mut("earlier").and_then(Value::as_array_mut) {
                    for one in earlier {
                        if let Some(answer) = one.get_mut("answer") {
                            self.shown(answer);
                        }
                    }
                }
                // Nothing but the version: what else is printed can be a note's text.
                if let Some([line, end]) = map.get_mut("stdout").and_then(|out| {
                    let out = out.as_array_mut()?;
                    Some(out.as_mut_slice())
                }) && end.as_str() == Some("")
                {
                    self.after("exograph ", line);
                }
            }
            _ => {}
        }
    }

    /// The body of an answer, of a tool or of the web UI.
    fn answer(&self, answer: &mut Value) {
        self.after_at("/server/version", "", answer);
        self.after_at("/author/harness", UI, answer);
        if let Some(events) = answer.get_mut("events").and_then(Value::as_array_mut) {
            for event in events {
                self.after_at("/client", UI, event);
            }
        }
    }

    /// A line that is a message of MCP or an event of the web UI, on its own or as the
    /// data of a stream. Any other line stays as it is.
    fn line(&self, value: &mut Value) {
        let Some(line) = value.as_str() else { return };
        let (data, json) = match line.strip_prefix("data: ") {
            Some(json) => ("data: ", json),
            None => ("", line),
        };
        let json = json.replace(MS[0], MS[1]);
        let Some(mut message) = whole(&json) else {
            return;
        };
        for info in [
            "/result/serverInfo",
            "/result/_meta/io.modelcontextprotocol~1serverInfo",
        ] {
            self.after_at(&format!("{info}/version"), "", &mut message);
        }
        self.after_at("/client", UI, &mut message);
        if let Some(answer) = message.pointer_mut("/result/structuredContent") {
            self.answer(answer);
            // The same body again, as text.
            if let Some(content) = message.pointer_mut("/result/content/0/text")
                && let Some(mut answer) = content.as_str().and_then(whole)
            {
                self.answer(&mut answer);
                *content = Value::from(exo_json::to_string(&answer));
            }
        }
        let json = exo_json::to_string(&message).replace(MS[1], MS[0]);
        *value = Value::from(format!("{data}{json}"));
    }

    /// The records of authors, in a tree of files.
    fn files(&self, tree: &mut Value) {
        let Value::Object(map) = tree else { return };
        let names: Vec<String> = map.keys().map(str::to_string).collect();
        for name in names.iter().filter(|name| name.contains(AUTHORS)) {
            let lines = map.get_mut(name).and_then(Value::as_array_mut);
            for line in lines.into_iter().flatten() {
                self.after(&format!("harness: {UI}"), line);
            }
        }
    }

    /// Gives the authors their new ids, in each form that an id is written in. A tree of
    /// files is in the order of its names.
    fn rename(&self, value: &mut Value) {
        let new = |text: &str| {
            let mut out = text.to_string();
            for (from, to) in &self.ids {
                // By itself, or a line of the author's record.
                for before in ["", "id: "] {
                    if text.strip_prefix(before) == Some(from) {
                        return format!("{before}{to}");
                    }
                }
                for (before, after) in NAMED {
                    out = out.replace(
                        &format!("{before}{from}{after}"),
                        &format!("{before}{to}{after}"),
                    );
                }
            }
            out
        };
        match value {
            Value::String(text) => *text = new(text),
            Value::Array(list) => list.iter_mut().for_each(|one| self.rename(one)),
            Value::Object(map) => {
                map.values_mut().for_each(|one| self.rename(one));
                if map.keys().any(|key| new(key) != key) {
                    let entries = map.iter().map(|(key, one)| (new(key), one.clone()));
                    *map = exo_json::Map::from_entries(entries.collect());
                    map.sort_keys();
                }
            }
            _ => {}
        }
    }

    fn after_at(&self, pointer: &str, before: &str, value: &mut Value) {
        if let Some(value) = value.pointer_mut(pointer) {
            self.after(before, value);
        }
    }

    /// Changes `value` when it is `before` and the version, and nothing else.
    fn after(&self, before: &str, value: &mut Value) {
        if value.as_str().and_then(|v| v.strip_prefix(before)) == Some(self.from.as_str()) {
            *value = Value::from(format!("{before}{}", self.to));
        }
    }

    fn client(&self, name: &str) -> Option<String> {
        (name.strip_prefix(UI)? == self.from).then(|| format!("{UI}{}", self.to))
    }
}

/// Where the records of authors are.
const AUTHORS: &str = ".exograph/authors/";

/// What is around an author's id inside other text: in a line of a note, in the log of
/// writes and in the name of the author's record.
const NAMED: [(&str, &str); 3] = [("@", " "), ("\"author\":\"", "\""), ("authors/", ".md")];

/// JSON that is written as the program writes it, so that it can be written again.
fn whole(text: &str) -> Option<Value> {
    exo_json::parse(text)
        .ok()
        .filter(|value| exo_json::to_string(value) == text)
}

/// The id of an author with `harness`, from the fields of its record (contract 7.5).
fn author_id(author: &Value, harness: &str) -> String {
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
        "exograph-author/2\nkind={}\nchain={}\nowners={}\nidentity_trust={}\nmodel={}\nmodel_trust={}\nharness={harness}\nharness_trust={}\n",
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
    use super::*;
    use crate::{Program, judge, load, manifest, play::Seen, rewrite};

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

    /// Text that looks like each of the fields, where a note or a tool's words can stand.
    #[test]
    fn a_note_that_reads_like_a_field_keeps_its_text() {
        let json = |text: &str| exo_json::parse(text).expect("JSON");
        let own = r#"{"text":"exograph 0.1.0","harness":"exograph-ui 0.1.0","lines":["harness: exograph-ui 0.1.0","{\"server\":{\"version\":\"0.1.0\"}}"],"serverInfo":{"version":"0.1.0"}}"#;
        let files = r#"{"a.md":["harness: exograph-ui 0.1.0",""],"b/.exograph/writes/l":["{\"client\":\"exograph-ui 0.1.0\"}",""]}"#;
        let message = exo_json::to_string(&json(&format!(
            r#"{{"id":1,"result":{{"content":[{{"type":"text","text":{}}}],"structuredContent":{own}}}}}"#,
            Value::from(own)
        )));
        let event = r#"data: {"args_summary":"\"client\":\"exograph-ui 0.1.0\"","client":"cli 0.1.0","ms":{ms}}"#;
        for (kind, value) in [
            ("call", format!(r#"{{"answer":{own}}}"#)),
            ("path", format!(r#"{{"json":{own}}}"#)),
            (
                "path",
                format!(r#"{{"body":[{},"0.1.0"]}}"#, Value::from(event)),
            ),
            ("line", format!("[{}]", Value::from(message))),
            (
                "run",
                r#"{"exit":0,"stdout":["exograph 0.1.0","more",""]}"#.to_string(),
            ),
            (
                "run",
                r#"{"exit":0,"stdout":["exograph 0.1.0.1",""]}"#.to_string(),
            ),
            ("files", files.to_string()),
        ] {
            let text = format!(
                r#"{{"scenarios":[{{"name":"a","steps":[{{"{kind}":"x","expect":{value}}}]}}]}}"#
            );
            let fixture = json(&text);
            let node = &fixture["scenarios"].at(0).unwrap()["steps"].at(0).unwrap();
            let changed = Change::new(&fixture, "0.2.0").apply(node, &node["expect"]);
            assert_eq!(changed, node["expect"], "{kind}");
        }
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
