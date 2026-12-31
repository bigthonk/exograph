//! `status`: the indexed commit and lag of each repository, and the state of the vault
//! index.
//!
//! # What `run` returns
//!
//! [`StatusResult`] (contract 3.2). `status` is the one tool that reports `state`: it
//! reads the clock and the poller's columns, so its answer is not part of the
//! rebuild-equality rule.
//!
//! - `server`: the binary's version, the schema version, whether this process is the
//!   `indexer` or a `reader`, the root's principal (the organisation), and
//!   the caller the process was started with: the actor's name under `agent`, the
//!   `chain` and its `identity_trust` (contract 7.6); `vaults`, the vaults the caller
//!   reads, and `write_vaults`, those it may write to, the default of `note_append`
//!   first. `config_error` says why the `exograph.toml` on disk is not in force, when
//!   the server goes on with the last good one.
//! - `totals`: over every configured repository, whatever `repo` selects: how many there
//!   are, how many are behind, and the largest known lag.
//! - `repos`: one [`RepoStatus`] per repository and tracked ref, by repository id and
//!   then in tracked order (the default ref first). At `concise` only the repositories
//!   that are behind, or all those `repo` selects when it is given; at `detailed` every
//!   selected repository.
//! - `vault`: the counts of the last vault pass, from the catalog: the sum over the
//!   vaults the caller reads, so that no other vault shows. All 0 before the catalog
//!   is built; a catalog that is there and cannot be read is `internal`, and one that
//!   is damaged or built by another version, waiting to be rebuilt, is `not_indexed`,
//!   because its counts are not known.
//!   In hosted mode `failed_commits` adds, over the same vaults, the commit ticks in
//!   a row that failed since each vault's last commit (contract 7.7); left out when 0.
//! - `author` (`detailed`): the author record this session's writes would get.
//!
//! # Lag
//!
//! The indexed head comes from the shard's `head` table, which is authoritative; what
//! the remote had comes from the poller's columns of `repo_ref` in the catalog.
//!
//! | State of a ref | `indexed` | `lag_seconds` | Behind |
//! |---|---|---|---|
//! | configured, not indexed yet | absent | `null` | yes |
//! | indexed, remote never checked | set | `null` | no |
//! | indexed, the remote's head is the indexed one | set | `0` | no |
//! | indexed, the remote's head differs | set | seconds since that was first seen, at least 1 | yes |
//!
//! A repository is behind when any of its refs is. A repository whose last clone,
//! fetch or remote check failed is behind as well, whatever its refs say: its
//! `lag_seconds` is then at least the time since that failure was first seen, because
//! the index may be that far behind a remote nobody could ask. The contract has no
//! field for the reason; it is on the server's standard error.
//! So is one whose URL changed until the catalog has the new one: what it holds of the
//! remote before is not shown.
//!
//! # Already checked before `run`
//!
//! By the schema: `repo` is a non-empty list of non-empty strings without repeats;
//! `verbosity` is set. An entry of `repo` without `*` that names no configured
//! repository is `not_found`.

use std::collections::{BTreeMap, BTreeSet};

use rusqlite::Connection;

use crate::access::Caller;
use crate::error::{Error, Result};
use crate::mcp::Ctx;
use crate::mcp::support::{Call, expand_repos};
use crate::mcp::types::{
    Author, RepoStatus, Role, ServerInfo, SkippedCounts, StatusResult, Totals, VaultStatus,
};
use crate::store::{Head, Root, SCHEMA_VERSION, Shard, db, find_head, heads, meta_count};
use crate::util::{Oid, format_rfc3339, now_unix};

/// Who is asking: the parts of a session that `status` reports.
#[derive(Clone, Copy, Debug)]
pub struct Session<'a> {
    pub role: Role,
    pub caller: Option<&'a Caller>,
    /// The client's reported name and version, once known.
    pub client: Option<&'a str>,
}

/// Works out the author a write of this session would be attributed to: root, caller,
/// client. `refused` and `not_indexed` mean "none", and leave `author` out.
pub type AuthorOf<'a> = &'a dyn Fn(&Root, Option<&Caller>, Option<&str>) -> Result<Author>;

pub(crate) fn run(ctx: &mut Ctx, call: &Call<'_>) -> Result<StatusResult> {
    let answer = answer(ctx, call);
    // There is no `config_error` in a failure of the index. Its rebuild may be waiting for
    // the config, so its message says that this is not in force.
    answer.map_err(|e| match ctx.root.config_refused() {
        Some(refused) => with_note(e, &format!("the config is not in force: {refused}")),
        None => e,
    })
}

/// A failure of the index with `note` after its message; its code, and whether it tells of
/// damage, stay. Any other error as it is.
fn with_note(e: Error, note: &str) -> Error {
    match e {
        Error::NotIndexed(why) => Error::NotIndexed(format!("{why}; {note}")),
        Error::Sqlite(rusqlite::Error::SqliteFailure(failure, why)) => {
            let why = why.unwrap_or_else(|| failure.to_string());
            let why = Some(format!("{why}; {note}"));
            Error::Sqlite(rusqlite::Error::SqliteFailure(failure, why))
        }
        e if e.is_contract_code() => e,
        e => Error::Internal(format!("{e}; {note}")),
    }
}

fn answer(ctx: &mut Ctx, call: &Call<'_>) -> Result<StatusResult> {
    answer_with_catalog(ctx, call, |views, root| views.catalog_if_present(root))
}

