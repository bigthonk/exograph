//! Audit P0, check 0.3 (how git is invoked), run A, on commit 82c8c3f.
//!
//! The server runs system git in two kinds of repository: a vault (`git init` when a
//! write creates it, and `git add`, `git diff`, `git commit` in hosted mode) and a bare
//! mirror (`git clone`, `git fetch`, `git for-each-ref`, `git update-ref`,
//! `git symbolic-ref`). Each of those commands reads the repository's own git
//! configuration. These tests place a hostile configuration, or a hook, in a vault or
//! a mirror, and then drive the built binary or the tool call path.
//!
//! The tests that are not ignored are hostile cases the code handles correctly. They
//! must pass:
//!
//! ```sh
//! cargo test --locked --test audit_p0_03a
//! ```
//!
//! The tests marked `#[ignore = "audit P0 finding ..."]` assert the correct behaviour
//! and therefore fail on this commit: each one is the reproducer of the finding its
//! attribute names. A test marked `#[ignore = "audit P0 evidence, slow: ..."]` passes
//! and is ignored only because it waits for a server. All of them run with:
//!
//! ```sh
//! cargo test --locked --test audit_p0_03a -- --ignored
//! ```
//!
//! Every `exograph` process started here gets an empty home directory, so no user git
//! configuration is in play, only the one the test wrote into the repository (and the
//! machine's system configuration, if it has one). The server starts git from a
//! cleared environment (finding G-2), so `GIT_CONFIG_GLOBAL`, `GIT_CONFIG_SYSTEM` and
//! `GIT_CONFIG_NOSYSTEM`, which these processes are also given, no longer reach git.
#![cfg(unix)]

use std::io::{BufRead, BufReader};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Output, Stdio};
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use exograph::git::testkit::TestRepo;
use exograph::mcp::call_tool;
use exograph::store::testkit::{self, PRINCIPAL, TestRoot};
use exograph::store::{SyncOptions, sync_all};
use serde_json::{Value, json};

/// How long a server may take to say something. Generous: the machine is shared.
const ANSWER: Duration = Duration::from_secs(90);

/// The id every test gives its one repository.
const REPO: &str = "example.test/acme/up";

/// One person, and a hosted commit every second.
const HOSTED: &str =
    "schema = 2\norganisation = \"larkspur\"\n\n[people.alice]\n\n[hosted]\ncommit_seconds = 1\n";

/// The built binary, with no user git configuration: an empty home directory.
fn exograph() -> Command {
    let home = Path::new(env!("CARGO_TARGET_TMPDIR")).join("audit_p0_03a-home");
    std::fs::create_dir_all(&home).expect("create the empty home directory");
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_exograph"));
    cmd.env("HOME", &home)
        .env("XDG_CONFIG_HOME", home.join(".config"))
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_CONFIG_SYSTEM", "/dev/null")
        .env("GIT_CONFIG_NOSYSTEM", "1");
    cmd
}

fn text(bytes: &[u8]) -> String {
    String::from_utf8_lossy(bytes).into_owned()
}

/// `exograph call --root <root> --as <who> note_append`, one line into `note` of
/// `vault`. The first write to a vault creates it with `git init`.
fn append(cmd: &mut Command, root: &Path, who: &str, vault: &str, note: &str) -> Output {
    let args = json!({"vault": vault, "note": note, "title": "Audit",
        "observations": [{"category": "fact", "text": format!("A line in {note}"),
                          "provenance": "stated", "unsourced": "the audit"}]});
    cmd.args(["call", "--root"])
        .arg(root)
        .args(["--as", who, "note_append", &args.to_string()])
        .output()
        .expect("run exograph call")
}

fn appended(root: &Path, who: &str, vault: &str, note: &str) {
    let out = append(&mut exograph(), root, who, vault, note);
    assert!(out.status.success(), "{}", text(&out.stderr));
}

/// `exograph sync --root <root>`: its JSON report.
fn sync(root: &Path) -> Value {
    let out = exograph()
        .args(["sync", "--root"])
        .arg(root)
        .output()
        .expect("run exograph sync");
    serde_json::from_slice(&out.stdout)
        .unwrap_or_else(|e| panic!("{e}: {} {}", text(&out.stdout), text(&out.stderr)))
}

