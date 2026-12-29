//! What the Cargo-built program does through `exo_platform`, by running it: `init`
//! registers Claude Code and Codex with their own commands, `ui --open` hands off a
//! private page, and SIGTERM and SIGINT stop HTTP servers gracefully. Like
//! `tests/reference.rs`, these tests start programs and run only under Cargo.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Output, Stdio};
use std::sync::mpsc::Receiver;
use std::time::{Duration, Instant};

const EXOGRAPH: &str = env!("CARGO_BIN_EXE_exograph");
const OPENER: &str = if cfg!(target_os = "macos") {
    "open"
} else {
    "xdg-open"
};

/// The longest any one step may take on a slow machine.
const PATIENCE: Duration = Duration::from_secs(30);

/// A directory of one test: `home`, `bin` (all there is on `PATH` but the system's own
/// directories), and `r`, where the root goes. Removed at the end.
struct Sandbox {
    dir: PathBuf,
}

impl Sandbox {
    fn new(name: &str) -> Sandbox {
        let dir =
            std::env::temp_dir().join(format!("exograph-platform-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        for sub in ["home", "bin"] {
            std::fs::create_dir_all(dir.join(sub)).unwrap();
        }
        Sandbox {
            dir: std::fs::canonicalize(&dir).unwrap(),
        }
    }

    fn path(&self, name: &str) -> PathBuf {
        self.dir.join(name)
    }

    /// A program on `PATH` that writes its arguments, a line each, to `<name>.args`, and
    /// then does `then`. Another process writes the file: were it open for writing here
    /// while another test's thread forks, starting it could fail with "Text file busy".
    fn install(&self, name: &str, then: &str) {
        let file = self.path("bin").join(name);
        let args = self.path(&format!("{name}.args"));
        let script = format!(
            "#!/bin/sh\nprintf '%s\\n' \"$@\" > '{}'\n{then}\n",
            args.display()
        );
        let wrote = Command::new("/bin/sh")
            .args([
                "-c",
                "printf '%s' \"$1\" > \"$2\" && chmod 755 \"$2\"",
                "sh",
                &script,
            ])
            .arg(&file)
            .status()
            .unwrap();
        assert!(wrote.success());
    }

    fn command(&self, args: &[&str]) -> Command {
        self.command_of(Path::new(EXOGRAPH), args)
    }

    fn command_of(&self, program: &Path, args: &[&str]) -> Command {
        let mut command = Command::new(program);
        command
            .args(args)
            .current_dir(&self.dir)
            .env_clear()
            .env("HOME", self.path("home"))
            .env("USER", "dan")
            .env(
                "PATH",
                format!("{}:/usr/bin:/bin", self.path("bin").display()),
            );
        command
    }

    fn run(&self, args: &[&str]) -> Output {
        self.command(args).output().unwrap()
    }
}

impl Drop for Sandbox {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn text(bytes: &[u8]) -> String {
    String::from_utf8_lossy(bytes).into_owned()
}

/// Exercise both layouts on every Cargo run. packaging/test_install.py does the
/// round trip with real databases and the checksum-pinned original release.
#[test]
fn portable_index_coexists_with_the_original() {
    use std::fs;

    fn no_new_sqlite(dir: &Path, legacy: &[PathBuf]) {
        for entry in fs::read_dir(dir).unwrap() {
            let entry = entry.unwrap();
            let path = entry.path();
            if entry.file_type().unwrap().is_dir() {
                no_new_sqlite(&path, legacy);
            } else if !legacy.contains(&path) {
                let name = entry.file_name();
                assert!(!name.to_string_lossy().contains(".sqlite"), "{path:?}");
                assert!(
                    !fs::read(&path).unwrap().starts_with(b"SQLite format 3\0"),
                    "{path:?}"
                );
            }
        }
    }

    let sandbox = Sandbox::new("index");
    let run = |args: &[&str]| {
        let out = sandbox.run(args);
        assert!(out.status.success(), "{out:?}");
        text(&out.stdout)
    };
    run(&["init", "--root", "r", "--no-clients", "--name", "alice"]);
    let index = sandbox.path("r/index");
    if index.exists() {
        no_new_sqlite(&index, &[]);
    }
    let sync = ["sync", "--root", "r", "--no-fetch"];
    run(&sync);
    no_new_sqlite(&index, &[]);
    // demo/setup checks this lease before replacing a demo root.
    assert!(index.join("rattle-v1/sync.lock").is_file());
    for file in ["vault/index", "vault/stamp"] {
        let path = index.join("rattle-v1").join(file);
        assert!(!fs::read(&path).unwrap().is_empty(), "{path:?}");
    }

    let legacy = [
        "catalog-v1.sqlite",
        "events-v1.sqlite",
        "shards/example.test/code-v1.sqlite",
    ];
    fs::create_dir_all(index.join("shards/example.test")).unwrap();
    for file in legacy {
        fs::write(index.join(file), file).unwrap();
    }
    let call =
        |tool: &str, args: &str| run(&["call", "--root", "r", "--as", "person:alice", tool, args]);
    call(
        "note_append",
        r#"{"note":"harbour.md","title":"Harbour","observations":[{
            "category":"fact","text":"The crane is teal.",
            "provenance":"stated","unsourced":"Alice said so"
        }]}"#,
    );
    run(&sync);
    assert!(call("read", r#"{"note":"harbour.md"}"#).contains("The crane is teal."));
    no_new_sqlite(&index, &legacy.map(|file| index.join(file)));
    for file in legacy {
        assert_eq!(fs::read_to_string(index.join(file)).unwrap(), file);
    }
}

/// The `Clients:` line of `init`'s report for the client called `label`.
fn client_line(report: &str, label: &str) -> String {
    let start = format!("  {label:<15} ");
    match report.lines().find(|line| line.starts_with(&start)) {
        Some(line) => line[start.len()..].to_string(),
        None => panic!("no line for {label} in:\n{report}"),
    }
}

#[test]
fn init_registers_claude_code_and_codex_with_their_own_commands() {
    let sandbox = Sandbox::new("init");
    sandbox.install("claude", "echo Added");
    sandbox.install("codex", CODEX);
    let ran = sandbox.run(&["init", "--root", "r"]);
    let report = text(&ran.stdout);
    assert_eq!(ran.status.code(), Some(0), "{report}{}", text(&ran.stderr));
    assert_eq!(
        client_line(&report, "Claude Code"),
        "registered (user scope)"
    );
    assert_eq!(
        client_line(&report, "Codex"),
        "registered (~/.codex/config.toml)"
    );
    assert_eq!(client_line(&report, "Cursor"), "not installed");

    let launch = |agent: &str| {
        format!(
            "{EXOGRAPH}\nserve\n--root\n{}\n--as\nagent:{agent}\n--for\nperson:dan\n",
            sandbox.path("r").display()
        )
    };
    let claude = std::fs::read_to_string(sandbox.path("claude.args")).unwrap();
    assert_eq!(
        claude,
        format!(
            "mcp\nadd\n--scope\nuser\nexograph\n--\n{}",
            launch("claude-code")
        )
    );
    let codex = std::fs::read_to_string(sandbox.path("codex.args")).unwrap();
    assert_eq!(
        codex,
        format!("mcp\nadd\nexograph\n--\n{}", launch("codex"))
    );
}

/// What Codex 0.179.0 does, with its entry in `~/entry.json`: `get` prints it or says
/// there is none, and `add` replaces it without asking.
const CODEX: &str = r#"
case "$2" in
  get) cat "$HOME/entry.json" 2>/dev/null || { echo "Error: No MCP server named 'exograph' found." >&2; exit 1; } ;;
  add) shift 4; command=$1; shift; args=$(printf ',"%s"' "$@")
       printf '{"enabled": true, "transport": {"command": "%s", "args": [%s]}}\n' "$command" "${args#,}" > "$HOME/entry.json" ;;
