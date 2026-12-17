//! Registering the stdio server with the MCP clients on this machine, for
//! `exograph init`.
//!
//! Each client gets one server named `exograph` that runs
//! `<exograph> serve --root <root> --as agent:<client> --for person:<person>`. Claude
//! Code and Codex are told through their own `mcp add` commands. Claude Desktop and
//! Cursor keep their servers in a JSON file, and the entry is added to it: every other
//! key and value is kept, in its order. A client that already has a server named
//! `exograph` is left as it is.

use std::ffi::{OsStr, OsString};
use std::fmt;
use std::path::{Path, PathBuf};
use std::process::Command;

use serde::de::{self, Deserialize, Deserializer, MapAccess, SeqAccess, Visitor};
use serde::ser::{Serialize, SerializeMap, SerializeSeq, Serializer};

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
        Client::ALL.into_iter().find(|c| c.name() == name)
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
                "serve".into(),
                "--root".into(),
                root.to_string_lossy().into_owned(),
                "--as".into(),
                format!("agent:{agent}"),
                "--for".into(),
                format!("person:{person}"),
            ],
        }
    }

    /// The command line as one shell line, each word quoted when it needs to be.
    pub fn shell_line(&self) -> String {
        std::iter::once(self.command.to_string_lossy().into_owned())
            .chain(self.args.iter().cloned())
            .map(|w| shell_quote(&w))
            .collect::<Vec<_>>()
            .join(" ")
    }

    /// The entry a JSON config holds: `{"command": ..., "args": [...]}`.
    fn json_entry(&self) -> Json {
        Json::Object(vec![
            (
                "command".into(),
                Json::String(self.command.to_string_lossy().into_owned()),
            ),
            (
                "args".into(),
                Json::Array(self.args.iter().cloned().map(Json::String).collect()),
            ),
        ])
    }
}

fn shell_quote(word: &str) -> String {
    let plain = !word.is_empty()
        && word
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || "-_./:=@%+,".contains(c));
    if plain {
        word.to_string()
    } else {
        format!("'{}'", word.replace('\'', r"'\''"))
    }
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
        Some(Env {
            home: std::env::home_dir().filter(|h| !h.as_os_str().is_empty())?,
            path: std::env::var_os("PATH"),
        })
    }

    /// The first file called `name` in a directory of `PATH`.
    fn find_command(&self, name: &str) -> Option<PathBuf> {
        find_on_path(self.path.as_deref(), name)
    }
}

fn find_on_path(path: Option<&OsStr>, name: &str) -> Option<PathBuf> {
    std::env::split_paths(path?)
        .filter(|dir| dir.is_absolute())
        .map(|dir| dir.join(name))
        .find(|candidate| candidate.is_file())
}

