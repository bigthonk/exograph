//! The foundation, end to end and from the outside: a fixture repository, a root with an
//! `exograph.toml`, one sync, and what must then be on disk. Uses only the crate's public
//! interface and the built binary.

use std::path::Path;
use std::process::Command;

use exograph::error::Error;
use exograph::git::Mirror;
use exograph::git::testkit::TestRepo;
use exograph::store::db::{CATALOG_SQL, SHARD_SQL};
use exograph::store::{Catalog, Lease, RepoView, Root, Shard, SyncOptions, heads, sync_all};
use exograph::util::Oid;

const REPO_ID: &str = "example.test/acme/payments";

fn fixture_repo(dir: &Path) -> TestRepo {
    let mut repo = TestRepo::init(dir);
    repo.write(
        "Cargo.toml",
        "[package]\nname = \"payments\"\nversion = \"0.1.0\"\n",
    );
    repo.write(
        "src/price.rs",
        "pub struct PricingClient;\n\nimpl PricingClient {\n    pub fn price(&self) -> u32 {\n        1\n    }\n}\n",
    );
    repo.commit("Add the pricing client");
    repo.write(
        "docs/pricing.md",
        "# Pricing\n\nPrices come from the client.\n",
    );
    repo.commit("Describe pricing\n\nCo-Authored-By: Example Bot <bot@example.test>");
    repo
}

fn write_config(root_dir: &Path, repo: &TestRepo) {
    std::fs::create_dir_all(root_dir).unwrap();
    let config = format!(
        r#"schema       = 2
organisation = "alex"

[[repo]]
url  = {url:?}
refs = ["HEAD"]
id   = "{REPO_ID}"

[people.alex]

[agents.claude-code]
kind  = "ai"
owner = "person:alex"

[legacy]
alex = "human"
"#,
        url = repo.url()
    );
    std::fs::write(root_dir.join("exograph.toml"), config).unwrap();
}

#[test]
fn contract_files_load_as_they_are() {
    let conn = rusqlite::Connection::open_in_memory().unwrap();
    conn.execute_batch(SHARD_SQL).unwrap();
    let conn = rusqlite::Connection::open_in_memory().unwrap();
    conn.execute_batch(CATALOG_SQL).unwrap();

    let tools: serde_json::Value = serde_json::from_str(exograph::mcp::TOOLS_V2_JSON).unwrap();
    assert_eq!(tools["tools"].as_object().unwrap().len(), 8);
    assert_eq!(exograph::mcp::tool_defs().unwrap().len(), 8);
}

/// A release build panics on integer overflow, as debug and test builds do, so a wrap
/// becomes a caught error (a tool call answers `internal`) instead of a silently wrong
/// number. The release profile is not built by the test suite, so this reads the
/// manifest.
#[test]
fn the_release_profile_checks_integer_overflow() {
    let manifest =
        std::fs::read_to_string(Path::new(env!("CARGO_MANIFEST_DIR")).join("Cargo.toml")).unwrap();
    let manifest: toml::Table = manifest.parse().unwrap();
    let checks = manifest
        .get("profile")
        .and_then(|p| p.get("release"))
        .and_then(|r| r.get("overflow-checks"))
        .and_then(toml::Value::as_bool);
    assert_eq!(checks, Some(true), "[profile.release] overflow-checks");
}

