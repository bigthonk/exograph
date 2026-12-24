//! `exograph init`: makes a root, then registers it with the MCP clients on this
//! machine. A port of `init` in the reference's `src/main.rs`; the text it prints is
//! the reference's but for difference 15 in NOTES.md.
//!
//! Everything the command reads from the process (the home directory, `PATH`, the
//! login name, the working directory, the path of this program) comes in through
//! [`InitEnv`], so that a test never touches the real home directory.

use std::path::{Path, PathBuf};

use exo_access::{Error, Result, caller_from_flags};
use exo_config::Config;
use exo_config::init::NewRoot;

use crate::clients::{self, Client, Env, Launch, Outcome, Runner};

/// The first thing to tell a client, as the repository's README has it
/// (`tests/first_prompt.rs`). It names Exograph: asked only to "remember", Claude Code
/// used its own built-in memory.
pub const FIRST_PROMPT: &str = "Remember in Exograph: Kestrel launches on Thursday 2027-06-03.";

/// What `init` was asked for: the flags.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct InitOptions {
    pub root: PathBuf,
    pub name: Option<String>,
    pub org: Option<String>,
    pub repos: Vec<String>,
    pub clients: Vec<String>,
    pub no_clients: bool,
}

/// What `init` reads from the process it runs in.
#[derive(Clone, Debug)]
pub struct InitEnv {
    /// The home directory and `PATH`; `None` without a home directory.
    pub clients: Option<Env>,
    /// The path of this program.
    pub exe: PathBuf,
    /// The working directory, for a `--repo` that is a relative path.
    pub cwd: PathBuf,
    /// The login name.
    pub login: Option<String>,
}

impl InitEnv {
    /// The process's own.
    pub fn from_process() -> Result<InitEnv> {
        let cwd = match std::env::current_dir() {
            Ok(cwd) => cwd,
            Err(e) => return Err(Error::io("current directory".to_string(), e)),
        };
        let exe = match std::env::current_exe() {
            Ok(exe) => exe,
            Err(e) => return Err(Error::io("find this program".to_string(), e)),
        };
        Ok(InitEnv {
            clients: Env::from_process(),
            exe,
            cwd,
            login: exo_config::init::login_name(),
        })
    }
}

/// A root that is open: its directory, absolute, and its config.
#[derive(Clone, Debug)]
pub struct OpenRoot {
    pub dir: PathBuf,
    pub config: Config,
}

impl OpenRoot {
    /// `<root>/exograph.toml`.
    pub fn config_path(&self) -> PathBuf {
        self.dir.join(exo_config::FILE_NAME)
    }
}

/// Opens the root at `dir`. A directory without an `exograph.toml` is answered with
/// how to make one. Creates nothing.
pub fn open_root(dir: &Path) -> Result<OpenRoot> {
    if !dir.join(exo_config::FILE_NAME).exists() {
        return Err(Error::config(format!(
            "{} has no exograph.toml: run `exograph init` to make a root there, or give --root <dir>",
            dir.display()
        )));
    }
    let config = Config::load(dir)?;
    // The write crate makes the directory absolute, as the reference's `Root::open`.
    let write_config = config.write_config();
    let state = exo_write::store::RootState::new();
    let absolute = match exo_write::store::Root::open(dir, &write_config, &state) {
        Ok(root) => root.dir().to_path_buf(),
        Err(e) => return Err(Error::internal(e.to_string())),
    };
    Ok(OpenRoot {
        dir: absolute,
        config,
    })
}

fn login_person(env: &InitEnv) -> Option<String> {
    match &env.login {
        Some(login) => exo_config::init::name_from_login(login),
        None => None,
    }
}

/// The person a new root is made for: `--name`, else a name made from the login name.
pub fn new_person(name: Option<&str>, env: &InitEnv) -> Result<String> {
    match name {
        Some(name) => {
            if exo_config::is_agent_name(name) {
                Ok(name.to_string())
            } else {
                Err(Error::invalid(
                    "name",
                    format!(
                        "{name:?} is not a name: a lowercase letter or digit, then letters, digits or '-'"
                    ),
                ))
            }
        }
        None => match login_person(env) {
            Some(person) => Ok(person),
            None => Err(Error::invalid(
                "name",
                "no name could be made from your login name; give --name <name>".to_string(),
            )),
        },
    }
}

/// The person an existing root is used as: `--name`, else its one person, else the
/// person named after the login name.
pub fn existing_person(root: &OpenRoot, name: Option<&str>, env: &InitEnv) -> Result<String> {
    select_person(root, name, || login_person(env), "--name")
}

pub(crate) fn select_person(
    root: &OpenRoot,
    name: Option<&str>,
    login: impl FnOnce() -> Option<String>,
    flag: &str,
) -> Result<String> {
    let people = &root.config.people;
    if let Some(name) = name {
        if people.contains_key(name) {
            return Ok(name.to_string());
        }
        return Err(Error::invalid(
            "name",
            format!("{} has no [people.{name}]", root.config_path().display()),
        ));
    }
    if people.len() == 1 {
        for person in people.keys() {
            return Ok(person.clone());
        }
    }
    if let Some(login) = login() {
        if people.contains_key(&login) {
            return Ok(login);
        }
    }
    let mut names = String::new();
    for person in people.keys() {
        if !names.is_empty() {
            names.push_str(", ");
        }
        names.push_str(person);
    }
    if names.is_empty() {
        names.push_str("no person");
    }
    Err(Error::invalid(
        "name",
        format!(
            "say which person you are with {flag}: {} names {names}",
            root.config_path().display()
        ),
    ))
}

