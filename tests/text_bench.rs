//! Measurements of the text index on a synthetic repository. Not a correctness test.
//!
//! Ignored by default. Run it optimised and read the table it prints:
//!
//! ```text
//! cargo test --release --test text_bench -- --ignored --nocapture
//! ```
//!
//! It builds a repository of a few thousand generated source-like files (fixed seed, so
//! the same bytes every time), syncs it, and reports the size of the index against the
//! text, the ingest throughput and the latency of a spread of queries. The content is
//! synthetic: its trigram statistics are not those of real code, and the numbers say
//! nothing about the session 3 gates until they are taken on the real corpus.

use std::time::{Duration, Instant};

use exograph::git::testkit::TestRepo;
use exograph::store::testkit::TestRoot;
use exograph::store::{RepoView, SyncOptions, sync_all};
use exograph::text::{self, CodeQuery, Pattern, SearchMode};

const REPO: &str = "example.test/bench/synthetic";
const FILES: usize = 4000;

struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 >> 12;
        self.0 ^= self.0 << 25;
        self.0 ^= self.0 >> 27;
        self.0.wrapping_mul(0x2545_F491_4F6C_DD1D)
    }

    fn below(&mut self, n: usize) -> usize {
        (self.next() % n.max(1) as u64) as usize
    }

    /// Biased towards small numbers, roughly as word frequencies are.
    fn skewed(&mut self, n: usize) -> usize {
        let a = self.below(n);
        let b = self.below(n);
        let c = self.below(n);
        a.min(b).min(c)
    }
}

const SYLLABLES: &[&str] = &[
    "ka", "lo", "mi", "ze", "tor", "pan", "ri", "qu", "ex", "ba", "dun", "fel", "gor", "hi", "jam",
    "kel", "lum", "nar", "os", "pre", "sta", "tri", "ul", "ver", "wex", "yon", "zap", "con", "fig",
    "han", "dle", "req", "res", "par", "ser", "buf", "idx", "map", "set", "get",
];

const PROSE: &[&str] = &[
    "the", "of", "and", "to", "in", "is", "that", "for", "it", "with", "as", "on", "be", "at",
    "by", "this", "from", "or", "an", "are", "not", "when", "returns", "value", "error", "caller",
    "must", "should", "never", "always", "before", "after", "each", "every", "first", "last",
    "cache", "index", "query", "result", "table", "row", "column", "commit", "branch", "merge",
];

const TEMPLATES: &[&str] = &[
    "pub fn {a}({b}: &{C}, {c}: usize) -> Result<{D}, Error> {",
    "    let {a} = {b}.{c}({d})?;",
    "    let mut {a}: Vec<{C}> = Vec::with_capacity({n});",
    "    if {a}.{b}() > {n} { return Err(Error::{C}({c})); }",
    "    for {a} in {b}.iter().filter(|{c}| {c}.{d} != {n}) {",
    "        {a}.push({b}::{C}::new({c}, {d}));",
    "    }",
    "}",
    "",
    "impl {C} for {D} {",
    "pub struct {C} { pub {a}: u32, pub {b}: String, {c}: Option<{D}> }",
    "use crate::{a}::{b}::{C};",
    "const {A}_{B}: usize = {n};",
    "    // {p} {p} {a} {p} {p} {p} {b} {p}",
    "/// {p} {p} {p} {p} `{a}` {p} {p} {p}.",
    "def {a}(self, {b}, {c}={n}):",
    "        return self.{a}.{b}({c}, {d}) if {c} else None",
    "    assert_eq!({a}({b}, {n}), {c}, \"{p} {p} {p}\");",
    "    log::debug!(\"{p} {a}={} {p} {b}={}\", {a}, {b});",
    "        match {a}.{b} { Some({c}) => {c}.{d}(), None => {n} }",
];

fn vocabulary(rng: &mut Rng) -> Vec<String> {
    let mut seen = std::collections::BTreeSet::new();
    let mut words = Vec::new();
    while words.len() < 3000 {
        let parts = 2 + rng.below(3);
        let mut word = String::new();
        for i in 0..parts {
            if i > 0 && rng.below(3) == 0 {
                word.push('_');
            }
            word.push_str(SYLLABLES[rng.below(SYLLABLES.len())]);
        }
        if seen.insert(word.clone()) {
            words.push(word);
        }
    }
    words
}

fn camel(word: &str) -> String {
    word.split('_')
        .map(|part| {
            let mut chars = part.chars();
            match chars.next() {
                Some(first) => first.to_uppercase().collect::<String>() + chars.as_str(),
                None => String::new(),
            }
        })
        .collect()
}

