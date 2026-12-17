//! Audit P1, check 1.2, run B (tag 02b): concurrency by stress. Written against commit
//! b0ae803.
//!
//! Many callers at once, on one root: threads of this process each with a session of
//! its own (the `exograph::mcp::call_tool` path), several `exograph serve` processes
//! over stdio, `exograph call` and `exograph sync` processes, and many HTTP clients of
//! one hosted server. They mix `note_append`, `read`, `search`, `status` and sync on
//! the same notes and on different vaults. Each test then checks, from the files:
//!
//! - no hang: every caller finishes before a generous deadline. A caller that does not
//!   is reported by name with the last call it started, and the test stops with a
//!   message that starts with `HANG`. On macOS the test also saves a stack sample of
//!   the stuck process (`sample`) and prints where it is;
//! - no lost write: every write that was answered with a write id is in its note
//!   exactly once, and every write that was refused is not in it;
//! - no duplicate write id, and every write id is in a write log exactly once;
//! - no answer that contradicts the files: every checksum a `read` or a `search`
//!   served is one the note really had, and a `read`'s text has the checksum it was
//!   served with; once the callers stop, `search` finds every write at the note's
//!   current checksum and line.
//!
//! The tests that are not ignored are hostile or stress cases the code handles
//! correctly; they are evidence for a pass and must stay green. A test marked
//! `#[ignore = "audit P1 finding <id>: ..."]` asserts the CORRECT behaviour and fails on
//! this commit: it is the reproducer of that finding. The two tests
//! `a_reader_is_not_answered_internal_while_the_first_index_is_created` and
//! `a_reader_is_not_answered_internal_while_a_deleted_index_is_rebuilt` are the same
//! kind of reproducer for a finding of tier P0 that this run met again (P0-06b-1). They
//! were ignored until that finding was fixed and now run in the normal suite. A test
//! marked
//! `#[ignore = "audit P1 evidence, slow: ..."]` passes, and is ignored only because it
//! takes longer than about two seconds.
//!
//! ```text
//! cargo test --locked --test audit_p1_02b
//! cargo test --locked --test audit_p1_02b -- --ignored
//! ```

#![cfg(unix)]

use std::collections::{BTreeMap, BTreeSet};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{Receiver, channel};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, sync_all};
use exograph::util::note_checksum;
use serde_json::{Value, json};

/// How long one answer, or one settled state, may take beyond the planned length of a
/// run. Generous: the machine is shared, and a write may wait 30 seconds for the root
/// lock before it gives up.
const PATIENCE: Duration = Duration::from_secs(120);

/// Two people in one team. Each writes to `org`, to `team/platform` and to their own
/// vault. A hosted server commits every second, and an indexer polls every second.
const CONFIG: &str = "schema = 2\norganisation = \"larkspur\"\n\n[people.alice]\nteams = [\"platform\"]\n\n[people.bob]\nteams = [\"platform\"]\n\n[fetch]\npoll_seconds = 1\n\n[hosted]\ncommit_seconds = 1\n";

/// The notes every caller writes to: the same note in two shared vaults.
const SHARED: [(&str, &str); 2] = [("team/platform", "hot/shared.md"), ("org", "hot/org.md")];

fn root_in(dir: &Path) -> TestRoot {
    TestRoot::with_config(dir.join("root"), CONFIG)
}

fn observation(text: &str) -> Value {
    json!({"category": "fact", "text": text, "provenance": "stated", "unsourced": "the audit"})
}

fn exograph(args: &[&str]) -> std::process::Output {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .output()
        .expect("run exograph")
}

// ---------------------------------------------------------------------------
// One interface over the three ways of calling a tool
// ---------------------------------------------------------------------------

/// A tool answer: the structured result, or the error object (`code`, `message`).
type Answer = Result<Value, Value>;

trait Caller {
    fn call(&mut self, tool: &str, args: Value) -> Answer;
}

/// A session of this process.
struct InProcess(Ctx);

impl Caller for InProcess {
    fn call(&mut self, tool: &str, args: Value) -> Answer {
        call_tool(&mut self.0, tool, &args)
            .map_err(|e| json!({"code": e.code(), "message": e.to_string()}))
    }
}

/// `exograph call --as person:<who>`: one process per call.
struct OneShot {
    root: PathBuf,
    who: String,
}

impl Caller for OneShot {
    fn call(&mut self, tool: &str, args: Value) -> Answer {
        let out = exograph(&[
            "call",
            "--root",
            self.root.to_str().unwrap(),
            "--as",
            &format!("person:{}", self.who),
            tool,
            &args.to_string(),
        ]);
        let parsed: Value = serde_json::from_slice(&out.stdout).unwrap_or_else(|_| {
            json!({"error": {"code": "transport", "message": String::from_utf8_lossy(&out.stderr)}})
        });
        if out.status.success() {
            Ok(parsed)
        } else {
            Err(parsed["error"].clone())
        }
    }
}

// ---------------------------------------------------------------------------
// What the callers saw
// ---------------------------------------------------------------------------

/// A write that was answered with a write id.
#[derive(Debug, Clone)]
struct Landed {
    vault: String,
    note: String,
    token: String,
    write_id: String,
    checksum: String,
}

/// A checksum some answer served for a note, with the text when it was a `read`.
#[derive(Debug, Clone)]
struct Seen {
    vault: String,
    note: String,
    checksum: String,
    text: Option<String>,
    by: &'static str,
}

#[derive(Debug, Default)]
struct Ledger {
    landed: Vec<Landed>,
    /// Writes refused with an error that says nothing was written: `(vault, note,
    /// token, code)`.
    refused: Vec<(String, String, String, String)>,
    /// Writes whose outcome the caller cannot know (a transport failure, `internal`).
    unknown: Vec<(String, String, String, String)>,
    seen: Vec<Seen>,
    /// Calls that should not fail and did.
    errors: Vec<String>,
    calls: BTreeMap<&'static str, u64>,
    slowest: Duration,
    /// The role (`indexer` or `reader`) each `status` answered, with when.
    roles: Vec<(Instant, String)>,
    /// Set when the server went away (a transport error): the caller stops.
    gone: bool,
}

impl Ledger {
    fn merge(&mut self, other: Ledger) {
        self.landed.extend(other.landed);
        self.refused.extend(other.refused);
        self.unknown.extend(other.unknown);
        self.seen.extend(other.seen);
        self.errors.extend(other.errors);
        for (k, v) in other.calls {
            *self.calls.entry(k).or_default() += v;
        }
        self.slowest = self.slowest.max(other.slowest);
        self.roles.extend(other.roles);
    }
}

/// The last call each caller started, for the message of a hang.
#[derive(Clone, Default)]
struct Progress(Arc<Mutex<BTreeMap<String, (Instant, String)>>>);

impl Progress {
    fn mark(&self, who: &str, what: String) {
        self.0
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .insert(who.to_string(), (Instant::now(), what));
    }

    fn report(&self) -> String {
        let now = Instant::now();
        self.0
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .iter()
            .map(|(who, (at, what))| {
                format!(
                    "  {who}: {what} (started {:.1}s ago)\n",
                    (now - *at).as_secs_f64()
                )
            })
            .collect()
    }
}

/// A small deterministic random source, so that a run can be repeated.
struct Dice(u64);

impl Dice {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }

    fn below(&mut self, n: u64) -> u64 {
        self.next() % n
    }
}

/// What one caller does: who it is (for the vault it owns) and its name.
struct Worker {
    name: String,
    person: String,
    seed: u64,
}

impl Worker {
    fn own_vault(&self) -> String {
        format!("person/{}", self.person)
    }

    /// A note to write to: one of the shared notes, or one of three notes of this
    /// caller in its own vault.
    fn pick_note(&self, dice: &mut Dice) -> (String, String) {
        match dice.below(5) {
            0 | 1 => {
                let (v, n) = SHARED[dice.below(2) as usize];
                (v.to_string(), n.to_string())
            }
            2 => (
                self.own_vault(),
                format!("mine/{}-{}.md", self.name, dice.below(3)),
            ),
            3 => (
                "team/platform".to_string(),
                format!("team/{}-{}.md", self.name, dice.below(2)),
            ),
            _ => (self.own_vault(), "hot/person.md".to_string()),
        }
    }
}

