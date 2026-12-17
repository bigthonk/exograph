//! Audit P0, check 0.6, run B (tester): concurrent writers, stale locks and deleted
//! files, on commit 82c8c3f.
//!
//! The spec row (docs/audits/rust-audit-spec.md, 0.6) passes on "No interleaved content
//! in 1,000 iterations; no stale-lock deletion code path". This file holds the
//! arrangements that run inside one process, through `exograph::mcp::call_tool`, the
//! function every transport ends in. The arrangements with several processes (two
//! `exograph call`, two stdio servers, the HTTP server, git beside the server, a killed
//! lock holder, `exograph sync` beside writes) are the scripts
//! `docs/audits/reproducers/2026-12-p0/06b-*.sh`.
//!
//! What the tests mean:
//!
//! - A plain `#[test]` is a hostile case the code handles correctly. It passes.
//! - `#[ignore = "audit P0 evidence, slow: ..."]` is the same, but takes longer than
//!   about two seconds (1,000 iterations, or the 30 seconds a writer waits for the
//!   lock). It passes.
//! - `#[ignore = "audit P0 finding <id>: ..."]` asserts the correct behaviour and
//!   fails on this commit: it is the reproducer of that finding.
//!
//! Run it with:
//!
//! ```text
//! cargo test --locked --test audit_p0_06b
//! cargo test --locked --test audit_p0_06b -- --ignored --nocapture --test-threads=1
//! ```
//!
//! `--nocapture` shows the count of every outcome per arrangement. `AUDIT_06B_ITERATIONS`
//! changes the number of iterations (default 1000).

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Barrier};

use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, TestRoot, wait_for_lease};
use exograph::store::{Root, sync_vault};
use exograph::util::note_checksum;
use serde_json::{Value, json};

/// One person and two agents of that person: both write to `person/alex` when a call
/// names no vault.
const CONFIG: &str = "schema = 2\norganisation = \"acme\"\n\n[people.alex]\n\n[agents.bot-a]\nowner = \"person:alex\"\n\n[agents.bot-b]\nowner = \"person:alex\"\n";

const VAULT: &str = "vaults/person/alex";

fn iterations() -> usize {
    std::env::var("AUDIT_06B_ITERATIONS")
        .ok()
        .and_then(|n| n.parse().ok())
        .unwrap_or(1000)
}

/// A root whose vault `person/alex` does not exist yet: the first write creates it
/// with `git init`, as on a real root.
fn fresh_root(dir: &Path) -> TestRoot {
    TestRoot::with_config(dir.join("root"), CONFIG)
}

fn vault_dir(root: &Root) -> PathBuf {
    root.dir().join(VAULT)
}

fn session(root: &Root, agent: &str, take_lease: bool) -> Ctx {
    testkit::open(root.clone(), Some(agent.to_string()), take_lease).unwrap()
}

fn observation(text: &str) -> Value {
    json!({"category": "fact", "text": text, "provenance": "stated", "unsourced": "agent"})
}

/// What one writer was told about one line.
#[derive(Clone, Debug)]
enum Outcome {
    Written {
        checksum: String,
        write_id: String,
        author: String,
        text: Vec<String>,
    },
    Refused {
        code: String,
    },
}

/// One `note_append` call: a line with a token no other line has, and the answer.
#[derive(Clone, Debug)]
struct Attempt {
    note: String,
    token: String,
    expected: Option<String>,
    outcome: Outcome,
}

impl Attempt {
    fn label(&self) -> &str {
        match &self.outcome {
            Outcome::Written { .. } => "written",
            Outcome::Refused { code } => code,
        }
    }
}

/// Appends one line holding `token` to `note` and records the answer. With `title`
/// the call creates the note.
fn append(
    ctx: &mut Ctx,
    note: &str,
    token: &str,
    expected: Option<&str>,
    title: Option<&str>,
) -> Attempt {
    let mut args = json!({
        "note": note,
        "verbosity": "detailed",
        "observations": [observation(&format!("probe {token} lands whole"))],
    });
    if let Some(expected) = expected {
        args["expected_checksum"] = json!(expected);
    }
    if let Some(title) = title {
        args["title"] = json!(title);
    }
    let outcome = match call_tool(ctx, "note_append", &args) {
        Ok(answer) => Outcome::Written {
            checksum: answer["checksum"].as_str().unwrap().to_string(),
            write_id: answer["write_id"].as_str().unwrap().to_string(),
            author: answer["author"]["id"].as_str().unwrap().to_string(),
            text: answer["text"]
                .as_array()
                .unwrap()
                .iter()
                .map(|l| l.as_str().unwrap().to_string())
                .collect(),
        },
        Err(error) => Outcome::Refused {
            code: error.code().to_string(),
        },
    };
    Attempt {
        note: note.to_string(),
        token: token.to_string(),
        expected: expected.map(str::to_string),
        outcome,
    }
}

