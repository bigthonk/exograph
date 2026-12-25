//! Tests over a whole root: sync, then tools through `Tools::run`, as `exo_cli`
//! calls them. The root is written by `testkit` without the git program.

use exo_config::Config;
use exo_json::{Map, Value};

use crate::sync::{SyncOptions, sync};
use crate::testkit::{self, TINY, TestRoot};
use crate::{Tools, store};

fn object(text: &str) -> Map {
    match exo_json::parse(text) {
        Ok(Value::Object(map)) => map,
        other => panic!("not an object: {text}: {other:?}"),
    }
}

/// One call as person:alex. `args` must carry the defaults the schema would fill.
fn call(
    tools: &mut Tools,
    root: &TestRoot,
    tool: &str,
    args: &str,
) -> Result<Value, exo_mcp::ToolError> {
    let config = Config::load(&root.dir).unwrap();
    let caller = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
    let args = object(args);
    tools
        .run(tool, &args, &args, Some(&caller), None, &root.dir, &config)
        .unwrap()
}

/// One call as `who` through `exo_cli`'s session tools and `exo_mcp`'s validation:
/// the schema, the defaults and the cross-field rules, as a server session runs it.
fn ask_as(root: &TestRoot, who: &str, tool: &str, args: &str) -> Result<Value, exo_mcp::ToolError> {
    let config = Config::load(&root.dir).unwrap();
    let caller = exo_access::caller_from_flags(&config.org, who, None).unwrap();
    let catalog = std::sync::Arc::new(exo_mcp::Catalog::contract().unwrap());
    let mut tools = exo_cli::SessionTools::new(catalog, &root.dir, config, Tools::new());
    let given = object(args);
    let id = exo_mcp::RequestId::Number(0);
    let context = exo_mcp::CallContext {
        given: &given,
        client: None,
        protocol_version: None,
        request_id: &id,
    };
    exo_mcp::session::run_tool(&mut tools, tool, &given, Some(&caller), &context)
}

fn ask(root: &TestRoot, tool: &str, args: &str) -> Result<Value, exo_mcp::ToolError> {
    ask_as(root, "person:alex", tool, args)
}

fn text(value: &Value, pointer: &str) -> String {
    match value.pointer(pointer) {
        Some(Value::String(text)) => text.clone(),
        other => panic!("{pointer}: {other:?} in {}", exo_json::to_string(value)),
    }
}

fn synced(what: &str) -> (TestRoot, Config) {
    let root = testkit::root(what);
    let config = Config::load(&root.dir).unwrap();
    let report = sync(&root.dir, &config, &SyncOptions::default()).unwrap();
    assert!(
        report.repos[1].error.is_none(),
        "{:?}",
        report.repos[1].error
    );
    (root, config)
}

#[test]
fn sync_indexes_a_root_and_a_second_run_reads_nothing() {
    let root = testkit::root("sync");
    let config = Config::load(&root.dir).unwrap();
    let report = sync(&root.dir, &config, &SyncOptions::default()).unwrap();
    assert!(!report.ok(), "one repository has no mirror");
    assert_eq!(
        report.repos[0].error.as_deref(),
        Some(
            "repository example.test/acme/absent has no mirror yet; sync it with fetching enabled"
        )
    );
    let tiny = &report.repos[1];
    assert_eq!(tiny.error, None);
    assert_eq!(tiny.refs.len(), 2);
    assert_eq!(tiny.refs[0].ref_name, "refs/heads/main");
    assert_eq!(tiny.refs[0].old_head, None);
    assert_eq!(tiny.refs[0].new_head, root.main);
    assert_eq!(tiny.refs[0].files, 3);
    assert_eq!(tiny.refs[1].ref_name, "refs/heads/feature");
    assert_eq!(tiny.refs[1].new_head, root.feature);
    assert_eq!(tiny.refs[1].files, 3);
    // README, lib v2, the binary, the tool: lib v1 is in no tracked tree.
    assert_eq!(tiny.new_blobs, 4);
    assert_eq!(tiny.skipped_binary, 1);
    assert_eq!(
        (report.vault.notes, report.vault.lines, report.vault.defects),
        (1, 1, 1)
    );

    let state = store::read_state(&root.dir, TINY).unwrap();
    assert_eq!(state.heads.len(), 2);
    assert_eq!(state.counts.blobs, 4);
    assert_eq!(state.counts.commits, 3);
    assert_eq!(state.counts.skipped_binary, 1);
    assert_eq!(state.counts.symbols, 3, "add, twice, greet");

    let again = sync(&root.dir, &config, &SyncOptions::default()).unwrap();
    let tiny = &again.repos[1];
    assert!(!tiny.refs[0].moved() && !tiny.refs[1].moved());
    assert_eq!(
        (tiny.refs[0].files, tiny.new_blobs, tiny.removed_blobs),
        (0, 0, 0)
    );
    assert_eq!(
        store::read_state(&root.dir, TINY).unwrap(),
        state,
        "indexed_at stays"
    );

    let json = again.to_json();
    assert_eq!(
        json.pointer("/repos/1/refs/0/moved"),
        Some(&Value::Bool(false))
    );
    assert_eq!(
        json.pointer("/vault/drifted").and_then(Value::as_u64),
        Some(0)
    );
}

#[test]
fn sync_follows_a_moved_ref_and_forgets_a_ref_that_went() {
    let (mut root, config) = synced("moved");
    let next = root.git.commit(
        &[("src/lib.rs", testkit::LIB_V1.as_bytes())],
        &[root.main],
        "Alex Example <alex@example.test>",
        "Back to one function",
    );
    root.git.set_ref("refs/heads/main", &next);
    std::fs::remove_file(root.git.dir.join("refs/heads/feature")).unwrap();
    let report = sync(
        &root.dir,
        &config,
        &SyncOptions {
            repo: Some(TINY.to_string()),
            fetch: false,
        },
    )
    .unwrap();
    assert_eq!(report.repos.len(), 1);
    let tiny = &report.repos[0];
    assert_eq!(tiny.error, None);
    assert_eq!(tiny.missing_refs, ["feature"]);
    assert_eq!(tiny.refs.len(), 1);
    assert_eq!(tiny.refs[0].old_head, Some(root.main));
    assert_eq!(tiny.refs[0].new_head, next);
    assert_eq!(tiny.new_blobs, 1, "lib v1");
    assert_eq!(tiny.removed_blobs, 4);
    let state = store::read_state(&root.dir, TINY).unwrap();
    assert_eq!(state.heads.len(), 1);
    assert_eq!(state.counts.commits, 3);
    // Only the tracked ref's directory is left, holding only the new head's files.
    let refs: Vec<_> = std::fs::read_dir(store::repo_dir(&root.dir, TINY).join("refs"))
        .unwrap()
        .collect();
    assert_eq!(refs.len(), 1);
    let dir = store::ref_dir(&store::repo_dir(&root.dir, TINY), "refs/heads/main");
    assert!(store::graph_path(&dir, &next).exists());
    assert!(!store::graph_path(&dir, &root.main).exists());
    assert!(!store::history_path(&dir, &root.main).exists());
    assert!(store::text_dir(&dir, &next).exists());
    assert!(!store::text_dir(&dir, &root.main).exists());

    let unknown = sync(
        &root.dir,
        &config,
        &SyncOptions {
            repo: Some("nope".to_string()),
            fetch: false,
        },
    )
    .unwrap_err();
    assert_eq!(unknown.code, "not_found");
}

/// Everything at and under `top` with its nine permission bits, links not followed.
/// (The bits above them are not looked at: a directory takes one from its parent.)
fn modes_under(top: &std::path::Path) -> Vec<(std::path::PathBuf, bool, u32)> {
    use std::os::unix::fs::PermissionsExt as _;
    let mut out = Vec::new();
    let mut todo = vec![top.to_path_buf()];
    while let Some(path) = todo.pop() {
        let meta = std::fs::symlink_metadata(&path).unwrap();
        if meta.is_dir() {
            for entry in std::fs::read_dir(&path).unwrap() {
                todo.push(entry.unwrap().path());
            }
        }
        out.push((path, meta.is_dir(), meta.permissions().mode() & 0o777));
    }
    out.sort();
    out
}

/// The owner's files and directories under `root`: the vaults, the mirrors, the config
/// and the root itself.
fn owners_modes(root: &TestRoot) -> Vec<(std::path::PathBuf, bool, u32)> {
    let mut all = modes_under(&root.dir.join("vaults"));
    all.extend(modes_under(&root.dir.join("mirrors")));
    all.push((
        root.dir.join("exograph.toml"),
        false,
        mode_of(&root.dir.join("exograph.toml")),
    ));
    all.push((root.dir.clone(), true, mode_of(&root.dir)));
    all
}

/// Fails on the first entry of `now` that is not in `before` with the same mode.
fn assert_same_modes(
    before: &[(std::path::PathBuf, bool, u32)],
    now: &[(std::path::PathBuf, bool, u32)],
) {
    assert_eq!(before.len(), now.len());
    for (old, new) in before.iter().zip(now) {
        assert_eq!(old, new);
    }
}

fn mode_of(path: &std::path::Path) -> u32 {
    use std::os::unix::fs::PermissionsExt as _;
    std::fs::symlink_metadata(path)
        .unwrap()
        .permissions()
        .mode()
        & 0o777
}

/// Moves `main` of the test root to a new commit, so that a sync writes a head's files.
fn move_main(root: &mut TestRoot) -> exo_git::Oid {
    let next = root.git.commit(
        &[
            ("src/lib.rs", testkit::LIB_V1.as_bytes()),
            ("README.md", b"# tiny\n"),
        ],
        &[root.main],
        "Alex Example <alex@example.test>",
        "Back to one function",
    );
    root.git.set_ref("refs/heads/main", &next);
    next
}

/// docs/CONTRACT.md, section 1 and row 88: the index is open to the server's user
/// only, directories 0700 and files 0600. Under the usual umask (022) a build that
/// left the modes to it made them 0755 and 0644.
#[test]
fn everything_made_under_the_index_is_its_owners_alone() {
    let mut root = testkit::root("modes");
    let config = Config::load(&root.dir).unwrap();
    let index = root.dir.join("index");
    let private = |what: &str| {
        let all = modes_under(&index);
        for (path, is_dir, mode) in &all {
            assert_eq!(
                *mode,
                if *is_dir { 0o700 } else { 0o600 },
                "{what}: {}",
                path.display()
            );
        }
        all.len()
    };

    assert!(
        sync(&root.dir, &config, &SyncOptions::default())
            .unwrap()
            .repos[1]
            .error
            .is_none()
    );
    let first = private("the first sync");
    // The lease, the vault's pair, a repository's files, its facts and a head's files.
    let repo = store::repo_dir(&root.dir, TINY);
    let refs = store::ref_dir(&repo, "refs/heads/main");
    let text = store::text_dir(&refs, &root.main);
    for made in [
        store::lease_path(&root.dir),
        store::vault_index_path(&root.dir),
        store::vault_stamp_path(&root.dir),
        repo.join("state"),
        repo.join("blobs"),
        store::graph_path(&refs, &root.main),
        store::history_path(&refs, &root.main),
        text.join("CURRENT"),
    ] {
        assert!(made.is_file(), "{}", made.display());
    }
    assert!(std::fs::read_dir(store::facts_dir(&repo)).unwrap().count() > 0);

    // A head that moved: its text runs are copied to the new head's directory, and
    // the files beside them are replaced.
    let runs: Vec<(std::ffi::OsString, Vec<u8>)> = std::fs::read_dir(&text)
        .unwrap()
        .map(|entry| entry.unwrap())
        .filter(|entry| entry.path().extension().is_some_and(|e| e == "run"))
        .map(|entry| (entry.file_name(), std::fs::read(entry.path()).unwrap()))
        .collect();
    assert!(!runs.is_empty());
    let next = move_main(&mut root);
    let before = owners_modes(&root);
    let moved = sync(
        &root.dir,
        &config,
        &SyncOptions {
            repo: Some(TINY.to_string()),
            fetch: false,
        },
    )
    .unwrap();
    assert_eq!(moved.repos[0].refs[0].new_head, next);
    assert!(store::text_dir(&refs, &next).join("CURRENT").is_file());
    for (name, bytes) in &runs {
        assert_eq!(
            &std::fs::read(store::text_dir(&refs, &next).join(name)).unwrap(),
            bytes,
            "{name:?}"
        );
    }
    assert!(private("a moved head") >= first);

    // What the owner made is as it was: the vault, its note, the mirror and the root.
    assert_same_modes(&before, &owners_modes(&root));
}

/// An index that an earlier build made under umask 022 keeps the modes of its
/// directories (docs/CONTRACT.md, section 1: what is there keeps its mode until a file
/// is rewritten), and what is written into it is private. Nothing is opened further,
/// and the owner's files keep their modes.
#[test]
fn an_index_of_an_earlier_build_keeps_its_modes_and_what_is_written_is_private() {
    use std::os::unix::fs::PermissionsExt as _;
    let chmod = |path: &std::path::Path, mode: u32| {
        std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode)).unwrap()
    };
    let mut root = testkit::root("earlier");
    let config = Config::load(&root.dir).unwrap();
    sync(&root.dir, &config, &SyncOptions::default()).unwrap();
    // As the earlier build left it, with a temporary file of a run that was stopped,
    // under the name this process writes the vault's index by.
    let index = root.dir.join("index");
    let left =
        store::vault_index_path(&root.dir).with_extension(format!("{}.tmp", std::process::id()));
    std::fs::write(&left, b"half an index").unwrap();
    for (path, is_dir, _) in modes_under(&index) {
        chmod(&path, if is_dir { 0o755 } else { 0o644 });
    }
    let vault = root.dir.join("vaults/person/alex/decisions");
    chmod(&vault, 0o755);
    chmod(&vault.join("ledger.md"), 0o644);
    let before = modes_under(&index);
    let next = move_main(&mut root);
    let owners = owners_modes(&root);

    assert!(
        sync(&root.dir, &config, &SyncOptions::default())
            .unwrap()
            .repos[1]
            .error
            .is_none()
    );
    assert_eq!(mode_of(&index), 0o755);
    assert_eq!(mode_of(&store::index_dir(&root.dir)), 0o755);
    // The lock file is opened, not written again.
    assert_eq!(mode_of(&store::lease_path(&root.dir)), 0o644);
    assert!(!left.exists());
    // What this run wrote is private, the copies of the old head's text runs too.
    let repo = store::repo_dir(&root.dir, TINY);
    let refs = store::ref_dir(&repo, "refs/heads/main");
    let text = store::text_dir(&refs, &next);
    for written in [
        store::vault_index_path(&root.dir),
        store::vault_stamp_path(&root.dir),
        repo.join("state"),
        repo.join("blobs"),
        store::graph_path(&refs, &next),
        store::history_path(&refs, &next),
    ] {
        assert_eq!(mode_of(&written), 0o600, "{}", written.display());
    }
    let runs = modes_under(&text);
    assert!(runs.len() > 2, "the directory, CURRENT and a run: {runs:?}");
    for (path, is_dir, mode) in &runs {
        assert_eq!(
            *mode,
            if *is_dir { 0o700 } else { 0o600 },
            "{}",
            path.display()
        );
    }
    // A directory that was there has the mode it had, a file that or 0600, and what
    // is new is private.
    for (path, is_dir, mode) in modes_under(&index) {
        match before.iter().find(|old| old.0 == path) {
            Some(old) => assert!(
                mode == old.2 || (!is_dir && mode == 0o600),
                "{} went from {:o} to {mode:o}",
                path.display(),
                old.2
            ),
            None => assert_eq!(
                mode,
                if is_dir { 0o700 } else { 0o600 },
                "{}",
                path.display()
            ),
        }
    }
    assert_same_modes(&owners, &owners_modes(&root));

    // An `index/` that the owner made keeps its mode too, and what the lease makes in
    // it is private.
    let bare = testkit::temp_dir("bare");
    std::fs::create_dir(bare.join("index")).unwrap();
    chmod(&bare.join("index"), 0o750);
    drop(store::Lease::try_acquire(&bare).unwrap().unwrap());
    assert_eq!(mode_of(&bare.join("index")), 0o750);
    assert_eq!(mode_of(&store::index_dir(&bare)), 0o700);
    assert_eq!(mode_of(&store::lease_path(&bare)), 0o600);
}

/// A copy in the index is its owner's alone whatever the mode of what it copies, and
/// takes the place of nothing: not of a file that is there, and not of a link's target.
#[test]
fn a_copy_is_private_and_replaces_nothing() {
    use std::os::unix::fs::PermissionsExt as _;
    let dir = testkit::temp_dir("copy");
    let (from, to) = (dir.join("from"), dir.join("to"));
    std::fs::write(&from, b"a run").unwrap();
    std::fs::set_permissions(&from, std::fs::Permissions::from_mode(0o644)).unwrap();
    store::copy_private(&from, &to).unwrap();
    assert_eq!(std::fs::read(&to).unwrap(), b"a run");
    assert_eq!((mode_of(&to), mode_of(&from)), (0o600, 0o644));

    std::fs::write(&from, b"another run").unwrap();
    assert_eq!(
        store::copy_private(&from, &to).unwrap_err().kind(),
        std::io::ErrorKind::AlreadyExists
    );
    assert_eq!(std::fs::read(&to).unwrap(), b"a run");
    let (owners, link) = (dir.join("owners"), dir.join("link"));
    std::fs::write(&owners, b"the owner's").unwrap();
    std::os::unix::fs::symlink(&owners, &link).unwrap();
    assert_eq!(
        store::copy_private(&from, &link).unwrap_err().kind(),
        std::io::ErrorKind::AlreadyExists
    );
    assert_eq!(std::fs::read(&owners).unwrap(), b"the owner's");
    assert!(store::copy_private(&dir.join("none"), &dir.join("new")).is_err());
    assert!(!dir.join("new").exists());
    // A copy that fails part way (a directory opens, and cannot be read) leaves no file.
    assert!(store::copy_private(&dir, &dir.join("half")).is_err());
    assert!(!dir.join("half").exists());
}