esac"#;

#[test]
fn init_leaves_another_server_and_knows_its_own() {
    let sandbox = Sandbox::new("init-again");
    sandbox.install("codex", CODEX);
    let old = "{\"enabled\": true, \"transport\": {\"command\": \"/old\", \"args\": [\"serve\"], \"env\": {\"A\": \"secret\"}}}\n";
    std::fs::write(sandbox.path("home/entry.json"), old).unwrap();
    // Claude Code's own `mcp add` refuses a name that is taken.
    sandbox.install(
        "claude",
        "echo 'MCP server exograph already exists in user config' >&2; exit 1",
    );
    std::fs::write(
        sandbox.path("home/.claude.json"),
        "{\"mcpServers\": {\"exograph\": {\"command\": \"/old\", \"args\": [\"serve\"]}}}",
    )
    .unwrap();

    // A root with a repository, which only the first `init` can be given.
    let ran = sandbox.run(&[
        "init",
        "--root",
        "r",
        "--repo",
        "https://example.com/a/b.git",
    ]);
    let report = text(&ran.stdout);
    assert_eq!(ran.status.code(), Some(0), "{report}{}", text(&ran.stderr));
    let other = |label: &str, at: &str, remove: &str| {
        format!(
            "  {label:<15} already has a server named exograph, left as it is ({at})\n      It runs: /old serve\n      To replace it, run `{remove}`, then run `exograph init` again with the same --root and --name, without --repo or --org.\n"
        )
    };
    assert!(
        report.contains(&other(
            "Claude Code",
            "user scope",
            "claude mcp remove --scope user exograph"
        )),
        "{report}"
    );
    assert!(
        report.contains(&other(
            "Codex",
            "~/.codex/config.toml",
            "codex mcp remove exograph"
        )),
        "{report}"
    );
    assert!(!report.contains("secret"), "{report}");
    assert_eq!(
        std::fs::read_to_string(sandbox.path("home/entry.json")).unwrap(),
        old
    );

    // Taken out as the report says, then registered, then known.
    std::fs::remove_file(sandbox.path("home/entry.json")).unwrap();
    for said in [
        "registered (~/.codex/config.toml)",
        "already registered (~/.codex/config.toml)",
    ] {
        let ran = sandbox.run(&["init", "--root", "r", "--client", "codex"]);
        let report = text(&ran.stdout);
        assert_eq!(ran.status.code(), Some(0), "{report}{}", text(&ran.stderr));
        assert_eq!(client_line(&report, "Codex"), said);
    }
}

/// The program's own path reaches the client's command byte for byte.
#[cfg(target_os = "linux")]
#[test]
fn init_registers_a_path_that_is_not_utf8() {
    use std::os::unix::ffi::OsStrExt;
    let sandbox = Sandbox::new("init-bytes");
    sandbox.install("claude", "echo Added");
    let exe = sandbox.dir.join(std::ffi::OsStr::from_bytes(b"caf\xe9"));
    // Another process copies it, as in `install`.
    assert!(
        Command::new("/bin/cp")
            .arg(EXOGRAPH)
            .arg(&exe)
            .status()
            .unwrap()
            .success()
    );
    let ran = sandbox
        .command_of(&exe, &["init", "--root", "r"])
        .output()
        .unwrap();
    assert_eq!(
        ran.status.code(),
        Some(0),
        "{}{}",
        text(&ran.stdout),
        text(&ran.stderr)
    );
    let args = std::fs::read(sandbox.path("claude.args")).unwrap();
    let line = args.split(|b| *b == b'\n').nth(6).unwrap();
    assert_eq!(line, exe.as_os_str().as_bytes());
}

