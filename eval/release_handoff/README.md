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
and `name` to the exact archive version, `vX.Y.Z` or `vX.Y.Z-rc.N`. A run of the
release workflow by hand adds `-dev.<12 hex digits>` to either. The installed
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

`python3 eval/release_handoff/run_test.py` checks, without a release, which names are
accepted and that a program of another version is refused.

To test the checker, substitute `test_gate.py` for `run.py` with the same
arguments. It first requires a working release, then injects missing data,
a scope leak and damaged responses. Each must fail for the expected reason.

The clients are simulated. Personal and team setup here is automatic in
the temporary root. Real client connections and the team membership tables
in `exograph.toml` require separate setup for a live pilot. Homebrew, manual
extraction, Cargo installs, hosted use and real client settings need their
own checks before making claims about those paths. This gate uses the cold
reader approach of #379. Keep the seven-writer stress test (#383) and
deeper restore with mirrors and missing logs (#382) separate.
