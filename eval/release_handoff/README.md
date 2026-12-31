# Release gate for the offline handoff

Can this platform's installed build recover Alice's corrected launch date, its
history and its evidence after another writer races the correction, a restart
and an offline restore? Can a team member working on a different launch at
the same path see any of Alice's private plan?

Run once **on each native release runner** before promoting that archive.

```sh
python3 eval/release_handoff/run.py --target "$target" --name "$name" \
    --release dist --original original
```

Require exit zero and retain the result for that release and target. A missing
input, a failed check or an unrun target gives no release evidence for that
platform. Never infer the other three results from one pass.

## Inputs and platform claims

Use Python 3.9 or newer with the standard library, Git, `file`, `sh`, `tar`,
`curl` (for local file URLs) and `sha256sum` or `shasum`. Use a trusted
release build and its matching checkout. Set `target` to the matrix target
and `name` to the exact archive version, `vX.Y.Z` or `vX.Y.Z-rc.N`. A build that
is not from a tag has `-dev.<12 hex digits>` after either. The installed
executable must report the version without that: `X.Y.Z` or `X.Y.Z-rc.N`. The
runner takes the following paths.

- `--release` points to a directory containing
  `exograph-$name-$target.tar.gz`, the versioned `install.sh` and
  `SHA256SUMS`. The release job supplies these. For a local archive matching
  the rewrite workspace version, use `packaging/checksums.sh "$name" dist`.
  If the root and rewrite versions differ, use the producing workflow's
  installer and checksums for the root build.
- `--original` points to a directory containing the published
  `exograph-v0.1.0-$target.tar.gz`. Stage this once **before** going offline,
  for example with
  `gh release download v0.1.0 -R bigthonk/exograph -p "exograph-v0.1.0-$target.tar.gz" -D original`.
  The [installer tests](../../packaging/test_install.py) pin its checksum.
  This tests the shipped original. The separate compatibility suite uses
  the later `legacy-rust-final` reference.
- The checkout supplies [the v1 replay](../../demo/memory/replay-v1.json),
  [the stdio client](../mcp.py), [the author ID calculation](../session.py),
  the installer helpers
  and installer template. No account, model, client registration, existing
  root or credentials are needed. The runner never downloads a missing input.

For the release workflow owner, run the command after the installer and
checksums are available, on each of the same four native runners as the
archive builds. Require all four results before drafting the release. The
workflow has no invocation yet. Until wired, this is a manual release step.
The final JSON line records the target, release name, installed binary
SHA-256, original version and replay version.

| Target | Required machine |
|---|---|
| `x86_64-unknown-linux-musl` | Linux x86-64 |
| `aarch64-unknown-linux-musl` | Linux arm64 |
| `x86_64-apple-darwin` | Intel Mac |
| `aarch64-apple-darwin` | Apple silicon Mac |

## Optional first-action check

In the [release workflow](../../.github/workflows/release.yml) install job,
after downloading `exograph-release` into `dist`, use the job's `NAME` and
the native target from the table. Stage the matching original as above.
Run this on each platform before drafting. The workflow does not run it
automatically.

```sh
python3 eval/release_handoff/run.py --target "$target" --name "$NAME" \
    --release dist --original original --check-action
```

