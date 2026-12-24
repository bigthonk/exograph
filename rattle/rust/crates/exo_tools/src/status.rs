//! The `status` tool: index freshness, sizes and the caller's vaults. The reference's
//! `src/mcp/tools/status.rs`.
//!
//! `exo_cli::status` gives the parts that need no index (`server`, `author`); this
//! module gives `repos`, `totals` and `vault` from the index files.
//!
//! `lag_seconds` is how long a ref has been behind its remote, from the repository's
//! remote file (`remote.rs`), as the reference reads its poller's columns:
//!
//! | State of a ref | `indexed` | `lag_seconds` | Behind |
//! |---|---|---|---|
//! | configured, not indexed yet | absent | `null` | yes |
//! | indexed, remote never checked | set | `null` | no |
//! | indexed, the remote's head is the indexed one | set | `0` | no |
//! | indexed, the remote's head differs | set | seconds since that was first seen, at least 1 | yes |
//!
//! A repository is behind when any of its refs is, and when its last clone, fetch,
//! remote check or index pass failed: its `lag_seconds` is then at least the time since
//! that failure was first seen, and every entry of the repository, indexed or not, says
//! why and since when in `sync_error` ([`crate::remote::sync_error`], issue #555). The
//! member says that a failure is on record for the repository and nothing of one ref:
//! `lag_seconds: null` is still only "not known" (a ref that is not indexed, or one
//! whose remote was not seen at a commit yet), whether the member is beside it or not.
//! At `detailed`, an entry whose remote was checked also says what the remote was at
//! (`remote`) and when (`checked_at`).
//! So is one whose URL changed in the config and that was not synced since
//! ([`crate::remote::moved`]): what the remote file says the refs were at is of the remote
//! before, and none of that is shown. A failure it records stays in force, as the
//! reference keeps a repository's failure apart from what its refs were seen at.
//!
//! `server.config_error` says why the `exograph.toml` on disk is not in force, when the
//! server goes on with the last good one (issue #329).

use exo_json::{ObjectBuilder, Value};
use exo_mcp::ToolError;
use exo_notes::gate::Gate;

use crate::Ctx;
use crate::call::Call;
use crate::err::Result;
use crate::store::{self, find_head};
use exo_history::when::format_rfc3339;

pub fn run(ctx: &mut Ctx<'_>, call: &Call<'_>) -> Result<Value> {
    match answer(ctx, call) {
        Ok(answer) => Ok(answer),
        // There is no `config_error` in a failure of the index, so its message says
        // that the config on disk is not in force.
        Err(e) => match ctx.config_error {
            Some(refused) => Err(with_note(
                e,
                &format!("the config is not in force: {refused}"),
            )),
            None => Err(e),
        },
    }
}

/// A failure of the index (`not_indexed`, `internal`) with `note` after its message.
/// Any other error as it is.
pub fn with_note(e: ToolError, note: &str) -> ToolError {
    if e.code != "not_indexed" && e.code != "internal" {
        return e;
    }
    ToolError {
        code: e.code,
        message: format!("{}; {note}", e.message),
        extra: e.extra,
    }
}

