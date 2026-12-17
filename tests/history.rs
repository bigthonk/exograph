//! The history module against scripted repositories: what it writes for linear
//! history, merges, every kind of change, trailers and notes; that an index built push
//! by push, or one that saw a forced push, equals one built from nothing; and the
//! queries, checked against system git wherever git has an answer of its own.
//!
//! Most tests fill a shard through the history module alone ([`Indexed`]), the way the
//! indexer calls it, with a fake symbol extractor in place of the syntax stage. The
//! mailmap and CODEOWNERS test runs the whole pipeline (`sync_all`).

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use exograph::git::Mirror;
use exograph::git::testkit::{AUTHOR_EMAIL, AUTHOR_NAME, BASE_TIME, STEP_SECONDS, TestRepo};
use exograph::history::{self, CommitQuery, HistoryQuery, RefStats, SymbolSpan, WhenBound};
use exograph::mcp::types::{
    AuthorFilter, AuthorKind, Commit, Hit, Lines, Loc, Person, ResolvedAs, Scope, Signals,
};
use exograph::store::db::SHARD_SQL;
use exograph::store::testkit::TestRoot;
use exograph::store::{Catalog, Head, RepoView, SyncOptions, begin_write, meta_set, sync_all};
use exograph::text::{Pattern, SearchMode};
use exograph::util::{Oid, format_rfc3339, parse_rfc3339};
use rusqlite::{Connection, OpenFlags};

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

const REPO: &str = "example.test/acme/history";
const MAIN: &str = "refs/heads/main";
/// Small enough that a test can write a file over it.
const MAX_TEXT_BYTES: u64 = 4096;

/// A stand-in for `syntax::extract`, for `.rs` paths only: a line `fn NAME` opens a
/// function that runs to the next line that is `}`, and a line `struct NAME;` is a
/// struct of one line. Pure, like the real one.
fn fake_symbols(path: &str, bytes: &[u8]) -> Vec<SymbolSpan> {
    if !path.ends_with(".rs") {
        return Vec::new();
    }
    let text = String::from_utf8_lossy(bytes);
    let mut out: Vec<SymbolSpan> = Vec::new();
    let mut open: Option<(String, u32)> = None;
    for (index, line) in text.lines().enumerate() {
        let number = index as u32 + 1;
        if let Some(rest) = line.strip_prefix("fn ") {
            let name: String = rest
                .chars()
                .take_while(|c| c.is_alphanumeric() || *c == '_')
                .collect();
            open = Some((name, number));
        } else if let Some(rest) = line.strip_prefix("struct ") {
            out.push(SymbolSpan {
                qname: rest.trim_end_matches(';').to_string(),
                kind: "struct".into(),
                start_line: number,
                end_line: number,
            });
        } else if line == "}"
            && let Some((name, start)) = open.take()
        {
            out.push(SymbolSpan {
                qname: name,
                kind: "function".into(),
                start_line: start,
                end_line: number,
            });
        }
    }
    out
}

/// A mirror of a scripted repository and a shard file filled by the history module
/// alone, the way the indexer calls it.
struct Indexed {
    dir: PathBuf,
    url: String,
    mirror: Mirror,
    conn: Connection,
    /// Index with [`fake_symbols`]; without it no symbol row is written.
    symbols: bool,
    /// Tracked refs, in order.
    refs: Vec<String>,
}

impl Indexed {
    /// Clones `repo` into `dir` and creates an empty shard beside the mirror.
    fn new(dir: &Path, repo: &TestRepo) -> Indexed {
        let (mirror, cloned) = Mirror::ensure(&dir.join("mirror.git"), &repo.url()).unwrap();
        assert!(cloned);
        let conn = Connection::open(dir.join("shard.sqlite")).unwrap();
        conn.execute_batch(SHARD_SQL).unwrap();
        meta_set(&conn, "max_text_bytes", &MAX_TEXT_BYTES.to_string()).unwrap();
        Indexed {
            dir: dir.to_path_buf(),
            url: repo.url(),
            mirror,
            conn,
            symbols: true,
            refs: vec![MAIN.to_string()],
        }
    }

    /// [`Indexed::new`] followed by one [`Indexed::sync`].
    fn build(dir: &Path, repo: &TestRepo) -> Indexed {
        let mut indexed = Indexed::new(dir, repo);
        indexed.sync();
        indexed
    }

    fn track(mut self, refs: &[&str]) -> Indexed {
        self.refs = refs.iter().map(|r| r.to_string()).collect();
        self
    }

    fn without_symbols(mut self) -> Indexed {
        self.symbols = false;
        self
    }

    /// One sync of the repository, as `store::indexer::sync_repo` does the history part
    /// of it: fetch, drop refs that are no longer tracked, `index_ref` for each ref
    /// whose head moved, then the sweep when history shrank, all in one transaction.
    fn sync(&mut self) -> Vec<RefStats> {
        self.mirror.fetch(&self.url).unwrap();
        let tx = begin_write(&mut self.conn).unwrap();
        let mut shrank = false;
        let known: Vec<(i64, String, Oid)> = tx
            .prepare("SELECT ref_id, ref_name, commit_oid FROM head ORDER BY ref_id")
            .unwrap()
            .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap();
        for (ref_id, name, _) in &known {
            if !self.refs.contains(name) {
                for table in ["chain", "head"] {
                    tx.execute(&format!("DELETE FROM {table} WHERE ref_id = ?1"), [ref_id])
                        .unwrap();
                }
                shrank = true;
            }
        }
        let mut next_id = known.iter().map(|k| k.0).max().unwrap_or(0) + 1;
        let mut stats = Vec::new();
        let mut heads = Vec::new();
        for name in &self.refs {
            let target = self.mirror.resolve_ref(name).unwrap();
            heads.push(target.commit);
            let old = known.iter().find(|k| &k.1 == name);
            if old.is_some_and(|k| k.2 == target.commit) {
                continue;
            }
            let ref_id = old.map(|k| k.0).unwrap_or_else(|| {
                next_id += 1;
                next_id - 1
            });
            let extract: Option<history::Extractor<'_>> = match self.symbols {
                true => Some(&fake_symbols),
                false => None,
            };
            let done = history::index_ref_with(
                &tx,
                &self.mirror,
                ref_id,
                &target.commit,
                MAX_TEXT_BYTES,
                extract,
            )
            .unwrap();
            shrank |= done.rewritten;
            stats.push(done);
            tx.execute(
                "INSERT INTO head (ref_id, ref_name, commit_oid, indexed_at) VALUES (?1, ?2, ?3, 0)
                 ON CONFLICT (ref_id) DO UPDATE SET commit_oid = excluded.commit_oid",
                (ref_id, name, target.commit),
            )
            .unwrap();
        }
        if shrank {
            history::sweep(&tx, &self.mirror, &heads).unwrap();
        }
        history::refresh_notes(&tx, &self.mirror).unwrap();
        meta_set(&tx, "tracked_refs", &self.refs.join("\n")).unwrap();
        tx.commit().unwrap();
        stats
    }

    /// What a query sees: the shard read-only, the mirror, and the indexed heads.
    fn view(&self) -> RepoView {
        let conn = Connection::open_with_flags(
            self.dir.join("shard.sqlite"),
            OpenFlags::SQLITE_OPEN_READ_ONLY,
        )
        .unwrap();
        let heads = exograph::store::heads(&conn).unwrap();
        assert!(!heads.is_empty());
        RepoView {
            repo_id: REPO.to_string(),
            conn,
            mirror: Mirror::open(self.mirror.path()).unwrap(),
            heads,
        }
    }

    /// Rows of a query, each rendered as one string of SQL literals.
    fn rows(&self, sql: &str) -> Vec<String> {
        rows(&self.conn, sql)
    }

    fn count(&self, table: &str) -> i64 {
        self.conn
            .query_row(&format!("SELECT count(*) FROM \"{table}\""), [], |r| {
                r.get(0)
            })
            .unwrap()
    }
}

fn rows(conn: &Connection, sql: &str) -> Vec<String> {
    let mut stmt = conn.prepare(sql).unwrap_or_else(|e| panic!("{e}\n{sql}"));
    let width = stmt.column_count();
    let mut out = Vec::new();
    let mut query = stmt.query([]).unwrap();
    while let Some(row) = query.next().unwrap() {
        let cells: Vec<String> = (0..width)
            .map(|i| match row.get_ref(i).unwrap() {
                rusqlite::types::ValueRef::Null => "NULL".to_string(),
                rusqlite::types::ValueRef::Integer(n) => n.to_string(),
                rusqlite::types::ValueRef::Real(f) => f.to_string(),
                rusqlite::types::ValueRef::Text(t) => String::from_utf8_lossy(t).into_owned(),
                rusqlite::types::ValueRef::Blob(b) => exograph::util::hex_encode(b),
            })
            .collect();
        out.push(cells.join("|"));
    }
    out
}

/// Every history row of a shard with integer ids replaced by what they name, sorted:
/// two shards hold the same history exactly when their dumps are equal.
fn dump(conn: &Connection) -> Vec<String> {
    let mut out = Vec::new();
    let oid = |alias: &str| format!("(SELECT hex(oid) FROM commits WHERE id = {alias})");
    let key = "(SELECT path || ' ' || qname || ' ' || kind FROM symkey WHERE id = t.key_id)";
    for (label, sql) in [
        (
            "commits",
            "SELECT hex(oid), hex(parents), author_name, author_email, author_time, \
             committer_name, committer_email, commit_time, subject FROM commits"
                .to_string(),
        ),
        (
            "chain",
            format!(
                "SELECT (SELECT ref_name FROM head WHERE ref_id = t.ref_id), ord, {} FROM chain t",
                oid("t.commit_id")
            ),
        ),
        (
            "change",
            format!(
                "SELECT {}, path, status, hex(old_blob), hex(new_blob), added, deleted FROM change t",
                oid("t.commit_id")
            ),
        ),
        ("symkey", "SELECT path, qname, kind FROM symkey".to_string()),
        (
            "sym_touch",
            format!(
                "SELECT {}, {key}, touch FROM sym_touch t",
                oid("t.commit_id")
            ),
        ),
        (
            "contrib",
            format!(
                "SELECT {}, ord, kind, name, email, tool, model, signal, tier FROM contrib t",
                oid("t.commit_id")
            ),
        ),
        (
            "attr",
            format!(
                "SELECT {}, path, start_line, end_line, contrib_ord FROM attr t",
                oid("t.commit_id")
            ),
        ),
        (
            "meta",
            "SELECT key, value FROM meta WHERE key LIKE 'history%'".to_string(),
        ),
        (
            "commit_text#doc",
            format!(
                "SELECT {}, hex(t.sz) FROM commit_text_docsize t",
                oid("t.id")
            ),
        ),
    ] {
        out.extend(rows(conn, &sql).into_iter().map(|r| format!("{label}|{r}")));
    }
    conn.execute_batch(
        "DROP TABLE IF EXISTS temp.commit_terms;
         CREATE VIRTUAL TABLE temp.commit_terms USING fts5vocab('main', 'commit_text', 'instance');",
    )
    .unwrap();
    out.extend(
        rows(
            conn,
            &format!(
                "SELECT {}, t.term, t.col, t.\"offset\" FROM temp.commit_terms t",
                oid("t.doc")
            ),
        )
        .into_iter()
        .map(|r| format!("commit_text|{r}")),
    );
    out.sort();
    out
}

/// The head a query runs against.
fn head(view: &RepoView) -> Head {
    view.default_head().clone()
}

/// The lines of a git command's output.
fn git_lines(repo: &TestRepo, args: &[&str]) -> Vec<String> {
    repo.git(args).lines().map(str::to_string).collect()
}

fn oids(lines: &[String]) -> Vec<Oid> {
    lines
        .iter()
        .map(|l| Oid::from_hex(l.trim()).unwrap())
        .collect()
}

// ---------------------------------------------------------------------------
// Oracles: what system git says
// ---------------------------------------------------------------------------

/// `path|status|added|deleted` of a commit against its first parent, as git counts it
/// with the histogram algorithm and without rename detection. Binary files have `-`.
fn git_changes(repo: &TestRepo, commit: &Oid) -> Vec<String> {
    let hex = commit.to_hex();
    let has_parent = !repo
        .git(&["rev-list", "--parents", "-n", "1", &hex])
        .trim()
        .eq(hex.as_str());
    let base: Vec<String> = if has_parent {
        vec![format!("{hex}^1"), hex.clone()]
    } else {
        vec!["--root".to_string(), hex.clone()]
    };
    let run = |flag: &str| {
        let mut args = vec![
            "diff-tree",
            "--no-commit-id",
            "-r",
            "--no-renames",
            "--diff-algorithm=histogram",
            flag,
        ];
        args.extend(base.iter().map(String::as_str));
        git_lines(repo, &args)
    };
    let status: BTreeMap<String, String> = run("--name-status")
        .iter()
        .map(|l| {
            let (s, p) = l.split_once('\t').unwrap();
            (p.to_string(), s.to_string())
        })
        .collect();
    let mut out: Vec<String> = run("--numstat")
        .iter()
        .map(|l| {
            let mut parts = l.splitn(3, '\t');
            let (a, d, p) = (
                parts.next().unwrap(),
                parts.next().unwrap(),
                parts.next().unwrap(),
            );
            format!("{p}|{}|{a}|{d}", status[p])
        })
        .collect();
    out.sort();
    out
}

/// The same four fields from the `change` rows of the index, `-` for NULL.
fn indexed_changes(indexed: &Indexed, commit: &Oid) -> Vec<String> {
    indexed.rows(&format!(
        "SELECT path, status, coalesce(added, '-'), coalesce(deleted, '-') FROM change
         WHERE commit_id = (SELECT id FROM commits WHERE hex(oid) = upper('{commit}')) ORDER BY path"
    ))
}

fn commit_oids(commits: &[Commit]) -> Vec<Oid> {
    commits.iter().map(|c| c.loc.commit).collect()
}

fn query() -> HistoryQuery {
    HistoryQuery {
        first_parent: true,
        limit: 100,
        ..Default::default()
    }
}

fn pattern(query: &str, mode: SearchMode) -> Pattern {
    Pattern {
        query: query.to_string(),
        mode,
        case_sensitive: false,
    }
}

// ---------------------------------------------------------------------------
// Linear history
// ---------------------------------------------------------------------------

/// Four commits in a row: two edits of one file, a second author, a deletion.
fn linear(dir: &Path) -> (TestRepo, Vec<Oid>) {
    let mut repo = TestRepo::init(dir);
    repo.write("src/a.rs", "fn a\n  1\n}\n");
    repo.write("README.md", "# readme\n\ntext\n");
    let c0 = repo.commit("Add a\n\nThe first function.");
    repo.write("src/a.rs", "fn a\n  2\n}\n");
    let c1 = repo.commit("Change a");
    repo.write("src/b.rs", "fn b\n  1\n}\n");
    let c2 = repo.commit_as("Add b", "Grace Fixture", "grace@example.test");
    repo.remove("README.md");
    let c3 = repo.commit("Drop the readme");
    (repo, vec![c0, c1, c2, c3])
}

