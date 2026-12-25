# The next release on GitHub

Drafts for the first release after 0.1.0, and the evidence for what they say. Nothing here
is published, and only the owner tags, publishes or changes the repository's settings.

| File | For |
| --- | --- |
| [prerelease-notes.md](prerelease-notes.md) | The text of the GitHub release for the prerelease, 0.2.0-rc.1 |
| [release-notes.md](release-notes.md) | The same for 0.2.0 |
| [readme.patch](readme.patch) | The change to the root README for 0.2.0, for the release coordinator |
| [social-preview.md](social-preview.md) | What the repository's social image has to be |
| [post_publish.py](post_publish.py) | The checks after publishing |
| [compare.py](compare.py), [evidence.json](evidence.json) | 0.1.0 and the candidate, asked the same questions |
| [reachable.py](reachable.py) | New UI code that no page of the app opens yet |

**The versions are a proposal:** first the prerelease 0.2.0-rc.1, then 0.2.0, because the
program behind the command changes. Both builds below call themselves 0.1.0, so the version
has to be raised first.

## What each build has

| | Latest public release | Pinned candidate |
| --- | --- | --- |
| Build | [v0.1.0](https://github.com/bigthonk/exograph/releases/tag/v0.1.0) | `v0.1.0-dev.b3ca5fb28c6a`, [run 51811787923](https://github.com/bigthonk/exograph/actions/runs/51811787923) at `b3ca5fb28` |
| Who can download it | Everyone | People signed in to GitHub, until 25 March 2027 |
| Program | Original Rust (`src/`) | Portable Rust (`rattle/rust/`) |
| Web UI, `demo`, `repo` | No | In the archives. The UI is a preview |
| Self-hosting | Preview | Preview, with the web UI if asked for |
| crates.io | 0.1.0 | No (`publish = false`) |

The candidate was `main` on 25 December 2026, with [CI](https://github.com/bigthonk/exograph/actions/runs/51810163043)
and [Web](https://github.com/bigthonk/exograph/actions/runs/51810162981) passed. The run was
started by hand, so it made no tag, draft or public link.

### Asked of both builds

On x86-64 Linux, each installed with its own `install.sh`:

<!-- compare.py's table() writes this from evidence.json -->
| Asked of both | 0.1.0 | Candidate |
| --- | --- | --- |
| `exograph --version` | exograph 0.1.0 | exograph 0.1.0 |
| `exograph demo` | unknown command | runs |
| Views that `exograph ui` serves | unknown command | atlas search inspect activity review status setup briefing |
| `exograph repo add` beside a running server | unknown command | found with no restart |
| `init` when Codex already has a server named `exograph` | replaced | kept, and says how to replace it |
| Searching notes for "When does Kestrel launch?" | found only without the question mark | found |
| A correction that names no existing line | written with no warning | reported |
| `status` for a repository that cannot be cloned | no reason given | reason given |
| A note written in local mode | a file, not committed | a file, not committed |
| The replaced line, after a correction and a rebuilt index | still readable | still readable |
| Hosted: an open session after its person leaves the team | not_found | not_found |
| Hosted: an open session after its credential is revoked | HTTP 401 | HTTP 401 |
<!-- end -->

The Codex row used Codex 0.179.0 in a temporary home. A memory made and indexed by 0.1.0 was
then opened by the candidate, with its notes found at once, its code after a sync, and its
settings and note unchanged. Back on 0.1.0, both old and new notes were found. A copy made
before the upgrade could be restored, without what was written later.

### Opened in a browser

`compare.py` opens no page. These journeys ran on the candidate's own x86-64 Linux program,
local and hosted, on 25 December 2026. All 51 runs in their five files passed, in Chromium.

| The notes say | Journeys that open it |
| --- | --- |
| First steps on an empty memory | [first-five-minutes](../../../ui/e2e/first-five-minutes/first-five-minutes.e2e.ts): "by keyboard alone, the first note takes the place of the steps, with no reload", "made with a repository, it has the steps beside the code, until the first note" |
| Welcome page before them | [welcome](../../../ui/e2e/welcome.e2e.ts): "a clean install opens the welcome screen through the usual sign-in link" |
| Briefing, "While you were away", its replay | [briefing](../../../ui/e2e/briefing.e2e.ts): "says what changed and by whom, plays it, leads to the source, and waits to be marked as seen" |
| An older line, a private recap, a picture to share | [briefing](../../../ui/e2e/briefing.e2e.ts): "goes from the sidebar through a discovery into the map and back, and leaves no card on another vault", "shows the private recap, previews a public picture and cancels it by keyboard, and saves nothing" |
| Live firing, Timelapse, a saved picture | [graph-growth](../../../ui/e2e/graph-growth.e2e.ts): "one night from Live to a private correction, replay, reuse, history, discovery and a public picture" |
| Display and sound | [graph-growth](../../../ui/e2e/graph-growth.e2e.ts): "idle at 1,200 notes, mute and reconnect on the second display" |
| Nothing moves with reduced motion | [motion-a11y](../../../ui/e2e/motion-a11y.e2e.ts): "the system setting sets every duration to 0 and nothing on any view moves" |

From 0.1.0, which has no web UI, to the candidate, `reachable.py` finds three folders of UI
code that no page opens: `ui/src/test`, `ui/src/atlas/perf` and `ui/src/briefing/fixture`. They
are for tests, measurements and a prototype. It follows imports and looks at whole folders, so
it shows what can't be opened. The journeys above show what can. Run it again when the candidate
changes. A part that no page opens does not belong in the notes.

### Platforms

| Archive | Built, installed, upgraded | Handoff check | Questions and pages above |
| --- | --- | --- | --- |
| Linux x86-64 | Ubuntu 24.04 | Passed | Asked |
| Linux arm64 | Ubuntu 24.04 | Not run | Not asked |
| macOS Apple silicon | macOS 15 | Not run | Not asked |
| macOS Intel | macOS 15 | Not run | Not asked |

The second column is the workflow run's. The [handoff check](../../../eval/release_handoff/README.md)
has to pass on all four before a release, and so do the other checks of the
[release review](../release-review/README.md), which so far has an older candidate. It also
holds macOS Intel until [#819](https://github.com/bigthonk/exograph/issues/819) says why the
upgrade drill failed there once. No Homebrew upgrade or downgrade was tried: those steps in the
notes follow from the formula. There is no Windows build.

## Prerelease or release

| Step | 0.2.0-rc.1 | 0.2.0 |
| --- | --- | --- |
| Version to set, and tag | `0.2.0-rc.1`, `v0.2.0-rc.1` | `0.2.0`, `v0.2.0` |
| README patch, and the pages that name 0.1.0 | Leave them: 0.1.0 stays the current release | Before the tag |
| Draft that the tag makes ([release.yml](../../../.github/workflows/release.yml)) | Marked as a prerelease | A full release |
| Text for the draft | [prerelease-notes.md](prerelease-notes.md) | [release-notes.md](release-notes.md) |
| README's install command, `releases/latest` | Still 0.1.0 | 0.2.0 |
| How people get it ([install.sh](../../../install.sh)) | Only by name: the installer attached to it installs that version | The usual ways |
| Homebrew ([publish.yml](../../../.github/workflows/publish.yml)) | The formula is kept with the workflow run. The tap is not touched | Pushed to the tap, if the secret `HOMEBREW_TAP_DEPLOY_KEY` is set |
| crates.io | Nothing while `publish = false` | The same |

The prerelease notes let people try it on a copy of their memory, beside 0.1.0. Both notes say
the same about the program, and the test holds them to that: change them together.

**Tried on 25 December 2026** with the candidate's commit, its version raised to 0.2.0-rc.1,
built on x86-64 Linux and never published. It installed clean and over 0.1.0, and the
[upgrade drill](../../../eval/launch_upgrade/README.md) passed. The commands in the prerelease
notes worked as printed, with the download served from disk, with a memory made by 0.1.0 and
without one. That memory and the installed 0.1.0 stayed as they were. The search for links that
now comes before the copy was added later, and tried with the candidate's own program.

## Before the tag

Two things stand in the way that this folder can't fix:

- **Raising the version turns CI red.** 19 tests of the rewrite compare its answers with
  [recorded ones](../../../fixtures/compat/README.md) that say `0.1.0`: 17 in
  `rattle/rust/crates/exograph/tests/reference.rs` and 2 in the same file of `exo_cli`. They
  pass at the candidate's commit and fail once its version is 0.2.0-rc.1. Every difference they
  print comes from the version, so 0.2.0 would fail too. The comparison has to allow for the
  version first.
- **The handoff check refuses a version with a hyphen.** [run.py](../../../eval/release_handoff/run.py)
  stops at `v0.2.0-rc.1` with "expected vX.Y.Z". This holds the prerelease only.

Then:

1. Raise the version in `Cargo.toml` and `Cargo.lock` of `rattle/rust/`, in its
   `crates/exo_cli/BUILD.bazel` and in `rattle/rt/crates/exo_cli/src/status_plan.rt`. Then make
   a new candidate from green `main`:

   ```sh
   gh workflow run release.yml -R bigthonk/exograph --ref main
   ```

   Put its name, version, commit and the SHA-256 of its `SHA256SUMS` in `BUILDS` in
   `compare.py`, run it, and compare the answers. Change the notes wherever an answer changed.
2. For 0.2.0, apply the README patch in the pull request that raises the version. The archives
   carry the README of their commit, so it can't wait until after publishing. Merge it shortly
   before the tag: until the release is public, the README describes a version nobody can
   install. If the release is held, revert it. Its install section runs `init` only when the
   installed program says `exograph 0.2.0`, because 0.1.0 would replace Codex's server. Change
   that version with each later release.
3. In the same pull request, read the [essays](../../../site/engineering/index.html) against
   the new "Limits" section and change its digest in `site/engineering/essays.test.mjs` to
   `f50c569445f91801af9af9a118163bcb37b795f9ed1230caeff7e67f8875d4e4`. That test fails until you do.
4. These also name 0.1.0 as the current release, or say that Atlas has to be built from source.
   They need their own edits for 0.2.0:
   - `docs/GUIDE.md`: opening, Install, Add your code, Check the clients, Self-hosted
     quickstart, Browse your memory;
   - `docs/support/setup.md` and `examples/memory-workflow/clients/codex.md`;
   - `site/index.html` (install, Limits, Read more), `site/start/index.html`,
     `site/atlas/index.html` and `site/engineering/index.html`.

   The patched README links to the guide's "Browse your memory: source build". If that heading
   changes, change the link too.

## After publishing

For 0.2.0, `publish.yml` updates the Homebrew tap a few minutes after the release is public.
It needs the repository secret `HOMEBREW_TAP_DEPLOY_KEY`. Without it the workflow still
passes, with a warning, and the tap stays at 0.1.0. Then:

```sh
python3 docs/launch/next-release/post_publish.py v0.2.0 \
    --revision "$(git rev-parse 'v0.2.0^{commit}')" --sums reviewed/SHA256SUMS
```

`reviewed/SHA256SUMS` is the one from the tag's own workflow run, saved before publishing. The
script reads the release, its six files, the tag's README, the tap and crates.io. It needs
no account and changes nothing. For the prerelease, put `v0.2.0-rc.1` in both places. The
script then wants the prerelease notes, a README without the patch, and 0.1.0 still as the
latest release, in the tap and behind the usual command, with every file as `evidence.json`
recorded it.

As a control, against v0.1.0 it passes 12 checks and fails the three that 0.1.0 cannot pass:
it has no commit stamp, these notes or this README patch.

By hand, after 0.2.0:

- On a machine or account without Exograph, run the README's install command, then
  `~/.local/bin/exograph --version`, `demo` and `ui --open`.
- Signed out, open the release page and follow each link in the notes.
- Upload the social image and check it as [its page](social-preview.md#after-uploading) says.

If a check fails, don't replace files under the same tag. Mark v0.1.0 as the latest release
again if it no longer is, and fix the fault in a new version. Revert the tap's last commit only
if it is the one that brought in this version. If the tap never got it, there is nothing to
revert.

## What the drafts don't claim

| Not said | Because |
| --- | --- |
| That a note can be deleted, forgotten or erased | [No such command exists](../../proposals/forgetting-a-memory.md), and a corrected line stays readable |
| That notes are private or stay on the machine | What an assistant reads goes to its model provider, and local files are open to local programs |
| That the release is proved or verified | [The proofs](../../../rattle/assurance/README.md) are about a separate native build |
| 199/199, or any speed or token figure as this release's | The benchmark ran the original implementation |
| That the release was audited | Both [audits](../../audits/README.md) read the original implementation |

## Run it again

You need Git, Python 3.11 or later, GitHub CLI signed in (for the candidate's files) and, for
one question, Codex. `compare.py` takes about 20 seconds.

```sh
gh release download v0.1.0 -R bigthonk/exograph -D target/next/pub
gh run download 51811787923 -R bigthonk/exograph -n exograph-release -D target/next/cand
python3 docs/launch/next-release/compare.py --public target/next/pub --candidate target/next/cand
python3 docs/launch/next-release/reachable.py v0.1.0 b3ca5fb28        # the candidate
python3 docs/launch/next-release/reachable.py b3ca5fb28 origin/main   # what came after it
python3 docs/launch/next-release/next_release_test.py
```

The tests need no network, and pass both before and after the README patch is applied. They
hold the table above to `evidence.json`, the patch to the current README, and links to this
repository's own files to the checkout. Other links, such as those to workflow runs and issues,
are not checked. The tests run the README's install commands, the backup and the prerelease
trial with a stand-in for the download, and damage a made-up release in each way that
`post_publish.py` should notice. CI does not run them.
