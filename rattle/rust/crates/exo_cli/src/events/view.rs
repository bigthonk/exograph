//! The chain decides whose calls are visible. Current read access decides which
//! places, counts and summaries of those calls are visible (UI design 8.6).

use std::path::Path;

use exo_access::{Caller, DirStore, Reach, VaultId, credential, owner_of, reach};
use exo_config::Config;
use exo_json::{Map, ObjectBuilder, Value};
use exo_mcp::ToolError;

use super::{items, record, store::Row, text};

#[derive(PartialEq)]
pub(super) struct Viewer {
    chain: Vec<Value>,
    agents: Vec<String>,
    reach: Reach,
    include_ui: bool,
}

impl Viewer {
    pub fn load(
        root: &Path,
        caller: &Caller,
        token: Option<&str>,
        include_ui: bool,
    ) -> Result<Self, ToolError> {
        if let Some(token) = token {
            let valid =
                credential::authenticate(&DirStore::new(root), token, crate::serve::now_unix());
            if !valid.is_some_and(|c| c.chain == caller.chain) {
                return Err(ToolError::refused(
                    "the credential is no longer valid: revoked, expired, or a parent of it is",
                ));
            }
        }
        let config = Config::load(root)
            .map_err(|_| ToolError::internal("could not load the organisation"))?;
        let chain = &caller.chain;
        let access = reach(&config.org, chain).map_err(|e| crate::tools::tool_error(&e))?;
        let first = chain.for_whom();
        let mut agents = Vec::new();
        if chain.len() == 1 && first.is_person() {
            for name in config.agents.keys() {
                if owner_of(&config.org, name).is_ok_and(|owner| owner == *first) {
                    agents.push(format!("agent:{name}"));
                }
            }
        }
        Ok(Self {
            chain: chain.to_strings().into_iter().map(Value::from).collect(),
            agents,
            reach: access,
            include_ui,
        })
    }

    fn reads(&self, vault: &Value) -> bool {
        match vault.as_str().and_then(|s| VaultId::parse(s).ok()) {
            Some(id) => self.reach.can_read(&id),
            None => false,
        }
    }

    fn place(&self, p: &Value) -> bool {
        match p["kind"].as_str() {
            Some("note") => self.reads(&p["vault"]),
            Some("repo" | "code" | "commit") => true,
            _ => false,
        }
    }

    fn scope(&self, value: &Value) -> bool {
        value["vaults"]
            .as_array()
            .is_some_and(|vaults| vaults.iter().all(|v| self.reads(v)))
    }

    fn counts(&self, tool: &str, m: &Map) -> Option<Value> {
        let keys: &[&str] = match tool {
            "search" | "history" => &["hits"],
            "links" => &["edges"],
            "symbol" => &["hits", "edges"],
            "read" | "note_append" => &["lines"],
            _ => return None,
        };
        let mut out = Map::new();
        for key in keys {
            let mut n = 0u64;
            for tally in items(m, "tallies") {
                if tally["name"].as_str() == Some(*key) && self.scope(tally) {
                    n = n.saturating_add(tally["n"].as_u64().unwrap_or(0));
                }
            }
            out.insert(*key, n);
        }
        Some(Value::Object(out))
    }

    /// Project into a new object. Private fields like tally scopes must never
    /// pass through even if some future writer adds more fields to the file.
    pub fn event(&self, row: &Row<'_>) -> Option<Value> {
        let body = exo_json::parse_bytes_with_depth(row.body.as_bytes(), 12).ok()?;
        let m = body.as_object()?;
        let chain = body["chain"].as_array()?;
        let first = chain.first()?.as_str()?;
        let own = chain == self.chain.as_slice();
        if !own
            && (self.chain.len() != 1
                || (chain.first() != self.chain.first()
                    && !self.agents.iter().any(|agent| agent == first)))
        {
            return None;
        }
        let ui = text(m, "via") == Some("ui");
        if ui && own && !self.include_ui {
            return None;
        }
        let tool = text(m, "tool")?;
        let ok = body["ok"].as_bool()?;
        let session = exo_json::parse_bytes_with_depth(row.session.as_bytes(), 0).ok()?;
        let seconds = exo_access::format_rfc3339((row.time / 1000) as i64);
        let time = format!("{}.{:03}Z", seconds.trim_end_matches('Z'), row.time % 1000);
        let mut event = ObjectBuilder::new()
            .field("seq", row.seq)
            .field("t", time)
            .field("session", session.as_str()?)
            .field("tool", tool)
            .field("ok", ok)
            .field("ms", body["ms"].as_u64()?)
            .field("transport", text(m, "transport")?)
            .field_if(ui, "via", "ui")
            .field("chain", body["chain"].clone())
            .field_opt("client", text(m, "client"))
            .into_map();
        let summary = &body["summary"];
        if self.scope(summary) {
            if let Some(label) = summary["text"].as_str() {
                event.insert("args_summary", label);
            }
        }
        if ok {
            if let Some(counts) = self.counts(tool, m) {
                event.insert("counts", counts);
            }
        }
        if self.place(&body["subject"]) {
            event.insert("subject", body["subject"].clone());
        }
        let mut touched = Vec::new();
        for p in items(m, "touched").iter().take(record::TOUCHED) {
            if self.place(p) {
                let mut visible = p.as_object()?.clone();
                if tool == "search" {
                    // Place serializes rank after note fields and before code fields.
                    visible.insert("rank", touched.len() + 1);
                    for key in ["repo", "path", "symbol", "commit"] {
                        if let Some(value) = visible.remove(key) {
                            visible.insert(key, value);
                        }
                    }
                }
                touched.push(Value::Object(visible));
            }
        }
        if !touched.is_empty() {
            event.insert("touched", Value::Array(touched));
        }
        if self.reads(&body["write"]["vault"]) {
            event.insert("write", body["write"].clone());
        }
        if let Some(error) = body["error"].as_object() {
            let mut out = Map::new();
            out.insert("code", text(error, "code")?);
            if own {
                out.insert("message", text(error, "message")?);
            }
            event.insert("error", out);
        }
        Some(Value::Object(event))
    }
}
