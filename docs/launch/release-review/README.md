# Release review of 0.2.0

**0.2.0 is public, and its files passed.** The owner published
[v0.2.0](https://github.com/bigthonk/exograph/releases/tag/v0.2.0) on 26 December 2026 at 00:32 UTC. The nine checks below
ran on the published files after that, on all four platforms. One of them, on Linux arm64, needed
[a repair of the check](#the-two-checks-that-race) first. The retirement questions below describe the situation at publication.

The tag is at `8f98e09245db7552a2be5c3d8576f72434e62238` on `main`, the merge of
[#855](https://github.com/bigthonk/exograph/pull/855), which raised the version to 0.2.0.
[Release run 51870734204](https://github.com/bigthonk/exograph/actions/runs/51870734204) built the files, and the six
that are public are the same, byte for byte.

<!-- review.py's decide writes this from candidate.json and results/ -->
| Platform | Checks on this archive | Open holds | Decision |
| --- | --- | --- | --- |
| Linux x86-64 `x86_64-unknown-linux-musl` | All 9 passed | None | **GO** |
| Linux arm64 `aarch64-unknown-linux-musl` | All 9 passed | None | **GO** |
| macOS Apple silicon `aarch64-apple-darwin` | All 9 passed | None | **GO** |
| macOS Intel `x86_64-apple-darwin` | All 9 passed | None | **GO** |
<!-- end -->

**This is evidence for these files alone.** `main` moves on, and the next version needs its own.
It replaces the decision for the candidate `v0.2.0-rc.1-dev.d9de4a653755`, which was GO on all four platforms.
That candidate was never tagged.

## What holds it

**Update, 31 December 2026.** [PR #1555](https://github.com/bigthonk/exograph/pull/1555)
closed #350, #571 and #352. The root now builds portable Rust. The owner accepted
[offline evidence](../../../eval/compare/retirement/apple-silicon/README.md) for retirement
and deferred paid trials. The [Mac UI record](../../ui/parity/apple-silicon-v0.2.0-2026-12-31.md)
keeps the original failures and the focused reruns separate. Native verification was
waived for this move. The table below preserves the original review.

| Hold | Why | Owner | Next step |
| --- | --- | --- | --- |
| [#571](https://github.com/bigthonk/exograph/issues/571), retirement | No matched agent trial of the rewrite and the original has been run. The [423 replayed tool calls](../../../eval/compare/retirement/README.md) gave equal answers, on an earlier build. | Benchmark maintainer | The owner decides on the paid trials. None was started here. |
| [#350](https://github.com/bigthonk/exograph/issues/350), retirement | UI parity passed on the published program of both Linux platforms, not on the Macs. All five failures on macOS Intel and six of the nine on Apple silicon are time limits, and GitHub's virtual Macs are [too slow to judge them](../../ui/PARITY.md#the-failures-on-macos). | UI maintainer | `npm run parity` on a real Mac of each kind ([guide](../../ui/PARITY.md#do-it-again)), or the owner accepts this record. |
| [#352](https://github.com/bigthonk/exograph/issues/352), retirement | Moving the source changes every build path, and its list of files tied to the original is open. | Release owner | The release is out, so this can start. Then build a new candidate and repeat every check. |

These holds applied to retiring the original implementation after the release.

### Closed since

These three held the release until the last candidate.

- **VERSION**, closed by [#838](https://github.com/bigthonk/exograph/pull/838). The archives of that candidate called themselves
  0.2.0-rc.1, and #855 made it 0.2.0. [#831](https://github.com/bigthonk/exograph/pull/831) made that change possible.

- **NOTES**, closed by [#821](https://github.com/bigthonk/exograph/pull/821). The draft notes now cover the Briefing, recaps,
  timelapse, display and sounds. They were written against `b3ca5fb28`. Asked again of the published
  files, the 12 questions of `compare.py` differ from that evidence only in `--version`. A memory started with `--repo` now shows how to save a first note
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
- **Published files:** `review.py` ran on the files of the release page. Linux x86-64 was checked on a large
  machine. The other three were checked on GitHub's own machines, in
  [one run](https://github.com/bigthonk/exograph/actions/runs/51875497991) from a scratch branch that is never merged.
  Except for `upgrade` on Linux arm64, every check passed the first time.
  On macOS, `access` can't read the environment a process was started with, so it skips that one
  look for secrets.
- **From the public addresses:** on all four platforms, the README's install command and
  `brew install bigthonk/tap/exograph` each gave the archive's executable, byte for byte. `brew test` passed, and
  `exograph demo` printed its answer to the end. [`post_publish.py`](../next-release/README.md#after-publishing) passed all 15 checks without an account.
- **CI:** [CI](https://github.com/bigthonk/exograph/actions/runs/51870708683) passed at this commit.
  [Web](https://github.com/bigthonk/exograph/actions/runs/51870708627) did not finish: its job was stopped at its limit of
  30 minutes. It [passed](https://github.com/bigthonk/exograph/actions/runs/51867758918) in 26 minutes on the last commit of #855, which has the same files.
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
  [#811](https://github.com/bigthonk/exograph/pull/811) fixed it, and 0.2.0 has it.
- **UI parity** (#350), strict, local and hosted, on the published programs: 286 of 286 on both Linux platforms, **277 of 286 on
  macOS Apple silicon and 281 of 286 on macOS Intel**. [The record](../../ui/PARITY.md#published-release-020-2026-12-26) has the
  reports, the cause of each failure, the root UI and API tests, the opener and plain MCP.
- **Also asked:** the 12 questions of [`compare.py`](../next-release/compare.py), of 0.1.0 and of the published
  0.2.0 on Linux x86-64. The only answer that differs from those of the last candidate is `--version`, which is now `exograph 0.2.0`.

### The two checks that race

[#854](https://github.com/bigthonk/exograph/issues/854) found that two of the checks can lose a race, and
[#856](https://github.com/bigthonk/exograph/pull/856) repairs both. 0.2.0 was tagged before it, so its own checkout has the checks as they were.

**`upgrade`, on Linux arm64.** The drill wants a client killed while the first index is still being made. There, the index was at
times whole before the kill, and the drill stopped with "the write came after the index was whole". It says nothing of the program.

| Drill, on the published Linux arm64 archive | Passed |
| --- | --- |
| As it was at the tag, in the first run of the nine checks | 0 of 1 |
| As it was at the tag, [repeated](https://github.com/bigthonk/exograph/actions/runs/51875497991) | 17 of 30, and all 13 failures were this one |
| Repaired by #856, in [one more run](https://github.com/bigthonk/exograph/actions/runs/51876110302) of the nine checks | 1 of 1 |
| Repaired by #856, repeated in the same run | 10 of 10. In 3 of them a write came too late and was made again |

The record in `results/` is of that one more run, made once. Its source was the tag's, with `eval/launch_upgrade` of #856. The other eight checks
passed in both runs. The repaired drill checks a write that came too late in full, then makes it again. In the other three records the drill is
the tag's own.

**`first_minutes`, on macOS Apple silicon.** One journey, "by keyboard alone, the first note takes the place of the steps", can miss the
message about the first note. On the published program it passed in the nine checks, failed once in the parity run (on a phone, local), and
passed 156 of 160 [repeats](https://github.com/bigthonk/exograph/actions/runs/51877046535). All four failures there were this message.

**Part of that was a fault of the program, and 0.2.0 has it.** When the page reads the map between the first note and its live event, the
steps go without "Saved, waiting for the map". That is right, since the note is there. But 0.2.0 then neither names nor selects
that note. The note itself is written and on the map. #856 fixed this on `main`, after the tag, so the next version has the fix.

## Claims against this build

| Claim | Holds for this build? | Evidence |
| --- | --- | --- |
| macOS and Linux, on 64-bit Intel, AMD and Arm | Yes on Linux and on macOS 15, Apple silicon and Intel. Other versions of macOS were not tried | The nine checks, on each |
| Notes and settings survive the upgrade, and 0.1.0 can be put back | Yes, on all four | `upgrade` |
| `ui` shows a map with search, activity and a review queue | Yes. The notes left out the Briefing, recaps, timelapse and ambient display until #821 | `first_atlas`, `compare.py`, `reachable.py` |
| `demo`, `repo add`, questions in plain words, reported corrections, `sync_error`, Codex's own entry kept | Yes, asked on Linux x86-64 | `compare.py` |
| Hosting is a preview | Yes. Leaving a team now ends access at once | `access` |
| The public install command and `brew install` give this version | Yes, on all four | [Above](#what-was-checked) |
| A first memory in five minutes | **Blocked.** The steps work with a simulated client. No person was timed | `first_minutes` |
| Tool calls may be slower than in 0.1.0 | Measured on an earlier build, once, on a busy machine. Keep that wording | [Replay](../../../eval/compare/retirement/README.md) |
| 199/199, or any accuracy, token or cost figure | **Blocked.** It belongs to the original's build of 18 December | #571 |
| Audited | **Blocked.** Both [audits](../../audits/README.md) read the original, and findings are open in [the first](../../audits/2026-12-p0-fixes.md#still-open) and [the second](../../audits/2026-12-p1-fixes.md#still-open). Which of them apply to the rewrite is not recorded | The notes say so |
| Proved | **Blocked.** The [proofs](../../../rattle/assurance/README.md) cover a separate native build | The notes say so |

## Commands

### On each platform

One machine of each kind, with Git, Node 24, Python 3.9 or later and GitHub CLI.
From the repository root, on a clean checkout that has this folder:

```sh
set -eu
stage=$(mktemp -d)
gh release download v0.2.0 -R bigthonk/exograph -D "$stage/dist"
gh release download v0.1.0 -R bigthonk/exograph -D "$stage/original"
git worktree add --detach "$stage/source" 8f98e09245db7552a2be5c3d8576f72434e62238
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

**Done for 0.2.0**, which is public. 0.2.0-rc.1 was never tagged. The steps stay for the next version.

The commands are written for a prerelease, `v0.2.0-rc.1`. For a full release such as 0.2.0, go through all
five steps with its tag in place of that one, and with what each step says of 0.2.0.

1. Raise the version in a pull request ([Releasing](../../../CONTRIBUTING.md#releasing)), and get CI and
   Web green on `main`. Leave the README alone for the prerelease. For 0.2.0, the same pull request applies the
   README patch, with the edits that [its guide](../next-release/README.md#before-the-tag) lists.
2. Make the new candidate and take its evidence. Put its name, commit, runs and `SHA256SUMS` in
   this folder. Take VERSION out of the holds in `candidate.json` once the archives have their own version, and
   delete `results/`. Then run the [commands above](#on-each-platform) on all four platforms, with
   `gh run download <number> -n exograph-release` for the new run in place of the first download, and the new commit, and put the new decision in this page. Pin the candidate in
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
