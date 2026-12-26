# Which build can we ship?

**Recommendation: hold distribution and retirement.** On 2026-12-25 the candidate was the
[Release run 51730738049, attempt 1](https://github.com/bigthonk/exograph/actions/runs/51730738049/attempts/1)
on main at `57d5d5685eea0df479f9e1d4ec7f440a34df5cda` (A).
[CI](https://github.com/bigthonk/exograph/actions/runs/51729308992)
and [Web](https://github.com/bigthonk/exograph/actions/runs/51729309076) passed at A.
The [workflow at A](https://github.com/bigthonk/exograph/blob/57d5d5685eea0df479f9e1d4ec7f440a34df5cda/.github/workflows/release.yml)
built the portable Cargo program with the Inspector embedded. Each row passed
the native build, clean install, upgrade from v0.1.0 and local Homebrew test.
The final column is SHA-256 of the executable inside the archive.

| Target | Build | Install | Executable |
|---|---|---|---|
| aarch64-apple-darwin | [pass](https://github.com/bigthonk/exograph/actions/runs/51730738049/job/159918926813) | [macos-15](https://github.com/bigthonk/exograph/actions/runs/51730738049/job/159920486740) | `76853b60549b1ab6ccb9cbd29fce51078c3cb0202e891f9b53c3bbfbada184f3` |
| aarch64-unknown-linux-musl | [pass](https://github.com/bigthonk/exograph/actions/runs/51730738049/job/159918926432) | [ubuntu-24.04-arm](https://github.com/bigthonk/exograph/actions/runs/51730738049/job/159920486719) | `70023cad454c03ec6abc439ece4cbea7b9204c964a625f86a8e38e12b01ed4bf` |
| x86_64-apple-darwin | [pass](https://github.com/bigthonk/exograph/actions/runs/51730738049/job/159918926791) | [macos-15-intel](https://github.com/bigthonk/exograph/actions/runs/51730738049/job/159920486661) | `c3314c8a6a2e1f36994cd1d2bd374cd3fe85cb2a0242a922af83203f54aeb7aa` |
| x86_64-unknown-linux-musl | [pass](https://github.com/bigthonk/exograph/actions/runs/51730738049/job/159918926869) | [ubuntu-24.04](https://github.com/bigthonk/exograph/actions/runs/51730738049/job/159920486753) | `b46062c520aa901a87cd36cd5fead6cba94e6690c2abfcadcba283f6c7cf3f12` |

[SHA256SUMS](SHA256SUMS) is the exact list of archive names, hashes and
installer hash from the [checksum job](https://github.com/bigthonk/exograph/actions/runs/51730738049/job/159920402011).
The [exograph-release artifact](https://github.com/bigthonk/exograph/actions/runs/51730738049/artifacts/17827740071)
has ZIP digest `sha256:1643de4e5f440e00180c6f2de738def3cf578e76982d7382f54ffaeab38d9258`
and scheduled expiry 2027-03-25. All four binary stamps match A.
This was a manual dispatch. The [draft](https://github.com/bigthonk/exograph/actions/runs/51730738049/job/159921135611)
was skipped, so there is no public URL for the dev installer to fetch from.
[Latest](https://github.com/bigthonk/exograph/releases/latest) still served
[the original v0.1.0](https://github.com/bigthonk/exograph/releases/tag/v0.1.0)
without the UI. Both print `exograph 0.1.0`.

## What remains

Main at `c6a0cb7d1b5d4e003fa97a8317cde922213b3c93` (B) differs from A only
in [UI documentation](https://github.com/bigthonk/exograph/compare/57d5d5685eea0df479f9e1d4ec7f440a34df5cda...c6a0cb7d1b5d4e003fa97a8317cde922213b3c93).
These are issue reports and proposed release holds, with responsibility
identified by workstream. Recheck each issue and PR before deciding.
A distribution hold also holds retirement. The prerelease path has an extra
check below.

| Check and owner | Reproduction and impact | Next check |
|---|---|---|
| [#744](https://github.com/bigthonk/exograph/issues/744), hosted MCP maintainer | B, same product code as A, distribution. Remove Alice from a team while keeping her HTTP MCP session. Reads, search and appends still succeed. The original cuts access. | Start `"$bin" serve --http "$addr" --root "$root"` with the [synthetic team](../../GUIDE.md#self-hosted-quickstart), `root=$PWD/shared` and `addr=localhost:8080`. Repeat in the same session after the edit. Require hidden reads, no hits and refused writes, then test adding Bob. |
| [#745](https://github.com/bigthonk/exograph/issues/745), original test maintainer | B, both require green CI with demo. A green rerun suffices for distribution. Resolve the flake before cutover. Retirement removes this test. The original's queued calls race on the announced client. [CI](https://github.com/bigthonk/exograph/actions/runs/51735169156) missed the demo. No product failure established. | `cargo test --locked --lib --no-run`, then repeat the printed test binary on two cores as in the issue. Require green CI including demo. |
| [#704](https://github.com/bigthonk/exograph/issues/704), [Atlas #739](https://github.com/bigthonk/exograph/pull/739) | A, distribution. Open a repository at 1280 × 720. The growing map hides the graph and files. | Run the repository journeys below with #739. Verify stable panel height over time. |
| [#705](https://github.com/bigthonk/exograph/issues/705), [Atlas #741](https://github.com/bigthonk/exograph/pull/741) | A, distribution. Switch to dark mode at 1440 and 390 px. The key becomes unreadable on white. | Run the repository journeys with #741. Check contrast, key, subgraph and code map in both themes. |
| [#706](https://github.com/bigthonk/exograph/issues/706), [Atlas #738](https://github.com/bigthonk/exograph/pull/738) | A, distribution. Swipe up from the toolbar then over the map at 390 × 844. The graph moves and files stay unreachable. | Run the repository journeys with #738. Reach a file and linked note and pan in full screen. |
| [#571](https://github.com/bigthonk/exograph/issues/571), [benchmark #742](https://github.com/bigthonk/exograph/pull/742) | Retirement. The [offline replay at b8c22a3](https://github.com/bigthonk/exograph/blob/b8c22a304153428078fcce59b4cbad8b3f28d839/eval/compare/retirement/README.md) pairs package `51fc99ea220be5a67d2ab98da5c12a4ddf3eab7b` with `6bc1419e83f798681edb7e5dbfbb7c39be430622`. No new paid trials at that revision. Neither 423 tool outcomes nor historical 199/199 establish agent accuracy on A. | `gh pr view 742 --comments`. Confirm the owner’s decision and check the benchmark worker’s results when available. Match trials, holds, costs and recommendation to the actual package hash. Resolve revision gaps with the owner. Do not start paid trials here. |
| [#350](https://github.com/bigthonk/exograph/issues/350), UI integration and release owner | Retirement. [216/216](https://github.com/bigthonk/exograph/blob/v0.2.0/docs/ui/parity/rewrite-x86_64-unknown-linux-musl.md) on A's installed Linux x86-64 artifact, including three process scenarios. A has installation evidence only on both macOS targets and Linux arm64. Public v0.1.0 rejects `ui`. | For each of the four targets, install from the published tag. Set `tag` to its name and `bin` to the absolute installed path. From a clean checkout of that tag run `(cd ui && npm run parity -- --binary "$bin" --revision "$tag" --record)`. Repeat [package, opener, routes and plain MCP checks](../../ui/PARITY.md), recording target, hashes and limits. |
| Native handoffs, release owner | A, distribution. No replay result yet for `aarch64-unknown-linux-musl`, `aarch64-apple-darwin` or `x86_64-apple-darwin`. Installer checks alone miss restore and team isolation. | Repeat the script below on each host with its target. Require replay v1 to pass. |

Build from the clean fixed checkout for #744 or the Atlas PR under test.
For Atlas require the journeys for panel height (#739), theme (#741) and
phone swipes (#738) to run on their respective fixes. Repeat all three
on the installed release candidate. In a clean checkout of its revision,
run `(cd ui && npm ci && npx playwright install chromium)`, set `bin` to
the installed executable’s absolute path and repeat the last command.

```sh
EXOGRAPH_REVISION=$(git rev-parse HEAD) packaging/build-ui.sh --release
bin="$PWD/rattle/rust/target/release/exograph"
(cd ui && npx playwright install chromium)
(cd ui && EXOGRAPH_BIN="$bin" E2E_STRICT=1 npx playwright test -c e2e/playwright.config.ts repositories.e2e.ts)
```

## Recheck this run

From the repository root with Python 3, Git and GitHub CLI, run as one script.
Fetch A first if the checkout is shallow.
The unit tests need no network. After the downloads the rest works offline.
Compare the printed executable hashes to the table above.

```sh
set -eu
python3 docs/launch/candidate/check_test.py
name=v0.1.0-dev.57d5d5685eea
target=x86_64-unknown-linux-musl
stage=$(mktemp -d)
echo "Staging files in $stage"
gh run download 51730738049 -n exograph-release -D "$stage/dist"
gh release download v0.1.0 -p "exograph-v0.1.0-$target.tar.gz" -D "$stage/original"
python3 docs/launch/candidate/check.py "$stage/dist"

# Run the product checks at A, independent of later workspace versions.
git worktree add --detach "$stage/source" 57d5d5685eea0df479f9e1d4ec7f440a34df5cda
trap 'git worktree remove "$stage/source"' EXIT
(
  cd "$stage/source"
  python3 packaging/test_install.py --release "$stage/dist" --name "$name" --original "$stage/original"
  python3 eval/release_handoff/run.py --release "$stage/dist" --name "$name" --target "$target" --original "$stage/original"
)
```

Both scripts passed at A on Linux x86-64. The first checked
notes, code after offline sync, a new write and switching back. The second
passed replay v1, including stale edits, team isolation and offline restore
on a root indexed by v0.1.0.

```json
{"result": "PASS", "target": "x86_64-unknown-linux-musl", "release": "v0.1.0-dev.57d5d5685eea", "binary_sha256": "b46062c520aa901a87cd36cd5fead6cba94e6690c2abfcadcba283f6c7cf3f12", "original": "v0.1.0", "replay": 1}
```

**Three native handoffs remain unverified.**
[Release](../../../.github/workflows/release.yml) does not run the handoff.
Repeat the [handoff](../../../eval/release_handoff/README.md) with
each native target before promotion. If the artifact expires, a new run
gets its own ledger.

## Owner release and recovery

The shortest supported path uses a numeric version. **Prerelease hold**
for the release tooling owner, affecting distribution of prereleases and
any retirement evidence that needs one. At A the [handoff runner](https://github.com/bigthonk/exograph/blob/57d5d5685eea0df479f9e1d4ec7f440a34df5cda/eval/release_handoff/run.py#L493-L494)
rejects both `v0.2.0-rc.1` and `v0.2.0-rc.1-dev.57d5d5685eea`.
Reproduce by substituting each for `"$name"` on the handoff line above.
Before choosing a hyphenated version, extend and test the runner against
real prerelease and dispatch packages. Do not rename files to bypass it.

1. Merge reviewed fixes. Raise the workspace version, exact dependencies,
   lockfile and Bazel copies together per [CONTRIBUTING](../../../CONTRIBUTING.md).
   Get green CI. Dispatch Release on the reviewed revision. Replace A's
   evidence after any fix or version change. For the new run pin the reviewed
   `REVISION`, `NAME` and workflow `SHA256SUMS` in a new copy of this ledger.
   Update the run ID throughout, the script’s `name` and the worktree SHA.
   Run its `check_test.py` and `check.py` on the new artifact. Confirm the
   run SHA, four build and install pairs, all checksums, stamps, native
   handoffs and fixed cases.
2. Only the owner pushes the matching `v<version>` tag at that commit.
   A tag rebuilds everything. Hyphenated versions mark prereleases.
   Pin the tag run separately. Use the tag as `NAME` and `name`, without
   the dispatch suffix, and take `SHA256SUMS` from that run.
   Inspect the draft and prerelease flag. Download all six assets to a fresh
   directory and run `sha256sum -c SHA256SUMS` there (on macOS use
   `shasum -a 256 -c SHA256SUMS`). Repeat checks against the tagged
   files before publishing. Stop at the draft if any check
   fails. Leave it unpublished, correct the fault and use a new version.
3. Manual publication triggers [Publish](../../../.github/workflows/publish.yml).
   A prerelease keeps latest and the tap unchanged. A stable release updates
   latest and pushes the formula if the deploy key is available. Otherwise
   the formula remains an artifact. Crates are disabled by `publish = false`.
   After first uploads, both trusted publishing and a manifest allowing
   publication are needed. Even prereleases can then upload to crates.io.
   The registry build lacks the embedded UI.
   Check job logs for partial publication before retrying.
4. Verify downloads again via the public tag, including #350. Keep the original
   until #571 and all retirement checks pass. The annotated `legacy-rust-final`
   peels to ancestor `58a25c57b125e920c630e0b6a2e94751081df3cd`.
   It predates demo and repo changes. Record the last main SHA before removal
   separately and keep the [fixture tag](../../decisions/2026-12-23-freeze-the-original.md) fixed.
5. To roll back, stop servers, back up the root, verify the previous tag's
   checksums and reinstall with its versioned installer. Restart clients
   and sync before code queries. Verify old and new notes. Avoid concurrent
   indexers. Restore the previous stable release as latest and revert any tap
   change separately. Reverting the tap leaves installed copies in place.
   Use `command -v exograph` and compare its SHA-256 with the executable
   from the verified archive. Reverting to v0.1.0 removes the UI.
   A release edit cannot recall installed binaries or
   registry uploads. Yank affected crate versions if needed and ship new ones.
