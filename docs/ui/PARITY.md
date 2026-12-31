# UI parity for the portable Cargo product

Check an installed `exograph` against the journeys in
[ACCEPTANCE.md](ACCEPTANCE.md). Its report counts what passed
in each area, names every journey of the matrix that failed or is known to be missing, and
counts those the matrix does not list.

## Run it

```sh
cd ui
npm ci
npx playwright install chromium-headless-shell      # once per machine
npm run parity -- --binary "$(command -v exograph)"  # an installed build of the rewrite
npm run parity -- --build                           # build a stamped binary from clean HEAD
```

It needs Git, Node and npm, Python 3 (the Resume journey), and Cargo with the toolchain of
`rust-toolchain.toml`, also for a binary that is already installed: the process scenarios
are built here.

The product lives in the root Cargo workspace. The eight process tests use a separate
locked Cargo package in `tests/ui/` and require the executable under test. They never
compile a server. The old reference reports below are historical.

| Option | Does |
|---|---|
| `--revision <commit>` | The commit the binary must be built from. Default: `HEAD` of the checkout. Its UI still has to be the one this checkout builds |
| `--accept-omissions` | Exits 0 although journeys recorded as omitted did not pass |
| `--record` | Also writes the report to `docs/ui/parity/<target>.md`, to commit |

Each run has a folder of its own, `target/ui-parity/rewrite-*/`. A run
that gets as far as the journeys leaves `report.md` there, and the same in `report.json`.
One that ends before them (no such binary, another commit, a UI or a binary that does not build)
prints why and leaves no report. Every run starts by building `ui/dist`, so do not start two at the
same moment in one checkout.

A report is made to be committed, so it holds no text of a program or a browser: only the
names and texts of the matrix, how each check ended, counts, commits, the target, and
versions of the form `1.2.3`. A check that did not pass has one of these codes:

| Code | The check |
|---|---|
| `failed` | ran and failed |
| `timed-out` | ran out of time |
| `no-result` | gave no result: it was skipped, or its mode does not serve the UI |
| `odd-exit` | ended with another exit status than its result has |
| `not-started` | could not be started |
| `other-program` | did not run only the binary under test |
| `not-in-suite` | is in the matrix, but the suite holds no such test |
| `list-unreadable` | is of a suite that does not say which tests it holds |

What the runner's commands and the suites printed is in `raw.log` in the same folder; the
runner prints its path. Of a server that a journey starts it holds what the journey's error
quotes. It, the traces and the HTML report may hold sign-in tokens
(`ui/e2e/README.md`): do not share or commit those.

## The binary has to say what it is

The runner reads the file once, takes the platform and the commit from those bytes, and
runs a private copy of them. A build of the rewrite
carries its commit when it is built with the feature `revision`, which does not compile
without a full commit id:

```sh
EXOGRAPH_REVISION=$(git rev-parse HEAD) packaging/build-ui.sh --release
```

The UI builder uses `GITHUB_SHA` when `EXOGRAPH_REVISION` is unset or empty. With
neither set, a local build still works but cannot be checked by this runner. The archives
of `packaging/build.sh`, which releases are made of, always carry the stamp: with neither
set, it takes the commit checked out. To build directly with Cargo:

```sh
(cd ui && npm ci && npm run build)   # the files the feature `ui` puts into the program
EXOGRAPH_REVISION=$(git rev-parse HEAD) cargo build --release --locked -p exograph --features revision,ui
```

The
stamp is what the builder said: a release has to be built from a clean checkout of that
commit. The feature also writes the C library of a Linux build, `musl` or `gnu`, because
the header of a static program does not name it: one that does not say is refused. No
command prints either. With `--build` the runner sets the revision to HEAD. The
runner looks at the checkout before and after, so it does not see a change that was made
and undone in between: leave the checkout alone while it runs.

## What fails

The runner exits 0 only when every journey passed. It fails, and says why, when:

- there is no program at the path, it does not start here, or it names no commit or
  another one than asked for;
- the UI is not built in, or a file of it is missing, differs from what this checkout
  builds, or is served as another kind or without its compression, or the build lacks a
  file that its page or a style sheet names (a file the binary holds beyond those
  is not noticed: build it from a clean checkout);
