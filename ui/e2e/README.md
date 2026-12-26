# End-to-end journeys

A real browser (Playwright's headless Chromium) against the real `exograph` binary,
built with the UI embedded, on loopback. Nothing is mocked: every journey starts
`exograph ui` or `exograph serve --http --ui` (and, where it needs one, an agent's
`exograph serve` over stdio) on a fixture root, and reads what a write left on disk from the vault files.
`docs/ui/ACCEPTANCE.md` maps each acceptance criterion of issue 34 to these journeys
and to the Rust and unit tests.

## Run it

```sh
cd ui
npm ci
npx playwright install chromium-headless-shell   # once per machine; not in the repository
npm run e2e                                      # builds ui/dist, then the binary, then runs every journey
npm run e2e -- live.e2e.ts                       # one file
npm run e2e -- -g "frame"                        # by title
npm run e2e -- --project=hosted                  # one mode; without it, both
```

Journeys run in two modes, as two Playwright projects: `local` (`exograph ui`, a
server for each person) and `hosted` (`exograph serve --http --ui`, one server where each
person is signed in with their own credential). `startUi` and the `world` fixture serve
the UI in the mode of the project that runs. The journeys that connect a local root on the
Setup page run in `local` alone: hosted, that page only says whom to ask. The journey of a
shared Atlas reference, which two people open at one address, runs in `hosted` alone, and so do
those of an agent's write that reaches views already open ([`hosted-memory/`](hosted-memory/README.md)).
The published quickstart ([`first-five-minutes/`](first-five-minutes/README.md)) runs in `local` alone.

To check an installed binary for a release, use `npm run parity` (`docs/ui/PARITY.md`): it
also checks which commit the binary is built from, and reports what is missing. A new
journey needs its line in `parity.json`.

`npm run e2e` runs `npm run build`, then `cargo build --locked --features ui --bin
exograph` (in `CARGO_TARGET_DIR` when set), then the journeys. Set `EXOGRAPH_BIN` to test a
binary built elsewhere; `mode.setup.ts` refuses a binary that lacks the UI, which a plain `cargo
build` or `cargo test` in the same target directory produces, or a file of the build in `ui/dist`.

For the portable Rust build, run `ui/scripts/check-web.sh` from the repository root
after installing the dependencies above. It runs the UI checks and the tests in `site/`,
builds the portable binary for the host, then runs these journeys with
`E2E_STRICT=1`. A skipped journey fails the check. `ui/scripts/check-web.sh journeys` leaves
out the other checks and passes its arguments (not `--reporter`) to Playwright. CI gives each mode two runners
that way, with `--shard`; when they come near the job's time limit, add a shard in
`.github/workflows/web.yml`. See
[CONTRIBUTING.md](../../CONTRIBUTING.md) for the full command sequence.

The report, traces and screenshots of failures go to `target/ui-e2e/` at the
repository root (`results.json`, `report/`, `artifacts/`). Timings and measurements
(frame times, live latency, bytes sent) are annotations on each test in the report.
The traces, the HTML report and the terminal output of a failure (a failing step may
print the URL it opened) hold the sign-in links of the servers a run started, tokens
included. They are good only on loopback and only while that run lasts, but share the
annotations or a summary of a run, never its traces, report or raw failure output.

| Variable           | Does                                                                               |
| ------------------ | ---------------------------------------------------------------------------------- |
| `EXOGRAPH_BIN`     | The binary to test, instead of building one                                        |
| `E2E_WORKERS`      | Parallel workers, each with its own root and servers (default 2)                   |
| `E2E_STRICT=1`     | A journey whose feature is not on this build fails instead of being marked `fixme` |
| `E2E_OUT`          | Where the results, report and artifacts go (default `target/ui-e2e`)               |
| `E2E_FRAME_P95_MS` | The p95 frame budget for atlas pan and zoom (default 16.7, design spec 12)         |

## Layout

| Path                  | Holds                                                                                       |
| --------------------- | ------------------------------------------------------------------------------------------- |
| `support/vaults.ts`   | The fixture vault set: two people, two agents, five vaults, one of 1,200 notes              |
| `support/exograph.ts` | Starting the binary: `ui`, `serve` over stdio and HTTP, `call`, `sync`, `credential issue`  |
| `support/test.ts`     | The suite's `test`: a root and alice's and bob's servers per worker, page-error checks, axe |
| `support/features.ts` | Probes for pieces another stream is still building; see below                               |
| `support/disk.ts`     | Reading a write from the vault files: its line, its author record, its write log entry      |
| `*.e2e.ts`            | The journeys, one file per area                                                             |
| `hosted-memory/`      | An agent's write over HTTP reaching views already open, with its own guide                  |
| `first-five-minutes/` | The published quickstart in a clean profile, and the first note on the Atlas, timed         |
| `graph-growth/`       | Public captures for the [overnight release check](../../docs/ui/graph-growth.md)            |
| `mode.setup.ts`       | Before the journeys of a mode: the binary serves the UI in it, every file as built          |
| `parity.json`         | Every journey, the areas it covers, and what each target is known to lack                   |

## Journeys that wait for another stream

A journey that needs a route or a view that is not on this build yet asks the running
server or page first (`support/features.ts`). When the piece is missing, the journey is
marked `fixme` with the owning stream and the reason, and the run lists it as skipped.
It runs by itself on the first build that has the piece, so nothing needs to be switched
on by hand. `E2E_STRICT=1` makes each such gap a failure.

The same goes for accessibility: an axe violation that has been routed to the stream that
owns the view is listed in `support/test.ts` (`KNOWN`) with its owner and reported on
every run; any other violation fails.

`expectAccessible` scans once everything on the page that moves and ends has ended, because
the colours of a fade fail by chance. Endless animations do not hold it up. After ten seconds
it fails and names what still moves. A fade that a script draws frame by frame is unknown to
the browser: add it to `moving` in `support/test.ts`.