fn code_of(error: &Value) -> String {
    error["code"].as_str().unwrap_or("?").to_string()
}

/// One write of a unique token to `vault`/`note`, reading the checksum first with the
/// `read` tool and trying again while another writer gets in first.
fn append(
    caller: &mut dyn Caller,
    ledger: &mut Ledger,
    vault: &str,
    note: &str,
    token: &str,
    deadline: Instant,
) {
    let mut tries = 0;
    loop {
        tries += 1;
        let mut args = json!({"vault": vault, "note": note, "observations": [observation(token)]});
        match caller.call("read", json!({"vault": vault, "note": note})) {
            Ok(answer) => {
                let sum = answer["loc"]["checksum"].as_str().unwrap_or("").to_string();
                ledger.seen.push(Seen {
                    vault: vault.into(),
                    note: note.into(),
                    checksum: sum.clone(),
                    text: answer["text"].as_str().map(str::to_string),
                    by: "read",
                });
                args["expected_checksum"] = json!(sum);
            }
            Err(e) if code_of(&e) == "not_found" => {
                args["title"] = json!(format!("Note {note}"));
            }
            Err(e) => {
                ledger.gone |= code_of(&e) == "transport";
                ledger
                    .errors
                    .push(format!("read {vault}/{note} before a write: {e}"));
                return;
            }
        }
        *ledger.calls.entry("note_append").or_default() += 1;
        match caller.call("note_append", args) {
            Ok(answer) => {
                ledger.landed.push(Landed {
                    vault: vault.into(),
                    note: note.into(),
                    token: token.into(),
                    write_id: answer["write_id"].as_str().unwrap_or("").to_string(),
                    checksum: answer["checksum"].as_str().unwrap_or("").to_string(),
                });
                return;
            }
            Err(e) => {
                let code = code_of(&e);
                let retry = matches!(
                    code.as_str(),
                    "stale_checksum" | "invalid_argument" | "not_found" | "busy"
                );
                if retry && tries < 200 && Instant::now() < deadline {
                    continue;
                }
                let entry = (vault.into(), note.into(), token.into(), e.to_string());
                ledger.gone |= code == "transport";
                if retry || code == "refused" {
                    ledger.refused.push(entry);
                } else {
                    ledger.unknown.push(entry);
                }
                return;
            }
        }
    }
}

/// The mixed load of one caller until `until`: writes to shared and own notes, reads,
/// searches for its own earlier writes, status.
fn work(
    caller: &mut dyn Caller,
    me: &Worker,
    until: Instant,
    progress: &Progress,
    max_ops: usize,
) -> Ledger {
    let mut ledger = Ledger::default();
    let mut dice = Dice(me.seed | 1);
    let deadline = until + PATIENCE;
    let mut i = 0;
    while Instant::now() < until && i < max_ops && !ledger.gone {
        i += 1;
        let started = Instant::now();
        match dice.below(10) {
            0..=4 => {
                let (vault, note) = me.pick_note(&mut dice);
                let token = format!("zq{}x{i}k{}", me.name.replace('-', ""), dice.below(1 << 30));
                progress.mark(&me.name, format!("note_append {vault}/{note} {token}"));
                append(caller, &mut ledger, &vault, &note, &token, deadline);
            }
            5 | 6 => {
                let (vault, note) = me.pick_note(&mut dice);
                progress.mark(&me.name, format!("read {vault}/{note}"));
                *ledger.calls.entry("read").or_default() += 1;
                match caller.call("read", json!({"vault": vault, "note": note})) {
                    Ok(answer) => ledger.seen.push(Seen {
                        vault,
                        note,
                        checksum: answer["loc"]["checksum"].as_str().unwrap_or("").into(),
                        text: answer["text"].as_str().map(str::to_string),
                        by: "read",
                    }),
                    Err(e) if code_of(&e) == "not_found" => {}
                    Err(e) => {
                        ledger.gone |= code_of(&e) == "transport";
                        ledger.errors.push(format!("read {vault}/{note}: {e}"));
                    }
                }
            }
            7 | 8 => {
                let query = match ledger.landed.last() {
                    Some(l) => l.token.clone(),
                    None => "observations".to_string(),
                };
                progress.mark(&me.name, format!("search {query}"));
                *ledger.calls.entry("search").or_default() += 1;
                match caller.call("search", json!({"query": query})) {
                    Ok(answer) => {
                        for hit in answer["hits"].as_array().into_iter().flatten() {
                            let loc = &hit["loc"];
                            if let (Some(vault), Some(note), Some(sum)) = (
                                loc["vault"].as_str(),
                                loc["note"].as_str(),
                                loc["checksum"].as_str(),
                            ) {
                                ledger.seen.push(Seen {
                                    vault: vault.into(),
                                    note: note.into(),
                                    checksum: sum.into(),
                                    text: None,
                                    by: "search",
                                });
                            }
                        }
                    }
                    // A reader whose index has not caught up yet says so.
                    Err(e) if matches!(code_of(&e).as_str(), "not_indexed" | "not_found") => {}
                    Err(e) => {
                        ledger.gone |= code_of(&e) == "transport";
                        ledger.errors.push(format!("search {query}: {e}"));
                    }
                }
            }
            _ => {
                progress.mark(&me.name, "status".to_string());
                *ledger.calls.entry("status").or_default() += 1;
                match caller.call("status", json!({})) {
                    Ok(answer) => ledger.roles.push((
                        Instant::now(),
                        answer["server"]["role"].as_str().unwrap_or("").to_string(),
                    )),
                    Err(e) => {
                        ledger.gone |= code_of(&e) == "transport";
                        ledger.errors.push(format!("status: {e}"));
                    }
                }
            }
        }
        ledger.slowest = ledger.slowest.max(started.elapsed());
    }
    progress.mark(&me.name, "finished".to_string());
    ledger
}

// ---------------------------------------------------------------------------
// Waiting with a deadline, and a stack sample when it passes
// ---------------------------------------------------------------------------

/// Saves a stack sample of process `pid` with macOS's `sample`, and returns where it
/// is with its first lines that name exograph. Empty where `sample` is missing.
fn stack_sample(pid: u32, dir: &Path) -> String {
    let file = dir.join(format!("sample-{pid}.txt"));
    let ran = Command::new("sample")
        .arg(pid.to_string())
        .arg("2")
        .arg("-file")
        .arg(&file)
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status();
    match ran {
        Ok(s) if s.success() => {
            let text = std::fs::read_to_string(&file).unwrap_or_default();
            let lines: Vec<&str> = text
                .lines()
                .filter(|l| l.contains("exograph") || l.contains("Thread_"))
                .take(80)
                .collect();
            format!(
                "stack sample of pid {pid} saved at {}:\n{}",
                file.display(),
                lines.join("\n")
            )
        }
        _ => format!("no stack sample of pid {pid} (`sample` is not available here)"),
    }
}

/// Waits for `count` results on `done`. On a hang, panics with `HANG`, the callers
/// that have not finished, their last calls, and stack samples of `pids` (this
/// process first).
fn collect(
    done: &Receiver<(String, Ledger)>,
    count: usize,
    by: Instant,
    progress: &Progress,
    pids: &[u32],
    dir: &Path,
) -> Ledger {
    let mut all = Ledger::default();
    let mut finished = BTreeSet::new();
    while finished.len() < count {
        match done.recv_timeout(by.saturating_duration_since(Instant::now())) {
            Ok((who, ledger)) => {
                finished.insert(who);
                all.merge(ledger);
            }
            Err(_) => {
                let mut samples = vec![stack_sample(std::process::id(), dir)];
                samples.extend(pids.iter().map(|&p| stack_sample(p, dir)));
                panic!(
                    "HANG: {} of {count} callers had not finished {}s after the run should have ended.\n\
                     Finished: {finished:?}\nLast call of each caller:\n{}\n{}",
                    count - finished.len(),
                    PATIENCE.as_secs(),
                    progress.report(),
                    samples.join("\n\n")
                );
            }
        }
    }
    all
}

// ---------------------------------------------------------------------------
// Checking the answers against the files
// ---------------------------------------------------------------------------

