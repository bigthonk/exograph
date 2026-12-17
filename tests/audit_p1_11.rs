//! Audit P1, check 1.11: nondeterministic output, on commit b0ae803.
//!
//! The question: does any answer of the server, or any message it prints, depend on
//! something other than its input: the order a hash map iterates in (different in every
//! process), the order a directory lists in (different on every file system), the clock
//! or a thread schedule?
//!
//! An ignored test named `p1_11_<n>_...` is the reproducer of finding P1-11-<n>. It
//! asserts the correct behaviour, so it FAILS on this commit until the finding is fixed.
//! An ordinary test is evidence for a pass: a hostile or stress case the code already
//! handles correctly.
//!
//! The answers of the eight tools on a fixed root, 20 times in new processes and 20
//! times after a rebuild of the index, are compared by
//! `docs/audits/2026-12-p1-evidence/11-answers.sh`.
//!
//! ```sh
//! cargo test --locked --test audit_p1_11                 # the evidence: passes
//! cargo test --locked --test audit_p1_11 -- --ignored    # the reproducers: fail
//! ```

use std::path::Path;
use std::process::Command;

use exograph::git::testkit::TestRepo;
use exograph::mcp::call_tool;
use exograph::store::testkit::{self, AGENT, TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, sync_all};
use serde_json::{Value, json};

/// The binary, run with a home of its own so no configuration of the machine reaches
/// git.
fn exograph(home: &Path) -> Command {
    let mut command = Command::new(env!("CARGO_BIN_EXE_exograph"));
    command
        .env("HOME", home)
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .env("GIT_CONFIG_GLOBAL", "/dev/null");
    command
}

/// Ids of credential files, given in sorted order. Eight of them, so that a listing
/// that happens to come out sorted by chance is unlikely (one in 40,320).
const IDS: [&str; 8] = [
    "0000000000aa",
    "0000000000bb",
    "0000000000cc",
    "0000000000dd",
    "0000000000ee",
    "0000000000ff",
    "111111111111",
    "222222222222",
];

/// A root of one person with a `credentials/` directory that holds one file per id of
/// `ids`, each not a credential, created in the order given.
fn root_with_bad_credentials(dir: &Path, ids: &[&str]) {
    std::fs::create_dir_all(dir.join("credentials")).unwrap();
    std::fs::write(
        dir.join("exograph.toml"),
        "schema = 2\norganisation = \"example\"\n\n[people.alex]\n",
    )
    .unwrap();
    for id in ids {
        std::fs::write(
            dir.join("credentials").join(format!("{id}.json")),
            "not json\n",
        )
        .unwrap();
    }
}

/// The ids that `exograph credential list` reports skipping, in the order it prints them.
fn skipped_ids(root: &Path, home: &Path) -> Vec<String> {
    let out = exograph(home)
        .args(["credential", "list", "--root"])
        .arg(root)
        .output()
        .unwrap();
    assert!(out.status.success(), "{out:?}");
    String::from_utf8(out.stderr)
        .unwrap()
        .lines()
        .filter(|line| line.starts_with("exograph: skipped:"))
        .map(|line| {
            IDS.iter()
                .find(|id| line.contains(&format!("{id}.json")))
                .map(|id| id.to_string())
                .unwrap_or_else(|| line.to_string())
        })
        .collect()
}

/// P1-11-1. `exograph credential list` reports each credential file it cannot read, on
/// standard error, in the order the file system lists `credentials/` (APFS by a hash of
/// the name, ext4 by a hash seeded per file system, tmpfs newest first). The same root
/// prints its messages in a different order on another machine, or after a copy. The
/// credentials it lists on standard output are sorted; the skipped ones should be too.
#[test]
fn p1_11_1_credential_list_reports_unreadable_files_in_a_fixed_order() {
    let tmp = tempfile::tempdir().unwrap();
    let root = tmp.path().join("root");
    // Created newest-name first, so a file system that lists by creation order does
    // not hide the defect either.
    let reversed: Vec<&str> = IDS.iter().rev().copied().collect();
    root_with_bad_credentials(&root, &reversed);
    assert_eq!(
        skipped_ids(&root, tmp.path()),
        IDS,
        "the skipped credential files are reported in directory order, not sorted"
    );
}