#[test]
fn sync_builds_the_mirror_the_shard_and_the_catalog() {
    let tmp = tempfile::tempdir().unwrap();
    let repo = fixture_repo(&tmp.path().join("upstream/payments"));
    let root_dir = tmp.path().join("root");
    write_config(&root_dir, &repo);

    let root = Root::open(&root_dir).unwrap();
    assert_eq!(root.config.repos[0].id, REPO_ID);
    let lease = Lease::try_acquire(&root)
        .unwrap()
        .expect("the lease is free");
    let report = sync_all(&root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:?}");
    assert_eq!(report.repos.len(), 1);
    assert_eq!(report.repos[0].refs[0].new_head, repo.head());

    // The mirror exists and is a bare repository holding the fixture's head.
    let mirror_path = root.mirror_path(REPO_ID);
    assert_eq!(
        mirror_path,
        root_dir.join("mirrors/example.test/acme/payments.git")
    );
    assert!(mirror_path.join("HEAD").is_file());
    assert!(mirror_path.join("objects").is_dir());
    let mirror = Mirror::open(&mirror_path).unwrap();
    assert_eq!(mirror.resolve_ref("HEAD").unwrap().commit, repo.head());

    // The shard exists and has a head row for the tracked ref.
    let shard_path = root.shard_path(REPO_ID);
    assert_eq!(
        shard_path,
        root_dir.join("index/shards/example.test/acme/payments-v1.sqlite")
    );
    assert!(shard_path.is_file());
    let shard = Shard::open_ro(&root, REPO_ID).unwrap();
    let (ref_name, commit): (String, Oid) = shard
        .conn
        .query_row("SELECT ref_name, commit_oid FROM head", [], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })
        .unwrap();
    assert_eq!(ref_name, "refs/heads/main");
    assert_eq!(commit, repo.head());
    assert_eq!(heads(&shard.conn).unwrap().len(), 1);

    // Its tree rows are the files at that head, each pointing at a blob row.
    let mut stmt = shard
        .conn
        .prepare("SELECT t.path, b.oid, b.bytes FROM tree t JOIN blob b ON b.id = t.blob_id ORDER BY t.path")
        .unwrap();
    let files: Vec<(String, Oid, i64)> = stmt
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))
        .unwrap()
        .collect::<rusqlite::Result<_>>()
        .unwrap();
    let paths: Vec<&str> = files.iter().map(|f| f.0.as_str()).collect();
    assert_eq!(paths, ["Cargo.toml", "docs/pricing.md", "src/price.rs"]);
    for (path, oid, bytes) in &files {
        let content = mirror.blob(oid).unwrap();
        assert_eq!(content.len() as i64, *bytes, "{path}");
        assert_eq!(
            mirror.entry_at(&repo.head(), path).unwrap().unwrap().oid,
            *oid
        );
    }

    // The catalog lists the repository and its indexed head.
    assert!(root.catalog_path().is_file());
    let catalog = Catalog::open_ro(&root).unwrap();
    let (name, indexed): (String, Oid) = catalog
        .conn
        .query_row(
            "SELECT r.name, f.indexed_head FROM repo r JOIN repo_ref f ON f.repo_id = r.id",
            [],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .unwrap();
    assert_eq!(name, REPO_ID);
    assert_eq!(indexed, repo.head());

    // A query-side view opens on what was built.
    let view = RepoView::open(&root, REPO_ID).unwrap();
    assert_eq!(view.default_head().commit, repo.head());
    assert_eq!(
        view.mirror.commit(&repo.head()).unwrap().subject(),
        "Describe pricing"
    );

    // The lease file sits beside the index, and no vault was created or touched: the
    // root has no `vaults/` at all (contract 7.2).
    assert!(root.lease_path().is_file());
    assert!(!root.vault_dir().exists());
    assert!(!root.vaults_dir().exists());
}

#[test]
fn deleting_the_index_is_safe() {
    let tmp = tempfile::tempdir().unwrap();
    let repo = fixture_repo(&tmp.path().join("upstream/payments"));
    let root_dir = tmp.path().join("root");
    write_config(&root_dir, &repo);
    let root = Root::open(&root_dir).unwrap();
    {
        let lease = Lease::try_acquire(&root).unwrap().unwrap();
        sync_all(&root, &lease, &SyncOptions::default()).unwrap();
    }
    std::fs::remove_dir_all(root.index_dir()).unwrap();
    assert!(matches!(
        RepoView::open(&root, REPO_ID),
        Err(Error::NotIndexed(_))
    ));

    // The mirror is still there, so the index comes back without the network.
    let lease = Lease::try_acquire(&root).unwrap().unwrap();
    let offline = SyncOptions {
        fetch: false,
        repo: None,
    };
    let report = sync_all(&root, &lease, &offline).unwrap();
    assert!(report.ok());
    assert!(!report.repos[0].fetched);
    let view = RepoView::open(&root, REPO_ID).unwrap();
    assert_eq!(view.default_head().commit, repo.head());
}

