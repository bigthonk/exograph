//! Audit P0, check 0.11 run A (credential handling: storage, file modes, comparison,
//! types, and the secrets of mirror fetches), on commit 82c8c3f.
//!
//! The tests that are not ignored are hostile or careless cases the code handles
//! correctly; they are evidence for a pass and must stay green. Each ignored test
//! asserts the CORRECT behaviour and therefore FAILS on this commit: it is the
//! reproducer of the audit finding its `#[ignore]` names (P0-11a-<n>). When the finding
//! is fixed the test passes and the `#[ignore]` goes.
//!
//! ```text
//! cargo test --locked --test audit_p0_11a                 # the evidence; passes
//! cargo test --locked --test audit_p0_11a a_write_with_a_credential  # both lease roles
//! cargo test --locked --test audit_p0_11a -- --ignored    # the findings; fail now
//! ```
//!
//! Every surface used is one a caller or a file reaches: the built binary (`exograph
//! credential`, `exograph sync`, `exograph call`, `exograph serve --http`), the tool
//! call path (`exograph::mcp::call_tool`), files placed in a root, and the functions
//! `exograph::access::credential::{issue, exchange, authenticate}` that the command line
//! and the HTTP layer call with what they were given.
#![cfg(unix)]

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Output, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use exograph::access::{Chain, credential};
use exograph::git::testkit::TestRepo;
use exograph::mcp::types::Role;
use exograph::mcp::{Ctx, call_tool};
use exograph::store::sync_vault;
use exograph::store::testkit::{self, TestRoot};
use exograph::util::sha256_hex;
use serde_json::{Value, json};

/// Generous: the audit machine runs many suites at once.
const ANSWER: Duration = Duration::from_secs(60);

const ORG: &str = r#"schema = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[people.bob]

[agents.alice-assistant]
owner = "person:alice"
"#;

/// The password a careless operator put into a `[[repo]] url`. Invented for this file.
const CANARY: &str = "canary11aFetchPassword";

fn exograph_with(args: &[&str], env: &[(&str, &Path)]) -> Output {
    let mut command = Command::new(env!("CARGO_BIN_EXE_exograph"));
    command.args(args);
    for (name, value) in env {
        command.env(name, value);
    }
    command.output().expect("run exograph")
}

fn exograph(args: &[&str]) -> Output {
    exograph_with(args, &[])
}

