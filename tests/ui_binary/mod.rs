//! Use the same process-level acceptance tests with either implementation.
//! The in-process calls and schema checks remain the reference oracle.
pub fn binary() -> std::ffi::OsString {
    std::env::var_os("EXOGRAPH_UI_TEST_BIN")
        .unwrap_or_else(|| env!("CARGO_BIN_EXE_exograph").into())
}
