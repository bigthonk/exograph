//! `status`, as far as this build can answer it: a port of the reference's
//! `src/mcp/tools/status.rs` for a root that has no index.
//!
//! Nothing in this build indexes, and no crate it depends on reads an index, so:
//!
//! - every configured repository is "configured, not indexed yet": one entry per
//!   tracked ref with `lag_seconds: null` and no `indexed`, and the repository counts
//!   as behind;
//! - the `vault` counts are all 0, as the reference answers before its catalog is built;
//! - `server`, `totals` and `author` are worked out in full.
//!
//! On a root nobody has synced this is the reference's answer byte for byte (the tests
//! compare). The crate that reads the index answers `status` itself through
//! [`crate::tools::ToolSet`], and this module is then not reached.

use exo_access::{Caller, VaultId, default_write_vault, reach};
use exo_config::Config;
use exo_json::{Map, ObjectBuilder, Value};
use exo_mcp::ToolError;

/// Exograph's version, reported in `--version`, in `serverInfo` and in `status`: the
/// workspace's (`rust/Cargo.toml`). Rattle's build takes it from `crate_env` in
/// `BUILD.bazel`, which `tests/version.rs` compares with the workspace's.
pub const VERSION: &str = env!("CARGO_PKG_VERSION");

/// The reference's `store::SCHEMA_VERSION`: the version of the index schema.
pub const INDEX_SCHEMA: u32 = 1;

/// Who is asking: the parts of a session that `status` reports.
#[derive(Clone, Copy, Debug)]
pub struct Session<'a> {
    /// `indexer` or `reader`.
    pub role: &'a str,
    pub caller: Option<&'a Caller>,
    /// The client's reported name and version, once known.
    pub client: Option<&'a str>,
    /// Why the `exograph.toml` on disk is not in force, when the server goes on with the
    /// last good one: `server.config_error`, left out when it is `None`.
    pub config_error: Option<&'a str>,
}

/// Matches one path segment against a pattern in which `*` stands for any run of
/// characters, possibly empty. No other character is special.
fn segment_match(pattern: &[u8], text: &[u8]) -> bool {
    let mut p = 0usize;
    let mut t = 0usize;
    let mut star: Option<(usize, usize)> = None;
    while t < text.len() {
        if p < pattern.len() && pattern[p] == b'*' {
            star = Some((p, t));
            p += 1;
        } else if p < pattern.len() && pattern[p] == text[t] {
            p += 1;
            t += 1;
        } else {
            match star {
                Some((sp, st)) => {
                    p = sp + 1;
                    t = st + 1;
                    star = Some((sp, st + 1));
                }
                None => return false,
            }
        }
    }
    while p < pattern.len() {
        if pattern[p] != b'*' {
            return false;
        }
        p += 1;
    }
    true
}

fn segments(s: &str) -> Vec<&str> {
    let mut out = Vec::new();
    for segment in s.split('/') {
        if !segment.is_empty() && segment != "." {
            out.push(segment);
        }
    }
    out
}

/// One entry of `Repos` from tools-v2.json against a repository id: `*` matches inside
/// one path segment, and the number of segments must be equal.
pub fn repo_glob_match(pattern: &str, repo_id: &str) -> bool {
    let p = segments(pattern);
    let r = segments(repo_id);
    if p.len() != r.len() {
        return false;
    }
    for i in 0..p.len() {
        if !segment_match(p[i].as_bytes(), r[i].as_bytes()) {
            return false;
        }
    }
    true
}

/// The configured repositories a `Repos` argument selects, in ascending id order and
/// without duplicates. `None` selects every configured repository. An entry without a
/// `*` that names no configured repository is `not_found`.
pub fn expand_repos(
    config: &Config,
    patterns: Option<&[String]>,
) -> Result<Vec<String>, ToolError> {
    let mut selected: Vec<String> = Vec::new();
    match patterns {
        None => {
            for repo in &config.repos {
                selected.push(repo.id.clone());
            }
        }
        Some(patterns) => {
            for pattern in patterns {
                let before = selected.len();
                for repo in &config.repos {
                    if repo_glob_match(pattern, &repo.id) {
                        selected.push(repo.id.clone());
                    }
                }
                if selected.len() == before && !pattern.contains('*') {
                    return Err(ToolError::not_found(&format!(
                        "no such repository: {pattern}"
                    )));
                }
            }
        }
    }
    selected.sort();
    selected.dedup();
    Ok(selected)
}

fn strings(values: &[String]) -> Value {
    let mut out = Vec::with_capacity(values.len());
    for value in values {
        out.push(Value::String(value.clone()));
    }
    Value::Array(out)
}

fn names(vaults: &[VaultId]) -> Vec<String> {
    let mut out = Vec::with_capacity(vaults.len());
    for vault in vaults {
        out.push(vault.to_string());
    }
    out
}

/// The vaults a caller reads, in text order (contract 7.3): the read reach of the
/// caller's chain, and nothing without a caller or for a chain that reaches nothing.
pub fn readable_vaults(config: &Config, caller: Option<&Caller>) -> Vec<String> {
    let caller = match caller {
        Some(caller) => caller,
        None => return Vec::new(),
    };
    match reach(&config.org, &caller.chain) {
        Ok(reach) => {
            let mut vaults = names(reach.read());
            vaults.sort();
            vaults
        }
        Err(_) => Vec::new(),
    }
}

