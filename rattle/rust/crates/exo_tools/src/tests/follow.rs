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
    let indexer = Indexer::sharing(
        &root.dir,
        config,
        background.clone(),
        lease,
        local(),
        quiet,
        follow.clone(),
    );
    (indexer, background, follow)
}

/// One call as person:alex in a session of the server that follows `follow` and whose
/// indexer reports to `background`.
fn ask_following(
    root: &TestRoot,
    config: &Config,
    (follow, background): (&Arc<exo_cli::Follow>, &Arc<Background>),
    tool: &str,
    args: &str,
) -> Result<Value, exo_mcp::ToolError> {
    let caller = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
    let catalog = Arc::new(exo_mcp::Catalog::contract().unwrap());
    let set = Tools::serving(Some(background.clone()));
    let mut tools = exo_cli::SessionTools::new(catalog, &root.dir, config.clone(), set)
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
    let status = ask_following(&root, &config, (&follow, &background), "status", "{}").unwrap();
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
    let status = ask_following(&root, &config, (&follow, &background), "status", "{}").unwrap();
    assert!(status.pointer("/server/config_error").is_none());
    assert_eq!(text(&status, "/server/role"), "indexer");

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
    // The sync that failed wrote down which URL it was of.
    let of_url = |name: &str| {
        Some(remote::url_mark(&format!(
            "https://example.test/acme/{name}.git"
        )))
    };
    assert_eq!(remote::read(&root.dir, ABSENT).source, of_url("absent"));
    let elsewhere = table("absent", "[\"HEAD\"]").replace("absent.git", "elsewhere.git");
    write_config(&root, &format!("{HEAD}{more}{elsewhere}"));
    indexer.tick();
    assert_eq!(indexer.failures(ABSENT), 1, "only the new entry failed");
    assert_eq!(
        remote::read(&root.dir, ABSENT).source,
        of_url("elsewhere"),
        "the new URL was tried at that tick"
    );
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
    // Its mirror comes to be there while it waits: no tick looks. An edit of its refs
    // alone has it tried at that tick, and it is indexed.
    let mut absent = testkit::GitDir::create(&store::mirror_path(&root.dir, ABSENT));
    let alex = "Alex Example <alex@example.test>";
    let first = absent.commit(&[("there.txt", b"there\n")], &[], alex, "There");
    absent.set_ref("refs/heads/main", &first);
    indexer.tick();
    assert_eq!(
        (heads(&root, ABSENT), indexer.failures(ABSENT)),
        (0, 1),
        "it waits"
    );
    write_config(&root, &format!("{HEAD}{more}{elsewhere}"));
    indexer.tick();
    assert_eq!(
        (heads(&root, ABSENT), indexer.failures(ABSENT)),
        (1, 0),
        "tried at the tick of the edit"
    );
    assert!(indexer.backing_off().is_empty());
    assert_eq!(indexer.owed(), (false, 0, false));

    // One is removed when its index cannot be deleted. A full pass is owed then, at the
    // pace of the poll, unless the list changes again.
    write_config(&root, &format!("{HEAD}{more}{second}"));
    indexer.tick();
    assert_eq!(heads(&root, APP), 1);
    let app = store::repo_dir(&root.dir, APP);
    if !read_only(&app, true) {
        skipped("an index that cannot be deleted at a tick");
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

/// An indexer that was indexing goes on while the file cannot be used: the last good
/// list stays in force, it keeps the lease, and what moves in a mirror of that list is
/// indexed at the next poll, all while `status` says why the file is not in force.
#[test]
fn an_indexer_goes_on_indexing_while_the_config_is_bad() {
    let (root, mut tiny) = two_repositories("follow-bad-goes-on");
    let good = format!("{HEAD}{}", table("tiny", "[\"HEAD\"]"));
    write_config(&root, &good);
    let config = Config::load(&root.dir).unwrap();
    let lease = store::Lease::try_acquire(&root.dir).unwrap();
    let (mut indexer, background, follow) = indexer_of(&root, &config, lease);
    indexer.tick();
    let head = || store::read_state(&root.dir, TINY).unwrap().heads[0].commit;
    let first = head();

    write_config(&root, &format!("{good}[[repo]]\n"));
    indexer.tick();
    let bad = |what: &str| {
        let status = ask_following(&root, &config, (&follow, &background), "status", "{}").unwrap();
        let why = text(&status, "/server/config_error");
        assert!(why.starts_with("config: "), "{what}: {why}");
        assert_eq!(text(&status, "/server/role"), "indexer", "{what}");
    };
    bad("the file went bad");
    assert_eq!(head(), first);

    // The mirror moves under the bad file, twice: each poll indexes it.
    let alex = "Alex Example <alex@example.test>";
    let mut last = first;
    for round in 0..2 {
        let next = tiny.commit(
            &[("more.txt", format!("more {round}\n").as_bytes())],
            &[last],
            alex,
            "More",
        );
        tiny.set_ref("refs/heads/main", &next);
        indexer.tick();
        assert_eq!(head(), last, "no poll is due yet");
        indexer.poll_next_tick();
        indexer.tick();
        assert_eq!(head(), next, "round {round}: the indexer stopped indexing");
        assert!(indexer.has_lease() && background.is_indexer());
        assert_eq!(indexer.owed(), (false, 0, false));
        bad("after a poll");
        last = next;
    }
    // A session of the process finds what came under the bad file.
    let found = ask_following(
        &root,
        &config,
        (&follow, &background),
        "search",
        r#"{"query":"more","scope":["code"],"mode":"words","verbosity":"concise","limit":10}"#,
    )
    .unwrap();
    assert!(
        exo_json::to_string(&found).contains("more.txt"),
        "{}",
        exo_json::to_string(&found)
    );

    // The good file again: nothing changed in the list, and the note goes.
    write_config(&root, &good);
    indexer.tick();
    let status = ask_following(&root, &config, (&follow, &background), "status", "{}").unwrap();
    assert!(status.pointer("/server/config_error").is_none());
    assert_eq!(head(), last);
}

/// Says on standard error that a part of a test was not run: whoever runs the tests
/// may write where the mode of a directory forbids it (root does), so a deletion or a
/// write could not be made to fail. The part is run wherever the tests run without
/// that right, as they do in this repository's gates.
fn skipped(what: &str) {
    eprintln!("SKIPPED, not run: {what}: a read-only directory does not stop this user");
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
        let status = ask_following(&root, &old, (&follow, &background), "status", "{}").unwrap();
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
        // And its sessions say that it indexes now, by the file.
        let status = ask_following(&root, &old, (&follow, &background), "status", "{}").unwrap();
        assert_eq!(text(&status, "/server/role"), "indexer");
        assert!(status.pointer("/server/config_error").is_none());
        assert_eq!(
            status.pointer("/totals/repos").and_then(Value::as_u64),
            Some(2)
        );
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
        (&follow, &background),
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
        (&follow, &background),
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
        (&follow, &background),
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
        remote::read(&root.dir, TINY).source,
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
    // While its record cannot be written, the one of the remote before stays, under
    // that remote's URL: `status` goes on showing none of it.
    let tiny_dir = store::repo_dir(&root.dir, TINY);
    let old_record = std::fs::read(tiny_dir.join("remote")).unwrap();
    if read_only(&tiny_dir, true) {
        remote::record_sync(
            &root.dir,
            &config.repo(TINY).unwrap().url,
            &failed,
            None,
            store::now_unix(),
        );
        read_only(&tiny_dir, false);
        assert_eq!(std::fs::read(tiny_dir.join("remote")).unwrap(), old_record);
        assert!(remote::moved(&root.dir, config.repo(TINY).unwrap()));
        let now = status_of(&root, named);
        assert_eq!(now.pointer("/repos/0/lag_seconds"), Some(&Value::Null));
        assert!(now.pointer("/repos/0/remote").is_none());
    } else {
        skipped("a record that cannot be written");
    }
    remote::record_sync(
        &root.dir,
        &config.repo(TINY).unwrap().url,
        &failed,
        None,
        store::now_unix(),
    );
    assert!(!remote::moved(&root.dir, config.repo(TINY).unwrap()));
    assert_eq!(
        std::fs::read_dir(&tiny_dir)
            .unwrap()
            .filter(|entry| entry.as_ref().unwrap().file_name() == "source")
            .count(),
        0,
        "the URL is in the record, not in a file beside it"
    );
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

    // Back at the first URL while the record is of the second: moved again, and the
    // record of the second remote is not shown as the first one's.
    let back = Config::parse(testkit::CONFIG).unwrap();
    assert!(remote::moved(&root.dir, back.repo(TINY).unwrap()));
    let args = object(named);
    let caller = exo_access::caller_from_flags(&back.org, "person:alex", None).unwrap();
    let reverted = Tools::new()
        .run(
            "status",
            &args,
            &args,
            Some(&caller),
            None,
            &root.dir,
            &back,
        )
        .unwrap()
        .unwrap();
    assert_eq!(reverted.pointer("/repos/0/lag_seconds"), Some(&Value::Null));
    assert!(reverted.pointer("/repos/0/remote").is_none());

    // An index that an earlier build made records no URL, and is not taken for moved:
    // its record is read as before.
    let mut unmarked = remote::read(&root.dir, TINY);
    assert!(unmarked.source.is_some() && !unmarked.refs.is_empty());
    unmarked.source = None;
    remote::write(&root.dir, TINY, &unmarked).unwrap();
    assert!(!remote::moved(&root.dir, config.repo(TINY).unwrap()));
    assert!(!remote::moved(&root.dir, back.repo(TINY).unwrap()));
    assert_eq!(remote::read(&root.dir, TINY), unmarked);
    // The first sync or check of it says which URL it is of from then on.
    let polled = remote::poll(&root.dir, &config, &lease, &[], &mut lister);
    assert!(!polled.behind.contains(&TINY.to_string()));
    assert_eq!(
        remote::read(&root.dir, TINY).source,
        Some(remote::url_mark(&config.repo(TINY).unwrap().url))
    );
    // Also a check that failed: the failure is of the URL that was asked.
    remote::write(&root.dir, TINY, &unmarked).unwrap();
    lister.answer = Err("git: HTTP 503: unavailable".to_string());
    let polled = remote::poll(&root.dir, &config, &lease, &[], &mut lister);
    assert_eq!(polled.failed.len(), 1, "{:?}", polled.failed);
    let failed = remote::read(&root.dir, TINY);
    assert!(failed.error.is_some());
    assert_eq!(
        failed.source,
        Some(remote::url_mark(&config.repo(TINY).unwrap().url))
    );
    assert!(!remote::moved(&root.dir, config.repo(TINY).unwrap()));
    assert!(remote::moved(&root.dir, back.repo(TINY).unwrap()));
}

/// A remote that writes a record of its own while it is asked, as a second writer
/// would, and then answers.
struct Swapping {
    root_dir: std::path::PathBuf,
    record: remote::RemoteState,
    answer: core::result::Result<Option<remote::Listing>, String>,
}

impl remote::Lister for Swapping {
    fn list(
        &mut self,
        _url: &str,
        _prefixes: &[&str],
    ) -> core::result::Result<Option<remote::Listing>, String> {
        remote::write(&self.root_dir, TINY, &self.record).unwrap();
        self.answer.clone()
    }
}

/// A writer keeps of a record only what is of the URL it asked. What a record of
/// another URL saw of the refs tells it nothing, and neither does what one saw that
/// says no URL: an earlier build wrote it, and the config may have changed under it. So
/// what one remote answered is never written down under the URL of another, also when
/// the first contact with the new one fails, and also when the record changed while
/// the remote was being asked. A failure is the repository's whichever URL it was, as
/// in the reference: it stays, with the time it began, until a remote answers.
#[test]
fn a_writer_keeps_of_a_record_only_what_is_of_the_url_it_asked() {
    let (root, config) = super::synced("follow-record");
    const URL: &str = "https://example.test/acme/tiny.git";
    let own = remote::url_mark(URL);
    let lease = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
    // What some remote answered long ago: another commit than is indexed, and a failure.
    let legacy = remote::RemoteState {
        refs: vec![remote::RemoteRef {
            ref_name: "refs/heads/main".to_string(),
            remote: root.first,
            checked_at: 1234,
            behind_since: Some(1200),
        }],
        error: Some((1100, "git: an old failure".to_string())),
        source: None,
    };
    let elsewhere = remote::RemoteState {
        source: Some(remote::url_mark("https://example.test/acme/elsewhere.git")),
        ..legacy.clone()
    };
    let ours = remote::RemoteState {
        source: Some(own.clone()),
        ..legacy.clone()
    };
    let failing = || FakeRemote {
        answer: Err("git: HTTP 503: unavailable".to_string()),
        asked: Vec::new(),
    };
    let named = r#"{"verbosity":"detailed","repo":["example.test/acme/tiny"]}"#;

    // A poll that fails. Of a record without a mark no ref is kept. The repository
    // was failing already, and goes on failing since then, with the new message.
    remote::write(&root.dir, TINY, &legacy).unwrap();
    let before = store::now_unix();
    let polled = remote::poll(&root.dir, &config, &lease, &[], &mut failing());
    assert_eq!(polled.failed.len(), 1, "{:?}", polled.failed);
    let now = remote::read(&root.dir, TINY);
    assert!(now.refs.is_empty(), "{now:?}");
    assert_eq!(now.source, Some(own.clone()));
    let (since, message) = now.error.clone().unwrap();
    assert!(since == 1100 && message.contains("503"), "{now:?}");
    // Status shows nothing of the old answers under this URL.
    let status = status_of(&root, named);
    assert!(
        status.pointer("/repos/0/remote").is_none()
            && status.pointer("/repos/0/checked_at").is_none(),
        "{}",
        exo_json::to_string(&status)
    );
    // The same failure again goes on from its own record.
    remote::poll(&root.dir, &config, &lease, &[], &mut failing());
    assert_eq!(remote::read(&root.dir, TINY).error.unwrap().0, since);

    // A poll that is answered: the old `behind_since` is not this remote's either.
    remote::write(&root.dir, TINY, &legacy).unwrap();
    let mut answering = FakeRemote {
        answer: Ok(Some(super::tiny_listing(
            root.feature,
            root.feature,
            "refs/heads/main",
        ))),
        asked: Vec::new(),
    };
    let polled = remote::poll(&root.dir, &config, &lease, &[], &mut answering);
    assert!(polled.behind.contains(&TINY.to_string()));
    let now = remote::read(&root.dir, TINY);
    let main = now.find("refs/heads/main").unwrap();
    assert_eq!(main.remote, root.feature);
    assert!(
        main.behind_since.is_some_and(|since| since >= before),
        "{now:?}"
    );
    assert!(now.error.is_none() && now.source == Some(own.clone()));

    // A sync that fails, on a record without a mark and on one of another URL: the
    // refs go, and the failure goes on from when it began. One that had no failure
    // fails from now.
    let failed = sync::RepoSync {
        repo_id: TINY.to_string(),
        error: Some("git: no route".to_string()),
        ..Default::default()
    };
    for record in [&legacy, &elsewhere] {
        remote::write(&root.dir, TINY, record).unwrap();
        remote::record_sync(&root.dir, URL, &failed, None, 5000);
        assert_eq!(
            remote::read(&root.dir, TINY),
            remote::RemoteState {
                refs: Vec::new(),
                error: Some((1100, "git: no route".to_string())),
                source: Some(own.clone()),
            }
        );
        let sound = remote::RemoteState {
            error: None,
            ..record.clone()
        };
        remote::write(&root.dir, TINY, &sound).unwrap();
        remote::record_sync(&root.dir, URL, &failed, None, 5000);
        assert_eq!(
            remote::read(&root.dir, TINY).error,
            Some((5000, "git: no route".to_string()))
        );
    }
    // A sync that did not fetch (`sync --no-fetch`) says nothing of the remote, so a
    // failure of the repository stays as it is, also across a change of the URL. The
    // refs of the other URL go.
    let unfetched = sync::RepoSync {
        repo_id: TINY.to_string(),
        ..Default::default()
    };
    for record in [&legacy, &elsewhere] {
        remote::write(&root.dir, TINY, record).unwrap();
        remote::record_sync(&root.dir, URL, &unfetched, None, 5000);
        assert_eq!(
            remote::read(&root.dir, TINY),
            remote::RemoteState {
                refs: Vec::new(),
                error: Some((1100, "git: an old failure".to_string())),
                source: Some(own.clone()),
            }
        );
        let status = status_of(&root, named);
        assert!(
            status
                .pointer("/repos/0/lag_seconds")
                .and_then(Value::as_u64)
                .is_some_and(|lag| lag > 1000),
            "{}",
            exo_json::to_string(&status)
        );
    }
    // A fetch that worked ends it. (So does a remote that answers a poll, above, and a
    // sync that indexed the mirror of a URL this build cannot fetch from:
    // `a_sync_records_its_fetches_and_failures_for_status` in `tests.rs`.)
    let fetched = sync::RepoSync {
        repo_id: TINY.to_string(),
        fetched: true,
        ..Default::default()
    };
    remote::write(&root.dir, TINY, &elsewhere).unwrap();
    remote::record_sync(&root.dir, URL, &fetched, None, 5000);
    let now = remote::read(&root.dir, TINY);
    assert!(
        now.error.is_none() && now.source == Some(own.clone()),
        "{now:?}"
    );
    assert_eq!(now.find("refs/heads/main").unwrap().checked_at, 5000);
    // On its own record the failure began when that says.
    remote::write(&root.dir, TINY, &ours).unwrap();
    remote::record_sync(&root.dir, URL, &failed, None, 5000);
    let now = remote::read(&root.dir, TINY);
    assert_eq!(now.error, Some((1100, "git: no route".to_string())));
    assert_eq!(now.find("refs/heads/main").unwrap().checked_at, 1234);

    // The record is of this URL when the poll begins, and of another by the time the
    // remote has answered: it is read again then, and what it holds of the refs is not
    // kept. The failure is the one of the record that is there then: the one it says,
    // from when it says, or none.
    for later in [
        Some((1100, "git: an old failure".to_string())),
        Some((2200, "git: a later failure".to_string())),
        None,
    ] {
        for answer in [
            Err("git: HTTP 503: unavailable".to_string()),
            Ok(Some(super::tiny_listing(
                root.main,
                root.feature,
                "refs/heads/main",
            ))),
        ] {
            remote::write(&root.dir, TINY, &ours).unwrap();
            let failed = answer.is_err();
            let mut swapping = Swapping {
                root_dir: root.dir.clone(),
                record: remote::RemoteState {
                    error: later.clone(),
                    ..elsewhere.clone()
                },
                answer,
            };
            remote::poll(&root.dir, &config, &lease, &[], &mut swapping);
            let now = remote::read(&root.dir, TINY);
            assert_eq!(now.source, Some(own.clone()));
            if failed {
                assert!(now.refs.is_empty(), "{now:?}");
                let (since, message) = now.error.clone().unwrap();
                assert_eq!(message, "git: HTTP 503: unavailable");
                match &later {
                    Some((began, _)) => assert_eq!(since, *began, "{later:?}"),
                    None => assert!(since >= before, "{since}"),
                }
            } else {
                let main = now.find("refs/heads/main").unwrap();
                assert!(
                    main.remote == root.main && main.checked_at >= before,
                    "{now:?}"
                );
                assert!(now.error.is_none() && main.behind_since.is_none());
            }
        }
    }
}

/// The record of a sync is written after its heads, best effort: when that write
/// fails, the old record stays, under its old URL, though the heads are the new
/// sync's. While the config has the new URL nothing of the old answers is shown.
/// Should it go back to the old URL before a record is written, `status` shows what
/// that remote was last seen at beside the heads indexed from the other one, and says
/// that the repository is behind: the limitation NOTES.md states (difference 12).
#[test]
fn a_record_that_could_not_be_written_stays_of_its_own_url() {
    let (root, mut tiny) = two_repositories("follow-record-unwritten");
    let a = format!("{HEAD}{}", table("tiny", "[\"HEAD\"]"));
    let b = a.replace("acme/tiny.git", "moved/tiny.git");
    assert_ne!(a, b);
    write_config(&root, &a);
    let config_a = Config::load(&root.dir).unwrap();
    sync::sync(&root.dir, &config_a, &sync::SyncOptions::default()).unwrap();
    let was = store::read_state(&root.dir, TINY).unwrap().heads[0].commit;
    // The remote at A answers: `main` is where the index has it.
    {
        let lease = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
        let mut answering = FakeRemote {
            answer: Ok(Some(super::tiny_listing(
                was,
                root.feature,
                "refs/heads/main",
            ))),
            asked: Vec::new(),
        };
        let polled = remote::poll(&root.dir, &config_a, &lease, &[], &mut answering);
        assert!(polled.failed.is_empty() && polled.behind.is_empty());
    }
    let dir = store::repo_dir(&root.dir, TINY);
    let of_a = std::fs::read(dir.join("remote")).unwrap();
    let named = r#"{"verbosity":"detailed","repo":["example.test/acme/tiny"]}"#;
    let status = status_of(&root, named);
    assert_eq!(text(&status, "/repos/0/remote"), was.to_hex());
    assert_eq!(
        status
            .pointer("/repos/0/lag_seconds")
            .and_then(Value::as_u64),
        Some(0)
    );

    // The config moves to B and the mirror has a new commit. The sync writes the
    // heads, and cannot replace the record: its temporary file's name is taken.
    let alex = "Alex Example <alex@example.test>";
    let next = tiny.commit(&[("more.txt", b"more\n")], &[was], alex, "More");
    tiny.set_ref("refs/heads/main", &next);
    write_config(&root, &b);
    let config_b = Config::load(&root.dir).unwrap();
    let in_the_way = dir.join(format!("remote.{}.tmp", std::process::id()));
    // (Not empty: a sync takes an empty directory under `repos/` away.)
    std::fs::create_dir(&in_the_way).unwrap();
    std::fs::write(in_the_way.join("kept"), "x").unwrap();
    let report = sync::sync(&root.dir, &config_b, &sync::SyncOptions::default()).unwrap();
    assert!(report.ok(), "the record is best effort");
    assert_eq!(
        store::read_state(&root.dir, TINY).unwrap().heads[0].commit,
        next
    );
    assert_eq!(
        std::fs::read(dir.join("remote")).unwrap(),
        of_a,
        "the old record stays"
    );
    // Under B the record is of another URL: nothing A answered is shown.
    let status = status_of(&root, named);
    assert_eq!(text(&status, "/repos/0/indexed"), next.to_hex());
    assert!(
        status.pointer("/repos/0/remote").is_none()
            && status.pointer("/repos/0/checked_at").is_none(),
        "{}",
        exo_json::to_string(&status)
    );

    // Back to A before any record was written: A's old answer, beside the heads that
    // were indexed from B, and the repository is behind.
    write_config(&root, &a);
    let status = status_of(&root, named);
    assert_eq!(text(&status, "/repos/0/indexed"), next.to_hex());
    assert_eq!(text(&status, "/repos/0/remote"), was.to_hex());
    assert!(
        status
            .pointer("/repos/0/lag_seconds")
            .and_then(Value::as_u64)
            .is_some_and(|lag| lag >= 1),
        "{}",
        exo_json::to_string(&status)
    );
    assert_eq!(
        status.pointer("/totals/behind").and_then(Value::as_u64),
        Some(1),
        "{}",
        exo_json::to_string(&status)
    );
    std::fs::remove_dir_all(&in_the_way).unwrap();
}

/// A repository whose URL changed shows nothing of what its refs were seen at, and
/// still says since when its remote could not be asked: the reference keeps a
/// repository's failure apart from its refs' states, and hides only those.
#[test]
fn a_moved_repository_still_says_since_when_it_fails() {
    let (root, _config) = super::synced("follow-moved-failing");
    const URL: &str = "https://example.test/acme/tiny.git";
    let now = store::now_unix();
    let record = remote::RemoteState {
        refs: vec![remote::RemoteRef {
            ref_name: "refs/heads/main".to_string(),
            remote: root.main,
            checked_at: now - 500,
            behind_since: None,
        }],
        error: Some((now - 120, "git: no route".to_string())),
        source: Some(remote::url_mark(URL)),
    };
    remote::write(&root.dir, TINY, &record).unwrap();
    let named = r#"{"verbosity":"detailed","repo":["example.test/acme/tiny"]}"#;
    let lag = |status: &Value| {
        status
            .pointer("/repos/0/lag_seconds")
            .and_then(Value::as_u64)
    };
    let before = status_of(&root, named);
    assert!(lag(&before).is_some_and(|lag| (120..180).contains(&lag)));
    assert_eq!(text(&before, "/repos/0/remote"), root.main.to_hex());

    let moved = testkit::CONFIG.replace(URL, "https://example.test/acme/tiny-moved.git");
    write_config(&root, &moved);
    let after = status_of(&root, named);
    assert!(
        lag(&after).is_some_and(|lag| (120..180).contains(&lag)),
        "{}",
        exo_json::to_string(&after)
    );
    assert!(
        after.pointer("/repos/0/remote").is_none()
            && after.pointer("/repos/0/checked_at").is_none()
    );
    assert_eq!(
        after
            .pointer("/totals/max_lag_seconds")
            .and_then(Value::as_u64),
        lag(&after)
    );
    assert_eq!(
        after.pointer("/totals/behind").and_then(Value::as_u64),
        Some(2)
    );
}

/// An index of another `max_text_bytes` is replaced also when the config tracks no ref
/// the mirror has: it is not left as the index of a config it was not built by, whose
/// heads a sync from another URL would then record as that remote's.
#[test]
fn an_index_of_another_limit_goes_also_when_no_tracked_ref_is_left() {
    let (root, config) = super::synced("follow-rebuilt");
    const URL: &str = "https://example.test/acme/tiny.git";
    assert_eq!(heads(&root, TINY), 2);
    assert_eq!(
        remote::read(&root.dir, TINY).refs.len(),
        0,
        "a mirror on disk"
    );
    let text = testkit::CONFIG
        .replace(URL, "https://example.test/acme/tiny-moved.git")
        .replace("refs = [\"HEAD\", \"feature\"]", "refs = [\"gone\"]");
    assert!(text.contains("refs = [\"gone\"]"), "{text}");
    let limited = format!(
        "{}\n[index]\nmax_text_bytes = {}\n",
        text,
        config.max_text_bytes / 2
    );
    write_config(&root, &limited);
    let other = Config::load(&root.dir).unwrap();
    assert_ne!(other.max_text_bytes, config.max_text_bytes);
    let report = sync::sync(&root.dir, &other, &sync::SyncOptions::default()).unwrap();
    let tiny = report.repos.iter().find(|r| r.repo_id == TINY).unwrap();
    assert_eq!(tiny.missing_refs, ["gone"]);
    let state = store::read_state(&root.dir, TINY).unwrap();
    assert!(state.heads.is_empty(), "{:?}", state.heads);
    assert_eq!(state.max_text_bytes, other.max_text_bytes);
    assert!(remote::read(&root.dir, TINY).refs.is_empty());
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

/// Only the names the indexer writes are deleted from the directory of a repository
/// that is no longer listed: its files, and the temporary file each is written
/// through, which ends in the process id.
#[test]
fn only_the_names_the_indexer_writes_are_files_of_an_index() {
    for name in [
        "state",
        "remote",
        "blobs",
        "state.1.tmp",
        "remote.4294967295.tmp",
        "blobs.077.tmp",
    ] {
        assert!(sync::is_repo_file(name), "{name}");
    }
    for name in [
        "",
        "statex",
        "state.tmp",
        "state..tmp",
        "state.backup.tmp",
        "state.12a.tmp",
        "state.-1.tmp",
        "state.1.tmp.tmp",
        "state.1.tmp ",
        "state.\u{ff11}.tmp",
        "remote.tmp",
        "source",
        "source.1.tmp",
        "source.manual.tmp",
        "facts",
        "refs",
        "notes.txt",
    ] {
        assert!(!sync::is_repo_file(name), "{name}");
    }
}

/// Every path under `top`, in order.
fn paths_under(top: &std::path::Path) -> Vec<std::path::PathBuf> {
    let mut out: Vec<std::path::PathBuf> =
        super::modes_under(top).into_iter().map(|e| e.0).collect();
    out.sort();
    out
}

fn copy_tree(from: &std::path::Path, to: &std::path::Path) {
    std::fs::create_dir_all(to).unwrap();
    for entry in std::fs::read_dir(from).unwrap() {
        let entry = entry.unwrap();
        let target = to.join(entry.file_name());
        if entry.file_type().unwrap().is_dir() {
            copy_tree(&entry.path(), &target);
        } else {
            std::fs::copy(entry.path(), &target).unwrap();
        }
    }
}

/// A lease that is held for the first `left` times it is asked, and lost from then on.
struct HeldFor {
    left: usize,
    asked: usize,
}

impl sync::Holding for HeldFor {
    fn check(&mut self) -> crate::err::Result<()> {
        self.asked += 1;
        if self.left == 0 {
            return Err(crate::err::internal(
                "index/ was deleted during the pass, and the lease with it",
            ));
        }
        self.left -= 1;
        Ok(())
    }
}

/// The lease is asked before each file and each directory that is deleted, also
/// inside the `facts` and `refs` of an index: a pass that loses it stops there, with
/// everything after that still in place.
#[test]
fn a_pass_that_loses_the_lease_deletes_nothing_more() {
    let (root, _tiny) = two_repositories("follow-lost");
    let both = format!(
        "{HEAD}{}{}",
        table("tiny", "[\"HEAD\"]"),
        table("app", "[\"HEAD\"]")
    );
    write_config(&root, &both);
    let config = Config::load(&root.dir).unwrap();
    sync::sync(&root.dir, &config, &sync::SyncOptions::default()).unwrap();
    let only_tiny = Config::parse(&format!("{HEAD}{}", table("tiny", "[\"HEAD\"]"))).unwrap();
    let repos = store::index_dir(&root.dir).join("repos");
    let kept = root.dir.join("kept-index");
    copy_tree(&repos, &kept);
    let whole = paths_under(&repos);
    let app = store::repo_dir(&root.dir, APP);
    let of_app = whole.iter().filter(|path| path.starts_with(&app)).count();
    assert!(
        whole
            .iter()
            .any(|path| path.starts_with(app.join("refs")) && path.is_file()),
        "the index has files under refs/"
    );

    // How often a whole pass asks.
    let mut always = HeldFor {
        left: usize::MAX,
        asked: 0,
    };
    assert_eq!(
        sync::remove_unlisted_while(&root.dir, &only_tiny, &mut always).unwrap(),
        1
    );
    let times = always.asked;
    let after = paths_under(&repos);
    assert_eq!(whole.len() - after.len(), of_app, "all of app, and only it");
    assert!(times >= of_app, "{times} {of_app}");

    let mut before = whole.clone();
    let mut deleted = 0usize;
    for held in 0..times {
        std::fs::remove_dir_all(&repos).unwrap();
        copy_tree(&kept, &repos);
        let mut holding = HeldFor {
            left: held,
            asked: 0,
        };
        let e = sync::remove_unlisted_while(&root.dir, &only_tiny, &mut holding).unwrap_err();
        assert_eq!(
            e.message,
            "internal: index/ was deleted during the pass, and the lease with it"
        );
        assert_eq!(holding.asked, held + 1, "it stopped where the lease went");
        let left = paths_under(&repos);
        // One more time asked is at most one thing more deleted, and nothing comes back.
        assert!(left.iter().all(|path| before.contains(path)), "{held}");
        assert!(before.len() - left.len() <= 1, "{held}");
        if held == 0 {
            assert_eq!(left, whole, "not asked, nothing deleted");
        }
        if held == 1 {
            // What says that there is an index goes first: a reader that still lists
            // the repository finds none, and not a state whose files are gone.
            assert_eq!(before.len() - left.len(), 1);
            assert!(!app.join("state").exists(), "the state goes first");
            assert!(
                left.iter()
                    .any(|path| path.starts_with(app.join("refs")) && path.is_file())
            );
        }
        if app.join("state").exists() {
            assert_eq!(left, whole, "{held}: something went before the state");
        }
        // The files that say that `facts` and `refs` are an index's stay until those
        // two are gone, so the pass after one that was cut short finishes it.
        let dirs_left = app.join("facts").exists() || app.join("refs").exists();
        if dirs_left {
            assert!(
                app.join("blobs").is_file() && app.join("remote").is_file(),
                "{held}: {left:?}"
            );
        }
        deleted += before.len() - left.len();
        before = left;
        if held > 0 {
            let mut again = HeldFor {
                left: usize::MAX,
                asked: 0,
            };
            sync::remove_unlisted_while(&root.dir, &only_tiny, &mut again).unwrap();
            assert_eq!(
                paths_under(&repos),
                after,
                "{held}: the next pass finishes it"
            );
            // What the loop compares is the pass that was cut short.
            std::fs::remove_dir_all(&repos).unwrap();
            copy_tree(&kept, &repos);
            let mut holding = HeldFor {
                left: held,
                asked: 0,
            };
            sync::remove_unlisted_while(&root.dir, &only_tiny, &mut holding).unwrap_err();
            assert_eq!(paths_under(&repos), before);
        }
    }
    // The last time asked is before the last thing a whole pass deletes or tries to.
    assert!(of_app - deleted <= 1, "{of_app} {deleted}");
    let _ = std::fs::remove_dir_all(&kept);
}

/// An id may have a segment named as a directory of an index (`example.test/refs/service`,
/// `example.test/facts/tool`). `facts` and `refs` are an index's only in a directory
/// that holds a file of an index: under any other they are segments, and the index
/// at the end of them is deleted as any other is, state first, with what is not of
/// it left where it is.
#[test]
fn an_index_under_a_segment_named_refs_or_facts_is_deleted_as_any_other() {
    let (root, config) = super::synced("follow-segment");
    let repos = store::index_dir(&root.dir).join("repos");
    let tiny = store::repo_dir(&root.dir, TINY);
    const SERVICE: &str = "example.test/refs/service";
    const TOOL: &str = "example.test/facts/tool";
    let (service, tool) = (
        store::repo_dir(&root.dir, SERVICE),
        store::repo_dir(&root.dir, TOOL),
    );
    assert_eq!(service, repos.join("example.test/refs/service"));
    // Real indexes, under those ids; no repository is called `example.test`.
    copy_tree(&tiny, &service);
    copy_tree(&tiny, &tool);
    std::fs::write(service.join("notes.txt"), "x").unwrap();
    for file in ["state", "remote", "blobs"] {
        assert!(service.join(file).is_file(), "{file}");
    }
    assert!(
        paths_under(&service)
            .iter()
            .any(|path| path.starts_with(service.join("refs")) && path.is_file())
    );
    let kept = root.dir.join("kept-index");
    copy_tree(&repos, &kept);
    let whole = paths_under(&repos);
    let of_tiny = files_under(&tiny);
    let of = |dir: &std::path::Path, paths: &[std::path::PathBuf]| {
        paths.iter().filter(|path| path.starts_with(dir)).count()
    };

    let mut always = HeldFor {
        left: usize::MAX,
        asked: 0,
    };
    assert_eq!(
        sync::remove_unlisted_while(&root.dir, &config, &mut always).unwrap(),
        2
    );
    let times = always.asked;
    assert_eq!(
        paths_under(&service),
        vec![service.clone(), service.join("notes.txt")],
        "only the file that is not of the index"
    );
    assert!(!repos.join("example.test/facts").exists());
    assert_eq!(files_under(&tiny), of_tiny);
    let done = paths_under(&repos);

    // A pass that loses the lease on the way: of neither index does anything go
    // before its state, and the file beside it never goes.
    for held in 0..times {
        std::fs::remove_dir_all(&repos).unwrap();
        copy_tree(&kept, &repos);
        let mut holding = HeldFor {
            left: held,
            asked: 0,
        };
        sync::remove_unlisted_while(&root.dir, &config, &mut holding).unwrap_err();
        let left = paths_under(&repos);
        for dir in [&service, &tool] {
            if dir.join("state").exists() {
                assert_eq!(
                    of(dir, &left),
                    of(dir, &whole),
                    "{held}: something of {} went before its state",
                    dir.display()
                );
            }
        }
        if held == 1 {
            let gone: Vec<&std::path::PathBuf> =
                whole.iter().filter(|path| !left.contains(path)).collect();
            assert_eq!(gone.len(), 1, "{gone:?}");
            assert!(gone[0].ends_with("state"), "{gone:?}");
        }
        assert!(service.join("notes.txt").is_file(), "{held}");
        assert_eq!(files_under(&tiny), of_tiny, "{held}");
        // The next pass finishes it.
        let mut again = HeldFor {
            left: usize::MAX,
            asked: 0,
        };
        sync::remove_unlisted_while(&root.dir, &config, &mut again).unwrap();
        assert_eq!(paths_under(&repos), done, "{held}");
    }

    // The other way round: a repository `example.test` was indexed, and the config
    // lists only the one inside its `refs`. What was its own goes, but for what is in
    // the directory that leads to the listed one.
    std::fs::remove_dir_all(&repos).unwrap();
    copy_tree(&kept, &repos);
    let outer = repos.join("example.test");
    for file in ["state", "remote", "blobs"] {
        std::fs::write(outer.join(file), "x").unwrap();
    }
    std::fs::create_dir_all(outer.join("refs/0123456789abcdef")).unwrap();
    std::fs::write(outer.join("refs/0123456789abcdef/graph-x"), "x").unwrap();
    let only_service = Config::parse(&format!(
        "{HEAD}\n[[repo]]\nurl = \"https://example.test/refs/service.git\"\nid = \"{SERVICE}\"\n"
    ))
    .unwrap();
    let of_service = files_under(&service);
    let lease = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
    assert_eq!(
        sync::remove_unlisted(&root.dir, &only_service, &lease).unwrap(),
        3,
        "example.test with the index inside its facts, tiny, and the record of the one that could not be synced"
    );
    assert_eq!(files_under(&service), of_service);
    let left: Vec<std::path::PathBuf> = paths_under(&outer)
        .into_iter()
        .filter(|path| !path.starts_with(&service))
        .collect();
    assert_eq!(
        left,
        vec![
            outer.clone(),
            outer.join("refs"),
            outer.join("refs/0123456789abcdef"),
            outer.join("refs/0123456789abcdef/graph-x"),
        ]
    );
    let _ = std::fs::remove_dir_all(&kept);
}

/// Only a regular file says that a directory is an index: the indexer writes no other.
/// A link named as a file of an index (`other.test/state`), dangling or not, makes
/// nothing of `other.test/refs` its own, so what lies beside the index inside it
/// stays, and the link stays too.
#[test]
fn a_link_named_as_a_file_of_an_index_says_nothing() {
    let (root, config) = super::synced("follow-link-named-state");
    let repos = store::index_dir(&root.dir).join("repos");
    let tiny = store::repo_dir(&root.dir, TINY);
    let outer = repos.join("other.test");
    let service = outer.join("refs/service");
    copy_tree(&tiny, &service);
    std::fs::write(service.join("notes.txt"), "x").unwrap();
    std::fs::write(root.dir.join("an-unrelated-file"), "x").unwrap();
    let of_tiny = files_under(&tiny);
    let lease = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
    for (name, target) in [
        ("state", root.dir.join("nothing-here")),
        ("state", root.dir.join("an-unrelated-file")),
        ("remote", root.dir.join("an-unrelated-file")),
        ("blobs", root.dir.join("nothing-here")),
    ] {
        if !service.join("state").exists() {
            copy_tree(&tiny, &service);
        }
        let link = outer.join(name);
        std::os::unix::fs::symlink(&target, &link).unwrap();
        assert_eq!(
            sync::remove_unlisted(&root.dir, &config, &lease).unwrap(),
            1,
            "{name}: the index inside, and no index of other.test"
        );
        let mut left = vec![
            outer.clone(),
            outer.join("refs"),
            outer.join("refs/service"),
            outer.join("refs/service/notes.txt"),
            link.clone(),
        ];
        left.sort();
        assert_eq!(paths_under(&outer), left, "{name}");
        assert!(
            std::fs::symlink_metadata(&link)
                .unwrap()
                .file_type()
                .is_symlink(),
            "{name}"
        );
        assert_eq!(
            std::fs::read(root.dir.join("an-unrelated-file")).unwrap(),
            b"x"
        );
        assert_eq!(files_under(&tiny), of_tiny, "{name}");
        std::fs::remove_file(&link).unwrap();
    }
    // With a regular file of that name the directory is an index, as before.
    copy_tree(&tiny, &service);
    std::fs::write(outer.join("state"), "x").unwrap();
    assert_eq!(
        sync::remove_unlisted(&root.dir, &config, &lease).unwrap(),
        1
    );
    assert!(!outer.exists(), "{:?}", paths_under(&outer));
}

/// An index of which only `state` says that it is one (the indexer writes none such:
/// `blobs` comes before `state`) is deleted too, and a deletion of it that is cut short
/// is finished by the next: its `state` goes last, since nothing else would say whose
/// `refs` those are.
#[test]
fn an_index_with_nothing_but_its_state_is_deleted_whole_also_when_cut_short() {
    let (root, config) = super::synced("follow-state-only");
    let repos = store::index_dir(&root.dir).join("repos");
    let lone = repos.join("lone");
    let build = || {
        std::fs::create_dir_all(lone.join("refs/0123456789abcdef")).unwrap();
        std::fs::create_dir_all(lone.join("facts")).unwrap();
        std::fs::write(lone.join("refs/0123456789abcdef/graph-x"), "x").unwrap();
        std::fs::write(lone.join("facts/f"), "x").unwrap();
        std::fs::write(lone.join("state"), "x").unwrap();
    };
    let done = paths_under(&repos);
    build();
    let whole = paths_under(&lone).len();
    let mut always = HeldFor {
        left: usize::MAX,
        asked: 0,
    };
    assert_eq!(
        sync::remove_unlisted_while(&root.dir, &config, &mut always).unwrap(),
        1
    );
    assert_eq!(paths_under(&repos), done);
    let times = always.asked;
    assert!(times >= whole, "{times} {whole}");
    let mut cut_short = 0;
    for held in 0..times {
        build();
        let mut holding = HeldFor {
            left: held,
            asked: 0,
        };
        sync::remove_unlisted_while(&root.dir, &config, &mut holding).unwrap_err();
        let dirs_left = lone.join("facts").exists() || lone.join("refs").exists();
        if dirs_left {
            cut_short += 1;
            assert!(
                lone.join("state").is_file(),
                "{held}: {:?}",
                paths_under(&lone)
            );
        }
        let mut again = HeldFor {
            left: usize::MAX,
            asked: 0,
        };
        sync::remove_unlisted_while(&root.dir, &config, &mut again).unwrap();
        assert_eq!(
            paths_under(&repos),
            done,
            "{held}: the next pass finishes it"
        );
    }
    assert!(cut_short >= 4, "{cut_short}");
}

/// `repos` as a symbolic link is not followed: what it leads to is not this index's to
/// delete, be it an index that was moved elsewhere or the mirrors.
#[test]
fn nothing_is_deleted_through_a_link_in_the_place_of_the_repositories_directory() {
    let (root, _config) = super::synced("follow-linked-repos");
    let repos = store::index_dir(&root.dir).join("repos");
    let none = Config::parse(HEAD).unwrap();
    let lease = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
    let elsewhere = root.dir.join("elsewhere");
    std::fs::rename(&repos, &elsewhere).unwrap();
    for target in [elsewhere.clone(), root.dir.join("mirrors")] {
        std::os::unix::fs::symlink(&target, &repos).unwrap();
        let before = super::modes_under(&target);
        assert!(before.len() > 3, "{before:?}");
        assert_eq!(sync::remove_unlisted(&root.dir, &none, &lease).unwrap(), 0);
        assert_eq!(super::modes_under(&target), before);
        std::fs::remove_file(&repos).unwrap();
    }
    // The directory itself is gone through as ever.
    std::fs::rename(&elsewhere, &repos).unwrap();
    assert_eq!(
        sync::remove_unlisted(&root.dir, &none, &lease).unwrap(),
        2,
        "the indexed one, and the record of the one that could not be synced"
    );
    assert!(!repos.join("example.test").exists());
}

/// Puts a directory where the vaults' index is written, so that the vault pass fails,
/// or takes it away again.
fn block_vault_index(root: &TestRoot, on: bool) {
    let path = store::vault_index_path(&root.dir);
    if on {
        let _ = std::fs::remove_file(&path);
        std::fs::create_dir_all(path.join("in-the-way")).unwrap();
    } else {
        std::fs::remove_dir_all(&path).unwrap();
    }
}

/// A pass whose vaults could not be indexed deletes no index, as the reference's pass
/// ends at that failure: a repository that is listed again before a pass works is
/// still served. The pass that works deletes.
#[test]
fn a_pass_whose_vaults_fail_deletes_no_index() {
    let (root, _tiny) = two_repositories("follow-vault-fails");
    let one = format!("{HEAD}{}", table("tiny", "[\"HEAD\"]"));
    let both = format!("{one}{}", table("app", "[\"HEAD\"]"));
    write_config(&root, &both);
    let config = Config::load(&root.dir).unwrap();
    let only_tiny = Config::parse(&one).unwrap();
    let app = store::repo_dir(&root.dir, APP);

    // `exograph sync`.
    sync::sync(&root.dir, &config, &sync::SyncOptions::default()).unwrap();
    let whole = super::modes_under(&app);
    block_vault_index(&root, true);
    let report = sync::sync(&root.dir, &only_tiny, &sync::SyncOptions::default()).unwrap();
    assert!(!report.ok());
    let why = report.vault.error.clone().unwrap();
    assert!(why.starts_with("internal: rename to "), "{why}");
    assert!(report.catalog_error.is_none(), "nothing was tried");
    assert_eq!(super::modes_under(&app), whole, "the index is whole");
    block_vault_index(&root, false);
    let report = sync::sync(&root.dir, &only_tiny, &sync::SyncOptions::default()).unwrap();
    assert!(report.ok());
    assert!(!app.exists());

    // The indexer of a server, at the tick that takes up the changed list.
    sync::sync(&root.dir, &config, &sync::SyncOptions::default()).unwrap();
    let whole = super::modes_under(&app);
    let lease = store::Lease::try_acquire(&root.dir).unwrap();
    let (mut indexer, background, follow) = indexer_of(&root, &config, lease);
    indexer.tick();
    assert_eq!(indexer.owed(), (false, 0, false));
    block_vault_index(&root, true);
    write_config(&root, &one);
    indexer.tick();
    assert_eq!(super::modes_under(&app), whole, "the index is whole");
    assert!(indexer.owed().0, "a pass is owed");
    // Listed again while the pass is still owed: it is served, from the index it had.
    write_config(&root, &both);
    indexer.tick();
    assert_eq!(super::modes_under(&app), whole);
    let found = ask_following(
        &root,
        &config,
        (&follow, &background),
        "search",
        r#"{"query":"load","scope":["code"],"mode":"words","verbosity":"concise","limit":10}"#,
    )
    .unwrap();
    assert!(
        exo_json::to_string(&found).contains("src/client.py"),
        "{}",
        exo_json::to_string(&found)
    );
    // Dropped again, and the vaults can be indexed: the pass that works deletes.
    write_config(&root, &one);
    indexer.tick();
    assert_eq!(super::modes_under(&app), whole);
    block_vault_index(&root, false);
    indexer.poll_next_tick();
    indexer.tick();
    assert!(!app.exists());
    assert_eq!(indexer.owed(), (false, 0, false));
}

/// `exograph sync` says so when the index of a repository that is no longer listed
/// could not be deleted, as the reference's report has `catalog_error`.
#[test]
fn a_sync_reports_an_index_it_could_not_delete() {
    let (root, _tiny) = two_repositories("follow-catalog");
    let both = format!(
        "{HEAD}{}{}",
        table("tiny", "[\"HEAD\"]"),
        table("app", "[\"HEAD\"]")
    );
    write_config(&root, &both);
    let config = Config::load(&root.dir).unwrap();
    let report = sync::sync(&root.dir, &config, &sync::SyncOptions::default()).unwrap();
    assert!(report.ok() && report.catalog_error.is_none());
    assert!(
        report.to_json().pointer("/catalog_error").is_none(),
        "left out when there is none"
    );

    let only_tiny = Config::parse(&format!("{HEAD}{}", table("tiny", "[\"HEAD\"]"))).unwrap();
    let app = store::repo_dir(&root.dir, APP);
    if !read_only(&app, true) {
        skipped("an index that a sync cannot delete");
        return;
    }
    let report = sync::sync(&root.dir, &only_tiny, &sync::SyncOptions::default()).unwrap();
    read_only(&app, false);
    assert!(report.repos[0].error.is_none() && report.vault.error.is_none());
    assert!(!report.ok());
    let why = report.catalog_error.clone().unwrap();
    assert!(
        why.starts_with(&format!("internal: remove {}", app.display())),
        "{why}"
    );
    let json = report.to_json();
    assert_eq!(json.pointer("/ok"), Some(&Value::Bool(false)));
    assert_eq!(text(&json, "/catalog_error"), why);
    assert_eq!(heads(&root, APP), 1);

    // The next run deletes it.
    let report = sync::sync(&root.dir, &only_tiny, &sync::SyncOptions::default()).unwrap();
    assert!(report.ok() && report.catalog_error.is_none());
    assert!(!app.exists());
}

/// A lister that cannot ask any remote, with a fetcher of its own as a server's has.
struct Unreachable {
    fetcher: sync::Fetcher,
    asked: usize,
}

impl remote::Lister for Unreachable {
    fn list(
        &mut self,
        _url: &str,
        _prefixes: &[&str],
    ) -> core::result::Result<Option<remote::Listing>, String> {
        self.asked += 1;
        Err("git: the remote hung up".to_string())
    }

    fn fetcher(&mut self) -> Option<&mut sync::Fetcher> {
        Some(&mut self.fetcher)
    }
}

/// A remote that could not be asked once the server was told to stop is not recorded,
/// and no remote after it is asked: a listing that the stop cancelled says nothing
/// about the remote. A server that goes on records each failure.
#[test]
fn a_poll_that_fails_while_the_server_stops_records_nothing() {
    let (root, _tiny) = two_repositories("follow-stopped-poll");
    write_config(
        &root,
        &format!(
            "{HEAD}{}{}",
            table("tiny", "[\"HEAD\"]"),
            table("app", "[\"HEAD\"]")
        ),
    );
    let config = Config::load(&root.dir).unwrap();
    sync::sync(&root.dir, &config, &sync::SyncOptions::default()).unwrap();
    let lease = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
    let repos = store::index_dir(&root.dir).join("repos");
    let before = files_under(&repos);
    let lister_of = |background: &Arc<Background>| {
        let mut fetcher = sync::Fetcher::new();
        fetcher.background = Some(background.clone());
        Unreachable { fetcher, asked: 0 }
    };

    let stopping = Arc::new(Background::default());
    assert!(
        !stopping.stop(std::time::Duration::ZERO),
        "no thread has ended"
    );
    let mut lister = lister_of(&stopping);
    let polled = remote::poll(&root.dir, &config, &lease, &[], &mut lister);
    assert_eq!(lister.asked, 1, "the others are not asked");
    assert!(polled.failed.is_empty() && polled.behind.is_empty());
    assert_eq!(files_under(&repos), before, "nothing was recorded");

    let running = Arc::new(Background::default());
    let mut lister = lister_of(&running);
    let polled = remote::poll(&root.dir, &config, &lease, &[], &mut lister);
    assert_eq!(lister.asked, 2);
    let failed: Vec<&str> = polled.failed.iter().map(|f| f.0.as_str()).collect();
    assert_eq!(failed, [TINY, APP]);
    for id in [TINY, APP] {
        let state = remote::read(&root.dir, id);
        assert_eq!(
            state.error.as_ref().map(|e| e.1.as_str()),
            Some("git: the remote hung up"),
            "{id}"
        );
    }
}

/// A sync whose fetch fails once the server was told to stop is not recorded: the stop
/// may have cancelled the transfer. One of a server that goes on is, and so is one that
/// was given no fetcher whose transfer a stop could cancel.
#[test]
fn a_sync_that_fails_while_the_server_stops_records_nothing() {
    let (root, _tiny) = two_repositories("follow-stopped-sync");
    write_config(&root, &format!("{HEAD}{}", table("tiny", "[\"HEAD\"]")));
    let config = Config::load(&root.dir).unwrap();
    sync::sync(&root.dir, &config, &sync::SyncOptions::default()).unwrap();
    let lease = store::Lease::try_acquire(&root.dir).unwrap().unwrap();
    let repos = store::index_dir(&root.dir).join("repos");
    let before = files_under(&repos);
    // Refused before anything is connected to.
    let mut repo = config.repo(TINY).unwrap().clone();
    repo.url = "https://example.test/acme/tiny.git?query".to_string();
    let recorded = || remote::read(&root.dir, TINY).error.map(|e| e.1);

    let stopping = Arc::new(Background::default());
    assert!(
        !stopping.stop(std::time::Duration::ZERO),
        "no thread has ended"
    );
    let mut fetcher = sync::Fetcher::new();
    fetcher.background = Some(stopping);
    let done = sync::sync_one(&root.dir, &config, &lease, &repo, Some(&mut fetcher));
    let why = done.error.expect("the fetch fails");
    assert!(why.contains("a query or fragment"), "{why}");
    assert_eq!(files_under(&repos), before, "nothing was recorded");

    fetcher.background = Some(Arc::new(Background::default()));
    let done = sync::sync_one(&root.dir, &config, &lease, &repo, Some(&mut fetcher));
    assert_eq!(done.error.as_ref(), Some(&why));
    assert_eq!(recorded(), Some(why), "a server that goes on records it");

    // A sync that works is recorded whoever stops: this one, of a URL the build cannot
    // fetch from, indexes the mirror as it is and ends the failure.
    let stopping = Arc::new(Background::default());
    stopping.stop(std::time::Duration::ZERO);
    fetcher.background = Some(stopping);
    repo.url = "git@example.test:acme/tiny.git".to_string();
    let done = sync::sync_one(&root.dir, &config, &lease, &repo, Some(&mut fetcher));
    assert!(done.error.is_none() && done.unfetched.is_some(), "{done:?}");
    assert_eq!(recorded(), None);

    // Without a fetcher: the mirror is gone.
    std::fs::remove_dir_all(store::mirror_path(&root.dir, TINY)).unwrap();
    let done = sync::sync_one(&root.dir, &config, &lease, &repo, None);
    let why = done.error.expect("there is no mirror");
    assert!(why.contains("has no mirror yet"), "{why}");
    assert_eq!(recorded(), Some(why));
}

/// A pass that a poll started and that could not do all its work leaves a full pass
/// owed, as a first pass that failed does (the reference's `Indexer::poll`).
#[test]
fn a_poll_pass_that_fails_leaves_a_full_pass_owed() {
    let (root, mut tiny) = two_repositories("follow-poll-owed");
    let one = table("tiny", "[\"HEAD\"]");
    write_config(&root, &format!("{HEAD}{one}"));
    let config = Config::load(&root.dir).unwrap();
    let lease = store::Lease::try_acquire(&root.dir).unwrap();
    let (mut indexer, _background, _follow) = indexer_of(&root, &config, lease);
    indexer.tick();
    assert_eq!(indexer.owed(), (false, 0, false));

    // What another holder left of a repository nobody lists, where it cannot be
    // deleted; and the mirror moves, so that the next poll finds work.
    let gone = store::repo_dir(&root.dir, "example.test/acme/gone");
    std::fs::create_dir_all(&gone).unwrap();
    std::fs::write(gone.join("state"), "x").unwrap();
    if !read_only(&gone, true) {
        skipped("a poll whose pass cannot delete an index");
        return;
    }
    let alex = "Alex Example <alex@example.test>";
    let next = tiny.commit(&[("more.txt", b"more\n")], &[], alex, "More");
    tiny.set_ref("refs/heads/main", &next);
    indexer.poll_next_tick();
    indexer.tick();
    assert_eq!(
        store::read_state(&root.dir, TINY).unwrap().heads[0].commit,
        next,
        "the repository that was behind was synced"
    );
    assert!(gone.join("state").is_file());
    assert_eq!(indexer.owed(), (true, 0, false), "a full pass is owed");

    // It waits for the poll, and then does what was left.
    read_only(&gone, false);
    indexer.tick();
    assert!(gone.join("state").is_file(), "waits for the poll");
    indexer.poll_next_tick();
    indexer.tick();
    assert!(!gone.exists());
    assert_eq!(indexer.owed(), (false, 0, false));
}

/// The waits of a repository that keeps failing (the reference's `Indexer::backoff`):
/// a poll of any length gives a time that can be added to now.
#[test]
fn a_failing_repository_waits_also_under_the_longest_poll() {
    use crate::indexer::{LONGEST_POLL_SECONDS, backoff_seconds};
    assert_eq!(LONGEST_POLL_SECONDS, 31_536_000);
    for (poll, count, wait) in [
        (0u64, 0u32, 1u64),
        (1, 0, 1),
        (60, 0, 60),
        (60, 1, 120),
        (60, 3, 480),
        (60, 4, 900),
        (60, u32::MAX, 900),
        (5_000, 0, 5_000),
        (5_000, 9, 5_000),
        (LONGEST_POLL_SECONDS, 0, LONGEST_POLL_SECONDS),
        (LONGEST_POLL_SECONDS + 1, 0, LONGEST_POLL_SECONDS),
        (u64::MAX, 0, LONGEST_POLL_SECONDS),
        (u64::MAX, 40, LONGEST_POLL_SECONDS),
    ] {
        assert_eq!(backoff_seconds(poll, count), wait, "{poll} {count}");
    }

    let (root, _tiny) = two_repositories("follow-long-poll");
    write_config(&root, &format!("{HEAD}{}", table("absent", "[\"HEAD\"]")));
    let mut config = Config::load(&root.dir).unwrap();
    config.poll_seconds = u64::MAX;
    let lease = store::Lease::try_acquire(&root.dir).unwrap();
    let (mut indexer, _background, _follow) = indexer_of(&root, &config, lease);
    indexer.tick();
    assert_eq!(indexer.failures(ABSENT), 1);
    assert_eq!(
        indexer.backing_off(),
        vec![ABSENT.to_string()],
        "it waits, and is not tried at every tick"
    );
    indexer.tick();
    assert_eq!(indexer.failures(ABSENT), 1);
}

static OWED_LOG: std::sync::Mutex<Vec<String>> = std::sync::Mutex::new(Vec::new());

fn owed_log(line: &str) {
    OWED_LOG.lock().unwrap().push(line.to_string());
}

/// A failing repository whose refs change is tried at that tick also when the tick
/// makes a pass that was owed (the vaults of the last one could not be indexed): the
/// edit ends its wait, and the owed pass leaves out only what still waits. Without an
/// edit it waits, owed pass or not. The poll is minutes away throughout.
#[test]
fn a_failing_repository_whose_refs_change_is_tried_by_the_pass_that_is_owed() {
    const LATER: &str = "example.test/acme/later";
    let (root, _tiny) = two_repositories("follow-owed-failing");
    let text = |tiny_refs: &str, later_refs: &str| {
        format!(
            "{HEAD}{}{}",
            table("tiny", tiny_refs),
            table("later", later_refs)
        )
    };
    let (one, two) = ("[\"HEAD\"]", "[\"HEAD\", \"feature\"]");
    write_config(&root, &text(one, one));
    let config = Config::load(&root.dir).unwrap();
    let lease = store::Lease::try_acquire(&root.dir).unwrap();
    let background = Arc::new(Background::default());
    let follow = Arc::new(exo_cli::Follow::new(&root.dir, &config));
    let mut indexer = Indexer::sharing(
        &root.dir,
        &config,
        background,
        lease,
        local(),
        owed_log,
        follow,
    );
    let failed = "could not sync example.test/acme/later: ";
    let no_vault = "could not index the vault: ";
    let tick = |indexer: &mut Indexer<FakeRemote>| {
        indexer.tick();
        std::mem::take(&mut *OWED_LOG.lock().unwrap()).join("\n")
    };

    // It has no mirror: it fails and waits, and the pass is done.
    let said = tick(&mut indexer);
    assert!(said.contains(failed), "{said}");
    assert_eq!(indexer.failures(LATER), 1);
    assert_eq!(indexer.owed(), (false, 0, false));

    // Another repository changes and the vaults cannot be indexed: a pass is owed.
    block_vault_index(&root, true);
    write_config(&root, &text(two, one));
    let said = tick(&mut indexer);
    assert!(said.contains(no_vault) && !said.contains(failed), "{said}");
    assert!(indexer.owed().0);
    assert_eq!(
        heads(&root, TINY),
        2,
        "the repository that changed was synced"
    );
    // Without an edit it waits, owed pass or not.
    let said = tick(&mut indexer);
    assert!(!said.contains(failed), "{said}");
    assert!(indexer.owed().0);
    assert_eq!(indexer.failures(LATER), 1);

    // Its refs alone change: the pass that is owed tries it, at that tick.
    block_vault_index(&root, false);
    write_config(&root, &text(two, two));
    let said = tick(&mut indexer);
    assert!(said.contains(failed) && !said.contains(no_vault), "{said}");
    assert_eq!(indexer.failures(LATER), 1, "counted from the edit");
    assert_eq!(indexer.owed(), (false, 0, false));

    // The same again, and now its mirror is there: the owed pass indexes it.
    block_vault_index(&root, true);
    write_config(&root, &text(one, two));
    let said = tick(&mut indexer);
    assert!(said.contains(no_vault) && !said.contains(failed), "{said}");
    assert!(indexer.owed().0);
    copy_tree(
        &root.dir.join("mirrors/example.test/acme/app.git"),
        &root.dir.join("mirrors/example.test/acme/later.git"),
    );
    let said = tick(&mut indexer);
    assert!(!said.contains(failed), "{said}");
    assert_eq!(heads(&root, LATER), 0, "it waits though its mirror came");
    block_vault_index(&root, false);
    write_config(&root, &text(one, one));
    let said = tick(&mut indexer);
    assert!(!said.contains("could not"), "{said}");
    assert_eq!(heads(&root, LATER), 1);
    assert_eq!(indexer.failures(LATER), 0);
    assert_eq!(indexer.owed(), (false, 0, false));
}

/// The pause between the two looks of a confirmation is taken by an indexer as a
/// server makes it (the tests below put an edit in its place): the reference's 50 ms.
#[test]
fn a_confirmation_waits_between_its_two_looks() {
    let (root, config) = super::synced("follow-confirm-pause");
    let lease = store::Lease::try_acquire(&root.dir).unwrap();
    let (mut indexer, background, _follow) = indexer_of(&root, &config, lease);
    assert_eq!(exo_cli::CONFIG_SETTLE, std::time::Duration::from_millis(50));
    for _ in 0..2 {
        let started = std::time::Instant::now();
        assert!(indexer.confirm_lease());
        let took = started.elapsed();
        assert!(took >= exo_cli::CONFIG_SETTLE, "{took:?}");
        assert!(background.is_indexer());
    }
}

/// Appends a repository to the config of `root_dir`: an edit between the two looks.
fn add_app_between(root_dir: &std::path::Path) {
    let path = root_dir.join("exograph.toml");
    let text = std::fs::read_to_string(&path).unwrap();
    std::fs::write(&path, format!("{text}{}", table("app", "[\"HEAD\"]"))).unwrap();
}

/// Breaks the config of `root_dir` between the two looks.
fn break_between(root_dir: &std::path::Path) {
    let path = root_dir.join("exograph.toml");
    let text = std::fs::read_to_string(&path).unwrap();
    std::fs::write(&path, format!("{text}[[repo]]\n")).unwrap();
}

fn nothing_between(_root_dir: &std::path::Path) {}

/// Deletes the lock file between the two looks, as `rm -rf index/` does: the lease is
/// lost, and the looks agree all the same.
fn lose_lease_between(root_dir: &std::path::Path) {
    std::fs::remove_file(store::index_dir(root_dir).join("sync.lock")).unwrap();
}

/// Every file under `top` with what it holds, in order.
fn files_under(top: &std::path::Path) -> Vec<(std::path::PathBuf, Vec<u8>)> {
    let mut out = Vec::new();
    for path in paths_under(top) {
        if path.is_file() {
            let bytes = std::fs::read(&path).unwrap();
            out.push((path, bytes));
        }
    }
    out
}

/// A tick that takes the lease needs both looks at the config to agree before the
/// process is the indexer: an edit in the pause between them puts it off to a later
/// tick, and nothing is indexed or deleted before. The root has the index of a
/// repository that the first look does not list, from a holder before: it is what a
/// deletion after one look would take.
#[test]
fn a_tick_takes_the_lease_only_when_both_looks_agree() {
    let (root, _tiny) = two_repositories("follow-two-looks");
    let one = format!("{HEAD}{}", table("tiny", "[\"HEAD\"]"));
    let both = format!("{one}{}", table("app", "[\"HEAD\"]"));
    write_config(&root, &both);
    let before = Config::load(&root.dir).unwrap();
    sync::sync(&root.dir, &before, &sync::SyncOptions::default()).unwrap();
    let repos = store::index_dir(&root.dir).join("repos");
    let seeded = files_under(&repos);
    assert_eq!((heads(&root, TINY), heads(&root, APP)), (1, 1));
    write_config(&root, &one);
    let config = Config::load(&root.dir).unwrap();
    let (mut indexer, background, follow) = indexer_of(&root, &config, None);
    let role = |follow: &Arc<exo_cli::Follow>, background: &Arc<Background>| {
        let status = ask_following(&root, &config, (follow, background), "status", "{}").unwrap();
        text(&status, "/server/role")
    };

    // The list changes between the looks: both were of a good file, and they differ.
    indexer.between_looks(add_app_between);
    indexer.tick();
    assert!(!indexer.has_lease() && !background.is_indexer());
    assert!(indexer.owed().0, "no pass was made");
    assert_eq!(files_under(&repos), seeded, "nothing is deleted or indexed");
    assert!(
        store::Lease::try_acquire(&root.dir).unwrap().is_some(),
        "the lease is free"
    );
    assert_eq!(role(&follow, &background), "reader");

    // The file goes bad between the looks.
    indexer.between_looks(break_between);
    indexer.tick();
    assert!(!indexer.has_lease() && !background.is_indexer());
    assert_eq!(files_under(&repos), seeded);

    // The looks agree on a list without the other repository, and the lease goes
    // between them. The pass that follows deletes nothing: what is at those paths may
    // be the next holder's. (What it indexes it may write once more: "Atomicity" in
    // NOTES.md.)
    write_config(&root, &one);
    let vault = [
        store::vault_index_path(&root.dir),
        store::vault_stamp_path(&root.dir),
    ];
    for file in &vault {
        std::fs::remove_file(file).unwrap();
    }
    indexer.between_looks(lose_lease_between);
    indexer.tick();
    assert!(
        !indexer.has_lease() && !background.is_indexer(),
        "a process whose lease went in the pause is not the indexer"
    );
    assert_eq!(role(&follow, &background), "reader");
    assert_eq!(
        files_under(&repos),
        seeded,
        "nothing is deleted without the lease"
    );
    assert!(
        !vault[0].exists() && !vault[1].exists(),
        "not even a vault pass"
    );
    assert!(indexer.owed().0, "no pass was made");

    // Both looks find the same good file: the process indexes, by the list of the
    // file, at that one tick.
    write_config(&root, &both);
    indexer.between_looks(nothing_between);
    indexer.tick();
    assert!(indexer.has_lease() && background.is_indexer());
    assert!(vault[0].is_file() && vault[1].is_file());
    assert_eq!((heads(&root, TINY), heads(&root, APP)), (1, 1));
    assert_eq!(indexer.owed(), (false, 0, false));
    assert_eq!(role(&follow, &background), "indexer");

    // A holder that was confirmed is not asked again at each tick.
    indexer.between_looks(break_between);
    indexer.tick();
    assert!(indexer.has_lease() && background.is_indexer());
}

/// The same on a root with no index yet: nothing is indexed before both looks agree.
/// (An index that is there already would hide a sync that came too early: it would
/// write the same files again.)
#[test]
fn a_tick_indexes_nothing_before_both_looks_agree() {
    let (root, _tiny) = two_repositories("follow-two-looks-empty");
    let one = format!("{HEAD}{}", table("tiny", "[\"HEAD\"]"));
    write_config(&root, &one);
    let config = Config::load(&root.dir).unwrap();
    let (mut indexer, background, _follow) = indexer_of(&root, &config, None);
    let index = store::index_dir(&root.dir);
    let nothing_yet = |what: &str| {
        assert_eq!((heads(&root, TINY), heads(&root, APP)), (0, 0), "{what}");
        assert!(
            !index.join("repos").exists() && !index.join("vault").exists(),
            "{what}"
        );
    };

    // The list changes between the looks: both were of a good file, and they differ.
    indexer.between_looks(add_app_between);
    indexer.tick();
    assert!(!indexer.has_lease() && !background.is_indexer());
    assert!(indexer.owed().0, "no pass was made");
    nothing_yet("the list changed");
    assert!(
        store::Lease::try_acquire(&root.dir).unwrap().is_some(),
        "the lease is free"
    );

    // The file goes bad between the looks.
    indexer.between_looks(break_between);
    indexer.tick();
    assert!(!indexer.has_lease() && !background.is_indexer());
    nothing_yet("the file went bad");

    // The lease goes between two looks that agree.
    write_config(&root, &one);
    indexer.between_looks(lose_lease_between);
    indexer.tick();
    assert!(!indexer.has_lease() && !background.is_indexer());
    nothing_yet("the lease went");

    // Both looks find the same good file: the process indexes, by the list of the file.
    write_config(&root, &format!("{one}{}", table("app", "[\"HEAD\"]")));
    indexer.between_looks(nothing_between);
    indexer.tick();
    assert!(indexer.has_lease() && background.is_indexer());
    assert_eq!((heads(&root, TINY), heads(&root, APP)), (1, 1));
    assert_eq!(indexer.owed(), (false, 0, false));

    // A holder that was confirmed is not asked again at each tick.
    indexer.between_looks(break_between);
    indexer.tick();
    assert!(indexer.has_lease() && background.is_indexer());
}

/// A session opens a repository anew when its index has other heads, also when the
/// state file kept its length and its time (the reference compares the heads too).
#[test]
fn a_view_is_opened_anew_when_the_heads_changed_under_the_same_stamp() {
    let (root, config) = super::synced("follow-same-stamp");
    let mut views = store::Views::new();
    let first = views.repo(&root.dir, &config, TINY).unwrap().heads.clone();
    assert_eq!(first.len(), 2);
    let path = store::repo_dir(&root.dir, TINY).join("state");
    let before = std::fs::metadata(&path).unwrap();
    // The same two heads, the other one first: a file of the same length.
    let mut state = store::read_state(&root.dir, TINY).unwrap();
    state.heads.swap(0, 1);
    store::write_state(&root.dir, TINY, &state).unwrap();
    let file = std::fs::File::options().write(true).open(&path).unwrap();
    file.set_modified(before.modified().unwrap()).unwrap();
    drop(file);
    let after = std::fs::metadata(&path).unwrap();
    assert_eq!(
        (after.len(), after.modified().unwrap()),
        (before.len(), before.modified().unwrap())
    );
    let now = views.repo(&root.dir, &config, TINY).unwrap().heads.clone();
    assert_eq!(now, state.heads);
    assert_ne!(now, first);
}

/// A failing `status` says that the config is not in force, in the message of the
/// failure itself. This build's `status` reads what it can and counts the rest, so it
/// takes a root that cannot be resolved to make it fail: one with no name.
#[test]
fn a_status_that_fails_says_that_the_config_is_not_in_force() {
    let (root, config) = super::synced("follow-failing-status");
    let caller = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
    let args = object(r#"{"verbosity":"concise"}"#);
    let status = |tools: &mut Tools, root_dir: &std::path::Path| {
        tools
            .run(
                "status",
                &args,
                &args,
                Some(&caller),
                None,
                root_dir,
                &config,
            )
            .unwrap()
    };
    let nowhere = std::path::Path::new("");
    let mut tools = Tools::new();
    assert!(status(&mut tools, &root.dir).is_ok());
    let plain = status(&mut tools, nowhere).unwrap_err();
    assert_eq!(plain.code, "internal", "{}", plain.message);
    assert!(
        plain.message.starts_with("internal: open the root: "),
        "{}",
        plain.message
    );

    let why = "config: exograph.toml: TOML parse error at line 3, column 1";
    tools.refused_config(Some(why));
    let noted = status(&mut tools, nowhere).unwrap_err();
    assert_eq!(noted.code, "internal");
    assert_eq!(
        noted.message,
        format!("{}; the config is not in force: {why}", plain.message)
    );
    // An answer has `config_error` for it, and a failure without a refusal no note.
    assert_eq!(
        text(
            &status(&mut tools, &root.dir).unwrap(),
            "/server/config_error"
        ),
        why
    );
    tools.refused_config(None);
    assert_eq!(
        status(&mut tools, nowhere).unwrap_err().message,
        plain.message
    );
}
