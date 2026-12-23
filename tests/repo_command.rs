//! Issue #329, end to end: `exograph repo add` beside running servers. Everything here is the built binary, started as a user and an MCP client
//! start it.

use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, ChildStdout, Command, Output, Stdio};
use std::sync::mpsc::Receiver;
use std::time::{Duration, Instant};

use exograph::git::testkit::TestRepo;
use serde_json::{Value, json};

/// The default `[fetch] poll_seconds`, which the roots here use.
const POLL: Duration = Duration::from_secs(90);

/// A machine with a home directory, a root made by `exograph init`, and a remote.
struct Machine {
    tmp: tempfile::TempDir,
    root: PathBuf,
}

impl Machine {
    /// Everything under `https://example.test/` is served from `<tmp>/remote/`, by the
    /// `insteadOf` of the user's git configuration.
    fn new() -> Machine {
        let tmp = tempfile::tempdir().unwrap();
        let home = tmp.path().join("home");
        std::fs::create_dir(&home).unwrap();
        std::fs::write(
            home.join(".gitconfig"),
            format!(
                "[url \"{}/remote/\"]\n\tinsteadOf = https://example.test/\n",
                tmp.path().display()
            ),
        )
        .unwrap();
        let root = tmp.path().join("root");
        let machine = Machine { tmp, root };
        let made = machine.run(&["init", "--no-clients", "--name", "alex"], None);
        assert!(made.status.success(), "{made:?}");
        machine
    }

    fn command(&self, args: &[&str]) -> Command {
        let mut command = Command::new(env!("CARGO_BIN_EXE_exograph"));
        command
            .args(args)
            .env("EXOGRAPH_ROOT", &self.root)
            .env("HOME", self.tmp.path().join("home"))
            .env_remove("XDG_CONFIG_HOME");
        command
    }

    fn run(&self, args: &[&str], cwd: Option<&Path>) -> Output {
        let mut command = self.command(args);
        command.current_dir(cwd.unwrap_or(self.tmp.path()));
        command.output().unwrap()
    }

    /// Runs a command that must succeed; its standard output as JSON, and its standard
    /// error.
    fn json(&self, args: &[&str], cwd: Option<&Path>) -> (Value, String) {
        let out = self.run(args, cwd);
        let said = String::from_utf8(out.stderr).unwrap();
        assert!(out.status.success(), "{args:?}: {said}");
        (serde_json::from_slice(&out.stdout).unwrap(), said)
    }

    /// A repository at `<tmp>/<rel>` with one Rust file that defines `name`.
    fn repo(&self, rel: &str, name: &str) -> TestRepo {
        let mut repo = TestRepo::init(self.tmp.path().join(rel));
        repo.write("src/lib.rs", format!("pub fn {name}() {{}}\n"));
        repo.commit("Add the code");
        repo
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
            json!({"protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"}}),
        );
        let ready = json!({"jsonrpc": "2.0", "method": "notifications/initialized"});
        writeln!(server.stdin, "{ready}").unwrap();
        server
    }
}