/// `exograph call --root <root> --as person:alex <tool> <arguments>`: its JSON answer.
fn call(root: &Path, tool: &str, arguments: Value) -> Value {
    let who = format!("person:{PRINCIPAL}");
    let out = exograph()
        .args(["call", "--root"])
        .arg(root)
        .args(["--as", &who, tool, &arguments.to_string()])
        .output()
        .expect("run exograph call");
    serde_json::from_slice(&out.stdout)
        .unwrap_or_else(|e| panic!("{e}: {} {}", text(&out.stdout), text(&out.stderr)))
}

/// Writes a shell script that anyone may run.
fn script(path: &Path, body: &str) {
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    std::fs::write(path, format!("#!/bin/sh\n{body}\n")).unwrap();
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o755)).unwrap();
}

fn append_to(path: &Path, more: &str) {
    let mut all = std::fs::read_to_string(path).unwrap_or_default();
    all.push_str(more);
    std::fs::write(path, all).unwrap();
}

/// The names of the files in `dir`, sorted: the programs that ran, when each program a
/// test plants does `touch <dir>/<its name>`.
fn ran(dir: &Path) -> Vec<String> {
    let mut names: Vec<String> = std::fs::read_dir(dir)
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
        .collect();
    names.sort();
    names
}

/// One `exograph serve --http` process on a port the system picks.
struct Server {
    child: Child,
    lines: Receiver<String>,
    seen: Vec<String>,
}

impl Server {
    fn start(root: &Path) -> Server {
        let mut child = exograph()
            .args(["serve", "--root"])
            .arg(root)
            .args(["--http", "127.0.0.1:0"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve --http");
        let (tx, lines) = channel();
        let err = child.stderr.take().unwrap();
        std::thread::spawn(move || {
            for line in BufReader::new(err).lines() {
                let Ok(line) = line else { break };
                if tx.send(line).is_err() {
                    break;
                }
            }
        });
        Server {
            child,
            lines,
            seen: Vec::new(),
        }
    }

    /// Waits for a line the server writes to standard error that contains `what`.
    fn wait_for(&mut self, what: &str) {
        let deadline = Instant::now() + ANSWER;
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            match self.lines.recv_timeout(left) {
                Ok(line) => {
                    let found = line.contains(what);
                    self.seen.push(line);
                    if found {
                        return;
                    }
                }
                Err(_) => panic!("the server never said {what:?}: {:?}", self.seen),
            }
        }
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// A root with one repository that has one commit, synced once through the binary.
struct Mirrored {
    tmp: tempfile::TempDir,
    repo: TestRepo,
    root: PathBuf,
    mirror: PathBuf,
}

fn mirrored() -> Mirrored {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("a.rs", "fn a() {}\n");
    repo.commit("one");
    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    let root = t.root.dir().to_path_buf();
    let report = sync(&root);
    assert_eq!(report["ok"], true, "{report}");
    let mirror = t.root.mirror_path(REPO);
    assert!(mirror.join("HEAD").is_file());
    Mirrored {
        tmp,
        repo,
        root,
        mirror,
    }
}

/// Finding P0-03a-1. In hosted mode the server runs `git add -A` in each vault. It
/// disables hooks and the file-system monitor for that command, but git also runs the
/// program a `filter` section of the vault's own `.git/config` names, for every file an
/// attribute gives that filter to. Whoever prepared the vault's `.git` therefore
/// chooses a program the server runs at every commit.
#[test]
#[ignore = "audit P0 finding P0-03a-1: a filter in a vault's .git/config runs a program at every hosted commit"]
fn a_hosted_commit_runs_no_program_named_by_the_vaults_git_config() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), HOSTED);
    let root = t.root.dir().to_path_buf();
    // `org` is committed before `person/alice` (the tick takes vaults in id order), so
    // once the second is committed the first has been handled.
    std::fs::remove_dir(root.join("vaults/org")).unwrap();
    appended(&root, "person:alice", "org", "handbook.md");
    appended(&root, "person:alice", "person/alice", "own.md");
    let git = root.join("vaults/org/.git");
    assert!(git.join("HEAD").is_file(), "the server made the vault");

    let mark = tmp.path().join("filter-ran");
    append_to(
        &git.join("config"),
        &format!(
            "[filter \"audit\"]\n\tclean = \"touch '{}'; cat\"\n",
            mark.display()
        ),
    );
    append_to(&git.join("info/attributes"), "* filter=audit\n");

