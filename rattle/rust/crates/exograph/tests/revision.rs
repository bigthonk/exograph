//! With the feature `revision` the program's file holds the commit it was built from.
//! `EXOGRAPH_REVISION=$(git rev-parse HEAD) cargo test -p exograph --features revision`.

#[test]
fn the_file_holds_the_commit_it_was_built_from() {
    let file = std::fs::read(env!("CARGO_BIN_EXE_exograph")).unwrap();
    let stamp = concat!("exograph-revision=", env!("EXOGRAPH_REVISION"), ";").as_bytes();
    assert!(file.windows(stamp.len()).any(|bytes| bytes == stamp));
}
