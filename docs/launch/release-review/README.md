# Release decision for the next version

**GO on all four platforms.** The candidate calls itself 0.2.0-rc.1, and all four archives passed all nine
checks. The holds that remain are on retirement, and they don't hold a release.

The candidate is `v0.2.0-rc.1-dev.d9de4a653755`, built from `d9de4a6537552decf4756c25b22989a421283b82` on `main` by
[Release run 51855550186](https://github.com/bigthonk/exograph/actions/runs/51855550186) on 25 December 2026.
That commit is `main` after [#838](https://github.com/bigthonk/exograph/pull/838) raised the version.
It was started by hand, so there is no tag, no draft and no public link. GitHub keeps its
files for people who are signed in, until 25 March 2027.

<!-- review.py's decide writes this from candidate.json and results/ -->
| Platform | Checks on this archive | Open holds | Decision |
| --- | --- | --- | --- |
| Linux x86-64 `x86_64-unknown-linux-musl` | All 9 passed | None | **GO** |
| Linux arm64 `aarch64-unknown-linux-musl` | All 9 passed | None | **GO** |
| macOS Apple silicon `aarch64-apple-darwin` | All 9 passed | None | **GO** |
| macOS Intel `x86_64-apple-darwin` | All 9 passed | None | **GO** |
<!-- end -->

**Any later commit makes this evidence stale.** `main` has moved on since this build:
[#848](https://github.com/bigthonk/exograph/pull/848) shows the words of a note first in the command palette.
Step 3 tags this commit, `d9de4a653755`, which is the one these archives were built from.
This replaces the decision for `v0.1.0-dev.d4fd6344209d`, which held all four platforms for VERSION.

## What holds it

| Hold | Why | Owner | Next step |
| --- | --- | --- | --- |
| [#571](https://github.com/bigthonk/exograph/issues/571), retirement | No matched agent trial of the rewrite and the original has been run. The [423 replayed tool calls](../../../eval/compare/retirement/README.md) gave equal answers, on an earlier build. | Benchmark maintainer | The owner decides on the paid trials. None was started here. |
| [#350](https://github.com/bigthonk/exograph/issues/350), retirement | UI parity has to pass on the published archive of each platform, and there is none yet. | UI maintainer | After publishing, `npm run parity` on each platform ([guide](../../ui/PARITY.md)). |
| [#352](https://github.com/bigthonk/exograph/issues/352), retirement | Moving the source changes every build path, and its list of files tied to the original is open. | Release owner | After the release. Then build a new candidate and repeat every check. |

Holds on **retirement** don't hold a release. They keep the original in the repository.

### Closed since

These three held the release before this candidate. This candidate was built after all three were closed.

- **VERSION**, closed by [#838](https://github.com/bigthonk/exograph/pull/838). The archives now call themselves
  0.2.0-rc.1. [#831](https://github.com/bigthonk/exograph/pull/831) made that change possible.

- **NOTES**, closed by [#821](https://github.com/bigthonk/exograph/pull/821). The draft notes now cover the Briefing, recaps,
  timelapse, display and sounds. They were written against `b3ca5fb28`. Asked again on this candidate,
  the 12 questions of `compare.py` differ from that evidence only in `--version`. A memory started with `--repo` now shows how to save a first note
  ([#809](https://github.com/bigthonk/exograph/issues/809), fixed by [#817](https://github.com/bigthonk/exograph/pull/817)).
- **UPGRADE**, closed by [#824](https://github.com/bigthonk/exograph/pull/824) and [#825](https://github.com/bigthonk/exograph/pull/825).
  The program was at fault, on every platform. A sync that was killed while it wrote a mirror's refs left a lock
  file, and that repository was never indexed again ([#822](https://github.com/bigthonk/exograph/issues/822)). #824 fixed that.
  #825 found it behind the failure on macOS Intel ([#819](https://github.com/bigthonk/exograph/issues/819)), and made the drill
  itself reliable on slow machines.

## What was checked

| Check | Command in the candidate's checkout |
| --- | --- |
| `install` | `packaging/test_install.py`: clean, and over 0.1.0 |
| `handoff` | `eval/release_handoff/run.py`: offline handoff, team isolation, restore |
| `upgrade` | `eval/launch_upgrade/run.py`: backup, upgrade, interruption, way back |
| `first_atlas` | `eval/launch_archive/run.mjs`: a first memory grows on the Atlas, its source, restart |
| `first_minutes` | `ui/e2e/first-five-minutes`: the published quickstart, and the Atlas of an empty memory |
| `access` | `eval/hosted_identity/run.py`: leaving a team ends access in an open session (#744) |
| `atlas_704`, `atlas_705`, `atlas_706` | Three journeys of `ui/e2e/repositories.e2e.ts`, local and hosted |

- **Release run:** each archive was built on its own platform, then installed there clean, over
  0.1.0 and with Homebrew.
- **Native checks:** the three archives other than Linux x86-64 were checked by the same `review.py`
  on GitHub's own machines, from a scratch branch that is never merged. The records here are of the
  [second attempt](https://github.com/bigthonk/exograph/actions/runs/51856392281) of that run. On the first attempt,
  Linux arm64 failed `upgrade` ("the write came after the index was whole": the drill killed the write after
  the first index was already whole), and macOS Apple silicon failed one hosted `first_minutes` journey.
  Both passed when those two jobs were run again on the same archives. Linux x86-64 was checked on a
  large x86-64 Linux machine, and all nine passed there on the first run.
  On macOS, `access` can't read the environment a process was started with, so it skips that one
  look for secrets.
- **The two failures of that first attempt** ([#854](https://github.com/bigthonk/exograph/issues/854)) were races in the
  checks, and one of them showed a small fault in the program. [Measured again](https://github.com/bigthonk/exograph/actions/runs/51862739419)
  on the same archives:
  - **Linux arm64:** in 2 of 150 tries the write was answered 205 and 478 ms after the start, where a whole first index
    takes 107 to 141 ms, so the kill came too late. The drill now checks such a write and then makes it again.
  - **macOS Apple silicon:** in 1 of 96 runs the page read the map between the write of the first note and its live event,
    17 ms before the event. So the panel went without saying "Saved", which is right, as the note was there. But this
    candidate then neither names nor selects that note. `main` does since #854, and the journey waits for the reading it had
    started itself.
- **CI:** [CI](https://github.com/bigthonk/exograph/actions/runs/51855533451) passed at this commit. [Web](https://github.com/bigthonk/exograph/actions/runs/51855533496) passed at this commit.
- **#744:** `access` also ran on the earlier candidate `57d5d5685` as a control, and failed there
  because the open session still read and wrote the team's notes.
- **#745:** its test passed 240 of 240 runs on two cores, by the issue's own recipe, where 10 to 19 of
  every 80 failed before. CI can still go red at random: since that fix, three runs
  ([1](https://github.com/bigthonk/exograph/actions/runs/51772793333), [2](https://github.com/bigthonk/exograph/actions/runs/51774658878),
  [3](https://github.com/bigthonk/exograph/actions/runs/51786408165)) failed in other tests of the original, which ask before
  its index exists (`not_indexed`). The release does not contain that program. Rerun the job.
- **macOS builds were broken** on `main` when this review began: two file names differed only in case
  ([failed run](https://github.com/bigthonk/exograph/actions/runs/51791310856), fixed by [#807](https://github.com/bigthonk/exograph/pull/807)).
  CI builds on Linux alone, so only a Release run shows such a fault.
- **Two green pull requests broke `main` together.** An earlier candidate, `3835acdd9`,
  failed `first_minutes` here: on a phone, the buttons of a note's panel lay over the date slider.
  [Web](https://github.com/bigthonk/exograph/actions/runs/51793749661) failed on `main` for the same reason.
  [#811](https://github.com/bigthonk/exograph/pull/811) fixed it, and this candidate has it.
- **UI parity** (#350): 262 of 262 checks passed on the Linux x86-64 archive of the earlier candidate
  `d4fd6344209d`, strict, local and hosted. It was not run again on this candidate, and not on the other three.
- **Also asked:** the 12 questions of [`compare.py`](../next-release/compare.py), of 0.1.0 and of this
  build on Linux x86-64. The only answer that differs from the evidence of `b3ca5fb28` is `--version`, which is now `exograph 0.2.0-rc.1`.

## Claims against this build

| Claim | Holds for this build? | Evidence |
| --- | --- | --- |
| macOS and Linux, on 64-bit Intel, AMD and Arm | Yes on Linux and on macOS 15, Apple silicon and Intel. Other versions of macOS were not tried | The nine checks, on each |
| Notes and settings survive the upgrade, and 0.1.0 can be put back | Yes, on all four | `upgrade` |
| `ui` shows a map with search, activity and a review queue | Yes. The notes left out the Briefing, recaps, timelapse and ambient display until #821 | `first_atlas`, `compare.py`, `reachable.py` |
| `demo`, `repo add`, questions in plain words, reported corrections, `sync_error`, Codex's own entry kept | Yes, asked on Linux x86-64 | `compare.py` |
| Hosting is a preview | Yes. Leaving a team now ends access at once | `access` |
| The public install command and `brew install` give this version | **Blocked** until it is public | Step 5 below |
| A first memory in five minutes | **Blocked.** The steps work with a simulated client. No person was timed | `first_minutes` |
| Tool calls may be slower than in 0.1.0 | Measured on an earlier build, once, on a busy machine. Keep that wording | [Replay](../../../eval/compare/retirement/README.md) |
| 199/199, or any accuracy, token or cost figure | **Blocked.** It belongs to the original's build of 18 December | #571 |
| Audited | **Blocked.** Both [audits](../../audits/README.md) read the original, and findings are open in [the first](../../audits/2026-12-p0-fixes.md#still-open) and [the second](../../audits/2026-12-p1-fixes.md#still-open). Which of them apply to the rewrite is not recorded | The draft notes say so |
| Proved | **Blocked.** The [proofs](../../../rattle/assurance/README.md) cover a separate native build | The draft notes say so |

## Commands

### On each platform

One machine of each kind, with Git, Node 24, Python 3.9 or later and GitHub CLI signed in.
From the repository root, on a clean checkout that has this folder:

```sh
set -eu
stage=$(mktemp -d)
gh run download 51855550186 -R bigthonk/exograph -n exograph-release -D "$stage/dist"
gh release download v0.1.0 -R bigthonk/exograph -D "$stage/original"
git worktree add --detach "$stage/source" d9de4a6537552decf4756c25b22989a421283b82
(cd "$stage/source/ui" && npm ci && npx playwright install chromium-headless-shell && npm run build)
python3 docs/launch/release-review/review.py check \
    --dist "$stage/dist" --original "$stage/original" --source "$stage/source"
git worktree remove --force "$stage/source"
```

It takes about 72 seconds on a large machine once prepared, and minutes on a small
one, where it runs fewer suites at a time. It writes `results/<target>.json`. Commit that file, then put what
`python3 docs/launch/release-review/review.py decide` prints into this page. The logs stay in
a private temporary folder, because they can hold sign-in links.

### To a release

Only the owner runs steps 3 to 5. Nothing here publishes by itself: a tag makes a draft, and a
person publishes it.

The commands are for the prerelease, `v0.2.0-rc.1`. For 0.2.0, go through all five steps again with
`v0.2.0` in its place, and with what each step says of 0.2.0.

1. Raise the version in a pull request ([Releasing](../../../CONTRIBUTING.md#releasing)), and get CI and
   Web green on `main`. Leave the README alone for the prerelease. For 0.2.0, the same pull request applies the
   README patch, with the edits that [its guide](../next-release/README.md#before-the-tag) lists.
2. Make the new candidate and take its evidence. Put its name, commit, runs and `SHA256SUMS` in
   this folder. Take VERSION out of the holds in `candidate.json` once the archives have their own version, and
   delete `results/`. Then run the [commands above](#on-each-platform) on all four platforms, with the new run
   and commit in place of the old ones, and put the new decision in this page. Pin the candidate in
   [`compare.py`](../next-release/README.md#before-the-tag) too, and compare the answers with the notes.

   ```sh
   gh workflow run release.yml -R bigthonk/exograph --ref main
   ```
3. When every platform says GO, tag that commit.

   ```sh
   git tag -a v0.2.0-rc.1 -m "exograph 0.2.0-rc.1" <commit> && git push origin v0.2.0-rc.1
   ```

   The tag builds everything again and then makes the draft. **Wait until that Release run has
   passed.** Then save its files and put the notes in the draft, which stays a draft. The notes of 0.2.0 are in
   `release-notes.md`. Start without a `reviewed/` folder, because the download stops at files that are there:

   ```sh
   gh run list -R bigthonk/exograph --workflow release.yml --branch v0.2.0-rc.1   # its number
   gh run download <number> -R bigthonk/exograph -n exograph-release -D reviewed
   gh release edit v0.2.0-rc.1 -R bigthonk/exograph --notes-file docs/launch/next-release/prerelease-notes.md
   ```

   Repeat step 2's records and checks for the files in `reviewed/`, under the name `v0.2.0-rc.1`.
4. Publish the draft by hand on GitHub, and leave it marked as a prerelease. That starts
   [`publish.yml`](../../../.github/workflows/publish.yml), which leaves the Homebrew tap alone for a
   prerelease. For 0.2.0 it pushes the formula, if the secret `HOMEBREW_TAP_DEPLOY_KEY` is set. crates.io stays at 0.1.0 while `publish = false`.
5. Check the public files against the `reviewed/` of step 3, from a machine that is not signed in as well. The
   [guide](../next-release/README.md#after-publishing) has the rest, done by hand.

   ```sh
   python3 docs/launch/next-release/post_publish.py v0.2.0-rc.1 \
       --revision "$(git rev-parse 'v0.2.0-rc.1^{commit}')" --sums reviewed/SHA256SUMS
   ```

**One platform is not enough to publish.** The installer, the formula and `post_publish.py` all
expect four archives. Offering fewer needs a change to them first.

### Rollback

- **Before publishing:** leave the draft unpublished and use a new version. Never replace
  files under a tag.
- **After publishing the prerelease:** the usual commands still give 0.1.0, and the tap was not
  touched, so there is nothing to revert. Say in its notes what is wrong, and put the fix in a new version.
- **After publishing 0.2.0:** make 0.1.0 the latest release again. Then revert the last commit of
  `bigthonk/homebrew-tap`, if it is the one that brought in 0.2.0. `releases/latest`, the README's
  install command and `brew install` then give 0.1.0.

  ```sh
  gh release edit v0.1.0 -R bigthonk/exograph --latest
  ```
- **For a person who upgraded:** nothing recalls an installed program. The
  [recovery recipe](../../../eval/launch_upgrade/recipe.md#4-go-back-to-010-and-keep-everything)
  puts 0.1.0 back with every note, and `upgrade` above runs it.

## Files

[candidate.json](candidate.json) has the build and the holds, [SHA256SUMS](SHA256SUMS) its files,
and `results/` one record per platform. [review.py](review.py) runs the checks and decides.
[review_test.py](review_test.py) holds this page to those records and needs no network:

```sh
python3 docs/launch/release-review/review_test.py
```

CI does not run it.
