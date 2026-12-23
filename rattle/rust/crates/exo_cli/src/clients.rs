//! Registering the stdio server with the MCP clients on this machine, for
//! `exograph init`. A port of the reference's `src/mcp/clients.rs`.
//!
//! Each client gets one server named `exograph` that runs
//! `<exograph> serve --root <root> --as agent:<client> --for person:<person>`. Claude
//! Desktop and Cursor keep their servers in a JSON file, and the entry is added to it
//! ([`add_server`], a function from the old text to the new): every other key and value
//! is kept, in its order. Claude Code and Codex are told through their own `mcp add`
//! commands, which means starting another program: that goes through [`Runner`],
//! because Rattle's std has no `process::Command`. A client that already has a server
//! named `exograph` is left as it is.

use std::ffi::{OsStr, OsString};
use std::io::Write;
use std::path::{Path, PathBuf};

use exo_json::{Map, Value};

/// The name each client knows the server by.
pub const SERVER_NAME: &str = "exograph";

/// An MCP client `init` can register the server with.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Client {
    ClaudeCode,
    ClaudeDesktop,
    Cursor,
    Codex,
}

impl Client {
    pub const ALL: [Client; 4] = [Client::ClaudeCode, Client::ClaudeDesktop, Client::Cursor, Client::Codex];

    /// The name on the command line, which is also the client's agent in the config.
    pub fn name(self) -> &'static str {
        match self {
            Client::ClaudeCode => "claude-code",
            Client::ClaudeDesktop => "claude-desktop",
            Client::Cursor => "cursor",
            Client::Codex => "codex",
        }
    }

    /// The client's name for people.
    pub fn label(self) -> &'static str {
        match self {
            Client::ClaudeCode => "Claude Code",
            Client::ClaudeDesktop => "Claude Desktop",
            Client::Cursor => "Cursor",
            Client::Codex => "Codex",
        }
    }

    pub fn parse(name: &str) -> Option<Client> {
        for client in Client::ALL {
            if client.name() == name {
                return Some(client);
            }
        }
        None
    }
}

/// The command line a client runs to start the server.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Launch {
    pub command: PathBuf,
    pub args: Vec<String>,
}

impl Launch {
    /// `<exe> serve --root <root> --as agent:<agent> --for person:<person>`.
    pub fn serve(exe: &Path, root: &Path, agent: &str, person: &str) -> Launch {
        Launch {
            command: exe.to_path_buf(),
            args: vec![
                "serve".to_string(),
                "--root".to_string(),
                root.to_string_lossy().into_owned(),
                "--as".to_string(),
                format!("agent:{agent}"),
                "--for".to_string(),
                format!("person:{person}"),
            ],
        }
    }

    /// The command line as one shell line, each word quoted when it needs to be.
    pub fn shell_line(&self) -> String {
        let mut line = shell_quote(&self.command.to_string_lossy());
        for arg in &self.args {
            line.push(' ');
            line.push_str(&shell_quote(arg));
        }
        line
    }

    /// The entry a JSON config holds: `{"command": ..., "args": [...]}`.
    pub fn json_entry(&self) -> Value {
        let mut args = Vec::with_capacity(self.args.len());
        for arg in &self.args {
            args.push(Value::String(arg.clone()));
        }
        let mut entry = Map::new();
        entry.insert("command", Value::String(self.command.to_string_lossy().into_owned()));
        entry.insert("args", Value::Array(args));
        Value::Object(entry)
    }
}

/// One word as a shell reads it back: itself when it is plain, else in single quotes.
pub fn shell_quote(word: &str) -> String {
    let mut plain = !word.is_empty();
    for c in word.chars() {
        if !(c.is_ascii_alphanumeric() || "-_./:=@%+,".contains(c)) {
            plain = false;
        }
    }
    if plain {
        return word.to_string();
    }
    let mut quoted = String::with_capacity(word.len().saturating_add(2));
    quoted.push('\'');
    quoted.push_str(&word.replace('\'', "'\\''"));
    quoted.push('\'');
    quoted
}

/// Where the clients live: the home directory and the `PATH` to look for their commands
/// in. Tests give their own.
#[derive(Clone, Debug)]
pub struct Env {
    pub home: PathBuf,
    pub path: Option<OsString>,
}

impl Env {
    /// The process's own home directory and `PATH`. `None` without a home directory.
    pub fn from_process() -> Option<Env> {
        let home = match std::env::home_dir() {
            Some(home) => home,
            None => return None,
        };
        if home.as_os_str().is_empty() {
            return None;
        }
        Some(Env { home, path: std::env::var_os("PATH") })
    }

    /// The first file called `name` in a directory of `PATH`.
    pub fn find_command(&self, name: &str) -> Option<PathBuf> {
        match &self.path {
            Some(path) => find_on_path(Some(path.as_os_str()), name),
            None => None,
        }
    }
}

