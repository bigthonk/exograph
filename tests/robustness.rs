//! What the binary does when its surroundings misbehave: a remote that never answers, an
//! index file that is damaged, a default branch that is renamed.
//!
//! Each test starts the built binary as a user would and looks only at what it printed,
//! at its exit status and at the files it left under the root.

use std::path::Path;
use std::process::{Command, Output};
use std::time::{Duration, Instant};

use exograph::git::testkit::TestRepo;
use exograph::store::testkit::{AGENT, CONFIG_HEAD, PRINCIPAL, TestRoot};
use serde_json::{Value, json};

/// Runs the binary with a short limit on clones and fetches.
fn exograph(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .env("EXOGRAPH_GIT_TIMEOUT_SECONDS", "2")
        .output()
        .expect("run the exograph binary")
}

fn sync(root: &Path, extra: &[&str]) -> (Output, Value) {
    let mut args = vec!["sync", "--root", root.to_str().unwrap()];
    args.extend_from_slice(extra);
    let out = exograph(&args);
    let report = serde_json::from_slice(&out.stdout).unwrap_or(Value::Null);
    (out, report)
}

/// One tool call through `exograph call`, as the agent of the test roots acting for
/// their person: the JSON it printed, a result or an error body.
fn call(root: &Path, tool: &str, arguments: Value) -> Value {
    let out = exograph(&[
        "call",
        "--root",
        root.to_str().unwrap(),
        "--as",
        &format!("agent:{AGENT}"),
        "--for",
        &format!("person:{PRINCIPAL}"),
        tool,
        &arguments.to_string(),
    ]);
    serde_json::from_slice(&out.stdout).unwrap_or_else(|e| {
        panic!(
            "{tool} printed no JSON ({e}): {}",
            String::from_utf8_lossy(&out.stderr)
        )
    })
}

fn small_repo(dir: &Path, function: &str) -> TestRepo {
    let mut repo = TestRepo::init(dir);
    repo.write(
        "src/lib.rs",
        format!("pub fn {function}() -> u32 {{ 1 }}\n"),
    );
    repo.commit("Add the function");
    repo
}

#[test]
fn a_remote_that_never_answers_fails_alone_and_the_others_are_indexed() {
    let tmp = tempfile::tempdir().unwrap();
    let good = small_repo(&tmp.path().join("up/good"), "good_function");
    // A listener that accepts connections and never says anything.
    let silent = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = silent.local_addr().unwrap().port();
    let config = format!(
        "{CONFIG_HEAD}\n\
         [[repo]]\nurl = \"http://127.0.0.1:{port}/slow.git\"\nid = \"example.test/acme/stalled\"\n\n\
         [[repo]]\nurl = {:?}\nid = \"example.test/acme/good\"\n",
        good.url()
    );
    let t = TestRoot::with_config(tmp.path().join("root"), &config);
    let root = t.root.dir();

    let started = Instant::now();
    let (out, report) = sync(root, &[]);
    assert!(
        started.elapsed() < Duration::from_secs(45),
        "the stalled clone was given up"
    );
    assert!(!out.status.success(), "a failed repository is a failed run");
    assert_eq!(report["ok"], false, "{report}");
    let stalled = &report["repos"][0];
    assert_eq!(stalled["repo"], "example.test/acme/stalled");
    assert!(
        stalled["error"]
            .as_str()
            .unwrap()
            .contains("did not finish within 2 seconds"),
        "{stalled}"
    );
    let indexed = &report["repos"][1];
    assert_eq!(indexed["error"], Value::Null, "{indexed}");
    assert_eq!(indexed["refs"][0]["ref"], "refs/heads/main");

    // The repository behind the stalled one answers.
    let hits = call(
        root,
        "search",
        json!({"query": "good_function", "repo": ["example.test/acme/good"]}),
    );
    assert_eq!(hits["hits"].as_array().unwrap().len(), 1, "{hits}");
    // And status says which one is not there.
    let status = call(root, "status", json!({}));
    assert_eq!(status["totals"]["behind"], 1, "{status}");
    assert_eq!(status["repos"][0]["repo"], "example.test/acme/stalled");
    // No half-made clone is left behind.
    let mirrors = root.join("mirrors/example.test/acme");
    let left: Vec<String> = std::fs::read_dir(&mirrors)
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
        .collect();
    assert_eq!(left, vec!["good.git".to_string()]);
}

