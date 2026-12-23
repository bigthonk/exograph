//! Extract places and counts while the answer is still available. Only this
//! projection goes to the recorder. A summary and each tally carry the vaults
//! required to see them, so changes to the viewer's reach apply to old calls too.

use std::collections::BTreeMap;
use std::path::Path;
use std::time::Duration;

use exo_access::{Caller, default_write_vault};
use exo_json::{Map, ObjectBuilder, Value};
use exo_mcp::ToolResult;

use super::{items, store, text};
use crate::tools::{root_texts, without_root};

pub(super) const TOUCHED: usize = 50;

fn cut(s: &str, max: usize) -> String {
    let mut chars = s.chars();
    let mut out: String = chars.by_ref().take(max).collect();
    if chars.next().is_some() {
        out.pop();
        out.push('…');
    }
    out
}

fn strings(value: Option<&Value>) -> Vec<&str> {
    match value {
        Some(Value::String(s)) => vec![s.as_str()],
        Some(Value::Array(list)) => list.iter().filter_map(Value::as_str).collect(),
        _ => Vec::new(),
    }
}

fn note(vault: Option<&str>, path: &str, line: Option<&str>) -> Value {
    ObjectBuilder::new()
        .field("kind", "note")
        .field_opt("vault", vault)
        .field("note", path)
        .field_opt("line_id", line)
        .build()
}

fn code(repo: &str, path: &str, symbol: Option<&str>) -> Value {
    ObjectBuilder::new()
        .field("kind", "code")
        .field("repo", repo)
        .field("path", path)
        .field_opt("symbol", symbol)
        .build()
}

fn repository(repo: &str) -> Value {
    ObjectBuilder::new()
        .field("kind", "repo")
        .field("repo", repo)
        .build()
}

/// As in the MCP read set, only a complete location counts. Never copy the
/// object itself, even for a known key like loc.
fn place(value: &Value, edge_end: bool) -> Option<Value> {
    let m = value.as_object()?;
    if let Some(path) = text(m, "note") {
        text(m, "checksum")?;
        m.unknown_key(&["vault", "note", "checksum", "line_id", "lines"])
            .is_none()
            .then(|| note(text(m, "vault"), path, text(m, "line_id")))
    } else {
        let repo = text(m, "repo")?;
        if edge_end && m.len() == 1 {
            return Some(repository(repo));
        }
        let commit = text(m, "commit")?;
        if let Some(path) = text(m, "path") {
            m.unknown_key(&["repo", "path", "symbol", "commit", "lines"])
                .is_none()
                .then(|| code(repo, path, text(m, "symbol")))
        } else if m.len() == 2 {
            Some(
                ObjectBuilder::new()
                    .field("kind", "commit")
                    .field("repo", repo)
                    .field("commit", commit)
                    .build(),
            )
        } else {
            None
        }
    }
}

#[derive(Default)]
struct Found {
    touched: Vec<Value>,
    subject: Option<Value>,
    write: Option<Value>,
    // (count name, vaults needed to count one result) -> how many
    counts: BTreeMap<(String, Vec<String>), usize>,
}

impl Found {
    fn count(&mut self, name: &str, places: &[Value], n: usize) {
        let mut vaults = Vec::new();
        for p in places {
            if p["kind"].as_str() == Some("note") {
                let Some(vault) = p["vault"].as_str() else {
                    return;
                };
                vaults.push(vault.to_string());
            }
        }
        vaults.sort();
        vaults.dedup();
        let total = self.counts.entry((name.to_string(), vaults)).or_insert(0);
        *total = total.saturating_add(n);
    }

    fn touch(&mut self, p: Value) {
        if self.touched.len() < TOUCHED && !self.touched.contains(&p) {
            self.touched.push(p);
        }
    }