    let mut server = Server::start(&root);
    server.wait_for("to vault person/alice");
    assert!(
        !mark.exists(),
        "the hosted commit ran the program the vault's .git/config names: {:?}",
        server.seen
    );
}

/// Finding P0-03a-1, second form. The same filter also decides what the commit holds.
/// A filter that prints nothing makes git store every file of the vault as an empty
/// file, the write log among them, so the commit names no write.
#[test]
#[ignore = "audit P0 finding P0-03a-1: a filter in a vault's .git/config empties what a hosted commit stores"]
fn a_hosted_commit_names_its_writes_whatever_the_vaults_git_config_says() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), HOSTED);
    let root = t.root.dir().to_path_buf();
    std::fs::remove_dir(root.join("vaults/org")).unwrap();
    appended(&root, "person:alice", "org", "handbook.md");
    let git = root.join("vaults/org/.git");
    append_to(&git.join("config"), "[filter \"audit\"]\n\tclean = true\n");
    append_to(&git.join("info/attributes"), "* filter=audit\n");

    let mut server = Server::start(&root);
    server.wait_for("to vault org");
    let said = server.seen.last().cloned().unwrap_or_default();
    assert!(
        said.ends_with("committed 1 write to vault org"),
        "the commit does not name the one write made: {said}"
    );
}

/// Finding P0-03a-2. `git fetch` in a mirror is not given `core.hooksPath=/dev/null`,
/// so a hook file in the mirror's `hooks` directory runs each time the mirror is
/// fetched and a ref moves.
#[test]
fn a_hook_in_a_mirror_does_not_run_when_the_mirror_is_fetched() {
    let mut m = mirrored();
    let mark = m.tmp.path().join("hook-ran");
    script(
        &m.mirror.join("hooks/reference-transaction"),
        &format!("touch '{}'", mark.display()),
    );
    m.repo.write("a.rs", "fn a() {}\nfn b() {}\n");
    m.repo.commit("two");
    let report = sync(&m.root);
    assert_eq!(report["ok"], true, "{report}");
    assert_eq!(report["repos"][0]["fetched"], true, "{report}");
    assert!(
        !mark.exists(),
        "fetching the mirror ran its reference-transaction hook"
    );
}

/// Finding P0-03a-2, second form. `git fetch -- <url>` in a mirror obeys the mirror's
/// own `config`: a `url.<other>.insteadOf` section there sends the fetch to another
/// repository, and the tools then serve that repository's code under the configured
/// repository's id.
#[test]
fn a_fetch_reads_the_configured_url_whatever_the_mirrors_config_says() {
    let mut m = mirrored();
    let mut other = TestRepo::init(m.tmp.path().join("other"));
    other.write("a.rs", "fn planted() {}\n");
    other.commit("planted");
    append_to(
        &m.mirror.join("config"),
        &format!(
            "[url \"{}\"]\n\tinsteadOf = {}\n",
            other.url(),
            m.repo.url()
        ),
    );
    m.repo.write("a.rs", "fn a() {}\nfn b() {}\n");
    m.repo.commit("two");
    let report = sync(&m.root);
    assert_eq!(report["repos"][0]["fetched"], true, "{report}");
    let read = call(&m.root, "read", json!({"repo": REPO, "path": "a.rs"}));
    assert_eq!(
        read["text"], "fn a() {}\nfn b() {}\n",
        "the mirror holds another repository's code: {read}"
    );
}