/// Every write-log entry under `vault_dir` (a line with a `note`).
fn log_entries(vault_dir: &Path) -> Vec<Value> {
    let mut entries = Vec::new();
    let Ok(months) = std::fs::read_dir(vault_dir.join(".exograph/writes")) else {
        return entries;
    };
    for month in months.flatten() {
        let Ok(files) = std::fs::read_dir(month.path()) else {
            continue;
        };
        for file in files.flatten() {
            let text = std::fs::read_to_string(file.path()).unwrap();
            for line in text.lines() {
                let entry: Value = serde_json::from_str(line)
                    .unwrap_or_else(|e| panic!("a log line that is not JSON ({e}): {line}"));
                if entry.get("note").is_some() {
                    entries.push(entry);
                }
            }
        }
    }
    entries
}

const VAULTS: [&str; 4] = ["org", "team/platform", "person/alice", "person/bob"];

/// What contradicts the files in what the callers saw: the list is empty when nothing
/// does.
fn contradictions(root: &Path, all: &Ledger) -> Vec<String> {
    let mut wrong = Vec::new();

    // Write ids: unique among the answers, each in a write log exactly once.
    let mut ids: BTreeMap<&str, usize> = BTreeMap::new();
    for l in &all.landed {
        *ids.entry(l.write_id.as_str()).or_default() += 1;
        if l.write_id.is_empty() || l.checksum.is_empty() {
            wrong.push(format!(
                "a write was answered without a write id or checksum: {l:?}"
            ));
        }
    }
    for (id, n) in &ids {
        if *n > 1 {
            wrong.push(format!("write id {id} was answered {n} times"));
        }
    }
    let mut logged: BTreeMap<String, usize> = BTreeMap::new();
    for vault in VAULTS {
        for entry in log_entries(&root.join("vaults").join(vault)) {
            if let Some(id) = entry["id"].as_str() {
                *logged.entry(id.to_string()).or_default() += 1;
            }
        }
    }
    for l in &all.landed {
        match logged.get(&l.write_id) {
            Some(1) => {}
            Some(n) => wrong.push(format!("write id {} is logged {n} times", l.write_id)),
            None => wrong.push(format!("write id {} is in no write log", l.write_id)),
        }
    }

    // Each note: every landed token once, every refused token never, and the file at a
    // checksum some write answered.
    let mut history: BTreeMap<(String, String), BTreeSet<String>> = BTreeMap::new();
    for l in &all.landed {
        history
            .entry((l.vault.clone(), l.note.clone()))
            .or_default()
            .insert(l.checksum.clone());
    }
    let read = |vault: &str, note: &str| {
        std::fs::read_to_string(root.join("vaults").join(vault).join(note)).unwrap_or_default()
    };
    for l in &all.landed {
        let text = read(&l.vault, &l.note);
        let n = text.matches(&format!("] {} #", l.token)).count();
        if n != 1 {
            wrong.push(format!(
                "LOST OR DOUBLED WRITE: {} ({}) is in {}/{} {n} times",
                l.token, l.write_id, l.vault, l.note
            ));
        }
    }
    for (vault, note, token, why) in &all.refused {
        if read(vault, note).contains(&format!("] {token} #")) {
            wrong.push(format!(
                "a refused write is in {vault}/{note}: {token} ({why})"
            ));
        }
    }
    let unknown: BTreeSet<(String, String)> = all
        .unknown
        .iter()
        .map(|(v, n, _, _)| (v.clone(), n.clone()))
        .collect();
    for ((vault, note), sums) in &history {
        let have = note_checksum(read(vault, note).as_bytes());
        if !sums.contains(&have) && !unknown.contains(&(vault.clone(), note.clone())) {
            wrong.push(format!(
                "{vault}/{note} is at {have}, which no write answered"
            ));
        }
    }

    // What reads and searches served.
    let mut bad_seen = 0;
    for s in &all.seen {
        if let Some(text) = &s.text
            && note_checksum(text.as_bytes()) != s.checksum
        {
            wrong.push(format!(
                "a read of {}/{} served text whose checksum is not the one it was served with",
                s.vault, s.note
            ));
        }
        let key = (s.vault.clone(), s.note.clone());
        let known = history.get(&key).is_some_and(|h| h.contains(&s.checksum));
        if !known && !unknown.contains(&key) && bad_seen < 20 {
            bad_seen += 1;
            wrong.push(format!(
                "a {} served {}/{} at {}, a checksum no write answered",
                s.by, s.vault, s.note, s.checksum
            ));
        }
    }
    wrong
}

/// After the callers stop: a search for each of up to `sample` landed tokens finds the
/// note at its current checksum and at the line that holds the token.
fn search_finds_every_write(caller: &mut dyn Caller, root: &Path, all: &Ledger) -> Vec<String> {
    let mut wrong = Vec::new();
    let step = (all.landed.len() / 60).max(1);
    for l in all.landed.iter().step_by(step) {
        let text =
            std::fs::read_to_string(root.join("vaults").join(&l.vault).join(&l.note)).unwrap();
        let sum = note_checksum(text.as_bytes());
        let line = text
            .lines()
            .position(|t| t.contains(&format!("] {} #", l.token)))
            .map(|i| i as u64 + 1);
        match caller.call("search", json!({"query": l.token})) {
            Ok(answer) => {
                let hits = answer["hits"].as_array().cloned().unwrap_or_default();
                let found = hits.iter().any(|h| {
                    h["loc"]["vault"] == json!(l.vault)
                        && h["loc"]["note"] == json!(l.note)
                        && h["loc"]["checksum"] == json!(sum)
                        && h["loc"]["lines"][0].as_u64() == line
                });
                if !found {
                    wrong.push(format!(
                        "search {} did not find {}/{} at line {line:?} and {sum}: {hits:?}",
                        l.token, l.vault, l.note
                    ));
                }
            }
            Err(e) => wrong.push(format!("search {}: {e}", l.token)),
        }
    }
    wrong
}

fn summary(what: &str, all: &Ledger) -> String {
    format!(
        "{what}: {} writes landed, {} refused, {} unknown; calls {:?}; slowest call {:.2}s",
        all.landed.len(),
        all.refused.len(),
        all.unknown.len(),
        all.calls,
        all.slowest.as_secs_f64()
    )
}

/// Sends a caller's ledger when it finishes, and an error in its place when the
/// caller's thread panics, so that a panic in the test is not mistaken for a hang.
struct Reporter {
    tx: std::sync::mpsc::Sender<(String, Ledger)>,
    sent: bool,
}

impl Reporter {
    fn send(mut self, who: String, ledger: Ledger) {
        self.sent = true;
        let _ = self.tx.send((who, ledger));
    }
}

impl Drop for Reporter {
    fn drop(&mut self) {
        if !self.sent {
            let who = format!("panicked {:?}", std::thread::current().id());
            let mut ledger = Ledger::default();
            ledger
                .errors
                .push(format!("a caller thread panicked: {who}"));
            let _ = self.tx.send((who, ledger));
        }
    }
}

/// A session of `who` that holds the indexer lease. Tests run on several threads and
/// start processes, which hold a copy of the lease file for an instant
/// ([`wait_for_lease`]), so the first attempt may find it held.
fn open_indexer(root: &exograph::store::Root, who: &str) -> Ctx {
    for _ in 0..500 {
        let ctx = testkit::open(root.clone(), Some(who.to_string()), true).unwrap();
        if ctx.is_indexer() {
            return ctx;
        }
        drop(ctx);
        std::thread::sleep(Duration::from_millis(10));
    }
    panic!("the lease is still held after five seconds");
}

/// Builds the index once, before the load: the window in which a first index is being
/// created is finding P0-06b-1 of tier P0, reproduced on its own.
fn first_index(t: &TestRoot) {
    let lease = wait_for_lease(&t.root);
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:?}");
}

// ---------------------------------------------------------------------------
// Threads of this process
// ---------------------------------------------------------------------------

