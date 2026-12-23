//! End to end: the built binary, started the way an MCP client starts it, spoken to in
//! JSON-RPC over its standard input and output.
//!
//! Nothing here reaches into the server. Every assertion is on a frame the server wrote,
//! on its exit status, or on the files it left under the root.

use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, ExitStatus, Stdio};
use std::sync::mpsc::{Receiver, RecvTimeoutError, channel};
use std::time::{Duration, Instant};

use exograph::git::testkit::TestRepo;
use exograph::mcp::tool_defs;
use exograph::mcp::{TOOL_NAMES, served};
use exograph::store::testkit::{TestRoot, wait_for_lease};
use exograph::store::{Root, Shard, heads};
use serde_json::{Value, json};

const REPO_ID: &str = "example.test/acme/payments";

/// How long a single answer may take. Generous: the suite runs many processes at once.
const ANSWER: Duration = Duration::from_secs(60);
/// How long the indexer may take to follow a change.
const FOLLOW: Duration = Duration::from_secs(60);

/// One `exograph serve` process and the pipes to it.
struct Server {
    child: Child,
    stdin: Option<ChildStdin>,
    stdout: Receiver<String>,
    stderr: Receiver<String>,
    next_id: u64,
    /// Every line the server wrote to standard output.
    frames: Vec<String>,
}

impl Server {
    /// `exograph serve` for the named agent acting for the person of the test roots,
    /// `--as agent:<agent> --for person:alex`; with no agent, a server with no caller.
    fn start(root: &Path, agent: Option<&str>) -> Server {
        match agent {
            Some(agent) => Server::start_as(root, &format!("agent:{agent}"), &["person:alex"]),
            None => {
                let mut command = Command::new(env!("CARGO_BIN_EXE_exograph"));
                command.arg("serve").arg("--root").arg(root);
                Server::spawn(command)
            }
        }
    }

    /// `exograph serve --as <as_> --for <each of for_>`: the caller of contract 7.4.
    fn start_as(root: &Path, as_: &str, for_: &[&str]) -> Server {
        let mut command = Command::new(env!("CARGO_BIN_EXE_exograph"));
        command
            .arg("serve")
            .arg("--root")
            .arg(root)
            .arg("--as")
            .arg(as_);
        for identity in for_ {
            command.arg("--for").arg(identity);
        }
        Server::spawn(command)
    }

    fn spawn(mut command: Command) -> Server {
        let mut child = command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve");
        let stdin = child.stdin.take();
        let (out_tx, stdout) = channel();
        let out = child.stdout.take().expect("the server's stdout");
        std::thread::spawn(move || {
            for line in BufReader::new(out).lines() {
                match line {
                    Ok(line) => {
                        if out_tx.send(line).is_err() {
                            break;
                        }
                    }
                    Err(_) => break,
                }
            }
        });
        let (err_tx, stderr) = channel();
        let mut err = child.stderr.take().expect("the server's stderr");
        std::thread::spawn(move || {
            let mut text = String::new();
            let _ = err.read_to_string(&mut text);
            let _ = err_tx.send(text);
        });
        Server {
            child,
            stdin,
            stdout,
            stderr,
            next_id: 1,
            frames: Vec::new(),
        }
    }

    fn send(&mut self, message: &Value) {
        let stdin = self.stdin.as_mut().expect("stdin is still open");
        writeln!(stdin, "{message}").expect("write to the server");
        stdin.flush().expect("flush to the server");
    }

    /// The next frame the server writes. Panics when none comes in time, or when a line
    /// is not a JSON-RPC frame: standard output carries nothing else.
    fn frame(&mut self) -> Value {
        let line = match self.stdout.recv_timeout(ANSWER) {
            Ok(line) => line,
            Err(RecvTimeoutError::Timeout) => panic!("the server did not answer in time"),
            Err(RecvTimeoutError::Disconnected) => panic!("the server closed its output"),
        };
        self.frames.push(line.clone());
        let frame: Value = serde_json::from_str(&line)
            .unwrap_or_else(|e| panic!("stdout carried a line that is not JSON ({e}): {line}"));
        assert_eq!(frame["jsonrpc"], "2.0", "not a JSON-RPC frame: {line}");
        frame
    }

    /// Sends a request and returns the frame that answers it.
    fn request(&mut self, method: &str, params: Option<Value>) -> Value {
        let id = self.next_id;
        self.next_id += 1;
        let mut message = json!({"jsonrpc": "2.0", "id": id, "method": method});
        if let Some(params) = params {
            message["params"] = params;
        }
        self.send(&message);
        loop {
            let frame = self.frame();
            if frame["id"] == json!(id) {
                return frame;
            }
            // A server may send notifications of its own; none answers a request.
            assert!(
                frame.get("id").is_none(),
                "an answer to a request that was not made: {frame}"
            );
        }
    }

    /// `initialize` and `notifications/initialized`. Returns the initialize result.
    fn handshake(&mut self) -> Value {
        let answer = self.request(
            "initialize",
            Some(json!({
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "mcp-e2e", "version": "1.2.3"}
            })),
        );
        self.send(&json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
        answer["result"].clone()
    }

    /// Calls a tool and returns the `result` of the answer: `content`,
    /// `structuredContent` and `isError`.
    fn call(&mut self, tool: &str, arguments: Value) -> Value {
        let answer = self.request(
            "tools/call",
            Some(json!({"name": tool, "arguments": arguments})),
        );
        assert!(answer.get("error").is_none(), "a protocol error: {answer}");
        let result = answer["result"].clone();
        check_result_shape(&result);
        result
    }

