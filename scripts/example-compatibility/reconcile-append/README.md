# Can this executable recover a lost append reply?

Run this separate probe alongside the [four default checks](../README.md),
before relying on [local recovery](../../../rattle/rust/crates/exograph/cargo/reconcile.md).
From a trusted checkout on Linux or macOS with Python 3.11+, give the path
of the trusted executable your client actually launches.

```sh
python3 -B scripts/example-compatibility/reconcile-append/probe.py --binary "$(command -v exograph)"
```

Use the registered executable's absolute path if it differs from the one
on PATH. Repeat `--binary` to compare results in order. Each row reports
the executable's SHA-256, reported version, checkout HEAD and host OS and
architecture. Keep the checkout clean and the executable in place. HEAD
excludes local edits and identifies the probe checkout, not the build
source. A missing digest, version or Git revision is null.

| Status | Evidence |
| --- | --- |
| `unavailable_command` | The executable explicitly rejected `reconcile-append --help` as an unknown command. |
| `missing_prerequisite` | The executable, fixture, synthetic write or complete independent read was unavailable. Recovery remains unverified. |
| `incompatible_response` | Unexpected command help, wrong recovery result, unsafe baseline or changed files during recovery. At `observation`, a complete read contradicts the expected single append. |
| `inconclusive` | An unexpected unresolved result, a limit or an unconfirmed fixture run. Stop for review. |
| `pass` | Capture and all three checks below succeeded on the disposable note. |

Exit 0 requires every row to pass. Exit 1 means some row did not pass.
Exit 2 indicates a usage error. The existing `check.py` defaults are unchanged.

## What is verified

The probe checks the command's own usage line, then uses a temporary home,
restricted PATH and `init --no-clients`. No existing profile or root is
needed. All tool calls use the same agent acting for Alice in her private
vault. The fixture creates a note with an earlier identical decision.

1. Capture the exact proposed append with its original checksum. Only a
   private baseline (0600) outside the root may be added. Check for
   `unchanged` before sending.
2. Send the append once and discard stdout. A fresh `check` must return
   `matched`. A separate detailed read must show exactly one new observation
   with the reported line number, line ID and distinct write ID.
3. Check with a missing baseline. Require `unresolved` and exit 1.

Each check and the independent read must leave the files unchanged, including the note,
log, index and baseline. Before/after snapshots cannot rule out every
transient write. The probe allows five seconds apiece for version and help,
60 seconds for the fixture and 64 KiB for captured replies. Temporary
homes and limits do not sandbox untrusted code.

## Using the result

A pass covers this local `call` example only. It verifies no live client,
stdio harness, hosted connection, real transport failure or particular
user write. Keep the [workflow's access and approval checks](../../../examples/memory-workflow/WORKFLOW.md#if-the-connection-closes-mid-task).
Only use recovery with permission and the original local launch, identity,
vault and request. Capture before the approved write. For stdio, follow the
[original harness instructions](../../../rattle/rust/crates/exograph/cargo/reconcile.md).
If evidence is missing, access changes or the result is unresolved, stop
without retrying or widening access. An unchanged note cannot rule out an
in-flight write.

## Reproduce

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH="$PWD/rattle/rust/target/debug/exograph"
python3 -B scripts/example-compatibility/reconcile-append/test_probe.py -v
python3 -B scripts/example-compatibility/reconcile-append/probe.py --binary "$EXOGRAPH"
```

Without `EXOGRAPH` the live tests skip. To compare the release, [verify and
extract its archive](../../../eval/installed_handoff/README.md#release-and-checkout-results)
and add a second `--binary` with its extracted executable path. On Linux
x86-64 the Cargo debug build from `0c12ae286` passed and the published
v0.2.0 musl binary reported `unavailable_command`. Both reported 0.2.0
and passed all four default workflows. Other releases and platforms were
not tested here.
