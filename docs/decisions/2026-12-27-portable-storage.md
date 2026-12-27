# Distinguish the portable release from the frozen SQL layout

The [original implementation freeze](2026-12-23-freeze-the-original.md)
preserves a comparison target. Its physical index layout remains in the v2
contract. The [release workflow](../../.github/workflows/release.yml) builds
the portable Rust workspace, whose [store](../../rattle/rust/crates/exo_tools/src/store.rs)
has its own file layout. Label the historical material and link to the
[portable layout](../ARCHITECTURE.md#portable-rust-storage) at each entry point.

This editorial clarification leaves the frozen schemas, protocol, vault format
and behavior unchanged. When the workspaces move, verify the links against the
release workflow and repeat the temporary-root check in the architecture guide.
