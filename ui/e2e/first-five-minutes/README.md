# The first five minutes

These journeys follow the published quickstart ([`site/start/`](../../../site/start/index.html))
in a clean temporary profile, and then the Atlas of a memory with nothing in it, up to its
first note (issue 766), also when it was made with a repository (issue 809).

The server, its files, its live stream and the browser are real. **No model runs and no
person takes part.** Claude Code's command line is a stand-in that keeps the registration
`exograph init` makes. The tool calls an assistant would make are made by the journey over
stdio, with fixed invented statements, and are labelled `simulated client` in the record.
No account, installer or outside service is used. The one change to the page's commands is
`--port 0` for `exograph ui`, since other journeys run at the same time.

## Run it

From the repository root, on the portable Rust build:

```sh
(cd ui && npm ci && npx playwright install chromium-headless-shell && npm run build)
CARGO_PROFILE_DEV_OPT_LEVEL=1 cargo build --locked \
    --manifest-path Cargo.toml --package exograph --bin exograph \
    --features ui --target-dir target/portable
cd ui
EXOGRAPH_BIN="$PWD/../target/portable/debug/exograph" E2E_STRICT=1 \
    npx playwright test -c e2e/playwright.config.ts first-five-minutes
```

`ui/scripts/check-web.sh`, which CI runs, includes them. Each run attaches `splits.json` to
its tests in the report: the time of every step, who did it, the platform, the revision, the
version, the mode and the window. The Atlas journeys also leave `steps.png` and
`first-note.png`. The traces and the report hold sign-in links ([`../README.md`](../README.md)).

## What each journey shows

| Journey                                                       | Shows                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| ------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| the published quickstart, from an empty root                  | The page's commands are run as printed. The client is started from what they registered. The v0.2.0 build history is recorded, the PR #1555 update supersedes it, and both lines are read back. A new process given neither the answer nor the note path finds the note by searching and cites both lines, 12 and 13, with whom they are from. The Atlas then finds the one note, without a welcome or first steps. `local` alone, as the page uses `exograph ui` |
| the Atlas of a new memory, on a desktop and a phone           | By keyboard: the welcome page, **Open Atlas**, the steps, **Check again**. A note is saved and the panel goes `empty`, `first-write`, gone, with no reload. The focus goes to the heading. On the desktop the note is selected, and the correction shows beside the map. On the phone the map stays uncovered until the note is chosen. Opened again, it is a memory like any other                                                                               |
| a first note that is on the map before its live event         | The write's event is held back, and the map has the note first, by **Check again** if need be. The panel goes at once, with no `first-write` in between. The page says that the first note is there, and names and selects it when the event comes                                                                                                                                                                                                                |
| a look at the map while **Check again** lists the vaults      | The listing the check asked for is held while the page reads the map once more. That reading leaves the vault to it. The agent starts once both are over, and the panel goes `empty`, `first-write`, gone                                                                                                                                                                                                                                                         |
| the first steps in windows of many sizes                      | From 1920×950 to 1280×650, a tablet and phones down to 360×640, with nothing scrolled: the first step's heading, **Copy prompt** and the prompt are in sight, with nothing over them, and what follows fades out at the lower edge. Copying says so in sight. No keyboard stop is left under that edge                                                                                                                                                            |
| a new memory made with a repository, on a desktop and a phone | The root is made with `exograph init --repo`. Its Atlas opens on the steps, with the prompt, the sample and, in `local`, the way to Setup. On the desktop the whole map is beside them, with the repository drawn. The repository's code opens from the list, and the way back leads to the steps as they were left. The first note then ends them as above                                                                                                       |
| a memory that has notes, on a desktop and a phone             | The panel never appears on its Atlas, on a past date or in a search that finds nothing. With every note filtered out it says so and offers to clear the filters, never to save a note. The vault files stay as they were                                                                                                                                                                                                                                          |

## Measured

One run on 2026-12-25, on Linux x64 (kernel 7.0.0, Ubuntu 24.04), at revision `5608340bd`,
`exograph 0.1.0` built as above, with the other journeys running beside it. Milliseconds,
`local` / `hosted`. On the map means that the note's title was painted there.

| Step                                    | Done by          |      Time |
| --------------------------------------- | ---------------- | --------: |
| Quickstart: connect                     | guide commands   |        87 |
| Quickstart: record                      | simulated client |        84 |
| Quickstart: correct                     | simulated client |        14 |
| Quickstart: restart and cited recall    | simulated client |        67 |
| Quickstart: start the UI, find the note | browser          |       335 |
| Desktop: from the link to the steps     | browser          | 602 / 643 |
| Desktop: record, until it is on the map | simulated client | 330 / 338 |
| Phone: from the link to the steps       | browser          | 607 / 601 |
| Phone: record, until it is on the map   | simulated client | 325 / 820 |

These are the program's times. They leave out the build, reading, typing, approving tool
requests and every answer of a model. Whether a person gets through in five minutes has
**not been measured**. The facilitator script in
[`site/start/README.md`](../../../site/start/README.md) is for that.

## Where a user needs help

Nobody was watched. These are the points where the run needed something that the page or the
panel does not give, for a facilitator to look out for:

- **The model's part.** The page expects two tool calls for each message, and the correction
  has to name the line it replaces. The journey makes those calls itself. Whether an
  assistant does so from the prompt alone is not shown.
- **From the welcome page to the steps.** The prompt for a first note is behind **Open
  Atlas**. **Connect a client** explains the connection and does not lead to it.
- **The keyboard's way to the steps.** On the desktop it takes 22 Tab presses from the
  heading to the panel, through the side panel, and 5 on the phone. On the way, Tab chooses the first vault of the tree, as it always has.
- **A phone on its side** (844×390) shows the title and the first step's heading. The prompt
  has to be scrolled to.
- **The sign-in link** has to be copied whole from the terminal, and the server left running.