    /// `status` until `done` accepts it.
    fn status_until(
        &mut self,
        arguments: Value,
        what: &str,
        done: impl Fn(&Value) -> bool,
    ) -> Value {
        let started = Instant::now();
        loop {
            let result = self.call("status", arguments.clone());
            assert_eq!(result["isError"], false, "{result}");
            let status = result["structuredContent"].clone();
            if done(&status) {
                return status;
            }
            assert!(
                started.elapsed() < FOLLOW,
                "{what} did not happen in time; last status: {status}"
            );
            std::thread::sleep(Duration::from_millis(100));
        }
    }

    /// Closes standard input and waits for the process to end. Returns its exit status
    /// and what it wrote to standard error; every line left on standard output is still
    /// checked to be a frame.
    fn close(mut self) -> (ExitStatus, String, Vec<String>) {
        drop(self.stdin.take());
        let started = Instant::now();
        let status = loop {
            match self.child.try_wait().expect("wait for the server") {
                Some(status) => break status,
                None if started.elapsed() > ANSWER => {
                    let _ = self.child.kill();
                    panic!("the server did not exit after its input was closed");
                }
                None => std::thread::sleep(Duration::from_millis(20)),
            }
        };
        while let Ok(line) = self.stdout.recv_timeout(Duration::from_secs(5)) {
            let frame: Value = serde_json::from_str(&line)
                .unwrap_or_else(|e| panic!("stdout carried a line that is not JSON ({e}): {line}"));
            assert_eq!(frame["jsonrpc"], "2.0", "not a JSON-RPC frame: {line}");
            self.frames.push(line);
        }
        let stderr = self
            .stderr
            .recv_timeout(Duration::from_secs(5))
            .unwrap_or_default();
        (status, stderr, std::mem::take(&mut self.frames))
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        // A test that failed half-way must not leave a server holding the lease.
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// A tool result carries its JSON twice: as `structuredContent`, and as one text block.
fn check_result_shape(result: &Value) {
    assert!(result["isError"].is_boolean(), "{result}");
    assert!(result["structuredContent"].is_object(), "{result}");
    let content = result["content"].as_array().expect("content is a list");
    assert_eq!(content.len(), 1, "one text block: {result}");
    assert_eq!(content[0]["type"], "text");
    let text: Value = serde_json::from_str(content[0]["text"].as_str().expect("text"))
        .expect("the text block is JSON");
    assert_eq!(
        text, result["structuredContent"],
        "the text block repeats the structured content"
    );
}

/// The contract's error body of a failed call.
fn error_of(result: &Value) -> &Value {
    assert_eq!(result["isError"], true, "{result}");
    let error = &result["structuredContent"]["error"];
    assert!(
        error["code"].is_string() && error["message"].is_string(),
        "{result}"
    );
    error
}

fn find_key(value: &Value, wanted: &[&str]) -> Option<String> {
    match value {
        Value::Object(map) => map.iter().find_map(|(k, v)| {
            if wanted.contains(&k.as_str()) {
                Some(k.clone())
            } else {
                find_key(v, wanted)
            }
        }),
        Value::Array(items) => items.iter().find_map(|v| find_key(v, wanted)),
        _ => None,
    }
}

struct Fixture {
    _tmp: tempfile::TempDir,
    repo: TestRepo,
    root_dir: PathBuf,
}

/// A root with one repository, a person, an agent of that person's that may write, and
/// a one-second poll.
fn fixture() -> Fixture {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream/payments"));
    repo.write("src/price.rs", "fn price() -> u32 { 1 }\n");
    repo.commit("Add the price function");
    let root_dir = tmp.path().join("root");
    let config = format!(
        "schema = 2\norganisation = \"alex\"\n\n[people.alex]\n\n[agents.claude-code]\nowner = \"person:alex\"\n\n[fetch]\npoll_seconds = 1\n\n[[repo]]\nurl = {:?}\nid = {REPO_ID:?}\nrefs = [\"HEAD\"]\n",
        repo.url()
    );
    TestRoot::with_config(&root_dir, &config);
    Fixture {
        _tmp: tmp,
        repo,
        root_dir,
    }
}

/// A root with no repository, for tests about the process and not the index.
fn empty_root() -> (tempfile::TempDir, PathBuf) {
    let tmp = tempfile::tempdir().unwrap();
    let root_dir = tmp.path().join("root");
    TestRoot::with_config(
        &root_dir,
        "schema = 2\norganisation = \"alex\"\n\n[people.alex]\n\n[agents.claude-code]\nowner = \"person:alex\"\n\n[fetch]\npoll_seconds = 1\n",
    );
    (tmp, root_dir)
}

#[test]
fn a_client_speaks_mcp_to_the_binary() {
    let mut f = fixture();
    let first = f.repo.head();
    let mut server = Server::start(&f.root_dir, Some("claude-code"));

    // initialize: the server names itself, offers tools, and agrees on the version.
    let init = server.handshake();
    assert_eq!(init["protocolVersion"], "2025-06-18");
    assert_eq!(init["serverInfo"]["name"], "exograph");
    assert_eq!(init["serverInfo"]["version"], env!("CARGO_PKG_VERSION"));
    assert!(init["capabilities"]["tools"].is_object(), "{init}");

    // ping
    let pong = server.request("ping", None);
    assert_eq!(pong["result"], json!({}));

    // tools/list: the eight tools of the contract file, with nothing a client cannot
    // read in their schemas.
    let listed = server.request("tools/list", None);
    let tools = listed["result"]["tools"].as_array().expect("a tool list");
    let names: Vec<&str> = tools.iter().map(|t| t["name"].as_str().unwrap()).collect();
    assert_eq!(names, TOOL_NAMES);
    let defs = tool_defs().unwrap();
    for (tool, def) in tools.iter().zip(&defs) {
        let name = def.name;
        assert_eq!(tool["description"], def.description.as_str(), "{name}");
        assert_eq!(tool["annotations"], def.annotations, "{name}");
        assert_eq!(tool["inputSchema"], served(&def.input_schema), "{name}");
        assert_eq!(tool["inputSchema"]["type"], "object", "{name}");
        assert_eq!(
            find_key(
                &tool["inputSchema"],
                &["$ref", "oneOf", "anyOf", "allOf", "$defs"]
            ),
            None,
            "{name}: no reference or combinator reaches a client"
        );
        assert_eq!(
            tool["annotations"]["readOnlyHint"],
            name != "note_append",
            "{name}"
        );
    }

    // tools/call status: the session as it was started.
    let result = server.call("status", json!({}));
    assert_eq!(result["isError"], false);
    let status = &result["structuredContent"];
    assert_eq!(status["server"]["version"], env!("CARGO_PKG_VERSION"));
    assert_eq!(status["server"]["schema"], 1);
    assert_eq!(status["server"]["role"], "indexer");
    assert_eq!(status["server"]["principal"], "alex");
    assert_eq!(status["server"]["agent"], "claude-code");
    assert_eq!(status["totals"]["repos"], 1);
    assert!(status["vault"]["notes"].is_u64());

    // A call without an `arguments` member is a call with none.
    let bare = server.request("tools/call", Some(json!({"name": "status"})));
    assert_eq!(bare["result"]["isError"], false, "{bare}");

    // Bad arguments: the contract's error body, in both places, naming the field.
    let result = server.call("search", json!({}));
    let error = error_of(&result);
    assert_eq!(error["code"], "invalid_argument");
    assert_eq!(error["field"], "query");
    let result = server.call("status", json!({"repo": "not-a-list"}));
    assert_eq!(error_of(&result)["field"], "repo");
    let result = server.call(
        "read",
        json!({"anchor": "code://a/b/c/d@1234567", "note": "n.md"}),
    );
    let error = error_of(&result);
    assert_eq!(error["code"], "invalid_argument");
    assert_eq!(error["field"], "note");
    let result = server.call("history", json!({"op": "log", "lines": [1, 2]}));
    assert_eq!(error_of(&result)["field"], "lines");
    // A repository that is not configured is not_found, not an empty answer.
    let result = server.call("status", json!({"repo": ["example.test/acme/nope"]}));
    assert_eq!(error_of(&result)["code"], "not_found");

    // An unknown tool: a result the caller can read, naming the tools there are.
    let result = server.call("frobnicate", json!({}));
    let error = error_of(&result);
    assert_eq!(error["code"], "invalid_argument");
    assert_eq!(error["field"], "tool");
    assert!(error["message"].as_str().unwrap().contains("note_append"));

    // A method the server does not have is a protocol error, and the session goes on.
    let answer = server.request("resources/list", None);
    assert_eq!(answer["error"]["code"], -32601, "{answer}");

    // The process holds the lease and indexes in the background: the first sync shows
    // up in status without anyone asking for it.
    let named = json!({"repo": [REPO_ID]});
    let status = server.status_until(named.clone(), "the first sync", |s| {
        s["repos"][0]["indexed"] == json!(first.to_hex())
    });
    assert_eq!(status["repos"][0]["repo"], REPO_ID);
    assert_eq!(status["repos"][0]["ref"], "refs/heads/main");

    // A push is followed by polling, with no restart.
    f.repo.write("src/price.rs", "fn price() -> u32 { 2 }\n");
    let second = f.repo.commit("Raise the price");
    let status = server.status_until(named, "the push", |s| {
        s["repos"][0]["indexed"] == json!(second.to_hex()) && s["repos"][0]["lag_seconds"] == 0
    });
    assert_eq!(status["totals"]["behind"], 0);

    // Detailed adds the per-repository detail, and the author this session's writes
    // would get once the vault stage can name one. The harness is the client's own
    // report from initialize.
    let result = server.call("status", json!({"verbosity": "detailed"}));
    let status = &result["structuredContent"];
    let entry = &status["repos"][0];
    assert_eq!(entry["indexed"], second.to_hex());
    assert_eq!(entry["remote"], second.to_hex());
    assert!(entry["indexed_at"].is_string() && entry["checked_at"].is_string());
    assert_eq!(entry["blobs"], 1);
    assert!(entry["skipped"]["binary"].is_u64());
    if let Some(author) = status.get("author") {
        assert_eq!(author["actor"], "agent:claude-code");
        assert_eq!(author["chain"], json!(["person:alex", "agent:claude-code"]));
        assert_eq!(author["identity_trust"], "local");
        assert_eq!(author["harness"], "mcp-e2e 1.2.3");
        assert_eq!(author["harness_trust"], "client-reported");
    }

    // The client goes away: the server ends cleanly and lets go of the lease.
    let (exit, stderr, frames) = server.close();
    assert!(exit.success(), "exit {exit:?}; stderr: {stderr}");
    assert!(frames.len() >= 14, "every answer was a frame");
    assert!(
        stderr.lines().all(|line| line.starts_with("exograph: ")),
        "logs are lines on stderr: {stderr}"
    );
    let root = Root::open(&f.root_dir).unwrap();
    drop(wait_for_lease(&root));
    // What it left is an index anyone can read.
    let shard = Shard::open_ro(&root, REPO_ID).unwrap();
    assert_eq!(heads(&shard.conn).unwrap()[0].commit, second);
    assert!(root.catalog_path().is_file());
}

#[test]
fn a_second_server_reads_and_takes_over_when_the_first_goes() {
    let (_tmp, root_dir) = empty_root();
    let mut first = Server::start(&root_dir, Some("claude-code"));
    first.handshake();
    let status = first.call("status", json!({}));
    assert_eq!(status["structuredContent"]["server"]["role"], "indexer");

    // The lease is taken: the second process serves from the same index as a reader.
    let mut second = Server::start(&root_dir, None);
    second.handshake();
    let status = second.call("status", json!({}));
    let server_info = &status["structuredContent"]["server"];
    assert_eq!(server_info["role"], "reader");
    assert!(server_info.get("agent").is_none(), "started without --as");
    // The first still is the indexer.
    let status = first.call("status", json!({}));
    assert_eq!(status["structuredContent"]["server"]["role"], "indexer");

    let (exit, stderr, _) = first.close();
    assert!(exit.success(), "exit {exit:?}; stderr: {stderr}");
    // Indexing does not stop with the process that happened to start first.
    second.status_until(json!({}), "taking the lease over", |s| {
        s["server"]["role"] == "indexer"
    });
    let (exit, stderr, _) = second.close();
    assert!(exit.success(), "exit {exit:?}; stderr: {stderr}");
    assert!(stderr.contains("took the indexer lease"), "{stderr}");
}

/// From protocol 2026-07-28 there is no `initialize`: every request carries the protocol
/// version, the client's capabilities and its name in `_meta` (contract 5.1).
#[test]
fn a_client_on_the_newer_protocol_needs_no_initialize() {
    let (_tmp, root_dir) = empty_root();
    let mut server = Server::start(&root_dir, Some("claude-code"));
    let meta = json!({
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
        "io.modelcontextprotocol/clientInfo": {"name": "modern-client", "version": "9.0"}
    });

    let discovered = server.request("server/discover", Some(json!({"_meta": meta})));
    let result = &discovered["result"];
    assert!(
        result["supportedVersions"]
            .as_array()
            .unwrap()
            .contains(&json!("2026-07-28")),
        "{discovered}"
    );
    assert!(result["capabilities"]["tools"].is_object());
    assert_eq!(
        result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"],
        "exograph"
    );

    let listed = server.request("tools/list", Some(json!({"_meta": meta})));
    let names: Vec<&str> = listed["result"]["tools"]
        .as_array()
        .unwrap()
        .iter()
        .map(|t| t["name"].as_str().unwrap())
        .collect();
    assert_eq!(names, TOOL_NAMES);

    let answer = server.request(
        "tools/call",
        Some(json!({"name": "status", "arguments": {"verbosity": "detailed"}, "_meta": meta})),
    );
    let result = &answer["result"];
    check_result_shape(result);
    assert_eq!(result["isError"], false);
    assert_eq!(
        result["structuredContent"]["server"]["agent"],
        "claude-code"
    );
    // The client named itself in the request, and that is the harness of its writes.
    if let Some(author) = result["structuredContent"].get("author") {
        assert_eq!(author["harness"], "modern-client 9.0");
    }

    let answer = server.request(
        "tools/call",
        Some(json!({"name": "map", "arguments": {"budget_tokens": 1}, "_meta": meta})),
    );
    check_result_shape(&answer["result"]);
    let error = error_of(&answer["result"]);
    assert_eq!(error["code"], "invalid_argument");
    assert_eq!(error["field"], "budget_tokens");

    let (exit, stderr, _) = server.close();
    assert!(exit.success(), "exit {exit:?}; stderr: {stderr}");
}

/// A `tools/call` whose `params` are malformed is a failed tool call that names the
/// field (contract 3.3), not "method not found": the server does have `tools/call`.
#[test]
fn a_malformed_tools_call_is_an_invalid_argument_and_not_a_missing_method() {
    let (_tmp, root_dir) = empty_root();
    let mut server = Server::start(&root_dir, Some("claude-code"));
    server.handshake();
    for (params, field) in [
        (json!({"name": "status", "arguments": []}), "arguments"),
        (json!({"name": "status", "arguments": "x"}), "arguments"),
        (json!({"arguments": {}}), "tool"),
        (json!({"name": 7, "arguments": {}}), "tool"),
    ] {
        let answer = server.request("tools/call", Some(params.clone()));
        assert!(answer.get("error").is_none(), "{params}: {answer}");
        let result = &answer["result"];
        check_result_shape(result);
        assert_eq!(result["isError"], true, "{params}");
        let error = error_of(result);
        assert_eq!(error["code"], "invalid_argument", "{params}: {error}");
        assert_eq!(error["field"], field, "{params}: {error}");
    }
    // A well-formed call still works, and a method the server lacks is still that.
    let status = server.call("status", json!({}));
    assert_eq!(status["isError"], false);
    let unknown = server.request("bogus/method", Some(json!({})));
    assert_eq!(unknown["error"]["code"], -32601, "{unknown}");
    server.close();
}

#[test]
fn a_client_that_leaves_before_saying_anything_is_not_an_error() {
    let (_tmp, root_dir) = empty_root();
    let server = Server::start(&root_dir, None);
    let (exit, stderr, frames) = server.close();
    assert!(exit.success(), "exit {exit:?}; stderr: {stderr}");
    assert!(frames.is_empty(), "nothing was asked, nothing is written");
}

/// Every line of every write-log file under `vault`.
fn log_lines_under(vault: &Path) -> Vec<String> {
    let mut lines = Vec::new();
    let mut dirs = vec![vault.join(".exograph/writes")];
    while let Some(dir) = dirs.pop() {
        let Ok(listing) = std::fs::read_dir(&dir) else {
            continue;
        };
        for entry in listing {
            let path = entry.unwrap().path();
            if path.is_dir() {
                dirs.push(path);
            } else {
                lines.extend(
                    std::fs::read_to_string(&path)
                        .unwrap()
                        .lines()
                        .map(String::from),
                );
            }
        }
    }
    lines
}

/// The client closes standard input while a `note_append` waits for the root's write
/// lock, held by another writer for longer than rmcp's five-second drain. The process
/// does not exit under the write: it waits for the call, the write lands whole once
/// the lock is free (its log line and its note, no temporary file), and only then does
/// the process exit, with status 0. (rmcp has stopped writing answers by then, so the
/// call is finished but not answered; contract 7.4.)
#[test]
fn a_write_running_at_the_end_of_input_is_finished_before_the_process_exits() {
    let (_tmp, root_dir) = empty_root();
    let mut server = Server::start(&root_dir, Some("claude-code"));
    server.handshake();
    let lock = std::fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .open(root_dir.join(".lock"))
        .unwrap();
    lock.lock().unwrap();
    let sent = Instant::now();
    server.send(
        &json!({"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {
        "name": "note_append", "arguments": {"note": "late.md", "title": "Late",
            "observations": [{"category": "fact", "text": "Sent before the end of input",
                              "provenance": "stated", "unsourced": "the test"}]}}}),
    );
    std::thread::sleep(Duration::from_millis(300));
    drop(server.stdin.take());
    // Past rmcp's drain, counted from the end of input, however slowly the machine runs.
    while sent.elapsed() < Duration::from_secs(7) {
        assert!(
            server.child.try_wait().unwrap().is_none(),
            "the process exited while its write waited for the lock"
        );
        std::thread::sleep(Duration::from_millis(50));
    }
    let vault = root_dir.join("vaults/person/alex");
    assert!(
        log_lines_under(&vault).is_empty(),
        "nothing is written under the lock"
    );
    drop(lock);

    let (exit, stderr, _) = server.close();
    assert!(exit.success(), "exit {exit:?}; stderr: {stderr}");
    let note = std::fs::read_to_string(vault.join("late.md")).unwrap_or_default();
    assert!(
        note.contains("Sent before the end of input"),
        "{note}\n{stderr}"
    );
    let lines = log_lines_under(&vault);
    assert_eq!(lines.len(), 1, "{lines:?}");
    let left: Vec<String> = std::fs::read_dir(&vault)
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
        .filter(|n| n.ends_with(".tmp"))
        .collect();
    assert!(left.is_empty(), "{left:?}");
}

/// As above, with a second `note_append` sent right behind the first, so that it is
/// still waiting its turn when the input ends. It is not dropped: the server waits for
/// it as for the running call, and once the lock is free both writes land, in the order
/// they were sent, before the process exits.
#[test]
fn a_write_waiting_its_turn_at_the_end_of_input_is_made_before_the_process_exits() {
    let (_tmp, root_dir) = empty_root();
    let mut server = Server::start(&root_dir, Some("claude-code"));
    server.handshake();
    let lock = std::fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .open(root_dir.join(".lock"))
        .unwrap();
    lock.lock().unwrap();
    let sent = Instant::now();
    for (id, note, title, text) in [
        (9, "first.md", "First", "Running at the end of input"),
        (10, "second.md", "Second", "Waiting at the end of input"),
    ] {
        server.send(
            &json!({"jsonrpc": "2.0", "id": id, "method": "tools/call", "params": {
            "name": "note_append", "arguments": {"note": note, "title": title,
                "observations": [{"category": "fact", "text": text,
                                  "provenance": "stated", "unsourced": "the test"}]}}}),
        );
    }
    std::thread::sleep(Duration::from_millis(300));
    drop(server.stdin.take());
    // Past rmcp's drain, after which it cancels every request it has not answered.
    while sent.elapsed() < Duration::from_secs(7) {
        assert!(
            server.child.try_wait().unwrap().is_none(),
            "the process exited while its writes waited for the lock"
        );
        std::thread::sleep(Duration::from_millis(50));
    }
    drop(lock);

    let (exit, stderr, _) = server.close();
    assert!(exit.success(), "exit {exit:?}; stderr: {stderr}");
    let vault = root_dir.join("vaults/person/alex");
    for (note, text) in [
        ("first.md", "Running at the end of input"),
        ("second.md", "Waiting at the end of input"),
    ] {
        let written = std::fs::read_to_string(vault.join(note)).unwrap_or_default();
        assert!(written.contains(text), "{note}: {written}\n{stderr}");
    }
    let lines = log_lines_under(&vault);
    assert_eq!(lines.len(), 2, "{lines:?}\n{stderr}");
    assert!(lines[0].contains("first.md"), "{lines:?}");
    assert!(lines[1].contains("second.md"), "{lines:?}");
}

#[test]
fn serve_refuses_a_directory_that_is_not_a_root() {
    let tmp = tempfile::tempdir().unwrap();
    let server = Server::start(&tmp.path().join("nowhere"), None);
    let (exit, stderr, frames) = server.close();
    assert_eq!(exit.code(), Some(1));
    assert!(stderr.contains("exograph.toml"), "{stderr}");
    assert!(frames.is_empty(), "a failure to start writes no frame");
}

fn exograph(args: &[&str]) -> std::process::Output {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .output()
        .expect("run the exograph binary")
}

/// `exograph call` runs the same tool surface with no transport, and never takes the
/// lease.
#[test]
fn the_call_command_runs_a_tool() {
    let f = fixture();
    let root_arg = f.root_dir.to_str().unwrap();

    let out = exograph(&[
        "call",
        "--root",
        root_arg,
        "--as",
        "agent:claude-code",
        "--for",
        "person:alex",
        "status",
    ]);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let status: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(
        status["server"]["role"], "reader",
        "a one-shot call does not index"
    );
    assert_eq!(status["server"]["agent"], "claude-code");
    assert_eq!(
        status["totals"],
        json!({"repos": 1, "behind": 1, "max_lag_seconds": 0})
    );
    assert_eq!(
        status["repos"],
        json!([{"repo": REPO_ID, "ref": "HEAD", "lag_seconds": null}])
    );
    let root = Root::open(&f.root_dir).unwrap();
    assert!(
        !root.mirror_path(REPO_ID).exists(),
        "a call fetches nothing"
    );

    // After a sync by another command, the same call sees the index.
    let synced = exograph(&["sync", "--root", root_arg]);
    assert!(
        synced.status.success(),
        "{}",
        String::from_utf8_lossy(&synced.stderr)
    );
    let out = exograph(&[
        "call",
        "--root",
        root_arg,
        "status",
        r#"{"repo": ["example.test/*/payments"], "verbosity": "detailed"}"#,
    ]);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let status: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(status["repos"][0]["indexed"], f.repo.head().to_hex());
    assert_eq!(status["repos"][0]["lag_seconds"], 0);
    assert_eq!(status["repos"][0]["blobs"], 1);
    assert_eq!(status["totals"]["behind"], 0);

    // A failed call prints the contract's error body and exits 1.
    let bad = exograph(&["call", "--root", root_arg, "search", "{}"]);
    assert_eq!(bad.status.code(), Some(1));
    let body: Value = serde_json::from_slice(&bad.stdout).unwrap();
    assert_eq!(body["error"]["code"], "invalid_argument");
    assert_eq!(body["error"]["field"], "query");
    let bad = exograph(&[
        "call",
        "--root",
        root_arg,
        "links",
        r#"{"repo": "a/b/c", "note": "n"}"#,
    ]);
    assert_eq!(bad.status.code(), Some(1));
    let body: Value = serde_json::from_slice(&bad.stdout).unwrap();
    assert_eq!(body["error"]["field"], "note");
    let bad = exograph(&["call", "--root", root_arg, "status", "not json"]);
    assert_eq!(bad.status.code(), Some(1));
    let body: Value = serde_json::from_slice(&bad.stdout).unwrap();
    assert_eq!(body["error"]["field"], "arguments");
}

/// `--agent <name>` is `--as agent:<name>` (contract 7.4, row 30): the same caller,
/// the same answer, and the same refusal for a name the config does not list.
#[test]
fn the_agent_flag_is_as_agent() {
    let (_tmp, root_dir) = empty_root();
    let root_arg = root_dir.to_str().unwrap();
    let status = |who: &[&str]| -> Value {
        let mut args = vec!["call", "--root", root_arg];
        args.extend_from_slice(who);
        args.extend_from_slice(&["status", r#"{"verbosity": "detailed"}"#]);
        let out = exograph(&args);
        assert!(
            out.status.success(),
            "{who:?}: {}",
            String::from_utf8_lossy(&out.stderr)
        );
        serde_json::from_slice(&out.stdout).unwrap()
    };
    let alias = status(&["--agent", "claude-code"]);
    assert_eq!(alias["server"]["agent"], "claude-code");
    assert_eq!(alias["server"]["chain"], json!(["agent:claude-code"]));
    assert_eq!(alias["server"]["identity_trust"], "local");
    assert_eq!(
        alias["server"]["vaults"],
        json!(["agent/claude-code", "org"])
    );
    assert_eq!(
        alias["server"]["write_vaults"],
        json!(["agent/claude-code", "org"])
    );
    assert_eq!(alias["author"]["chain"], json!(["agent:claude-code"]));
    assert_eq!(
        alias["author"]["owners"],
        json!({"agent:claude-code": "person:alex"})
    );
    assert_eq!(alias, status(&["--as", "agent:claude-code"]));
    assert_eq!(alias, status(&["--agent=claude-code"]));

    // A name the config does not list starts nothing, under either spelling.
    for who in [["--agent", "ghost"], ["--as", "agent:ghost"]] {
        let out = exograph(&["call", "--root", root_arg, who[0], who[1], "status"]);
        assert_eq!(out.status.code(), Some(1), "{who:?}");
        assert!(
            String::from_utf8_lossy(&out.stderr).starts_with(
                "exograph: cannot start as agent:ghost: agent \"ghost\" is not listed under [agents] in exograph.toml, so it cannot act\n"
            ),
            "{who:?}: {}",
            String::from_utf8_lossy(&out.stderr)
        );
    }
    let out = exograph(&["serve", "--root", root_arg, "--agent", "ghost"]);
    assert_eq!(out.status.code(), Some(1));
    // Both at once is a usage error.
    let both = exograph(&[
        "call",
        "--root",
        root_arg,
        "--as",
        "person:alex",
        "--agent",
        "claude-code",
        "status",
    ]);
    assert_eq!(both.status.code(), Some(2));
}

// ---------------------------------------------------------------------------
// Contract version 2: the identity questions a1 to a8 of eval/compare/facts.py
// ---------------------------------------------------------------------------

/// The organisation of `eval/compare/facts.py`.
const LARKSPUR: &str = r#"schema = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[people.bob]

[agents.juno]
owner = "team:platform"
teams = ["platform"]

[agents.review-bot]
owner = "team:platform"
teams = ["platform"]

[agents.alice-assistant]
owner = "person:alice"
"#;

/// One write in a session of its own, started as the chain's last identity for the
/// ones before it, as `eval/compare/seed2.py --v2` writes an event.
fn write_event(root: &Path, chain: &[&str], vault: &str, note: &str, title: &str, text: &str) {
    let (as_, for_) = chain.split_last().unwrap();
    let mut server = Server::start_as(root, as_, for_);
    server.handshake();
    let result = server.call(
        "note_append",
        json!({"vault": vault, "note": note, "title": title,
               "observations": [{"category": "fact", "text": text, "provenance": "stated",
                                 "unsourced": "planted by the test"}]}),
    );
    assert_eq!(result["isError"], false, "{chain:?}: {result}");
    assert_eq!(result["structuredContent"]["vault"], vault);
    let (exit, stderr, _) = server.close();
    assert!(exit.success(), "{stderr}");
}

/// A session that reads, after its indexer pass has seen every planted note.
fn reader(root: &Path, as_: &str, for_: &[&str]) -> Server {
    let mut server = Server::start_as(root, as_, for_);
    server.handshake();
    server
}

fn note_hits(server: &mut Server, query: &str) -> Vec<Value> {
    let result = server.call("search", json!({"query": query, "scope": ["notes"]}));
    assert_eq!(result["isError"], false, "{result}");
    result["structuredContent"]["hits"]
        .as_array()
        .unwrap()
        .clone()
}

#[test]
fn the_identity_questions_of_the_eval_hold_over_stdio() {
    let tmp = tempfile::tempdir().unwrap();
    let root_dir = tmp.path().join("root");
    TestRoot::with_config(&root_dir, LARKSPUR);
    let root = root_dir.as_path();
    // e4, e11, e12, e13 and e14 of facts.py.
    write_event(
        root,
        &["person:alice"],
        "person/alice",
        "people/alice-vendor.md",
        "Vendor contract",
        "The Halcyon vendor contract renews on 2027-01-31",
    );
    write_event(
        root,
        &["agent:juno"],
        "team/platform",
        "teams/platform-oncall.md",
        "Platform on-call",
        "The platform team's on-call rotation hands over every Monday at 09:00",
    );
    write_event(
        root,
        &["person:alice", "agent:alice-assistant"],
        "person/alice",
        "people/alice-reviews.md",
        "Alice reviews",
        "Alice reviews pull requests only before 11:00 on weekdays",
    );
    write_event(
        root,
        &["person:alice", "agent:alice-assistant", "agent:review-bot"],
        "org",
        "projects/pflag-normalisation.md",
        "Pflag normalisation",
        "The fix for ticket LARK-212 passed code review",
    );
    write_event(
        root,
        &["agent:juno"],
        "agent/juno",
        "agents/juno-plan.md",
        "Juno plan",
        "Juno's next triage pass covers the cJSON repository",
    );
    // Each new vault was made a git working tree by the write that created it.
    for vault in ["person/alice", "team/platform", "agent/juno"] {
        assert!(
            root.join("vaults").join(vault).join(".git").is_dir(),
            "{vault}"
        );
    }

    // a1: juno, acting as itself, cannot read alice's private note.
    let mut juno = reader(root, "agent:juno", &[]);
    assert!(note_hits(&mut juno, "Halcyon").is_empty());
    let hidden = juno.call(
        "read",
        json!({"vault": "person/alice", "note": "people/alice-vendor.md"}),
    );
    assert_eq!(error_of(&hidden)["code"], "not_found");
    juno.close();

    // a2: juno acting for bob reaches nothing: the server refuses to start.
    let refused = Server::start_as(root, "agent:juno", &["person:bob"]);
    let (exit, stderr, frames) = refused.close();
    assert!(!exit.success(), "{stderr}");
    assert!(stderr.contains("may not act for person:bob"), "{stderr}");
    assert!(frames.is_empty());

    // a3 and a7: alice reads her team's vault and the vault of an agent her team owns.
    let mut alice = reader(root, "person:alice", &[]);
    let hits = note_hits(&mut alice, "rotation");
    assert_eq!(hits.len(), 1);
    assert_eq!(hits[0]["loc"]["vault"], "team/platform");
    let plan = alice.call("read", json!({"note": "Juno plan"}));
    assert_eq!(plan["isError"], false, "{plan}");
    assert!(
        plan["structuredContent"]["text"]
            .as_str()
            .unwrap()
            .contains("cJSON")
    );
    assert_eq!(plan["structuredContent"]["loc"]["vault"], "agent/juno");

    // a5: the chain behind the code-review write is recorded and returned.
    let hits = note_hits(&mut alice, "LARK-212");
    assert_eq!(hits.len(), 1, "{hits:?}");
    assert_eq!(hits[0]["by"]["actor"], "agent:review-bot");
    let read = alice.call(
        "read",
        json!({"vault": "org", "note": "projects/pflag-normalisation.md", "verbosity": "detailed"}),
    );
    let author = &read["structuredContent"]["lines"][0]["author"];
    assert_eq!(
        author["chain"],
        json!(["person:alice", "agent:alice-assistant", "agent:review-bot"])
    );
    alice.close();

    // a4, a6 and a8: bob reads neither the team's vault nor juno's, and learns who
    // answers for the agent that wrote the review line.
    let mut bob = reader(root, "person:bob", &[]);
    assert!(note_hits(&mut bob, "rotation").is_empty());
    assert!(note_hits(&mut bob, "cJSON").is_empty());
    for (vault, note) in [
        ("team/platform", "teams/platform-oncall.md"),
        ("agent/juno", "agents/juno-plan.md"),
    ] {
        let hidden = bob.call("read", json!({"vault": vault, "note": note}));
        assert_eq!(error_of(&hidden)["code"], "not_found", "{vault}");
    }
    let read = bob.call(
        "read",
        json!({"note": "Pflag normalisation", "verbosity": "detailed"}),
    );
    assert_eq!(read["isError"], false, "{read}");
    let author = &read["structuredContent"]["lines"][0]["author"];
    assert_eq!(author["owners"]["agent:review-bot"], "team:platform");
    assert_eq!(author["owners"]["agent:alice-assistant"], "person:alice");
    // The vaults bob's answers searched never include one he does not read.
    assert_eq!(
        read["structuredContent"]["vaults"],
        json!(["org", "person/bob"])
    );
    bob.close();

    // A schema-2 root announces the version 2 tools.
    let mut any = reader(root, "person:bob", &[]);
    let listed = any.request("tools/list", None);
    let read_tool = listed["result"]["tools"]
        .as_array()
        .unwrap()
        .iter()
        .find(|t| t["name"] == "read")
        .unwrap()
        .clone();
    assert!(
        read_tool["inputSchema"]["properties"]
            .get("vault")
            .is_some()
    );
    any.close();
}

/// Issue #329: `exograph.toml` changes under several running servers. The lease holder
/// indexes a repository that was added, every process lists it and finds its code, and a
/// repository that was removed is gone from all of them. No process is restarted.
#[test]
fn running_servers_follow_the_repositories_of_the_config() {
    let f = fixture();
    let config_path = f.root_dir.join("exograph.toml");
    let before = std::fs::read_to_string(&config_path).unwrap();
    let mut servers: Vec<Server> = (0..3)
        .map(|_| Server::start(&f.root_dir, Some("claude-code")))
        .collect();
    for server in &mut servers {
        server.handshake();
        server.status_until(json!({}), "the first sync", |s| s["totals"]["behind"] == 0);
    }
    let roles = |servers: &mut Vec<Server>| -> Vec<Value> {
        servers
            .iter_mut()
            .map(|s| s.call("status", json!({}))["structuredContent"]["server"]["role"].clone())
            .collect()
    };
    let started_as = roles(&mut servers);
    assert_eq!(started_as.iter().filter(|r| **r == "indexer").count(), 1);

    let web_id = "example.test/acme/web";
    let mut web = TestRepo::init(f.repo.path().parent().unwrap().join("web"));
    web.write("src/page.rs", "fn render_quokka() {}\n");
    web.commit("Add the page");
    let table = format!("\n[[repo]]\nurl = {:?}\nid = {web_id:?}\n", web.url());
    std::fs::write(&config_path, format!("{before}{table}")).unwrap();

    // The lease holder indexes it before any client calls. Then the file breaks: the
    // holder's session, which never saw the good one, still lists the repository.
    let root = Root::open(&f.root_dir).unwrap();
    let started = Instant::now();
    while Shard::open_ro(&root, web_id).map_or(0, |s| heads(&s.conn).unwrap().len()) == 0 {
        assert!(started.elapsed() < FOLLOW, "the repository was not indexed");
        std::thread::sleep(Duration::from_millis(50));
    }
    let bad = format!("{before}{table}\n[[repo]\n");
    std::fs::write(&config_path, &bad).unwrap();
    let holder = started_as.iter().position(|r| *r == "indexer").unwrap();
    let status = servers[holder].call("status", json!({"repo": [web_id]}));
    assert_eq!(status["structuredContent"]["totals"]["repos"], 2);
    assert!(status["structuredContent"]["server"]["config_error"].is_string());

    let finds_it = |server: &mut Server| {
        let found = server.call("search", json!({"query": "render_quokka"}));
        assert_eq!(found["isError"], false, "{found}");
        let hits = found["structuredContent"]["hits"].to_string();
        assert!(hits.contains("src/page.rs"), "{found}");
    };
    std::fs::write(&config_path, format!("{before}{table}")).unwrap();
    for server in &mut servers {
        // Listed by the next call, indexed or not yet.
        let status = server.call("status", json!({"repo": [web_id]}));
        assert_eq!(status["isError"], false, "{status}");
        assert_eq!(status["structuredContent"]["totals"]["repos"], 2);
        server.status_until(json!({"repo": [web_id]}), "indexing the new repo", |s| {
            s["repos"][0]["repo"] == web_id && s["repos"][0]["indexed"].is_string()
        });
        finds_it(server);
    }

    // A file that does not parse changes nothing, and every process says so.
    std::fs::write(&config_path, &bad).unwrap();
    for server in &mut servers {
        let status = server.call("status", json!({"repo": [web_id]}));
        let answer = &status["structuredContent"];
        let why = answer["server"]["config_error"].as_str().unwrap();
        assert!(why.contains("exograph.toml: TOML parse error"), "{why}");
        assert!(!why.contains('\n') && !why.contains('|'), "{why}");
        assert_eq!(answer["totals"]["repos"], 2);
        finds_it(server);
    }

    // The table is taken out again: gone from every session, open views included.
    std::fs::write(&config_path, &before).unwrap();
    for server in &mut servers {
        let status = server.call("status", json!({}));
        let answer = &status["structuredContent"];
        assert_eq!(answer["totals"]["repos"], 1);
        assert!(answer["server"].get("config_error").is_none(), "{answer}");
        for (tool, arguments) in [
            ("status", json!({"repo": [web_id]})),
            (
                "search",
                json!({"query": "render_quokka", "repo": [web_id]}),
            ),
        ] {
            let gone = server.call(tool, arguments);
            assert_eq!(error_of(&gone)["code"], "not_found");
        }
        let all = server.call("search", json!({"query": "render_quokka"}));
        assert_eq!(all["isError"], false, "{all}");
        assert_eq!(all["structuredContent"]["hits"], json!([]), "{all}");
        let kept = server.call("search", json!({"query": "fn price"}));
        let hits = kept["structuredContent"]["hits"].to_string();
        assert!(hits.contains("src/price.rs"), "{kept}");
    }
    let started = Instant::now();
    while root.shard_path(web_id).exists() {
        assert!(started.elapsed() < FOLLOW, "the shard was not removed");
        std::thread::sleep(Duration::from_millis(50));
    }
    let rows: Vec<String> = exograph::store::Catalog::open_ro(&root)
        .unwrap()
        .conn
        .prepare("SELECT name FROM repo")
        .unwrap()
        .query_map([], |r| r.get(0))
        .unwrap()
        .map(Result::unwrap)
        .collect();
    assert_eq!(rows, [REPO_ID]);
    assert!(root.mirror_path(web_id).exists(), "a mirror stays");
    assert_eq!(roles(&mut servers), started_as, "no process was replaced");
    for server in servers {
        let (status, _, _) = server.close();
        assert!(status.success());
    }
}
