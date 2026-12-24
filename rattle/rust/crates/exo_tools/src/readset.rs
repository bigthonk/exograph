//! The read set of a session (contract 5.2): what the tools served, taken from each
//! answer after it was cut, at the granularity it was served. The reference's
//! `src/mcp/readset.rs`.

use std::collections::BTreeSet;

use exo_json::{Map, Value};
use exo_vault::model::Fragment;
use exo_write::types::{NoteRead, ReadSet};

/// How deep an answer is walked. Answers are far shallower; the bound keeps the walk
/// a loop over a bounded stack.
const MAX_DEPTH: usize = 128;

/// The locations of one answer.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Served {
    /// `code://` anchors of files, symbols and line spans.
    pub code: BTreeSet<String>,
    /// Whole-commit anchors.
    pub commits: BTreeSet<String>,
    /// (vault, path, checksum).
    pub notes: BTreeSet<(String, String, String)>,
}

/// The read set of a session, with what it already holds for a quick "is it new".
#[derive(Clone, Debug, Default)]
pub struct SessionReads {
    pub read_set: ReadSet,
    code: BTreeSet<String>,
    commits: BTreeSet<String>,
    notes: BTreeSet<(String, String, String)>,
}

/// Every location in an answer.
pub fn collect(response: &Value) -> Served {
    let mut served = Served::default();
    let mut stack: Vec<(&Value, usize)> = vec![(response, 0)];
    while let Some((value, depth)) = stack.pop() {
        if depth > MAX_DEPTH {
            continue;
        }
        match value {
            Value::Object(map) => {
                if !take_loc(map, &mut served) {
                    let restated = restates_its_far_end(map);
                    for (key, child) in map.entries() {
                        if restated && key == "to" {
                            continue;
                        }
                        stack.push((child, depth + 1));
                    }
                }
            }
            Value::Array(items) => {
                for item in items {
                    stack.push((item, depth + 1));
                }
            }
            _ => {}
        }
    }
    served
}

/// An anchor or evidence edge: its `to` restates what a note says or was served, so
/// it is not itself served.
fn restates_its_far_end(map: &Map) -> bool {
    if !map.contains_key("from") || !map.contains_key("to") {
        return false;
    }
    match map.get("kind") {
        Some(Value::String(kind)) => kind == "anchor" || kind == "evidence",
        _ => false,
    }
}

fn only_keys(map: &Map, allowed: &[&str]) -> bool {
    for key in map.keys() {
        if !allowed.contains(&key) {
            return false;
        }
    }
    true
}

fn line_pair(value: Option<&Value>) -> Option<[u32; 2]> {
    let items = value?.as_array()?;
    if items.len() != 2 {
        return None;
    }
    let first = u32::try_from(items.first()?.as_u64()?).ok()?;
    let last = u32::try_from(items.get(1)?.as_u64()?).ok()?;
    if first >= 1 && first <= last {
        Some([first, last])
    } else {
        None
    }
}

fn text<'a>(map: &'a Map, key: &str) -> Option<&'a str> {
    match map.get(key) {
        Some(value) => value.as_str(),
        None => None,
    }
}

/// Records `map` when it is a location. True when it was one.
fn take_loc(map: &Map, served: &mut Served) -> bool {
    if let (Some(note), Some(checksum)) = (text(map, "note"), text(map, "checksum")) {
        if !only_keys(map, &["vault", "note", "checksum", "lines", "line_id"]) {
            return false;
        }
        served.notes.insert((
            text(map, "vault").unwrap_or("").to_string(),
            note.to_string(),
            checksum.to_string(),
        ));
        return true;
    }
    let repo = match text(map, "repo") {
        Some(repo) => repo,
        None => return false,
    };
    let commit = match text(map, "commit") {
        Some(hex) => match exo_git::Oid::from_hex(hex) {
            Some(oid) => oid.to_hex(),
            None => return false,
        },
        None => return false,
    };
    match text(map, "path") {
        Some(path) => {
            if !only_keys(map, &["repo", "path", "commit", "lines", "symbol"]) {
                return false;
            }
            let mut fragment = None;
            if let Some([first, last]) = line_pair(map.get("lines")) {
                fragment = Some(Fragment::Lines(first, last));
            }
            if let Some(symbol) = text(map, "symbol") {
                if !symbol.is_empty() {
                    fragment = Some(Fragment::Symbol(symbol.to_string()));
                }
            }
            served.code.insert(exo_vault::anchor::format_parts(
                repo,
                path,
                fragment.as_ref(),
                &commit,
            ));
            true
        }
        None => {
            if map.len() != 2 {
                return false;
            }
            served
                .commits
                .insert(exo_vault::anchor::format_parts(repo, "", None, &commit));
            true
        }
    }
}