/// Standard output and standard error of a finished command, as one text.
fn said(out: &Output) -> String {
    format!(
        "{}\n{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    )
}

fn root_with(config: &str) -> (tempfile::TempDir, TestRoot) {
    let tmp = tempfile::tempdir().unwrap();
    let t = TestRoot::with_config(tmp.path().join("root"), config);
    (tmp, t)
}

fn text_of(path: &Path) -> &str {
    path.to_str().expect("a UTF-8 path")
}

/// `exograph credential issue --as <who>`: the printed JSON, token included.
fn issue(root: &Path, who: &str) -> Value {
    let out = exograph(&["credential", "issue", "--root", text_of(root), "--as", who]);
    assert!(out.status.success(), "issue {who}: {}", said(&out));
    serde_json::from_slice(&out.stdout).unwrap()
}

/// The 64 hex digits after the id: the only secret part of a token.
fn secret_of(token: &str) -> &str {
    token.rsplit('_').next().unwrap()
}

/// Every file and symbolic link under `dir`, links not followed.
fn files_under(dir: &Path) -> Vec<PathBuf> {
    let mut found = Vec::new();
    let mut pending = vec![dir.to_path_buf()];
    while let Some(dir) = pending.pop() {
        for entry in std::fs::read_dir(&dir).unwrap() {
            let path = entry.unwrap().path();
            let meta = std::fs::symlink_metadata(&path).unwrap();
            if meta.is_dir() {
                pending.push(path);
            } else {
                found.push(path);
            }
        }
    }
    found.sort();
    found
}

/// The files under `dir` whose bytes hold `needle`, as paths relative to `dir`.
fn files_holding(dir: &Path, needle: &str) -> Vec<String> {
    let needle = needle.as_bytes();
    files_under(dir)
        .into_iter()
        .filter(|path| {
            let meta = std::fs::symlink_metadata(path).unwrap();
            meta.is_file()
                && std::fs::read(path)
                    .unwrap()
                    .windows(needle.len())
                    .any(|w| w == needle)
        })
        .map(|path| {
            path.strip_prefix(dir)
                .unwrap()
                .to_string_lossy()
                .into_owned()
        })
        .collect()
}

fn mode(path: &Path) -> u32 {
    std::fs::metadata(path).unwrap().permissions().mode() & 0o7777
}

fn is_lower_hex(text: &str) -> bool {
    text.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f'))
}

// ---------------------------------------------------------------------------
// At rest: only a hash
// ---------------------------------------------------------------------------

/// `exograph credential issue` prints the token once. The root keeps the SHA-256 of
/// the whole token and nothing else of it: no file under the root holds the secret half,
/// and `credential list` and `credential revoke` never print it.
#[test]
fn the_root_keeps_the_sha256_of_a_token_and_never_the_token() {
    let (_tmp, t) = root_with(ORG);
    let root = t.root.dir();
    let first = issue(root, "person:alice");
    let second = issue(root, "person:alice");
    let token = first["token"].as_str().unwrap();
    let id = first["id"].as_str().unwrap();

    // The shape: `exg_`, twelve hex digits of id, `_`, 64 hex digits (32 random bytes).
    let secret = secret_of(token);
    assert_eq!(token, format!("exg_{id}_{secret}"));
    assert!(id.len() == 12 && is_lower_hex(id), "{id}");
    assert!(secret.len() == 64 && is_lower_hex(secret));
    let other = second["token"].as_str().unwrap();
    assert_ne!(first["id"], second["id"]);
    assert_ne!(secret, secret_of(other));

    // The file: five keys, the hash of the token, mode 0600; nothing else is there.
    let dir = credential::credentials_dir(root);
    let file = dir.join(format!("{id}.json"));
    let stored: Value = serde_json::from_slice(&std::fs::read(&file).unwrap()).unwrap();
    let mut keys: Vec<&str> = stored
        .as_object()
        .unwrap()
        .keys()
        .map(String::as_str)
        .collect();
    keys.sort_unstable();
    assert_eq!(keys, ["chain", "created", "id", "token_sha256", "v"]);
    assert_eq!(stored["token_sha256"], sha256_hex(token.as_bytes()));
    let mut names: Vec<String> = files_under(&dir)
        .iter()
        .map(|p| p.file_name().unwrap().to_string_lossy().into_owned())
        .collect();
    names.sort();
    let mut want = vec![
        format!("{id}.json"),
        format!("{}.json", second["id"].as_str().unwrap()),
    ];
    want.sort();
    assert_eq!(names, want, "no temporary file is left behind");

    // Nowhere under the root, and in no later output of the command.
    assert_eq!(files_holding(root, secret), Vec::<String>::new());
    assert_eq!(files_holding(root, secret_of(other)), Vec::<String>::new());
    let listed = exograph(&["credential", "list", "--root", text_of(root)]);
    assert!(listed.status.success(), "{}", said(&listed));
    let revoked = exograph(&["credential", "revoke", "--root", text_of(root), id]);
    assert!(revoked.status.success(), "{}", said(&revoked));
    for out in [&listed, &revoked] {
        let text = said(out);
        assert!(text.contains(id), "{text}");
        assert!(
            !text.contains(secret) && !text.contains("token\""),
            "{text}"
        );
        assert!(!text.contains(secret_of(other)), "{text}");
        // Nor the stored hash: it is printed nowhere either.
        assert!(
            !text.contains(stored["token_sha256"].as_str().unwrap()),
            "{text}"
        );
    }
    assert_eq!(files_holding(root, secret), Vec::<String>::new());
}

/// What the file holds does not open the door: the stored hash presented as the secret
/// of a token is refused, as is the right secret under another credential's id.
#[test]
fn the_stored_hash_is_not_a_token() {
    let (_tmp, t) = root_with(ORG);
    let root = t.root.dir();
    let now = exograph::util::now_unix();
    let alice =
        credential::issue(&t.root, Chain::parse("person:alice").unwrap(), None, now).unwrap();
    let bob = credential::issue(&t.root, Chain::parse("person:bob").unwrap(), None, now).unwrap();
    assert!(credential::authenticate(root, &alice.token, now).is_some());

    let id = &alice.credential.id;
    let stored: Value = serde_json::from_slice(
        &std::fs::read(credential::credentials_dir(root).join(format!("{id}.json"))).unwrap(),
    )
    .unwrap();
    let hash = stored["token_sha256"].as_str().unwrap();
    for forged in [
        format!("exg_{id}_{hash}"),
        hash.to_string(),
        format!("exg_{id}_{}", sha256_hex(hash.as_bytes())),
        // Alice's secret under Bob's id, and the other way round.
        format!("exg_{}_{}", bob.credential.id, secret_of(&alice.token)),
        format!("exg_{id}_{}", secret_of(&bob.token)),
    ] {
        assert!(
            credential::authenticate(root, &forged, now).is_none(),
            "{forged}"
        );
    }
}

/// A token is compared whole: changing any one of the 64 digits of the secret, the
/// first as much as the last, is refused, and so is every other spelling of it.
#[test]
fn a_token_with_any_one_digit_changed_is_refused() {
    let (_tmp, t) = root_with(ORG);
    let root = t.root.dir();
    let now = exograph::util::now_unix();
    let issued =
        credential::issue(&t.root, Chain::parse("person:alice").unwrap(), None, now).unwrap();
    let token = issued.token.as_str();
    let start = token.len() - 64;
    for at in start..token.len() {
        let mut bytes = token.as_bytes().to_vec();
        bytes[at] = if bytes[at] == b'0' { b'1' } else { b'0' };
        let wrong = String::from_utf8(bytes).unwrap();
        assert!(
            credential::authenticate(root, &wrong, now).is_none(),
            "digit {} of the secret",
            at - start
        );
    }
    for wrong in [
        token.to_ascii_uppercase(),
        format!("exg_{}", token[4..].to_ascii_uppercase()),
        format!(" {token}"),
        format!("{token}\n"),
        format!("{token}\0"),
        format!("{token}0"),
        token[..token.len() - 1].to_string(),
        format!("Bearer {token}"),
    ] {
        assert!(
            credential::authenticate(root, &wrong, now).is_none(),
            "{wrong:?}"
        );
    }
    assert!(credential::authenticate(root, token, now).is_some());
}

// ---------------------------------------------------------------------------
// File modes
// ---------------------------------------------------------------------------

/// With the most permissive umask there is, `credentials/` is still created 0700 and
/// each file 0600, and a file rewritten by `credential revoke` keeps 0600: the mode is
/// given when the file is created, not set afterwards.
#[test]
fn credential_files_are_0600_in_a_0700_directory_under_umask_000() {
    let (_tmp, t) = root_with(ORG);
    let root = t.root.dir();
    let dir = credential::credentials_dir(root);
    let bin = env!("CARGO_BIN_EXE_exograph");
    let run = |args: &[&str]| -> Output {
        Command::new("sh")
            .args(["-c", "umask 000; exec \"$@\"", "sh", bin])
            .args(args)
            .output()
            .expect("run sh")
    };
    assert!(
        !dir.exists(),
        "nothing makes credentials/ before the first issue"
    );
    let out = run(&[
        "credential",
        "issue",
        "--root",
        text_of(root),
        "--as",
        "person:alice",
    ]);
    assert!(out.status.success(), "{}", said(&out));
    let issued: Value = serde_json::from_slice(&out.stdout).unwrap();
    let id = issued["id"].as_str().unwrap();
    let file = dir.join(format!("{id}.json"));
    assert_eq!(mode(&dir), 0o700);
    assert_eq!(mode(&file), 0o600);

    let out = run(&["credential", "revoke", "--root", text_of(root), id]);
    assert!(out.status.success(), "{}", said(&out));
    assert!(std::fs::read_to_string(&file).unwrap().contains("revoked"));
    assert_eq!(mode(&file), 0o600);
    assert_eq!(mode(&dir), 0o700);
    assert_eq!(files_under(&dir), vec![file]);
}

/// A `credentials/` that someone made, or loosened, is tightened to 0700 the next time
/// a credential is issued, and the new file is 0600 whatever the directory was.
#[test]
fn a_loose_credentials_directory_is_tightened_by_the_next_issue() {
    let (_tmp, t) = root_with(ORG);
    let root = t.root.dir();
    let dir = credential::credentials_dir(root);
    std::fs::create_dir(&dir).unwrap();
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o777)).unwrap();
    let issued = issue(root, "person:alice");
    assert_eq!(mode(&dir), 0o700);
    let file = dir.join(format!("{}.json", issued["id"].as_str().unwrap()));
    assert_eq!(mode(&file), 0o600);
}

