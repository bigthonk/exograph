//! Running servers follow the `[[repo]]` tables of `exograph.toml` (issue #329), against
//! the Cargo binary and real repositories: the reference's
//! `running_servers_follow_the_repositories_of_the_config` (`tests/mcp_stdio.rs`) and
//! `an_open_session_follows_the_repositories_of_the_config` (`tests/mcp_http.rs`), and what
//! it does for a changed URL, for changed refs and for a lease that changes hands.
#![cfg(unix)]

use exo_json::Value;
use exo_tools::store;
use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::Receiver;
use std::time::{Duration, Instant};

/// How long a server has to answer, or to follow the file.
const PATIENCE: Duration = Duration::from_secs(60);

const HEAD: &str =
    "schema = 2\norganisation = \"alex\"\n[people.alex]\n[fetch]\npoll_seconds = 1\n";
const TINY: &str = "example.test/acme/tiny";
const WEB: &str = "example.test/acme/web";
const INITIALIZE: &str =
    r#"{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"t","version":"1"}}"#;

/// A directory of one test: the root in `root`, and the repositories beside it.
struct Fixture(PathBuf);

impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

impl Fixture {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("exo-follow-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir(&dir).unwrap();
        let f = Self(dir.canonicalize().unwrap());
        fs::create_dir(f.0.join("root")).unwrap();
        f
    }

    fn root(&self) -> PathBuf {
        self.0.join("root")
    }

    fn command(&self, program: &str) -> Command {
        let mut cmd = Command::new(program);
        cmd.current_dir(&self.0)
            .env_clear()
            .env("PATH", std::env::var_os("PATH").unwrap())
            .env("HOME", &self.0)
            .env("USER", "alex")
            .env("GIT_CONFIG_GLOBAL", "/dev/null");
        cmd
    }

    fn git(&self, work: &str, args: &[&str]) {
        let output = self
            .command("git")
            .args([
                "-C",
                work,
                "-c",
                "user.name=T",
                "-c",
                "user.email=t@example.test",
            ])
            .args(args)
            .output()
            .unwrap();
        assert!(output.status.success(), "{output:?}");
    }

    /// A repository in `<name>` with one commit of one file; its URL.
    fn repo(&self, name: &str, path: &str, text: &str) -> String {
        let work = self.0.join(name);
        fs::create_dir_all(work.join(path).parent().unwrap()).unwrap();
        self.git(name, &["init", "-q", "--object-format=sha1", "-b", "main"]);
        fs::write(work.join(path), text).unwrap();
        self.git(name, &["add", "."]);
        self.git(name, &["commit", "-qm", &format!("Add {path}")]);
        work.to_str().unwrap().to_string()
    }

    fn exograph(&self, args: &[&str]) -> Command {
        let mut cmd = self.command(env!("CARGO_BIN_EXE_exograph"));
        cmd.args(args).env("EXOGRAPH_GIT_TIMEOUT_SECONDS", "20");
        cmd
    }

    /// Replaces the config in one step, as `exograph repo` and an editor that saves
    /// by rename do: no server reads a file that is half written here, so how often
    /// one of them warns does not depend on when the writer was given time. (What a
    /// server does with a file that changes between its two reads is the scripted
    /// tests' matter, in `exo_cli` and `exo_tools`.)
    fn write_config(&self, text: &str) {
        let next = self.root().join("exograph.toml.next");
        fs::write(&next, text).unwrap();
        fs::rename(&next, self.root().join("exograph.toml")).unwrap();
    }

    /// How many heads the index of a repository has; 0 when there is none.
    fn heads(&self, id: &str) -> usize {
        store::read_state(&self.root(), id).map_or(0, |state| state.heads.len())
    }

    fn wait_for<F: Fn() -> bool>(&self, what: &str, done: F) {
        let started = Instant::now();
        while !done() {
            assert!(started.elapsed() < PATIENCE, "{what}");
            std::thread::sleep(Duration::from_millis(50));
        }
    }
}

fn table(id: &str, url: &str, refs: &str) -> String {
    format!("\n[[repo]]\nurl = \"{url}\"\nid = \"{id}\"\nrefs = {refs}\n")
}

/// The lines a process wrote, as a thread reads them.
fn lines_of<R: Read + Send + 'static>(from: R) -> Receiver<String> {
    let (tell, lines) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        for line in BufReader::new(from).lines().map_while(Result::ok) {
            if tell.send(line).is_err() {
                break;
            }
        }
    });
    lines
}

fn parse(text: &str) -> Value {
    exo_json::parse(text).unwrap_or_else(|e| panic!("not JSON: {e:?}: {text}"))
}

fn at<'a>(value: &'a Value, pointer: &str) -> &'a Value {
    value
        .pointer(pointer)
        .unwrap_or_else(|| panic!("no {pointer} in {}", exo_json::to_string(value)))
}

fn string(value: &Value, pointer: &str) -> String {
    match at(value, pointer) {
        Value::String(text) => text.clone(),
        other => panic!("{pointer} is {}", exo_json::to_string(other)),
    }
}

fn number(value: &Value, pointer: &str) -> u64 {
    at(value, pointer)
        .as_u64()
        .unwrap_or_else(|| panic!("{pointer} in {}", exo_json::to_string(value)))
}