/// A write that was not made because the read before it failed.
fn not_tried(note: &str, token: &str, why: &str) -> Attempt {
    Attempt {
        note: note.to_string(),
        token: token.to_string(),
        expected: None,
        outcome: Outcome::Refused {
            code: format!("the read before it failed, {why}"),
        },
    }
}

/// The checksum of `note` as the `read` tool serves it; the error's code and message
/// when the read fails.
fn try_read_checksum(ctx: &mut Ctx, note: &str) -> Result<String, String> {
    match call_tool(ctx, "read", &json!({"note": note})) {
        Ok(answer) => Ok(answer["loc"]["checksum"].as_str().unwrap().to_string()),
        Err(error) => Err(format!("{}: {error}", error.code())),
    }
}

fn read_checksum(ctx: &mut Ctx, note: &str) -> String {
    try_read_checksum(ctx, note).unwrap()
}

/// A session that holds the indexer lease. A lease that was just dropped can stay
/// locked for an instant while another thread starts a child process (see
/// `exograph::store::testkit::wait_for_lease`), so this asks until it has it.
fn indexer_session(root: &Root, agent: &str) -> Ctx {
    drop(wait_for_lease(root));
    for _ in 0..500 {
        let ctx = session(root, agent, true);
        if ctx.is_indexer() {
            return ctx;
        }
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    panic!("the lease of a test root is still held after five seconds");
}

fn git(dir: &Path, args: &[&str]) -> (bool, String) {
    let out = std::process::Command::new("git")
        .arg("-C")
        .arg(dir)
        .args(args)
        .output()
        .expect("run git");
    (
        out.status.success(),
        format!(
            "{}{}",
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr)
        ),
    )
}

/// Every entry of every write log of the vault.
fn log_entries(vault: &Path) -> Vec<Value> {
    let mut entries = Vec::new();
    let Ok(months) = std::fs::read_dir(vault.join(".exograph/writes")) else {
        return entries;
    };
    for month in months {
        for file in std::fs::read_dir(month.unwrap().path()).unwrap() {
            let text = std::fs::read_to_string(file.unwrap().path()).unwrap();
            for line in text.lines() {
                entries.push(serde_json::from_str(line).expect("a whole log line"));
            }
        }
    }
    entries
}

