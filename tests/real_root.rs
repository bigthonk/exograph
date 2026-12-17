//! The modules' query functions over a root that already exists, such as one that
//! mirrors public repositories. It is a measurement and a crash check, not a test of
//! answers: every function is called on real content, an error or a panic fails it, and
//! the timings are printed.
//!
//! ```text
//! exograph sync --root <dir>
//! EXOGRAPH_REAL_ROOT=<dir> cargo test --release --test real_root -- --ignored --nocapture
//! ```

use std::time::{Duration, Instant};

use exograph::store::{Catalog, RepoView, Root};
use exograph::{history, syntax, text, vault};

fn timed<T>(f: impl FnOnce() -> exograph::Result<T>) -> (T, Duration) {
    let start = Instant::now();
    let value = f().unwrap_or_else(|e| panic!("{e}"));
    (value, start.elapsed())
}

/// p50 and p95 of a list of durations, in milliseconds.
fn percentiles(mut times: Vec<Duration>) -> (f64, f64) {
    times.sort_unstable();
    let at = |q: f64| {
        let i = ((times.len() as f64 - 1.0) * q).round() as usize;
        times[i].as_secs_f64() * 1000.0
    };
    (at(0.5), at(0.95))
}

fn ms(d: Duration) -> f64 {
    d.as_secs_f64() * 1000.0
}