/// `threads` sessions of this process on one root for `length`, half alice's and half
/// bob's; the first holds the indexer lease and also runs `sync_all` now and then.
/// With `panic_after`, one more session that holds nothing panics after that many
/// calls, in the middle of a write sequence, and another reader takes the lease after
/// the holder is dropped.
fn in_process_load(threads: usize, length: Duration, max_ops: usize) {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    for v in ["team/platform", "person/alice", "person/bob"] {
        std::fs::create_dir_all(t.root.dir().join("vaults").join(v)).unwrap();
    }
    let root_dir = t.root.dir().to_path_buf();
    first_index(&t);
    let progress = Progress::default();
    let (tx, rx) = channel();
    let until = Instant::now() + length;
    for w in 0..threads {
        let root = t.root.clone();
        let tx = tx.clone();
        let progress = progress.clone();
        std::thread::spawn(move || {
            let reporter = Reporter { tx, sent: false };
            let person = if w % 2 == 0 { "alice" } else { "bob" };
            let me = Worker {
                name: format!("t{w}"),
                person: person.to_string(),
                seed: 0x5eed + w as u64 * 7919,
            };
            let ctx = if w == 0 {
                open_indexer(&root, person)
            } else {
                testkit::open(root, Some(person.to_string()), false).unwrap()
            };
            let mut caller = InProcess(ctx);
            let mut ledger = work(&mut caller, &me, until, &progress, max_ops);
            if w == 0 {
                let ctx = &caller.0;
                progress.mark(&me.name, "sync_all".into());
                if let Err(e) = sync_all(&ctx.root, ctx.lease().unwrap(), &SyncOptions::default()) {
                    ledger.errors.push(format!("sync_all: {e}"));
                }
            }
            reporter.send(me.name.clone(), ledger);
        });
    }
    let all = collect(&rx, threads, until + PATIENCE, &progress, &[], tmp.path());
    eprintln!("{}", summary("in-process", &all));
    assert!(
        all.errors.is_empty(),
        "calls that failed: {:#?}",
        all.errors
    );
    let wrong = contradictions(&root_dir, &all);
    assert!(wrong.is_empty(), "{wrong:#?}");

    // Once every caller has stopped, an indexer brings the index up to date and search
    // finds every write where it is.
    let lease = wait_for_lease(&t.root);
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:?}");
    drop(lease);
    let mut reader = InProcess(testkit::open(t.root.clone(), Some("alice".into()), false).unwrap());
    let alice_only: Ledger = Ledger {
        landed: all
            .landed
            .iter()
            .filter(|l| l.vault != "person/bob")
            .cloned()
            .collect(),
        ..Ledger::default()
    };
    let wrong = search_finds_every_write(&mut reader, &root_dir, &alice_only);
    assert!(wrong.is_empty(), "{wrong:#?}");
}

/// Eight sessions of this process, alice's and bob's, writing to the same notes and to
/// their own for about a second, with reads, searches, status and an indexer.
#[test]
fn eight_sessions_of_one_process_lose_nothing_and_contradict_nothing() {
    in_process_load(8, Duration::from_millis(1200), 400);
}

#[test]
#[ignore = "audit P1 evidence, slow: 24 sessions of one process for 60 seconds"]
fn twenty_four_sessions_for_a_minute_lose_nothing_and_contradict_nothing() {
    in_process_load(24, Duration::from_secs(60), usize::MAX);
}

/// A caller that panics while it holds the indexer lease, in the middle of the load,
/// takes nothing down with it: the other sessions go on, a new session can take the
/// lease, and nothing is lost.
#[test]
fn a_session_that_panics_while_holding_the_lease_stops_no_one_else() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    for v in ["team/platform", "person/alice", "person/bob"] {
        std::fs::create_dir_all(t.root.dir().join("vaults").join(v)).unwrap();
    }
    let root_dir = t.root.dir().to_path_buf();
    first_index(&t);
    let progress = Progress::default();
    let until = Instant::now() + Duration::from_millis(1500);

    // The panicking caller: the indexer, which panics after 30 calls of its own.
    let root = t.root.clone();
    let p = progress.clone();
    let panicker = std::thread::spawn(move || {
        let ctx = open_indexer(&root, "alice");
        let mut caller = InProcess(ctx);
        let me = Worker {
            name: "panicker".into(),
            person: "alice".into(),
            seed: 99,
        };
        let ledger = work(&mut caller, &me, until, &p, 30);
        // The ledger of what landed goes out before the panic, through the panic value.
        std::panic::panic_any(ledger);
    });

    let (tx, rx) = channel();
    for w in 0..6 {
        let root = t.root.clone();
        let tx = tx.clone();
        let progress = progress.clone();
        std::thread::spawn(move || {
            let reporter = Reporter { tx, sent: false };
            let person = if w % 2 == 0 { "alice" } else { "bob" };
            let me = Worker {
                name: format!("t{w}"),
                person: person.into(),
                seed: 0xbeef + w as u64,
            };
            let ctx = testkit::open(root, Some(person.into()), false).unwrap();
            let mut caller = InProcess(ctx);
            let ledger = work(&mut caller, &me, until, &progress, usize::MAX);
            reporter.send(me.name.clone(), ledger);
        });
    }
    let panicked = panicker.join().expect_err("the caller panicked");
    let mut all = *panicked.downcast::<Ledger>().unwrap();
    all.merge(collect(
        &rx,
        6,
        until + PATIENCE,
        &progress,
        &[],
        tmp.path(),
    ));
    eprintln!("{}", summary("with a panic", &all));
    assert!(
        all.errors.is_empty(),
        "calls that failed: {:#?}",
        all.errors
    );
    let wrong = contradictions(&root_dir, &all);
    assert!(wrong.is_empty(), "{wrong:#?}");

    // The lease went with the panicking session: a new one takes it, and indexes.
    // (`open_indexer` panics when the lease stays held for five seconds.)
    let mut holder = open_indexer(&t.root, "alice");
    let status = call_tool(&mut holder, "status", &json!({})).unwrap();
    assert_eq!(status["server"]["role"], json!("indexer"), "{status}");
}

// ---------------------------------------------------------------------------
// Processes: stdio servers, exograph call, exograph sync
// ---------------------------------------------------------------------------

/// One `exograph serve --as person:<who>` over stdio, spoken to line by line.
struct Stdio1 {
    child: Child,
    stdin: ChildStdin,
    out: Receiver<String>,
    next_id: u64,
}

