# Choosing CI checks

To force full coverage on any branch, select **Actions → CI → Run workflow** and
choose the branch, or run `gh workflow run ci.yml --ref BRANCH`. Dispatching
**Web** by itself still runs the entire Web matrix.

[CI](../../.github/workflows/ci.yml) starts on every PR and push to main. The
scope job gets full history and compares the PR base with the tested merge
commit, or the push's previous tip with its new tip. If the PR base differs
from the merge's first parent, it runs everything. Git lists every changed
path between those trees, including deletions and both names of a move. No
event file list, path filter or last-commit shortcut is involved.

| All changed paths | Route | Checks in addition to the common jobs |
| --- | --- | --- |
| `site/`, the root README, or [listed prose](scope.py) such as `docs/GUIDE.md` and `docs/BENCHMARKS.md` | editorial | Both site suites and the first prompt, Web checks and the local published quickstart |
| Inspector sources, public assets, journeys or entry page (`ui/src/`, `ui/public/`, `ui/e2e/`, `ui/index.html`) | ui | The same Cargo content tests and all of Web |
| Anything else, including a mix of the two rows | full | Both complete Cargo suites, audit properties, demo and all of Web |

Every route runs the scope tests, installer ShellCheck, cargo-deny and the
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
empty ranges, missing or unrelated history and events other than PR merges
and pushes to main. Release and Pages workflows remain independent.

**Required checks** runs even after a failed dependency. It checks the scope
result and every selected job, including the entire reusable Web workflow
when selected. A missing, skipped, cancelled or failed required job fails
the aggregate. GitHub displays called Web jobs under the caller's prefix.
Use **Required checks** for branch protection. Individual jobs can be
skipped, including **web (editorial checks)** on UI and full runs.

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

## Verify

From the repository root, run `python3 scripts/ci-scope/test_scope.py` and
`actionlint .github/workflows/ci.yml .github/workflows/web.yml`. To replay a
push, substitute commit IDs for the two arguments (the parent and commit
below are a website change).

```sh
PYTHONPATH=scripts/ci-scope python3 -c '
import sys, scope
print(scope.classify("push", "refs/heads/main", *sys.argv[1:]))
' $(git rev-parse ce997f4be^ ce997f4be)
```