fn answer(ctx: &mut Ctx<'_>, call: &Call<'_>) -> Result<Value> {
    let who = exo_cli::status::Session {
        role: ctx.role,
        caller: ctx.caller,
        client: ctx.client.as_deref(),
        config_error: ctx.config_error,
    };
    let base = exo_cli::status::run(ctx.config, &who, call.args)?;
    let patterns = call.strings("repo");
    let selected = crate::support::expand_repos(ctx.config, patterns.as_deref())?;
    let named = patterns.is_some();
    let detailed = call.detailed();

    let mut ids: Vec<&str> = Vec::with_capacity(ctx.config.repos.len());
    for repo in &ctx.config.repos {
        ids.push(repo.id.as_str());
    }
    ids.sort();
    let mut repos: Vec<Value> = Vec::new();
    let mut behind = 0u64;
    let mut max_lag = 0u64;
    let now = store::now_unix();
    // The texts the root is known by, looked up when the first failure is shown.
    let mut roots: Option<Vec<String>> = None;
    for id in &ids {
        let configured = match ctx.config.repo(id) {
            Some(repo) => repo,
            None => continue,
        };
        let is_selected = selected.iter().any(|s| s == id);
        // The record of the remote is read before the heads, as the reference reads
        // its catalog before a repository's heads: a sync writes the heads first and
        // the record after, so a record read first is never of a sync later than the
        // heads it is shown with.
        let recorded = crate::remote::read(ctx.root_dir, id);
        let state = store::read_state(ctx.root_dir, id);
        let (heads, counts) = match &state {
            Some(state) => (state.heads.as_slice(), Some(state.counts)),
            None => (&[][..], None),
        };
        // Indexed from another URL than the config has now: what is known of the remote
        // is of the one before, and the one it has now has not been asked yet.
        // The record says itself which URL it is of, so both come from one read.
        let moved = recorded.is_of_another(&configured.url);
        // Its failure stays, as the reference keeps a repository's failure apart from
        // what its refs were seen at: that the remote could not be asked since then is
        // true of the repository, whichever URL it was.
        let remote = if moved {
            crate::remote::RemoteState {
                error: recorded.error,
                ..Default::default()
            }
        } else {
            recorded
        };
        let failing_since = match &remote.error {
            Some((since, _)) => Some(*since),
            None => None,
        };
        // Why it failed and since when, on every entry of the repository at either
        // verbosity: a repository that fails is behind, so it is listed.
        let sync_error = match &remote.error {
            Some((since, message)) => {
                if roots.is_none() {
                    roots = Some(exo_cli::tools::root_texts(ctx.root_dir));
                }
                let known = match &roots {
                    Some(roots) => roots.as_slice(),
                    None => &[],
                };
                Some(crate::remote::sync_error(*since, message, known))
            }
            None => None,
        };
        let mut entries: Vec<Value> = Vec::new();
        let mut repo_behind = failing_since.is_some() || moved;
        for (position, head) in heads.iter().enumerate() {
            let seen = remote.find(&head.ref_name);
            let mut lag = crate::remote::lag_seconds(&head.commit, seen, now);
            if let Some(since) = failing_since {
                // The remote could not be asked or fetched since then, so the index
                // may be that far behind it.
                let unknown_for = crate::remote::seconds_since(since, now);
                let known = lag.unwrap_or_default();
                lag = Some(known.max(unknown_for));
            }
            if let Some(lag) = lag {
                if lag > 0 {
                    repo_behind = true;
                }
                max_lag = max_lag.max(lag);
            }
            let mut entry = ObjectBuilder::new()
                .field("repo", *id)
                .field("ref", head.ref_name.as_str())
                .field("indexed", head.commit.to_hex())
                .field(
                    "lag_seconds",
                    match lag {
                        Some(lag) => Value::from(lag),
                        None => Value::Null,
                    },
                );
            if let Some(failure) = &sync_error {
                entry = entry.field("sync_error", failure.clone());
            }
            if detailed && is_selected {
                entry = entry.field("indexed_at", format_rfc3339(head.indexed_at));
                if let Some(seen) = seen {
                    entry = entry
                        .field("remote", seen.remote.to_hex())
                        .field("checked_at", format_rfc3339(seen.checked_at));
                }
                if position == 0 {
                    if let Some(c) = &counts {
                        let mut skipped = ObjectBuilder::new()
                            .field("binary", c.skipped_binary)
                            .field("oversize", c.skipped_oversize)
                            .field("not_utf8", c.skipped_not_utf8);
                        if c.skipped_commits > 0 {
                            skipped = skipped.field("commits", c.skipped_commits);
                        }
                        entry = entry
                            .field("blobs", c.blobs)
                            .field("text_bytes", c.text_bytes)
                            .field("symbols", c.symbols)
                            .field("commits", c.commits)
                            .field("skipped", skipped.build());
                    }
                }
            }
            entries.push(entry.build());
        }
        for name in &configured.refs {
            if find_head(heads, Some(name)).is_none() {
                repo_behind = true;
                let mut entry = ObjectBuilder::new()
                    .field("repo", *id)
                    .field("ref", name.as_str())
                    .field("lag_seconds", Value::Null);
                if let Some(failure) = &sync_error {
                    entry = entry.field("sync_error", failure.clone());
                }
                entries.push(entry.build());
            }
        }
        if repo_behind {
            behind = behind.saturating_add(1);
        }
        if is_selected && (detailed || named || repo_behind) {
            for entry in entries {
                repos.push(entry);
            }
        }
    }

    // The vault counts are of the vaults the caller may read.
    ctx.notes.refresh(ctx.root_dir, ctx.config)?;
    let documents = ctx.notes.documents();
    let repo_ids = ctx.repo_ids();
    let snapshot = ctx.notes.snapshot(&documents, &repo_ids)?;
    let reach = ctx.reach();
    let gate = Gate::new(&snapshot, &reach);
    let counts = gate.counts();
    // Anchors whose drift is not `none`, among the notes the caller may read.
    let mut targets = Vec::new();
    for (_, anchor) in exo_notes::readset::anchors(&gate, None, None) {
        targets.push(exo_notes::drift::Target::of_anchor(&anchor));
    }
    let mut engine =
        crate::drift::DriftEngine::new(ctx.root_dir, ctx.config, &mut *ctx.views, &mut *ctx.drift);
    let drifted = crate::drift::drifted(&mut engine, &targets);
    let mut vault = ObjectBuilder::new()
        .field("notes", counts.notes)
        .field("lines", counts.lines)
        .field("defects", counts.defects)
        .field("drifted", drifted)
        .field("rejected_authors", counts.rejected_authors)
        .field(
            "skipped",
            ObjectBuilder::new()
                .field("oversize", counts.oversize)
                .field("unreadable", counts.unreadable)
                .build(),
        );
    // Hosted: the commit ticks in a row that failed, over the same vaults; left out at 0.
    if let Some(pending) = ctx.pending {
        let failed = pending.failed_commits(&ctx.readable_vaults());
        if failed > 0 {
            vault = vault.field("failed_commits", failed);
        }
    }
    let vault = vault.build();

    let totals = ObjectBuilder::new()
        .field("repos", ids.len())
        .field("behind", behind)
        .field("max_lag_seconds", max_lag)
        .build();

    let mut out = match base {
        Value::Object(map) => map,
        _ => return Err(crate::err::internal("status is not an object")),
    };
    out.insert("totals", totals);
    out.insert("repos", Value::Array(repos));
    out.insert("vault", vault);
    Ok(Value::Object(out))
}