/// What `init` did: the text to print, and whether a client named with `--client`
/// could not be registered (exit code 1).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct InitReport {
    pub text: String,
    pub failed: bool,
}

/// `exograph init`.
pub fn init<R: Runner>(options: &InitOptions, env: &InitEnv, runner: &mut R) -> Result<InitReport> {
    let config_path = options.root.join(exo_config::FILE_NAME);
    let made = !config_path.exists();
    let mut person: Option<String> = None;
    if made {
        let name = new_person(options.name.as_deref(), env)?;
        let mut repos = Vec::with_capacity(options.repos.len());
        for repo in &options.repos {
            repos.push(exo_config::init::repo_url(repo, &env.cwd)?);
        }
        let mut agents = Vec::with_capacity(Client::ALL.len());
        for client in Client::ALL {
            agents.push(client.name().to_string());
        }
        let organisation = match &options.org {
            Some(org) => org.clone(),
            None => name.clone(),
        };
        let new_root = NewRoot {
            organisation,
            person: name.clone(),
            agents,
            repos,
        };
        let text = match new_root.config_text() {
            Ok(text) => text,
            Err(e) => return Err(Error::invalid("name", format!("{e}; give another --name"))),
        };
        exo_config::init::write_config(&options.root, &text)?;
        person = Some(name);
    } else if options.org.is_some() || !options.repos.is_empty() {
        return Err(Error::refused(format!(
            "{} exists already, and --org and --repo only shape a new root: edit the file instead",
            config_path.display()
        )));
    }
    let root = open_root(&options.root)?;
    let person = match person {
        Some(person) => person,
        None => existing_person(&root, options.name.as_deref(), env)?,
    };

    let mut out = if made {
        format!(
            "Made a root at {}, with you as person:{person}.\n",
            root.dir.display()
        )
    } else {
        format!(
            "Using the root at {} as person:{person}; its exograph.toml is unchanged.\n",
            root.dir.display()
        )
    };
    let named = !options.clients.is_empty();
    let mut selected: Vec<Client> = Vec::new();
    if options.no_clients {
        // None.
    } else if named {
        for name in &options.clients {
            if let Some(client) = Client::parse(name) {
                selected.push(client);
            }
        }
    } else {
        for client in Client::ALL {
            selected.push(client);
        }
    }
    let exe = match &env.clients {
        Some(found) => match &found.path {
            Some(path) => clients::stable_exe(&env.exe, Some(path.as_os_str())),
            None => env.exe.clone(),
        },
        None => env.exe.clone(),
    };
    let mut failed = false;
    let mut registered = 0usize;
    if !selected.is_empty() {
        out.push_str("\nClients:\n");
    }
    for client in selected {
        let agent = client.name();
        let launch = Launch::serve(&exe, &root.dir, agent, &person);
        let mut outcome = Outcome::NotFound;
        if let Some(found) = &env.clients {
            if clients::installed(client, found) {
                outcome = match caller_from_flags(
                    &root.config.org,
                    &format!("agent:{agent}"),
                    Some(&format!("person:{person}")),
                ) {
                    Err(e) => Outcome::Failed(format!(
                        "exograph.toml does not let agent:{agent} act for person:{person} ({e}); add\n      [agents.{agent}]\n      owner = \"person:{person}\""
                    )),
                    Ok(_) => clients::register(client, &launch, found, runner),
                };
            }
        }
        let line = match &outcome {
            Outcome::Registered(at) => {
                registered += 1;
                format!("registered ({at})")
            }
            Outcome::AlreadyThere(at) => {
                registered += 1;
                format!("already registered ({at})")
            }
            Outcome::Different(at, other) => {
                format!("already has a server named exograph, left as it is ({at})\n      {other}")
            }
            Outcome::NotFound => {
                if named {
                    failed = true;
                    "not found on this machine".to_string()
                } else {
                    "not installed".to_string()
                }
            }
            Outcome::Failed(why) => {
                failed = true;
                format!(
                    "not registered: {why}\n      To add it by hand, have it run: {}",
                    launch.shell_line()
                )
            }
        };
        out.push_str(&format!("  {:<15} {line}\n", client.label()));
    }
    if registered > 0 {
        out.push_str(&format!("\nRestart a client to load the server, then tell it something, naming Exograph:\n  {FIRST_PROMPT}\n"));
    } else {
        let mut agents = String::new();
        for client in Client::ALL {
            if !agents.is_empty() {
                agents.push_str(", ");
            }
            agents.push_str(client.name());
        }
        out.push_str(&format!(
            "\nNo client was registered. A client connects by running this, with its own agent\n({agents}) after --as:\n  {}\n",
            Launch::serve(&exe, &root.dir, Client::ClaudeCode.name(), &person).shell_line()
        ));
    }
    let repos = root.config.repos.len();
    if made && repos > 0 {
        out.push_str(&format!(
            "A running server clones and indexes the {repos} repositor{} in the background; `exograph sync` does it now.\n",
            if repos == 1 { "y" } else { "ies" }
        ));
    }
    Ok(InitReport { text: out, failed })
}