    fn walk(&mut self, value: &Value, depth: usize) {
        if depth == 0 || self.touched.len() >= TOUCHED {
            return;
        }
        if let Some(p) = place(value, false) {
            self.touch(p);
        } else if let Some(m) = value.as_object() {
            for (_, child) in m.entries() {
                self.walk(child, depth - 1);
            }
        } else if let Some(list) = value.as_array() {
            for child in list {
                self.walk(child, depth - 1);
            }
        }
    }

    fn answer(&mut self, tool: &str, answer: &Value) {
        let Some(m) = answer.as_object() else { return };
        match tool {
            "search" => {
                for hit in items(m, "hits") {
                    if let Some(p) = place(&hit["loc"], false) {
                        self.count("hits", std::slice::from_ref(&p), 1);
                        self.touch(p);
                    }
                }
            }
            "read" => {
                if let Some(p) = place(&answer["loc"], false) {
                    self.count(
                        "lines",
                        std::slice::from_ref(&p),
                        text(m, "text").unwrap_or("").lines().count(),
                    );
                    self.subject = Some(p);
                }
                for (k, v) in m.entries() {
                    if k != "loc" {
                        self.walk(v, 127);
                    }
                }
            }
            "links" => {
                for edge in items(m, "edges") {
                    let mut ends = Vec::new();
                    for key in ["from", "to"] {
                        if let Some(p) = place(&edge[key], true) {
                            ends.push(p);
                        }
                    }
                    if ends.len() == 2 {
                        self.count("edges", &ends, 1);
                    }
                    for p in ends {
                        self.touch(p);
                    }
                }
            }
            "symbol" => {
                self.count("hits", &[], items(m, "symbols").len());
                self.count("edges", &[], items(m, "edges").len());
                self.walk(answer, 128);
            }
            "history" => {
                self.count("hits", &[], items(m, "commits").len());
                self.walk(answer, 128);
            }
            "map" => self.walk(answer, 128),
            "note_append" => {
                if let (Some(vault), Some(path)) = (text(m, "vault"), text(m, "note")) {
                    let mut ids = Vec::new();
                    for w in items(m, "written") {
                        if let Some(id) = w["line_id"].as_str() {
                            if id.len() == 12 && exo_hash::is_lower_hex(id) {
                                ids.push(Value::from(id));
                            }
                        }
                    }
                    let p = note(Some(vault), path, None);
                    self.count("lines", std::slice::from_ref(&p), ids.len());
                    self.subject = Some(p);
                    self.write = Some(
                        ObjectBuilder::new()
                            .field("vault", vault)
                            .field("note", path)
                            .field("line_ids", Value::Array(ids))
                            .build(),
                    );
                }
            }
            _ => {}
        }
    }

    fn target(&self, tool: &str, args: &Map, caller: Option<&Caller>) -> Option<Value> {
        match tool {
            "links" | "read" => {
                if let Some(path) = text(args, "note") {
                    let mut vault = text(args, "vault");
                    if tool == "links" && vault.is_none() {
                        for p in &self.touched {
                            if p["note"].as_str() == Some(path) {
                                vault = p["vault"].as_str();
                                break;
                            }
                        }
                    }
                    return Some(note(vault, path, text(args, "line_id")));
                }
                let repo = text(args, "repo")?;
                Some(match text(args, "path") {
                    Some(path) => code(repo, path, text(args, "symbol")),
                    None => repository(repo),
                })
            }
            "note_append" => {
                let vault = text(args, "vault")
                    .map(str::to_string)
                    .or_else(|| caller.map(|c| default_write_vault(&c.chain).to_string()));
                Some(note(vault.as_deref(), text(args, "note")?, None))
            }
            "history" | "symbol" => {
                let repos = strings(args.get("repo"));
                let [repo] = repos.as_slice() else {
                    return None;
                };
                let path = text(args, "path")?;
                (!path.contains('*')).then(|| code(repo, path, text(args, "symbol")))
            }
            _ => None,
        }
    }
}