fn line(rng: &mut Rng, vocab: &[String]) -> String {
    let template = TEMPLATES[rng.below(TEMPLATES.len())];
    let mut out = String::with_capacity(template.len() + 40);
    let mut chars = template.chars().peekable();
    while let Some(c) = chars.next() {
        if c == '{' && chars.peek().is_some_and(|n| n.is_ascii_alphabetic()) {
            let key = chars.next().unwrap_or('a');
            if chars.peek() == Some(&'}') {
                chars.next();
                let word = &vocab[rng.skewed(vocab.len())];
                match key {
                    'n' => out.push_str(&rng.below(4096).to_string()),
                    'p' => out.push_str(PROSE[rng.skewed(PROSE.len())]),
                    'A' | 'B' => out.push_str(&word.to_uppercase()),
                    'C' | 'D' => out.push_str(&camel(word)),
                    _ => out.push_str(word),
                }
                continue;
            }
            out.push('{');
            out.push(key);
            continue;
        }
        out.push(c);
    }
    out
}

/// The repository's files: path and content. Three needles are planted with known
/// spread: one file, twenty files, and one file in five.
fn files(rng: &mut Rng) -> Vec<(String, String)> {
    let vocab = vocabulary(rng);
    let mut out = Vec::with_capacity(FILES);
    for i in 0..FILES {
        let dir = format!("{}/{}", vocab[i % 40], vocab[40 + (i / 40) % 60]);
        let ext = ["rs", "rs", "rs", "py", "md", "txt"][rng.below(6)];
        let lines = 40 + rng.skewed(700);
        let mut text = String::with_capacity(lines * 40);
        for n in 0..lines {
            text.push_str(&line(rng, &vocab));
            text.push('\n');
            if i == 1234 && n == 17 {
                text.push_str("    let needle_unique_a1b2 = 1;\n");
            }
            if i % 200 == 7 && n == 5 {
                text.push_str("fn needle_rare_xk(input: &str) -> usize { input.len() }\n");
            }
            if i % 5 == 3 && n == 9 {
                text.push_str("    needle_common(&mut state)?;\n");
            }
        }
        out.push((format!("{dir}/file_{i:04}.{ext}"), text));
    }
    out
}

fn percentile(sorted: &[Duration], p: f64) -> Duration {
    let rank = ((sorted.len() as f64 - 1.0) * p).round() as usize;
    sorted[rank.min(sorted.len() - 1)]
}

fn ms(d: Duration) -> f64 {
    d.as_secs_f64() * 1000.0
}

