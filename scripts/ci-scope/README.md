# Choosing CI checks

To force full coverage on any branch, select **Actions → CI → Run workflow** and
choose the branch, or run `gh workflow run ci.yml --ref BRANCH`. Dispatching
**Web** by itself still runs the entire Web matrix.

[CI](../../.github/workflows/ci.yml) starts on every PR and push to main. A push
to main always runs everything, because a newer push to main cancels the older
main runs, which may have needed the full route. For a PR, the
scope job gets full history and compares the PR base with the tested merge
commit. If the PR base differs
from the merge's first parent, it runs everything. Git lists every changed
path between those trees, including deletions and both names of a move. No
event file list, path filter or last-commit shortcut is involved.

| All changed paths | Route | Checks in addition to the common jobs |
| --- | --- | --- |
| `site/`, the root README, or [listed prose](scope.py) such as `docs/GUIDE.md` and `docs/BENCHMARKS.md` | editorial | Both site suites and the first prompt, Web checks and the local published quickstart |
| Inspector sources, public assets, journeys or entry page (`ui/src/`, `ui/public/`, `ui/e2e/`, `ui/index.html`) | ui | The same Cargo content tests and all of Web |
| Anything else, including a mix of the two rows | full | Both complete Cargo suites, audit properties, demo, the [example and evaluation tests](../example-tests/README.md) and all of Web |

Every route runs the scope tests and build-input audit, installer ShellCheck, cargo-deny and the
comparison job. Its `eval/compare/report_test.py` recomputes the published
blocks in the README, homepage and benchmarks with `publish.py` from committed
results. It needs no model. Both Cargo site suites check links and compare
the site with real program output. Web checks include discovery, UI lint,
types, tests and build, site browser tests and the agents' guide against the
portable binary. The quickstart journey executes the examples in
`site/start/index.html`. The [full matrix](../../.github/workflows/web.yml)
also runs all other local and hosted journeys. Each runner embeds the UI
from the checkout in that checkout's portable Rust build.

Unknown paths, workflows, shared build inputs, contracts, audit harnesses,
`docs/ASSUMPTIONS.md`, `docs/ui/DESIGN.md` and the demo's scorecard sources
(`docs/EVAL.md` and `docs/landscape/matrix.md`) take the full route. So do
empty ranges, missing or unrelated history and events other than PR merges.
Release and Pages workflows remain independent.

**Required checks** runs even after a failed dependency. It checks the scope
result and every selected job, including the entire reusable Web workflow
when selected. A missing, skipped, cancelled or failed required job fails
the aggregate. GitHub displays called Web jobs under the caller's prefix.
Use **Required checks** for branch protection. Individual jobs can be
skipped, including **web (editorial checks)** on UI and full runs.

## How CI scope guards reduced routes

Before selecting jobs, **CI scope** runs the static [audit](audit.py) on
the entire tested Git tree. This covers changes to Cargo inputs, globs,
route definitions and workflows without a second list of path filters.
It also catches the next copy edit if a gap remains on main. The scan
doesn't compile binaries. A clean scan leaves the usual routing in place.

| Audit result | CI scope |
| --- | --- |
| 0 | Compare the range as usual. Uncertain history still selects full. |
| 1 | Log the file, route, skipped job and source, warn and select full. |
| 2 | Warn that evidence is incomplete and select full, even if some gaps are known. |

Other failures of the step fail **CI scope** and therefore **Required checks**.
A warning keeps all full-route checks required while the gap is repaired.

The job checks out the PR base (main for pushes and manual runs) under
`trusted/` and the tested commit under `inspected/`. From `inspected/`
it runs `python3 -Es ../trusted/scripts/ci-scope/audit.py "$GITHUB_SHA"`.
Both the audit and the range comparison use the trusted route function.
The scope tests read the proposed workflow blob directly from the tested
commit as data. The job never imports
Python or runs a build script from the inspected tree. A PR changing
routing itself selects full. Its new Python rules are first exercised in
CI once trusted on main, so also run the checks below locally after
reviewing those changes. As with any PR workflow, review changes to the
workflow instructions themselves. The scope tests compare the proposed
scope job with the trusted one, including the shell block replayed by the
audit tests. To change this job, first land a test that accepts and checks
the new form alongside the old one.