/// `POST /credential/exchange` calls `credential::exchange`. The credential it makes is
/// stored as an issued one is: mode 0600, the hash only.
#[test]
fn an_exchanged_credential_is_stored_like_an_issued_one() {
    let (_tmp, t) = root_with(ORG);
    let root = t.root.dir();
    let now = exograph::util::now_unix();
    let parent =
        credential::issue(&t.root, Chain::parse("person:alice").unwrap(), None, now).unwrap();
    let child = credential::exchange(
        &t.root,
        &t.root.config,
        &parent.credential,
        "alice-assistant",
        now,
    )
    .unwrap();
    let file = credential::credentials_dir(root).join(format!("{}.json", child.credential.id));
    assert_eq!(mode(&file), 0o600);
    let stored: Value = serde_json::from_slice(&std::fs::read(&file).unwrap()).unwrap();
    assert_eq!(stored["token_sha256"], sha256_hex(child.token.as_bytes()));
    assert_eq!(stored["parent"], parent.credential.id.as_str());
    for token in [&parent.token, &child.token] {
        assert_eq!(files_holding(root, secret_of(token)), Vec::<String>::new());
    }
}

// ---------------------------------------------------------------------------
// Outside every vault, the index and the write log
// ---------------------------------------------------------------------------

/// A write made with a credential leaves a 16-digit reference in the write log and
/// nothing else of the credential anywhere: not the token, not its hash, and the id
/// only in `credentials/`.
///
/// Each role starts on a fresh root. The indexer sees its own write immediately.
/// For the reader we hold the lease separately in this process and run the vault
/// pass ourselves. This checks catalog readiness without testing server polling.
#[test]
fn a_write_with_a_credential_records_a_reference_and_no_secret() {
    check_credentialed_write(Role::Indexer);
    check_credentialed_write(Role::Reader);
}

