# Release decision for the next version

**Hold publication on all four platforms.** All four need a version number of their own and release notes that match the
build. macOS Intel also failed its upgrade drill once. The other three archives passed all nine checks.

The candidate is `v0.1.0-dev.d4fd6344209d`, built from `d4fd6344209d15e647f315f976723db19cc7b81f` on `main` by
[Release run 51800171041](https://github.com/bigthonk/exograph/actions/runs/51800171041) on 25 December 2026.
It was started by hand, so there is no tag, no draft and no public link. GitHub keeps its
files for people who are signed in, until 25 March 2027.

<!-- review.py's decide writes this from candidate.json and results/ -->
| Platform | Checks on this archive | Open holds | Decision |
| --- | --- | --- | --- |
| Linux x86-64 `x86_64-unknown-linux-musl` | All 9 passed | VERSION, NOTES | **HOLD** |
| Linux arm64 `aarch64-unknown-linux-musl` | All 9 passed | VERSION, NOTES | **HOLD** |
| macOS Apple silicon `aarch64-apple-darwin` | All 9 passed | VERSION, NOTES | **HOLD** |
| macOS Intel `x86_64-apple-darwin` | Without a pass: upgrade | VERSION, NOTES, UPGRADE | **HOLD** |
<!-- end -->

**Any later commit makes this evidence stale**, the version change included. The next candidate
needs every check again, on its own archives. `main` has already moved on: this build lacks
[#814](https://github.com/bigthonk/exograph/pull/814) ("Copy prompt" in sight on small windows), [#815](https://github.com/bigthonk/exograph/pull/815)
(sound stays silent while missed calls catch up) and [#816](https://github.com/bigthonk/exograph/pull/816) (growth journeys). This replaces the
[earlier ledger](../candidate/README.md) of `57d5d5685` as the current state.

## What holds it

| Hold | Why | Owner | Next step |
| --- | --- | --- | --- |
| VERSION, release | The archives call themselves 0.1.0, which is already public and is another program. The README inside them still says 0.1.0 is the current release. | Release owner | Step 1 of [To a release](#to-a-release), then a new candidate. |
| NOTES, release | The draft notes were written for `57d5d5685`. This build also opens a Briefing page with recaps, a timelapse, an ambient display and optional sounds, which they don't mention. [#809](https://github.com/bigthonk/exograph/issues/809) is open and not among the known limits: a memory started with `--repo` never shows how to save a first note. | Release owner | Add the Briefing to the notes, and #809 to their known limits unless it is fixed first. Pin the new candidate in `compare.py` and run it again. |
| UPGRADE, release, macOS Intel | On macOS Intel, `upgrade` passed in [one run](https://github.com/bigthonk/exograph/actions/runs/51800950148) and failed in [the next](https://github.com/bigthonk/exograph/actions/runs/51808693282), on the same archive. The log was not kept, so the cause is not known. A fault of the program on Intel is not ruled out. | Release owner | Run the checks there again. `review.py` now prints the end of a failed log. If it says "no try was killed before the index was whole", the drill needs more tries, not the program. |
| [#571](https://github.com/bigthonk/exograph/issues/571), retirement | No matched agent trial of the rewrite and the original has been run. The [423 replayed tool calls](../../../eval/compare/retirement/README.md) gave equal answers, on an earlier build. | Benchmark maintainer | The owner decides on the paid trials. None was started here. |
| [#350](https://github.com/bigthonk/exograph/issues/350), retirement | UI parity has to pass on the published archive of each platform, and there is none yet. | UI maintainer | After publishing, `npm run parity` on each platform ([guide](../../ui/PARITY.md)). |
| [#352](https://github.com/bigthonk/exograph/issues/352), retirement | Moving the source changes every build path, and its list of files tied to the original is open. | Release owner | After the release. Then build a new candidate and repeat every check. |

Holds on **retirement** don't hold a release. They keep the original in the repository.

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
  [second run](https://github.com/bigthonk/exograph/actions/runs/51808693282). The [first](https://github.com/bigthonk/exograph/actions/runs/51800950148) passed
  everything on all three, with a version of the script that did not count a browser suite's own exit.
  On macOS, `access` can't read the environment a process was started with, so it skips that one
  look for secrets.
- **The failed upgrade drill:** the same drill failed once in six runs on Linux x86-64 when held to one or
  two cores, because it could not stop the program inside a very short step ("no try was killed before
  the index was whole"). The rest of that drill passed. That may be what happened on macOS Intel, which
  took 199 seconds against 147 before, but nothing recorded shows it.
- **CI:** [CI](https://github.com/bigthonk/exograph/actions/runs/51800166853) and [Web](https://github.com/bigthonk/exograph/actions/runs/51800166854) passed at this commit.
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
- **Two green pull requests broke `main` together.** The candidate built before this one, `3835acdd9`,
  failed `first_minutes` here: on a phone, the buttons of a note's panel lay over the date slider.
  [Web](https://github.com/bigthonk/exograph/actions/runs/51793749661) failed on `main` for the same reason.
  [#811](https://github.com/bigthonk/exograph/pull/811) fixed it, and this candidate has it.
- **UI parity** (#350): 262 of 262 checks passed on this Linux x86-64 archive, strict, local and hosted.
  It was not run on the other three.
- **Also asked:** the 12 questions of [`compare.py`](../next-release/compare.py), of 0.1.0 and of this
  build on Linux x86-64. Two answers differ from the earlier candidate's: there is a Briefing page,
  and the removed team member gets `not_found`.

## Claims against this build

| Claim | Holds for this build? | Evidence |
| --- | --- | --- |
| macOS and Linux, on 64-bit Intel, AMD and Arm | Yes on Linux and on macOS 15 with Apple silicon. **Blocked** for macOS Intel. Other versions of macOS were not tried | The nine checks, on each |
| Notes and settings survive the upgrade, and 0.1.0 can be put back | Yes, but **blocked** for macOS Intel | `upgrade` |
| `ui` shows a map with search, activity and a review queue | Yes, but the notes are incomplete: Briefing, recaps, a timelapse and an ambient display are missing | `first_atlas`, `compare.py`, `reachable.py` |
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
gh run download 51800171041 -R bigthonk/exograph -n exograph-release -D "$stage/dist"
gh release download v0.1.0 -R bigthonk/exograph -D "$stage/original"
git worktree add --detach "$stage/source" d4fd6344209d15e647f315f976723db19cc7b81f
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

1. In one pull request, raise the version ([Releasing](../../../CONTRIBUTING.md#releasing)) and
   apply the README patch with the edits that
   [its guide](../next-release/README.md#before-the-tag) lists. Get CI and Web green on `main`.
2. Make the new candidate and take its evidence. Put its name, commit, run and `SHA256SUMS` in
   this folder, delete `results/`, and run the command above on all four platforms.

   ```sh
   gh workflow run release.yml -R bigthonk/exograph --ref main
   ```
3. When every platform says GO, tag that commit.

   ```sh
   git tag -a v0.2.0 -m "exograph 0.2.0" <commit> && git push origin v0.2.0
   ```

   The tag builds everything again and then makes the draft. **Wait until that Release run has
   passed.** Then save its files and put the notes in the draft, which stays a draft:

   ```sh
   gh run list -R bigthonk/exograph --workflow release.yml --branch v0.2.0   # its number
   gh run download <number> -R bigthonk/exograph -n exograph-release -D reviewed
   gh release edit v0.2.0 -R bigthonk/exograph --notes-file docs/launch/next-release/release-notes.md
   ```

   Repeat step 2's records and checks for the files in `reviewed/`, under the name `v0.2.0`.
4. Publish the draft by hand on GitHub. That starts
   [`publish.yml`](../../../.github/workflows/publish.yml), which pushes the Homebrew formula.
   crates.io stays at 0.1.0 while `publish = false`.
5. Check the public files against the `reviewed/` of step 3, from a machine that is not signed in as well. The
   [guide](../next-release/README.md#after-publishing) has the rest, done by hand.

   ```sh
   python3 docs/launch/next-release/post_publish.py v0.2.0 \
       --revision "$(git rev-parse 'v0.2.0^{commit}')" --sums reviewed/SHA256SUMS
   ```

**One platform is not enough to publish.** The installer, the formula and `post_publish.py` all
expect four archives. Offering fewer needs a change to them first.

### Rollback

- **Before publishing:** leave the draft unpublished and use a new version. Never replace
  files under a tag.
- **After publishing:** make 0.1.0 the latest release again, then revert the last commit of
  `bigthonk/homebrew-tap`. `releases/latest`, the README's install command and `brew install`
  then give 0.1.0.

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