fn lines_of(stdout: ChildStdout) -> Receiver<String> {
    let (sender, lines) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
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
    fn request(&mut self, method: &str, params: Value) -> Value {
        self.next_id += 1;
        let id = self.next_id;
        let message = json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params});
        writeln!(self.stdin, "{message}").unwrap();
        let deadline = Instant::now() + POLL;
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            let line = self.lines.recv_timeout(left).expect("the server answers");
            let frame: Value = serde_json::from_str(&line).unwrap();
            if frame["id"] == id {
                return frame["result"].clone();
            }
        }
    }

    /// The structured answer of a tool call that must succeed.
    fn call(&mut self, tool: &str, arguments: Value) -> Value {
        let answer = self.request("tools/call", json!({"name": tool, "arguments": arguments}));
        assert_eq!(answer["isError"], false, "{tool}: {answer}");
        answer["structuredContent"].clone()
    }

    /// The refs of the repository that `status` lists as indexed.
    fn indexed(&mut self, id: &str) -> Vec<String> {
        // The concise answer lists only what is behind.
        let status = self.call("status", json!({"verbosity": "detailed"}));
        let repos = status["repos"].as_array().unwrap().iter();
        repos
            .filter(|repo| repo["repo"] == id && repo["indexed"].is_string())
            .map(|repo| repo["ref"].as_str().unwrap().to_string())
            .collect()
    }

    /// Whether `search` finds the function in some repository. Nothing indexed at all is
    /// an error of the tool, and not found.
    fn finds(&mut self, name: &str) -> bool {
        let arguments = json!({"name": "search", "arguments": {"query": name}});
        let answer = self.request("tools/call", arguments);
        if answer["isError"] == true {
            let code = &answer["structuredContent"]["error"]["code"];
            assert_eq!(code, "not_indexed", "{answer}");
            return false;
        }
        let hits = answer["structuredContent"]["hits"].as_array().unwrap();
        hits.iter().any(|hit| hit["loc"]["path"] == "src/lib.rs")
    }

    fn serves(&mut self, id: &str, name: &str) -> bool {
        !self.indexed(id).is_empty() && self.finds(name)
    }

    fn running(&mut self) -> bool {
        self.child.try_wait().unwrap().is_none()
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// The acceptance scenario of issue #329: several servers run on a root, one command
/// adds a local checkout, and within one `poll_seconds` every one of them lists it and
/// finds its code. None is restarted.
#[test]
fn one_command_adds_a_checkout_to_every_running_server() {
    let machine = Machine::new();
    let mut servers: Vec<Server> = (0..3).map(|_| machine.serve()).collect();
    let roles: Vec<Value> = servers
        .iter_mut()
        .map(|s| s.call("status", json!({}))["server"]["role"].clone())
        .collect();
    assert_eq!(roles.iter().filter(|role| **role == "indexer").count(), 1);

    let checkout = machine.repo("work/quokka", "render_quokka");
    let added_at = Instant::now();
    let (added, said) = machine.json(&["repo", "add", "."], Some(checkout.path()));
    let id = added["id"].as_str().unwrap().to_string();
    assert!(id.ends_with("/work/quokka"), "{added}");
    assert_eq!(added["refs"], json!(["HEAD"]));
    assert!(said.contains("no remote called origin"), "{said}");
    for server in &mut servers {
        while !server.serves(&id, "render_quokka") {
            assert!(added_at.elapsed() < POLL, "not served within one poll");
            std::thread::sleep(Duration::from_millis(100));
        }
    }
    let took = added_at.elapsed();
    println!("served by all three after {took:?}");
    assert!(took < POLL, "{took:?}");

    // The same command again says that it is there.
    let again = machine.run(&["repo", "add", "."], Some(checkout.path()));
    assert_eq!(again.status.code(), Some(1));
    let said = String::from_utf8_lossy(&again.stderr).into_owned();
    assert!(said.contains("configured already"), "{said}");
    let (list, _) = machine.json(&["repo", "list"], None);
    assert_eq!(list, json!({"repos": [added.clone()]}));

    // `sync` has nothing to do beside a server, and says so.
    let out = machine.run(&["sync"], None);
    assert_eq!(out.status.code(), Some(1));
    let said = String::from_utf8_lossy(&out.stderr).into_owned();
    assert!(
        said.contains("within seconds") && said.contains("every 90 seconds"),
        "{said}"
    );
    assert!(said.contains("`status`"), "{said}");

    // Removed: gone from every session at its next call.
    let (removed, _) = machine.json(&["repo", "remove", &id], None);
    assert_eq!(removed, added);
    for server in &mut servers {
        let status = server.call("status", json!({"verbosity": "detailed"}));
        assert_eq!(status["repos"], json!([]));
        let found = server.call("search", json!({"query": "render_quokka"}));
        assert_eq!(found["hits"], json!([]));
    }

    // All the time it was the same three processes, in the same roles.
    for (server, role) in servers.iter_mut().zip(roles) {
        assert!(server.running());
        assert_eq!(server.call("status", json!({}))["server"]["role"], role);
    }
}

/// A checkout of a remote is tracked at the remote, with the branch it is on when that
/// was pushed. A server that comes to hold the lease follows too.
#[test]
fn a_checkout_of_a_remote_is_tracked_at_its_origin() {
    let machine = Machine::new();
    let mut upstream = machine.repo("remote/acme/pay.git", "render_wombat");
    upstream.git(&["checkout", "-q", "-b", "feature"]);
    upstream.write("src/more.rs", "pub fn render_numbat() {}\n");
    upstream.commit("Add more");
    upstream.git(&["checkout", "-q", "main"]);
    let checkout = machine.repo("work/pay", "not_pushed");
    // The password is not written down.
    let origin = "https://someone:t0ken@example.test/acme/pay.git";
    checkout.git(&["config", "remote.origin.url", origin]);

    let (added, said) = machine.json(&["repo", "add", "work/pay"], None);
    assert_eq!(added["id"], "example.test/acme/pay");
    assert_eq!(added["url"], "https://example.test/acme/pay.git");
    assert_eq!(added["refs"], json!(["HEAD"]), "on the default branch");
    assert!(said.contains("the origin of"), "{said}");
    assert!(!said.contains("t0ken"), "{said}");

    // A tag of the same name does not hide a branch.
    checkout.git(&["tag", "feature"]);
    for (branch, refs, why) in [
        ("local", json!(["HEAD"]), "is not on the origin"),
        (
            "feature",
            json!(["HEAD", "feature"]),
            "beside the default branch",
        ),
    ] {
        checkout.git(&["checkout", "-q", "-B", branch]);
        machine.json(&["repo", "remove", "example.test/acme/pay"], None);
        let (added, said) = machine.json(&["repo", "add", "work/pay"], None);
        assert_eq!(added["refs"], refs);
        assert!(said.contains(why), "{said}");
    }
    let config = std::fs::read_to_string(machine.root.join("exograph.toml")).unwrap();
    assert!(!config.contains("t0ken"));

    // No server runs: `sync` does the work itself, and a server started then serves it.
    let (report, said) = machine.json(&["sync"], None);
    assert_eq!((&report["ok"], said.as_str()), (&json!(true), ""));
    let mut server = machine.serve();
    assert!(server.serves("example.test/acme/pay", "render_wombat"));
    let refs = server.indexed("example.test/acme/pay");
    assert_eq!(refs, ["refs/heads/main", "refs/heads/feature"]);
}

/// What may be a token in an entry written by hand is not in anything `repo` prints, and
/// the entry can be removed by the id as it is printed.
#[test]
fn a_query_in_a_configured_url_is_not_printed() {
    let machine = Machine::new();
    let path = machine.root.join("exograph.toml");
    let mut text = std::fs::read_to_string(&path).unwrap();
    text.push_str("\n[[repo]]\nurl = \"https://example.test/a.git?token=s3cret\"\n");
    std::fs::write(&path, text).unwrap();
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
    let left = std::fs::read_to_string(&path).unwrap();
    assert!(!left.contains("s3cret"), "{left}");
}