impl Stdio1 {
    fn start(root: &Path, who: &str) -> Stdio1 {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root"])
            .arg(root)
            .args(["--as", &format!("person:{who}")])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .expect("start exograph serve");
        let stdin = child.stdin.take().unwrap();
        let stdout = child.stdout.take().unwrap();
        let (tx, out) = channel();
        std::thread::spawn(move || {
            for line in BufReader::new(stdout).lines() {
                let Ok(line) = line else { break };
                if tx.send(line).is_err() {
                    break;
                }
            }
        });
        let mut s = Stdio1 {
            child,
            stdin,
            out,
            next_id: 1,
        };
        s.request(
            "initialize",
            json!({"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "audit-02b", "version": "0.1"}}),
        )
        .expect("initialize");
        s.send(&json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
        s
    }

    fn send(&mut self, message: &Value) {
        let _ = writeln!(self.stdin, "{message}");
        let _ = self.stdin.flush();
    }

    /// The answer to one request, or `Err` when none came within [`PATIENCE`].
    fn request(&mut self, method: &str, params: Value) -> Result<Value, String> {
        let id = self.next_id;
        self.next_id += 1;
        self.send(&json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}));
        let by = Instant::now() + PATIENCE;
        loop {
            let line = self
                .out
                .recv_timeout(by.saturating_duration_since(Instant::now()))
                .map_err(|_| {
                    format!(
                        "HANG: pid {} gave no answer to {method} within {}s",
                        self.child.id(),
                        PATIENCE.as_secs()
                    )
                })?;
            let Ok(message) = serde_json::from_str::<Value>(&line) else {
                continue;
            };
            if message["id"] == json!(id) {
                return Ok(message);
            }
        }
    }
}

impl Caller for Stdio1 {
    fn call(&mut self, tool: &str, args: Value) -> Answer {
        let message = self
            .request("tools/call", json!({"name": tool, "arguments": args}))
            .map_err(|e| json!({"code": "transport", "message": e}))?;
        let result = &message["result"];
        if result["isError"] == json!(false) {
            Ok(result["structuredContent"].clone())
        } else if result.is_null() {
            Err(json!({"code": "transport", "message": message.to_string()}))
        } else {
            Err(result["structuredContent"]["error"].clone())
        }
    }
}

impl Drop for Stdio1 {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// `servers` stdio servers on one root, alice's and bob's, plus one `exograph call`
/// caller and one caller that runs `exograph sync` in a loop, for `length`. The first
/// server to start is the indexer. With `kill_holder`, the indexer is killed with
/// SIGKILL half way through, and a server that was a reader must take over.
fn processes_load(servers: usize, length: Duration, kill_holder: bool) {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = exograph::git::testkit::TestRepo::init(tmp.path().join("upstream"));
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    repo.commit("Add price");
    let config = format!(
        "{CONFIG}\n[[repo]]\nurl = {:?}\nid = \"example.test/acme/payments\"\nrefs = [\"HEAD\"]\n",
        repo.url()
    );
    let t = TestRoot::with_config(tmp.path().join("root"), &config);
    for v in ["team/platform", "person/alice", "person/bob"] {
        std::fs::create_dir_all(t.root.dir().join("vaults").join(v)).unwrap();
    }
    let root_dir = t.root.dir().to_path_buf();
    first_index(&t);
    let progress = Progress::default();
    let (tx, rx) = channel();
    let started = Instant::now();
    let until = started + length;
    let pids = Arc::new(Mutex::new(Vec::new()));
    let holder_pid = Arc::new(Mutex::new(None::<u32>));
    // The servers that are still running when their caller stops, kept for the check
    // that one of them took the lease over.
    let survivors = Arc::new(Mutex::new(Vec::<Stdio1>::new()));
    for w in 0..servers {
        let root = root_dir.clone();
        let tx = tx.clone();
        let progress = progress.clone();
        let pids = pids.clone();
        let holder_pid = holder_pid.clone();
        let survivors = survivors.clone();
        // The first server starts alone, so that it is the indexer.
        let server = Stdio1::start(&root, if w % 2 == 0 { "alice" } else { "bob" });
        if w == 0 {
            *holder_pid.lock().unwrap() = Some(server.child.id());
        }
        pids.lock().unwrap().push(server.child.id());
        std::thread::spawn(move || {
            let reporter = Reporter { tx, sent: false };
            let person = if w % 2 == 0 { "alice" } else { "bob" };
            let me = Worker {
                name: format!("stdio{w}"),
                person: person.into(),
                seed: 0xabc + w as u64 * 31,
            };
            let mut server = server;
            let mut ledger = work(&mut server, &me, until, &progress, usize::MAX);
            // A killed server's last call fails with a transport error; a write is then
            // "unknown", not an error, and the server is gone.
            if kill_holder && w == 0 {
                ledger.errors.retain(|e| !e.contains("transport"));
            }
            if !(kill_holder && w == 0) && ledger.gone {
                ledger.errors.push(format!("{} went away", me.name));
            }
            if !(kill_holder && w == 0) {
                survivors.lock().unwrap().push(server);
            }
            reporter.send(me.name.clone(), ledger);
        });
    }
    // One caller of its own processes.
    {
        let tx = tx.clone();
        let progress = progress.clone();
        let root = root_dir.clone();
        std::thread::spawn(move || {
            let reporter = Reporter { tx, sent: false };
            let me = Worker {
                name: "call".into(),
                person: "bob".into(),
                seed: 0xca11,
            };
            let mut caller = OneShot {
                root,
                who: "bob".into(),
            };
            let ledger = work(&mut caller, &me, until, &progress, usize::MAX);
            reporter.send(me.name.clone(), ledger);
        });
    }
    // `exograph sync` in a loop, with a new upstream commit each time. It may find the
    // lease held; any other failure is an error.
    {
        let tx = tx.clone();
        let progress = progress.clone();
        let root = root_dir.clone();
        std::thread::spawn(move || {
            let reporter = Reporter { tx, sent: false };
            let mut ledger = Ledger::default();
            let mut n = 0;
            while Instant::now() < until {
                n += 1;
                repo.write("src/lib.rs", format!("pub fn price() -> u32 {{ {n} }}\n"));
                repo.commit(&format!("Price {n}"));
                progress.mark("sync", format!("exograph sync #{n}"));
                *ledger.calls.entry("sync").or_default() += 1;
                let out = exograph(&["sync", "--root", root.to_str().unwrap()]);
                let err = String::from_utf8_lossy(&out.stderr);
                if !out.status.success() && !err.contains("lease") && !err.contains("indexer") {
                    ledger.errors.push(format!("exograph sync #{n}: {err}"));
                }
                std::thread::sleep(Duration::from_millis(200));
            }
            progress.mark("sync", "finished".into());
            reporter.send("sync".to_string(), ledger);
        });
    }
    let mut killed_at = None;
    if kill_holder {
        std::thread::sleep(length / 2);
        let pid = holder_pid.lock().unwrap().unwrap();
        let _ = Command::new("kill")
            .args(["-KILL", &pid.to_string()])
            .status();
        killed_at = Some(Instant::now());
    }
    let pids = pids.lock().unwrap().clone();
    let all = collect(
        &rx,
        servers + 2,
        until + PATIENCE,
        &progress,
        &pids,
        tmp.path(),
    );
    eprintln!("{}", summary("processes", &all));
    assert!(
        all.errors.is_empty(),
        "calls that failed: {:#?}",
        all.errors
    );
    if let Some(at) = killed_at {
        // The killed server was the indexer; a server that was a reader took over.
        let after: Vec<&String> = all
            .roles
            .iter()
            .filter(|(when, _)| *when > at + Duration::from_secs(3))
            .map(|(_, role)| role)
            .collect();
        eprintln!(
            "status roles answered more than 3 s after the kill: {} indexer, {} reader",
            after.iter().filter(|r| r.as_str() == "indexer").count(),
            after.iter().filter(|r| r.as_str() == "reader").count()
        );
        // Under load the new indexer answers slowly, so few of the answers above may be
        // its own. Each surviving server is asked directly: one of them must say it is
        // the indexer before the deadline. (The `exograph sync` loop has stopped, so it
        // no longer competes for the lease.)
        let by = Instant::now() + PATIENCE;
        let mut survivors = survivors.lock().unwrap();
        loop {
            let roles: Vec<String> = survivors
                .iter_mut()
                .map(|s| match s.call("status", json!({})) {
                    Ok(answer) => answer["server"]["role"].as_str().unwrap_or("").to_string(),
                    Err(e) => format!("error {e}"),
                })
                .collect();
            if roles.iter().any(|r| r == "indexer") {
                eprintln!(
                    "a surviving server is the indexer {:.1}s after the kill: {roles:?}",
                    at.elapsed().as_secs_f64()
                );
                break;
            }
            assert!(
                Instant::now() < by,
                "HANG: no surviving server became the indexer within {}s of the end of the \
                 load ({:.0}s after the indexer was killed): {roles:?}",
                PATIENCE.as_secs(),
                at.elapsed().as_secs_f64()
            );
            std::thread::sleep(Duration::from_millis(250));
        }
    }
    // The servers let the lease go before the final pass below.
    survivors.lock().unwrap().clear();
    let wrong = contradictions(&root_dir, &all);
    assert!(wrong.is_empty(), "{wrong:#?}");

    // A fresh server, once the others are gone, indexes and finds every write.
    let report = exograph(&["sync", "--root", root_dir.to_str().unwrap(), "--no-fetch"]);
    assert!(
        report.status.success(),
        "{}",
        String::from_utf8_lossy(&report.stderr)
    );
    let mut caller = OneShot {
        root: root_dir.clone(),
        who: "alice".into(),
    };
    let alice_only = Ledger {
        landed: all
            .landed
            .iter()
            .filter(|l| l.vault != "person/bob")
            .cloned()
            .collect(),
        ..Ledger::default()
    };
    let wrong = search_finds_every_write(&mut caller, &root_dir, &alice_only);
    assert!(wrong.is_empty(), "{wrong:#?}");
}

/// Many requests written to one stdio server at once, without waiting for answers,
/// on two servers of one root at the same time: every request is answered, with its
/// own id, and every write is in its note once.
#[test]
fn a_burst_of_pipelined_requests_to_two_stdio_servers_is_answered_in_full() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root_dir = t.root.dir().to_path_buf();
    first_index(&t);
    let mut servers = [
        Stdio1::start(&root_dir, "alice"),
        Stdio1::start(&root_dir, "bob"),
    ];
    let mut expected: Vec<(usize, u64, &str, String, String)> = Vec::new();
    for round in 0..40u64 {
        for (s, server) in servers.iter_mut().enumerate() {
            let id = 1000 + round;
            let (tool, args, note) = match round % 4 {
                0 | 1 => {
                    let note = format!("burst/s{s}-{round}.md");
                    let token = format!("zqburst{s}x{round}");
                    let args = json!({"vault": "team/platform", "note": note,
                                      "title": format!("Burst {s} {round}"), "observations": [observation(&token)]});
                    ("note_append", args, format!("{note}|{token}"))
                }
                2 => ("search", json!({"query": "zqburst0x0"}), String::new()),
                _ => ("status", json!({}), String::new()),
            };
            server.send(&json!({"jsonrpc": "2.0", "id": id, "method": "tools/call",
                                "params": {"name": tool, "arguments": args}}));
            server.send(&json!({"jsonrpc": "2.0", "id": 5000 + round, "method": "ping"}));
            expected.push((s, id, tool, note, String::new()));
        }
    }
    let mut wrong = Vec::new();
    for (s, server) in servers.iter_mut().enumerate() {
        let mut want: BTreeSet<u64> = expected
            .iter()
            .filter(|e| e.0 == s)
            .flat_map(|e| [e.1, e.1 + 4000])
            .collect();
        let mut answers = BTreeMap::new();
        let by = Instant::now() + PATIENCE;
        while !want.is_empty() {
            let Ok(line) = server
                .out
                .recv_timeout(by.saturating_duration_since(Instant::now()))
            else {
                let pid = server.child.id();
                panic!(
                    "HANG: server {s} left {} requests unanswered after {}s, the first {:?}\n{}",
                    want.len(),
                    PATIENCE.as_secs(),
                    want.iter().next(),
                    stack_sample(pid, tmp.path())
                );
            };
            let Ok(message) = serde_json::from_str::<Value>(&line) else {
                continue;
            };
            if let Some(id) = message["id"].as_u64()
                && want.remove(&id)
            {
                answers.insert(id, message);
            }
        }
        for (_, id, tool, note, _) in expected.iter().filter(|e| e.0 == s) {
            let result = &answers[id]["result"];
            if result["isError"] != json!(false)
                && !(*tool == "search"
                    && result["structuredContent"]["error"]["code"] == json!("not_found"))
            {
                wrong.push(format!(
                    "server {s}, request {id} ({tool}): {}",
                    answers[id]
                ));
            }
            if let Some((note, token)) = note.split_once('|') {
                let text =
                    std::fs::read_to_string(root_dir.join("vaults/team/platform").join(note))
                        .unwrap_or_default();
                if text.matches(&format!("] {token} #")).count() != 1 {
                    wrong.push(format!("{note} does not hold {token} once"));
                }
            }
        }
    }
    assert!(wrong.is_empty(), "{wrong:#?}");
}

/// The checks of this file find what they look for: a write taken out of its note, a
/// write id answered twice, and a checksum no write answered are each reported.
#[test]
fn the_checks_of_this_file_see_a_lost_write_a_doubled_id_and_a_false_checksum() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root_dir = t.root.dir().to_path_buf();
    std::fs::create_dir_all(root_dir.join("vaults/team/platform")).unwrap();
    let mut caller = InProcess(testkit::open(t.root.clone(), Some("alice".into()), false).unwrap());
    let mut all = Ledger::default();
    let far = Instant::now() + PATIENCE;
    for token in ["zqcontrolone", "zqcontroltwo", "zqcontrolthree"] {
        append(
            &mut caller,
            &mut all,
            "team/platform",
            "c/note.md",
            token,
            far,
        );
    }
    assert_eq!(all.landed.len(), 3, "{all:?}");
    assert!(contradictions(&root_dir, &all).is_empty());

