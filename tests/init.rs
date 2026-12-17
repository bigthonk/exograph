//! `exograph init`, run as the binary: a new root, the clients it registers, a second
//! run on the same root, and the default root that the other commands then use.
#![cfg(unix)]

use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use exograph::git::testkit::TestRepo;
use exograph::store::config::Config;

/// A home directory with Cursor installed and a fake `claude` on `PATH` that logs its
/// arguments.
struct Machine {
    _dir: tempfile::TempDir,
    home: PathBuf,
    bin: PathBuf,
}

impl Machine {
    fn new() -> Machine {
        let dir = tempfile::tempdir().unwrap();
        let home = dir.path().join("home");
        let bin = dir.path().join("bin");
        std::fs::create_dir_all(home.join(".cursor")).unwrap();
        std::fs::create_dir_all(&bin).unwrap();
        let claude = bin.join("claude");
        std::fs::write(
            &claude,
            format!(
                "#!/bin/sh\nprintf '%s\\n' \"$*\" >> '{}'\n",
                dir.path().join("claude.log").display()
            ),
        )
        .unwrap();
        std::fs::set_permissions(&claude, std::fs::Permissions::from_mode(0o755)).unwrap();
        Machine {
            _dir: dir,
            home,
            bin,
        }
    }

    fn claude_log(&self) -> String {
        std::fs::read_to_string(self.bin.parent().unwrap().join("claude.log")).unwrap_or_default()
    }

    /// Runs `exograph <args>` with only this machine's environment.
    fn run(&self, cwd: &Path, args: &[&str]) -> Output {
        Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(args)
            .current_dir(cwd)
            .env_clear()
            .env("HOME", &self.home)
            .env("USER", "Alice.Smith")
            .env("PATH", format!("{}:/usr/bin:/bin", self.bin.display()))
            .output()
            .unwrap()
    }
}

fn text(out: &Output) -> String {
    format!(
        "{}{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    )
}

#[test]
fn init_makes_a_root_registers_the_clients_and_is_safe_to_run_again() {
    let m = Machine::new();
    let work = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(work.path().join("work"));
    repo.write("lib.rs", "fn main() {}\n");
    repo.commit("init");

    let out = m.run(repo.path(), &["init", "--repo", "."]);
    assert!(out.status.success(), "{}", text(&out));
    let said = text(&out);
    assert!(said.contains("with you as person:alice-smith"), "{said}");
    assert!(
        said.contains("Claude Code     registered (user scope)"),
        "{said}"
    );
    assert!(said.contains("Codex           not installed"), "{said}");

    let root = m.home.join("exograph");
    let config = Config::load(&root).unwrap();
    assert_eq!(config.principal, "alice-smith");
    assert_eq!(
        config.agents.keys().collect::<Vec<_>>(),
        ["claude-code", "claude-desktop", "codex", "cursor"]
    );
    let canon = std::fs::canonicalize(repo.path()).unwrap();
    assert_eq!(config.repos.len(), 1);
    assert_eq!(Path::new(&config.repos[0].url), canon);

    let exe = std::fs::canonicalize(env!("CARGO_BIN_EXE_exograph")).unwrap();
    let launch = format!(
        "{} serve --root {} --as agent:claude-code --for person:alice-smith",
        exe.display(),
        root.display()
    );
    assert_eq!(
        m.claude_log(),
        format!("mcp add --scope user exograph -- {launch}\n")
    );
    let cursor = std::fs::read_to_string(m.home.join(".cursor/mcp.json")).unwrap();
    assert!(cursor.contains("\"agent:cursor\""), "{cursor}");

    // The default root is the one just made, so no other command needs --root.
    let out = m.run(&m.home, &["sync"]);
    assert!(out.status.success(), "{}", text(&out));
    let out = m.run(
        &m.home,
        &[
            "call",
            "--as",
            "person:alice-smith",
            "search",
            r#"{"query": "fn main"}"#,
        ],
    );
    assert!(text(&out).contains("lib.rs"), "{}", text(&out));

    // A second run changes no file and says what it found.
    let before = std::fs::read_to_string(root.join("exograph.toml")).unwrap();
    let out = m.run(&m.home, &["init", "--client", "cursor"]);
    assert!(out.status.success(), "{}", text(&out));
    assert!(text(&out).contains("exograph.toml is unchanged"));
    assert!(text(&out).contains("already has a server named exograph"));
    assert_eq!(
        std::fs::read_to_string(root.join("exograph.toml")).unwrap(),
        before
    );
    assert_eq!(
        std::fs::read_to_string(m.home.join(".cursor/mcp.json")).unwrap(),
        cursor
    );

    // --org and --repo shape only a new root.
    let out = m.run(&m.home, &["init", "--org", "acme"]);
    assert!(!out.status.success());
    assert!(
        text(&out).contains("edit the file instead"),
        "{}",
        text(&out)
    );
}

#[test]
fn a_client_named_but_not_installed_fails_the_command() {
    let m = Machine::new();
    let out = m.run(
        &m.home,
        &["init", "--name", "bo", "--client", "claude-desktop"],
    );
    assert!(!out.status.success());
    assert!(
        text(&out).contains("Claude Desktop  not found on this machine"),
        "{}",
        text(&out)
    );
    // The root was still made, and no client was touched.
    assert!(m.home.join("exograph/exograph.toml").is_file());
    assert_eq!(m.claude_log(), "");
}

#[test]
fn no_clients_prints_the_command_to_give_a_client() {
    let m = Machine::new();
    let root = m.home.join("elsewhere");
    let out = m.run(
        &m.home,
        &[
            "init",
            "--root",
            root.to_str().unwrap(),
            "--name",
            "bo",
            "--no-clients",
        ],
    );
    assert!(out.status.success(), "{}", text(&out));
    assert!(
        text(&out).contains("--as agent:claude-code --for person:bo"),
        "{}",
        text(&out)
    );
    assert_eq!(m.claude_log(), "");
    assert!(!m.home.join(".cursor/mcp.json").exists());
}

#[test]
fn a_command_on_a_missing_root_says_to_run_init() {
    let m = Machine::new();
    let out = m.run(&m.home, &["sync"]);
    assert!(!out.status.success());
    assert!(text(&out).contains("run `exograph init`"), "{}", text(&out));
}

#[test]
fn a_hand_written_root_without_the_clients_agent_is_told_what_to_add() {
    let m = Machine::new();
    let root = m.home.join("exograph");
    std::fs::create_dir_all(&root).unwrap();
    let config = "schema = 2\norganisation = \"acme\"\n\n[people.alice]\n\n[people.bob]\n";
    std::fs::write(root.join("exograph.toml"), config).unwrap();

    // Two people, and the login name (alice-smith) is neither.
    let out = m.run(&m.home, &["init", "--client", "cursor"]);
    assert!(!out.status.success());
    assert!(text(&out).contains("--name: "), "{}", text(&out));
    assert!(text(&out).contains("alice, bob"), "{}", text(&out));

    let out = m.run(&m.home, &["init", "--name", "alice", "--client", "cursor"]);
    assert!(!out.status.success());
    let said = text(&out);
    assert!(said.contains("[agents.cursor]"), "{said}");
    assert!(said.contains("owner = \"person:alice\""), "{said}");
    assert!(said.contains("To add it by hand, have it run:"), "{said}");
    assert!(!m.home.join(".cursor/mcp.json").exists());
    assert_eq!(
        std::fs::read_to_string(root.join("exograph.toml")).unwrap(),
        config
    );
}
