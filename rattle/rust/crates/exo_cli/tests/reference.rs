//! The skeleton program against what the original Rust implementation did, as recorded
//! in `fixtures/compat/` (its README.md), for the groups that need no tools. The other
//! groups, and these with the complete program, are played in
//! `crates/exograph/tests/reference.rs`.

use std::path::Path;

// Cargo would look for a versioned dev-dependency on crates.io when packaging
// exo_cli. The fixture player stays unpublished, so compile it as a test module.
pub mod exo_compat {
    include!("../../../compat/src/lib.rs");
}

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
