//! Plays one scenario of a fixture against a binary, in a sandbox of its own, and says
//! what was seen at each place of the fixture that expects something. What a scenario
//! can hold is in `fixtures/compat/README.md`.

use std::fs::File;
use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::mpsc::{Receiver, channel};
use std::time::Duration;

use exo_json::{ObjectBuilder, Value};

use super::normal::{Normal, count, files_under, line_id, sha256};
use super::wire;

/// How long a server may take to say something it owes.
const PATIENCE: Duration = Duration::from_secs(60);

/// What was seen, and where in the fixture it belongs: a JSON pointer to the step, the
/// call or the request.
pub type Seen = Vec<(String, Value)>;

/// Plays `scenario`, which is at `at` in its fixture. `inputs` holds the repositories
/// and roots scenarios start from.
pub fn play(binary: &Path, inputs: &Path, scenario: &Value, at: &str) -> Seen {
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let n = NEXT.fetch_add(1, Ordering::Relaxed);
    let dir = std::env::temp_dir().join(format!("exograph-compat-{}-{n}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    for sub in ["home", "x", "work", "bin", "up"] {
        make_dir(&dir.join(sub));
    }
    let dir = std::fs::canonicalize(&dir).expect("the sandbox");
    copy(binary, &dir.join("x/exograph"));
    let mut player = Player {
        normal: Normal::new(&dir),
        dir: dir.clone(),
        inputs: inputs.to_path_buf(),
        user: text(scenario, "user").unwrap_or("dan").to_string(),
        saved: vec![("{S}".to_string(), dir.display().to_string())],
        held: Vec::new(),
        seen: Vec::new(),
    };
    if scenario["git"] == Value::Bool(true) {
        link_git(&dir.join("bin"));
    }
    if let Some(root) = text(scenario, "root") {
        player.make_root(root);
    }
    // The program's own usage text ends every usage error; it is compared once, in the
    // answer to `--help`, and named everywhere else.
    let usage = player
        .start(&["--help".to_string()], Stdio::null())
        .wait_with_output()
        .expect("--help");
    let usage = String::from_utf8_lossy(&usage.stdout).into_owned();
    for (n, step) in items(scenario, "steps").iter().enumerate() {
        player.step(step, &format!("{at}/steps/{n}"), &usage);
    }
    let _ = std::fs::remove_dir_all(&dir);
    player.seen
}

struct Player {
    dir: PathBuf,
    inputs: PathBuf,
    user: String,
    normal: Normal,
    /// `{NAME}` in an input, and what stands for it.
    saved: Vec<(String, String)>,
    /// The locks that keep a server from indexing.
    held: Vec<File>,
    seen: Seen,
}

impl Player {
    fn step(&mut self, step: &Value, at: &str, usage: &str) {
        if let Some(path) = text(step, "dir") {
            make_dir(&self.dir.join(path));
        } else if let Some(path) = text(step, "file") {
            let body = self.fill(&joined(&step["text"]));
            self.write(path, &body, step["runs"] == Value::Bool(true));
        } else if let Some(path) = text(step, "remove") {
            let path = self.dir.join(path);
            let gone = if path.is_dir() {
                std::fs::remove_dir_all(&path)
            } else {
                std::fs::remove_file(&path)
            };
            gone.unwrap_or_else(|e| panic!("{at}: remove {}: {e}", path.display()));
        } else if let Some(name) = text(step, "upstream") {
            self.upstream(name, text(step, "at").unwrap_or(name));
        } else if step["hold"] == Value::Bool(true) {
            self.hold();
        } else if step.get("run").is_some() {
            self.run(step, at, usage);
        } else if step.get("git").is_some() {
            let shown = self.git_in(text(step, "in").unwrap_or("."), &self.words(step, "git"));
            self.see(at, lines(&shown));
        } else if let Some(path) = text(step, "files") {
            self.normal.learn("");
            let shown = self.tree(path);
            self.seen.push((at.to_string(), shown));
        } else if step.get("stdio").is_some() {
            self.stdio(step, at, usage);
        } else if step.get("http").is_some() {
            self.http("serve", step, at, usage);
        } else if step.get("ui").is_some() {
            self.http("ui", step, at, usage);
        } else {
            panic!("{at}: a step of no known kind: {step}");
        }
    }

    fn see(&mut self, at: &str, value: Value) {
        self.seen.push((at.to_string(), self.normal.value(&value)));
    }

    // -------------------------------------------------------------- making things

    /// Text with `{NAME}`, `{hash of <file>}` and `{line id of <file>:<line>}` filled in.
    fn fill(&self, text: &str) -> String {
        let mut out = text.to_string();
        for (name, value) in &self.saved {
            out = out.replace(name.as_str(), value);
        }
        for (open, is_line) in [("{hash of ", false), ("{line id of ", true)] {
            while let Some(from) = out.find(open) {
                let to = from + out[from..].find('}').expect("a closing brace");
                let what = &out[from + open.len()..to];
                let value = if is_line {
                    let (file, line) = what.rsplit_once(':').expect("file:line");
                    let body = self.read(file);
                    line_id(
                        body.lines()
                            .nth(line.parse::<usize>().expect("a line number") - 1)
                            .unwrap_or(""),
                    )
                } else {
                    sha256(self.read(what).as_bytes())
                };
                out.replace_range(from..=to, &value);
            }
        }
        out
    }

    /// Every string of `value`, filled.
    fn fill_value(&self, value: &Value) -> Value {
        match value {
            Value::String(s) => Value::from(self.fill(s)),
            Value::Array(items) => Value::Array(items.iter().map(|v| self.fill_value(v)).collect()),
            Value::Object(map) => Value::Object(exo_json::Map::from_entries(
                map.iter()
                    .map(|(k, v)| (k.to_string(), self.fill_value(v)))
                    .collect(),
            )),
            other => other.clone(),
        }
    }

    fn words(&self, step: &Value, key: &str) -> Vec<String> {
        items(step, key)
            .iter()
            .map(|w| self.fill(w.as_str().expect("words are strings")))
            .collect()
    }

    fn read(&self, path: &str) -> String {
        let path = self.dir.join(path);
        std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("read {}: {e}", path.display()))
    }

    fn write(&self, path: &str, body: &str, runs: bool) {
        let path = self.dir.join(path);
        if let Some(parent) = path.parent() {
            make_dir(parent);
        }
        std::fs::write(&path, body).unwrap_or_else(|e| panic!("write {}: {e}", path.display()));
        if runs {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).expect("chmod");
        }
    }

    /// The root `work/r`, copied from the inputs, with a mirror of every repository.
    fn make_root(&self, name: &str) {
        let root = self.dir.join("work/r");
        copy_tree(&self.inputs.join("roots").join(name), &root);
        for repo in ["ledger", "web", "services"] {
            self.import(
                repo,
                &root.join(format!("mirrors/example.test/acme/{repo}.git")),
            );
        }
    }

    /// `up/<at>.git`, a repository to fetch from over HTTP at `{git}/<at>.git`.
    fn upstream(&mut self, name: &str, at: &str) {
        self.import(name, &self.dir.join(format!("up/{at}.git")));
        if !self.saved.iter().any(|(n, _)| n == "{git}") {
            let port = wire::serve_git(&self.dir.join("up"));
            self.normal
                .know(&format!("127.0.0.1:{port}"), "{git host}".to_string());
            self.saved
                .push(("{git host}".to_string(), format!("127.0.0.1:{port}")));
            self.saved
                .push(("{git}".to_string(), format!("http://127.0.0.1:{port}")));
        }
    }

    fn import(&self, name: &str, to: &Path) {
        let stream = self.inputs.join(format!("repos/{name}.fi"));
        let stream =
            File::open(&stream).unwrap_or_else(|e| panic!("open {}: {e}", stream.display()));
        make_dir(to);
        git(
            to,
            &[
                "init",
                "-q",
                "--bare",
                "-b",
                "main",
                "--object-format=sha1",
                ".",
            ],
            Stdio::null(),
        );
        git(to, &["fast-import", "--quiet"], stream.into());
    }

    fn git_in(&self, dir: &str, args: &[String]) -> String {
        let args: Vec<&str> = args.iter().map(String::as_str).collect();
        git(&self.dir.join(dir), &args, Stdio::null())
    }

    /// Takes the lock each implementation takes to index, so that a server only reads
    /// and what it says does not hang on what a thread of its own has done so far.
    fn hold(&mut self) {
        for path in ["index/lease.lock", "index/rattle-v1/sync.lock"] {
            let path = self.dir.join("work/r").join(path);
            make_dir(path.parent().expect("in a directory"));
            let file = File::options()
                .create(true)
                .append(true)
                .open(&path)
                .expect("open the lock");
            file.lock().expect("take the lock");
            self.held.push(file);
        }
    }

    /// The files under `path`, in the order of their normalised names: their text, and
    /// whether only their owner may read them.
    fn tree(&self, path: &str) -> Value {
        use std::os::unix::fs::PermissionsExt;
        let probe = self.dir.join("probe");
        std::fs::write(&probe, "").expect("write");
        let private =
            |p: &Path| std::fs::metadata(p).is_ok_and(|m| m.permissions().mode() & 0o077 == 0);
        assert!(
            !private(&probe),
            "the suite tells private files from others: run it with umask 022"
        );
        let base = self.dir.join(path);
        let mut files = Vec::new();
        files_under(&base, &mut files);
        // The program itself, and what a scenario put on `PATH` or up for fetching.
        files.retain(|f| {
            !["x", "bin", "up", "probe"]
                .iter()
                .any(|own| f.starts_with(self.dir.join(own)))
        });
        let mut entries = Vec::new();
        for file in files {
            let mut name = self.normal.text(
                &file
                    .strip_prefix(&base)
                    .expect("under it")
                    .display()
                    .to_string(),
            );
            if private(&file) {
                name.push_str(" (private)");
            }
            let bytes = std::fs::read(&file).expect("read");
            entries.push((
                name,
                lines(&self.normal.text(&String::from_utf8_lossy(&bytes))),
            ));
        }
        entries.sort_by(|a, b| a.0.cmp(&b.0));
        Value::Object(exo_json::Map::from_entries(entries))
    }

    // ------------------------------------------------------------ running things

    fn start(&self, args: &[String], stdin: Stdio) -> Child {
        let exe = self.dir.join("x/exograph");
        let mut command = Command::new(&exe);
        command
            .args(args)
            .current_dir(self.dir.join("work"))
            .env_clear()
            .env("HOME", self.dir.join("home"))
            .env("PATH", self.dir.join("bin"))
            .env("USER", &self.user)
            .env("TZ", "UTC")
            .stdin(stdin)
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        // The copy of the program is "busy" while a process another thread is just
        // starting still holds the file it was written through.
        for _ in 0..200 {
            match command.spawn() {
                Err(e) if e.kind() == std::io::ErrorKind::ExecutableFileBusy => {
                    std::thread::sleep(Duration::from_millis(10));
                }
                started => {
                    return started.unwrap_or_else(|e| panic!("start {}: {e}", exe.display()));
                }
            }
        }
        panic!("{} stays busy", exe.display());
    }

    /// The exit code and what was printed. `stdout` that is JSON as the program prints
    /// it is kept as JSON.
    fn outcome(
        &mut self,
        code: Option<i32>,
        stdout: &str,
        stderr: &str,
        usage: &str,
        is_help: bool,
    ) -> Value {
        self.normal.learn(stdout);
        let named = |text: &str| {
            if is_help || usage.is_empty() {
                text.to_string()
            } else {
                text.replace(usage, "{usage}\n")
            }
        };
        let code = code.map_or(Value::from("killed"), |c| Value::from(i64::from(c)));
        let out = ObjectBuilder::new().field("exit", code);
        let parsed = exo_json::parse(stdout)
            .ok()
            .filter(|v| exo_json::to_string_pretty(v) + "\n" == stdout);
        let out = match parsed {
            Some(json) => out.field("json", json),
            None if stdout.is_empty() => out,
            None => out.field("stdout", lines(&named(stdout))),
        };
        out.field_if(!stderr.is_empty(), "stderr", lines(&named(stderr)))
            .build()
    }

    fn run(&mut self, step: &Value, at: &str, usage: &str) {
        let args = self.words(step, "run");
        let child = self.start(&args, Stdio::null());
        let output = child.wait_with_output().expect("wait");
        let stdout = String::from_utf8_lossy(&output.stdout).into_owned();
        let stderr = String::from_utf8_lossy(&output.stderr).into_owned();
        let is_help = args.first().is_some_and(|a| a == "--help");
        let seen = self.outcome(output.status.code(), &stdout, &stderr, usage, is_help);
        if let Some(save) = step["save"].as_object() {
            let json = exo_json::parse(&stdout).unwrap_or(Value::Null);
            for (name, pointer) in save.iter() {
                let value = pointer
                    .as_str()
                    .and_then(|p| json.pointer(p))
                    .and_then(Value::as_str);
                self.save(name, value.unwrap_or("nothing"));
            }
        }
        self.see(at, seen);
    }

    fn save(&mut self, name: &str, value: &str) {
        let name = format!("{{{name}}}");
        self.saved.retain(|(n, _)| *n != name);
        self.saved.push((name, value.to_string()));
    }

    // -------------------------------------------------------------------- stdio

    fn stdio(&mut self, step: &Value, at: &str, usage: &str) {
        let mut args = vec!["serve".to_string()];
        args.extend(self.words(step, "stdio"));
        let mut child = self.start(&args, Stdio::piped());
        let mut stdin = child.stdin.take();
        let out = lines_of(child.stdout.take().expect("piped"));
        let err = lines_of(child.stderr.take().expect("piped"));
        let mut id = 0;
        if step["open"] != Value::Bool(false) {
            id = 1;
            say(&mut stdin, INITIALIZE);
            let _ = out.recv_timeout(PATIENCE);
            say(
                &mut stdin,
                "{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}",
            );
        }
        for (n, message) in items(step, "send").iter().enumerate() {
            let at = format!("{at}/send/{n}");
            if let Some(tool) = text(message, "call") {
                let answers = self.pages(tool, message, &mut |_, request| {
                    id += 1;
                    say(
                        &mut stdin,
                        &request.replacen("\"id\":0", &format!("\"id\":{id}"), 1),
                    );
                    out.recv_timeout(PATIENCE)
                        .unwrap_or_else(|_| "nothing".to_string())
                });
                self.see(&at, answers);
                continue;
            }
            let line = self.fill(text(message, "line").expect("a line or a call"));
            let line = line.repeat(count(message.get("times"), 1) as usize);
            say(&mut stdin, &line);
            let owed = count(message.get("answers"), i64::from(asks(&line)));
            let mut answers = Vec::new();
            for _ in 0..owed {
                answers.push(Value::from(
                    out.recv_timeout(PATIENCE)
                        .unwrap_or_else(|_| "nothing".to_string()),
                ));
            }
            self.see(&at, Value::Array(answers));
        }
        drop(stdin);
        let rest: Vec<String> = out.iter().collect();
        let status = child.wait().expect("wait");
        let errors: Vec<String> = err.iter().collect();
        let (rest, errors) = (ended(&rest), ended(&errors));
        let seen = self.outcome(status.code(), &rest, &errors, usage, false);
        self.see(at, seen);
    }

    /// One tool call and, for `"pages": N`, the calls that follow its cursor.
    fn pages(
        &mut self,
        tool: &str,
        message: &Value,
        ask: &mut dyn FnMut(&Player, &str) -> String,
    ) -> Value {
        let mut args = self.fill_value(&message["args"]);
        let mut answers = Vec::new();
        for _ in 0..count(message.get("pages"), 1) {
            let request = ObjectBuilder::new()
                .field("jsonrpc", "2.0")
                .field("id", 0)
                .field("method", "tools/call")
                .field(
                    "params",
                    ObjectBuilder::new()
                        .field("name", tool)
                        .field("arguments", args.clone())
                        .build(),
                )
                .build();
            let line = ask(self, &exo_json::to_string(&request));
            self.normal.learn(&line);
            let answer = tool_answer(&line);
            let cursor = answer.pointer("/answer/cursor").cloned();
            answers.push(answer);
            match (cursor, args.as_object_mut()) {
                (Some(cursor), Some(map)) => map.insert("cursor", cursor),
                _ => break,
            };
        }
        match answers.len() {
            1 => answers.remove(0),
            _ => Value::Array(answers),
        }
    }

    // --------------------------------------------------------------------- HTTP

    /// `exograph serve --http`, or `exograph ui`, whose link's token is kept as `{UI}`.
    fn http(&mut self, verb: &str, step: &Value, at: &str, usage: &str) {
        let mut args = vec![verb.to_string()];
        let (own, ready) = if verb == "ui" {
            args.extend(self.words(step, "ui"));
            (["--port", "0"], "#token=")
        } else {
            args.extend(self.words(step, "http"));
            (["--http", "127.0.0.1:0"], "http://127.0.0.1:")
        };
        args.extend(own.map(String::from));
        let mut child = self.start(&args, Stdio::null());
        let err = lines_of(child.stderr.take().expect("piped"));
        let mut first = Vec::new();
        while let Ok(line) = err.recv_timeout(PATIENCE) {
            first.push(line);
            if first[first.len() - 1].contains(ready) {
                break;
            }
        }
        let last = first.last().map_or("", String::as_str);
        let port = last.split_once("http://127.0.0.1:").and_then(|(_, rest)| {
            rest.split(|c: char| !c.is_ascii_digit())
                .next()
                .and_then(|n| n.parse::<u16>().ok())
        });
        let Some(port) = port else {
            // It did not start: the step says why, and no request is sent.
            let status = child.wait().expect("wait");
            let seen = self.outcome(status.code(), "", &ended(&first), usage, false);
            self.see(at, seen);
            return;
        };
        if let Some((_, token)) = last.split_once("#token=") {
            let token = token.to_string();
            self.normal.learn(&token);
            self.save("UI", &token);
        }
        self.normal
            .know(&format!("127.0.0.1:{port}"), "{host}".to_string());
        self.save("host", &format!("127.0.0.1:{port}"));
        for (n, request) in items(step, "requests").iter().enumerate() {
            let at = format!("{at}/requests/{n}");
            let seen = self.request(port, step, request);
            self.see(&at, seen);
        }
        // Killed, a server's last words are a matter of luck: only its first line, that
        // it serves, is compared. One stopped with a signal has said what it says.
        let seen = match text(step, "stop") {
            None => {
                let _ = child.kill();
                let _ = child.wait();
                ObjectBuilder::new()
                    .field("serves", first.join("\n"))
                    .build()
            }
            Some(signal) => {
                let kill = format!("kill -{signal} {}", child.id());
                let _ = Command::new("/bin/sh").arg("-c").arg(kill).status();
                let status = child.wait().expect("wait");
                let errors: Vec<String> = first.into_iter().chain(err.iter()).collect();
                self.outcome(status.code(), "", &ended(&errors), usage, false)
            }
        };
        self.see(at, seen);
    }

    fn request(&mut self, port: u16, step: &Value, request: &Value) -> Value {
        if let Some(tool) = text(request, "call") {
            return self.pages(tool, request, &mut |player, body| {
                // The answer is the last event of the stream.
                let answer = wire::request(
                    port,
                    &player.head(step, request, "POST", "/mcp", body.len()),
                    body,
                    None,
                );
                let stream = answer
                    .map(|a| String::from_utf8_lossy(&a.body).into_owned())
                    .unwrap_or_default();
                let last = stream
                    .lines()
                    .rfind(|l| l.starts_with("data: "))
                    .unwrap_or(&stream);
                last.trim_start_matches("data: ").to_string()
            });
        }
        let body = match request.get("body") {
            None => String::new(),
            Some(Value::String(s)) => self.fill(s),
            Some(json) => exo_json::to_string(&self.fill_value(json)),
        };
        let body = body.repeat(count(request.get("body_times"), 1) as usize);
        let method = text(request, "method").unwrap_or("POST");
        let path = self.fill(text(request, "path").unwrap_or("/mcp"));
        let head = self.head(step, request, method, &path, body.len());
        let mut answer = wire::request(port, &head, &body, text(request, "until"));
        for _ in 1..count(request.get("times"), 1) {
            answer = wire::request(port, &head, &body, text(request, "until"));
        }
        let answer = match answer {
            Ok(answer) => answer,
            Err(e) => {
                return ObjectBuilder::new()
                    .field("no answer", e.kind().to_string())
                    .build();
            }
        };
        let body = String::from_utf8_lossy(&answer.body).into_owned();
        if let Some(save) = request["save"].as_object() {
            let json = exo_json::parse(&body).unwrap_or(Value::Null);
            for (name, from) in save.iter() {
                let from = from.as_str().unwrap_or("");
                let header = answer
                    .headers
                    .iter()
                    .find(|(n, _)| n == from)
                    .map(|(_, v)| v.as_str());
                let value = header.or_else(|| json.pointer(from).and_then(Value::as_str));
                self.save(name, value.unwrap_or("nothing"));
            }
        }
        let mut headers = String::new();
        for (name, value) in &answer.headers {
            // The date, and how the body was framed, are the HTTP library's business.
            if !matches!(
                name.as_str(),
                "date" | "content-length" | "transfer-encoding"
            ) {
                let value = if name == "retry-after" { "{n}" } else { value };
                headers.push_str(&format!("{name}: {value}\n"));
            }
        }
        self.normal.learn(&headers);
        self.normal.learn(&body);
        let seen = ObjectBuilder::new()
            .field("status", answer.status)
            .field("headers", lines(&headers));
        match exo_json::parse(&body) {
            Ok(json) if exo_json::to_string(&json) == body => seen.field("json", json),
            _ => seen.field_if(!body.is_empty(), "body", lines(&body)),
        }
        .build()
    }

    /// A request's head: the step's headers, then its own, which replace them; `null`
    /// takes one away.
    fn head(
        &self,
        step: &Value,
        request: &Value,
        method: &str,
        path: &str,
        length: usize,
    ) -> String {
        let mut headers = vec![("host".to_string(), Value::from("{host}"))];
        for source in [&step["headers"], &request["headers"]] {
            for (name, value) in source.as_object().into_iter().flat_map(|m| m.iter()) {
                headers.retain(|(n, _)| n != name);
                headers.push((name.to_string(), value.clone()));
            }
        }
        let mut head = format!("{method} {path} HTTP/1.1\r\n");
        for (name, value) in headers {
            if let Some(value) = value.as_str() {
                head.push_str(&format!("{name}: {}\r\n", self.fill(value)));
            }
        }
        if length > 0 {
            head.push_str(&format!("content-length: {length}\r\n"));
        }
        head + "\r\n"
    }
}