/// The ordinary output of `exograph credential list`, the credentials themselves, is
/// sorted (by creation time, then id) and the same on every run, whatever order the
/// directory lists in.
#[test]
fn credential_list_prints_credentials_in_a_fixed_order() {
    let tmp = tempfile::tempdir().unwrap();
    let root = tmp.path().join("root");
    root_with_bad_credentials(&root, &[]);
    for _ in 0..4 {
        let out = exograph(tmp.path())
            .args(["credential", "issue", "--root"])
            .arg(&root)
            .args(["--as", "person:alex"])
            .output()
            .unwrap();
        assert!(out.status.success(), "{out:?}");
    }
    let list = || {
        let out = exograph(tmp.path())
            .args(["credential", "list", "--root"])
            .arg(&root)
            .output()
            .unwrap();
        assert!(out.status.success(), "{out:?}");
        out.stdout
    };
    let first = list();
    let listed: Value = serde_json::from_slice(&first).unwrap();
    // `created` is RFC 3339 in UTC, which sorts as the time does.
    let keys: Vec<(String, String)> = listed
        .as_array()
        .unwrap()
        .iter()
        .map(|c| {
            let field = |name: &str| c[name].as_str().unwrap_or_default().to_string();
            (field("created"), field("id"))
        })
        .collect();
    assert_eq!(keys.len(), 4, "{listed}");
    let mut sorted = keys.clone();
    sorted.sort();
    assert_eq!(keys, sorted, "{listed}");
    for _ in 0..4 {
        assert_eq!(list(), first);
    }
}

// ---------------------------------------------------------------------------
// The answers of the tools
// ---------------------------------------------------------------------------

/// Notes of the vault: several with the same words, titles and links, so that ranking,
/// grouping and link resolution meet ties.
const NOTES: [(&str, &str); 6] = [
    (
        "decisions/caps.md",
        "---\ntitle: Retry caps\ntype: decision\n---\n# Retry caps\n\n## Observations\n\n- [decision] Retries are capped at three #stated (by:alex 2026-09-14) (unsourced - owner fiat, sync) (2026-09-14)\n- [fact] Retries are logged #stated (by:alex 2026-09-15) (unsourced - owner fiat, sync) (2026-09-15)\n\n## Relations\n\n- relates_to [[Retry note]]\n- relates_to [[Zeta]]\n",
    ),
    (
        "notes/zeta.md",
        "---\ntitle: Zeta\n---\n# Zeta\n\n## Observations\n\n- [fact] Retries retry #stated (by:alex 2026-10-01) (unsourced - owner fiat, notebook) (2026-10-01)\n\n## Relations\n\n- relates_to [[Retry caps]]\n",
    ),
    (
        "notes/alpha.md",
        "---\ntitle: Retry note\n---\n# Retry note\n\n## Observations\n\n- [fact] Retries retry #stated (by:alex 2026-10-01) (unsourced - owner fiat, notebook) (2026-10-01)\n\n## Relations\n\n- relates_to [[Retry caps]]\n",
    ),
    (
        "notes/beta.md",
        "---\ntitle: Retry note\n---\n# Retry note\n\n## Observations\n\n- [fact] Retries retry #stated (by:alex 2026-10-01) (unsourced - owner fiat, notebook) (2026-10-01)\n",
    ),
    (
        "a/b/c/deep.md",
        "# Deep\n\n## Observations\n\n- [fact] Retries retry #stated (by:alex 2026-10-02) (unsourced - owner fiat, notebook) (2026-10-02)\n",
    ),
    (
        "Upper/Case.md",
        "# Case\n\n## Observations\n\n- [fact] Retries retry #stated (by:alex 2026-10-02) (unsourced - owner fiat, notebook) (2026-10-02)\n",
    ),
];

/// The calls compared: every read tool, with ties in ranking, grouping and links.
fn calls() -> Vec<(&'static str, Value)> {
    let repo = "example.test/acme/payments";
    vec![
        ("search", json!({"query": "retries"})),
        (
            "search",
            json!({"query": "retries", "scope": ["notes"], "verbosity": "detailed"}),
        ),
        (
            "search",
            json!({"query": "retries", "scope": ["notes"], "limit": 2}),
        ),
        (
            "search",
            json!({"query": "retry", "scope": ["code"], "mode": "literal", "limit": 200}),
        ),
        ("search", json!({"query": "retry", "group_by": "path"})),
        (
            "search",
            json!({"query": "retries", "group_by": "author", "scope": ["notes"]}),
        ),
        ("read", json!({"note": "Retry caps"})),
        ("read", json!({"note": "Retry note"})),
        ("symbol", json!({"op": "definitions", "name": "issue"})),
        ("symbol", json!({"op": "references", "name": "retry"})),
        (
            "symbol",
            json!({"op": "callers", "name": "retry", "depth": 3}),
        ),
        ("map", json!({})),
        ("map", json!({"node": repo, "verbosity": "detailed"})),
        ("history", json!({"op": "log", "repo": [repo]})),
        ("history", json!({"op": "activity", "group_by": "path"})),
        ("links", json!({"note": "Retry caps", "depth": 2})),
        ("links", json!({"repo": repo, "depth": 2})),
        ("status", json!({})),
    ]
}