#[test]
fn a_linear_history_gives_commits_a_chain_and_changes() {
    let tmp = tempfile::tempdir().unwrap();
    let (repo, c) = linear(&tmp.path().join("up"));
    let mut indexed = Indexed::new(&tmp.path().join("ix"), &repo);
    let stats = indexed.sync();
    assert_eq!(
        stats,
        [RefStats {
            commits: 4,
            rewritten: false,
            skipped: 0
        }]
    );

    // chain: ord 0 at the oldest commit, rising to the head.
    assert_eq!(
        indexed.rows(
            "SELECT ch.ord, lower(hex(c.oid)) FROM chain ch JOIN commits c ON c.id = ch.commit_id ORDER BY ch.ord"
        ),
        (0..4).map(|i| format!("{i}|{}", c[i])).collect::<Vec<_>>()
    );
    // commits: every column, against git itself.
    assert_eq!(
        indexed.rows(
            "SELECT lower(hex(oid)), lower(hex(parents)), author_name, author_email, author_time,
                    committer_name, committer_email, commit_time, subject FROM commits ORDER BY id"
        ),
        git_lines(
            &repo,
            &[
                "log",
                "--reverse",
                "--format=%H|%P|%an|%ae|%at|%cn|%ce|%ct|%s"
            ]
        )
    );
    // change: against git's own numstat.
    for oid in &c {
        assert_eq!(
            indexed_changes(&indexed, oid),
            git_changes(&repo, oid),
            "{oid}"
        );
    }
    assert_eq!(
        indexed_changes(&indexed, &c[0]),
        ["README.md|A|3|0", "src/a.rs|A|3|0"],
        "a root commit is compared with the empty tree"
    );
    assert_eq!(indexed_changes(&indexed, &c[3]), ["README.md|D|0|3"]);
    // Blob ids of a modification.
    let blob = |rev: &str| repo.git(&["rev-parse", rev]).trim().to_uppercase();
    assert_eq!(
        indexed.rows("SELECT hex(old_blob), hex(new_blob) FROM change WHERE status = 'M'"),
        [format!(
            "{}|{}",
            blob(&format!("{}:src/a.rs", c[0])),
            blob(&format!("{}:src/a.rs", c[1]))
        )]
    );
    assert_eq!(
        indexed.rows("SELECT old_blob IS NULL, new_blob IS NULL FROM change WHERE status = 'D'"),
        ["0|1"]
    );
    // No attribution signal, no contrib row.
    assert_eq!(indexed.count("contrib"), 0);
    assert_eq!(indexed.count("attr"), 0);

    // The words of each message are searchable, subject and body apart.
    assert_eq!(
        indexed.rows(
            "SELECT lower(hex(c.oid)) FROM commit_text JOIN commits c ON c.id = commit_text.rowid
             WHERE commit_text MATCH 'body:function'"
        ),
        [c[0].to_hex()]
    );

    // Calling it again for the same head changes nothing.
    let before = dump(&indexed.conn);
    let again = history::index_ref_with(
        &indexed.conn,
        &indexed.mirror,
        1,
        &c[3],
        MAX_TEXT_BYTES,
        Some(&fake_symbols),
    )
    .unwrap();
    assert_eq!(again, RefStats::default());
    assert_eq!(dump(&indexed.conn), before);
}

#[test]
fn log_follows_the_chain_and_narrows_by_path_and_range() {
    let tmp = tempfile::tempdir().unwrap();
    let (repo, c) = linear(&tmp.path().join("up"));
    let indexed = Indexed::build(&tmp.path().join("ix"), &repo);
    let view = indexed.view();
    let head = head(&view);

    let all = history::log(&view, &head, &query()).unwrap();
    assert_eq!(commit_oids(&all), [c[3], c[2], c[1], c[0]]);
    assert_eq!(all[0].loc.repo, REPO);
    assert_eq!(all[0].subject, "Drop the readme");
    assert_eq!(all[3].subject, "Add a");
    assert_eq!(all[3].time, format_rfc3339(BASE_TIME));
    assert_eq!(all[0].time, format_rfc3339(BASE_TIME + 3 * STEP_SECONDS));
    assert!(
        all.iter()
            .all(|c| c.author.is_none() && c.files.is_none() && c.contrib.is_none()),
        "concise carries no detail"
    );

    let by = |path: &str| {
        let q = HistoryQuery {
            path: Some(path.into()),
            ..query()
        };
        commit_oids(&history::log(&view, &head, &q).unwrap())
    };
    assert_eq!(by("src/a.rs"), [c[1], c[0]]);
    assert_eq!(
        by("src"),
        [c[2], c[1], c[0]],
        "a directory matches what is under it"
    );
    assert_eq!(by("src/*.rs"), [c[2], c[1], c[0]]);
    assert_eq!(by("**/b.rs"), [c[2]]);
    assert_eq!(by("README.md"), [c[3], c[0]]);
    assert_eq!(by("*.md"), [c[3], c[0]]);
    assert_eq!(by("sr"), [], "a prefix of a name is not a directory");
    assert_eq!(by("nothing/here"), []);
    // Against git, for every path of the fixture.
    for path in ["src/a.rs", "src/b.rs", "README.md", "src"] {
        assert_eq!(
            by(path),
            oids(&git_lines(&repo, &["log", "--format=%H", "--", path])),
            "{path}"
        );
    }

    // since is exclusive, until inclusive.
    let range = |since: Option<Oid>, until: Option<Oid>| {
        let q = HistoryQuery {
            since,
            until,
            ..query()
        };
        commit_oids(&history::log(&view, &head, &q).unwrap())
    };
    assert_eq!(range(Some(c[0]), Some(c[2])), [c[2], c[1]]);
    assert_eq!(range(Some(c[3]), None), []);
    assert_eq!(range(None, Some(c[0])), [c[0]]);
    assert_eq!(
        range(Some(c[2]), Some(c[1])),
        [],
        "a range that runs backwards is empty"
    );

    // limit: the first ones in order.
    let q = HistoryQuery {
        limit: 2,
        ..query()
    };
    assert_eq!(
        commit_oids(&history::log(&view, &head, &q).unwrap()),
        [c[3], c[2]]
    );
    let q = HistoryQuery {
        limit: 0,
        ..query()
    };
    assert!(history::log(&view, &head, &q).unwrap().is_empty());

    // A bound that is not a commit, and one the index does not hold.
    let missing = Oid::from_hex(&"ab".repeat(20)).unwrap();
    let q = HistoryQuery {
        until: Some(missing),
        ..query()
    };
    assert_eq!(
        history::log(&view, &head, &q).unwrap_err().code(),
        "not_found"
    );
    let q = HistoryQuery {
        since: Some(missing),
        ..query()
    };
    assert_eq!(
        history::log(&view, &head, &q).unwrap_err().code(),
        "not_found"
    );
}

#[test]
fn a_detailed_commit_carries_what_the_index_and_git_know() {
    let tmp = tempfile::tempdir().unwrap();
    let (repo, c) = linear(&tmp.path().join("up"));
    let indexed = Indexed::build(&tmp.path().join("ix"), &repo);
    let view = indexed.view();

    let first = history::commit(&view, &c[0], true).unwrap();
    assert_eq!(first.subject, "Add a");
    assert_eq!(first.body.as_deref(), Some("The first function."));
    assert_eq!(first.parents.as_deref(), Some(&[][..]));
    assert_eq!(
        first.author,
        Some(Person {
            name: AUTHOR_NAME.into(),
            email: AUTHOR_EMAIL.into()
        })
    );
    assert_eq!(
        serde_json::to_value(first.files.as_ref().unwrap()).unwrap(),
        serde_json::json!([
            { "path": "README.md", "status": "A", "added": 3, "deleted": 0 },
            { "path": "src/a.rs", "status": "A", "added": 3, "deleted": 0 },
        ])
    );
    assert_eq!(
        serde_json::to_value(first.symbols.as_ref().unwrap()).unwrap(),
        serde_json::json!([{ "path": "src/a.rs", "symbol": "a", "touch": "A" }])
    );
    assert_eq!(
        first.contrib.as_deref(),
        Some(&[][..]),
        "empty means unknown"
    );

    let third = history::commit(&view, &c[2], true).unwrap();
    assert_eq!(third.parents.as_deref(), Some(&[c[1]][..]));
    assert_eq!(third.author.unwrap().email, "grace@example.test");
    assert_eq!(third.body.as_deref(), Some(""));

    let concise = history::commit(&view, &c[2], false).unwrap();
    assert_eq!(
        serde_json::to_value(&concise).unwrap(),
        serde_json::json!({
            "loc": { "repo": REPO, "commit": c[2].to_hex() },
            "time": format_rfc3339(BASE_TIME + 2 * STEP_SECONDS),
            "subject": "Add b",
        })
    );

    let missing = Oid::from_hex(&"cd".repeat(20)).unwrap();
    assert_eq!(
        history::commit(&view, &missing, true).unwrap_err().code(),
        "not_found"
    );
}

// ---------------------------------------------------------------------------
// Merges
// ---------------------------------------------------------------------------

/// ```text
/// c0 --- m1 --- M --- m2      main
///   \          /
///    s1 --- s2                side (Grace)
/// ```
struct Merged {
    repo: TestRepo,
    c0: Oid,
    s1: Oid,
    s2: Oid,
    m1: Oid,
    merge: Oid,
    m2: Oid,
}

fn merged(dir: &Path) -> Merged {
    let mut repo = TestRepo::init(dir);
    repo.write("a.txt", "one\ntwo\nthree\n");
    let c0 = repo.commit("Base");
    repo.branch("side").checkout("side");
    repo.write("side.txt", "s1\n");
    let s1 = repo.commit_as("Side one", "Grace Fixture", "grace@example.test");
    repo.write("side.txt", "s1\ns2\n");
    let s2 = repo.commit_as("Side two", "Grace Fixture", "grace@example.test");
    repo.checkout("main");
    repo.write("a.txt", "one\nTWO\nthree\n");
    let m1 = repo.commit("Main one");
    let merge = repo.merge("side", "Merge side");
    repo.write("a.txt", "one\nTWO\nthree\nfour\n");
    let m2 = repo.commit("Main two");
    Merged {
        repo,
        c0,
        s1,
        s2,
        m1,
        merge,
        m2,
    }
}

#[test]
fn a_merge_is_one_chain_entry_and_its_branch_is_indexed_too() {
    let tmp = tempfile::tempdir().unwrap();
    let f = merged(&tmp.path().join("up"));
    let mut indexed = Indexed::new(&tmp.path().join("ix"), &f.repo);
    assert_eq!(indexed.sync()[0].commits, 6);

    assert_eq!(
        indexed.rows(
            "SELECT lower(hex(c.oid)) FROM chain ch JOIN commits c ON c.id = ch.commit_id ORDER BY ch.ord"
        ),
        [f.c0, f.m1, f.merge, f.m2].map(|o| o.to_hex())
    );
    // Insertion order: along the chain, the commits a merge brings in just before it.
    assert_eq!(
        indexed.rows("SELECT lower(hex(oid)) FROM commits ORDER BY id"),
        [f.c0, f.m1, f.s1, f.s2, f.merge, f.m2].map(|o| o.to_hex())
    );
    // The merge against its first parent: everything the branch brought in, once.
    assert_eq!(indexed_changes(&indexed, &f.merge), ["side.txt|A|2|0"]);
    assert_eq!(indexed_changes(&indexed, &f.s2), ["side.txt|M|1|0"]);
    for oid in [f.c0, f.s1, f.s2, f.m1, f.merge, f.m2] {
        assert_eq!(
            indexed_changes(&indexed, &oid),
            git_changes(&f.repo, &oid),
            "{oid}"
        );
    }
    assert_eq!(
        indexed.rows(&format!(
            "SELECT lower(hex(parents)) FROM commits WHERE lower(hex(oid)) = '{}'",
            f.merge
        )),
        [format!("{}{}", f.m1, f.s2)],
        "first parent first"
    );

    let view = indexed.view();
    let head = head(&view);
    let log = |first_parent: bool, path: Option<&str>| {
        let q = HistoryQuery {
            first_parent,
            path: path.map(str::to_string),
            ..query()
        };
        commit_oids(&history::log(&view, &head, &q).unwrap())
    };
    // first_parent: one entry per chain commit, head first.
    assert_eq!(log(true, None), [f.m2, f.merge, f.m1, f.c0]);
    assert_eq!(
        log(true, None),
        oids(&git_lines(
            &f.repo,
            &["log", "--first-parent", "--format=%H"]
        ))
    );
    assert_eq!(
        log(true, Some("side.txt")),
        [f.merge],
        "the merge stands for its branch"
    );
    // All: every non-merge commit, committer time descending.
    assert_eq!(log(false, None), [f.m2, f.m1, f.s2, f.s1, f.c0]);
    assert_eq!(log(false, Some("side.txt")), [f.s2, f.s1]);
    let mut from_git = oids(&git_lines(
        &f.repo,
        &[
            "log",
            "--no-merges",
            "--full-history",
            "--format=%H",
            "--",
            "side.txt",
        ],
    ));
    from_git.sort();
    let mut ours = log(false, Some("side.txt"));
    ours.sort();
    assert_eq!(ours, from_git);

    // Ranges without first_parent leave out what `since` reaches.
    let range = |since: Oid, until: Option<Oid>| {
        let q = HistoryQuery {
            first_parent: false,
            since: Some(since),
            until,
            ..query()
        };
        commit_oids(&history::log(&view, &head, &q).unwrap())
    };
    assert_eq!(range(f.m1, None), [f.m2, f.s2, f.s1]);
    assert_eq!(range(f.s1, None), [f.m2, f.m1, f.s2]);
    assert_eq!(range(f.c0, Some(f.s2)), [f.s2, f.s1]);

    // `until` on the merged branch: its own first-parent chain.
    let q = HistoryQuery {
        until: Some(f.s2),
        ..query()
    };
    assert_eq!(
        commit_oids(&history::log(&view, &head, &q).unwrap()),
        [f.s2, f.s1, f.c0]
    );
    let q = HistoryQuery {
        until: Some(f.s2),
        since: Some(f.s1),
        ..query()
    };
    assert_eq!(
        commit_oids(&history::log(&view, &head, &q).unwrap()),
        [f.s2]
    );
    // `since` on the merged branch, `until` on the chain: what the branch point
    // reaches is out, and the merge that brought the branch in is still in.
    let q = HistoryQuery {
        since: Some(f.s2),
        ..query()
    };
    assert_eq!(
        commit_oids(&history::log(&view, &head, &q).unwrap()),
        [f.m2, f.merge, f.m1]
    );

    // A detailed merge names both parents.
    let merge = history::commit(&view, &f.merge, true).unwrap();
    assert_eq!(merge.parents, Some(vec![f.m1, f.s2]));

    // Paging: the pages that follow a commit, put together, are the whole list, in
    // every order a range can be walked in.
    for q in [
        query(),
        HistoryQuery {
            first_parent: false,
            ..query()
        },
        HistoryQuery {
            until: Some(f.s2),
            ..query()
        },
        HistoryQuery {
            first_parent: false,
            since: Some(f.c0),
            ..query()
        },
        HistoryQuery {
            path: Some("a.txt".into()),
            ..query()
        },
    ] {
        let whole = commit_oids(&history::log(&view, &head, &q).unwrap());
        assert!(whole.len() >= 3, "{q:?}");
        let page = HistoryQuery {
            limit: 2,
            ..q.clone()
        };
        let mut paged = commit_oids(&history::log(&view, &head, &page).unwrap());
        while let Some(last) = paged.last().copied() {
            let next = commit_oids(&history::log_after(&view, &head, &page, &last).unwrap());
            if next.is_empty() {
                break;
            }
            paged.extend(next);
        }
        assert_eq!(paged, whole, "{q:?}");
    }
    // A cursor that names a commit outside the range has expired.
    let outside = HistoryQuery {
        until: Some(f.m1),
        ..query()
    };
    for q in [
        outside.clone(),
        HistoryQuery {
            first_parent: false,
            ..outside
        },
        HistoryQuery {
            until: Some(f.s2),
            ..query()
        },
    ] {
        let err = history::log_after(&view, &head, &q, &f.m2).unwrap_err();
        assert_eq!(err.code(), "cursor_expired", "{q:?}");
    }
}

