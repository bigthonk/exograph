//! The skeleton program against what the original Rust implementation did, as recorded
//! in `fixtures/compat/` (its README.md), for the groups that need no tools. The other
//! groups, and these with the complete program, are played in
//! `crates/exograph/tests/reference.rs`.

use std::path::Path;

fn check(group: &str) {
    let skeleton = Path::new(env!("CARGO_BIN_EXE_exograph-skeleton"));
    exo_compat::check(skeleton, exo_compat::Program::Skeleton, group);
}

#[test]
fn help_version_and_usage_errors() {
    check("usage");
}

#[test]
fn init() {
    check("init");
}

#[test]
fn status_and_its_errors() {
    check("status");
}

#[test]
fn credentials_and_refused_servers() {
    check("credential");
}
