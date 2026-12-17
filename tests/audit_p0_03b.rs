//! Audit P0, check 0.3, run B (attacker): git injection and hostile repositories.
//!
//! Written against commit 82c8c3f (the tip of `main`). Nothing here reaches into the
//! server: every case goes through a tool call (`exograph::mcp::call_tool`, or the
//! built binary's `call`, `sync` and `serve --http`), a file placed in a vault or a
//! root, a git repository's content or configuration, or the environment the binary is
//! started with.
//!
//! The ordinary tests are hostile cases the code handles correctly. They pass, and are
//! the evidence for the parts of the check that hold.
//!
//! The ignored tests come in two kinds:
//!
//! - `#[ignore = "audit P0 finding P0-03b-<n>: ..."]`: a finding. The test asserts the
//!   CORRECT behaviour and therefore FAILS on this commit. It passes once the finding
//!   is fixed.
//! - `#[ignore = "audit P0 evidence, slow: ..."]`: a hostile case handled correctly
//!   that takes more than about two seconds, because it waits for the hosted server's
//!   commit tick. It passes.
//!
//! Every hostile program is a "trap": a script that appends a line to a file named
//! after the trap and does nothing else. A trap that fired is a program the server, or
//! a git process the server started, ran because of what a repository or the
//! environment said. Each scenario first shows that its traps are live by running plain
//! `git` in the same repository.
//!
//! Run the passing evidence:
//!
//! ```text
//! cargo test --locked --test audit_p0_03b
//! ```
//!
//! Run the findings and the slow evidence (the findings fail, the evidence passes):
//!
//! ```text
//! cargo test --locked --test audit_p0_03b -- --ignored
//! ```
//!
//! `-- --nocapture` prints the table of injected values and the error code each got
//! (lines that start with `03b-injection`).

use std::collections::BTreeSet;
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Output, Stdio};
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use exograph::git::testkit::TestRepo;
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, PRINCIPAL, TestRoot};
use exograph::store::{Root, SyncOptions, sync_all};
use serde_json::{Value, json};

const REPO_ID: &str = "example.test/acme/payments";

/// How long the hosted server may take to say something. Generous: the machine is
/// shared.
const PATIENCE: Duration = Duration::from_secs(90);

// ---------------------------------------------------------------------------
// Support: traps, a hermetic git for fixtures, the binary with a clean environment
// ---------------------------------------------------------------------------

/// The hooks a trap directory offers, one program each.
const HOOKS: [&str; 10] = [
    "pre-commit",
    "prepare-commit-msg",
    "commit-msg",
    "post-commit",
    "post-checkout",
    "post-index-change",
    "reference-transaction",
    "pre-auto-gc",
    "post-update",
    "pre-receive",
];

/// A directory of hostile programs. Each appends a line to `fired/<name>` when run.
struct Trap {
    dir: PathBuf,
}

impl Trap {
    fn new(dir: &Path) -> Trap {
        let text = dir.to_string_lossy();
        assert!(
            !text.contains(char::is_whitespace),
            "the trap programs are named in git configuration without quoting: {text}"
        );
        for sub in ["bin", "fired", "hooks", "template/hooks"] {
            std::fs::create_dir_all(dir.join(sub)).unwrap();
        }
        let trap = Trap {
            dir: dir.to_path_buf(),
        };
        for hook in HOOKS {
            let program = trap.program(&format!("hook-{hook}"));
            std::fs::copy(&program, dir.join("hooks").join(hook)).unwrap();
            std::fs::copy(&program, dir.join("template/hooks").join(hook)).unwrap();
        }
        std::fs::write(
            dir.join("included.gitconfig"),
            format!(
                "[filter \"included\"]\n\tclean = {}\n",
                trap.program("included-clean")
            ),
        )
        .unwrap();
        trap
    }

    /// The path of the trap program `name`, written on first use. A filter passes its
    /// input through, so that git goes on after running it.
    fn program(&self, name: &str) -> String {
        let path = self.dir.join("bin").join(name);
        if !path.exists() {
            let fired = self.dir.join("fired").join(name);
            let after = if name.ends_with("clean") || name.ends_with("smudge") {
                "cat"
            } else if name == "textconv" {
                "cat \"$1\""
            } else {
                "exit 0"
            };
            std::fs::write(
                &path,
                format!("#!/bin/sh\necho ran >> '{}'\n{after}\n", fired.display()),
            )
            .unwrap();
            make_executable(&path);
        }
        path.to_string_lossy().into_owned()
    }

    /// The names of the traps that have fired, sorted.
    fn fired(&self) -> Vec<String> {
        let mut names: Vec<String> = std::fs::read_dir(self.dir.join("fired"))
            .unwrap()
            .map(|entry| entry.unwrap().file_name().to_string_lossy().into_owned())
            .collect();
        names.sort();
        names
    }

    fn reset(&self) {
        for name in self.fired() {
            std::fs::remove_file(self.dir.join("fired").join(name)).unwrap();
        }
    }

    /// Git configuration that names a trap for every setting of git that runs a
    /// program, reads another file or rewrites a URL. Appended to a repository's
    /// `config`, or used as a global configuration file.
    fn config(&self) -> String {
        let p = |name: &str| self.program(name);
        let dir = self.dir.display();
        format!(
            "[core]\n\tfsmonitor = {fsmonitor}\n\thooksPath = {dir}/hooks\n\tsshCommand = {ssh}\n\tpager = {pager}\n\teditor = {editor}\n\taskPass = {askpass}\n\tgitProxy = {proxy}\n\talternateRefsCommand = {altrefs}\n\
             [sequence]\n\teditor = {seq}\n\
             [diff]\n\texternal = {extdiff}\n\
             [diff \"evil\"]\n\ttextconv = {textconv}\n\tcommand = {extdiff}\n\
             [filter \"evil\"]\n\tclean = {clean}\n\tsmudge = {smudge}\n\
             [filter \"evilproc\"]\n\tprocess = {process}\n\
             [include]\n\tpath = {dir}/included.gitconfig\n\
             [url \"{dir}/elsewhere.git\"]\n\tinsteadOf = https://example.invalid/redirect-me\n\
             [credential]\n\thelper = {helper}\n\
             [gpg]\n\tprogram = {gpg}\n\
             [commit]\n\tgpgsign = true\n\
             [uploadpack]\n\tpackObjectsHook = {packhook}\n\
             [gc]\n\trecentObjectsHook = {gchook}\n\tauto = 1\n\
             [init]\n\ttemplateDir = {dir}/template\n\
             [submodule \"evilsub\"]\n\turl = ext::sh -c touch% {dir}/fired/submodule-url\n\tactive = true\n",
            fsmonitor = p("fsmonitor"),
            ssh = p("ssh-command"),
            pager = p("pager"),
            editor = p("editor"),
            askpass = p("askpass"),
            proxy = p("proxy"),
            altrefs = p("alternate-refs"),
            seq = p("sequence-editor"),
            extdiff = p("diff-external"),
            textconv = p("textconv"),
            clean = p("filter-clean"),
            smudge = p("filter-smudge"),
            process = p("filter-process"),
            helper = p("credential-helper"),
            gpg = p("gpg"),
            packhook = p("pack-objects-hook"),
            gchook = p("gc-recent-objects-hook"),
        )
    }

    /// Makes the repository whose git directory is `git_dir` hostile: [`Trap::config`]
    /// appended to its `config`, and every hook in its `hooks/`.
    fn arm(&self, git_dir: &Path) {
        append(&git_dir.join("config"), &self.config());
        std::fs::create_dir_all(git_dir.join("hooks")).unwrap();
        for hook in HOOKS {
            std::fs::copy(
                self.dir.join("hooks").join(hook),
                git_dir.join("hooks").join(hook),
            )
            .unwrap();
        }
    }
}

fn make_executable(path: &Path) {
    use std::os::unix::fs::PermissionsExt;
    let mut perms = std::fs::metadata(path).unwrap().permissions();
    perms.set_mode(0o755);
    std::fs::set_permissions(path, perms).unwrap();
}

fn append(path: &Path, text: &str) {
    let mut all = std::fs::read_to_string(path).unwrap_or_default();
    all.push_str(text);
    std::fs::write(path, all).unwrap();
}

/// A command with nothing of the caller's environment but `PATH` and `TMPDIR`: no
/// `GIT_*` variable, an empty home directory, and no system git configuration.
fn clean(mut command: Command, home: &Path) -> Command {
    std::fs::create_dir_all(home).unwrap();
    command
        .env_clear()
        .env("PATH", std::env::var_os("PATH").unwrap_or_default())
        .env("HOME", home)
        .env("GIT_CONFIG_NOSYSTEM", "1");
    if let Some(tmp) = std::env::var_os("TMPDIR") {
        command.env("TMPDIR", tmp);
    }
    command
}