#[test]
fn commit_times_that_tie_are_ordered_by_commit_id() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("a.txt", "0\n");
    repo.commit("base");
    // Two branches whose commits all carry the same time.
    let same = repo.next_time();
    repo.branch("side").checkout("side");
    repo.write("s.txt", "s\n");
    repo.set_time(same);
    let s = repo.commit("side");
    repo.checkout("main");
    repo.write("m.txt", "m\n");
    repo.set_time(same);
    let m = repo.commit("main");
    repo.set_time(same);
    repo.merge("side", "merge");
    let indexed = Indexed::build(&tmp.path().join("ix"), &repo);
    let view = indexed.view();
    let q = HistoryQuery {
        first_parent: false,
        limit: 2,
        ..query()
    };
    let mut expected = vec![s, m];
    expected.sort();
    assert_eq!(
        commit_oids(&history::log(&view, &head(&view), &q).unwrap()),
        expected
    );
}

// ---------------------------------------------------------------------------
// Kinds of change
// ---------------------------------------------------------------------------

#[test]
fn deletions_type_changes_binary_oversize_and_empty_files() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    let big = |fill: &str| fill.repeat(MAX_TEXT_BYTES as usize / fill.len() + 10);
    repo.write("text.txt", "one\ntwo\nthree\n");
    repo.write("bin.dat", b"\x00\x01\x02binary\n");
    repo.write("big.txt", big("line\n"));
    repo.write("empty.txt", "");
    repo.write("tool.sh", "#!/bin/sh\n");
    repo.write("odd.txt", b"caf\xe9\nplain\n");
    let c0 = repo.commit("Add everything");
    repo.write("text.txt", "one\n2\nthree\n");
    repo.write("bin.dat", b"\x00\x01\x02changed\n");
    repo.write("big.txt", big("LINE\n"));
    repo.remove("empty.txt");
    repo.set_executable("tool.sh");
    repo.write("odd.txt", b"caf\xe9\nplain\nmore \xff\n");
    let c1 = repo.commit("Change everything");
    repo.remove("text.txt");
    repo.symlink("text.txt", "tool.sh");
    repo.remove("bin.dat");
    repo.write("big.txt", "small now\n");
    let c2 = repo.commit("A link, and less");
    let indexed = Indexed::build(&tmp.path().join("ix"), &repo);

    assert_eq!(
        indexed_changes(&indexed, &c0),
        [
            "big.txt|A|-|-",
            "bin.dat|A|-|-",
            "empty.txt|A|0|0",
            "odd.txt|A|2|0",
            "text.txt|A|3|0",
            "tool.sh|A|1|0",
        ]
    );
    assert_eq!(
        indexed_changes(&indexed, &c1),
        [
            "big.txt|M|-|-",
            "bin.dat|M|-|-",
            "empty.txt|D|0|0",
            "odd.txt|M|1|0",
            "text.txt|M|1|1",
            "tool.sh|M|0|0",
        ],
        "binary and oversize contents have no line counts; a mode change has none to count"
    );
    assert_eq!(
        indexed_changes(&indexed, &c2),
        ["big.txt|M|-|-", "bin.dat|D|-|-", "text.txt|T|1|3",],
        "a content that was oversize on one side has no counts either"
    );
    // Git agrees wherever it counts lines at all (it counts oversize files, and shows a
    // type change as two entries).
    let comparable = |rows: Vec<String>| -> Vec<String> {
        rows.into_iter()
            .filter(|r| !r.starts_with("big.txt") && !r.contains("|T|"))
            .collect()
    };
    for oid in [c0, c1, c2] {
        assert_eq!(
            comparable(indexed_changes(&indexed, &oid)),
            comparable(git_changes(&repo, &oid)),
            "{oid}"
        );
    }

    let view = indexed.view();
    let detail = history::commit(&view, &c1, true).unwrap();
    let files = serde_json::to_value(detail.files.unwrap()).unwrap();
    assert_eq!(
        files[0],
        serde_json::json!({ "path": "big.txt", "status": "M" }),
        "a file without counts has neither field"
    );
    assert_eq!(
        files[4],
        serde_json::json!({ "path": "text.txt", "status": "M", "added": 1, "deleted": 1 })
    );
    let detail = history::commit(&view, &c2, true).unwrap();
    assert_eq!(
        serde_json::to_value(detail.files.unwrap()).unwrap()[2],
        serde_json::json!({ "path": "text.txt", "status": "T", "added": 1, "deleted": 3 })
    );
}

#[test]
fn odd_commits_do_not_stop_the_index() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    // A commit with an empty tree, one with an empty message, one whose message is not
    // UTF-8, one with a very long subject, and one that changes nothing.
    let c0 = repo.commit("Empty tree");
    let empty_tree = repo.git(&["rev-parse", &format!("{c0}^{{tree}}")]);
    let raw = repo.git_stdin(&["commit-tree", empty_tree.trim(), "-p", &c0.to_hex()], b"");
    repo.git(&["reset", "--quiet", "--hard", raw.trim()]);
    let c1 = repo.head();
    repo.write("a.txt", "a\n");
    repo.git(&["add", "--all"]);
    let tree = repo.git(&["write-tree"]);
    // `git commit-tree` would rewrite the message as UTF-8, so the object is written raw.
    let mut object = format!(
        "tree {}\nparent {c1}\nauthor {AUTHOR_NAME} <{AUTHOR_EMAIL}> {BASE_TIME} +0000\n\
         committer {AUTHOR_NAME} <{AUTHOR_EMAIL}> {BASE_TIME} +0000\n\n",
        tree.trim()
    )
    .into_bytes();
    object.extend_from_slice(
        b"caf\xe9 subject\n\nbody \xff\xfe\n\nCo-authored-by: Gr\xe5ce <grace@example.test>\n",
    );
    let raw = repo.git_stdin(&["hash-object", "-t", "commit", "-w", "--stdin"], &object);
    repo.git(&["reset", "--quiet", "--hard", raw.trim()]);
    let c2 = repo.head();
    let long = "x".repeat(20_000);
    let c3 = repo.commit(&long);
    let c4 = repo.commit("nothing changed");
    let indexed = Indexed::build(&tmp.path().join("ix"), &repo);
    assert_eq!(indexed.count("commits"), 5);
    assert_eq!(indexed.count("chain"), 5);
    assert_eq!(indexed_changes(&indexed, &c0), [] as [&str; 0]);
    assert_eq!(indexed_changes(&indexed, &c1), [] as [&str; 0]);
    assert_eq!(indexed_changes(&indexed, &c4), [] as [&str; 0]);
    assert_eq!(indexed_changes(&indexed, &c2), ["a.txt|A|1|0"]);
    assert_eq!(
        indexed.rows("SELECT subject FROM commits ORDER BY id"),
        [
            "Empty tree".to_string(),
            String::new(),
            "caf\u{fffd} subject".to_string(),
            long.clone(),
            "nothing changed".to_string()
        ]
    );
    // The trailer of the damaged message is still read.
    assert_eq!(
        indexed.rows("SELECT kind, email, signal FROM contrib"),
        ["human|grace@example.test|co-authored-by"]
    );
    let view = indexed.view();
    let head = head(&view);
    let detailed = HistoryQuery {
        detailed: true,
        ..query()
    };
    let all = history::log(&view, &head, &detailed).unwrap();
    assert_eq!(commit_oids(&all), [c4, c3, c2, c1, c0]);
    assert_eq!(all[3].subject, "");
    assert_eq!(all[3].body.as_deref(), Some(""));
    assert_eq!(all[3].files.as_deref(), Some(&[][..]));
    assert!(all[2].body.as_deref().unwrap().starts_with("body \u{fffd}"));
    assert!(history::diff_text(&view, &c0, None).unwrap().is_empty());
    assert!(
        history::diff_text(&view, &c2, None)
            .unwrap()
            .contains("+a\n")
    );
}

// ---------------------------------------------------------------------------
// Attribution: trailers
// ---------------------------------------------------------------------------

fn author(edit: impl FnOnce(&mut AuthorFilter)) -> Option<AuthorFilter> {
    let mut filter = AuthorFilter::default();
    edit(&mut filter);
    Some(filter)
}

/// Seven commits, each replacing the one line of `f.txt`, with every kind of trailer.
fn attributed(dir: &Path) -> (TestRepo, Vec<Oid>) {
    let mut repo = TestRepo::init(dir);
    let messages = [
        "Plain",
        "Pair\n\nCo-authored-by: Grace Fixture <grace@example.test>",
        "Tool\n\nCo-Authored-By: Claude <noreply@anthropic.com>",
        "Kernel style\n\nAssisted-by: Claude:claude-3-opus sparse",
        "Apache style\n\nai-assisted-by: Example Assistant",
        "Both\n\nCo-authored-by: Grace Fixture <grace@example.test>\nAssisted-by: codex:openai/gpt-5",
        "Robot\n\nCo-authored-by: Example Bot <bot@example.test>",
    ];
    let mut commits = Vec::new();
    for (n, message) in messages.iter().enumerate() {
        repo.write("f.txt", format!("v{n}\n"));
        commits.push(repo.commit(message));
    }
    (repo, commits)
}

#[test]
fn trailers_become_contrib_rows_and_silence_becomes_none() {
    let tmp = tempfile::tempdir().unwrap();
    let (repo, c) = attributed(&tmp.path().join("up"));
    let indexed = Indexed::build(&tmp.path().join("ix"), &repo);
    assert_eq!(
        indexed.rows(
            "SELECT c.subject, k.ord, k.kind, k.name, k.email, k.tool, k.model, k.signal, k.tier
             FROM contrib k JOIN commits c ON c.id = k.commit_id ORDER BY c.id, k.ord"
        ),
        [
            "Pair|0|human|Grace Fixture|grace@example.test|NULL|NULL|co-authored-by|3",
            "Tool|0|ai|Claude|noreply@anthropic.com|Claude|NULL|co-authored-by|3",
            "Kernel style|0|ai|NULL|NULL|Claude|claude-3-opus|assisted-by|2",
            "Apache style|0|ai|NULL|NULL|Example Assistant|NULL|ai-assisted-by|3",
            "Both|0|human|Grace Fixture|grace@example.test|NULL|NULL|co-authored-by|3",
            "Both|1|ai|NULL|NULL|codex|openai/gpt-5|assisted-by|2",
            "Robot|0|unknown|Example Bot|bot@example.test|NULL|NULL|co-authored-by|3",
        ],
        "the commit without a trailer has no row"
    );

    let view = indexed.view();
    let head = head(&view);
    let both = history::commit(&view, &c[5], true).unwrap();
    assert_eq!(
        serde_json::to_value(both.contrib.unwrap()).unwrap(),
        serde_json::json!([
            { "kind": "human", "name": "Grace Fixture", "signal": "co-authored-by", "tier": 3 },
            { "kind": "ai", "tool": "codex", "model": "openai/gpt-5", "signal": "assisted-by", "tier": 2 },
        ])
    );
    assert_eq!(
        history::commit(&view, &c[0], true).unwrap().contrib,
        Some(vec![])
    );

    let by = |filter: Option<AuthorFilter>| {
        let q = HistoryQuery {
            author: filter,
            ..query()
        };
        commit_oids(&history::log(&view, &head, &q).unwrap())
    };
    assert_eq!(
        by(author(|a| a.kind = Some(AuthorKind::Ai))),
        [c[4], c[3], c[2]]
    );
    assert_eq!(by(author(|a| a.kind = Some(AuthorKind::Human))), [c[1]]);
    assert_eq!(by(author(|a| a.kind = Some(AuthorKind::Mixed))), [c[5]]);
    assert_eq!(
        by(author(|a| a.kind = Some(AuthorKind::Unknown))),
        [c[6], c[0]],
        "no signal, and a signal that says nothing, are both unknown"
    );
    assert_eq!(
        by(author(|a| a.agent = Some("claude".into()))),
        [c[3], c[2]]
    );
    assert_eq!(by(author(|a| a.agent = Some("CODEX".into()))), [c[5]]);
    assert_eq!(
        by(author(|a| a.model = Some("claude-3-opus".into()))),
        [c[3]]
    );
    assert_eq!(by(author(|a| a.model = Some("openai/gpt*".into()))), [c[5]]);
    assert_eq!(by(author(|a| a.model = Some("gpt-5".into()))), [c[5]]);
    assert_eq!(
        by(author(|a| {
            a.agent = Some("claude".into());
            a.model = Some("claude-3-opus".into());
        })),
        [c[3]]
    );
    assert_eq!(
        by(author(|a| {
            a.agent = Some("claude".into());
            a.model = Some("gpt-5".into());
        })),
        [],
        "agent and model have to be on one signal"
    );
    assert_eq!(
        by(author(|a| {
            a.kind = Some(AuthorKind::Mixed);
            a.agent = Some("codex".into());
        })),
        [c[5]]
    );

    // A filter on a note author cannot apply to commits, and says so.
    for (filter, field) in [
        (author(|a| a.id = Some("015ee0e9".into())), "author.id"),
        (
            author(|a| a.principal = Some("alex".into())),
            "author.principal",
        ),
    ] {
        assert_eq!(
            history::author_filter_unsupported(filter.as_ref().unwrap()),
            Some(field)
        );
        let q = HistoryQuery {
            author: filter,
            group_by: Some("repo".into()),
            ..query()
        };
        for err in [
            history::log(&view, &head, &q).unwrap_err(),
            history::activity(&view, &head, &q).unwrap_err(),
        ] {
            assert_eq!(err.code(), "invalid_argument");
            assert_eq!(err.to_json()["error"]["field"], field);
        }
    }

    // Activity by kind: unknown is a group of its own, and the signals say how little
    // of the history carries any.
    let q = HistoryQuery {
        group_by: Some("kind".into()),
        ..query()
    };
    let (groups, signals) = history::activity(&view, &head, &q).unwrap();
    assert_eq!(
        serde_json::to_value(&groups).unwrap(),
        serde_json::json!([
            { "key": "ai", "commits": 3, "added": 3, "deleted": 3, "authors": 1 },
            { "key": "unknown", "commits": 2, "added": 2, "deleted": 1, "authors": 1 },
            { "key": "human", "commits": 1, "added": 1, "deleted": 1, "authors": 1 },
            { "key": "mixed", "commits": 1, "added": 1, "deleted": 1, "authors": 1 },
        ])
    );
    assert_eq!(
        signals,
        Some(Signals {
            commits: 7,
            with_signal: 6
        })
    );
    // With an author filter the groups shrink and the signals still describe the range.
    let q = HistoryQuery {
        group_by: Some("repo".into()),
        author: author(|a| a.kind = Some(AuthorKind::Ai)),
        ..query()
    };
    let (groups, signals) = history::activity(&view, &head, &q).unwrap();
    assert_eq!(groups.len(), 1);
    assert_eq!((groups[0].key.as_str(), groups[0].commits), (REPO, 3));
    assert_eq!(
        signals,
        Some(Signals {
            commits: 7,
            with_signal: 6
        })
    );
    assert_eq!(
        history::signals(&view, &head, &q).unwrap(),
        signals.unwrap()
    );
    // Without one, and not by kind, there is nothing to qualify.
    let q = HistoryQuery {
        group_by: Some("repo".into()),
        ..query()
    };
    assert_eq!(history::activity(&view, &head, &q).unwrap().1, None);
}

