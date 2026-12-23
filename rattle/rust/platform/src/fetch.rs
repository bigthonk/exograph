//! Cargo's process adapter. Keep the subprocess boundary in step with src/git/mod.rs:
//! only the operator's config and authentication environment, never the caller's
//! repository, prompts, hooks, arbitrary remote helpers or raw diagnostics.

use exo_fetch::Git;
use exo_smart::RemoteRef;
use std::fs;
use std::io::{self, Read, Write};
use std::path::Path;
use std::process::{Child, Command, ExitStatus, Stdio};
use std::sync::mpsc::{self, Receiver};
use std::time::{Duration, Instant};

pub struct SystemGit;

const PASSED_ENV: [&str; 35] = [
    "PATH",
    "HOME",
    "XDG_CONFIG_HOME",
    "TMPDIR",
    "SSH_AUTH_SOCK",
    "GIT_SSH",
    "GIT_SSH_COMMAND",
    "GIT_SSH_VARIANT",
    "http_proxy",
    "HTTP_PROXY",
    "https_proxy",
    "HTTPS_PROXY",
    "all_proxy",
    "ALL_PROXY",
    "no_proxy",
    "NO_PROXY",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "GIT_SSL_CAINFO",
    "GIT_SSL_CAPATH",
    "DBUS_SESSION_BUS_ADDRESS",
    "XDG_RUNTIME_DIR",
    "KRB5CCNAME",
    "GIT_TEST_ASSUME_DIFFERENT_OWNER",
    "SYSTEMROOT",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "TEMP",
    "TMP",
    "PATHEXT",
    "COMSPEC",
];

fn command(dir: Option<&Path>, background: bool) -> Result<Command, String> {
    let mut cmd = Command::new("git");
    // Keep a foreground sync in the terminal group so Ctrl-C reaches Git too.
    #[cfg(unix)]
    if background {
        use std::os::unix::process::CommandExt;
        cmd.process_group(0);
    }
    #[cfg(not(unix))]
    let _ = background;
    cmd.env_clear();
    for name in PASSED_ENV {
        if let Some(value) = std::env::var_os(name) {
            cmd.env(name, value);
        }
    }
    let cwd = match dir {
        Some(dir) => dir.to_owned(),
        None if cfg!(unix) => "/".into(),
        None => std::env::temp_dir(),
    };
    let full = if cfg!(windows) {
        std::path::absolute(&cwd)
    } else {
        std::fs::canonicalize(&cwd)
    }
    .map_err(|e| format!("resolve git directory: {e}"))?;
    if let Some(parent) = full.parent() {
        let ceiling = std::env::join_paths([parent])
            .map_err(|_| "git directory contains a path list separator")?;
        cmd.env("GIT_CEILING_DIRECTORIES", ceiling);
    }
    // Permit discovery only at the validated mirror, bounded by the ceiling
    // above. An explicit --git-dir would skip Git's ownership check.
    if dir.is_some() {
        cmd.args(["-c", "safe.bareRepository=all"]);
    }
    cmd.current_dir(cwd)
        .env("GIT_TERMINAL_PROMPT", "0")
        .env("GIT_ASKPASS", "")
        .env("SSH_ASKPASS", "")
        .env("SSH_ASKPASS_REQUIRE", "never")
        .env("GCM_INTERACTIVE", "never")
        .env("LC_ALL", "C")
        .args([
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
        ])
        .args(["-c", "credential.interactive=never", "-c", "core.askPass="])
        .args(["-c", "http.lowSpeedLimit=1", "-c", "http.lowSpeedTime=30"])
        .args([
            "-c",
            "fetch.unpackLimit=1",
            "-c",
            "transfer.unpackLimit=1",
            "-c",
            "fetch.writeCommitGraph=false",
        ])
        .stdin(Stdio::null());
    Ok(cmd)
}

fn use_batch_ssh(url: &str, stopped: Option<&dyn Fn() -> bool>) -> Result<bool, String> {
    let ssh = url.starts_with("ssh://")
        || url.starts_with("git+ssh://")
        || (!url.contains("://")
            && url
                .split_once(':')
                .is_some_and(|(host, _)| !host.contains('/')));
    if !ssh
        || std::env::var_os("GIT_SSH_COMMAND").is_some()
        || std::env::var_os("GIT_SSH").is_some()
    {
        return Ok(false);
    }
    let mut child = command(None, stopped.is_some())?
        .args(["config", "--get", "core.sshCommand"])
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("could not run system git (config): {e}"))?;
    Ok(wait(&mut child, "config", stopped)?.code() == Some(1))
}