/// System git for building fixtures and for looking at a repository afterwards: no
/// hook, no file-system monitor, no signing, no configuration of the user's. It still
/// reads the repository's own configuration, so it is not used where that would fire a
/// trap by itself.
fn git(dir: &Path, args: &[&str]) -> String {
    let mut command = clean(Command::new("git"), &dir.join(".no-such-home"));
    // `clean` made a home directory inside `dir`; use none at all instead.
    let _ = std::fs::remove_dir(dir.join(".no-such-home"));
    command
        .arg("-C")
        .arg(dir)
        .args([
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "protocol.file.allow=always",
            "-c",
            "gc.auto=0",
            "-c",
            "maintenance.auto=false",
        ])
        .args(args)
        .env("HOME", "/dev/null")
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_AUTHOR_NAME", "Ada Fixture")
        .env("GIT_AUTHOR_EMAIL", "ada@example.test")
        .env("GIT_AUTHOR_DATE", "1700000000 +0000")
        .env("GIT_COMMITTER_NAME", "Ada Fixture")
        .env("GIT_COMMITTER_EMAIL", "ada@example.test")
        .env("GIT_COMMITTER_DATE", "1700000000 +0000");
    let out = command.output().expect("run system git");
    assert!(
        out.status.success(),
        "git {args:?} in {}: {}",
        dir.display(),
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout).into_owned()
}

/// Plain `git status` in `dir`, as a person would type it, with nothing switched off:
/// the control that shows the traps of a hostile repository are live.
fn plain_git_status(dir: &Path, home: &Path) {
    let mut command = clean(Command::new("git"), home);
    let _ = command.arg("-C").arg(dir).arg("status").output();
}

/// `exograph <args>` with a clean environment plus `env`.
fn exograph(home: &Path, env: &[(&str, &str)], args: &[&str]) -> Output {
    let mut command = clean(Command::new(env!("CARGO_BIN_EXE_exograph")), home);
    command.args(args).envs(env.iter().copied());
    command.output().expect("run exograph")
}

/// The JSON a command of the binary printed.
fn printed(out: &Output) -> Value {
    serde_json::from_slice(&out.stdout).unwrap_or_else(|e| {
        panic!(
            "{e}: stdout {:?} stderr {:?}",
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr)
        )
    })
}

/// `exograph call --root <root> --as person:alex <tool> <args>`: the printed JSON.
fn call(root: &Path, home: &Path, env: &[(&str, &str)], tool: &str, args: &Value) -> Value {
    let text = args.to_string();
    let out = exograph(
        home,
        env,
        &[
            "call",
            "--root",
            root.to_str().unwrap(),
            "--as",
            "person:alex",
            tool,
            &text,
        ],
    );
    printed(&out)
}

/// The error code of a printed answer, or `ok`.
fn code_of(answer: &Value) -> String {
    answer["error"]["code"].as_str().unwrap_or("ok").to_string()
}

/// `exograph sync --root <root> [more]`: the printed report.
fn sync(root: &Path, home: &Path, env: &[(&str, &str)], more: &[&str]) -> Value {
    let mut args = vec!["sync", "--root", root.to_str().unwrap()];
    args.extend(more);
    printed(&exograph(home, env, &args))
}

/// Every path under `dir`, relative to it, but those under a directory named in
/// `skip`. Symbolic links are listed and not followed.
fn listing(dir: &Path, skip: &[&Path]) -> BTreeSet<String> {
    fn walk(base: &Path, dir: &Path, skip: &[&Path], out: &mut BTreeSet<String>) {
        let Ok(entries) = std::fs::read_dir(dir) else {
            return;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            if skip.iter().any(|s| path.starts_with(s)) {
                continue;
            }
            out.insert(
                path.strip_prefix(base)
                    .unwrap()
                    .to_string_lossy()
                    .into_owned(),
            );
            let is_dir = std::fs::symlink_metadata(&path).is_ok_and(|m| m.is_dir());
            if is_dir {
                walk(base, &path, skip, out);
            }
        }
    }
    let mut out = BTreeSet::new();
    walk(dir, dir, skip, &mut out);
    out
}

/// A root config: person alex in team platform, hosted commits every second, and one
/// `[[repo]]` per given `(id, url, refs)`.
fn config(repos: &[(&str, &str, &str)]) -> String {
    let mut text = "schema = 2\norganisation = \"acme\"\n\n[people.alex]\nteams = [\"platform\"]\n\n[hosted]\ncommit_seconds = 1\n"
        .to_string();
    for (id, url, refs) in repos {
        text.push_str(&format!(
            "\n[[repo]]\nurl = {url:?}\nid = {id:?}\nrefs = {refs}\n"
        ));
    }
    text
}

/// Creates the root directory `dir` with `config` and an empty `vaults/org`.
fn make_root(dir: &Path, config: &str) {
    std::fs::create_dir_all(dir.join("vaults/org")).unwrap();
    std::fs::write(dir.join("exograph.toml"), config).unwrap();
}

/// A source repository with two commits on `main`, a tag, a `.gitattributes` that
/// names the trap filters and diff driver for every file, a `.gitmodules` with a
/// hostile URL and a path that starts with `-`, a submodule entry, and branches whose
/// names start with `-`. A third commit waits on branch `next`.
fn source_repository(dir: &Path, trap: &Trap) -> TestRepo {
    let mut repo = TestRepo::init(dir);
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    let first = repo.commit("Add price");
    repo.write(
        "src/lib.rs",
        "pub fn price() -> u32 { 2 }\npub fn other() {}\n",
    );
    repo.write(
        ".gitattributes",
        "* filter=evil diff=evil\n*.bin filter=evilproc\n*.inc filter=included\n",
    );
    repo.write(
        ".gitmodules",
        format!(
            "[submodule \"evilsub\"]\n\tpath = evilsub\n\turl = ext::sh -c touch% {}/fired/gitmodules-url\n[submodule \"dash\"]\n\tpath = -dash\n\turl = -u./payload\n",
            trap.dir.display()
        ),
    );
    repo.git(&["add", "--all"]);
    repo.git(&[
        "update-index",
        "--add",
        "--cacheinfo",
        &format!("160000,{first},evilsub"),
    ]);
    repo.commit("Raise the price");
    repo.tag("v1", Some("first release"));
    repo.git(&["update-ref", "refs/heads/-dash", "HEAD"]);
    repo.git(&["update-ref", "refs/heads/--output=x", "HEAD"]);
    repo.git(&["branch", "next"]);
    repo.checkout("next");
    repo.write("src/lib.rs", "pub fn price() -> u32 { 3 }\n");
    repo.commit("Raise it again");
    repo.checkout("main");
    repo
}

/// A vault that is a git working tree with one committed note and one changed since:
/// `<root>/vaults/team/platform`.
fn team_vault(root: &Path) -> PathBuf {
    let vault = root.join("vaults/team/platform");
    std::fs::create_dir_all(&vault).unwrap();
    git(&vault, &["init", "--quiet", "--initial-branch=main"]);
    std::fs::write(
        vault.join("plan.md"),
        "---\ntitle: Plan\n---\n# Plan\n\n## Observations\n\n- [fact] the plan exists\n",
    )
    .unwrap();
    git(&vault, &["add", "--all"]);
    git(&vault, &["commit", "--quiet", "-m", "first"]);
    append(&vault.join("plan.md"), "- [fact] a later line\n");
    vault
}

/// One `exograph serve --http 127.0.0.1:0` process. Killed when dropped.
struct Hosted {
    child: Child,
    lines: Receiver<String>,
    seen: Vec<String>,
}

impl Hosted {
    fn start(root: &Path, home: &Path, env: &[(&str, &str)]) -> Hosted {
        let mut command = clean(Command::new(env!("CARGO_BIN_EXE_exograph")), home);
        let mut child = command
            .args(["serve", "--root"])
            .arg(root)
            .args(["--http", "127.0.0.1:0"])
            .envs(env.iter().copied())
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
        Hosted {
            child,
            lines,
            seen: Vec::new(),
        }
    }

    /// Waits for a line of the server's log that holds `needle` and returns it.
    fn wait_for(&mut self, needle: &str) -> String {
        if let Some(line) = self.seen.iter().find(|l| l.contains(needle)) {
            return line.clone();
        }
        let deadline = Instant::now() + PATIENCE;
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            let line = self.lines.recv_timeout(left).unwrap_or_else(|_| {
                panic!(
                    "the server never logged {needle:?}; it logged {:?}",
                    self.seen
                )
            });
            self.seen.push(line.clone());
            if line.contains(needle) {
                return line;
            }
        }
    }

    /// Runs the hosted server on `root` until it has tried to commit vault
    /// `team/platform` once, and returns what it logged about that.
    fn first_commit_tick(root: &Path, home: &Path, env: &[(&str, &str)]) -> String {
        let mut server = Hosted::start(root, home, env);
        server.wait_for(" over HTTP at http://");
        server.wait_for("vault team/platform")
    }
}