// ---------------------------------------------------------------------------
// Attribution: refs/notes/ai
// ---------------------------------------------------------------------------

const AI_NOTE: &str = r#"a.rs
  s_c9883b05a2487d::t_9f8e7d6c5b4a32 1-2
  h_31dce776f88375 3
---
{
  "schema_version": "authorship/3.0.0",
  "base_commit_sha": "0000000000000000000000000000000000000000",
  "prompts": {},
  "sessions": {
    "s_c9883b05a2487d": {
      "agent_id": { "tool": "cursor", "id": "6ef2299e", "model": "claude-sonnet-4-5" },
      "human_author": "dev@example.test"
    }
  },
  "humans": { "h_31dce776f88375": { "author": "Dev Fixture <dev@example.test>" } }
}"#;

const NOTE_ROWS: &str = "SELECT c.subject, k.ord, k.kind, k.name, k.tool, k.model, k.signal, k.tier
     FROM contrib k JOIN commits c ON c.id = k.commit_id ORDER BY c.id, k.ord";
const ATTR_ROWS: &str = "SELECT c.subject, a.path, a.start_line, a.end_line, a.contrib_ord
     FROM attr a JOIN commits c ON c.id = a.commit_id ORDER BY c.id, a.path, a.start_line";

/// A shard built from nothing at the repository's present state.
fn fresh_dump(tmp: &Path, name: &str, repo: &TestRepo, refs: &[&str]) -> Vec<String> {
    let dir = tmp.join(name);
    let mut fresh = Indexed::new(&dir, repo).track(refs);
    fresh.sync();
    dump(&fresh.conn)
}

#[test]
fn notes_under_refs_notes_ai_give_line_level_attribution() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("a.rs", "fn a\n  1\n}\n");
    let c0 = repo.commit("Add a");
    repo.write("a.rs", "fn a\n  2\n}\n");
    let c1 = repo.commit("Change a\n\nCo-authored-by: Claude <noreply@anthropic.com>");
    repo.write("a.rs", "fn a\n  3\n}\n");
    let c2 = repo.commit("More");
    repo.add_note(history::AI_NOTES_REF, &c1, AI_NOTE);
    repo.add_note(history::AI_NOTES_REF, &c0, "model: example/model-1");
    let mut indexed = Indexed::build(&tmp.path().join("ix"), &repo);

    assert_eq!(
        indexed.rows(NOTE_ROWS),
        [
            // A note in a form that is not recognised: one row that says a note exists.
            "Add a|0|unknown|NULL|NULL|NULL|git-ai-note|3",
            // The trailer first, then the note's contributors.
            "Change a|0|ai|Claude|Claude|NULL|co-authored-by|3",
            "Change a|1|human|Dev Fixture|NULL|NULL|git-ai-note|2",
            "Change a|2|ai|NULL|cursor|claude-sonnet-4-5|git-ai-note|2",
        ]
    );
    assert_eq!(
        indexed.rows(ATTR_ROWS),
        ["Change a|a.rs|1|2|2", "Change a|a.rs|3|3|1"],
        "each range points at its contributor's ord"
    );
    let notes_head = repo.git(&["rev-parse", history::AI_NOTES_REF]);
    assert_eq!(
        indexed.rows("SELECT value FROM meta WHERE key = 'history_notes_head'"),
        [notes_head.trim()]
    );
    {
        let view = indexed.view();
        let head = head(&view);
        let q = HistoryQuery {
            author: author(|a| a.kind = Some(AuthorKind::Mixed)),
            ..query()
        };
        assert_eq!(commit_oids(&history::log(&view, &head, &q).unwrap()), [c1]);
        let q = HistoryQuery {
            author: author(|a| a.model = Some("claude-sonnet*".into())),
            ..query()
        };
        assert_eq!(commit_oids(&history::log(&view, &head, &q).unwrap()), [c1]);
        let detail = history::commit(&view, &c1, true).unwrap();
        assert_eq!(detail.contrib.unwrap().len(), 3);
    }
    assert_eq!(
        dump(&indexed.conn),
        fresh_dump(tmp.path(), "f1", &repo, &[MAIN])
    );

    // A note arrives for a commit that was indexed long ago; no tracked head moves.
    repo.add_note(history::AI_NOTES_REF, &c2, AI_NOTE);
    assert!(indexed.sync().is_empty(), "index_ref was not called");
    assert_eq!(
        indexed.rows(&format!(
            "SELECT count(*) FROM ({NOTE_ROWS}) WHERE subject = 'More'"
        )),
        ["2"]
    );
    assert_eq!(indexed.rows(ATTR_ROWS).len(), 4);
    assert_eq!(
        dump(&indexed.conn),
        fresh_dump(tmp.path(), "f2", &repo, &[MAIN])
    );

    // A note is rewritten, and another is removed. The index has also lost track of
    // which notes commit its rows describe (as when that commit was pruned from the
    // mirror), so every note is read again.
    indexed
        .conn
        .execute(
            "UPDATE meta SET value = ?1 WHERE key = 'history_notes_head'",
            ["ab".repeat(20)],
        )
        .unwrap();
    repo.add_note(history::AI_NOTES_REF, &c0, AI_NOTE);
    repo.git(&[
        "notes",
        "--ref",
        history::AI_NOTES_REF,
        "remove",
        &c1.to_hex(),
    ]);
    indexed.sync();
    assert_eq!(
        indexed.rows(NOTE_ROWS),
        [
            "Add a|0|human|Dev Fixture|NULL|NULL|git-ai-note|2",
            "Add a|1|ai|NULL|cursor|claude-sonnet-4-5|git-ai-note|2",
            "Change a|0|ai|Claude|Claude|NULL|co-authored-by|3",
            "More|0|human|Dev Fixture|NULL|NULL|git-ai-note|2",
            "More|1|ai|NULL|cursor|claude-sonnet-4-5|git-ai-note|2",
        ]
    );
    assert_eq!(
        dump(&indexed.conn),
        fresh_dump(tmp.path(), "f3", &repo, &[MAIN])
    );

    // New commits and new notes in one push.
    repo.write("a.rs", "fn a\n  4\n}\n");
    let c3 = repo.commit("Again");
    repo.add_note(history::AI_NOTES_REF, &c3, "free text");
    assert_eq!(indexed.sync()[0].commits, 1);
    assert_eq!(
        dump(&indexed.conn),
        fresh_dump(tmp.path(), "f4", &repo, &[MAIN])
    );
    assert!(
        indexed
            .rows(NOTE_ROWS)
            .contains(&"Again|0|unknown|NULL|NULL|NULL|git-ai-note|3".to_string())
    );

    // The notes ref goes away: so do its rows, and the trailer rows stay.
    repo.git(&["update-ref", "-d", history::AI_NOTES_REF]);
    indexed.sync();
    assert_eq!(
        indexed.rows(NOTE_ROWS),
        ["Change a|0|ai|Claude|Claude|NULL|co-authored-by|3"]
    );
    assert_eq!(indexed.count("attr"), 0);
    assert_eq!(
        indexed.rows("SELECT count(*) FROM meta WHERE key = 'history_notes_head'"),
        ["0"]
    );
    assert_eq!(
        dump(&indexed.conn),
        fresh_dump(tmp.path(), "f5", &repo, &[MAIN])
    );
}

// ---------------------------------------------------------------------------
// Mailmap and CODEOWNERS, through the whole pipeline
// ---------------------------------------------------------------------------

const MAILMAP: &str = "# people\n\
Grace Fixture <grace@example.test> <grace.old@example.test>\n\
Grace Fixture <grace@example.test>\n\
Proper Four <four@example.test> Commit Four <shared@example.test>\n\
Proper Five <five@example.test> Commit Five <shared@example.test>\n\
<ada@example.test> <ADA.old@example.test>\n";

#[test]
fn mailmap_and_codeowners_reach_the_catalog_and_the_queries() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write(".mailmap", MAILMAP);
    repo.write(
        "CODEOWNERS",
        "*       @acme/all\n/src/   @grace ada@example.test\n/vendor/\n",
    );
    repo.write("docs/CODEOWNERS", "* @docs-only\n");
    repo.write("src/x.txt", "0\n");
    let c0 = repo.commit("Start");
    let mut by = |n: u32, name: &str, email: &str| {
        repo.write("src/x.txt", format!("{n}\n"));
        repo.commit_as(&format!("Edit {n}"), name, email)
    };
    let c1 = by(1, "Grace Fixture", "grace.old@example.test");
    let c2 = by(2, "G. Fixture", "grace@example.test");
    let c3 = by(3, "Commit Four", "shared@example.test");
    let c4 = by(4, "Commit Five", "shared@example.test");
    let c5 = by(5, "Ada Old", "ADA.old@example.test");

    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    let sync = || {
        let lease = t.lease();
        let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert!(report.ok(), "{report:#?}");
    };
    sync();
    let catalog = |sql: &str| rows(&Catalog::open_ro(&t.root).unwrap().conn, sql);
    assert_eq!(
        catalog("SELECT email, canonical_name, canonical_email FROM identity ORDER BY email"),
        [
            "ada.old@example.test||ada@example.test",
            "grace.old@example.test|Grace Fixture|grace@example.test",
            "grace@example.test|Grace Fixture|grace@example.test",
        ],
        "the address two people share has no row"
    );
    assert_eq!(
        catalog("SELECT ord, pattern, owner FROM owner ORDER BY ord, owner"),
        [
            "1|*|@acme/all",
            "2|/src/|@grace",
            "2|/src/|ada@example.test",
            "3|/vendor/|",
        ],
        "the root file wins over docs/, and a line without owners keeps a row"
    );

    {
        let view = RepoView::open(&t.root, REPO).unwrap();
        let head = head(&view);
        let person = |who: &str| {
            let q = HistoryQuery {
                author: author(|a| a.person = Some(who.into())),
                ..query()
            };
            commit_oids(&history::log(&view, &head, &q).unwrap())
        };
        assert_eq!(person("Grace Fixture"), [c2, c1]);
        assert_eq!(person("grace@example.test"), [c2, c1]);
        assert_eq!(person("GRACE fixture"), [c2, c1]);
        assert_eq!(person("Grace Fixture <grace@example.test>"), [c2, c1]);
        assert_eq!(
            person("grace.old@example.test"),
            [],
            "that address is nobody after mailmap"
        );
        assert_eq!(person("G. Fixture"), []);
        assert_eq!(person("Proper Four"), [c3]);
        assert_eq!(person("five@example.test"), [c4]);
        assert_eq!(person("shared@example.test"), []);
        assert_eq!(person("ada@example.test"), [c5, c0]);
        assert_eq!(
            person("Ada Old"),
            [c5],
            "the name stands where the file gives none"
        );

        let q = HistoryQuery {
            group_by: Some("author".into()),
            ..query()
        };
        let (groups, signals) = history::activity(&view, &head, &q).unwrap();
        let keys: Vec<(&str, u64)> = groups.iter().map(|g| (g.key.as_str(), g.commits)).collect();
        assert_eq!(
            keys,
            [
                ("Grace Fixture <grace@example.test>", 2),
                ("Ada Fixture <ada@example.test>", 1),
                ("Ada Old <ada@example.test>", 1),
                ("Proper Five <five@example.test>", 1),
                ("Proper Four <four@example.test>", 1),
            ]
        );
        assert!(groups.iter().all(|g| g.authors == 1));
        assert_eq!(signals, None);
        let q = HistoryQuery {
            group_by: Some("repo".into()),
            ..query()
        };
        let (groups, _) = history::activity(&view, &head, &q).unwrap();
        assert_eq!(
            (groups[0].commits, groups[0].authors),
            (6, 4),
            "people, not addresses"
        );
        assert_eq!(history::churn(&view, &head, None).unwrap().authors, 4);
    }

    // The files move and change: the rows follow the default head.
    repo.remove("CODEOWNERS");
    repo.write(".github/CODEOWNERS", "# owners\n[Section]\n*.rs @rust\n");
    repo.remove(".mailmap");
    repo.commit("Move the owners, drop the mailmap");
    sync();
    assert_eq!(catalog("SELECT count(*) FROM identity"), ["0"]);
    assert_eq!(
        catalog("SELECT ord, pattern, owner FROM owner ORDER BY ord, owner"),
        ["3|*.rs|@rust"]
    );
    // A symbolic link named CODEOWNERS is not a file to read.
    repo.remove(".github");
    repo.remove("docs/CODEOWNERS");
    repo.symlink("CODEOWNERS", "src/x.txt");
    repo.commit("A link");
    sync();
    assert_eq!(catalog("SELECT count(*) FROM owner"), ["0"]);
}

// ---------------------------------------------------------------------------
// When
// ---------------------------------------------------------------------------

fn at(time: &str) -> i64 {
    parse_rfc3339(time).unwrap()
}