/// A running `exograph serve` over stdio, as person:alex.
struct Server {
    child: Child,
    stdin: Option<ChildStdin>,
    answers: Receiver<String>,
    said: Receiver<String>,
    heard: Vec<String>,
    next: u64,
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl Server {
    fn start(f: &Fixture) -> Server {
        let mut child = f
            .exograph(&["serve", "--root", "root"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        let answers = lines_of(child.stdout.take().unwrap());
        let said = lines_of(child.stderr.take().unwrap());
        let stdin = child.stdin.take();
        let mut server = Server {
            child,
            stdin,
            answers,
            said,
            heard: Vec::new(),
            next: 0,
        };
        server.request("initialize", INITIALIZE);
        server.send(r#"{"jsonrpc":"2.0","method":"notifications/initialized"}"#);
        server
    }

    fn send(&mut self, message: &str) {
        let stdin = self.stdin.as_mut().unwrap();
        writeln!(stdin, "{message}").unwrap();
        stdin.flush().unwrap();
    }

    /// The `result` of one request.
    fn request(&mut self, method: &str, params: &str) -> Value {
        self.next += 1;
        let id = self.next;
        self.send(&format!(
            r#"{{"jsonrpc":"2.0","id":{id},"method":"{method}","params":{params}}}"#
        ));
        let line = match self.answers.recv_timeout(PATIENCE) {
            Ok(line) => line,
            Err(_) => panic!(
                "no answer to {method} {params}; it said {:?}",
                self.all_said()
            ),
        };
        let answer = parse(&line);
        assert_eq!(number(&answer, "/id"), id, "{line}");
        at(&answer, "/result").clone()
    }

    fn call(&mut self, tool: &str, arguments: &str) -> Value {
        self.request(
            "tools/call",
            &format!(r#"{{"name":"{tool}","arguments":{arguments}}}"#),
        )
    }

    /// The answer of `status`, which must not be an error.
    fn status(&mut self, arguments: &str) -> Value {
        let result = self.call("status", arguments);
        assert_eq!(
            at(&result, "/isError"),
            &Value::Bool(false),
            "{}",
            exo_json::to_string(&result)
        );
        at(&result, "/structuredContent").clone()
    }

    fn status_until<F: Fn(&Value) -> bool>(
        &mut self,
        arguments: &str,
        what: &str,
        done: F,
    ) -> Value {
        let started = Instant::now();
        loop {
            let status = self.status(arguments);
            if done(&status) {
                return status;
            }
            assert!(
                started.elapsed() < PATIENCE,
                "{what}: {}; it said {:?}",
                exo_json::to_string(&status),
                self.all_said()
            );
            std::thread::sleep(Duration::from_millis(50));
        }
    }

    fn role(&mut self) -> String {
        string(&self.status("{}"), "/server/role")
    }

    /// The paths of the code a search for `query` finds.
    fn finds(&mut self, query: &str) -> Vec<String> {
        self.search(&format!(r#"{{"query":"{query}","scope":["code"]}}"#))
    }

    /// What a search for `query` finds when it is asked as the reference's test asks
    /// it, with no scope: the path of each hit that has one, and the hit itself of
    /// any other.
    fn finds_anywhere(&mut self, query: &str) -> Vec<String> {
        self.search(&format!(r#"{{"query":"{query}"}}"#))
    }

    fn search(&mut self, arguments: &str) -> Vec<String> {
        let found = self.call("search", arguments);
        assert_eq!(
            at(&found, "/isError"),
            &Value::Bool(false),
            "{}",
            exo_json::to_string(&found)
        );
        let mut paths = Vec::new();
        for hit in at(&found, "/structuredContent/hits").as_array().unwrap() {
            let path = match hit.pointer("/loc/path") {
                Some(Value::String(path)) => path.clone(),
                _ => exo_json::to_string(hit),
            };
            if !paths.contains(&path) {
                paths.push(path);
            }
        }
        paths
    }

    /// The error a call is answered with.
    fn refused(&mut self, tool: &str, arguments: &str) -> (String, String) {
        let result = self.call(tool, arguments);
        assert_eq!(
            at(&result, "/isError"),
            &Value::Bool(true),
            "{}",
            exo_json::to_string(&result)
        );
        (
            string(&result, "/structuredContent/error/code"),
            string(&result, "/structuredContent/error/message"),
        )
    }

    /// Everything the process wrote to standard error so far.
    fn all_said(&mut self) -> Vec<String> {
        while let Ok(line) = self.said.try_recv() {
            self.heard.push(line);
        }
        self.heard.clone()
    }

    /// Waits until a line on standard error holds `part`.
    fn says(&mut self, part: &str) {
        self.says_times(part, 1);
    }

    /// Waits until `times` lines on standard error hold `part`.
    fn says_times(&mut self, part: &str, times: usize) {
        let started = Instant::now();
        while self.times_said(part) < times {
            assert!(
                started.elapsed() < PATIENCE,
                "it did not say {part:?} {times} time(s): {:?}",
                self.heard
            );
            std::thread::sleep(Duration::from_millis(50));
        }
    }

    fn times_said(&mut self, part: &str) -> usize {
        self.all_said()
            .iter()
            .filter(|line| line.contains(part))
            .count()
    }

    /// Closes standard input; true when the process ended well. And all it said.
    fn close(mut self) -> (bool, Vec<String>) {
        drop(self.stdin.take());
        let status = self.child.wait().unwrap();
        while let Ok(line) = self.said.recv_timeout(PATIENCE) {
            self.heard.push(line);
        }
        (status.success(), std::mem::take(&mut self.heard))
    }
}

/// `exograph.toml` changes under several running servers. The lease holder indexes a
/// repository that was added, every process lists it and finds its code, and a repository
/// that was removed is gone from all of them. No process is restarted.
#[test]
fn running_servers_follow_the_repositories_of_the_config() {
    let f = Fixture::new("servers");
    let tiny = f.repo("tiny", "src/price.rs", "fn price() -> u32 { 7 }\n");
    let before = format!("{HEAD}{}", table(TINY, &tiny, "[\"HEAD\"]"));
    f.write_config(&before);
    let mut servers: Vec<Server> = (0..3).map(|_| Server::start(&f)).collect();
    for server in &mut servers {
        server.status_until("{}", "the first sync", |s| number(s, "/totals/behind") == 0);
    }
    let started_as: Vec<String> = servers.iter_mut().map(Server::role).collect();
    assert_eq!(
        started_as.iter().filter(|role| *role == "indexer").count(),
        1,
        "{started_as:?}"
    );
    let holder = started_as
        .iter()
        .position(|role| role == "indexer")
        .unwrap();

    let web = f.repo("web", "src/page.rs", "fn render_quokka() {}\n");
    let added = format!("{before}{}", table(WEB, &web, "[\"HEAD\"]"));
    f.write_config(&added);

    // The lease holder indexes it before any client calls. Then the file breaks: the
    // holder's session, which never saw the good one, still lists the repository.
    f.wait_for("the repository was not indexed", || f.heads(WEB) == 1);
    let bad = format!("{added}\n[[repo]\n");
    f.write_config(&bad);
    let named = format!(r#"{{"repo":["{WEB}"]}}"#);
    let status = servers[holder].status(&named);
    assert_eq!(number(&status, "/totals/repos"), 2);
    assert!(matches!(
        at(&status, "/server/config_error"),
        Value::String(_)
    ));
    // The file stays bad until the holder's indexer has said so, and good until it has
    // said that too: each of the two episodes of this test then has its own lines,
    // whenever the ticks fall.
    let refusal = "exograph.toml changed and cannot be used, so the last good one stays in force: config: exograph.toml: TOML parse error at line 17, column 8: unclosed array table, expected `]`";
    servers[holder].says_times(refusal, 1);

    f.write_config(&added);
    servers[holder].says_times("exograph.toml can be used again", 1);
    for (at, server) in servers.iter_mut().enumerate() {
        // Every call follows the file, whichever comes first after the edit: `status`
        // in every second process, as in the reference's test, and its search in the
        // others. The repository is listed by either, and its index is there.
        if at % 2 == 0 {
            assert_eq!(server.finds_anywhere("render_quokka"), ["src/page.rs"]);
        }
        let status = server.status(&named);
        assert_eq!(number(&status, "/totals/repos"), 2);
        assert!(
            status.pointer("/server/config_error").is_none(),
            "process {at}: {}",
            exo_json::to_string(&status)
        );
        assert_eq!(string(&status, "/repos/0/repo"), WEB);
        assert!(matches!(
            status.pointer("/repos/0/indexed"),
            Some(Value::String(_))
        ));
        assert_eq!(server.finds_anywhere("render_quokka"), ["src/page.rs"]);
        assert_eq!(server.finds("render_quokka"), ["src/page.rs"]);
        // Its own indexer thread follows the file at its ticks.
        server.says("1 added or changed, 0 removed");
    }
    assert_eq!(servers[holder].times_said("cannot be used"), 1);

    // A file that does not parse changes nothing, and every process says so: on one
    // line, without the lines of the file and without the place of the root.
    f.write_config(&bad);
    for server in &mut servers {
        let status = server.status(&named);
        assert_eq!(
            string(&status, "/server/config_error"),
            "config: exograph.toml: TOML parse error at line 17, column 8: unclosed array table, expected `]`"
        );
        assert_eq!(number(&status, "/totals/repos"), 2);
        assert_eq!(server.finds_anywhere("render_quokka"), ["src/page.rs"]);
        assert_eq!(server.finds("render_quokka"), ["src/page.rs"]);
    }
    // The indexer says it once on standard error while the file stays bad, however many
    // ticks pass, and once that the file is good again: twice by now, with the first
    // time the file was bad.
    servers[holder].says_times(refusal, 2);
    std::thread::sleep(Duration::from_millis(2500));
    assert_eq!(servers[holder].times_said("cannot be used"), 2);
    assert_eq!(servers[holder].times_said("can be used again"), 1);

    // The table is taken out again: gone from every session, open views included.
    f.write_config(&before);
    let gone = (
        "not_found".to_string(),
        format!("no such repository: {WEB}"),
    );
    for (at, server) in servers.iter_mut().enumerate() {
        // Again `status` first in every second process, as in the reference's test,
        // and a search in the others: that is refused by the list of the file, whether
        // the index of the repository is still there or not.
        let search = format!(r#"{{"query":"render_quokka","repo":["{WEB}"]}}"#);
        if at % 2 == 0 {
            assert_eq!(server.refused("search", &search), gone);
        }
        let status = server.status("{}");
        assert_eq!(number(&status, "/totals/repos"), 1);
        assert!(
            status.pointer("/server/config_error").is_none(),
            "process {at}: {}",
            exo_json::to_string(&status)
        );
        assert_eq!(server.refused("status", &named), gone);
        assert_eq!(server.refused("search", &search), gone);
        assert!(server.finds_anywhere("render_quokka").is_empty());
        assert!(server.finds("render_quokka").is_empty());
        assert!(
            server
                .finds_anywhere("fn price")
                .contains(&"src/price.rs".to_string())
        );
        assert_eq!(server.finds("fn price"), ["src/price.rs"]);
    }
    f.wait_for("the index was not removed", || {
        !store::repo_dir(&f.root(), WEB).exists()
    });
    assert!(
        store::mirror_path(&f.root(), WEB).is_dir(),
        "a mirror stays"
    );
    assert!(store::repo_dir(&f.root(), TINY).join("state").is_file());
    servers[holder].says_times("exograph.toml can be used again", 2);
    let roles: Vec<String> = servers.iter_mut().map(Server::role).collect();
    assert_eq!(roles, started_as, "no process was replaced");
    // Each process has an indexer thread that follows the file at its own ticks.
    for server in &mut servers {
        server.says("0 added or changed, 1 removed");
    }

    // `exograph sync` beside them is refused, and says that there is no need for it
    // (contract row 105).
    let refusal = "exograph: another exograph process is indexing this root (it holds index/rattle-v1/sync.lock), so nothing was synced here. If that is a running server, there is no need to: it takes up a change of exograph.toml within seconds, or after the sync it is in, and asks the remotes every 1 seconds, and the `status` tool says how far each repository is. If it is another `exograph sync`, run this again when that has ended\n";
    // The lease is asked for first, as in the reference: a repository that is not
    // configured is told the same beside a holder.
    let none = ["sync", "--root", "root", "--repo", "example.test/acme/none"];
    for args in [&["sync", "--root", "root"][..], &none[..]] {
        let ran = f.exograph(args).output().unwrap();
        assert_eq!(ran.status.code(), Some(1), "{args:?}");
        assert_eq!(String::from_utf8(ran.stderr).unwrap(), refusal, "{args:?}");
        assert!(ran.stdout.is_empty(), "{args:?}");
    }

    for (n, server) in servers.into_iter().enumerate() {
        let (ended_well, said) = server.close();
        assert!(ended_well, "{said:?}");
        // What each process wrote: the holder its work, a reader only what it follows.
        let changes: Vec<&String> = said
            .iter()
            .filter(|line| line.contains("the repositories of exograph.toml changed"))
            .collect();
        assert_eq!(
            changes,
            [
                "exograph: the repositories of exograph.toml changed: 1 added or changed, 0 removed",
                "exograph: the repositories of exograph.toml changed: 0 added or changed, 1 removed"
            ],
            "{said:?}"
        );
        let indexed = said
            .iter()
            .filter(|line| line.starts_with("exograph: indexed "))
            .count();
        assert_eq!(indexed, if n == holder { 2 } else { 0 }, "{said:?}");
    }
}

/// A repository is its id. When its URL changes, the index of the old URL is served until
/// the sync of the new one is done, and `status` counts it as behind meanwhile; so with
/// its refs. A process that takes the lease over goes on following the file.
#[test]
fn a_changed_url_and_changed_refs_are_synced_and_the_next_holder_follows_too() {
    let f = Fixture::new("moved");
    let tiny = f.repo("tiny", "src/price.rs", "fn price() -> u32 { 7 }\n");
    f.git("tiny", &["branch", "side"]);
    let other = f.repo("other", "src/cost.rs", "fn cost_wombat() -> u32 { 9 }\n");
    f.write_config(&format!("{HEAD}{}", table(TINY, &tiny, "[\"HEAD\"]")));
    let mut first = Server::start(&f);
    first.status_until("{}", "the first sync", |s| number(s, "/totals/behind") == 0);
    assert_eq!(first.role(), "indexer");
    let named = format!(r#"{{"repo":["{TINY}"]}}"#);
    let indexed_first = string(&first.status(&named), "/repos/0/indexed");

    // A URL that does not answer: the old index is served, and the repository is behind.
    let nowhere = f.0.join("nowhere");
    f.write_config(&format!(
        "{HEAD}{}",
        table(TINY, nowhere.to_str().unwrap(), "[\"HEAD\"]")
    ));
    first.status_until(&named, "the repository is behind", |s| {
        number(s, "/totals/behind") == 1
    });
    first.says(&format!("could not sync {TINY}: "));
    let status = first.status(&named);
    assert_eq!(number(&status, "/totals/behind"), 1);
    assert_eq!(string(&status, "/repos/0/indexed"), indexed_first);
    assert_eq!(first.finds("fn price"), ["src/price.rs"]);

    // The URL of another repository: its code replaces the old.
    f.write_config(&format!("{HEAD}{}", table(TINY, &other, "[\"HEAD\"]")));
    first.status_until(&named, "the other repository", |s| {
        number(s, "/totals/behind") == 0
            && s.pointer("/repos/0/indexed").and_then(Value::as_str) != Some(indexed_first.as_str())
    });
    assert_eq!(first.finds("cost_wombat"), ["src/cost.rs"]);
    assert!(first.finds("fn price").is_empty());

    // Back, with another ref beside the head: each is a row of `status`.
    f.write_config(&format!(
        "{HEAD}{}",
        table(TINY, &tiny, "[\"HEAD\", \"refs/heads/side\"]")
    ));
    let status = first.status_until(&named, "two refs", |s| {
        number(s, "/totals/behind") == 0 && at(s, "/repos").as_array().unwrap().len() == 2
    });
    assert_eq!(string(&status, "/repos/0/ref"), "refs/heads/main");
    assert_eq!(string(&status, "/repos/1/ref"), "refs/heads/side");
    assert_eq!(string(&status, "/repos/1/indexed"), indexed_first);
    assert_eq!(first.finds("fn price"), ["src/price.rs"]);

    // A second server reads. The first ends, and the second takes the lease and
    // indexes what the file adds from then on.
    let mut second = Server::start(&f);
    assert_eq!(second.role(), "reader");
    let (ended_well, said) = first.close();
    assert!(ended_well, "{said:?}");
    assert_eq!(
        said.iter()
            .filter(|line| line.contains(
                "the repositories of exograph.toml changed: 1 added or changed, 0 removed"
            ))
            .count(),
        3,
        "{said:?}"
    );
    second.status_until("{}", "the lease is taken", |s| {
        string(s, "/server/role") == "indexer"
    });
    second.says("took the indexer lease; this process indexes now");
    let web = f.repo("web", "src/page.rs", "fn render_quokka() {}\n");
    f.write_config(&format!(
        "{HEAD}{}{}",
        table(TINY, &tiny, "[\"HEAD\"]"),
        table(WEB, &web, "[\"HEAD\"]")
    ));
    second.status_until("{}", "the new holder indexes", |s| {
        number(s, "/totals/repos") == 2 && number(s, "/totals/behind") == 0
    });
    assert_eq!(second.finds("render_quokka"), ["src/page.rs"]);
    assert_eq!(f.heads(TINY), 1, "the ref that is no longer tracked went");
    let (ended_well, said) = second.close();
    assert!(ended_well, "{said:?}");
}

/// Only the refs of a repository change in the file, and their order. Until the lease
/// holder has synced the entry with the new `refs`, the refs of the old one are served,
/// the first of them as the default; then the new ones, in the order of the file. The
/// two branches hold different code, and another process has the lease for the first
/// half, so that "until" lasts as long as the test needs it.
#[test]
fn changed_refs_alone_are_followed() {
    let f = Fixture::new("refs");
    let tiny = f.repo("tiny", "src/price.rs", "fn price() -> u32 { 7 }\n");
    f.git("tiny", &["checkout", "-q", "-b", "side"]);
    fs::write(f.0.join("tiny/src/side.rs"), "fn side_numbat() {}\n").unwrap();
    f.git("tiny", &["add", "."]);
    f.git("tiny", &["commit", "-qm", "Add src/side.rs"]);
    f.git("tiny", &["checkout", "-q", "main"]);
    f.write_config(&format!(
        "{HEAD}{}",
        table(TINY, &tiny, "[\"refs/heads/main\"]")
    ));
    let ran = f.exograph(&["sync", "--root", "root"]).output().unwrap();
    assert!(ran.status.success(), "{ran:?}");
    let named = format!(r#"{{"repo":["{TINY}"],"verbosity":"detailed"}}"#);
    let refs = |status: &Value| -> Vec<String> {
        at(status, "/repos")
            .as_array()
            .unwrap()
            .iter()
            .map(|row| string(row, "/ref"))
            .collect()
    };
    let side_file = format!(r#"{{"repo":"{TINY}","path":"src/side.rs"}}"#);
    let on_main = format!(r#"{{"repo":"{TINY}","path":"src/side.rs","ref":"refs/heads/main"}}"#);
    let on_side = format!(r#"{{"repo":"{TINY}","path":"src/side.rs","ref":"refs/heads/side"}}"#);

    // Another process indexes this root, and does nothing for now.
    let held = store::Lease::try_acquire(&f.root()).unwrap().unwrap();
    let mut server = Server::start(&f);
    assert_eq!(server.role(), "reader");
    let status = server.status(&named);
    assert_eq!(refs(&status), ["refs/heads/main"]);
    let main_commit = string(&status, "/repos/0/indexed");
    let no_side_file = (
        "not_found".to_string(),
        format!("{TINY} has no file src/side.rs at commit {main_commit}"),
    );
    assert_eq!(server.refused("read", &side_file), no_side_file);

    f.write_config(&format!(
        "{HEAD}{}",
        table(TINY, &tiny, "[\"refs/heads/side\", \"refs/heads/main\"]")
    ));
    // The first call after the edit is no `status`. The old refs are served: the
    // default is still `main`, which has no such file, and `side` is no ref of the
    // repository yet, though the file names it.
    assert_eq!(server.refused("read", &side_file), no_side_file);
    assert_eq!(
        server.refused("read", &on_side),
        (
            "not_found".to_string(),
            format!("repository {TINY} does not track ref refs/heads/side")
        )
    );
    assert!(server.finds("side_numbat").is_empty());
    assert_eq!(server.finds("fn price"), ["src/price.rs"]);
    // `status` says what is owed: the ref that is served, and the new one as not
    // indexed.
    let status = server.status(&named);
    assert_eq!(refs(&status), ["refs/heads/main", "refs/heads/side"]);
    assert_eq!(string(&status, "/repos/0/indexed"), main_commit);
    assert!(status.pointer("/repos/1/indexed").is_none());
    assert_eq!(number(&status, "/totals/behind"), 1);
    assert_eq!(string(&status, "/server/role"), "reader");

    // The other process ends: this one takes the lease and syncs the entry. Then the
    // refs of the file are served in its order, the first as the default.
    drop(held);
    let status = server.status_until(&named, "the new refs", |s| {
        string(s, "/server/role") == "indexer" && number(s, "/totals/behind") == 0
    });
    assert_eq!(refs(&status), ["refs/heads/side", "refs/heads/main"]);
    assert_eq!(string(&status, "/repos/1/indexed"), main_commit);
    let side_commit = string(&status, "/repos/0/indexed");
    assert_ne!(side_commit, main_commit);
    let read = server.call("read", &side_file);
    assert_eq!(
        string(&read, "/structuredContent/text"),
        "fn side_numbat() {}\n"
    );
    assert_eq!(string(&read, "/structuredContent/loc/commit"), side_commit);
    assert_eq!(server.refused("read", &on_main), no_side_file);
    assert_eq!(server.finds("side_numbat"), ["src/side.rs"]);
    let (ended_well, said) = server.close();
    assert!(ended_well, "{said:?}");
}

// ---------------------------------------------------------------------------
// A hosted server
// ---------------------------------------------------------------------------

/// `status` reads what was seen of the remote before it reads the heads, as the
/// reference reads its catalog before a repository's heads: a sync writes the heads
/// first and the record after, so a record that is read first is never of a later
/// sync than the heads it is shown with.
///
/// A named pipe is where the record is. Opening it for writing waits for its reader,
/// so the writer here knows when `status` is at the record, puts a later sync's heads
/// in place and only then lets it have the record: a `status` that reads the record
/// first shows those heads, and one that reads the heads first shows the older ones.
#[test]
fn status_reads_the_record_of_the_remote_before_the_heads() {
    let f = Fixture::new("read-order");
    let tiny = f.repo("tiny", "src/price.rs", "fn price() -> u32 { 7 }\n");
    f.write_config(&format!("{HEAD}{}", table(TINY, &tiny, "[\"HEAD\"]")));
    let sync = || {
        let output = f.exograph(&["sync", "--root", "root"]).output().unwrap();
        assert!(output.status.success(), "{output:?}");
    };
    let named = format!(r#"{{"repo":["{TINY}"]}}"#);
    let asking = || {
        f.exograph(&[
            "call",
            "--root",
            "root",
            "--as",
            "person:alex",
            "status",
            &named,
        ])
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap()
    };
    // The commit `status` says is indexed, of a call that ends in time.
    let indexed = |mut child: Child| {
        let started = Instant::now();
        while child.try_wait().unwrap().is_none() {
            if started.elapsed() > PATIENCE {
                let _ = child.kill();
                panic!("status did not end");
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        let output = child.wait_with_output().unwrap();
        assert!(output.status.success(), "{output:?}");
        let answer = parse(&String::from_utf8(output.stdout).unwrap());
        string(&answer, "/repos/0/indexed")
    };

    sync();
    let dir = store::repo_dir(&f.root(), TINY);
    let older = fs::read(dir.join("state")).unwrap();
    let was = indexed(asking());
    fs::write(f.0.join("tiny/src/price.rs"), "fn price() -> u32 { 8 }\n").unwrap();
    f.git("tiny", &["commit", "-qam", "Another price"]);
    sync();
    let newer = fs::read(dir.join("state")).unwrap();
    let record = fs::read(dir.join("remote")).unwrap();
    let next = indexed(asking());
    assert_ne!(was, next);

    // The heads of before the second sync are on disk, and a pipe is where the
    // record is.
    fs::write(dir.join("state"), &older).unwrap();
    assert_eq!(indexed(asking()), was);
    fs::remove_file(dir.join("remote")).unwrap();
    let made = f
        .command("mkfifo")
        .arg(dir.join("remote"))
        .status()
        .unwrap();
    assert!(made.success());
    let (done, ended) = std::sync::mpsc::channel();
    let writer = {
        let (pipe, heads) = (dir.join("remote"), dir.join("state"));
        std::thread::spawn(move || {
            // Waits until `status` opens the record.
            let mut pipe = fs::OpenOptions::new().write(true).open(&pipe).unwrap();
            fs::write(&heads, &newer).unwrap();
            pipe.write_all(&record).unwrap();
            let _ = done.send(());
        })
    };
    let shown = indexed(asking());
    // A `status` that ended without opening the record leaves the writer waiting at
    // the pipe for good: the test does not wait with it.
    ended
        .recv_timeout(PATIENCE)
        .expect("status ended and the record was not read to its end");
    writer.join().unwrap();
    assert_eq!(shown, next, "the heads were read before the record");
}

/// The value of `"key": "..."` in JSON the program printed.
fn member(json: &str, key: &str) -> String {
    string(&parse(json), &format!("/{key}"))
}

/// A running `exograph serve --http`, and one session of person:alex.
struct Hosted {
    child: Child,
    addr: String,
    token: String,
    said: Receiver<String>,
}

impl Drop for Hosted {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// An HTTP answer: its status, the session it names, and its body without the chunk
/// framing.
fn answer_of(raw: &[u8]) -> (u16, Option<String>, String) {
    let text = String::from_utf8_lossy(raw).into_owned();
    let (head, body) = text
        .split_once("\r\n\r\n")
        .unwrap_or_else(|| panic!("no header end in {text}"));
    let status: u16 = head.split(' ').nth(1).unwrap().parse().unwrap();
    let mut session = None;
    let mut chunked = false;
    for line in head.lines().skip(1) {
        if let Some((name, value)) = line.split_once(':') {
            if name.eq_ignore_ascii_case("mcp-session-id") {
                session = Some(value.trim().to_string());
            }
            if name.eq_ignore_ascii_case("transfer-encoding")
                && value.trim().eq_ignore_ascii_case("chunked")
            {
                chunked = true;
            }
        }
    }
    if !chunked {
        return (status, session, body.to_string());
    }
    let mut out = String::new();
    let mut rest = body;
    while let Some((size, after)) = rest.split_once("\r\n") {
        let size = usize::from_str_radix(size.trim(), 16).unwrap();
        if size == 0 {
            break;
        }
        out.push_str(&after[..size]);
        rest = after[size..].strip_prefix("\r\n").unwrap();
    }
    (status, session, out)
}

impl Hosted {
    fn start(f: &Fixture) -> Hosted {
        let issued = f
            .exograph(&[
                "credential",
                "issue",
                "--root",
                "root",
                "--as",
                "person:alex",
            ])
            .output()
            .unwrap();
        assert!(
            issued.status.success(),
            "{}",
            String::from_utf8_lossy(&issued.stderr)
        );
        let token = member(&String::from_utf8(issued.stdout).unwrap(), "token");
        let mut child = f
            .exograph(&["serve", "--root", "root", "--http", "127.0.0.1:0"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        let said = lines_of(child.stderr.take().unwrap());
        let mut server = Hosted {
            child,
            addr: String::new(),
            token,
            said,
        };
        let marker = " over HTTP at http://";
        let line = server.says(marker);
        server.addr = line
            .split_once(marker)
            .unwrap()
            .1
            .trim_end_matches("/mcp")
            .to_string();
        server
    }

    /// The first line on standard error from now on that holds `part`.
    fn says(&mut self, part: &str) -> String {
        let deadline = Instant::now() + PATIENCE;
        loop {
            match self
                .said
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
            {
                Ok(line) if line.contains(part) => return line,
                Ok(_) => {}
                Err(_) => panic!("the server never said {part:?}"),
            }
        }
    }

    fn post(&self, session: Option<&str>, message: &str) -> (u16, Option<String>, String) {
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(PATIENCE)).unwrap();
        let session = match session {
            Some(id) => format!("Mcp-Session-Id: {id}\r\n"),
            None => String::new(),
        };
        let request = format!(
            "POST /mcp HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nAuthorization: Bearer {}\r\nAccept: application/json, text/event-stream\r\nContent-Type: application/json\r\n{session}Content-Length: {}\r\n\r\n{message}",
            self.addr,
            self.token,
            message.len()
        );
        stream.write_all(request.as_bytes()).unwrap();
        let mut raw = Vec::new();
        stream.read_to_end(&mut raw).unwrap();
        answer_of(&raw)
    }

    /// A new session.
    fn open(&self) -> String {
        let (status, session, body) = self.post(
            None,
            &format!(r#"{{"jsonrpc":"2.0","id":0,"method":"initialize","params":{INITIALIZE}}}"#),
        );
        assert_eq!(status, 200, "{body}");
        let session = session.unwrap();
        self.post(
            Some(&session),
            r#"{"jsonrpc":"2.0","method":"notifications/initialized"}"#,
        );
        session
    }

    /// The `result` of a tool call in `session`, or the HTTP status that refused it.
    fn call(&self, session: &str, tool: &str, arguments: &str) -> Result<Value, (u16, String)> {
        let message = format!(
            r#"{{"jsonrpc":"2.0","id":7,"method":"tools/call","params":{{"name":"{tool}","arguments":{arguments}}}}}"#
        );
        let (status, _, body) = self.post(Some(session), &message);
        if status != 200 {
            return Err((status, body));
        }
        // The answer is the last event of the stream, or the body itself.
        let json = match body.lines().rev().find(|line| line.starts_with("data: {")) {
            Some(line) => line["data: ".len()..].to_string(),
            None => body,
        };
        Ok(at(&parse(&json), "/result").clone())
    }
}

#[test]
fn an_open_session_follows_team_membership_on_the_next_call() {
    let f = Fixture::new("membership");
    let member = HEAD.replace("[people.alex]", "[people.alex]\nteams = [\"platform\"]");
    f.write_config(&member);
    let server = Hosted::start(&f);
    let client = server.open();
    let call = |tool: &str, args: &str| server.call(&client, tool, args).unwrap();
    let append = r#"{"vault":"team/platform","note":"rota.md","title":"Rota",
        "observations":[{"category":"fact","text":"Handoff is Monday",
        "provenance":"stated","unsourced":"the test"}]}"#;
    let read = r#"{"vault":"team/platform","note":"rota.md"}"#;
    let search = r#"{"query":"Handoff","scope":["notes"]}"#;
    let written = call("note_append", append);
    assert_eq!(at(&written, "/isError"), &Value::Bool(false), "{written:?}");
    assert!(f.root().join("vaults/team/platform/rota.md").is_file());
    assert_eq!(
        at(&call("search", search), "/structuredContent/hits")
            .as_array()
            .unwrap()
            .len(),
        1
    );

    f.write_config(HEAD);
    assert_eq!(
        string(&call("read", read), "/structuredContent/error/code"),
        "not_found"
    );
    assert_eq!(
        at(&call("search", search), "/structuredContent/hits"),
        &Value::Array(vec![])
    );
    let other = append
        .replace("rota.md", "other.md")
        .replace("Rota", "Other");
    let denied = call("note_append", &other);
    assert_eq!(string(&denied, "/structuredContent/error/code"), "refused");
    assert!(!f.root().join("vaults/team/platform/other.md").exists());
    assert_eq!(
        at(
            &call("status", "{}"),
            "/structuredContent/server/write_vaults"
        ),
        &parse(r#"["person/alex","org"]"#)
    );

    // Load the notes in another session that has never had access to the team.
    let outside = server.open();
    assert_eq!(
        at(
            &server.call(&outside, "search", search).unwrap(),
            "/structuredContent/hits"
        ),
        &Value::Array(vec![])
    );
    f.write_config(&member);
    let joined = server.call(&outside, "read", read).unwrap();
    assert!(string(&joined, "/structuredContent/text").contains("Handoff is Monday"));
    let restored = call("read", read);
    assert_eq!(at(&restored, "/isError"), &Value::Bool(false));
    assert!(string(&restored, "/structuredContent/text").contains("Handoff is Monday"));

    // The write log still belongs to the same session. The refusal spent no number.
    let first = string(&written, "/structuredContent/write_id");
    let session = first.strip_suffix(".1").unwrap();
    assert_eq!(
        string(&call("note_append", &other), "/structuredContent/write_id"),
        format!("{session}.2")
    );
}

/// A session that was open before `exograph.toml` changed serves the new `[[repo]]`
/// list, as one opened later does. While the file is bad no caller can be checked, so
/// requests are refused.
#[test]
fn an_open_session_follows_the_repositories_of_the_config() {
    let f = Fixture::new("hosted");
    f.write_config(HEAD);
    let mut server = Hosted::start(&f);
    let client = server.open();
    let status = server.call(&client, "status", "{}").unwrap();
    assert_eq!(number(&status, "/structuredContent/totals/repos"), 0);

    let web = f.repo("web", "src/page.rs", "fn render_quokka() {}\n");
    let added = format!("{HEAD}{}", table(WEB, &web, "[\"HEAD\"]"));
    f.write_config(&added);
    let named = format!(r#"{{"repo":["{WEB}"]}}"#);
    let started = Instant::now();
    loop {
        let status = server.call(&client, "status", &named).unwrap();
        assert_eq!(
            at(&status, "/isError"),
            &Value::Bool(false),
            "{}",
            exo_json::to_string(&status)
        );
        if matches!(
            status.pointer("/structuredContent/repos/0/indexed"),
            Some(Value::String(_))
        ) {
            break;
        }
        assert!(
            started.elapsed() < PATIENCE,
            "not indexed: {}",
            exo_json::to_string(&status)
        );
        std::thread::sleep(Duration::from_millis(50));
    }
    let later = server.open();
    for session in [&client, &later] {
        let status = server.call(session, "status", "{}").unwrap();
        assert_eq!(number(&status, "/structuredContent/totals/repos"), 1);
        assert!(
            status
                .pointer("/structuredContent/server/config_error")
                .is_none()
        );
        let found = server
            .call(session, "search", r#"{"query":"render_quokka"}"#)
            .unwrap();
        assert_eq!(
            at(&found, "/isError"),
            &Value::Bool(false),
            "{}",
            exo_json::to_string(&found)
        );
        let hits = at(&found, "/structuredContent/hits").as_array().unwrap();
        assert!(!hits.is_empty(), "{}", exo_json::to_string(&found));
        for hit in hits {
            assert_eq!(
                (string(hit, "/loc/repo"), string(hit, "/loc/path")),
                (WEB.to_string(), "src/page.rs".to_string()),
                "{}",
                exo_json::to_string(&found)
            );
        }
    }

    // While the file is bad requests are refused, and the reason stays on the server's
    // standard error. The session goes on once it is good, here without the repository.
    f.write_config(&format!("{added}[[repo]\n"));
    assert_eq!(
        server.call(&client, "status", "{}"),
        Err((503, r#"{"error":{"code":"internal","message":"internal: the server's config cannot be read"}}"#.to_string()))
    );
    server.says("cannot read exograph.toml, refusing requests: config: exograph.toml: TOML parse error at line 11, column 8");
    f.write_config(HEAD);
    for (tool, arguments) in [
        ("status", named.clone()),
        (
            "search",
            format!(r#"{{"query":"render_quokka","repo":["{WEB}"]}}"#),
        ),
    ] {
        let gone = server.call(&client, tool, &arguments).unwrap();
        assert_eq!(
            string(&gone, "/structuredContent/error/code"),
            "not_found",
            "{}",
            exo_json::to_string(&gone)
        );
        assert_eq!(
            string(&gone, "/structuredContent/error/message"),
            format!("no such repository: {WEB}")
        );
    }
    let all = server
        .call(&client, "search", r#"{"query":"render_quokka"}"#)
        .unwrap();
    assert_eq!(at(&all, "/isError"), &Value::Bool(false));
    assert!(
        at(&all, "/structuredContent/hits")
            .as_array()
            .unwrap()
            .is_empty(),
        "{}",
        exo_json::to_string(&all)
    );
    let status = server.call(&later, "status", "{}").unwrap();
    assert_eq!(number(&status, "/structuredContent/totals/repos"), 0);
    f.wait_for("the index was not removed", || {
        !store::repo_dir(&f.root(), WEB).exists()
    });
    assert!(
        Path::new(&store::mirror_path(&f.root(), WEB)).is_dir(),
        "a mirror stays"
    );
}