/// Compares what the writers were told with the vault: the notes, the write log, the
/// author records, the index and the vault's git. Returns every disagreement.
///
/// `attempts` holds every call made to the vault, the ones that created or seeded a
/// note included. `indexer` is a session that holds the indexer lease.
fn disagreements(root: &Root, attempts: &[Attempt], indexer: &mut Ctx) -> Vec<String> {
    let mut wrong = Vec::new();
    let vault = vault_dir(root);
    let mut by_note: BTreeMap<&str, Vec<&Attempt>> = BTreeMap::new();
    for attempt in attempts {
        by_note.entry(&attempt.note).or_default().push(attempt);
    }

    // 1. The notes: the lines of the accepted writes, each once and whole, and nothing
    // of a refused write.
    let mut lines_in_vault = 0;
    let mut where_is: BTreeMap<&str, (u64, String)> = BTreeMap::new();
    for (note, calls) in &by_note {
        let bytes = std::fs::read(vault.join(note)).unwrap_or_default();
        let text = String::from_utf8_lossy(&bytes).into_owned();
        let checksum = note_checksum(&bytes);
        let mut in_file: Vec<&str> = text.lines().filter(|l| l.starts_with("- [")).collect();
        lines_in_vault += in_file.len();
        let mut accepted: Vec<&str> = Vec::new();
        let mut chain: BTreeMap<Option<&str>, &str> = BTreeMap::new();
        for call in calls {
            match &call.outcome {
                Outcome::Written {
                    checksum,
                    text: written,
                    ..
                } => {
                    accepted.extend(written.iter().map(String::as_str));
                    if chain.insert(call.expected.as_deref(), checksum).is_some() {
                        wrong.push(format!(
                            "{note}: two writes that expected {:?} were both accepted",
                            call.expected
                        ));
                    }
                    let found = text
                        .lines()
                        .position(|l| l.contains(&call.token))
                        .map(|i| i as u64 + 1);
                    match found {
                        Some(line) => {
                            where_is.insert(&call.token, (line, checksum_of(&bytes)));
                        }
                        None => wrong.push(format!(
                            "{note}: DATA LOSS: {} was reported written and is not in the note",
                            call.token
                        )),
                    }
                }
                Outcome::Refused { code } => {
                    if text.contains(&call.token) {
                        wrong.push(format!(
                            "{note}: WRONG ANSWER: {} was refused ({code}) and is in the note",
                            call.token
                        ));
                    }
                }
            }
        }
        in_file.sort_unstable();
        accepted.sort_unstable();
        if in_file != accepted {
            let have: BTreeSet<&str> = in_file.iter().copied().collect();
            let want: BTreeSet<&str> = accepted.iter().copied().collect();
            wrong.push(format!(
                "{note}: the note's lines are not the accepted lines, each once: {} in the note, {} accepted, {} only in the note (torn, foreign or duplicated), {} only accepted (lost)",
                in_file.len(),
                accepted.len(),
                have.difference(&want).count(),
                want.difference(&have).count(),
            ));
        }
        // The accepted writes follow one another: each found the note as the one
        // before left it, and the last one left the file as it is.
        let mut at: Option<&str> = None;
        let mut steps = 0;
        while let Some(next) = chain.get(&at) {
            at = Some(next);
            steps += 1;
            if steps > chain.len() {
                break;
            }
        }
        if steps != chain.len() || (at.is_some() && at != Some(checksum.as_str())) {
            wrong.push(format!(
                "{note}: the accepted writes do not form one chain ending in the file: {steps} of {} steps, file {checksum}",
                chain.len()
            ));
        }
    }

    // 2. The write log: one entry per accepted write, saying what the writer was told;
    // none for a refused one.
    let entries = log_entries(&vault);
    let mut logged: BTreeMap<&str, Vec<&Value>> = BTreeMap::new();
    for entry in &entries {
        logged
            .entry(entry["id"].as_str().unwrap_or_default())
            .or_default()
            .push(entry);
    }
    let mut accepted_ids = 0;
    let mut authors: BTreeSet<&str> = BTreeSet::new();
    for attempt in attempts {
        let Outcome::Written {
            checksum,
            write_id,
            author,
            text,
        } = &attempt.outcome
        else {
            continue;
        };
        accepted_ids += 1;
        authors.insert(author);
        match logged.get(write_id.as_str()).map(Vec::as_slice) {
            Some([entry]) => {
                let same = entry["note"] == json!(attempt.note)
                    && entry["after"] == json!(checksum)
                    && entry["before"] == json!(attempt.expected)
                    && entry["lines"] == json!(text)
                    && entry["author"] == json!(author);
                if !same {
                    wrong.push(format!(
                        "the log entry {write_id} differs from the answer the writer got"
                    ));
                }
            }
            Some(many) => wrong.push(format!("{} log entries have the id {write_id}", many.len())),
            None => wrong.push(format!("the accepted write {write_id} is not in the log")),
        }
    }
    if entries.len() != accepted_ids {
        wrong.push(format!(
            "the log holds {} entries for {accepted_ids} accepted writes",
            entries.len()
        ));
    }

    // 3. The author records: one per author that wrote, and no other.
    let mut records: BTreeSet<String> = BTreeSet::new();
    if let Ok(dir) = std::fs::read_dir(vault.join(".exograph/authors")) {
        for file in dir {
            let path = file.unwrap().path();
            let text = std::fs::read_to_string(&path).unwrap();
            if !text.starts_with("---\ntype: author\n") || !text.ends_with("---\n") {
                wrong.push(format!("the author record {} is not whole", path.display()));
            }
            records.insert(path.file_name().unwrap().to_string_lossy().into_owned());
        }
    }
    let expected_records: BTreeSet<String> = authors.iter().map(|id| format!("{id}.md")).collect();
    if records != expected_records {
        wrong.push(format!(
            "author records {records:?}, authors that wrote {expected_records:?}"
        ));
    }

    // 4. The index, after one pass: it counts the lines of the files, and a search
    // finds each accepted line once, where it is, and no refused line.
    sync_vault(root, indexer.lease().expect("the verifier holds the lease")).unwrap();
    let status = call_tool(indexer, "status", &json!({})).unwrap();
    if status["vault"]["lines"] != json!(lines_in_vault)
        || status["vault"]["notes"] != json!(by_note.len())
    {
        wrong.push(format!(
            "the index counts {} lines in {} notes; the files hold {lines_in_vault} in {}",
            status["vault"]["lines"],
            status["vault"]["notes"],
            by_note.len()
        ));
    }
    for attempt in attempts {
        let found = call_tool(
            indexer,
            "search",
            &json!({"query": attempt.token, "mode": "literal", "scope": ["notes"]}),
        )
        .unwrap();
        let hits = found["hits"].as_array().unwrap();
        let ok = match (&attempt.outcome, where_is.get(attempt.token.as_str())) {
            (Outcome::Written { .. }, Some((line, checksum))) => {
                hits.len() == 1
                    && hits[0]["loc"]["note"] == json!(attempt.note)
                    && hits[0]["loc"]["lines"][0] == json!(line)
                    && hits[0]["loc"]["checksum"] == json!(checksum)
            }
            (Outcome::Written { .. }, None) => false,
            (Outcome::Refused { .. }, _) => hits.is_empty(),
        };
        if !ok {
            wrong.push(format!(
                "search for {} ({}) found {} hits: {}",
                attempt.token,
                attempt.label(),
                hits.len(),
                found["hits"]
            ));
        }
    }

    // 5. The vault's git: sound, and with no commit, because a local server never
    // commits (contract 7.7).
    let (sound, output) = git(&vault, &["fsck", "--no-progress"]);
    if !sound {
        wrong.push(format!("git fsck fails in the vault: {output}"));
    }
    let (listed, output) = git(&vault, &["status", "--porcelain"]);
    if !listed {
        wrong.push(format!("git status fails in the vault: {output}"));
    }
    let (_, commits) = git(&vault, &["rev-list", "--all", "--count"]);
    if commits.trim() != "0" {
        wrong.push(format!("the vault has {} commits", commits.trim()));
    }
    for leftover in [".git/index.lock", ".git/HEAD.lock"] {
        if vault.join(leftover).exists() {
            wrong.push(format!("{leftover} was left in the vault"));
        }
    }
    wrong.truncate(40);
    wrong
}

