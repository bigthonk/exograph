//! The repository this crate lives in, indexed at `HEAD`, read-only. Cargo only: the
//! path comes from `CARGO_MANIFEST_DIR`. Skips when there is no git metadata to read (a
//! source archive, a shallow or partial clone that lacks the objects).
//!
//! The answers of the index are held against a scan of every text file of the commit,
//! whatever the repository holds. Only the last check names a function of it
//! (`fold_char`), while the file that defines it is there.
//!
//! An integration test, outside `src/`, so Rattle never reads it (its rules take only
//! `src/**`, and `env!` there sees only a rule's `crate_env`).

use std::path::PathBuf;

use exo_code::{BlobSource, TextClass};
use exo_regex::{Regex, escape};
use exo_text::plan::{Pattern, SearchMode};

use exo_search::{
    CodeQuery, Matcher, PathGlob, RepoSearch, Request, collect, engine_config, open_search, search,
};

/// A pattern of the search language (as `src/testkit.rs` builds one for the unit tests).
fn pattern(query: &str, mode: SearchMode, case_sensitive: bool) -> Pattern {
    Pattern {
        query: query.to_string(),
        mode,
        case_sensitive,
    }
}

/// The repository root: four directories above this crate (`rattle/rust/crates/exo_search`).
fn repository(text_dir: &std::path::Path) -> Option<RepoSearch> {
    let here = match std::fs::canonicalize(env!("CARGO_MANIFEST_DIR")) {
        Ok(here) => here,
        Err(error) => {
            eprintln!("skipped: {error}");
            return None;
        }
    };
    let root: PathBuf = here.join("../../../..");
    if !root.join(".git").is_dir() {
        eprintln!("skipped: no .git directory at {}", root.display());
        return None;
    }
    match open_search(&root, "HEAD", "example.test/this/repository", text_dir) {
        Ok(opened) => Some(opened),
        Err(error) => {
            eprintln!("skipped: {error}");
            None
        }
    }
}

/// Every text file of the commit that passes `glob`, with its content.
fn text_files(opened: &mut RepoSearch, glob: Option<&str>) -> Vec<(String, String)> {
    let glob = glob.map(PathGlob::new);
    let mut out = Vec::new();
    let files = opened.index.inputs.files.clone();
    for file in &files {
        if glob.as_ref().is_some_and(|glob| !glob.matches(&file.path)) {
            continue;
        }
        let at = opened.index.inputs.blob_index(&file.oid).unwrap();
        if opened.index.inputs.metas[at].class != TextClass::Text {
            continue;
        }
        let bytes = opened.source.read(&file.oid).unwrap();
        out.push((file.path.clone(), String::from_utf8(bytes).unwrap()));
    }
    out
}

/// The matching lines by brute force. A case-sensitive literal is looked for with the
/// standard library alone; anything else goes line by line through the regex engine.
fn scan(files: &[(String, String)], p: &Pattern) -> Vec<(String, u32)> {
    let expressions = p.expressions().unwrap();
    let plain = p.case_sensitive && expressions.iter().all(|e| e.literal);
    let regexes: Vec<Regex> = expressions
        .iter()
        .map(|e| {
            let source = if e.literal {
                escape(&e.text)
            } else {
                e.text.clone()
            };
            Regex::with_config(&source, &engine_config(p.case_sensitive)).unwrap()
        })
        .collect();
    let mut scratch = exo_regex::Scratch::new();
    let mut out = Vec::new();
    for (path, text) in files {
        let mut seen = vec![false; expressions.len()];
        let mut lines = Vec::new();
        for (index, line) in text.lines().enumerate() {
            let mut any = false;
            for (i, e) in expressions.iter().enumerate() {
                let is_match = if plain {
                    line.contains(e.text.as_str())
                } else {
                    regexes[i].is_match_with(&mut scratch, line)
                };
                if is_match {
                    seen[i] = true;
                    any = true;
                }
            }
            if any {
                lines.push(index as u32 + 1);
            }
        }
        if seen.iter().all(|s| *s) {
            out.extend(lines.into_iter().map(|line| (path.clone(), line)));
        }
    }
    out.sort();
    out
}

