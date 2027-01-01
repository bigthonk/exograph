# The project website

The [Exograph homepage](https://exograph.ai/) introduces collective intelligence through
the relationship between evidence and agreement. The Pages export adds Umami Cloud to
the public website only. Local previews, automated browsers, Do Not Track and Global
Privacy Control visits skip the tracker. The application has no website analytics.

Page views use canonical paths and referring origins. Only launch campaign tags
(linkedin or instagram, social, launch) are retained. Film starts and finishes,
Atlas interactions, install clicks, successful install command copies and GitHub
clicks count once each per page load. A copy does not prove an installation.
Keep article links and demo actions usable without JavaScript.

## Preview

```sh
python3 -m http.server 8000 --bind 127.0.0.1 --directory site
```

Then open <http://127.0.0.1:8000/>.

## Routes

| Route | What it is |
|---|---|
| `/` | The landing page: `#install`, `#benchmarks`, `#mission`, `#agents`, `#data` and `#limits` are its deep links |
| [Atlas](https://exograph.ai/atlas/) | Trace Exograph’s development through public merges and shared files. |
| [Quickstart](https://exograph.ai/start/) | Record, correct and retrieve a note with one assistant. |
| [Simulated replay](https://exograph.ai/demo/) | Switch assistants and check a correction in a public sample. |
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

The opening buttons lead to Atlas and the mission. The homepage links to the
quickstart and install steps. The essay explains the motivation for keeping provenance.

With Node and the [UI's browser test setup](../ui/e2e/README.md), run the layout tests from
the repository root:

```sh
node --test site/layout-tests/*.test.mjs
```

They open the homepage offline in Chromium at 390 × 844 and 1280 × 800. In light and dark
modes they check that all four links below the lead fit on the opening screen with 60 px
to spare for wider fonts. They repeat that check at 360 × 740, 1280 × 720 and 1366 × 768.
At the first two sizes they also check that keyboard focus in the navigation and on the
opening screen stays in sight with a ring of at least 3 to 1 contrast, and that axe finds
no accessibility fault.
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
node --test site/launch-hero/*.test.mjs site/atlas/*.test.mjs site/start/*.test.mjs
```

The design tests load public assets from the export and the unpublished specimen from source.
For the portable binary check, follow the [quickstart test](start/README.md#reproduce-the-checks).
A merge to main publishes the site. Before merging, [check the Atlas assets](atlas/README.md#check-from-the-repository-root)
and complete the [privacy check](../scripts/launch-privacy/README.md) with a private word list
and human review of the screenshots, icon and [homepage](launch-hero/README.md).
Review the film and the public history snapshot when either changes.

## Checks

From `.`, run `cargo test --locked -p exograph --test site` to check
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
- its text has WCAG 2.2 AA contrast in both themes, and the first visit is at most 280 KiB excluding the on-demand film;
- the repository's README opens with links to the site, the stories, the simulated
  replay and the self-hosted quickstart, and keeps the offline paths available.
- the guides link to the replay by name, and links to files and sections resolve.

## Changing it

- **The address.** Keep the canonical link, social previews and structured data in
  `index.html` in sync with `BASE` in `crates/exograph/tests/site.rs`
  and `tests/site.rs`. If the site moves, update the links in the guides too.
- **How it looks.** [`design/README.md`](design/README.md) has the sizes, spaces, colours and
  patterns that the pages share, and how to use one in a page's own CSS.
- **The social card.** With the UI browser dependencies installed, run
  `node site/social/tests/render.mjs` from the repository root. It renders the
  homepage graph at 1200 × 630, updates the original `social/card.png` for old
  links and writes a new filename based on the image contents. Review the PNG
  and commit it with the updated Open Graph and Twitter tags.
- **The headline** has not been tested with readers. Keep the example fictional and distinguish
  it from the recorded launch demo. Never imply automatic access to private conversations.