fn answer_with_catalog(
    ctx: &mut Ctx,
    call: &Call<'_>,
    open_catalog: impl for<'a> FnOnce(
        &'a mut crate::mcp::Views,
        &'a Root,
    ) -> Result<Option<&'a Connection>>,
) -> Result<StatusResult> {
    let patterns = call.strings("repo");
    let session = Session {
        role: ctx.role,
        caller: ctx.caller.as_ref(),
        client: ctx.client.as_deref(),
    };
    // A catalog that is not built yet is a state to report, not a failure of `status`.
    // One that is there and cannot be read, or waits to be rebuilt, is: its counts are
    // not known, and an empty vault would be a false answer.
    let catalog = match open_catalog(&mut ctx.views, &ctx.root) {
        Ok(conn) => conn,
        Err(e) if is_uninitialized_schema(&e) => None,
        Err(e) => return Err(e),
    };
    let mut result = status(
        &ctx.root,
        catalog,
        &session,
        patterns.as_deref(),
        call.detailed(),
        now_unix(),
        &session_author,
    )?;
    if let Some(commits) = &ctx.commits {
        result.vault.failed_commits = commits.failed_commits(&ctx.vaults());
    }
    Ok(result)
}

/// True when SQLite reported its generic error (`SQLITE_ERROR`, e.g. "no such table:
/// meta" on an empty database whose schema has not been written yet). Preserves the
/// pre-existing `ErrorCode::Unknown` handling without changing any deterministic
/// answer in the frozen original package.
fn is_uninitialized_schema(e: &Error) -> bool {
    matches!(
        e,
        Error::Sqlite(rusqlite::Error::SqliteFailure(failure, _))
            if failure.code == rusqlite::ErrorCode::Unknown
    )
}

/// The author of this session's writes, as the vault would record it.
///
/// The model is not known before a write: `note_append` takes it as an argument, and it
/// is part of the author id unless the config pins one. `status` therefore shows the
/// author of a write made without a `model` argument.
fn session_author(root: &Root, caller: Option<&Caller>, client: Option<&str>) -> Result<Author> {
    crate::vault::session_author(root, caller, None, client)
}

/// What the poller last recorded for one tracked ref (`repo_ref`, the `state` columns).
#[derive(Clone, Copy, Debug, Default)]
struct RefState {
    remote: Option<Oid>,
    checked_at: Option<i64>,
    behind_since: Option<i64>,
}

fn ref_states(catalog: &Connection) -> Result<BTreeMap<(String, String), RefState>> {
    let mut stmt = catalog.prepare(
        "SELECT r.name, f.ref_name, f.remote_head, f.checked_at, f.behind_since
         FROM repo_ref f JOIN repo r ON r.id = f.repo_id",
    )?;
    let rows = stmt.query_map([], |r| {
        Ok((
            (r.get::<_, String>(0)?, r.get::<_, String>(1)?),
            RefState {
                remote: r.get(2)?,
                checked_at: r.get(3)?,
                behind_since: r.get(4)?,
            },
        ))
    })?;
    Ok(rows.collect::<rusqlite::Result<_>>()?)
}

/// The repositories the catalog has under another URL than the config: they were not
/// synced since that changed, and the states of their refs are of the remote before.
fn moved_repos(root: &Root, catalog: &Connection) -> Result<BTreeSet<String>> {
    let mut stmt = catalog.prepare("SELECT name, url FROM repo")?;
    let rows = stmt.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?;
    let rows: Vec<(String, String)> = rows.collect::<rusqlite::Result<_>>()?;
    let moved = |(id, url): &(String, String)| {
        let listed = root.config.repo(id);
        listed.is_some_and(|repo| repo.url != *url)
    };
    Ok(rows.into_iter().filter(moved).map(|(id, _)| id).collect())
}

/// `lag_seconds` of an indexed ref: see the table at the top of this file.
fn lag_seconds(head: &Head, state: Option<&RefState>, now: i64) -> Option<u64> {
    let state = state?;
    let checked_at = state.checked_at?;
    if state.remote == Some(head.commit) {
        return Some(0);
    }
    // The remote was seen at another commit. `behind_since` is when that was first
    // seen; a row without it was last written while the two were equal.
    let since = state.behind_since.unwrap_or(checked_at);
    Some(now.saturating_sub(since).max(1) as u64)
}

/// The counts of one shard, for the entry of its default ref.
struct ShardCounts {
    blobs: u64,
    text_bytes: u64,
    symbols: u64,
    commits: u64,
    skipped: SkippedCounts,
}

fn shard_counts(conn: &Connection) -> Result<ShardCounts> {
    let count = |sql: &str| -> Result<u64> {
        let n: i64 = conn.query_row(sql, [], |r| r.get(0))?;
        Ok(n.max(0) as u64)
    };
    Ok(ShardCounts {
        blobs: count("SELECT count(*) FROM blob")?,
        text_bytes: count("SELECT coalesce(sum(bytes), 0) FROM blob WHERE text = 1")?,
        symbols: count("SELECT count(*) FROM sym")?,
        commits: count("SELECT count(*) FROM commits")?,
        skipped: SkippedCounts {
            binary: meta_count(conn, db::META_SKIPPED_BINARY)?,
            oversize: meta_count(conn, db::META_SKIPPED_OVERSIZE)?,
            // Paths that are not UTF-8 have no field of their own in the contract; they
            // are counted with the contents that are not UTF-8 (docs/ASSUMPTIONS.md).
            not_utf8: meta_count(conn, db::META_SKIPPED_NOT_UTF8)?
                + meta_count(conn, db::META_SKIPPED_PATHS)?,
            commits: crate::history::skipped_commits(conn)?,
        },
    })
}

/// One repository: its entries, and whether it is behind.
struct RepoReport {
    entries: Vec<RepoStatus>,
    behind: bool,
}