// Drain even after hitting the cap so a verbose helper cannot block git.
fn drain(mut pipe: impl Read + Send + 'static, cap: u64) -> Receiver<io::Result<Vec<u8>>> {
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        let mut bytes = Vec::new();
        let result = pipe.by_ref().take(cap + 1).read_to_end(&mut bytes);
        let _ = tx.send(result.map(|_| bytes));
        let _ = io::copy(&mut pipe, &mut io::sink());
    });
    rx
}

// A helper or remote can print credentials. Never put its text in the sync
// report, the server log or the persisted remote state.
fn reason(stderr: &[u8], url: &str) -> &'static str {
    let msg = String::from_utf8_lossy(stderr)
        .replace(url, "")
        .to_ascii_lowercase();
    if msg.contains("not appear to be a git repository")
        || msg.contains("repository not found")
        || msg.contains("error: 404")
    {
        "repository not found (check the path and access)"
    } else if msg.contains("no space left") || msg.contains("disk quota") {
        "out of disk space while writing the mirror"
    } else if msg.contains("dubious ownership") {
        "Git refused the repository owner (check ownership and safe.directory)"
    } else if msg.contains("unknown option") || msg.contains("unknown switch") {
        "unsupported Git option (use Git 2.30 or later)"
    } else if msg.contains("shallow") {
        "shallow history cannot be mirrored (use a full repository)"
    } else if msg.contains("transport") && msg.contains("not allowed") {
        "Git configuration does not allow this transport"
    } else if msg.contains("publickey") {
        "permission denied (check SSH keys and repository access)"
    } else if msg.contains("permission denied") || msg.contains("insufficient permission") {
        "permission denied (check repository and mirror permissions)"
    } else if msg.contains("host key verification") {
        "SSH host key verification failed"
    } else if msg.contains("authentication")
        || msg.contains("credential")
        || msg.contains("could not read username")
        || msg.contains("could not read password")
        || msg.contains("error: 403")
    {
        "authentication failed (check Git credentials)"
    } else if msg.contains("repository")
        && msg.contains("not found")
        && !msg.contains("command not found")
    {
        "repository not found (check the path and access)"
    } else if msg.contains("certificate") {
        "TLS certificate verification failed"
    } else {
        "Git reported an error (check the repository, network and mirror)"
    }
}

fn wait(
    child: &mut Child,
    verb: &str,
    stopped: Option<&dyn Fn() -> bool>,
) -> Result<ExitStatus, String> {
    let seconds = std::env::var("EXOGRAPH_GIT_TIMEOUT_SECONDS")
        .ok()
        .and_then(|s| s.trim().parse::<u64>().ok())
        .filter(|s| *s > 0)
        .unwrap_or(3600);
    let limit = Duration::from_secs(if verb != "fetch" {
        seconds.min(120)
    } else {
        seconds
    });
    let start = Instant::now();
    loop {
        let error = match child.try_wait() {
            Ok(Some(status)) => return Ok(status),
            Ok(None) if stopped.is_some_and(|check| check()) => {
                format!("git {verb} stopped because the server is closing")
            }
            Ok(None) if start.elapsed() < limit => {
                std::thread::sleep(Duration::from_millis(10));
                continue;
            }
            Ok(None) => format!("git {verb} timed out after {} seconds", limit.as_secs()),
            Err(e) => format!("could not wait for git {verb}: {e}"),
        };
        // Background Git leads a private group. Its PID is held until wait().
        #[cfg(unix)]
        if stopped.is_some() {
            let _ = Command::new("/bin/kill")
                .env_clear()
                .args(["-KILL", "--", &format!("-{}", child.id())])
                .stderr(Stdio::null())
                .status();
        }
        let _ = child.kill();
        let _ = child.wait();
        return Err(error);
    }
}

const MAX_LISTING: u64 = 128 << 20;

