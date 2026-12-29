# What still needs the original Rust package?

Inventory for [#1389](https://github.com/bigthonk/exograph/issues/1389), checked
against `123151208` and the changes here. The [release](../.github/workflows/release.yml)
comes from `rattle/rust/`. The [original](decisions/2026-12-23-freeze-the-original.md)
is a comparison target. Removing it and moving the workspaces belong to
[#352](https://github.com/bigthonk/exograph/issues/352) after release validation.
These are repository changes. Leave existing roots and their SQLite files alone.

## Changes before retirement

| Candidate | Consumer check and action |
| --- | --- |
| Root binary lookup in the demo | Setup, tour, decision drift and the visualization scripts now use the portable Cargo output. Explicit binary options still work for comparisons. The launch recording instructions use the portable demo too. `--fresh` must keep checking **both** indexer leases because an old server can still be live. |
| Original search source in the regex benchmark | The standalone `exo_regex/tools/differential` benchmark read a file outside the checkout and failed before the first comparison. It now uses the portable `exo_search/src/hits.rs` for both matchers. Prior timings used different input. |
| `demo/viz/layout.py`'s private `_ang_dist` | A tracked-tree search found only the definition. No layout or recording caller remained. Removed and checked with `demo/viz/check.py`. |
| Root-only installer regression driver | Ported the four cases from `tests/install_sh.rs` to [portable Cargo tests](../rattle/rust/crates/exograph/tests/install_sh.rs) with `common::Home` and `exo_hash`. No dependency on the root library, `tempfile` or `sha2`. Keep the frozen copy with its suite until retirement. |

## What stays and why

We compared root and portable Rust sources with Cargo's `.d` inputs for all targets,
checked manifest dependencies against source uses, and inspected feature gates,
non-workspace tools and the workflows. A file absent from a default binary
can still build in a test, feature, generator or platform configuration.

| Candidate | Last consumer or reason to keep |
| --- | --- |
| Root `src/`, manifest and lock | All root source modules appeared in Cargo inputs. `src/store/db.rs` embeds both SQL schemas. The store and `src/mcp/events/` use `rusqlite` with bundled `libsqlite3-sys`. Retire them with the original. Keep SQL as [reference](decisions/2026-12-29-portable-index-reference.md). |
| Other root direct dependencies | `src/git/` uses gix, `src/syntax/` the tree-sitter runtime and grammars, `src/text/` regex, `src/mcp/` rmcp, Tokio, hyper, hyper-util, http and http-body-util. Config and wire formats use toml, serde and serde_json. `src/util.rs` and `src/access/credential.rs` use sha2, unicode-normalization, getrandom and subtle. `src/store/config.rs` uses libc on Unix. Tests still use tempfile. None can be dropped independently on this evidence. |
| Portable crates and lock | The release graph reaches all 36 dialect crates and `platform/`. Only `exo_platform` needs a registry dependency directly, signal-hook for shutdown. All four release targets resolve signal-hook-registry, errno and libc with it. windows-sys and windows-link are target-specific lock entries. No release target resolves SQLite. |
| Alternate mains, drivers and fixtures | `exograph/cargo/main.rs` connects Git, processes and signals. Bazel builds `src/main.rs` in that crate and Cargo tests it as `rattle_main`. The CLI skeleton and full binary each replay [compatibility fixtures](../fixtures/compat/README.md) via `compat/`. Keep the recorder, differences, shared vaults, demo replay and `legacy-rust-final` (`58a25c57b`). The installer tests use the distinct, checksum-pinned **v0.1.0** archives. |
| Sources outside Cargo's workspace builds | The five Rust sources under `exo_regex/tools/` belong to two standalone Cargo workspaces. Keep the benchmark, random and Unicode comparisons, case generator and Unicode table generator with their [generated test cases and tables](../rattle/rust/crates/exo_regex/NOTES.md#how-the-tests-were-made). Bazel also needs the dialect crates for [native comparisons](../rattle/COMPARISON.md). |
| Generated UI and site | `packaging/build-ui.sh` builds `ui/dist` twice. Both workspaces' `ui` features consume the embed list. Release archives also need the licence notices, default browser integration and the `revision` marker for parity. Keep `site/`, its offline demo and story assets for Pages, web checks and both site tests. The portable site test still reads the root package name and minimum Rust version for the published 0.1.0 crate. |
| Root examples and audit packages | `examples/import` uses the original vault parser and path helpers. `tests/import_apply.rs` needs both examples and the original test kit. `eval/import_plan.py` queries the catalog. Both `docs/audits/harness/2026-12-p1-*` manifests depend on the root by path with separate locks. Keep original audit reports and reproducers as historical evidence. |

## CI and the remaining work for #352

* In [CI](../.github/workflows/ci.yml), `rust`, `props`, the root half of
  `deny` and the original site check still cover the frozen package.
  Port outstanding import, audit and site checks before removing those jobs
  or paths. The `demo` job still explicitly builds and passes the original
  binary, overriding local defaults. Switch its build, three invocations and
  prerequisite together. The `examples` job builds the root `import` example:
  three tests of `examples/import/exposure` take their plans from it, and the
  [runner](../scripts/example-tests/README.md) fails their file when they skip.
  Keep the portable `rewrite` checks, script lint,
  scope and required checks, web journeys and Pages export.
* [#350](https://github.com/bigthonk/exograph/issues/350) still needs
  `ui/scripts/parity.mjs`, the root UI test harnesses and original build
  for comparison. Keep both until the packaged UI comparison is signed off.
  `release.yml` and `publish.yml` already use portable packaging. The
  crates.io switch remains off.
* [#571](https://github.com/bigthonk/exograph/issues/571) needs a matched
  control. Keep the archived scores, `comparison` job, and the two store
  markers in `eval/compare/retirement.py`. The weekly [evaluation](../.github/workflows/eval.yml)
  still builds the original. Pass the candidate explicitly to setup,
  session, oracle and replay as in the [evaluation inventory](../eval/rewrite/README.md#what-the-existing-scripts-assume).
  Replace the SQLite size probe in `eval/measure.py` before comparing stores.
  The memory-workflow replay, team walkthrough, decision-record recorder
  and capture tests also look for `target/release/exograph`. Root
  `tests/memory_workflow.rs` passes its own build explicitly. Recheck those
  drivers and their recorded answers when the portable workspace takes that path.

## Recheck the graphs and migration

Run the [Cargo gates](../CONTRIBUTING.md#the-gates-every-change-passes) and
compare the normal dependency graphs, including non-default features.

```sh
cargo tree --locked --all-features --target all -i libsqlite3-sys
(
for target in x86_64-unknown-linux-musl aarch64-unknown-linux-musl aarch64-apple-darwin x86_64-apple-darwin
do
  tree=$(cargo tree --manifest-path rattle/rust/Cargo.toml --locked --target "$target" --all-features -p exograph -e normal --prefix none) || exit 1
  printf '%s\n' "$tree"
  if printf '%s\n' "$tree" | grep -i '^[^ ]*sqlite'; then exit 1; fi
done
)
```

On each release host use its archive target and a fresh output directory.
The following commands run on x86-64 Linux with the musl Rust target, musl notices and Node installed.

```sh
name=$(packaging/version.sh --name)
dist=$(mktemp -d)
packaging/build.sh x86_64-unknown-linux-musl "$name" "$dist"
packaging/checksums.sh "$name" "$dist"
python3 packaging/test_install.py --release "$dist" --name "$name"
```

The test downloads the pinned v0.1.0 archive unless given `--original DIR`
with a local copy. It uses disposable homes and checks the [portable index](ARCHITECTURE.md#portable-release)
and absence of SQLite under `index/` on a clean installation, then checks note and code
search on upgrade, unchanged legacy databases, configuration and note, and
a return to the original binary.