/// The path a client should run `exograph` by. When an `exograph` on `PATH` is this
/// very binary, that path: a package manager's link there, such as Homebrew's
/// `/opt/homebrew/bin/exograph`, survives an upgrade, while the versioned file it points
/// to does not. Otherwise `current` itself.
pub fn stable_exe(current: &Path, path: Option<&OsStr>) -> PathBuf {
    let Ok(target) = std::fs::canonicalize(current) else {
        return current.to_path_buf();
    };
    let Some(path) = path else {
        return current.to_path_buf();
    };
    std::env::split_paths(path)
        .filter(|dir| dir.is_absolute())
        .map(|dir| dir.join("exograph"))
        .find(|candidate| std::fs::canonicalize(candidate).is_ok_and(|c| c == target))
        .unwrap_or_else(|| current.to_path_buf())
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
pub fn register(client: Client, launch: &Launch, env: &Env) -> Outcome {
    match client {
        Client::ClaudeCode => register_by_command(
            env,
            "claude",
            &["mcp", "add", "--scope", "user", SERVER_NAME, "--"],
            launch,
            "user scope",
        ),
        Client::Codex => register_by_command(
            env,
            "codex",
            &["mcp", "add", SERVER_NAME, "--"],
            launch,
            "~/.codex/config.toml",
        ),
        Client::ClaudeDesktop | Client::Cursor => match json_config_path(client, &env.home) {
            Some(path) => register_in_json(&path, launch),
            None => Outcome::NotFound,
        },
    }
}

/// Runs `<command> <args...> <launch...>`. A client whose command says the server
/// exists already counts as [`Outcome::AlreadyThere`].
fn register_by_command(
    env: &Env,
    command: &str,
    args: &[&str],
    launch: &Launch,
    where_: &str,
) -> Outcome {
    let Some(program) = env.find_command(command) else {
        return Outcome::NotFound;
    };
    let output = Command::new(&program)
        .args(args)
        .arg(&launch.command)
        .args(&launch.args)
        .stdin(std::process::Stdio::null())
        .output();
    match output {
        Err(e) => Outcome::Failed(format!("could not run {}: {e}", program.display())),
        Ok(out) if out.status.success() => Outcome::Registered(where_.to_string()),
        Ok(out) => {
            let mut said = String::from_utf8_lossy(&out.stderr).trim().to_string();
            if said.is_empty() {
                said = String::from_utf8_lossy(&out.stdout).trim().to_string();
            }
            if said.to_lowercase().contains("already exists") {
                Outcome::AlreadyThere(where_.to_string())
            } else {
                Outcome::Failed(format!("`{command} mcp add` failed: {said}"))
            }
        }
    }
}

/// The JSON file a client keeps its servers in, when the client is installed: its
/// directory exists.
pub fn json_config_path(client: Client, home: &Path) -> Option<PathBuf> {
    let (dir, file) = match client {
        Client::Cursor => (home.join(".cursor"), "mcp.json"),
        Client::ClaudeDesktop if cfg!(target_os = "macos") => (
            home.join("Library/Application Support/Claude"),
            "claude_desktop_config.json",
        ),
        Client::ClaudeDesktop => (home.join(".config/Claude"), "claude_desktop_config.json"),
        Client::ClaudeCode | Client::Codex => return None,
    };
    dir.is_dir().then(|| dir.join(file))
}

fn register_in_json(path: &Path, launch: &Launch) -> Outcome {
    let shown = path.display().to_string();
    let text = match std::fs::read_to_string(path) {
        Ok(text) => Some(text),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => None,
        Err(e) => return Outcome::Failed(format!("could not read {shown}: {e}")),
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

/// The text of a client's JSON config with the server added under `mcpServers`, or
/// `None` when a server named `exograph` is there already. No text, or only white space,
/// is an empty config. The keys keep their order and the values their content; the text
/// comes back indented by two spaces.
pub fn add_server(text: Option<&str>, launch: &Launch) -> Result<Option<String>, String> {
    let mut doc = match text {
        Some(t) if !t.trim().is_empty() => {
            serde_json::from_str::<Json>(t).map_err(|e| format!("not valid JSON: {e}"))?
        }
        _ => Json::Object(Vec::new()),
    };
    let Json::Object(top) = &mut doc else {
        return Err("the file does not hold a JSON object".into());
    };
    if !top.iter().any(|(k, _)| k == "mcpServers") {
        top.push(("mcpServers".into(), Json::Object(Vec::new())));
    }
    let Some((_, Json::Object(servers))) = top.iter_mut().find(|(k, _)| k == "mcpServers") else {
        return Err("mcpServers is not a JSON object".into());
    };
    if servers.iter().any(|(k, _)| k == SERVER_NAME) {
        return Ok(None);
    }
    servers.push((SERVER_NAME.into(), launch.json_entry()));
    let mut out = serde_json::to_string_pretty(&doc).map_err(|e| e.to_string())?;
    out.push('\n');
    Ok(Some(out))
}

/// Replaces `path` with `text` through a file beside it, so the client never reads half
/// a file. The new file keeps the old one's permissions.
fn write_replacing(path: &Path, text: &str) -> std::io::Result<()> {
    let mut tmp = path.as_os_str().to_owned();
    tmp.push(".exograph-tmp");
    let tmp = PathBuf::from(tmp);
    std::fs::write(&tmp, text)?;
    let kept = std::fs::metadata(path)
        .map(|m| std::fs::set_permissions(&tmp, m.permissions()))
        .unwrap_or(Ok(()));
    match kept.and_then(|()| std::fs::rename(&tmp, path)) {
        Ok(()) => Ok(()),
        Err(e) => {
            let _ = std::fs::remove_file(&tmp);
            Err(e)
        }
    }
}

/// A JSON value whose objects keep their keys in file order. `serde_json::Value` sorts
/// them in this crate (its `preserve_order` feature is off, so that tool output stays
/// sorted), and a client's config should come back as it was, plus one entry.
#[derive(Clone, Debug, PartialEq)]
enum Json {
    Null,
    Bool(bool),
    Number(serde_json::Number),
    String(String),
    Array(Vec<Json>),
    Object(Vec<(String, Json)>),
}

impl Serialize for Json {
    fn serialize<S: Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        match self {
            Json::Null => s.serialize_unit(),
            Json::Bool(b) => s.serialize_bool(*b),
            Json::Number(n) => n.serialize(s),
            Json::String(v) => s.serialize_str(v),
            Json::Array(items) => {
                let mut seq = s.serialize_seq(Some(items.len()))?;
                for item in items {
                    seq.serialize_element(item)?;
                }
                seq.end()
            }
            Json::Object(entries) => {
                let mut map = s.serialize_map(Some(entries.len()))?;
                for (k, v) in entries {
                    map.serialize_entry(k, v)?;
                }
                map.end()
            }
        }
    }
}

impl<'de> Deserialize<'de> for Json {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Json, D::Error> {
        d.deserialize_any(JsonVisitor)
    }
}

struct JsonVisitor;

impl<'de> Visitor<'de> for JsonVisitor {
    type Value = Json;

    fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.write_str("a JSON value")
    }
    fn visit_unit<E>(self) -> Result<Json, E> {
        Ok(Json::Null)
    }
    fn visit_bool<E>(self, v: bool) -> Result<Json, E> {
        Ok(Json::Bool(v))
    }
    fn visit_i64<E>(self, v: i64) -> Result<Json, E> {
        Ok(Json::Number(v.into()))
    }
    fn visit_u64<E>(self, v: u64) -> Result<Json, E> {
        Ok(Json::Number(v.into()))
    }
    fn visit_f64<E: de::Error>(self, v: f64) -> Result<Json, E> {
        serde_json::Number::from_f64(v)
            .map(Json::Number)
            .ok_or_else(|| E::custom("a number that is not finite"))
    }
    fn visit_str<E>(self, v: &str) -> Result<Json, E> {
        Ok(Json::String(v.to_string()))
    }
    fn visit_string<E>(self, v: String) -> Result<Json, E> {
        Ok(Json::String(v))
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Json, A::Error> {
        let mut items = Vec::new();
        while let Some(item) = seq.next_element()? {
            items.push(item);
        }
        Ok(Json::Array(items))
    }
    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Json, A::Error> {
        let mut entries = Vec::new();
        while let Some(entry) = map.next_entry::<String, Json>()? {
            entries.push(entry);
        }
        Ok(Json::Object(entries))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn launch() -> Launch {
        Launch::serve(
            Path::new("/opt/homebrew/bin/exograph"),
            Path::new("/Users/a/exograph"),
            "cursor",
            "alice",
        )
    }

    #[test]
    fn client_names_round_trip() {
        for client in Client::ALL {
            assert_eq!(Client::parse(client.name()), Some(client));
            assert!(crate::store::config::is_agent_name(client.name()));
        }
        assert_eq!(Client::parse("vim"), None);
    }

    #[test]
    fn the_launch_line_names_the_chain() {
        let l = launch();
        assert_eq!(
            l.shell_line(),
            "/opt/homebrew/bin/exograph serve --root /Users/a/exograph --as agent:cursor --for person:alice"
        );
        let odd = Launch::serve(Path::new("/x/my bin/exograph"), Path::new("/r's"), "a", "b");
        assert_eq!(
            odd.shell_line(),
            r"'/x/my bin/exograph' serve --root '/r'\''s' --as agent:a --for person:b"
        );
    }

    #[test]
    fn a_missing_or_empty_config_gets_one_server() {
        let expected = "{\n  \"mcpServers\": {\n    \"exograph\": {\n      \"command\": \"/opt/homebrew/bin/exograph\",\n      \"args\": [\n        \"serve\",\n        \"--root\",\n        \"/Users/a/exograph\",\n        \"--as\",\n        \"agent:cursor\",\n        \"--for\",\n        \"person:alice\"\n      ]\n    }\n  }\n}\n";
        assert_eq!(add_server(None, &launch()).unwrap().unwrap(), expected);
        assert_eq!(
            add_server(Some(" \n"), &launch()).unwrap().unwrap(),
            expected
        );
        assert_eq!(
            add_server(Some("{}"), &launch()).unwrap().unwrap(),
            expected
        );
    }

    #[test]
    fn every_other_key_keeps_its_place_and_value() {
        let before = r#"{"zeta": 1, "mcpServers": {"brain": {"command": "bm", "args": ["mcp"], "env": {"Z": "1", "A": "2"}}}, "preferences": {"b": true, "a": [1.5, null, -3, "x"]}, "alpha": "last"}"#;
        let after = add_server(Some(before), &launch()).unwrap().unwrap();
        let parsed: Json = serde_json::from_str(&after).unwrap();
        let Json::Object(top) = parsed else { panic!() };
        let keys: Vec<&str> = top.iter().map(|(k, _)| k.as_str()).collect();
        assert_eq!(keys, ["zeta", "mcpServers", "preferences", "alpha"]);
        let Json::Object(servers) = &top[1].1 else {
            panic!()
        };
        let names: Vec<&str> = servers.iter().map(|(k, _)| k.as_str()).collect();
        assert_eq!(names, ["brain", "exograph"]);
        // With the new server taken out, the document is the one read.
        let mut without = top.clone();
        if let Json::Object(s) = &mut without[1].1 {
            s.pop();
        }
        let original: Json = serde_json::from_str(before).unwrap();
        assert_eq!(Json::Object(without), original);
        assert!(after.contains("\"env\": {\n        \"Z\": \"1\",\n        \"A\": \"2\""));
    }

    #[test]
    fn an_existing_exograph_server_is_left_alone() {
        let text = r#"{"mcpServers": {"exograph": {"command": "elsewhere"}}}"#;
        assert_eq!(add_server(Some(text), &launch()), Ok(None));
    }

    #[test]
    fn a_config_that_is_not_an_object_is_not_changed() {
        assert!(add_server(Some("[]"), &launch()).is_err());
        assert!(add_server(Some("{\"mcpServers\": []}"), &launch()).is_err());
        assert!(add_server(Some("{ // comment\n}"), &launch()).is_err());
    }

    #[test]
    fn a_json_client_is_registered_once_and_its_file_kept_whole() {
        let home = tempfile::tempdir().unwrap();
        let env = Env {
            home: home.path().to_path_buf(),
            path: None,
        };
        assert_eq!(register(Client::Cursor, &launch(), &env), Outcome::NotFound);
        std::fs::create_dir(home.path().join(".cursor")).unwrap();
        let file = home.path().join(".cursor/mcp.json");
        std::fs::write(&file, "{\"mcpServers\": {\"other\": {\"command\": \"o\"}}}").unwrap();
        assert_eq!(
            register(Client::Cursor, &launch(), &env),
            Outcome::Registered(file.display().to_string())
        );
        let first = std::fs::read_to_string(&file).unwrap();
        assert!(first.contains("\"other\"") && first.contains("agent:cursor"));
        assert_eq!(
            register(Client::Cursor, &launch(), &env),
            Outcome::AlreadyThere(file.display().to_string())
        );
        assert_eq!(std::fs::read_to_string(&file).unwrap(), first);
        let left: Vec<_> = std::fs::read_dir(home.path().join(".cursor"))
            .unwrap()
            .map(|e| e.unwrap().file_name())
            .collect();
        assert_eq!(left, ["mcp.json"]);
    }

    #[cfg(unix)]
    #[test]
    fn a_command_client_is_found_on_the_path_and_given_the_launch() {
        use std::os::unix::fs::PermissionsExt;
        let bin = tempfile::tempdir().unwrap();
        let log = bin.path().join("args.txt");
        let script = bin.path().join("claude");
        std::fs::write(
            &script,
            format!(
                "#!/bin/sh\nprintf '%s\\n' \"$@\" > '{}'\ncase \"$*\" in *again*) echo 'MCP server exograph already exists in user config' >&2; exit 1;; esac\n",
                log.display()
            ),
        )
        .unwrap();
        std::fs::set_permissions(&script, std::fs::Permissions::from_mode(0o755)).unwrap();
        let env = Env {
            home: bin.path().to_path_buf(),
            path: Some(bin.path().as_os_str().to_owned()),
        };
        assert_eq!(
            register(Client::ClaudeCode, &launch(), &env),
            Outcome::Registered("user scope".into())
        );
        let args = std::fs::read_to_string(&log).unwrap();
        assert_eq!(
            args,
            "mcp\nadd\n--scope\nuser\nexograph\n--\n/opt/homebrew/bin/exograph\nserve\n--root\n/Users/a/exograph\n--as\nagent:cursor\n--for\nperson:alice\n"
        );
        let mut again = launch();
        again.args.push("again".into());
        assert_eq!(
            register(Client::ClaudeCode, &again, &env),
            Outcome::AlreadyThere("user scope".into())
        );
        assert_eq!(register(Client::Codex, &launch(), &env), Outcome::NotFound);
    }

    #[cfg(unix)]
    #[test]
    fn the_stable_path_is_a_link_on_path_to_this_binary() {
        let dir = tempfile::tempdir().unwrap();
        let cellar = dir.path().join("Cellar/exograph/0.1.0/bin");
        let bin = dir.path().join("bin");
        std::fs::create_dir_all(&cellar).unwrap();
        std::fs::create_dir_all(&bin).unwrap();
        let real = cellar.join("exograph");
        std::fs::write(&real, "").unwrap();
        std::os::unix::fs::symlink(&real, bin.join("exograph")).unwrap();
        let path = std::env::join_paths([dir.path().join("empty"), bin.clone()]).unwrap();
        assert_eq!(stable_exe(&real, Some(&path)), bin.join("exograph"));
        // Another exograph on PATH is not this binary.
        let other = dir.path().join("other");
        std::fs::create_dir_all(&other).unwrap();
        std::fs::write(other.join("exograph"), "").unwrap();
        let path = other.as_os_str().to_owned();
        assert_eq!(stable_exe(&real, Some(&path)), real);
        assert_eq!(stable_exe(&real, None), real);
    }
}