fn run(
    dir: Option<&Path>,
    url: &str,
    verb: &str,
    args: &[&str],
    input: Option<(&Path, Vec<u8>)>,
    stopped: Option<&dyn Fn() -> bool>,
) -> Result<Vec<u8>, String> {
    if stopped.is_some_and(|check| check()) {
        return Err("server is stopping".to_string());
    }
    // Reject arbitrary remote-helper schemes here. GIT_ALLOW_PROTOCOL would
    // override the operator's own protocol.<name>.allow=never settings.
    if !Path::new(url).is_absolute()
        && !["file://", "ssh://", "git+ssh://", "http://", "https://"]
            .iter()
            .any(|s| url.starts_with(s))
        && (url.contains("://")
            || url
                .split_once(':')
                .is_some_and(|(host, path)| path.starts_with(':') && !host.contains('[')))
    {
        return Err("unsupported Git transport (use file, SSH, HTTP or HTTPS)".to_string());
    }
    let mut cmd = command(dir, stopped.is_some())?;
    if use_batch_ssh(url, stopped)? {
        cmd.env("GIT_SSH_COMMAND", "ssh -oBatchMode=yes -oConnectTimeout=20 -oServerAliveInterval=15 -oServerAliveCountMax=4");
    }
    if let Some((stage, _)) = &input {
        let mirror = dir.ok_or("missing mirror for git fetch")?;
        let objects = mirror.join("objects");
        let alternate =
            std::env::join_paths([objects]).map_err(|_| "invalid mirror object path")?;
        cmd.env("GIT_OBJECT_DIRECTORY", stage)
            .env("GIT_ALTERNATE_OBJECT_DIRECTORIES", alternate)
            .stdin(Stdio::piped());
    }
    let mut child = cmd
        .arg(verb)
        .args(args)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("could not run system git ({verb}): {e}"))?;
    if let (Some((_, bytes)), Some(mut stdin)) = (input, child.stdin.take()) {
        std::thread::spawn(move || {
            let _ = stdin.write_all(&bytes);
        });
    }
    let stdout = drain(
        child.stdout.take().ok_or("missing git stdout")?,
        MAX_LISTING,
    );
    let stderr = drain(child.stderr.take().ok_or("missing git stderr")?, 8192);
    let status = wait(&mut child, verb, stopped)?;
    let patience = Duration::from_secs(2);
    if !status.success() {
        let err = stderr
            .recv_timeout(patience)
            .ok()
            .and_then(Result::ok)
            .unwrap_or_default();
        return Err(format!(
            "git {verb} failed ({status}): {}",
            reason(&err, url)
        ));
    }
    // An incomplete ls-remote must never look like a successful empty listing:
    // that would prune the mirror.
    let bytes = stdout
        .recv_timeout(patience)
        .map_err(|_| "incomplete output from git")?
        .map_err(|e| format!("read git output: {e}"))?;
    if bytes.len() as u64 > MAX_LISTING {
        return Err("git output exceeds the listing limit".to_string());
    }
    Ok(bytes)
}

// Like git clone --bare, prefer the configured initial branch, then master,
// then the first matching branch. A later fetch must not guess a new HEAD.
fn guess_remote_head(
    refs: &mut [RemoteRef],
    url: &str,
    stopped: Option<&dyn Fn() -> bool>,
) -> Result<(), String> {
    let Some(head) = refs
        .iter()
        .position(|r| r.name == "HEAD" && r.symref_target.is_none())
    else {
        return Ok(());
    };
    let mut matches = refs
        .iter()
        .filter(|r| r.name.starts_with("refs/heads/") && r.oid == refs[head].oid)
        .map(|r| r.name.as_str());
    let Some(first) = matches.next() else {
        return Ok(());
    };
    let branch = if matches.clone().next().is_none() {
        first
    } else {
        let value = run(
            None,
            url,
            "config",
            &["--default", "master", "--get", "init.defaultBranch"],
            None,
            stopped,
        )?;
        let default = format!("refs/heads/{}", String::from_utf8_lossy(&value).trim_end());
        std::iter::once(first)
            .chain(matches)
            .min_by_key(|name| (*name != default, *name != "refs/heads/master"))
            .unwrap_or(first)
    };
    refs[head].symref_target = Some(branch.to_string());
    Ok(())
}