fn checksum_of(bytes: &[u8]) -> String {
    note_checksum(bytes)
}

/// How the two writers of an arrangement use the tool.
#[derive(Clone, Copy, Debug, PartialEq)]
enum Mode {
    /// Both read the note's checksum, then both append with it at the same instant.
    Guarded,
    /// Both append to the existing note without `expected_checksum`.
    Blind,
    /// Both create the same new note at the same instant: `title`, no checksum.
    Create,
    /// Both read and append again until their line is accepted.
    UntilWritten,
}

/// Two threads, each with a session of its own on the same root, as two server
/// processes have: writer A holds the indexer lease, writer B is a reader. Returns
/// every call made, and prints the count of each pair of outcomes.
fn two_threads(root: &Root, mode: Mode, rounds: usize, name: &str) -> Vec<Attempt> {
    let note = "shared/ledger.md";
    // The seed is written by a session that holds the lease, so the catalog exists
    // before the two writers start. (A reader that asks while the catalog is being
    // made for the first time is finding P0-06b-1, which has a test of its own.)
    let mut seeder = indexer_session(root, "bot-a");
    let mut attempts = Vec::new();
    let seed = append(&mut seeder, "seed.md", "seed000000", None, Some("Seed"));
    assert_eq!(seed.label(), "written");
    attempts.push(seed);
    if mode != Mode::Create {
        let seed = append(&mut seeder, note, "seed000001", None, Some("Ledger"));
        assert_eq!(seed.label(), "written");
        attempts.push(seed);
    }
    drop(seeder);

    let gate = Arc::new(Barrier::new(2));
    let writers: Vec<_> = [("bot-a", "a", true), ("bot-b", "b", false)]
        .into_iter()
        .map(|(agent, tag, take_lease)| {
            let (root, gate) = (root.clone(), gate.clone());
            std::thread::spawn(move || {
                let mut ctx = if take_lease {
                    indexer_session(&root, agent)
                } else {
                    session(&root, agent, false)
                };
                let mut made = Vec::new();
                for round in 0..rounds {
                    let token = format!("q{tag}{round:06}x");
                    match mode {
                        Mode::Guarded => {
                            gate.wait();
                            let seen = try_read_checksum(&mut ctx, note);
                            gate.wait();
                            made.push(vec![match seen {
                                Ok(seen) => append(&mut ctx, note, &token, Some(&seen), None),
                                Err(why) => not_tried(note, &token, &why),
                            }]);
                        }
                        Mode::Blind => {
                            gate.wait();
                            made.push(vec![append(&mut ctx, note, &token, None, None)]);
                        }
                        Mode::Create => {
                            // Both give the same title: a title names one note.
                            let note = format!("race/n{round:06}.md");
                            let title = format!("Race {round:06}");
                            gate.wait();
                            made.push(vec![append(&mut ctx, &note, &token, None, Some(&title))]);
                        }
                        Mode::UntilWritten => {
                            gate.wait();
                            let mut tries = Vec::new();
                            for attempt in 0..200 {
                                let token = format!("q{tag}{round:06}t{attempt:03}");
                                let tried = match try_read_checksum(&mut ctx, note) {
                                    Ok(seen) => append(&mut ctx, note, &token, Some(&seen), None),
                                    Err(why) => not_tried(note, &token, &why),
                                };
                                let done = tried.label() == "written";
                                tries.push(tried);
                                if done {
                                    break;
                                }
                            }
                            made.push(tries);
                        }
                    }
                }
                made
            })
        })
        .collect();
    let per_writer: Vec<Vec<Vec<Attempt>>> =
        writers.into_iter().map(|w| w.join().unwrap()).collect();

    let mut tally: BTreeMap<String, usize> = BTreeMap::new();
    for round in 0..rounds {
        let a = per_writer[0][round].last().unwrap().label().to_string();
        let b = per_writer[1][round].last().unwrap().label().to_string();
        *tally.entry(format!("A {a}, B {b}")).or_default() += 1;
    }
    let calls: usize = per_writer.iter().flatten().map(Vec::len).sum();
    println!("06b {name}: {rounds} rounds, {calls} calls; final outcome of each round: {tally:?}");
    attempts.extend(per_writer.into_iter().flatten().flatten());
    attempts
}