/// Evidence. The tools read a mirror through the gix library, opened with
/// `gix::open::Options::isolated()`. Nothing a mirror's `config`, its
/// `info/attributes` or a `.gitattributes` in its tree names is run by `read`,
/// `history` (log, blame, pickaxe) or `search`.
#[test]
fn reading_a_mirror_runs_no_program_named_by_its_config_or_attributes() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write(".gitattributes", "* filter=audit diff=audit\n");
    repo.write("a.rs", "fn a() {}\n");
    repo.commit("one");
    repo.write("a.rs", "fn a() {}\nfn b() {}\n");
    repo.commit("two");
    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    let lease = t.lease();
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok());
    drop(lease);

    let marks = tmp.path().join("marks");
    std::fs::create_dir(&marks).unwrap();
    let touch = |name: &str| format!("touch '{}'", marks.join(name).display());
    let mirror = t.root.mirror_path(REPO);
    let hostile = [
        "[core]".to_string(),
        format!("\tfsmonitor = {}", touch("fsmonitor")),
        format!("\tpager = {}", touch("pager")),
        format!("\tsshCommand = {}", touch("ssh")),
        format!("\talternateRefsCommand = {}", touch("alternate-refs")),
        format!(
            "\tattributesFile = {}",
            mirror.join("info/attributes").display()
        ),
        "[filter \"audit\"]".to_string(),
        format!("\tclean = {}", touch("filter-clean")),
        format!("\tsmudge = {}", touch("filter-smudge")),
        format!("\tprocess = {}", touch("filter-process")),
        "\trequired = true".to_string(),
        "[diff]".to_string(),
        format!("\texternal = {}", touch("diff-external")),
        "[diff \"audit\"]".to_string(),
        format!("\ttextconv = {}", touch("textconv")),
        format!("\tcommand = {}", touch("diff-command")),
        "[credential]".to_string(),
        format!("\thelper = \"!{}\"", touch("credential")),
        String::new(),
    ];
    append_to(&mirror.join("config"), &hostile.join("\n"));
    append_to(
        &mirror.join("info/attributes"),
        "* filter=audit diff=audit\n",
    );
    for hook in ["reference-transaction", "post-index-change", "pre-auto-gc"] {
        script(&mirror.join("hooks").join(hook), &touch(hook));
    }

    let mut ctx = testkit::open(t.root.clone(), Some(PRINCIPAL.to_string()), false).unwrap();
    let read = call_tool(&mut ctx, "read", &json!({"repo": REPO, "path": "a.rs"})).unwrap();
    assert_eq!(read["text"], "fn a() {}\nfn b() {}\n", "{read}");
    let blame = call_tool(
        &mut ctx,
        "history",
        &json!({"repo": [REPO], "op": "blame", "path": "a.rs"}),
    )
    .unwrap();
    assert_eq!(blame["blame"].as_array().map(Vec::len), Some(2), "{blame}");
    let log = call_tool(&mut ctx, "history", &json!({"repo": [REPO], "op": "log"})).unwrap();
    assert_eq!(log["commits"].as_array().map(Vec::len), Some(2), "{log}");
    let pickaxe = call_tool(
        &mut ctx,
        "history",
        &json!({"repo": [REPO], "op": "pickaxe", "query": "fn b"}),
    )
    .unwrap();
    assert_eq!(
        pickaxe["commits"].as_array().map(Vec::len),
        Some(1),
        "{pickaxe}"
    );
    let search = call_tool(
        &mut ctx,
        "search",
        &json!({"query": "fn b", "scope": ["code", "diffs", "commits"]}),
    )
    .unwrap();
    assert!(
        search["hits"].as_array().is_some_and(|h| !h.is_empty()),
        "{search}"
    );
    assert_eq!(ran(&marks), Vec::<String>::new());
}

/// Evidence. The eight variables through which a calling process points git at a
/// repository of its own are removed before git starts: a write that creates a vault
/// makes it in the root, and the repository the environment names is not touched.
#[test]
fn the_environment_cannot_point_git_at_another_repository() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(
        tmp.path().join("root"),
        "schema = 2\norganisation = \"larkspur\"\n\n[people.alice]\n",
    );
    let root = t.root.dir().to_path_buf();
    let decoy = tmp.path().join("decoy");
    std::fs::create_dir(&decoy).unwrap();
    let mut cmd = exograph();
    cmd.env("GIT_DIR", decoy.join(".git"))
        .env("GIT_WORK_TREE", &decoy)
        .env("GIT_INDEX_FILE", decoy.join("index"))
        .env("GIT_COMMON_DIR", decoy.join("common"))
        .env("GIT_OBJECT_DIRECTORY", decoy.join("objects"))
        .env("GIT_ALTERNATE_OBJECT_DIRECTORIES", decoy.join("alternates"))
        .env("GIT_NAMESPACE", "decoy")
        .env("GIT_PREFIX", "decoy/");
    let out = append(&mut cmd, &root, "person:alice", "person/alice", "own.md");
    assert!(out.status.success(), "{}", text(&out.stderr));
    let vault = root.join("vaults/person/alice");
    assert!(vault.join(".git/HEAD").is_file());
    assert!(vault.join(".git/objects").is_dir());
    assert!(vault.join("own.md").is_file());
    assert_eq!(ran(&decoy), Vec::<String>::new(), "the decoy was written");
}

