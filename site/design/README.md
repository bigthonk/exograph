# The website's design

The pages are black, white and grey, in light and dark, and share a small set of steps for
type, space and edges. The steps are custom properties at the top of
[`style.css`](../style.css). A page loads that file, then its own CSS file for what only it
needs. No fonts are downloaded and nothing is built.

[`tests/specimen.html`](tests/specimen.html) shows every step and pattern. It opens from a copy
on disk. Nothing in this folder is published.

## Type

| Step | Value | Line height | Weight | Tracking | For |
|---|---|---|---|---|---|
| `--text-display` | `clamp(3rem, 5.45vw, 4.55rem)` | 1.035 | 620 | -.055em | The `h1` of a wide page |
| `--text-title` | `clamp(2.3rem, 6vw, 3.6rem)` | 1.035 | 620 | -.055em | The `h1` of a reading page |
| `--text-section` | `clamp(1.9rem, 4vw, 2.9rem)` | 1.08 | 620 | -.055em | The `h2` of a wide page |
| `--text-heading` | `clamp(1.7rem, 3.6vw, 2.3rem)` | 1.08 | 620 | -.055em | The `h2` of a reading page |
| `--text-subheading` | `1.35rem` | 1.08 | 700 | -.02em | `h3` |
| `--text-lead` | `1.15rem` | 1.55 | 400 | none | `.lead`, under a heading |
| `--text-body` | `1.0625rem` | 1.55 | 400 | none | Everything else (17 px) |
| `--text-caption` | `.94rem` | 1.55 | 400 | none | `.small`, in `--muted` |
| `--text-code` | `.94rem` | 1.8 | 400 | none | `pre`, in `--mono` |

Elements and classes in the last column already have their step, line height, weight and
tracking. A reading page sets `font-size` on its `h1` and `h2` and nothing more. `--mono` is the
typeface of code. Code in a sentence is `.885em`, so it follows the sentence, and in body text
it has the size of a block. `h1 em` is the italic serif accent: use it once, for a few words.

Sizes are in `rem`, so that a reader's own text size counts. Headings have a `vw` part and
grow less than the text around them. An `h1` without a size of its own leaves the scale on
narrow screens: it is `8vw` from 540 to 860 px wide, which does not grow with the reader's text
size, and `clamp(2.4rem, 10.6vw, 4rem)` below that. Those are layout rules, further down in
`style.css`. The notes under the first buttons and the captions for the release example
and shared note are `.86rem`. The Atlas still uses the regular `.94rem` caption.

## Space, widths and edges

| Step | Value | For |
|---|---|---|
| `--space-1` | `.5rem` | Between parts of one thing |
| `--space-2` | `.75rem` | Table cells, list items |
| `--space-3` | `1rem` | Between paragraphs |
| `--space-4` | `1.5rem` | Inside a card, above a list |
| `--space-5` | `2rem` | Between blocks |
| `--space-6` | `3rem` | Between groups |
| `--width-page` | `900px` | `.band` on a reading page. A plain `.band` is 1280 px |
| `--measure` | `66ch` | The longest line of text |
| `--radius-small` | `5px` | A tag or a mark |
| `--radius` | `10px` | A code block |
| `--radius-large` | `14px` | A card or a quotation |
| `--rule` | `1px solid var(--line)` | Every thin line |
| `--ring` | `3px solid` | The focus ring, with a colour after it |

## Colours

The names are older than this page and stay as they are. Always take a pair together. The
tests hold each pair to 4.5:1 in both themes.

| Role | Ground | Text on it |
|---|---|---|
| Page | `--bg` | `--ink`, `--muted` for captions, `--link` |
| Code block | `--code` | `--ink` |
| Raised card | `--sheet` | `--ink` |
| Button | `--action` | `--on-action` |
| Dark field, in both themes (`.field`) | `--field` | `--on-field`, `--thread` for links |
| Light field, in both themes (`.sun`) | `--thread` | `--on-thread` |
| White card, in both themes | `--paper` | `--on-paper`, `--paper-muted` |
| Command block on a light field | `--on-thread` | `--paper` |

`--line` is for thin lines only. `--stated` and `--guess` belong to the homepage's tags. The
focus ring is `--link`. On a ground that keeps its colour in both themes, set `outline-color`
to the text colour of that ground.

## Patterns

Each is in the specimen, with its CSS in `style.css` unless the table says otherwise.