fn written(attempts: &[Attempt]) -> usize {
    attempts.iter().filter(|a| a.label() == "written").count()
}

fn verifier(root: &Root) -> Ctx {
    indexer_session(root, "bot-a")
}

// ---------------------------------------------------------------------------
// Two threads, one process, the library call path
// ---------------------------------------------------------------------------

/// The spec's test: two tool calls on the same note, both with the checksum each read
/// beforehand. Of each pair exactly one is accepted (contract 5.2), and the note, the
/// log, the author records and the index agree with what the writers were told.
fn guarded(rounds: usize) {
    let tmp = tempfile::tempdir().unwrap();
    let t = fresh_root(tmp.path());
    let attempts = two_threads(&t.root, Mode::Guarded, rounds, "threads, guarded");
    assert_eq!(
        written(&attempts),
        rounds + 2,
        "exactly one of each pair, and the two seeds"
    );
    let refused: BTreeSet<&str> = attempts
        .iter()
        .filter(|a| a.label() != "written")
        .map(Attempt::label)
        .collect();
    assert_eq!(
        refused.into_iter().collect::<Vec<_>>(),
        ["stale_checksum"],
        "the only refusal"
    );
    let wrong = disagreements(&t.root, &attempts, &mut verifier(&t.root));
    assert!(wrong.is_empty(), "{wrong:#?}");
}

#[test]
fn two_threads_with_the_same_checksum_25_rounds() {
    guarded(25);
}

#[test]
#[ignore = "audit P0 evidence, slow: 1,000 rounds of two threads appending to one note with the same checksum"]
fn two_threads_with_the_same_checksum_1000_rounds() {
    guarded(iterations());
}

/// Without `expected_checksum` the tool does not write to a note that exists: both
/// calls are told `stale_checksum`, and nothing lands.
#[test]
fn two_threads_without_a_checksum_are_both_refused() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fresh_root(tmp.path());
    let attempts = two_threads(&t.root, Mode::Blind, 25, "threads, no checksum");
    assert_eq!(written(&attempts), 2, "the two seeds only");
    assert!(
        attempts[2..].iter().all(|a| a.label() == "stale_checksum"),
        "{attempts:?}"
    );
    let wrong = disagreements(&t.root, &attempts, &mut verifier(&t.root));
    assert!(wrong.is_empty(), "{wrong:#?}");
}

/// Creating a note is the one write that takes no checksum. Of two calls that create
/// the same note at the same instant one creates it; the other is told the note
/// exists (`invalid_argument` on `title`) and its line is not there.
fn creating(rounds: usize) {
    let tmp = tempfile::tempdir().unwrap();
    let t = fresh_root(tmp.path());
    let attempts = two_threads(&t.root, Mode::Create, rounds, "threads, creating");
    assert_eq!(
        written(&attempts),
        rounds + 1,
        "one creator per note, and the seed"
    );
    let refused: BTreeSet<&str> = attempts
        .iter()
        .filter(|a| a.label() != "written")
        .map(Attempt::label)
        .collect();
    assert_eq!(
        refused.into_iter().collect::<Vec<_>>(),
        ["invalid_argument"],
        "the loser is told the note exists"
    );
    let wrong = disagreements(&t.root, &attempts, &mut verifier(&t.root));
    assert!(wrong.is_empty(), "{wrong:#?}");
}

