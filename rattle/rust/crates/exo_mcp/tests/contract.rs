//! The embedded contract against the repository's file. Cargo only: the path comes from
//! `CARGO_MANIFEST_DIR`, and Rattle never reads this file (its rules take only `src/**`).
//!
//! The file is always there in a checkout, so a missing file fails the test rather than
//! skipping it: a wrong path must not pass silently.

use std::path::Path;

use exo_mcp::contract::TOOLS_V2_JSON;

/// The embedded copy is `docs/contract/tools-v2.json`, byte for byte. The repository
/// root is four directories above this crate (`rattle/rust/crates/exo_mcp`).
#[test]
fn the_copy_is_the_file() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../..");
    let path = root.join("docs/contract/tools-v2.json");
    let shown = path.display();
    let bytes = match std::fs::read(&path) {
        Ok(bytes) => bytes,
        Err(error) => panic!("cannot read {shown}: {error}"),
    };
    let same = bytes == TOOLS_V2_JSON.as_bytes();
    assert!(same, "{shown} differs from contract.rs; copy it again");
}