const INITIALIZE: &str = "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-06-18\",\"capabilities\":{},\"clientInfo\":{\"name\":\"compat\",\"version\":\"1\"}}}";

/// A tool call's answer without its envelope, or the whole line when the envelope is
/// not the usual one: the body once as text and once as a value, and nothing else.
fn tool_answer(line: &str) -> Value {
    let whole = || ObjectBuilder::new().field("line", line).build();
    let Ok(message) = exo_json::parse(line) else {
        return whole();
    };
    let (Some(id), Some(body)) = (
        message.get("id"),
        message.pointer("/result/structuredContent"),
    ) else {
        return whole();
    };
    let is_error = message.pointer("/result/isError") == Some(&Value::Bool(true));
    let content = ObjectBuilder::new()
        .field("type", "text")
        .field("text", exo_json::to_string(body))
        .build();
    let usual = ObjectBuilder::new()
        .field("jsonrpc", "2.0")
        .field("id", id.clone())
        .field(
            "result",
            ObjectBuilder::new()
                .field("content", vec![content])
                .field("structuredContent", body.clone())
                .field("isError", is_error)
                .build(),
        )
        .build();
    if exo_json::to_string(&usual) != line {
        return whole();
    }
    match body.get("error") {
        Some(error) if is_error => ObjectBuilder::new().field("error", error.clone()).build(),
        _ if is_error => whole(),
        _ => ObjectBuilder::new().field("answer", body.clone()).build(),
    }
}

