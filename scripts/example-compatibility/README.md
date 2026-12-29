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
the tool calls. For [Codex project memory](../../examples/memory-workflow/clients/codex.md),
run the separate check below even if all four default rows pass.

## Which workflows can each client's executable run?

Review each local stdio registration yourself. Copy only its trusted
Exograph executable's absolute path. Resolve bare commands in the client's
launch environment first. Your shell may find a different build. For example,
after building and staging the release as [below](#reproduce-the-comparison),
compare three client launches using two builds.

```sh
checkout="$PWD/rattle/rust/target/debug/exograph"
release="$PWD/target/release-check/exograph-v0.2.0-x86_64-unknown-linux-musl/exograph"
python3 -B scripts/example-compatibility/clients.py \
  --client codex-dev "$checkout" codex-workflow,client-freshness \
  --client codex-release "$release" codex-workflow \
  --client editor "$checkout" verify-citations,reconcile-append
```

Give each launch a unique public label (1–64 ASCII letters, digits, dots,
underscores or hyphens, starting with a letter or digit). Request a
comma-separated subset of `verify-citations`, `installed-handoff`,
`recorded-history`, `client-freshness`, `codex-workflow` and
[`reconcile-append`](reconcile-append/README.md). Only `installed-handoff`
uses installed client CLIs in disposable profiles. This list is the entire
input. Never supply a client config, arguments, secrets, a shell command
or a wrapper. The checker reads no existing profiles and forwards no launch
arguments. It prints labels, versions and hashes. Keep the report private
if they identify sensitive builds.

Read `clients` in input order. Each row lists only that label's requests.
Identical SHA-256 values share one run of each requested probe, including
aliases and byte-for-byte copies. The [statuses](#reading-the-json) and
exit codes below apply. A run of the two 0.2.0 builds can show
`unavailable_command` for one client's Codex setup even when both passed
the default checks.

- For a missing command, follow `fallback`. For Codex, keep the registration
  and use the [manual ask-first workflow](../../examples/memory-workflow/WORKFLOW.md)
  after checking identity and access. For an uncertain append, stop for
  review. Never resend a write based on this report.
- `passing_binary_labels` identifies candidates that passed that same
  check. If empty, try the portable build below and rerun before switching.
  Review only the executable. Keep the intended root, caller, permissions
  and consent unchanged. Never borrow another client's settings.
- A missing binary or prerequisite, a broken reply or an inconclusive check
  leaves support unverified. Check `step` and repeat without widening access.
  For handoff and Codex, `simulated_recall` records a confirmed scripted
  pass or `unknown`. The configured `connection` and
  `observed_client_behavior` stay `unverified` even on success. Separately
  verify `status` through the intended client and [observe a fresh
  session](../../eval/codex_workflow/README.md#ordinary-prompt-test-separate-from-ci).

Use standalone executables and a private temporary location that permits
execution. Write each path exactly as the client launches it. The checker
does not tidy it. A spelling the system refuses to run, such as a file's
path ending in `/` or `/.`, is a missing prerequisite (`step` is `binary`)
even next to a passing label for the same file. Each digest gets one
`--version` call on the restricted Codex probe PATH, even for default
workflows. A wrapper that needs other tools may fail here. The checker runs
a digest-verified copy and rechecks the copy and each original launch path.
A detected change invalidates the affected results (`inconclusive`,
`binary changed`). Keep the files in place. These checks cannot exclude
transient swaps or verify path-dependent behavior, custom environments,
running processes or remote connections. Trusted code only. To run the
regression tests, use
`EXOGRAPH="$EXOGRAPH" python3 -B scripts/example-compatibility/test_clients.py -v`.

## Can this binary set up the Codex workflow?

Before choosing a policy in your own profile, run

```sh
python3 scripts/example-compatibility/check.py --codex-workflow --binary "$(command -v exograph)"
```

This selects just `codex-workflow`. It needs Git and the checkout, including
the [offline Codex double](../../eval/codex_workflow/codex.py). The check
gives the executable a temporary home and a PATH containing only Python,
Exograph, Git and, for setup, the double. It never uses an installed Codex.
Use a temporary directory with a simple path suitable for the project check.

The JSON includes the executable's `binary_sha256` and the checkout's Git
`checkout_head`. Either can be null if unavailable. HEAD identifies the
revision, excluding local edits. Use a clean checkout and keep the binaries
in place during the run. Version alone cannot distinguish these builds.

- A separate `codex-workflow --help` probe checks the Cargo command omitted
  from shared top-level help. An explicit unknown-command reply gives
  `unavailable_command`. Broken or unexpected help gives `incompatible_response`.
- An `incompatible_response` at `registration` means init or the initial
  registration and server check failed. Later steps check the consented
  `private policy`, project `scope` and `cleanup`. Removal must keep the
  registration intact. The entire temporary profile is discarded after the run.
- A pass requires the scripted [codex-workflow-1 journey](../../eval/codex_workflow/README.md).
  Alice's Codex agent writes privately, corrects Monday to Friday and
  recovers the exact revision in a fresh process. The journey also checks
  refusal of a write to Bob's vault and rejects false receipts and lost writes.
  If this sequence fails, `inconclusive` at `scripted recall unknown` means
  the checker could not establish recall. Missing or inaccessible evidence
  never proves a decision was absent. No broader access is tried.

This tests neither real client prompt rendering nor autonomous model behavior.
It uses the offline journey and a focused setup and removal check. The full
evaluation also exercises policy changes, overrides and conflicting guidance.

After the build and release staging steps below, compare all three in one run.
The mixed result exits 1.

```sh
python3 scripts/example-compatibility/check.py --codex-workflow \
  --binary "$EXOGRAPH" \
  --binary target/release-check/exograph-v0.2.0-x86_64-unknown-linux-musl/exograph \
  --binary scripts/example-compatibility/incomplete.py
```

| Linux x86-64 executable | Default four | Codex workflow |
| --- | --- | --- |
| Cargo debug 0.2.0 built from `a59db5da6` | All pass | Pass |
| Published v0.2.0 musl | All pass | Unavailable command |
| 0.0.0-fixture | See below | Unavailable command |

Other releases and platforms were not measured for this check.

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

A copied Python file can import a module that the list leaves out. Before a
driver starts, [imports.py](imports.py) reads the `import` and `from` statements
of the case's `.py` files without running them. It looks for each module beside
the importing file and in the case's `folders`, the folders that its files put
on `sys.path`. A module that the checkout has there and the list lacks gives
`check_fault`. The order of the folders is not modelled, so every match has to
be copied. A module is a file `name.py` or a folder `name` with `__init__.py`.
Any other folder of that name is no match, whatever is in it.

The reader checks the hand-written `folders` against the paths the files
add. This matters even when the copy contains a module of the right name.
For example, a driver may prepend a folder with a different `run.py`.
Each of these gives `check_fault` as well:

- A file adds a folder other than its own to `sys.path` and the case
  omits it, or the case lists a folder that no file adds. The reader follows
  the cases' top-level `insert`, `append` and slice assignments with paths
  built from `__file__`, literal names and simple assignments. It reports a
  direct use of `sys.path` it cannot check.
- An import that is not beside its file, in no listed folder and not of the
  standard library of the running Python. Usually a folder is missing from
  `folders`, or the list names the wrong one.
- An import of a standard name that is not beside its file and in no listed
  folder, while a file of that name (`statistics.py`, or `statistics/__init__.py`)
  is somewhere below `examples/`, `eval/` or another top folder that the case
  takes a file or a folder from, and the case does not copy it. A folder that
  the list forgot may put that file before the standard module. Copy it, or
  give it another name.
- A listed folder that the case does not need: no file outside it imports a
  module that is in it. A folder that does not exist is one of these.

Known limits. The reader checks the folders of the case as a whole. It
does not simulate path order, aliases of `sys`, rebinding of names such as
`Path` or `str`, or changes made by other programs. It can flag an unrelated
file with a standard name. A top-level package without `__init__.py` is
reported, although Python would import it. The reader checks only the first
name of a standard module, so a misspelt standard submodule passes. It misses
`importlib`, `__import__`, `exec` and other
ways to load code without an import statement, a package that changes
`__path__` or `__package__`, programs that a file starts, and files that are
not named `.py`.

## Reading the JSON

Each default array entry has the reported `version` (null if unavailable) and four
`results`. Look for your workflow and its first failing `step`. For example,
`claude-code -> codex retrieval` means the first receiver failed to retrieve
the expected correction. Open the linked workflow to reproduce that step.
The report omits paths supplied by the operator, notes and child diagnostics.

- `missing_prerequisite` means the executable, a required program or an input
  was missing or setup could not run. Other independent checks still run.
- `check_fault` means the check could not establish that the files it copies
  for this workflow are enough to run it. Usually the list of files is out of
  date in this checkout, and the `step` is the module that the case does not
  copy. Otherwise the `step` is the file with an import that no folder of the
  case has, a missing or extra search folder, a file with an unsupported
  use of `sys.path`, or a file that Python cannot parse.
  The driver was not started, so the row says nothing about the binary. Report
  it as a defect of the check.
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
Only PATH is inherited by the default workflows. Use absolute PATH entries.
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
The `Imports` tests need no binary. They hold every case to its list of files
and fail when a named file imports a module that the case does not copy. They
also give each case a wrong folder, a forgotten one and one too many, and
require `check_fault` before a driver starts.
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