#[test]
fn init_says_why_a_client_could_not_be_registered() {
    let sandbox = Sandbox::new("init-fails");
    sandbox.install("claude", "echo 'no such scope' >&2; exit 2");
    std::fs::write(sandbox.path("bin").join("codex"), "not a program").unwrap();
    let ran = sandbox.run(&["init", "--root", "r"]);
    let report = text(&ran.stdout);
    assert_eq!(ran.status.code(), Some(1), "{report}{}", text(&ran.stderr));
    assert_eq!(
        client_line(&report, "Claude Code"),
        "not registered: `claude mcp add` failed: no such scope"
    );
    assert_eq!(
        client_line(&report, "Codex"),
        format!(
            "not registered: could not run {}: Permission denied (os error 13)",
            sandbox.path("bin/codex").display()
        )
    );
    let by_hand = format!(
        "      To add it by hand, have it run: {EXOGRAPH} serve --root {} --as agent:codex --for person:dan",
        sandbox.path("r").display()
    );
    assert!(report.lines().any(|line| line == by_hand), "{report}");
}

/// The value of `"key": "..."` in JSON the program printed.
fn member(json: &str, key: &str) -> String {
    let start = format!("\"{key}\": \"");
    let at = json
        .find(&start)
        .unwrap_or_else(|| panic!("no {key} in {json}"))
        + start.len();
    json[at..].split('"').next().unwrap().to_string()
}

const INITIALIZE: &str = r#"{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"t","version":"1"}}}"#;

/// A running `serve --http` or `ui` on the root `r`, and its standard error.
struct Server {
    child: Child,
    addr: String,
    token: String,
    lines: Receiver<String>,
    said: Vec<String>,
}

impl Server {
    fn start(sandbox: &Sandbox) -> Server {
        init(sandbox);
        Server::start_on(sandbox, false)
    }

    /// On the root `r` that is there, committing every `seconds`.
    fn start_committing(sandbox: &Sandbox, seconds: u32) -> Server {
        let mut config = std::fs::read_to_string(sandbox.path("r/exograph.toml")).unwrap();
        config.push_str(&format!("\n[hosted]\ncommit_seconds = {seconds}\n"));
        std::fs::write(sandbox.path("r/exograph.toml"), config).unwrap();
        Server::start_on(sandbox, false)
    }

    fn start_on(sandbox: &Sandbox, ui: bool) -> Server {
        let issued = sandbox.run(&["credential", "issue", "--root", "r", "--as", "person:dan"]);
        assert!(issued.status.success(), "{}", text(&issued.stderr));
        let token = member(&text(&issued.stdout), "token");
        let addr = format!("{}:0", std::net::Ipv4Addr::LOCALHOST);
        let mut command = sandbox.command(&["serve", "--root", "r", "--http", &addr]);
        if ui {
            command.arg("--ui");
        }
        let mut server = Self::spawn(command);
        server.token = token;
        let serving = server.wait_for(" over HTTP at http://");
        let (_, at) = serving.split_once(" over HTTP at http://").unwrap();
        server.addr = at.trim_end_matches("/mcp").to_string();
        server
    }

    fn local(sandbox: &Sandbox, open: bool) -> Server {
        init(sandbox);
        // The login is dan. Only an explicit --as should select alice.
        let config = sandbox.path("r/exograph.toml");
        let mut file = std::fs::OpenOptions::new()
            .append(true)
            .open(config)
            .unwrap();
        writeln!(file, "\n[people.alice]").unwrap();
        drop(file);
        let mut command =
            sandbox.command(&["ui", "--root", "r", "--as", "person:alice", "--port=0"]);
        if open {
            command.arg("--open");
        }
        // Only a test opener may run. A missing one exercises the printed fallback.
        command
            .env("PATH", sandbox.path("bin"))
            .env("TMPDIR", &sandbox.dir);
        let mut server = Self::spawn(command);
        let marker = "open this link to use the UI: http://";
        let line = server.wait_for(marker);
        // Keep the tab token out of later diagnostic messages.
        server.said.retain(|line| !line.contains(marker));
        let (addr, token) = line
            .split_once(marker)
            .unwrap()
            .1
            .split_once("/#token=")
            .unwrap();
        assert!(
            addr.parse::<std::net::SocketAddr>()
                .unwrap()
                .ip()
                .is_loopback()
        );
        assert!(token.starts_with("exgui_") && token.len() == 70);
        server.addr = addr.to_string();
        server.token = token.to_string();
        server
    }

