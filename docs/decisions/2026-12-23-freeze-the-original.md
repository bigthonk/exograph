# The original Rust implementation is frozen

- Date: 2026-12-23
- Decided by: the owner, in issue #347 (part of consolidating on the rewrite); the choice
  of tag and the shape of the fixtures were made by its pull request
- Status: in effect

## Why

Exograph exists three times in this repository: the original in `src/`, the rewrite in
Rattle's Rust dialect (`rattle/rust/`) and the native Rattle rewrite (`rattle/rt/`). The
original is to be retired (#352). Until now the rewrite was compared with it by running
both, in tests that did nothing when the original was not built, and by a harness that was
never in the repository. Neither would outlive the original, and neither could show that
nothing was lost.

## Decision

1. **The tag `legacy-rust-final` names the original as it is compared.** It is not
   `v0.1.0`: the web UI and its API (#34) came after that release, and the rewrite has to
   catch up with them too (#350). The name does not start with `v`, so pushing the tag
   releases nothing.
2. **From this tag on, `src/` takes only fixes that the comparison needs.** New behaviour
   goes into the rewrite. A fix to `src/` that changes an answer moves the comparison: it
   gets a new tag (`legacy-rust-final-2`), and the fixtures are recorded again from it.
3. **What the original does is recorded in `fixtures/compat/`**, and
   `cargo test -p exo_cli -p exograph` in `rattle/rust` compares the rewrite with it. The
   original is not needed for that. A missing fixture fails.
4. **Each known difference is listed in `fixtures/compat/differences.json`** and marked
   where a fixture shows it, as deliberate or as a gap with its issue. Everything else
   that differs is a regression.

## Consequences

- Closing a gap (#348, #349, #350) takes its marks away; the tests fail until it does.
- The fixtures can be recorded again from the tag at any time
  (`fixtures/compat/README.md`), also after `src/` is gone.
- `exograph demo` (#365) came to `src/` after the freeze. The tag stays where it is, so
  the fixtures do not have the command, and the rewrite does not have it yet. The rewrite
  needs it before the original is removed (#352).
- The fixtures hold what the original did, its mistakes included. Making the rewrite do better is
  a deliberate difference, written down in the crate's `NOTES.md`.