/// The lease across processes: while this process holds it, the binary's `sync` is
/// turned away and writes nothing; once it is released, the same command runs.
#[test]
fn a_second_process_cannot_take_the_lease() {
    let tmp = tempfile::tempdir().unwrap();
    let repo = fixture_repo(&tmp.path().join("upstream/payments"));
    let root_dir = tmp.path().join("root");
    write_config(&root_dir, &repo);
    let root_arg = root_dir.to_str().unwrap();
    let root = Root::open(&root_dir).unwrap();

    let lease = Lease::try_acquire(&root)
        .unwrap()
        .expect("the lease is free");
    let refused = exograph(&["sync", "--root", root_arg]);
    assert_eq!(refused.status.code(), Some(1));
    assert!(refused.stdout.is_empty(), "no report is printed");
    let stderr = String::from_utf8_lossy(&refused.stderr);
    assert!(stderr.contains("lease.lock"), "stderr: {stderr}");
    assert!(!root.mirrors_dir().exists(), "nothing was fetched");
    assert!(!root.catalog_path().exists(), "nothing was indexed");

    // A one-shot tool call never takes the lease, so it is not turned away by it.
    let call = exograph(&["call", "--root", root_arg, "no_such_tool"]);
    let body: serde_json::Value = serde_json::from_slice(&call.stdout).unwrap();
    assert_eq!(body["error"]["code"], "invalid_argument");

    // Released: the same command now runs. The lock can outlive the drop by an instant
    // (see `store::testkit::wait_for_lease`), so the command gets a few tries.
    drop(lease);
    let mut ok = exograph(&["sync", "--root", root_arg]);
    for _ in 0..100 {
        if ok.status.success() {
            break;
        }
        std::thread::sleep(std::time::Duration::from_millis(20));
        ok = exograph(&["sync", "--root", root_arg]);
    }
    assert!(
        ok.status.success(),
        "stderr: {}",
        String::from_utf8_lossy(&ok.stderr)
    );
    assert!(root.catalog_path().is_file());
    // That process has ended, and its lease with it.
    drop(exograph::store::testkit::wait_for_lease(&root));
}

fn exograph(args: &[&str]) -> std::process::Output {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .output()
        .expect("run the exograph binary")
}