#[test]
fn a_view_opens_what_sync_wrote_and_says_what_is_missing() {
    let (root, config) = synced("view");
    let mut views = store::Views::new();
    let view = views.repo(&root.dir, &config, TINY).unwrap();
    assert_eq!(view.heads[0].commit, root.main);
    assert_eq!(view.head(Some("feature")).unwrap(), 1);
    assert_eq!(view.head(Some("nosuch")).unwrap_err().code, "not_found");
    let (graph, inputs, _) = view.graph_parts(0).unwrap();
    assert_eq!(inputs.files.len(), 3);
    assert!(graph.file_by_path("src/lib.rs").is_some());
    assert!(view.commit_indexed(&root.first).unwrap());
    let parts = view.history_parts(1).unwrap();
    assert_eq!(parts.index.commits.len(), 3);
    assert_eq!(parts.ref_name, "refs/heads/feature");

    let absent = views
        .repo(&root.dir, &config, "example.test/acme/absent")
        .err()
        .unwrap();
    assert_eq!(
        (absent.code.as_str(), absent.message.as_str()),
        (
            "not_indexed",
            "repository example.test/acme/absent has not been fetched yet"
        )
    );
    let unknown = views.repo(&root.dir, &config, "nope").err().unwrap();
    assert_eq!(
        (unknown.code.as_str(), unknown.message.as_str()),
        ("not_found", "no such repository: nope")
    );

    // A mirror without an index.
    let bare = testkit::root("bare");
    let config = Config::load(&bare.dir).unwrap();
    let e = store::Views::new()
        .repo(&bare.dir, &config, TINY)
        .err()
        .unwrap();
    assert_eq!(
        (e.code.as_str(), e.message.as_str()),
        (
            "not_indexed",
            "repository example.test/acme/tiny has not been indexed yet"
        )
    );
}

