# Try a memory handoff

Open the [simulated replay](https://exograph.ai/demo/) in a browser, or open
[index.html](index.html) offline. Keep the `demo/` folder inside `site/` with
the [landing page](../index.html), `style.css`, `favicon.svg` and `copy.js`.
No server or build is required.

**Can someone recover a corrected date, its author and an unconfirmed
reason in a new session without installing anything?** At `58a25c57b`
the browser test failed at both sizes because the page was missing.

1. Move the launch to Friday. Switch from Scout to Relay.
2. Check that Relay sees Friday and credits Alice. Scout's guess about
   the accessibility review is still unconfirmed.
3. Inspect evidence. The correction points back to Thursday. Scout cites
   a checklist that only says the review is pending. Compare before and
   after, then follow **Install Exograph** or reset the replay.

The two clients are simulated. The page shows the [public sample](../../demo/memory/replay-v1.json)
and its no-correction control, with the [same event IDs](../../eval/memory.md).
It keeps the selection in memory and never opens a root or calls a model.
Select **Exograph** in the header to return to the landing page at any
time. **Install Exograph** opens the install section on that page.

## Check it

From the repository root, use Node and the existing [UI browser test
setup](../../ui/e2e/README.md) for the browser test. The fixture check
only needs Node.

```sh
node --test site/demo/replay.test.mjs
node --test site/demo/browser.test.mjs
```

The browser test opens the file offline in Chromium at phone and desktop
sizes in both colour schemes. It checks the links between the two pages
and also switches readers before correcting the date.

A classic script makes the fixture readable from a local file without
fetching JSON. To refresh it after a fixture change, run the following
from the repository root and rerun both tests.

```sh
(printf 'const replay = ' && cat demo/memory/replay-v1.json) > site/demo/replay.js
```