/// The first file called `name` in an absolute directory of `path`.
pub fn find_on_path(path: Option<&OsStr>, name: &str) -> Option<PathBuf> {
    let path = match path {
        Some(path) => path,
        None => return None,
    };
    for dir in std::env::split_paths(path) {
        if !dir.is_absolute() {
            continue;
        }
        let candidate = dir.join(name);
        if candidate.is_file() {
            return Some(candidate);
        }
    }
    None
}

/// The path a client should run `exograph` by. When an `exograph` on `PATH` is this
/// very binary, that path: a package manager's link there survives an upgrade, while
/// the versioned file it points to does not. Otherwise `current` itself.
pub fn stable_exe(current: &Path, path: Option<&OsStr>) -> PathBuf {
    let target = match std::fs::canonicalize(current) {
        Ok(target) => target,
        Err(_) => return current.to_path_buf(),
    };
    let path = match path {
        Some(path) => path,
        None => return current.to_path_buf(),
    };
    for dir in std::env::split_paths(path) {
        if !dir.is_absolute() {
            continue;
        }
        let candidate = dir.join("exograph");
        if let Ok(found) = std::fs::canonicalize(&candidate) {
            if found == target {
                return candidate;
            }
        }
    }
    current.to_path_buf()
}

/// What registering with one client came to.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Outcome {
    /// Added; the text says where.
    Registered(String),
    /// The client already has a server named `exograph`; the text says where.
    AlreadyThere(String),
    /// The client is not installed here.
    NotFound,
    /// It could not be added; the text says why.
    Failed(String),
}

/// What another program said and how it ended.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RunOutput {
    pub success: bool,
    pub stdout: Vec<u8>,
    pub stderr: Vec<u8>,
}

/// Starts another program with no input and waits for it. The reference does this with
/// `std::process::Command`, which Rattle's std does not have; whoever builds a binary
/// on a platform that can start a program gives its own.
pub trait Runner {
    /// Runs `program` with `args`. `Err` says why it could not be started.
    fn run(&mut self, program: &Path, args: &[OsString]) -> Result<RunOutput, String>;
}

/// The runner of a build that cannot start a program: every run fails, and `init`
/// prints the line to run by hand.
#[derive(Clone, Copy, Debug, Default)]
pub struct NoRunner;

/// What [`NoRunner`] answers.
pub const NO_RUNNER: &str = "this build of exograph cannot start another program";

impl Runner for NoRunner {
    fn run(&mut self, _program: &Path, _args: &[OsString]) -> Result<RunOutput, String> {
        Err(NO_RUNNER.to_string())
    }
}

/// Whether `client` is installed here: its command is on `PATH`, or the directory of
/// its JSON config exists.
pub fn installed(client: Client, env: &Env) -> bool {
    match client {
        Client::ClaudeCode => env.find_command("claude").is_some(),
        Client::Codex => env.find_command("codex").is_some(),
        Client::ClaudeDesktop | Client::Cursor => json_config_path(client, &env.home).is_some(),
    }
}

/// Registers `launch` with `client`.
pub fn register<R: Runner>(client: Client, launch: &Launch, env: &Env, runner: &mut R) -> Outcome {
    match client {
        Client::ClaudeCode => register_by_command(
            env,
            runner,
            "claude",
            &["mcp", "add", "--scope", "user", SERVER_NAME, "--"],
            launch,
            "user scope",
        ),
        Client::Codex => {
            register_by_command(env, runner, "codex", &["mcp", "add", SERVER_NAME, "--"], launch, "~/.codex/config.toml")
        }
        Client::ClaudeDesktop | Client::Cursor => match json_config_path(client, &env.home) {
            Some(path) => register_in_json(&path, launch),
            None => Outcome::NotFound,
        },
    }
}

/// The arguments of `<command> mcp add`: `args`, then the launch line word by word.
pub fn command_args(args: &[&str], launch: &Launch) -> Vec<OsString> {
    let mut all = Vec::with_capacity(args.len().saturating_add(launch.args.len()).saturating_add(1));
    for arg in args {
        all.push(OsString::from(*arg));
    }
    all.push(launch.command.clone().into_os_string());
    for arg in &launch.args {
        all.push(OsString::from(arg));
    }
    all
}

/// What a finished `<command> mcp add` means. A client whose command says the server
/// exists already counts as [`Outcome::AlreadyThere`].
pub fn command_outcome(command: &str, output: &RunOutput, where_: &str) -> Outcome {
    if output.success {
        return Outcome::Registered(where_.to_string());
    }
    let mut said = String::from_utf8_lossy(&output.stderr).trim().to_string();
    if said.is_empty() {
        said = String::from_utf8_lossy(&output.stdout).trim().to_string();
    }
    if said.to_lowercase().contains("already exists") {
        Outcome::AlreadyThere(where_.to_string())
    } else {
        Outcome::Failed(format!("`{command} mcp add` failed: {said}"))
    }
}

