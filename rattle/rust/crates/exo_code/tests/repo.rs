//! The repository this crate lives in, indexed at `HEAD`, read-only. Cargo only: the
//! path comes from `CARGO_MANIFEST_DIR`. Skips when there is no git metadata to read (a
//! source archive, a shallow or partial clone that lacks the objects).
//!
//! An integration test, outside `src/`, so Rattle never reads it (its rules take only
//! `src/**`, and `env!` there sees only a rule's `crate_env`).

use std::path::{Path, PathBuf};

use exo_git::Repo;

use exo_code::{
    Inputs, MemCache, NoCache, Options, Parse, RepoIndex, TextClass, blob_id, build, index_commit,
    summary,
};

/// The repository root: four directories above this crate (`rattle/rust/crates/exo_code`).
fn repository() -> Option<Repo> {
    let root: PathBuf = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../..");
    if !root.join(".git").is_dir() {
        eprintln!("skipped: no .git directory at {}", root.display());
        return None;
    }
    match Repo::open(&root) {
        Ok(repo) => Some(repo),
        Err(error) => {
            eprintln!("skipped: {error}");
            None
        }
    }
}

fn check(index: &RepoIndex) {
    let inputs = &index.indexed.inputs;
    assert_eq!(inputs.oids.len(), inputs.metas.len());
    assert_eq!(inputs.oids.len(), inputs.facts.len());
    assert!(inputs.files.windows(2).all(|w| w[0].path < w[1].path));
    assert!(inputs.oids.windows(2).all(|w| w[0] < w[1]));
    for file in &inputs.files {
        assert!(inputs.blob_index(&file.oid).is_some(), "{}", file.path);
    }
    for (i, oid) in inputs.oids.iter().enumerate() {
        let (meta, facts) = (&inputs.metas[i], &inputs.facts[i]);
        assert_eq!(facts.blob, blob_id(oid));
        let has_rows = !facts.syms.is_empty() || !facts.refs.is_empty();
        match meta.parse {
            Parse::Ok | Parse::Partial => {
                assert!(meta.lang.is_some());
                assert!(exo_syntax::SUPPORTED.contains(&meta.lang.unwrap().name()));
            }
            _ => assert!(!has_rows, "rows without a parse: {oid}"),
        }
        if meta.class != TextClass::Text {
            assert!(meta.lang.is_none() && !has_rows && facts.deps.is_empty());
        }
        if !facts.deps.is_empty() {
            assert!(meta.manifest_read);
        }
        let size = meta.size;
        for (at, sym) in facts.syms.iter().enumerate() {
            assert_eq!(sym.local_id as usize, at);
            assert!(
                sym.start_byte < sym.end_byte && sym.end_byte as u64 <= size,
                "{oid}"
            );
            assert!(sym.start_line >= 1 && sym.start_line <= sym.end_line);
            assert!(sym.end_line as u64 <= meta.lines);
            assert!(
                sym.parent
                    .is_none_or(|p| (p as usize) < facts.syms.len() && p as usize != at)
            );
            assert!(!sym.name.is_empty() && sym.qname.ends_with(sym.name.as_str()));
        }
        for (at, reference) in facts.refs.iter().enumerate() {
            assert_eq!(reference.local_id as usize, at);
            assert!(reference.start_byte <= reference.end_byte);
            assert!(reference.end_byte as u64 <= size);
            assert!(reference.line >= 1 && reference.line as u64 <= meta.lines);
            assert!(
                reference
                    .enclosing
                    .is_none_or(|e| (e as usize) < facts.syms.len())
            );
        }
        for (at, dep) in facts.deps.iter().enumerate() {
            assert_eq!(dep.local_id as usize, at);
            assert!(dep.role == "provides" || dep.role == "requires");
        }
    }
}

