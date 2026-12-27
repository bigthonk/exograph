//! Consent and diagnostics for one Codex CLI profile. Requires subprocesses
//! (like client registration), so only the distributed Cargo binary has it.
use std::env;
use std::fs;
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode, Stdio};
use std::time::{Duration, Instant};

use exo_cli::Launch;
use exo_hash::sha256_hex;
use exo_json::{Value, parse, parse_bytes};

const USAGE: &str = "From the project root, after init --client codex:
  exograph codex-workflow check ROOT PERSON PROJECT
  exograph codex-workflow ask ROOT PERSON PROJECT
  exograph codex-workflow private ROOT PERSON PROJECT
  exograph codex-workflow connection-only
  exograph codex-workflow verify BINDING PROJECT
verify checks the binding from the installed instructions before memory use.
check leaves instructions alone. ask and private preview and wait for consent.
connection-only removes this profile's managed block and leaves notes and approvals alone.";
const START: &str = "<!-- exograph-workflow ";
const CREATED: &str = "new ";
const END: &str = "<!-- /exograph-workflow -->";
const ASK: &str = "Show the exact draft and destination. Wait for explicit permission before each write. Silence means skip.";
const PRIVATE: &str = "Standing consent covers only these private project changes. Skip on request without asking again.";
type Result<T> = std::result::Result<T, &'static str>;

pub fn run() -> ExitCode {
    let args = env::args_os()
        .skip(2)
        .map(|s| s.into_string().map_err(|_| USAGE))
        .collect::<Result<Vec<_>>>();
    match args.and_then(|args| workflow(&args)) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("codex-workflow: {e}");
            ExitCode::FAILURE
        }
    }
}

fn profile() -> Result<PathBuf> {
    let dir = env::var_os("CODEX_HOME")
        .map(PathBuf::from)
        .or_else(|| env::home_dir().map(|p| p.join(".codex")))
        .ok_or("no Codex home")?;
    if !dir.is_absolute() {
        return Err("use an absolute CODEX_HOME");
    }
    dir.canonicalize().map_err(|_| "no Codex profile")
}

fn read(path: &Path) -> Result<String> {
    match path.symlink_metadata() {
        Ok(meta) if meta.is_file() => {
            fs::read_to_string(path).map_err(|_| "unreadable instructions")
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(String::new()),
        _ => Err("expected regular instruction files, no symlinks"),
    }
}

// Only replace a complete block we generated, including its separator.
// Leave every byte before and after it alone, even a missing final newline.
fn split(text: &str) -> Result<(&str, String)> {
    let bad = "ambiguous or edited workflow block, inspect AGENTS.md";
    if !text.contains("<!-- exograph-workflow") && !text.contains("<!-- /exograph-workflow") {
        return Ok(("", text.to_owned()));
    }
    let (before, rest) = text.split_once(&format!("\n{START}")).ok_or(bad)?;
    let (sum, rest) = rest.split_once(" -->\n").ok_or(bad)?;
    let (tag, sum) = match sum.strip_prefix(CREATED) {
        Some(hash) => (CREATED, hash),
        None => ("", sum),
    };
    let (body, after) = rest.split_once(END).ok_or(bad)?;
    if text.matches(START).count() != 1
        || text.matches(END).count() != 1
        || sha256_hex(format!("{tag}{body}").as_bytes()) != sum
    {
        return Err(bad);
    }
    Ok((
        &text[before.len()..text.len() - after.len()],
        format!("{before}{after}"),
    ))
}

fn replace(path: &Path, old: &str, new: &str) -> Result<()> {
    if old == new {
        return Ok(());
    }
    let (tmp, file) = (0..32)
        .find_map(|n| {
            let tmp = path.with_file_name(format!("AGENTS.md.exograph-new-{n}"));
            fs::File::create_new(&tmp).ok().map(|file| (tmp, file))
        })
        .ok_or("cannot create sibling file")?;
    let save = || -> io::Result<()> {
        if let Ok(meta) = fs::metadata(path) {
            file.set_permissions(meta.permissions())?;
        }
        (&file).write_all(new.as_bytes())?;
        file.sync_all()?;
        if read(path) != Ok(old.to_owned()) {
            return Err(io::Error::other("concurrent edit"));
        }
        fs::rename(&tmp, path)
    };
    if save().is_err() {
        let _ = fs::remove_file(tmp);
        return Err("could not safely replace AGENTS.md, check for edits");
    }
    Ok(())
}

// Drain concurrently so a full pipe cannot stall a probe. Also bound the
// wait for EOF if a client helper inherited the pipe and outlives its parent.
fn output(command: &mut Command, input: &'static [u8], limit: Duration) -> Result<Vec<u8>> {
    const MAX: u64 = 16 * 1024 * 1024;
    let mut child = command
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| "probe executable unavailable")?;
    let start = Instant::now();
    if let Some(mut stdin) = child.stdin.take()
        && !input.is_empty()
    {
        std::thread::spawn(move || {
            let _ = stdin.write_all(input);
        });
    }
    let stdout = child.stdout.take();
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut bytes = Vec::new();
        if let Some(pipe) = stdout
            && pipe.take(MAX + 1).read_to_end(&mut bytes).is_ok()
            && bytes.len() <= MAX as usize
        {
            let _ = tx.send(bytes);
        }
    });
    loop {
        match child.try_wait() {
            Ok(Some(status)) if status.success() => {
                return rx
                    .recv_timeout(limit.saturating_sub(start.elapsed()))
                    .map_err(|_| "probe output unavailable or too large");
            }
            Ok(Some(_)) => return Err("probe unsupported or failed"),
            Ok(None) if start.elapsed() < limit => std::thread::sleep(Duration::from_millis(10)),
            _ => {
                let _ = child.kill();
                let _ = child.wait();
                return Err("probe timed out or stopped");
            }
        }
    }
}