impl SessionReads {
    pub fn new() -> SessionReads {
        SessionReads::default()
    }

    /// Adds what `response` served to the read set and counts the call. New entries
    /// are added in sorted order.
    pub fn record(&mut self, tool: &str, response: &Value) {
        let served = collect(response);
        for anchor in served.code {
            if self.code.insert(anchor.clone()) {
                self.read_set.code.push(anchor);
            }
        }
        for anchor in served.commits {
            if self.commits.insert(anchor.clone()) {
                self.read_set.commits.push(anchor);
            }
        }
        for (vault, path, checksum) in served.notes {
            if self
                .notes
                .insert((vault.clone(), path.clone(), checksum.clone()))
            {
                self.read_set.notes.push(NoteRead {
                    vault,
                    path,
                    checksum,
                });
            }
        }
        let count = self.read_set.tools.entry(tool.to_string()).or_insert(0);
        *count = count.saturating_add(1);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn value(text: &str) -> Value {
        exo_json::parse(text).unwrap()
    }

    #[test]
    fn locations_are_taken_at_the_granularity_served() {
        let c = "a70eb0895e30dc63b738ec01d29e48dbf32fcd96";
        let answer = value(&format!(
            r#"{{"hits":[
                {{"loc":{{"repo":"r/a","path":"src/x.rs","commit":"{c}","lines":[3,9]}}}},
                {{"loc":{{"repo":"r/a","path":"src/x.rs","commit":"{c}","lines":[3,9],"symbol":"m::f"}}}},
                {{"loc":{{"repo":"r/a","path":"src/y.rs","commit":"{c}"}}}},
                {{"loc":{{"repo":"r/a","commit":"{c}"}}}},
                {{"repo":"r/a","commit":"{c}","subject":"not a loc: a third key"}},
                {{"loc":{{"vault":"org","note":"notes/n.md","checksum":"sha256:ab","lines":[1,2]}}}},
                {{"kind":"anchor","from":{{"vault":"org","note":"notes/m.md","checksum":"sha256:cd"}},
                  "to":{{"repo":"r/a","path":"hidden.rs","commit":"{c}"}}}},
                {{"kind":"relation","from":{{"note":"a.md","checksum":"sha256:01"}},
                  "to":{{"note":"b.md","checksum":"sha256:02"}}}}
            ]}}"#
        ));
        let served = collect(&answer);
        let code: Vec<&str> = served.code.iter().map(String::as_str).collect();
        assert_eq!(
            code,
            [
                format!("code://r/a/src/x.rs#L3-L9@{c}"),
                format!("code://r/a/src/x.rs#m::f@{c}"),
                format!("code://r/a/src/y.rs@{c}"),
            ]
        );
        assert_eq!(
            served.commits.iter().cloned().collect::<Vec<_>>(),
            [format!("code://r/a@{c}")]
        );
        let notes: Vec<&str> = served.notes.iter().map(|n| n.1.as_str()).collect();
        assert_eq!(notes, ["a.md", "b.md", "notes/m.md", "notes/n.md"]);
    }

    #[test]
    fn a_session_counts_calls_and_keeps_each_location_once() {
        let c = "a70eb0895e30dc63b738ec01d29e48dbf32fcd96";
        let answer = value(&format!(
            r#"{{"loc":{{"repo":"r","path":"p","commit":"{c}"}}}}"#
        ));
        let mut reads = SessionReads::new();
        reads.record("read", &answer);
        reads.record("read", &answer);
        reads.record("search", &value("{}"));
        assert_eq!(reads.read_set.code.len(), 1);
        assert_eq!(reads.read_set.tools.get("read"), Some(&2));
        assert_eq!(reads.read_set.tools.get("search"), Some(&1));
    }
}
