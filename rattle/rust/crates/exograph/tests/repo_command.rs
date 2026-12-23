//! `exograph repo add`, `remove` and `list`, by running the program Cargo builds with the
//! system's git, as a user and an MCP client start it: the original's
//! `tests/repo_command.rs`, and what its unit tests ask of git itself. Like
//! `tests/git.rs`, these tests start programs and run only under Cargo.
#![cfg(unix)]

use exo_cli::repo::ADDED;
use exo_json::Value;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, ChildStdout, Command, Output, Stdio};
use std::sync::mpsc::Receiver;
use std::time::{Duration, Instant};

/// The default `[fetch] poll_seconds`, which the roots here use.
const POLL: Duration = Duration::from_secs(90);

/// A machine with a home directory, a root made by `exograph init`, and a remote.
struct Machine {
    dir: PathBuf,
    root: PathBuf,
}

impl Drop for Machine {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

impl Machine {
    /// Everything under `https://example.test/` is served from `<dir>/remote/`, by the
    /// `insteadOf` of the user's git configuration.
    fn new(name: &str) -> Machine {
        let dir = std::env::temp_dir().join(format!("exo-repo-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir(&dir).unwrap();
        let dir = dir.canonicalize().unwrap();
        std::fs::create_dir(dir.join("home")).unwrap();
        std::fs::write(
            dir.join("home/.gitconfig"),
            format!(
                "[url \"{}/remote/\"]\n\tinsteadOf = https://example.test/\n",
                dir.display()
            ),
        )
        .unwrap();
        let machine = Machine {
            root: dir.join("root"),
            dir,
        };
        let made = machine.run(&["init", "--no-clients", "--name", "alex"], None);
        assert!(made.status.success(), "{made:?}");
        machine
    }

    fn program(&self, program: &str) -> Command {
        let mut command = Command::new(program);
        command
            .env_clear()
            .env("PATH", std::env::var_os("PATH").unwrap())
            .env("HOME", self.dir.join("home"))
            .env("USER", "alex")
            .current_dir(&self.dir);
        command
    }

    fn command(&self, args: &[&str]) -> Command {
        let mut command = self.program(env!("CARGO_BIN_EXE_exograph"));
        command.args(args).env("EXOGRAPH_ROOT", &self.root);
        command
    }

    fn run(&self, args: &[&str], cwd: Option<&Path>) -> Output {
        let mut command = self.command(args);
        if let Some(cwd) = cwd {
            command.current_dir(cwd);
        }
        command.output().unwrap()
    }

    /// Runs a command that must succeed; its standard output as JSON, and its standard
    /// error.
    fn json(&self, args: &[&str], cwd: Option<&Path>) -> (Value, String) {
        let out = self.run(args, cwd);
        let said = String::from_utf8(out.stderr).unwrap();
        assert!(out.status.success(), "{args:?}: {said}");
        let printed = String::from_utf8(out.stdout).unwrap();
        (exo_json::parse(&printed).unwrap(), said)
    }

    /// Runs a command that must fail with exit code 1; its standard error.
    fn refused(&self, args: &[&str], cwd: Option<&Path>) -> String {
        let out = self.run(args, cwd);
        let said = String::from_utf8(out.stderr).unwrap();
        assert_eq!(
            (out.status.code(), out.stdout.as_slice()),
            (Some(1), &b""[..]),
            "{args:?}: {said}"
        );
        said
    }

    fn config(&self) -> String {
        std::fs::read_to_string(self.root.join("exograph.toml")).unwrap()
    }

    fn git(&self, dir: &Path, args: &[&str]) {
        let output = self
            .program("git")
            .arg("-C")
            .arg(dir)
            .args(["-c", "user.name=T", "-c", "user.email=t@example.test"])
            .args(args)
            .output()
            .unwrap();
        assert!(output.status.success(), "{args:?}: {output:?}");
    }

    fn commit(&self, dir: &Path, file: &str, text: &str, message: &str) {
        let path = dir.join(file);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, text).unwrap();
        self.git(dir, &["add", "."]);
        self.git(dir, &["commit", "-qm", message]);
    }

    /// A repository at `<dir>/<rel>` with one Rust file that defines `name`.
    fn repo(&self, rel: &str, name: &str) -> PathBuf {
        let dir = self.dir.join(rel);
        std::fs::create_dir_all(&dir).unwrap();
        self.git(&dir, &["init", "-q", "-b", "main"]);
        self.commit(
            &dir,
            "src/lib.rs",
            &format!("pub fn {name}() {{}}\n"),
            "Add the code",
        );
        dir
    }

    fn serve(&self) -> Server {
        let mut child = self
            .command(&["serve"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .unwrap();
        let mut server = Server {
            stdin: child.stdin.take().unwrap(),
            lines: lines_of(child.stdout.take().unwrap()),
            child,
            next_id: 0,
        };
        server.request(
            "initialize",
            r#"{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"test","version":"1"}}"#,
        );
        let ready = r#"{"jsonrpc":"2.0","method":"notifications/initialized"}"#;
        writeln!(server.stdin, "{ready}").unwrap();
        server
    }
}

fn lines_of(stdout: ChildStdout) -> Receiver<String> {
    let (sender, lines) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        for line in BufReader::new(stdout).lines() {
            let Ok(line) = line else { break };
            if sender.send(line).is_err() {
                break;
            }
        }
    });
    lines
}

struct Server {
    child: Child,
    stdin: ChildStdin,
    /// The lines it writes, read by a thread, so that one that hangs fails the test.
    lines: Receiver<String>,
    next_id: u64,
}

impl Server {
    /// The result of a request whose parameters are the JSON text `params`.
    fn request(&mut self, method: &str, params: &str) -> Value {
        self.next_id += 1;
        let id = self.next_id;
        writeln!(
            self.stdin,
            r#"{{"jsonrpc":"2.0","id":{id},"method":"{method}","params":{params}}}"#
        )
        .unwrap();
        let deadline = Instant::now() + POLL;
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            let line = self.lines.recv_timeout(left).expect("the server answers");
            let frame = exo_json::parse(&line).unwrap();
            if frame["id"].as_u64() == Some(id) {
                return frame["result"].clone();
            }
        }
    }

