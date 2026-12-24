//! Registering the stdio server with the MCP clients on this machine, for
//! `exograph init`. A port of the reference's `src/mcp/clients.rs`.
//!
//! Each client gets one server named `exograph` that runs
//! `<exograph> serve --root <root> --as agent:<client> --for person:<person>`. Claude
//! Desktop and Cursor keep their servers in a JSON file, and the entry is added to it
//! ([`add_server`], a function from the old text to the new): every other key and value
//! is kept, in its order. Claude Code and Codex are told through their own `mcp add`
//! commands, which means starting another program: that goes through [`Runner`],
//! because Rattle's std has no `process::Command`.
//!
//! A client that already has a server named `exograph` is left as it is, and the report
//! says what that server runs ([`existing_outcome`]). `claude mcp add` refuses a name
//! that is taken. `codex mcp add` replaces the entry without asking (seen with 0.179.0),
//! so Codex is asked first.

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
    pub const ALL: [Client; 4] = [
        Client::ClaudeCode,
        Client::ClaudeDesktop,
        Client::Cursor,
        Client::Codex,
    ];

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
        entry.insert(
            "command",
            Value::String(self.command.to_string_lossy().into_owned()),
        );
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
    /// `CLAUDE_CONFIG_DIR`: where Claude Code keeps `.claude.json` when not in `home`.
    pub claude_dir: Option<PathBuf>,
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
        let claude_dir = match std::env::var_os("CLAUDE_CONFIG_DIR") {
            Some(dir) if !dir.is_empty() => Some(PathBuf::from(dir)),
            _ => None,
        };
        Some(Env {
            home,
            path: std::env::var_os("PATH"),
            claude_dir,
        })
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
    /// The client already has this very server; the text says where.
    AlreadyThere(String),
    /// The client has a server named `exograph` that is another one, or that could not
    /// be read, and was left as it is: where, then what it runs and how to replace it.
    Different(String, String),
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

/// Starts the browser without waiting. The argument is a private page path, never
/// the sign-in link. On a spawn error the caller removes it. After a successful
/// spawn the opener may report an early failure and remove the page itself.
/// The server removes any remaining page at shutdown.
pub type BrowserOpener = fn(&Path) -> std::io::Result<()>;

/// Starts another program with no input. The reference does this with
/// `std::process::Command`, which Rattle's std does not have; whoever builds a binary
/// on a platform that can start a program gives its own.
pub trait Runner {
    /// Runs `program` with `args` and waits for it. `Err` says why it could not be started.
    fn run(&mut self, program: &Path, args: &[OsString]) -> Result<RunOutput, String>;

    /// Without an opener, the CLI prints the link and never writes it to disk.
    fn browser_opener(&self) -> Option<BrowserOpener> {
        None
    }

    /// Runs the system's git with `args` in `dir`, or in a directory that is no
    /// repository when there is none, and gives what it printed: the reference's
    /// `run_git` for a command that talks to no remote. `Err` says why it could not be
    /// run, or how it failed, and is printed: it names the command by its first
    /// argument and never by another, which may be a URL with a token in it. Without
    /// it (the default), `exograph repo add` cannot look at a local repository.
    fn git(&mut self, _dir: Option<&Path>, _args: &[&str]) -> Result<Vec<u8>, String> {
        Err(NO_RUNNER.to_string())
    }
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
        Client::ClaudeCode => {
            let args = ["mcp", "add", "--scope", "user", SERVER_NAME, "--"];
            match register_by_command(env, runner, "claude", &args, launch, "user scope") {
                Outcome::AlreadyThere(at) => {
                    existing_outcome(at, claude_entry(env).as_ref(), launch, REMOVE_FROM_CLAUDE)
                }
                outcome => outcome,
            }
        }
        Client::Codex => register_with_codex(env, runner, launch),
        Client::ClaudeDesktop | Client::Cursor => match json_config_path(client, &env.home) {
            Some(path) => register_in_json(&path, launch),
            None => Outcome::NotFound,
        },
    }
}

/// The arguments of `<command> mcp add`: `args`, then the launch line word by word.
pub fn command_args(args: &[&str], launch: &Launch) -> Vec<OsString> {
    let mut all = Vec::with_capacity(
        args.len()
            .saturating_add(launch.args.len())
            .saturating_add(1),
    );
    for arg in args {
        all.push(OsString::from(*arg));
    }
    all.push(launch.command.clone().into_os_string());
    for arg in &launch.args {
        all.push(OsString::from(arg));
    }
    all
}

/// What a command that failed said: its standard error, else its standard output.
fn words_of(output: &RunOutput) -> String {
    let said = String::from_utf8_lossy(&output.stderr).trim().to_string();
    if said.is_empty() {
        return String::from_utf8_lossy(&output.stdout).trim().to_string();
    }
    said
}