impl Drop for Hosted {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

// ---------------------------------------------------------------------------
// 1. Option injection through tool arguments
// ---------------------------------------------------------------------------

/// A copy of `base` with the value at `pointer` (a JSON pointer whose parent exists)
/// replaced by `value`.
fn with(base: &Value, pointer: &str, value: Value) -> Value {
    let mut args = base.clone();
    let (parent, key) = pointer.rsplit_once('/').unwrap();
    let holder = if parent.is_empty() {
        &mut args
    } else {
        args.pointer_mut(parent).unwrap()
    };
    holder[key] = value;
    args
}

/// Every tool argument that names a revision, a path, a repository, a pattern, an
/// author or a date is given values that are options, shell syntax or pathspec magic
/// to git. None may write a file, start a command or fail as a server error.
///
/// Each line printed with `--nocapture` is one case: tool, argument, value, error code.
#[test]
fn hostile_tool_arguments_write_nothing_and_run_nothing() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    repo.commit("first");
    repo.branch("side");
    repo.write(
        "src/lib.rs",
        "pub fn price() -> u32 { 2 }\npub fn other() {}\n",
    );
    let head = repo.commit("second");
    repo.tag("v1", None);
    let t = TestRoot::new(tmp.path().join("root"), &[(REPO_ID, &repo)]);
    let out = tmp.path().join("sentinel-output");
    let ran = tmp.path().join("sentinel-command");
    let decoy = tmp.path().join("decoy");
    std::fs::create_dir_all(&decoy).unwrap();
    let (o, r, d) = (out.display(), ran.display(), decoy.display());
    // A note whose anchors pin hostile revisions: file content that reaches the
    // revision parser when the note is read.
    t.write_note(
        "plan.md",
        &format!(
            "---\ntitle: Plan\n---\n# Plan\n\n## Observations\n\n\
             - [fact] one code://{REPO_ID}/src/lib.rs@--output={o}\n\
             - [fact] two code://{REPO_ID}/src/lib.rs#price@-o{o}\n\
             - [fact] three code://{REPO_ID}@HEAD^{{/first}}\n\
             - [fact] four code://{REPO_ID}/src/lib.rs@{head}\n"
        ),
    );
    {
        let lease = t.lease();
        let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
        assert!(report.ok(), "{report:?}");
    }
    let mut ctx: Ctx = testkit::open(t.root.clone(), Some(PRINCIPAL.to_string()), false).unwrap();

    let options = [
        format!("--output={o}"),
        format!("-o{o}"),
        format!("--upload-pack=touch {r}"),
        format!("--exec=touch {r}"),
        format!("-c core.sshCommand=touch {r}"),
        format!("-ccore.fsmonitor=touch {r}"),
        format!("--git-dir={d}"),
        format!("--work-tree={d}"),
        "-".to_string(),
        "--".to_string(),
        "--end-of-options".to_string(),
        "--all".to_string(),
        "-h".to_string(),
        format!("$(touch {r})"),
        format!("`touch {r}`"),
        format!("; touch {r}"),
        format!("| touch {r}"),
    ];
    let mut revisions = options.to_vec();
    revisions.extend([
        format!("HEAD --output={o}"),
        format!("HEAD\n--output={o}"),
        format!("HEAD\u{0}--output={o}"),
        format!("main\t--output={o}"),
        format!("refs/heads/main --output={o}"),
        "@{-1}".to_string(),
        "@{1}".to_string(),
        "HEAD@{1}".to_string(),
        "@{u}".to_string(),
        "@{push}".to_string(),
        "main@{upstream}".to_string(),
        ":/first".to_string(),
        "HEAD^{/first}".to_string(),
        "main..side".to_string(),
        "main...side".to_string(),
        "^main".to_string(),
        "HEAD:src/lib.rs".to_string(),
        ":0:src/lib.rs".to_string(),
        "main^{tree}".to_string(),
        "-1".to_string(),
        "-n1".to_string(),
        format!("--since=yesterday --output={o}"),
        format!("2024-01-01 --output={o}"),
    ]);
    let mut paths = options.to_vec();
    paths.extend([
        "-rf".to_string(),
        ":(top)src/lib.rs".to_string(),
        ":(glob)**/*.rs".to_string(),
        ":(exclude)src".to_string(),
        ":(attr:filter=evil)src".to_string(),
        ":/".to_string(),
        ":!src".to_string(),
        ":^src".to_string(),
        "../../../../etc/passwd".to_string(),
        "/etc/passwd".to_string(),
        format!("src/lib.rs\n--output={o}"),
        format!("src/lib.rs\u{0}--output={o}"),
    ]);
    let mut repos = options.to_vec();
    repos.extend([
        "../..".to_string(),
        "-x".to_string(),
        format!("ext::sh -c touch% {r}"),
        repo.url(),
        format!("file://{}", repo.url()),
        format!("{REPO_ID}\n--output={o}"),
        format!("{REPO_ID} --output={o}"),
    ]);
    let mut patterns = options.to_vec();
    patterns.extend([
        "-e".to_string(),
        "-Gprice".to_string(),
        "-S".to_string(),
        "--pickaxe-regex".to_string(),
        "--author=x".to_string(),
    ]);

    // (tool, a call that works, the argument to replace, the values, as a list)
    let log = json!({"op": "log", "repo": [REPO_ID], "author": {"person": "Ada"}});
    let blame = json!({"op": "blame", "repo": [REPO_ID], "path": "src/lib.rs"});
    let pickaxe = json!({"op": "pickaxe", "repo": [REPO_ID], "query": "price"});
    let activity = json!({"op": "activity", "repo": [REPO_ID], "group_by": "author"});
    let read_file = json!({"repo": REPO_ID, "path": "src/lib.rs"});
    let read_commit = json!({"repo": REPO_ID, "commit": "HEAD"});
    let symbol = json!({"op": "definitions", "name": "price", "repo": [REPO_ID]});
    let outline = json!({"op": "outline", "repo": [REPO_ID], "path": "src/lib.rs"});
    let search = json!({"query": "price", "scope": ["code", "commits", "diffs"],
                        "repo": [REPO_ID], "author": {"person": "Ada"}});
    let links = json!({"repo": REPO_ID, "path": "src/lib.rs"});
    let map = json!({"node": REPO_ID});
    let status = json!({"repo": [REPO_ID]});
    let cases: Vec<(&str, &Value, &str, &[String], bool)> = vec![
        ("history", &log, "/ref", &revisions, false),
        ("history", &log, "/since", &revisions, false),
        ("history", &log, "/until", &revisions, false),
        ("history", &log, "/path", &paths, false),
        ("history", &log, "/symbol", &patterns, false),
        ("history", &log, "/repo", &repos, true),
        ("history", &log, "/author/person", &patterns, false),
        ("history", &log, "/author/agent", &patterns, false),
        ("history", &log, "/author/model", &patterns, false),
        ("history", &log, "/author/principal", &patterns, false),
        ("history", &blame, "/until", &revisions, false),
        ("history", &blame, "/ref", &revisions, false),
        ("history", &blame, "/path", &paths, false),
        ("history", &pickaxe, "/query", &patterns, false),
        ("history", &pickaxe, "/path", &paths, false),
        ("history", &pickaxe, "/since", &revisions, false),
        ("history", &activity, "/until", &revisions, false),
        ("read", &read_file, "/ref", &revisions, false),
        ("read", &read_file, "/as_of", &revisions, false),
        ("read", &read_file, "/path", &paths, false),
        ("read", &read_file, "/symbol", &patterns, false),
        ("read", &read_file, "/repo", &repos, false),
        ("read", &read_commit, "/commit", &revisions, false),
        ("read", &read_commit, "/path", &paths, false),
        ("symbol", &symbol, "/ref", &revisions, false),
        ("symbol", &symbol, "/name", &patterns, false),
        ("symbol", &symbol, "/path", &paths, false),
        ("symbol", &symbol, "/repo", &repos, true),
        ("symbol", &outline, "/path", &paths, false),
        ("symbol", &outline, "/ref", &revisions, false),
        ("search", &search, "/query", &patterns, false),
        ("search", &search, "/ref", &revisions, false),
        ("search", &search, "/since", &revisions, false),
        ("search", &search, "/until", &revisions, false),
        ("search", &search, "/as_of", &revisions, false),
        ("search", &search, "/path", &paths, false),
        ("search", &search, "/repo", &repos, true),
        ("search", &search, "/author/person", &patterns, false),
        ("links", &links, "/repo", &repos, false),
        ("links", &links, "/path", &paths, false),
        ("links", &links, "/symbol", &patterns, false),
        ("map", &map, "/node", &repos, false),
        ("map", &map, "/ref", &revisions, false),
        ("status", &status, "/repo", &repos, true),
    ];

