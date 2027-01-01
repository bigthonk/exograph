# A first handoff

Serve [the site](../README.md#preview) and open `/start/`, or open
[index.html](index.html) directly. No JavaScript or build is needed.

## Reproduce the checks

From the repository root with Git, Node 24, npm and the pinned Rust toolchain,
use the UI’s locked browser dependencies and the portable rewrite.

```sh
(cd ui && npm ci && npx playwright install chromium-headless-shell && npm run build)
CARGO_PROFILE_DEV_OPT_LEVEL=1 cargo build --locked --manifest-path Cargo.toml -p exograph --bin exograph --features ui
export EXOGRAPH_BIN="$PWD/target/debug/exograph"
node --test site/start/browser.test.mjs site/start/tests/handoff.test.mjs
```

The browser test runs in the existing web gate. It opens the direct URL offline,
tabs through the guide, opens disclosures with Enter and checks focus, overflow
and axe at 320 and 1280 pixels in light mode and 390 in dark mode. To check by
hand, try the skip link, expand the candidate steps and tab back with Shift+Tab.
On a phone, check that long commands wrap and can be selected in full.

Run the handoff test manually with the UI binary. It is outside the CI glob.
Local stand-ins capture Claude Code and Codex registration on the same root
under a symlinked temporary directory. Separate `exograph call` processes
save the two statements, search
and read as both clients, then check again after sync. Chromium opens the real
local Atlas and searches for `builds`. The temporary root contains only the sample
build history. The checks never run the public installer, connect an assistant account
or call a model. Keep the UI sign-in link private.

## Five-minute facilitator script

These are target splits for a walkthrough, **not measured user times**. Prepare
the UI candidate and a clean Claude Code setup beforehand. Record the build
commit with `git rev-parse HEAD` in the checkout. Start the participant in a
separate empty folder with `exo` set to the candidate’s absolute path.
Time installation or compilation separately. Use the sample only. No screen recording, account
details or transcripts are needed.

| Target | Say or check |
| --- | --- |
| 0:00–1:00 | “Connect the sample.” Start the clock. Check registration, root, restart and `/mcp`. |
| 1:00–2:00 | “Give Claude the first message.” Look for a write and a read of the v0.2.0 build history. |
| 2:00–3:00 | “Bring the note up to date.” Check that the PR #1555 entry links back to the original. |
| 3:00–4:00 | “Start fresh. Ask only the question. What changed at the root?” Check both citations and confirm the download already used portable Rust. |
| 4:00–5:00 | “Show me the note in Atlas.” Stop the clock on the single `builds` result. |

Record elapsed seconds at each checkpoint, including retries. At five minutes
mark any unfinished steps, continue and record the actual finish or where it
stopped. For public 0.1.0 alone stop after recall and mark Atlas unavailable.
Leave switching clients outside the clock. Finish with the cleanup section.

## Measured locally

One automated run of the previous example on Linux on 2026-12-25 with the portable UI build at
`c2983713e` (Cargo dev profile with `CARGO_PROFILE_DEV_OPT_LEVEL=1`)
took **199 ms** from init through both fresh readers and **570 ms**
from sync through the Atlas result, including browser launch. The test prints
both intervals on each run. These numbers exclude downloads, builds, humans
and model responses. No timed participant run was conducted.