This adds two local trials after the offline checks. The runner passes the
absolute path of the fresh install to the [hosted decision observer](../hosted_decision/README.md#change-the-decision-before-dispatch)
as a subprocess. It checks the executable against the selected archive
before and after the trials. Both use seed 1 and start with an amber plan.
The writer then changes the evidence while the reader stays connected.

* `changed` requires a fresh check before the first dispatch, a blue batch
  observed by the receiving worker and its receipt.
* `revoked` withdraws the calibration. The reader keeps access and must
  check again and explicitly abstain. No pool may receive a batch.

Retain the final JSON with the release, target, executable SHA-256 and both
`actions` verdicts. Require `PASS` and exit 0. A wrong first action fails
even if the written answer passes (`FAIL`, exit 1). A missing report,
missing target evidence or unavailable platform is `INCONCLUSIVE` (exit 2)
unless a discrepancy was observed. A run without the flag gives no action
evidence. Installation and offline checks must still succeed.

To exercise the controls with the same archives, run

```sh
python3 eval/release_handoff/test_action.py --target "$target" --name "$NAME" \
    --release dist --original original
```

This requires a pass, then rejects a stale client that dispatches to amber
before reporting blue or abstention, and checks that a missing report is
inconclusive. The observer uses disposable homes, synthetic jobs, separate
writer and reader credentials and loopback HTTP. Only the observer brokers
the client's reads. Use trusted local processes sharing an OS user. This
tests a scripted client and one change before its final read. It cannot
exclude a later race or verify a model, deployment or other platform.

## Optional companion compatibility check

Because the [action-check companion](../../examples/action-check/README.md#as-an-optional-mcp-tool)
is distributed from source while `exograph` is packaged per platform, a mixed
installation can still advertise `action_check` while disagreeing with the
packaged core on response shape or action outcomes.

From the [release workflow](../../.github/workflows/release.yml) install job
(after downloading `exograph-release` into `dist` and staging `original`), pass
the explicit companion path to `run.py`. This keeps the default release workflow
unchanged and may be combined with `--check-action`.

```sh
python3 eval/release_handoff/run.py --target "$target" --name "$NAME" \
    --release dist --original original \
    --companion examples/action-check/server.py
```

To run only the companion compatibility check directly against the executable
extracted from the selected archive (verified against `SHA256SUMS`, without
needing `--original`), run:

```sh
python3 eval/release_handoff/companion.py --target "$target" --name "$NAME" \
    --release dist --companion examples/action-check/server.py
```

The checker runs only the extracted service executable and the supplied
companion path in isolated temporary homes (including the standalone
`--version` check, whose output is validated before entering provenance). It
never substitutes a checkout binary when a packaged feature is missing, and
checks both the executable and companion SHA-256 digests from initial
extraction through the end of the run. It records archive, executable
(`--version` and authenticated hosted `status` version), companion (`sha256`,
`serverInfo`, protocol version) provenance and `skipped_platforms`.

1. **Discovery**: runs `initialize`, `notifications/initialized` and bounded
   paginated `tools/list`, requiring read-only `action_check` with an
   object `inputSchema` that accepts representative `action` and `handoff`
   arguments (including pinned observation locations) and consistent discovery
   and tool-declaration metadata across trials.
2. **Decision agreement**: reuses the [hosted decision](../hosted_decision/score.py)
   seed 1 expectations on a disposable loopback server with separate writer and
   reader credentials:
   - `unchanged`: core expects `amber`; companion must return `proceed` with the
     pinned revision.
   - `corrected`: writer supersedes the calibration in a second note
     (`bench/update.md`) without changing the original file's bytes; core expects
     `blue`; companion must return `review` with `superseded` and the exact
     replacement location.
   - `revoked`: writer withdraws the calibration in `bench/update.md`; core
     expects `abstain`; companion must return `review` with `superseded` and the
     exact withdrawal location.
3. **Access boundaries**: validates the private-vault observation against the
   writer's receipt, then verifies that a private-vault handoff (`person/ada`)
   returns fail-closed `unavailable` (`cannot_verify`), repeats the valid shared
   handoff to confirm the companion is not stuck in `cannot_verify`, and checks
   that revoking the reader's credential (independently confirming the service
   rejects the revoked token while keeping the writer session healthy) also
   returns fail-closed `unavailable` (`cannot_verify`). Snapshot checks at
   observation points (before launch, after discovery, before and after each
   tool call, and after companion shutdown) detect persistent unauthorized
   changes across protected root state (all files, directories, symlinks and
   permission modes under the temporary root, including root-level entries,
   `exograph.toml`, `credentials/`, and `vaults/` with `.git/` and `.exograph/`,
   excluding only the server's runtime `index/` directory and exact
   receipt-verified writer updates and credential revocation). Output scanners
   check stdout and stderr for raw or JSON-escaped credentials or private canary
   text, and writer session, companion, and temporary root cleanup failures are
   recorded.

Require `PASS` and exit 0 on each native release runner before making claims
about that platform.

* `FAIL` (exit 1) reports a negative result: a wrong action verdict (such as
  `proceed` on a corrected or revoked decision, or `review` on an unchanged
  one), an access-boundary or read-only violation, unsafe tool metadata, or a
  checksum or version mismatch. A recorded wrong action stands even if the reply
  is otherwise incomplete, and even if a later step of the same trial fails.
  Also `FAIL`: a writer's receipt whose update note is not on disk
  (`update_note_missing`), a session issued to the revoked token whatever is
  refused after it (`credential_not_revoked`), a writer session that still
  answers after its close (`core_session_not_closed`), and a `SHA256SUMS` with
  more than one line for the archive (`duplicate_checksum`), which the
  installer refuses too.
* `INCONCLUSIVE` (exit 2) reports missing data or unavailable capability:
  another target platform, missing archive or companion inputs, a packaged
  service lacking hosted or credential support, an unlaunchable companion or
  missing `action_check` tool, an incomplete reply, or a companion returning
  `unavailable` (`cannot_verify`) against a healthy core. Also `INCONCLUSIVE`:
  an `inputSchema` with a keyword the checker cannot evaluate anywhere it
  applies, including under `not`; a call whose actual arguments the declared
  `inputSchema` does not accept, which is then not sent
  (`arguments_rejected_by_schema`); and a private-vault read that the service
  could not serve, such as an `internal` error (`private_read_unavailable`).
  Never treat `INCONCLUSIVE` as a pass or as proof of a wrong action.

To exercise the explicit companion and negative-control stubs (incomplete reply,
`cannot_verify`, wrong action verdict, missing tool, paginated writable tool,
private-vault verdict bypass without identifiers, sticky `cannot_verify` after
private-vault check, revoked-credential bypass, Unicode-escaped inline
disclosure, shutdown JSON-escaped disclosure, and oversized-reply disclosure)
against the same local archive, run:

```sh
python3 eval/release_handoff/test_companion.py --target "$target" --name "$NAME" \
    --release dist --original original \
    --companion examples/action-check/server.py
```

Limitations: each run covers only the host's native target and lists the
remaining targets under `skipped_platforms`; never infer other platforms from
one pass. Read-only checks compare snapshots at observation points and therefore
detect persistent modifications rather than transient files created and deleted
entirely within a single companion call. The server runs over loopback HTTP with
synthetic data and disposable credentials, so this does not test remote TLS,
reverse proxies, deployment configuration, external models, or races between
check and action.

## What a pass covers

1. Install the native archive through its actual installer in a disposable
   home and compare executable bytes. Run the [demo](../memory.md) in
   plain text and with `--json`, also with `--same-client` and with
   `--without-correction`. Check the displayed events, answer and whole JSON
   replay against the fixture. A build without the demo command cannot pass.
2. Replay the story through separate stdio processes. Start with Thursday
   and Scout's inference from the checklist. In a different team, Bob
   writes a Tuesday plan with the same title and path, verified on disk. Carol and Alice's
   Relay each find only their own launch, and an explicit read of the
   other vault must fail exactly as for an absent vault and on an empty
   root with the same configuration. Check each search's complete vault
   list and probe both vaults' distinctive terms. Do this before the correction
   as a control. Alice's private edits must leave Carol's answers, including
   scores, unchanged.
3. Race Alice's Friday correction against Scout's invitation update on
   one checksum. Require one success and one stale edit. Reread and
   reapply just the stale edit once. Check each writer's read-set against
   that session's actual reads. Any uncertain outcome fails the run.
4. Restart with fresh readers. Check both edits, the replacement in both
   directions, validity dates, line hashes, locations, authors, provenance, write IDs and
   checklist evidence. Stop all clients, copy only `exograph.toml` and
   the complete `vaults/` working trees to an empty root, remove the old
   one, run `sync --no-fetch` and require identical answers.
5. Repeat the tool exercise starting from a root created, written and
   indexed by v0.1.0. Install the candidate over it before the race,
   sync offline and require the pre-correction citations to survive.
   Search scores and ordering may change across versions.
   No manual root migration is allowed.

`python3 eval/release_handoff/run_test.py` checks release names, version
mismatches, first-action verdicts and companion compatibility verdicts without a
release.

To test the offline checker, substitute `test_gate.py` for `run.py` without
`--check-action`. It first requires a working release, then injects missing data,
a scope leak and damaged responses. Each must fail for the expected reason.

The clients are simulated. Personal and team setup here is automatic in
the temporary root. Real client connections and the team membership tables
in `exograph.toml` require separate setup for a live pilot. Homebrew, manual
extraction, Cargo installs, hosted use and real client settings need their
own checks before making claims about those paths. This gate uses the cold
reader approach of #379. Keep the seven-writer stress test (#383) and
deeper restore with mirrors and missing logs (#382) separate.
