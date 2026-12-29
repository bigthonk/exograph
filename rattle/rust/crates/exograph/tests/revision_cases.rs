//! Exercise real service capture and authorized case reading in isolated homes.
fn run_eval_script(name: &str) {
    let script = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../../../eval/revision_cases")
        .join(name);
    let status = std::process::Command::new("python3")
        .args(["-I", "-B"])
        .arg(script)
        .args(["--binary", env!("CARGO_BIN_EXE_exograph")])
        .env_clear()
        .env("PATH", std::env::var_os("PATH").unwrap())
        .status()
        .unwrap();
    assert!(status.success(), "{name} failed");
}

#[test]
fn hall_before_v1_capture() {
    run_eval_script("capture.py");
}

#[test]
fn hall_before_v1_read() {
    run_eval_script("read.py");
}