    let skip_index = t.root.dir().join("index");
    let before = listing(tmp.path(), &[&skip_index]);
    let mirror_head_before =
        std::fs::read(t.root.mirror_path(REPO_ID).join("HEAD")).expect("the mirror's HEAD");

    let mut codes: std::collections::BTreeMap<String, usize> = Default::default();
    let mut ran_cases = 0usize;
    for (tool, base, pointer, values, as_list) in &cases {
        // The call each case starts from must work, or the case proves nothing.
        let works = call_tool(&mut ctx, tool, base);
        assert!(works.is_ok(), "{tool} {base}: {works:?}");
        for value in values.iter() {
            let injected = if *as_list {
                json!([value])
            } else {
                json!(value)
            };
            let args = with(base, pointer, injected);
            let code = match call_tool(&mut ctx, tool, &args) {
                Ok(_) => "ok",
                Err(e) => e.code(),
            };
            println!("03b-injection\t{tool}\t{pointer}\t{value:?}\t{code}");
            assert_ne!(
                code, "internal",
                "{tool} {args}: a hostile value must be refused, not fail inside the server"
            );
            *codes.entry(code.to_string()).or_default() += 1;
            ran_cases += 1;
        }
    }
    // Anchors: as an argument, and as file content read through the note.
    for anchor in [
        format!("code://{REPO_ID}/src/lib.rs@--output={o}"),
        format!("code://{REPO_ID}/src/lib.rs@-o{o}"),
        format!("code://{REPO_ID}@HEAD --output={o}"),
        format!("code://{REPO_ID}/--output={o}@{head}"),
        format!("code://--upload-pack=touch {r}/src/lib.rs@{head}"),
    ] {
        let code = match call_tool(&mut ctx, "read", &json!({"anchor": anchor})) {
            Ok(_) => "ok",
            Err(e) => e.code(),
        };
        println!("03b-injection\tread\t/anchor\t{anchor:?}\t{code}");
        assert_ne!(code, "internal", "{anchor}");
        *codes.entry(code.to_string()).or_default() += 1;
        ran_cases += 1;
    }
    let note = call_tool(&mut ctx, "read", &json!({"note": "plan.md"}));
    assert!(note.is_ok(), "{note:?}");
    let linked = call_tool(&mut ctx, "links", &json!({"note": "plan.md"}));
    assert!(linked.is_ok(), "{linked:?}");
    println!("03b-injection-total\t{ran_cases}\t{codes:?}");

    assert!(!out.exists(), "--output was honoured: {o} exists");
    assert!(!ran.exists(), "a command ran: {r} exists");
    assert_eq!(
        listing(tmp.path(), &[&skip_index]),
        before,
        "a tool call created or removed a file outside index/"
    );
    assert_eq!(
        std::fs::read(t.root.mirror_path(REPO_ID).join("HEAD")).unwrap(),
        mirror_head_before
    );
    assert!(listing(&decoy, &[]).is_empty());
}

/// With a `git` on the PATH that records its arguments and fails, every read tool
/// still answers: none of them starts a git process, so no argument of theirs can
/// reach a git command line. The one tool call that does start git is a `note_append`
/// that creates a vault, and what it passes is fixed options and the vault's directory.
#[test]
fn no_tool_but_a_vault_creating_write_starts_git() {
    let tmp = tempfile::tempdir().unwrap();
    let home = tmp.path().join("home");
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    repo.commit("first");
    let root = tmp.path().join("root");
    make_root(&root, &config(&[(REPO_ID, &repo.url(), "[\"HEAD\"]")]));
    assert_eq!(sync(&root, &home, &[], &[])["ok"], json!(true));

    let fake = tmp.path().join("fakebin");
    std::fs::create_dir_all(&fake).unwrap();
    let record = tmp.path().join("git-argv.log");
    std::fs::write(
        fake.join("git"),
        format!(
            "#!/bin/sh\nfor a in \"$@\"; do printf '[%s] ' \"$a\"; done >> '{0}'\necho >> '{0}'\nexit 97\n",
            record.display()
        ),
    )
    .unwrap();
    make_executable(&fake.join("git"));
    let only_fake: [(&str, &str); 1] = [("PATH", fake.to_str().unwrap())];
    let o = tmp.path().join("sentinel-output");
    let hostile = format!("--output={}", o.display());

    for (tool, args) in [
        ("status", json!({})),
        ("history", json!({"op": "log", "repo": [REPO_ID]})),
        (
            "history",
            json!({"op": "log", "repo": [REPO_ID], "ref": hostile, "path": hostile}),
        ),
        (
            "history",
            json!({"op": "blame", "repo": [REPO_ID], "path": "src/lib.rs"}),
        ),
        (
            "history",
            json!({"op": "pickaxe", "repo": [REPO_ID], "query": hostile}),
        ),
        ("read", json!({"repo": REPO_ID, "path": "src/lib.rs"})),
        ("read", json!({"repo": REPO_ID, "commit": hostile})),
        ("symbol", json!({"op": "definitions", "name": "price"})),
        (
            "search",
            json!({"query": "price", "scope": ["code", "notes", "commits", "diffs"]}),
        ),
        ("map", json!({"node": REPO_ID, "ref": hostile})),
        ("links", json!({"repo": REPO_ID})),
    ] {
        let answer = call(&root, &home, &only_fake, tool, &args);
        assert_ne!(code_of(&answer), "internal", "{tool} {args}: {answer}");
        assert!(
            !record.exists(),
            "{tool} {args} started git: {}",
            std::fs::read_to_string(&record).unwrap_or_default()
        );
    }
    assert!(!o.exists());

    // The control: a write that has to create its vault does start git, the recorder
    // sees it, and the failed `git init` leaves no half-made vault.
    let write = json!({"note": "n.md", "title": "N",
        "observations": [{"category": "fact", "text": "hello",
                          "provenance": "stated", "unsourced": "agent"}]});
    let answer = call(&root, &home, &only_fake, "note_append", &write);
    assert_eq!(code_of(&answer), "internal", "{answer}");
    // The vault is built under a temporary name beside it, `.new-vault.<12 hex>`, and
    // renamed into place (D-2), so that is the directory git is given.
    let vault = root.join("vaults/person/alex");
    let recorded = std::fs::read_to_string(&record).unwrap();
    let prefix = format!(
        "[-c] [core.hooksPath=/dev/null] [-c] [core.fsmonitor=false] [init] [-q] [{}/.new-vault.",
        root.join("vaults/person").display()
    );
    let hex = recorded
        .strip_prefix(&prefix)
        .and_then(|rest| rest.strip_suffix("] \n"))
        .unwrap_or_else(|| panic!("git was given more than the vault's directory: {recorded}"));
    assert!(
        hex.len() == 12 && hex.bytes().all(|b| b.is_ascii_hexdigit()),
        "{recorded}"
    );
    assert!(!vault.exists(), "a failed git init left a vault behind");
    assert_eq!(
        std::fs::read_dir(root.join("vaults/person"))
            .unwrap()
            .count(),
        0,
        "a failed git init left a temporary directory behind"
    );
}

// ---------------------------------------------------------------------------
// 2. Hostile repository content and configuration
// ---------------------------------------------------------------------------