#[test]
fn two_threads_creating_the_same_note_20_rounds() {
    creating(20);
}

#[test]
#[ignore = "audit P0 evidence, slow: 300 rounds of two threads creating the same note"]
fn two_threads_creating_the_same_note_300_rounds() {
    creating(iterations().min(300));
}

/// What a careful client does: read, append, and on `stale_checksum` read again. Every
/// line of both writers lands, once.
fn until_written(rounds: usize) {
    let tmp = tempfile::tempdir().unwrap();
    let t = fresh_root(tmp.path());
    let attempts = two_threads(
        &t.root,
        Mode::UntilWritten,
        rounds,
        "threads, retry until written",
    );
    assert_eq!(
        written(&attempts),
        2 * rounds + 2,
        "every writer got every line in, and the two seeds"
    );
    let wrong = disagreements(&t.root, &attempts, &mut verifier(&t.root));
    assert!(wrong.is_empty(), "{wrong:#?}");
}

#[test]
fn two_threads_retrying_until_written_15_rounds() {
    until_written(15);
}

#[test]
#[ignore = "audit P0 evidence, slow: 500 rounds of two threads that retry until both lines are in"]
fn two_threads_retrying_until_written_500_rounds() {
    until_written(iterations().min(500));
}

/// The first two writes a root ever gets, at the same instant, to different notes: the
/// vault does not exist, and both calls want to create it with `git init`. Both land,
/// and the vault is one sound repository.
#[test]
fn two_first_writes_create_the_vault_once() {
    for trial in 0..8 {
        let tmp = tempfile::tempdir().unwrap();
        let t = fresh_root(tmp.path());
        assert!(!vault_dir(&t.root).exists());
        let gate = Arc::new(Barrier::new(2));
        let writers: Vec<_> = [("bot-a", "first"), ("bot-b", "second")]
            .into_iter()
            .map(|(agent, name)| {
                let (root, gate) = (t.root.clone(), gate.clone());
                std::thread::spawn(move || {
                    let mut ctx = session(&root, agent, false);
                    let note = format!("{name}.md");
                    let token = format!("fresh{trial:03}{name}");
                    gate.wait();
                    append(&mut ctx, &note, &token, None, Some(name))
                })
            })
            .collect();
        let attempts: Vec<Attempt> = writers.into_iter().map(|w| w.join().unwrap()).collect();
        assert!(
            attempts.iter().all(|a| a.label() == "written"),
            "trial {trial}: {attempts:?}"
        );
        let wrong = disagreements(&t.root, &attempts, &mut verifier(&t.root));
        assert!(wrong.is_empty(), "trial {trial}: {wrong:#?}");
    }
}

// ---------------------------------------------------------------------------
// Lock files left behind, as if a process had died
// ---------------------------------------------------------------------------

/// A file's identity and content, to tell "left alone" from "deleted and made again".
#[cfg(unix)]
fn identity(path: &Path) -> (u64, Vec<u8>) {
    use std::os::unix::fs::MetadataExt;
    (
        std::fs::metadata(path).unwrap().ino(),
        std::fs::read(path).unwrap(),
    )
}

/// `<root>/.lock` and `<root>/index/lease.lock` exist, with content, and no process
/// holds them: what a killed server leaves. The next writer writes at once, becomes the
/// indexer, and leaves both files as they are. The locks are held on the open file by
/// the operating system, so a leftover file means nothing and is never removed.
#[cfg(unix)]
#[test]
fn leftover_lock_files_of_a_dead_process_neither_block_nor_get_deleted() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fresh_root(tmp.path());
    let write_lock = t.root.write_lock_path();
    let lease_lock = t.root.lease_path();
    std::fs::create_dir_all(lease_lock.parent().unwrap()).unwrap();
    std::fs::write(&write_lock, "pid 4242 of a writer that died\n").unwrap();
    std::fs::write(&lease_lock, "pid 4242 of an indexer that died\n").unwrap();
    let before = (identity(&write_lock), identity(&lease_lock));

    let started = std::time::Instant::now();
    let mut ctx = indexer_session(&t.root, "bot-a");
    let made = append(&mut ctx, "a.md", "leftover001", None, Some("A"));
    assert_eq!(made.label(), "written");
    assert!(
        started.elapsed() < std::time::Duration::from_secs(10),
        "the write did not wait for the leftover file"
    );
    assert_eq!((identity(&write_lock), identity(&lease_lock)), before);
    let wrong = disagreements(&t.root, &[made], &mut ctx);
    assert!(wrong.is_empty(), "{wrong:#?}");
}