#[test]
fn a_when_resolves_to_a_commit_on_the_chain() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    let commit_at = |repo: &mut TestRepo, time: &str, n: u32| {
        repo.write("f.txt", format!("{n}\n"));
        repo.set_time(at(time));
        repo.commit(&format!("c{n}"))
    };
    let c0 = commit_at(&mut repo, "2024-01-10T12:00:00Z", 0);
    let c1 = commit_at(&mut repo, "2024-01-15T00:00:00Z", 1);
    repo.tag("v1", None);
    let c2 = commit_at(&mut repo, "2024-01-15T23:59:59Z", 2);
    let c3 = commit_at(&mut repo, "2024-01-20T08:00:00Z", 3);
    repo.branch("other").checkout("other");
    let off = commit_at(&mut repo, "2024-01-21T08:00:00Z", 9);
    repo.checkout("main");
    let mut indexed = Indexed::build(&tmp.path().join("ix"), &repo);
    let view = indexed.view();
    let head = head(&view);
    let resolve = |input: &str, bound| history::resolve_when(&view, &head, input, bound);
    let upper = |input: &str| resolve(input, WhenBound::Upper).map(|r| r.commit);
    let lower = |input: &str| resolve(input, WhenBound::Lower).map(|r| r.commit);

    // Dates, as an upper bound: the day includes its last second.
    assert_eq!(upper("2024-01-15").unwrap(), c2);
    assert_eq!(upper("2024-01-14").unwrap(), c0);
    assert_eq!(upper("2024-01-10").unwrap(), c0);
    assert_eq!(upper("2030-01-01").unwrap(), c3);
    assert_eq!(upper("2024-01-09").unwrap_err().code(), "not_found");
    // Times: not later than.
    assert_eq!(upper("2024-01-15T00:00:00Z").unwrap(), c1);
    assert_eq!(upper("2024-01-14T23:59:59Z").unwrap(), c0);
    assert_eq!(upper("2024-01-15T01:00:00+01:00").unwrap(), c1);
    assert_eq!(upper("2024-01-15T23:59:58Z").unwrap(), c1);
    // As a lower bound: the commit before the day starts, so the day itself is in range.
    assert_eq!(lower("2024-01-15").unwrap(), c0);
    assert_eq!(lower("2024-01-16").unwrap(), c2);
    assert_eq!(lower("2024-01-11").unwrap(), c0);
    assert_eq!(lower("2030-01-01").unwrap(), c3);
    assert_eq!(lower("2024-01-10").unwrap_err().code(), "not_found");
    // Times: earlier than.
    assert_eq!(lower("2024-01-15T00:00:00Z").unwrap(), c0);
    assert_eq!(lower("2024-01-15T00:00:01Z").unwrap(), c1);

    let day = resolve("2024-01-15", WhenBound::Upper).unwrap();
    assert_eq!(
        serde_json::to_value(&day).unwrap(),
        serde_json::json!({
            "input": "2024-01-15", "as": "date", "repo": REPO, "ref": MAIN,
            "commit": c2.to_hex(), "commit_time": "2024-01-15T23:59:59Z",
        })
    );
    // "What changed on the 15th": both bounds include the named day.
    let q = HistoryQuery {
        since: Some(lower("2024-01-15").unwrap()),
        until: Some(upper("2024-01-15").unwrap()),
        ..query()
    };
    assert_eq!(
        commit_oids(&history::log(&view, &head, &q).unwrap()),
        [c2, c1]
    );

    // Commits and refs.
    let full = resolve(&c1.to_hex(), WhenBound::Upper).unwrap();
    assert_eq!((full.as_, full.commit), (ResolvedAs::Commit, c1));
    assert_eq!(full.commit_time, "2024-01-15T00:00:00Z");
    let short = resolve(&c1.to_hex()[..7], WhenBound::Lower).unwrap();
    assert_eq!((short.as_, short.commit), (ResolvedAs::Commit, c1));
    for name in ["main", "refs/heads/main", "HEAD"] {
        let r = resolve(name, WhenBound::Upper).unwrap();
        assert_eq!(
            (r.as_, r.commit, r.ref_.as_str()),
            (ResolvedAs::Ref, c3, MAIN),
            "{name}"
        );
    }
    let tag = resolve("v1", WhenBound::Upper).unwrap();
    assert_eq!(
        (tag.as_, tag.commit, tag.input.as_str()),
        (ResolvedAs::Ref, c1, "v1")
    );
    assert_eq!(resolve(" v1 ", WhenBound::Upper).unwrap().commit, c1);
    for nothing in ["nope", "2024-01", "abc", "", "2024-13-45"] {
        assert_eq!(
            resolve(nothing, WhenBound::Upper).unwrap_err().code(),
            "not_found",
            "{nothing:?}"
        );
    }
    // A commit the mirror has and no tracked ref reaches.
    assert_eq!(upper("other").unwrap_err().code(), "not_indexed");
    assert_eq!(upper(&off.to_hex()).unwrap_err().code(), "not_indexed");
    let q = HistoryQuery {
        until: Some(off),
        ..query()
    };
    assert_eq!(
        history::log(&view, &head, &q).unwrap_err().code(),
        "not_indexed"
    );
    // Such a commit can still be shown: from git alone, without what only the index has.
    let shown = history::commit(&view, &off, true).unwrap();
    assert_eq!(shown.subject, "c9");
    assert_eq!(shown.time, "2024-01-21T08:00:00Z");
    assert_eq!(shown.parents, Some(vec![c3]));
    assert_eq!(
        serde_json::to_value(shown.files.as_ref().unwrap()).unwrap(),
        serde_json::json!([{ "path": "f.txt", "status": "M", "added": 1, "deleted": 1 }])
    );
    assert_eq!((shown.symbols, shown.contrib), (None, None));
    assert!(
        history::diff_text(&view, &off, None)
            .unwrap()
            .contains("-3\n+9\n")
    );

    // A tracked ref means its indexed head, even when the mirror is already ahead.
    let c4 = commit_at(&mut repo, "2024-01-12T09:00:00Z", 4);
    indexed.mirror.fetch(&repo.url()).unwrap();
    let ahead = indexed.view();
    assert_eq!(
        history::resolve_when(&ahead, &head, "main", WhenBound::Upper)
            .unwrap()
            .commit,
        c3
    );
    drop(ahead);

    // Committer times need not rise along a chain: "nearest the head" is by position.
    indexed.sync();
    let view = indexed.view();
    let head = self::head(&view);
    let upper = |input: &str| {
        history::resolve_when(&view, &head, input, WhenBound::Upper).map(|r| r.commit)
    };
    assert_eq!(head.commit, c4);
    assert_eq!(upper("2024-01-13").unwrap(), c4);
    assert_eq!(upper("2024-01-11").unwrap(), c0);
    assert_eq!(upper("2024-01-25").unwrap(), c4);
    assert_eq!(
        history::resolve_when(&view, &head, "2024-01-13", WhenBound::Lower)
            .unwrap()
            .commit,
        c4
    );
}

// ---------------------------------------------------------------------------
// Incremental equals one-shot
// ---------------------------------------------------------------------------

/// A history told in four pushes: edits, a merge, notes, deletions, a binary file, a
/// type change, a second merge of a branch that started long before.
fn push(repo: &mut TestRepo, step: usize) {
    match step {
        0 => {
            repo.write("src/a.rs", "fn a\n  1\n}\n\nfn b\n  1\n}\n");
            repo.write("doc.md", "# doc\n");
            repo.commit("Add a and b");
            repo.branch("old");
            repo.write("src/a.rs", "fn a\n  1\n}\n\nfn b\n  2\n}\n");
            repo.commit("Change b\n\nCo-authored-by: Claude <noreply@anthropic.com>");
        }
        1 => {
            repo.branch("side").checkout("side");
            repo.write("src/c.rs", "fn c\n  1\n}\n");
            let s1 = repo.commit_as("Add c", "Grace Fixture", "grace@example.test");
            repo.write("src/c.rs", "fn c\n  2\n}\nstruct S;\n");
            repo.commit_as("Grow c", "Grace Fixture", "grace@example.test");
            repo.checkout("main");
            repo.write("doc.md", "# doc\n\nmore\n");
            repo.commit("Document");
            repo.merge("side", "Merge side");
            repo.add_note(history::AI_NOTES_REF, &s1, AI_NOTE);
        }
        2 => {
            repo.remove("src/a.rs");
            repo.write("logo.png", b"\x89PNG\x00\x01");
            repo.remove("doc.md");
            repo.symlink("doc.md", "src/c.rs");
            repo.commit("Drop a, add a logo, link the doc\n\nAssisted-by: codex:gpt-5");
        }
        _ => {
            repo.checkout("old");
            repo.write("src/old.rs", "fn old\n  1\n}\n");
            repo.commit("Old work");
            repo.checkout("main");
            repo.merge("old", "Merge old work");
            let first = repo.rev("HEAD~3");
            repo.add_note(history::AI_NOTES_REF, &first, "not a known format");
            repo.write("src/c.rs", "fn c\n  3\n}\nstruct S;\n");
            repo.commit("Tune c");
        }
    }
}

#[test]
fn an_index_built_push_by_push_equals_one_built_at_once() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    push(&mut repo, 0);
    let mut stepwise = Indexed::new(&tmp.path().join("stepwise"), &repo);
    let mut inserted = stepwise.sync()[0].commits;
    for step in 1..4 {
        push(&mut repo, step);
        let stats = stepwise.sync();
        assert!(!stats[0].rewritten);
        inserted += stats[0].commits;
        // At every push, the same rows as an index that never saw the earlier state.
        assert_eq!(
            dump(&stepwise.conn),
            fresh_dump(tmp.path(), &format!("fresh-{step}"), &repo, &[MAIN]),
            "after push {step}"
        );
    }
    let at_once = Indexed::build(&tmp.path().join("at-once"), &repo);
    assert_eq!(dump(&stepwise.conn), dump(&at_once.conn));
    assert_eq!(inserted, at_once.count("commits") as u64);
    assert_eq!(
        at_once.count("commits").to_string(),
        repo.git(&["rev-list", "--count", "main"]).trim()
    );
    // For one ref that only moved forward, even the row ids agree.
    for sql in [
        "SELECT id, hex(oid) FROM commits ORDER BY id",
        "SELECT id, path, qname, kind FROM symkey ORDER BY id",
        "SELECT ref_id, ord, commit_id FROM chain ORDER BY ref_id, ord",
    ] {
        assert_eq!(stepwise.rows(sql), at_once.rows(sql), "{sql}");
    }
    // Every table this module fills has rows in that comparison.
    for table in [
        "commits",
        "chain",
        "change",
        "symkey",
        "sym_touch",
        "contrib",
        "attr",
    ] {
        assert!(at_once.count(table) > 0, "{table}");
    }

    // And the answers agree.
    let (a, b) = (stepwise.view(), at_once.view());
    let (ha, hb) = (head(&a), head(&b));
    for q in [
        HistoryQuery {
            detailed: true,
            ..query()
        },
        HistoryQuery {
            first_parent: false,
            path: Some("src".into()),
            detailed: true,
            ..query()
        },
        HistoryQuery {
            symbol: Some("c".into()),
            path: Some("src/c.rs".into()),
            ..query()
        },
    ] {
        let left = history::log(&a, &ha, &q).unwrap();
        assert!(!left.is_empty());
        assert_eq!(left, history::log(&b, &hb, &q).unwrap());
    }
    for words in ["c", "merge side", "doc"] {
        let q = CommitQuery {
            pattern: pattern(words, SearchMode::Words),
            messages: true,
            diffs: true,
            limit: 50,
            detailed: true,
            ..Default::default()
        };
        let left = history::search(&a, &ha, &q).unwrap();
        assert!(!left.is_empty(), "{words}");
        assert_eq!(left, history::search(&b, &hb, &q).unwrap(), "{words}");
    }
    let q = HistoryQuery {
        group_by: Some("author".into()),
        ..query()
    };
    assert_eq!(
        history::activity(&a, &ha, &q).unwrap(),
        history::activity(&b, &hb, &q).unwrap()
    );
}

// ---------------------------------------------------------------------------
// Rewritten history
// ---------------------------------------------------------------------------

#[test]
fn a_forced_push_leaves_the_index_as_if_built_from_nothing() {
    let tmp = tempfile::tempdir().unwrap();
    let (mut repo, c) = linear(&tmp.path().join("up"));
    let mut indexed = Indexed::build(&tmp.path().join("ix"), &repo);
    assert_eq!(
        indexed.rows("SELECT path, qname FROM symkey ORDER BY path"),
        ["src/a.rs|a", "src/b.rs|b"]
    );

    // The last two commits are replaced by two others.
    repo.git(&["checkout", "--quiet", "-B", "main", &c[1].to_hex()]);
    repo.write("src/z.rs", "fn z\n  1\n}\n");
    let d2 = repo.commit("Add z instead\n\nCo-authored-by: Grace Fixture <grace@example.test>");
    repo.write("src/z.rs", "fn z\n  2\n}\n");
    let d3 = repo.commit("Change z");
    let stats = indexed.sync();
    assert_eq!(
        stats,
        [RefStats {
            commits: 2,
            rewritten: true,
            skipped: 0
        }]
    );
    assert_eq!(
        indexed.rows(
            "SELECT ch.ord, lower(hex(c.oid)) FROM chain ch JOIN commits c ON c.id = ch.commit_id ORDER BY ch.ord"
        ),
        [c[0], c[1], d2, d3]
            .iter()
            .enumerate()
            .map(|(i, o)| format!("{i}|{o}"))
            .collect::<Vec<_>>()
    );
    // The mirror still holds the commits that were rewritten away; the index does not.
    assert!(indexed.mirror.has_commit(&c[3]));
    assert_eq!(indexed.count("commits"), 4);
    assert_eq!(
        indexed.rows("SELECT path, qname FROM symkey ORDER BY path"),
        ["src/a.rs|a", "src/z.rs|z"],
        "a symbol only the removed commits touched is gone"
    );
    assert_eq!(
        dump(&indexed.conn),
        fresh_dump(tmp.path(), "f1", &repo, &[MAIN])
    );
    // Ranked answers agree too: the words of the removed messages left the statistics.
    {
        let fresh = Indexed::build(&tmp.path().join("f1-again"), &repo);
        let (ours, theirs) = (indexed.view(), fresh.view());
        for words in ["a", "z", "add", "change"] {
            let q = CommitQuery {
                pattern: pattern(words, SearchMode::Words),
                messages: true,
                limit: 10,
                ..Default::default()
            };
            let hits = history::search(&ours, &head(&ours), &q).unwrap();
            assert!(!hits.is_empty(), "{words}");
            assert_eq!(
                hits,
                history::search(&theirs, &head(&theirs), &q).unwrap(),
                "{words}"
            );
        }
    }

    // The ref is only wound back.
    repo.git(&["checkout", "--quiet", "-B", "main", &d2.to_hex()]);
    assert_eq!(
        indexed.sync(),
        [RefStats {
            commits: 0,
            rewritten: true,
            skipped: 0
        }]
    );
    assert_eq!(indexed.count("chain"), 3);
    assert_eq!(
        dump(&indexed.conn),
        fresh_dump(tmp.path(), "f2", &repo, &[MAIN])
    );

    // And forward again along the same commits: an ordinary push.
    repo.git(&["checkout", "--quiet", "-B", "main", &d3.to_hex()]);
    assert_eq!(
        indexed.sync(),
        [RefStats {
            commits: 1,
            rewritten: false,
            skipped: 0
        }]
    );
    assert_eq!(
        dump(&indexed.conn),
        fresh_dump(tmp.path(), "f3", &repo, &[MAIN])
    );

    // The ref moves to a history that shares nothing with the old one.
    repo.git(&["checkout", "--quiet", "--orphan", "unrelated"]);
    repo.git(&["rm", "-r", "--quiet", "--cached", "."]);
    repo.remove("src");
    repo.write("new.txt", "new\n");
    repo.commit("A new beginning");
    repo.git(&["branch", "--quiet", "-M", "main"]);
    assert_eq!(
        indexed.sync(),
        [RefStats {
            commits: 1,
            rewritten: true,
            skipped: 0
        }]
    );
    assert_eq!(indexed.count("commits"), 1);
    assert_eq!(indexed.count("symkey"), 0);
    assert_eq!(indexed.count("contrib"), 0);
    assert_eq!(
        dump(&indexed.conn),
        fresh_dump(tmp.path(), "f4", &repo, &[MAIN])
    );
}

#[test]
fn a_fast_forward_through_another_branch_rebuilds_the_chain() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("a.txt", "0\n");
    let c0 = repo.commit("c0");
    repo.branch("feature");
    repo.write("a.txt", "1\n");
    let c1 = repo.commit("c1");
    let mut indexed = Indexed::build(&tmp.path().join("ix"), &repo);
    // `feature` merges `main` into itself, and `main` is then moved to that merge: the
    // old head is still reachable, but it is no longer on the first-parent chain.
    repo.checkout("feature");
    repo.write("f.txt", "f\n");
    let f1 = repo.commit("f1");
    let merge = repo.merge("main", "Merge main into feature");
    repo.git(&["branch", "--quiet", "--force", "main", "feature"]);
    assert_eq!(
        indexed.sync(),
        [RefStats {
            commits: 2,
            rewritten: true,
            skipped: 0
        }]
    );
    assert_eq!(
        indexed.rows(
            "SELECT lower(hex(c.oid)) FROM chain ch JOIN commits c ON c.id = ch.commit_id ORDER BY ch.ord"
        ),
        [c0, f1, merge].map(|o| o.to_hex())
    );
    assert_eq!(
        indexed.count("commits"),
        4,
        "the old head is still reached, through the merge"
    );
    assert_eq!(indexed_changes(&indexed, &merge), ["a.txt|M|1|1"]);
    assert_eq!(
        indexed.rows(&format!(
            "SELECT count(*) FROM commits WHERE lower(hex(oid)) = '{c1}'"
        )),
        ["1"]
    );
    assert_eq!(
        dump(&indexed.conn),
        fresh_dump(tmp.path(), "f1", &repo, &[MAIN])
    );
}

