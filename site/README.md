# The project website

The [Exograph homepage](https://exograph.ai/) leads to a fictional Atlas
handoff. It shows how supported assistants share explicitly recorded notes.
People can install the software locally or try a self-hosted preview.
Its fictional release example distinguishes a passing test from a person's approval.
The three perspectives are readable in sequence without JavaScript. With JavaScript,
`copy.js` adds the participant controls and command copying. The site is static
and needs no build step.

## Preview

```sh
python3 -m http.server 8000 --bind 127.0.0.1 --directory site
```

Then open <http://127.0.0.1:8000/>.

## Routes

| Route | What it is |
|---|---|
| `/` | The landing page: `#install`, `#benchmarks`, `#mission`, `#agents`, `#data` and `#limits` are its deep links |
| [Atlas](https://exograph.ai/atlas/) | Explore the fictional Kestrel graph, or read the handoff without JavaScript. |
| [Quickstart](https://exograph.ai/start/) | Record, correct and retrieve a note with one assistant. |
| [Early access](https://exograph.ai/early-access/) | Read about proposed managed hosting. Submissions are disabled. |
| [Simulated replay](https://exograph.ai/demo/) | Switch assistants and check a correction in a public sample. The separate [Larkspur demo](../demo/README.md#larkspur-one-week) runs locally. |
| [Decision stories](https://exograph.ai/scenarios/) | Trace three decisions and check their sources. |
| [Building Exograph with Exograph](https://exograph.ai/experience/) | Trace one real mistake from the claim to the correction. |
| [The mission](https://exograph.ai/mission/) | Why the connections between people, software and agents matter. |
| [Why Rust and Rattle](https://exograph.ai/engineering/) | How the builds differ, and what the proofs do and don't cover. |
| [Guide for AI agents](https://exograph.ai/agents/) | Recover a decision, and leave an update that can be checked. |

## Layout

The pages share `style.css`. A page's header is a `header` around a `.band.top`, which holds
the `.name` link and either one more link or button, or a `nav`. The links of that `nav`
stand beside the name. Two short ones fit there on a 390 px phone too. Five or six move to a
row below the name at 860 px and stand three to a row at 640 px. Avoid seven, which leaves one
alone on a phone, and check how three or four wrap. A `nav` elsewhere on a page keeps its own
layout.

The opening buttons lead to Atlas and early access. The local install, quickstart
and real story in `experience/` are also on the first screen. The three sample
stories are in the navigation. Atlas links to the original replay at `/demo/`.

With Node and the [UI's browser test setup](../ui/e2e/README.md), run the layout tests from
the repository root:

```sh
node --test site/layout-tests/*.test.mjs
```

They open the homepage offline in Chromium at 390 × 844 and 1280 × 800. In light and dark
modes they check that the opening screen has every next step on it, that keyboard focus in
the navigation and on the opening screen stays in sight with a ring of at least 3 to 1
contrast, and that axe finds no accessibility fault.
In light mode they check that the navigation keeps its rows from 320 to 1440 px wide, that no
text or box of any page is cut off at the sides, that the tables need no sideways scrolling,
and that each section opens at its heading.

## Check the launch locally

With Node 24 and Python 3, run from the repository root after committing.
The [Pages export](../docs/launch/pages.md) and hero tests read `HEAD`.

```sh
(cd ui && npm ci && npx playwright install chromium-headless-shell)
out=$(mktemp -d)
python3 scripts/pages/pages.py export HEAD "$out"
python3 scripts/pages/pages.py check "$out"
node scripts/discovery/discovery.mjs check "$out"
tests/public-site/check --local "$out"
SITE_DIR="$out" SITE_URL="file://$out/index.html" node --test site/layout-tests/*.test.mjs site/evidence-tests/*.test.mjs site/design/tests/*.test.mjs
node --test site/launch-hero/*.test.mjs site/atlas/*.test.mjs site/start/*.test.mjs site/early-access/*.test.mjs
```

The design tests load public assets from the export and the unpublished specimen from source.
For the portable binary check, follow the [quickstart test](start/README.md#reproduce-the-checks).
A merge to main publishes the site. Before merging, [capture the Atlas assets](atlas/README.md#check-from-the-repository-root)
and complete the [privacy check](../scripts/launch-privacy/README.md) with a private word list
and human review of the screenshots, icon and [still](launch-hero/README.md).
Keep video out until approved. Before collecting
any requests, the owner must [approve the destination and test deletion](early-access/README.md#before-it-opens).

## Checks

From `rattle/rust`, run `cargo test --locked -p exograph --test site` to check
the page without a network or a browser. The tests verify that

- the lines it prints are the ones the program writes for the demo's story
  (`demo/memory/replay-v1.json`), with Claude Code in place of Scout, Cursor in place of
  Relay and no full stops; the second client finds what the page says it finds;
- the clients and commands it offers exist;
- the prompt it gives after `exograph init` is the README's first prompt, which names
  Exograph;
- every link to a section, a file here or a file in the repository leads somewhere, and
  the homepage links to `scenarios/index.html` and leaves the standalone demo unlisted;
- its policy lets it load only its own files and connect to nothing, so it cannot reach an
  Exograph on the visitor's machine;
- its text has WCAG 2.2 AA contrast in both themes, and the first visit is at most 40 KiB;
- the repository's README opens with links to the site, the stories, the simulated
  replay and the self-hosted quickstart, and keeps the offline paths available.
- the guides link to the replay by name, and links to files and sections resolve.

## Changing it

- **The address.** Keep the canonical link, social previews and structured data in
  `index.html` in sync with `BASE` in `rattle/rust/crates/exograph/tests/site.rs`
  and `tests/site.rs`. If the site moves, update the links in the guides too.
- **How it looks.** [`design/README.md`](design/README.md) has the sizes, spaces, colours and
  patterns that the pages share, and how to use one in a page's own CSS.
- **The social card.** `social/card.svg` is the source. After an edit, render it with
  Chrome (its text uses Inter when installed, else the system's font):
  `chrome --headless --hide-scrollbars --window-size=1200,630 --screenshot=site/social/card.png "file://$PWD/site/social/card.svg"`
- **The headline** has not been tested with readers. Keep the example fictional and distinguish
  it from the recorded launch demo. Never imply automatic access to private conversations.