## Audit build inputs locally

When a Cargo target starts embedding a file, check the *next* edit to that
file. The change to the Rust code itself usually selects full CI, which can
hide a gap. From a trusted checkout with Git and Python 3.11+ run

```sh
python3 scripts/ci-scope/test_audit.py
python3 scripts/ci-scope/audit.py origin/main
python3 scripts/ci-scope/audit.py                  # HEAD
python3 scripts/ci-scope/audit.py "$(git write-tree)"  # staged snapshot
```

The audit reads one complete local Git tree, including renamed files under
their current names. It ignores unstaged and untracked files. It never runs
a build, fetches missing objects, follows symlinks or starts Actions.
It tests each input alone with the checkout's [route function](scope.py).
For example, a new `include_str!("../README.md")` in `src/lib.rs` gives

```text
'README.md' selects editorial, consumer rust ('src/lib.rs') requires full
```

Exit 0 means no gaps in the inputs examined. Exit 1 lists gaps. Exit 2
means incomplete evidence, even if some gaps were also reported. Check for
missing files or blobs, unmatched globs, computed paths, symlinks or submodules.
Resolve unknowns before relying on a reduced route. Move an affected path
to full coverage or cover the consumer on the reduced route and update its
tests. Use the manual full run above for an immediate check.

To replay the workflow's range step on synthetic PR merges, run
`python3 scripts/ci-scope/test_audit.py -k guard` in a trusted checkout.
The tests run the shell block from that checkout's CI workflow in isolated
temporary repositories. They need Bash, Git and Python, with no Actions run.

### What the scan covers

- The root package, the rewrite's `crates/*`, `platform` and `compat`,
  and the P1 property harness map to the `rust`, `rewrite` and `props` jobs.
  It checks explicit Cargo target paths and Rust files under each package's
  `src`, `examples`, `benches` and `tests`. It also scans Rust files below
  explicit targets' directories such as `cargo/`, except for targets at
  the package or repository root. The three integration tests
  selected by **content** are already covered. Compiling a library during
  those tests still skips its unit tests and other full-suite consumers.
- From conventional and explicit Cargo entry points the scan follows
  `mod helper;` (`helper.rs` or `helper/mod.rs`), inline modules and
  `#[path = "tools/helper.rs"] mod helper;`. A module declaration inside
  an `include!` fragment looks for files beside the fragment. Unlinked
  files still get checked for embeds without assuming a module directory.
- It recognizes `include!`, `include_str!` and `include_bytes!` with
  source-relative literal or raw strings, and
  `concat!(env!("CARGO_MANIFEST_DIR"), "/path")`. The scan follows nested
  `include!` code even outside those directories. The other two macros
  embed data, so their inputs are checked without parsing them as Rust.
  The two UI asset modules
  include a generated `ui/dist/embed.rs` supplied by both Web paths.
- In `build.rs` or a script named by `package.build`, it checks literal
  `cargo:rerun-if-changed=` and `cargo::rerun-if-changed=` strings,
  `read`, `read_to_string`, `File::open`, `read_dir` and `glob` calls.
  This includes code brought into the script by `include!` and helper
  modules. Cargo directives can be
  separated by newlines or by `\n` in a regular string.
  Paths start at the package directory. Directories include all tracked
  descendants. Globs match tracked files component by component using
  case-sensitive Python `fnmatch` rules, including dotfiles. A whole
  `**` matches zero or more components.

This is a static scan. It can count disabled code or unused files. It does
not resolve the full module graph (including conditional path attributes),
nested comments, macro expansion, arbitrary Rust expressions, build
dependencies in other crates, runtime reads, Cargo packaging patterns,
Bazel or Web dependencies. Recognized calls with computed or escaped paths
give incomplete results. For example, `Path::new("site").read_dir()`
has a literal directory, but `p.read_dir()` needs manual inspection.
Other spellings can go undetected. Review new
build mechanisms and changes to package or job layout separately.

## Runner time

Measured on three successful main pushes before routing, in runner minutes
(sum of job completion minus start times, without queue time or billing
rounding). The last column sums just the four journey shards, property
tests and demo that the editorial route omits.

