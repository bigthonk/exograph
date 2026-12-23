//! With the feature `revision` the program's file holds the commit it was built from, and
//! the C library it was built for.
//! `EXOGRAPH_REVISION=$(git rev-parse HEAD) cargo test -p exograph --features revision`.

#[test]
fn the_file_holds_the_commit_and_the_libc_it_was_built_for() {
    let file = std::fs::read(env!("CARGO_BIN_EXE_exograph")).unwrap();
    let stamp = concat!("exograph-revision=", env!("EXOGRAPH_REVISION"), ";").as_bytes();
    let holds = |text: &[u8]| file.windows(text.len()).any(|bytes| bytes == text);
    assert!(holds(stamp));
    assert_eq!(holds(b"exograph-libc=musl;"), cfg!(target_env = "musl"));
    assert_eq!(holds(b"exograph-libc=gnu;"), cfg!(target_env = "gnu"));
}