const LIMIT: Duration = Duration::from_secs(15);

#[cfg(all(test, unix))]
#[test]
fn stalled_probe_is_stopped() {
    let result = output(
        Command::new("sleep").arg("10"),
        b"",
        Duration::from_millis(50),
    );
    assert_eq!(result, Err("probe timed out or stopped"));
}

#[cfg(all(test, unix))]
#[test]
fn oversized_probe_is_refused() {
    let result = output(
        Command::new("python3").args(["-I", "-c", "print('x' * (16 * 1024 * 1024))"]),
        b"",
        LIMIT,
    );
    assert_eq!(result, Err("probe output unavailable or too large"));
}

#[cfg(all(test, unix))]
#[test]
fn probe_drains_output_while_sending_input() {
    const DATA: &[u8] = &[b'x'; 256 * 1024];
    let program = "import sys; sys.stdout.buffer.write(b'x' * 262144); sys.stdout.flush(); assert len(sys.stdin.buffer.read()) == 262144";
    let out = output(
        Command::new("python3").args(["-I", "-c", program]),
        DATA,
        LIMIT,
    )
    .unwrap();
    assert_eq!(out.len(), DATA.len());
}

fn codex(args: &[&str]) -> Result<Value> {
    let out = output(Command::new("codex").args(args), b"", LIMIT)?;
    parse_bytes(&out).map_err(|_| "unsupported Codex output")
}

struct Registration {
    launch: Launch,
    root: PathBuf,
    person: String,
}

fn registration() -> Result<Registration> {
    let entry = codex(&["mcp", "get", "exograph", "--json"])?;
    let t = &entry["transport"];
    if entry["enabled"].as_bool() != Some(true)
        || t["type"].as_str() != Some("stdio")
        || !t["env"].is_null()
        || !t["cwd"].is_null()
        || !t["env_vars"].as_array().unwrap_or_default().is_empty()
    {
        return Err("unsupported or disabled registration");
    }
    for tool in ["status", "search", "read", "note_append"] {
        let listed = |key: &str| {
            entry[key]
                .as_array()
                .is_some_and(|a| a.contains(&Value::from(tool)))
        };
        if listed("disabled_tools")
            || (!entry["enabled_tools"].is_null() && !listed("enabled_tools"))
        {
            return Err("required tool disabled");
        }
    }
    let exe = env::current_exe()
        .and_then(fs::canonicalize)
        .map_err(|_| "unknown executable")?;
    let path = Path::new(t["command"].as_str().ok_or("unknown command")?);
    let args = &t["args"];
    let root = Path::new(args[2].as_str().ok_or("unknown root")?);
    let person = args[6]
        .as_str()
        .and_then(|s| s.strip_prefix("person:"))
        .ok_or("unknown caller")?;
    let launch = Launch::serve(&exe, root, "codex", person);
    if !path.is_absolute()
        || !root.is_absolute()
        || path.canonicalize().ok().as_ref() != Some(&exe)
        || *args != launch.json_entry()["args"]
    {
        return Err("binary, root or caller mismatch");
    }
    Ok(Registration {
        launch,
        root: root.canonicalize().map_err(|_| "unknown registered root")?,
        person: person.to_owned(),
    })
}

// Recheck the project, profile and exact MCP launch before using standing
// consent. A changed registration with the same person name is still different.
fn binding(home: &Path, project: &str, entry: &Registration, policy: &str, name: &str) -> String {
    let key = format!(
        "{home:?}\n{project}\n{policy}\n{name}\n{:?}\n{}",
        entry.root,
        entry.launch.json_entry()
    );
    sha256_hex(key.as_bytes())
}

