# The project website

The homepage asks how people, deterministic software and AI agents can learn
from one another. Exograph today provides shared memory for people and agents,
locally or in a self-hosted preview.
Its fictional release example distinguishes a passing test from a person's approval.
The three perspectives are readable in sequence without JavaScript. With JavaScript,
`copy.js` adds the participant controls and command copying. There is no build step and no dependency. Nothing here is deployed yet. Until it is,
the repository's README tells visitors to open `site/demo/index.html` and
`site/scenarios/index.html` from a copy of the repository.

## Preview

```sh
python3 -m http.server 8000 --bind 127.0.0.1 --directory site
```

Then open <http://127.0.0.1:8000/>.

## Routes

| Route | What it is |
|---|---|
| `/` | The landing page: `#install`, `#benchmarks`, `#mission`, `#agents`, `#data` and `#limits` are its deep links |
| `/demo/` | The browser demo, a page of its own in `demo/` with its own owner (issue 366) |
| `/scenarios/` | The decision stories, a page of its own in `scenarios/` with its own owner (issue 422); the landing page links to it from its navigation, its opening screen, "See a decision traced" and its footer |

## Layout

The pages share `style.css`. A page's header is a `header` around a `.band.top`, which holds
the `.name` link and either a `.button` or a `nav`. The links of that `nav` stand beside the
name. Two short ones fit there on a 390 px phone too. Five or six move to a row below the name
at 860 px and stand three to a row at 640 px. Avoid seven, which leaves one alone on a phone,
and check how three or four wrap. A `nav` elsewhere on a page keeps its own layout.

Link to a page from the homepage once it is in `site/`. When a better evidence page than
the decision stories is there, change the link in the navigation and the second button
together, and the `evidence` constant in the layout tests with them.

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
text or box is cut off at the sides, that the tables need no sideways scrolling, and that
each section opens at its heading.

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
- the repository's README offers the demo and the decision stories as they can be
  reached: as `site/demo/index.html` and `site/scenarios/index.html` in a copy of the
  repository while nothing is deployed, and at the site's address after, in its opening
  lines or in a section they link to;
- the links of that README, `docs/GUIDE.md` and `demo/README.md` to sections and files
  lead somewhere, and none goes to the site's address before it is deployed.

## Changing it

- **The address.** `https://bigthonk.github.io/exograph/` is assumed, not decided: link
  previews and the canonical link need a full address. If the site goes elsewhere, change
  it in `index.html` and in `BASE` in `rattle/rust/crates/exograph/tests/site.rs`
  and `tests/site.rs` while the original is still present.
- **Deploying it.** Whether and where the site is served is the owner's decision. When it
  is served, take the two sentences about nothing being deployed out of the first
  paragraph above. In the repository's README, point "Try a handoff without installing"
  at the hosted `demo/` and its sentence about the decision stories at the hosted
  `scenarios/`, drop "not hosted anywhere yet", and drop "either" from the
  Larkspur section, which stays a demo for the reader's own machine.
  The site test fails until the README is done. It does not check what
  `docs/GUIDE.md` and `demo/README.md` say about the page, so change those by hand; it
  does follow their link to that section of the README, and fails if the section is gone.
- **The social card.** `social/card.svg` is the source. After an edit, render it with
  Chrome (its text uses Inter when installed, else the system's font):
  `chrome --headless --hide-scrollbars --window-size=1200,630 --screenshot=site/social/card.png "file://$PWD/site/social/card.svg"`
- **The headline** has not been tested with readers. Keep the example fictional and distinguish
  it from the recorded launch demo. Never imply automatic access to private conversations.
