# Portable Rust cutover

The repository root builds the distributed product. Run these commands from
the root of a full clone. The default package is `crates/exograph`.

```sh
cargo build --locked
target/debug/exograph --version
cargo test --locked --workspace --no-fail-fast
packaging/build-ui.sh --release
target/release/exograph demo
```

The [contribution guide](../CONTRIBUTING.md) lists the Linux test environment
and Node requirements. Remove old paths from build scripts and client entries.
Rebuild and check the actual executable before restarting clients. An older
binary already on PATH or installed by crates.io will not change automatically.

| Previous checkout | Current checkout |
|---|---|
| rattle/rust/Cargo.toml | Cargo.toml |
| rattle/rust/crates, platform, compat | crates, platform, compat |
| rattle/rust/target | target |
| rattle/rt/crates | rattle/crates |
| rattle/MODULE.bazel | MODULE.bazel |
| root SQLite implementation | [legacy-rust-final](https://github.com/bigthonk/exograph/tree/legacy-rust-final) |

## Existing memories

Stop the old servers and back up the entire memory root. Keep the Markdown,
configuration, Git mirrors and existing SQLite files in place. Run the new
program against that same root. It reads notes immediately. Use
`exograph sync --root PATH --no-fetch` to rebuild code indexes from existing
mirrors. The [portable index](../crates/exo_tools/NOTES.md#the-index-on-disk)
lives in index/rattle-v1. It does not need a SQL conversion. To go back,
stop the new servers and point the old binary at the same root, then sync.
[Installer tests](../packaging/test_install.py) check the old database files
stay unchanged through upgrade and rollback using checksum-pinned v0.1.0 archives.

## Preserved comparisons

[Compatibility fixtures](../fixtures/compat/README.md) replay the tagged
original's answers without building it. The [last pre-cutover tree](https://github.com/bigthonk/exograph/tree/f064211c4e0884f5aa300a6b6c71cb3402d2c85a)
also preserves the old audit reproducers and later comparison helpers.
The import examples and UI process tests have independent Cargo workspaces.
The property and fuzz harnesses use portable crates. None belongs to the
release dependency graph.

Run `python3 rattle/check.py` for native crate structure. The actual native
build and differential tests require an x86-64 Linux AVX2 builder and the
[bootstrapped toolchain](../rattle/TOOLCHAIN.md). From the repository root
run `python3 rattle/check.py --bazel bazel`. Historical proof reports retain
their original revisions and labels. A source-layout check cannot certify
the native build.
