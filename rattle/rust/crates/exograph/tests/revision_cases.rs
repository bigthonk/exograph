//! Exercise both real service transports in an isolated home.
#[test]
fn hall_before_v1_capture() {
    let script = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../../../eval/revision_cases/capture.py");
    let status = std::process::Command::new("python3")
        .args(["-I", "-B"])
        .arg(script)
        .args(["--binary", env!("CARGO_BIN_EXE_exograph")])
        .env_clear()
        .env("PATH", std::env::var_os("PATH").unwrap())
        .status()
        .unwrap();
    assert!(status.success());
}