    let path = root_dir.join("vaults/team/platform/c/note.md");
    let text = std::fs::read_to_string(&path).unwrap();
    let kept: String = text
        .lines()
        .filter(|l| !l.contains("zqcontroltwo"))
        .map(|l| format!("{l}\n"))
        .collect();
    std::fs::write(&path, kept).unwrap();
    let mut doubled = all.landed.clone();
    doubled[1].write_id = doubled[0].write_id.clone();
    let mut tampered = Ledger {
        landed: doubled,
        ..Ledger::default()
    };
    tampered.seen.push(Seen {
        vault: "team/platform".into(),
        note: "c/note.md".into(),
        checksum: "sha256:00".into(),
        text: None,
        by: "read",
    });
    let wrong = contradictions(&root_dir, &tampered).join("\n");
    assert!(
        wrong.contains("LOST OR DOUBLED WRITE: zqcontroltwo"),
        "{wrong}"
    );
    assert!(wrong.contains("was answered 2 times"), "{wrong}");
    assert!(wrong.contains("which no write answered"), "{wrong}");
    assert!(
        wrong.contains("sha256:00, a checksum no write answered"),
        "{wrong}"
    );
}

#[test]
#[ignore = "audit P1 evidence, slow: four stdio servers, exograph call and exograph sync on one root for 20 seconds"]
fn four_stdio_servers_and_one_shot_processes_lose_nothing() {
    processes_load(4, Duration::from_secs(20), false);
}

#[test]
#[ignore = "audit P1 evidence, slow: stdio servers on one root for 20 seconds, the indexer killed half way"]
fn killing_the_indexer_process_under_load_loses_nothing() {
    processes_load(4, Duration::from_secs(20), true);
}

// ---------------------------------------------------------------------------
// One hosted server, many HTTP clients
// ---------------------------------------------------------------------------

/// `exograph serve --root <root> --http 127.0.0.1:0`, its standard error read line by
/// line. Killed when dropped.
struct Hosted {
    child: Child,
    addr: String,
    stderr: Receiver<String>,
    seen: Vec<String>,
}

impl Hosted {
    fn start(root: &Path) -> Hosted {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root"])
            .arg(root)
            .args(["--http", "127.0.0.1:0"])
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve --http");
        let (tx, stderr) = channel();
        let err = child.stderr.take().unwrap();
        std::thread::spawn(move || {
            for line in BufReader::new(err).lines() {
                let Ok(line) = line else { break };
                if tx.send(line).is_err() {
                    break;
                }
            }
        });
        let mut server = Hosted {
            child,
            addr: String::new(),
            stderr,
            seen: Vec::new(),
        };
        let line = server.wait_for_line(" over HTTP at http://");
        server.addr = line
            .split(" over HTTP at http://")
            .nth(1)
            .unwrap()
            .trim_end_matches("/mcp")
            .to_string();
        server
    }

    fn wait_for_line(&mut self, part: &str) -> String {
        let deadline = Instant::now() + PATIENCE;
        loop {
            let line = self
                .stderr
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .unwrap_or_else(|_| panic!("no line with {part:?}; saw {:#?}", self.seen));
            self.seen.push(line.clone());
            if line.contains(part) {
                return line;
            }
        }
    }

    fn lines(&mut self) -> Vec<String> {
        while let Ok(line) = self.stderr.try_recv() {
            self.seen.push(line);
        }
        self.seen.clone()
    }
}