- a journey failed, was skipped or did not run;
- a journey was omitted, unless `--accept-omissions` is given;
- a suite does not say which tests it holds: all its checks fail, and the others still run;
- the matrix is out of date: it lacks a test that a suite holds, names one that none holds
  or a check twice, or a `mode` other than `local` or `hosted`, or has an omission that is over or covers
  nothing it lists;
- the checkout has uncommitted changes, or files that git ignores where a build takes them
  in, or changed during the run, or Playwright ended in a way no journey explains.

## The matrix

`ui/e2e/parity.json` lists the targets, every journey with the areas it covers, and:

- **`scenarios`**: the tests of `tests/ui/ui_acceptance.rs` and its `review_actions` module, which run the binary as a process.
  The runner asks the built test program for its list. Each runs by
  itself, and gets in `EXOGRAPH_UI_TEST_BIN` a launcher that notes its start and becomes
  the binary. A scenario that never runs the given executable counts as not run.
- **`omissions`**: what a target is known to lack, why, and the issues that track it.
  `browser` and `process` cover every such check that could not run, never one that ran
  and failed; a list of names covers those checks however they ended. An
  omission is removed when its journeys pass; the runner fails until it is.
- **`missing`**: journeys nobody has written, and the test that covers each meanwhile.

Every journey runs twice, unless its line in the matrix names one `mode`: those that
connect a local root on the Setup page run in `local` alone, and the one of a reference that
two people share and those of `ui/e2e/hosted-memory/` in `hosted` alone. `local` is `exograph ui`, one person's own server. `hosted` is
`exograph serve --http --ui`, one server where each person is signed in with their own
credential. Each mode is checked first to serve every file of the UI as built; a mode that does
not leaves the other's journeys to run. A new journey in `ui/e2e/` needs its line in the
matrix: `npm test` compares it with Playwright's own list. The runner compares both lists.

## Where each target stands

