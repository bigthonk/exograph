//! A running server follows the `[[repo]]` tables of `exograph.toml` (issue #329): the
//! reference's tests of `Indexer::follow_config` and `sync_changed` (`src/mcp/server.rs`),
//! of `remove_unlisted_shards`, of the moved URL in `status` and of
//! `tracked_ref_reaching`, over this build's index.

use std::sync::Arc;

use exo_config::Config;
use exo_json::Value;

use super::{FakeRemote, call, object, quiet, status_of, text, two_repositories};
use crate::indexer::{Background, Indexer};
use crate::testkit::{self, TINY, TestRoot};
use crate::{Tools, remote, store, sync};

const HEAD: &str = "schema       = 2\norganisation = \"alex\"\n\n[people.alex]\n";
const APP: &str = "example.test/acme/app";
const ABSENT: &str = "example.test/acme/absent";

/// A `[[repo]]` table of `example.test/acme/<name>`.
fn table(name: &str, refs: &str) -> String {
    format!(
        "\n[[repo]]\nurl = \"https://example.test/acme/{name}.git\"\nid = \"example.test/acme/{name}\"\nrefs = {refs}\n"
    )
}

fn write_config(root: &TestRoot, text: &str) {
    std::fs::write(root.dir.join("exograph.toml"), text).unwrap();
}

/// How many heads the index of a repository has; 0 when there is none.
fn heads(root: &TestRoot, id: &str) -> usize {
    store::read_state(&root.dir, id).map_or(0, |state| state.heads.len())
}

fn local() -> FakeRemote {
    FakeRemote {
        answer: Ok(None),
        asked: Vec::new(),
    }
}

/// An indexer of a server that started on `root` with `config`, and the list it shares
/// with that server's sessions.
fn indexer_of(
    root: &TestRoot,
    config: &Config,
    lease: Option<store::Lease>,
) -> (Indexer<FakeRemote>, Arc<Background>, Arc<exo_cli::Follow>) {
    let background = Arc::new(Background::default());
    let follow = Arc::new(exo_cli::Follow::new(&root.dir, config));
    let indexer = Indexer::new(&root.dir, config, background.clone(), lease, local(), quiet)
        .following(follow.clone());
    (indexer, background, follow)
}