fn repo_report(
    root: &Root,
    repo_id: &str,
    configured_refs: &[String],
    states: &BTreeMap<(String, String), RefState>,
    failing_since: Option<i64>,
    detailed: bool,
    now: i64,
) -> RepoReport {
    // A shard that cannot be opened or read (missing, being created, built by another
    // version) is a repository that is not indexed yet.
    let shard = Shard::open_ro(root, repo_id).ok();
    let indexed: Vec<Head> = shard
        .as_ref()
        .and_then(|shard| heads(&shard.conn).ok())
        .unwrap_or_default();
    let counts = match (&shard, detailed, indexed.is_empty()) {
        (Some(shard), true, false) => shard_counts(&shard.conn).ok(),
        _ => None,
    };

    let mut entries = Vec::new();
    for (position, head) in indexed.iter().enumerate() {
        let state = states.get(&(repo_id.to_string(), head.ref_name.clone()));
        let mut lag = lag_seconds(head, state, now);
        if let Some(since) = failing_since {
            // The remote could not be asked or fetched since then, so the index may be
            // that far behind it.
            let unknown_for = now.saturating_sub(since).max(1) as u64;
            lag = Some(lag.unwrap_or(0).max(unknown_for));
        }
        let mut entry = RepoStatus {
            repo: repo_id.to_string(),
            ref_: head.ref_name.clone(),
            indexed: Some(head.commit),
            lag_seconds: lag,
            indexed_at: None,
            remote: None,
            checked_at: None,
            blobs: None,
            text_bytes: None,
            symbols: None,
            commits: None,
            skipped: None,
        };
        if detailed {
            entry.indexed_at = Some(format_rfc3339(head.indexed_at));
            entry.remote = state.and_then(|s| s.remote);
            entry.checked_at = state.and_then(|s| s.checked_at).map(format_rfc3339);
            // The counts describe the repository's index as a whole, so they stand once,
            // on the entry of its default ref.
            if position == 0
                && let Some(counts) = &counts
            {
                entry.blobs = Some(counts.blobs);
                entry.text_bytes = Some(counts.text_bytes);
                entry.symbols = Some(counts.symbols);
                entry.commits = Some(counts.commits);
                entry.skipped = Some(counts.skipped.clone());
            }
        }
        entries.push(entry);
    }
    // A configured ref with no indexed head: never synced, or not in the mirror.
    for name in configured_refs {
        if find_head(&indexed, Some(name)).is_none() {
            entries.push(RepoStatus {
                repo: repo_id.to_string(),
                ref_: name.clone(),
                indexed: None,
                lag_seconds: None,
                indexed_at: None,
                remote: None,
                checked_at: None,
                blobs: None,
                text_bytes: None,
                symbols: None,
                commits: None,
                skipped: None,
            });
        }
    }
    let behind = failing_since.is_some()
        || entries
            .iter()
            .any(|e| e.indexed.is_none() || e.lag_seconds.is_some_and(|lag| lag > 0));
    RepoReport { entries, behind }
}