#[test]
fn this_repository_at_head() {
    let dir = std::env::temp_dir().join(format!("exo_search_repo_test_{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    let Some(mut opened) = repository(&dir) else {
        return;
    };
    let inputs = &opened.index.inputs;
    let text_contents = inputs
        .metas
        .iter()
        .filter(|m| m.class == TextClass::Text)
        .count();
    assert!(inputs.files.len() >= text_contents && text_contents > 0);
    assert_eq!(
        opened.built.added as usize + opened.built.failed.len(),
        text_contents
    );
    assert!(opened.built.failed.is_empty(), "{:?}", opened.built.failed);
    assert_eq!(
        opened.built.not_text as usize,
        inputs.oids.len() - text_contents
    );
    assert_eq!(
        opened.index.text.docs().len(),
        text_contents,
        "one document per distinct text content"
    );
    assert!(opened.index.graph.is_some());

    // The index against a scan of every text file. Case-sensitive literals and words
    // are scanned with the standard library over the whole commit; the others go
    // through the regex engine, over a part of the tree to keep a debug build quick.
    let whole: &[(&str, SearchMode)] = &[
        ("fn ", SearchMode::Literal),
        ("TrigramQuery", SearchMode::Literal),
        ("search", SearchMode::Words),
        ("index commit", SearchMode::Words),
        ("pub fn new(", SearchMode::Literal),
        ("no such text anywhere zzqq", SearchMode::Literal),
        ("e", SearchMode::Literal),
        ("()", SearchMode::Literal),
    ];
    let part: &[(&str, SearchMode, bool)] = &[
        ("TRIGRAM", SearchMode::Literal, false),
        ("Fold Char", SearchMode::Words, false),
        (r"fn\s+\w+\(", SearchMode::Regex, true),
        (r"^\s*pub (struct|enum) \w+", SearchMode::Regex, true),
        (r"\bplan\b", SearchMode::Regex, false),
        (r"^$", SearchMode::Regex, true),
        ("search", SearchMode::Regex, false),
        (r"k", SearchMode::Literal, false),
    ];
    let all_files = text_files(&mut opened, None);
    let some_glob = "src/text";
    let some_files = text_files(&mut opened, Some(some_glob));
    let mut checked = 0;
    let mut check =
        |opened: &mut RepoSearch, p: Pattern, path: Option<&str>, files: &[(String, String)]| {
            let want = scan(files, &p);
            let query = CodeQuery {
                pattern: p.clone(),
                path: path.map(String::from),
                ..CodeQuery::default()
            };
            for fast in [true, false] {
                // The VM over every file of the commit takes a debug build seconds per
                // query; without the index to narrow it, it is tried on the part only.
                if !fast && path.is_none() && exo_text::plan::plan(&p).is_all() {
                    continue;
                }
                let matcher = Matcher::with_options(&p, fast).unwrap();
                let found =
                    collect(&mut opened.index, &mut opened.source, &query, &matcher).unwrap();
                let got: Vec<(String, u32)> = found
                    .search
                    .files
                    .iter()
                    .flat_map(|f| f.lines.iter().map(|l| (f.path.clone(), l.line)))
                    .collect();
                assert_eq!(got.len(), want.len(), "{p:?} in {path:?}, fast path {fast}");
                assert!(got == want, "{p:?} in {path:?}, fast path {fast}");
                assert_eq!(
                    found.stats.fallback,
                    exo_text::plan::plan(&p).is_all(),
                    "{p:?}"
                );
                if !found.stats.fallback {
                    assert!(found.stats.verified as usize <= files.len());
                }
            }
            checked += want.len();
        };
    for (query, mode) in whole {
        check(&mut opened, pattern(query, *mode, true), None, &all_files);
    }
    for (query, mode, case_sensitive) in part {
        check(
            &mut opened,
            pattern(query, *mode, *case_sensitive),
            Some(some_glob),
            &some_files,
        );
    }
    assert!(checked > 1000, "{checked}");

    // One call as a client makes it: pages that join into one ordered list, each hit
    // with the line it names.
    let mut request = Request::new(pattern("search index", SearchMode::Words, false));
    request.query.langs = vec!["rust".to_string()];
    request.detailed = true;
    request.limit = 200;
    let mut served = Vec::new();
    let mut pages = 0;
    loop {
        let answer = search(&mut opened.index, &mut opened.source, &request).unwrap();
        pages += 1;
        served.extend(answer.hits.unwrap());
        assert_eq!(answer.more, served.len() < answer.total);
        match answer.next_offset {
            Some(next) => request.offset = next,
            None => break,
        }
        assert!(pages < 10_000);
    }
    for w in served.windows(2) {
        assert!(
            w[0].score > w[1].score
                || (w[0].score == w[1].score && (&w[0].path, w[0].line) < (&w[1].path, w[1].line)),
            "{:?} before {:?}",
            w[0],
            w[1]
        );
    }
    let by_path: std::collections::BTreeMap<&str, &str> = all_files
        .iter()
        .map(|(p, t)| (p.as_str(), t.as_str()))
        .collect();
    for hit in &served {
        assert!(hit.path.ends_with(".rs"), "{}", hit.path);
        assert_eq!(hit.commit, opened.index.commit);
        let line = by_path[hit.path.as_str()]
            .lines()
            .nth(hit.line as usize - 1)
            .unwrap();
        assert_eq!(hit.text.as_deref(), Some(line), "{}:{}", hit.path, hit.line);
        let lower = line.to_lowercase();
        assert!(
            lower.contains("search") || lower.contains("index"),
            "{line:?}"
        );
        assert!(hit.refs.is_none() || hit.symbol.is_some());
    }
    // While the Rust reference is in the tree: its fold is found, defined and used. In
    // `src` it is the best hit; in the whole repository only the port's copy of it can
    // come before it (a shorter file with more matching lines).
    let (reference, port) = (
        "src/text/fold.rs",
        "rattle/rust/crates/exo_text/src/fold.rs",
    );
    if by_path.contains_key(reference) {
        let signature = "pub fn fold_char(c: char) -> char";
        let mut request = Request::new(pattern("fold_char", SearchMode::Literal, true));
        request.detailed = true;
        for path in [Some("src"), None] {
            request.query.path = path.map(String::from);
            let answer = search(&mut opened.index, &mut opened.source, &request).unwrap();
            let hits = answer.hits.as_ref().unwrap();
            let at = hits.iter().position(|hit| hit.path == reference);
            let at = at.expect("the reference's fold on the first page");
            let before: Vec<&str> = hits[..at].iter().map(|hit| hit.path.as_str()).collect();
            assert!(
                before.is_empty() || (path.is_none() && before == [port]),
                "{before:?} in {path:?}"
            );
            assert_eq!(hits[0].score, 1.0);
            assert!(
                hits.windows(2).all(|w| w[0].score >= w[1].score),
                "{hits:?}"
            );
            for hit in &hits[..=at] {
                let line = by_path[hit.path.as_str()]
                    .lines()
                    .nth(hit.line as usize - 1)
                    .unwrap();
                assert!(line.starts_with(signature), "{hit:?}");
                assert_eq!(
                    (hit.symbol.as_deref(), hit.signature.as_deref()),
                    (Some("fold_char"), Some(signature))
                );
                assert!(hit.refs.unwrap_or(0) > 0 && hit.tier.is_some(), "{hit:?}");
            }
        }
    }

    // Opened again, the index directory has nothing to take in.
    drop(opened);
    let again = repository(&dir).unwrap();
    assert_eq!((again.built.added, again.built.removed), (0, 0));
    assert_eq!(again.index.text.docs().len(), text_contents);
    let _ = std::fs::remove_dir_all(&dir);
}
