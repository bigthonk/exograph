# UI parity: the rewrite against the journeys of the original

The rewrite (`rattle/rust/`) replaces the original only when a person can do with it what
they do in the web UI today (issues 350 and 364). One command holds an installed
`exograph` against the journeys in `docs/ui/ACCEPTANCE.md`. Its report counts what passed
in each area and names every journey that failed or is known to be missing.

## Run it

```sh
cd ui
npm ci
npx playwright install chromium-headless-shell      # once per machine
npm run parity -- --binary "$(command -v exograph)"  # an installed build of the rewrite
npm run parity -- --original                        # the original, built here from HEAD
```

| Option | Does |
|---|---|
| `--revision <commit>` | The commit the binary must be built from. Default: `HEAD` of the checkout |
| `--accept-omissions` | Exits 0 although journeys recorded as omitted did not pass |
| `--record` | Also writes the report to `docs/ui/parity/<target>.md`, to commit |

Each run has a folder of its own, `target/ui-parity/original-*/` or `rewrite-*/`, with `report.md` and the
same in `report.json`. A report keeps the first line of each error, or two when it ends in
a colon, and takes out the forms of credentials, hosts and file paths it knows. An error
can say anything, so read a report before you commit it. The traces, HTML report and raw
output beside it may hold sign-in tokens (`ui/e2e/README.md`): do not share those.

## The binary has to say what it is

The runner reads the file once, takes the platform and the commit from those bytes, and
runs a private copy of them. A build of the rewrite
carries its commit when it is built with the feature `revision`, which does not compile
without a full commit id:

```sh
cd rattle/rust
EXOGRAPH_REVISION=$(git rev-parse HEAD) cargo build --release --locked -p exograph --features revision
```

A build with the UI adds its `ui` feature, once the rewrite has one (issue 358). The
stamp is what the builder said: a release has to be built from a clean checkout of that
commit. The feature also writes the C library of a Linux build, `musl` or `gnu`, because
the header of a static program does not name it: one that does not say is refused. No
command prints either, so `exograph --version` stays what the original prints. The
original carries no commit; `--original` builds it, from a checkout without changes.

## What fails

The runner exits 0 only when every journey passed. It fails, and says why, when:

- there is no program at the path, it does not start here, or it names no commit or
  another one than asked for;
- the page is not built in, or an asset the page names is missing;
- a journey failed, was skipped or did not run;
- a journey was omitted, unless `--accept-omissions` is given;
- the matrix is out of date: a journey or a scenario it does not list, a `mode` other
  than `local` or `hosted`, or an omission that is over;
- the checkout has uncommitted changes, or Playwright ended in a way no journey explains.

## The matrix

`ui/e2e/parity.json` lists the targets, every journey with the areas it covers, and:

- **`scenarios`**: tests in `tests/` that run the binary as a process. Each runs by
  itself, and gets in `EXOGRAPH_UI_TEST_BIN` a launcher that notes its start and becomes
  the binary. The binary cargo builds for the tests is replaced by one that only notes its
  start: a scenario that runs it, or never runs the given one, counts as not run.
- **`omissions`**: what a target is known to lack, why, and the issues that track it.
  `browser` and `process` cover every such check that could not run, never one that ran
  and failed; a list of names covers those checks however they ended. An
  omission is removed when its journeys pass; the runner fails until it is.
- **`missing`**: journeys nobody has written, and the test that covers each meanwhile.

Every journey runs twice, unless its line in the matrix names one `mode`: the Setup page
connects a local root only. `local` is `exograph ui`, one person's own server. `hosted` is
`exograph serve --http --ui`, one server where each person is signed in with their own
credential. Each mode is checked first to serve the page and its assets; a mode that does
not leaves the other's journeys to run. A new journey in `ui/e2e/` needs its line in the matrix: `npm test` fails
without it.

## Where each target stands

| Target | Report |
|---|---|
| `original-x86_64-unknown-linux-gnu` | [passes every browser journey](parity/original-x86_64-unknown-linux-gnu.md) |
| `rewrite-x86_64-unknown-linux-gnu` | [no UI yet](parity/rewrite-x86_64-unknown-linux-gnu.md) (issues 356 to 363) |
| `rewrite-x86_64-unknown-linux-musl`, `rewrite-aarch64-unknown-linux-musl`, `rewrite-aarch64-apple-darwin`, `rewrite-x86_64-apple-darwin` | Never run. They are the released targets (issue 351): run the installed archive on a machine of each |
