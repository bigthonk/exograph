//! The built program in its three ways of serving HTTP: `exograph ui`, `serve --http
//! --ui` and `serve --http`. Cargo only: it starts programs. It needs no reference
//! binary, no Node and no network but loopback, and holds for a build with or without
//! the `ui` feature.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{Receiver, RecvTimeoutError, channel};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const WAIT: Duration = Duration::from_secs(30);

/// What the log and the pages of a build without the UI say.
const MISSING: &str = "the web UI is not built into this binary";

/// A repository table without its `url`, as somebody may write it by hand.
const BARE_TABLE: &str = "\n[[repo]]\n";

/// A root of `person:dan` in a sandbox of its own.
struct Sandbox(PathBuf);

impl Sandbox {
    fn new(name: &str) -> Sandbox {
        // `create_dir` fails if the directory exists, so what is removed at the end is
        // this test's own.
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("exograph-ui-test-{nanos}-{name}"));
        std::fs::create_dir(&dir).unwrap();
        std::fs::create_dir_all(dir.join("home")).unwrap();
        let sandbox = Sandbox(std::fs::canonicalize(&dir).unwrap());
        sandbox.output(&["init", "--name", "dan", "--no-clients"]);
        sandbox
    }

    fn command(&self, args: &[&str]) -> Command {
        let mut command = Command::new(env!("CARGO_BIN_EXE_exograph"));
        command
            .args(args)
            .env_clear()
            .env("HOME", self.0.join("home"))
            .env("USER", "dan")
            .env("PATH", self.0.join("nothing"))
            .env("TMPDIR", &self.0)
            .env("EXOGRAPH_ROOT", self.0.join("root"));
        command
    }

    fn output(&self, args: &[&str]) -> String {
        let done = self.command(args).output().unwrap();
        assert!(
            done.status.success(),
            "{args:?}: {}",
            String::from_utf8_lossy(&done.stderr)
        );
        String::from_utf8(done.stdout).unwrap()
    }

    /// Adds a `[[repo]]` table with nothing in it: the line of the file it is on.
    fn break_config(&self) -> usize {
        let path = self.0.join("root/exograph.toml");
        let good = std::fs::read_to_string(&path).unwrap();
        let bad = format!("{good}{BARE_TABLE}");
        std::fs::write(&path, &bad).unwrap();
        bad.lines().count()
    }

    fn mend_config(&self) {
        let path = self.0.join("root/exograph.toml");
        let bad = std::fs::read_to_string(&path).unwrap();
        std::fs::write(&path, bad.strip_suffix(BARE_TABLE).unwrap()).unwrap();
    }

    /// Starts a server and reads its log until a line that starts with `ready`.
    fn serve(&self, args: &[&str], ready: &str) -> Server {
        let mut child = self
            .command(args)
            .stdin(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        let err = child.stderr.take().unwrap();
        let (send, log) = channel();
        std::thread::spawn(move || {
            for line in BufReader::new(err).lines() {
                if send.send(line).is_err() {
                    break;
                }
            }
        });
        let mut server = Server {
            child,
            log,
            said: Vec::new(),
            addr: String::new(),
        };
        let line = server.until(ready);
        let after = line.split_once("http://").unwrap().1;
        server.addr = after.split('/').next().unwrap().to_string();
        server
    }
}

impl Drop for Sandbox {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

struct Server {
    child: Child,
    log: Receiver<std::io::Result<String>>,
    said: Vec<String>,
    addr: String,
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

struct Answer {
    status: u16,
    head: String,
    body: String,
}

impl Server {
    /// The next log line that starts with `exograph: ` and `start`.
    fn until(&mut self, start: &str) -> String {
        let deadline = Instant::now() + WAIT;
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            let line = match self.log.recv_timeout(left) {
                Ok(line) => line.unwrap(),
                Err(e) => panic!("no line {start:?} ({e}) after {:?}", self.said),
            };
            self.said.push(line.clone());
            if line
                .strip_prefix("exograph: ")
                .is_some_and(|rest| rest.starts_with(start))
            {
                return line;
            }
        }
    }