#[test]
fn the_binary_syncs_a_root() {
    let tmp = tempfile::tempdir().unwrap();
    let repo = fixture_repo(&tmp.path().join("upstream/payments"));
    let root_dir = tmp.path().join("root");
    write_config(&root_dir, &repo);
    let root_arg = root_dir.to_str().unwrap();

    let version = exograph(&["--version"]);
    assert!(version.status.success());
    assert_eq!(
        String::from_utf8_lossy(&version.stdout).trim(),
        format!("exograph {}", env!("CARGO_PKG_VERSION"))
    );

    let out = exograph(&["sync", "--root", root_arg]);
    assert!(
        out.status.success(),
        "stderr: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    let report: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(report["ok"], true);
    assert_eq!(report["repos"][0]["repo"], REPO_ID);
    assert_eq!(report["repos"][0]["cloned"], true);
    assert_eq!(report["repos"][0]["refs"][0]["ref"], "refs/heads/main");
    assert_eq!(
        report["repos"][0]["refs"][0]["new_head"],
        repo.head().to_hex()
    );
    assert_eq!(report["repos"][0]["new_blobs"], 3);
    assert_eq!(report["repos"][0]["removed_blobs"], 0);

    let root = Root::open(&root_dir).unwrap();
    assert!(root.mirror_path(REPO_ID).join("HEAD").is_file());
    let shard = Shard::open_ro(&root, REPO_ID).unwrap();
    assert_eq!(heads(&shard.conn).unwrap()[0].commit, repo.head());

    // A second run finds nothing to do.
    let again = exograph(&["sync", "--root", root_arg, "--no-fetch", "--repo", REPO_ID]);
    assert!(again.status.success());
    let report: serde_json::Value = serde_json::from_slice(&again.stdout).unwrap();
    assert_eq!(report["repos"][0]["refs"][0]["moved"], false);
    assert_eq!(report["repos"][0]["new_blobs"], 0);

    // Usage errors exit with 2; a failed tool call prints the contract's error body.
    // (`sync` alone is no usage error: it uses the default root, contract row 96.)
    assert_eq!(exograph(&["sync", "--root"]).status.code(), Some(2));
    assert_eq!(exograph(&["frobnicate"]).status.code(), Some(2));
    let bad = exograph(&["call", "--root", root_arg, "no_such_tool"]);
    assert_eq!(bad.status.code(), Some(1));
    let body: serde_json::Value = serde_json::from_slice(&bad.stdout).unwrap();
    assert_eq!(body["error"]["code"], "invalid_argument");
    assert_eq!(body["error"]["field"], "tool");
    let missing = exograph(&[
        "sync",
        "--root",
        tmp.path().join("nowhere").to_str().unwrap(),
    ]);
    assert_eq!(missing.status.code(), Some(1));
}

/// The example of contract section 1, with its comments removed: a schema-1 file.
const SCHEMA_1_CONFIG: &str = r#"
schema    = 1
principal = "alex"

[vault]
path = "vault"

[index]
max_text_bytes = 2097152

[fetch]
poll_seconds = 90

[[repo]]
url  = "git@github.com:acme/payments.git"
refs = ["HEAD"]

[agents.claude-code]
kind    = "ai"

[legacy]
claude = "ai"
alex   = "human"
"#;

/// Schema 1 was withdrawn before the first release: every command that opens a root
/// refuses one whose config says `schema = 1`, with one line that names the schema this
/// binary reads and the note that says how to convert a root. It exits 1, prints no
/// usage, and creates nothing in the root.
#[test]
fn the_binary_refuses_a_schema_1_root() {
    let tmp = tempfile::tempdir().unwrap();
    let root_dir = tmp.path().join("root");
    std::fs::create_dir_all(&root_dir).unwrap();
    std::fs::write(root_dir.join("exograph.toml"), SCHEMA_1_CONFIG).unwrap();
    let root_arg = root_dir.to_str().unwrap();
    let line = "exograph: config: schema = 1 was withdrawn before the first release; this binary reads schema = 2. docs/decisions/2026-12-11-schema-1-withdrawn.md says how to convert a root\n";

    for args in [
        vec!["sync", "--root", root_arg, "--no-fetch"],
        vec!["serve", "--root", root_arg],
        vec!["serve", "--root", root_arg, "--agent", "claude-code"],
        vec!["serve", "--root", root_arg, "--as", "agent:claude-code"],
        vec!["serve", "--root", root_arg, "--http", "127.0.0.1:0"],
        vec!["credential", "list", "--root", root_arg],
    ] {
        let out = exograph(&args);
        assert_eq!(out.status.code(), Some(1), "{args:?}");
        assert_eq!(String::from_utf8_lossy(&out.stderr), line, "{args:?}");
        assert!(out.stdout.is_empty(), "{args:?}");
    }
    // `call` prints the contract's error body as well.
    let out = exograph(&["call", "--root", root_arg, "status"]);
    assert_eq!(out.status.code(), Some(1));
    assert_eq!(String::from_utf8_lossy(&out.stderr), line);
    let body: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(body["error"]["code"], "internal");
    assert_eq!(
        body["error"]["message"],
        line.trim_end().strip_prefix("exograph: ").unwrap()
    );

    let left: Vec<_> = std::fs::read_dir(&root_dir)
        .unwrap()
        .map(|e| e.unwrap().file_name())
        .collect();
    assert_eq!(left, ["exograph.toml"], "nothing was created in the root");
}