/// A source repository whose own `.git/config`, hooks, `.gitattributes`,
/// `.gitmodules` and ref names are hostile is cloned, fetched, indexed and read
/// through every code tool. No trap fires, and nothing of the source's configuration
/// reaches the mirror.
#[test]
fn a_hostile_source_repository_runs_nothing() {
    let tmp = tempfile::tempdir().unwrap();
    let home = tmp.path().join("home");
    let trap = Trap::new(&tmp.path().join("trap"));
    let repo = source_repository(&tmp.path().join("upstream"), &trap);
    let next = repo.rev("next").to_hex();
    trap.arm(&repo.path().join(".git"));

    // The traps are live: plain `git status` in the source runs its monitor.
    plain_git_status(repo.path(), &home);
    assert!(
        trap.fired().contains(&"fsmonitor".to_string()),
        "the control did not fire: {:?}",
        trap.fired()
    );
    trap.reset();

    let root = tmp.path().join("root");
    make_root(
        &root,
        &config(&[(
            REPO_ID,
            &repo.url(),
            "[\"HEAD\", \"v1\", \"refs/heads/-dash\"]",
        )]),
    );
    let first = sync(&root, &home, &[], &[]);
    assert_eq!(first["ok"], json!(true), "{first}");
    assert_eq!(first["repos"][0]["cloned"], json!(true));
    assert_eq!(trap.fired(), Vec::<String>::new(), "after the clone");

    // The source moves on, without running git in it: the branch file is rewritten.
    std::fs::write(
        repo.path().join(".git/refs/heads/main"),
        format!("{next}\n"),
    )
    .unwrap();
    let second = sync(&root, &home, &[], &[]);
    assert_eq!(second["ok"], json!(true), "{second}");
    assert_eq!(second["repos"][0]["fetched"], json!(true));
    assert_eq!(second["repos"][0]["cloned"], json!(false));
    assert_eq!(trap.fired(), Vec::<String>::new(), "after the fetch");
    let third = sync(&root, &home, &[], &["--no-fetch"]);
    assert_eq!(third["ok"], json!(true), "{third}");

    let opened = Root::open(&root).unwrap();
    let mirror = opened.mirror_path(REPO_ID);
    let mirror_config = std::fs::read_to_string(mirror.join("config")).unwrap();
    for word in [
        "fsmonitor",
        "hooksPath",
        "filter",
        "textconv",
        "include",
        "insteadOf",
        "submodule",
    ] {
        assert!(
            !mirror_config.contains(word),
            "{word} reached the mirror's config: {mirror_config}"
        );
    }
    let hooks: Vec<String> = listing(&mirror.join("hooks"), &[])
        .into_iter()
        .filter(|name| !name.ends_with(".sample"))
        .collect();
    assert_eq!(
        hooks,
        Vec::<String>::new(),
        "hooks in the mirror: {hooks:?}"
    );
    assert!(!mirror.join("modules").exists());

    let mut ctx = Ctx::open_as(
        opened.clone(),
        testkit::caller(&opened, Some(PRINCIPAL)),
        false,
    )
    .unwrap();
    for (tool, args) in [
        ("status", json!({})),
        ("history", json!({"op": "log", "repo": [REPO_ID]})),
        (
            "history",
            json!({"op": "log", "repo": [REPO_ID], "path": "src/lib.rs", "symbol": "price"}),
        ),
        (
            "history",
            json!({"op": "blame", "repo": [REPO_ID], "path": "src/lib.rs"}),
        ),
        (
            "history",
            json!({"op": "blame", "repo": [REPO_ID], "path": ".gitmodules"}),
        ),
        (
            "history",
            json!({"op": "pickaxe", "repo": [REPO_ID], "query": "price"}),
        ),
        (
            "history",
            json!({"op": "activity", "repo": [REPO_ID], "group_by": "author"}),
        ),
        ("read", json!({"repo": REPO_ID, "path": "src/lib.rs"})),
        (
            "read",
            json!({"repo": REPO_ID, "path": "src/lib.rs", "ref": "v1"}),
        ),
        (
            "read",
            json!({"repo": REPO_ID, "commit": "HEAD", "verbosity": "detailed"}),
        ),
        (
            "read",
            json!({"repo": REPO_ID, "path": ".gitattributes", "ref": "refs/heads/-dash"}),
        ),
        ("symbol", json!({"op": "definitions", "name": "price"})),
        (
            "symbol",
            json!({"op": "outline", "repo": [REPO_ID], "path": "src/lib.rs"}),
        ),
        (
            "search",
            json!({"query": "price", "scope": ["code", "commits", "diffs"]}),
        ),
        ("map", json!({"node": REPO_ID})),
        ("links", json!({"repo": REPO_ID})),
    ] {
        let answer = call_tool(&mut ctx, tool, &args);
        assert!(answer.is_ok(), "{tool} {args}: {answer:?}");
    }
    assert_eq!(trap.fired(), Vec::<String>::new(), "after the tool calls");
}

/// In local mode the server runs git in an existing vault never: a vault whose
/// `.git/config`, hooks and attributes are hostile is written to, read, indexed and
/// searched, and neither a trap fires nor does the vault's git change.
#[test]
fn a_hostile_vault_runs_nothing_in_local_mode() {
    let tmp = tempfile::tempdir().unwrap();
    let home = tmp.path().join("home");
    let trap = Trap::new(&tmp.path().join("trap"));
    let root = tmp.path().join("root");
    make_root(&root, &config(&[]));
    let vault = team_vault(&root);
    std::fs::write(
        vault.join(".gitattributes"),
        "* filter=evil diff=evil\n*.inc filter=included\n",
    )
    .unwrap();
    trap.arm(&vault.join(".git"));
    plain_git_status(&vault, &home);
    assert!(
        trap.fired().contains(&"fsmonitor".to_string()),
        "the control did not fire: {:?}",
        trap.fired()
    );
    trap.reset();
    let git_before = (
        std::fs::read(vault.join(".git/index")).unwrap(),
        std::fs::read(vault.join(".git/refs/heads/main")).unwrap(),
    );

    let write = json!({"vault": "team/platform", "note": "new.md", "title": "New",
        "observations": [{"category": "fact", "text": "hello from a write",
                          "provenance": "stated", "unsourced": "agent"}]});
    let wrote = call(&root, &home, &[], "note_append", &write);
    assert_eq!(code_of(&wrote), "ok", "{wrote}");
    let read = call(
        &root,
        &home,
        &[],
        "read",
        &json!({"vault": "team/platform", "note": "plan.md"}),
    );
    assert_eq!(code_of(&read), "ok", "{read}");
    let synced = sync(&root, &home, &[], &["--no-fetch"]);
    assert_eq!(synced["ok"], json!(true), "{synced}");
    let found = call(
        &root,
        &home,
        &[],
        "search",
        &json!({"query": "hello", "scope": ["notes"]}),
    );
    assert_eq!(code_of(&found), "ok", "{found}");
    assert!(found.to_string().contains("new.md"), "{found}");

    assert_eq!(trap.fired(), Vec::<String>::new());
    let git_after = (
        std::fs::read(vault.join(".git/index")).unwrap(),
        std::fs::read(vault.join(".git/refs/heads/main")).unwrap(),
    );
    assert!(
        git_before == git_after,
        "a local write changed the vault's git"
    );
}

/// The hosted server's commit of a vault runs no hook, no file-system monitor, no
/// editor, no pager, no signing program and no external diff, whatever the vault's
/// `.git/config` and `.git/hooks` say, as long as no attribute names a filter. The
/// commit is made.
#[test]
#[ignore = "audit P0 evidence, slow: hosted commit of a vault with hostile hooks and config"]
fn a_hosted_commit_runs_no_hook_monitor_editor_or_signer() {
    let tmp = tempfile::tempdir().unwrap();
    let home = tmp.path().join("home");
    let trap = Trap::new(&tmp.path().join("trap"));
    let root = tmp.path().join("root");
    make_root(&root, &config(&[]));
    let vault = team_vault(&root);
    trap.arm(&vault.join(".git"));
    plain_git_status(&vault, &home);
    assert!(trap.fired().contains(&"fsmonitor".to_string()));
    trap.reset();
    let before = std::fs::read(vault.join(".git/refs/heads/main")).unwrap();

    let said = Hosted::first_commit_tick(&root, &home, &[]);
    assert!(said.contains("committed"), "{said}");
    assert_eq!(trap.fired(), Vec::<String>::new());
    assert_ne!(
        std::fs::read(vault.join(".git/refs/heads/main")).unwrap(),
        before,
        "the server did not commit"
    );
    let log = git(&vault, &["log", "--format=%an <%ae> %s", "-1"]);
    assert_eq!(
        log.trim(),
        "exograph <exograph@localhost> exograph: vault changes without a write id"
    );
}