/// One call as person:alex in a session of the server that follows `follow`.
fn ask_following(
    root: &TestRoot,
    config: &Config,
    follow: &Arc<exo_cli::Follow>,
    tool: &str,
    args: &str,
) -> Result<Value, exo_mcp::ToolError> {
    let caller = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
    let catalog = Arc::new(exo_mcp::Catalog::contract().unwrap());
    let mut tools = exo_cli::SessionTools::new(catalog, &root.dir, config.clone(), Tools::new())
        .following(follow.clone(), true);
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

/// The next tick of the lease holder syncs what the config added or changed and drops
/// what it no longer lists, without a poll being due.
#[test]
fn a_tick_catches_up_with_the_repositories_of_the_config() {
    let (root, _tiny) = two_repositories("follow-tick");
    let one = table("tiny", "[\"HEAD\"]");
    write_config(&root, &format!("{HEAD}{one}"));
    let config = Config::load(&root.dir).unwrap();
    let lease = store::Lease::try_acquire(&root.dir).unwrap();
    let (mut indexer, background, follow) = indexer_of(&root, &config, lease);
    indexer.tick();
    assert!(background.is_indexer());
    assert_eq!(indexer.owed(), (false, 0, false));
    assert_eq!((heads(&root, TINY), heads(&root, APP)), (1, 0));

    // A repository is added, and the other one tracks one more ref.
    let more = table("tiny", "[\"feature\", \"HEAD\"]");
    let second = table("app", "[\"HEAD\"]");
    write_config(&root, &format!("{HEAD}{more}{second}"));
    indexer.tick();
    assert_eq!((heads(&root, TINY), heads(&root, APP)), (2, 1));
    assert_eq!(indexer.owed(), (false, 0, false));

    // A bad file changes nothing, and a session of the process says why.
    write_config(&root, &format!("{HEAD}{more}[[repo]]\n"));
    indexer.tick();
    assert_eq!((heads(&root, TINY), heads(&root, APP)), (2, 1));
    let status = ask_following(&root, &config, &follow, "status", "{}").unwrap();
    assert_eq!(
        status.pointer("/totals/repos").and_then(Value::as_u64),
        Some(2)
    );
    let why = text(&status, "/server/config_error");
    assert!(why.starts_with("config: ") && !why.contains('\n'), "{why}");

    // One is removed: its index goes at this tick, and its mirror stays.
    write_config(&root, &format!("{HEAD}{more}"));
    indexer.tick();
    assert_eq!((heads(&root, TINY), heads(&root, APP)), (2, 0));
    assert!(!store::repo_dir(&root.dir, APP).exists());
    assert!(
        store::mirror_path(&root.dir, APP).is_dir(),
        "a mirror stays"
    );
    assert_eq!(indexer.owed(), (false, 0, false));
    let status = ask_following(&root, &config, &follow, "status", "{}").unwrap();
    assert!(status.pointer("/server/config_error").is_none());

    // One that cannot be synced is listed: it fails and waits. With another URL it is
    // another remote, and with other refs the same one is asked for something else:
    // both are tried at that tick, and only the new entry has failed.
    write_config(
        &root,
        &format!("{HEAD}{more}{}", table("absent", "[\"HEAD\"]")),
    );
    indexer.tick();
    assert_eq!(indexer.backing_off(), vec![ABSENT.to_string()]);
    assert_eq!(indexer.failures(ABSENT), 1);
    let elsewhere = table("absent", "[\"HEAD\"]").replace("absent.git", "elsewhere.git");
    write_config(&root, &format!("{HEAD}{more}{elsewhere}"));
    indexer.tick();
    assert_eq!(indexer.failures(ABSENT), 1, "only the new entry failed");
    write_config(
        &root,
        &format!(
            "{HEAD}{more}{}",
            elsewhere.replace("[\"HEAD\"]", "[\"HEAD\", \"dev\"]")
        ),
    );
    indexer.tick();
    assert_eq!(
        indexer.failures(ABSENT),
        1,
        "asked at once, and counted from there"
    );
    indexer.tick();
    assert_eq!(indexer.failures(ABSENT), 1, "then it waits like any other");
    assert_eq!(indexer.owed(), (false, 0, false));

    // One is removed when its index cannot be deleted. A full pass is owed then, at the
    // pace of the poll, unless the list changes again.
    write_config(&root, &format!("{HEAD}{more}{second}"));
    indexer.tick();
    assert_eq!(heads(&root, APP), 1);
    let app = store::repo_dir(&root.dir, APP);
    if !read_only(&app, true) {
        // Whoever runs this may delete from any directory.
        return;
    }
    write_config(&root, &format!("{HEAD}{more}"));
    indexer.tick();
    assert_eq!(heads(&root, APP), 1);
    assert_eq!(indexer.owed(), (true, 0, false));
    read_only(&app, false);
    indexer.tick();
    assert_eq!(heads(&root, APP), 1, "waits for the poll");
    indexer.poll_next_tick();
    indexer.tick();
    assert!(!app.exists());
    assert_eq!(indexer.owed(), (false, 0, false));
    // Unless the config changed too: that does not wait.
    write_config(&root, &format!("{HEAD}{more}{second}"));
    indexer.tick();
    read_only(&app, true);
    write_config(&root, &format!("{HEAD}{more}"));
    indexer.tick();
    assert_eq!(indexer.owed(), (true, 0, false));
    read_only(&app, false);
    write_config(&root, &format!("{HEAD}{one}"));
    indexer.tick();
    assert!(!app.exists());
    assert_eq!(heads(&root, TINY), 1);
    assert_eq!(indexer.owed(), (false, 0, false));
}

/// Takes from `dir`, or gives back, the right to delete what it holds. False when
/// that right cannot be taken from whoever runs the test.
fn read_only(dir: &std::path::Path, on: bool) -> bool {
    use std::os::unix::fs::PermissionsExt as _;
    let mode = if on { 0o500 } else { 0o700 };
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(mode)).unwrap();
    if !on {
        return true;
    }
    let probe = dir.join("probe");
    if std::fs::write(&probe, "").is_ok() {
        let _ = std::fs::remove_file(&probe);
        std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        return false;
    }
    true
}

