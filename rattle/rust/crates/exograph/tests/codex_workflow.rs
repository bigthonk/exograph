//! CI has no installed client or account. Use a disposable Codex double
//! with the real distributed binary and fresh stdio sessions.
#[cfg(unix)]
#[test]
fn codex_workflow() {
    let script = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../../../eval/codex_workflow/run.py");
    let status = std::process::Command::new("python3")
        .arg("-I")
        .arg(script)
        .arg(env!("CARGO_BIN_EXE_exograph"))
        .env_clear()
        .env("PATH", std::env::var_os("PATH").unwrap())
        .status()
        .unwrap();
    assert!(status.success());
}
