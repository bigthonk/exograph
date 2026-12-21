//! Loading stores from files. These read files outside the crate, so they are a cargo
//! integration test (rattle/CONVENTIONS.md, "Tests"): Rattle's rules read only `src/**`.

use exo_trust::{MAX_STORE_BYTES, SYSTEM_STORE_FILES, TrustError, TrustStore};

/// A file of the test's own under the temporary directory.
fn scratch(name: &str) -> std::path::PathBuf {
    std::env::temp_dir().join(format!("exo_trust-{}-{name}", std::process::id()))
}

#[test]
fn a_missing_file_is_no_store() {
    assert!(matches!(
        TrustStore::from_file("/nonexistent/exo_trust/store.pem"),
        Err(TrustError::NoStore(_))
    ));
}

#[test]
fn a_file_without_certificates_is_an_empty_store() {
    let path = scratch("empty.pem");
    std::fs::write(&path, b"# nothing here\n").unwrap();
    let result = TrustStore::from_file(path.to_str().unwrap());
    std::fs::remove_file(&path).unwrap();
    assert!(matches!(result, Err(TrustError::EmptyStore(_))));
}

#[test]
fn a_file_over_the_limit_is_refused_without_reading_it_all() {
    let path = scratch("huge.pem");
    std::fs::write(&path, vec![b'\n'; MAX_STORE_BYTES + 1]).unwrap();
    let result = TrustStore::from_file(path.to_str().unwrap());
    std::fs::remove_file(&path).unwrap();
    match result {
        Err(TrustError::NoStore(why)) => assert!(why.ends_with("larger than 16 MiB"), "{why}"),
        other => panic!("{other:?}"),
    }
}

#[test]
fn the_machine_s_store_loads_where_there_is_one() {
    if std::path::Path::new(SYSTEM_STORE_FILES[0]).is_file() {
        let s = TrustStore::from_file(SYSTEM_STORE_FILES[0]).unwrap();
        assert!(!s.is_empty());
        assert_eq!(s.skipped(), 0);
    }
}
