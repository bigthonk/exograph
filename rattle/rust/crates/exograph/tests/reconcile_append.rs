//! "Did my write land?" (eval/interrupted_writes), from a fresh local process.
mod common;

use std::collections::BTreeMap;
use std::fs;
use std::io::Write;
use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

use common::Home;
use exo_json::{Value, parse_bytes};

const WHO: &[&str] = &["--as", "agent:codex", "--for", "person:alice"];
const TARGET: &str = r#""vault":"person/alice","note":"projects/test.md""#;

fn cmd(home: &Home) -> Command {
    let mut c = Command::new(env!("CARGO_BIN_EXE_exograph"));
    c.env_clear()
        .env("HOME", home.path())
        .env("PATH", std::env::var_os("PATH").unwrap())
        .current_dir(home.path());
    c
}

fn append(home: &Home, request: &str) -> Value {
    let out = cmd(home)
        .args(["call", "--root", "memory"])
        .args(WHO)
        .args(["note_append", request])
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    parse_bytes(&out.stdout).unwrap()
}

fn request(revision: &str, words: &str) -> String {
    batch(revision, &[words])
}

fn batch(revision: &str, words: &[&str]) -> String {
    let observations = words
        .iter()
        .map(|text| format!(r#"{{"category":"decision","text":"{text}","provenance":"stated","unsourced":"Synthetic review"}}"#))
        .collect::<Vec<_>>()
        .join(",");
    format!(r#"{{{TARGET},{revision},"observations":[{observations}]}}"#)
}

fn next(receipt: &Value, words: &str) -> String {
    next_batch(receipt, &[words])
}

fn next_batch(receipt: &Value, words: &[&str]) -> String {
    batch(
        &format!(r#""expected_checksum":{}"#, receipt["checksum"]),
        words,
    )
}

fn fixture() -> (Home, String) {
    let (home, earlier) = seeded();
    (home, next(&earlier, "Use oak"))
}

fn seeded() -> (Home, Value) {
    let home = Home::new();
    let init = cmd(&home)
        .args([
            "init",
            "--root",
            "memory",
            "--name",
            "alice",
            "--no-clients",
        ])
        .output()
        .unwrap();
    assert!(init.status.success());
    let first = append(
        &home,
        &request(r#""title":"Test""#, "Unrelated private observation"),
    );
    let earlier = append(&home, &next(&first, "Use oak"));
    (home, earlier)
}

// Include the notes, log, author records, config and index in the no-write check.
fn snapshot(dir: &Path) -> BTreeMap<PathBuf, Vec<u8>> {
    let mut files = BTreeMap::new();
    for entry in fs::read_dir(dir).unwrap() {
        let path = entry.unwrap().path();
        if path.is_dir() {
            files.extend(snapshot(&path));
        } else {
            files.insert(path.clone(), fs::read(path).unwrap());
        }
    }
    files
}

fn run(home: &Home, op: &str, root: &str, who: &[&str], body: &str, expected: &str) -> Value {
    run_at(home, op, "baseline", root, who, body, expected)
}

fn run_at(
    home: &Home,
    op: &str,
    file: &str,
    root: &str,
    who: &[&str],
    body: &str,
    expected: &str,
) -> Value {
    let before = snapshot(&home.path().join(root));
    let mut child = cmd(home)
        .args(["reconcile-append", op, file])
        .args(who)
        .args(["--root", root])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    child
        .stdin
        .take()
        .unwrap()
        .write_all(body.as_bytes())
        .unwrap();
    let out = child.wait_with_output().unwrap();
    assert_eq!(before, snapshot(&home.path().join(root)));
    assert_eq!(
        out.status.success(),
        expected != "unresolved",
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let result = parse_bytes(&out.stdout).unwrap_or_else(|_| {
        panic!(
            "{op} failed to report JSON: {}",
            String::from_utf8_lossy(&out.stderr)
        )
    });
    assert_eq!(result["status"].as_str(), Some(expected), "{result}");
    if expected == "unresolved" {
        assert_eq!(result.as_object().unwrap().len(), 1);
        assert!(!String::from_utf8_lossy(&out.stderr).contains("Use oak"));
    }
    result
}

#[test]
fn no_delivery_then_lost_reply_and_two_competing_appends() {
    let (home, draft) = fixture();
    let check = |expected| run(&home, "check", "memory", WHO, &draft, expected);
    check("unresolved");
    run(&home, "capture", "memory", WHO, &draft, "captured");
    let file = home.path().join("baseline");
    assert_eq!(file.metadata().unwrap().mode() & 0o777, 0o600);
    let saved = fs::read_to_string(&file).unwrap();
    assert!(!saved.contains("Unrelated") && !saved.contains("Use oak"));
    run(&home, "capture", "memory", WHO, &draft, "unresolved");
    check("unchanged");

    // Only this test sees the receipt, never the recovering process.
    let receipt = append(&home, &draft);
    let found = check("matched");
    assert_eq!(found["write_id"], receipt["write_id"]);
    assert_eq!(found["line_id"], receipt["written"][0]["line_id"]);
    assert_eq!(found["line"], receipt["written"][0]["line"]);
    let other = append(&home, &next(&receipt, "Use pine"));
    assert_eq!(check("matched"), found);
    append(&home, &next(&other, "Use oak"));
    check("unresolved");
    assert_eq!(saved, fs::read_to_string(file).unwrap());
}

#[test]
fn binding_access_and_missing_evidence() {
    let (home, draft) = fixture();
    let root = home.path().join("memory");
    for (path, bytes) in snapshot(&root) {
        let copy = home
            .path()
            .join("decoy")
            .join(path.strip_prefix(&root).unwrap());
        fs::create_dir_all(copy.parent().unwrap()).unwrap();
        fs::write(copy, bytes).unwrap();
    }
    run(&home, "capture", "memory", WHO, &draft, "captured");
    run(&home, "check", "decoy", WHO, &draft, "unresolved");
    run(
        &home,
        "check",
        "memory",
        &["--as", "person:alice"],
        &draft,
        "unresolved",
    );
    run(
        &home,
        "check",
        "memory",
        WHO,
        &draft.replace("oak", "pine"),
        "unresolved",
    );
    let check = || run(&home, "check", "memory", WHO, &draft, "unresolved");
    let file = home.path().join("baseline");
    fs::set_permissions(&file, fs::Permissions::from_mode(0o644)).unwrap();
    check();
    fs::set_permissions(&file, fs::Permissions::from_mode(0o600)).unwrap();
    let real = home.path().join("original");
    fs::rename(&file, &real).unwrap();
    std::os::unix::fs::symlink(&real, &file).unwrap();
    check();
    fs::remove_file(&file).unwrap();
    fs::rename(real, &file).unwrap();

    let config = root.join("exograph.toml");
    let original = fs::read_to_string(&config).unwrap();
    fs::write(&config, original.replace("agents.codex", "agents.other")).unwrap();
    check();
    fs::write(config, original).unwrap();

    run(&home, "check", "memory", WHO, &draft, "unchanged");
    append(&home, &draft);
    let vault = root.join("vaults/person/alice");
    fs::remove_dir_all(vault.join(".exograph/writes")).unwrap();
    check();
    fs::remove_file(vault.join("projects/test.md")).unwrap();
    check();
}

#[test]
fn stale_draft_incomplete_read_and_unattributed_new_line() {
    let (home, draft) = fixture();
    let note = home
        .path()
        .join("memory/vaults/person/alice/projects/test.md");
    let old = fs::read_to_string(&note).unwrap();
    run(
        &home,
        "capture",
        "memory",
        WHO,
        &draft.replace("projects/test.md", "other.md"),
        "unresolved",
    );
    run(&home, "capture", "memory", WHO, &draft, "captured");
    fs::write(&note, format!("{old}- [decision] Use oak #stated\n")).unwrap();
    run(&home, "check", "memory", WHO, &draft, "unresolved");
    fs::write(&note, format!("{old}{}", "more\n".repeat(2001))).unwrap();
    run(&home, "check", "memory", WHO, &draft, "unresolved");
    fs::remove_file(home.path().join("baseline")).unwrap();
    fs::write(&note, format!("{old}\n")).unwrap();
    run(&home, "capture", "memory", WHO, &draft, "unresolved");
    assert!(!home.path().join("baseline").exists());
}

#[test]
fn same_words_need_the_same_evidence_and_author() {
    let (home, draft) = fixture();
    run(&home, "capture", "memory", WHO, &draft, "captured");
    let other = append(&home, &draft.replace("Synthetic review", "Other meeting"));
    run(&home, "check", "memory", WHO, &draft, "unresolved");
    let mine = append(&home, &next(&other, "Use oak"));
    let found = run(&home, "check", "memory", WHO, &draft, "matched");
    assert_eq!(found["write_id"], mine["write_id"]);

    let competing = cmd(&home)
        .args([
            "call",
            "--root",
            "memory",
            "--as",
            "person:alice",
            "note_append",
        ])
        .arg(next(&mine, "Use oak"))
        .output()
        .unwrap();
    assert!(competing.status.success());
    run(&home, "check", "memory", WHO, &draft, "unresolved");
}

#[test]
fn sourced_decision_with_explicit_dates() {
    let (home, draft) = fixture();
    let sources = home.path().join("memory/vaults/person/alice/sources");
    fs::create_dir_all(&sources).unwrap();
    fs::write(
        sources.join("review.md"),
        "---\ntitle: Review\n---\n# Review\nUse oak.\n",
    )
    .unwrap();
    let draft = draft.replace(r#""unsourced":"Synthetic review""#,
        r#""sources":[{"title":"Review","at":"m1"}],"date":"2026-10-01","effective_from":"2026-11""#);
    run(&home, "capture", "memory", WHO, &draft, "captured");
    let receipt = append(&home, &draft);
    let found = run(&home, "check", "memory", WHO, &draft, "matched");
    assert_eq!(found["write_id"], receipt["write_id"]);
}

#[test]
fn local_stdio_client_keeps_the_original_harness() {
    let (home, draft) = fixture();
    let mut flags = vec!["--harness", "review 1"];
    flags.extend_from_slice(WHO);
    run(&home, "capture", "memory", &flags, &draft, "captured");

    let mut writer = cmd(&home)
        .args(["serve", "--root", "memory"])
        .args(WHO)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let messages = r#"{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"review","version":"1"}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"note_append","arguments":DRAFT}}
"#.replace("DRAFT", &draft);
    writer
        .stdin
        .take()
        .unwrap()
        .write_all(messages.as_bytes())
        .unwrap();
    let out = writer.wait_with_output().unwrap();
    assert!(out.status.success());
    let receipt = out
        .stdout
        .split(|b| *b == b'\n')
        .filter_map(|line| parse_bytes(line).ok())
        .find(|frame| frame["id"].as_u64() == Some(2))
        .unwrap();
    let receipt = &receipt["result"]["structuredContent"];
    assert_eq!(receipt["author"]["harness"].as_str(), Some("review 1"));
    run(&home, "check", "memory", WHO, &draft, "unresolved");
    let found = run(&home, "check", "memory", &flags, &draft, "matched");
    assert_eq!(found["write_id"], receipt["write_id"]);
}

#[test]
fn help_and_bad_usage_do_not_need_a_root() {
    let home = Home::new();
    let help = cmd(&home)
        .args(["reconcile-append", "--help"])
        .output()
        .unwrap();
    assert!(help.status.success());
    assert!(
        String::from_utf8(help.stdout)
            .unwrap()
            .contains("capture|check")
    );
    let bad = cmd(&home).arg("reconcile-append").output().unwrap();
    assert_eq!(bad.status.code(), Some(2));
    let missing = cmd(&home)
        .args([
            "reconcile-append",
            "capture",
            "baseline",
            "--root",
            "memory",
        ])
        .output()
        .unwrap();
    assert_eq!(missing.status.code(), Some(2));
    assert!(
        cmd(&home)
            .args(["reconcile-append", "capture", "--help"])
            .output()
            .unwrap()
            .status
            .success()
    );
}

#[test]
fn person_can_check_but_cannot_store_a_baseline_in_the_root() {
    let (home, draft) = fixture();
    let person = ["--as", "person:alice"];
    run_at(
        &home,
        "capture",
        "memory/before",
        "memory",
        &person,
        &draft,
        "unresolved",
    );
    let oversized = draft.clone() + &" ".repeat(exo_cli::ANSWER_MAX_BYTES + 1 - draft.len());
    run(
        &home,
        "capture",
        "memory",
        &person,
        &oversized,
        "unresolved",
    );
    let implicit = draft.replace(r#""vault":"person/alice","#, "");
    run(&home, "capture", "memory", &person, &implicit, "unresolved");
    run(&home, "capture", "memory", &person, &draft, "captured");
    let out = cmd(&home)
        .args(["call", "--root", "memory"])
        .args(person)
        .args(["note_append", &draft])
        .output()
        .unwrap();
    assert!(out.status.success());
    let found = run(&home, "check", "memory", &person, &draft, "matched");
    assert_eq!(
        found["write_id"],
        parse_bytes(&out.stdout).unwrap()["write_id"]
    );
}

fn with_another_observation(draft: &str) -> String {
    draft.replace(
        "]}",
        r#",{"category":"rule","text":"Keep dry","provenance":"stated","unsourced":"Review"}]}"#,
    )
}

#[test]
fn an_unrelated_batch_does_not_hide_a_single_write() {
    let (home, draft) = fixture();
    run(&home, "capture", "memory", WHO, &draft, "captured");
    let receipt = append(&home, &draft);
    append(
        &home,
        &with_another_observation(&next(&receipt, "Use pine")),
    );
    let found = run(&home, "check", "memory", WHO, &draft, "matched");
    assert_eq!(found["write_id"], receipt["write_id"]);
}

#[test]
fn a_matching_line_with_a_sibling_is_not_the_single_write() {
    let (home, draft) = fixture();
    run(&home, "capture", "memory", WHO, &draft, "captured");
    append(&home, &with_another_observation(&draft));
    run(&home, "check", "memory", WHO, &draft, "unresolved");
}

const HANDOFF: [&str; 3] = ["Use oak", "Keep dry", "Inspect tomorrow"];

fn check_batch(home: &Home, draft: &str, expected: &str, count: usize) -> Value {
    let note = home
        .path()
        .join("memory/vaults/person/alice/projects/test.md");
    let observations = || {
        fs::read_to_string(&note)
            .unwrap()
            .lines()
            .filter(|line| line.starts_with("- ["))
            .count()
    };
    assert_eq!(observations(), count);
    let result = run(home, "check", "memory", WHO, draft, expected);
    assert_eq!(observations(), count);
    result
}

#[test]
fn lost_batch_reply_with_an_earlier_identical_handoff() {
    let (home, seed) = seeded();
    let earlier = append(&home, &next_batch(&seed, &HANDOFF));
    let draft = next_batch(&earlier, &HANDOFF);
    run(&home, "capture", "memory", WHO, &draft, "captured");
    let file = home.path().join("baseline");
    assert_eq!(file.metadata().unwrap().mode() & 0o777, 0o600);
    let saved = fs::read_to_string(&file).unwrap();
    assert!(saved.len() <= 150 && !HANDOFF.iter().any(|s| saved.contains(s)));
    check_batch(&home, &draft, "unchanged", 5);

    let receipt = append(&home, &draft);
    let found = check_batch(&home, &draft, "matched", 8);
    assert_ne!(found["write_id"], earlier["write_id"]);
    assert_eq!(found["write_id"], receipt["write_id"]);
    assert_eq!(found["written"], receipt["written"]);
    assert_eq!(found["written"].as_array().unwrap().len(), 3);
    check_batch(&home, &draft.replace("tomorrow", "today"), "unresolved", 8);
    let later = append(&home, &next(&receipt, "Use pine"));
    assert_eq!(check_batch(&home, &draft, "matched", 9), found);
    append(&home, &next_batch(&later, &HANDOFF));
    check_batch(&home, &draft, "unresolved", 12);
    assert_eq!(fs::read_to_string(file).unwrap(), saved);
}

#[test]
fn separate_writes_cannot_supply_one_handoff_or_precede_it_on_the_same_revision() {
    let (home, seed) = seeded();
    let draft = next_batch(&seed, &HANDOFF);
    run(&home, "capture", "memory", WHO, &draft, "captured");
    let first = append(&home, &next_batch(&seed, &HANDOFF[..1]));
    check_batch(&home, &draft, "unresolved", 3);
    let rest = append(&home, &next_batch(&first, &HANDOFF[1..]));
    check_batch(&home, &draft, "unresolved", 5);
    // A different attempt on the new revision can have the exact same author and text.
    append(&home, &next_batch(&rest, &HANDOFF));
    check_batch(&home, &draft, "unresolved", 8);
}

#[test]
fn batches_require_the_whole_write_in_order_with_the_same_evidence() {
    for words in [
        &HANDOFF[..2],
        &[HANDOFF[0], HANDOFF[2], HANDOFF[1]],
        &[HANDOFF[0], HANDOFF[1], HANDOFF[2], "Extra"],
    ] {
        let (home, seed) = seeded();
        let draft = next_batch(&seed, &HANDOFF);
        run(&home, "capture", "memory", WHO, &draft, "captured");
        append(&home, &next_batch(&seed, words));
        check_batch(&home, &draft, "unresolved", 2 + words.len());
    }

    let (home, seed) = seeded();
    let draft = next_batch(&seed, &HANDOFF);
    run(&home, "capture", "memory", WHO, &draft, "captured");
    append(
        &home,
        &draft.replacen("Synthetic review", "Other meeting", 1),
    );
    check_batch(&home, &draft, "unresolved", 5);
}

#[test]
fn batch_needs_a_complete_authorized_read_even_if_every_line_is_visible() {
    let (home, seed) = seeded();
    let draft = next_batch(&seed, &HANDOFF);
    run(&home, "capture", "memory", WHO, &draft, "captured");
    append(&home, &draft);
    run(
        &home,
        "check",
        "memory",
        &["--as", "person:alice"],
        &draft,
        "unresolved",
    );
    let note = home
        .path()
        .join("memory/vaults/person/alice/projects/test.md");
    let old = fs::read_to_string(&note).unwrap();
    fs::write(&note, format!("{old}{}", "more\n".repeat(2001))).unwrap();
    check_batch(&home, &draft, "unresolved", 5);
}

#[test]
fn an_identical_batch_after_a_relation_only_write_is_a_different_attempt() {
    let (home, seed) = seeded();
    let draft = next_batch(&seed, &HANDOFF);
    run(&home, "capture", "memory", WHO, &draft, "captured");
    let relation = format!(
        r#"{{{TARGET},"expected_checksum":{},"relations":[{{"type":"uses","target":"Oak"}}]}}"#,
        seed["checksum"]
    );
    let changed = append(&home, &relation);
    append(&home, &next_batch(&changed, &HANDOFF));
    check_batch(&home, &draft, "unresolved", 5);
}

#[test]
fn a_batch_by_a_different_author_is_not_mine() {
    let (home, seed) = seeded();
    let draft = next_batch(&seed, &HANDOFF);
    run(&home, "capture", "memory", WHO, &draft, "captured");
    let out = cmd(&home)
        .args([
            "call",
            "--root",
            "memory",
            "--as",
            "person:alice",
            "note_append",
            &draft,
        ])
        .output()
        .unwrap();
    assert!(out.status.success());
    check_batch(&home, &draft, "unresolved", 5);
}

#[test]
fn repeated_observations_keep_their_positions_when_the_writer_adds_spacing() {
    for original in [
        "# Test",
        "# Test\r\n\r\n## Observations\r\n## Relations\r\n",
        "# Test\n\n## Observations\n\n",
    ] {
        let (home, _) = seeded();
        let note = home
            .path()
            .join("memory/vaults/person/alice/projects/test.md");
        fs::write(note, original).unwrap();
        let checksum = exo_hash::note_checksum(original.as_bytes());
        let draft = batch(
            &format!(r#""expected_checksum":"{checksum}""#),
            &["Check", "Check"],
        );
        run(&home, "capture", "memory", WHO, &draft, "captured");
        let receipt = append(&home, &draft);
        let found = check_batch(&home, &draft, "matched", 2);
        assert_eq!(found["written"], receipt["written"]);
        assert_eq!(found["write_id"], receipt["write_id"]);
    }
}

#[test]
fn batch_limits_and_missing_write_ids() {
    let (home, seed) = seeded();
    for words in [&[][..], &["Check"; 51]] {
        let invalid = next_batch(&seed, words);
        run(&home, "capture", "memory", WHO, &invalid, "unresolved");
        assert!(!home.path().join("baseline").exists());
    }
    let draft = next_batch(&seed, &["Check"; 50]);
    run(&home, "capture", "memory", WHO, &draft, "captured");
    let receipt = append(&home, &draft);
    let found = check_batch(&home, &draft, "matched", 52);
    assert_eq!(found["written"], receipt["written"]);
    fs::remove_dir_all(
        home.path()
            .join("memory/vaults/person/alice/.exograph/writes"),
    )
    .unwrap();
    check_batch(&home, &draft, "unresolved", 52);
}