| Pattern | Markup | Focus, wrapping and no JavaScript |
|---|---|---|
| Navigation | `header > .band.top` with `.name` and `nav` | The links of the `nav` are at least 42 px high and wrap as whole links |
| Link, button | `a`, `.button`, `.button.quiet` | The ring stands 3 px outside. Long names wrap |
| Command | `pre > code`, one command each | See below |
| Table | `caption`, `th scope`, and a rule under each row (`#lists` in `specimen.css`) | Words wrap, numbers do not |
| Resource list | `ul.resources` (`specimen.css`): a link, then one sentence | The link takes its own line |

**Commands.** All commands on a page have one size, `exograph init` and those in a table too. A
long one wraps inside its block. [`copy.js`](../copy.js) adds the Copy button on the homepage.
Do not write a second one. It puts a row `p.copy` with the button after the `pre`, and says
"Copied" or "Select the text to copy it" in that row for four seconds. The rules for `.copy` in `style.css` join the row to its block.
Without JavaScript there is no row, and the block stands alone with all its corners.

## Using a step

In a page's own CSS, write the step with its present value as a fallback:

```css
h1 {
  font-size: var(--text-title, clamp(2.3rem, 6vw, 3.6rem));
}
```

The page then looks right on a branch that does not have the steps yet, and for a visitor whose
browser still holds the `style.css` from before a change. The tests fail when a fallback is
missing or differs from the step, so a new value for a step goes into the fallbacks too.

**Use another value** only when the step would make that content worse to read, and say why in
a comment beside it. The guide for AI agents prints long recorded output at `.84rem`, so
that its lines break less often. "It looks better on this page" is a reason to discuss the step.

## What the pages had, and the step for it

| Page | Before | Step |
|---|---|---|
| All | `17px` text, `0.94rem` captions, `66ch` | `--text-body`, `--text-caption`, `--measure`: the same size |
| All | `0.92em` in `pre` and in text (15.6 px) | `--text-code` in `pre`, `.885em` in text (15 px) |
| All | `4px` corners on a `mark` | `--radius-small` |
| Homepage | `h1`, `h2`, `h3`, `.lead` | `--text-display`, `--text-section`, `--text-subheading`, `--text-lead`: the same size |
| Homepage | `exograph init` at `1.5rem`, and Copy under each command | `--text-code`, and Copy inside the block |
| Agents | `h1`, `h2`, `900px`, `14px` and `10px` corners | `--text-title`, `--text-heading`, `--width-page`, `--radius-large`, `--radius`: the same size |
| Agents | `0.8rem` above a list item, `20px` and `16px` in a quotation | `--space-2`, `--space-4`, `--space-3` |
| Engineering | `1rem`, `2rem` | `--space-3`, `--space-5`: the same size |
| Engineering | `.6rem` in table cells | `--space-2` |
| Mission | `h2` at `clamp(1.65rem, 3vw, 2.25rem)` | `--text-heading`, when the page next changes |
| Stories, replay | `960px`, `1024px`, sizes in `px` | Not changed: both lay out an application, not text |

## Who uses what

The tests compare this list with the files.

| File | Shared declarations |
|---|---|
| `agents/agents.css` | `--measure` `--radius` `--radius-large` `--rule` `--space-2` `--space-3` `--space-4` `--text-heading` `--text-title` `--width-page` |
| `atlas/atlas.css` | `--mono` `--space-4` `--text-heading` `--text-title` |
| `early-access/early-access.css` | `--measure` `--radius-large` `--radius-small` `--rule` `--space-1` `--space-2` `--space-3` `--space-4` `--space-5` `--text-heading` `--text-title` `--width-page` |
| `engineering/engineering.css` | `--rule` `--space-2` `--space-3` `--space-5` |
| `start/start.css` | `--mono` `--radius` `--rule` `--space-1` `--space-2` `--space-3` `--space-4` `--space-5` `--space-6` `--text-heading` `--text-lead` `--text-title` `--width-page` |

## Checks

With the [browser test setup](../../ui/e2e/README.md) of `ui/`, from the repository root:

```sh
node --test site/design/tests/*.test.mjs
```

They open the specimen, the guide for agents and the engineering essay offline in Chromium, in
both themes, from 320 to 1920 px wide and with the text at 200%. They look for text that is cut
off, a focus ring that cannot be seen, commands of different sizes, and tables here that no
longer match the CSS. They compare no pictures, because fonts differ between systems.

To look at a change, take pictures before and after it and compare them yourself:

```sh
git worktree add --detach target/before origin/main
node site/design/tests/render.mjs target/before/site target/renders/before
node site/design/tests/render.mjs site target/renders/after
git worktree remove target/before
```