    fn tool(&mut self, tool: &str, arguments: &str) -> Value {
        self.request(
            "tools/call",
            &format!(r#"{{"name":"{tool}","arguments":{arguments}}}"#),
        )
    }

    /// The structured answer of a tool call that must succeed.
    fn call(&mut self, tool: &str, arguments: &str) -> Value {
        let answer = self.tool(tool, arguments);
        assert_eq!(answer["isError"].as_bool(), Some(false), "{tool}: {answer}");
        answer["structuredContent"].clone()
    }

    /// The refs of the repository that `status` lists as indexed.
    fn indexed(&mut self, id: &str) -> Vec<String> {
        // The concise answer lists only what is behind.
        let status = self.call("status", r#"{"verbosity":"detailed"}"#);
        let mut refs = Vec::new();
        for repo in status["repos"].as_array().unwrap() {
            if repo["repo"].as_str() == Some(id) && repo["indexed"].is_string() {
                refs.push(repo["ref"].as_str().unwrap().to_string());
            }
        }
        refs
    }

    /// Whether `search` finds the function in some repository. Nothing indexed at all is
    /// an error of the tool, and not found.
    fn finds(&mut self, name: &str) -> bool {
        let answer = self.tool("search", &format!(r#"{{"query":"{name}"}}"#));
        if answer["isError"].as_bool() == Some(true) {
            let code = &answer["structuredContent"]["error"]["code"];
            assert_eq!(code.as_str(), Some("not_indexed"), "{answer}");
            return false;
        }
        for hit in answer["structuredContent"]["hits"].as_array().unwrap() {
            if hit["loc"]["path"].as_str() == Some("src/lib.rs") {
                return true;
            }
        }
        false
    }

    /// Whether this process indexes the root (`indexer`) or reads what another does.
    fn role(&mut self) -> String {
        let status = self.call("status", "{}");
        status["server"]["role"].as_str().unwrap().to_string()
    }

    fn running(&mut self) -> bool {
        self.child.try_wait().unwrap().is_none()
    }

    /// Waits until the server lists the repository as indexed and finds its code, which
    /// must happen within one poll.
    fn serves(&mut self, id: &str, name: &str) {
        let started = Instant::now();
        while self.indexed(id).is_empty() || !self.finds(name) {
            assert!(
                started.elapsed() < POLL,
                "{id} is not served within one poll"
            );
            std::thread::sleep(Duration::from_millis(100));
        }
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn text(path: &Path) -> &str {
    path.to_str().unwrap()
}

/// The acceptance scenario of issue #329, as the original's test of the same name has
/// it: several servers run on a root, one command adds a local checkout, and within one
/// `poll_seconds` every one of them lists it and finds its code. `list` shows it, the
/// same command again says that it is there, `sync` beside the servers says that it has
/// nothing to do, and `remove` takes it out of every session at its next call. None is
/// restarted.
#[test]
fn one_command_adds_a_checkout_to_every_running_server() {
    let machine = Machine::new("add");
    let before = machine.config();
    let mut servers: Vec<Server> = (0..3).map(|_| machine.serve()).collect();
    let roles: Vec<String> = servers.iter_mut().map(Server::role).collect();
    assert_eq!(
        roles.iter().filter(|role| *role == "indexer").count(),
        1,
        "{roles:?}"
    );
    assert_eq!(
        roles.iter().filter(|role| *role == "reader").count(),
        2,
        "{roles:?}"
    );

    let checkout = machine.repo("work/quokka", "render_quokka");
    let added_at = Instant::now();
    let (added, said) = machine.json(&["repo", "add", "."], Some(&checkout));
    let id = added["id"].as_str().unwrap().to_string();
    assert!(id.ends_with("/work/quokka"), "{added}");
    assert_eq!(added["url"].as_str(), Some(text(&checkout)));
    assert_eq!(
        added["refs"],
        exo_json::parse(r#"["HEAD"]"#).unwrap(),
        "{added}"
    );
    // All of standard error: the note of what is tracked, and what happens next.
    assert_eq!(
        said,
        format!(
            "exograph: tracking the local repository itself, {here}, because it has no remote \
             called origin; commits are indexed without a push\nexograph: {ADDED}\n",
            here = text(&checkout)
        )
    );
    assert_eq!(
        machine.config(),
        format!(
            "{before}\n[[repo]]\nurl  = \"{}\"\nrefs = [\"HEAD\"]\n",
            checkout.display()
        )
    );
    for server in &mut servers {
        server.serves(&id, "render_quokka");
    }
    let took = added_at.elapsed();
    println!("served by all three after {took:?}");
    assert!(took < POLL, "{took:?}");

    // The same command again says that it is there.
    let said = machine.refused(&["repo", "add", "."], Some(&checkout));
    assert!(said.contains("configured already"), "{said}");
    let (list, _) = machine.json(&["repo", "list"], None);
    assert_eq!(
        list["repos"].as_array().unwrap(),
        std::slice::from_ref(&added)
    );

    // `sync` has nothing to do beside a server, and says so.
    let said = machine.refused(&["sync"], None);
    assert!(
        said.contains("within seconds") && said.contains("every 90 seconds"),
        "{said}"
    );
    assert!(said.contains("`status`"), "{said}");

    // Removed: the file is as `init` left it but for the empty line that stood before
    // the table, and the repository is gone from every session at its next call.
    let (removed, _) = machine.json(&["repo", "remove", &id], None);
    assert_eq!(removed, added);
    assert_eq!(machine.config(), format!("{before}\n"));
    for server in &mut servers {
        let status = server.call("status", r#"{"verbosity":"detailed"}"#);
        assert_eq!(status["repos"].as_array().unwrap(), []);
        let found = server.call("search", r#"{"query":"render_quokka"}"#);
        assert_eq!(found["hits"].as_array().unwrap(), []);
    }
    let (list, _) = machine.json(&["repo", "list"], None);
    assert_eq!(list["repos"].as_array().unwrap(), []);

    // All the time it was the same three processes, in the same roles.
    for (server, role) in servers.iter_mut().zip(roles) {
        assert!(server.running());
        assert_eq!(server.role(), role);
    }
}

/// What this program says of a remote that does not answer, where the original repeats
/// what git wrote (difference 18 of `exo_cli`).
const NO_ANSWER: &str = "git: git ls-remote failed (exit status: 128): Git reported an error \
                         (check the repository, network and mirror)";

/// The remote is asked by the program itself, as a sync would fetch from it: one that
/// does not answer, and one that answers and has no ref yet. The reference's unit tests
/// have the first two cases with its own git; here the unit tests play the remote.
#[test]
fn a_remote_that_does_not_answer_and_one_that_has_no_ref_yet() {
    let machine = Machine::new("answers");
    let dead = "http://127.0.0.1:1/a/b.git";

    // A URL is added as given, and the note says that nothing is there now.
    let (added, said) = machine.json(&["repo", "add", dead], None);
    assert_eq!(
        (added["id"].as_str(), added["url"].as_str()),
        (Some("127.0.0.1/a/b"), Some(dead))
    );
    assert_eq!(
        said,
        format!(
            "exograph: {dead} does not answer now, so nothing is indexed until it does: \
             {NO_ANSWER}\nexograph: {ADDED}\n"
        )
    );

    // A checkout of it is tracked itself.
    let checkout = machine.repo("work/dead", "render_bilby");
    machine.git(&checkout, &["config", "remote.origin.url", dead]);
    let (added, said) = machine.json(&["repo", "add", "work/dead"], None);
    assert_eq!(added["url"].as_str(), Some(text(&checkout)));
    assert_eq!(
        said,
        format!(
            "exograph: tracking the local repository itself, {here}, because its origin {dead} \
             does not answer ({NO_ANSWER}); commits are indexed without a push\nexograph: \
             {ADDED}\n",
            here = text(&checkout)
        )
    );

    // An origin before the first push answers, with nothing: it is tracked, and the
    // notes say what is not there.
    let upstream = machine.dir.join("remote/acme/new.git");
    std::fs::create_dir_all(&upstream).unwrap();
    machine.git(&upstream, &["init", "-q", "--bare", "-b", "main"]);
    let checkout = machine.repo("work/new", "render_numbat");
    let origin = "https://example.test/acme/new.git";
    machine.git(&checkout, &["config", "remote.origin.url", origin]);
    let (added, said) = machine.json(&["repo", "add", "work/new"], None);
    assert_eq!(
        (added["id"].as_str(), added["url"].as_str()),
        (Some("example.test/acme/new"), Some(origin))
    );
    assert_eq!(added["refs"], exo_json::parse(r#"["HEAD"]"#).unwrap());
    assert_eq!(
        said,
        format!(
            "exograph: tracking {origin}, the origin of {here}: what is pushed there is indexed. \
             To index the local repository instead, unpushed commits included, add \
             file://{here}\nexograph: the branch you are on, main, is not on the origin, so it \
             is not indexed\nexograph: {origin} has no ref HEAD now\nexograph: {ADDED}\n",
            here = text(&checkout)
        )
    );
    // The same remote by its URL, with a branch that is named.
    let add = ["repo", "add", origin, "--ref", "main", "--id", "n/2"];
    let (_, said) = machine.json(&add, None);
    assert_eq!(
        said,
        format!("exograph: {origin} has no ref main now\nexograph: {ADDED}\n")
    );
}

/// A ref is there when a sync would fetch it under that name. The original asks
/// `git ls-remote` with the name as a pattern, which also matches a ref that ends with
/// `/<name>`, and is silent in the first and the third case here (difference 18 of
/// `exo_cli`).
#[test]
fn a_ref_is_there_only_when_a_sync_would_fetch_it() {
    let machine = Machine::new("refs");
    let upstream = machine.repo("remote/acme/deep.git", "render_wombat");
    machine.git(&upstream, &["branch", "a/x"]);
    machine.git(&upstream, &["tag", "a/t"]);
    let origin = "https://example.test/acme/deep.git";
    for (id, refs, notes) in [
        ("d/1", &["x"][..], &["x"][..]),
        ("d/2", &["a/x", "heads/a/x", "main", "a/t"][..], &[][..]),
        ("d/3", &["t", "a/x", "x"][..], &["t", "x"][..]),
    ] {
        let mut add = vec!["repo", "add", origin, "--id", id];
        for name in refs {
            add.extend(["--ref", name]);
        }
        let (added, said) = machine.json(&add, None);
        assert_eq!(added["refs"].as_array().unwrap().len(), refs.len());
        let mut expected = String::new();
        for name in notes {
            expected.push_str(&format!("exograph: {origin} has no ref {name} now\n"));
        }
        expected.push_str(&format!("exograph: {ADDED}\n"));
        assert_eq!(said, expected, "{refs:?}");
    }
}

/// A checkout of a remote is tracked at the remote, with the branch it is on when that
/// was pushed.
#[test]
fn a_checkout_of_a_remote_is_tracked_at_its_origin() {
    let machine = Machine::new("origin");
    let upstream = machine.repo("remote/acme/pay.git", "render_wombat");
    machine.git(&upstream, &["checkout", "-q", "-b", "feature"]);
    machine.commit(
        &upstream,
        "src/more.rs",
        "pub fn render_numbat() {}\n",
        "Add more",
    );
    machine.git(&upstream, &["checkout", "-q", "main"]);
    let checkout = machine.repo("work/pay", "not_pushed");
    // The password is not written down.
    let origin = "https://someone:t0ken@example.test/acme/pay.git";
    machine.git(&checkout, &["config", "remote.origin.url", origin]);

    let (added, said) = machine.json(&["repo", "add", "work/pay"], None);
    assert_eq!(added["id"].as_str(), Some("example.test/acme/pay"));
    assert_eq!(
        added["url"].as_str(),
        Some("https://example.test/acme/pay.git")
    );
    let head = exo_json::parse(r#"["HEAD"]"#).unwrap();
    assert_eq!(added["refs"], head, "on the default branch");
    // All of standard error, and so nothing of the password.
    let tracking = format!(
        "exograph: tracking https://example.test/acme/pay.git, the origin of {here}: what is \
         pushed there is indexed. To index the local repository instead, unpushed commits \
         included, add file://{here}\n",
        here = text(&checkout)
    );
    assert_eq!(said, format!("{tracking}exograph: {ADDED}\n"));

    // A tag of the same name does not hide a branch.
    machine.git(&checkout, &["tag", "feature"]);
    for (branch, refs, why) in [
        (
            "local",
            r#"["HEAD"]"#,
            "the branch you are on, local, is not on the origin, so it is not indexed",
        ),
        (
            "feature",
            r#"["HEAD","feature"]"#,
            "tracking the branch you are on, feature, beside the default branch",
        ),
    ] {
        machine.git(&checkout, &["checkout", "-q", "-B", branch]);
        machine.json(&["repo", "remove", "example.test/acme/pay"], None);
        let (added, said) = machine.json(&["repo", "add", "work/pay"], None);
        assert_eq!(added["refs"], exo_json::parse(refs).unwrap());
        assert_eq!(
            said,
            format!("{tracking}exograph: {why}\nexograph: {ADDED}\n")
        );
    }
    assert!(!machine.config().contains("t0ken"));

    // No server runs: `sync` does the work itself, and a server started then serves it.
    let (report, said) = machine.json(&["sync"], None);
    assert_eq!(
        (report["ok"].as_bool(), said.as_str()),
        (Some(true), ""),
        "{report}"
    );
    let mut server = machine.serve();
    server.serves("example.test/acme/pay", "render_wombat");
    let refs = server.indexed("example.test/acme/pay");
    assert_eq!(refs, ["refs/heads/main", "refs/heads/feature"]);
}

/// What may be a token in an entry written by hand is not in anything `repo` prints, and
/// the entry can be removed by the id as it is printed.
#[test]
fn a_query_in_a_configured_url_is_not_printed() {
    let machine = Machine::new("query");
    let path = machine.root.join("exograph.toml");
    let mut config = machine.config();
    config.push_str("\n[[repo]]\nurl = \"https://example.test/a.git?token=s3cret\"\n");
    std::fs::write(&path, config).unwrap();
    let said = |args: &[&str], ok: bool| {
        let out = machine.run(args, None);
        let said = String::from_utf8([out.stdout, out.stderr].concat()).unwrap();
        assert_eq!(out.status.success(), ok, "{args:?}: {said}");
        assert!(!said.contains("s3cret"), "{args:?}: {said}");
        said
    };
    said(&["repo", "list"], true);
    said(&["repo", "remove", "no/such"], false);
    let (list, _) = machine.json(&["repo", "list"], None);
    let id = list["repos"][0]["id"].as_str().unwrap();
    assert!(id.ends_with("?..."), "{id}");
    said(&["repo", "remove", id], true);
    assert!(!machine.config().contains("s3cret"), "{}", machine.config());
}

/// git has the last word on what a repository is, and where it would look. From the
/// original's unit tests, which run git: `a_vault_is_not_code`,
/// `named_refs_are_the_ones_spoken_of` and the end of
/// `the_origin_is_the_one_git_fetches_from`.
#[test]
fn a_directory_is_added_only_when_git_takes_it_for_a_repository() {
    let machine = Machine::new("git");
    let before = machine.config();
    let refused = |value: &str| {
        let said = machine.refused(&["repo", "add", value], None);
        assert_eq!(machine.config(), before, "{value}");
        said
    };

    // A vault is not code, by its path or by a URL of it.
    let vault = machine.root.join("vaults/org");
    std::fs::create_dir_all(&vault).unwrap();
    machine.git(&vault, &["init", "-q"]);
    for value in [
        text(&vault).to_string(),
        format!("file://{}", vault.display()),
    ] {
        let said = refused(&value);
        assert!(
            said.contains("is inside the root itself, which is not code to index"),
            "{said}"
        );
    }
    // Nor is it by a name that only git resolves, or a directory that is not there.
    let encoded = format!("file://{}", vault.display()).replace("/org", "%2Forg");
    assert!(refused(&encoded).contains("git would decode the % in this file:// URL"));
    refused(&format!("file://{}/no", vault.display()));
    // A directory that is no repository, and one that only looks like one.
    let said = refused(&format!("file://{}", machine.dir.display()));
    assert!(said.contains("is not a git repository"), "{said}");
    let hollow = machine.dir.join("hollow");
    std::fs::create_dir_all(hollow.join(".git")).unwrap();
    for value in [
        format!("file://{}", hollow.display()),
        text(&hollow).to_string(),
    ] {
        // The whole line: the command by its first word, how it ended, and what git
        // wrote, as the original's `run_git` words it.
        assert_eq!(
            refused(&value),
            "exograph: git: git rev-parse failed (exit status: 128): fatal: not a git \
             repository (or any of the parent directories): .git\n",
            "{value}"
        );
    }

    // A path that holds the separator of path lists: git cannot be told where to stop
    // its search for a repository.
    let odd = machine.repo("team:work/code", "render_numbat");
    for value in [text(&odd).to_string(), format!("file://{}", odd.display())] {
        assert_eq!(
            refused(&value),
            format!(
                "exograph: git: {above}: git cannot be told to stop its search for a repository \
                 at this directory, as its path holds the separator of path lists; move the \
                 root to a path without it\n",
                above = machine.dir.join("team:work").display()
            ),
            "{value}"
        );
    }

    // A `file://` URL of a repository under a directory with a `%` that git leaves as
    // it is, with a branch that is named: nothing is said of HEAD.
    let code = machine.repo("100%/code", "render_bilby");
    machine.git(&code, &["branch", "release"]);
    let url = format!("file://{}", code.display());
    let add = ["repo", "add", &url, "--ref", "release", "--id", "a/b"];
    let (added, said) = machine.json(&add, None);
    assert_eq!(added["refs"], exo_json::parse(r#"["release"]"#).unwrap());
    // All of standard error: the branch is there, and nothing is said of HEAD.
    assert_eq!(said, format!("exograph: {ADDED}\n"));
    machine.json(&["repo", "remove", "a/b"], None);
    machine.json(&add, None);
    let twice = [
        "repo", "add", &url, "--ref", "dev", "--ref", "dev", "--id", "a/c",
    ];
    assert!(machine.refused(&twice, None).contains("given twice"));
}