fn register_by_command<R: Runner>(
    env: &Env,
    runner: &mut R,
    command: &str,
    args: &[&str],
    launch: &Launch,
    where_: &str,
) -> Outcome {
    let program = match env.find_command(command) {
        Some(program) => program,
        None => return Outcome::NotFound,
    };
    match runner.run(&program, &command_args(args, launch)) {
        Err(e) => Outcome::Failed(format!("could not run {}: {e}", program.display())),
        Ok(output) => command_outcome(command, &output, where_),
    }
}

/// The directory and file a client keeps its servers in, for the system called `os`
/// (`std::env::consts::OS`). `None` for a client that has a command instead.
pub fn json_config_place(client: Client, home: &Path, os: &str) -> Option<(PathBuf, &'static str)> {
    match client {
        Client::Cursor => Some((home.join(".cursor"), "mcp.json")),
        Client::ClaudeDesktop => {
            if os == "macos" {
                Some((home.join("Library/Application Support/Claude"), "claude_desktop_config.json"))
            } else {
                Some((home.join(".config/Claude"), "claude_desktop_config.json"))
            }
        }
        Client::ClaudeCode | Client::Codex => None,
    }
}

/// The JSON file a client keeps its servers in, when the client is installed: its
/// directory exists.
pub fn json_config_path(client: Client, home: &Path) -> Option<PathBuf> {
    match json_config_place(client, home, std::env::consts::OS) {
        Some((dir, file)) => {
            if dir.is_dir() {
                Some(dir.join(file))
            } else {
                None
            }
        }
        None => None,
    }
}

fn register_in_json(path: &Path, launch: &Launch) -> Outcome {
    let shown = path.display().to_string();
    let text = match std::fs::read_to_string(path) {
        Ok(text) => Some(text),
        Err(e) => {
            if e.kind() == std::io::ErrorKind::NotFound {
                None
            } else {
                return Outcome::Failed(format!("could not read {shown}: {e}"));
            }
        }
    };
    let merged = match add_server(text.as_deref(), launch) {
        Ok(Some(merged)) => merged,
        Ok(None) => return Outcome::AlreadyThere(shown),
        Err(why) => return Outcome::Failed(format!("{shown}: {why}")),
    };
    match write_replacing(path, &merged) {
        Ok(()) => Outcome::Registered(shown),
        Err(e) => Outcome::Failed(format!("could not write {shown}: {e}")),
    }
}

/// Why `text` is not JSON, in the words `serde_json` has for it (`exo_mcp` knows
/// them), so that the message is the reference's; `exo_json`'s own words when
/// `serde_json` would have read the text.
pub fn json_error_text(text: &str, error: &exo_json::Error) -> String {
    match exo_mcp::serde_text::error_text(text.as_bytes()) {
        Some(words) => words,
        None => error.to_string(),
    }
}

/// The text of a client's JSON config with the server added under `mcpServers`, or
/// `None` when a server named `exograph` is there already. No text, or only white space,
/// is an empty config. The keys keep their order and the values their content; the text
/// comes back indented by two spaces.
pub fn add_server(text: Option<&str>, launch: &Launch) -> Result<Option<String>, String> {
    let mut doc = Value::Object(Map::new());
    if let Some(text) = text {
        if !text.trim().is_empty() {
            doc = match exo_json::parse(text) {
                Ok(doc) => doc,
                Err(e) => return Err(format!("not valid JSON: {}", json_error_text(text, &e))),
            };
        }
    }
    let top = match doc.as_object_mut() {
        Some(top) => top,
        None => return Err("the file does not hold a JSON object".to_string()),
    };
    if !top.contains_key("mcpServers") {
        top.insert("mcpServers", Value::Object(Map::new()));
    }
    let servers = match top.get_mut("mcpServers") {
        Some(Value::Object(servers)) => servers,
        _ => return Err("mcpServers is not a JSON object".to_string()),
    };
    if servers.contains_key(SERVER_NAME) {
        return Ok(None);
    }
    servers.insert(SERVER_NAME, launch.json_entry());
    let mut out = exo_json::to_string_pretty(&doc);
    out.push('\n');
    Ok(Some(out))
}

/// Replaces `path` with `text` through a file beside it, so the client never reads half
/// a file. The new file keeps the old one's permissions.
pub fn write_replacing(path: &Path, text: &str) -> std::io::Result<()> {
    let mut tmp = path.as_os_str().to_owned();
    tmp.push(".exograph-tmp");
    let tmp = PathBuf::from(tmp);
    let done = write_beside(&tmp, path, text);
    if done.is_err() {
        let _ = std::fs::remove_file(&tmp);
    }
    done
}

fn write_beside(tmp: &Path, path: &Path, text: &str) -> std::io::Result<()> {
    let mut file = std::fs::File::create(tmp)?;
    file.write_all(text.as_bytes())?;
    if let Ok(old) = std::fs::metadata(path) {
        file.set_permissions(old.permissions())?;
    }
    drop(file);
    std::fs::rename(tmp, path)
}