/// One upstream repository: names defined in several files and called from several,
/// so that definitions, references and callers have many rows of the same rank.
fn upstream(dir: &Path) -> TestRepo {
    let mut repo = TestRepo::init(dir);
    repo.write(
        "src/refund.rs",
        "pub fn retry(n: u64) -> u64 { n }\npub fn issue() -> u64 { retry(1) }\n",
    );
    repo.write(
        "src/retry.rs",
        "use crate::refund::retry;\npub fn issue() -> u64 { retry(2) + retry(3) }\n",
    );
    repo.write(
        "src/b.rs",
        "pub fn issue() -> u64 { crate::refund::retry(4) }\n",
    );
    repo.write(
        "src/a.rs",
        "pub fn issue() -> u64 { crate::refund::retry(5) }\n",
    );
    repo.commit("payments");
    repo.write("src/z.rs", "pub fn retry() {}\n");
    repo.commit("more retries");
    repo
}

/// A root that mirrors `upstream`, with the notes of [`NOTES`] written in `order`,
/// synced.
fn synced_root(dir: &Path, upstream: &TestRepo, order: &[usize]) -> TestRoot {
    let t = TestRoot::new(dir, &[("example.test/acme/payments", upstream)]);
    for &i in order {
        t.write_note(NOTES[i].0, NOTES[i].1);
    }
    let lease = t.lease();
    assert!(
        sync_all(&t.root, &lease, &SyncOptions::default())
            .unwrap()
            .ok()
    );
    drop(lease);
    t
}

/// Every answer of [`calls`], each from a new session.
fn answers(t: &TestRoot) -> Vec<String> {
    calls()
        .iter()
        .map(|(tool, args)| {
            drop(wait_for_lease(&t.root));
            let mut ctx = testkit::open(t.root.clone(), Some(AGENT.to_string()), false).unwrap();
            match call_tool(&mut ctx, tool, args) {
                Ok(v) => serde_json::to_string(&v).unwrap(),
                Err(e) => format!("error {}: {e:?}", e.code()),
            }
        })
        .collect()
}

/// Each answer is the same bytes in ten sessions of one process (each hash map of
/// each session has keys of its own, so each iterates in another order), and the same
/// on a second root that holds the same notes written in the opposite order (so its
/// directories list in another order on file systems that list by creation).
/// `status` is left out of the comparison between roots: it says when each was synced.
#[test]
fn answers_do_not_depend_on_hash_order_or_on_the_order_notes_were_written() {
    let tmp = tempfile::tempdir().unwrap();
    let repo = upstream(&tmp.path().join("upstream"));
    let forward: Vec<usize> = (0..NOTES.len()).collect();
    let backward: Vec<usize> = forward.iter().rev().copied().collect();
    let a = synced_root(&tmp.path().join("a"), &repo, &forward);
    let b = synced_root(&tmp.path().join("b"), &repo, &backward);

    let first = answers(&a);
    // Every call answers, but the read of a title two notes share, which is refused
    // with both candidates.
    for (i, answer) in first.iter().enumerate() {
        assert_eq!(answer.starts_with("error"), i == 7, "call {i}: {answer}");
    }
    for _ in 0..9 {
        assert_eq!(answers(&a), first);
    }
    let names = calls();
    for (i, (answer_b, answer_a)) in answers(&b).iter().zip(&first).enumerate() {
        if names[i].0 != "status" {
            assert_eq!(answer_b, answer_a, "call {i} {:?}", names[i]);
        }
    }
}

/// A new index of the same root gives the same answers byte for byte (`status`
/// without the times it reports).
#[test]
fn a_rebuilt_index_gives_the_same_answers() {
    let tmp = tempfile::tempdir().unwrap();
    let repo = upstream(&tmp.path().join("upstream"));
    let order: Vec<usize> = (0..NOTES.len()).collect();
    let t = synced_root(&tmp.path().join("root"), &repo, &order);
    let names = calls();
    let before = answers(&t);
    for _ in 0..2 {
        std::fs::remove_dir_all(t.root.dir().join("index")).unwrap();
        let lease = t.lease();
        assert!(
            sync_all(&t.root, &lease, &SyncOptions::default())
                .unwrap()
                .ok()
        );
        drop(lease);
        for (i, (after, before)) in answers(&t).iter().zip(&before).enumerate() {
            if names[i].0 != "status" {
                assert_eq!(after, before, "call {i} {:?}", names[i]);
            }
        }
    }
}