impl Drop for Hosted {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn token(root: &Path, who: &str) -> String {
    let out = exograph(&[
        "credential",
        "issue",
        "--root",
        root.to_str().unwrap(),
        "--as",
        &format!("person:{who}"),
    ]);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let issued: Value = serde_json::from_slice(&out.stdout).unwrap();
    issued["token"].as_str().unwrap().to_string()
}

/// One MCP session of a hosted server: one request per connection.
struct Http {
    addr: String,
    token: String,
    session: Option<String>,
    next_id: u64,
}

impl Http {
    fn open(addr: &str, token: &str) -> Result<Http, String> {
        let mut client = Http {
            addr: addr.to_string(),
            token: token.to_string(),
            session: None,
            next_id: 1,
        };
        let (status, _) = client.request(
            "initialize",
            json!({"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "audit-02b", "version": "0.1"}}),
        )?;
        if status != 200 {
            return Err(format!("initialize: HTTP {status}"));
        }
        let (status, _, _) = client.post(
            &json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            None,
        )?;
        if status != 202 {
            return Err(format!("notifications/initialized: HTTP {status}"));
        }
        Ok(client)
    }

    fn post(
        &self,
        message: &Value,
        id: Option<u64>,
    ) -> Result<(u16, Option<String>, String), String> {
        let io = |e: std::io::Error| format!("HTTP: {e}");
        let body = message.to_string();
        let mut stream = TcpStream::connect(&self.addr).map_err(io)?;
        stream.set_read_timeout(Some(PATIENCE)).map_err(io)?;
        let mut head = format!(
            "POST /mcp HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Length: {}\r\n\
             Authorization: Bearer {}\r\nContent-Type: application/json\r\n\
             Accept: application/json, text/event-stream\r\n",
            self.addr,
            body.len(),
            self.token
        );
        if let Some(session) = &self.session {
            head.push_str(&format!(
                "Mcp-Session-Id: {session}\r\nMCP-Protocol-Version: 2025-06-18\r\n"
            ));
        }
        head.push_str("\r\n");
        stream.write_all(head.as_bytes()).map_err(io)?;
        stream.write_all(body.as_bytes()).map_err(io)?;
        let mut reader = BufReader::new(stream);
        let mut line = String::new();
        reader.read_line(&mut line).map_err(|e| {
            format!(
                "HANG or reset: no status line within {}s: {e}",
                PATIENCE.as_secs()
            )
        })?;
        let status: u16 = line
            .split(' ')
            .nth(1)
            .and_then(|s| s.parse().ok())
            .ok_or_else(|| format!("no status line: {line:?}"))?;
        let mut headers = BTreeMap::new();
        loop {
            line.clear();
            reader.read_line(&mut line).map_err(io)?;
            let Some((name, value)) = line.trim_end().split_once(':') else {
                break;
            };
            headers.insert(name.to_ascii_lowercase(), value.trim().to_string());
        }
        let mut text = String::new();
        if headers
            .get("transfer-encoding")
            .is_some_and(|v| v.eq_ignore_ascii_case("chunked"))
        {
            loop {
                line.clear();
                if reader.read_line(&mut line).map_err(io)? == 0 {
                    break;
                }
                let size = usize::from_str_radix(line.trim(), 16).map_err(|e| e.to_string())?;
                if size == 0 {
                    break;
                }
                let mut chunk = vec![0u8; size + 2];
                reader.read_exact(&mut chunk).map_err(io)?;
                text.push_str(&String::from_utf8_lossy(&chunk[..size]));
                if id.is_some_and(|id| answer_to(&text, id).is_some()) {
                    break;
                }
            }
        } else if let Some(length) = headers.get("content-length") {
            let mut bytes = vec![0u8; length.parse().map_err(|_| "content-length")?];
            reader.read_exact(&mut bytes).map_err(io)?;
            text = String::from_utf8_lossy(&bytes).into_owned();
        } else {
            reader.read_to_string(&mut text).map_err(io)?;
        }
        Ok((status, headers.get("mcp-session-id").cloned(), text))
    }

    fn request(&mut self, method: &str, params: Value) -> Result<(u16, Option<Value>), String> {
        let id = self.next_id;
        self.next_id += 1;
        let (status, session, body) = self.post(
            &json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}),
            Some(id),
        )?;
        if self.session.is_none() {
            self.session = session;
        }
        Ok((status, answer_to(&body, id)))
    }
}

impl Caller for Http {
    fn call(&mut self, tool: &str, args: Value) -> Answer {
        let (status, message) = self
            .request("tools/call", json!({"name": tool, "arguments": args}))
            .map_err(|e| json!({"code": "transport", "message": e}))?;
        let Some(message) = message else {
            return Err(
                json!({"code": "transport", "message": format!("HTTP {status}, no answer")}),
            );
        };
        let result = &message["result"];
        if result["isError"] == json!(false) {
            Ok(result["structuredContent"].clone())
        } else if result.is_null() {
            Err(json!({"code": "transport", "message": message.to_string()}))
        } else {
            Err(result["structuredContent"]["error"].clone())
        }
    }
}

/// The JSON-RPC message with `id` in a body that is JSON or an event stream.
fn answer_to(body: &str, id: u64) -> Option<Value> {
    let framed = body
        .lines()
        .filter_map(|l| l.strip_prefix("data:"))
        .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
        .find(|m| m["id"] == json!(id));
    framed.or_else(|| {
        serde_json::from_str::<Value>(body)
            .ok()
            .filter(|m| m["id"] == json!(id))
    })
}

fn git_text(dir: &Path, args: &[&str]) -> String {
    let out = Command::new("git")
        .arg("-C")
        .arg(dir)
        .args(args)
        .output()
        .unwrap();
    String::from_utf8_lossy(&out.stdout).into_owned()
}

/// Rude clients: a request cut off half way, a request whose answer is never read, a
/// connection opened and closed with nothing sent, garbage instead of HTTP.
fn rude_clients(addr: &str, token: &str, until: Instant) -> u64 {
    let mut n = 0;
    while Instant::now() < until {
        n += 1;
        if let Ok(mut s) = TcpStream::connect(addr) {
            let body = json!({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": "status", "arguments": {}}})
            .to_string();
            let head = format!(
                "POST /mcp HTTP/1.1\r\nHost: {addr}\r\nContent-Length: {}\r\nAuthorization: Bearer {token}\r\nContent-Type: application/json\r\nAccept: application/json, text/event-stream\r\n\r\n",
                body.len()
            );
            match n % 4 {
                0 => {
                    let _ = s.write_all(head.as_bytes());
                    let _ = s.write_all(&body.as_bytes()[..body.len() / 2]);
                }
                1 => {
                    let _ = s.write_all(head.as_bytes());
                    let _ = s.write_all(body.as_bytes());
                }
                2 => {}
                _ => {
                    let _ = s.write_all(b"\x00\x01GARBAGE \r\n\r\n");
                }
            }
        }
        std::thread::sleep(Duration::from_millis(5));
    }
    n
}

/// `clients` HTTP sessions of one hosted server, alice's and bob's, plus rude clients,
/// for `length`. Then: the server still serves; every vault is committed with every
/// write id named once; nothing contradicts the files.
fn hosted_load(clients: usize, length: Duration) {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let root_dir = t.root.dir().to_path_buf();
    // A vault made by hand, without its own git, is never committed; the first write
    // creates `org` with `git init`, as it creates the others.
    std::fs::remove_dir(root_dir.join("vaults/org")).unwrap();
    let alice = token(&root_dir, "alice");
    let bob = token(&root_dir, "bob");
    let mut server = Hosted::start(&root_dir);
    let addr = server.addr.clone();
    let progress = Progress::default();
    let (tx, rx) = channel();
    let until = Instant::now() + length;
    for w in 0..clients {
        let tx = tx.clone();
        let progress = progress.clone();
        let addr = addr.clone();
        let (person, tok) = if w % 2 == 0 {
            ("alice", alice.clone())
        } else {
            ("bob", bob.clone())
        };
        std::thread::spawn(move || {
            let reporter = Reporter { tx, sent: false };
            let me = Worker {
                name: format!("http{w}"),
                person: person.into(),
                seed: 0x4747 + w as u64 * 13,
            };
            let mut ledger = Ledger::default();
            match Http::open(&addr, &tok) {
                Ok(mut client) => {
                    ledger = work(&mut client, &me, until, &progress, usize::MAX);
                }
                Err(e) => ledger.errors.push(format!("open a session: {e}")),
            }
            reporter.send(me.name.clone(), ledger);
        });
    }
    let rude = {
        let addr = addr.clone();
        let tok = alice.clone();
        std::thread::spawn(move || rude_clients(&addr, &tok, until))
    };
    let all = collect(
        &rx,
        clients,
        until + PATIENCE,
        &progress,
        &[server.child.id()],
        tmp.path(),
    );
    let rude = rude.join().unwrap();
    eprintln!("{}; {rude} rude connections", summary("hosted", &all));
    assert!(
        all.errors.is_empty(),
        "calls that failed: {:#?}",
        all.errors
    );
    let wrong = contradictions(&root_dir, &all);
    assert!(wrong.is_empty(), "{wrong:#?}");

    // The server still serves a new session.
    let mut fresh = Http::open(&addr, &alice).expect("a new session after the load");
    fresh
        .call("status", json!({}))
        .expect("status after the load");

    // Every vault is committed, with each write id named exactly once.
    let landed: BTreeSet<&str> = all.landed.iter().map(|l| l.write_id.as_str()).collect();
    let by = Instant::now() + PATIENCE;
    loop {
        let mut open = Vec::new();
        let mut named: BTreeMap<String, usize> = BTreeMap::new();
        for vault in VAULTS {
            let dir = root_dir.join("vaults").join(vault);
            if !dir.join(".git").exists() {
                if dir.exists() && std::fs::read_dir(&dir).unwrap().next().is_some() {
                    open.push(format!("{vault} has no git"));
                }
                continue;
            }
            let status = git_text(&dir, &["status", "--porcelain"]);
            if !status.is_empty() {
                open.push(format!("{vault}: {status}"));
            }
            for id in git_text(&dir, &["log", "--format=%B"])
                .lines()
                .filter_map(|l| l.strip_prefix("Exograph-Write: "))
            {
                *named.entry(id.to_string()).or_default() += 1;
            }
        }
        let missing: Vec<&&str> = landed
            .iter()
            .filter(|id| !named.contains_key(**id))
            .collect();
        let twice: Vec<(&String, &usize)> = named.iter().filter(|(_, n)| **n > 1).collect();
        assert!(
            twice.is_empty(),
            "write ids named by more than one commit: {twice:?}"
        );
        if open.is_empty() && missing.is_empty() {
            break;
        }
        assert!(
            Instant::now() < by,
            "after {}s: still open {open:?}; {} write ids no commit names, first {:?}; server said {:#?}",
            PATIENCE.as_secs(),
            missing.len(),
            missing.first(),
            server.lines().iter().rev().take(12).collect::<Vec<_>>()
        );
        std::thread::sleep(Duration::from_millis(250));
    }

    // Once the index has caught up, search finds every write where it is. The hosted
    // server is the indexer and polls every second.
    let mut alice_client = Http::open(&addr, &alice).unwrap();
    let alice_only = Ledger {
        landed: all
            .landed
            .iter()
            .filter(|l| l.vault != "person/bob")
            .cloned()
            .collect(),
        ..Ledger::default()
    };
    let by = Instant::now() + PATIENCE;
    loop {
        let wrong = search_finds_every_write(&mut alice_client, &root_dir, &alice_only);
        if wrong.is_empty() {
            break;
        }
        assert!(Instant::now() < by, "{wrong:#?}");
        std::thread::sleep(Duration::from_millis(500));
    }
}

/// Six HTTP sessions and rude clients against one hosted server for about two seconds.
#[test]
#[ignore = "audit P1 evidence, slow: six HTTP sessions for two seconds, then waiting for the commit and the index"]
fn six_http_sessions_and_rude_clients_lose_nothing() {
    hosted_load(6, Duration::from_secs(2));
}

#[test]
#[ignore = "audit P1 evidence, slow: twenty HTTP sessions and rude clients for 60 seconds"]
fn twenty_http_sessions_for_a_minute_lose_nothing() {
    hosted_load(20, Duration::from_secs(60));
}

// ---------------------------------------------------------------------------
// Finding P0-06b-1 of tier P0, met again: a reader during the creation of an index
// ---------------------------------------------------------------------------

/// Four reader sessions read one note in a loop while an indexer creates the index
/// (`fresh`: the root has never been indexed; otherwise `index/` is deleted first, as
/// an operator does to rebuild it). Returns the errors the readers were answered with.
fn reads_during_index_creation(fresh: bool) -> Vec<String> {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    let dir = t.root.dir().to_path_buf();
    let hot = dir.join("vaults/team/platform/hot");
    std::fs::create_dir_all(&hot).unwrap();
    std::fs::write(
        hot.join("shared.md"),
        "# Shared\n\n## Observations\n\n- [fact] hello\n",
    )
    .unwrap();
    for i in 0..200 {
        std::fs::write(
            dir.join(format!("vaults/team/platform/n{i}.md")),
            format!("# N{i}\n\nword{i}\n"),
        )
        .unwrap();
    }
    if !fresh {
        first_index(&t);
        std::fs::remove_dir_all(dir.join("index")).unwrap();
    }
    let stop = Arc::new(std::sync::atomic::AtomicBool::new(false));
    let readers: Vec<_> = (0..4)
        .map(|_| {
            let root = t.root.clone();
            let stop = stop.clone();
            std::thread::spawn(move || {
                let mut r = InProcess(testkit::open(root, Some("alice".into()), false).unwrap());
                let mut errors = Vec::new();
                while !stop.load(std::sync::atomic::Ordering::Relaxed) {
                    let args = json!({"vault": "team/platform", "note": "hot/shared.md"});
                    if let Err(e) = r.call("read", args) {
                        errors.push(e.to_string());
                    }
                }
                errors
            })
        })
        .collect();
    std::thread::sleep(Duration::from_millis(100));
    first_index(&t);
    std::thread::sleep(Duration::from_millis(100));
    stop.store(true, std::sync::atomic::Ordering::Relaxed);
    readers
        .into_iter()
        .flat_map(|r| r.join().unwrap())
        .collect()
}

/// A `read` of a note that exists, by a reader session, while the indexer creates the
/// root's first index, is answered `internal: sqlite: no such table: meta`. It should
/// serve the note (as it does before and after), or at worst say the index is not
/// ready.
#[test]
fn a_reader_is_not_answered_internal_while_the_first_index_is_created() {
    let mut seen = Vec::new();
    for _ in 0..5 {
        seen.extend(reads_during_index_creation(true));
    }
    assert!(
        seen.is_empty(),
        "{} reads failed during the creation of the first index, the first: {}",
        seen.len(),
        seen[0]
    );
}

/// The same window when `index/` is deleted and built again under running readers.
#[test]
fn a_reader_is_not_answered_internal_while_a_deleted_index_is_rebuilt() {
    let mut seen = Vec::new();
    for _ in 0..5 {
        seen.extend(reads_during_index_creation(false));
    }
    assert!(
        seen.is_empty(),
        "{} reads failed while the index was built again, the first: {}",
        seen.len(),
        seen[0]
    );
}

/// Two sessions create two different notes with one title at the same moment, twenty
/// times: a title names one note, so exactly one of each pair is created.
#[test]
fn two_creates_with_one_title_at_once_never_both_succeed() {
    let tmp = tempfile::tempdir().unwrap();
    let t = root_in(tmp.path());
    std::fs::create_dir_all(t.root.dir().join("vaults/team/platform")).unwrap();
    first_index(&t);
    for round in 0..20 {
        let title = format!("Twin {round}");
        let start = Arc::new(std::sync::Barrier::new(2));
        let pair: Vec<_> = (0..2)
            .map(|k| {
                let root = t.root.clone();
                let title = title.clone();
                let start = start.clone();
                std::thread::spawn(move || {
                    let who = if k == 0 { "alice" } else { "bob" };
                    let mut c = InProcess(testkit::open(root, Some(who.into()), false).unwrap());
                    start.wait();
                    c.call(
                        "note_append",
                        json!({"vault": "team/platform", "note": format!("twin/{round}-{k}.md"),
                               "title": title, "observations": [observation("x")]}),
                    )
                })
            })
            .collect();
        let answers: Vec<Answer> = pair.into_iter().map(|h| h.join().unwrap()).collect();
        let created = answers.iter().filter(|a| a.is_ok()).count();
        assert_eq!(created, 1, "round {round}: {answers:?}");
        let refused = answers.iter().find_map(|a| a.as_ref().err()).unwrap();
        assert_eq!(refused["code"], json!("invalid_argument"), "{refused}");
    }
}
