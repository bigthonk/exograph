# Atlas from a clean archive

Can a visitor install the candidate, see a first memory grow on the open
Atlas and follow it to its source, including after restarting the UI?

Use a **trusted local release archive** and its `SHA256SUMS`, with the checkout
at the candidate commit. The checksum file checks integrity. Verify provenance
separately. Each native runner needs Git, tar, curl, sh, sha256sum or shasum,
Node 24 and Chromium for Playwright.

Set `name` to the release name, including the leading `v`. For a local rehearsal
on one native runner, set `target` to its triple below and follow the
[release build prerequisites](../../.github/workflows/release.yml), then run

```sh
name=$(packaging/version.sh --name)
packaging/build.sh "$target" "$name" dist
packaging/checksums.sh "$name" dist
```

## Run on each native runner

After staging or building the archive, prepare the browser and build the UI
afresh from the clean candidate checkout before going offline.

```sh
(cd ui && npm ci && npx playwright install chromium-headless-shell && npm run build)
```

On Linux, add `--with-deps` to the Playwright install command if the runner
lacks Chromium's system libraries.

Run only the matching command from the repository root. Replace `dist` with
the location of the staged files. For the focused tests, substitute `test.mjs`
for `run.mjs` with the same arguments. They require a real pass. They check
that the runner rejects a missing archive or wrong checksum before calling
the installer, and detects a stale embedded JavaScript file even when its
filename and the binary revision still match.

```sh
# ubuntu-24.04
node eval/launch_archive/run.mjs --target x86_64-unknown-linux-musl --archive "dist/exograph-$name-x86_64-unknown-linux-musl.tar.gz" --manifest dist/SHA256SUMS

# ubuntu-24.04-arm
node eval/launch_archive/run.mjs --target aarch64-unknown-linux-musl --archive "dist/exograph-$name-aarch64-unknown-linux-musl.tar.gz" --manifest dist/SHA256SUMS

# macos-15
node eval/launch_archive/run.mjs --target aarch64-apple-darwin --archive "dist/exograph-$name-aarch64-apple-darwin.tar.gz" --manifest dist/SHA256SUMS

# macos-15-intel
node eval/launch_archive/run.mjs --target x86_64-apple-darwin --archive "dist/exograph-$name-x86_64-apple-darwin.tar.gz" --manifest dist/SHA256SUMS
```

## What counts

Require exit zero and retain the JSON line per target. Match `sha` (HEAD and
the executable's revision on a pass) and `archive_sha256` to the release record.
The line also gives the installed binary digest, elapsed milliseconds,
cleanup, any failed step and all targets unrun by this invocation. A missing
or failed result leaves that target unverified. Rerun for every new candidate.

The runner stages the files under a disposable home with spaces. The checkout's
`install.sh` selects the native archive over a local file URL. The runner
compares installed bytes, runs that absolute path for `init --no-clients` and
`ui`, and checks that each UI asset in `ui/dist` is served byte for byte.
The first start uses the default port if free (`default_port` records this).
Chromium signs in with
the printed link and opens Atlas from Welcome. Enable **Show my own calls** in
the trace drawer to reproduce the live update. The runner saves a fictional
memory, checks the Markdown, the count from zero to one and the title drawn
on the canvas without reloading. It follows the tree to Inspector and checks
the source in **Why this line**. A fresh browser repeats the navigation after
restart with port 4747 occupied. The old token must fail.

The runner closes its browser and servers and removes the home. Keep only
the JSON. Raw browser and server diagnostics can contain sign-in links.
If interrupted before it prints a result, discard that run and check for
leftover processes and the temporary `Atlas clean install ` directory.
This manual check complements [the offline handoff](../release_handoff/README.md).