#[test]
fn several_refs_share_commits_and_a_dropped_ref_takes_its_own_away() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("a.txt", "0\n");
    let c0 = repo.commit("c0");
    repo.branch("release");
    repo.write("a.txt", "1\n");
    let c1 = repo.commit("c1");
    repo.checkout("release");
    repo.write("r.txt", "r\n");
    let r1 = repo.commit("r1\n\nCo-authored-by: Claude <noreply@anthropic.com>");
    repo.checkout("main");
    repo.write("a.txt", "2\n");
    let c2 = repo.commit("c2");
    let both = [MAIN, "refs/heads/release"];
    let mut indexed = Indexed::new(&tmp.path().join("ix"), &repo).track(&both);
    let stats = indexed.sync();
    assert_eq!(
        stats.iter().map(|s| s.commits).collect::<Vec<_>>(),
        [3, 1],
        "the commit both refs share is inserted once"
    );
    assert_eq!(
        indexed.rows(
            "SELECT h.ref_name, ch.ord, lower(hex(c.oid)) FROM chain ch
             JOIN commits c ON c.id = ch.commit_id JOIN head h ON h.ref_id = ch.ref_id
             ORDER BY h.ref_name, ch.ord"
        ),
        [
            format!("refs/heads/main|0|{c0}"),
            format!("refs/heads/main|1|{c1}"),
            format!("refs/heads/main|2|{c2}"),
            format!("refs/heads/release|0|{c0}"),
            format!("refs/heads/release|1|{r1}"),
        ]
    );
    {
        let view = indexed.view();
        assert_eq!(view.heads.len(), 2);
        let main = view.head(None).unwrap().clone();
        let release = view.head(Some("release")).unwrap().clone();
        let log = |head: &Head, first_parent: bool| {
            let q = HistoryQuery {
                first_parent,
                ..query()
            };
            commit_oids(&history::log(&view, head, &q).unwrap())
        };
        assert_eq!(log(&main, true), [c2, c1, c0]);
        assert_eq!(log(&release, true), [r1, c0]);
        // Without first_parent: what that head reaches, not the whole table.
        assert_eq!(log(&main, false), [c2, c1, c0]);
        assert_eq!(log(&release, false), [r1, c0]);
        let r = history::resolve_when(&view, &main, "release", WhenBound::Upper).unwrap();
        assert_eq!((r.commit, r.ref_.as_str()), (r1, "refs/heads/release"));
        // A date resolves on the chain of the ref that was asked about.
        let on_release =
            history::resolve_when(&view, &release, "2030-01-01", WhenBound::Upper).unwrap();
        assert_eq!(
            (on_release.commit, on_release.ref_.as_str()),
            (r1, "refs/heads/release")
        );
        // A commit of the other ref as `until`: its own chain.
        let q = HistoryQuery {
            until: Some(r1),
            ..query()
        };
        assert_eq!(
            commit_oids(&history::log(&view, &main, &q).unwrap()),
            [r1, c0]
        );
    }
    assert_eq!(
        dump(&indexed.conn),
        fresh_dump(tmp.path(), "f1", &repo, &both)
    );

    // The config stops tracking `release`.
    indexed.refs = vec![MAIN.to_string()];
    assert!(indexed.sync().is_empty());
    assert_eq!(indexed.count("commits"), 3);
    assert_eq!(indexed.count("contrib"), 0);
    assert_eq!(
        dump(&indexed.conn),
        fresh_dump(tmp.path(), "f2", &repo, &[MAIN])
    );

    // And tracks it again, in the other order.
    let reversed = ["refs/heads/release", MAIN];
    indexed.refs = reversed.iter().map(|r| r.to_string()).collect();
    assert_eq!(indexed.sync()[0].commits, 1);
    assert_eq!(
        dump(&indexed.conn),
        fresh_dump(tmp.path(), "f3", &repo, &reversed)
    );

    // Nothing tracked at all: nothing left.
    indexed.refs.clear();
    indexed.sync();
    for table in ["commits", "chain", "change", "contrib"] {
        assert_eq!(indexed.count(table), 0, "{table}");
    }
    assert!(dump(&indexed.conn).is_empty());
}

// ---------------------------------------------------------------------------
// Symbols
// ---------------------------------------------------------------------------

#[test]
fn symbol_touches_follow_the_hunks() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("a.rs", "fn a\n  1\n}\n\nfn b\n  1\n}\n");
    repo.write("notes.txt", "fn not_code\n}\n");
    let c0 = repo.commit("Add a and b");
    repo.write("a.rs", "fn a\n  1\n}\n\nfn b\n  2\n}\n");
    let c1 = repo.commit("Change b");
    repo.write(
        "a.rs",
        "fn a\n  1\n}\n\nfn b\n  2\n}\n\nfn c\n  1\n}\nstruct S;\n",
    );
    let c2 = repo.commit("Add c and S");
    repo.write("a.rs", "fn b\n  2\n}\n\nfn c\n  1\n}\nstruct S;\n");
    let c3 = repo.commit("Drop a");
    repo.remove("a.rs");
    repo.write("lib.rs", "fn b\n  2\n}\n\nfn c\n  1\n}\nstruct S;\n");
    let c4 = repo.commit("Move the file");
    repo.write("notes.txt", "fn not_code\n  changed\n}\n");
    let c5 = repo.commit("Notes only");
    let indexed = Indexed::build(&tmp.path().join("ix"), &repo);

    assert_eq!(
        indexed.rows(
            "SELECT c.subject, k.path, k.qname, k.kind, t.touch FROM sym_touch t
             JOIN commits c ON c.id = t.commit_id JOIN symkey k ON k.id = t.key_id
             ORDER BY c.id, k.path, k.qname"
        ),
        [
            "Add a and b|a.rs|a|function|A",
            "Add a and b|a.rs|b|function|A",
            "Change b|a.rs|b|function|M",
            "Add c and S|a.rs|S|struct|A",
            "Add c and S|a.rs|c|function|A",
            "Drop a|a.rs|a|function|D",
            // No rename detection: a moved file is a delete and an add.
            "Move the file|a.rs|S|struct|D",
            "Move the file|a.rs|b|function|D",
            "Move the file|a.rs|c|function|D",
            "Move the file|lib.rs|S|struct|A",
            "Move the file|lib.rs|b|function|A",
            "Move the file|lib.rs|c|function|A",
        ]
    );
    assert_eq!(indexed.count("symkey"), 7);

    let view = indexed.view();
    let head = head(&view);
    let by = |symbol: &str, path: Option<&str>| {
        let q = HistoryQuery {
            symbol: Some(symbol.into()),
            path: path.map(str::to_string),
            ..query()
        };
        commit_oids(&history::log(&view, &head, &q).unwrap())
    };
    assert_eq!(by("b", Some("a.rs")), [c4, c1, c0]);
    assert_eq!(by("b", Some("lib.rs")), [c4]);
    assert_eq!(by("b", None), [c4, c1, c0]);
    assert_eq!(by("b", Some("*.rs")), [c4, c1, c0]);
    assert_eq!(by("a", Some("a.rs")), [c3, c0]);
    assert_eq!(by("S", None), [c4, c2]);
    assert_eq!(by("zzz", None), []);
    assert_eq!(by("b", Some("notes.txt")), []);

    let detail = history::commit(&view, &c2, true).unwrap();
    assert_eq!(
        serde_json::to_value(detail.symbols.unwrap()).unwrap(),
        serde_json::json!([
            { "path": "a.rs", "symbol": "S", "touch": "A" },
            { "path": "a.rs", "symbol": "c", "touch": "A" },
        ])
    );
    assert_eq!(
        history::commit(&view, &c5, true).unwrap().symbols,
        Some(Vec::new()),
        "a commit that touched no symbol says so with an empty list"
    );

    // An index built without an extractor has no symbol rows.
    let mut plain = Indexed::new(&tmp.path().join("plain"), &repo).without_symbols();
    plain.sync();
    assert_eq!(plain.count("symkey"), 0);
    assert_eq!(plain.count("sym_touch"), 0);
    assert_eq!(plain.count("change"), indexed.count("change"));
}

// ---------------------------------------------------------------------------
// Blame
// ---------------------------------------------------------------------------

#[test]
fn blame_names_the_commit_of_each_line() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("f.txt", "a\nb\nc\nd\n");
    let c0 = repo.commit("Four lines");
    repo.write("f.txt", "a\nB\nc\nd\n");
    let c1 = repo.commit("Change the second");
    repo.write("f.txt", "a\nB\nc\nd\ne\n");
    let c2 = repo.commit_as("Add a fifth", "Grace Fixture", "grace@example.test");
    let indexed = Indexed::build(&tmp.path().join("ix"), &repo);
    let view = indexed.view();
    let head = head(&view);
    let blame = |q: &HistoryQuery| history::blame(&view, &head, q);
    let file = HistoryQuery {
        path: Some("f.txt".into()),
        ..query()
    };

    let spans = blame(&file).unwrap();
    let got: Vec<(Lines, Oid)> = spans
        .iter()
        .map(|s| (s.lines, s.commit.loc.commit))
        .collect();
    assert_eq!(
        got,
        [([1, 1], c0), ([2, 2], c1), ([3, 4], c0), ([5, 5], c2)]
    );
    assert_eq!(spans[3].commit.subject, "Add a fifth");
    assert!(spans[3].commit.author.is_none(), "concise");
    // Line by line, against git blame.
    let per_line: Vec<Oid> = spans
        .iter()
        .flat_map(|s| (s.lines[0]..=s.lines[1]).map(|_| s.commit.loc.commit))
        .collect();
    let from_git: Vec<Oid> = git_lines(&repo, &["blame", "--porcelain", "f.txt"])
        .iter()
        .filter_map(|l| {
            let first = l.split(' ').next()?;
            Oid::from_hex(first).filter(|_| l.split(' ').count() >= 3)
        })
        .collect();
    assert_eq!(per_line, from_git);
    // Asking again gives the same answer (the second time from memory).
    assert_eq!(blame(&file).unwrap(), spans);

    let span = HistoryQuery {
        lines: Some([2, 3]),
        detailed: true,
        ..file.clone()
    };
    let spans = blame(&span).unwrap();
    assert_eq!(spans.len(), 2);
    assert_eq!((spans[0].lines, spans[0].commit.loc.commit), ([2, 2], c1));
    assert_eq!((spans[1].lines, spans[1].commit.loc.commit), ([3, 3], c0));
    assert_eq!(spans[0].commit.author.as_ref().unwrap().name, AUTHOR_NAME);
    assert_eq!(spans[0].commit.files.as_ref().unwrap().len(), 1);

    // `until` is the revision that is read.
    let old = HistoryQuery {
        until: Some(c0),
        ..file.clone()
    };
    let spans = blame(&old).unwrap();
    assert_eq!(spans.len(), 1);
    assert_eq!((spans[0].lines, spans[0].commit.loc.commit), ([1, 4], c0));
    // limit: the first spans in line order.
    let first = HistoryQuery {
        limit: 1,
        ..file.clone()
    };
    assert_eq!(blame(&first).unwrap().len(), 1);

    assert_eq!(
        blame(&query()).unwrap_err().to_json()["error"]["field"],
        "path"
    );
    let missing = HistoryQuery {
        path: Some("nope.txt".into()),
        ..query()
    };
    assert_eq!(blame(&missing).unwrap_err().code(), "not_found");
    let outside = HistoryQuery {
        lines: Some([9, 10]),
        ..file.clone()
    };
    assert_eq!(
        blame(&outside).unwrap_err().to_json()["error"]["field"],
        "lines"
    );
    let cut = HistoryQuery {
        lines: Some([5, 99]),
        ..file
    };
    assert_eq!(blame(&cut).unwrap()[0].lines, [5, 5]);
}

// ---------------------------------------------------------------------------
// Pickaxe
// ---------------------------------------------------------------------------

#[test]
fn pickaxe_finds_commits_that_add_or_remove_a_matching_line() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("f.txt", "alpha\nbeta\n");
    repo.write("g.txt", "gamma\n");
    let c0 = repo.commit("Start");
    repo.write("f.txt", "alpha\nbeta\nneedle one\n");
    let c1 = repo.commit("Add a needle");
    repo.write("g.txt", "gamma\nNEEDLE two\n");
    let c2 = repo.commit_as("Add another", "Grace Fixture", "grace@example.test");
    repo.write("f.txt", "alpha\nbeta\n");
    let c3 = repo.commit("Remove the first needle");
    repo.write("g.txt", "gamma\nNEEDLE two\nhaystack\n");
    repo.write("bin.dat", b"\x00needle in binary\n");
    let c4 = repo.commit("Hay, and a binary needle");
    let indexed = Indexed::build(&tmp.path().join("ix"), &repo);
    let view = indexed.view();
    let head = head(&view);
    let find = |pattern: Pattern, edit: &dyn Fn(&mut HistoryQuery)| {
        let mut q = HistoryQuery {
            pattern: Some(pattern),
            ..query()
        };
        edit(&mut q);
        commit_oids(&history::pickaxe(&view, &head, &q).unwrap())
    };
    let literal = |text: &str| pattern(text, SearchMode::Literal);
    let regex = |text: &str| pattern(text, SearchMode::Regex);
    let plain = |_: &mut HistoryQuery| {};

    assert_eq!(
        find(literal("needle"), &plain),
        [c3, c2, c1],
        "added and removed lines; the binary file is not looked at"
    );
    assert_eq!(
        find(literal("needle"), &plain),
        oids(&git_lines(
            &repo,
            &[
                "log",
                "-G",
                "needle",
                "-i",
                "--format=%H",
                "--",
                "f.txt",
                "g.txt"
            ]
        ))
    );
    let sensitive = Pattern {
        case_sensitive: true,
        ..literal("needle")
    };
    assert_eq!(find(sensitive, &plain), [c3, c1]);
    assert_eq!(
        find(literal("needle"), &|q| q.path = Some("g.txt".into())),
        [c2]
    );
    assert_eq!(find(literal("needle"), &|q| q.since = Some(c1)), [c3, c2]);
    assert_eq!(find(literal("needle"), &|q| q.until = Some(c2)), [c2, c1]);
    assert_eq!(find(literal("needle"), &|q| q.limit = 1), [c3]);
    assert_eq!(
        find(literal("needle"), &|q| {
            q.author = author(|a| a.person = Some("grace@example.test".into()))
        }),
        [c2]
    );
    assert_eq!(find(regex("^needle \\w+$"), &plain), [c3, c2, c1]);
    assert_eq!(find(regex("two$"), &plain), [c2]);
    assert_eq!(find(literal("a.b"), &plain), [], "a literal dot is a dot");
    // A line that is only context is neither added nor removed.
    assert_eq!(find(literal("alpha"), &plain), [c0]);
    assert_eq!(find(literal("haystack"), &plain), [c4]);
    assert_eq!(find(literal("nothing like it"), &plain), []);

    let scan = history::pickaxe_scan(
        &view,
        &head,
        &HistoryQuery {
            pattern: Some(literal("needle")),
            detailed: true,
            ..query()
        },
    )
    .unwrap();
    assert!(!scan.truncated);
    assert_eq!(scan.resume, None);
    assert_eq!(scan.items[0].files.as_ref().unwrap()[0].path, "f.txt");

    // The page after a commit.
    let page = HistoryQuery {
        pattern: Some(literal("needle")),
        limit: 1,
        ..query()
    };
    let next = history::pickaxe_scan_after(&view, &head, &page, &c3).unwrap();
    assert_eq!(commit_oids(&next.items), [c2]);
    let next = history::pickaxe_scan_after(&view, &head, &page, &c1).unwrap();
    assert!(next.items.is_empty() && !next.truncated);

    let err = history::pickaxe(&view, &head, &query()).unwrap_err();
    assert_eq!(err.to_json()["error"]["field"], "query");
    let bad = HistoryQuery {
        pattern: Some(regex("(unclosed")),
        ..query()
    };
    assert_eq!(
        history::pickaxe(&view, &head, &bad).unwrap_err().code(),
        "invalid_argument"
    );
}

