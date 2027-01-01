# Which implementation uses the SQL schemas?

- Date: 2026-12-29
- Source: the existing release workflow and issue #1389
- Status: clarification of the existing layout

The [freeze](2026-12-23-freeze-the-original.md) keeps the original for comparison.
Its [store](https://github.com/bigthonk/exograph/blob/legacy-rust-final/src/store/db.rs) embeds the two SQL files in the v2 contract.
They remain normative for that implementation. Their statements are unchanged.

The [release workflow](../../.github/workflows/release.yml) builds the portable
Rust implementation. Its [derived index](../../crates/exo_tools/NOTES.md#the-index-on-disk)
has a different physical representation. Issue [#1389](https://github.com/bigthonk/exograph/issues/1389)
labels the distinction so readers can tell which layout to expect.
This clarification changes no wire format, vault data, permissions or migration steps.