/// A process may not have seen the last good list when the file goes bad. With the
/// lease, whether it had it from the start or takes it over, it does not index, and
/// delete what its own list lacks, before it has read the file.
#[test]
fn a_holder_that_cannot_read_the_config_deletes_nothing() {
    let (root, _tiny) = two_repositories("follow-holder");
    let older = format!("{HEAD}{}", table("tiny", "[\"HEAD\"]"));
    // The holder before saw one repository more, and one more ref.
    let newer = format!(
        "{HEAD}{}{}",
        table("tiny", "[\"HEAD\", \"feature\"]"),
        table("app", "[\"HEAD\"]")
    );
    let index_by_a_newer_list = || {
        write_config(&root, &newer);
        let config = Config::load(&root.dir).unwrap();
        sync::sync(&root.dir, &config, &sync::SyncOptions::default()).unwrap();
        write_config(&root, &format!("{newer}[[repo]]\n"));
    };
    for from_the_start in [true, false] {
        write_config(&root, &older);
        let old = Config::load(&root.dir).unwrap();
        let (mut indexer, background, follow) = if from_the_start {
            index_by_a_newer_list();
            indexer_of(&root, &old, store::Lease::try_acquire(&root.dir).unwrap())
        } else {
            let held = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
            let mut reader = indexer_of(&root, &old, None);
            reader.0.tick();
            drop(held);
            // After this process looked at the file, and before it has the lease.
            index_by_a_newer_list();
            reader
        };
        assert_eq!(indexer.has_lease(), from_the_start);
        for _ in 0..5 {
            indexer.tick();
            // It leaves the lease to a process that can read the file.
            assert!(!indexer.has_lease() && !background.is_indexer());
            assert!(indexer.owed().0, "no pass was made");
            assert_eq!((heads(&root, TINY), heads(&root, APP)), (2, 1));
        }
        assert!(
            store::Lease::try_acquire(&root.dir).unwrap().is_some(),
            "the lease is free"
        );
        // Its sessions serve what it knows, and say that the file is not in force.
        let status = ask_following(&root, &old, &follow, "status", "{}").unwrap();
        assert_eq!(
            status.pointer("/totals/repos").and_then(Value::as_u64),
            Some(1)
        );
        assert_eq!(text(&status, "/server/role"), "reader");
        assert!(text(&status, "/server/config_error").starts_with("config: "));

        // An editor saves the file, and what this process knew is all of it so far.
        write_config(&root, &older);
        let list = indexer.confirm_first().unwrap();
        write_config(&root, &newer);
        assert!(!indexer.confirm_second(&list));
        // As at a start: the config was read before there was a lease, and the file
        // holds that older list again only by the second look.
        let (mut starting, _, _) = indexer_of(&root, &old, None);
        let list = starting.confirm_first().unwrap();
        assert_eq!(list.len(), 2, "the file's, not the one it started with");
        write_config(&root, &older);
        assert!(!starting.confirm_second(&list));

        write_config(&root, &newer);
        assert_eq!((heads(&root, TINY), heads(&root, APP)), (2, 1));
        indexer.tick();
        assert!(indexer.has_lease() && background.is_indexer());
        assert_eq!(indexer.owed(), (false, 0, false));
        assert_eq!((heads(&root, TINY), heads(&root, APP)), (2, 1));
    }
}