    fn send(
        &self,
        method: &str,
        path: &str,
        token: Option<&str>,
        more: &str,
        body: &str,
    ) -> Answer {
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(WAIT)).unwrap();
        let auth = match token {
            Some(token) => format!("Authorization: Bearer {token}\r\n"),
            None => String::new(),
        };
        write!(
            stream,
            "{method} {path} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\n{auth}{more}Content-Length: {}\r\n\r\n{body}",
            self.addr,
            body.len()
        )
        .unwrap();
        let mut bytes = Vec::new();
        stream.read_to_end(&mut bytes).unwrap();
        let text = String::from_utf8_lossy(&bytes);
        let (head, body) = text.split_once("\r\n\r\n").unwrap();
        let status = head.split(' ').nth(1).unwrap().parse().unwrap();
        Answer {
            status,
            head: head.to_ascii_lowercase(),
            body: body.to_string(),
        }
    }

    fn post(&self, path: &str, token: &str, body: &str) -> Answer {
        let more =
            "Content-Type: application/json\r\nAccept: application/json, text/event-stream\r\n";
        self.send("POST", path, Some(token), more, body)
    }

    /// Stops the server. Its whole log says once that the pages are missing, or never
    /// when they were built.
    fn logged_a_missing_ui(mut self) {
        self.child.kill().unwrap();
        self.child.wait().unwrap();
        // The reader hangs up at the end of the program's stderr, and only there.
        loop {
            match self.log.recv_timeout(WAIT) {
                Ok(line) => self.said.push(line.unwrap()),
                Err(RecvTimeoutError::Disconnected) => break,
                Err(RecvTimeoutError::Timeout) => panic!("the log has no end: {:?}", self.said),
            }
        }
        let times = self
            .said
            .iter()
            .filter(|line| line.contains(MISSING))
            .count();
        assert_eq!(times, usize::from(!cfg!(feature = "ui")), "{:?}", self.said);
    }

    /// An MCP session opens for `token`.
    fn initializes(&self, token: &str) {
        let answer = self.post("/mcp", token, INITIALIZE);
        assert_eq!(answer.status, 200, "{}", answer.body);
        assert!(
            answer.body.contains("\"protocolVersion\":"),
            "{}",
            answer.body
        );
        assert!(answer.body.contains("\"id\":1"), "{}", answer.body);
        assert!(!answer.body.contains("\"error\":"), "{}", answer.body);
    }

    /// The pages, the token and one write, which both ways of serving the UI share.
    fn serves_the_ui(&self, token: &str, mode: &str) {
        for path in ["/", "/index.html", "/notes/org/x"] {
            let page = self.send("GET", path, None, "", "");
            assert_eq!(page.status, 200, "{path}");
            assert!(
                page.head.contains("content-security-policy: "),
                "{}",
                page.head
            );
            if cfg!(feature = "ui") {
                assert!(
                    page.body.contains("<div id=\"root\">"),
                    "{path}: {}",
                    page.body
                );
                let script = page.body.split_once("src=\"/assets/").unwrap().1;
                let script = script.split('"').next().unwrap();
                let file = self.send("GET", &format!("/assets/{script}"), None, "", "");
                assert_eq!(file.status, 200, "{script}");
                assert!(
                    file.head.contains("content-type: text/javascript"),
                    "{}",
                    file.head
                );
                assert!(!file.body.is_empty(), "{script}");
            } else {
                assert!(page.body.contains(MISSING), "{path}: {}", page.body);
                assert!(page.body.contains("npm run build"), "{}", page.body);
                assert!(page.body.contains("--features ui"), "{}", page.body);
            }
        }
        // A file that was not built is missing, and not the page.
        assert_eq!(
            self.send("GET", "/assets/none.js", None, "", "").status,
            404
        );
        assert_eq!(self.send("GET", "/api/session", None, "", "").status, 401);
        let session = self.send("GET", "/api/session", Some(token), "", "");
        assert_eq!(session.status, 200, "{}", session.body);
        assert!(
            session.body.contains(&format!("\"mode\":\"{mode}\"")),
            "{}",
            session.body
        );
        assert!(
            session.body.contains("\"actor\":\"person:dan\""),
            "{}",
            session.body
        );
        let note = r#"{"vault":"person/dan","note":"smoke.md","title":"Smoke","observations":[{"category":"fact","text":"written in the browser","provenance":"stated","unsourced":"a test"}]}"#;
        // As a browser sends it: from the page's own origin.
        let more = format!(
            "Content-Type: application/json\r\nOrigin: http://{}\r\n",
            self.addr
        );
        let written = self.send("POST", "/api/note_append", Some(token), &more, note);
        assert_eq!(written.status, 200, "{}", written.body);
        let graph = self.send("GET", "/api/graph?vault=person/dan", Some(token), "", "");
        assert_eq!(graph.status, 200, "{}", graph.body);
        assert!(graph.body.contains("Smoke"), "{}", graph.body);
    }
}