/// `index.lock` (and `HEAD.lock`) in the vault's `.git`, as a git process that died
/// leaves them. A local server runs git in a vault only to create it, so its writes
/// neither wait for these files nor touch them.
#[cfg(unix)]
#[test]
fn a_stale_index_lock_in_the_vaults_git_is_left_alone_by_a_local_write() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fresh_root(tmp.path());
    let mut ctx = indexer_session(&t.root, "bot-a");
    let first = append(&mut ctx, "a.md", "indexlock001", None, Some("A"));
    assert_eq!(first.label(), "written");
    let git_dir = vault_dir(&t.root).join(".git");
    assert!(
        git_dir.is_dir(),
        "the first write made the vault a repository"
    );
    let locks = [git_dir.join("index.lock"), git_dir.join("HEAD.lock")];
    for lock in &locks {
        std::fs::write(lock, "left by a git that died\n").unwrap();
    }
    let before: Vec<_> = locks.iter().map(|l| identity(l)).collect();

    let seen = read_checksum(&mut ctx, "a.md");
    let second = append(&mut ctx, "a.md", "indexlock002", Some(&seen), None);
    assert_eq!(second.label(), "written");
    let third = append(&mut ctx, "b.md", "indexlock003", None, Some("B"));
    assert_eq!(third.label(), "written");
    let after: Vec<_> = locks.iter().map(|l| identity(l)).collect();
    assert_eq!(after, before, "the lock files of git are as they were");

    for lock in &locks {
        std::fs::remove_file(lock).unwrap();
    }
    let wrong = disagreements(&t.root, &[first, second, third], &mut ctx);
    assert!(wrong.is_empty(), "{wrong:#?}");
}

/// A live process holds `<root>/.lock` and does not let go. The next writer waits (30
/// seconds on this commit), is then told so with an error, writes nothing, and does not
/// remove the file. When the holder lets go, the next write goes through.
#[cfg(unix)]
#[test]
#[ignore = "audit P0 evidence, slow: a writer waits 30 seconds for a held write lock, fails cleanly and deletes nothing"]
fn a_held_write_lock_makes_the_next_writer_wait_then_fail_without_deleting_it() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fresh_root(tmp.path());
    let mut ctx = indexer_session(&t.root, "bot-a");
    let first = append(&mut ctx, "a.md", "heldlock001", None, Some("A"));
    assert_eq!(first.label(), "written");
    let seen = read_checksum(&mut ctx, "a.md");
    let path = t.root.write_lock_path();
    let before = identity(&path);

    let holder = std::fs::OpenOptions::new().write(true).open(&path).unwrap();
    holder.lock().unwrap();
    let started = std::time::Instant::now();
    let answer = call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": "a.md", "expected_checksum": seen,
                "observations": [observation("probe heldlock002 lands whole")]}),
    );
    let waited = started.elapsed();
    let error = answer.expect_err("the lock is held by someone else");
    println!(
        "06b held write lock: waited {:.1} s, then code {:?}: {error}",
        waited.as_secs_f64(),
        error.code()
    );
    assert_eq!(error.code(), "internal");
    assert!(error.to_string().contains("another write has held"));
    assert!(
        waited >= std::time::Duration::from_secs(29) && waited < std::time::Duration::from_secs(90),
        "a bounded wait: {waited:?}"
    );
    assert_eq!(identity(&path), before, "the lock file is as it was");
    assert_eq!(read_checksum(&mut ctx, "a.md"), seen, "nothing was written");

    holder.unlock().unwrap();
    let second = append(&mut ctx, "a.md", "heldlock003", Some(&seen), None);
    assert_eq!(second.label(), "written");
    let refused = Attempt {
        note: "a.md".to_string(),
        token: "heldlock002".to_string(),
        expected: Some(seen),
        outcome: Outcome::Refused {
            code: "internal".to_string(),
        },
    };
    let wrong = disagreements(&t.root, &[first, refused, second], &mut ctx);
    assert!(wrong.is_empty(), "{wrong:#?}");
}

// ---------------------------------------------------------------------------
// Files beside a note that the server did not create
// ---------------------------------------------------------------------------