impl Git for SystemGit {
    fn list(
        &self,
        url: &str,
        prefixes: &[&str],
        cloning: bool,
        stopped: Option<&dyn Fn() -> bool>,
    ) -> Result<Vec<RemoteRef>, String> {
        let patterns: Vec<_> = prefixes.iter().map(|p| format!("{p}*")).collect();
        let mut args = vec!["--quiet", "--symref", "--", url, "HEAD"];
        args.extend(patterns.iter().map(String::as_str));
        let out = run(None, url, "ls-remote", &args, None, stopped)?;
        let listing = std::str::from_utf8(&out).map_err(|_| "non-UTF-8 remote ref")?;
        if !listing.is_empty() && !listing.ends_with('\n') {
            return Err("incomplete git ls-remote listing".to_string());
        }
        let mut refs: Vec<RemoteRef> = Vec::new();
        let mut head = None;
        for line in listing.lines() {
            let (value, name) = line
                .split_once('\t')
                .ok_or("invalid git ls-remote output")?;
            if let Some(target) = value.strip_prefix("ref: ") {
                if name == "HEAD" {
                    head = Some(target.to_string());
                }
                continue;
            }
            if value.len() != 40 || !value.bytes().all(|b| b.is_ascii_hexdigit()) {
                return Err("expected SHA-1 object ids from git ls-remote".to_string());
            }
            if let Some(tag) = name.strip_suffix("^{}") {
                let r = refs
                    .last_mut()
                    .filter(|r| r.name == tag)
                    .ok_or("unexpected peeled tag")?;
                r.peeled = Some(value.to_string());
            } else {
                refs.push(RemoteRef {
                    name: name.to_string(),
                    oid: Some(value.to_string()),
                    symref_target: if name == "HEAD" { head.take() } else { None },
                    peeled: None,
                });
            }
        }
        if cloning {
            guess_remote_head(&mut refs, url, stopped)?;
        }
        Ok(refs)
    }

    fn fetch_pack(
        &self,
        dir: &Path,
        url: &str,
        wants: &[String],
        limit: u64,
        stopped: Option<&dyn Fn() -> bool>,
    ) -> Result<Vec<u8>, String> {
        // Only validated object ids cross stdin, with no destination refspecs.
        // This also avoids local clone hardlinks and persisting the URL in config.
        let args = [
            "--quiet",
            "--no-tags",
            "--no-prune",
            "--no-prune-tags",
            "--no-write-fetch-head",
            "--no-auto-maintenance",
            "--no-recurse-submodules",
            "--stdin",
            "--",
            url,
        ];
        let input = format!("{}\n", wants.join("\n")).into_bytes();
        // Git can leave an incomplete pack behind even when fetch fails. Use
        // the mirror only as a source of haves, and discard all of Git's writes
        // (including temporary packs and .keep files) after each attempt.
        let stage = incoming(dir).map_err(|e| format!("prepare incoming object directory: {e}"))?;
        let pack = run(
            Some(dir),
            url,
            "fetch",
            &args,
            Some((&stage, input)),
            stopped,
        )
        .and_then(|_| read_pack(&stage, limit).map_err(|e| format!("read incoming pack: {e}")));
        let removed = fs::remove_dir_all(&stage);
        let bytes = pack?;
        removed.map_err(|e| format!("remove incoming object directory: {e}"))?;
        Ok(bytes)
    }
}

// The lease excludes another fetch. Remove abandoned stages without following
// links. A fresh name also keeps a late writer from corrupting the next retry.
fn incoming(dir: &Path) -> io::Result<std::path::PathBuf> {
    use std::sync::atomic::{AtomicU64, Ordering};
    static NEXT: AtomicU64 = AtomicU64::new(0);
    for entry in fs::read_dir(dir)? {
        let entry = entry?;
        let name = entry.file_name();
        let Some(suffix) = name.to_str().and_then(|s| s.strip_prefix("incoming-")) else {
            continue;
        };
        let digits = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
        if (digits(suffix)
            || suffix
                .split_once('-')
                .is_some_and(|(pid, n)| digits(pid) && digits(n)))
            && entry.file_type()?.is_dir()
        {
            fs::remove_dir_all(entry.path())?;
        }
    }
    let attempt = NEXT.fetch_add(1, Ordering::Relaxed);
    let stage = dir.join(format!("incoming-{}-{attempt}", std::process::id()));
    fs::create_dir(&stage)?;
    Ok(stage)
}

// fetch.unpackLimit=1 tells Git to keep even a one-object transfer packed.
// index-pack has already filled any thin deltas from the mirror's objects.
fn read_pack(stage: &Path, limit: u64) -> io::Result<Vec<u8>> {
    let mut found = None;
    for entry in fs::read_dir(stage.join("pack"))? {
        let path = entry?.path();
        if path.extension().is_some_and(|ext| ext == "pack") && found.replace(path).is_some() {
            return Err(io::Error::other("expected one pack from Git"));
        }
    }
    let path = found
        .ok_or_else(|| io::Error::other("Git returned no pack (check for a shallow source)"))?;
    let mut bytes = Vec::new();
    fs::File::open(path)?
        .take(limit.saturating_add(1))
        .read_to_end(&mut bytes)?;
    if bytes.len() as u64 > limit {
        return Err(io::Error::other("pack exceeds the size limit"));
    }
    Ok(bytes)
}