| Public Actions runs | CI + Web | Omitted jobs |
| --- | ---: | ---: |
| [CI](https://github.com/bigthonk/exograph/actions/runs/51898109585) and [Web](https://github.com/bigthonk/exograph/actions/runs/51898109646) | 65.8 | 32.7 |
| [CI](https://github.com/bigthonk/exograph/actions/runs/51897579774) and [Web](https://github.com/bigthonk/exograph/actions/runs/51897579836) | 65.2 | 32.9 |
| [CI](https://github.com/bigthonk/exograph/actions/runs/51896752542) and [Web](https://github.com/bigthonk/exograph/actions/runs/51896752590) | 65.0 | 33.0 |

**Estimate only** — about 30 runner minutes saved per editorial run. This
allows about three minutes for scope, aggregation and the focused quickstart,
and assumes no savings from replacing the two workspace jobs with targeted
Cargo tests. There is no estimate for the UI route, which keeps all the
journeys. Actual savings need comparable post-change runs.

## Self-hosted runners

When the repository owner has self-hosted runners available, the repository
variable `SELF_HOSTED_CI_RUNNERS` holds how many there are, from 1 to 99. Any
other value, or none, keeps every job on GitHub's hosted runners. The placement job
then reads the unfinished jobs of up to 16 other CI runs with
[placement.py](placement.py) and sends each Cargo and Web job to whichever pool
should finish it sooner. If reading the queue fails, that run stays on hosted
runners. Which checks run does not change. Pull request runs use the workflow
of their merge commit, so once this change is on `main` it also covers new runs
of older pull requests.

The placement job has read access to Actions for this. In a public repository those
runs, jobs and logs are public anyway, and the access allows no writes.

### Who can use them

Only pushes to `main` and pull requests from branches of this repository,
authored and started by its owner, a user account. All other runs, including
pull requests from forks and manual runs, and the scope, cargo-deny, ShellCheck,
comparison, demo and **Required checks** jobs keep their hosted runners.

A pull request brings its own copy of the workflow, so `runs-on` alone cannot
keep it off these runners. The limits are enforced outside the pull request:

- GitHub requires approval before any outside collaborator's workflow runs.
- Before each job, every runner calls an installed copy of
  [runner-gate.sh](runner-gate.sh) with `--enforce` from its
  `ACTIONS_RUNNER_HOOK_JOB_STARTED` hook. The copy lives outside the checkout
  and jobs cannot change it. A refused job ends before any of its steps.
- After changing `runner-gate.sh`, install the merged copy on the runners.
  A pull request's edit to it has no effect there.

### The machines

Each runner is Ubuntu 24.04 on x86-64 with Ubuntu's Git 2.43, `jq` (for the
gate), Python 3, rustup, Node.js, ShellCheck and the system libraries and fonts Chromium needs. Jobs run as an
unprivileged user with no `sudo` and no Docker. Each runner has its own home
and temporary directories and its own loopback network, cannot reach private
networks, and its workspace is emptied after every job. These requirements hold
for any machine given the `rattle-builder` label.

The hosted fallback for `rust` and `props` stays `ubuntu-latest`, as before,
and the other eligible jobs fall back to `ubuntu-24.04`. Hosted images carry
more preinstalled tools, so a test that relies on one not listed above can pass
there and fail on a self-hosted runner. Release builds and their checks always
use hosted runners. A placed Cargo job is stopped after 90 minutes (30 for the
content tests) so that a hung one frees its runner; unplaced ones keep
GitHub's default limit.

Turn the variable off before stopping the runners. Jobs already queued for them
keep waiting. If a run is left waiting, cancel it and push again.

## Verify

From the repository root, run `python3 scripts/ci-scope/test_scope.py`,
`python3 scripts/ci-scope/test_audit.py` and
`actionlint .github/workflows/ci.yml .github/workflows/web.yml`. To replay a
pull request merge, substitute commit IDs for the two arguments (the first parent and the merge
commit below, a website change).

```sh
PYTHONPATH=scripts/ci-scope python3 -c '
import sys, scope
print(scope.classify("pull_request", "refs/pull/1/merge", *sys.argv[1:]))
' $(git rev-parse ce997f4be^ ce997f4be)
```
