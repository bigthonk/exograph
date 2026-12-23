//! Plays one scenario of a fixture against a binary, in a sandbox of its own, and says
//! what was seen at each place of the fixture that expects something. What a scenario
//! can hold is in `fixtures/compat/README.md`.

use std::fs::File;
use std::io::{BufRead, BufReader, Read, Write};
use std::os::unix::process::ExitStatusExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::mpsc::{Receiver, RecvTimeoutError, Sender, channel};
use std::time::{Duration, Instant};

use exo_json::{ObjectBuilder, Value};

use super::normal::{Normal, count, countdown, line_id, now, sha256};
use super::wire;

/// How long a program may take to say something it owes, or to end.
const PATIENCE: Duration = Duration::from_secs(60);

/// Begins what is seen when a program did not play its part: it did not answer, or did
/// not end. It fits no fixture, and `record` refuses it.
pub const BROKEN: &str = "the harness gave up: ";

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
    let help = output(player.start(&["--help".to_string()], Stdio::null()));
    let (exit, usage, errors) = &help;
    let whole = Value::Array(vec![
        exit.clone(),
        usage.as_str().into(),
        errors.as_str().into(),
    ]);
    if broken(&whole) {
        let _ = std::fs::remove_dir_all(&dir);
        return vec![(format!("{at}/steps/0"), whole)];
    }
    for (n, step) in items(scenario, "steps").iter().enumerate() {
        player.step(step, &format!("{at}/steps/{n}"), usage);
        if player.gave_up() {
            break;
        }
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
        } else if let Some(ms) = step["wait"].as_i64() {
            std::thread::sleep(Duration::from_millis(ms.unsigned_abs()));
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

    /// Whether the last thing seen is that the program did not play its part. The rest of
    /// the scenario is then not played: each step could take as long to fail.
    fn gave_up(&self) -> bool {
        self.seen.last().is_some_and(|(_, value)| broken(value))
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
            // As git's credential store writes it.
            self.normal.know(
                &format!("127.0.0.1%3a{port}"),
                "{git host, encoded}".to_string(),
            );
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
        // Taken again by the same process, they would be waited for forever.
        if !self.held.is_empty() {
            return;
        }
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

    /// What is under `path`, in the order of the normalised names: files with their text,
    /// directories (`name/`), links, and whether only their owner may read them.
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
        // The program itself, and what a scenario put on `PATH` or up for fetching.
        let own = ["x", "bin", "up", "probe"].map(|own| self.dir.join(own));
        let mut found = Vec::new();
        walk(&base, &own, &mut found);
        let mut entries = Vec::new();
        for (file, kind) in found {
            let is_month = kind.is_dir() && file.parent().is_some_and(|p| p.ends_with(LOGS));
            let month = if is_month { self.month(&file) } else { None };
            if is_month && month.is_none() {
                continue;
            }
            let path = file.strip_prefix(&base).expect("under it");
            let path = path.display().to_string();
            let mut name = self.normal.text(&path);
            if let (Some(month), Some((writes, _))) = (month, name.rsplit_once('/')) {
                name = format!("{writes}/{month}");
            }
            if kind.is_dir() {
                name.push('/');
            }
            if path.contains('{') {
                // Not to be taken for the name of something that varies.
                name.push_str(" (its own braces)");
            }
            if kind.is_symlink() {
                let to = std::fs::read_link(&file).expect("read the link");
                let to = self.normal.text(&to.display().to_string());
                entries.push((name + " (link)", Value::from(to)));
                continue;
            }
            if private(&file) {
                name.push_str(" (private)");
            }
            let text = if kind.is_dir() {
                String::new()
            } else {
                let bytes =
                    std::fs::read(&file).unwrap_or_else(|e| panic!("read {}: {e}", file.display()));
                self.normal.text(&String::from_utf8_lossy(&bytes))
            };
            entries.push((name, lines(&text)));
        }
        entries.sort_by(|a, b| a.0.cmp(&b.0));
        // Two months of a run that went on past the end of one are one entry.
        entries.dedup_by(|a, b| a == b && a.0.contains("/{month}/"));
        Value::Object(exo_json::Map::from_entries(entries))
    }

    /// The name a directory under a vault's `writes/` is shown by: its own, and `{month}`
    /// for this month's when all its logs are of this run. `None` for such a one beside
    /// older logs: whether they are under another month hangs on the month.
    fn month(&self, month: &Path) -> Option<String> {
        let names = |dir: &Path| -> Vec<PathBuf> {
            std::fs::read_dir(dir)
                .and_then(|entries| entries.map(|e| Ok(e?.path())).collect())
                .unwrap_or_else(|e| panic!("list {}: {e}", dir.display()))
        };
        let name = |path: &Path| {
            path.file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .into_owned()
        };
        let is_new = |log: &PathBuf| self.normal.text(&name(log)).starts_with("{session");
        let logs = names(month);
        if logs.is_empty() || !logs.iter().all(is_new) || !self.normal.is_this_month(&name(month)) {
            return Some(name(month));
        }
        let older = names(month.parent().expect("under writes/"))
            .iter()
            .any(|other| !names(other).iter().all(is_new));
        (!older).then(|| "{month}".to_string())
    }

    // ------------------------------------------------------------ running things

    fn start(&self, args: &[String], stdin: Stdio) -> Running {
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
                    let child = started.unwrap_or_else(|e| panic!("start {}: {e}", exe.display()));
                    return Running(child);
                }
            }
        }
        panic!("{} stays busy", exe.display());
    }

    /// How it ended and what was printed. `stdout` that is JSON as the program prints
    /// it is kept as JSON.
    fn outcome(
        &mut self,
        exit: Value,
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
        let out = ObjectBuilder::new().field("exit", exit);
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
        let acts = matches!(args.get(..2), Some([a, b]) if a == "credential" && (b == "issue" || b == "revoke"));
        self.normal.acting = acts.then(now);
        let child = self.start(&args, Stdio::null());
        let (exit, stdout, stderr) = output(child);
        let is_help = args.first().is_some_and(|a| a == "--help");
        let seen = self.outcome(exit, &stdout, &stderr, usage, is_help);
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
        self.normal.acting = None;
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
        let stdin = writer(child.0.stdin.take().expect("piped"));
        let out = lines_of(child.0.stdout.take().expect("piped"));
        let err = lines_of(child.0.stderr.take().expect("piped"));
        let mut id = 0;
        let mut opened = None;
        if step["open"] != Value::Bool(false) {
            id = 1;
            say(&stdin, INITIALIZE);
            opened = Some(owed(&out));
            say(
                &stdin,
                "{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}",
            );
        }
        for (n, message) in items(step, "send").iter().enumerate() {
            let at = format!("{at}/send/{n}");
            if let Some(tool) = text(message, "call") {
                let answers = self.pages(tool, message, &mut |_, request| {
                    id += 1;
                    say(
                        &stdin,
                        &request.replacen("\"id\":0", &format!("\"id\":{id}"), 1),
                    );
                    tool_answer(&owed(&out), id)
                });
                self.see(&at, answers);
                if self.gave_up() {
                    return;
                }
                continue;
            }
            let line = self.fill(text(message, "line").expect("a line or a call"));
            let line = line.repeat(count(message.get("times"), 1) as usize);
            say(&stdin, &line);
            let expected = count(message.get("answers"), i64::from(asks(&line)));
            let answers = (0..expected).map(|_| Value::from(owed(&out))).collect();
            self.see(&at, Value::Array(answers));
            if self.gave_up() {
                return;
            }
        }
        drop(stdin);
        let exit = end(&mut child);
        let (rest, errors) = (ended(&drain(&out)), ended(&drain(&err)));
        let mut seen = self.outcome(exit, &rest, &errors, usage, false);
        if let (Some(opened), Some(seen)) = (opened, seen.as_object_mut()) {
            seen.insert("opened", opened);
        }
        self.see(at, seen);
    }

    /// One tool call and, for `"pages": N`, the calls that follow its cursor.
    fn pages(
        &mut self,
        tool: &str,
        message: &Value,
        ask: &mut dyn FnMut(&mut Player, &str) -> Value,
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
            let answer = ask(self, &exo_json::to_string(&request));
            self.normal.learn(&exo_json::to_string(&answer));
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
        // Bit n - 1 stands for signal n; SIGINT is 2. The server would inherit it.
        let ignored = std::fs::read_to_string("/proc/self/status")
            .ok()
            .and_then(|s| {
                let mask = s.lines().find_map(|l| l.strip_prefix("SigIgn:"))?;
                u64::from_str_radix(mask.trim(), 16).ok()
            })
            .is_some_and(|mask| text(step, "stop") == Some("INT") && mask & 2 != 0);
        assert!(
            !ignored,
            "the suite was started with SIGINT ignored, as a shell without job control starts what it runs in the background: run it in the foreground"
        );
        let mut child = self.start(&args, Stdio::null());
        let out = lines_of(child.0.stdout.take().expect("piped"));
        let err = lines_of(child.0.stderr.take().expect("piped"));
        let mut first = Vec::new();
        let until = Instant::now() + PATIENCE;
        while Instant::now() < until
            && let Ok(line) = err.recv_timeout(until.saturating_duration_since(Instant::now()))
        {
            first.push(line);
            if first[first.len() - 1].contains(ready) {
                break;
            }
        }
        let last = first.last().map_or("", |l| l.trim_end());
        let port = last.split_once("http://127.0.0.1:").and_then(|(_, rest)| {
            rest.split(|c: char| !c.is_ascii_digit())
                .next()
                .and_then(|n| n.parse::<u16>().ok())
        });
        let Some(port) = port else {
            // It did not start: the step says why, and no request is sent.
            let exit = end(&mut child);
            first.extend(drain(&err));
            let seen = self.outcome(exit, &ended(&drain(&out)), &ended(&first), usage, false);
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
            if self.gave_up() {
                return;
            }
        }
        // Killed, a server's last words are a matter of luck: only its first line, that
        // it serves, is compared. One stopped with a signal has said what it says.
        let seen = match text(step, "stop") {
            None => {
                let still = child.0.try_wait().expect("wait").is_none();
                let _ = child.0.kill();
                let exit = end(&mut child);
                let printed = drain(&out);
                ObjectBuilder::new()
                    .field("serves", lines(&ended(&first)))
                    .field_if(!still, "ended", exit)
                    .field_if(!printed.is_empty(), "stdout", lines(&ended(&printed)))
                    .build()
            }
            Some(signal) => {
                let kill = format!("kill -{signal} {}", child.0.id());
                let sent = Command::new("/bin/sh").arg("-c").arg(kill).status();
                assert!(sent.is_ok_and(|s| s.success()), "{at}: send {signal}");
                let exit = end(&mut child);
                first.extend(drain(&err));
                self.outcome(exit, &ended(&drain(&out)), &ended(&first), usage, false)
            }
        };
        self.see(at, seen);
    }

    fn request(&mut self, port: u16, step: &Value, request: &Value) -> Value {
        if let Some(tool) = text(request, "call") {
            return self.pages(tool, request, &mut |player, body| {
                let head = player.head(step, request, "POST", "/mcp", body.len());
                let seen = player.answered(wire::request(port, &head, body, None));
                // The usual stream has two events with ids: an empty one, and the answer.
                let stream: Vec<&str> = items(&seen, "body")
                    .iter()
                    .filter_map(Value::as_str)
                    .collect();
                if text(&seen, "status") == Some("HTTP/1.1 200 OK")
                    && seen["headers"] == lines(USUAL_HEADERS)
                    && let ["data: ", first, "retry: 3000", "", event, second, "", ""] = stream[..]
                    && let (Some(first), Some(line), Some(second)) = (
                        first.strip_prefix("id: "),
                        event.strip_prefix("data: "),
                        second.strip_prefix("id: "),
                    )
                {
                    let mut answer = tool_answer(line, 0);
                    if let Some(answer) = answer.as_object_mut() {
                        answer.insert("events", vec![Value::from(first), Value::from(second)]);
                    }
                    return answer;
                }
                seen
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
        let ask = || wire::request(port, &head, &body, text(request, "until"));
        // Of a request sent more than once, the last answer, and what the others were:
        // `{"times", "answer"}` for each run of equal ones.
        let mut earlier: Vec<(i64, Value)> = Vec::new();
        for _ in 1..count(request.get("times"), 1) {
            let seen = self.answered(ask());
            let seen = self.normal.value(&seen);
            if broken(&seen) {
                return seen;
            }
            match earlier.last_mut() {
                Some((times, last)) if *last == seen => *times += 1,
                _ => earlier.push((1, seen)),
            }
        }
        let earlier: Vec<Value> = earlier
            .into_iter()
            .map(|(times, answer)| {
                ObjectBuilder::new()
                    .field("times", times)
                    .field("answer", answer)
                    .build()
            })
            .collect();
        let answer = ask();
        if let (Some(save), Ok(answer)) = (request["save"].as_object(), &answer) {
            let body = String::from_utf8_lossy(&answer.body);
            self.keep(save, answer, &body);
        }
        let mut seen = self.answered(answer);
        if let (false, Some(seen)) = (earlier.is_empty(), seen.as_object_mut()) {
            seen.insert("earlier", earlier);
        }
        seen
    }

    /// Keeps values of an answer, by header name or JSON pointer.
    fn keep(&mut self, save: &exo_json::Map, answer: &wire::Answer, body: &str) {
        let json = exo_json::parse(body).unwrap_or(Value::Null);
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

    /// An answer whole: its status, its headers and its body.
    fn answered(&mut self, answer: std::io::Result<wire::Answer>) -> Value {
        let answer = match answer {
            Ok(answer) => answer,
            Err(e) => {
                return Value::from(format!("{BROKEN}no answer: {}", e.kind()));
            }
        };
        let body = String::from_utf8_lossy(&answer.body).into_owned();
        let mut headers = String::new();
        for (name, value) in &answer.headers {
            // The date, and how the body was framed, are the HTTP library's business.
            if !matches!(
                name.as_str(),
                "date" | "content-length" | "transfer-encoding"
            ) {
                // It counts down, and the body says the same.
                let wait = value.parse().ok().filter(|n| {
                    name == "retry-after"
                        && *n > 0
                        && (!body.contains("again in ")
                            || body.contains(&format!("again in {n} second")))
                });
                let value = &wait.map_or(value.clone(), countdown);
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

/// The headers of an answer of `/mcp` that is a stream, in a session.
const USUAL_HEADERS: &str =
    "content-type: text/event-stream\ncache-control: no-cache\nx-accel-buffering: no\n";

/// A tool call's answer without its envelope, or the whole line when the envelope is
/// not the usual one: the id asked with, the body once as text and once as a value, and nothing else.
fn tool_answer(line: &str, id: i64) -> Value {
    let whole = || ObjectBuilder::new().field("line", line).build();
    let Ok(message) = exo_json::parse(line) else {
        return whole();
    };
    let Some(body) = message.pointer("/result/structuredContent") else {
        return whole();
    };
    let is_error = message.pointer("/result/isError") == Some(&Value::Bool(true));
    let content = ObjectBuilder::new()
        .field("type", "text")
        .field("text", exo_json::to_string(body))
        .build();
    let usual = ObjectBuilder::new()
        .field("jsonrpc", "2.0")
        .field("id", id)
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
    let alone = body.as_object().is_some_and(|b| b.len() == 1);
    match body.get("error") {
        Some(error) if is_error && alone => {
            ObjectBuilder::new().field("error", error.clone()).build()
        }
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
    lines.concat()
}

/// Whether the harness gave up on a program, anywhere in what was seen.
pub fn broken(seen: &Value) -> bool {
    exo_json::to_string(seen).contains(BROKEN)
}

/// Where the logs of writes are, a directory for each month.
const LOGS: &str = ".exograph/writes";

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

fn say(stdin: &Sender<String>, line: &str) {
    // A server that has ended reads nothing; what it answered shows that.
    let _ = stdin.send(format!("{line}\n"));
}

/// Writes what is sent on a thread, so that a server that stops reading holds up nothing
/// here: its answer is then overdue. The pipe closes when the sender is dropped.
fn writer(mut pipe: impl Write + Send + 'static) -> Sender<String> {
    let (send, receive) = channel::<String>();
    std::thread::spawn(move || {
        for text in receive {
            if pipe
                .write_all(text.as_bytes())
                .and_then(|()| pipe.flush())
                .is_err()
            {
                break;
            }
        }
    });
    send
}

/// A program that was started. It does not outlive a scenario that fails.
struct Running(Child);

impl Drop for Running {
    fn drop(&mut self) {
        // Nothing to do, and no harm, when it has ended and was waited for.
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

/// The lines of a pipe, each with its line feed if it has one, read on a thread so that
/// waiting for one can end.
fn lines_of(pipe: impl Read + Send + 'static) -> Receiver<String> {
    let (send, receive) = channel();
    std::thread::spawn(move || {
        let mut pipe = BufReader::new(pipe);
        loop {
            let mut line = Vec::new();
            if !pipe.read_until(b'\n', &mut line).is_ok_and(|n| n > 0)
                || send
                    .send(String::from_utf8_lossy(&line).into_owned())
                    .is_err()
            {
                break;
            }
        }
    });
    receive
}

/// The next line of a server that owes one, without its line feed.
fn owed(out: &Receiver<String>) -> String {
    match out.recv_timeout(PATIENCE) {
        Ok(line) => match line.strip_suffix('\n') {
            Some(line) => line.to_string(),
            None => line + "{no line feed}",
        },
        Err(_) => format!("{BROKEN}no line came"),
    }
}

/// The lines still to come from a program that has ended.
fn drain(out: &Receiver<String>) -> Vec<String> {
    let until = Instant::now() + PATIENCE;
    let left = || until.saturating_duration_since(Instant::now());
    let mut lines = Vec::new();
    loop {
        match out.recv_timeout(left()) {
            Ok(line) if !left().is_zero() => lines.push(line),
            Err(RecvTimeoutError::Disconnected) => return lines,
            _ => {
                lines.push(format!("{BROKEN}its output stays open"));
                return lines;
            }
        }
    }
}

/// Waits for a program to end: its exit code, or the signal that ended it. One that does
/// not end is killed, and that is what was seen.
fn end(child: &mut Running) -> Value {
    let child = &mut child.0;
    let until = Instant::now() + PATIENCE;
    loop {
        if let Some(status) = child.try_wait().expect("wait") {
            return match (status.code(), status.signal()) {
                (Some(code), _) => Value::from(i64::from(code)),
                (None, signal) => Value::from(format!("signal {}", signal.unwrap_or(0))),
            };
        }
        if Instant::now() > until {
            let _ = child.kill();
            let _ = child.wait();
            return Value::from(format!("{BROKEN}it did not end"));
        }
        std::thread::sleep(Duration::from_millis(2));
    }
}

/// How a program ended, and all it printed.
fn output(mut child: Running) -> (Value, String, String) {
    let all_of = |mut pipe: Box<dyn Read + Send>| {
        let (send, receive) = channel();
        std::thread::spawn(move || {
            let mut bytes = Vec::new();
            let _ = pipe.read_to_end(&mut bytes);
            let _ = send.send(String::from_utf8_lossy(&bytes).into_owned());
        });
        receive
    };
    let out = all_of(Box::new(child.0.stdout.take().expect("piped")));
    let err = all_of(Box::new(child.0.stderr.take().expect("piped")));
    let exit = end(&mut child);
    let text = |pipe: Receiver<String>| {
        pipe.recv_timeout(PATIENCE)
            .unwrap_or_else(|_| format!("{BROKEN}its output stays open"))
    };
    (exit, text(out), text(err))
}

/// Everything under `dir` in the order of the paths, but the derived index, the mirrors,
/// what is inside a `.git`, and `own`.
fn walk(dir: &Path, own: &[PathBuf], found: &mut Vec<(PathBuf, std::fs::FileType)>) {
    let read = |e: std::io::Error| -> ! { panic!("list {}: {e}", dir.display()) };
    let mut entries: Vec<_> = std::fs::read_dir(dir)
        .unwrap_or_else(|e| read(e))
        .map(|entry| entry.unwrap_or_else(|e| read(e)))
        .collect();
    entries.sort_by_key(|entry| entry.path());
    for entry in entries {
        let (path, name) = (entry.path(), entry.file_name());
        let kind = entry.file_type().unwrap_or_else(|e| read(e));
        let derived = name == "index" || name == "mirrors" || name == ".git";
        if own.contains(&path) || (derived && kind.is_dir()) {
            continue;
        }
        found.push((path.clone(), kind));
        if kind.is_dir() {
            walk(&path, own, found);
        }
    }
}

/// Runs git by itself ([`wire::quiet_git`]). The suite needs git and
/// fails without it.
fn git(dir: &Path, args: &[&str], stdin: Stdio) -> String {
    let output = wire::quiet_git()
        .args(args)
        .current_dir(dir)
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