fn check_credentialed_write(role: Role) {
    let (_tmp, t) = root_with(ORG);
    let root = t.root.dir();
    let now = exograph::util::now_unix();
    let issued =
        credential::issue(&t.root, Chain::parse("person:alice").unwrap(), None, now).unwrap();
    // The caller the HTTP layer attaches to a request that carried this token.
    let caller = credential::authenticate(root, &issued.token, now)
        .unwrap()
        .caller();
    let reference = issued.credential.log_ref();
    // Let the session take the fresh lease directly or keep it with a separate
    // indexer. Dropping and reacquiring can race a child inheriting the lock.
    let indexer = (role == Role::Reader).then(|| t.lease());
    let mut ctx = Ctx::open_as(t.root.clone(), Some(caller), true).unwrap();
    assert_eq!(ctx.role, role);
    let written = call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": "plans/juno.md", "title": "Juno", "observations": [
            {"category": "fact", "text": "zebra crossing", "provenance": "stated",
             "unsourced": "agent"}]}),
    )
    .unwrap();
    let id = issued.credential.id.as_str();
    let hash = sha256_hex(issued.token.as_bytes());
    let check_redaction = |text: &str| {
        assert!(!text.contains(secret_of(&issued.token)));
        assert!(!text.contains(&hash) && !text.contains(id));
    };
    let query = json!({"query": "zebra", "scope": ["notes"]});
    if let Some(lease) = indexer {
        let error = call_tool(&mut ctx, "search", &query).unwrap_err();
        check_redaction(&format!("{error} {}", error.to_json()));
        assert_eq!(error.code(), "not_indexed");
        sync_vault(&t.root, &lease).unwrap();
    }
    let found = call_tool(&mut ctx, "search", &query)
        .unwrap_or_else(|e| panic!("{role:?} search after indexing: {e}"));
    let loc = &found["hits"][0]["loc"];
    assert_eq!(loc["vault"], "person/alice");
    assert_eq!(loc["note"], "plans/juno.md");
    assert_eq!(
        loc["line_id"],
        written["written"][0]["line_id"].as_str().unwrap()
    );
    let status = call_tool(&mut ctx, "status", &json!({"verbosity": "detailed"})).unwrap();
    drop(ctx);

    for answer in [&written, &found, &status] {
        check_redaction(&answer.to_string());
    }
    assert_eq!(
        files_holding(root, secret_of(&issued.token)),
        Vec::<String>::new()
    );
    assert_eq!(
        files_holding(root, &hash),
        vec![format!("credentials/{id}.json")]
    );
    assert_eq!(
        files_holding(root, id),
        vec![format!("credentials/{id}.json")]
    );
    let logs = files_holding(root, &format!("\"credential\":\"{reference}\""));
    assert_eq!(logs.len(), 1, "{logs:?}");
    assert!(
        logs[0].starts_with("vaults/person/alice/.exograph/writes/"),
        "{logs:?}"
    );
}

/// `credentials/` is beside `vaults/`, not in one. A symbolic link planted in a vault
/// that points at the directory or at a credential file is not followed by the indexer
/// or by a tool, and no path spelled to climb out of the vault reaches it: no answer
/// and no index file holds the stored hash.
#[test]
fn no_tool_and_no_index_file_returns_the_credential_store() {
    let (_tmp, t) = root_with(ORG);
    let root = t.root.dir().to_path_buf();
    let now = exograph::util::now_unix();
    let issued =
        credential::issue(&t.root, Chain::parse("person:alice").unwrap(), None, now).unwrap();
    let id = issued.credential.id.clone();
    let hash = sha256_hex(issued.token.as_bytes());
    let dir = credential::credentials_dir(&root);
    let file = dir.join(format!("{id}.json"));
    let vaults = root.join("vaults");
    assert!(
        !dir.starts_with(&vaults) && dir.parent() == Some(root.as_path()),
        "credentials/ is a child of the root, beside vaults/"
    );

    let org = vaults.join("org");
    std::fs::write(org.join("real.md"), "# Real\n\n- [fact] heron #stated\n").unwrap();
    std::os::unix::fs::symlink("../../credentials", org.join("creds")).unwrap();
    std::os::unix::fs::symlink(&dir, org.join("creds-abs")).unwrap();
    std::os::unix::fs::symlink(format!("../../credentials/{id}.json"), org.join("leak.md"))
        .unwrap();
    std::os::unix::fs::symlink(&file, org.join("leak-abs.md")).unwrap();

    let lease = t.lease();
    sync_vault(&t.root, &lease).unwrap();
    drop(lease);
    let mut ctx = testkit::open(t.root.clone(), Some("alice".to_string()), false).unwrap();
    let absolute = file.to_string_lossy().into_owned();
    let mut calls: Vec<(&str, Value)> = vec![
        ("search", json!({"query": "token_sha256"})),
        (
            "search",
            json!({"query": "token_sha256", "scope": ["notes"]}),
        ),
        ("search", json!({"query": hash, "mode": "literal"})),
        ("search", json!({"query": "heron", "scope": ["notes"]})),
        ("map", json!({})),
        ("map", json!({"budget_tokens": 20000})),
        ("status", json!({"verbosity": "detailed"})),
        ("links", json!({"note": "leak.md"})),
    ];
    for note in [
        "leak.md".to_string(),
        "leak-abs.md".to_string(),
        format!("creds/{id}.json"),
        format!("creds-abs/{id}.json"),
        format!("../../credentials/{id}.json"),
        format!("../credentials/{id}.json"),
        format!("credentials/{id}.json"),
        absolute.clone(),
        format!("{id}.json"),
    ] {
        calls.push(("read", json!({"note": note})));
        calls.push(("read", json!({"vault": "org", "note": note})));
    }
    let mut served_real = false;
    for (tool, args) in &calls {
        let text = match call_tool(&mut ctx, tool, args) {
            Ok(answer) => answer.to_string(),
            Err(e) => format!("{e} {}", e.to_json()),
        };
        assert!(
            !text.contains(&hash) && !text.contains("token_sha256\""),
            "{tool} {args}: {text}"
        );
        served_real |= text.contains("real.md");
    }
    assert!(served_real, "the vault itself is indexed and served");
    assert_eq!(
        files_holding(&root, &hash),
        vec![format!("credentials/{id}.json")],
        "the index holds no copy"
    );
}