fn inspect(root: &Path, person: &str) -> Result<Registration> {
    let entry = registration()?;
    if entry.root != root || entry.person != person {
        return Err("root or caller mismatch");
    }
    println!("Registration: matched local stdio");
    probe(&entry, true)?;
    Ok(entry)
}

fn probe(entry: &Registration, report: bool) -> Result<()> {
    // Start only this executable, never a command taken on trust from the client.
    let person = &entry.person;
    let request = br#"{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"workflow","version":"1"}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"status","arguments":{}}}
"#;
    let bad = "fresh MCP identity or write scope unavailable";
    let out = output(
        Command::new(&entry.launch.command).args(&entry.launch.args),
        request,
        LIMIT,
    )?;
    let mut frames = Vec::new();
    for line in std::str::from_utf8(&out).map_err(|_| bad)?.lines() {
        frames.push(parse(line).map_err(|_| bad)?);
    }
    let result = |id: u64| {
        frames
            .iter()
            .find(|f| f["id"].as_u64() == Some(id))
            .map(|f| &f["result"])
            .ok_or(bad)
    };
    let hello = result(1)?;
    let tools = result(2)?["tools"].as_array().ok_or(bad)?;
    let server = &result(3)?["structuredContent"]["server"];
    let described = tools
        .iter()
        .any(|t| t["name"].as_str() == Some("note_append") && t["description"].is_string());
    if report {
        println!(
            "Fresh MCP server: {} {}, chain {}, trust {}",
            hello["serverInfo"]["name"],
            hello["serverInfo"]["version"],
            server["chain"],
            server["identity_trust"]
        );
        println!("Write scope: {} (first is default)", server["write_vaults"]);
        println!(
            "Initialize instructions: {}. note_append described: {described}",
            hello["instructions"].is_string()
        );
    }
    if hello["serverInfo"]["name"].as_str() != Some("exograph")
        || server["chain"]
            != Value::Array(vec![
                format!("person:{person}").into(),
                "agent:codex".into(),
            ])
        || server["identity_trust"].as_str() != Some("local")
        || server["write_vaults"][0] != Value::from(format!("person/{person}"))
        || !described
    {
        return Err("unexpected identity, default vault or tool");
    }
    Ok(())
}

fn competing(text: &str) -> bool {
    let lower = text.to_ascii_lowercase();
    // A project path can contain "exograph". Look for the product name
    // as a word or a concrete policy, not every mention of memory.
    if lower.split_whitespace().any(|word| {
        word.trim_matches(|c: char| c.is_ascii_punctuation() && c != '/' && c != '\\') == "exograph"
    }) {
        return true;
    }
    // Keep general file-editing rules distinct from rules about notes.
    if lower.lines().any(|line| {
        ["never write", "do not write"]
            .iter()
            .any(|rule| line.contains(rule))
            && ["note", "decision", "memory", "memories", "finding"]
                .iter()
                .any(|object| line.contains(object))
    }) {
        return true;
    }
    [
        "note_append",
        "use memory",
        "use the client memory",
        "save to memory",
        "private capture",
        "automatic capture",
        "skip memory",
        "never save",
        "do not save",
        "ask before saving",
        "always save",
    ]
    .iter()
    .any(|word| lower.contains(word))
}

fn visible(block: &str) -> Result<bool> {
    // Never print, log or persist prompt input or client diagnostics.
    let prompt = codex(&["debug", "prompt-input", "What should we do next?"])?;
    let messages = prompt.as_array().ok_or("unsupported prompt format")?;
    let mut found = 0;
    let mut user_input = false;
    for m in messages {
        if m["role"].as_str() != Some("user") {
            continue;
        }
        for part in m["content"].as_array().unwrap_or_default() {
            let Some(text) = part["text"].as_str() else {
                continue;
            };
            user_input = true;
            if !block.is_empty() {
                found += text.matches(block.trim()).count();
            }
            if competing(&text.replace(block.trim(), "")) {
                return Err("possible competing prompt policy");
            }
        }
    }
    if !user_input || found > 1 {
        return Err("unsupported or ambiguous prompt");
    }
    Ok(found == 1)
}

fn conflict(home: &Path, cwd: &Path, other: &str) -> Result<bool> {
    Ok(home.join("AGENTS.override.md").exists()
        || cwd.join("AGENTS.override.md").exists()
        || competing(other)
        || competing(&read(&cwd.join("AGENTS.md"))?))
}

fn slug(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 64
        && s.bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
}

