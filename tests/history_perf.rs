//! A measurement, not a check: how fast the history module indexes a synthetic
//! repository of a few thousand commits, and how fast it answers from it.
//!
//! ```text
//! cargo test --release --test history_perf -- --ignored --nocapture
//! ```
//!
//! The repository is written with `git fast-import`: 3,000 commits on `main`, each
//! editing one to three of 50 source files of about 160 lines, with a merge of a
//! two-commit branch every 20 commits and an attribution trailer on every tenth. The
//! numbers it prints are for this machine and this shape of history; they say nothing
//! about tree-sitter, because symbols come from a line-based stand-in here.

use std::fmt::Write as _;
use std::time::Instant;

use exograph::git::Mirror;
use exograph::git::testkit::{AUTHOR_EMAIL, AUTHOR_NAME, BASE_TIME, TestRepo};
use exograph::history::{self, CommitQuery, HistoryQuery, SymbolSpan};
use exograph::store::db::SHARD_SQL;
use exograph::store::{Head, RepoView, begin_write, meta_set};
use exograph::text::{Pattern, SearchMode};
use rusqlite::Connection;

const CHAIN_COMMITS: usize = 3_000;
const FILES: usize = 50;
const FUNCTIONS: usize = 40;

/// A line `fn NAME` opens a function that ends at the next line that is `}`.
fn line_symbols(_path: &str, bytes: &[u8]) -> Vec<SymbolSpan> {
    let mut out = Vec::new();
    let mut open: Option<(String, u32)> = None;
    for (index, line) in bytes.split(|b| *b == b'\n').enumerate() {
        let number = index as u32 + 1;
        if let Some(name) = line.strip_prefix(b"fn ") {
            open = Some((String::from_utf8_lossy(name).into_owned(), number));
        } else if line == b"}"
            && let Some((qname, start_line)) = open.take()
        {
            out.push(SymbolSpan {
                qname,
                kind: "function".into(),
                start_line,
                end_line: number,
            });
        }
    }
    out
}

fn file_text(file: usize, values: &[u32]) -> String {
    let mut text = String::new();
    for (function, value) in values.iter().enumerate() {
        let _ = write!(
            text,
            "fn f{file}_{function}\n  let value = {value};\n  value\n}}\n\n"
        );
    }
    text
}

/// The fast-import stream, and the number of commits in it.
fn stream() -> (String, usize) {
    let mut out = String::new();
    let mut state: Vec<Vec<u32>> = vec![vec![0; FUNCTIONS]; FILES];
    let mut seed: u64 = 0x2545_F491_4F6C_DD1D;
    let mut next = |bound: usize| {
        seed = seed
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        ((seed >> 33) as usize) % bound
    };
    let mut mark = 0usize;
    let mut time = BASE_TIME;
    let mut header = |out: &mut String, branch: &str, message: &str| -> usize {
        mark += 1;
        time += 60;
        let _ = write!(
            out,
            "commit refs/heads/{branch}\nmark :{mark}\n\
             author {AUTHOR_NAME} <{AUTHOR_EMAIL}> {time} +0000\n\
             committer {AUTHOR_NAME} <{AUTHOR_EMAIL}> {time} +0000\n\
             data {}\n{message}\n",
            message.len()
        );
        mark
    };
    let file = |out: &mut String, path: &str, text: &str| {
        let _ = write!(out, "M 100644 inline {path}\ndata {}\n{text}\n", text.len());
    };
    let mut commits = 0;
    let mut tip = 0;
    for n in 0..CHAIN_COMMITS {
        let mut merged: Option<(usize, String, String)> = None;
        if n > 0 && n % 20 == 0 {
            // A branch of two commits that adds one file, merged right away.
            let path = format!("side/s{n}.rs");
            let branch = format!("side{n}");
            header(&mut out, &branch, &format!("Start side {n}"));
            let _ = writeln!(out, "from :{tip}");
            file(&mut out, &path, "fn side\n  1\n}\n");
            let second = header(&mut out, &branch, &format!("Finish side {n}"));
            let text = "fn side\n  2\n}\n".to_string();
            file(&mut out, &path, &text);
            commits += 2;
            merged = Some((second, path, text));
        }
        let trailer = match n % 10 {
            0 => "\n\nCo-authored-by: Claude <noreply@anthropic.com>",
            5 => "\n\nAssisted-by: codex:gpt-5",
            _ => "",
        };
        let message = format!("Change number {n} of the synthetic history{trailer}");
        let this = header(&mut out, "main", &message);
        if n > 0 {
            let _ = writeln!(out, "from :{tip}");
        }
        if let Some((side, path, text)) = &merged {
            let _ = writeln!(out, "merge :{side}");
            file(&mut out, path, text);
        }
        let touched = if n == 0 { FILES } else { 1 + next(3) };
        for k in 0..touched {
            let index = if n == 0 { k } else { next(FILES) };
            let function = next(FUNCTIONS);
            state[index][function] += 1;
            file(
                &mut out,
                &format!("src/f{index}.rs"),
                &file_text(index, &state[index]),
            );
        }
        tip = this;
        commits += 1;
    }
    (out, commits)
}