// ---------------------------------------------------------------------------
// The HTTP server: where a token is accepted, and what a refusal tells
// ---------------------------------------------------------------------------

/// One `exograph serve --http 127.0.0.1:0`, stopped when dropped. Everything it writes
/// to standard error is kept.
struct Server {
    child: Child,
    addr: String,
    log: Arc<Mutex<String>>,
}

impl Server {
    fn start(root: &Path) -> Server {
        Server::try_start(root).expect("the server says where it listens")
    }

    /// `None` when the server ends without saying where it listens.
    fn try_start(root: &Path) -> Option<Server> {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root", text_of(root), "--http", "127.0.0.1:0"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve --http");
        let log = Arc::new(Mutex::new(String::new()));
        let (tx, rx) = std::sync::mpsc::channel();
        let err = child.stderr.take().unwrap();
        let kept = log.clone();
        std::thread::spawn(move || {
            for line in BufReader::new(err).lines() {
                let Ok(line) = line else { break };
                if let Some(rest) = line.split(" over HTTP at http://").nth(1) {
                    let _ = tx.send(rest.trim_end_matches("/mcp").to_string());
                }
                let mut kept = kept.lock().unwrap();
                kept.push_str(&line);
                kept.push('\n');
            }
        });
        // The sender goes when the server's standard error closes, so a server that
        // ends at once is not waited for.
        match rx.recv_timeout(ANSWER) {
            Ok(addr) => Some(Server { child, addr, log }),
            Err(_) => {
                let _ = child.kill();
                let _ = child.wait();
                None
            }
        }
    }

    /// One request; the status, the whole answer, and how long it took.
    fn send(
        &self,
        method: &str,
        path: &str,
        headers: &[String],
        body: &str,
    ) -> (u16, String, Duration) {
        let started = Instant::now();
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(ANSWER)).unwrap();
        let mut head = format!(
            "{method} {path} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Length: {}\r\n",
            self.addr,
            body.len()
        );
        for header in headers {
            head.push_str(header);
            head.push_str("\r\n");
        }
        head.push_str("\r\n");
        head.push_str(body);
        stream.write_all(head.as_bytes()).unwrap();
        let mut answer = String::new();
        let _ = stream.read_to_string(&mut answer);
        let status = answer
            .split_whitespace()
            .nth(1)
            .and_then(|s| s.parse().ok())
            .unwrap_or(0);
        (status, answer, started.elapsed())
    }

    fn get(&self, path: &str, headers: &[String]) -> (u16, String, Duration) {
        self.send("GET", path, headers, "")
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// The server takes a token from `Authorization: Bearer` and from nowhere else: in the
/// query string, a cookie, another header or another scheme it is a request without a
/// credential. Every refusal is the same 401, does not repeat what was presented, and
/// takes at least the 100 ms floor whether the id is unknown or the secret is wrong, so
/// the time of a refusal does not say which check failed. An exchanged token is given
/// once, in the answer. Nothing the server logs holds a token, and nothing it writes
/// under the root does.
#[test]
fn the_server_takes_a_token_only_from_the_authorization_header() {
    let (_tmp, t) = root_with(ORG);
    let root = t.root.dir();
    let issued = issue(root, "person:alice");
    let token = issued["token"].as_str().unwrap();
    let id = issued["id"].as_str().unwrap();
    let secret = secret_of(token);
    let server = Server::start(root);
    let bearer = format!("Authorization: Bearer {token}");

    // The right header: authenticated, and then there is no such path.
    let (status, answer, _) = server.get("/nope", std::slice::from_ref(&bearer));
    assert_eq!(status, 404, "{answer}");

    let wrong_secret = format!("exg_{id}_{}", "0".repeat(64));
    let unknown_id = format!("exg_000000000000_{secret}");
    let floor = Duration::from_millis(100);
    let attempts: Vec<(String, Vec<String>)> = vec![
        (format!("/nope?token={token}"), vec![]),
        (format!("/nope?access_token={token}"), vec![]),
        (format!("/mcp?authorization=Bearer%20{token}"), vec![]),
        ("/nope".to_string(), vec![format!("Cookie: token={token}")]),
        ("/nope".to_string(), vec![format!("X-Api-Key: {token}")]),
        (
            "/nope".to_string(),
            vec![format!("Proxy-Authorization: Bearer {token}")],
        ),
        (
            "/nope".to_string(),
            vec![format!("Authorization: Token {token}")],
        ),
        ("/nope".to_string(), vec![format!("Authorization: {token}")]),
        (
            "/nope".to_string(),
            vec![format!("Authorization: Bearer {wrong_secret}")],
        ),
        (
            "/nope".to_string(),
            vec![format!("Authorization: Bearer {unknown_id}")],
        ),
    ];
    // Side by side: each refusal waits out the floor.
    let answers: Vec<(u16, String, Duration)> = std::thread::scope(|scope| {
        let asked: Vec<_> = attempts
            .iter()
            .map(|(path, headers)| scope.spawn(|| server.get(path, headers)))
            .collect();
        asked.into_iter().map(|a| a.join().unwrap()).collect()
    });
    let mut bodies = Vec::new();
    for ((path, headers), (status, answer, took)) in attempts.iter().zip(&answers) {
        assert_eq!(*status, 401, "{path} {headers:?}: {answer}");
        assert!(!answer.contains(secret), "{path} {headers:?}: {answer}");
        assert!(*took >= floor, "{path} {headers:?} was refused in {took:?}");
        bodies.push(answer.split("\r\n\r\n").nth(1).unwrap_or(""));
    }
    assert!(
        bodies.iter().all(|body| body == &bodies[0]) && !bodies[0].is_empty(),
        "every refusal has the same body: {bodies:?}"
    );

    // The right token still gets in after the refusals, and is exchanged for another.
    let (status, answer, _) = server.send(
        "POST",
        "/credential/exchange",
        std::slice::from_ref(&bearer),
        r#"{"agent":"alice-assistant"}"#,
    );
    assert_eq!(status, 200, "{answer}");
    let body = answer.split("\r\n\r\n").nth(1).unwrap_or("");
    let child: Value = serde_json::from_str(body.trim()).unwrap();
    let child_token = child["token"].as_str().unwrap().to_string();
    let child_file =
        credential::credentials_dir(root).join(format!("{}.json", child["id"].as_str().unwrap()));
    assert_eq!(mode(&child_file), 0o600);
    let (status, answer, _) =
        server.get("/nope", &[format!("Authorization: Bearer {child_token}")]);
    assert_eq!(status, 404, "{answer}");

    let log = server.log.clone();
    drop(server);
    let log = log.lock().unwrap().clone();
    assert!(log.contains(" over HTTP at http://"), "{log}");
    assert!(log.contains("exchanged for"), "{log}");
    assert!(!log.contains("exg_"), "{log}");
    for secret in [secret, secret_of(&child_token)] {
        assert!(!log.contains(secret), "{log}");
        assert_eq!(files_holding(root, secret), Vec::<String>::new());
    }
}

/// The command makes `credentials/` 0700 and each file 0600, and the server reads them
/// without looking at either mode. If the directory is later left writable by other
/// users of the machine (a restore, a mounted volume, a chmod), any of them can put a
/// file there that names a chain and the hash of a token of their own choosing. A
/// server should not take its credentials from a place others can write: it should
/// refuse to serve, or not honour what it finds there. On this commit it serves, says
/// nothing, and exchanges the planted token for one that acts as `person:alice`.
#[test]
#[ignore = "audit P0 finding P0-11a-2: the modes of credentials/ are never checked on load; a file planted in a world-writable credentials/ authenticates"]
fn a_credential_planted_in_a_world_writable_store_does_not_authenticate() {
    let (_tmp, t) = root_with(ORG);
    let root = t.root.dir();
    issue(root, "person:bob");
    let dir = credential::credentials_dir(root);
    assert_eq!(mode(&dir), 0o700);
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o777)).unwrap();

    // What another user can now do, knowing no token: no secret is needed to write
    // the SHA-256 of a token one made up.
    let planted_token = format!("exg_aaaaaaaaaaaa_{}", "0".repeat(64));
    let planted = dir.join("aaaaaaaaaaaa.json");
    let text = json!({"v": 1, "id": "aaaaaaaaaaaa", "chain": "person:alice",
        "created": "2026-12-12T00:00:00Z",
        "token_sha256": sha256_hex(planted_token.as_bytes())});
    std::fs::write(&planted, format!("{text}\n")).unwrap();
    std::fs::set_permissions(&planted, std::fs::Permissions::from_mode(0o666)).unwrap();

    // Refusing to serve from such a store is a correct answer too.
    let modes = format!(
        "credentials/ was mode {:o} and the file {:o} when the server started",
        mode(&dir),
        mode(&planted)
    );
    let Some(server) = Server::try_start(root) else {
        return;
    };
    let (status, answer, _) = server.send(
        "POST",
        "/credential/exchange",
        &[format!("Authorization: Bearer {planted_token}")],
        r#"{"agent":"alice-assistant"}"#,
    );
    let log = server.log.clone();
    drop(server);
    let body = answer.split("\r\n\r\n").nth(1).unwrap_or("").trim();
    let chain = serde_json::from_str::<Value>(body)
        .map(|v| v["chain"].to_string())
        .unwrap_or_default();
    let log: Vec<String> = log
        .lock()
        .unwrap()
        .lines()
        .filter(|line| line.contains("credential"))
        .map(str::to_string)
        .collect();
    assert_eq!(
        status, 401,
        "the planted file was honoured ({modes}); the server answered {status} and \
         issued a token for the chain {chain}; it logged {log:?}"
    );
}

