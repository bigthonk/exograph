//! `examples/memory-workflow/` replayed with this build: its script as two identities,
//! and the tests that break its rules. They are Python, standard library only. Without
//! `python3` on `PATH` this is skipped, except on CI.
#![cfg(unix)]

use std::path::Path;
use std::process::Command;

/// Runs one class of tests of `replay_test.py`.
fn replay_tests(class: &str) {
    let example = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../examples/memory-workflow");
    let out = Command::new("python3")
        .arg("-B")
        .arg(example.join("replay_test.py"))
        .arg(class)
        .env("EXOGRAPH_BINARY", env!("CARGO_BIN_EXE_exograph"))
        .output();
    let out = match out {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound && std::env::var_os("CI").is_none() => {
            eprintln!("skipped: no python3 on PATH");
            return;
        }
        out => out.unwrap(),
    };
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
}

#[test]
fn the_memory_workflow_replays_as_two_identities() {
    replay_tests("Works");
}

#[test]
fn the_replay_fails_when_a_rule_of_the_workflow_is_broken() {
    replay_tests("Broken");
}
