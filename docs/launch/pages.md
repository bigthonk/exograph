# Publishing exograph.ai

A change under `site/` on `main` goes live at <https://exograph.ai/> by itself.
[`.github/workflows/pages.yml`](../../.github/workflows/pages.yml) does it with
[`scripts/pages/pages.py`](../../scripts/pages/pages.py), which needs only Python and Git.

## What happens to a change

| When | What runs |
| --- | --- |
| Pull request that touches `site/` | The export is built and checked, and the run's summary lists the files that would be new, changed or removed. Nothing is published. |
| Merge into `main` | The same, then the export is published and the live site is checked. |
| By hand on `main`: Actions, "Site", "Run workflow" | The same as a merge. With "Build and check only", or on another branch, nothing is published. |

GitHub looks at the first 3,000 changed files of a push to decide whether it touches
`site/`. After a merge larger than that, run the workflow by hand.

**The export** holds the files of one commit's `site/`. READMEs, tests (`*.test.*`,
`tests/`, `*-tests/`) and the source of the social card stay out. The build stops at
hidden files, at links and at kinds of file that the list in `pages.py` does not name, such
as `.pem` or `.toml`. It does not read a file for secrets: a listed kind, such as `.json`,
is published as it is. The export adds the analytics loader and its script and connection
permissions to each index page (see [site notes](../../site/README.md)). It also adds
`revision.txt`: <https://exograph.ai/revision.txt> names the commit that is live.

**Before it is published**, the build also stops when

- `/`, `/demo/`, `/scenarios/`, the icon or the social image is missing;
- any file names the old address `bigthonk.github.io`;
- a page's canonical or social address is not its own `https://exograph.ai/` address, or
  its social image is not in the export;
- a local server does not serve every file at its address.

The last good site stays up when any of this fails.

**After it is published**, the run asks the live site for every file and compares the
bytes. It checks HTTPS, the redirects from `http://`, `www` and the old address, and that
the files left out answer 404. This check cannot take a publication back. When it
fails, first see whether a newer run has published since. If not, look at what failed and
use one of the ways back below.

When `tests/public-site/check` ([#593](https://github.com/bigthonk/exograph/issues/593))
is in the repository, the workflow also runs it on the export and on the live site.

## Two runs at once

Runs that may publish wait in line, and each builds the tip of `main` when its turn comes,
whichever commit started it. An older run that starts late therefore publishes the newer
commit. GitHub's list of deployments names the commit that started the run, so go by
`revision.txt` to see what is live.

To repeat a run, choose "Re-run all jobs", or run the workflow by hand. When only the
publishing job failed, "Re-run failed jobs" would publish the export of the earlier
attempt, which may be older than what is live. The job refuses that and says so.

## Trying it on your machine

```sh
python3 scripts/pages/pages_test.py
python3 scripts/pages/pages.py export HEAD /tmp/exograph-site
python3 scripts/pages/pages.py check /tmp/exograph-site
python3 scripts/pages/pages.py compare /tmp/exograph-site
```

The export reads the commit, so commit first. Its folder must be new or empty. `compare`
reads the live site. `check /tmp/exograph-site --live` tells whether the live site serves
exactly that export.

## Settings

| Setting | Before the switch, on 24 December 2026 | With this workflow |
| --- | --- | --- |
| Source | Branch `gh-pages`, folder `/` (`build_type` `legacy`) | GitHub Actions (`build_type` `workflow`) |
| Custom domain | `exograph.ai`, verified | The same |
| HTTPS | Enforced, one certificate for `exograph.ai` and `www.exograph.ai` | The same |
| `github-pages` environment | Deployments from `main` and `gh-pages` only | The same |

`gh-pages` was at `2ce89e436ef6760f73ffe44e01265ca1190e267d`. Keep the branch: it is the
way back that does not depend on this workflow. The custom domain is a setting of the
repository, so the export needs no `CNAME` file.

While the source is a branch, the workflow builds and checks but publishes nothing, and
says so in a warning. To switch to it, a maintainer runs these two commands:

```sh
gh api -X PUT repos/bigthonk/exograph/pages -f build_type=workflow
gh workflow run pages.yml -R bigthonk/exograph --ref main
```

## Ways back

**A bad change.** Revert it on `main` with a pull request. The merge publishes the site
without it. This is the usual way.

**The workflow itself is the problem.** Put the source back on the branch. Runs that have
not published yet then stand down:

```sh
gh api -X PUT repos/bigthonk/exograph/pages -f build_type=legacy -f 'source[branch]=gh-pages' -f 'source[path]=/'
```

Next, cancel any "Site" run that is already in its "publish" job, and wait until it has
stopped. Then build the branch:

```sh
gh api -X POST repos/bigthonk/exograph/pages/builds
```

This brings back the site as it was on 24 December 2026, without later changes. Merges
no longer publish until the source is GitHub Actions again. Leave the custom domain as it
is in both cases.