/// A process without the lease keeps no list of what to catch up with.
#[test]
fn a_reader_follows_the_config_and_leaves_the_work_to_the_lease_holder() {
    let (root, _tiny) = two_repositories("follow-reader");
    let before = format!("{HEAD}{}", table("tiny", "[\"HEAD\"]"));
    write_config(&root, &before);
    let config = Config::load(&root.dir).unwrap();
    let _holder = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
    let (mut indexer, background, follow) = indexer_of(&root, &config, None);
    write_config(&root, &format!("{before}{}", table("app", "[\"HEAD\"]")));
    indexer.tick();
    assert!(!indexer.has_lease() && !background.is_indexer());
    assert_eq!(indexer.owed(), (true, 0, false));
    assert_eq!(heads(&root, APP), 0, "a reader writes nothing");
    // Its sessions know the repository before anything of it is indexed.
    let status = ask_following(
        &root,
        &config,
        &follow,
        "status",
        r#"{"repo":["example.test/acme/app"]}"#,
    )
    .unwrap();
    assert_eq!(text(&status, "/repos/0/repo"), APP);
    assert_eq!(
        status.pointer("/totals/repos").and_then(Value::as_u64),
        Some(2)
    );
    let e = ask_following(
        &root,
        &config,
        &follow,
        "search",
        r#"{"query":"a","repo":["example.test/acme/app"],"scope":["code"]}"#,
    )
    .unwrap_err();
    assert_eq!(e.code, "not_indexed", "{}", e.message);
    // And no longer know one that went, though its index is still there.
    write_config(&root, &format!("{HEAD}{}", table("app", "[\"HEAD\"]")));
    sync::sync_one(
        &root.dir,
        &config,
        &_holder,
        config.repo(TINY).unwrap(),
        None,
    );
    assert_eq!(heads(&root, TINY), 1);
    let e = ask_following(
        &root,
        &config,
        &follow,
        "status",
        r#"{"repo":["example.test/acme/tiny"]}"#,
    )
    .unwrap_err();
    assert_eq!(
        (e.code.as_str(), e.message.as_str()),
        ("not_found", "no such repository: example.test/acme/tiny")
    );
    indexer.tick();
    assert_eq!(indexer.owed(), (true, 0, false));
    assert_eq!(heads(&root, TINY), 1, "the holder deletes it, not a reader");
}

