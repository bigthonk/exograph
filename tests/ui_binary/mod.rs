//! Use the same process-level acceptance tests with either implementation.
//! The in-process calls and schema checks remain the reference oracle.
pub fn binary() -> std::ffi::OsString {
    std::env::var_os("EXOGRAPH_UI_TEST_BIN")
        .unwrap_or_else(|| env!("CARGO_BIN_EXE_exograph").into())
}

/// The two implementations keep separate disposable indexes over the same mirror.
pub fn sync_candidate(root: &std::path::Path) {
    if let Some(binary) = std::env::var_os("EXOGRAPH_UI_TEST_BIN") {
        let sync = std::process::Command::new(binary)
            .args(["sync", "--no-fetch", "--root"])
            .arg(root)
            .output()
            .unwrap();
        assert!(sync.status.success(), "{sync:?}");
    }
}