#[test]
fn a_scan_that_hits_its_cap_says_so() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("first.txt", "token first\n");
    let c0 = repo.commit("First");
    for n in 0..history::SCAN_MAX_CHANGES + 1 {
        repo.write(&format!("many/f{n:05}.txt"), format!("filler {n}\n"));
    }
    let c1 = repo.commit("Many files");
    repo.write("last.txt", "token last\n");
    let c2 = repo.commit("Last");
    let indexed = Indexed::build(&tmp.path().join("ix"), &repo);
    let view = indexed.view();
    let head = head(&view);
    let q = HistoryQuery {
        pattern: Some(pattern("token", SearchMode::Literal)),
        ..query()
    };
    // The newest commit is found, then the scan runs out inside the big one.
    let scan = history::pickaxe_scan(&view, &head, &q).unwrap();
    assert_eq!(commit_oids(&scan.items), [c2]);
    assert!(scan.truncated);
    assert_eq!(scan.resume, Some(c1), "where to go on from");
    let err = history::pickaxe(&view, &head, &q).unwrap_err();
    assert_eq!(
        err.code(),
        "not_indexed",
        "never a list that only looks complete"
    );
    // A caller that got what it asked for was not cut short.
    let one = HistoryQuery {
        limit: 1,
        ..q.clone()
    };
    let scan = history::pickaxe_scan(&view, &head, &one).unwrap();
    assert_eq!(
        (commit_oids(&scan.items), scan.truncated),
        (vec![c2], false)
    );
    // Narrowing gets to the end.
    let narrowed = HistoryQuery {
        path: Some("*.txt".into()),
        ..q.clone()
    };
    assert_eq!(
        commit_oids(&history::pickaxe(&view, &head, &narrowed).unwrap()),
        [c2, c0]
    );
    let diffs = CommitQuery {
        pattern: pattern("token", SearchMode::Literal),
        diffs: true,
        limit: 10,
        ..Default::default()
    };
    let scan = history::search_scan(&view, &head, &diffs).unwrap();
    assert!(scan.truncated);
    assert_eq!(scan.items.len(), 1);
    assert_eq!(
        history::search(&view, &head, &diffs).unwrap_err().code(),
        "not_indexed"
    );
}

// ---------------------------------------------------------------------------
// Unified diff
// ---------------------------------------------------------------------------

/// Git's own patch for a commit, with the function names it appends to hunk headers
/// taken off (they are a display heuristic, not part of the diff).
fn git_patch(repo: &TestRepo, commit: &Oid, path: Option<&str>) -> String {
    let hex = commit.to_hex();
    let parents = repo.git(&["rev-list", "--parents", "-n", "1", &hex]);
    let old = match parents.split_whitespace().nth(1) {
        Some(parent) => parent.to_string(),
        // The empty tree.
        None => repo
            .git_stdin(&["hash-object", "-t", "tree", "--stdin"], b"")
            .trim()
            .to_string(),
    };
    let mut args = vec![
        "diff",
        "--no-renames",
        "--diff-algorithm=histogram",
        "--no-color",
        "--no-ext-diff",
        &old,
        &hex,
    ];
    if let Some(path) = path {
        args.extend(["--", path]);
    }
    let mut out = String::new();
    for line in repo.git(&args).lines() {
        match line.strip_prefix("@@ ").and_then(|rest| rest.find(" @@")) {
            Some(end) => out.push_str(&line[..end + 6]),
            None => out.push_str(line),
        }
        out.push('\n');
    }
    out
}

#[test]
fn the_diff_of_a_commit_reads_like_gits() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    let numbered: String = (1..=40).map(|n| format!("line {n}\n")).collect();
    repo.write("long.txt", &numbered);
    repo.write("text.txt", "one\ntwo\nthree");
    repo.write("bin.dat", b"\x00\x01binary\n");
    repo.write("empty.txt", "");
    repo.write("tool.sh", "#!/bin/sh\n");
    repo.write("dir/gone.txt", "going\n");
    let c0 = repo.commit("Add everything");
    repo.write(
        "long.txt",
        numbered
            .replace("line 3\n", "LINE 3\n")
            .replace("line 7\n", "line 7\nline 7b\n")
            .replace("line 30\n", ""),
    );
    repo.write("text.txt", "one\n2\nthree\n");
    repo.write("bin.dat", b"\x00\x01changed\n");
    repo.remove("dir");
    repo.set_executable("tool.sh");
    repo.write("new.txt", "fresh\n");
    let c1 = repo.commit("Change everything");
    repo.remove("text.txt");
    repo.symlink("text.txt", "tool.sh");
    repo.write("tool.sh", "#!/bin/sh\nexit 0\n");
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let path = repo.path().join("tool.sh");
        std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o644)).unwrap();
    }
    let c2 = repo.commit("A link, and a mode with an edit");
    let indexed = Indexed::build(&tmp.path().join("ix"), &repo);
    let view = indexed.view();

    for commit in [c0, c1, c2] {
        let ours = history::diff_text(&view, &commit, None).unwrap();
        assert_eq!(ours, git_patch(&repo, &commit, None), "{commit}");
    }
    let ours = history::diff_text(&view, &c1, None).unwrap();
    for expected in [
        "@@ -1,10 +1,11 @@\n",
        "@@ -27,7 +28,6 @@\n",
        "Binary files a/bin.dat and b/bin.dat differ\n",
        "deleted file mode 100644\n",
        "old mode 100644\nnew mode 100755\n",
        "-two\n-three\n\\ No newline at end of file\n+2\n+three\n",
        "--- /dev/null\n+++ b/new.txt\n@@ -0,0 +1 @@\n+fresh\n",
    ] {
        assert!(ours.contains(expected), "{expected:?} not in:\n{ours}");
    }

    // Limited to a path, or a glob.
    assert_eq!(
        history::diff_text(&view, &c1, Some("text.txt")).unwrap(),
        git_patch(&repo, &c1, Some("text.txt"))
    );
    assert_eq!(
        history::diff_text(&view, &c1, Some("dir")).unwrap(),
        git_patch(&repo, &c1, Some("dir"))
    );
    let globbed = history::diff_text(&view, &c1, Some("*.txt")).unwrap();
    assert_eq!(globbed.matches("diff --git").count(), 3, "{globbed}");
    assert_eq!(history::diff_text(&view, &c1, Some("nothing")).unwrap(), "");

    // Cut to a number of lines, and flagged.
    let (cut, truncated) = history::diff_text_limited(&view, &c1, None, 5).unwrap();
    assert!(truncated);
    assert_eq!(cut.lines().count(), 5);
    assert!(ours.starts_with(&cut));
    let (whole, truncated) = history::diff_text_limited(&view, &c1, None, 10_000).unwrap();
    assert!(!truncated);
    assert_eq!(whole, ours);
    assert_eq!(
        history::diff_text_limited(&view, &c1, None, 0).unwrap(),
        (String::new(), true)
    );

    // A file over the size limit is named, not shown.
    let mut repo = TestRepo::init(tmp.path().join("big"));
    repo.write("big.txt", "x\n".repeat(MAX_TEXT_BYTES as usize));
    let big = repo.commit("Big");
    let indexed = Indexed::build(&tmp.path().join("ix-big"), &repo);
    let view = indexed.view();
    let text = history::diff_text(&view, &big, None).unwrap();
    assert!(
        text.ends_with(
            "Files /dev/null and b/big.txt differ (not shown: larger than max_text_bytes)\n"
        ),
        "{text}"
    );
    let missing = Oid::from_hex(&"ef".repeat(20)).unwrap();
    assert_eq!(
        history::diff_text(&view, &missing, None)
            .unwrap_err()
            .code(),
        "not_found"
    );
}

// ---------------------------------------------------------------------------
// Search: commits and diffs
// ---------------------------------------------------------------------------

#[test]
fn commit_messages_and_diffs_are_searchable() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("f.txt", "let price = 1;\n");
    let c0 = repo.commit("Add the pricing client\n\nRounds every price down.");
    repo.write("f.txt", "let price = 1;\nlet rounded = price;\n");
    let c1 = repo.commit("Fix rounding\n\nThe price was rounded down; round to nearest.");
    repo.write("docs.md", "# docs\n");
    let c2 = repo.commit("Update docs");
    repo.write("f.txt", "let price = 2;\nlet rounded = price;\n");
    let c3 = repo
        .commit("Price lookups use the client\n\nCo-authored-by: Claude <noreply@anthropic.com>");
    let indexed = Indexed::build(&tmp.path().join("ix"), &repo);
    let view = indexed.view();
    let head = head(&view);
    let messages = |p: Pattern, edit: &dyn Fn(&mut CommitQuery)| {
        let mut q = CommitQuery {
            pattern: p,
            messages: true,
            limit: 20,
            ..Default::default()
        };
        edit(&mut q);
        history::search(&view, &head, &q).unwrap()
    };
    let commits_of = |hits: &[Hit]| -> Vec<Oid> {
        hits.iter()
            .map(|h| match &h.loc {
                Loc::Commit(loc) => loc.commit,
                other => panic!("not a commit location: {other:?}"),
            })
            .collect()
    };
    let sorted = |mut oids: Vec<Oid>| {
        oids.sort();
        oids
    };
    let plain = |_: &mut CommitQuery| {};
    let words = |text: &str| pattern(text, SearchMode::Words);
    let literal = |text: &str| pattern(text, SearchMode::Literal);
    let regex = |text: &str| pattern(text, SearchMode::Regex);

    // words: whole words, all of them, ranked by the index.
    let hits = messages(words("price"), &plain);
    assert_eq!(sorted(commits_of(&hits)), sorted(vec![c0, c1, c3]));
    assert!(hits.windows(2).all(|w| w[0].score >= w[1].score));
    assert!(
        hits.iter()
            .all(|h| h.scope == Scope::Commits && h.score > 0.0)
    );
    assert_eq!(
        commits_of(&hits)[0],
        c3,
        "a match in the subject of a short message ranks first"
    );
    assert_eq!(
        serde_json::to_value(&hits[0]).unwrap(),
        serde_json::json!({
            "loc": { "repo": REPO, "commit": c3.to_hex() },
            "scope": "commits",
            "score": hits[0].score,
        }),
        "concise: a location and a score"
    );
    assert_eq!(
        sorted(commits_of(&messages(words("price client"), &plain))),
        sorted(vec![c0, c3])
    );
    assert_eq!(
        commits_of(&messages(words("pric"), &plain)),
        [],
        "not a whole word"
    );
    assert_eq!(commits_of(&messages(words("PRICE lookups"), &plain)), [c3]);
    assert_eq!(commits_of(&messages(words("nothing"), &plain)), []);

    // literal: any substring, scored by matching lines, the subject counted twice.
    let hits = messages(literal("pric"), &plain);
    assert_eq!(commits_of(&hits), [c0, c3, c1]);
    assert_eq!(
        hits.iter().map(|h| h.score).collect::<Vec<_>>(),
        [3.0, 2.0, 1.0]
    );
    assert_eq!(commits_of(&messages(literal("the price"), &plain)), [c1]);
    assert_eq!(commits_of(&messages(literal("down; round"), &plain)), [c1]);
    assert_eq!(
        commits_of(&messages(literal("lookups use the client"), &plain)),
        [c3]
    );
    assert_eq!(commits_of(&messages(literal("ookups us"), &plain)), [c3]);
    let sensitive = Pattern {
        case_sensitive: true,
        ..literal("Price")
    };
    assert_eq!(commits_of(&messages(sensitive, &plain)), [c3]);
    // regex: line by line.
    assert_eq!(commits_of(&messages(regex("^fix"), &plain)), [c1]);
    assert_eq!(commits_of(&messages(regex("client$"), &plain)), [c3, c0]);
    assert_eq!(commits_of(&messages(regex("rounding\\s+The"), &plain)), []);
    let bad = CommitQuery {
        pattern: regex("(unclosed"),
        messages: true,
        limit: 5,
        ..Default::default()
    };
    assert_eq!(
        history::search(&view, &head, &bad).unwrap_err().code(),
        "invalid_argument"
    );

    // Filters.
    assert_eq!(
        commits_of(&messages(words("docs"), &|q| q.path = Some("docs.md".into()))),
        [c2]
    );
    assert_eq!(
        commits_of(&messages(words("docs"), &|q| q.path = Some("f.txt".into()))),
        []
    );
    assert_eq!(
        sorted(commits_of(
            &messages(words("price"), &|q| q.until = Some(c1))
        )),
        sorted(vec![c0, c1])
    );
    assert_eq!(
        commits_of(&messages(words("price"), &|q| q.since = Some(c1))),
        [c3]
    );
    assert_eq!(
        commits_of(&messages(literal("pric"), &|q| q.since = Some(c0))),
        [c3, c1]
    );
    assert_eq!(
        commits_of(&messages(words("price"), &|q| {
            q.author = author(|a| a.kind = Some(AuthorKind::Ai))
        })),
        [c3]
    );
    assert_eq!(
        commits_of(&messages(words("price"), &|q| {
            q.author = author(|a| a.id = Some("015ee0e9".into()))
        })),
        [],
        "a note author matches no commit"
    );
    assert_eq!(messages(words("price"), &|q| q.limit = 1).len(), 1);
    assert_eq!(messages(words("price"), &|q| q.limit = 0).len(), 0);
    assert_eq!(messages(words("price"), &|q| q.messages = false).len(), 0);

    // detailed: the matching lines and the commit.
    let hits = messages(literal("pric"), &|q| q.detailed = true);
    assert_eq!(
        hits[0].text.as_deref().unwrap(),
        ["Add the pricing client", "Rounds every price down."]
    );
    let detail = hits[0].commit.as_ref().unwrap();
    assert_eq!(detail.subject, "Add the pricing client");
    assert_eq!(detail.files.as_ref().unwrap().len(), 1);

    // diffs: the changed lines.
    let diffs = |p: Pattern, also_messages: bool| {
        let q = CommitQuery {
            pattern: p,
            messages: also_messages,
            diffs: true,
            limit: 20,
            detailed: true,
            ..Default::default()
        };
        history::search(&view, &head, &q).unwrap()
    };
    let hits = diffs(literal("rounded"), false);
    assert_eq!(commits_of(&hits), [c1]);
    assert_eq!((hits[0].scope, hits[0].score), (Scope::Diffs, 1.0));
    assert_eq!(hits[0].text.as_deref().unwrap(), ["+let rounded = price;"]);
    let hits = diffs(literal("price = "), false);
    assert_eq!(
        commits_of(&hits),
        [c3, c0],
        "two lines in the newer commit, one in the older"
    );
    assert_eq!(
        hits[0].text.as_deref().unwrap(),
        ["-let price = 1;", "+let price = 2;"]
    );
    // Both scopes at once: one hit per scope.
    let hits = diffs(words("rounded"), true);
    let scopes: Vec<(Scope, Oid)> = hits
        .iter()
        .map(|h| h.scope)
        .zip(commits_of(&hits))
        .collect();
    assert_eq!(scopes.len(), 2);
    assert!(scopes.contains(&(Scope::Commits, c1)) && scopes.contains(&(Scope::Diffs, c1)));
    // words over a diff: every word on some changed line of the commit.
    assert_eq!(commits_of(&diffs(words("rounded price"), false)), [c1]);
    assert_eq!(commits_of(&diffs(words("rounded docs"), false)), []);
}