| Target | Last recorded run |
|---|---|
| `original-x86_64-unknown-linux-gnu` | [report](parity/original-x86_64-unknown-linux-gnu.md) |
| `rewrite-x86_64-unknown-linux-gnu` | [report](parity/rewrite-x86_64-unknown-linux-gnu.md) |
| `rewrite-x86_64-unknown-linux-musl` | [report](parity/rewrite-x86_64-unknown-linux-musl.md), the [published 0.2.0](#published-release-020-2026-12-26) |
| `rewrite-aarch64-unknown-linux-musl` | [report](parity/rewrite-aarch64-unknown-linux-musl.md), the published 0.2.0 |
| `rewrite-aarch64-apple-darwin` | [Apple silicon follow-up](parity/apple-silicon-v0.2.0-2026-12-31.md) and [earlier run](parity/rewrite-aarch64-apple-darwin.md), v0.2.0 |
| `rewrite-x86_64-apple-darwin` | [report](parity/rewrite-x86_64-apple-darwin.md), the published 0.2.0, **not passed** |

## Apple silicon follow-up for [#350](https://github.com/bigthonk/exograph/issues/350), 2026-12-31

**Published archive.** On macOS 15.7.9 arm64, the published v0.2.0 installer in an isolated
prefix installed the executable named in the table below. I checked the SHA-256 of both
installer and archive against the published manifest, then verified the installed executable
digest and commit. The archive was the input to every release test here. It was never
recompiled. The local installer mirrored the GitHub download layout under a temporary
`file://` URL. Rust 1.100.1, Node 26.13.1, Playwright 1.66.1 and Chromium headless shell
were used on this Mac.

- The isolated package test passed. The archived UI, API and live tests passed **81/81**,
  including **21/21** in `ui_api`. To reproduce, check out `v0.2.0`, build the UI bundle
  and replace only `tests/ui_api.rs` in the Rust tests with
  [the corrected assertions](https://github.com/bigthonk/exograph/blob/f064211c4e0884f5aa300a6b6c71cb3402d2c85a/tests/ui_api.rs#L314-L328).
  Set `EXOGRAPH_UI_TEST_BIN` to the installed binary and run the tag's `ui_package` with
  the UI feature, then the tag's root `tests/ui*.rs` and `tests/live_events.rs` with that
  feature. Some of these are in-process reference tests. The corrected checks still
  require the exact version in local status, hosted harness and author records.
- The eight independent [process scenarios](../../tests/ui) passed against the installed
  archive. They exercise local and hosted status, human authorship, hidden vaults, review
  actions after a stale draft or competing write, changed code anchors, pagination and
  index rebuild. The historical reference package is unnecessary for these checks.
- The unmodified v0.2.0 checkout's [strict run](parity/apple-silicon-v0.2.0-2026-12-31.md)
  passed **275/286** with zero omissions and exited nonzero. The tag's UI was built
  with `npm ci` and `E2E_WORKERS=2 npm run parity -- --binary "$bin"` in `ui/`.
  All three timing checks that failed on the virtual Macs passed locally and hosted.
  Ten failures were axe contrast scans. I repeated the affected tests in a second
  checkout of the same tag, changing only `ui/e2e/support/test.ts` in the browser
  tests to [the helper that waits for fades](https://github.com/bigthonk/exograph/blob/701e93a9/ui/e2e/support/test.ts).
  The quick capture, Setup keyboard, light and dark overlay and Welcome checks passed
  (12/12 including setup), as did the first-run keyboard reset (4/4 including setup).
  The remaining failure timed out comparing the hosted Atlas canvas with the drawing
  before search. It passed three consecutive retries on the unchanged tag with one
  worker. These reruns leave the original strict result intact.

**Development build, checked separately.** The ARM64 Cargo build at
[`f064211c`](https://github.com/bigthonk/exograph/commit/f064211c4e0884f5aa300a6b6c71cb3402d2c85a)
with the UI embedded (executable SHA-256
`a128510c2406912e9f5b1353b3657de110dc8b4eb14cf691e0b11cf427728327`) passed all eight
process tests. Two focused Playwright runs passed 20/20 and 6/6 respectively, including
mode setup. These exercised the Atlas frame budget, keyboard palette and drawer timings,
first note on phone and desktop, draft retention, Setup, light and dark accessibility scans,
welcome and restored pan/zoom. This selection supplements the full tagged run.

**Cutover build.** The unstamped local root-workspace release build with SHA-256
`17de0d17a898d53fa6714a1065629e91c846f66139786e338c2f6423f0900e8a` passed
the eight process tests. Against its embedded UI, the same focused browser checks
passed 24/24 together, plus 4/4 for first-run keyboard reset including setup.

**Limits.** This follow-up used one physical Apple silicon Mac. There was no physical
Intel Mac run here. The Intel timing limits in the earlier report remain unverified on
physical hardware. These results do not certify a rebuilt release archive.

## Published release 0.2.0, 2026-12-26

**Passed on both Linux platforms, not passed on either Mac.** [What failed there](#the-failures-on-macos) is mostly time limits
that GitHub's virtual Macs can't keep. The programs are those of the public
[v0.2.0](https://github.com/bigthonk/exograph/releases/tag/v0.2.0), each installed by the release's own
`install.sh` into an empty folder, and each stamped with the tag's commit
`8f98e09245db7552a2be5c3d8576f72434e62238`. The journeys came from a clean checkout of that commit.

| Target | Machine | Strict parity | Package test, root UI and API tests | Opener and MCP |
|---|---|---|---|---|
| `x86_64-unknown-linux-musl` | Ubuntu 24.04, a large machine | 286 of 286 | 1 of 1, 82 of 82 | 30 of 30 |
| `aarch64-unknown-linux-musl` | Ubuntu 24.04, GitHub's | 286 of 286 | 1 of 1, 82 of 82 | 30 of 30 |
| `aarch64-apple-darwin` | macOS 15.8, GitHub's | **277 of 286** | 1 of 1, 81 of 81 | 30 of 30 |
| `x86_64-apple-darwin` | macOS 15.8, GitHub's | **281 of 286** | 1 of 1, 81 of 81 | 30 of 30 |

| Target | SHA-256 of the archive | SHA-256 of the installed `exograph` |
|---|---|---|
| `x86_64-unknown-linux-musl` | `974fba975a29afad9602c57919a2bbd87aadfc5ef4881067138653bc2bb8225e` | `4c7a4e2daa00583e81be6e57b5caccd531b7413323b116d11e688bc7ce3a7568` |
| `aarch64-unknown-linux-musl` | `7da833cbf4428f2d775a7babfe6559bb4851dc2469415ce0ed03436907224696` | `23b9c6cc0bc736d0afa6b3646fcba424d12890dc354dea3761cd64eb70ed3f8f` |
| `aarch64-apple-darwin` | `bc84c97a5135f7ce79ce3d62b365959378925585377afd13f16278f86a84ef54` | `d2cc80b87fba036994ba85156672fc18d3fc6abe9fff59ad9da3da47391fda7e` |
| `x86_64-apple-darwin` | `ebdbdcb649102e2ba778ed89f19f5b0e30ede979d807ece3b9a329c2c1ec0b48` | `fbbf3c6a595c94f1e82ececb7d4758c0b4db12eb2640edb2c24723858bcd74ff` |

GitHub's machines ran the parity check and the tests in [one run](https://github.com/bigthonk/exograph/actions/runs/51875497991), each
once, and the opener and MCP in [another](https://github.com/bigthonk/exograph/actions/runs/51877044538). Both are from a
[scratch branch](https://github.com/bigthonk/exograph/tree/f242293f030adfaa017da6affd07af8e8711843c) that is never merged and has the scripts. In the first
run the Linux arm64 parity job ends red after its passed report: a later step lacked its script, which the second run has.

- **Parity** is 140 local and 143 hosted browser journeys and three process scenarios, with none omitted, in Chromium
  without a window. The reports have the areas and what no journey covers.
- **The root tests** are `tests/ui*.rs` and `tests/live_events.rs`, with `EXOGRAPH_UI_TEST_BIN` set to the installed
  program. Some hold the reference in the same process. They cover the eight tool routes, sessions, graph, activity,
  review and its actions, events and trace of [API v1](../contract/api-v1.json). They are the tag's, but for `tests/ui_api.rs`: four of
  its tests expected the original's version, and take it from the program under test since this record. One test of `--open` is for Linux alone.
- **Opener and MCP:** `exograph ui --open` with no opener on `PATH`, where Chromium signed in by the printed link, and with
  a stand-in for `xdg-open` or `open`. It got one private file (mode 0600) and no token. Chromium signed in through that file, the address
  lost the token, and the file was gone after the server stopped. MCP over stdio, and over HTTP with and
  without `--ui`: 0.2.0, eight tools and `status`. Without `--ui`, the page and `/api/session` were 404. With it, a missing or
  wrong token got 401.

**Not checked:** a desktop's own browser, other browsers than Chromium, macOS other than 15, Linux other than
Ubuntu 24.04. The other checks of these files are in the [release review](../launch/release-review/README.md).

### The failures on macOS

| Check | Apple silicon | Intel | Cause |
|---|---|---|---|
| Atlas pan and zoom, in the check named for a p95 frame of 16.7 ms: no frame over 50 ms | local, hosted | local, hosted | The machine is too slow to judge it |
| Palette open within 50 ms | local, hosted | local, hosted | The same |
| Select, facet and drawer within 100 ms | local, hosted | hosted | The same |
| The first note takes the place of the steps, on a phone | local | | [#854](https://github.com/bigthonk/exograph/issues/854), in part a fault of 0.2.0 |
| Quick capture: a stale edit keeps the draft | hosted | | The check scanned during a fade |
| By keyboard to Setup and back, at 390px | local | | The same |

- **The time limits** were [measured again](https://github.com/bigthonk/exograph/actions/runs/51877444544) beside a plain page that has nothing of Exograph. On that page,
  one frame in twenty came about 67 ms or more after the one before, with nothing to draw. A key took up to 74 ms to reach the screen
  on Apple silicon and 55 ms on Intel. These machines have three and four cores and draw without a graphics card. Exograph's own drawing took 2.6 to
  5.6 ms at the 95th percentile (limit 16.7). Still, the pan and zoom check failed all 40 times, with frames of up to 210 ms. **So the limits are not shown to hold on a
  Mac, and not shown to fail.** That takes a real one.
- **The two fades.** axe read the contrast of a dialog while it appeared, or of a button while it changed colour. Repeated on
  Apple silicon, quick capture passed 14 of 16 and the way to Setup 15 of 16, and all three failures were that contrast. On Linux, the published
  program failed on the same elements once its animations were slowed down, and passed at the same slow speed
  when the scan waited for them to end. The colours at rest pass. The check has waited for fades since
  [#873](https://github.com/bigthonk/exograph/pull/873), which came after the tag.
- **#854** is described in the [release review](../launch/release-review/README.md#the-two-checks-that-race). The note is written and
  on the map, but 0.2.0 can leave it without its name and selection. `main` has the fix.

### Do it again

For the next release, from a clean checkout of its tag, install that tag's archive with its own
`install.sh` into a fresh directory. Set `bin` to the absolute path of the installed
executable and `tag` to the release tag. After installing the test prerequisites
above, run these checks from the repository root.

```sh
(
  set -eu
  (cd ui && npm run parity -- --binary "$bin" --revision "$tag" --record)
  export EXOGRAPH_UI_TEST_BIN="$bin"
  cargo test --locked -p exograph --features ui --test ui_package
  cargo test --locked --manifest-path tests/ui/Cargo.toml
)
```

Record the tag, archive and executable checksums and platform with the report.
Recheck the browser handoff and plain MCP separately from the journeys.

## Release workflow archive, 2026-12-25

An earlier check, of a build that was never published. Its report is in
[the files of v0.2.0](https://github.com/bigthonk/exograph/blob/v0.2.0/docs/ui/parity/rewrite-x86_64-unknown-linux-musl.md).
The only published release on this date was [v0.1.0](https://github.com/bigthonk/exograph/releases/tag/v0.1.0).
Its Linux x86-64 installer and archive passed their checksums. On a clean install,
`exograph ui` exited 2 with `unknown command "ui"`. The rewrite below also reports
`0.1.0`, so the version alone cannot identify the program.

The [manual Release run on main](https://github.com/bigthonk/exograph/actions/runs/51730738049)
built all four archives, checked clean installs, upgrades from v0.1.0 and Homebrew
installs on each platform, and skipped the release draft. The clean install
checks start `exograph ui` and request the page, its scripts and
styles, `/licenses.txt` and `/api/session`. All four downloaded executables carried
revision `57d5d5685eea0df479f9e1d4ec7f440a34df5cda`.

On Ubuntu 24.04.5 x86-64, the workflow's `install.sh` installed the static musl
binary from the downloaded `exograph-release` artifact into an empty directory.

| File | SHA-256 |
|---|---|
| `exograph-v0.1.0-dev.57d5d5685eea-x86_64-unknown-linux-musl.tar.gz` | `3051fbac0ec3d979e983ef75e56e7ddc05e1a45847e6703135c16fe43d81ae10` |
| Installed `exograph` | `b46062c520aa901a87cd36cd5fead6cba94e6690c2abfcadcba283f6c7cf3f12` |

- Strict parity passed 108 local and 105 hosted browser journeys and three process
  scenarios. Both modes served all 21 files with the expected bytes, types and
  compression. The report lists gaps in the browser suite even though no listed
  journey was omitted.
- The package test ran the executable alone with an empty `PATH`. In a separate
  `--open` check, headless Chromium signed in from the printed link with no opener
  installed and from the private redirect file handed to a stand-in for `xdg-open`.
  This did not exercise a desktop's default browser.
- HTTP MCP initialized, listed eight tools and called `status` with and without
  `--ui`. Without it, authenticated requests to `/` and `/api/session` returned 404.
  With it, missing and invalid credentials got 401 from `/api/session`.
- The root UI and live suites passed 82 tests with `EXOGRAPH_UI_TEST_BIN` set to
  the installed executable. These include in-process reference checks. The HTTP
  tests covered the eight tool routes, session creation and closure, graph,
  activity, review and its draft, accept, correct and dismiss actions, events
  and trace in [API v1](../contract/api-v1.json).