const INITIALIZE: &str = r#"{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"t","version":"1"}}}"#;

fn credential(sandbox: &Sandbox) -> String {
    let shown = sandbox.output(&["credential", "issue", "--as", "person:dan"]);
    let after = shown.split_once("\"token\": \"").unwrap().1;
    after.split('"').next().unwrap().to_string()
}

/// The body of every answer while `exograph.toml` cannot be read.
fn refusal(why: &str) -> String {
    format!(
        "{{\"error\":{{\"code\":\"internal\",\"message\":\"internal: the server's config cannot be read{why}\"}}}}"
    )
}

#[test]
fn exograph_ui_serves_one_person_and_outlives_a_browser_that_does_not_start() {
    let sandbox = Sandbox::new("local");
    // Nothing is on PATH, so no browser can start.
    let mut server = sandbox.serve(
        &["ui", "--port", "0", "--open"],
        "open this link to use the UI: ",
    );
    let link = server.said.last().unwrap().clone();
    let token = link.split_once("#token=").unwrap().1.to_string();
    let why = if cfg!(feature = "browser") {
        "could not open a browser"
    } else {
        "this build cannot launch a browser"
    };
    server.until(why);
    server.serves_the_ui(&token, "local");
    assert_eq!(server.post("/mcp", &token, INITIALIZE).status, 404);
    // While exograph.toml is broken the browser says where, as the log does. The same
    // server goes on once the file is good.
    let line = sandbox.break_config();
    let told = server.send("GET", "/api/session", Some(&token), "", "");
    let why = format!("TOML parse error at line {line}, column 1: missing field `url`");
    assert_eq!(told.status, 503, "{}", told.body);
    assert_eq!(told.body, refusal(&format!(": exograph.toml: {why}")));
    server.until("cannot read exograph.toml, refusing requests: config: exograph.toml: ");
    sandbox.mend_config();
    let session = server.send("GET", "/api/session", Some(&token), "", "");
    assert_eq!(session.status, 200, "{}", session.body);
    server.logged_a_missing_ui();
}

#[test]
fn a_hosted_server_serves_the_ui_only_when_asked_and_mcp_either_way() {
    let sandbox = Sandbox::new("hosted");
    let token = credential(&sandbox);
    let ready = "serving ";
    {
        let plain = sandbox.serve(&["serve", "--http", "127.0.0.1:0"], ready);
        plain.initializes(&token);
        assert_eq!(plain.send("GET", "/", None, "", "").status, 401);
        for path in ["/", "/api/session"] {
            assert_eq!(
                plain.send("GET", path, Some(&token), "", "").status,
                404,
                "{path}"
            );
        }
    }
    let mut server = sandbox.serve(&["serve", "--http", "127.0.0.1:0", "--ui"], ready);
    server.initializes(&token);
    server.serves_the_ui(&token, "hosted");
    // Here the reason is for whoever runs the server: it is in the log alone.
    sandbox.break_config();
    let told = server.send("GET", "/api/session", Some(&token), "", "");
    assert_eq!((told.status, told.body), (503, refusal("")));
    server.until("cannot read exograph.toml, refusing requests: config: exograph.toml: ");
    sandbox.mend_config();
    server.logged_a_missing_ui();
}