/// A session that had a repository open drops it when the config stops listing it,
/// and opens it anew when it is listed again.
#[test]
fn a_session_closes_the_repositories_the_config_stopped_listing() {
    let (root, _tiny) = two_repositories("follow-views");
    let both = format!(
        "{HEAD}{}{}",
        table("tiny", "[\"HEAD\"]"),
        table("app", "[\"HEAD\"]")
    );
    write_config(&root, &both);
    let config = Config::load(&root.dir).unwrap();
    sync::sync(&root.dir, &config, &sync::SyncOptions::default()).unwrap();
    let mut tools = Tools::new();
    let symbols =
        r#"{"query":"load","scope":["code"],"mode":"words","verbosity":"concise","limit":10}"#;
    let found = call(&mut tools, &root, "search", symbols).unwrap();
    assert!(
        exo_json::to_string(&found).contains("src/client.py"),
        "{}",
        exo_json::to_string(&found)
    );
    assert_eq!(tools.open_repos(), 2);

    write_config(&root, &format!("{HEAD}{}", table("tiny", "[\"HEAD\"]")));
    let found = call(&mut tools, &root, "search", symbols).unwrap();
    assert!(!exo_json::to_string(&found).contains("src/client.py"));
    assert_eq!(tools.open_repos(), 1, "closed, so that its files can go");
    let named = symbols.replacen('{', r#"{"repo":["example.test/acme/app"],"#, 1);
    let e = call(&mut tools, &root, "search", &named).unwrap_err();
    assert_eq!(
        (e.code.as_str(), e.message.as_str()),
        ("not_found", "no such repository: example.test/acme/app")
    );

    write_config(&root, &both);
    let found = call(&mut tools, &root, "search", symbols).unwrap();
    assert!(exo_json::to_string(&found).contains("src/client.py"));
}

/// `sync` deletes the index of what the config no longer lists, and nothing else.
#[test]
fn the_index_of_an_unlisted_repository_is_removed_and_nothing_else() {
    let (root, _tiny) = two_repositories("follow-remove");
    let both = format!(
        "{HEAD}{}{}",
        table("tiny", "[\"HEAD\"]"),
        table("app", "[\"HEAD\"]")
    );
    write_config(&root, &both);
    let config = Config::load(&root.dir).unwrap();
    sync::sync(&root.dir, &config, &sync::SyncOptions::default()).unwrap();
    let repos = store::index_dir(&root.dir).join("repos");
    let (tiny, app) = (
        store::repo_dir(&root.dir, TINY),
        store::repo_dir(&root.dir, APP),
    );
    // Files that are nobody's index: beside the repositories, and in one's directory.
    std::fs::write(repos.join("example.test/kept"), "x").unwrap();
    std::fs::write(app.join("notes.txt"), "x").unwrap();
    // The index of a repository whose id begins with another's, in that one's directory.
    let nested = app.join("deeper");
    std::fs::create_dir_all(nested.join("refs/0123")).unwrap();
    std::fs::write(nested.join("state"), "x").unwrap();
    std::fs::write(nested.join("state.77.tmp"), "x").unwrap();
    // A link is not followed: what it names is outside the index.
    let outside = root.dir.join("outside");
    std::fs::create_dir_all(outside.join("refs")).unwrap();
    std::fs::write(outside.join("state"), "x").unwrap();
    std::os::unix::fs::symlink(&outside, repos.join("example.test/linked")).unwrap();
    let before = super::modes_under(&tiny);

    let lease = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
    assert_eq!(
        sync::remove_unlisted(&root.dir, &config, &lease).unwrap(),
        1,
        "the nested one"
    );
    assert!(!nested.exists() && app.join("state").is_file());
    let only_tiny = Config::parse(&format!("{HEAD}{}", table("tiny", "[\"HEAD\"]"))).unwrap();
    assert_eq!(
        sync::remove_unlisted(&root.dir, &only_tiny, &lease).unwrap(),
        1
    );
    assert_eq!(
        std::fs::read_dir(&app).unwrap().count(),
        1,
        "only the file that is not of the index"
    );
    assert!(app.join("notes.txt").is_file() && repos.join("example.test/kept").is_file());
    assert!(outside.join("state").is_file() && outside.join("refs").is_dir());
    assert_eq!(
        super::modes_under(&tiny),
        before,
        "a listed repository is left whole"
    );
    assert_eq!(
        sync::remove_unlisted(&root.dir, &only_tiny, &lease).unwrap(),
        0
    );
    assert!(
        store::mirror_path(&root.dir, APP).is_dir(),
        "a mirror stays"
    );

    // A run of `sync` does it too, and removes the directories left empty.
    std::fs::remove_file(app.join("notes.txt")).unwrap();
    drop(lease);
    sync::sync(&root.dir, &only_tiny, &sync::SyncOptions::default()).unwrap();
    assert!(!app.exists());
    let none = Config::parse(HEAD).unwrap();
    sync::sync(&root.dir, &none, &sync::SyncOptions::default()).unwrap();
    assert!(!tiny.exists() && !repos.join("example.test/acme").exists());
    assert!(repos.join("example.test/kept").is_file());

    // After `index/` was deleted, what is there is another holder's: whoever had the
    // lease before deletes none of it.
    sync::sync(&root.dir, &config, &sync::SyncOptions::default()).unwrap();
    let lost = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
    std::fs::remove_dir_all(root.dir.join("index")).unwrap();
    sync::sync(&root.dir, &config, &sync::SyncOptions::default()).unwrap();
    let e = sync::remove_unlisted(&root.dir, &none, &lost).unwrap_err();
    assert_eq!(
        e.message,
        "internal: index/ was deleted during the pass, and the lease with it"
    );
    assert_eq!((heads(&root, TINY), heads(&root, APP)), (1, 1));
}

/// When the URL of an id changes, the index of the old URL is served until the sync of
/// the new one is done; `status` shows nothing of the remote before and counts the
/// repository as behind.
#[test]
fn a_repository_whose_url_changed_is_behind_until_it_is_synced() {
    let (root, config) = super::synced("follow-moved");
    const URL: &str = "https://example.test/acme/tiny.git";
    let lease = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
    assert_eq!(
        remote::read_source(&root.dir, TINY),
        Some(remote::url_mark(URL))
    );
    let mut lister = FakeRemote {
        answer: Ok(Some(super::tiny_listing(
            root.main,
            root.feature,
            "refs/heads/main",
        ))),
        asked: Vec::new(),
    };
    let polled = remote::poll(&root.dir, &config, &lease, &[], &mut lister);
    assert!(!polled.behind.contains(&TINY.to_string()));
    let named = r#"{"verbosity":"detailed","repo":["example.test/acme/tiny"]}"#;
    // (One of the two repositories has no mirror, and is behind throughout.)
    let before = status_of(&root, named);
    assert_eq!(
        before
            .pointer("/repos/0/lag_seconds")
            .and_then(Value::as_u64),
        Some(0)
    );
    assert_eq!(
        before.pointer("/totals/behind").and_then(Value::as_u64),
        Some(1)
    );
    assert_eq!(text(&before, "/repos/0/remote"), root.main.to_hex());

    // Another way to the repository: the code stays, the remote is unknown.
    let moved = testkit::CONFIG.replace(URL, "https://example.test/acme/tiny-moved.git");
    write_config(&root, &moved);
    let config = Config::load(&root.dir).unwrap();
    assert!(remote::moved(&root.dir, config.repo(TINY).unwrap()));
    let now = status_of(&root, named);
    assert_eq!(text(&now, "/repos/0/indexed"), root.main.to_hex());
    assert_eq!(now.pointer("/repos/0/lag_seconds"), Some(&Value::Null));
    assert!(
        now.pointer("/repos/0/remote").is_none() && now.pointer("/repos/0/checked_at").is_none()
    );
    assert_eq!(
        now.pointer("/totals/behind").and_then(Value::as_u64),
        Some(2)
    );
    let mut tools = Tools::new();
    let read = call(
        &mut tools,
        &root,
        "read",
        r#"{"repo":"example.test/acme/tiny","path":"src/lib.rs","verbosity":"concise"}"#,
    );
    assert!(read.is_ok(), "the index of the old URL is served");

    // A poll does not ask the new remote for the old one's refs: the sync comes first.
    lister.asked.clear();
    let polled = remote::poll(&root.dir, &config, &lease, &[], &mut lister);
    assert!(
        polled.behind.contains(&TINY.to_string()) && lister.asked.is_empty(),
        "{:?}",
        lister.asked
    );
    assert!(remote::moved(&root.dir, config.repo(TINY).unwrap()));

    // A sync of the new URL that fails keeps the repository behind, by its own failure.
    let failed = sync::RepoSync {
        repo_id: TINY.to_string(),
        error: Some("git: no route".to_string()),
        ..Default::default()
    };
    remote::record_sync(
        &root.dir,
        &config.repo(TINY).unwrap().url,
        &failed,
        store::now_unix(),
    );
    assert!(!remote::moved(&root.dir, config.repo(TINY).unwrap()));
    let state = remote::read(&root.dir, TINY);
    assert!(
        state.refs.is_empty(),
        "what was known was of the other remote"
    );
    assert_eq!(state.error.map(|e| e.1), Some("git: no route".to_string()));
    let now = status_of(&root, named);
    assert_eq!(
        now.pointer("/totals/behind").and_then(Value::as_u64),
        Some(2)
    );

    // One that works is where the index is.
    let done = sync::sync_one(&root.dir, &config, &lease, config.repo(TINY).unwrap(), None);
    assert!(done.error.is_none(), "{:?}", done.error);
    assert!(!remote::moved(&root.dir, config.repo(TINY).unwrap()));
    let polled = remote::poll(&root.dir, &config, &lease, &[], &mut lister);
    assert!(!polled.behind.contains(&TINY.to_string()));
    let now = status_of(&root, named);
    assert_eq!(
        now.pointer("/totals/behind").and_then(Value::as_u64),
        Some(1)
    );
    assert_eq!(
        now.pointer("/repos/0/lag_seconds").and_then(Value::as_u64),
        Some(0)
    );

    // An index that an earlier build made records no URL, and is not taken for moved.
    std::fs::remove_file(store::repo_dir(&root.dir, TINY).join("source")).unwrap();
    assert!(!remote::moved(&root.dir, config.repo(TINY).unwrap()));
    std::fs::write(
        store::repo_dir(&root.dir, TINY).join("source"),
        "not a mark\n",
    )
    .unwrap();
    assert!(!remote::moved(&root.dir, config.repo(TINY).unwrap()));
}

/// A view that was open while a sync put another branch in the place of its own does
/// not say that a commit of the new one is on the old one.
#[test]
fn a_commit_that_came_after_the_view_is_not_on_its_ref() {
    let mut root = testkit::root("follow-view");
    let alex = "Alex Example <alex@example.test>";
    let other = root.git.commit(&[("d.txt", b"d\n")], &[], alex, "Add d");
    root.git.set_ref("refs/heads/dev", &other);
    let main_only = format!("{HEAD}{}", table("tiny", "[\"main\"]"));
    write_config(&root, &main_only);
    let config = Config::load(&root.dir).unwrap();
    sync::sync(&root.dir, &config, &sync::SyncOptions::default()).unwrap();
    let mut view = store::RepoView::open(&root.dir, &config, TINY).unwrap();
    let (first, main) = (root.first, root.main);
    let mut reaching =
        |commit: &exo_git::Oid| crate::support::tracked_ref_reaching(&mut view, 0, commit).unwrap();
    assert_eq!(reaching(&first), Some(0));
    assert_eq!(reaching(&other), None);

    // Meanwhile its branch moves to where the new one is not, and the config tracks
    // the other one.
    let elsewhere = root.git.commit(&[("e.txt", b"e\n")], &[], alex, "Add e");
    root.git.set_ref("refs/heads/main", &elsewhere);
    write_config(&root, &format!("{HEAD}{}", table("tiny", "[\"dev\"]")));
    let config = Config::load(&root.dir).unwrap();
    sync::sync(&root.dir, &config, &sync::SyncOptions::default()).unwrap();
    assert_eq!(
        store::read_state(&root.dir, TINY).unwrap().heads[0].commit,
        other
    );
    assert_eq!(reaching(&elsewhere), None);
    assert_eq!(reaching(&other), None);
    // Its own are, though the index has them no more.
    assert_eq!(reaching(&first), Some(0));
    assert_eq!(reaching(&main), Some(0));
}

/// `status` says why the file on disk is not in force. A failure of the index says it
/// in its message, where the answer that would carry `config_error` is missing.
#[test]
fn status_says_that_the_config_is_not_in_force() {
    let (root, config) = super::synced("follow-note");
    let caller = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
    let args = object(r#"{"verbosity":"concise"}"#);
    let mut tools = Tools::new();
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
    assert!(status.pointer("/server/config_error").is_none());
    let why = "config: exograph.toml: TOML parse error at line 3, column 1";
    tools.refused_config(Some(why));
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
    assert_eq!(text(&status, "/server/config_error"), why);
    // Another tool's answer has no place for it.
    let map = tools
        .run(
            "map",
            &object("{}"),
            &object("{}"),
            Some(&caller),
            None,
            &root.dir,
            &config,
        )
        .unwrap()
        .unwrap();
    assert!(!exo_json::to_string(&map).contains("config_error"));
    tools.refused_config(None);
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
    assert!(status.pointer("/server/config_error").is_none());

    let note = format!("the config is not in force: {why}");
    for code in ["not_indexed", "internal"] {
        let e = crate::status::with_note(
            exo_mcp::ToolError::new(code, "internal: read the vaults: Io"),
            &note,
        );
        assert_eq!(e.code, code);
        assert_eq!(
            e.message,
            format!("internal: read the vaults: Io; the config is not in force: {why}")
        );
    }
    // Any other error is as it was.
    let e = crate::status::with_note(
        exo_mcp::ToolError::new("not_found", "no such repository: x"),
        &note,
    );
    assert_eq!(
        (e.code.as_str(), e.message.as_str()),
        ("not_found", "no such repository: x")
    );
    tools.refused_config(Some(why));
    let unknown = object(r#"{"verbosity":"concise","repo":["example.test/acme/none"]}"#);
    let e = tools
        .run(
            "status",
            &unknown,
            &unknown,
            Some(&caller),
            None,
            &root.dir,
            &config,
        )
        .unwrap()
        .unwrap_err();
    assert_eq!(
        (e.code.as_str(), e.message.as_str()),
        ("not_found", "no such repository: example.test/acme/none")
    );
}