#[test]
fn status_reports_the_index_and_the_callers_vaults() {
    let (root, _) = synced("status");
    let mut tools = Tools::new();
    let concise = call(&mut tools, &root, "status", r#"{"verbosity":"concise"}"#).unwrap();
    // Only what is behind is listed: the repository that was never fetched, with why
    // the sync of it failed and since when.
    let (since, why) = crate::remote::read(&root.dir, "example.test/acme/absent")
        .error
        .unwrap();
    assert_eq!(
        why,
        "repository example.test/acme/absent has no mirror yet; sync it with fetching enabled"
    );
    assert_eq!(
        exo_json::to_string(concise.get("repos").unwrap()),
        format!(
            r#"[{{"lag_seconds":null,"ref":"HEAD","repo":"example.test/acme/absent","sync_error":{{"message":"{why}","since":"{}"}}}}]"#,
            exo_history::when::format_rfc3339(since)
        )
    );
    assert_eq!(
        exo_json::to_string(concise.get("totals").unwrap()),
        r#"{"behind":1,"max_lag_seconds":0,"repos":2}"#
    );
    assert_eq!(
        concise.pointer("/vault/notes").and_then(Value::as_u64),
        Some(1)
    );
    assert_eq!(
        concise.pointer("/server/role").and_then(Value::as_str),
        Some("reader")
    );

    let detailed = call(
        &mut tools,
        &root,
        "status",
        r#"{"verbosity":"detailed","repo":["example.test/acme/tiny"]}"#,
    )
    .unwrap();
    let repos = detailed.get("repos").and_then(Value::as_array).unwrap();
    assert_eq!(repos.len(), 2);
    assert_eq!(
        repos[0].get("ref").and_then(Value::as_str),
        Some("refs/heads/main")
    );
    assert_eq!(
        repos[0].get("indexed").and_then(Value::as_str),
        Some(root.main.to_hex().as_str())
    );
    assert_eq!(repos[0].get("blobs").and_then(Value::as_u64), Some(4));
    assert_eq!(repos[0].get("commits").and_then(Value::as_u64), Some(3));
    assert_eq!(
        exo_json::to_string(repos[0].get("skipped").unwrap()),
        r#"{"binary":1,"not_utf8":0,"oversize":0}"#
    );
    assert!(
        repos[1].get("blobs").is_none(),
        "counts are on the default ref's entry"
    );
    assert!(detailed.get("author").is_some());

    let unknown = call(
        &mut tools,
        &root,
        "status",
        r#"{"verbosity":"concise","repo":["nope"]}"#,
    )
    .unwrap_err();
    assert_eq!(unknown.message, "no such repository: nope");
    assert_eq!(
        tools.read_set().tools.get("status"),
        Some(&2),
        "a failed call is not counted"
    );
}

#[test]
fn a_session_sees_the_vault_as_it_is_now() {
    let (root, config) = synced("stale");
    let mut notes = crate::notes::NotesState::new();
    notes.refresh(&root.dir, &config).unwrap();
    assert!(
        notes.from_disk,
        "the index sync wrote describes these files"
    );
    assert_eq!(notes.documents().len(), 1);
    // A note written after the sync: the stamp no longer matches, the index is built
    // in memory, and nothing under index/ changes.
    let before = std::fs::read(store::vault_index_path(&root.dir)).unwrap();
    std::fs::write(
        root.dir.join("vaults/person/alex/decisions/second.md"),
        testkit::NOTE.replace("Ledger", "Second"),
    )
    .unwrap();
    notes.refresh(&root.dir, &config).unwrap();
    assert!(!notes.from_disk);
    assert_eq!(notes.documents().len(), 2);
    assert_eq!(
        std::fs::read(store::vault_index_path(&root.dir)).unwrap(),
        before
    );
    let mut tools = Tools::new();
    let status = call(&mut tools, &root, "status", r#"{"verbosity":"concise"}"#).unwrap();
    assert_eq!(
        status.pointer("/vault/notes").and_then(Value::as_u64),
        Some(2)
    );
    // A root that was never synced serves its notes all the same.
    let fresh = testkit::root("nosync");
    let status = call(
        &mut Tools::new(),
        &fresh,
        "status",
        r#"{"verbosity":"concise"}"#,
    )
    .unwrap();
    assert_eq!(
        status.pointer("/vault/notes").and_then(Value::as_u64),
        Some(1)
    );
    assert_eq!(
        status.pointer("/totals/behind").and_then(Value::as_u64),
        Some(2)
    );
}

/// A question finds in the notes what its words find (issue #626). Code and commit
/// messages are searched for the words as they are written.
#[test]
fn the_punctuation_of_a_question_hides_no_note() {
    let root = testkit::root("question");
    std::fs::write(
        root.dir.join("vaults/person/alex/kestrel.md"),
        "- [decision] Kestrel launches on Thursday 2027-06-03. #stated (2026-12-01)\n\
         - [supersedes] [[Kestrel]] moves: Kestrel launches on Friday 2027-06-04. #stated (2026-12-02)\n\
         - [fact] The settings are in .env and f() reads them. #stated (2026-12-03)\n",
    )
    .unwrap();
    // A line that has the word as it is asked for, on the fifth line of its note.
    std::fs::write(
        root.dir.join("vaults/person/alex/asked.md"),
        "# Asked\n\n\n\n- [question] Who named it Kestrel? #stated (2026-12-04)\n",
    )
    .unwrap();
    let config = Config::load(&root.dir).unwrap();
    sync(&root.dir, &config, &SyncOptions::default()).unwrap();
    // The lines found, and of a partial match how many words were asked for.
    let found = |query: &str, more: &str| -> (Vec<u64>, Option<u64>) {
        let mut args = Map::new();
        args.insert("query", query);
        let args = exo_json::to_string(&Value::Object(args));
        let args = format!("{}{more}}}", args.strip_suffix('}').unwrap());
        let answer = ask(&root, "search", &args).unwrap();
        let mut lines = Vec::new();
        for hit in answer.get("hits").and_then(Value::as_array).unwrap() {
            if let Some(line) = hit.pointer("/loc/lines/0").and_then(Value::as_u64) {
                lines.push(line);
            }
        }
        lines.sort();
        (lines, answer.get("words").and_then(Value::as_u64))
    };
    let notes = r#","scope":["notes"]"#;
    for (query, lines, words) in [
        ("When does Kestrel launch", vec![1, 2], Some(4)),
        ("When does Kestrel launch?", vec![1, 2], Some(4)),
        ("Kestrel", vec![1, 2, 5], None),
        // Not only the line that has the question mark.
        ("Kestrel?", vec![1, 2, 5], None),
        ("(Kestrel launch)", vec![1, 2], None),
        ("\"Kestrel launch\"", vec![1, 2], None),
        ("Kestrel launch?", vec![1, 2], None),
        ("Kestrel, launch", vec![1, 2], None),
        ("Kestrel launch ?", vec![1, 2], None),
        (".env?", vec![3], None),
        ("f()", vec![3], None),
        ("f()?", vec![3], None),
        ("f(x)?", vec![], None),
    ] {
        assert_eq!(found(query, notes), (lines.clone(), words), "{query}");
        // The default scopes, too. With no hit they would answer for the repository that
        // is not indexed.
        if !lines.is_empty() {
            assert_eq!(found(query, ""), (lines, words), "{query}, by default");
        }
    }
    // A word that repeats another without its punctuation counts once.
    let partial = ask(
        &root,
        "search",
        r#"{"query":"Kestrel \"kestrel\"? zebra ?","scope":["notes"]}"#,
    )
    .unwrap();
    assert_eq!(text(&partial, "/match"), "partial");
    assert_eq!(partial.get("words").and_then(Value::as_u64), Some(2));
    let hits = partial.get("hits").and_then(Value::as_array).unwrap();
    assert!(hits.len() >= 3);
    for hit in hits {
        assert_eq!(hit.get("matched").and_then(Value::as_u64), Some(1));
    }
    assert_eq!(found("Kestrel Kestrel?", notes), (vec![1, 2, 5], None));
    // The limits are those of the query as written.
    let many: Vec<String> = (0..65).map(|n| format!("x{}", "?".repeat(n))).collect();
    for query in [many.join(" "), format!("x{}", "?".repeat(4096))] {
        let args = format!(r#"{{"query":"{query}","scope":["notes"]}}"#);
        let error = ask(&root, "search", &args).unwrap_err();
        assert_eq!(error.code, "invalid_argument");
    }
    // As written in the other modes.
    for (mode, query) in [("literal", "launch?"), ("regex", "launch\\?")] {
        let more = format!(r#","mode":"{mode}"{notes}"#);
        assert_eq!(found(query, &more).0, Vec::<u64>::new(), "{mode}");
    }
    let groups = ask(
        &root,
        "search",
        r#"{"query":"Kestrel launch?","scope":["notes"],"group_by":"kind"}"#,
    )
    .unwrap();
    assert_eq!(
        exo_json::to_string(groups.get("groups").unwrap()),
        r#"[{"count":1,"key":"decision"},{"count":1,"key":"supersedes"}]"#
    );
    // Not in code or commit messages: `twice` is in both, `twice?` in neither.
    for scope in ["code", "commits"] {
        let hits = |query: &str| {
            let args = format!(
                r#"{{"query":"{query}","scope":["{scope}"],"repo":["example.test/acme/tiny"]}}"#
            );
            let answer = ask(&root, "search", &args).unwrap();
            answer.get("hits").and_then(Value::as_array).unwrap().len()
        };
        assert!(hits("twice") > 0, "{scope}");
        assert_eq!(hits("twice?"), 0, "{scope}");
    }
}

/// Files of a vault whose names are odd, each with whether it is a note. Those of a pair
/// differ only in white space around the name.
const ODD_NAMES: &[(&str, bool)] = &[
    ("m\\copy.md", false),
    ("sub/m\\copy.md", false),
    ("back\\folder/n.md", false),
    ("pair.md", true),
    (" pair.md", true),
    ("pair .md", true),
    ("\tpair.md", true),
    ("sub/pair.md", true),
    (" sub/pair.md", true),
    ("sub/ pair.md", true),
    ("\u{a0}nbsp.md", true),
    ("line\nfeed.md", true),
    ("bidi\u{202E}.md", true),
    ("-dash.md", true),
    ("CON.md", true),
    (".hidden.md", true),
    (".md", true),
];

/// What `search` gives, `read` and `links` open: by its path, by its path without `.md`
/// and by one of its lines. What is left out is counted. `synced`: from the index that
/// `sync` wrote, or from one built in memory.
fn every_hit_opens(what: &str, sync_first: bool) {
    let root = testkit::root(what);
    let vault = root.dir.join("vaults/person/alex");
    let mut names: Vec<(String, bool)> = ODD_NAMES
        .iter()
        .map(|(name, note)| (name.to_string(), *note))
        .collect();
    names.push((format!("{}.md", "x".repeat(252)), true));
    names.push((format!("{0}/{0}/{0}/{0}/{0}/n.md", "y".repeat(250)), true));
    for (i, (name, _)) in names.iter().enumerate() {
        let path = vault.join(name);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(
            path,
            format!("- [decision] The apple cart opens at {i} #stated (2026-12-01)\n"),
        )
        .unwrap();
    }
    let config = Config::load(&root.dir).unwrap();
    if sync_first {
        let report = sync(&root.dir, &config, &SyncOptions::default()).unwrap();
        assert_eq!(
            (report.vault.notes, report.vault.skipped_unreadable),
            (names.len() as u64 - 2, 3)
        );
    }
    let object = |fields: &[(&str, &str)]| {
        let mut out = Map::new();
        for (key, value) in fields {
            out.insert(*key, *value);
        }
        exo_json::to_string(&Value::Object(out))
    };
    let mut expected: Vec<&str> = names
        .iter()
        .filter(|(_, note)| *note)
        .map(|(name, _)| name.as_str())
        .collect();
    expected.sort();
    for mode in ["words", "regex"] {
        let args = format!(
            r#"{{"query":"apple cart","mode":"{mode}","scope":["notes"],"verbosity":"detailed","limit":100}}"#
        );
        let found = ask(&root, "search", &args).unwrap();
        let mut hits: Vec<(String, String)> = Vec::new();
        for hit in found.get("hits").and_then(Value::as_array).unwrap() {
            hits.push((text(hit, "/loc/note"), text(hit, "/loc/line_id")));
        }
        hits.sort();
        assert_eq!(
            hits.iter()
                .map(|(note, _)| note.as_str())
                .collect::<Vec<_>>(),
            expected,
            "{mode}"
        );
        for (note, line) in &hits {
            let i = names.iter().position(|(name, _)| name == note).unwrap();
            for asked in [note.as_str(), note.strip_suffix(".md").unwrap()] {
                if asked.is_empty() {
                    continue;
                }
                let read = ask(
                    &root,
                    "read",
                    &object(&[("vault", "person/alex"), ("note", asked)]),
                )
                .unwrap();
                assert_eq!(text(&read, "/loc/note"), *note, "read {asked:?}");
                assert!(
                    text(&read, "/text").contains(&format!("opens at {i} ")),
                    "read {asked:?}"
                );
            }
            // In every vault, too, and as the note a line is of.
            let read = ask(&root, "read", &object(&[("note", note)])).unwrap();
            assert_eq!(text(&read, "/loc/note"), *note);
            let links = ask(
                &root,
                "links",
                &object(&[("vault", "person/alex"), ("note", note), ("line_id", line)]),
            );
            assert!(links.is_ok(), "links {note:?}: {links:?}");
        }
    }
    let status = ask(&root, "status", "{}").unwrap();
    // The root has a note of its own.
    assert_eq!(
        status.pointer("/vault/notes").and_then(Value::as_u64),
        Some(expected.len() as u64 + 1)
    );
    assert_eq!(
        status
            .pointer("/vault/skipped/unreadable")
            .and_then(Value::as_u64),
        Some(3)
    );
    // Only the caller's vaults are counted.
    let other = ask_as(&root, "person:blake", "status", "{}").unwrap();
    assert_eq!(
        other
            .pointer("/vault/skipped/unreadable")
            .and_then(Value::as_u64),
        Some(0)
    );
    for name in [
        "m\\copy.md",
        "m\\copy",
        "sub/m\\copy.md",
        "back\\folder/n.md",
        "no\\such.md",
    ] {
        for tool in ["read", "links"] {
            let e = ask(
                &root,
                tool,
                &object(&[("vault", "person/alex"), ("note", name)]),
            )
            .unwrap_err();
            assert_eq!(e.code, "not_found", "{tool} {name:?}");
            assert!(
                e.message.contains(
                    "a file or folder with a backslash in its name is not indexed or served"
                ),
                "{}",
                e.message
            );
        }
    }
    let e = ask(
        &root,
        "read",
        r#"{"vault":"person/alex","note":"nosuch.md"}"#,
    )
    .unwrap_err();
    assert!(!e.message.contains("backslash"), "{}", e.message);
    // The web UI's routes read the same index.
    let atlas = exo_json::to_string(
        &call(
            &mut Tools::new(),
            &root,
            "graph",
            r#"{"vault":"person/alex"}"#,
        )
        .unwrap(),
    );
    let review = exo_json::to_string(&call(&mut Tools::new(), &root, "review", "{}").unwrap());
    for answer in [&atlas, &review] {
        assert!(!answer.contains("copy"), "{answer}");
    }
    assert!(atlas.contains("CON.md"), "{atlas}");
}

#[test]
fn every_note_a_search_finds_can_be_opened() {
    every_hit_opens("names", false);
}

#[test]
fn every_note_a_search_finds_can_be_opened_after_a_sync() {
    every_hit_opens("names-synced", true);
}

/// White space around a name that no file has is still taken off.
#[test]
fn a_name_with_white_space_around_it_still_means_the_note() {
    let root = testkit::root("spaces");
    for asked in [
        "  decisions/ledger.md ",
        "\\tdecisions/ledger",
        " Ledger\\n",
    ] {
        let read = ask(&root, "read", &format!(r#"{{"note":"{asked}"}}"#)).unwrap();
        assert_eq!(text(&read, "/loc/note"), "decisions/ledger.md", "{asked:?}");
    }
}

/// Even an empty skipped folder changes a synced count. A caller outside the
/// vault sees the same vault counts with or without the skipped entries.
#[test]
fn skipped_entries_are_counted_only_in_readable_vaults() {
    use std::os::unix::ffi::OsStrExt as _;
    use std::os::unix::fs::symlink;

    let (root, config) = synced("skipped");
    let vault = root.dir.join("vaults/person/alex");
    let other = ask_as(&root, "person:blake", "status", "{}").unwrap();
    let mut tools = Tools::new();
    let mut check = |expected| {
        let status = call(&mut tools, &root, "status", "{}").unwrap();
        assert_eq!(
            status
                .pointer("/vault/skipped/unreadable")
                .and_then(Value::as_u64),
            Some(expected)
        );
        assert_eq!(
            status.pointer("/vault/notes").and_then(Value::as_u64),
            Some(1)
        );
        assert!(!exo_json::to_string(&status).contains("private"));
        let hidden = ask_as(&root, "person:blake", "status", "{}").unwrap();
        assert_eq!(hidden.get("vault"), other.get("vault"));
    };
    check(0);
    let folder = vault.join(std::ffi::OsStr::from_bytes(b"private\xff"));
    std::fs::create_dir(&folder).unwrap();
    check(1);
    // The lossy text of both names is identical.
    let replacement = vault.join("private\u{fffd}");
    std::fs::rename(&folder, &replacement).unwrap();
    check(0);
    std::fs::rename(&replacement, &folder).unwrap();
    symlink("decisions/ledger.md", vault.join("private.md")).unwrap();
    check(2);
    assert_eq!(
        sync(&root.dir, &config, &SyncOptions::default())
            .unwrap()
            .vault
            .skipped_unreadable,
        2
    );
    assert_eq!(
        ask(&root, "status", "{}")
            .unwrap()
            .pointer("/vault/skipped/unreadable")
            .and_then(Value::as_u64),
        Some(2)
    );
    std::fs::remove_dir(folder).unwrap();
    check(1);
}

/// A link above a vault is allowed. Its children still decide the counts.
#[test]
fn the_stamp_sees_entries_below_a_linked_kind_directory() {
    use std::os::unix::fs::symlink;

    let root = testkit::root("linked-kind");
    let people = root.dir.join("vaults/person");
    let old = root.dir.join("old");
    let new = root.dir.join("new");
    std::fs::rename(&people, &old).unwrap();
    std::fs::create_dir_all(new.join("alex")).unwrap();
    symlink("missing", old.join("alex/link")).unwrap();
    symlink(&old, &people).unwrap();
    let config = Config::load(&root.dir).unwrap();
    let report = sync(&root.dir, &config, &SyncOptions::default()).unwrap();
    assert_eq!(report.vault.skipped_unreadable, 1);
    std::fs::remove_file(&people).unwrap();
    symlink(&new, &people).unwrap();
    // An identical empty vault under another parent has a different identity.
    let copy = root.dir.join("copy");
    std::fs::create_dir_all(copy.join("alex")).unwrap();
    let before = crate::notes::vault_stamp(&root.dir);
    std::fs::remove_file(&people).unwrap();
    symlink(&copy, &people).unwrap();
    assert_ne!(before, crate::notes::vault_stamp(&root.dir));
    std::fs::remove_file(&people).unwrap();
    symlink(&new, &people).unwrap();
    let mut tools = Tools::new();
    for expected in [0, 1] {
        if expected == 1 {
            symlink("missing", new.join("alex/link")).unwrap();
        }
        let status = call(&mut tools, &root, "status", "{}").unwrap();
        assert_eq!(
            status
                .pointer("/vault/skipped/unreadable")
                .and_then(Value::as_u64),
            Some(expected)
        );
    }
}

/// A stamp cut off by its depth budget cannot certify the count below it.
#[test]
fn a_partial_stamp_cannot_hide_a_deep_link() {
    let root = testkit::root("partial-stamp");
    let deep = root.dir.join("vaults/person/alex").join("d/".repeat(65));
    std::fs::create_dir_all(&deep).unwrap();
    let config = Config::load(&root.dir).unwrap();
    sync(&root.dir, &config, &SyncOptions::default()).unwrap();
    let mut tools = Tools::new();
    for expected in [0, 1] {
        if expected == 1 {
            std::os::unix::fs::symlink("missing", deep.join("link")).unwrap();
        }
        let status = call(&mut tools, &root, "status", "{}").unwrap();
        assert_eq!(
            status
                .pointer("/vault/skipped/unreadable")
                .and_then(Value::as_u64),
            Some(expected)
        );
    }
}

/// An index of a build before the walk left such names out holds them, and its stamp
/// names the same files: it is not used.
#[test]
fn an_index_of_the_earlier_walk_is_not_used() {
    let (root, config) = synced("earlier-walk");
    let path = store::vault_stamp_path(&root.dir);
    let stamp = std::fs::read_to_string(&path).unwrap();
    let mut cases = vec![(stamp.clone(), true)];
    for version in 1..4 {
        let earlier = stamp.replacen(
            "exo_tools vault stamp 4\n",
            &format!("exo_tools vault stamp {version}\n"),
            1,
        );
        assert_ne!(stamp, earlier);
        cases.push((earlier, false));
    }
    for (stored, used) in cases {
        std::fs::write(&path, stored).unwrap();
        let mut notes = crate::notes::NotesState::new();
        notes.refresh(&root.dir, &config).unwrap();
        assert_eq!(notes.from_disk, used);
    }
}

#[test]
fn symbol_answers_from_the_graph_sync_wrote() {
    let (root, _) = synced("symbol");
    let found = ask(&root, "symbol", r#"{"op":"definitions","name":"twice"}"#).unwrap();
    assert_eq!(text(&found, "/symbols/0/loc/path"), "src/lib.rs");
    assert_eq!(text(&found, "/symbols/0/loc/commit"), root.main.to_hex());
    let callers = ask(
        &root,
        "symbol",
        r#"{"op":"callers","name":"add","repo":["example.test/acme/tiny"]}"#,
    )
    .unwrap();
    assert_eq!(
        callers
            .get("edges")
            .and_then(Value::as_array)
            .map(|e| e.len()),
        Some(1)
    );
    // Only the feature branch has the Python file.
    let main = ask(
        &root,
        "symbol",
        r#"{"op":"outline","repo":["example.test/acme/tiny"],"path":"tools/tool.py"}"#,
    );
    assert_eq!(main.unwrap_err().code, "not_found");
    let feature = ask(&root, "symbol", r#"{"op":"outline","repo":["example.test/acme/tiny"],"path":"tools/tool.py","ref":"feature"}"#).unwrap();
    assert_eq!(text(&feature, "/symbols/0/name"), "greet");
    assert_eq!(text(&feature, "/resolved/0/ref"), "refs/heads/feature");
    let invalid = ask(&root, "symbol", r#"{"op":"outline"}"#).unwrap_err();
    assert_eq!(invalid.code, "invalid_argument");
}

#[test]
fn history_answers_from_the_history_index_sync_wrote() {
    let (root, _) = synced("history");
    let tiny = r#""repo":["example.test/acme/tiny"]"#;
    let log = ask(&root, "history", &format!(r#"{{"op":"log",{tiny}}}"#)).unwrap();
    let commits = log.get("commits").and_then(Value::as_array).unwrap();
    assert_eq!(commits.len(), 2);
    assert_eq!(text(&log, "/commits/0/subject"), "Add twice");
    assert_eq!(text(&log, "/commits/0/loc/commit"), root.main.to_hex());
    assert_eq!(text(&log, "/commits/1/loc/commit"), root.first.to_hex());
    // One commit a page, and the cursor continues where the page stopped.
    let page = ask(
        &root,
        "history",
        &format!(r#"{{"op":"log","limit":1,{tiny}}}"#),
    )
    .unwrap();
    let cursor = text(&page, "/cursor");
    let next = ask(
        &root,
        "history",
        &format!(r#"{{"op":"log","limit":1,{tiny},"cursor":"{cursor}"}}"#),
    )
    .unwrap();
    assert_eq!(text(&next, "/commits/0/loc/commit"), root.first.to_hex());
    assert!(next.get("cursor").is_none());
    // A cursor of another call is refused by field.
    let other = ask(
        &root,
        "history",
        &format!(r#"{{"op":"log","path":"src/*",{tiny},"cursor":"{cursor}"}}"#),
    )
    .unwrap_err();
    assert_eq!(
        (other.code.as_str(), other.field()),
        ("invalid_argument", Some("cursor"))
    );
    // The feature branch has a third commit, by another author.
    let feature = ask(
        &root,
        "history",
        &format!(r#"{{"op":"log","ref":"feature",{tiny}}}"#),
    )
    .unwrap();
    assert_eq!(text(&feature, "/commits/0/subject"), "Add a tool");
    assert_eq!(text(&feature, "/resolved/0/ref"), "refs/heads/feature");
    let blame = ask(
        &root,
        "history",
        &format!(r#"{{"op":"blame","path":"src/lib.rs",{tiny}}}"#),
    )
    .unwrap();
    let spans = blame.get("blame").and_then(Value::as_array).unwrap();
    assert_eq!(
        spans.len(),
        2,
        "four lines of the first commit, four of the second"
    );
    let pickaxe = ask(
        &root,
        "history",
        &format!(r#"{{"op":"pickaxe","query":"twice",{tiny}}}"#),
    )
    .unwrap();
    assert_eq!(text(&pickaxe, "/commits/0/loc/commit"), root.main.to_hex());
    let absent = ask(
        &root,
        "history",
        r#"{"op":"log","repo":["example.test/acme/absent"]}"#,
    )
    .unwrap_err();
    assert_eq!(absent.code, "not_indexed");
}

#[test]
fn read_serves_code_at_the_indexed_head_and_notes_through_the_gate() {
    let (root, _) = synced("read");
    let file = ask(
        &root,
        "read",
        r#"{"repo":"example.test/acme/tiny","path":"src/lib.rs"}"#,
    )
    .unwrap();
    assert_eq!(text(&file, "/text"), testkit::LIB_V2);
    assert_eq!(text(&file, "/loc/commit"), root.main.to_hex());
    let symbol = ask(
        &root,
        "read",
        r#"{"repo":"example.test/acme/tiny","path":"src/lib.rs","symbol":"twice"}"#,
    )
    .unwrap();
    assert_eq!(
        text(&symbol, "/text"),
        "pub fn twice(a: i32) -> i32 {\n    add(a, a)\n}\n"
    );
    // An anchor pins its own commit: the first commit has the one-function file.
    let anchor = format!(
        r#"{{"anchor":"code://example.test/acme/tiny/src/lib.rs@{}"}}"#,
        root.first.to_hex()
    );
    assert_eq!(
        text(&ask(&root, "read", &anchor).unwrap(), "/text"),
        testkit::LIB_V1
    );
    let binary = ask(
        &root,
        "read",
        r#"{"repo":"example.test/acme/tiny","path":"bin/blob.bin"}"#,
    )
    .unwrap_err();
    assert_ne!(binary.code, "internal");
    let missing = ask(
        &root,
        "read",
        r#"{"repo":"example.test/acme/tiny","path":"src/nope.rs"}"#,
    )
    .unwrap_err();
    assert_eq!(missing.code, "not_found");
    let commit = ask(
        &root,
        "read",
        &format!(
            r#"{{"repo":"example.test/acme/tiny","commit":"{}"}}"#,
            root.main.to_hex()
        ),
    )
    .unwrap();
    assert!(text(&commit, "/text").contains("+pub fn twice(a: i32) -> i32 {"));

    let note = ask(&root, "read", r#"{"note":"decisions/ledger.md"}"#).unwrap();
    assert_eq!(text(&note, "/text"), testkit::NOTE);
    assert_eq!(text(&note, "/loc/vault"), "person/alex");
    // Blake reads neither Alex's vault nor learns that the note exists.
    let hidden = ask_as(
        &root,
        "person:blake",
        "read",
        r#"{"note":"decisions/ledger.md"}"#,
    )
    .unwrap_err();
    assert_eq!(hidden.code, "not_found");
    let nowhere = ask(&root, "read", r#"{"note":"decisions/none.md"}"#).unwrap_err();
    assert_eq!(
        hidden.message.replace("ledger", "none"),
        nowhere.message,
        "hidden reads as absent"
    );
}

#[test]
fn map_describes_the_root_and_a_repository() {
    let (root, _) = synced("map");
    let top = ask(&root, "map", "{}").unwrap();
    assert!(exo_json::to_string(&top).contains("example.test"));
    let repo = ask(
        &root,
        "map",
        r#"{"node":"example.test/acme/tiny","verbosity":"detailed"}"#,
    )
    .unwrap();
    let shown = exo_json::to_string(&repo);
    assert!(
        shown.contains(r#""kind":"dir","node":"example.test/acme/tiny/src""#),
        "{shown}"
    );
    assert!(
        shown.contains(r#""languages":[{"bytes":105,"lang":"rust"}]"#),
        "{shown}"
    );
    assert_eq!(text(&repo, "/resolved/0/commit"), root.main.to_hex());
    let unknown = ask(&root, "map", r#"{"node":"example.test/acme/nope"}"#).unwrap_err();
    assert_eq!(unknown.code, "not_found");
}

#[test]
fn note_append_writes_and_the_session_reads_it_back() {
    let (root, _) = synced("append");
    let config = Config::load(&root.dir).unwrap();
    let caller = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
    let catalog = std::sync::Arc::new(exo_mcp::Catalog::contract().unwrap());
    let mut tools = exo_cli::SessionTools::new(catalog, &root.dir, config, Tools::new());
    let id = exo_mcp::RequestId::Number(0);
    let mut run = |tool: &str, args: &str| {
        let given = object(args);
        let context = exo_mcp::CallContext {
            given: &given,
            client: None,
            protocol_version: None,
            request_id: &id,
        };
        exo_mcp::session::run_tool(&mut tools, tool, &given, Some(&caller), &context)
    };
    // The session reads code first: the write's evidence is what it was served.
    run(
        "read",
        r#"{"repo":"example.test/acme/tiny","path":"src/lib.rs","symbol":"twice"}"#,
    )
    .unwrap();
    let written = run(
        "note_append",
        r#"{"note":"decisions/doubling.md","title":"Doubling","type":"decision",
            "observations":[{"category":"fact","text":"twice calls add with the same argument.","provenance":"stated","unsourced":"seen in the code"}]}"#,
    )
    .unwrap();
    assert_eq!(text(&written, "/vault"), "person/alex");
    let write_id = text(&written, "/write_id");
    assert!(write_id.ends_with(".1"), "{write_id}");
    // Without another sync: the session's index is rebuilt from the files.
    let note = run("read", r#"{"note":"decisions/doubling.md"}"#).unwrap();
    assert!(text(&note, "/text").contains("twice calls add with the same argument."));
    let links = run(
        "links",
        r#"{"note":"decisions/doubling.md","kind":["evidence"]}"#,
    )
    .unwrap();
    let shown = exo_json::to_string(&links);
    assert!(
        shown.contains("src/lib.rs") && shown.contains("twice"),
        "{shown}"
    );
    // An existing note is appended to only with its checksum.
    let blind = run(
        "note_append",
        r#"{"note":"decisions/doubling.md","observations":[{"category":"fact","text":"x","provenance":"stated","unsourced":"seen in the code"}]}"#,
    )
    .unwrap_err();
    assert_eq!(blind.code, "stale_checksum");
    let second = run(
        "note_append",
        &format!(
            r#"{{"note":"decisions/doubling.md","expected_checksum":"{}","observations":[{{"category":"fact","text":"add overflows like i32 does.","provenance":"inferred","unsourced":"seen in the code"}}]}}"#,
            text(&written, "/checksum")
        ),
    )
    .unwrap();
    assert!(text(&second, "/write_id").ends_with(".2"));
    // A stale checksum is refused with the current one.
    let stale = run(
        "note_append",
        &format!(
            r#"{{"note":"decisions/doubling.md","expected_checksum":"{}","observations":[{{"category":"fact","text":"x","provenance":"stated","unsourced":"seen in the code"}}]}}"#,
            text(&written, "/checksum")
        ),
    )
    .unwrap_err();
    assert_eq!(stale.code, "stale_checksum");
    assert_eq!(
        stale
            .extra
            .get("checksum")
            .and_then(Value::as_str)
            .map(str::to_string),
        Some(text(&second, "/checksum"))
    );
    let status = run("status", "{}").unwrap();
    assert_eq!(
        status.pointer("/vault/notes").and_then(Value::as_u64),
        Some(2)
    );
    // Blake may not write to Alex's vault.
    let refused = ask_as(
        &root,
        "person:blake",
        "note_append",
        r#"{"vault":"person/alex","note":"decisions/x.md","observations":[{"category":"fact","text":"x","provenance":"stated","unsourced":"seen in the code"}]}"#,
    )
    .unwrap_err();
    assert_eq!(refused.code, "refused");
}

/// One observation of a `note_append` call.
fn observation(category: &str, text: &str) -> Value {
    exo_json::ObjectBuilder::new()
        .field("category", category)
        .field("text", text)
        .field("provenance", "stated")
        .field("unsourced", "team call")
        .build()
}

/// Creates `note` in `vault` (the caller's own when `None`) with these lines.
fn create(
    root: &TestRoot,
    who: &str,
    vault: Option<&str>,
    note: &str,
    title: &str,
    lines: &[(&str, &str)],
) -> Value {
    let mut observations = Vec::new();
    for (category, text) in lines {
        observations.push(observation(category, text));
    }
    let args = exo_json::ObjectBuilder::new()
        .field_opt("vault", vault)
        .field("note", note)
        .field("title", title)
        .field("observations", Value::Array(observations))
        .build();
    ask_as(root, who, "note_append", &exo_json::to_string(&args)).unwrap()
}

/// The answer's `unresolved` as JSON, and `none` when it has none.
fn unresolved(answer: &Value) -> String {
    match answer.get("unresolved") {
        Some(list) => exo_json::to_string(list),
        None => "none".to_string(),
    }
}

/// Issue #663: a correction whose pointer finds no line is written, and the answer says
/// so, with where the line is when the caller may read it there.
#[test]
fn a_correction_that_points_at_no_line_says_so() {
    let root = testkit::root("pointless");
    let alex = "person:alex";
    let first = create(
        &root,
        alex,
        Some("org"),
        "launch.md",
        "Launch",
        &[("decision", "Osprey launches on Thursday.")],
    );
    assert_eq!(unresolved(&first), "none", "an ordinary line reviews none");
    let old = text(&first, "/written/0/line_id");
    let correction = format!("Osprey launches on Friday. Replaces [[Launch#^{old}]]");

    // Without `vault` it goes to the person's own vault, where there is no such line.
    let lost = create(
        &root,
        alex,
        None,
        "launch.md",
        "Launch",
        &[("supersedes", &correction)],
    );
    assert_eq!(text(&lost, "/vault"), "person/alex");
    let at = lost.pointer("/written/0/line").unwrap().as_u64().unwrap();
    let elsewhere = r#""elsewhere":[{"note":"launch.md","vault":"org"}]"#;
    assert_eq!(
        unresolved(&lost),
        format!(
            r#"[{{{elsewhere},"line":{at},"line_id":"{old}","target":"Launch","type":"supersedes"}}]"#
        )
    );
    // In the vault of the line it replaces it finds it, and the answer has no such member.
    let found = create(
        &root,
        alex,
        Some("org"),
        "friday.md",
        "Friday",
        &[("supersedes", &correction)],
    );
    assert_eq!(unresolved(&found), "none");

    // The line is in the vault, in another note than the one named.
    let misnamed = create(
        &root,
        alex,
        Some("org"),
        "named.md",
        "Named",
        &[("endorsed", &format!("Checked [[Friday#^{old}]]"))],
    );
    assert_eq!(
        unresolved(&misnamed),
        format!(
            r#"[{{{elsewhere},"line":12,"line_id":"{old}","target":"Friday","type":"endorses"}}]"#
        )
    );

    // Only the lines of this call: the note holds one that points at none already.
    let more = ask_as(
        &root,
        alex,
        "note_append",
        &format!(
            r#"{{"note":"launch.md","expected_checksum":"{}","observations":[{{"category":"fact","text":"Between.","provenance":"stated","unsourced":"team call"}},{{"category":"supersedes","text":"On Monday [[Launch#^000000000000]]","provenance":"stated","unsourced":"team call"}}]}}"#,
            text(&lost, "/checksum")
        ),
    )
    .unwrap();
    assert_eq!(
        unresolved(&more),
        format!(
            r#"[{{"line":{},"line_id":"000000000000","target":"Launch","type":"supersedes"}}]"#,
            at + 2
        )
    );

    // Each line of the call, and each of its pointers, on its own: a mistyped id beside
    // one that finds its line, the older spelling, no id, an id cut short, and no pointer.
    let many = create(
        &root,
        alex,
        Some("org"),
        "many.md",
        "Many",
        &[
            ("fact", "Mentions [[Launch#^000000000000]]"),
            (
                "supersedes",
                &format!("Both [[Launch#^{old}]] [[Launch#^000000000000]] [[Gone#^{old}]]"),
            ),
            ("superseded", "Old spelling [[Launch#^111111111111]]"),
            ("contradiction", "No id [[Launch]]"),
            ("supersedes", "Cut short [[Launch#^078d1a]]"),
            ("endorsed", "No pointer"),
            ("contradiction", &format!("Right [[launch.md#^{old}]]")),
        ],
    );
    assert_eq!(
        unresolved(&many),
        format!(
            concat!(
                r#"[{{"line":13,"line_id":"000000000000","target":"Launch","type":"supersedes"}},"#,
                r#"{{{elsewhere},"line":13,"line_id":"{old}","target":"Gone","type":"supersedes"}},"#,
                r#"{{"line":14,"line_id":"111111111111","target":"Launch","type":"supersedes"}},"#,
                r#"{{"line":15,"type":"contradicts"}},"#,
                r#"{{"line":16,"type":"supersedes"}},"#,
                r#"{{"line":17,"type":"endorses"}}]"#
            ),
            elsewhere = elsewhere,
            old = old
        )
    );
    // What it says is what `read` says of the same lines.
    let read = ask_as(
        &root,
        alex,
        "read",
        r#"{"vault":"org","note":"many.md","verbosity":"detailed"}"#,
    )
    .unwrap();
    let mut pointers = Vec::new();
    for line in read.get("lines").unwrap().as_array().unwrap() {
        for pointer in line.get("pointers").unwrap().as_array().unwrap() {
            pointers.push((
                pointer.get("line_id").unwrap().as_str().unwrap(),
                pointer.get("resolved").unwrap().as_bool().unwrap(),
            ));
        }
    }
    assert_eq!(
        pointers,
        [
            (old.as_str(), true),
            ("000000000000", false),
            (old.as_str(), false),
            ("111111111111", false),
            (old.as_str(), true)
        ]
    );
}

/// A line in a vault the caller cannot read is not said to be there, and a line that
/// many notes hold is named in the first five.
#[test]
fn a_pointer_says_where_its_line_is_only_to_who_may_read_it() {
    let root = testkit::root("pointless-reach");
    let secret = create(
        &root,
        "person:blake",
        None,
        "secret.md",
        "Secret",
        &[("decision", "Kestrel is cancelled.")],
    );
    let id = text(&secret, "/written/0/line_id");
    let guess = format!("Kestrel goes on [[Secret#^{id}]]");
    let alex = create(
        &root,
        "person:alex",
        None,
        "guess.md",
        "Guess",
        &[("supersedes", &guess)],
    );
    assert_eq!(
        unresolved(&alex),
        format!(r#"[{{"line":12,"line_id":"{id}","target":"Secret","type":"supersedes"}}]"#)
    );
    let blake = create(
        &root,
        "person:blake",
        Some("org"),
        "guess.md",
        "Guess",
        &[("supersedes", &guess)],
    );
    assert_eq!(
        unresolved(&blake),
        format!(
            r#"[{{"elsewhere":[{{"note":"secret.md","vault":"person/blake"}}],"line":12,"line_id":"{id}","target":"Secret","type":"supersedes"}}]"#
        )
    );

    let ledger = exo_hash::line_id("[decision] The ledger is append-only. #design");
    for name in ["a", "b", "c", "d", "e", "f"] {
        std::fs::write(
            root.dir
                .join(format!("vaults/person/alex/decisions/{name}.md")),
            testkit::NOTE,
        )
        .unwrap();
    }
    let copies = create(
        &root,
        "person:alex",
        None,
        "copies.md",
        "Copies",
        &[("endorsed", &format!("Which [[None#^{ledger}]]"))],
    );
    let mut notes = Vec::new();
    for place in copies
        .pointer("/unresolved/0/elsewhere")
        .unwrap()
        .as_array()
        .unwrap()
    {
        notes.push(place.get("note").unwrap().as_str().unwrap());
    }
    assert_eq!(
        notes,
        [
            "decisions/a.md",
            "decisions/b.md",
            "decisions/c.md",
            "decisions/d.md",
            "decisions/e.md"
        ]
    );
}

/// The most pointers one call can hold: the answer is cut as any other, and the write
/// is answered for.
#[test]
fn an_answer_full_of_lost_pointers_is_cut_and_still_an_answer() {
    let root = testkit::root("pointless-many");
    let mut line = String::new();
    while line.len() + 20 <= 2000 {
        line.push_str("[[a#^000000000000]] ");
    }
    let lines = vec![("supersedes", line.as_str()); 50];
    let answer = create(&root, "person:alex", None, "many.md", "Many", &lines);
    assert!(exo_json::to_string(&answer).len() <= exo_cli::fit::ANSWER_MAX_BYTES);
    assert_eq!(answer.get("cut"), Some(&Value::Bool(true)));
    assert_eq!(answer.get("written").unwrap().as_array().unwrap().len(), 50);
    let shown = answer.get("unresolved").unwrap().as_array().unwrap();
    assert!(shown.len() > 1000 && shown.len() < 5000, "{}", shown.len());
}

#[test]
fn a_state_of_other_rules_is_not_indexed_until_the_next_sync() {
    let (root, config) = synced("rules");
    let path = store::repo_dir(&root.dir, TINY).join("state");
    let written = std::fs::read_to_string(&path).unwrap();
    let rules = format!("rules {}\n", exo_code::RULES_VERSION);
    assert!(written.starts_with(&format!("exo_tools state 1 {rules}")));
    std::fs::write(&path, written.replacen(&rules, "rules 0\n", 1)).unwrap();
    let err = ask(
        &root,
        "symbol",
        r#"{"op":"definitions","name":"add","repo":["example.test/acme/tiny"]}"#,
    )
    .unwrap_err();
    assert_eq!(err.code, "not_indexed");
    let report = sync(
        &root.dir,
        &config,
        &SyncOptions {
            repo: Some(TINY.to_string()),
            fetch: false,
        },
    )
    .unwrap();
    assert_eq!(report.repos[0].error, None);
    assert_eq!(
        report.repos[0]
            .refs
            .iter()
            .filter(|r| r.old_head.is_none())
            .count(),
        2,
        "both refs indexed anew"
    );
    assert_eq!(
        std::fs::read_to_string(&path).unwrap().lines().next(),
        written.lines().next()
    );
    let found = ask(
        &root,
        "symbol",
        r#"{"op":"definitions","name":"add","repo":["example.test/acme/tiny"]}"#,
    )
    .unwrap();
    assert_eq!(text(&found, "/symbols/0/name"), "add");
}

#[test]
fn search_finds_code_notes_and_commits() {
    let (root, _) = synced("search");
    let code = ask(&root, "search", r#"{"query":"twice","scope":["code"]}"#).unwrap();
    assert_eq!(text(&code, "/hits/0/loc/path"), "src/lib.rs");
    assert_eq!(text(&code, "/hits/0/loc/commit"), root.main.to_hex());
    let commits = ask(&root, "search", r#"{"query":"twice","scope":["commits"]}"#).unwrap();
    assert_eq!(text(&commits, "/hits/0/loc/commit"), root.main.to_hex());
    let notes = ask(&root, "search", r#"{"query":"ledger","scope":["notes"]}"#).unwrap();
    assert_eq!(text(&notes, "/hits/0/loc/note"), "decisions/ledger.md");
    // Blake's reach holds no vault with that note: the same question finds nothing.
    let hidden = ask_as(
        &root,
        "person:blake",
        "search",
        r#"{"query":"ledger","scope":["notes"]}"#,
    );
    match hidden {
        Ok(answer) => assert_eq!(
            answer
                .pointer("/hits")
                .and_then(Value::as_array)
                .map(|hits| hits.len()),
            Some(0)
        ),
        Err(e) => assert_ne!(e.code, "internal", "{e:?}"),
    }
    let bad = ask(&root, "search", r#"{"query":"(","mode":"regex"}"#).unwrap_err();
    assert_eq!(bad.code, "invalid_argument");
}

#[test]
fn a_name_no_file_can_have_is_not_found() {
    let (root, _) = synced("longname");
    let long = "a".repeat(300);
    for (tool, args) in [
        (
            "history",
            format!(r#"{{"op":"log","repo":["{TINY}"],"until":"{long}"}}"#),
        ),
        (
            "history",
            format!(r#"{{"op":"log","repo":["{TINY}"],"since":"x/{long}"}}"#),
        ),
        (
            "search",
            format!(r#"{{"query":"twice","scope":["commits"],"until":"{long}"}}"#),
        ),
        (
            "search",
            format!(r#"{{"query":"twice","scope":["code"],"as_of":"{long}"}}"#),
        ),
        (
            "read",
            format!(r#"{{"repo":"{TINY}","path":"src/lib.rs","ref":"{long}"}}"#),
        ),
        (
            "read",
            format!(r#"{{"repo":"{TINY}","path":"src/lib.rs","as_of":"{long}"}}"#),
        ),
        (
            "symbol",
            format!(r#"{{"op":"definitions","name":"add","repo":["{TINY}"],"ref":"{long}"}}"#),
        ),
        ("map", format!(r#"{{"node":"{TINY}","ref":"{long}"}}"#)),
    ] {
        let err = ask(&root, tool, &args).unwrap_err();
        assert_eq!(err.code, "not_found", "{tool} {args}: {err:?}");
    }
}

/// A note whose anchors cover every drift state and basis, against `main` of tiny.
fn drift_note(root: &TestRoot) -> Vec<(String, &'static str, &'static str, bool)> {
    let first = root.first.to_hex();
    let main = root.main.to_hex();
    let feature = root.feature.to_hex();
    let t = format!("code://{TINY}");
    // (anchor, drift, basis, whether a head was compared against)
    let anchors: Vec<(String, &'static str, &'static str, bool)> = vec![
        (
            format!("{t}/src/lib.rs#add@{first}"),
            "none",
            "symbol",
            true,
        ),
        (
            format!("{t}/src/lib.rs#twice@{first}"),
            "changed",
            "symbol",
            true,
        ),
        (
            format!("{t}/src/lib.rs#nope@{main}"),
            "gone",
            "symbol",
            true,
        ),
        (
            format!("{t}/src/lib.rs#L1-L4@{first}"),
            "none",
            "lines",
            true,
        ),
        (
            format!("{t}/src/lib.rs#L5-L7@{first}"),
            "changed",
            "lines",
            true,
        ),
        (format!("{t}/src/lib.rs@{first}"), "changed", "blob", true),
        (
            format!("{t}/README.md@{}", &first[..9]),
            "none",
            "blob",
            true,
        ),
        (format!("{t}/README.md#Title@{first}"), "none", "blob", true),
        (
            format!("{t}/tools/tool.py#greet@{feature}"),
            "gone",
            "symbol",
            true,
        ),
        (format!("{t}/src@{main}"), "gone", "blob", true),
        (format!("{t}@{first}"), "changed", "blob", true),
        (format!("{t}@{main}"), "none", "blob", true),
        (
            format!("{t}/README.md#L1-L1@0123456789abcdef0123456789abcdef01234567"),
            "unresolved",
            "lines",
            true,
        ),
        (
            "code://example.test/acme/absent/src/a.rs#f@0123456789abcdef0123456789abcdef01234567"
                .to_string(),
            "unresolved",
            "symbol",
            false,
        ),
        (
            "code://example.test/other/unknown/a.rs@0123456789abcdef0123456789abcdef01234567"
                .to_string(),
            "unresolved",
            "blob",
            false,
        ),
    ];
    let mut text = String::from(
        "---\ntitle: Cited\ntype: note\nauthor: alex\n---\n# Cited\n\n## Observations\n\n",
    );
    for (anchor, _, _, _) in &anchors {
        text.push_str(&format!(
            "- [fact] Pinned {anchor} #stated (by:alex 2026-12-02) (unsourced - read the code) (2026-12-02)\n"
        ));
    }
    let dir = root.dir.join("vaults/person/alex/notes");
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join("cited.md"), text).unwrap();
    anchors
}

#[test]
fn drift_is_the_same_in_read_links_search_status_and_sync() {
    let root = testkit::root("drift");
    let anchors = drift_note(&root);
    let config = Config::load(&root.dir).unwrap();
    let report = sync(&root.dir, &config, &SyncOptions::default()).unwrap();
    let drifted = anchors.iter().filter(|a| a.1 != "none").count() as u64;
    assert_eq!(report.vault.drifted, drifted);
    let head = root.main.to_hex();

    let expect = |found: &Value, at: &str| {
        let anchor = text(found, "/anchor");
        let want = anchors
            .iter()
            .find(|a| a.0 == anchor)
            .unwrap_or_else(|| panic!("{at}: {anchor}"));
        assert_eq!(
            (
                text(found, "/drift").as_str(),
                text(found, "/basis").as_str()
            ),
            (want.1, want.2),
            "{at}: {anchor}"
        );
        let against = found.get("head").and_then(Value::as_str);
        assert_eq!(
            against,
            if want.3 { Some(head.as_str()) } else { None },
            "{at}: {anchor}"
        );
    };

    // read: every anchor on its line at detailed; the note's list leaves `none` out.
    let read = ask(
        &root,
        "read",
        r#"{"note":"notes/cited.md","verbosity":"detailed"}"#,
    )
    .unwrap();
    let lines = read.get("lines").and_then(Value::as_array).unwrap();
    assert_eq!(lines.len(), anchors.len());
    for line in lines {
        let on_line = line.get("anchors").and_then(Value::as_array).unwrap();
        assert_eq!(on_line.len(), 1);
        expect(&on_line[0], "read line");
    }
    let listed = read.get("drift").and_then(Value::as_array).unwrap();
    assert_eq!(listed.len() as u64, drifted);
    for item in listed {
        expect(item, "read drift");
        assert_ne!(text(item, "/drift"), "none");
    }
    let concise = ask(
        &root,
        "read",
        r#"{"note":"notes/cited.md","lines":[10,13]}"#,
    )
    .unwrap();
    let listed = concise.get("drift").and_then(Value::as_array).unwrap();
    assert_eq!(
        listed.len(),
        2,
        "of lines 10 to 13, two drifted: {}",
        exo_json::to_string(&concise)
    );
    // A note that is not derived, or has no anchor, has the member all the same.
    let ledger = ask(&root, "read", r#"{"note":"decisions/ledger.md"}"#).unwrap();
    assert_eq!(exo_json::to_string(ledger.get("drift").unwrap()), "[]");

    // links: the same drift on each anchor edge, and the groups count them.
    let links = ask(
        &root,
        "links",
        r#"{"note":"notes/cited.md","kind":["anchor"],"limit":100}"#,
    )
    .unwrap();
    let edges = links.get("edges").and_then(Value::as_array).unwrap();
    assert_eq!(edges.len(), anchors.len());
    for edge in edges {
        expect(edge.get("drift").unwrap(), "links");
    }
    // The abbreviated commit is spelled out at the far end, as the reference stores it.
    let abbreviated = edges
        .iter()
        .find(|e| text(e, "/drift/anchor").contains("README.md@"))
        .unwrap();
    assert_eq!(text(abbreviated, "/to/commit"), root.first.to_hex());
    let groups = ask(
        &root,
        "links",
        r#"{"note":"notes/cited.md","kind":["anchor"],"group_by":"drift"}"#,
    )
    .unwrap();
    let mut counted: Vec<(String, u64)> = Vec::new();
    for group in groups.get("groups").and_then(Value::as_array).unwrap() {
        counted.push((
            text(group, "/key"),
            group.get("count").and_then(Value::as_u64).unwrap(),
        ));
    }
    counted.sort();
    for state in ["none", "changed", "gone", "unresolved"] {
        let want = anchors.iter().filter(|a| a.1 == state).count() as u64;
        assert!(
            counted.contains(&(state.to_string(), want)),
            "{state}: {counted:?}"
        );
    }
    assert_eq!(counted.len(), 4);
    // Inwards from the code, the same edge with the same drift.
    let inwards = ask(
        &root,
        "links",
        r#"{"repo":"example.test/acme/tiny","path":"src/lib.rs","direction":"in","limit":100}"#,
    )
    .unwrap();
    let edges = inwards.get("edges").and_then(Value::as_array).unwrap();
    assert_eq!(edges.len(), 6);
    for edge in edges {
        expect(edge.get("drift").unwrap(), "links inwards");
    }

    // search: a note hit's line carries the same anchors.
    let found = ask(
        &root,
        "search",
        r#"{"query":"Pinned","scope":["notes"],"verbosity":"detailed","limit":50}"#,
    )
    .unwrap();
    let hits = found.get("hits").and_then(Value::as_array).unwrap();
    assert_eq!(hits.len(), anchors.len());
    for hit in hits {
        let on_line = hit
            .pointer("/line/anchors")
            .and_then(Value::as_array)
            .unwrap();
        assert_eq!(on_line.len(), 1);
        expect(&on_line[0], "search");
    }

    // status: the count, for a caller who reads the vault and for one who does not.
    let status = ask(&root, "status", "{}").unwrap();
    assert_eq!(
        status.pointer("/vault/drifted").and_then(Value::as_u64),
        Some(drifted)
    );

    // The head moves to `feature`: a session answers against the head that is indexed,
    // and checks again once that head is the new one.
    let mut views = store::Views::new();
    let mut cache = crate::drift::DriftCache::new();
    let target = |i: usize| {
        let anchor = exo_vault::parse_anchor(&anchors[i].0, &[TINY]).unwrap();
        exo_notes::drift::Target {
            repo: anchor.repo.clone(),
            repo_known: anchor.repo_known,
            path: anchor.path.clone(),
            fragment: anchor.fragment.as_ref().map(|f| f.as_text()),
            commit: anchor.commit.clone(),
        }
    };
    let (tool, whole) = (target(8), target(11));
    let mut states = Vec::new();
    for step in 0..3 {
        if step == 1 {
            root.git.set_ref("refs/heads/main", &root.feature);
        }
        if step == 2 {
            let report = sync(&root.dir, &config, &SyncOptions::default()).unwrap();
            // tools/tool.py is there at the new head; the tree of the old head is not its tree.
            assert_eq!(report.vault.drifted, drifted);
        }
        let mut engine = crate::drift::DriftEngine::new(&root.dir, &config, &mut views, &mut cache);
        let (a, b) = (engine.check(&tool), engine.check(&whole));
        states.push((a.state.as_str(), b.state.as_str(), a.head, a.commit));
    }
    let (main, feature) = (Some(root.main.to_hex()), Some(root.feature.to_hex()));
    assert_eq!(states[0], ("gone", "none", main.clone(), feature.clone()));
    assert_eq!(states[1], states[0], "the mirror moved, the index did not");
    assert_eq!(states[2], ("none", "changed", feature.clone(), feature));
}

/// One line is served the same way by `search` (a note hit's `line`), `read` (detailed
/// `lines`) and `links` (the drift of its anchor edges), including a line written in
/// the session, whose stamp carries the server's local date.
#[test]
fn search_read_and_links_serve_a_line_alike() {
    let root = testkit::root("alike");
    let _ = drift_note(&root);
    let config = Config::load(&root.dir).unwrap();
    sync(&root.dir, &config, &SyncOptions::default()).unwrap();
    let anchor = format!("code://{TINY}/src/lib.rs#add@{}", root.first.to_hex());
    let written = ask(
        &root,
        "note_append",
        &format!(
            r#"{{"note":"notes/again.md","title":"Again","type":"note","observations":[{{"category":"fact","text":"Pinned again {anchor}","provenance":"stated","unsourced":"read the code"}}]}}"#
        ),
    )
    .unwrap();
    let today = exo_write::Clock::today(&crate::localtime::LocalClock).to_string();
    let found = ask(
        &root,
        "search",
        r#"{"query":"Pinned","scope":["notes"],"verbosity":"detailed","limit":50}"#,
    )
    .unwrap();
    let mut lines: Vec<Value> = Vec::new();
    let mut edges: Vec<Value> = Vec::new();
    for note in ["notes/cited.md", "notes/again.md"] {
        let read = ask(
            &root,
            "read",
            &format!(r#"{{"note":"{note}","verbosity":"detailed"}}"#),
        )
        .unwrap();
        lines.extend(
            read.get("lines")
                .and_then(Value::as_array)
                .unwrap()
                .iter()
                .cloned(),
        );
        let links = ask(
            &root,
            "links",
            &format!(r#"{{"note":"{note}","kind":["anchor"],"limit":100}}"#),
        )
        .unwrap();
        edges.extend(
            links
                .get("edges")
                .and_then(Value::as_array)
                .unwrap()
                .iter()
                .cloned(),
        );
    }
    let hits = found.get("hits").and_then(Value::as_array).unwrap();
    assert_eq!(hits.len(), lines.len(), "{}", exo_json::to_string(&written));
    let mut stamped_today = 0;
    for hit in hits {
        let line = hit.get("line").unwrap();
        let same = lines
            .iter()
            .find(|l| l.get("loc") == line.get("loc"))
            .unwrap();
        assert_eq!(exo_json::to_string(line), exo_json::to_string(same));
        if line.get("written").and_then(Value::as_str) == Some(today.as_str()) {
            stamped_today += 1;
        }
        for drift in line.get("anchors").and_then(Value::as_array).unwrap() {
            let edge = edges
                .iter()
                .find(|e| {
                    e.pointer("/drift/anchor") == drift.get("anchor")
                        && e.pointer("/drift/line") == drift.get("line")
                        && e.pointer("/from/note") == line.pointer("/loc/note")
                })
                .unwrap();
            assert_eq!(
                exo_json::to_string(edge.get("drift").unwrap()),
                exo_json::to_string(drift)
            );
        }
    }
    assert_eq!(
        stamped_today, 1,
        "the written line is stamped with the local date {today}"
    );
}

/// Two repositories: `app` depends on `tiny` by package and calls its route.
fn two_repositories(what: &str) -> (TestRoot, testkit::GitDir) {
    let root = testkit::root(what);
    let config = std::fs::read_to_string(root.dir.join("exograph.toml")).unwrap();
    let text = config.replacen(
        "\n[people.alex]",
        "\n[[repo]]\nurl = \"https://example.test/acme/app.git\"\nid  = \"example.test/acme/app\"\n\n[people.alex]",
        1,
    );
    std::fs::write(root.dir.join("exograph.toml"), text).unwrap();
    let mut tiny = testkit::GitDir::create(&root.dir.join("mirrors/example.test/acme/tiny.git"));
    let served = tiny.commit(
        &[
            (
                "Cargo.toml",
                b"[package]\nname = \"tiny\"\nversion = \"0.1.0\"\n",
            ),
            (
                "server.py",
                b"@app.get(\"/v1/items/{id}\")\ndef item(id):\n    pass\n",
            ),
        ],
        &[root.main],
        "Alex Example <alex@example.test>",
        "Serve items",
    );
    tiny.set_ref("refs/heads/main", &served);
    let mut app = testkit::GitDir::create(&root.dir.join("mirrors/example.test/acme/app.git"));
    let start = app.commit(
        &[
            ("Cargo.toml", b"[package]\nname = \"app\"\n\n[dependencies]\ntiny = \"0.1\"\n"),
            ("src/client.py", b"import requests\n\n\ndef load():\n    return requests.get(\"http://tiny.test/v1/items/7\")\r\n"),
        ],
        &[],
        "Alex Example <alex@example.test>",
        "Start",
    );
    app.set_ref("refs/heads/main", &start);
    (root, tiny)
}

#[test]
fn links_follow_package_and_route_edges_between_repositories() {
    let (root, mut tiny) = two_repositories("xedge-links");
    let config = Config::load(&root.dir).unwrap();
    sync(&root.dir, &config, &SyncOptions::default()).unwrap();
    let mut tools = Tools::new();
    let args = r#"{"repo":"example.test/acme/app","direction":"out","kind":["package","route"],"depth":1,"limit":20,"verbosity":"detailed"}"#;
    let out = call(&mut tools, &root, "links", args).unwrap();
    let edges = out.get("edges").and_then(Value::as_array).unwrap();
    assert_eq!(edges.len(), 2, "{}", exo_json::to_string(&out));
    assert_eq!(text(&out, "/edges/0/kind"), "package");
    assert_eq!(text(&out, "/edges/0/name"), "tiny");
    assert_eq!(text(&out, "/edges/0/from/path"), "Cargo.toml");
    assert_eq!(text(&out, "/edges/0/to/repo"), TINY);
    assert_eq!(text(&out, "/edges/0/label/resolver"), "manifest");
    assert_eq!(text(&out, "/edges/0/text"), "tiny = \"0.1\"");
    assert_eq!(text(&out, "/edges/1/kind"), "route");
    assert_eq!(text(&out, "/edges/1/name"), "/v1/items/{}");
    assert_eq!(text(&out, "/edges/1/to/path"), "server.py");
    assert_eq!(text(&out, "/edges/1/label/provenance"), "extracted");
    // The consumer's line, without its carriage return.
    assert_eq!(
        text(&out, "/edges/1/text"),
        "    return requests.get(\"http://tiny.test/v1/items/7\")"
    );
    assert_eq!(out.pointer("/edges/1/label/tier"), Some(&Value::from(4u64)));

    // The other way, and grouped.
    let inwards = call(&mut tools, &root, "links", r#"{"repo":"example.test/acme/tiny","path":"server.py","direction":"in","kind":["route","package"],"depth":1,"limit":20,"verbosity":"concise"}"#).unwrap();
    assert_eq!(
        inwards
            .get("edges")
            .and_then(Value::as_array)
            .unwrap()
            .len(),
        1,
        "{}",
        exo_json::to_string(&inwards)
    );
    let groups = call(&mut tools, &root, "links", r#"{"repo":"example.test/acme/app","direction":"out","kind":["package","route"],"depth":1,"limit":20,"group_by":"tier","verbosity":"concise"}"#).unwrap();
    assert_eq!(
        exo_json::to_string(groups.get("groups").unwrap()),
        r#"[{"count":1,"key":"1"},{"count":1,"key":"4"}]"#
    );

    // The provider stops serving the route: the same session sees the edge go.
    let quiet = tiny.commit(
        &[(
            "Cargo.toml",
            b"[package]\nname = \"tiny\"\nversion = \"0.1.0\"\n",
        )],
        &[root.main],
        "Alex Example <alex@example.test>",
        "Stop serving",
    );
    tiny.set_ref("refs/heads/main", &quiet);
    sync(&root.dir, &config, &SyncOptions::default()).unwrap();
    let after = call(&mut tools, &root, "links", args).unwrap();
    let edges = after.get("edges").and_then(Value::as_array).unwrap();
    assert_eq!(edges.len(), 1, "{}", exo_json::to_string(&after));
    assert_eq!(text(&after, "/edges/0/kind"), "package");
}

#[test]
fn map_lists_the_routes_a_repository_serves() {
    let (root, _) = two_repositories("xedge-map");
    let config = Config::load(&root.dir).unwrap();
    sync(&root.dir, &config, &SyncOptions::default()).unwrap();
    let out = ask(
        &root,
        "map",
        r#"{"node":"example.test/acme/tiny","verbosity":"detailed"}"#,
    )
    .unwrap();
    let routes = out.get("routes").and_then(Value::as_array).unwrap();
    assert_eq!(routes.len(), 1, "{}", exo_json::to_string(&out));
    assert_eq!(text(&out, "/routes/0/name"), "/v1/items/{}");
    assert_eq!(text(&out, "/routes/0/method"), "GET");
    assert_eq!(text(&out, "/routes/0/loc/symbol"), "item");
}

#[test]
fn sync_with_fetching_notes_urls_it_cannot_fetch_and_reports_transport_errors() {
    let root = testkit::root("fetching");
    // A local path and ssh cannot be fetched by this build: a mirror on disk is indexed
    // as it is, with a note; no mirror is an error that says why.
    let config = testkit::CONFIG
        .replace(
            "https://example.test/acme/absent.git",
            "git@example.test:acme/absent.git",
        )
        .replace("https://example.test/acme/tiny.git", "../upstream/tiny.git");
    std::fs::write(root.dir.join("exograph.toml"), config).unwrap();
    let config = Config::load(&root.dir).unwrap();
    let fetching = SyncOptions {
        repo: None,
        fetch: true,
    };
    let report = sync(&root.dir, &config, &fetching).unwrap();
    let absent = report.repos[0].error.as_deref().unwrap();
    assert!(
        absent.starts_with("repository example.test/acme/absent has no mirror yet, and git@example.test:acme/absent.git: this build fetches over https:// and http:// only"),
        "{absent}"
    );
    let tiny = &report.repos[1];
    assert_eq!(tiny.error, None);
    assert_eq!(tiny.refs.len(), 2);
    assert_eq!((tiny.cloned, tiny.fetched), (false, false));
    let note = tiny.unfetched.as_deref().unwrap();
    assert!(note.starts_with("example.test/acme/tiny: "), "{note}");
    assert!(
        note.ends_with("its mirror was indexed as it is on disk"),
        "{note}"
    );
    let json = report.to_json();
    assert_eq!(json.pointer("/repos/1/cloned"), Some(&Value::Bool(false)));
    assert_eq!(json.pointer("/repos/1/fetched"), Some(&Value::Bool(false)));
    // Without fetching, no note.
    let report = sync(&root.dir, &config, &SyncOptions::default()).unwrap();
    assert_eq!(report.repos[1].unfetched, None);

    // An http URL is fetched: a server that is not there is the repository's error, as
    // git's would be, and the mirror is left as it was.
    let config = testkit::CONFIG.replace(
        "https://example.test/acme/tiny.git",
        "http://127.0.0.1:1/acme/tiny.git",
    );
    std::fs::write(root.dir.join("exograph.toml"), config).unwrap();
    let config = Config::load(&root.dir).unwrap();
    let only_tiny = SyncOptions {
        repo: Some(TINY.to_string()),
        fetch: true,
    };
    let report = sync(&root.dir, &config, &only_tiny).unwrap();
    let tiny = &report.repos[0];
    let error = tiny.error.as_deref().unwrap();
    assert!(error.starts_with("git: "), "{error}");
    assert_eq!((tiny.cloned, tiny.fetched), (false, false));
    let mirror = root.dir.join("mirrors/example.test/acme/tiny.git");
    assert_eq!(
        std::fs::read_to_string(mirror.join("refs/heads/main"))
            .unwrap()
            .trim(),
        root.main.to_hex()
    );
}

#[test]
fn http_needs_no_trust_store_and_https_does() {
    let missing: Result<exo_trust::TrustStore, String> = Err("no file".to_string());
    assert!(crate::sync::store_for(&missing, false).is_ok());
    let refused = crate::sync::store_for(&missing, true).unwrap_err();
    assert_eq!(
        refused.message,
        "git: no trust store to check https servers with: no file"
    );
    let found = Ok(exo_trust::TrustStore::default());
    assert!(crate::sync::store_for(&found, true).is_ok());
}

/// A remote that answers what it is told to, and remembers what it was asked.
struct FakeRemote {
    answer: core::result::Result<Option<crate::remote::Listing>, String>,
    asked: Vec<(String, Vec<String>)>,
}

impl crate::remote::Lister for FakeRemote {
    fn list(
        &mut self,
        url: &str,
        prefixes: &[&str],
    ) -> core::result::Result<Option<crate::remote::Listing>, String> {
        let mut asked = Vec::new();
        for p in prefixes {
            asked.push(p.to_string());
        }
        self.asked.push((url.to_string(), asked));
        self.answer.clone()
    }
}

/// What the fake remote of the tiny repository lists: `main` at `main`, `feature` at
/// `feature`, and `HEAD` naming `default`.
fn tiny_listing(
    main: exo_git::Oid,
    feature: exo_git::Oid,
    default: &str,
) -> crate::remote::Listing {
    crate::remote::Listing {
        refs: vec![
            ("HEAD".to_string(), main),
            ("refs/heads/feature".to_string(), feature),
            ("refs/heads/main".to_string(), main),
        ],
        head: Some(default.to_string()),
    }
}

/// `exograph repo add` asks a remote about refs as the config writes them: one question
/// with every prefix such a name may stand for, and each name is there when a ref of
/// the answer is one that it names.
#[test]
fn a_remote_is_asked_about_refs_as_the_config_writes_them() {
    let (main, feature) = (
        exo_git::Oid::from_hex(&"1a".repeat(20)).unwrap(),
        exo_git::Oid::from_hex(&"2b".repeat(20)).unwrap(),
    );
    // The branch of `HEAD` in full, as both listers give it (`ref: refs/heads/main` of
    // `git ls-remote --symref`, `symref-target:` of `ls-refs`): `repo add` compares it
    // with `refs/heads/<the branch of the checkout>`.
    let mut listing = tiny_listing(main, feature, "refs/heads/main");
    listing.refs.push(("refs/tags/v1".to_string(), main));
    // A branch under another: `nope` does not name it, though it ends with `/nope`
    // (a pattern of `git ls-remote`, which the reference asks with, would match it).
    listing
        .refs
        .push(("refs/heads/a/nope".to_string(), feature));
    let mut remote = FakeRemote {
        answer: Ok(Some(listing)),
        asked: Vec::new(),
    };
    let names = [
        "HEAD",
        "refs/heads/feature",
        "feature",
        "v1",
        "heads/main",
        "nope",
        "refs/heads/fea",
        "main/x",
    ];
    let answer =
        crate::remote::asked(&mut remote, "https://example.test/acme/tiny.git", &names).unwrap();
    assert_eq!(
        answer,
        Some(exo_cli::RemoteRefs {
            has: vec![true, true, true, true, true, false, false, false],
            default_branch: Some("refs/heads/main".to_string()),
        })
    );
    assert_eq!(remote.asked.len(), 1);
    let (url, prefixes) = &remote.asked[0];
    assert_eq!(url, "https://example.test/acme/tiny.git");
    // `HEAD` is always listed, so it is no prefix; a full name is asked as it is, and
    // a short one under each place git looks for it. None twice.
    assert!(!prefixes.iter().any(|p| p == "HEAD"), "{prefixes:?}");
    for wanted in [
        "refs/heads/feature",
        "refs/tags/feature",
        "refs/feature",
        "refs/remotes/feature",
        "refs/heads/heads/main",
        "refs/tags/v1",
        "refs/heads/nope",
    ] {
        assert_eq!(
            prefixes.iter().filter(|p| *p == wanted).count(),
            1,
            "{wanted} in {prefixes:?}"
        );
    }
    // No name: no prefix is sent (a remote then lists every ref), and the answer is the
    // default branch alone. `repo add` always names a ref.
    let mut remote = FakeRemote {
        answer: Ok(Some(tiny_listing(main, feature, "refs/heads/trunk"))),
        asked: Vec::new(),
    };
    assert_eq!(
        crate::remote::asked(&mut remote, "u", &[]),
        Ok(Some(exo_cli::RemoteRefs {
            has: Vec::new(),
            default_branch: Some("refs/heads/trunk".to_string()),
        }))
    );
    assert_eq!(remote.asked, [("u".to_string(), Vec::new())]);
    // A remote that cannot be asked here, and one that fails, come back as they are.
    let mut remote = FakeRemote {
        answer: Ok(None),
        asked: Vec::new(),
    };
    assert_eq!(crate::remote::asked(&mut remote, "u", &names), Ok(None));
    let mut remote = FakeRemote {
        answer: Err("no route".to_string()),
        asked: Vec::new(),
    };
    assert_eq!(
        crate::remote::asked(&mut remote, "u", &names),
        Err("no route".to_string())
    );
}

/// A source without the system's git asks over http and https in process. Of any other
/// URL it says that it cannot ask, and `repo add` prints that as the reason.
#[test]
fn a_source_without_git_says_which_remotes_it_cannot_ask() {
    use exo_cli::ToolSource;
    let source = crate::Source::new();
    for url in [
        "ssh://git@example.test/acme/pay.git",
        "git@example.test:acme/pay.git",
        "/srv/code",
        "file:///srv/code",
    ] {
        assert_eq!(
            source.remote_refs(url, &["HEAD"]),
            Some(Err(
                "this build of exograph asks a remote over http and https only".to_string()
            )),
            "{url}"
        );
    }
    assert_eq!(
        crate::NO_TRANSPORT,
        "this build of exograph asks a remote over http and https only"
    );
}

fn status_of(root: &TestRoot, args: &str) -> Value {
    let mut tools = Tools::new();
    call(&mut tools, root, "status", args).unwrap()
}

fn quiet(_: &str) {}

#[test]
fn a_poll_records_what_the_remote_says_and_status_reports_the_lag() {
    let (root, config) = synced("poll");
    let lease = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
    // Before any check, an indexed ref has no lag to report.
    let before = status_of(
        &root,
        r#"{"verbosity":"detailed","repo":["example.test/acme/tiny"]}"#,
    );
    assert_eq!(before.pointer("/repos/0/lag_seconds"), Some(&Value::Null));
    assert!(before.pointer("/repos/0/checked_at").is_none());

    // The remote is where the index is.
    let mut remote = FakeRemote {
        answer: Ok(Some(tiny_listing(
            root.main,
            root.feature,
            "refs/heads/main",
        ))),
        asked: Vec::new(),
    };
    let polled = crate::remote::poll(&root.dir, &config, &lease, &[], &mut remote);
    assert_eq!(
        polled.behind,
        vec!["example.test/acme/absent".to_string()],
        "no mirror: behind, and not asked"
    );
    assert!(polled.failed.is_empty());
    assert_eq!(
        remote.asked,
        vec![(
            "https://example.test/acme/tiny.git".to_string(),
            vec![
                "refs/heads/main".to_string(),
                "refs/heads/feature".to_string()
            ]
        )]
    );
    let detailed = status_of(
        &root,
        r#"{"verbosity":"detailed","repo":["example.test/acme/tiny"]}"#,
    );
    assert_eq!(
        detailed
            .pointer("/repos/0/lag_seconds")
            .and_then(Value::as_u64),
        Some(0)
    );
    assert_eq!(
        detailed
            .pointer("/repos/1/lag_seconds")
            .and_then(Value::as_u64),
        Some(0)
    );
    assert_eq!(text(&detailed, "/repos/0/remote"), root.main.to_hex());
    assert!(text(&detailed, "/repos/0/checked_at").ends_with('Z'));
    let concise = status_of(&root, r#"{"verbosity":"concise"}"#);
    assert_eq!(
        exo_json::to_string(concise.get("totals").unwrap()),
        r#"{"behind":1,"max_lag_seconds":0,"repos":2}"#
    );
    // `remote` and `checked_at` are details.
    let named = status_of(
        &root,
        r#"{"verbosity":"concise","repo":["example.test/acme/tiny"]}"#,
    );
    assert!(named.pointer("/repos/0/remote").is_none());

    // The remote's main moved: behind from now on, and listed at concise.
    let moved = root.first;
    remote.answer = Ok(Some(tiny_listing(moved, root.feature, "refs/heads/main")));
    let polled = crate::remote::poll(&root.dir, &config, &lease, &[], &mut remote);
    assert_eq!(
        polled.behind,
        vec!["example.test/acme/absent".to_string(), TINY.to_string()]
    );
    let seen = crate::remote::read(&root.dir, TINY);
    let main = seen.find("refs/heads/main").unwrap();
    assert_eq!(main.remote, moved);
    let since = main.behind_since.unwrap();
    assert_eq!(seen.find("refs/heads/feature").unwrap().behind_since, None);
    // Asked again, the time it was first seen ahead stays.
    crate::remote::poll(&root.dir, &config, &lease, &[], &mut remote);
    assert_eq!(
        crate::remote::read(&root.dir, TINY)
            .find("refs/heads/main")
            .unwrap()
            .behind_since,
        Some(since)
    );
    let concise = status_of(&root, r#"{"verbosity":"concise"}"#);
    assert_eq!(
        concise.pointer("/totals/behind").and_then(Value::as_u64),
        Some(2)
    );
    assert!(
        concise
            .pointer("/totals/max_lag_seconds")
            .and_then(Value::as_u64)
            .unwrap()
            >= 1
    );
    let repos = concise.get("repos").and_then(Value::as_array).unwrap();
    assert_eq!(
        repos.len(),
        3,
        "the never-fetched ref and both refs of tiny"
    );
    assert!(repos[1].get("lag_seconds").and_then(Value::as_u64).unwrap() >= 1);
    assert_eq!(repos[2].get("lag_seconds").and_then(Value::as_u64), Some(0));

    // The remote names another default branch: behind, so that a fetch follows it.
    remote.answer = Ok(Some(tiny_listing(
        root.main,
        root.feature,
        "refs/heads/feature",
    )));
    let polled = crate::remote::poll(&root.dir, &config, &lease, &[], &mut remote);
    assert!(polled.behind.contains(&TINY.to_string()));
    assert_eq!(
        crate::remote::read(&root.dir, TINY)
            .find("refs/heads/main")
            .unwrap()
            .behind_since,
        None
    );

    // A remote that cannot be asked: a failure for status, and skipped repositories are
    // not asked at all.
    remote.answer = Err("git: HTTP 503: unavailable".to_string());
    remote.asked.clear();
    let polled = crate::remote::poll(&root.dir, &config, &lease, &[], &mut remote);
    assert_eq!(
        polled.failed,
        vec![(TINY.to_string(), "git: HTTP 503: unavailable".to_string())]
    );
    let failing = crate::remote::read(&root.dir, TINY).error.unwrap();
    let concise = status_of(
        &root,
        r#"{"verbosity":"concise","repo":["example.test/acme/tiny"]}"#,
    );
    assert!(
        concise
            .pointer("/repos/0/lag_seconds")
            .and_then(Value::as_u64)
            .unwrap()
            >= 1,
        "unknown since the failure"
    );
    assert_eq!(
        concise.pointer("/totals/behind").and_then(Value::as_u64),
        Some(2)
    );
    crate::remote::poll(&root.dir, &config, &lease, &[TINY.to_string()], &mut remote);
    assert!(remote.asked.len() == 1, "{:?}", remote.asked);
    assert_eq!(crate::remote::read(&root.dir, TINY).error, Some(failing));

    // A remote this build cannot ask: the mirror is all there is, and it has not moved.
    remote.answer = Ok(None);
    let polled = crate::remote::poll(&root.dir, &config, &lease, &[], &mut remote);
    assert!(!polled.behind.contains(&TINY.to_string()));
    // Another program fetched the mirror: behind, so that the index follows it.
    let mut git = crate::testkit::GitDir::create(&root.git.dir);
    let next = git.commit(
        &[("README.md", b"# tiny, again\n")],
        &[root.main],
        "Alex Example <alex@example.test>",
        "Again",
    );
    git.set_ref("refs/heads/main", &next);
    let polled = crate::remote::poll(&root.dir, &config, &lease, &[], &mut remote);
    assert!(polled.behind.contains(&TINY.to_string()));
}

#[test]
fn a_sync_records_its_fetches_and_failures_for_status() {
    let (root, _) = synced("record");
    const TINY_URL: &str = "https://example.test/acme/tiny.git";
    let fetched = crate::sync::RepoSync {
        repo_id: TINY.to_string(),
        fetched: true,
        ..Default::default()
    };
    crate::remote::record_sync(&root.dir, TINY_URL, &fetched, None, 1_000);
    let seen = crate::remote::read(&root.dir, TINY);
    assert_eq!(seen.error, None);
    assert_eq!(seen.refs.len(), 2);
    assert_eq!(
        (
            seen.refs[0].remote,
            seen.refs[0].checked_at,
            seen.refs[0].behind_since
        ),
        (root.main, 1_000, None)
    );
    let detailed = status_of(
        &root,
        r#"{"verbosity":"detailed","repo":["example.test/acme/tiny"]}"#,
    );
    assert_eq!(
        detailed
            .pointer("/repos/0/lag_seconds")
            .and_then(Value::as_u64),
        Some(0)
    );
    assert_eq!(
        text(&detailed, "/repos/0/checked_at"),
        "1970-01-01T00:16:40Z"
    );

    let failed = crate::sync::RepoSync {
        repo_id: TINY.to_string(),
        error: Some("git: refused\nmore".to_string()),
        ..Default::default()
    };
    crate::remote::record_sync(&root.dir, TINY_URL, &failed, None, 2_000);
    crate::remote::record_sync(&root.dir, TINY_URL, &failed, None, 3_000);
    assert_eq!(
        crate::remote::read(&root.dir, TINY).error,
        Some((2_000, "git: refused".to_string()))
    );
    // A sync without a fetch says nothing of the remote.
    let unfetched = crate::sync::RepoSync {
        repo_id: TINY.to_string(),
        ..Default::default()
    };
    crate::remote::record_sync(&root.dir, TINY_URL, &unfetched, None, 4_000);
    assert_eq!(
        crate::remote::read(&root.dir, TINY).error,
        Some((2_000, "git: refused".to_string()))
    );
    crate::remote::record_sync(&root.dir, TINY_URL, &fetched, None, 5_000);
    let seen = crate::remote::read(&root.dir, TINY);
    assert_eq!((seen.error, seen.refs[0].checked_at), (None, 5_000));
    // A repository this build cannot fetch from: a sync that indexed its mirror as it
    // is clears a failure, and says nothing of the remote.
    crate::remote::record_sync(&root.dir, TINY_URL, &failed, None, 6_000);
    let local = crate::sync::RepoSync {
        repo_id: TINY.to_string(),
        unfetched: Some("a note".to_string()),
        ..Default::default()
    };
    crate::remote::record_sync(&root.dir, TINY_URL, &local, None, 7_000);
    let seen = crate::remote::read(&root.dir, TINY);
    assert_eq!((seen.error, seen.refs[0].checked_at), (None, 5_000));
    // A fetch that worked was checked when the remote answered, which is before the
    // sync ended; a failure was seen when it ended.
    crate::remote::record_sync(&root.dir, TINY_URL, &fetched, Some(7_900), 8_000);
    assert_eq!(
        crate::remote::read(&root.dir, TINY).refs[0].checked_at,
        7_900
    );
    crate::remote::record_sync(&root.dir, TINY_URL, &failed, Some(8_900), 9_000);
    let seen = crate::remote::read(&root.dir, TINY);
    assert_eq!(
        (seen.error, seen.refs[0].checked_at),
        (Some((9_000, "git: refused".to_string())), 7_900)
    );

    // `exograph sync` without fetching records the failure of the repository that has
    // no mirror, as the reference does.
    let absent = crate::remote::read(&root.dir, "example.test/acme/absent");
    assert_eq!(
        absent.error.unwrap().1,
        "repository example.test/acme/absent has no mirror yet; sync it with fetching enabled"
    );
}

/// Issue #555: a repository whose last clone, fetch, remote check or index pass failed
/// says why and since when on each of its entries, at either verbosity; one that was
/// not tried, or that works again, says nothing.
#[test]
fn status_says_why_a_repository_fails_and_since_when() {
    const ABSENT: &str = "example.test/acme/absent";
    const TINY_URL: &str = "https://example.test/acme/tiny.git";
    let (root, config) = synced("sync-error");
    let lease = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
    let entries = |args: &str| -> Vec<Value> {
        status_of(&root, args)
            .get("repos")
            .and_then(Value::as_array)
            .unwrap()
            .to_vec()
    };
    let failure = |entry: &Value| entry.get("sync_error").map(exo_json::to_string);
    let said = |since: i64, message: &str| {
        let wanted = exo_json::ObjectBuilder::new()
            .field("message", message)
            .field("since", exo_history::when::format_rfc3339(since))
            .build();
        Some(exo_json::to_string(&wanted))
    };

    // Not tried: nothing was recorded of the repository, and its entry is the one of a
    // ref that was not checked yet.
    std::fs::remove_file(store::repo_dir(&root.dir, ABSENT).join("remote")).unwrap();
    let untried = entries(r#"{}"#);
    assert_eq!(
        exo_json::to_string(&Value::Array(untried)),
        r#"[{"lag_seconds":null,"ref":"HEAD","repo":"example.test/acme/absent"}]"#
    );

    // Never indexed, and its clone failed: `lag_seconds` stays null, and the entry says
    // why, with the time of the first failure and the words of the last.
    let refused = |message: &str| crate::sync::RepoSync {
        repo_id: ABSENT.to_string(),
        error: Some(message.to_string()),
        ..Default::default()
    };
    crate::remote::record_sync(
        &root.dir,
        "https://example.test/acme/absent.git",
        &refused("git: git clone failed: one"),
        None,
        2_000,
    );
    crate::remote::record_sync(
        &root.dir,
        "https://example.test/acme/absent.git",
        &refused("git: git clone failed: two\nand more"),
        None,
        3_000,
    );
    for args in [
        r#"{}"#,
        r#"{"verbosity":"detailed"}"#,
        r#"{"repo":["example.test/acme/absent"]}"#,
    ] {
        let listed = entries(args);
        let absent = listed
            .iter()
            .find(|entry| entry.get("repo").and_then(Value::as_str) == Some(ABSENT))
            .unwrap();
        assert_eq!(absent.get("lag_seconds"), Some(&Value::Null), "{args}");
        assert!(absent.get("indexed").is_none(), "{args}");
        assert_eq!(
            failure(absent),
            said(2_000, "git: git clone failed: two"),
            "{args}"
        );
        // The repository that works says nothing of the kind.
        for entry in &listed {
            if entry.get("repo").and_then(Value::as_str) == Some(TINY) {
                assert!(entry.get("sync_error").is_none(), "{args}");
            }
        }
    }

    // Indexed, and its remote stopped answering: every entry of it says so, the lag is
    // the time since then, and it is listed at concise because it is behind.
    let mut remote = FakeRemote { answer: Err("git: git ls-remote failed (exit status: 128): repository not found (check the path and access)".to_string()), asked: Vec::new() };
    let polled = crate::remote::poll(&root.dir, &config, &lease, &[], &mut remote);
    assert_eq!(polled.failed.len(), 1);
    let (since, message) = crate::remote::read(&root.dir, TINY).error.unwrap();
    assert_eq!(
        message,
        "git: git ls-remote failed (exit status: 128): repository not found (check the path and access)"
    );
    for args in [r#"{}"#, r#"{"verbosity":"detailed"}"#] {
        let listed = entries(args);
        let tiny: Vec<&Value> = listed
            .iter()
            .filter(|entry| entry.get("repo").and_then(Value::as_str) == Some(TINY))
            .collect();
        assert_eq!(tiny.len(), 2, "both refs of tiny: {args}");
        for entry in tiny {
            assert_eq!(failure(entry), said(since, &message), "{args}");
            assert!(entry.get("indexed").is_some());
            assert!(
                entry.get("lag_seconds").and_then(Value::as_u64).unwrap() >= 1,
                "{args}"
            );
        }
    }

    // A ref that is configured and not indexed is an entry of the repository too.
    let more = testkit::CONFIG.replace(
        r#"refs = ["HEAD", "feature"]"#,
        r#"refs = ["HEAD", "feature", "later"]"#,
    );
    assert_ne!(more, testkit::CONFIG);
    std::fs::write(root.dir.join("exograph.toml"), &more).unwrap();
    let listed = entries(r#"{"repo":["example.test/acme/tiny"]}"#);
    assert_eq!(listed.len(), 3);
    assert_eq!(listed[2].get("ref").and_then(Value::as_str), Some("later"));
    assert_eq!(failure(&listed[2]), said(since, &message));
    // And the failure stays the repository's when its URL changes.
    std::fs::write(
        root.dir.join("exograph.toml"),
        more.replace(TINY_URL, "https://example.test/acme/tiny-moved.git"),
    )
    .unwrap();
    let listed = entries(r#"{"repo":["example.test/acme/tiny"]}"#);
    assert_eq!(listed.len(), 3);
    for entry in &listed {
        assert_eq!(failure(entry), said(since, &message));
    }
    std::fs::write(root.dir.join("exograph.toml"), testkit::CONFIG).unwrap();

    // The remote answers again: nothing is said any more.
    remote.answer = Ok(Some(tiny_listing(
        root.main,
        root.feature,
        "refs/heads/main",
    )));
    let polled = crate::remote::poll(&root.dir, &config, &lease, &[], &mut remote);
    assert!(polled.failed.is_empty());
    for entry in entries(r#"{"repo":["example.test/acme/tiny"],"verbosity":"detailed"}"#) {
        assert!(entry.get("sync_error").is_none());
        assert_eq!(entry.get("lag_seconds").and_then(Value::as_u64), Some(0));
    }
    // So does a fetch that worked.
    let fetched = crate::sync::RepoSync {
        repo_id: TINY.to_string(),
        fetched: true,
        ..Default::default()
    };
    let failed = crate::sync::RepoSync {
        repo_id: TINY.to_string(),
        error: Some("git: refused".to_string()),
        ..Default::default()
    };
    crate::remote::record_sync(&root.dir, TINY_URL, &failed, None, 4_000);
    assert_eq!(
        failure(&entries(r#"{"repo":["example.test/acme/tiny"]}"#)[0]),
        said(4_000, "git: refused")
    );
    crate::remote::record_sync(&root.dir, TINY_URL, &fetched, None, 5_000);
    assert!(
        entries(r#"{"repo":["example.test/acme/tiny"]}"#)[0]
            .get("sync_error")
            .is_none()
    );

    // What is shown of a message: the root's place on this machine is `<root>`, in
    // both of the texts it is known by; a control character is a space; and no more
    // than 500 characters, whatever the record holds.
    let resolved = std::fs::canonicalize(&root.dir).unwrap();
    let at =
        |dir: &std::path::Path| format!("open {}/index/x: denied\tby the system", dir.display());
    for dir in [root.dir.as_path(), resolved.as_path()] {
        let mut state = crate::remote::read(&root.dir, TINY);
        state.error = Some((6_000, at(dir)));
        crate::remote::write(&root.dir, TINY, &state).unwrap();
        assert_eq!(
            failure(&entries(r#"{"repo":["example.test/acme/tiny"]}"#)[0]),
            said(6_000, "open <root>/index/x: denied by the system")
        );
    }
    let mut state = crate::remote::read(&root.dir, TINY);
    state.error = Some((7_000, "é".repeat(900)));
    crate::remote::write(&root.dir, TINY, &state).unwrap();
    assert_eq!(
        failure(&entries(r#"{"repo":["example.test/acme/tiny"]}"#)[0]),
        said(7_000, &"é".repeat(500))
    );
    // A failure with no words is still a failure, and still says since when.
    state.error = Some((8_000, String::new()));
    crate::remote::write(&root.dir, TINY, &state).unwrap();
    assert_eq!(
        failure(
            entries(r#"{}"#)
                .iter()
                .find(|entry| entry.get("repo").and_then(Value::as_str) == Some(TINY))
                .unwrap()
        ),
        said(8_000, "")
    );
}

/// The record of a failure does not say where the root is: both writers put `<root>`
/// for the directory, so `status` of a root that was moved since does not name the place
/// it was at. A record that has a place in it, as a build before this wrote it, loses
/// the place the root has now at the next sync; a place the root has left stays, and
/// shows, until a later failure replaces the message or the failure ends.
#[test]
fn a_recorded_failure_does_not_say_where_the_root_is() {
    const TINY_URL: &str = "https://example.test/acme/tiny.git";
    let (mut root, config) = synced("sync-error-place");
    let lease = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
    let given = root.dir.display().to_string();
    let resolved = std::fs::canonicalize(&root.dir)
        .unwrap()
        .display()
        .to_string();
    let recorded = |dir: &std::path::Path| crate::remote::read(dir, TINY).error;
    let file = |dir: &std::path::Path| {
        std::fs::read_to_string(store::repo_dir(dir, TINY).join("remote")).unwrap()
    };
    let synced = |error: Option<String>, now: i64| {
        let done = crate::sync::RepoSync {
            repo_id: TINY.to_string(),
            error,
            ..Default::default()
        };
        crate::remote::record_sync(&root.dir, TINY_URL, &done, None, now);
    };

    // A sync that failed, by either text the root is known by.
    for (now, place) in [(2_000, given.as_str()), (3_000, resolved.as_str())] {
        synced(
            Some(format!("write {place}/mirrors/x: no space\nmore")),
            now,
        );
        assert_eq!(
            recorded(&root.dir),
            Some((2_000, "write <root>/mirrors/x: no space".to_string()))
        );
        assert!(!file(&root.dir).contains(place), "{}", file(&root.dir));
    }
    // A poll that failed. Its caller, who logs it, is told the message as it was.
    let asked = format!("read {given}/mirrors/example.test/acme/tiny.git: denied");
    let mut remote = FakeRemote {
        answer: Err(asked.clone()),
        asked: Vec::new(),
    };
    let polled = crate::remote::poll(&root.dir, &config, &lease, &[], &mut remote);
    assert_eq!(polled.failed, vec![(TINY.to_string(), asked)]);
    assert_eq!(
        recorded(&root.dir),
        Some((
            2_000,
            "read <root>/mirrors/example.test/acme/tiny.git: denied".to_string()
        ))
    );
    assert!(!file(&root.dir).contains(&given), "{}", file(&root.dir));
    drop(lease);

    // The root is moved: `status` there says the failure and not the old place.
    let old = root.dir.clone();
    // A name the old one is no part of.
    let moved = old.with_file_name(format!(
        "moved-{}",
        old.file_name().unwrap().to_string_lossy()
    ));
    let _ = std::fs::remove_dir_all(&moved);
    std::fs::rename(&old, &moved).unwrap();
    root.dir = moved.clone();
    let shown = |root: &TestRoot| {
        let answer = status_of(root, r#"{"repo":["example.test/acme/tiny"]}"#);
        exo_json::to_string(&answer)
    };
    let text = shown(&root);
    assert!(text.contains(r#""sync_error":{"message":"read <root>/mirrors/example.test/acme/tiny.git: denied","since":"1970-01-01T00:33:20Z"}"#), "{text}");
    assert!(
        !text.contains(&given) && !text.contains(&resolved),
        "{text}"
    );

    // A record with a place in it, as a build before this one wrote it. The place the
    // root has now: `status` takes it out, and so does the next sync, which here says
    // nothing of the remote and keeps the failure.
    let now_at = moved.display().to_string();
    assert!(!now_at.contains(&given));
    let nothing = crate::sync::RepoSync {
        repo_id: TINY.to_string(),
        ..Default::default()
    };
    let mut state = crate::remote::read(&moved, TINY);
    state.error = Some((2_400, format!("open {now_at}/index/x: denied")));
    crate::remote::write(&moved, TINY, &state).unwrap();
    assert!(file(&moved).contains(&now_at));
    let text = shown(&root);
    assert!(
        text.contains(r#""message":"open <root>/index/x: denied""#) && !text.contains(&now_at),
        "{text}"
    );
    crate::remote::record_sync(&moved, TINY_URL, &nothing, None, 4_000);
    assert_eq!(
        recorded(&moved),
        Some((2_400, "open <root>/index/x: denied".to_string()))
    );
    assert!(!file(&moved).contains(&now_at));

    // A place the root has left is known to nobody: `status` shows it, and such a sync
    // keeps it.
    let left = format!("open {given}/index/x: denied");
    state.error = Some((2_500, left.clone()));
    crate::remote::write(&moved, TINY, &state).unwrap();
    assert!(shown(&root).contains(&left));
    crate::remote::record_sync(&moved, TINY_URL, &nothing, None, 4_100);
    assert_eq!(recorded(&moved), Some((2_500, left.clone())));
    assert!(shown(&root).contains(&left));
    // A later failure replaces the message, and the place with it.
    let failed = crate::sync::RepoSync {
        repo_id: TINY.to_string(),
        error: Some("git: refused".to_string()),
        ..Default::default()
    };
    crate::remote::record_sync(&moved, TINY_URL, &failed, None, 4_200);
    assert_eq!(recorded(&moved), Some((2_500, "git: refused".to_string())));
    assert!(!shown(&root).contains(&given));
    // And a fetch that worked, with nothing failing after it, ends the failure.
    state.error = Some((2_600, left.clone()));
    crate::remote::write(&moved, TINY, &state).unwrap();
    let fetched = crate::sync::RepoSync {
        repo_id: TINY.to_string(),
        fetched: true,
        ..Default::default()
    };
    crate::remote::record_sync(&moved, TINY_URL, &fetched, None, 4_300);
    assert_eq!(recorded(&moved), None);
    assert!(!shown(&root).contains(&given) && !shown(&root).contains("sync_error"));
    // One that fetched and then failed is a failure all the same.
    let half = crate::sync::RepoSync {
        repo_id: TINY.to_string(),
        fetched: true,
        error: Some("index: no space".to_string()),
        ..Default::default()
    };
    crate::remote::record_sync(&moved, TINY_URL, &half, None, 4_400);
    assert_eq!(
        recorded(&moved),
        Some((4_400, "index: no space".to_string()))
    );
    let _ = std::fs::remove_dir_all(&moved);
}

/// The directory goes out of a recorded failure by each name the root has, and whole.
/// A root reached through a link is given by one name and resolved to another, and a
/// message may use either; a directory's name may be over two lines, and the writers
/// take it out before they keep the message's first line.
#[cfg(unix)]
#[test]
fn a_recorded_failure_names_no_root_given_through_a_link_or_named_over_two_lines() {
    const TINY_URL: &str = "https://example.test/acme/tiny.git";
    let (root, config) = synced("sync-error-names");
    let recorded = |dir: &std::path::Path| crate::remote::read(dir, TINY).error;
    let real = std::fs::canonicalize(&root.dir).unwrap();
    let name = real.file_name().unwrap().to_string_lossy().into_owned();
    let link = real.with_file_name(format!("link-to-{name}"));
    let _ = std::fs::remove_file(&link);
    std::os::unix::fs::symlink(&real, &link).unwrap();
    let (by_link, by_real) = (link.display().to_string(), real.display().to_string());
    assert!(!by_link.contains(&by_real) && !by_real.contains(&by_link));
    assert_eq!(exo_cli::tools::root_texts(&link).len(), 2);

    let lease = store::Lease::try_acquire(&link).unwrap().unwrap();
    for place in [&by_link, &by_real] {
        let done = crate::sync::RepoSync {
            repo_id: TINY.to_string(),
            error: Some(format!("write {place}/mirrors/x: no space")),
            ..Default::default()
        };
        crate::remote::record_sync(&link, TINY_URL, &done, None, 2_000);
        assert_eq!(
            recorded(&link),
            Some((2_000, "write <root>/mirrors/x: no space".to_string())),
            "{place}"
        );
        let asked = format!("read {place}/mirrors/y: denied");
        let mut remote = FakeRemote {
            answer: Err(asked.clone()),
            asked: Vec::new(),
        };
        let polled = crate::remote::poll(&link, &config, &lease, &[], &mut remote);
        assert_eq!(polled.failed, vec![(TINY.to_string(), asked)]);
        assert_eq!(
            recorded(&link),
            Some((2_000, "read <root>/mirrors/y: denied".to_string())),
            "{place}"
        );
    }
    drop(lease);
    std::fs::remove_file(&link).unwrap();

    // The same root under a name of two lines.
    let odd = real.with_file_name(format!("two\nlines-{name}"));
    let _ = std::fs::remove_dir_all(&odd);
    std::fs::rename(&real, &odd).unwrap();
    let at = odd.display().to_string();
    assert_eq!(at.lines().count(), 2);
    let lease = store::Lease::try_acquire(&odd).unwrap().unwrap();
    let done = crate::sync::RepoSync {
        repo_id: TINY.to_string(),
        error: Some(format!("open {at}/index/x: denied\nmore")),
        ..Default::default()
    };
    crate::remote::record_sync(&odd, TINY_URL, &done, None, 3_000);
    assert_eq!(
        recorded(&odd),
        Some((2_000, "open <root>/index/x: denied".to_string()))
    );
    let mut remote = FakeRemote {
        answer: Err(format!("read {at}/mirrors/y: denied")),
        asked: Vec::new(),
    };
    let polled = crate::remote::poll(&odd, &config, &lease, &[], &mut remote);
    assert_eq!(polled.failed.len(), 1);
    assert_eq!(
        recorded(&odd),
        Some((2_000, "read <root>/mirrors/y: denied".to_string()))
    );
    // Not half of the name either.
    let file = std::fs::read_to_string(store::repo_dir(&odd, TINY).join("remote")).unwrap();
    assert!(!file.contains("/two") && !file.contains("lines-"), "{file}");
    drop(lease);
    let _ = std::fs::remove_dir_all(&odd);
}

/// A `status` answer that the failures fill past the cap of an answer is cut as any
/// other (contract 3.2): the `repos` list loses entries from its end and the answer
/// says `cut`. An entry that stays has its `sync_error` whole, and the totals still
/// count every repository.
#[test]
fn a_status_answer_over_the_cap_loses_entries_and_keeps_each_failure_whole() {
    const ABSENT: &str = "example.test/acme/absent";
    const REFS: usize = 400;
    let (root, _) = synced("sync-error-cap");
    // Many refs that are configured and not indexed, of a repository whose clone failed
    // with as long a message as `status` shows: about a kilobyte an entry.
    let mut refs = String::new();
    for i in 0..REFS {
        refs.push_str(&format!("\"r{i:03}\", "));
    }
    let table = "id  = \"example.test/acme/absent\"\n";
    let wide = testkit::CONFIG.replace(table, &format!("{table}refs = [{refs}]\n"));
    assert_ne!(wide, testkit::CONFIG);
    std::fs::write(root.dir.join("exograph.toml"), &wide).unwrap();
    let failing = crate::remote::RemoteState {
        refs: Vec::new(),
        error: Some((2_000, "é".repeat(600))),
        source: None,
    };
    crate::remote::write(&root.dir, ABSENT, &failing).unwrap();
    let whole = format!(
        r#""sync_error":{{"message":"{}","since":"1970-01-01T00:33:20Z"}}"#,
        "é".repeat(500)
    );
    let of_absent = r#""repo":"example.test/acme/absent""#;

    // As the tools answer and as a session serves it (each cuts; a cut answer fits and
    // is not cut again), at either verbosity and narrowed to the repository.
    let mut sizes = Vec::new();
    for args in [
        r#"{}"#,
        r#"{"verbosity":"detailed"}"#,
        r#"{"repo":["example.test/acme/absent"]}"#,
    ] {
        let served = ask(&root, "status", args).unwrap();
        assert_eq!(
            exo_json::to_string(&served),
            exo_json::to_string(&status_of(&root, args)),
            "{args}"
        );
        let text = exo_json::to_string(&served);
        assert!(
            text.len() <= exo_cli::fit::ANSWER_MAX_BYTES,
            "{args}: {}",
            text.len()
        );
        // The answer itself says that it was cut.
        assert!(
            served.get("cut").is_some() && text.contains(r#""cut":true,"#),
            "{args}: {}",
            &text[..120]
        );
        let entries = served.get("repos").and_then(Value::as_array).unwrap();
        let kept = entries.len();
        assert!(kept > 150 && kept < REFS, "{args}: {kept}");
        // The first entries, in the order of the config, each with the whole member.
        for (at, entry) in entries.iter().enumerate() {
            assert_eq!(
                entry.get("ref").and_then(Value::as_str),
                Some(format!("r{at:03}").as_str()),
                "{args}"
            );
            assert_eq!(
                entry.get("repo").and_then(Value::as_str),
                Some(ABSENT),
                "{args}"
            );
        }
        assert_eq!(
            (
                text.matches(&whole).count(),
                text.matches("\"sync_error\"").count()
            ),
            (kept, kept),
            "{args}"
        );
        // No string was shortened to make room: only the list was.
        assert_eq!(text.matches("\"cut\"").count(), 1, "{args}");
        assert_eq!(
            served.pointer("/totals/repos").and_then(Value::as_u64),
            Some(2),
            "{args}"
        );
        assert_eq!(
            served.pointer("/totals/behind").and_then(Value::as_u64),
            Some(1),
            "{args}"
        );
        sizes.push(text.len());
    }
    // What was cut was a list about to pass the cap: one entry more would not fit.
    let entry = whole.len()
        + r#"{"lag_seconds":null,"ref":"r000","repo":"example.test/acme/absent",},"#.len();
    for size in sizes {
        assert!(
            size + entry > exo_cli::fit::ANSWER_MAX_BYTES,
            "{size} {entry}"
        );
    }

    // Without the failure the same list is served whole: it is the member that fills
    // the cap.
    std::fs::remove_file(store::repo_dir(&root.dir, ABSENT).join("remote")).unwrap();
    let served = exo_json::to_string(&ask(&root, "status", r#"{}"#).unwrap());
    assert_eq!(served.matches(of_absent).count(), REFS);
    assert!(
        !served.contains("\"cut\"") && !served.contains("sync_error"),
        "{}",
        &served[..200]
    );
}

#[test]
fn sync_is_refused_while_another_process_holds_the_lease() {
    let root = testkit::root("leased");
    let config = Config::load(&root.dir).unwrap();
    let lease = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
    assert!(lease.still_held());
    assert!(
        store::Lease::try_acquire(&root.dir).unwrap().is_none(),
        "one holder at a time"
    );
    let e = sync(&root.dir, &config, &SyncOptions::default()).unwrap_err();
    // The reference's words since `exograph repo` (contract row 105), with this build's
    // lock file: a running server follows the file by itself.
    assert_eq!(
        (e.code.as_str(), e.message.as_str()),
        (
            "refused",
            "another exograph process is indexing this root (it holds index/rattle-v1/sync.lock), so nothing was synced here. If that is a running server, there is no need to: it takes up a change of exograph.toml within seconds, or after the sync it is in, and asks the remotes every 90 seconds, and the `status` tool says how far each repository is. If it is another `exograph sync`, run this again when that has ended"
        )
    );
    // The lease comes first, as in the reference: beside a holder a repository that
    // is not configured is answered with the same words.
    let unknown = SyncOptions {
        repo: Some("example.test/acme/none".to_string()),
        ..SyncOptions::default()
    };
    let beside = sync(&root.dir, &config, &unknown).unwrap_err();
    assert_eq!(
        (beside.code.as_str(), beside.message.as_str()),
        (e.code.as_str(), e.message.as_str())
    );
    drop(lease);
    let alone = sync(&root.dir, &config, &unknown).unwrap_err();
    assert_eq!(
        (alone.code.as_str(), alone.message.as_str()),
        ("not_found", "no such repository: example.test/acme/none")
    );
    assert!(sync(&root.dir, &config, &SyncOptions::default()).is_ok());
    // The index deleted from under a holder: it no longer holds the lease.
    let lease = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
    std::fs::remove_dir_all(root.dir.join("index")).unwrap();
    assert!(!lease.still_held());
}

/// `rm -rf index/` takes the lease file with it, so for a moment a server that was
/// indexing and the `sync` that rebuilds the index write the same two files. When the
/// server's index lands between the index and the stamp of the `sync`, an index that lacks
/// the latest note sits beside a stamp that describes it.
#[test]
fn an_index_beside_the_stamp_of_another_is_not_used_and_is_written_again() {
    let (root, config) = synced("pair");
    // Whether a session opened now reads the stored index, and the notes it counts.
    let opened = || {
        let mut notes = crate::notes::NotesState::new();
        notes.refresh(&root.dir, &config).unwrap();
        let status = call(
            &mut Tools::new(),
            &root,
            "status",
            r#"{"verbosity":"concise"}"#,
        )
        .unwrap();
        (
            notes.from_disk,
            status.pointer("/vault/notes").and_then(Value::as_u64),
        )
    };
    let path = store::vault_index_path(&root.dir);
    let old = std::fs::read(&path).unwrap();
    let index_with = |title: &str| {
        let note = testkit::NOTE.replace("Ledger", title);
        std::fs::write(
            root.dir.join("vaults/person/alex/decisions/second.md"),
            note,
        )
        .unwrap();
        crate::sync::sync_vault(&root.dir, &config).unwrap();
        std::fs::read(&path).unwrap()
    };
    let (other, new) = (index_with("Secund"), index_with("Second"));
    assert_eq!(opened(), (true, Some(2)));

    // What is not a whole stamp of these files names no index.
    let digest = "0".repeat(64);
    for (stored, len) in [
        (crate::notes::stored_stamp("files\n", b"index"), Some(5)),
        ("files\n".to_string(), None),
        (String::new(), None),
        ("files\nindex 12".to_string(), None),
        ("files\nindex 12\n".to_string(), None),
        (format!("files\nindex 12 {digest}"), None),
        (format!("files\nindex x {digest}\n"), None),
        (format!("files\nindex 99 0\nindex 12 {digest}\n"), None),
    ] {
        assert_eq!(
            crate::notes::stored_len(&stored, "files\n"),
            len,
            "{stored}"
        );
    }

    // The older index, and a whole one of the same length.
    assert!(other != new && other.len() == new.len() && exo_notes::codec::decode(&other).is_ok());
    for index in [&old, &other] {
        std::fs::write(&path, index).unwrap();
        assert_eq!(opened(), (false, Some(2)));
    }

    // The indexer of a server puts the pair right.
    let background = std::sync::Arc::new(crate::indexer::Background::default());
    let lease = store::Lease::try_acquire(&root.dir).unwrap();
    let remote = FakeRemote {
        answer: Ok(None),
        asked: Vec::new(),
    };
    let mut indexer =
        crate::indexer::Indexer::new(&root.dir, &config, background, lease, remote, quiet);
    indexer.tick();
    std::fs::write(&path, &old).unwrap();
    indexer.tick();
    assert_eq!(std::fs::read(&path).unwrap(), new);
    assert_eq!(opened(), (true, Some(2)));
    // A tick compares the length only.
    std::fs::write(&path, &other).unwrap();
    indexer.tick();
    assert_eq!(std::fs::read(&path).unwrap(), other);
    assert_eq!(opened(), (false, Some(2)));
}

#[test]
fn the_indexer_syncs_follows_its_mirrors_and_the_vault_and_takes_the_lease_back() {
    let root = testkit::root("indexer");
    let config = Config::load(&root.dir).unwrap();
    let background = std::sync::Arc::new(crate::indexer::Background::default());
    let lease = store::Lease::try_acquire(&root.dir).unwrap();
    let remote = FakeRemote {
        answer: Ok(None),
        asked: Vec::new(),
    };
    let mut indexer =
        crate::indexer::Indexer::new(&root.dir, &config, background.clone(), lease, remote, quiet);

    // The first tick syncs everything: the mirror and the vault are indexed, and the
    // repository without a mirror waits before it is tried again.
    indexer.tick();
    let state = store::read_state(&root.dir, TINY).unwrap();
    assert_eq!(state.heads[0].commit, root.main);
    assert!(store::vault_index_path(&root.dir).is_file());
    assert_eq!(
        indexer.backing_off(),
        vec!["example.test/acme/absent".to_string()]
    );
    assert!(store::Lease::try_acquire(&root.dir).unwrap().is_none());

    // Another program moves the mirror: the next poll indexes the new head.
    let mut git = crate::testkit::GitDir::create(&root.git.dir);
    let next = git.commit(
        &[("README.md", b"# tiny, again\n")],
        &[root.main],
        "Alex Example <alex@example.test>",
        "Again",
    );
    git.set_ref("refs/heads/main", &next);
    indexer.tick();
    assert_eq!(
        store::read_state(&root.dir, TINY).unwrap().heads[0].commit,
        root.main,
        "not before the poll is due"
    );
    indexer.poll_next_tick();
    indexer.tick();
    assert_eq!(
        store::read_state(&root.dir, TINY).unwrap().heads[0].commit,
        next
    );

    // The remote moved past the mirror: the poll records it (status: behind), and once
    // the mirror has the commit, as a fetch would leave it, the sync indexes it and the
    // remote is where the index is.
    let ahead = git.commit(
        &[("README.md", b"# tiny, ahead\n")],
        &[next],
        "Alex Example <alex@example.test>",
        "Ahead",
    );
    let feature = root.feature;
    indexer.set_lister(FakeRemote {
        answer: Ok(Some(tiny_listing(ahead, feature, "refs/heads/main"))),
        asked: Vec::new(),
    });
    indexer.poll_next_tick();
    indexer.tick();
    let seen = crate::remote::read(&root.dir, TINY);
    assert_eq!(seen.find("refs/heads/main").unwrap().remote, ahead);
    assert!(seen.find("refs/heads/main").unwrap().behind_since.is_some());
    assert_eq!(
        store::read_state(&root.dir, TINY).unwrap().heads[0].commit,
        next,
        "the mirror does not have it yet"
    );
    git.set_ref("refs/heads/main", &ahead);
    indexer.poll_next_tick();
    indexer.tick();
    assert_eq!(
        store::read_state(&root.dir, TINY).unwrap().heads[0].commit,
        ahead
    );
    indexer.poll_next_tick();
    indexer.tick();
    let main = status_of(
        &root,
        r#"{"verbosity":"concise","repo":["example.test/acme/tiny"]}"#,
    );
    assert_eq!(
        main.pointer("/repos/0/lag_seconds").and_then(Value::as_u64),
        Some(0)
    );
    let next = ahead;
    indexer.set_lister(FakeRemote {
        answer: Ok(None),
        asked: Vec::new(),
    });

    // A new note: the stored notes index follows at the next tick.
    let vault = root.dir.join("vaults/person/alex/decisions");
    std::fs::write(
        vault.join("second.md"),
        testkit::NOTE.replace("Ledger", "Second"),
    )
    .unwrap();
    indexer.tick();
    let stored = std::fs::read_to_string(store::vault_stamp_path(&root.dir)).unwrap();
    let mut stored = crate::notes::Stored::parse(&stored, &crate::notes::look(&root.dir)).unwrap();
    assert!(stored.names(&std::fs::read(store::vault_index_path(&root.dir)).unwrap()));
    assert!(
        stored
            .files
            .are_unchanged(&root.dir, &crate::notes::look(&root.dir))
    );

    // `index/` deleted: the lease is taken again on a new lock file, and everything
    // is indexed again.
    std::fs::remove_dir_all(root.dir.join("index")).unwrap();
    assert!(
        store::Lease::try_acquire(&root.dir).unwrap().is_some(),
        "nobody holds the new file yet"
    );
    indexer.tick();
    assert!(background.is_indexer());
    assert!(store::Lease::try_acquire(&root.dir).unwrap().is_none());
    assert_eq!(
        store::read_state(&root.dir, TINY).unwrap().heads[0].commit,
        next
    );

    // A process that does not hold the lease is a reader and writes nothing.
    let reader_bg = std::sync::Arc::new(crate::indexer::Background::default());
    let remote = FakeRemote {
        answer: Ok(None),
        asked: Vec::new(),
    };
    let mut reader =
        crate::indexer::Indexer::new(&root.dir, &config, reader_bg.clone(), None, remote, quiet);
    std::fs::remove_dir_all(store::repo_dir(&root.dir, TINY)).unwrap();
    reader.tick();
    assert!(!reader_bg.is_indexer());
    assert!(store::read_state(&root.dir, TINY).is_none());
}

#[test]
fn a_server_is_the_indexer_until_it_stops_and_another_then_takes_over() {
    use exo_cli::ToolSource;
    let root = testkit::root("serving");
    // URLs this build cannot fetch from, so that nothing goes to the network; a poll
    // every second.
    let config = testkit::CONFIG
        .replace(
            "https://example.test/acme/absent.git",
            "../upstream/absent.git",
        )
        .replace("https://example.test/acme/tiny.git", "../upstream/tiny.git")
        .replacen("\n[[repo]]", "\n[fetch]\npoll_seconds = 1\n\n[[repo]]", 1);
    std::fs::write(root.dir.join("exograph.toml"), config).unwrap();
    let config = Config::load(&root.dir).unwrap();
    assert_eq!(config.poll_seconds, 1);
    let first = crate::Source::new();
    assert_eq!(
        first.open(&root.dir, &config).role(),
        "reader",
        "not serving yet"
    );
    first.start_serving(&root.dir, &config, &followed(&root, &config));
    assert_eq!(first.open(&root.dir, &config).role(), "indexer");
    wait_for("the first pass", || {
        store::read_state(&root.dir, TINY).is_some()
    });

    let second = crate::Source::new();
    second.start_serving(&root.dir, &config, &followed(&root, &config));
    let session = second.open(&root.dir, &config);
    assert_eq!(session.role(), "reader");
    let answer = status_of_session(session, &root);
    assert_eq!(
        answer.pointer("/server/role").and_then(Value::as_str),
        Some("reader")
    );

    first.stop_serving();
    assert_eq!(first.open(&root.dir, &config).role(), "reader");
    wait_for("the second server takes the lease", || {
        second.open(&root.dir, &config).role() == "indexer"
    });
    let answer = status_of_session(second.open(&root.dir, &config), &root);
    assert_eq!(
        answer.pointer("/server/role").and_then(Value::as_str),
        Some("indexer")
    );
    second.stop_serving();
    assert!(
        store::Lease::try_acquire(&root.dir).unwrap().is_some(),
        "the lease is given back"
    );
}

/// The `[[repo]]` list of a server that starts on `root` with `config`.
fn followed(root: &TestRoot, config: &Config) -> std::sync::Arc<exo_cli::Follow> {
    std::sync::Arc::new(exo_cli::Follow::new(&root.dir, config))
}

/// Waits up to 20 seconds for `done`.
fn wait_for<F: Fn() -> bool>(what: &str, done: F) {
    let started = std::time::Instant::now();
    while !done() {
        assert!(
            started.elapsed() < std::time::Duration::from_secs(20),
            "{what}"
        );
        std::thread::sleep(std::time::Duration::from_millis(20));
    }
}

fn status_of_session(mut tools: Tools, root: &TestRoot) -> Value {
    call(&mut tools, root, "status", r#"{"verbosity":"concise"}"#).unwrap()
}

// ---------------------------------------------------------------------------
// Hosted commits
// ---------------------------------------------------------------------------

/// A git that notes each command it is given in `<vault>/.git/ran` and has one new
/// write-log line staged. It fails while `<vault>/.git/broken` is there.
fn noted_git(dir: &std::path::Path, args: &[&str]) -> Result<Vec<u8>, String> {
    if dir.join(".git/broken").exists() {
        return Err("git add failed (exit status: 128): no".to_string());
    }
    let path = dir.join(".git/ran");
    let mut ran = std::fs::read_to_string(&path).unwrap_or_default();
    ran.push_str(&args.join(" "));
    ran.push('\n');
    std::fs::write(&path, ran).unwrap();
    if args.contains(&"--name-only") {
        return Ok(b"a.md\0".to_vec());
    }
    if args.first() == Some(&"diff") {
        return Ok(b"+++ b/.exograph/writes/x.jsonl\n@@ -0,0 +1,2 @@\n+{\"id\":\"s.1\"}\n+not json\n-{\"id\":\"s.0\"}\n".to_vec());
    }
    Ok(Vec::new())
}

#[test]
fn the_ids_a_commit_names_are_those_of_the_log_lines_it_adds() {
    let ids = crate::commits::added_write_ids(
        "+++ b/x\n {\"id\":\"a\"}\n+{\"id\":\"b\"}\n+{\"id\":7}\n+[]\n+{\"id\":\"c\"}",
    );
    assert_eq!(ids, ["b", "c"]);
    assert_eq!(
        crate::commits::message(&[]),
        "exograph: vault changes without a write id"
    );
    assert_eq!(
        crate::commits::message(&ids[..1]),
        "exograph: 1 write\n\nExograph-Write: b\n"
    );
    assert_eq!(
        crate::commits::message(&ids),
        "exograph: 2 writes\n\nExograph-Write: b\nExograph-Write: c\n"
    );
}

#[test]
fn vaults_are_committed_by_kind_and_then_by_name() {
    let pending = crate::commits::Pending::new();
    for vault in [
        "agent/a",
        "person/b",
        "org",
        "person/a",
        "team/z",
        "no such vault",
        "org",
    ] {
        pending.mark_text(vault);
    }
    let marked: Vec<String> = pending
        .take()
        .iter()
        .map(|vault| vault.to_string())
        .collect();
    assert_eq!(marked, ["org", "team/z", "person/a", "person/b", "agent/a"]);
}

#[test]
fn hosting_commits_what_its_sessions_wrote_when_it_stops_and_then_takes_no_write() {
    let (root, config) = synced("hosting");
    let hosting = crate::commits::start(
        &root.dir,
        &config,
        Some((noted_git, std::time::SystemTime::now())),
        quiet,
    );
    let pending = hosting.pending.clone().unwrap();
    // At the start every vault is marked, whoever wrote to it.
    let marked: Vec<String> = pending
        .take()
        .iter()
        .map(|vault| vault.to_string())
        .collect();
    assert_eq!(marked, ["person/alex"]);

    let write = |note: &str| {
        format!(
            r#"{{"note":"{note}","title":"{note}","observations":[{{"category":"fact","text":"x","provenance":"stated","unsourced":"the test"}}]}}"#
        )
    };
    let mut tools = Tools::new().hosted(&hosting);
    call(&mut tools, &root, "status", r#"{"verbosity":"concise"}"#).unwrap();
    assert!(pending.take().is_empty(), "only a write marks a vault");
    call(&mut tools, &root, "note_append", &write("one.md")).unwrap();
    let git = root.dir.join("vaults/person/alex/.git");
    std::fs::create_dir_all(&git).unwrap();

    hosting.stop(std::time::Duration::from_secs(1));
    let ran = std::fs::read_to_string(git.join("ran")).unwrap();
    let ran: Vec<&str> = ran.lines().collect();
    assert_eq!(ran.len(), 7, "{ran:?}");
    assert!(
        ran[0].starts_with("add -A -- . :(exclude,glob)**/.*."),
        "{ran:?}"
    );
    assert_eq!(ran[1], "diff --cached --name-only -z");
    assert_eq!(
        ran[2],
        "diff --cached --no-ext-diff --no-textconv --no-color --unified=0 -- .exograph/writes"
    );
    assert_eq!(
        ran[3..],
        [
            "-c user.name=exograph -c user.email=exograph@localhost -c commit.gpgsign=false commit -q --no-verify -m exograph: 1 write",
            "",
            "Exograph-Write: s.1",
            "",
        ]
    );

    // Every session of the server is stopped from writing, one that is open included.
    for tools in [&mut tools, &mut Tools::new().hosted(&hosting)] {
        let refused = call(tools, &root, "note_append", &write("two.md")).unwrap_err();
        assert_eq!(refused.code, "internal");
        assert!(
            refused
                .message
                .contains("the server is closing, so the write was not made"),
            "{}",
            refused.message
        );
    }
    assert!(!root.dir.join("vaults/person/alex/two.md").exists());
}

#[test]
fn failed_commits_are_counted_for_the_vaults_a_caller_reads() {
    let (root, config) = synced("failed-commits");
    let git = root.dir.join("vaults/person/alex/.git");
    std::fs::create_dir_all(&git).unwrap();
    std::fs::write(git.join("broken"), "").unwrap();
    let hosting = crate::commits::start(
        &root.dir,
        &config,
        Some((noted_git, std::time::SystemTime::now())),
        quiet,
    );
    let pending = hosting.pending.clone().unwrap();
    let write_config = config.write_config();
    let opened =
        exo_write::store::Root::open(&root.dir, &write_config, &hosting.root_state).unwrap();
    let failed = |who: &str| {
        let caller = exo_access::caller_from_flags(&config.org, who, None).unwrap();
        let args = object(r#"{"verbosity":"concise"}"#);
        let mut tools = Tools::new().hosted(&hosting);
        let status = tools
            .run(
                "status",
                &args,
                &args,
                Some(&caller),
                None,
                &root.dir,
                &config,
            )
            .unwrap()
            .unwrap();
        status
            .pointer("/vault/failed_commits")
            .and_then(Value::as_u64)
    };
    assert_eq!(failed("person:alex"), None);
    for tick in 1..=2 {
        crate::commits::commit_pending(noted_git, &opened, &pending, quiet);
        assert_eq!(failed("person:alex"), Some(tick));
    }
    assert_eq!(
        failed("person:blake"),
        None,
        "Blake does not read the vault"
    );
    std::fs::remove_file(git.join("broken")).unwrap();
    crate::commits::commit_pending(noted_git, &opened, &pending, quiet);
    assert_eq!(failed("person:alex"), None);
    hosting.stop(std::time::Duration::from_secs(1));
}

#[test]
fn a_git_lock_older_than_the_server_is_removed_at_start_and_a_newer_one_stays() {
    let (root, config) = synced("stale-lock");
    let git = root.dir.join("vaults/person/alex/.git");
    std::fs::create_dir_all(&git).unwrap();
    let lock = git.join("index.lock");
    std::fs::write(&lock, "").unwrap();
    let made = std::fs::metadata(&lock).unwrap().modified().unwrap();
    let write_config = config.write_config();
    let state = exo_write::store::RootState::new();
    let opened = exo_write::store::Root::open(&root.dir, &write_config, &state).unwrap();
    let five = std::time::Duration::from_secs(5);
    assert!(crate::commits::remove_stale_index_locks(&opened, made - five, quiet).is_empty());
    assert!(lock.exists());
    assert_eq!(
        crate::commits::remove_stale_index_locks(&opened, made + five, quiet).len(),
        1
    );
    assert!(!lock.exists());
}

/// Without a git nothing is committed, and the end of writing is the same.
#[test]
fn hosting_without_a_git_commits_nothing() {
    let (root, config) = synced("no-git");
    let hosting = crate::commits::start(&root.dir, &config, None, quiet);
    assert!(hosting.pending.is_none());
    hosting.stop(std::time::Duration::from_secs(1));
    let mut tools = Tools::new().hosted(&hosting);
    let refused = call(&mut tools, &root, "note_append", r#"{"note":"a.md","title":"A","observations":[{"category":"fact","text":"x","provenance":"stated","unsourced":"the test"}]}"#).unwrap_err();
    assert!(
        refused.message.contains("the server is closing"),
        "{}",
        refused.message
    );
}

/// A request that outlasts the stop may open its session after it.
#[test]
fn a_session_opened_after_the_end_of_hosting_cannot_write() {
    use exo_cli::ToolSource;
    let (root, config) = synced("late-session");
    let source = crate::Source::new().with_vault_git(noted_git);
    source.start_hosting(&root.dir, &config);
    source.stop_hosting();
    let mut tools = source.open(&root.dir, &config);
    let refused = call(&mut tools, &root, "note_append", r#"{"note":"a.md","title":"A","observations":[{"category":"fact","text":"x","provenance":"stated","unsourced":"the test"}]}"#).unwrap_err();
    assert!(
        refused.message.contains("the server is closing"),
        "{}",
        refused.message
    );
}

/// Over stdio nothing is hosted; the sessions of a source share its gate all the same.
#[test]
fn a_source_ends_the_writes_of_the_sessions_it_opened() {
    use exo_cli::ToolSource;
    let (root, config) = synced("end-writes");
    let source = crate::Source::new();
    let mut tools = source.open(&root.dir, &config);
    source.end_writes(&root.dir, &config);
    let refused = call(&mut tools, &root, "note_append", r#"{"note":"a.md","title":"A","observations":[{"category":"fact","text":"x","provenance":"stated","unsourced":"the test"}]}"#).unwrap_err();
    assert!(
        refused.message.contains("the server is closing"),
        "{}",
        refused.message
    );
}

mod demo;
mod follow;
mod same_stamp;