/// The server takes no lock file away. It does take away something else by name:
/// before it writes `a.md` it deletes every file called `.a.md.<anything>.tmp` in the
/// same directory, on the reasoning that writers take turns, so such a file must be
/// what a killed writer left. A file of that name that the owner put there, or that
/// came with a pulled vault, is not the server's to delete: a write must leave every
/// file alone that it did not create.
#[test]
fn a_write_leaves_alone_a_file_it_did_not_create() {
    let tmp = tempfile::tempdir().unwrap();
    let t = fresh_root(tmp.path());
    let mut ctx = indexer_session(&t.root, "bot-a");
    let first = append(&mut ctx, "a.md", "owner000001", None, Some("A"));
    assert_eq!(first.label(), "written");

    // The owner's file, committed to the vault's git by the owner.
    let vault = vault_dir(&t.root);
    let owners = vault.join(".a.md.draft-of-the-owner.tmp");
    std::fs::write(&owners, "the owner's own text\n").unwrap();
    let owner = [
        "-c",
        "user.name=owner",
        "-c",
        "user.email=owner@example.invalid",
    ];
    assert!(git(&vault, &[&owner[..], &["add", "-A"]].concat()).0);
    assert!(
        git(
            &vault,
            &[&owner[..], &["commit", "-q", "-m", "owner"]].concat()
        )
        .0
    );

    let seen = read_checksum(&mut ctx, "a.md");
    let second = append(&mut ctx, "a.md", "owner000002", Some(&seen), None);
    assert_eq!(second.label(), "written");
    let (_, status) = git(&vault, &["status", "--porcelain"]);
    assert!(
        owners.exists(),
        "the write to a.md deleted the owner's file; git status: {status}"
    );
}

// ---------------------------------------------------------------------------
// A reader beside the process that makes the index
// ---------------------------------------------------------------------------

/// Reads `seed.md` again and again while another session takes the lease and makes
/// the catalog for the first time. Returns the errors the reads got, over `rounds`
/// fresh roots.
fn reads_beside_the_first_index_pass(rounds: usize) -> Vec<(usize, String)> {
    let mut errors = Vec::new();
    for round in 0..rounds {
        let tmp = tempfile::tempdir().unwrap();
        let t = fresh_root(tmp.path());
        // Written by a session without the lease: the note is there, the index is not.
        let mut seeder = session(&t.root, "bot-a", false);
        let seed = append(&mut seeder, "seed.md", "seed000000", None, Some("Seed"));
        assert_eq!(seed.label(), "written");
        drop(seeder);
        assert!(!t.root.catalog_path().exists());

        let gate = Arc::new(Barrier::new(2));
        let reader = {
            let (root, gate) = (t.root.clone(), gate.clone());
            std::thread::spawn(move || {
                let mut ctx = session(&root, "bot-b", false);
                gate.wait();
                let mut errors = Vec::new();
                for _ in 0..400 {
                    if let Err(why) = try_read_checksum(&mut ctx, "seed.md") {
                        errors.push(why);
                    }
                }
                errors
            })
        };
        // What a server does when it starts on a root with no index: take the lease
        // and index the vault.
        let mut indexer = indexer_session(&t.root, "bot-a");
        gate.wait();
        sync_vault(&t.root, indexer.lease().unwrap()).unwrap();
        let seen = read_checksum(&mut indexer, "seed.md");
        assert!(seen.starts_with("sha256:"));
        for why in reader.join().unwrap() {
            errors.push((round, why));
        }
    }
    errors
}

/// A `read` of a note that exists must succeed, or say `not_indexed`, whatever another
/// process is doing to the derived index. On this commit a reader that asks during the
/// instant in which the lease holder has created `index/catalog-v1.sqlite` and not yet
/// its tables is told `internal` ("no such table: meta").
#[test]
#[ignore = "audit P1 evidence, slow: fixed by store: an index file is made under another name and renamed into place, so a reader never meets it half made"]
fn a_read_beside_the_first_index_pass_never_fails_with_internal() {
    let rounds = iterations().min(100);
    let errors = reads_beside_the_first_index_pass(rounds);
    let hit: BTreeSet<usize> = errors.iter().map(|(round, _)| *round).collect();
    let mut kinds: BTreeMap<&str, usize> = BTreeMap::new();
    for (_, why) in &errors {
        *kinds.entry(why).or_default() += 1;
    }
    println!(
        "06b reads beside the first index pass: {} of {} reads failed, in {} of {rounds} rounds: {kinds:?}",
        errors.len(),
        rounds * 400,
        hit.len()
    );
    assert!(
        errors.is_empty(),
        "{} reads failed in {} of {rounds} rounds: {kinds:?}",
        errors.len(),
        hit.len()
    );
}
