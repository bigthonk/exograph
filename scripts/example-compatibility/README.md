# Can this binary run the examples in this checkout?

Before following an example, run this from the repository root with the
executable you intend to use. Give a path, including the filename. Repeat
`--binary` to compare builds in order, even when they print the same version.

```sh
python3 scripts/example-compatibility/check.py --binary "$(command -v exograph)"
```

Use a trusted checkout, Python 3.11+ on Linux or macOS and trusted executables.
For the installed handoff, put Git, Claude Code (`claude`) and Codex (`codex`)
on PATH. No account, model, live root or client credentials are needed. The
client CLIs register or inspect settings in disposable homes. Python drives
the tool calls.

## What runs

| Workflow | Exograph commands | What must work |
| --- | --- | --- |
| [Verify citations](../verify-citations/README.md) | `call` | Follow the pager correction two hops. Verify a team citation, then treat revoked access and a missing note alike as incomplete. |
| [Installed handoff](../../eval/installed_handoff/README.md) | `sync`, `init`, `serve`, `call` | Run both client directions, recover Friday, open the citation, exclude the private canary and retain both disputed alternatives. |
| [Recorded history](../../examples/recorded-history/README.md) | `serve` | Recover €50 as recorded and €80 with the later correction, repeat after rebuild and check that missing and denied give the same unknown. |
| [Client freshness](../../examples/client-freshness/README.md) | `serve` | A live reader sees the writer's correction across read, search and links. The old receipt is stale. A hidden vault and an absent note both give unknown. |

[check.py](check.py) lists the exact drivers, test names and files. It copies
only these public inputs to temporary homes and supplies the binary to each
driver. The pager test compares a JSON example from the README as data.
No Markdown commands are executed. The handoff uses the checkout's installer
and resolver sources. This measures the combination with this checkout.
An archive alone lacks the helper scripts.

## Reading the JSON

Each array entry has the reported `version` (null if unavailable) and four
`results`. Look for your workflow and its first failing `step`. For example,
`claude-code -> codex retrieval` means the first receiver failed to retrieve
the expected correction. Open the linked workflow to reproduce that step.
The report omits paths supplied by the operator, notes and child diagnostics.

- `missing_prerequisite` means the executable, a required program or an input
  was missing or setup could not run. Other independent checks still run.
- `unavailable_command` means the first required command absent from the
  binary's `exograph <command>` usage lines in `--help`. This depends on the
  published help format. An advertised but broken command goes on to the
  smoke test.
- `incompatible_response` means a version or help probe failed, or the actual
  workflow failed its check. This can include unsupported flags, client version
  differences and incomplete answers. It does not establish the cause or
  prove that any decision was rejected or absent.
- `inconclusive` means the outer time or output limit was reached or a test
  run exited successfully without confirming all the selected tests.
- `pass` requires the driver to succeed and confirm all selected checks.
  It covers these fixtures and callers only. It grants no access.

Exit 0 requires every row to pass. Exit 1 means at least one row did not
pass. Exit 2 indicates a usage error. Each version and help probe has five
seconds. Each workflow has 60 seconds (120 for handoff) and every invocation
has a 64 KiB combined output limit. Drivers also enforce their own deadlines.
If the checker stops a driver at the output limit, the partial output cannot
establish which assertion failed. The report names the driver and limit.
On systems without `waitid` and `WNOWAIT`, the checker stops the process group
on interruption and leaves normal shutdown of descendants to the driver.
Only PATH is inherited by the launched programs. Use absolute PATH entries.
Temporary homes and process group limits do not sandbox untrusted code.
No hosted calls or configured remote repositories are tested. In particular,
history here uses a root with no repositories.

## Reproduce the comparison

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH="$PWD/rattle/rust/target/debug/exograph"
python3 scripts/example-compatibility/test_check.py -v
python3 scripts/example-compatibility/check.py --binary "$EXOGRAPH"
python3 scripts/example-compatibility/check.py --binary scripts/example-compatibility/incomplete.py
```

The last command should exit 1. The fixture advertises only `call` and returns
an empty object for it. Without `EXOGRAPH`, the tests skip the live comparison.
If Git or a client is missing, the live test expects a missing prerequisite
for the handoff and still requires the other three workflows to pass.
The default suite checks successful driver summaries with simulated replies.
For the release rows, stage and verify each archive first, following the
[handoff instructions](../../eval/installed_handoff/README.md#release-and-checkout-results)
with its version and an empty directory for each. Supply both extracted paths.

```sh
python3 scripts/example-compatibility/check.py \
  --binary target/release-check/exograph-v0.2.0-x86_64-unknown-linux-musl/exograph \
  --binary target/older/exograph-v0.1.0-x86_64-unknown-linux-musl/exograph
```

Measured on Linux x86-64 with the workflows at `74ddd63ca`, Python 3.12.3,
Git 2.43.0, Claude Code 2.1.354 and Codex CLI 0.179.0. Both published binaries
are from the musl archives. The portable build used Cargo's debug profile.

| Binary | Citations | Installed handoff | History | Freshness |
| --- | --- | --- | --- | --- |
| Checkout 0.2.0 | Pass | Pass | Pass | Pass |
| Published v0.2.0 | Pass | Pass | Pass | Pass |
| Published v0.1.0 | Incompatible, pager search | Incompatible, Claude Code to Codex retrieval | Incompatible, February cutoff | Pass |
| 0.0.0-fixture | Incompatible, pager search | Unavailable `sync` | Unavailable `serve` | Unavailable `serve` |

For v0.1.0 the pager search required a catalog that the fresh fixture lacked.
The first receiving client did not get the expected `superseded_by` link.
The February history check returned `unknown` where the fixture expects
a current answer. These are the first failures in the checkout workflows.
The comparison does not retry with a different setup or broader access.

Linux arm64, both macOS targets, other releases and other client versions
are untested here. These samples do not establish a minimum version.