#[test]
fn a_renamed_default_branch_is_followed_and_the_repository_stays_indexed() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = small_repo(&tmp.path().join("up/r"), "before_the_rename");
    let id = "example.test/acme/renamed";
    let t = TestRoot::new(tmp.path().join("root"), &[(id, &repo)]);
    let root = t.root.dir();
    let (out, report) = sync(root, &[]);
    assert!(out.status.success(), "{report}");
    assert_eq!(report["repos"][0]["refs"][0]["ref"], "refs/heads/main");

    // master-to-main, the other way round: the old name is gone from the remote.
    repo.git(&["branch", "-m", "main", "trunk"]);
    repo.write("src/more.rs", "pub fn after_the_rename() {}\n");
    let head = repo.commit("Add a function on the renamed branch");
    let (out, report) = sync(root, &[]);
    assert!(out.status.success(), "{report}");
    let synced = &report["repos"][0];
    assert_eq!(synced["missing_refs"], json!([]), "{synced}");
    assert_eq!(synced["refs"][0]["ref"], "refs/heads/trunk");
    assert_eq!(synced["refs"][0]["new_head"], head.to_hex());

    let hits = call(root, "search", json!({"query": "after_the_rename"}));
    assert_eq!(hits["hits"].as_array().unwrap().len(), 1, "{hits}");
    let status = call(root, "status", json!({"repo": [id]}));
    assert_eq!(status["repos"][0]["ref"], "refs/heads/trunk");
    assert_eq!(status["repos"][0]["indexed"], head.to_hex());
    assert_eq!(status["totals"]["behind"], 0, "{status}");
}