/// The whole of `status`, with everything it depends on passed in: the catalog (when
/// there is one), the session, the clock, and the function that names the session's
/// author.
pub fn status(
    root: &Root,
    catalog: Option<&Connection>,
    session: &Session<'_>,
    patterns: Option<&[String]>,
    detailed: bool,
    now: i64,
    author_of: AuthorOf<'_>,
) -> Result<StatusResult> {
    let selected: BTreeSet<String> = expand_repos(&root.config, patterns)?.into_iter().collect();
    let named = patterns.is_some();
    // One snapshot, so that no answer of a remote is shown for the URL of another.
    let (mut states, moved, failing) = match catalog {
        Some(conn) => {
            let snapshot = conn.unchecked_transaction()?;
            (
                ref_states(&snapshot)?,
                moved_repos(root, &snapshot)?,
                db::sync_errors(&snapshot)?,
            )
        }
        None => Default::default(),
    };
    states.retain(|(id, _), _| !moved.contains(id));

    let mut configured: Vec<_> = root.config.repos.iter().collect();
    configured.sort_by(|a, b| a.id.cmp(&b.id));
    let mut totals = Totals {
        repos: configured.len() as u64,
        ..Default::default()
    };
    let mut repos = Vec::new();
    for repo in configured {
        let is_selected = selected.contains(&repo.id);
        // Counts are read only for a repository that will be listed.
        let mut report = repo_report(
            root,
            &repo.id,
            &repo.refs,
            &states,
            failing.get(&repo.id).map(|(since, _)| *since),
            detailed && is_selected,
            now,
        );
        // The remote it has now has not been asked yet, as far as the catalog knows.
        report.behind |= moved.contains(&repo.id);
        if report.behind {
            totals.behind += 1;
        }
        for entry in &report.entries {
            totals.max_lag_seconds = totals.max_lag_seconds.max(entry.lag_seconds.unwrap_or(0));
        }
        if is_selected && (detailed || named || report.behind) {
            repos.extend(report.entries);
        }
    }

    let readable = crate::mcp::readable_vaults(root, session.caller);
    let vault = match catalog {
        Some(conn) => {
            let by_vault = crate::vault::vault_stats_by_vault(conn)?;
            let mut sum = VaultStatus::default();
            for id in &readable {
                if let Some(v) = by_vault.get(&id.to_string()) {
                    sum.notes += v.notes;
                    sum.lines += v.lines;
                    sum.defects += v.defects;
                    sum.drifted += v.drifted;
                    sum.rejected_authors += v.rejected_authors;
                    sum.skipped.oversize += v.oversize;
                    sum.skipped.unreadable += v.unreadable;
                }
            }
            sum
        }
        None => VaultStatus::default(),
    };

    let author = if detailed {
        match author_of(root, session.caller, session.client) {
            Ok(author) => Some(author),
            // No agent, an agent the config does not list, or no vault stage: this
            // session's writes would be refused, so there is no author to show.
            Err(Error::Refused(_) | Error::NotIndexed(_)) => None,
            Err(e) => return Err(e),
        }
    } else {
        None
    };

    Ok(StatusResult {
        server: ServerInfo {
            version: env!("CARGO_PKG_VERSION").to_string(),
            schema: SCHEMA_VERSION,
            role: session.role,
            principal: root.config.principal.clone(),
            agent: session.caller.map(|c| c.actor().name().to_string()),
            chain: session.caller.map(|c| c.chain.to_strings()),
            identity_trust: session.caller.map(|c| c.trust),
            vaults: readable.iter().map(ToString::to_string).collect(),
            write_vaults: crate::mcp::writable_vaults(root, session.caller)
                .iter()
                .map(ToString::to_string)
                .collect(),
            config_error: root.config_refused().map(str::to_string),
        },
        totals,
        repos,
        vault,
        author,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::git::testkit::TestRepo;
    use crate::mcp::types::{AuthorKind, AuthorOrigin, Trust, VaultSkipped};
    use crate::store::testkit::{AGENT, PRINCIPAL, TestRoot};
    use crate::store::{Catalog, SyncOptions, poll_remotes, sync_all};

    const PAYMENTS: &str = "example.test/acme/payments";
    const WEB: &str = "example.test/acme/web";

    fn no_author(_: &Root, _: Option<&Caller>, _: Option<&str>) -> Result<Author> {
        Err(Error::refused("no agent"))
    }

    fn reader() -> Session<'static> {
        Session {
            role: Role::Reader,
            caller: None,
            client: None,
        }
    }

    fn ask(root: &Root, patterns: Option<&[&str]>, detailed: bool, now: i64) -> StatusResult {
        let owned: Option<Vec<String>> =
            patterns.map(|p| p.iter().map(|s| s.to_string()).collect());
        let catalog = Catalog::open_ro(root).ok();
        status(
            root,
            catalog.as_ref().map(|c| &c.conn),
            &reader(),
            owned.as_deref(),
            detailed,
            now,
            &no_author,
        )
        .unwrap()
    }

    struct Fixture {
        _tmp: tempfile::TempDir,
        payments: TestRepo,
        web: TestRepo,
        t: TestRoot,
    }

    fn fixture() -> Fixture {
        let tmp = tempfile::tempdir().unwrap();
        let mut payments = TestRepo::init(tmp.path().join("upstream/payments"));
        payments.write("src/price.rs", "fn price() -> u32 { 1 }\n");
        payments.write("logo.png", b"\x89PNG\x00\x00binary");
        payments.commit("Add the price function");
        let mut web = TestRepo::init(tmp.path().join("upstream/web"));
        web.write("index.html", "<p>hello</p>\n");
        web.commit("Add the page");
        let t = TestRoot::new(
            tmp.path().join("root"),
            &[(WEB, &web), (PAYMENTS, &payments)],
        );
        Fixture {
            _tmp: tmp,
            payments,
            web,
            t,
        }
    }

    #[test]
    fn before_the_first_sync_every_repository_is_behind() {
        let f = fixture();
        let s = ask(&f.t.root, None, false, 1_000);
        assert_eq!(s.server.version, env!("CARGO_PKG_VERSION"));
        assert_eq!(s.server.schema, 1);
        assert_eq!(s.server.role, Role::Reader);
        assert_eq!(s.server.principal, PRINCIPAL);
        assert_eq!(s.server.agent, None);
        assert_eq!(
            s.totals,
            Totals {
                repos: 2,
                behind: 2,
                max_lag_seconds: 0
            }
        );
        // Repository id order, whatever the config's order; the ref as the config
        // writes it, since nothing has resolved it yet.
        let listed: Vec<(&str, &str)> = s
            .repos
            .iter()
            .map(|r| (r.repo.as_str(), r.ref_.as_str()))
            .collect();
        assert_eq!(listed, [(PAYMENTS, "HEAD"), (WEB, "HEAD")]);
        for entry in &s.repos {
            assert_eq!(entry.indexed, None);
            assert_eq!(entry.lag_seconds, None);
        }
        assert_eq!(s.vault, VaultStatus::default());
        assert_eq!(s.author, None);
        // The JSON has the contract's shape: lag is null, absent fields are absent.
        let json = serde_json::to_value(&s).unwrap();
        assert!(json["repos"][0]["lag_seconds"].is_null());
        assert!(json["repos"][0].get("indexed").is_none());
        assert!(json.get("author").is_none());
    }

    #[test]
    fn lag_follows_the_poller() {
        let mut f = fixture();
        let lease = f.t.lease();
        sync_all(&f.t.root, &lease, &SyncOptions::default()).unwrap();
        let first = f.payments.head();
        // As after a sync that indexed what the mirrors held without asking the remote:
        // nothing is known about the remote, so lag is unknown.
        {
            let catalog = Catalog::open_rw(&f.t.root).unwrap();
            catalog
                .conn
                .execute(
                    "UPDATE repo_ref SET remote_head = NULL, checked_at = NULL, behind_since = NULL",
                    [],
                )
                .unwrap();
        }
        let s = ask(&f.t.root, None, false, 2_000);
        assert_eq!(s.totals.behind, 0);
        assert!(s.repos.is_empty(), "concise lists only what is behind");
        let s = ask(&f.t.root, Some(&[PAYMENTS]), false, 2_000);
        assert_eq!(s.repos.len(), 1);
        assert_eq!(s.repos[0].ref_, "refs/heads/main");
        assert_eq!(s.repos[0].indexed, Some(first));
        assert_eq!(
            s.repos[0].lag_seconds, None,
            "null before the first remote check"
        );
        assert_eq!(
            s.totals.repos, 2,
            "totals cover the root, not the selection"
        );

        // A poll that finds the remote where the index is: lag 0.
        assert!(poll_remotes(&f.t.root, &lease).unwrap().is_empty());
        let s = ask(&f.t.root, Some(&[PAYMENTS]), false, 2_000);
        assert_eq!(s.repos[0].lag_seconds, Some(0));
        assert_eq!(s.totals.behind, 0);
        assert!(ask(&f.t.root, None, false, 2_000).repos.is_empty());

        // A push the poller sees and the indexer has not followed yet.
        f.payments
            .write("src/price.rs", "fn price() -> u32 { 2 }\n");
        let second = f.payments.commit("Raise the price");
        assert_eq!(poll_remotes(&f.t.root, &lease).unwrap(), [PAYMENTS]);
        let seen: i64 = Catalog::open_ro(&f.t.root)
            .unwrap()
            .conn
            .query_row(
                "SELECT behind_since FROM repo_ref WHERE behind_since IS NOT NULL",
                [],
                |r| r.get(0),
            )
            .unwrap();
        let s = ask(&f.t.root, None, false, seen + 75);
        assert_eq!(
            s.totals,
            Totals {
                repos: 2,
                behind: 1,
                max_lag_seconds: 75
            }
        );
        assert_eq!(s.repos.len(), 1, "only the repository that is behind");
        assert_eq!(s.repos[0].repo, PAYMENTS);
        assert_eq!(s.repos[0].indexed, Some(first));
        assert_eq!(s.repos[0].lag_seconds, Some(75));
        // Behind is never reported as 0, even within the same second.
        assert_eq!(
            ask(&f.t.root, None, false, seen).repos[0].lag_seconds,
            Some(1)
        );
        // Detailed shows what the remote had.
        let s = ask(&f.t.root, Some(&[PAYMENTS]), true, seen + 75);
        assert_eq!(s.repos[0].remote, Some(second));
        assert!(s.repos[0].checked_at.is_some());

        // The indexer catches up.
        sync_all(&f.t.root, &lease, &SyncOptions::default()).unwrap();
        let s = ask(&f.t.root, Some(&[PAYMENTS]), false, seen + 200);
        assert_eq!(s.repos[0].indexed, Some(second));
        assert_eq!(s.repos[0].lag_seconds, Some(0));
        assert_eq!(s.totals.behind, 0);
        assert_eq!(s.totals.max_lag_seconds, 0);
    }

    #[test]
    fn the_shard_head_is_authoritative_over_a_catalog_that_lags() {
        let mut f = fixture();
        let lease = f.t.lease();
        sync_all(&f.t.root, &lease, &SyncOptions::default()).unwrap();
        f.payments.write("a.txt", "a\n");
        let second = f.payments.commit("Add a");
        assert_eq!(poll_remotes(&f.t.root, &lease).unwrap(), [PAYMENTS]);
        // The shard is brought up to date and the catalog is not, as between the two
        // steps of a sync: the catalog still says the remote is ahead.
        let repo = f.t.root.config.repo(PAYMENTS).unwrap().clone();
        crate::store::sync_repo(&f.t.root, &lease, &repo, true).unwrap();
        let s = ask(&f.t.root, Some(&[PAYMENTS]), false, now_unix() + 500);
        assert_eq!(s.repos[0].indexed, Some(second));
        assert_eq!(s.repos[0].lag_seconds, Some(0));
        assert_eq!(s.totals.behind, 0);
    }

    #[test]
    fn detailed_lists_every_repository_with_its_counts() {
        let f = fixture();
        let lease = f.t.lease();
        sync_all(&f.t.root, &lease, &SyncOptions::default()).unwrap();
        let s = ask(&f.t.root, None, true, now_unix());
        assert_eq!(s.repos.len(), 2);
        let payments = &s.repos[0];
        assert_eq!(payments.repo, PAYMENTS);
        assert_eq!(payments.indexed, Some(f.payments.head()));
        assert_eq!(payments.lag_seconds, Some(0), "a fetch is a remote check");
        assert_eq!(payments.remote, Some(f.payments.head()));
        let indexed_at =
            crate::util::parse_rfc3339(payments.indexed_at.as_deref().unwrap()).unwrap();
        assert!((now_unix() - indexed_at).abs() < 3_600);
        assert!(payments.checked_at.is_some());
        assert_eq!(payments.blobs, Some(2));
        let skipped = payments.skipped.clone().unwrap();
        assert_eq!(skipped.oversize, 0);
        assert_eq!(skipped.not_utf8, 0);
        // One content of the fixture is binary. How it is counted depends on the text
        // stage, which this crate may not have yet; the totals must agree either way.
        let shard = Shard::open_ro(&f.t.root, PAYMENTS).unwrap();
        assert_eq!(
            skipped.binary,
            meta_count(&shard.conn, db::META_SKIPPED_BINARY).unwrap()
        );
        assert_eq!(skipped.binary, 1);
        let text_bytes: i64 = shard
            .conn
            .query_row(
                "SELECT coalesce(sum(bytes), 0) FROM blob WHERE text = 1",
                [],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(payments.text_bytes, Some(text_bytes as u64));
        // Symbols and commits are whatever the syntax and history stages have written.
        for (reported, table) in [(payments.symbols, "sym"), (payments.commits, "commits")] {
            let rows: i64 = shard
                .conn
                .query_row(&format!("SELECT count(*) FROM {table}"), [], |r| r.get(0))
                .unwrap();
            assert_eq!(reported, Some(rows as u64), "{table}");
        }
        assert_eq!(s.repos[1].repo, WEB);
        assert_eq!(s.repos[1].indexed, Some(f.web.head()));
        assert_eq!(s.repos[1].blobs, Some(1));

        // Concise never carries the detailed fields.
        let s = ask(&f.t.root, Some(&[WEB]), false, now_unix());
        let json = serde_json::to_value(&s.repos[0]).unwrap();
        let keys: Vec<&str> = json
            .as_object()
            .unwrap()
            .keys()
            .map(String::as_str)
            .collect();
        let mut sorted = keys.clone();
        sorted.sort_unstable();
        assert_eq!(sorted, ["indexed", "lag_seconds", "ref", "repo"]);
    }

    #[test]
    fn repo_selects_by_glob_and_refuses_an_unknown_id() {
        let f = fixture();
        let lease = f.t.lease();
        sync_all(&f.t.root, &lease, &SyncOptions::default()).unwrap();
        let s = ask(&f.t.root, Some(&["example.test/acme/*"]), false, now_unix());
        assert_eq!(s.repos.len(), 2);
        let s = ask(&f.t.root, Some(&["example.test/*/web"]), true, now_unix());
        assert_eq!(s.repos.len(), 1);
        assert_eq!(s.repos[0].repo, WEB);
        let s = ask(&f.t.root, Some(&["elsewhere.test/*/*"]), true, now_unix());
        assert!(s.repos.is_empty());
        assert_eq!(s.totals.repos, 2);

        let patterns = vec!["example.test/acme/nope".to_string()];
        let err = status(
            &f.t.root,
            None,
            &reader(),
            Some(&patterns),
            false,
            0,
            &no_author,
        )
        .unwrap_err();
        assert_eq!(err.code(), "not_found");
    }

    #[test]
    fn every_tracked_ref_has_an_entry_and_a_missing_one_shows() {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.txt", "a\n");
        let main = repo.commit("Add a");
        repo.branch("release");
        repo.checkout("release");
        repo.write("b.txt", "b\n");
        let release = repo.commit("Add b");
        repo.checkout("main");
        let config = format!(
            "schema = 2\norganisation = \"alex\"\n[[repo]]\nurl = {:?}\nid = {PAYMENTS:?}\nrefs = [\"release\", \"HEAD\", \"no-such-branch\"]\n",
            repo.url()
        );
        let t = TestRoot::with_config(tmp.path().join("root"), &config);
        let lease = t.lease();
        sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();

        let s = ask(&t.root, None, true, now_unix());
        let listed: Vec<(&str, Option<Oid>)> = s
            .repos
            .iter()
            .map(|r| (r.ref_.as_str(), r.indexed))
            .collect();
        // Tracked order, the default ref first; then the ref that could not be indexed.
        assert_eq!(
            listed,
            [
                ("refs/heads/release", Some(release)),
                ("refs/heads/main", Some(main)),
                ("no-such-branch", None)
            ]
        );
        // The repository's counts stand once, on its default ref.
        assert!(s.repos[0].blobs.is_some() && s.repos[0].skipped.is_some());
        assert!(s.repos[1].blobs.is_none() && s.repos[1].skipped.is_none());
        assert!(s.repos[1].indexed_at.is_some());
        // A ref that is configured and not indexed makes the repository behind.
        assert_eq!(s.totals.behind, 1);
        assert_eq!(ask(&t.root, None, false, now_unix()).repos.len(), 3);
    }

    #[test]
    fn the_session_is_reported_with_the_author_its_writes_would_get() {
        let f = fixture();
        let caller = f.t.caller(Some(AGENT)).unwrap();
        let author = Author {
            id: "015ee0e9".into(),
            kind: AuthorKind::Ai,
            actor: format!("agent:{AGENT}"),
            chain: vec![format!("person:{PRINCIPAL}"), format!("agent:{AGENT}")],
            owners: Default::default(),
            identity_trust: crate::access::IdentityTrust::Local,
            model: None,
            model_trust: None,
            harness: Some("claude-code 2.1.332".into()),
            harness_trust: Some(Trust::ClientReported),
            origin: AuthorOrigin::Record,
        };
        let session = Session {
            role: Role::Indexer,
            caller: Some(&caller),
            client: Some("claude-code 2.1.332"),
        };
        let seen = std::cell::RefCell::new(Vec::new());
        let author_of = |_: &Root, caller: Option<&Caller>, client: Option<&str>| {
            seen.borrow_mut().push((
                caller.map(|c| c.actor().name().to_string()),
                client.map(str::to_string),
            ));
            Ok(author.clone())
        };
        let detailed = status(&f.t.root, None, &session, None, true, 0, &author_of).unwrap();
        assert_eq!(detailed.server.role, Role::Indexer);
        assert_eq!(detailed.server.agent.as_deref(), Some(AGENT));
        assert_eq!(
            detailed.server.chain,
            Some(vec![
                format!("person:{PRINCIPAL}"),
                format!("agent:{AGENT}")
            ])
        );
        assert_eq!(
            detailed.server.identity_trust,
            Some(crate::access::IdentityTrust::Local)
        );
        assert_eq!(detailed.author, Some(author.clone()));
        assert_eq!(
            *seen.borrow(),
            [(
                Some(AGENT.to_string()),
                Some("claude-code 2.1.332".to_string())
            )]
        );
        // Concise does not ask for it.
        let concise = status(&f.t.root, None, &session, None, false, 0, &author_of).unwrap();
        assert_eq!(concise.author, None);
        assert_eq!(seen.borrow().len(), 1);

        // A session that may not write has no author; any other failure is a failure.
        let refused = |_: &Root, _: Option<&Caller>, _: Option<&str>| -> Result<Author> {
            Err(Error::refused("agent ghost is not listed in exograph.toml"))
        };
        assert_eq!(
            status(&f.t.root, None, &session, None, true, 0, &refused)
                .unwrap()
                .author,
            None
        );
        let broken = |_: &Root, _: Option<&Caller>, _: Option<&str>| -> Result<Author> {
            Err(Error::internal("boom"))
        };
        assert!(status(&f.t.root, None, &session, None, true, 0, &broken).is_err());
        // The real lookup is the vault's own answer.
        let real = session_author(&f.t.root, Some(&caller), Some("claude-code 2.1.332")).unwrap();
        assert_eq!(real.actor_name(), AGENT);
        assert_eq!(real.for_whom_name(), crate::store::testkit::PRINCIPAL);
        assert_eq!(real.harness.as_deref(), Some("claude-code 2.1.332"));
        assert_eq!(real.model, None);
        // An agent the config does not list: a server refuses to start for it, and a
        // chain that names it all the same has no author.
        let ghost = Caller::local(
            crate::access::Chain::parse(&format!("person:{PRINCIPAL} > agent:ghost")).unwrap(),
        );
        assert_eq!(
            session_author(&f.t.root, Some(&ghost), None)
                .unwrap_err()
                .code(),
            "refused"
        );
        assert_eq!(
            status(&f.t.root, None, &session, None, true, 0, &session_author)
                .unwrap()
                .author,
            Some(real)
        );
    }

    /// The counts are the ones the last vault pass left in the catalog, one row per
    /// vault, summed over the vaults the caller reads (contract 7.6).
    #[test]
    fn vault_counts_come_from_the_catalog() {
        let f = fixture();
        let lease = f.t.lease();
        sync_all(&f.t.root, &lease, &SyncOptions::default()).unwrap();
        {
            let catalog = Catalog::open_rw(&f.t.root).unwrap();
            let set = |vault: &str, counts: &str| {
                let key = format!("{}{vault}", crate::vault::META_VAULT_STATS_PREFIX);
                crate::store::meta_set(&catalog.conn, &key, counts).unwrap();
            };
            set("person/alex", "12 340 5 2 1 3 4");
            // A vault alex does not read is not counted.
            set("person/bob", "100 100 100 100 100 100 100");
            // Five numbers: written before skipped notes were counted per vault.
            set("org", "1 1 1 1 1");
        }
        let alex = f.t.caller(Some(PRINCIPAL)).unwrap();
        let session = Session {
            role: Role::Reader,
            caller: Some(&alex),
            client: None,
        };
        let catalog = Catalog::open_ro(&f.t.root).unwrap();
        let s = status(
            &f.t.root,
            Some(&catalog.conn),
            &session,
            None,
            false,
            now_unix(),
            &no_author,
        )
        .unwrap();
        assert_eq!(
            s.vault,
            VaultStatus {
                notes: 13,
                lines: 341,
                defects: 6,
                drifted: 3,
                rejected_authors: 2,
                skipped: VaultSkipped {
                    oversize: 3,
                    unreadable: 4
                },
                failed_commits: 0,
            }
        );
        // A session without a caller reads no vault, so it counts none.
        assert_eq!(
            ask(&f.t.root, None, false, now_unix()).vault,
            VaultStatus::default()
        );
    }

    /// The vault counts and the error of `status` for each state of the catalog: not
    /// built yet is a vault with nothing in it; a catalog that is there and cannot be
    /// read is `internal`, and one waiting to be rebuilt is `not_indexed`, never an
    /// empty vault.
    #[test]
    fn a_catalog_that_cannot_be_read_is_an_error_not_an_empty_vault() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let catalog = t.root.catalog_path();
        let ask = || {
            let agent = Some(AGENT.to_string());
            let mut ctx = crate::store::testkit::open(t.root.clone(), agent, false).unwrap();
            crate::mcp::call_tool(&mut ctx, "status", &serde_json::json!({}))
                .map(|answer| answer["vault"]["notes"].as_u64().unwrap())
                .map_err(|e| e.code())
        };
        let remove_side_files = || {
            for suffix in ["-wal", "-shm"] {
                let mut side = catalog.clone().into_os_string();
                side.push(suffix);
                let _ = std::fs::remove_file(std::path::PathBuf::from(side));
            }
        };
        // No catalog yet, and an empty one whose schema is not written yet.
        assert_eq!(ask(), Ok(0));
        std::fs::create_dir_all(catalog.parent().unwrap()).unwrap();
        std::fs::write(&catalog, b"").unwrap();
        assert_eq!(ask(), Ok(0));
        std::fs::remove_file(&catalog).unwrap();

        t.write_note("projects/p.md", "# P\n\nText.\n");
        sync_vault_with(&t);
        assert_eq!(ask(), Ok(1));

        // Built by another version, waiting to be rebuilt.
        {
            let conn = rusqlite::Connection::open(&catalog).unwrap();
            db::meta_set(&conn, db::META_PARSER_SET, "another version").unwrap();
        }
        assert_eq!(ask(), Err("not_indexed"));
        sync_vault_with(&t);
        assert_eq!(ask(), Ok(1));

        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mode = |m| std::fs::set_permissions(&catalog, std::fs::Permissions::from_mode(m));
            mode(0o000).unwrap();
            let unreadable = ask();
            mode(0o600).unwrap();
            assert_eq!(unreadable, Err("internal"));
        }

        // Damaged.
        remove_side_files();
        std::fs::write(&catalog, vec![0x5a; 8192]).unwrap();
        assert_eq!(ask(), Err("not_indexed"));
    }

    /// Issue #1509 (deterministic): when `catalog-v1.sqlite` does not exist during the
    /// open attempt and is linked into place immediately afterwards, `status` still
    /// succeeds with zero vault counts instead of returning `not_indexed`, and the next
    /// call on the same context observes the newly created catalog.
    #[test]
    fn status_succeeds_when_the_catalog_appears_right_after_absence_is_observed() {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        t.write_note("projects/p.md", "# P\n\nText.\n");
        let mut ctx =
            crate::store::testkit::open(t.root.clone(), Some(AGENT.to_string()), false).unwrap();
        let empty = serde_json::Map::new();
        let call = Call {
            tool: crate::mcp::ToolName::Status,
            args: &empty,
            given: &empty,
            verbosity: crate::mcp::types::Verbosity::Concise,
        };
        let during_race = answer_with_catalog(&mut ctx, &call, |views, root| {
            let opened = views.catalog_if_present(root)?;
            assert!(opened.is_none(), "no catalog exists yet");
            // Publish the catalog immediately after absence was observed.
            sync_vault_with(&t);
            assert!(t.root.catalog_path().exists());
            Ok(opened)
        })
        .expect("status must not turn an observed absence into not_indexed");
        assert_eq!(during_race.vault.notes, 0);

        let after = crate::mcp::call_tool(&mut ctx, "status", &serde_json::json!({}))
            .expect("status observes the completed catalog on the next call");
        assert_eq!(after["vault"]["notes"], 1);
    }

    /// Issue #1509 (probabilistic concurrent stress test): `status` called repeatedly
    /// alongside the first creation of the catalog across fresh roots never fails with
    /// `not_indexed` ("catalog-v1.sqlite does not exist yet"), and sees the completed
    /// catalog once the first sync finishes.
    #[test]
    fn status_succeeds_while_the_catalog_is_created_concurrently() {
        use std::sync::Arc;
        use std::sync::atomic::{AtomicBool, Ordering};

        struct SetOnDrop(Arc<AtomicBool>);
        impl Drop for SetOnDrop {
            fn drop(&mut self) {
                self.0.store(true, Ordering::Release);
            }
        }

        let tmp = tempfile::tempdir().unwrap();
        for round in 0..25 {
            let t = TestRoot::new(tmp.path().join(format!("root-{round}")), &[]);
            t.write_note("projects/p.md", "# P\n\nText.\n");
            let mut ctx =
                crate::store::testkit::open(t.root.clone(), Some(AGENT.to_string()), false)
                    .unwrap();
            let root_for_writer = t.root.clone();
            let lease = t.lease();
            let reader_running = Arc::new(AtomicBool::new(false));
            let done = Arc::new(AtomicBool::new(false));
            let _release_writer = SetOnDrop(reader_running.clone());
            let writer_wait = reader_running.clone();
            let writer_done = done.clone();
            let writer = std::thread::spawn(move || {
                let _guard = SetOnDrop(writer_done);
                while !writer_wait.load(Ordering::Acquire) {
                    std::thread::yield_now();
                }
                crate::store::sync_vault(&root_for_writer, &lease).unwrap();
            });
            let mut calls = 0u64;
            loop {
                if calls == 0 {
                    reader_running.store(true, Ordering::Release);
                }
                let answer = crate::mcp::call_tool(&mut ctx, "status", &serde_json::json!({}))
                    .unwrap_or_else(|e| {
                        panic!("round {round} status failed on call {calls}: {e:?}")
                    });
                let notes = answer["vault"]["notes"].as_u64().unwrap();
                assert!(notes == 0 || notes == 1, "unexpected vault notes: {answer}");
                calls += 1;
                if done.load(Ordering::Acquire) {
                    break;
                }
            }
            writer.join().unwrap();

            let after = crate::mcp::call_tool(&mut ctx, "status", &serde_json::json!({}))
                .expect("status after first catalog creation");
            assert_eq!(after["vault"]["notes"], 1);
        }
    }

    fn sync_vault_with(t: &TestRoot) {
        let lease = t.lease();
        crate::store::sync_vault(&t.root, &lease).unwrap();
    }

    #[test]
    fn lag_arithmetic() {
        let head = Head {
            ref_id: 1,
            ref_name: "refs/heads/main".into(),
            commit: Oid::from_bytes(&[1; 20]).unwrap(),
            indexed_at: 0,
        };
        let other = Oid::from_bytes(&[2; 20]).unwrap();
        assert_eq!(lag_seconds(&head, None, 100), None);
        let never = RefState::default();
        assert_eq!(lag_seconds(&head, Some(&never), 100), None);
        let equal = RefState {
            remote: Some(head.commit),
            checked_at: Some(90),
            behind_since: None,
        };
        assert_eq!(lag_seconds(&head, Some(&equal), 100), Some(0));
        let behind = RefState {
            remote: Some(other),
            checked_at: Some(90),
            behind_since: Some(40),
        };
        assert_eq!(lag_seconds(&head, Some(&behind), 100), Some(60));
        // A clock that went backwards still says "behind".
        assert_eq!(lag_seconds(&head, Some(&behind), 10), Some(1));
        // The row says equal to an older indexed head: behind since the check.
        let stale = RefState {
            remote: Some(other),
            checked_at: Some(90),
            behind_since: None,
        };
        assert_eq!(lag_seconds(&head, Some(&stale), 100), Some(10));
        // The remote no longer has the ref.
        let gone = RefState {
            remote: None,
            checked_at: Some(90),
            behind_since: None,
        };
        assert_eq!(lag_seconds(&head, Some(&gone), 100), Some(10));
    }
}