/// Text as its lines, so that a fixture can be read; the exact text is the lines joined
/// with line feeds. One line without a line feed stays a string.
fn lines(text: &str) -> Value {
    match text.contains('\n') {
        true => Value::Array(text.split('\n').map(Value::from).collect()),
        false => Value::from(text),
    }
}

/// The text of [`lines`].
fn joined(value: &Value) -> String {
    match value.as_array() {
        Some(lines) => lines
            .iter()
            .map(|l| l.as_str().expect("a line"))
            .collect::<Vec<_>>()
            .join("\n"),
        None => value.as_str().expect("text, or its lines").to_string(),
    }
}

/// Lines read one by one, as the text they came from.
fn ended(lines: &[String]) -> String {
    lines.iter().map(|l| format!("{l}\n")).collect()
}

pub fn text<'a>(value: &'a Value, key: &str) -> Option<&'a str> {
    value.get(key).and_then(Value::as_str)
}

pub fn items<'a>(value: &'a Value, key: &str) -> &'a [Value] {
    value.get(key).and_then(Value::as_array).unwrap_or(&[])
}

/// A message with a method and an id is owed an answer.
fn asks(line: &str) -> bool {
    exo_json::parse(line).is_ok_and(|m| m.get("id").is_some() && m.get("method").is_some())
}