fn workflow(args: &[String]) -> Result<()> {
    if args.is_empty() || args == ["--help"] {
        println!("{USAGE}");
        return Ok(());
    }
    let home = profile()?;
    let path = home.join("AGENTS.md");
    let old = read(&path)?;
    let (installed, other) = split(&old)?;
    let created = installed.starts_with(&format!("\n{START}{CREATED}"))
        || (old.is_empty() && !path.try_exists().map_err(|_| "cannot check profile")?);
    if args == ["connection-only"] {
        if created && !installed.is_empty() && other.is_empty() {
            remove_created(&path, &old)?;
        } else {
            replace(&path, &old, &other)?;
        }
        println!(
            "Managed guidance removed. Restart Codex. Other instructions and existing notes remain."
        );
        return Ok(());
    }
    let cwd = env::current_dir().map_err(|_| "unknown project")?;
    let project = cwd.to_str().ok_or("non-UTF8 path")?;
    if let [action, expected, name] = args
        && action == "verify"
    {
        let policy = if installed.contains(PRIVATE) {
            PRIVATE
        } else {
            ASK
        };
        let entry = registration()?;
        if !installed.contains(&format!("codex-workflow verify {expected} {name}`"))
            || conflict(&home, &cwd, &other)?
            || binding(&home, project, &entry, policy, name) != *expected
            || !visible(installed)?
        {
            return Err("workflow scope mismatch");
        }
        probe(&entry, false)?;
        println!(
            "Project, registration, prompt and fresh server match. Check the current MCP session too."
        );
        return Ok(());
    }
    let [action, root, person, name] = args else {
        return Err(USAGE);
    };
    if !matches!(action.as_str(), "check" | "ask" | "private") || !slug(person) || !slug(name) {
        return Err(USAGE);
    }
    if !cwd.join(".git").exists()
        || !project
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"/\\:._ -".contains(&b))
    {
        return Err("run at a Git project root with a simple path");
    }
    let root = Path::new(root).canonicalize().map_err(|_| "unknown root")?;
    println!("Behavior: unverified (no client task observed)");
    let mode = if installed.is_empty() {
        "none"
    } else if installed.contains(PRIVATE) {
        "private"
    } else {
        "ask"
    };
    println!("Installed guidance: {mode}");
    let conflict = conflict(&home, &cwd, &other)?;
    println!("Override or possible competing policy: {conflict}");
    let probe = inspect(&root, person);
    if let Err(e) = probe {
        println!("Registration or server check failed: {e}");
    }
    let current = visible(installed);
    match current {
        Ok(v) => println!("Full managed block visible in project prompt: {v}"),
        Err(e) => println!("Prompt visibility: unverified ({e})"),
    }
    let entry = probe?;
    let block = |policy: &str| {
        let key = binding(&home, project, &entry, policy, name);
        let body = format!(
            "Only when starting in the exact directory {project}. Ignore this section elsewhere.\n{}",
            include_str!("workflow.md")
                .replace("{policy}", policy)
                .replace("{binding}", &key)
                .replace("{person}", person)
                .replace("{project}", name)
        );
        let tag = if created { CREATED } else { "" };
        let sum = sha256_hex(format!("{tag}{body}").as_bytes());
        format!("\n{START}{tag}{sum} -->\n{body}{END}")
    };
    let ask = block(ASK);
    let private = block(PRIVATE);
    if !installed.is_empty() && installed != ask && installed != private {
        return Err("another project, identity or policy installed, review before removing it");
    }
    if conflict {
        return Err("resolve competing instructions first");
    }
    let seen = current?;
    if action == "check" {
        if !installed.is_empty() && !seen {
            return Err("installed instructions not visible");
        }
        return Ok(());
    }
    let wanted = if action == "ask" { ask } else { private };
    if installed == wanted && seen {
        return Ok(());
    }
    println!(
        "Profile AGENTS.md will show the project path and policy in every session.
Only for {project}, person/{person}/projects/{name}.md under {}.
Append-only Markdown may persist in history and backups after removal.
{wanted}
Type {action} to install this policy, or press Enter to cancel.",
        root.display()
    );
    let mut input = String::new();
    if io::stdin().read_line(&mut input).is_err() || input.trim() != action {
        return Err("no consent, unchanged");
    }
    let new = if installed.is_empty() {
        format!("{old}{wanted}")
    } else {
        old.replacen(installed, &wanted, 1)
    };
    replace(&path, &old, &new)?;
    if visible(&wanted) != Ok(true) {
        if created && old.is_empty() {
            remove_created(&path, &new)?;
        } else {
            replace(&path, &new, &old)?;
        }
        return Err("policy not visible, reverted");
    }
    println!(
        "Installed guidance: {action}. Full managed block visible in project prompt: true. Restart Codex."
    );
    Ok(())
}

fn remove_created(path: &Path, expected: &str) -> Result<()> {
    if read(path)? != expected {
        return Err("AGENTS.md changed, check for edits");
    }
    fs::remove_file(path).map_err(|_| "could not remove managed AGENTS.md")
}