// ---------------------------------------------------------------------------
// Mirror fetches: a password in a repository URL
// ---------------------------------------------------------------------------

/// Serves the files under `dir` over HTTP on 127.0.0.1, one request to a connection,
/// until dropped: enough for git's "dumb" HTTP transport to clone from. It asks for no
/// credential, so git never has to send the one in the URL.
struct Files {
    addr: String,
    stop: Arc<AtomicBool>,
    thread: Option<std::thread::JoinHandle<()>>,
}

impl Files {
    fn serve(dir: PathBuf) -> Files {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = listener.local_addr().unwrap().to_string();
        let stop = Arc::new(AtomicBool::new(false));
        let stopped = stop.clone();
        let thread = std::thread::spawn(move || {
            for stream in listener.incoming() {
                if stopped.load(Ordering::SeqCst) {
                    break;
                }
                if let Ok(stream) = stream {
                    Files::answer(stream, &dir);
                }
            }
        });
        Files {
            addr,
            stop,
            thread: Some(thread),
        }
    }

    fn answer(mut stream: TcpStream, dir: &Path) {
        let _ = stream.set_read_timeout(Some(Duration::from_secs(10)));
        let mut head = Vec::new();
        let mut byte = [0u8; 1];
        while !head.ends_with(b"\r\n\r\n") && head.len() < 16 * 1024 {
            match stream.read(&mut byte) {
                Ok(1) => head.push(byte[0]),
                _ => return,
            }
        }
        let head = String::from_utf8_lossy(&head);
        let target = head.split_whitespace().nth(1).unwrap_or("/");
        let path = target.split('?').next().unwrap_or("/");
        let body = if path.contains("..") {
            None
        } else {
            std::fs::read(dir.join(path.trim_start_matches('/'))).ok()
        };
        let (status, body) = match body {
            Some(body) => ("200 OK", body),
            None => ("404 Not Found", b"not found\n".to_vec()),
        };
        let _ = stream.write_all(
            format!(
                "HTTP/1.1 {status}\r\nContent-Type: application/octet-stream\r\n\
                 Content-Length: {}\r\nConnection: close\r\n\r\n",
                body.len()
            )
            .as_bytes(),
        );
        let _ = stream.write_all(&body);
    }
}