fn summary(
    tool: &str,
    args: &Map,
    answer: Option<&Value>,
    subject: Option<&Value>,
) -> Option<Value> {
    let mut vaults = Vec::new();
    let label = match tool {
        "search" => {
            let query = text(args, "query")?;
            let named = strings(args.get("vault"));
            let searched = answer.and_then(|v| v.get("vaults"));
            let notes =
                !args.contains_key("scope") || strings(args.get("scope")).contains(&"notes");
            if searched.is_none()
                && notes
                && (named.is_empty() || named.iter().any(|s| s.contains('*')))
            {
                return None;
            }
            for v in named {
                if !v.contains('*') {
                    vaults.push(Value::from(v));
                }
            }
            for v in strings(searched) {
                vaults.push(Value::from(v));
            }
            query.to_string()
        }
        "read" | "links" | "note_append" => {
            if let Some(path) = text(args, "note") {
                let vault = subject?["vault"].as_str()?;
                vaults.push(Value::from(vault));
                if tool == "note_append" {
                    format!("{vault}: {path}")
                } else {
                    path.to_string()
                }
            } else if let Some(anchor) = text(args, "anchor") {
                anchor.to_string()
            } else {
                let mut s = text(args, "repo")?.to_string();
                if let Some(path) = text(args, "path") {
                    s.push(':');
                    s.push_str(path);
                }
                if let Some(symbol) = text(args, "symbol") {
                    s.push('#');
                    s.push_str(symbol);
                }
                s
            }
        }
        "symbol" => text(args, "name")
            .or_else(|| text(args, "path"))?
            .to_string(),
        "map" => text(args, "node")?.to_string(),
        "history" => {
            let op = text(args, "op").unwrap_or("");
            let what = text(args, "query")
                .or_else(|| text(args, "symbol"))
                .or_else(|| text(args, "path"))
                .unwrap_or("");
            format!("{op} {what}").trim().to_string()
        }
        _ => return None,
    };
    (!label.is_empty()).then(|| {
        ObjectBuilder::new()
            .field("text", cut(&label, 200))
            .field("vaults", Value::Array(vaults))
            .build()
    })
}

pub fn record(
    root: &Path,
    caller: Option<&Caller>,
    client: Option<&str>,
    via: &str,
    session: &str,
    tool: &str,
    args: &Map,
    result: &ToolResult,
    elapsed: Duration,
) {
    let now = store::millis();
    let mut found = Found::default();
    if let Ok(answer) = result {
        found.answer(tool, answer);
    }
    let subject = found
        .subject
        .take()
        .or_else(|| found.target(tool, args, caller));
    let summary = summary(tool, args, result.as_ref().ok(), subject.as_ref());
    let mut counts = Vec::new();
    for ((name, vaults), n) in found.counts {
        counts.push(
            ObjectBuilder::new()
                .field("name", name)
                .field("n", n)
                .field(
                    "vaults",
                    Value::Array(vaults.into_iter().map(Value::from).collect()),
                )
                .build(),
        );
    }
    let error = result.as_ref().err().map(|e| {
        let message = without_root(&e.message, &root_texts(root));
        ObjectBuilder::new()
            .field("code", &e.code)
            .field("message", cut(&message, 300))
            .build()
    });
    let chain =
        caller.map(|c| Value::Array(c.chain.to_strings().into_iter().map(Value::from).collect()));
    let body = ObjectBuilder::new()
        .field("tool", cut(tool, 64))
        .field("ok", result.is_ok())
        .field("ms", u64::try_from(elapsed.as_millis()).unwrap_or(u64::MAX))
        .field(
            "transport",
            if matches!(via, "ui" | "http") {
                "http"
            } else {
                "stdio"
            },
        )
        .field_if(via == "ui", "via", "ui")
        .field_opt("chain", chain)
        .field_opt("client", client.map(|s| cut(s, 128)))
        .field_opt("summary", summary)
        .field("tallies", Value::Array(counts))
        .field_opt("subject", subject)
        .field("touched", Value::Array(found.touched))
        .field_opt("write", found.write)
        .field_opt("error", error)
        .build();
    store::enqueue(root, now, session, &body);
}
