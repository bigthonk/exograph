//! `examples/memory-workflow/` replayed with this build: its script as two identities,
//! and the tests that break its rules. They are Python, standard library only. Without
//! `python3` on `PATH` this is skipped, except on CI.
#![cfg(unix)]

use std::path::Path;
use std::process::Command;

#[test]
fn the_portable_memory_workflow_replays() {
    let example = Path::new(env!("CARGO_MANIFEST_DIR")).join("examples/memory-workflow");
    let out = Command::new("python3")
        .arg("-B")
        .arg(example.join("replay_test.py"))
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