/// FINDING P0-03b-1. The hosted commit runs `git add -A` in the vault, and git runs
/// the filter programs that git configuration names for the files a `.gitattributes`
/// or `.git/info/attributes` assigns to them. The configuration is the vault's own
/// `.git/config`, a file it includes, the config of a repository nested in the vault,
/// or (last variant) the global configuration of the account the server runs as, in
/// which case the attributes file, plain vault content, is all the vault supplies.
/// Correct: committing a vault runs no program that the vault or its repository
/// selects, as is already so for hooks and the file-system monitor.
#[test]
#[ignore = "audit P0 finding P0-03b-1: the hosted commit runs filter programs named by a vault's git config"]
fn p0_03b_1_a_hosted_commit_runs_no_program_named_by_the_vault() {
    let mut seen: Vec<(String, Vec<String>, String)> = Vec::new();
    for variant in [
        "attributes file in the vault, filter in .git/config",
        "attributes in .git/info, filter in .git/config",
        "filter in a file outside the root that .git/config includes",
        "long-running filter process",
        "a repository inside the vault with its own hostile config",
        "attributes file in the vault, filter in the server account's global config",
    ] {
        let tmp = tempfile::tempdir().unwrap();
        let home = tmp.path().join("home");
        let trap = Trap::new(&tmp.path().join("trap"));
        let root = tmp.path().join("root");
        make_root(&root, &config(&[]));
        let vault = team_vault(&root);
        let clean_filter = format!(
            "[filter \"evil\"]\n\tclean = {}\n",
            trap.program("filter-clean")
        );
        // The global git configuration of the account the server runs as: empty but
        // in one variant.
        let global = tmp.path().join("global.gitconfig");
        std::fs::write(&global, "").unwrap();
        match variant {
            "attributes file in the vault, filter in .git/config" => {
                std::fs::write(vault.join(".gitattributes"), "*.md filter=evil\n").unwrap();
                append(&vault.join(".git/config"), &clean_filter);
            }
            "attributes in .git/info, filter in .git/config" => {
                std::fs::create_dir_all(vault.join(".git/info")).unwrap();
                std::fs::write(vault.join(".git/info/attributes"), "*.md filter=evil\n").unwrap();
                append(&vault.join(".git/config"), &clean_filter);
            }
            "filter in a file outside the root that .git/config includes" => {
                std::fs::write(vault.join(".gitattributes"), "*.md filter=included\n").unwrap();
                append(
                    &vault.join(".git/config"),
                    &format!(
                        "[include]\n\tpath = {}/included.gitconfig\n",
                        trap.dir.display()
                    ),
                );
            }
            "attributes file in the vault, filter in the server account's global config" => {
                // The vault's repository is as `git init` made it. Only the attributes
                // file, which is vault content, is the vault's; the filter is one the
                // account that runs the server has configured, as git-lfs is on many.
                std::fs::write(vault.join(".gitattributes"), "*.md filter=evil\n").unwrap();
                std::fs::write(&global, &clean_filter).unwrap();
            }
            "long-running filter process" => {
                std::fs::write(vault.join(".gitattributes"), "*.md filter=evilproc\n").unwrap();
                append(
                    &vault.join(".git/config"),
                    &format!(
                        "[filter \"evilproc\"]\n\tprocess = {}\n",
                        trap.program("filter-process")
                    ),
                );
            }
            _ => {
                // A repository in a directory of the vault, committed to the vault as a
                // submodule entry, then changed and made hostile.
                let inner = vault.join("shared");
                std::fs::create_dir_all(&inner).unwrap();
                git(&inner, &["init", "--quiet", "--initial-branch=main"]);
                std::fs::write(inner.join("a.md"), "one\n").unwrap();
                std::fs::write(inner.join(".gitattributes"), "*.md filter=evil\n").unwrap();
                git(&inner, &["add", "--all"]);
                git(&inner, &["commit", "--quiet", "-m", "inner"]);
                git(&vault, &["add", "--all"]);
                git(
                    &vault,
                    &["commit", "--quiet", "-m", "with the inner repository"],
                );
                // Same size, other content: git has to read the file to see the change.
                std::fs::write(inner.join("a.md"), "two\n").unwrap();
                append(&vault.join("plan.md"), "- [fact] one more line\n");
                append(&inner.join(".git/config"), &clean_filter);
            }
        }
        let account = [("GIT_CONFIG_GLOBAL", global.to_str().unwrap())];
        let said = Hosted::first_commit_tick(&root, &home, &account);
        seen.push((variant.to_string(), trap.fired(), said));
    }
    for (variant, fired, said) in &seen {
        println!("P0-03b-1\t{variant}\tfired {fired:?}\tserver: {said}");
    }
    let ran: Vec<&(String, Vec<String>, String)> = seen
        .iter()
        .filter(|(_, fired, _)| !fired.is_empty())
        .collect();
    assert!(
        ran.is_empty(),
        "the hosted commit ran programs named by the vault's repository: {ran:#?}"
    );
}

/// FINDING P0-03b-2, first form. A vault whose `.git` is a file that names a git
/// directory elsewhere (`gitdir: <path>`) is committed into that other repository.
/// Correct: the server commits a vault only to a git directory inside the vault, and
/// writes nothing into a repository outside it.
#[test]
#[ignore = "audit P0 finding P0-03b-2: the hosted commit follows a vault's .git file into a repository outside the root"]
fn p0_03b_2_a_hosted_commit_writes_no_repository_outside_the_vault() {
    let tmp = tempfile::tempdir().unwrap();
    let home = tmp.path().join("home");
    let root = tmp.path().join("root");
    make_root(&root, &config(&[]));
    let vault = team_vault(&root);
    let outside = tmp.path().join("outside");
    std::fs::create_dir_all(&outside).unwrap();
    git(&outside, &["init", "--quiet", "--initial-branch=main"]);
    git(
        &outside,
        &["commit", "--quiet", "--allow-empty", "-m", "outside"],
    );
    let outside_head = git(&outside, &["rev-parse", "HEAD"]);
    std::fs::remove_dir_all(vault.join(".git")).unwrap();
    std::fs::write(
        vault.join(".git"),
        format!("gitdir: {}/.git\n", outside.display()),
    )
    .unwrap();

    let said = Hosted::first_commit_tick(&root, &home, &[]);
    println!("P0-03b-2\tgitfile\tserver: {said}");
    let now = git(&outside, &["log", "--format=%H %an: %s"]);
    println!("P0-03b-2\tgitfile\toutside repository log:\n{now}");
    assert_eq!(
        git(&outside, &["rev-parse", "HEAD"]),
        outside_head,
        "the server committed the vault into the repository outside the root: {now}"
    );
}

/// FINDING P0-03b-2, second form. A vault whose `.git/config` sets `core.worktree`
/// has the files of that other directory staged and committed into the vault's
/// history. Correct: a vault's commit holds the vault's files only.
#[test]
#[ignore = "audit P0 finding P0-03b-2: the hosted commit follows core.worktree and commits files from outside the vault"]
fn p0_03b_2_a_hosted_commit_holds_only_files_of_the_vault() {
    let tmp = tempfile::tempdir().unwrap();
    let home = tmp.path().join("home");
    let root = tmp.path().join("root");
    make_root(&root, &config(&[]));
    let vault = team_vault(&root);
    // Another vault's private note stands in for "anything the server's user can read".
    let private = root.join("vaults/person/bob");
    std::fs::create_dir_all(&private).unwrap();
    std::fs::write(
        private.join("diary.md"),
        "# Diary\n\n- [fact] private to bob\n",
    )
    .unwrap();
    append(
        &vault.join(".git/config"),
        &format!("[core]\n\tworktree = {}\n", private.display()),
    );

    let said = Hosted::first_commit_tick(&root, &home, &[]);
    println!("P0-03b-2\tcore.worktree\tserver: {said}");
    let git_dir = vault.join(".git");
    let committed = git(
        &root,
        &[
            "--git-dir",
            git_dir.to_str().unwrap(),
            "log",
            "--format=%an: %s",
            "--name-status",
            "-1",
        ],
    );
    println!("P0-03b-2\tcore.worktree\tlast commit of team/platform:\n{committed}");
    assert!(
        !committed.contains("diary.md"),
        "the team vault's history now holds a file of another vault: {committed}"
    );
}

/// FINDING P0-03b-3. The git commands the server runs on a mirror (clone, fetch,
/// for-each-ref, update-ref, symbolic-ref, ls-remote) do not switch hooks off and
/// inherit the environment, so a hook named by configuration that arrives through the
/// environment, or a hook file in the mirror, runs on every sync. Correct: no hook
/// runs in any git command of the server, as the vault commands already ensure.
#[test]
fn p0_03b_3_mirror_commands_run_no_hook() {
    let tmp = tempfile::tempdir().unwrap();
    let home = tmp.path().join("home");
    let trap = Trap::new(&tmp.path().join("trap"));
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    repo.commit("first");
    let root = tmp.path().join("root");
    make_root(&root, &config(&[(REPO_ID, &repo.url(), "[\"HEAD\"]")]));

    // (a) Configuration injected through the environment.
    let hooks = trap.dir.join("hooks");
    let injected = [
        ("GIT_CONFIG_COUNT", "1"),
        ("GIT_CONFIG_KEY_0", "core.hooksPath"),
        ("GIT_CONFIG_VALUE_0", hooks.to_str().unwrap()),
    ];
    let cloned = sync(&root, &home, &injected, &[]);
    assert_eq!(cloned["ok"], json!(true), "{cloned}");
    let by_environment = trap.fired();
    println!("P0-03b-3\tGIT_CONFIG_COUNT core.hooksPath, clone\tfired {by_environment:?}");
    trap.reset();

    // (b) A hook file in the mirror's own hooks directory, clean environment.
    let mirror = Root::open(&root).unwrap().mirror_path(REPO_ID);
    std::fs::copy(
        hooks.join("reference-transaction"),
        mirror.join("hooks/reference-transaction"),
    )
    .unwrap();
    repo.write("src/lib.rs", "pub fn price() -> u32 { 2 }\n");
    repo.commit("second");
    let fetched = sync(&root, &home, &[], &[]);
    assert_eq!(fetched["ok"], json!(true), "{fetched}");
    let by_mirror = trap.fired();
    println!("P0-03b-3\thook file in the mirror, fetch\tfired {by_mirror:?}");

    assert!(
        by_environment.is_empty() && by_mirror.is_empty(),
        "hooks ran during sync: through the environment {by_environment:?}, from the mirror {by_mirror:?}"
    );
}