/// Two repositories, synced. Returns the root's directory holder and the two ids.
fn two_repos() -> (tempfile::TempDir, TestRoot, [&'static str; 2]) {
    let tmp = tempfile::tempdir().unwrap();
    let one = small_repo(&tmp.path().join("up/one"), "function_of_one");
    let two = small_repo(&tmp.path().join("up/two"), "function_of_two");
    let ids = ["example.test/acme/one", "example.test/acme/two"];
    let t = TestRoot::new(tmp.path().join("root"), &[(ids[0], &one), (ids[1], &two)]);
    t.write_note(
        "projects/pricing.md",
        "# Pricing\n\n## Observations\n\n- [fact] Prices are whole cents #stated (by:alex 2026-11-01) (unsourced - owner fiat, planning) (2026-11-01)\n",
    );
    let (out, report) = sync(t.root.dir(), &[]);
    assert!(out.status.success(), "{report}");
    (tmp, t, ids)
}

fn hit_count(root: &Path, query: &str) -> usize {
    let out = call(root, "search", json!({"query": query}));
    out["hits"]
        .as_array()
        .unwrap_or_else(|| panic!("search {query}: {out}"))
        .len()
}

/// Overwrites an index file, leaving its first and last kilobytes, and removes its
/// write-ahead log: a file that opens and is damaged inside.
fn damage(path: &Path) {
    for suffix in ["-wal", "-shm"] {
        let mut name = path.as_os_str().to_owned();
        name.push(suffix);
        let _ = std::fs::remove_file(std::path::PathBuf::from(name));
    }
    let mut bytes = std::fs::read(path).unwrap();
    let end = bytes.len().saturating_sub(1024);
    for (i, byte) in bytes.iter_mut().enumerate().take(end).skip(1024) {
        *byte = (i as u8).wrapping_mul(31).wrapping_add(7);
    }
    std::fs::write(path, bytes).unwrap();
}

/// The index is derived (`rm -rf index/` is always safe), so a damaged index file is
/// treated like a missing one: deleted and built again by the next sync.
#[test]
fn a_damaged_shard_or_catalog_is_rebuilt_by_the_next_sync() {
    for what in [
        "shard as text",
        "shard damaged inside",
        "catalog as text",
        "catalog damaged inside",
    ] {
        let (_tmp, t, ids) = two_repos();
        let root = t.root.dir();
        let file = if what.starts_with("shard") {
            t.root.shard_path(ids[0])
        } else {
            t.root.catalog_path()
        };
        if what.ends_with("as text") {
            damage(&file);
            std::fs::write(&file, "this is not a database\n".repeat(200)).unwrap();
        } else {
            damage(&file);
        }

        // Until it is rebuilt a call may fail, but never with the root's location.
        let before = call(root, "search", json!({"query": "function_of_two"}));
        let text = before.to_string();
        assert!(
            !text.contains(root.to_str().unwrap()),
            "{what}: the answer names the root's directory: {text}"
        );

        let (out, report) = sync(root, &["--no-fetch"]);
        assert!(
            out.status.success(),
            "{what}: {report} {}",
            String::from_utf8_lossy(&out.stderr)
        );
        assert_eq!(report["ok"], true, "{what}: {report}");
        assert_eq!(hit_count(root, "function_of_one"), 1, "{what}");
        assert_eq!(hit_count(root, "function_of_two"), 1, "{what}");
        assert_eq!(hit_count(root, "whole cents"), 1, "{what}");
        let status = call(root, "status", json!({}));
        assert_eq!(status["totals"]["behind"], 0, "{what}: {status}");
        assert_eq!(status["vault"]["notes"], 1, "{what}: {status}");
    }
}

/// `exograph sync` always prints its report, also when the catalog cannot be written.
#[cfg(unix)]
#[test]
fn sync_prints_its_report_when_the_catalog_cannot_be_written() {
    let tmp = tempfile::tempdir().unwrap();
    let repo = small_repo(&tmp.path().join("up/one"), "function_of_one");
    let t = TestRoot::new(tmp.path().join("root"), &[("example.test/acme/one", &repo)]);
    // A directory where the catalog file should be.
    std::fs::create_dir_all(t.root.catalog_path()).unwrap();
    let (out, report) = sync(t.root.dir(), &[]);
    assert!(!out.status.success());
    assert_eq!(report["ok"], false, "{report}");
    assert!(report["catalog_error"].is_string(), "{report}");
    assert_eq!(report["repos"][0]["error"], Value::Null, "{report}");
    assert_eq!(report["repos"][0]["refs"][0]["ref"], "refs/heads/main");
}

/// Which of the binary's outputs go to a pipe whose reader has gone.
#[cfg(unix)]
#[derive(Clone, Copy, Debug)]
enum Gone {
    /// Standard output and standard error share the pipe, as in `exograph ... 2>&1 | head`.
    Both,
    /// Only standard error; standard output is read.
    Stderr,
}

/// Runs the binary with some of its outputs on a pipe whose reader has gone: its exit
/// status and what it printed on standard output. The shell waits a second before it
/// starts the binary, so the reader is closed before the first write.
#[cfg(unix)]
fn with_reader_gone(args: &[&str], gone: Gone) -> (Option<i32>, String) {
    use std::io::Read;
    use std::process::Stdio;
    let script = match gone {
        Gone::Both => "sleep 1; exec \"$0\" \"$@\" 2>&1",
        Gone::Stderr => "sleep 1; exec \"$0\" \"$@\"",
    };
    let mut child = Command::new("/bin/sh")
        .arg("-c")
        .arg(script)
        .arg(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("run the exograph binary");
    let mut stdout = String::new();
    match gone {
        Gone::Both => drop(child.stdout.take()),
        Gone::Stderr => {
            drop(child.stderr.take());
            child
                .stdout
                .take()
                .unwrap()
                .read_to_string(&mut stdout)
                .unwrap();
        }
    }
    let status = child.wait().unwrap();
    (status.code(), stdout)
}

/// A message on standard error that cannot be written does not crash the command: it
/// exits with the status it would have had, and what it printed on standard output is
/// whole. Before, every message went through `eprintln!`, which panics with status 101.
#[cfg(unix)]
#[test]
fn a_command_whose_message_reader_has_gone_keeps_its_exit_status() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG_HEAD);
    let root = t.root.dir().to_str().unwrap().to_string();
    let missing = tmp.path().join("missing").to_str().unwrap().to_string();
    let person = format!("person:{PRINCIPAL}");
    let failing_call = ["call", "--root", &missing, "status", "{}"];
    let cases: [(&[&str], Gone, i32); 6] = [
        (&["--version"], Gone::Both, 1),
        (&failing_call, Gone::Both, 1),
        (&["no-such-command"], Gone::Both, 2),
        (&failing_call, Gone::Stderr, 1),
        (&["no-such-command"], Gone::Stderr, 2),
        (
            &["credential", "issue", "--root", &root, "--as", &person],
            Gone::Stderr,
            0,
        ),
    ];
    for (args, gone, expected) in cases {
        let (code, stdout) = with_reader_gone(args, gone);
        assert_eq!(code, Some(expected), "{args:?} with {gone:?} gone");
        if let Gone::Stderr = gone {
            if expected == 0 {
                let issued: Value = serde_json::from_str(&stdout).expect("the credential");
                assert!(issued["token"].is_string(), "{stdout}");
            } else if args[0] == "call" {
                let body: Value = serde_json::from_str(&stdout).expect("the error body");
                assert!(body["error"]["code"].is_string(), "{stdout}");
            }
        }
    }
}

/// An argument that is not valid UTF-8 is a usage error, status 2, not a panic.
#[cfg(unix)]
#[test]
fn an_argument_that_is_not_utf8_is_a_usage_error() {
    use std::ffi::OsStr;
    use std::os::unix::ffi::OsStrExt;
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), CONFIG_HEAD);
    let out = Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(["credential", "issue", "--root"])
        .arg(t.root.dir())
        .args(["--as", &format!("person:{PRINCIPAL}"), "--expires"])
        .arg(OsStr::from_bytes(b"1\xff"))
        .output()
        .expect("run the exograph binary");
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert_eq!(out.status.code(), Some(2), "{stderr}");
    assert!(stderr.contains("is not valid UTF-8"), "{stderr}");
    assert!(!stderr.contains("panicked"), "{stderr}");
}