#[test]
fn this_repository_at_head() {
    let Some(mut repo) = repository() else { return };
    let head = match repo.resolve_rev("HEAD") {
        Ok(head) => head,
        Err(error) => {
            eprintln!("skipped: HEAD does not resolve: {error}");
            return;
        }
    };
    let options = Options::DEFAULT;
    let fresh = match index_commit(&mut repo, &head, Inputs::default(), &mut NoCache, &options) {
        Ok(index) => index,
        Err(error) => {
            eprintln!("skipped: the tree of HEAD cannot be read: {error}");
            return;
        }
    };
    if !fresh.indexed.run.errors.is_empty() {
        // A partial clone: objects of HEAD are missing. Nothing more can be checked.
        eprintln!(
            "skipped: {} contents of HEAD cannot be read",
            fresh.indexed.run.errors.len()
        );
        return;
    }
    check(&fresh);
    let inputs = &fresh.indexed.inputs;
    let report = summary(inputs);
    assert_eq!(report.files as usize, inputs.files.len());
    assert_eq!(report.contents, fresh.indexed.run.extracted);
    assert_eq!(report.unreadable, 0);
    let mut by_lang: u64 = report.files_without_language;
    for lang in &report.langs {
        by_lang += lang.files;
        assert_eq!(
            lang.contents,
            lang.ok + lang.partial + lang.unsupported + lang.failed
        );
        let supported = exo_syntax::SUPPORTED.contains(&lang.lang.as_str());
        assert_eq!(lang.unsupported == 0, supported, "{}", lang.lang);
    }
    assert_eq!(by_lang, report.files);
    // While the Rust reference is in the tree: its sources are Rust, with a `Cargo.toml`
    // at the root.
    let has_reference = inputs
        .files
        .iter()
        .any(|f| f.path == "src/syntax/detect.rs");
    if has_reference {
        let rust = report
            .langs
            .iter()
            .find(|l| l.lang == "rust")
            .expect("Rust files");
        assert!(rust.files >= 100 && rust.syms > 1000 && rust.refs > 10_000);
        assert!(inputs.files.iter().any(|f| f.path == "Cargo.toml"));
        assert!(report.deps > 0);
    }

    let graph = build(inputs).unwrap();
    assert_eq!(graph.file_count() as usize, inputs.files.len());
    assert_eq!(graph.symbol_count() as u64, report.file_syms);
    assert_eq!(graph.site_count() as u64, report.file_refs);
    let bytes = exo_graph::encode(&graph);
    assert_eq!(exo_graph::decode(&bytes).unwrap(), graph);
    // A definition the reference has had since its first commit, and a use of it.
    if let Some(lib) = graph.file_by_path("src/syntax/detect.rs") {
        assert!(graph.edge_count() > 10_000);
        let found = graph.definitions("detect_lang", &["function"], 50).unwrap();
        let here: Vec<u32> = found
            .into_iter()
            .filter(|n| graph.symbol(*n).unwrap().file == lib)
            .collect();
        assert_eq!(here.len(), 1);
        assert!(!graph.references(&here, 10).is_empty());
    }

    // An earlier commit, then HEAD on top of it: only the contents that are new are
    // read, and the graph is the one of a first index, byte for byte.
    let mut cache = MemCache::default();
    let Ok(parent) = repo.resolve_rev("HEAD~1") else {
        eprintln!("no parent commit: the incremental half is skipped");
        return;
    };
    let Ok(before) = index_commit(&mut repo, &parent, Inputs::default(), &mut cache, &options)
    else {
        return;
    };
    if !before.indexed.run.errors.is_empty() {
        return;
    }
    check(&before);
    let known = before.indexed.inputs.oids.clone();
    let new_contents = inputs
        .oids
        .iter()
        .filter(|oid| known.binary_search(oid).is_err())
        .count() as u64;
    let updated = index_commit(
        &mut repo,
        &head,
        before.indexed.inputs,
        &mut NoCache,
        &options,
    )
    .unwrap();
    assert_eq!(updated.indexed.run.extracted, new_contents);
    assert_eq!(
        updated.indexed.run.reused_previous,
        report.contents - new_contents
    );
    assert_eq!(updated.indexed.inputs, *inputs);
    assert_eq!(
        exo_graph::encode(&build(&updated.indexed.inputs).unwrap()),
        bytes
    );

    // The same through the cache alone, as a second process would do it.
    let cached = index_commit(&mut repo, &head, Inputs::default(), &mut cache, &options).unwrap();
    assert_eq!(cached.indexed.run.extracted, new_contents);
    assert_eq!(
        cached.indexed.run.reused_cache,
        report.contents - new_contents
    );
    assert_eq!(cached.indexed.inputs, *inputs);
    let again = index_commit(&mut repo, &head, Inputs::default(), &mut cache, &options).unwrap();
    assert_eq!(again.indexed.run.extracted, 0);
    assert_eq!(again.indexed.inputs, *inputs);
}