/// What a finished `<command> mcp add` means. A client whose command says the server
/// exists already counts as [`Outcome::AlreadyThere`]; [`register`] then looks at what
/// is there.
pub fn command_outcome(command: &str, output: &RunOutput, where_: &str) -> Outcome {
    if output.success {
        return Outcome::Registered(where_.to_string());
    }
    let said = words_of(output);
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

/// How to take the server out of each client, as [`existing_outcome`] says it.
const REMOVE_FROM_CLAUDE: &str = "run `claude mcp remove --scope user exograph`";
const REMOVE_FROM_CODEX: &str = "run `codex mcp remove exograph`";
const REMOVE_FROM_JSON: &str = "remove `exograph` from `mcpServers` in that file";

/// Where Codex keeps its servers, for the report.
const CODEX_CONFIG: &str = "~/.codex/config.toml";

/// Registers with Codex when it has no server of the name. `codex mcp add` would
/// replace one, so an answer that is neither the server nor "there is none" registers
/// nothing.
fn register_with_codex<R: Runner>(env: &Env, runner: &mut R, launch: &Launch) -> Outcome {
    let program = match env.find_command("codex") {
        Some(program) => program,
        None => return Outcome::NotFound,
    };
    let mut args = Vec::with_capacity(4);
    for arg in ["mcp", "get", SERVER_NAME, "--json"] {
        args.push(OsString::from(arg));
    }
    let output = match runner.run(&program, &args) {
        Err(e) => return Outcome::Failed(format!("could not run {}: {e}", program.display())),
        Ok(output) => output,
    };
    if output.success {
        return codex_outcome(&output, launch);
    }
    let said = words_of(&output);
    if !said.to_lowercase().contains("no mcp server named") {
        return Outcome::Failed(format!("`codex mcp get` failed: {said}"));
    }
    match register_by_command(
        env,
        runner,
        "codex",
        &["mcp", "add", SERVER_NAME, "--"],
        launch,
        CODEX_CONFIG,
    ) {
        Outcome::AlreadyThere(at) => existing_outcome(at, None, launch, REMOVE_FROM_CODEX),
        outcome => outcome,
    }
}

/// What the server `codex mcp get exograph --json` printed comes to. One that is turned
/// off is not the server `init` would register.
pub fn codex_outcome(output: &RunOutput, launch: &Launch) -> Outcome {
    let at = CODEX_CONFIG.to_string();
    let doc = match exo_json::parse(&String::from_utf8_lossy(&output.stdout)) {
        Ok(doc) => doc,
        Err(_) => return existing_outcome(at, None, launch, REMOVE_FROM_CODEX),
    };
    let entry = doc.get("transport");
    if let Some(Value::Bool(false)) = doc.get("enabled") {
        let what = format!("It is turned off. {}", entry_text(entry));
        return Outcome::Different(at, other_server(&what, REMOVE_FROM_CODEX));
    }
    existing_outcome(at, entry, launch, REMOVE_FROM_CODEX)
}

/// The server Claude Code has at user scope, where its `mcp add` puts it.
fn claude_entry(env: &Env) -> Option<Value> {
    let dir = match &env.claude_dir {
        Some(dir) => dir,
        None => &env.home,
    };
    match std::fs::read_to_string(dir.join(".claude.json")) {
        Ok(text) => server_entry(&text),
        Err(_) => None,
    }
}

/// `mcpServers.exograph` of a client's JSON config.
pub fn server_entry(text: &str) -> Option<Value> {
    let doc = match exo_json::parse(text) {
        Ok(doc) => doc,
        Err(_) => return None,
    };
    match doc.get("mcpServers") {
        Some(servers) => servers.get(SERVER_NAME).cloned(),
        None => None,
    }
}

/// The command line of an entry: its `command` and `args`.
fn entry_launch(entry: &Value) -> Option<Launch> {
    let command = match entry.get("command") {
        Some(Value::String(command)) => PathBuf::from(command),
        _ => return None,
    };
    let mut args = Vec::new();
    match entry.get("args") {
        None => {}
        Some(Value::Array(words)) => {
            for word in words {
                match word {
                    Value::String(word) => args.push(word.clone()),
                    _ => return None,
                }
            }
        }
        Some(_) => return None,
    }
    Some(Launch { command, args })
}

/// What an entry runs, or the address it connects to, as a sentence. Its environment
/// is not named, as it may hold secrets; arguments and an address are printed whole.
fn entry_text(entry: Option<&Value>) -> String {
    if let Some(entry) = entry {
        if let Some(found) = entry_launch(entry) {
            return format!("It runs: {}", found.shell_line());
        }
        if let Some(Value::String(url)) = entry.get("url") {
            return format!("It connects to: {url}");
        }
    }
    "What it runs could not be read.".to_string()
}

/// What to say of another server: what it is, then how to replace it.
fn other_server(what: &str, remove: &str) -> String {
    format!(
        "{what}\n      To replace it, {remove}, then run `exograph init` again with the same --root and --name, without --repo or --org."
    )
}

/// What a server named `exograph` that is in a client already comes to: the one `init`
/// would register when `entry` has the same command line, whatever else it has, else
/// another one, which stays.
pub fn existing_outcome(
    at: String,
    entry: Option<&Value>,
    launch: &Launch,
    remove: &str,
) -> Outcome {
    if let Some(entry) = entry {
        if let Some(found) = entry_launch(entry) {
            if found.command.to_string_lossy() == launch.command.to_string_lossy()
                && found.args == launch.args
            {
                return Outcome::AlreadyThere(at);
            }
        }
    }
    Outcome::Different(at, other_server(&entry_text(entry), remove))
}

/// The directory and file a client keeps its servers in, for the system called `os`
/// (`std::env::consts::OS`). `None` for a client that has a command instead.
pub fn json_config_place(client: Client, home: &Path, os: &str) -> Option<(PathBuf, &'static str)> {
    match client {
        Client::Cursor => Some((home.join(".cursor"), "mcp.json")),
        Client::ClaudeDesktop => {
            if os == "macos" {
                Some((
                    home.join("Library/Application Support/Claude"),
                    "claude_desktop_config.json",
                ))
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
        Ok(None) => {
            let entry = match &text {
                Some(text) => server_entry(text),
                None => None,
            };
            return existing_outcome(shown, entry.as_ref(), launch, REMOVE_FROM_JSON);
        }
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