// ---------------------------------------------------------------------------
// Activity and churn
// ---------------------------------------------------------------------------

#[test]
fn activity_groups_and_churn_count_what_the_rows_say() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    let mut commit = |time: &str, grace: bool, files: &[(&str, &str)]| {
        for (path, content) in files {
            repo.write(path, content);
        }
        repo.set_time(at(time));
        match grace {
            true => repo.commit_as("work", "Grace Fixture", "grace@example.test"),
            false => repo.commit("work"),
        }
    };
    let c0 = commit("2024-01-05T10:00:00Z", false, &[("src/a.txt", "1\n2\n3\n")]);
    let c1 = commit(
        "2024-02-10T10:00:00Z",
        true,
        &[("src/a.txt", "1\n2\n3\n4\n"), ("docs/d.md", "d\n")],
    );
    commit("2024-03-20T10:00:00Z", false, &[("docs/d.md", "D\nd2\n")]);
    commit("2024-04-25T10:00:00Z", true, &[("src/b.txt", "b\n")]);
    let c4 = commit("2024-04-30T10:00:00Z", false, &[("src/a.txt", "1\n3\n4\n")]);
    let indexed = Indexed::build(&tmp.path().join("ix"), &repo);
    let view = indexed.view();
    let head = head(&view);
    assert_eq!(head.commit, c4);
    let activity = |group_by: &str, edit: &dyn Fn(&mut HistoryQuery)| {
        let mut q = HistoryQuery {
            group_by: Some(group_by.into()),
            ..query()
        };
        edit(&mut q);
        let (groups, signals) = history::activity(&view, &head, &q).unwrap();
        assert_eq!(signals, None);
        serde_json::to_value(groups).unwrap()
    };
    let plain = |_: &mut HistoryQuery| {};

    assert_eq!(
        activity("month", &plain),
        serde_json::json!([
            { "key": "2024-04", "commits": 2, "added": 1, "deleted": 1, "authors": 2 },
            { "key": "2024-01", "commits": 1, "added": 3, "deleted": 0, "authors": 1 },
            { "key": "2024-02", "commits": 1, "added": 2, "deleted": 0, "authors": 1 },
            { "key": "2024-03", "commits": 1, "added": 2, "deleted": 1, "authors": 1 },
        ]),
        "count descending, then key ascending"
    );
    assert_eq!(
        activity("path", &plain),
        serde_json::json!([
            { "key": "src/a.txt", "commits": 3, "added": 4, "deleted": 1, "authors": 2 },
            { "key": "docs/d.md", "commits": 2, "added": 3, "deleted": 1, "authors": 2 },
            { "key": "src/b.txt", "commits": 1, "added": 1, "deleted": 0, "authors": 1 },
        ])
    );
    assert_eq!(
        activity("repo", &plain),
        serde_json::json!([{ "key": REPO, "commits": 5, "added": 8, "deleted": 2, "authors": 2 }])
    );
    assert_eq!(
        activity("author", &plain),
        serde_json::json!([
            { "key": "Ada Fixture <ada@example.test>", "commits": 3, "added": 5, "deleted": 2, "authors": 1 },
            { "key": "Grace Fixture <grace@example.test>", "commits": 2, "added": 3, "deleted": 0, "authors": 1 },
        ])
    );
    // A path narrows both the commits and the lines counted.
    assert_eq!(
        activity("repo", &|q| q.path = Some("docs".into())),
        serde_json::json!([{ "key": REPO, "commits": 2, "added": 3, "deleted": 1, "authors": 2 }])
    );
    assert_eq!(
        activity("path", &|q| q.path = Some("src".into())),
        serde_json::json!([
            { "key": "src/a.txt", "commits": 3, "added": 4, "deleted": 1, "authors": 2 },
            { "key": "src/b.txt", "commits": 1, "added": 1, "deleted": 0, "authors": 1 },
        ])
    );
    assert_eq!(
        activity("path", &|q| q.limit = 1).as_array().unwrap().len(),
        1
    );
    // A range: after the first commit, up to the second.
    assert_eq!(
        activity("month", &|q| {
            q.since = Some(c0);
            q.until = Some(c1);
        }),
        serde_json::json!([{ "key": "2024-02", "commits": 1, "added": 2, "deleted": 0, "authors": 1 }])
    );
    assert_eq!(
        activity("month", &|q| q.path = Some("nothing".into())),
        serde_json::json!([])
    );

    for bad in [None, Some("lang"), Some("")] {
        let q = HistoryQuery {
            group_by: bad.map(str::to_string),
            ..query()
        };
        let err = history::activity(&view, &head, &q).unwrap_err();
        assert_eq!(err.to_json()["error"]["field"], "group_by", "{bad:?}");
    }

    // Churn: the 90 days up to the head commit's time, not up to now.
    assert_eq!(history::CHURN_DAYS, 90);
    assert_eq!(
        serde_json::to_value(history::churn(&view, &head, None).unwrap()).unwrap(),
        serde_json::json!({ "days": 90, "commits": 4, "authors": 2 })
    );
    let churn = |path: &str| {
        let c = history::churn(&view, &head, Some(path)).unwrap();
        (c.commits, c.authors)
    };
    assert_eq!(churn("src"), (3, 2));
    assert_eq!(churn("docs"), (2, 2));
    assert_eq!(churn("src/b.txt"), (1, 1));
    assert_eq!(churn("nothing"), (0, 0));
}

/// The churn window holds the head commit and the 90 days of seconds before it: a commit
/// exactly 90 days older than the head is outside it, one a second younger is inside.
#[test]
fn the_churn_window_ends_90_days_before_the_head_commit() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    let head_time = BASE_TIME + 200 * 86_400;
    let window = i64::from(history::CHURN_DAYS) * 86_400;
    for (i, time) in [head_time - window, head_time - window + 1, head_time]
        .into_iter()
        .enumerate()
    {
        repo.write("a.txt", format!("{i}\n"));
        repo.set_time(time);
        repo.commit("work");
    }
    let indexed = Indexed::build(&tmp.path().join("ix"), &repo);
    let view = indexed.view();
    let head = head(&view);
    assert_eq!(history::churn(&view, &head, None).unwrap().commits, 2);
}

#[test]
fn activity_over_all_commits_counts_each_change_once() {
    let tmp = tempfile::tempdir().unwrap();
    let f = merged(&tmp.path().join("up"));
    let indexed = Indexed::build(&tmp.path().join("ix"), &f.repo);
    let view = indexed.view();
    let head = head(&view);
    let total = |first_parent: bool| {
        let q = HistoryQuery {
            first_parent,
            group_by: Some("repo".into()),
            ..query()
        };
        let (groups, _) = history::activity(&view, &head, &q).unwrap();
        (
            groups[0].commits,
            groups[0].added,
            groups[0].deleted,
            groups[0].authors,
        )
    };
    // Along the chain the merge stands for its branch; over all commits the branch's
    // own commits do, and the merge is left out. The lines agree either way.
    assert_eq!(total(true), (4, 7, 1, 1));
    assert_eq!(total(false), (5, 7, 1, 2));
}

// ---------------------------------------------------------------------------
// Scripted at random
// ---------------------------------------------------------------------------

/// A small generator with a fixed seed, so a failure names a history that can be
/// built again.
struct Dice(u64);

impl Dice {
    fn roll(&mut self, sides: usize) -> usize {
        self.0 = self
            .0
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        ((self.0 >> 33) as usize) % sides
    }
}

/// One random step in the life of a repository: ordinary commits, branches that start
/// anywhere, merges, forced moves of `main`, notes.
fn random_step(repo: &mut TestRepo, dice: &mut Dice, step: usize) -> String {
    let count = |repo: &TestRepo, rev: &str| -> usize {
        repo.git(&["rev-list", "--count", "--first-parent", rev])
            .trim()
            .parse()
            .unwrap()
    };
    let edit = |repo: &TestRepo, dice: &mut Dice, file: usize| {
        let lines: Vec<String> = (0..4)
            .map(|f| format!("fn f{f}\n  {}\n}}\n", dice.roll(3)))
            .collect();
        repo.write(&format!("src/m{file}.rs"), lines.concat());
    };
    let trailer = |dice: &mut Dice| match dice.roll(6) {
        0 => "\n\nCo-authored-by: Claude <noreply@anthropic.com>",
        1 => "\n\nAssisted-by: codex:gpt-5",
        2 => "\n\nCo-authored-by: Grace Fixture <grace@example.test>",
        _ => "",
    };
    match dice.roll(10) {
        0..=3 => {
            let file = dice.roll(3);
            edit(repo, dice, file);
            repo.commit(&format!("Step {step}: edit m{file}{}", trailer(dice)));
            "commit".into()
        }
        4 | 5 => {
            // A branch from some commit of main, with one or two commits of its own.
            let back = dice.roll(count(repo, "main").min(4));
            let name = format!("b{}", dice.roll(3));
            repo.git(&["checkout", "--quiet", "-B", &name, &format!("main~{back}")]);
            for n in 0..1 + dice.roll(2) {
                repo.write(
                    &format!("side/{name}.rs"),
                    format!("fn side\n  {step}{n}\n}}\n"),
                );
                repo.commit_as(
                    &format!("Step {step}: work on {name}{}", trailer(dice)),
                    "Grace Fixture",
                    "grace@example.test",
                );
            }
            repo.checkout("main");
            format!("branch {name} from main~{back}")
        }
        6 | 7 => {
            let branches: Vec<String> = git_lines(repo, &["branch", "--list", "b*"])
                .iter()
                .map(|l| l.trim_start_matches(['*', ' ']).to_string())
                .collect();
            if branches.is_empty() {
                return "no branch to merge: nothing".into();
            }
            let name = &branches[dice.roll(branches.len())];
            repo.git(&[
                "merge",
                "--quiet",
                "--no-ff",
                "--no-verify",
                "-X",
                "ours",
                "-m",
                &format!("Step {step}: merge {name}"),
                name,
            ]);
            repo.set_time(repo.next_time() + STEP_SECONDS);
            format!("merge {name}")
        }
        8 => {
            // main is forced back, and usually gets another commit there.
            let back = 1 + dice.roll(2);
            if count(repo, "main") <= back {
                return "too short to wind back: nothing".into();
            }
            repo.git(&["checkout", "--quiet", "-B", "main", &format!("main~{back}")]);
            if dice.roll(3) > 0 {
                let file = dice.roll(3);
                edit(repo, dice, file);
                repo.commit(&format!("Step {step}: instead"));
            }
            format!("force main back by {back}")
        }
        _ => {
            let all = git_lines(repo, &["rev-list", "--all"]);
            let target = Oid::from_hex(&all[dice.roll(all.len())]).unwrap();
            if dice.roll(4) == 0 {
                let has_note = !repo
                    .git(&["notes", "--ref", history::AI_NOTES_REF, "list"])
                    .lines()
                    .filter(|l| l.ends_with(&target.to_hex()))
                    .collect::<Vec<_>>()
                    .is_empty();
                if has_note {
                    repo.git(&[
                        "notes",
                        "--ref",
                        history::AI_NOTES_REF,
                        "remove",
                        &target.to_hex(),
                    ]);
                    return "remove a note".into();
                }
            }
            let text = match dice.roll(2) {
                0 => AI_NOTE.replace("a.rs", "src/m0.rs"),
                _ => format!("free text {step}"),
            };
            repo.add_note(history::AI_NOTES_REF, &target, &text);
            "note".into()
        }
    }
}

#[test]
fn random_histories_index_the_same_step_by_step_as_from_nothing() {
    for seed in [1u64, 2, 5] {
        let tmp = tempfile::tempdir().unwrap();
        let mut dice = Dice(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15));
        let mut repo = TestRepo::init(tmp.path().join("up"));
        for file in 0..3 {
            repo.write(&format!("src/m{file}.rs"), "fn f0\n  0\n}\n");
        }
        repo.commit("Start");
        repo.branch("keep");
        let both = [MAIN, "refs/heads/keep"];
        let mut tracked: Vec<&str> = both.to_vec();
        let mut stepwise = Indexed::new(&tmp.path().join("stepwise"), &repo).track(&tracked);
        stepwise.sync();
        let mut story = Vec::new();
        for step in 1..=16 {
            story.push(random_step(&mut repo, &mut dice, step));
            match dice.roll(8) {
                // The second ref catches up with main, or is no longer tracked, or is again.
                0 => {
                    repo.git(&["branch", "--quiet", "--force", "keep", "main"]);
                    story.push("move keep to main".into());
                }
                1 => {
                    tracked = if tracked.len() == 2 {
                        vec![MAIN]
                    } else {
                        both.to_vec()
                    };
                    story.push(format!("track {tracked:?}"));
                }
                _ => {}
            }
            stepwise.refs = tracked.iter().map(|r| r.to_string()).collect();
            stepwise.sync();
            assert_eq!(
                dump(&stepwise.conn),
                fresh_dump(tmp.path(), &format!("fresh-{step}"), &repo, &tracked),
                "seed {seed}, after: {story:#?}"
            );
        }
        // The story was not a quiet one.
        assert!(stepwise.count("commits") >= 3, "seed {seed}: {story:#?}");
        // Every answer that names commits agrees with git on what main is.
        let view = stepwise.view();
        let head = head(&view);
        assert_eq!(
            commit_oids(&history::log(&view, &head, &query()).unwrap()),
            oids(&git_lines(
                &repo,
                &["log", "--first-parent", "--format=%H", "main"]
            )),
            "seed {seed}"
        );
        let all = HistoryQuery {
            first_parent: false,
            limit: 10_000,
            ..query()
        };
        let mut ours = commit_oids(&history::log(&view, &head, &all).unwrap());
        let mut theirs = oids(&git_lines(
            &repo,
            &["log", "--no-merges", "--format=%H", "main"],
        ));
        ours.sort();
        theirs.sort();
        assert_eq!(ours, theirs, "seed {seed}");
        // Paths and statuses agree with git for every commit. The line counts are left
        // out here: on content this repetitive git's histogram diff and this crate's
        // can find different, equally valid diffs (3 and 3 lines against 4 and 4).
        let shape = |rows: Vec<String>| -> Vec<String> {
            rows.iter()
                .map(|r| r.splitn(3, '|').take(2).collect::<Vec<_>>().join("|"))
                .collect()
        };
        for oid in &theirs {
            assert_eq!(
                shape(indexed_changes(&stepwise, oid)),
                shape(git_changes(&repo, oid)),
                "seed {seed}, {oid}"
            );
        }
    }
}