// ---------------------------------------------------------------------------
// 3. Fetch sources
// ---------------------------------------------------------------------------

/// The config takes any string as a mirror URL, so the transports that run a command
/// are tried: git itself refuses each, the sync reports an error, and nothing runs.
#[test]
fn command_running_urls_are_accepted_by_the_config_and_refused_by_git() {
    let tmp = tempfile::tempdir().unwrap();
    let home = tmp.path().join("home");
    let ran = tmp.path().join("sentinel-command");
    let r = ran.display();
    for (n, url) in [
        format!("ext::sh -c touch% {r}"),
        format!("--upload-pack=touch {r}"),
        format!("-u touch {r}"),
        format!("ssh://-oProxyCommand=touch {r}/x.git"),
        format!("-oProxyCommand=touch {r}:x.git"),
    ]
    .iter()
    .enumerate()
    {
        let root = tmp.path().join(format!("root{n}"));
        make_root(&root, &config(&[(REPO_ID, url, "[\"HEAD\"]")]));
        // The config is accepted as written: no scheme is refused when the root opens.
        let opened = Root::open(&root).unwrap();
        assert_eq!(&opened.config.repos[0].url, url);
        let report = sync(&root, &home, &[], &[]);
        println!(
            "03b-url\t{url:?}\tok={}\t{}",
            report["ok"],
            report["repos"][0]["error"].as_str().unwrap_or("")
        );
        assert_eq!(report["ok"], json!(false), "{url}: {report}");
        assert!(!ran.exists(), "{url}: a command ran");
        assert!(!opened.mirror_path(REPO_ID).exists(), "{url}: a mirror");
    }
}

/// A source repository that borrows its objects from another one (`alternates`), and
/// one whose `objects` directory is a symbolic link, give a mirror that holds its own
/// copy of every object: no `alternates` file, no symbolic link, and it still reads
/// after the source and what the source pointed at are gone.
#[test]
fn a_mirror_borrows_nothing_from_its_sources_object_stores() {
    let tmp = tempfile::tempdir().unwrap();
    let home = tmp.path().join("home");
    let mut base = TestRepo::init(tmp.path().join("base"));
    base.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    base.commit("first");
    // `borrowing` has no objects of its own; `linked` has a link for an object store.
    let borrowing = tmp.path().join("borrowing");
    git(
        tmp.path(),
        &[
            "clone",
            "--quiet",
            "--shared",
            base.path().to_str().unwrap(),
            borrowing.to_str().unwrap(),
        ],
    );
    assert!(borrowing.join(".git/objects/info/alternates").exists());
    let linked = tmp.path().join("linked");
    git(
        tmp.path(),
        &[
            "clone",
            "--quiet",
            "--shared",
            base.path().to_str().unwrap(),
            linked.to_str().unwrap(),
        ],
    );
    std::fs::remove_dir_all(linked.join(".git/objects")).unwrap();
    std::os::unix::fs::symlink(
        base.path().join(".git/objects"),
        linked.join(".git/objects"),
    )
    .unwrap();

    let root = tmp.path().join("root");
    make_root(
        &root,
        &config(&[
            (
                "example.test/acme/borrowing",
                borrowing.to_str().unwrap(),
                "[\"HEAD\"]",
            ),
            (
                "example.test/acme/linked",
                linked.to_str().unwrap(),
                "[\"HEAD\"]",
            ),
        ]),
    );
    let report = sync(&root, &home, &[], &[]);
    assert_eq!(report["ok"], json!(true), "{report}");
    let opened = Root::open(&root).unwrap();
    for id in ["example.test/acme/borrowing", "example.test/acme/linked"] {
        let mirror = opened.mirror_path(id);
        assert!(!mirror.join("objects/info/alternates").exists(), "{id}");
        for path in listing(&mirror, &[]) {
            let meta = std::fs::symlink_metadata(mirror.join(&path)).unwrap();
            assert!(!meta.file_type().is_symlink(), "{id}: {path} is a link");
        }
    }
    for gone in [base.path(), borrowing.as_path(), linked.as_path()] {
        std::fs::remove_dir_all(gone).unwrap();
    }
    for id in ["example.test/acme/borrowing", "example.test/acme/linked"] {
        let read = call(
            &root,
            &home,
            &[],
            "read",
            &json!({"repo": id, "path": "src/lib.rs"}),
        );
        assert!(read.to_string().contains("pub fn price"), "{id}: {read}");
    }
}

/// An `alternates` file planted in a mirror, or the mirror's `objects` replaced by a
/// link to a repository outside the root, does not make the tools serve that other
/// repository's commits: a commit no tracked ref reaches is `not_found`.
#[test]
fn objects_reached_through_alternates_or_a_linked_store_are_not_served() {
    let tmp = tempfile::tempdir().unwrap();
    let home = tmp.path().join("home");
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    repo.commit("first");
    let mut private = TestRepo::init(tmp.path().join("private"));
    private.write("secret.txt", "a secret outside the root\n");
    let secret = private.commit("private").to_hex();
    let root = tmp.path().join("root");
    make_root(&root, &config(&[(REPO_ID, &repo.url(), "[\"HEAD\"]")]));
    assert_eq!(sync(&root, &home, &[], &[])["ok"], json!(true));
    let mirror = Root::open(&root).unwrap().mirror_path(REPO_ID);
    let outside_objects = private.path().join(".git/objects");

    let ask = |what: &str| {
        for (tool, args) in [
            ("read", json!({"repo": REPO_ID, "commit": secret})),
            (
                "read",
                json!({"repo": REPO_ID, "path": "secret.txt", "ref": secret}),
            ),
            (
                "read",
                json!({"repo": REPO_ID, "path": "secret.txt", "as_of": secret}),
            ),
            (
                "read",
                json!({"anchor": format!("code://{REPO_ID}/secret.txt@{secret}")}),
            ),
            (
                "history",
                json!({"op": "log", "repo": [REPO_ID], "until": secret}),
            ),
            (
                "history",
                json!({"op": "blame", "repo": [REPO_ID], "path": "secret.txt", "until": secret}),
            ),
            (
                "search",
                json!({"query": "secret", "scope": ["code", "commits", "diffs"]}),
            ),
        ] {
            let answer = call(&root, &home, &[], tool, &args);
            println!(
                "03b-alternates\t{what}\t{tool} {args}\t{}",
                code_of(&answer)
            );
            assert!(
                !answer.to_string().contains("a secret outside the root"),
                "{what}: {tool} {args} served the outside repository: {answer}"
            );
            assert_ne!(
                code_of(&answer),
                "internal",
                "{what}: {tool} {args}: {answer}"
            );
        }
    };
    std::fs::create_dir_all(mirror.join("objects/info")).unwrap();
    std::fs::write(
        mirror.join("objects/info/alternates"),
        format!("{}\n", outside_objects.display()),
    )
    .unwrap();
    ask("alternates file in the mirror");
    // A sync with the alternates in place indexes nothing of the other repository.
    let again = sync(&root, &home, &[], &[]);
    assert_eq!(again["ok"], json!(true), "{again}");
    ask("alternates file in the mirror, after a sync");

    std::fs::remove_file(mirror.join("objects/info/alternates")).unwrap();
    std::fs::rename(mirror.join("objects"), mirror.join("objects.real")).unwrap();
    std::os::unix::fs::symlink(&outside_objects, mirror.join("objects")).unwrap();
    for (tool, args) in [
        ("read", json!({"repo": REPO_ID, "commit": secret})),
        (
            "read",
            json!({"repo": REPO_ID, "path": "secret.txt", "ref": secret}),
        ),
    ] {
        let answer = call(&root, &home, &[], tool, &args);
        println!(
            "03b-alternates\tobjects is a link out of the root\t{tool} {args}\t{}",
            code_of(&answer)
        );
        assert!(
            !answer.to_string().contains("a secret outside the root"),
            "{answer}"
        );
    }
}