fn say(stdin: &mut Option<ChildStdin>, line: &str) {
    // A server that has ended reads nothing; what it answered shows that.
    if let Some(stdin) = stdin {
        let _ = stdin
            .write_all(format!("{line}\n").as_bytes())
            .and_then(|()| stdin.flush());
    }
}

/// The lines of a pipe, read on a thread so that waiting for one can end.
fn lines_of(pipe: impl Read + Send + 'static) -> Receiver<String> {
    let (send, receive) = channel();
    std::thread::spawn(move || {
        for line in BufReader::new(pipe).split(b'\n').map_while(Result::ok) {
            if send
                .send(String::from_utf8_lossy(&line).into_owned())
                .is_err()
            {
                break;
            }
        }
    });
    receive
}

/// Runs git with a fixed identity and nobody's configuration. The suite needs git and
/// fails without it.
fn git(dir: &Path, args: &[&str], stdin: Stdio) -> String {
    let output = Command::new("git")
        .args(args)
        .current_dir(dir)
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .stdin(stdin)
        .output()
        .unwrap_or_else(|e| panic!("the compatibility suite needs git: {e}"));
    assert!(
        output.status.success(),
        "git {args:?}: {}",
        String::from_utf8_lossy(&output.stderr)
    );
    String::from_utf8_lossy(&output.stdout).into_owned()
}

/// Puts the machine's git on a sandbox's `PATH`.
fn link_git(bin: &Path) {
    let found = std::env::var_os("PATH")
        .and_then(|path| {
            std::env::split_paths(&path)
                .map(|d| d.join("git"))
                .find(|p| p.is_file())
        })
        .expect("the compatibility suite needs git on PATH");
    std::os::unix::fs::symlink(found, bin.join("git")).expect("link git");
}

fn make_dir(path: &Path) {
    std::fs::create_dir_all(path).unwrap_or_else(|e| panic!("make {}: {e}", path.display()));
}

fn copy(from: &Path, to: &Path) {
    std::fs::copy(from, to).unwrap_or_else(|e| panic!("copy {}: {e}", from.display()));
}

fn copy_tree(from: &Path, to: &Path) {
    make_dir(to);
    let entries =
        std::fs::read_dir(from).unwrap_or_else(|e| panic!("read {}: {e}", from.display()));
    for entry in entries {
        let path = entry.expect("an entry").path();
        let to = to.join(path.file_name().expect("a name"));
        if path.is_dir() {
            copy_tree(&path, &to)
        } else {
            copy(&path, &to)
        }
    }
}