/// The vaults a caller may write to (contract 7.3): its default vault first, when it
/// may write there, then the rest in text order.
pub fn writable_vaults(config: &Config, caller: Option<&Caller>) -> Vec<String> {
    let caller = match caller {
        Some(caller) => caller,
        None => return Vec::new(),
    };
    let reach = match reach(&config.org, &caller.chain) {
        Ok(reach) => reach,
        Err(_) => return Vec::new(),
    };
    let default = default_write_vault(&caller.chain);
    let mut rest: Vec<String> = Vec::new();
    for vault in reach.write() {
        if *vault != default {
            rest.push(vault.to_string());
        }
    }
    rest.sort();
    let mut out = Vec::with_capacity(rest.len().saturating_add(1));
    if reach.can_write(&default) {
        out.push(default.to_string());
    }
    for vault in rest {
        out.push(vault);
    }
    out
}

/// The author this session's writes would get, as contract 7.6 prints one. `None` when
/// the session's writes would be refused: no caller, or a chain that may not act.
fn author_json(config: &Config, session: &Session<'_>) -> Result<Option<Value>, ToolError> {
    let write_config = config.write_config();
    let author = match exo_write::authors::session_author(
        &write_config,
        session.caller,
        None,
        session.client,
    ) {
        Ok(author) => author,
        Err(e) => {
            if e.code() == "refused" {
                return Ok(None);
            }
            return Err(ToolError::new(e.code(), &e.to_string()));
        }
    };
    let mut owners = Map::new();
    for (agent, owner) in &author.owners {
        owners.insert(agent.clone(), Value::String(owner.clone()));
    }
    let mut out = ObjectBuilder::new()
        .field("actor", author.actor.as_str())
        .field("chain", strings(&author.chain))
        .field("id", author.id.as_str())
        .field("identity_trust", author.identity_trust.as_str())
        .field("kind", author.kind.as_str())
        .field("origin", author.origin.as_str())
        .field("owners", Value::Object(owners));
    if let Some(model) = &author.model {
        out = out.field("model", model.as_str());
    }
    if let Some(trust) = &author.model_trust {
        out = out.field("model_trust", trust.as_str());
    }
    if let Some(harness) = &author.harness {
        out = out.field("harness", harness.as_str());
    }
    if let Some(trust) = &author.harness_trust {
        out = out.field("harness_trust", trust.as_str());
    }
    Ok(Some(out.build()))
}

/// The whole of `status` for a root without an index. `patterns` is the `repo`
/// argument and `detailed` is `verbosity: detailed`.
pub fn status(
    config: &Config,
    session: &Session<'_>,
    patterns: Option<&[String]>,
    detailed: bool,
) -> Result<Value, ToolError> {
    let selected = expand_repos(config, patterns)?;
    let mut ids: Vec<&str> = Vec::with_capacity(config.repos.len());
    for repo in &config.repos {
        ids.push(repo.id.as_str());
    }
    ids.sort();
    let mut repos: Vec<Value> = Vec::new();
    let mut behind = 0u64;
    for id in &ids {
        // Not indexed yet, so behind, so listed whenever it is selected.
        behind = behind.saturating_add(1);
        if !selected.iter().any(|s| s == id) {
            continue;
        }
        if let Some(repo) = config.repo(id) {
            for name in &repo.refs {
                repos.push(
                    ObjectBuilder::new()
                        .field("repo", *id)
                        .field("ref", name.as_str())
                        .field("lag_seconds", Value::Null)
                        .build(),
                );
            }
        }
    }

    let mut server = ObjectBuilder::new()
        .field("version", VERSION)
        .field("schema", INDEX_SCHEMA)
        .field("role", session.role)
        .field("principal", config.principal.as_str());
    if let Some(caller) = session.caller {
        server = server
            .field("agent", caller.actor().name())
            .field("chain", strings(&caller.chain.to_strings()))
            .field("identity_trust", caller.trust.as_str());
    }
    let mut server = server
        .field("vaults", strings(&readable_vaults(config, session.caller)))
        .field(
            "write_vaults",
            strings(&writable_vaults(config, session.caller)),
        );
    if let Some(why) = session.config_error {
        server = server.field("config_error", why);
    }
    let server = server.build();

    let totals = ObjectBuilder::new()
        .field("repos", ids.len())
        .field("behind", behind)
        .field("max_lag_seconds", 0u64)
        .build();
    let vault = ObjectBuilder::new()
        .field("notes", 0u64)
        .field("lines", 0u64)
        .field("defects", 0u64)
        .field("drifted", 0u64)
        .field("rejected_authors", 0u64)
        .field(
            "skipped",
            ObjectBuilder::new()
                .field("oversize", 0u64)
                .field("unreadable", 0u64)
                .build(),
        )
        .build();

    let mut out = ObjectBuilder::new()
        .field("server", server)
        .field("totals", totals)
        .field("repos", Value::Array(repos))
        .field("vault", vault);
    if detailed {
        if let Some(author) = author_json(config, session)? {
            out = out.field("author", author);
        }
    }
    Ok(out.build())
}

/// `status` from the validated arguments of a call.
pub fn run(config: &Config, session: &Session<'_>, args: &Map) -> Result<Value, ToolError> {
    let mut patterns: Option<Vec<String>> = None;
    if let Some(Value::Array(items)) = args.get("repo") {
        let mut list = Vec::with_capacity(items.len());
        for item in items {
            if let Some(text) = item.as_str() {
                list.push(text.to_string());
            }
        }
        patterns = Some(list);
    }
    let detailed = match args.get("verbosity") {
        Some(Value::String(v)) => v == "detailed",
        _ => false,
    };
    status(config, session, patterns.as_deref(), detailed)
}