#[test]
#[ignore = "needs EXOGRAPH_REAL_ROOT, a synced root"]
fn module_queries_over_a_real_root() {
    let dir = std::env::var("EXOGRAPH_REAL_ROOT").expect("EXOGRAPH_REAL_ROOT names a synced root");
    let root = Root::open(&dir).unwrap();
    for repo in &root.config.repos {
        let view = RepoView::open(&root, &repo.id).unwrap();
        let head = view.default_head().clone();
        println!("== {} at {}", repo.id, head.commit);

        // Code search: each query 20 times.
        for (query, mode) in [
            ("memchr", text::SearchMode::Words),
            ("unsafe fn", text::SearchMode::Literal),
            ("signature", text::SearchMode::Words),
            (r"fn \w+_raw\(", text::SearchMode::Regex),
            (r"def \w+\(self", text::SearchMode::Regex),
            ("zzqqxx", text::SearchMode::Literal),
            ("fn", text::SearchMode::Literal),
        ] {
            let query = text::CodeQuery {
                pattern: text::Pattern {
                    query: query.to_string(),
                    mode,
                    case_sensitive: false,
                },
                limit: 20,
                detailed: true,
                ..Default::default()
            };
            let mut times = Vec::new();
            let mut hits = 0;
            let mut with_symbol = 0;
            for _ in 0..20 {
                let (found, took) = timed(|| text::search(&view, &head, &query));
                hits = found.len();
                with_symbol = found
                    .iter()
                    .filter(|h| serde_json::to_value(&h.loc).unwrap()["symbol"].is_string())
                    .count();
                times.push(took);
            }
            let stats = text::collect(&view, &head, &query).unwrap().stats;
            let (p50, p95) = percentiles(times);
            println!(
                "text::search {:?} {:?}: {hits} hits ({with_symbol} in a symbol), {} matching lines in {} files, fallback {}, p50 {p50:.2} ms, p95 {p95:.2} ms",
                query.pattern.query,
                query.pattern.mode,
                stats.matched_lines,
                stats.matched_files,
                stats.fallback
            );
        }

        // Every file's outline.
        let paths: Vec<String> = view
            .conn
            .prepare("SELECT path FROM tree WHERE ref_id = ?1 ORDER BY path")
            .unwrap()
            .query_map([head.ref_id], |r| r.get(0))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap();
        let start = Instant::now();
        let mut symbols = 0;
        for path in &paths {
            symbols += syntax::outline(&view, &head, path, true).unwrap().len();
        }
        println!(
            "syntax::outline of {} files: {symbols} symbols, {:.1} ms",
            paths.len(),
            ms(start.elapsed())
        );

        // The 30 most referenced symbol names: definitions, references, callers, callees.
        let names: Vec<String> = view
            .conn
            .prepare(
                "SELECT y.name FROM edge e JOIN tree d ON d.id = e.dst_tree
                 JOIN sym y ON y.blob_id = d.blob_id AND y.local_id = e.dst_sym
                 WHERE e.ref_id = ?1 GROUP BY y.name ORDER BY count(*) DESC, y.name LIMIT 30",
            )
            .unwrap()
            .query_map([head.ref_id], |r| r.get(0))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap();
        let mut times: [Vec<Duration>; 4] = Default::default();
        let mut counts = [0usize; 4];
        for name in &names {
            let query = syntax::SymbolQuery {
                name: name.clone(),
                path: None,
                kinds: Vec::new(),
                depth: 2,
                limit: 200,
                detailed: true,
            };
            let (found, took) = timed(|| syntax::definitions(&view, &head, &query));
            counts[0] += found.len();
            times[0].push(took);
            let (found, took) = timed(|| syntax::references(&view, &head, &query));
            counts[1] += found.len();
            times[1].push(took);
            let (found, took) = timed(|| syntax::callers(&view, &head, &query));
            counts[2] += found.len();
            times[2].push(took);
            let (found, took) = timed(|| syntax::callees(&view, &head, &query));
            counts[3] += found.len();
            times[3].push(took);
        }
        for (i, what) in ["definitions", "references", "callers", "callees"]
            .iter()
            .enumerate()
        {
            if times[i].is_empty() {
                continue;
            }
            let (p50, p95) = percentiles(std::mem::take(&mut times[i]));
            println!(
                "syntax::{what} of {} names: {} items, p50 {p50:.2} ms, p95 {p95:.2} ms",
                names.len(),
                counts[i]
            );
        }
        for (what, took) in [
            (
                "languages",
                timed(|| syntax::languages(&view, &head, None)).1,
            ),
            (
                "manifests",
                timed(|| syntax::manifests(&view, &head, None)).1,
            ),
            (
                "entry_points",
                timed(|| syntax::entry_points(&view, &head, None)).1,
            ),
            ("routes", timed(|| syntax::routes(&view, &head, None)).1),
            (
                "top_modules",
                timed(|| syntax::top_modules(&view, &head, None, 20)).1,
            ),
        ] {
            println!("syntax::{what}: {:.2} ms", ms(took));
        }

        // History.
        let query = |first_parent: bool, group_by: Option<&str>| history::HistoryQuery {
            first_parent,
            group_by: group_by.map(str::to_string),
            limit: 200,
            detailed: true,
            ..Default::default()
        };
        let (log, took) = timed(|| history::log(&view, &head, &query(true, None)));
        println!(
            "history::log, 200 detailed: {} commits, {:.1} ms",
            log.len(),
            ms(took)
        );
        let (all, took) = timed(|| history::log(&view, &head, &query(false, None)));
        println!(
            "history::log of every commit, 200 detailed: {} commits, {:.1} ms",
            all.len(),
            ms(took)
        );
        for group_by in ["author", "month", "kind", "path"] {
            let ((groups, _), took) =
                timed(|| history::activity(&view, &head, &query(true, Some(group_by))));
            println!(
                "history::activity by {group_by}: {} groups, {:.1} ms",
                groups.len(),
                ms(took)
            );
        }
        let (churn, took) = timed(|| history::churn(&view, &head, None));
        println!(
            "history::churn: {} commits by {} authors, {:.1} ms",
            churn.commits,
            churn.authors,
            ms(took)
        );
        let mut times = Vec::new();
        let mut spans = 0;
        let blamed: Vec<&String> = paths
            .iter()
            .filter(|p| p.ends_with(".rs") || p.ends_with(".py"))
            .take(15)
            .collect();
        for path in &blamed {
            let q = history::HistoryQuery {
                path: Some((*path).clone()),
                ..query(true, None)
            };
            let (found, took) = timed(|| history::blame(&view, &head, &q));
            spans += found.len();
            times.push(took);
        }
        if !times.is_empty() {
            let (p50, p95) = percentiles(times);
            println!(
                "history::blame of {} files: {spans} spans, p50 {p50:.1} ms, p95 {p95:.1} ms",
                blamed.len()
            );
        }
        let mut times = Vec::new();
        let mut bytes = 0;
        for commit in log.iter().take(50) {
            let (diff, took) = timed(|| history::diff_text(&view, &commit.loc.commit, None));
            bytes += diff.len();
            times.push(took);
        }
        let (p50, p95) = percentiles(times);
        println!(
            "history::diff_text of {} commits: {bytes} bytes, p50 {p50:.1} ms, p95 {p95:.1} ms",
            log.len().min(50)
        );
        for (messages, diffs) in [(true, false), (false, true)] {
            let q = history::CommitQuery {
                pattern: text::Pattern {
                    query: "fix".into(),
                    mode: text::SearchMode::Words,
                    case_sensitive: false,
                },
                messages,
                diffs,
                limit: 20,
                detailed: false,
                ..Default::default()
            };
            let (scan, took) = timed(|| history::search_scan(&view, &head, &q));
            println!(
                "history::search_scan \"fix\" (messages {messages}, diffs {diffs}): {} hits, truncated {}, {:.1} ms",
                scan.items.len(),
                scan.truncated,
                ms(took)
            );
        }
        let q = history::HistoryQuery {
            pattern: Some(text::Pattern {
                query: "unsafe".into(),
                mode: text::SearchMode::Literal,
                case_sensitive: true,
            }),
            limit: 20,
            ..query(true, None)
        };
        let (scan, took) = timed(|| history::pickaxe_scan(&view, &head, &q));
        println!(
            "history::pickaxe_scan \"unsafe\": {} commits, truncated {}, {:.1} ms",
            scan.items.len(),
            scan.truncated,
            ms(took)
        );
    }

    // The vault, when the root has notes.
    let catalog = Catalog::open_ro(&root).unwrap();
    let notes: Vec<String> = catalog
        .conn
        .prepare("SELECT path FROM note ORDER BY path")
        .unwrap()
        .query_map([], |r| r.get(0))
        .unwrap()
        .collect::<rusqlite::Result<_>>()
        .unwrap();
    println!("== vault: {} notes", notes.len());
    for note in &notes {
        let (read, took) = timed(|| vault::read(&catalog.conn, &root, note, None, 2000, true));
        let subject = vault::LinkSubject::Note {
            vault: None,
            note: note.clone(),
            line_id: None,
        };
        let (links, took_links) =
            timed(|| vault::links(&catalog.conn, &root, &subject, true, true, true));
        println!(
            "vault::read {note}: {} observation lines, drift {}, {:.1} ms; links: {}, {:.1} ms",
            read.lines.as_ref().map_or(0, Vec::len),
            serde_json::to_string(&read.drift).unwrap(),
            ms(took),
            links.len(),
            ms(took_links)
        );
    }
    for repo in &root.config.repos {
        let (citing, took) = timed(|| vault::notes_citing(&catalog.conn, &repo.id, "", None));
        println!(
            "vault::notes_citing {}: {} lines, {:.1} ms",
            repo.id,
            citing.len(),
            ms(took)
        );
    }
}
