# Proposed lint settings (not applied)

Two files a later change could adopt. Neither is in effect: Cargo reads lint settings
from `Cargo.toml` and Clippy reads `clippy.toml` from the repository root, and nothing
there refers to this folder.

- `lints.toml`: a `[lints]` table to paste into `Cargo.toml`.
- `clippy.toml`: Clippy's own configuration, to be placed at the repository root.

Both files say, lint by lint, what the setting is for and how many hits it had on the
audited commit. The findings file of the run says which of them it recommends adopting
and in what order.