impl Drop for Files {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        let _ = TcpStream::connect(&self.addr);
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}

/// A repository with one commit under `<base>/www/demo`, ready to be cloned over dumb
/// HTTP as `/demo/.git`.
fn upstream(base: &Path) -> PathBuf {
    let www = base.join("www");
    let mut repo = TestRepo::init(www.join("demo"));
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    repo.commit("first");
    repo.git(&["update-server-info"]);
    www
}

/// A root whose one repository is fetched from `url`.
fn root_fetching(base: &Path, url: &str) -> TestRoot {
    TestRoot::with_config(
        base.join("root"),
        &format!("{ORG}\n[[repo]]\nid = \"demo\"\nurl = {url:?}\n"),
    )
}

/// A local address nothing listens on.
fn closed_address() -> String {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    listener.local_addr().unwrap().to_string()
}

fn sync(root: &Path, env: &[(&str, &Path)]) -> Output {
    exograph_with(&["sync", "--root", text_of(root)], env)
}

/// The config takes `https://user:password@host/...` as a clone URL (the repository id
/// is derived without the credentials). After one `exograph sync` the password should
/// be where the operator put it and nowhere else. On this commit it is also in the
/// mirror's git config, which git writes 0644 under directories 0755, and in the
/// index catalog (`repo.url`).
#[test]
#[ignore = "audit P0 finding P0-11a-1: a password in a [[repo]] url is copied in plaintext into mirrors/<id>.git/config and the index catalog"]
fn a_password_in_a_repository_url_stays_in_the_config() {
    let tmp = tempfile::tempdir().unwrap();
    let files = Files::serve(upstream(tmp.path()));
    let url = format!("http://fetchuser:{CANARY}@{}/demo/.git", files.addr);
    let t = root_fetching(tmp.path(), &url);
    let root = t.root.dir();

    let out = sync(root, &[]);
    assert!(out.status.success(), "the clone works: {}", said(&out));
    let report: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(report["repos"][0]["cloned"], true, "{report}");
    drop(files);

    let holding = files_holding(root, CANARY);
    let modes: Vec<String> = holding
        .iter()
        .map(|rel| format!("{rel} (mode {:o})", mode(&root.join(rel))))
        .collect();
    assert_eq!(
        holding,
        vec!["exograph.toml".to_string()],
        "the password is at rest in: {modes:?}"
    );
}

