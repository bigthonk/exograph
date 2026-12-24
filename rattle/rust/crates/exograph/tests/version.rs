//! The program reports the version cargo builds it as, which is the workspace's: exo_cli,
//! which prints it, takes it from the same line (`exo_cli/tests/version.rs`). Cargo only:
//! it starts the program.

use std::process::Command;

#[test]
fn the_program_reports_its_own_version() {
    let ran = Command::new(env!("CARGO_BIN_EXE_exograph"))
        .arg("--version")
        .output()
        .unwrap();
    assert!(ran.status.success());
    assert_eq!(
        String::from_utf8_lossy(&ran.stdout),
        concat!("exograph ", env!("CARGO_PKG_VERSION"), "\n")
    );
}