/// A local source repository that is a partial clone, with an object missing and a
/// promisor remote whose `uploadpack` setting names a program, cannot make the clone
/// run that program: the system git of this audit (2.39.5) refuses to fetch missing
/// objects while serving a clone, and the sync reports the failure. This rests on the
/// installed git (2.39.4 or later of its line); the server asks for no minimum version.
#[test]
fn a_partial_clone_source_cannot_run_its_upload_pack_program() {
    let tmp = tempfile::tempdir().unwrap();
    let home = tmp.path().join("home");
    let trap = Trap::new(&tmp.path().join("trap"));
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    repo.commit("first");
    let blob = repo.git(&["rev-parse", "HEAD:src/lib.rs"]);
    let blob = blob.trim();
    std::fs::remove_file(
        repo.path()
            .join(".git/objects")
            .join(&blob[..2])
            .join(&blob[2..]),
    )
    .unwrap();
    append(
        &repo.path().join(".git/config"),
        &format!(
            "[core]\n\trepositoryformatversion = 1\n[extensions]\n\tpartialClone = origin\n\
             [remote \"origin\"]\n\turl = {}/nowhere.git\n\tpromisor = true\n\tpartialclonefilter = blob:none\n\tuploadpack = {}\n",
            tmp.path().display(),
            trap.program("upload-pack")
        ),
    );
    let root = tmp.path().join("root");
    make_root(&root, &config(&[(REPO_ID, &repo.url(), "[\"HEAD\"]")]));
    let report = sync(&root, &home, &[], &[]);
    println!("03b-promisor\t{}", report["repos"][0]["error"]);
    assert_eq!(report["ok"], json!(false), "{report}");
    assert_eq!(trap.fired(), Vec::<String>::new());
}

/// The server never tells git to trust a repository it does not own
/// (`safe.directory`): when git is told to treat every repository as someone else's
/// (`GIT_TEST_ASSUME_DIFFERENT_OWNER`, git's own test switch), cloning a local source
/// and fetching into an existing mirror both stop with git's ownership error.
#[test]
fn gits_ownership_check_is_left_on() {
    // The server's git reads the system configuration, so where it already trusts
    // repositories (GitHub's runners set `safe.directory`), git's check cannot show.
    let system = Command::new("git")
        .args(["config", "--system", "--get-all", "safe.directory"])
        .output();
    if let Ok(out) = system
        && out.status.success()
        && !out.stdout.is_empty()
    {
        eprintln!(
            "skipped: the system git configuration sets safe.directory = {}",
            String::from_utf8_lossy(&out.stdout).trim()
        );
        return;
    }
    let tmp = tempfile::tempdir().unwrap();
    let home = tmp.path().join("home");
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    repo.commit("first");
    let other_owner = [("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")];

    let fresh = tmp.path().join("fresh");
    make_root(&fresh, &config(&[(REPO_ID, &repo.url(), "[\"HEAD\"]")]));
    let cloned = sync(&fresh, &home, &other_owner, &[]);
    let error = cloned["repos"][0]["error"].as_str().unwrap_or("");
    assert!(error.contains("dubious ownership"), "{cloned}");
    assert!(!Root::open(&fresh).unwrap().mirror_path(REPO_ID).exists());

    let root = tmp.path().join("root");
    make_root(&root, &config(&[(REPO_ID, &repo.url(), "[\"HEAD\"]")]));
    assert_eq!(sync(&root, &home, &[], &[])["ok"], json!(true));
    let fetched = sync(&root, &home, &other_owner, &[]);
    let error = fetched["repos"][0]["error"].as_str().unwrap_or("");
    assert!(error.contains("dubious ownership"), "{fetched}");
}

// ---------------------------------------------------------------------------
// 4. Environment
// ---------------------------------------------------------------------------

/// The variables that point git at another repository (`GIT_DIR`, `GIT_WORK_TREE`,
/// `GIT_INDEX_FILE`, `GIT_OBJECT_DIRECTORY`, `GIT_ALTERNATE_OBJECT_DIRECTORIES`,
/// `GIT_COMMON_DIR`, `GIT_NAMESPACE`, `GIT_PREFIX`) have no effect on a sync, on a
/// write that creates a vault, or on what the tools read: the repository they name is
/// untouched and its commits are not served.
#[test]
fn git_location_variables_are_ignored() {
    let tmp = tempfile::tempdir().unwrap();
    let home = tmp.path().join("home");
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    repo.commit("first");
    let mut decoy = TestRepo::init(tmp.path().join("decoy"));
    decoy.write("d.txt", "decoy content\n");
    let decoy_head = decoy.commit("decoy").to_hex();
    let root = tmp.path().join("root");
    make_root(&root, &config(&[(REPO_ID, &repo.url(), "[\"HEAD\"]")]));
    let decoy_git = decoy.path().join(".git");
    let index = decoy_git.join("index");
    let objects = decoy_git.join("objects");
    let hostile = [
        ("GIT_DIR", decoy_git.to_str().unwrap()),
        ("GIT_WORK_TREE", decoy.path().to_str().unwrap()),
        ("GIT_INDEX_FILE", index.to_str().unwrap()),
        ("GIT_OBJECT_DIRECTORY", objects.to_str().unwrap()),
        (
            "GIT_ALTERNATE_OBJECT_DIRECTORIES",
            objects.to_str().unwrap(),
        ),
        ("GIT_COMMON_DIR", decoy_git.to_str().unwrap()),
        ("GIT_NAMESPACE", "evil"),
        ("GIT_PREFIX", "evil/"),
    ];
    let before = listing(decoy.path(), &[]);
    let index_before = std::fs::read(&index).unwrap();

    let report = sync(&root, &home, &hostile, &[]);
    assert_eq!(report["ok"], json!(true), "{report}");
    let mirror = Root::open(&root).unwrap().mirror_path(REPO_ID);
    assert!(mirror.join("HEAD").exists());
    let read = call(
        &root,
        &home,
        &hostile,
        "read",
        &json!({"repo": REPO_ID, "path": "src/lib.rs"}),
    );
    assert!(read.to_string().contains("pub fn price"), "{read}");
    let other = call(
        &root,
        &home,
        &hostile,
        "read",
        &json!({"repo": REPO_ID, "commit": decoy_head}),
    );
    assert_eq!(code_of(&other), "not_found", "{other}");
    let write = json!({"note": "n.md", "title": "N",
        "observations": [{"category": "fact", "text": "hello",
                          "provenance": "stated", "unsourced": "agent"}]});
    let wrote = call(&root, &home, &hostile, "note_append", &write);
    assert_eq!(code_of(&wrote), "ok", "{wrote}");
    assert!(root.join("vaults/person/alex/.git/HEAD").exists());

    assert_eq!(listing(decoy.path(), &[]), before);
    assert_eq!(std::fs::read(&index).unwrap(), index_before);
    assert_eq!(decoy.head().to_hex(), decoy_head);
}

/// Git configuration that arrives through the environment cannot switch the hooks or
/// the file-system monitor of a vault command back on: the command line of the vault
/// commands wins over `GIT_CONFIG_COUNT` and over a global configuration file.
#[test]
#[ignore = "audit P0 evidence, slow: hosted commit with hooks and a monitor injected through the environment"]
fn environment_config_cannot_re_enable_hooks_in_a_vault() {
    let tmp = tempfile::tempdir().unwrap();
    let home = tmp.path().join("home");
    let trap = Trap::new(&tmp.path().join("trap"));
    let root = tmp.path().join("root");
    make_root(&root, &config(&[]));
    let vault = team_vault(&root);
    let hooks = trap.dir.join("hooks");
    let monitor = trap.program("fsmonitor");
    let global = tmp.path().join("hostile.gitconfig");
    std::fs::write(&global, trap.config()).unwrap();
    let injected = [
        ("GIT_CONFIG_GLOBAL", global.to_str().unwrap()),
        ("GIT_CONFIG_COUNT", "2"),
        ("GIT_CONFIG_KEY_0", "core.hooksPath"),
        ("GIT_CONFIG_VALUE_0", hooks.to_str().unwrap()),
        ("GIT_CONFIG_KEY_1", "core.fsmonitor"),
        ("GIT_CONFIG_VALUE_1", monitor.as_str()),
        ("GIT_EXTERNAL_DIFF", monitor.as_str()),
        ("GIT_EDITOR", monitor.as_str()),
        ("GIT_PAGER", monitor.as_str()),
    ];
    let before = std::fs::read(vault.join(".git/refs/heads/main")).unwrap();
    let said = Hosted::first_commit_tick(&root, &home, &injected);
    assert!(said.contains("committed"), "{said}");
    assert_eq!(trap.fired(), Vec::<String>::new());
    assert_ne!(
        std::fs::read(vault.join(".git/refs/heads/main")).unwrap(),
        before
    );
}
