# Decision stories

[Explore the decision stories](https://exograph.ai/scenarios/) or open
[index.html](index.html) offline.

Can a colleague open a shared decision in a clean browser, check the evidence
and try Exograph without the sender’s session? At `9cce70ad2` all three browser
journeys failed with a missing page (404).

## Routes for the site

Serve `site/` as static files, including the shared style sheet, icon and
[the replay files](../demo/). Link to `scenarios/` for the library or use a link
below relative to the site root. No build, router or rewrite rules are needed.

| Link | What to look for | Public fixture |
| --- | --- | --- |
| `scenarios/#launch-reversal` | Alice changes Thursday to Friday. Scout’s reason is unconfirmed. | [Handoff](../../demo/memory/replay-v1.json) via [the browser demo](../demo/replay.js) |
| `scenarios/#disputed-inference` | The bot’s February date conflicts with its June citation. | [Larkspur](../../demo/scenario/larkspur.json), steps s12 and s18 |
| `scenarios/#stale-decision` | A code change prompts review. Theo’s correction replaces Mara’s policy. | [Webhook retries](../../demo/decision/README.md), pinned and doubled |

The fragment selects an exact ID in [the registry](registry.js). An empty
fragment starts the launch story. Unknown IDs show the library with no story.
The page uses only the bundled samples. Each link starts at step one and
**Try the handoff** opens the
[simulated replay](https://exograph.ai/demo/). No data is saved or uploaded.

**Copy link** works on HTTP and HTTPS, with a selectable link if clipboard
access is unavailable. It leaves out query parameters and replay progress.
Opening a local file hides sharing to keep paths off the clipboard.

## Check the stories

From the repository root with Node 22.12 or later, run the fixture checks.
For the browser checks use the existing [Playwright setup](../../ui/e2e/README.md).

```sh
node --test site/scenarios/registry.test.mjs site/demo/replay.test.mjs
node --test site/scenarios/browser.test.mjs site/demo/browser.test.mjs
```

The browser tests serve the files under a project prefix in offline Chromium.
They copy each link on desktop, open it in a fresh phone-sized context, replay
all three steps and follow the link into the demo.