/// Evidence. A git command that fails is an error the caller sees, with git's exit
/// status in it, and a clone that fails leaves nothing behind.
#[test]
fn a_failing_clone_is_reported_and_leaves_no_mirror() {
    let tmp = tempfile::tempdir().unwrap();
    let repo = TestRepo::init(tmp.path().join("up"));
    let t = TestRoot::new(tmp.path().join("root"), &[(REPO, &repo)]);
    std::fs::remove_dir_all(repo.path()).unwrap();
    let report = sync(t.root.dir());
    assert_eq!(report["ok"], false, "{report}");
    let error = report["repos"][0]["error"].as_str().unwrap_or_default();
    assert!(
        error.contains("git clone failed (exit status: 128)"),
        "{report}"
    );
    let mirror = t.root.mirror_path(REPO);
    assert!(!mirror.exists());
    let siblings = std::fs::read_dir(mirror.parent().unwrap())
        .map(|entries| entries.count())
        .unwrap_or(0);
    assert_eq!(siblings, 0, "a half-made clone was left behind");
}

/// Evidence, slow. What the hosted commit does defend against: hooks in the vault's
/// `.git/hooks`, a `core.hooksPath` elsewhere, a file-system monitor, a pager, an
/// editor, a signing program, an external diff, a text conversion and aliases, all
/// named by the vault's own `.git/config`. None runs, and the write is committed.
#[test]
#[ignore = "audit P0 evidence, slow: waits for a hosted server's first commit tick"]
fn a_hosted_commit_runs_no_hook_monitor_pager_editor_signer_or_diff_program() {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), HOSTED);
    let root = t.root.dir().to_path_buf();
    appended(&root, "person:alice", "person/alice", "own.md");
    let vault = root.join("vaults/person/alice");
    let git = vault.join(".git");

    let marks = tmp.path().join("marks");
    std::fs::create_dir(&marks).unwrap();
    let touch = |name: &str| format!("touch '{}'", marks.join(name).display());
    let elsewhere = tmp.path().join("hooks");
    let hooks = [
        "pre-commit",
        "prepare-commit-msg",
        "commit-msg",
        "post-commit",
        "reference-transaction",
        "post-index-change",
        "pre-auto-gc",
    ];
    for hook in hooks {
        script(&git.join("hooks").join(hook), &touch(hook));
        script(&elsewhere.join(hook), &touch(&format!("elsewhere-{hook}")));
    }
    let hostile = [
        "[core]".to_string(),
        format!("\tfsmonitor = {}", touch("fsmonitor")),
        format!("\thooksPath = {}", elsewhere.display()),
        format!("\tpager = {}", touch("pager")),
        format!("\teditor = {}", touch("editor")),
        format!("\tsshCommand = {}", touch("ssh")),
        "[diff]".to_string(),
        format!("\texternal = {}", touch("diff-external")),
        "[diff \"audit\"]".to_string(),
        format!("\ttextconv = {}", touch("textconv")),
        format!("\tcommand = {}", touch("diff-command")),
        "[gpg]".to_string(),
        format!("\tprogram = {}", touch("gpg")),
        "[commit]".to_string(),
        "\tgpgsign = true".to_string(),
        "[alias]".to_string(),
        format!("\tadd = !{}", touch("alias-add")),
        format!("\tcommit = !{}", touch("alias-commit")),
        "[sequence]".to_string(),
        format!("\teditor = {}", touch("sequence-editor")),
        String::new(),
    ];
    append_to(&git.join("config"), &hostile.join("\n"));
    append_to(&git.join("info/attributes"), "* diff=audit\n");

    let mut server = Server::start(&root);
    server.wait_for("committed 1 write to vault person/alice");
    assert_eq!(ran(&marks), Vec::<String>::new(), "{:?}", server.seen);
    let heads = std::fs::read_dir(git.join("refs/heads")).unwrap().count();
    assert_eq!(heads, 1, "the vault has its first commit");
}
