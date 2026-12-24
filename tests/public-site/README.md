# Check the public site

A page can answer 200 while its visitor still cannot reach what a link promised: the
section may be hidden, the story may not start, the button may copy something else. This
check visits the site in Chromium as a reader would, and says which address fails, what
was expected and what was seen.

```sh
tests/public-site/check --base-url https://exograph.ai/
tests/public-site/check --local
```

The first checks the live site. The second serves `site/` on this machine, without its
READMEs and tests, and reads no other site. Give it a folder to check another export, such
as `tests/public-site/check --local path/to/export`.

It needs Node 22.12 or later, and Playwright and axe as `ui/` pins them. Install them once.

```sh
cd ui && npm ci && npx playwright install chromium-headless-shell
```

## For the publishing workflow

The options and the exit status are the interface, and stay as they are.

| Option | What it does |
|---|---|
| `--base-url URL` | Checks the site served at `URL`, which may be below the root of its host. |
| `--local [FOLDER]` | Serves `FOLDER` (default `site/`) on `127.0.0.1` and checks that. |
| `--no-external` | With `--base-url`, leaves the links to other sites unread. |
| `--allow-known` | Passes when the only failures are the ones in `known-defects.json`. |

| Exit | Meaning |
|---|---|
| 0 | Every check passed. |
| 1 | A check failed, or the site did not answer. |
| 2 | The checks could not run: a wrong option, no such folder, or no Chromium. This says nothing about the site. |

Check the export before it is published, then the live site once the new version is served.

## What it checks

- **Links.** It starts at the homepage, `demo/` and `scenarios/`, and follows every link,
  every page in `sitemap.xml` and, in local mode, every page in the folder. A link to a
  page that is not there fails, so a new page is covered as soon as something leads to it.
- **Sections.** Every link to a section must bring it into view, both from a click and as an
  address opened anew. A section in a closed disclosure counts as hidden.
- **Every page**, at 390 × 844 and 1280 × 800, in light and dark mode: nothing wider than the
  window, no console error, no file missing, no WCAG 2.2 A or AA violation that axe can
  find, and Tab reaching every control with a focus that stands out.
- **Journeys**, by mouse on a desktop and by keyboard on a phone-sized screen: the Markdown
  behind “real output”, each decision story and its replay, the corrected handoff and the
  way from it to the installation, the instructions for each client and what their Copy
  buttons copy, and that the homepage does not offer the demo again.
- **Addresses.** Canonical and social addresses must name `https://exograph.ai/`, in an export
  too. On a live site `http` must lead to `https`. On `https://exograph.ai/` the `www`
  name and the former address must lead there as well.

It only reads. A page's request to another site, or one that would write, is stopped and
reported, and the browser finds no host but the one under test. Links to an address on the
reader's own machine or network are not read, so the check does not go near an Exograph
there. Printed commands are never run. For a `curl … | sh` the check only asks whether the
script is there.

Links to other sites are read without a browser. `UNVERIFIED` marks one that nobody could
judge: it asked for a login, limited the rate, failed on its side, timed out or dropped the
connection three times, it is on the reader's own network, or its section was not found.
That is not a failure. A missing page, an unknown host, a refused connection, a bad
certificate, a redirect to the reader's own network, or a heading missing from a Markdown
file on GitHub is.

## Known defects

`known-defects.json` lists failures that visitors already meet on the live site, each with
the issue that owns it. They are reported apart from the others and still fail the check,
unless `--allow-known` is given. An entry matches one check at one address with one
observation, so any other failure there is new. A run says when a listed defect was not
seen. Remove its entry then, or the defect could return unnoticed.

Add only what is already live. A defect that an export would bring to the site has to be
fixed first.

## Test the check

```sh
node --test tests/public-site/check.test.mjs
```

The tests work offline on `fixtures/site/`, a small stand-in with invented content. It must
pass. Each defect the check is there to catch is then planted in a copy and must be
reported, with nothing else beside it. A change to a journey needs the fixture to follow.