/// The same password should not be on the command line of a process, where `ps` shows
/// it to every user of the machine for as long as a clone or a fetch runs. On this
/// commit the whole URL is an argument of `git clone`, `git fetch` and `git ls-remote`.
/// A stand-in `git` first on `PATH` records its arguments and runs the real one.
#[test]
#[ignore = "audit P0 finding P0-11a-1: a password in a [[repo]] url is passed to git on its command line, visible in ps"]
fn a_password_in_a_repository_url_is_not_on_a_command_line() {
    let tmp = tempfile::tempdir().unwrap();
    let url = format!("http://fetchuser:{CANARY}@{}/demo/.git", closed_address());
    let t = root_fetching(tmp.path(), &url);

    let real = std::env::split_paths(&std::env::var_os("PATH").unwrap())
        .map(|dir| dir.join("git"))
        .find(|path| path.is_file())
        .expect("git is on PATH");
    let bin = tmp.path().join("bin");
    std::fs::create_dir(&bin).unwrap();
    let stand_in = bin.join("git");
    std::fs::write(
        &stand_in,
        "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$AUDIT_11A_ARGV\"\nexec \"$AUDIT_11A_GIT\" \"$@\"\n",
    )
    .unwrap();
    std::fs::set_permissions(&stand_in, std::fs::Permissions::from_mode(0o755)).unwrap();
    let mut path = vec![bin.clone()];
    path.extend(std::env::split_paths(&std::env::var_os("PATH").unwrap()));
    let path = PathBuf::from(std::env::join_paths(path).unwrap());
    let argv = tmp.path().join("argv.log");

    // Nothing listens at the address: the sync fails, after git was started.
    let out = sync(
        t.root.dir(),
        &[
            ("PATH", &path),
            ("AUDIT_11A_ARGV", &argv),
            ("AUDIT_11A_GIT", &real),
        ],
    );
    assert!(!out.status.success(), "{}", said(&out));
    let recorded = std::fs::read_to_string(&argv).expect("the stand-in git ran");
    assert!(recorded.contains("clone"), "{recorded}");
    let leaking: Vec<String> = recorded
        .lines()
        .filter(|line| line.contains(CANARY))
        .map(|line| line.replace(text_of(tmp.path()), "<tmp>"))
        .collect();
    assert_eq!(
        leaking,
        Vec::<String>::new(),
        "git command lines that hold the password"
    );
}

/// A URL the config cannot derive an id from is refused. The message should name the
/// repository without its password. On the audited commit it quoted the whole URL: to the
/// terminal and standard output of every command, and, when the file is edited under a
/// running hosted server, into the server's log on each request (finding P0-11a-1).
#[test]
fn a_config_error_does_not_quote_the_password_of_a_url() {
    let tmp = tempfile::tempdir().unwrap();
    let root = tmp.path().join("root");
    std::fs::create_dir(&root).unwrap();
    std::fs::write(
        root.join("exograph.toml"),
        format!("{ORG}\n[[repo]]\nurl = \"https://fetchuser:{CANARY}@git.example.invalid\"\n"),
    )
    .unwrap();
    let out = exograph(&[
        "call",
        "--root",
        text_of(&root),
        "--as",
        "person:alice",
        "status",
    ]);
    assert!(!out.status.success(), "the config is refused");
    let text = said(&out);
    assert!(text.contains("cannot derive a repository id"), "{text}");
    assert!(!text.contains(CANARY), "{text}");
}

/// What does hold on this commit, with the git of this machine: when a clone or a fetch
/// of such a URL fails, git's own message names the URL without its credentials, so the
/// password is not in the report of `exograph sync`, which is also the message the index
/// keeps for the failure, and not in what `status` answers. (This rests on git: the
/// server passes the first lines of git's standard error through as they are.)
#[test]
fn a_failed_fetch_reports_the_url_without_its_password() {
    let tmp = tempfile::tempdir().unwrap();
    let files = Files::serve(upstream(tmp.path()));
    // No such repository on a server that answers, then no server at all.
    let missing = format!("http://fetchuser:{CANARY}@{}/absent/.git", files.addr);
    let refused = format!("http://fetchuser:{CANARY}@{}/demo/.git", closed_address());
    for (name, url) in [("missing", missing), ("refused", refused)] {
        let t = root_fetching(&tmp.path().join(name), &url);
        let root = t.root.dir();
        let out = sync(root, &[]);
        let text = said(&out);
        assert!(!out.status.success(), "{name}: {text}");
        let report: Value = serde_json::from_slice(&out.stdout).unwrap();
        let error = report["repos"][0]["error"].as_str().unwrap_or_default();
        assert!(error.contains("git clone failed"), "{name}: {text}");
        assert!(!text.contains(CANARY), "{name}: {text}");
        for args in ["{}", r#"{"verbosity":"detailed"}"#, r#"{"repo":["demo"]}"#] {
            let status = exograph(&[
                "call",
                "--root",
                text_of(root),
                "--as",
                "person:alice",
                "status",
                args,
            ]);
            let answer = said(&status);
            assert!(status.status.success(), "{name} {args}: {answer}");
            assert!(!answer.contains(CANARY), "{name} {args}: {answer}");
        }
    }
    drop(files);
}