#[test]
#[ignore = "a measurement; run it by hand in release mode"]
fn commits_per_second_on_a_synthetic_repository() {
    let tmp = tempfile::tempdir().unwrap();
    let repo = TestRepo::init(tmp.path().join("up"));
    let (stream, commits) = stream();
    let started = Instant::now();
    repo.git_stdin(&["fast-import", "--quiet"], stream.as_bytes());
    println!(
        "fixture: {commits} commits ({CHAIN_COMMITS} on the chain), {:.1} MiB of fast-import stream, written in {:.2} s",
        stream.len() as f64 / 1_048_576.0,
        started.elapsed().as_secs_f64()
    );
    let (mirror, _) = Mirror::ensure(&tmp.path().join("mirror.git"), &repo.url()).unwrap();
    let head = mirror.resolve_ref("HEAD").unwrap();

    // The first pass also pays for reading the mirror's pack for the first time; the
    // passes after it show the cost of the indexing itself.
    for (pass, (label, with_symbols)) in [
        ("without symbols, first pass", false),
        ("without symbols", false),
        ("with line-based symbols", true),
    ]
    .into_iter()
    .enumerate()
    {
        let path = tmp.path().join(format!("shard-{pass}.sqlite"));
        let mut conn = Connection::open(&path).unwrap();
        conn.execute_batch("PRAGMA journal_mode = WAL; PRAGMA synchronous = NORMAL;")
            .unwrap();
        conn.execute_batch(SHARD_SQL).unwrap();
        meta_set(&conn, "max_text_bytes", "2097152").unwrap();
        let extract: Option<history::Extractor<'_>> = match with_symbols {
            true => Some(&line_symbols),
            false => None,
        };
        let started = Instant::now();
        let tx = begin_write(&mut conn).unwrap();
        let stats =
            history::index_ref_with(&tx, &mirror, 1, &head.commit, 2 * 1024 * 1024, extract)
                .unwrap();
        tx.execute(
            "INSERT INTO head (ref_id, ref_name, commit_oid, indexed_at) VALUES (1, ?1, ?2, 0)",
            (&head.name, head.commit),
        )
        .unwrap();
        tx.commit().unwrap();
        let seconds = started.elapsed().as_secs_f64();
        assert_eq!(stats.commits as usize, commits);
        let count = |table: &str| -> i64 {
            conn.query_row(&format!("SELECT count(*) FROM {table}"), [], |r| r.get(0))
                .unwrap()
        };
        conn.execute_batch("PRAGMA wal_checkpoint(TRUNCATE);")
            .unwrap();
        println!(
            "index_ref, {label}: {} commits in {seconds:.2} s = {:.0} commits/s; \
             {} change rows, {} sym_touch rows, {} contrib rows; shard {:.1} MiB",
            stats.commits,
            stats.commits as f64 / seconds,
            count("change"),
            count("sym_touch"),
            count("contrib"),
            std::fs::metadata(&path).unwrap().len() as f64 / 1_048_576.0
        );

        // An incremental call with nothing to do.
        let started = Instant::now();
        let again =
            history::index_ref_with(&conn, &mirror, 1, &head.commit, 2 * 1024 * 1024, extract)
                .unwrap();
        assert_eq!(again.commits, 0);
        println!(
            "  index_ref again at the same head: {:.2} ms",
            started.elapsed().as_secs_f64() * 1e3
        );
        // The sweep after a forced push that removed nothing.
        let started = Instant::now();
        assert_eq!(history::sweep(&conn, &mirror, &[head.commit]).unwrap(), 0);
        println!(
            "  sweep with nothing to remove: {:.2} ms",
            started.elapsed().as_secs_f64() * 1e3
        );
        if !with_symbols {
            continue;
        }

        let view = RepoView {
            repo_id: "example.test/acme/synthetic".into(),
            heads: vec![Head {
                ref_id: 1,
                ref_name: head.name.clone(),
                commit: head.commit,
                indexed_at: 0,
            }],
            conn,
            mirror: Mirror::open(mirror.path()).unwrap(),
        };
        let at = view.default_head().clone();
        let base = HistoryQuery {
            first_parent: true,
            limit: 20,
            ..Default::default()
        };
        let timed = |what: &str, run: &dyn Fn() -> usize| {
            let started = Instant::now();
            let n = run();
            println!(
                "  {what}: {n} items in {:.2} ms",
                started.elapsed().as_secs_f64() * 1e3
            );
        };
        timed("log, 20 newest", &|| {
            history::log(&view, &at, &base).unwrap().len()
        });
        timed("log by path src/f7.rs, 20 newest, detailed", &|| {
            let q = HistoryQuery {
                path: Some("src/f7.rs".into()),
                detailed: true,
                ..base.clone()
            };
            history::log(&view, &at, &q).unwrap().len()
        });
        timed("log by symbol f7_3 in src/f7.rs", &|| {
            let q = HistoryQuery {
                path: Some("src/f7.rs".into()),
                symbol: Some("f7_3".into()),
                ..base.clone()
            };
            history::log(&view, &at, &q).unwrap().len()
        });
        timed(
            "log of all non-merge commits under side/, limit 200",
            &|| {
                let q = HistoryQuery {
                    path: Some("side".into()),
                    first_parent: false,
                    limit: 200,
                    ..base.clone()
                };
                history::log(&view, &at, &q).unwrap().len()
            },
        );
        timed("activity by month over everything", &|| {
            let q = HistoryQuery {
                group_by: Some("month".into()),
                ..base.clone()
            };
            history::activity(&view, &at, &q).unwrap().0.len()
        });
        timed("blame of src/f7.rs (cold)", &|| {
            let q = HistoryQuery {
                path: Some("src/f7.rs".into()),
                limit: 10_000,
                ..base.clone()
            };
            history::blame(&view, &at, &q).unwrap().len()
        });
        timed("blame of src/f7.rs (from memory)", &|| {
            let q = HistoryQuery {
                path: Some("src/f7.rs".into()),
                limit: 10_000,
                ..base.clone()
            };
            history::blame(&view, &at, &q).unwrap().len()
        });
        timed("pickaxe 'value = 7;' under src/f7.rs", &|| {
            let q = HistoryQuery {
                path: Some("src/f7.rs".into()),
                pattern: Some(Pattern {
                    query: "value = 7;".into(),
                    mode: SearchMode::Literal,
                    case_sensitive: false,
                }),
                ..base.clone()
            };
            history::pickaxe_scan(&view, &at, &q).unwrap().items.len()
        });
        let nowhere = HistoryQuery {
            pattern: Some(Pattern {
                query: "no line holds this".into(),
                mode: SearchMode::Literal,
                case_sensitive: false,
            }),
            ..base.clone()
        };
        let started = Instant::now();
        let scan = history::pickaxe_scan(&view, &at, &nowhere).unwrap();
        println!(
            "  pickaxe over everything for a string that is nowhere: {:.2} ms, truncated = {}",
            started.elapsed().as_secs_f64() * 1e3,
            scan.truncated
        );
        timed("search commit messages, words 'synthetic 1234'", &|| {
            let q = CommitQuery {
                pattern: Pattern {
                    query: "synthetic 1234".into(),
                    mode: SearchMode::Words,
                    case_sensitive: false,
                },
                messages: true,
                limit: 20,
                ..Default::default()
            };
            history::search(&view, &at, &q).unwrap().len()
        });
        timed(
            "search commit messages, literal 'ynthetic' (every message read)",
            &|| {
                let q = CommitQuery {
                    pattern: Pattern {
                        query: "ynthetic".into(),
                        mode: SearchMode::Literal,
                        case_sensitive: false,
                    },
                    messages: true,
                    limit: 20,
                    ..Default::default()
                };
                history::search(&view, &at, &q).unwrap().len()
            },
        );
        timed("diff_text of the head commit", &|| {
            history::diff_text(&view, &at.commit, None)
                .unwrap()
                .lines()
                .count()
        });
    }
}