#[test]
#[ignore = "a measurement, not a test: run with --release -- --ignored --nocapture"]
fn measure_the_text_index_on_a_synthetic_repository() {
    let tmp = tempfile::tempdir().unwrap();
    let mut rng = Rng(0xBE7C_4000_0000_0001);
    let files = files(&mut rng);
    let text_bytes: usize = files.iter().map(|(_, text)| text.len()).sum();
    let text_lines: usize = files.iter().map(|(_, text)| text.lines().count()).sum();

    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    for (path, text) in &files {
        repo.write(path, text);
    }
    repo.commit("Synthetic tree");

    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    let lease = t.lease();
    let started = Instant::now();
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    let sync_time = started.elapsed();
    assert!(report.ok(), "{report:?}");
    assert_eq!(report.repos[0].new_blobs as usize, FILES);
    drop(lease);

    // The index alone, without git: the same contents into a shard in memory.
    let memory = rusqlite::Connection::open_in_memory().unwrap();
    memory
        .execute_batch(exograph::store::db::SHARD_SQL)
        .unwrap();
    let started = Instant::now();
    memory.execute_batch("BEGIN").unwrap();
    for (i, (_, content)) in files.iter().enumerate() {
        let mut id = [0u8; 20];
        id[..8].copy_from_slice(&(i as u64).to_be_bytes());
        let oid = exograph::util::Oid::from_bytes(&id).unwrap();
        text::index_blob(&memory, &oid, content.as_bytes(), u64::MAX).unwrap();
    }
    memory.execute_batch("COMMIT").unwrap();
    let index_time = started.elapsed();
    drop(memory);

    // Size on disk, with the write-ahead log folded in.
    let shard_path = t.root.shard_path(REPO);
    {
        let conn = rusqlite::Connection::open(&shard_path).unwrap();
        conn.query_row("PRAGMA wal_checkpoint(TRUNCATE)", [], |_| Ok(()))
            .unwrap();
    }
    let shard_bytes = std::fs::metadata(&shard_path).unwrap().len();
    let view = RepoView::open(&t.root, REPO).unwrap();
    let head = view.default_head().clone();
    let postings_bytes: Option<i64> = view
        .conn
        .query_row(
            "SELECT sum(pgsize) FROM dbstat WHERE name LIKE 'blob_text%'",
            [],
            |r| r.get(0),
        )
        .ok();

    let mb = |bytes: f64| bytes / (1024.0 * 1024.0);
    println!();
    println!(
        "synthetic repository: {FILES} files, {text_lines} lines, {:.1} MiB of text",
        mb(text_bytes as f64)
    );
    println!(
        "shard file: {:.1} MiB = {:.2}x the text{}",
        mb(shard_bytes as f64),
        shard_bytes as f64 / text_bytes as f64,
        match postings_bytes {
            Some(bytes) => format!(
                " (blob_text alone: {:.1} MiB = {:.2}x)",
                mb(bytes as f64),
                bytes as f64 / text_bytes as f64
            ),
            None => " (dbstat is not compiled in: no per-table size)".to_string(),
        }
    );
    println!(
        "first sync (clone, read from git, index, commit): {:.2} s = {:.1} MiB/s, {:.0} files/s",
        sync_time.as_secs_f64(),
        mb(text_bytes as f64) / sync_time.as_secs_f64(),
        FILES as f64 / sync_time.as_secs_f64()
    );
    println!(
        "index_blob alone (in memory, one transaction):    {:.2} s = {:.1} MiB/s, {:.0} files/s",
        index_time.as_secs_f64(),
        mb(text_bytes as f64) / index_time.as_secs_f64(),
        FILES as f64 / index_time.as_secs_f64()
    );

    let started = Instant::now();
    for _ in 0..20 {
        RepoView::open(&t.root, REPO).unwrap();
    }
    println!("RepoView::open: {:.2} ms", ms(started.elapsed()) / 20.0);

    let queries: &[(&str, SearchMode, bool, &str)] = &[
        (
            "needle_unique_a1b2",
            SearchMode::Literal,
            true,
            "literal in 1 file",
        ),
        (
            "needle_rare_xk",
            SearchMode::Literal,
            true,
            "literal in 20 files",
        ),
        (
            "NEEDLE_RARE_XK",
            SearchMode::Literal,
            false,
            "same, case-insensitive",
        ),
        (
            "needle_common",
            SearchMode::Literal,
            true,
            "literal in 800 files",
        ),
        (
            "no_such_identifier_anywhere",
            SearchMode::Literal,
            true,
            "literal in no file",
        ),
        (
            "Vec::with_capacity(",
            SearchMode::Literal,
            true,
            "literal in most files",
        ),
        (
            r"fn needle_\w+\(input",
            SearchMode::Regex,
            true,
            "regex with literal runs",
        ),
        (
            r"needle_(unique|rare)_\w+",
            SearchMode::Regex,
            true,
            "regex with alternation",
        ),
        (
            r"^const [A-Z_]+: usize = 7;$",
            SearchMode::Regex,
            true,
            "anchored regex",
        ),
        (
            "needle_common state",
            SearchMode::Words,
            false,
            "two words, 800 files",
        ),
        (
            "needle_rare_xk input len",
            SearchMode::Words,
            false,
            "three words, 20 files",
        ),
        ("xk", SearchMode::Literal, true, "2 characters: scan"),
        (
            r"\w+_\d{4}\b",
            SearchMode::Regex,
            true,
            "regex with no literal: scan",
        ),
    ];
    println!();
    println!(
        "{:<28} {:>6} {:>6} {:>7} {:>7} {:>9} {:>9} {:>9}",
        "query", "files", "lines", "cand.", "read", "p50 ms", "p95 ms", "oracle ms"
    );
    for (query, mode, case_sensitive, label) in queries {
        let pattern = Pattern {
            query: query.to_string(),
            mode: *mode,
            case_sensitive: *case_sensitive,
        };
        let code_query = CodeQuery {
            pattern: pattern.clone(),
            limit: 20,
            ..CodeQuery::default()
        };
        let found = text::collect(&view, &head, &code_query).unwrap();
        let runs = if found.stats.fallback { 5 } else { 30 };
        let mut times: Vec<Duration> = (0..runs)
            .map(|_| {
                let started = Instant::now();
                let hits = text::search(&view, &head, &code_query).unwrap();
                let elapsed = started.elapsed();
                assert!(hits.len() <= 20);
                elapsed
            })
            .collect();
        times.sort();
        let started = Instant::now();
        let want = text::oracle(&view.mirror, &head.commit, &pattern, None, u64::MAX).unwrap();
        let oracle_time = started.elapsed();
        assert_eq!(want.len() as u64, found.stats.matched_lines, "{query}");
        println!(
            "{:<28} {:>6} {:>6} {:>7} {:>7} {:>9.2} {:>9.2} {:>9.1}   {}",
            label,
            found.stats.matched_files,
            found.stats.matched_lines,
            if found.stats.fallback {
                "all".to_string()
            } else {
                found.stats.candidates.to_string()
            },
            found.stats.verified,
            ms(percentile(&times, 0.5)),
            ms(percentile(&times, 0.95)),
            ms(oracle_time),
            query
        );
    }
    println!();
}