    fn spawn(mut command: Command) -> Server {
        let mut child = command
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        let err = BufReader::new(child.stderr.take().unwrap());
        let (tell, lines) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            for line in err.lines().map_while(Result::ok) {
                let _ = tell.send(line);
            }
        });
        Server {
            child,
            addr: String::new(),
            token: String::new(),
            lines,
            said: Vec::new(),
        }
    }

    fn session(&self) -> String {
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(PATIENCE)).unwrap();
        write!(
            stream,
            "GET /api/session HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nAuthorization: Bearer {}\r\n\r\n",
            self.addr, self.token
        ).unwrap();
        read_all(stream)
    }

    /// The first line on standard error, from now on or before, that holds `part`.
    fn wait_for(&mut self, part: &str) -> String {
        if let Some(line) = self.said.iter().find(|line| line.contains(part)) {
            return line.clone();
        }
        let deadline = Instant::now() + PATIENCE;
        loop {
            match self
                .lines
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
            {
                Ok(line) => {
                    self.said.push(line.clone());
                    if line.contains(part) {
                        return line;
                    }
                }
                Err(_) => panic!("the server never said {part:?}: {:?}", self.said),
            }
        }
    }

    fn signal(&self, name: &str) {
        let sent = Command::new("kill")
            .args(["-s", name, &self.child.id().to_string()])
            .status()
            .unwrap();
        assert!(sent.success());
    }

    /// Sends one JSON-RPC message; the connection, to read the answer from.
    fn send(&self, session: Option<&str>, message: &str) -> TcpStream {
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
        stream
    }

    fn open_session(&self) -> String {
        let answer = read_all(self.send(None, INITIALIZE));
        for line in answer.lines() {
            if let Some((name, value)) = line.split_once(':')
                && name.eq_ignore_ascii_case("mcp-session-id")
            {
                return value.trim().to_string();
            }
        }
        panic!("no session in {answer}");
    }

    /// Waits for the process to end; its exit code and all it said.
    fn ended(mut self) -> (Option<i32>, Vec<String>) {
        let deadline = Instant::now() + PATIENCE;
        let status = loop {
            if let Some(status) = self.child.try_wait().unwrap() {
                break status;
            }
            assert!(
                Instant::now() < deadline,
                "the server did not stop: {:?}",
                self.said
            );
            std::thread::sleep(Duration::from_millis(20));
        };
        while let Ok(line) = self.lines.recv_timeout(PATIENCE) {
            self.said.push(line);
        }
        (status.code(), std::mem::take(&mut self.said))
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn read_all(mut stream: TcpStream) -> String {
    let mut bytes = Vec::new();
    stream.read_to_end(&mut bytes).unwrap();
    text(&bytes)
}

fn append(id: u32, note: &str) -> String {
    format!(
        r#"{{"jsonrpc":"2.0","id":{id},"method":"tools/call","params":{{"name":"note_append","arguments":{{"note":"{note}","title":"{note}","observations":[{{"category":"fact","text":"Written at a stop","provenance":"stated","unsourced":"the test"}}]}}}}}}"#
    )
}

fn write_lock(root: &Path) -> std::fs::File {
    let lock = std::fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .open(root.join(".lock"))
        .unwrap();
    lock.lock().unwrap();
    lock
}

#[test]
fn hosted_ui_is_opt_in_alongside_mcp_and_stops_on_signals() {
    for (ui, signal) in [(false, "INT"), (true, "INT"), (true, "TERM")] {
        let sandbox = Sandbox::new(&format!("hosted-ui-{ui}-{signal}"));
        init(&sandbox);
        let server = Server::start_on(&sandbox, ui);
        let session = server.session();
        if ui {
            assert!(session.starts_with("HTTP/1.1 200 "));
            assert!(session.contains(r#""actor":"person:dan""#));
        } else {
            assert!(session.starts_with("HTTP/1.1 404 "));
        }
        assert!(!server.open_session().is_empty());
        server.signal(signal);
        let (code, said) = server.ended();
        assert_eq!(code, Some(0));
        assert!(said.contains(&format!("exograph: SIG{signal}: stopping")));
    }
}

fn has_redirect(sandbox: &Sandbox) -> bool {
    std::fs::read_dir(&sandbox.dir).unwrap().any(|entry| {
        entry
            .unwrap()
            .file_name()
            .to_string_lossy()
            .starts_with("exograph-ui-")
    })
}

#[test]
fn local_ui_only_opens_the_browser_when_asked() {
    let sandbox = Sandbox::new("no-open");
    sandbox.install(OPENER, "exit 0");
    let server = Server::local(&sandbox, false);
    assert!(server.session().starts_with("HTTP/1.1 200 "));
    assert!(!has_redirect(&sandbox));
    assert!(!sandbox.path(&format!("{OPENER}.args")).exists());
    server.signal("TERM");
    assert_eq!(server.ended().0, Some(0));
}

#[test]
fn local_ui_keeps_the_printed_link_usable_if_the_browser_cannot_start() {
    for installed in [false, true] {
        let sandbox = Sandbox::new(&format!("failed-opener-{installed}"));
        if installed {
            // This exit must fall within the opener's five-second startup window.
            sandbox.install(OPENER, "exit 1");
        }
        let mut server = Server::local(&sandbox, true);
        server.wait_for("open the link above");
        assert_eq!(sandbox.path(&format!("{OPENER}.args")).exists(), installed);
        let session = server.session();
        assert!(session.starts_with("HTTP/1.1 200 "));
        assert!(session.contains(r#""actor":"person:alice""#));
        assert!(!has_redirect(&sandbox));
        server.signal("TERM");
        let (code, said) = server.ended();
        assert_eq!(code, Some(0));
        assert!(
            said.iter()
                .any(|line| line == "exograph: SIGTERM: stopping")
        );
    }
}

#[test]
fn local_ui_serves_while_the_opener_runs_and_removes_its_page_at_shutdown() {
    use std::os::unix::fs::PermissionsExt;
    for (signal, finish) in [("INT", "exit 0"), ("TERM", "kill -TERM $$")] {
        let sandbox = Sandbox::new(&format!("opener-{signal}"));
        // Wait for the first HTTP request before exiting. On a failed test the
        // sandbox disappears, so the opener also stops without a release file.
        sandbox.install(OPENER, &format!(
            "echo $$ > opener.pid\nwhile [ -d \"$TMPDIR\" ] && [ ! -f release ]; do /bin/sleep 0.05; done\n{finish}"
        ));
        let server = Server::local(&sandbox, true);
        let pid = sandbox.path("opener.pid");
        assert!(eventually(
            || std::fs::read_to_string(&pid).is_ok_and(|s| s.ends_with('\n'))
        ));
        let pid = std::fs::read_to_string(pid).unwrap();
        let alive = || {
            Command::new("kill")
                .args(["-0", pid.trim()])
                .output()
                .unwrap()
                .status
                .success()
        };
        let line = std::fs::read_to_string(sandbox.path(&format!("{OPENER}.args"))).unwrap();
        assert_eq!(line.lines().count(), 1);
        assert!(!line.contains(&server.token));
        let file = PathBuf::from(line.trim_end());
        assert_eq!(file.parent(), Some(sandbox.dir.as_path()));
        assert_eq!(file.metadata().unwrap().permissions().mode() & 0o777, 0o600);
        let page = std::fs::read_to_string(&file).unwrap();
        assert!(page.contains(&format!("http://{}/#token={}", server.addr, server.token)));
        assert!(server.session().starts_with("HTTP/1.1 200 "));
        assert!(alive());
        std::fs::write(sandbox.path("release"), "").unwrap();
        assert!(eventually(|| !alive()), "the opener was not reaped");
        assert!(file.exists());
        server.signal(signal);
        let (code, said) = server.ended();
        assert_eq!(code, Some(0));
        assert!(!said.iter().any(|line| line.contains("open the link above")));
        assert!(!file.exists());
    }
}

#[test]
fn a_signal_stops_an_idle_http_server_with_exit_code_0() {
    for name in ["TERM", "INT"] {
        let sandbox = Sandbox::new(&format!("idle-{name}"));
        let server = Server::start(&sandbox);
        server.signal(name);
        let (code, said) = server.ended();
        assert_eq!(code, Some(0), "SIG{name}: {said:?}");
        assert!(
            said.contains(&format!("exograph: SIG{name}: stopping")),
            "{said:?}"
        );
    }
}

/// The call in flight at the signal waits for the root's write lock, which the test
/// holds. The server waits for it, takes a second signal calmly, and exits once the call
/// is made and answered.
#[test]
fn a_signal_waits_for_the_call_in_flight() {
    let sandbox = Sandbox::new("in-flight");
    let mut server = Server::start(&sandbox);
    let session = server.open_session();
    let held = write_lock(&sandbox.path("r"));
    let mut call = server.send(Some(&session), &append(2, "last.md"));
    // The stream's head: the server has the call.
    let mut first = [0u8; 15];
    call.read_exact(&mut first).unwrap();
    assert_eq!(&first, b"HTTP/1.1 200 OK");

    server.signal("TERM");
    server.wait_for("exograph: waiting up to 35 seconds for 1 running tool call(s) to finish");
    server.signal("INT");
    std::thread::sleep(Duration::from_millis(300));
    assert_eq!(
        server.child.try_wait().unwrap(),
        None,
        "the server left a call behind"
    );

    drop(held);
    let answer = read_all(call);
    assert!(answer.contains("\"isError\":false"), "{answer}");
    let (code, said) = server.ended();
    assert_eq!(code, Some(0), "{said:?}");
    assert_eq!(
        said.iter()
            .filter(|line| line.ends_with(": stopping"))
            .count(),
        1,
        "{said:?}"
    );
    let vault = sandbox.path("r/vaults/person/dan");
    assert!(
        std::fs::read_to_string(vault.join("last.md"))
            .unwrap()
            .contains("Written at a stop")
    );
}

/// A stopping server still answers a new connection, with `503`, where the reference has
/// closed its listener by then.
#[test]
fn a_stopping_server_refuses_new_requests() {
    let sandbox = Sandbox::new("late");
    let mut server = Server::start(&sandbox);
    let session = server.open_session();
    let held = write_lock(&sandbox.path("r"));
    let mut call = server.send(Some(&session), &append(2, "last.md"));
    call.read_exact(&mut [0u8; 15]).unwrap();
    server.signal("TERM");
    server.wait_for("exograph: waiting up to 35 seconds for 1 running tool call(s) to finish");
    let refused = read_all(server.send(Some(&session), &append(3, "late.md")));
    assert!(refused.starts_with("HTTP/1.1 503 "), "{refused}");
    assert!(refused.ends_with("the server is stopping"), "{refused}");
    drop(held);
    assert_eq!(server.ended().0, Some(0));
    assert!(!sandbox.path("r/vaults/person/dan").join("late.md").exists());
}

/// `serve` over stdio on the root `r`, past its `initialize`, and what it says on
/// standard error after the line that it serves.
fn serve_stdio(
    sandbox: &Sandbox,
) -> (
    Child,
    BufReader<std::process::ChildStdout>,
    BufReader<std::process::ChildStderr>,
) {
    let mut child = sandbox
        .command(&["serve", "--root", "r", "--as", "person:dan"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let mut err = BufReader::new(child.stderr.take().unwrap());
    let mut out = BufReader::new(child.stdout.take().unwrap());
    let mut line = String::new();
    err.read_line(&mut line).unwrap();
    assert!(line.starts_with("exograph: serving "), "{line}");
    writeln!(child.stdin.as_ref().unwrap(), "{INITIALIZE}").unwrap();
    line.clear();
    out.read_line(&mut line).unwrap();
    assert!(line.contains("protocolVersion"), "{line}");
    (child, out, err)
}

#[test]
fn a_signal_stops_an_idle_stdio_server_with_exit_code_0() {
    let sandbox = Sandbox::new("stdio");
    init(&sandbox);
    for name in ["TERM", "INT"] {
        let (mut child, _out, mut err) = serve_stdio(&sandbox);
        // `wait` would close the server's standard input, which must stay open.
        let input = child.stdin.take();
        assert!(
            Command::new("kill")
                .args(["-s", name, &child.id().to_string()])
                .status()
                .unwrap()
                .success()
        );
        assert_eq!(child.wait().unwrap().code(), Some(0), "SIG{name}");
        drop(input);
        let mut said = String::new();
        err.read_to_string(&mut said).unwrap();
        assert_eq!(said, format!("exograph: SIG{name}: stopping\n"));
    }
}

/// Until the server waits for the root's write lock: once it has opened its file.
fn wait_for_lock_waiter(child: &Child) {
    let files = PathBuf::from(format!("/proc/{}/fd", child.id()));
    if files.exists() {
        let waits = || {
            let mut open = std::fs::read_dir(&files)
                .unwrap()
                .filter_map(|file| std::fs::read_link(file.ok()?.path()).ok());
            open.any(|file| file.ends_with("r/.lock"))
        };
        assert!(eventually(waits), "the write never began");
    } else {
        std::thread::sleep(Duration::from_secs(1));
    }
}

/// Reads what the server says until it waits for the call that runs, which it says once
/// it has begun to stop.
fn wait_for_stop(err: &mut BufReader<std::process::ChildStderr>) {
    let mut said = String::new();
    while !said.contains("waiting up to 35 seconds for 1 running tool call(s) to finish") {
        assert_ne!(err.read_line(&mut said).unwrap(), 0, "{said}");
    }
}

/// A second call read in one piece with the first does not run after the signal: it is
/// answered `refused`.
#[test]
fn a_signal_refuses_the_call_a_stdio_server_has_read_and_not_begun() {
    let sandbox = Sandbox::new("stdio-both");
    init(&sandbox);
    let (mut child, mut out, mut err) = serve_stdio(&sandbox);
    let lock = write_lock(&sandbox.path("r"));
    let both = format!("{}\n{}\n", append(2, "first.md"), append(3, "second.md"));
    child
        .stdin
        .as_ref()
        .unwrap()
        .write_all(both.as_bytes())
        .unwrap();
    wait_for_lock_waiter(&child);
    assert!(
        Command::new("kill")
            .args(["-s", "TERM", &child.id().to_string()])
            .status()
            .unwrap()
            .success()
    );
    wait_for_stop(&mut err);
    drop(lock);
    let input = child.stdin.take();
    let mut answers = String::new();
    out.read_to_string(&mut answers).unwrap();
    assert_eq!(child.wait().unwrap().code(), Some(0));
    drop(input);
    let second = answers
        .lines()
        .find(|line| line.contains(r#""id":3,"#))
        .unwrap_or_else(|| panic!("{answers}"));
    assert!(
        second.contains(
            r#""code":"refused","message":"the call was cancelled before it ran; nothing was done""#
        ),
        "{second}"
    );
    assert!(sandbox.path("r/vaults/person/dan/first.md").exists());
    assert!(!sandbox.path("r/vaults/person/dan/second.md").exists());
}

/// A client that is gone does not make the stop a failure.
#[test]
fn a_signal_stops_a_stdio_server_whose_client_is_gone() {
    let sandbox = Sandbox::new("stdio-gone");
    init(&sandbox);
    let (mut child, out, mut err) = serve_stdio(&sandbox);
    let lock = write_lock(&sandbox.path("r"));
    writeln!(child.stdin.as_ref().unwrap(), "{}", append(2, "first.md")).unwrap();
    wait_for_lock_waiter(&child);
    drop(out);
    assert!(
        Command::new("kill")
            .args(["-s", "TERM", &child.id().to_string()])
            .status()
            .unwrap()
            .success()
    );
    wait_for_stop(&mut err);
    drop(lock);
    let input = child.stdin.take();
    assert_eq!(child.wait().unwrap().code(), Some(0));
    drop(input);
    assert!(sandbox.path("r/vaults/person/dan/first.md").exists());
}

#[test]
fn a_signal_waits_for_the_write_of_a_stdio_server() {
    let sandbox = Sandbox::new("stdio-write");
    init(&sandbox);
    let (mut child, _out, mut err) = serve_stdio(&sandbox);
    let lock = write_lock(&sandbox.path("r"));
    writeln!(child.stdin.as_ref().unwrap(), "{}", append(2, "late.md")).unwrap();
    wait_for_lock_waiter(&child);
    // One sent behind it does not run any more.
    writeln!(child.stdin.as_ref().unwrap(), "{}", append(3, "later.md")).unwrap();
    std::thread::sleep(Duration::from_millis(200));
    assert!(
        Command::new("kill")
            .args(["-s", "TERM", &child.id().to_string()])
            .status()
            .unwrap()
            .success()
    );
    wait_for_stop(&mut err);
    assert!(child.try_wait().unwrap().is_none());
    drop(lock);
    let input = child.stdin.take();
    assert_eq!(child.wait().unwrap().code(), Some(0));
    drop(input);
    assert!(sandbox.path("r/vaults/person/dan/late.md").exists());
    assert!(!sandbox.path("r/vaults/person/dan/later.md").exists());
}

fn init(sandbox: &Sandbox) {
    let made = sandbox.run(&["init", "--root", "r", "--no-clients"]);
    assert!(made.status.success(), "{}", text(&made.stderr));
}

/// git in the vault of `person:dan`, as a person at a terminal runs it.
fn git(sandbox: &Sandbox, args: &[&str]) -> String {
    let ran = Command::new("git")
        .arg("-C")
        .arg(sandbox.path("r/vaults/person/dan"))
        .args(args)
        .output()
        .unwrap();
    assert!(ran.status.success(), "git {args:?}: {}", text(&ran.stderr));
    text(&ran.stdout)
}

/// The ids of every entry of the vault's write log, sorted.
fn logged_ids(sandbox: &Sandbox) -> Vec<String> {
    let mut ids = Vec::new();
    for month in std::fs::read_dir(sandbox.path("r/vaults/person/dan/.exograph/writes")).unwrap() {
        for file in std::fs::read_dir(month.unwrap().path()).unwrap() {
            for line in std::fs::read_to_string(file.unwrap().path())
                .unwrap()
                .lines()
            {
                if let Some(at) = line.find("\"id\":\"") {
                    ids.push(line[at + 6..].split('"').next().unwrap().to_string());
                }
            }
        }
    }
    ids.sort();
    ids
}

/// The write ids the vault's commits name, sorted.
fn committed_ids(sandbox: &Sandbox) -> Vec<String> {
    let mut ids = Vec::new();
    for line in git(sandbox, &["log", "--all", "--format=%B"]).lines() {
        if let Some(id) = line.strip_prefix("Exograph-Write: ") {
            ids.push(id.to_string());
        }
    }
    ids.sort();
    ids
}

/// Waits until `done`; false when it never is.
fn eventually(mut done: impl FnMut() -> bool) -> bool {
    let deadline = Instant::now() + PATIENCE;
    while !done() {
        if Instant::now() > deadline {
            return false;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    true
}

const LOCAL_WRITE: &str = r#"{"note":"local.md","title":"Local","observations":[{"category":"fact","text":"Written locally","provenance":"stated","unsourced":"the test"}]}"#;

#[test]
fn hosted_writes_are_committed_to_the_vault_with_their_ids() {
    let sandbox = Sandbox::new("commits");
    init(&sandbox);
    // A write made locally, before the server starts, is committed at its first tick.
    let local = sandbox.run(&[
        "call",
        "--root",
        "r",
        "--as",
        "person:dan",
        "note_append",
        LOCAL_WRITE,
    ]);
    assert!(
        local.status.success(),
        "{}{}",
        text(&local.stdout),
        text(&local.stderr)
    );
    assert_eq!(
        git(&sandbox, &["rev-list", "--all"]),
        "",
        "local mode commits nothing"
    );

    let mut server = Server::start_committing(&sandbox, 1);
    server.wait_for("exograph: committed 1 write to vault person/dan");
    let session = server.open_session();
    for (id, note) in [(2, "hosted.md"), (3, "second.md")] {
        let answer = read_all(server.send(Some(&session), &append(id, note)));
        assert!(answer.contains("\"isError\":false"), "{answer}");
    }
    let all = logged_ids(&sandbox);
    assert_eq!(all.len(), 3);
    assert!(
        eventually(|| committed_ids(&sandbox) == all),
        "{:?}",
        committed_ids(&sandbox)
    );
    assert_eq!(git(&sandbox, &["status", "--porcelain"]), "");
    assert_eq!(
        git(&sandbox, &["log", "-1", "--format=%an <%ae>"]).trim(),
        "exograph <exograph@localhost>"
    );
    let tracked = git(&sandbox, &["ls-files"]);
    assert!(
        tracked.contains("hosted.md\n") && tracked.contains(".exograph/authors/"),
        "{tracked}"
    );
}

/// A write to a shared vault leaves a read line in the log of a private vault whose note
/// the session was served (contract 5.2), and that vault is committed too.
#[test]
fn a_write_also_commits_the_vaults_it_leaves_read_lines_in() {
    let sandbox = Sandbox::new("commits-read-lines");
    init(&sandbox);
    let config = std::fs::read_to_string(sandbox.path("r/exograph.toml")).unwrap();
    std::fs::write(
        sandbox.path("r/exograph.toml"),
        format!("{config}\n[people.blake]\n"),
    )
    .unwrap();
    let local = sandbox.run(&[
        "call",
        "--root",
        "r",
        "--as",
        "person:dan",
        "note_append",
        LOCAL_WRITE,
    ]);
    assert!(
        local.status.success(),
        "{}{}",
        text(&local.stdout),
        text(&local.stderr)
    );

    let mut server = Server::start_committing(&sandbox, 1);
    server.wait_for("exograph: committed 1 write to vault person/dan");
    let committed = || git(&sandbox, &["ls-tree", "-r", "--name-only", "HEAD"]);
    let before = committed();
    let session = server.open_session();
    let read = r#"{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"read","arguments":{"note":"local.md","vault":"person/dan"}}}"#;
    let answer = read_all(server.send(Some(&session), read));
    assert!(answer.contains("\"isError\":false"), "{answer}");
    let shared = append(3, "shared.md").replace("\"note\":", "\"vault\":\"org\",\"note\":");
    let answer = read_all(server.send(Some(&session), &shared));
    assert!(answer.contains("\"isError\":false"), "{answer}");
    server.wait_for("exograph: committed 1 write to vault org");
    assert!(
        eventually(|| committed() != before),
        "no read line was committed"
    );
    assert!(committed().contains(".exograph/writes/"), "{}", committed());
    assert!(eventually(
        || git(&sandbox, &["status", "--porcelain"]).is_empty()
    ));
}

#[test]
fn a_signal_stops_the_hosted_server_after_one_last_commit() {
    for name in ["TERM", "INT"] {
        let sandbox = Sandbox::new(&format!("last-commit-{name}"));
        init(&sandbox);
        let server = Server::start_committing(&sandbox, 3600);
        let session = server.open_session();
        let answer = read_all(server.send(Some(&session), &append(2, "last.md")));
        assert!(answer.contains("\"isError\":false"), "{answer}");
        server.signal(name);
        let (code, said) = server.ended();
        assert_eq!(code, Some(0), "SIG{name}: {said:?}");
        // The process has exited: whatever it committed is there now.
        assert_eq!(
            committed_ids(&sandbox),
            logged_ids(&sandbox),
            "SIG{name}: {said:?}"
        );
        assert_eq!(git(&sandbox, &["status", "--porcelain"]), "", "SIG{name}");
    }
}

/// SIGTERM while a write waits for the root's lock and a second of the same session waits
/// its turn behind it: both are made and committed before the process exits.
#[test]
fn a_write_waiting_its_turn_at_a_signal_is_made_and_committed_before_the_exit() {
    let sandbox = Sandbox::new("waiting");
    init(&sandbox);
    let mut server = Server::start_committing(&sandbox, 3600);
    let session = server.open_session();
    let held = write_lock(&sandbox.path("r"));
    let mut calls = Vec::new();
    for (id, note) in [(2, "first.md"), (3, "second.md")] {
        let mut call = server.send(Some(&session), &append(id, note));
        call.read_exact(&mut [0u8; 15]).unwrap();
        calls.push(call);
    }
    server.signal("TERM");
    server.wait_for("exograph: waiting up to 35 seconds for 2 running tool call(s) to finish");
    std::thread::sleep(Duration::from_millis(300));
    assert_eq!(
        server.child.try_wait().unwrap(),
        None,
        "the server left its writes behind"
    );
    drop(held);
    let (code, said) = server.ended();
    assert_eq!(code, Some(0), "{said:?}");
    for note in ["first.md", "second.md"] {
        assert!(
            sandbox.path("r/vaults/person/dan").join(note).exists(),
            "{note}: {said:?}"
        );
    }
    assert_eq!(logged_ids(&sandbox).len(), 2);
    assert_eq!(committed_ids(&sandbox), logged_ids(&sandbox));
    assert_eq!(git(&sandbox, &["status", "--porcelain"]), "");
}

/// A git lock newer than the server fails every commit: the log says so, `status` counts
/// the failures, and once the lock is gone the writes are committed and the count is over.
#[test]
fn commits_that_fail_are_counted_in_status_until_one_succeeds() {
    let sandbox = Sandbox::new("failing");
    init(&sandbox);
    let mut server = Server::start_committing(&sandbox, 1);
    let session = server.open_session();
    read_all(server.send(Some(&session), &append(2, "a.md")));
    let vault = sandbox.path("r/vaults/person/dan");
    assert!(eventually(|| committed_ids(&sandbox).len() == 1));
    std::fs::write(vault.join(".git/index.lock"), "").unwrap();
    let answer = read_all(server.send(Some(&session), &append(3, "b.md")));
    assert!(answer.contains("\"isError\":false"), "{answer}");
    let line = server.wait_for("exograph: could not commit vault person/dan, will retry: git: git add failed (exit status: 128): ");
    assert!(line.contains("index.lock"), "{line}");
    let status = r#"{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"status","arguments":{}}}"#;
    let answer = read_all(server.send(Some(&session), status));
    assert!(answer.contains("\"failed_commits\":"), "{answer}");
    std::fs::remove_file(vault.join(".git/index.lock")).unwrap();
    assert!(eventually(
        || committed_ids(&sandbox) == logged_ids(&sandbox)
    ));
    assert!(eventually(|| !read_all(
        server.send(Some(&session), status)
    )
    .contains("failed_commits")));
}

/// A lock that a git left before the server started is removed at the start.
#[test]
fn a_git_lock_older_than_the_server_is_removed() {
    let sandbox = Sandbox::new("stale");
    init(&sandbox);
    let local = sandbox.run(&[
        "call",
        "--root",
        "r",
        "--as",
        "person:dan",
        "note_append",
        LOCAL_WRITE,
    ]);
    assert!(local.status.success(), "{}", text(&local.stderr));
    let lock = sandbox.path("r/vaults/person/dan/.git/index.lock");
    std::fs::write(&lock, "").unwrap();
    std::thread::sleep(Duration::from_millis(50));
    let mut server = Server::start_committing(&sandbox, 1);
    server.wait_for("exograph: removed .git/index.lock of vault person/dan: it is older than this server, so the git that left it is gone");
    server.wait_for("exograph: committed 1 write to vault person/dan");
    assert!(!lock.exists());
}

/// While a write waits for the root's lock, its session answers `ping`, gives a cancelled
/// call no answer and never runs it, runs a call whose client hung up, and refuses the
/// call after 32 waiting ones.
#[test]
fn a_session_queues_its_calls_and_answers_while_one_runs() {
    let sandbox = Sandbox::new("queue");
    let server = Server::start(&sandbox);
    let session = server.open_session();
    let lock = write_lock(&sandbox.path("r"));
    let post = |message: &str| server.send(Some(&session), message);
    let first = post(&append(1, "first.md"));
    // Its stream has opened once the first event is here, and its number is 0.
    let mut started = BufReader::new(first);
    let mut line = String::new();
    while line != "id: 0/0\n" {
        line.clear();
        assert_ne!(started.read_line(&mut line).unwrap(), 0);
    }
    let ping = read_all(post(r#"{"jsonrpc":"2.0","id":2,"method":"ping"}"#));
    assert!(
        ping.contains(r#"{"jsonrpc":"2.0","id":2,"result":{}}"#),
        "{ping}"
    );

    let mut waiting = Vec::new();
    for n in 0..32 {
        let mut stream = BufReader::new(post(&append(10 + n, &format!("n{n}.md"))));
        while !line.starts_with(&format!("id: 0/{}", n + 2)) {
            line.clear();
            assert_ne!(stream.read_line(&mut line).unwrap(), 0);
        }
        waiting.push(stream);
    }
    let over = read_all(post(&append(50, "over.md")));
    assert!(
        over.contains("this session already has 32 tool calls waiting behind the one running"),
        "{over}"
    );
    let cancelled = read_all(post(
        r#"{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":10}}"#,
    ));
    assert!(cancelled.starts_with("HTTP/1.1 202 "), "{cancelled}");
    let mut none = String::new();
    waiting.remove(0).read_to_string(&mut none).unwrap();
    assert!(!none.contains("jsonrpc"), "{none}");
    // The client of `n1.md` hangs up.
    drop(waiting.remove(0));

    drop(lock);
    let mut answer = String::new();
    waiting.pop().unwrap().read_to_string(&mut answer).unwrap();
    assert!(answer.contains(r#"{"jsonrpc":"2.0","id":41,"#), "{answer}");
    let vault = sandbox.path("r/vaults/person/dan");
    assert!(vault.join("first.md").exists() && vault.join("n1.md").exists());
    assert!(!vault.join("n0.md").exists() && !vault.join("over.md").exists());
}
