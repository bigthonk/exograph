# Brain Inspector design spec

This file is the visual and interaction specification for Exograph's embedded
Brain Inspector (`exograph ui` and `exograph serve --http --ui`, issue 34).
Implementers follow it. Where this file and a placeholder in the app shell
disagree, this file wins. Tool arguments, answers and access rules stay those
of `docs/CONTRACT.md` and `docs/contract/tools-v2.json`. The HTTP routes the
page calls are the `/api/*` façade over those eight tools, plus
`GET /api/session`. Aggregate routes the views need, and `GET /api/events`
from milestone M4, are specified in section 16. Deltas to the frozen
contract are listed in section 18.

The bar is a product a person would keep open all day: consistent type and
spacing, light and dark themes that meet WCAG 2.2 AA, a keyboard path for
every action, and an atlas that stays smooth at 1,000 notes.

## 1. What the inspector is

A person opens the memory in a browser, sees only the vaults their identity
reaches, and can tell for every line who wrote it, for whom, whether it was
stated or inferred, what it cites, and what replaced it. They can append a
`#stated` observation under their own name, correct an agent's line without
erasing it, triage defects and drifted `code://` anchors, and watch agents
search, read and write.

The page never reads a vault file, never writes except through `note_append`,
and never shows a vault the caller cannot read. A vault outside reach is
absent: no name, no count, no hatched placeholder. Code, commits and diffs
are visible to every caller of a root, as the contract says.

Local mode acts as the person the server was started as (`kind: human`,
identity trust `local`). Hosted mode uses the caller's bearer credential.
Every write the UI makes is `note_append` with `provenance: "stated"`. The
server stamps `(by:<person>@<id> <date>)`. The UI never sends a stamp, a
provenance tag, a `src:` citation or a closing date inside `text`.

The page is served by the same binary, from the same origin as `/api/*`.
Assets are embedded. Nothing is loaded from another origin. `exograph ui`
binds loopback, takes `--root`, `--as person:<name>`, `--port` and
`--open`, and prints a one-time link whose token sits after `#token=`. The
page moves that token into the tab's session storage and removes it from
the address bar with `history.replaceState`. The local token is 32 random
bytes, valid for the life of the process, compared in constant time, and
subject to the same `401` and `429` rules as a hosted credential. "One
time" means the link is printed once; reloads of the same tab keep
working from session storage.

In local mode, Ctrl-click, Command-click and middle-click on a navigation
link, such as a note result or a sidebar view, let the new tab request the
local token once. A random fragment names a same-origin `BroadcastChannel`
for up to ten seconds. The first tab to ask gets the token on its own
reply channel. The new tab strips the fragment before rendering.
The browser opens the link normally, without copying session storage from
other origins. If the exchange fails or the browser opens a tab from its
context menu, the person can paste the printed link. Hosted mode asks for
the credential token in each new tab.

The token goes to the server only as `Authorization: Bearer`. It is never written to
`localStorage`, a cookie, or a query string.

A hosted credential whose chain is not a single person may sign in and
read. The composers are hidden. Live follows the chain rule in section
8.6. Writes from the UI require a person chain of one.

## 2. Views and routes

| Route | View | Milestone |
|---|---|---|
| `/` | Redirects to `/atlas` | M1 |
| `/atlas` | Brain Atlas, with the time-travel scrubber | M2 |
| `/briefing` | What changed while the person was away, and a daily briefing of one project (section 8.9) | Experience (#415, #695) |
| `/search` | Faceted search | M2 |
| `/inspect` | Line-level provenance inspector | M2 |
| `/activity` | Agent Activity | M3, live in M4 |
| `/review` | Review Inbox | M3 |
| `/status` | Identity, vaults, index freshness | M1 |
| `/setup` | Connect one assistant and check its saved note | Activation (#376) |

Query strings are part of the view and are restored by Back:

- `/atlas?vault=<id>&folder=<path>&note=<path>&line=<line_id>&compare=<pair>&source=<path>&as_of=<when>&live=1`.
  With `q=<query>` it shows the results of a search on the map (section 8.1): `facets`
  holds the search's facets, spelled as Search's own address spells them, and `code=<anchor>`
  the code symbol chosen among the results.
- `/atlas?repo=<id>&path=<path>&symbol=<name>&at=<line>` opens code (section 8.1). These four go with any
  of the parameters above and change none of them. A link to a symbol works without `at`, the line that
  tells two symbols of one name apart.
- `/search?q=<query>&scope=notes,code&prov=stated&author=<id>&vault=<id>&since=&until=&as_of=&drift=1&defect=1`.
  `repo=<id>&file=<path>&commit=<id>&lines=<first>-<last>&symbol=<name>` beside them is the code result
  open in the reader (section 8.2). A commit has no `file`; `in=diffs` says it was found by its diff.
  `group=origin` lists the results by recorded origin.
- `/inspect?vault=<id>&note=<path>&line=<line_id>&at=<number>.<version>&as_of=<when>`. `at` is
  the line of a source that a search found, which has no id: its number in the file, and the first
  8 digits of the checksum of the version it was found in.
- `/activity?session=<id>&event=<seq>`
- `/review?kind=defect|drift|inference`
- `/setup?os=<platform>&client=<client>` restores the picker. Check the registration again before testing.
- `/briefing?vault=<id>&folder=<path>&since=<YYYY-MM-DD>&show=discover|review`. With no `vault` it opens the project it showed last.
  `show` is the optional part that is open (section 8.9).

The Atlas replaces an incoming `/atlas#bookmark=<id>` or hosted
`/atlas#view=1&…` fragment with the resolved Atlas address (section 8.1).

On Atlas and Inspector, `as_of` is a date `YYYY-MM-DD` or an RFC 3339
time. A ref or a commit id on those views is `invalid_argument`. Search
may still use a ref or a commit for code. The page always shows what the
server resolved it to.

Inspector URLs always carry `vault` when the note's vault is known, because
the same path in two vaults is two notes.

**The selection goes along.** `vault`, `note`, `decision`, `line`, `source` and
`as_of` are the selection. They mean the same in every view that shows it, today
the Atlas and the Inspector. (`decision` and `source` come from the selection
contract, `design/second-mind/SELECTION.md`. No view writes `decision` yet: the
frame passes it on, and the Atlas keeps it while the note and the line stay. The
Atlas's comparison writes `source`.)

- The sidebar, the tab bar, the `g` chords and the palette's Go to rows open
  such a view on what is selected. The other parameters stay with their view.
- The selection outlives a visit to a view that has none, such as Status, but
  not the tab's sign-out or a reload there. Only Save view explicitly keeps
  a bookmark for the selection across sessions (section 8.1).
- A link to the view already shown goes to its bare path, which clears its
  address. On the Atlas that clears the selection too.
- An Inspector address that names no note (its bare path, a code anchor, a new
  note) leaves the selection as it was. Only the day follows the address.

## 3. Design tokens

Components use the semantic names below. Raw hex values live only in the
token sheet. Light is the default. Dark applies when the person chooses it,
or when the system asks for dark and the person has not chosen.

Theme preference is `light`, `dark` or `system`, stored under
`exograph.theme`. The resolved theme is written to `data-theme` on `<html>`.

### 3.1 Type

Two families, both with system fallbacks so the first paint does not wait on
a font file. If a webfont is shipped, it is subset, `font-display: swap`, and
served from the same origin.

| Token | Stack |
|---|---|
| `--font-sans` | `ui-sans-serif, system-ui, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif` |
| `--font-mono` | `ui-monospace, "SF Mono", Menlo, Consolas, "Liberation Mono", monospace` |

| Token | Size (at 16px root) | Line height | Weight | Use |
|---|---|---|---|---|
| `--text-xs` | `0.75rem` (12px) | `1rem` (16px) | 500 | badges, table headers, keyboard hints |
| `--text-sm` | `0.8125rem` (13px) | `1.125rem` (18px) | 400 | secondary copy, facet chips |
| `--text-md` | `0.875rem` (14px) | `1.25rem` (20px) | 400 | body, list rows, inputs |
| `--text-lg` | `1rem` (16px) | `1.5rem` (24px) | 500 | note titles, dialog titles |
| `--text-xl` | `1.25rem` (20px) | `1.75rem` (28px) | 600 | view titles |
| `--text-2xl` | `1.5rem` (24px) | `2rem` (32px) | 600 | empty-state titles, status figures |
| `--text-mono` | `0.78125rem` (12.5px) | `1.125rem` (18px) | 400 | line text, anchors, checksums, ids |

The type scale is in `rem`, relative to the browser's default font size, so the
UI grows when the person sets a larger font size in their browser (while keeping
the pixel sizes above at the 16px default). Canvas and SVG labels in the Atlas
scale with the same root font size.

Observation lines are set in `--font-mono` at `--text-mono`. Everything else
is `--font-sans`. Tabular figures (`font-variant-numeric: tabular-nums`) are
on for counts, dates and the scrubber.

Do not set body text below `--text-sm` (13px at the default root size).
`--text-xs` is for labels that sit next to a larger name, never for the only
copy of a fact.

### 3.2 Space, radius, elevation

The spacing scale is 4px. Use only these steps: 4, 8, 12, 16, 20, 24, 32,
40, 48, 64.

| Token | Value | Use |
|---|---|---|
| `--space-1` | 4px | icon-to-label, chip padding block |
| `--space-2` | 8px | compact gaps, list row padding block |
| `--space-3` | 12px | control padding inline |
| `--space-4` | 16px | card padding, stack gap |
| `--space-5` | 20px | |
| `--space-6` | 24px | view padding |
| `--space-8` | 32px | section gap |
| `--space-10` | 40px | |
| `--space-12` | 48px | empty-state padding |
| `--space-16` | 64px | |

| Token | Value | Use |
|---|---|---|
| `--radius-sm` | 4px | chips, kbd, inline code |
| `--radius-md` | 8px | buttons, inputs, list rows |
| `--radius-lg` | 12px | cards, inspector panels |
| `--radius-xl` | 16px | command palette, dialogs |
| `--radius-full` | 999px | avatars, live pills |

| Token | Light | Dark |
|---|---|---|
| `--shadow-sm` | `0 1px 2px rgb(16 18 27 / 0.06)` | `0 1px 2px rgb(0 0 0 / 0.40)` |
| `--shadow-md` | `0 4px 16px -4px rgb(16 18 27 / 0.12), 0 2px 4px rgb(16 18 27 / 0.04)` | `0 4px 16px -4px rgb(0 0 0 / 0.60), 0 2px 4px rgb(0 0 0 / 0.30)` |
| `--shadow-lg` | `0 24px 64px -16px rgb(16 18 27 / 0.28), 0 4px 12px rgb(16 18 27 / 0.08)` | `0 24px 64px -16px rgb(0 0 0 / 0.80), 0 4px 12px rgb(0 0 0 / 0.40)` |
| `--overlay` | `rgb(15 17 23 / 0.36)` | `rgb(0 0 0 / 0.60)` |

Elevation is shadow plus a 1px `--line` border. A card never relies on
shadow alone.

### 3.3 Motion

| Token | Value | Use |
|---|---|---|
| `--duration-fast` | 120ms | hover, focus, chip toggle |
| `--duration-base` | 200ms | palette, drawer, panel |
| `--duration-slow` | 320ms | atlas camera fly-to |
| `--duration-live` | 480ms | one neural-firing pulse |
| `--ease-out` | `cubic-bezier(0.16, 1, 0.3, 1)` | enter |
| `--ease-in` | `cubic-bezier(0.4, 0, 1, 1)` | exit |
| `--ease-in-out` | `cubic-bezier(0.4, 0, 0.2, 1)` | camera, scrubber |

Under `prefers-reduced-motion: reduce`, every duration token is `0ms`,
camera moves jump, live firing becomes a static highlight that lasts 2s,
and skeleton pulses become a static `--surface-3` fill. See section 10.

### 3.4 Colour: light

| Token | Hex | Role |
|---|---|---|
| `--bg` | `#f4f6f8` | app background |
| `--surface` | `#ffffff` | cards, sidebar, inspector |
| `--surface-2` | `#eef1f5` | inputs, hover, table stripe |
| `--surface-3` | `#e4e8ee` | skeleton, pressed |
| `--line` | `#d5dae3` | decorative dividers |
| `--line-control` | `#767f8d` | input and control borders |
| `--mark-bg` | `#f3e2b3` | search-hit highlight |
| `--mark-fg` | `#12141a` | text on a search-hit highlight |
| `--fg` | `#12141a` | primary text |
| `--fg-muted` | `#3f4754` | secondary text |
| `--fg-subtle` | `#545c6a` | tertiary text, placeholders |
| `--accent` | `#4338ca` | primary action, current view |
| `--accent-hover` | `#3730a3` | primary action hover |
| `--accent-fg` | `#ffffff` | text on accent |
| `--accent-soft` | `#eef0ff` | selected row, current nav |
| `--accent-soft-fg` | `#312e81` | text on accent-soft |
| `--focus` | `#4338ca` | focus ring |
| `--danger` | `#b4233a` | errors, drift `gone` |
| `--danger-soft` | `#fff1f3` | error background |
| `--warning` | `#8a4f00` | defects, drift `changed` |
| `--warning-soft` | `#fff6e8` | warning background |
| `--success` | `#0c6a45` | stated, drift `none` |
| `--success-soft` | `#e8f7ef` | success background |
| `--prov-stated` | `#0c6a45` | `#stated` |
| `--prov-inferred` | `#8a4f00` | `#inferred` |
| `--prov-hunch` | `#86198f` | `#hunch` |
| `--author-human` | `#0b5f96` | human author |
| `--author-ai` | `#5b21b6` | AI author |
| `--drift-none` | `#0c6a45` | anchor unchanged |
| `--drift-changed` | `#8a4f00` | anchor changed |
| `--drift-gone` | `#b4233a` | anchor gone |
| `--drift-unresolved` | `#545c6a` | repository or commit missing |
| `--sea` | `#d7e3e8` | atlas water |
| `--land` | `#f7f1e4` | vault island fill |
| `--coast` | `#3d5c68` | island outline |
| `--map` | `#ffffff` | paper of the Atlas map, a note's subgraph and the code map |
| `--map-ground` | `#f8f8f8` | area of one vault on a map of several |
| `--map-line` | `#c7c7c7` | decorative edges on the map: a vault's area, its controls |
| `--map-ink` | `#141414` | marks, lines and names on the map |
| `--map-ink-muted` | `#515151` | secondary text on the map |
| `--vault-org` | `#3d5163` | org island ink |
| `--vault-team` | `#0f5f56` | team island ink |
| `--vault-person` | `#6b3d8f` | person island ink |
| `--vault-agent` | `#1e4f86` | agent island ink |
| `--edge-relation` | `#3d5163` | typed relation |
| `--edge-citation` | `#6b5428` | `src:` citation |
| `--edge-anchor` | `#0c6a45` | `code://` anchor |
| `--edge-evidence` | `#5b21b6` | read-set evidence |
| `--edge-supersedes` | `#8a4f00` | supersedes pointer |
| `--firing` | `#0b6e7a` | live call highlight |
| `--hit` | `#8a4f00` | search hit |

### 3.5 Colour: dark

| Token | Hex | Role |
|---|---|---|
| `--bg` | `#0b0d11` | app background |
| `--surface` | `#12151b` | cards, sidebar, inspector |
| `--surface-2` | `#181c24` | inputs, hover, table stripe |
| `--surface-3` | `#21262f` | skeleton, pressed |
| `--line` | `#2a303a` | decorative dividers |
| `--line-control` | `#7a8494` | input and control borders |
| `--mark-bg` | `#4a3d18` | search-hit highlight |
| `--mark-fg` | `#eef0f4` | text on a search-hit highlight |
| `--fg` | `#eef0f4` | primary text |
| `--fg-muted` | `#c2c8d4` | secondary text |
| `--fg-subtle` | `#9aa3b2` | tertiary text, placeholders |
| `--accent` | `#a5a7ff` | primary action, current view |
| `--accent-hover` | `#c0c1ff` | primary action hover |
| `--accent-fg` | `#0b0c1a` | text on accent |
| `--accent-soft` | `#1c1e3a` | selected row, current nav |
| `--accent-soft-fg` | `#d4d5ff` | text on accent-soft |
| `--focus` | `#a5a7ff` | focus ring |
| `--danger` | `#ff7a96` | errors, drift `gone` |
| `--danger-soft` | `#2c141b` | error background |
| `--warning` | `#f0b45a` | defects, drift `changed` |
| `--warning-soft` | `#2a210f` | warning background |
| `--success` | `#4ad295` | stated, drift `none` |
| `--success-soft` | `#0e2219` | success background |
| `--prov-stated` | `#4ad295` | `#stated` |
| `--prov-inferred` | `#f0b45a` | `#inferred` |
| `--prov-hunch` | `#e879f9` | `#hunch` |
| `--author-human` | `#6ec0f5` | human author |
| `--author-ai` | `#c0a4ff` | AI author |
| `--drift-none` | `#4ad295` | anchor unchanged |
| `--drift-changed` | `#f0b45a` | anchor changed |
| `--drift-gone` | `#ff7a96` | anchor gone |
| `--drift-unresolved` | `#9aa3b2` | repository or commit missing |
| `--sea` | `#0e1418` | atlas water |
| `--land` | `#1a1814` | vault island fill |
| `--coast` | `#8aa4ae` | island outline |
| `--map` | `#101216` | paper of the Atlas map, a note's subgraph and the code map |
| `--map-ground` | `#1a1d22` | area of one vault on a map of several |
| `--map-line` | `#474c55` | decorative edges on the map: a vault's area, its controls |
| `--map-ink` | `#eef0f4` | marks, lines and names on the map |
| `--map-ink-muted` | `#b4bac4` | secondary text on the map |
| `--vault-org` | `#9bb0c2` | org island ink |
| `--vault-team` | `#5dcdc0` | team island ink |
| `--vault-person` | `#d0a6ea` | person island ink |
| `--vault-agent` | `#8ebcf0` | agent island ink |
| `--edge-relation` | `#9bb0c2` | typed relation |
| `--edge-citation` | `#d4bc86` | `src:` citation |
| `--edge-anchor` | `#4ad295` | `code://` anchor |
| `--edge-evidence` | `#c0a4ff` | read-set evidence |
| `--edge-supersedes` | `#f0b45a` | supersedes pointer |
| `--firing` | `#4fd0dc` | live call highlight |
| `--hit` | `#f0b45a` | search hit |

`--line` and `--map-line` are decorative and are not required to meet 3:1.
Every control whose boundary is the only cue uses `--line-control`.

### 3.6 WCAG AA contrast, checked

Ratios are WCAG 2.2 relative-luminance contrast, rounded to two decimals.
Text needs 4.5:1. Graphical marks, focus rings and control borders need
3:1. Every pair below was computed from the hex values in 3.4 and 3.5.

Light text on the four chrome surfaces:

| Token | bg | surface | surface-2 | surface-3 |
|---|---:|---:|---:|---:|
| `fg` `#12141a` | 16.99 | 18.41 | 16.25 | 14.97 |
| `fg-muted` `#3f4754` | 8.65 | 9.37 | 8.27 | 7.62 |
| `fg-subtle` `#545c6a` | 6.22 | 6.74 | 5.95 | 5.48 |
| `accent` `#4338ca` | 7.30 | 7.90 | 6.98 | 6.43 |
| `accent-soft-fg` `#312e81` | 10.54 | 11.42 | 10.08 | 9.29 |
| `danger` `#b4233a` | 5.98 | 6.48 | 5.72 | 5.27 |
| `warning` `#8a4f00` | 6.06 | 6.56 | 5.79 | 5.34 |
| `success` `#0c6a45` | 6.13 | 6.64 | 5.86 | 5.40 |
| `prov-stated` `#0c6a45` | 6.13 | 6.64 | 5.86 | 5.40 |
| `prov-inferred` `#8a4f00` | 6.06 | 6.56 | 5.79 | 5.34 |
| `prov-hunch` `#86198f` | 7.60 | 8.24 | 7.27 | 6.70 |
| `author-human` `#0b5f96` | 6.27 | 6.79 | 6.00 | 5.52 |
| `author-ai` `#5b21b6` | 8.29 | 8.98 | 7.93 | 7.30 |

Dark text on the four chrome surfaces:

| Token | bg | surface | surface-2 | surface-3 |
|---|---:|---:|---:|---:|
| `fg` `#eef0f4` | 17.04 | 16.02 | 14.96 | 13.31 |
| `fg-muted` `#c2c8d4` | 11.58 | 10.89 | 10.16 | 9.04 |
| `fg-subtle` `#9aa3b2` | 7.64 | 7.19 | 6.71 | 5.97 |
| `accent` `#a5a7ff` | 8.86 | 8.33 | 7.78 | 6.92 |
| `accent-soft-fg` `#d4d5ff` | 13.67 | 12.85 | 12.00 | 10.67 |
| `danger` `#ff7a96` | 7.85 | 7.38 | 6.89 | 6.13 |
| `warning` `#f0b45a` | 10.54 | 9.91 | 9.25 | 8.23 |
| `success` `#4ad295` | 10.13 | 9.53 | 8.89 | 7.91 |
| `prov-stated` `#4ad295` | 10.13 | 9.53 | 8.89 | 7.91 |
| `prov-inferred` `#f0b45a` | 10.54 | 9.91 | 9.25 | 8.23 |
| `prov-hunch` `#e879f9` | 7.90 | 7.43 | 6.94 | 6.17 |
| `author-human` `#6ec0f5` | 9.74 | 9.16 | 8.55 | 7.61 |
| `author-ai` `#c0a4ff` | 9.26 | 8.70 | 8.12 | 7.23 |

Paired fills:

| Pair | Light | Dark |
|---|---:|---:|
| `accent-fg` on `accent` | 7.90 | 8.85 |
| `accent-soft-fg` on `accent-soft` | 10.09 | 11.39 |
| `danger` on `danger-soft` | 5.90 | 6.93 |
| `warning` on `warning-soft` | 6.13 | 8.60 |
| `success` on `success-soft` | 6.00 | 8.68 |
| `fg` on `land` | 16.36 | 15.54 |
| `fg-muted` on `land` | 8.33 | 10.56 |
| `fg-subtle` on `land` | 5.99 | 6.97 |
| `mark-fg` on `mark-bg` | 14.32 | 9.33 |
| `accent-fg` on `accent-hover` | 9.93 | 11.38 |
| `fg-muted` on `accent-soft` | 8.28 | 9.65 |
| `fg-subtle` on `accent-soft` | 5.95 | 6.37 |
| `vault-org` on `land` | 7.30 | 7.92 |
| `vault-team` on `land` | 6.68 | 9.25 |
| `vault-person` on `land` | 6.94 | 8.72 |
| `vault-agent` on `land` | 7.41 | 8.95 |
| `vault-org` on `sea` | 6.28 | 8.29 |
| `vault-team` on `sea` | 5.75 | 9.68 |
| `vault-person` on `sea` | 5.97 | 9.12 |
| `vault-agent` on `sea` | 6.37 | 9.37 |
| `map-ink` on `map` | 18.42 | 16.43 |
| `map-ink` on `map-ground` | 17.35 | 14.81 |
| `map-ink-muted` on `map` | 7.94 | 9.61 |
| `map-ink-muted` on `map-ground` | 7.47 | 8.66 |
| `vault-org` on `map` | 8.22 | 8.38 |
| `vault-org` on `map-ground` | 7.74 | 7.55 |
| `vault-team` on `map` | 7.52 | 9.78 |
| `vault-team` on `map-ground` | 7.08 | 8.82 |
| `vault-person` on `map` | 7.81 | 9.22 |
| `vault-person` on `map-ground` | 7.35 | 8.31 |
| `vault-agent` on `map` | 8.34 | 9.46 |
| `vault-agent` on `map-ground` | 7.85 | 8.53 |
| `map` on `map-ink` | 18.42 | 16.43 |
| `map` on `map-ink-muted` | 7.94 | 9.61 |

Vault names are text, so they are held to 4.5:1. Disabled controls keep
`--fg-subtle` on `--surface-2` (5.95 light, 6.71 dark) and do not fade
the text.

Non-text, 3:1 minimum:

| Pair | Light | Dark |
|---|---:|---:|
| `focus` on `surface` | 7.90 | 8.33 |
| `focus` on `bg` | 7.30 | 8.86 |
| `focus` on `land` | 7.02 | 8.08 |
| `focus` on `sea` | 6.04 | 8.46 |
| `prov-stated` on `land` | 5.90 | 9.24 |
| `prov-inferred` on `land` | 5.83 | 9.61 |
| `prov-hunch` on `land` | 7.32 | 7.20 |
| `author-human` on `land` | 6.03 | 8.88 |
| `author-ai` on `land` | 7.98 | 8.44 |
| `line-control` on `surface` | 4.05 | 4.84 |
| `line-control` on `bg` | 3.73 | 5.14 |
| `line-control` on `surface-2` | 3.57 | 4.52 |
| `line-control` on `surface-3` | 3.29 | 4.02 |
| `coast` on `sea` | 5.48 | 7.07 |
| `coast` on `land` | 6.37 | 6.75 |
| `edge-relation` on `land` | 7.30 | 7.92 |
| `edge-citation` on `land` | 6.38 | 9.57 |
| `edge-anchor` on `land` | 5.90 | 9.24 |
| `edge-anchor` on `sea` | 5.07 | 9.67 |
| `edge-evidence` on `land` | 7.98 | 8.44 |
| `edge-supersedes` on `land` | 5.83 | 9.61 |
| `firing` on `land` | 5.29 | 9.61 |
| `firing` on `sea` | 4.55 | 10.06 |
| `hit` on `land` | 5.83 | 9.61 |
| `focus` on `map` | 7.90 | 8.54 |
| `focus` on `map-ground` | 7.44 | 7.70 |
| `drift-changed` on `map` | 6.56 | 10.16 |
| `drift-changed` on `map-ground` | 6.18 | 9.16 |
| `firing` on `map` | 5.96 | 10.17 |
| `firing` on `map-ground` | 5.61 | 9.16 |

Colour is never the only carrier of provenance, author kind or drift. Each
has a glyph or a word as well (section 11).

## 4. App frame

The frame is a left sidebar, a top bar, the view, and optional right and
bottom drawers. The atlas uses the full remaining canvas. Other views sit
in a column of at most 1120px, except the inspector, which uses the full
width as a split of note and lineage.

```
+--------+--------------------------------------------------+
| Mark   | [ Search or jump to...          Cmd K ]  theme  me|
|        +--------------------------------------------------+
| Atlas  |                                                  |
| Search |   view                                           |
| Inspect|                                                  |
| Activity                                                  |
| Review |                                                  |
| Status |                                                  |
| Setup  |                                                  |
|        |                                                  |
| caption|                                                  |
+--------+--------------------------------------------------+
| time-travel scrubber (atlas and inspector)                |
+-----------------------------------------------------------+
```

Measurements:

- Sidebar width 240px from 768px viewport width up. Below that the sidebar
  hides and a tab bar of the eight views sits under the top bar. The bar scrolls
  sideways, and the current view's tab is brought into sight. A side past which
  tabs are out of sight fades over its last 24px; the current tab stops 32px
  short of that side, clear of the fade.
- Top bar height 56px. Sidebar brand row 56px, aligned with it.
- View padding 24px, 16px below 768px.
- Right inspector drawer 400px, overlay below 1100px.
- Trace drawer 320px from the bottom when open, 40px when collapsed to its
  handle.
- Scrubber 48px, always visible on Atlas and Inspector.

The sidebar lists the eight views in the order of section 2, each with its
icon and title. The current view uses `--accent-soft`, `--accent-soft-fg`, a 2px
`--accent` bar on the leading edge, and weight 600. Colour is not the
only cue. The foot of the sidebar holds one sentence: "Every line
here carries who wrote it, for whom, and on what evidence."

The top bar holds the command-palette trigger (placeholder "Search or jump
to…", with the platform chord), Add a memory (only for a single-person
caller, and its icon alone below 1024px), a Help button that opens the keyboard map,
the theme switch (`light` / `dark` / `system` as a radio group), and the
identity chip: actor name, `local` or `hosted`, and the count of vaults
the caller reads. Hosted mode adds Sign out, which clears the tab token.

A skip link, "Skip to content", is the first focusable element and targets
`#main`.

Sign-in, starting and unreachable states replace the frame entirely. They
are specified in section 8.7.

## 5. Command palette

`Cmd+K` on Apple platforms and `Ctrl+K` elsewhere open the palette from
anywhere, including when focus is in a text field. The same chord closes
it. The top-bar trigger opens it too.

The palette is a modal dialog, 560px wide, 12vh from the top, `--radius-xl`,
`--shadow-lg`. It contains:

1. A combobox input, focused on open, placeholder "Search or jump to…".
2. A listbox of results, grouped.
3. A footer of keyboard hints.

Empty query, in order:

- Recent notes the person opened this session (at most 5).
- Go to: the eight views.
- Actions: Add a memory, Correct a memory, New observation, New note, Toggle live
  firing, Open trace drawer.
- Theme: light, dark, system.

Typed query:

- Commands whose title or keywords contain the query as a substring rank
  first.
- Then "Search for …", which opens `/search?q=`.
- Then live note hits from `search` with `scope: ["notes"]`, `limit: 8`,
  `verbosity: "detailed"`, debounced 120ms. Concise hits carry no
  provenance. A hit shows first the words it found: a line without its tokens
  (as written if it holds nothing else), and a `code://` anchor by its file and
  symbol or lines, unless two hits would then read alike. They take at most
  three lines (two from 640px up), but a hit that starts like a different one for
  10 characters is shown whole, so that they can be told apart. Below the words
  stand the superseded mark if the line was replaced, the title, the vault and,
  when the hit is a line, author kind and provenance. A hit on the note itself
  shows its title, then the vault.
- Then commands that match only letter by letter.

Facets typed in the palette are passed through to Search. The grammar is
in section 8.2. The palette does not try to be the full faceted view.

Keyboard inside the palette: Up and Down move, wrapping; Home and End jump;
Page Up and Page Down scroll the list, whose rows may be taller than it;
Enter runs the active row; Escape closes and restores focus to the element
that had it; Tab does not leave the dialog. Pointer hover sets the active
row. A click runs it.

If `search` fails, the palette still lists commands and shows one error row
with the server's message. It does not close.

## 6. Keyboard map

Chords use Cmd on Apple platforms and Ctrl elsewhere. Printable shortcuts,
including single-letter keys, `/`, `?`, `+`, `-`, `0`, `[` and `]`, fire
only when focus is not in an input, textarea or contenteditable, and only
when character-key shortcuts are on. The keyboard-map dialog has a
switch, "Character key shortcuts", default on, stored as
`exograph.shortcuts`. Atlas keys also require the atlas tree or the atlas
toolbar to have focus; over the results of a search, the list of results or
the toolbar. `Cmd+K` and `Escape` always work.

| Key | Action |
|---|---|
| `Cmd+K` | Open or close the command palette |
| `/` | Open the palette with the query empty, Search view focused on its field when already on Search |
| `?` | Open the keyboard map dialog, when focus is not in a text field |
| `g` then `a` | Atlas |
| `g` then `s` | Search |
| `g` then `i` | Inspector |
| `g` then `y` | Activity |
| `g` then `r` | Review |
| `g` then `t` | Status |
| `g` then `c` | Setup |
| `Escape` | Close the topmost overlay; else clear selection; else leave neighbourhood focus |
| `Cmd+Enter` | Submit the open composer (append, correct, supersede) |
| Atlas: drag, or Shift+arrows | Pan |
| Atlas: arrows, Home, End | Move in the vault tree |
| Atlas: `+` `-` or wheel | Zoom toward the pointer, or toward the centre |
| Atlas: `0` | Fit the whole map |
| Atlas: `f` | Focus the selected note's neighbourhood |
| Atlas: `[` `]` | Previous or next note in the current folder |
| Atlas: `Enter` | Open the selected note in the Inspector |
| Atlas code: arrows, Home, End | Move among the tiles |
| Atlas code: `Enter` | Open the directory, file or symbol |
| Atlas code: `Escape` | Go up a level, then back to the map |
| Atlas: `l` | Toggle live firing |
| Atlas: `t` | Toggle the trace drawer |
| Scrubber: Left Right | Step one tick |
| Scrubber: `Home` `End` | Oldest tick, or now |
| Search: Up Down | Move the hit cursor |
| Search: `Enter` | Open the hit in the Inspector |
| Inspector: `j` `k` | Next or previous line |
| Inspector: `c` or `s` | Open the replacement composer for the selected line |
| Inspector: `e` | Endorse the selected line |
| Inspector: `n` | New observation on this note |
| Review: `j` `k` | Next or previous item |
| Review: `Enter` | Open the item in the Inspector |

`g` starts a 800ms chord. A second key that is not in the table cancels it.
`?` follows the character-key rule. The keyboard map is also opened from
the command palette and from a Help button in the top bar. `/` on Search
focuses the search field; elsewhere it opens the palette.

## 7. Focus management

- One focus ring: 2px solid `--focus`, offset 2px, on `:focus-visible`.
  Pointer focus does not draw the ring. Keyboard focus always does. A text
  field draws it however it got focus, because the next key types there.
- The ring follows the border of the control. Where the border is on a box
  around the input, as in the two search fields with a magnifier, the box
  draws the ring and the input does not.
- Opening a dialog, the palette, or a drawer moves focus into it. Closing
  restores focus to the control that opened it.
- Modal dialogs trap Tab. The palette's only tab stop is its input; arrows
  move the list.
- Route changes move focus to the view's `h1`, which is `tabIndex=-1`.
  Until a key has been pressed on the page, the view asks the browser to draw
  no ring there, so the welcome page of a new memory opens without one. After
  that the browser decides, as for any other focus.
- Opening the code reader in Search scrolls it into view and focuses it.
  Close returns focus to the result or field that opened it. If the exact
  result is gone (including a change of commit), or Back removes the focused
  reader, focus returns to the field.
- Back to Search puts focus on the result or in the code reader that was left
  from, once the results are there. If neither had it, or the person has gone
  on by then, focus stays where it is.
- A search on the map leaves focus in the field it was typed in. Following a
  connection in the list of results moves it to the row that opens. Back from a note it
  led to, focus is on the row that was open; after Clear search, on the field.
- After a successful append, the inspector shows a provisional row for
  the new line, marked "Appended (indexing…)", focus moves to that row,
  and a polite live region says "Appended 1 line to <title>."
- After a failed append, focus moves to the error summary.
- The atlas has two coordinated surfaces. The canvas is decorative
  (`aria-hidden="true"`) and is not a tab stop. The accessible tree,
  named "Vaults you can read", is the focus target: `role="tree"`,
  roving tabindex. Vaults, folders and notes are `treeitem` nodes, as
  section 11 specifies. Arrow keys, Home and End move in the tree; the
  matching disc draws the focus ring on the canvas. Shift+arrows pan.
  `[` and `]` move to the previous or next note. Pan and zoom buttons
  sit in the atlas toolbar and are ordinary tab stops.
- While code is open on the atlas, the map and its toolbar are `inert`. Opening another
  level moves focus to its name in the breadcrumb; choosing a symbol of the file shown
  leaves it on the tile. Going up puts it on the tile just left, and leaving the code on
  the repository in the list. Each list of tiles is one tab stop.
- Focused controls are never covered by the scrubber or the trace drawer.
  The view uses `scroll-padding-bottom` equal to the scrubber height plus
  the drawer height when the drawer is open.
- Disabled controls stay in the tab order when the reason matters (for
  example Append while the checksum is stale) and use `aria-disabled` with
  the reason in `aria-describedby`. Otherwise they use the `disabled`
  attribute.

## 8. Views

### 8.1 Brain Atlas

The atlas is the home view. It draws the caller's readable memory as a map:

- The map is drawn in one ink, `--map-ink`, on plain paper, `--map`. Both
  follow the theme, and so do the subgraph of a note and the code map. Marks
  and edges differ by shape and stroke, not by colour. Only drift
  (`--drift-changed`) and live firing (`--firing`) keep a colour of their own.
- A vault is an island. Fill `--map-ground`, edge `--map-line`, name in the
  vault kind's ink (`--vault-org`, `--vault-team`, `--vault-person`,
  `--vault-agent`), which is the colour of its dot in the tree. A vault or
  a folder that a filter hides has its name in `--map-ink-muted`.
- A top-level folder is a region inside the island, named in small
  capitals.
- A derived note is a disc. Radius grows with the square root of its
  observation count, clamped to 8–22px at zoom 1. A note with no lines is
  a hollow disc.
- A source under `sources/` is a labelled mark, drawn only at the end of a
  citation that is drawn: for the selected note, or for the source chosen
  in Sources. All of them are listed by **Sources (N)** above the map.
  Sources the caller cannot read are absent.
- A code repository in the index is a reef off the coast, labelled with the
  repository's name, whether or not a note anchors to it. The map draws 48; past
  that, every repository a readable note anchors to and then the others in id
  order. The Repositories list names them all.

Edges, drawn only when both ends are readable:

| Kind | Stroke, in `--map-ink` | Glyph at the note |
|---|---|---|
| relation (`depends_on`, `owned_by`, …) | 1.25px solid | the `snake_case` type on hover and on selection |
| `src:` citation | 1.25px dashed | quotation mark |
| `code://` anchor | 1.5px solid, square end | angle brackets; a drift mark if drift is not `none` |
| evidence (read-set) | 1px dotted | shown when a line is selected |
| supersedes | 1.5px solid, arrow end | arrow toward the replacement |

Citation glyph: a small quotation mark on the note disc. Code glyph: angle
brackets on the note disc. Both are in `--map-ink` on the map, and in
`--edge-citation` and `--edge-anchor` in the tree. Both have accessible names
(section 11).

Author and provenance on a zoomed-in line mark:

- Shape: circle = human, diamond = AI, hexagon = AI acting for a person.
- Fill: solid = `#stated`, ring with a core = `#inferred`, dashed ring =
  `#hunch`.
- A line replaced by the day shown is struck through.
- Bracket corners mean the line is anchored to code.

Layout is deterministic for a given set of readable vaults: the same notes
keep their places across reloads. A new note takes a free place on its
folder's ground. Existing notes do not move until the next full reload
after a vault the caller can read changes size.

**One vault that holds notes**

A person often reads one vault with notes, beside an empty one of their
own. The map then has no use for islands:

- Each top-level folder is a group: a disc of land whose area grows with
  its notes, with its name and its count ("41 notes", or "12 of 41 notes"
  under a filter). Notes at the vault's top are the group "Top level". No
  name covers another in the fit view, on a laptop or a phone.
- Choosing a group, on the map or in the tree, frames it and draws its
  notes. The place is written above the map ("org · services · 157
  notes"), with "All groups" to return. It is `folder` in the address.
- The vault is named above the map and in the tree. The Vault filter is
  left out: there is nothing to choose.

With two or more vaults that hold notes the map is one of islands, as above.

**The panel of the selected note** (issue 827) says first what the note says.
Its lines come before its counts, relations and marks, each with its words
above its chips. The lines that hold come first, then those that start on a
later day, then those replaced or ended, in the order of the file within
each. A line whose replacement starts on a later day holds until then: it is not
marked as superseded or counted as such, and its card says "Will be replaced
from <day> by" the later line. The order and the marks move on at midnight. So
the current sentence of a short note is in sight with nothing scrolled, on a
laptop and on a phone. The Inspector keeps the order of the file.

Choosing a line (issue 834) takes away the hint that asks for one, and puts a
card for the line below the list. The card starts with what the list has not
said: from when the line holds, when it was written and when it was observed.
Where the panel is too low for the list and these dates, it scrolls until the
dates are in sight.

**Sources (N)**, a button above the map, opens a panel of the vault's
sources, most cited first, each with the count of notes that cite it.
Choosing one lists those notes and lights them on the map, joined to the
source; "Open this source" goes to it. The count and the list follow the
filters and the day. The slider under the map is labelled "As of" and only
moves the date.

**Search notes on this map** (#564)

A field above the map takes the words and tokens of section 8.2. **Show on
Atlas** in Search leads to the same results for the same search; where the
map cannot show one (no notes in its scope, or a commit for `as_of`) Search says why.
The results take the place of the overview:

- Above: the query, the count and the vaults searched ("3 matching notes
  for “retry budget” in org"), and the day.
- The map draws only the matching notes, what they connect to, and the
  connections. Nothing else is on it. A match, a source, a code symbol
  and a context note differ by outline and by a word on the card, not by
  colour alone. A match with no connection to the others stands apart
  under "Not connected to the others". Each source is drawn
  once, however many matches cite it.
- Beside it a list says the same: matching notes, sources, code and
  context notes, each with its connections in words. Choosing a card or a
  row lights its edges, with the relation's name and its direction, and
  opens the matching lines and the note's link to the Inspector. No card
  moves when one is chosen.
- At first 12 matches and at most 12 neighbours, one step from a match:
  first what joins or is shared by several matches, then at most 3 of each
  match's own. What is left out is counted on its match ("+ 4 more
  connections") and shown from there, beside what is already on the map.
  "Showing 12 of 40 matching notes" has "Show more results", which makes
  room for 12 more neighbours too. Where the server has further pages the
  count says "or more"; where a filter may leave out some neighbours not
  yet read, "up to".

The matches come from `search`, over every vault in reach and not only
the notes the map had loaded, and the neighbours from `links` and
`read`. The filters in force on the overview become facets in the field;
one that no facet can say is named above the results. A folder filter is
of one vault and a search in it leaves the others out, which is said
there too. While they hide every vault, a search must name one. Facets
and the vaults in scope hold for the neighbours too, and for the line
that carries a citation or a code link. A neighbour that cannot be read
is neither shown nor counted.

On a past day `search` is asked `as_of` that day. A citation or a code
link is shown only if the line that carries it held then; a relation, only
if each end has a line valid that day. Titles are today's, and the view
says so. A date that is none is refused before anything is asked.

A new search calls off the one before it. When a neighbour's read fails
the matches stay, with the names of those whose connections are missing,
never the neighbour's, and Try again. When a listing expires or a match
is gone, the memory changed since the reading began: it starts again
with nothing kept, twice at most, and says so. A match still listed
though it is gone gives its place to the next.

When the memory changes the results are read again in the background; a
change that comes during a reading is followed by another. An answer
stays when the next cannot be had, and in the background also when it
was whole and the next is not: a call failed, a note was cut short, or
the server searched only a part. It then no longer says how many more
there were, and it stays only if the server does not say that a note it
names is gone or closed. Showing more reads the search again from its
start.

What was shown beside the matches is shown still where it applies, and
the card chosen, else the first one, if it is in view, stays where it
was on the screen as far as the map scrolls.

The field searches notes only. When none match, the page says so and has
Find code below, already looking for the same words in every repository, or
for as much of them as its field holds (200 characters).
What it finds is listed and not opened, also when it is one definition, so
Back from the code shows the list again, or that of what was last looked for
in Find code there. Code opened from there covers the
overview that the search began from.

Back reads the results again and restores what was chosen, what was
opened further, and the map's pan and zoom, for the last eight searches.
Each search made is one of its own: made again, even with the same
words, it opens afresh. Clear search restores the overview that search
began from: its filters, folder, open rows, pan and zoom, on the day now
shown.

On the overview, the sources of a vault, and what its notes cite or
point to, wait for its listing on the day chosen, on the map as in the
list.

**Level of detail at 1,000+ notes**

| Zoom | Drawn |
|---|---|
| Fit, below 0.35 | Islands, vault names, note-count badges. No discs, no edges. |
| 0.35 to 0.70 | Folder regions and note discs. Titles only for the selected note and for folders with fewer than 8 notes. Edges only for the selection and its neighbourhood. |
| 0.70 to 1.20 | Note titles for discs that have room. Relation and anchor edges for the focused vault. |
| Above 1.20 | Line marks inside the focused note. Citation and code glyphs on every visible note. |

At 1,000 notes the fit view names every island that has clear sea beside
it. If two vault names would overlap, the later one in vault-id order is
hidden until zoom or hover, and its accessible tree item still carries
the name. The hovered vault's name comes before every other, and then the
focused vault's (the one under the middle of the canvas when none is
chosen): a name that would overlap either of them is hidden. A name is
moved in from the side of the canvas so that it is not cut there, as far
as it can go and still lie over the centre of its island; a name too wide
to keep 4px of sea on both sides stays centred on its island. Folder names
hide before vault names.

With one vault that holds notes the fit view names every group instead. Its
notes are drawn once their group is open, or from 0.70.

Pan and zoom:

- Drag pans. Wheel zooms toward the pointer. Pinch zooms on a trackpad or
  touch screen. The toolbar also has Pan left, Pan right, Pan up, Pan
  down, Zoom in, Zoom out and Fit, so no action depends on dragging.
- A note disc's hit area is at least 24 by 24 CSS pixels, even when the
  drawn disc is smaller.
- Zoom range 0.15 to 4. Fit (`0`) chooses the zoom that frames every
  readable island with 32px of sea.
- While the pointer or a key is moving the camera, the renderer may reuse
  the last full frame, translated and scaled, for at most 200ms, then draw
  a crisp frame. After 130ms of rest it always draws a crisp frame.
- Neighbourhood focus (`f`) dims everything outside the selected note, its
  folder, and notes one edge away, and fits that set.

Filters, in a left atlas panel 240px wide, collapsible: vault, folder,
provenance, author kind, category, drifted anchors, superseded lines.
Filters hide notes; they do not change layout.

**Repositories and their code**

A repository is called by its id, except one without a remote, whose id is
`localhost/` and its whole path on the disk. That one is called by its folder's
name, with as much more of the path as tells it from another repository of the
index. The Atlas and Search both do this. The id stays in the address and in the
tooltip, and under "Full repository name" in the details of the repository's top
level, or below the reason when there is no code to show.

Repositories are listed by name above the vaults, with a filter once there are
more than six, which looks in the whole id. The list is the index's own
(`status`), so it does not depend on notes. A repository in the list and its reef
on the map open the same place: its top level, fitted to the canvas as tiles. A
tile is a directory, a file or a symbol, and opens the next level. The breadcrumb,
`Escape` and Back lead up. The map stays where it was underneath.

- Each level is read when it is opened: `map` for a directory, a page of 100
  `symbol outline` entries for a file. 60 tiles are drawn at a time, and the rest
  come with Show more. The whole index is never read or drawn at once.
- The details panel, beside the tiles, keeps two things apart. "References in the
  code" are what the index extracted from the code. "Linked notes" are anchors
  people and agents wrote, with author, provenance and drift. A directory or
  file tile counts the notes linked at or below it, a symbol tile those linked to
  the symbol or to lines of it. With none, the panel says "No linked notes yet."
  and the code is shown just the same. What could not be read is not called none.
- A symbol shows where it is defined, its lines at the indexed commit, its
  references, and "Read before writing": lines whose author had been served this code,
  told apart by the commit it was served at.
- Find code looks for a symbol, a text or part of a path in the repository that is
  open, or in all of them; then paths are listed from the first four repositories that
  hold one, and the page says there is more. It asks for code alone, so notes are never among the
  results. A name typed there with one definition opens at once, unless something else was
  chosen while it was looked for. A file without text has no line to find; it is
  reached through its directory.
- Vault access and the code index are independent. The index is the same for every
  caller, as the contract says, and linked notes, their counts and their evidence
  come only from vaults the caller can read. A repository that is not configured,
  or a path that is not there, gives one answer: "Not in the code index".
- A code hit opened in Search has "Show on the Atlas", which opens the same place.
- Code is shown as it is indexed now. While the map is at a past date, the page
  says so.

**Saved views**

Open Saved views above the vault tree, pin up to twelve notes, then name and
save the view. The bookmark keeps the filters, selection, neighbourhood, time
and Live setting. It belongs to this browser profile, origin, mode and caller
chain. The actor, chain and bookmark names stay in browser storage after sign-out.
Return on the same port and root after restart. Reusing the same
origin for a different root can show the same bookmark names and match the
same paths there. Removing a bookmark leaves the
vault alone. The name is stored on this device, so choose one suitable for
anyone with access to the browser profile.

Changes, beside a bookmark, compares the view with the checkpoint the person set there: new,
changed and no longer visible entries. An entry that can still be read has its line on the
map and its evidence; the others are counted, with the reason. It reads on demand, and only
"Set checkpoint" and "Move checkpoint here" mark anything as seen. The panel keeps apart an
entry that was edited or removed, one in a vault that is not open to the reader now, and one
the reading did not reach, and says "Nothing changed" only after reading the whole view. The
checkpoint is an entry of its own in browser storage: a time and salted digests, with no
note text, title, path or vault. Removing it or its bookmark starts over. See
`ui/src/saved-views/README.md` for its rules and limits.

On a hosted server, use Share current view and copy the View reference field.
It opens after sign-in with Live off and shows only items still readable by that reader.
The regular address bar can contain private paths. Share only the generated
reference. See the [storage and reference decision](../decisions/2026-12-23-saved-views.md).

**Time-travel scrubber**

A 48px bar under the canvas. Left: the resolved `as_of`, or "Now". Centre:
a slider whose ticks are the distinct observation dates of the loaded
notes, oldest on the left. Right: a date field and "Now".

The scrubber produces dates only. Changing it sets `as_of` on
`GET /api/graph` and on atlas `search` and `read`, updates the URL, and
redraws. `links` has no `as_of`. A relation edge is shown when both notes have at
least one line valid on the chosen date. A citation or anchor edge is
shown when the observation line that carries it is valid on that date.
Note `as_of` is valid time: a line is shown when its `valid` range holds
that date, even if it was written later. Lines whose `valid` range does
not include that date are omitted. Superseded lines reappear when
`as_of` is before the replacement. The inspector, if open, reloads the
same note at that `as_of`. The resolved date comes from `resolved` on
the graph answer.

While the scrubber is not "Now", a banner with `role="status"` reads
"Viewing lines valid on <resolved>. Edges are current. Writes are off."
New observation,
the replacement action, and Endorse are disabled until the person returns
to Now. An `as_of` the server rejects as `invalid_argument` leaves the last
good date in place and shows the server's message. The scrubber ticks
come from `ticks` on the graph answer.

**Compare** (#417), in the scrubber, opens the selected note's changes as a
sheet over the map: a line and the line that replaced it, side by side, each
with its author, its evidence and three dates kept apart: when it applies
(`valid`), its observation date (`date`) and the date of its stamp (`written`). A
date that is missing is said to be unknown. On the scrubber's day each side
says whether it applies and whether its stamp is of that day or before, and a
line that applies on a day before its stamp is called out: the view shows what
is now recorded as applying then, not what had been written. A stamp is shown
as a stamp, never as proof of when a line was written. The pair is
`compare=<before line id>..<after line id>` in the address (`open` until a pair
is named, `@<note>` after it for a replacement in another note, and one line id
alone for the line in view, which stands for its change or for itself), and
`source` names the cited source whose text is open, so Back and a reload
restore both. The sheet reads today's lines and claims nothing about what a
note said on an earlier day (`ui/src/timeline/README.md`).

**Timelapse** (#696), beside Compare, opens a sheet over the map and the
scrubber. The reader chooses two days, a scope, and how to read time: by when
lines apply, which is the scrubber's `as_of`, or by when they were written
down, which goes by stamps. The days with a change are then played on a small
map, or stepped through. Nothing plays until it is asked to, a pause settles on
a whole day, and reduced motion shows whole days only. Beside the map stands
what changed, with a way to the evidence of each note. Below it every day is
told in words. The sheet is no part of the address and writes no history entry:
closing it gives back the same map, selection, day and comparison. The rows of
the scrubber wrap below 1024px, so that none of its controls is cut off
(`ui/src/timeline/playback/README.md`).

**Loading the graph**

`search` requires a query and returns lines, not empty notes or folders,
and `status` counts notes across vaults rather than per vault. The atlas
therefore loads from `GET /api/graph`, filtered on the server to the
caller's read reach. The request may carry `as_of`, `vault`, `folder`
and `cursor`. Without `vault`, the answer lists each readable vault with
its note count, the reefs, `ticks`, and `resolved`. It carries no edges
and no notes. With `vault`, it lists that vault's folders, each note
with the filter fields in section 16, the sources on that vault's shelf,
and the relation, citation and anchor edges of that vault. `folder`
limits the note list. The page follows `cursor` until `more` is false.
Evidence and supersedes edges stay on demand through `links`. It never
names a vault outside reach. The fit view draws from vault counts. A
vault's note list is loaded when that vault is focused or zoomed.

The page keeps at most 4 requests in flight and gives a write priority
over further calls.

The page never requests a vault `GET /api/session` or `status` did not
list.

### 8.2 Faceted search

Search is a full view, not only the palette. The field is focused on
arrival when `q` is empty.

Facets, all optional, all reflected in the URL:

| Facet | Maps to |
|---|---|
| Query | `search.query` |
| Mode | `words` (default), `literal`, `regex` |
| Scope | `notes`, `code`, `commits`, `diffs`. Default notes and code |
| Provenance | client filter on `line.provenance` after a notes search; also shown as chips |
| Author | `search.author` (`id`, `kind`, `agent`, `model`, `principal`) |
| Vault | `search.vault` |
| Category | `search.kind`, sent only when scope is notes alone |
| Date | `since`, `until`, `as_of` |
| Drift | client filter: keep hits whose `line.anchors` contain drift other than `none` |
| Defect | client filter: keep lines with `provenance: null` or with no sources, no anchors and no unsourced marker |

Facet tokens, in the palette and in the search field:

| Token | Meaning |
|---|---|
| `prov:stated` `prov:inferred` `prov:hunch` | provenance |
| `by:<author id>` | `author.id` when the value is 8 hex digits |
| `by:agent:<name>` | `author.agent` |
| `for:<name>` | `author.principal`, the person an agent acted for. This is not `author.person`, which matches a commit author |
| `vault:<id>` | `search.vault` |
| `path:<glob>` | `search.path` |
| `model:<provider/model>` | `author.model` |
| `cat:<category>` | notes category |
| `is:human` `is:ai` | author kind |
| `is:superseded` `is:anchored` `is:drifted` `is:defect` | client filters |

The server's `search` has no provenance, drift or defect argument. The page
asks for notes at `detailed` and filters those in the client, and says so
under the facet: "Filtered in this view from <n> hits." When a client
filter is on, the page keeps fetching pages until it has 20 matching hits
or has read 5 pages, then offers More.

Results are a list. Each row: scope badge, title or path, vault or
repository name (section 8.1), snippet with the matched words marked, author
kind, provenance, and a drift or defect mark when present. `superseded_by` shows
"superseded" on the row once its line has started, by the rule of section 8.3,
and "Will be replaced from <day>" until then. The command palette and the search
on the map do the same. The `is:superseded` filter keeps every line with a
recorded replacement. A line with an end of its own does not tell when its
replacement starts: Search and the palette mark it at once, and so does the map
when the replacement is in another note.

**Group by origin** lists the hits that the facets leave by where their
citations end (`links`, by the rules of `ui/src/atlas/resonance`), under the
best ranked of each group. Rows keep their rank. A hit joins a group only when
all its origins are known and it contradicts and replaces the same lines,
never by its words. A recorded contradiction or correction is named under the
group, also when the search did not find it. A line that cites nothing, one
whose origin cannot be followed and one that could not be asked about say so
in different words, and each stays alone. The default is the list by rank.
A search that is read again (section 8.6) looks the origins up again, as part
of the same quiet reading.
`ui/src/search/README.md` has the limits.

`skipped`, `unindexed`, `partial`, `cut` and `match: "partial"` each
produce a banner in the server's terms, never a silent omission.

Empty query with no facets lists nothing and shows the empty state in
section 9.

Enter on a hit opens `/inspect` for a note line, or a code reader pane for
a code hit. The code reader is a panel of the Search view: path, commit,
verbatim span, and notes that cite it (`read` at `detailed`, `cited_by`).

A code hit is one line, which its row already shows. The reader shows the
code around it, with the matching line marked:

- the innermost definition of more than one line that holds the match, from
  the `outline` of a `read` of the hit's location
- at most 36 lines of it: from its start, or from 10 lines above a match that
  is further down than its 24th line, so that the match opens in sight in a
  window of 390 by 844 pixels
- outside every definition, 10 lines on each side

A line above the code says which lines these are, of what, and where the
match is. "Cited by" names the same lines: their notes come from the `read`
of those lines. If that `read` fails, or its answer is shortened to the size
limit, the reader shows the matching line alone and says why. A commit hit
shows its diff.

The open result is in the address, so a reload or a link opens the reader
again, scrolled to it. Opening one makes no entry of its own in the history:
Back leaves the search. Typing on in the field keeps the reader open; a facet
that changes the search closes it.

Opening a result selects it, and so does moving the focus to it. A search
that is typed or made anew starts at its first result. Back to a search
reads the results again, as many pages as had been read, and restores the
selection, the scroll position and the reader. The session keeps the last
200 places, counting each address a query passes through as it is typed. The
selected result, or the reader if the focus was in it, comes back to the
same place on the screen when results above it have come or gone. If the
selected result itself is gone, the one now in its place is selected. When
one of those pages cannot be read, those before it are shown with the error
and without More, and Try again restores the rest; the place is kept until
then, unless the person selects or opens a result. The page does not scroll
or move the focus once the person has scrolled, clicked or pressed a key.

### 8.3 Line-level provenance inspector

`/inspect?vault=&note=&line=` loads `read` with `verbosity: "detailed"` and
`links` for that note. The layout is two columns: the note on the left,
the lineage of the selected line on the right.

The note column shows the title, vault, checksum (short), and every
observation and relation in file order. Each observation row shows:

- category
- the line text, with `code://` anchors as plain text
- provenance chip
- author chip: actor, kind, and "for <person>" when the chain has one
- written date and observation date
- superseded mark once a line of `superseded_by` has started, on the day shown,
  or when its start is not known here

Selecting a line fills the right column with the **Why panel** (issue 373). It
answers "was this my decision or an assistant's guess?" before anything else,
in this order:

- **One sentence** as its heading: who wrote the line and how it is known.
  "You stated this", "ada stated this", "cursor-ada, an AI assistant,
  inferred this". "You" is only the signed-in person, and only when an
  author record names them. An AI never "stated" a line: with `#stated` it
  "recorded this as stated".
- **The exact words** of the line, its category and provenance, and what the
  sentence means: whom the writer acted for, and that this person did not
  write it.
- **Whether it is current** on the day shown: "Current since", "Replaced on"
  with a link to the line that replaced it, "Ended on", or "Not current yet".
  A replacement dated later has not happened yet, so the line is still
  current and the sentence names the coming date. When the replacement is in
  another note and this line has an end of its own, its start is not known
  here: the sentence claims no date and points to Replacement.
- **The actions** below.
- **The lineage**, in the six sections that follow.
- **Technical details**, closed until opened: line id, path, checksum, write
  id, and the line as the file holds it.

Ids, versions and trust labels are never needed to read the panel; each sits
in a closed disclosure after the facts it backs. The panel states what the
record holds and gives no reasons: a list of what was served to a session is
not an account of why a line was written.

1. **Author.** Who wrote it and what kind of writer that is, and apart from
   that, whom they acted for and through which agents. Whether the server
   proved the identity, applied it, or took the name from the note. In "Author
   record": the full chain, each agent's owner, model and harness with their
   trust labels, identity trust, author id, origin (`record` or `implicit`).
2. **Evidence.** Only what the line cites: each `src:` source with Open
   source, or "Source unavailable" when it does not resolve; the unsourced
   marker if present; each `code://` anchor as a link, with drift in words, and
   in a disclosure its basis, pinned and head commit.
   Below them, **Trace to recorded origins** (issue 879) follows the citations,
   anchors and endorsements of the line, and theirs, by the rules of
   `examples/source-lineage`. It asks the server for nothing until it is
   pressed, and can be cancelled. It says how many citation paths lead to how
   many recorded origins: one source note, one file or one whole commit is one
   origin, however many paths, spans or versions lead there. Each origin is
   closed and opens to its paths, every step a link to the line, the source or
   the pinned code. Paths to one origin repeat it and are never called
   confirmations, and separate origins are not called independent. What was
   only served is not followed. A trace makes at most 64 `links`,
   `read` and `search` calls, and one of the session at its end, and goes at
   most 8 steps deep. It searches only for the notes of a file name, where a
   citation goes by that. The answer says "Incomplete", and where it stopped,
   when a citation does not resolve, goes round in a circle, changed on the way
   or passes a limit, and when its name is that of several notes, unless one of
   them alone is a source. It errs to that side where a closer look could tell
   them apart: by a line id that one of them has, when the name is the path
   of another note than the source, or when the title of a note comes after
   the first 50 lines, which is all it reads for a title. When the vault has
   closed in the meantime, nothing of the trace is shown.
3. **Time.** Observation date, written date, `@effective` range, and the
   range the line is current (`valid.from` to `valid.to`). For a replaced
   line: an end of its own is "at the latest", as is the start of one
   replacement when another's is not known; an undated replacement is
   "until a newer line replaces it", one replaced before it would start was
   "never" current, and one replaced the day it started was current "on" that
   day "only", or "at most" when another start is not known. It never
   contradicts the sentence above.
4. **Replacement.** The `[supersedes]` / `superseded_by` chain, oldest
   first, each step a link to that line by its words, with its author and
   dates, at most 20 steps with a control to load more. Unresolved pointers
   say so.
5. **Cited by.** Lines that point at this one, including endorsements and
   contradictions, from `links` with `direction: "in"`.
6. **Served to the session.** Evidence edges from `links` `kind:
   ["evidence"]`, without what the line cites; another part or version of a
   cited file is listed and marked so. It says that the server sent
   these to the writer's session before the line was written, and that nothing
   records whether they were read or used. Only notes the viewer may read are
   listed. The page says nothing, not even a count, about read-set entries
   the viewer cannot read.

With no line selected, the column says "Select a line to see who
wrote it, on what evidence, and what replaced it." When the note has none, it
says that instead.

**The text of a note** (issue 637). A source has no observation lines, and a
note may hold only paragraphs. The note column then shows the file as it is,
read-only, with line numbers. A search result in a source opens with the
matching line marked and in the middle of the window, or at its start when it is
taller than half the window, and a sentence above the text names the line. If the note is no longer the version that was searched, no
line is marked and the page says so. The text does not follow `as_of`, and says
that too. When the size limit shortens an answer without observations, the page
reads on from the first line it does not hold whole. What stays left out (a
single line over the limit, say) is said to be. Resume is off, with the reason: there are no
observations to hand over. If observations are written while the text is shown,
their list comes above it.

Actions on the selected line, when `as_of` is Now and the line's vault is
in the session's `vaults.write`: one replacement action, Endorse, and New
observation.
The replacement action is labelled Supersede when the line is `#inferred`
or `#hunch`, and Correct otherwise, including when the line has no
provenance tag. When the vault is read-only, those controls stay visible,
`aria-disabled`, with the reason "You can read this vault and cannot
write to it." On a source in a vault the person can write, New observation is
off in the same way, on any day: "Sources are read-only here. Write in a note
outside sources/ and cite this one there." Section 8.4 specifies the writes.

If `read` returns `truncated`, the inspector loads the next span with
`lines` set from `next` until the note is complete or the person stops.

`j` and `k` move the selected line. The URL `line` updates.

### 8.4 Human edit and curation

The UI writes only as the signed-in human. Every observation it sends has
`provenance: "stated"`. The composer never offers `#inferred` or `#hunch`.
The server enforces the same rule on `/api/note_append`: it refuses the
write unless the caller is a chain of one, `person:<name>`, refuses any
other `provenance` with `invalid_argument`, and ignores any `model`
field. `exograph ui` starts only as a person. The composer heading reads
"Writing as person:<name>" and shows identity trust. When trust is
`local`, a line under it says the server applies that identity and does
not prove it.

Browse calls and write calls do not share a read-set. `POST
/api/session/new` returns a session id. The page sends it as
`Exograph-Session`. With no header, the call uses one read session per
token. Opening a composer creates a write session, which first reads the
target note and any source the person opens from the composer. The
server ends that write session once its `note_append` has written. After a
refused one the page ends it. Cancel sends `DELETE /api/session/<id>`. A write session also ends after five
minutes without a request. The session belongs to the credential that
opened it; another credential gets `404`. Each write session has its own
write-log file and counts toward the hosted limit of 32 sessions per
credential line.

**Read whole, then written.** A composer saves only to a note it has read
to its end: every part `next` leads to, in the write session that will
write, all at one checksum, which is the `expected_checksum` it sends. Each part
has to start where the one before it ends. A note that changes on the way is read from its start again. Until then the
submit button is `aria-disabled`, its key does nothing, and the reason
beside it says that the note is being read and how far. When a part cannot
be read, the button stays off, the page says so and offers to try again.
A part is never taken for the whole, however often it was tried. A session
that ended answers `not_found` too, so a read that took longer than a
session is sure to last is done again in a new one before the note counts
as missing. If that one may have ended too, the note could not be read. The
draft is kept throughout.

Whatever that text holds that the person has not answered for is shown
beside the draft before they can submit:

- After a submit that did not go through: every line added or removed
  since the note was as they saw it when they pressed submit.
- When a replacement opens: every line in the note that replaces the
  original already, also when one was known before.
- On a submit: every line with the same words and category as the draft that
  is not on the screen yet, once for every wording that is submitted.

Submitting again is the answer to what is shown, and to nothing later: a
note that changes once more is compared once more. If the line to replace
or endorse is no longer in the note, nothing can be submitted.

**New observation.** Fields: vault (writable vaults, default the caller's
private vault), note path, category, text, evidence. Evidence is one of:
one or more sources under the target vault's `sources/` (title, optional
`at`), one or more `code://` anchors typed into the text, or an
unsourced marker whose "where" the person fills. The source picker lists
only that vault's `sources/`. Optional: observation date, `effective_from`,
`effective_to`. When the path is entered, the page calls `read`. If the
note exists, the composer keeps its checksum and disables title and type.
If `read` returns `not_found`, the composer switches to create mode and
asks for `title` and optional `type`. An existing note sends
`expected_checksum`. A new note omits it.

**Correct and Supersede.** These are the same write. The button is
labelled Supersede on an `#inferred` or `#hunch` line, and Correct
otherwise. Both append a `[supersedes]` line in the original line's own
vault and note, with that note's `expected_checksum`. The category is
fixed to `supersedes`. The draft text is the original line with the
category, `@effective`, provenance tag, stamp, `src:` citations and their
locators, the unsourced marker, and the trailing observation date
removed. `code://` anchors and wiki links stay, except that when correcting
a correction, the draft drops its earlier replacement pointers. The draft must include
`[[<Note Title>#^<line_id>]]`. The original category is shown for
reference. Evidence from the original line is offered unchecked; the
person must confirm it. Append stays `aria-disabled`, with the reason,
until the line has a source, a `code://` anchor, or an unsourced marker.
The original line is not edited.

**Endorse.** Opens a composer whose category is fixed to `endorsed`. The
draft text must include `[[<Note Title>#^<line_id>]]`. Evidence follows
the same rule as a new observation. Append stays `aria-disabled`, with
the reason, until the line has a source, a `code://` anchor, or an
unsourced marker.

Every composer shows a preview of the line the server will stamp, with the
stamp shown as "you, today" because the server writes the stamp. Submit is
`Cmd+Enter` or the Append button. Each field has a visible label. A failed
field sets `aria-invalid` and is linked from the error summary.

Errors:

- `stale_checksum`: read the whole note again, keep the draft, show what
  changed, and ask the person to submit again.
- No answer, or one that does not name the line it wrote: say that it is not
  known whether the line was written, and read the whole note again. Submit
  is off until that is done. If the note changed, show how, and say when it
  now holds the draft's words. If it did not, the draft can be sent again.
- `invalid_line`: show `reason` next to the field.
- `invalid_argument`: show the server's message next to the field. Text
  longer than 2,000 characters is refused before submit.
- `refused`: say the vault cannot be written.
- `not_found`: the note or vault is gone, or was never readable.

A write does not update the index immediately. The page sends
`note_append` at `detailed`. After success, the inspector renders a
provisional row from `AppendResult.text` and `written[].line_id`, marked
"Appended (indexing…)", and focuses it. For a replacement, the original
line shows "Superseded (indexing…)". The page re-reads once a second,
for up to 15 seconds, until the new line id appears and, for a
replacement, `superseded_by` includes it, then clears the pending mark.
The atlas adds the line without moving other notes. If the index has not
caught up after 15 seconds, the pending mark stays and a Retry control
re-reads. `exograph ui` takes the indexer lease the same way `serve`
over stdio does. If another process holds the lease, the page still
waits for that process to index.

Hand-editing Markdown is not offered. The UI never presents a raw editor
for a derived note.

### 8.5 Agent Activity and Review Inbox

**Activity** is a chronological list of recent AI writes, newest first.
`search` orders hits by score and filters notes by the line's own date,
so it cannot produce this list. Activity loads from `GET /api/activity`,
built from the catalog `write` table, so abandoned write-log entries are
left out, filtered to vaults the caller reads, ordered by write time,
paged. Each row: time, agent, chain, vault, note, category, provenance,
and the line text. Filters: agent, vault, provenance, date.

A row opens the inspector on that line, and so does "What it had read": what
was served to the session is the Why panel's last section.

A write made while the page is open joins the list: the page reads the
rows it shows again, as section 8.6 says of a page left open, and keeps
them on screen meanwhile. Activity rows are not built from the event,
because the event carries no line text. A second tab, Trace, lists every
tool call. Section 8.6 covers the live path.

**Review Inbox** is the triage queue. Three groups:

1. Defects: observation lines with no provenance tag, or with no evidence.
2. Drift: anchors whose drift is `changed`, `gone` or `unresolved`.
3. Unreviewed inferences: `#inferred` and `#hunch` lines with no
   `[endorsed]` or `[supersedes]` pointer at them.

The inbox loads from `GET /api/review`, filtered to vaults the caller
reads. The server returns defect lines, lines whose anchors have drifted
and are not cleared by the rule below, and `#inferred` or `#hunch` lines
that no readable `[endorsed]` or `[supersedes]` line points at. The
sidebar badge is the length of that queue, not `status.vault.drifted`,
which counts anchors. Each item shows the line, the reason, and Open.
Endorse, Dismiss and the replacement action are offered only when the vault is
writable. Opening an action creates a write session, as the composer does
(section 8.4). The page sends that id as `Exograph-Session` on
`POST /api/review/draft` and on `POST /api/review/accept`, `/dismiss` or
`/correct`. The draft gives the checksum and the draft text. Before a
write after four minutes without a call, or after the server answers that
the session has ended, the page opens a new write session and drafts again
in it. The person's text is kept. A changed checksum is shown as a stale
draft to submit again. The
replacement action uses the same label rule as the
inspector: Supersede on an `#inferred` or `#hunch` line, Correct
otherwise, including when the line has no provenance tag. A defect or
inference leaves the queue when a later line endorses or supersedes it.
A drift item leaves when a later `[endorsed]` or `[supersedes]` line
pointing at it carries a `code://` anchor to the same target whose drift
is `none`. Otherwise it leaves only when a replacement supersedes it.
This rule is read from the vault, so rebuilding the index does not bring
a cleared drift item back. The original line stays in the note; the
inbox hides it once the queue rule is met. After a write, the item stays
until the index catches up, as section 8.4 describes.

Empty inbox: "Nothing to review. Defects and drifted anchors will land
here."

### 8.6 Live neural firing and the trace drawer

M4. Live is off by default. The atlas gains a Live toggle (`l`,
`aria-pressed`). When on, the page reads `GET /api/events` as a `fetch`
stream with the `Authorization` header. It does not use `EventSource`,
which cannot set that header. Each event is a tool call the server
recorded. A streaming tab paints the event within 500ms of the call
finishing. See "Several tabs" below for when the page polls instead.

When the viewer's chain is a single identity, an event is delivered only
when that identity equals the caller's first identity, or the viewer is
`person:P` and an agent in the caller's chain is owned by that person
and the chain starts with that agent. When the viewer's chain is longer
than one, an event is delivered only when the event's chain equals the
viewer's chain. Sharing a team-owned agent is not enough. Places in the
event are cut to the viewer's current read reach. `note_append` text and
`unsourced` are never recorded, only the count of new lines. Any other
event is omitted: no
grey pulse, no tool name, no time. A write into a vault the viewer reads
may include the new line ids. A refusal is shown only for a call the
viewer is allowed to see. Before each batch of events it reads from the
file (at most 256, read and cut together), before any event once its last
check is a second old, and at least at every 15s heartbeat, the server
checks the credential, its parents, the chain and the reach again. On
failure it ends the stream, and the page treats that as `401`. Reach cuts
use the reach of a check at most a second old: when it changed, what is
queued is read and cut again.

Every server process of the root appends its calls to one SQLite file,
`index/events-v1.sqlite`, mode 0600, beside the catalog and not part of it
(`src/mcp/events`, decision note 2026-12-21-live-activity-events). It keeps
the newest 1,000 events of each session and 5,000 in all, none older than
24 hours, and holds no note text. `seq` is the file's own increasing key, so
events of every process are in one order with no merge. The UI process
looks at the file every 50ms while anyone watches, and at once for its own
calls. `rm -rf index/` loses live history only; vault data is untouched, and
an open stream is told `reset` and starts over with the new file.
Recording does not wait on the UI or on the file: a call hands its event to
a recorder thread and returns. Each subscriber reads the file at its own
pace from its own cursor, so a slow one holds at most one batch in memory
and misses only events pruned before it read them, which it is told about
(`gap`). `GET /api/trace` gives the same events, cut the same way, newest
first and paged back by cursor, for the Trace tab's history; its `newest`
cursor is where `GET /api/events?from=` picks up with nothing missed or
twice. The stream's 500ms budget runs from a stdio or HTTP call finishing
to the first paint.

Event fields: `seq`, `t`, `session`, `tool`, `ok`, `ms`, `transport`
(`stdio` or `http`), optional `via` (`ui` when the call came through this
inspector's API), optional `chain`, optional `client` (the name and version the
client reported), optional `error` (`code`, and `message` only for a viewer
with the call's own chain),
optional `args_summary` (query or target, cut to 200 characters, and
shown only to a viewer who reads every vault the call named or, for a
search, covered), optional `counts` (`hits`, `edges`, `lines`),
optional `subject` and `touched` (kind, vault, note, line id, rank,
repo, path, symbol), optional `write` (vault, note, new line ids).
`links` sets `subject` to the note or code place the call started from.
The viewer's own calls with `via: "ui"` are hidden from Live and the
trace unless the person turns on "Show my own calls". Anyone else's calls
through the API (an agent holding a token, say) are always shown. A heartbeat comment is sent every
15s.
Each event's SSE id is its cursor, `<epoch>-<seq>`; `Last-Event-ID`
resumes after it when that event is still kept. Besides `event: call`, the
stream sends `event: reset` (the file was made anew), `event: gap` (events
were pruned unread) and, before it ends because the viewer may no longer
watch, `event: denied` with the error body. Counts are recounted over what
the viewer reads, and search ranks renumbered, so nothing betrays a cut.
Live pulses are capped at 3 per second in any one region of the atlas.

| Tool | Atlas |
|---|---|
| `search` | Hit notes pulse `--firing` for `--duration-live` |
| `read` | The note or code reef glows |
| `links` | Traversed edges animate from the subject to each target |
| `map`, `symbol`, `history` | The reef or note involved glows |
| `note_append` | The new line grows in its note; trails run back to evidence nodes from `links` `kind: ["evidence"]` called as the viewer |
| refused | A short mark at the caller, with the server's message in the drawer, only when the viewer may see that call |

While Live is on, the map tells each call once (`ui/src/atlas/liveOverlay/`):

- A new note and its links bloom when the index has them. A write to a note
  the map has takes a ring. A link that both a write's evidence and that
  bloom could draw is drawn by whichever comes first.
- A numbered badge stands where each agent made its last call, for 8
  seconds. It says that a call was made there, not that the agent is
  running.
- When a live write endorses a claim from a source the claim did not have,
  the claim's note takes a ring for each separate origin. The page asks
  `links` and `read` for this as the viewer, says "Reinforced by 2 separate
  origins", and never that the claim is true. A claim whose records could
  not all be read is not marked.
- A replay has the map to itself, under the label "Replay of recorded
  calls". It asks nothing of the server and moves no badge.
- Calls that come late after a lost connection are listed and not played.
- "Live: …" at the top of the map opens the same in words: who was seen
  (with Follow, which moves the map only when pressed), the reinforced
  claims and why, and the calls.

Choosing a session or "Show my own calls" starts all of it afresh, and
turning Live off ends it. The map offers no preview of writes that nobody
made.

The Live Trace Drawer docks at the bottom, collapsed by default. Collapsed,
it is a 40px handle with the latest visible call in one line: tool,
target, result counts, time. Expanded, it is a `role="log"` list of the
session's steps, named by agent as well as colour, newest at the bottom,
with `aria-live="off"`. Announcements use the throttled polite region.
A Pause control stops the list from following new steps; new steps still
arrive and a count says how many are waiting. Clicking a step focuses its
places on the atlas. Replay plays the selected session's steps 400ms
apart (800ms after a write). Replay does not call the tools again; it
redraws recorded events.

stdio and HTTP agents both appear, because the server records both.

**Several tabs.** A hidden tab gives up its stream and resumes from its
cursor when shown. Several windows can be visible at once. To keep a
connection free for searches and other requests on HTTP/1.1, the tabs
use Web Locks on the UI origin. Five visible tabs can listen continuously.
Other tabs, or all tabs where Web Locks are unavailable, check the trace
once a second until a stream is available. The drawer says so. This
also applies behind HTTP/2 proxies. Each tab sends its own token and
keeps its own cursor. Calls still available on return from a hidden tab
appear as history in the trace drawer. As with the initial history, the
map's Live panel leaves them out and the display does not play them.
A resumed stream reports pruning from its last cursor, even if only
calls filtered out for this viewer were pruned.
Trace pages alone cannot distinguish pruning from calls filtered out for
the viewer, so the drawer warns that older calls may be missing while
polling. A hidden tab learns of a revoked credential on its next request,
which can be when it is shown again.

**A page left open.** An assistant in another window writes while the
page is open, so no view goes on showing what it read before the write.
The frame listens on every view, whether Live is on or not, and
it tells the views to read again:

- after each successful write it delivers once the stream is open,
  whatever the drawer lists (a paused list, a chosen session), and after
  a write of the last 15 seconds in the history loaded before that,
  which the index may not have shown a page opened just after it;
- when the stream may have missed one: after `gap`, after `reset`, and
  when a lost stream opens again;
- when the window gets the focus or the tab is shown again. This covers
  writes the stream does not deliver: another person's into a shared
  vault, and the viewer's own from another tab unless "Show my own
  calls" is on.

A write does not reach the index at once (section 8.4), so the views read
250ms, 2s, 6s and 15s after a write, and once, 250ms later, for the other
reasons. These readings are at least a second apart (section 12). A
hidden page reads nothing, and reads once when it is shown again. A write
the index takes longer than 15s to show is read at the next of these
reasons.

A reading is quiet. What the view shows stays until the answer arrives,
there is no loading state, and a reading that fails changes nothing on
screen and shows no error. (The Atlas keeps a `Retry-After` for all its
requests, spec 9, so a vault opened within that time loads only after
it.) An answer that says what is shown already changes nothing
the person sees. Selection, the row of a list the person moved to, scroll
position, filters, an open dialog and anything typed stay as they are. A
view reads nothing again while its first answer is still on its way,
which brings the news itself, or while it shows a failure: Retry stays
the person's, and a `Retry-After` delay is kept. When a reading itself is
refused with `Retry-After`, no view reads again before that time. A
reading that comes while the view's earlier one is still on its way is
left out, so a slow answer is not started over for as long as writes go
on landing.

Where a view holds its readings (a composer, a Resume draft in use), a
reading of the note or the list already on its way when the hold begins
is called off, and one reading follows when the hold ends, in the
schedule like any other. A composer closes with its write. A Resume draft
can stay in use for as long as the page is open, so once a reading has
been left out the Inspector says beside the draft: "This note may have
changed since it was read. Reading it again clears the draft if it has."
with the action Read again. It says so until a reading has landed. That
reading is the person's: the button is busy while it is on its way, a
failure of it is said in the same place, and after a `Retry-After` the
button waits that long. When it lands the focus goes to Resume.

| View | Read again |
|---|---|
| Atlas, and the welcome page of an empty memory | The overview, then each vault drawn; the selected note's lines and links. The first note ends the welcome page. |
| Inspector | The note, as far as it was read: a note the person stopped stays stopped. A line that was replaced says so, and the new line is listed. Nothing is read under an open composer or a Resume draft that is unfolded or edited; one reading follows when they close, if one was left out. The paged lists of a line's links are not read again. |
| Search | The search shown, as many pages as were read. The field is not touched, and the selected hit stays selected when a new hit ranks above it or its file changed. |
| Activity, Review | As many rows as are shown, a page at least and 200 at most; a new row joins at the top and the rows it pushes down stay. Review's counts and its sidebar badge. The inbox reads nothing under an open composer, and once when it closes if a reading was left out. |
| Status | The counts. |

The Briefing is not read again by itself: a reading of a project is many
calls and settles the day of the last visit, and a new reading of the recap
could restart a replay. Their Read again controls stay. At each of these
moments the page asks only which vaults the person may read now. When that
changed, what it showed of the old ones goes at once and it reads again.

If the event stream drops, the drawer says "Live connection lost" and
retries with backoff of 1s, 2s, 4s, up to 15s. The atlas stays usable.

Until M4, Live is hidden and Activity uses `GET /api/activity` only.

### 8.7 Status, sign-in, starting, unreachable

Status calls `status` at `verbosity: "detailed"`, because concise lists
only repositories that are behind. It shows: actor and chain, mode,
identity trust, vaults read, vaults write, server version, schema,
indexer role, organisation, note counts, defects, drifted anchors,
rejected authors, entries left out of the index, and each repository's
indexed commit and lag. Refresh re-calls `status`.

"Left out" is `vault.skipped.oversize` plus `vault.skipped.unreadable`
(contract 3.2). Above zero it is in the warning colour, and under the
numbers the card says that Search and the Atlas do not show what is left
out, with one line for each reason whose count is above zero: notes
larger than 8 MiB, and entries the server could not index. The latter
can include symbolic links, unreadable notes, folders or write log files,
and notes or folders with a backslash or invalid UTF-8 in the name
(contract 7.8 row 107). The card suggests copying the notes or folders
into `sources/` in the vault. `status` gives counts and no names, and so
does the page.

A ref whose entry has `sync_error` (contract 7.8 row 106) reads "sync
failing" in the warning colour in place of its lag, whatever the lag is.
Under the repository's name, on the first of its refs, are the message
and "Failing since" with the time in the reader's zone. "Not checked
yet" is only a ref with a `null` lag and no `sync_error`.

Sign-in: the product mark, one heading, one paragraph, a token field, and
Sign in. The field accepts the whole link `exograph ui` printed for this
origin or a credential token. Signing in keeps the requested page. If
the server rejects the token, the form shows an error and an empty field.

Starting: the mark and "Opening the inspector".

Unreachable: the server could not be reached, the message, whether
`exograph ui` still runs, and Try again. Only a call that got no whole
answer says this. When the server answered with an error, the heading says
so over the message of its error body, or over the status when it sent none.

A server that cannot read its `exograph.toml` runs no call and answers
`503` to whoever is signed in. The heading is then "The server cannot read
its exograph.toml", with the reason as `exograph ui` gives it, and that no
restart is needed once the file is corrected. The reason has the line of
the file when it is a TOML error, and otherwise names the table. A hosted
server keeps the reason to its log, and the page says to look there. A view
that is already open says the same in its error state. The composer names
the same cause and says that the draft is kept.

With no repository configured, Status and the Atlas of a local server name
`exograph repo add .` and `--root`. Hosted, they say that whoever runs the
server can add one with `exograph repo add` and a clone URL.

### 8.8 Setup

Choose one operating system and one assistant. Check the existing registration
against this root, person and agent before adding anything. A missing client or
a different registration stops the checklist. The page explains how to undo a
new entry without deleting the notes.

The assistant saves the test decision. Setup only reads it. A detailed `read`
must show the exact stated decision in the requested personal vault and note,
an AI author matching the chosen agent, the two-entry chain from this person
to that agent, and an indexed `write_id`. Until indexing catches up, check
again without repeating the write. A verified line opens in Inspector.

### 8.9 Briefing

First what changed in the whole memory while the person was away, then what
needs attention in one project since their last visit. The page only reads.
The Atlas stays Home: the Briefing is the view beside it.

**While you were away.** The recap covers every vault the person reads, from
the last recap they marked as seen to now. A first one covers 24 hours. It
shows four counts: new notes, observations, new connections and contributors.
A count that could not be made says "Unknown", never 0, and a sentence says
why: a first visit has no earlier listing to compare with, the readable vaults
changed, or the reading was cut short. "Nothing changed while you were away" needs a complete reading and a
recap to compare with. Observations and contributors come from agent writes
alone. A new note or connection is the difference of two listings, so the page
gives it no time and no author. A write that was indexed after the last recap,
though made before it, is listed as late and not counted.

- "Watch your brain grow" plays the changes on the map (at most 15 seconds).
  Then the button says "Replay", and "Skip the replay" closes it. Both ways to
  start it first move the page as far as it takes to see the whole picture and
  the player's buttons, or the picture alone in a low window. With motion
  reduced it opens on the outcome and goes from burst to burst when asked.
- Each line, new note and new connection has "Inspect source", which opens the
  Inspector on it.
- A line that a later one replaced is marked "superseded", and the words of the line that
  holds instead stand under it with a link, whoever wrote that and however far down it
  comes. A line whose replacement could not be looked for says so, and so does the card.
  The counts are whole without that, so such a recap can be marked as seen.
- "Mark as seen" alone moves the start of the next recap. Opening the page,
  watching, leaving in the middle and a reload do not. An incomplete reading
  cannot be marked as seen.

**Look further back.** Under the recap, once a project is chosen, two buttons
open one optional part each, over that project. Neither opens by itself, and the
replay stays the page's one primary button. The open part is in the address
(`show`), so Back from the Atlas or the Inspector finds it open. To open or
close one is no step of Back.

- "Rediscover something older" shows at most one older line a day, with the
  reason it may matter now, and the follow-ups, themes and gaps behind a button
  of their own. On a day without such a line there is one sentence and no card.
- "Review a week or a year" is the private recap of a period: decisions, and
  lines that replaced another, each with every line behind it. Decisions and
  replacements are taken from `#stated` lines on the day they were written down.
  An open objection stays with the claim it speaks against. A public picture is
  made only when asked, holds none of the recap's words, and is seen before it can be saved.

Both have the page's viewer, project and day, which is the reader's day and moves
on at midnight. What the person leaves out of the older lines (a note, a folder,
a topic) is left out of the review and of the picture too. The review says that
not all is covered then. Neither writes to a vault. When the vault is no longer
readable, both leave the page with the project.

**The project.** What needs attention in one project since the person's last
visit. A project is a vault or one folder of it.

Four groups, each a list of lines:

1. Changes: `[decision]` and `[supersedes]` lines that were written down, or
   started or stopped applying, in the window.
2. Unreviewed inferences: this project's part of the Review queue.
3. Open questions: `[question]` and `[contradiction]` lines nothing replaced.
4. Stale evidence: a drifted code anchor, or a cited source that is missing.

**Write time and effective time are never merged.** Every item shows both,
labelled "Written down" and "Applies", and a change says in a sentence which of
them falls in the window:

| Written down | Applies | The item says |
|---|---|---|
| in the window | from before it | Added late: it applied all along |
| in the window | from a day in it | New |
| in the window | from a later day | Starts later |
| in the window | no date | Written down |
| before it, or unknown | from a day in it | Now in effect |
| any of the above, or until a day in it | ended by today, with no replacement | Ended |
| any of the above, or until a day in it | ended by today, replaced by a line that is not among the changes listed | Replaced, with a link to that line |

Write time decides first. A line with no stamp whose effective range does not
touch the window is not placed: it is counted under "cannot be placed in
time", neither listed as new nor passed over as old. So is a line whose stamp
names only a month or a year around the window's edge. A replaced line is told
under its replacement where that is listed. Whether a line still applies is
what the Inspector says of it (8.3), not its dates alone: the server keeps a
line's own end when a replacement starts before it, and the day it stopped
applying is then the start of that replacement, where it was read. Where it
was not read, the card says so, and that the line may still apply. A line
whose replacement was read and starts on a later day still applies: it keeps
its own card, and the replacement's card says "Will replace". The window starts on the
day of the last visit, that day included, because write time is a day. On a
hosted server, whose day may be behind the browser's, it starts a day earlier;
a server started with `exograph ui` is taken to share the browser's day.
With no remembered visit it starts yesterday. `since` in the address overrides
it.

**Coverage is stated.** The page reads the project's notes whole, within
budgets, because no route selects a person's lines by write time. Whatever it
did not read (a budget, a failed call, a shortened answer, a queue longer than it reads) is
listed in a Coverage box that says "Incomplete." The groups that could be short
show "N or more" and never an empty state. The box also lists what the API
cannot tell at all. "Read every note" lifts the note budget.

**Onward.** Each item links to its line in the Inspector ("Open evidence"), to
the Atlas on that note, and to the Review queue when it waits there. The page
header links to the Atlas on the project. The last item opened is shown first
on the next visit ("Where you left off"), with the same links.

**Pins and seen marks.** A person pins a line to keep it at the top, and marks
an item as seen to fold it away. A seen mark on a change is for where the line
was in its own life, so a line seen while it "starts later" is listed again when
it takes effect, and the mark holds while only the window moves. These,
the day of the last visit and the last item opened are kept in the browser's
`localStorage`, per signed-in identity, as references only: vault ids, note
paths, line ids and days. No note text and no token is stored. The last recap
marked as seen is an entry of its own, `exograph.recap:` and the viewer: its
time, the readable vaults, and the note paths, links and recent write ids that
the next one is compared with.

The optional parts keep entries of their own, for each person too:
`exograph.briefing.rediscovery:…` (which older lines were offered, on which day,
and what was snoozed, dismissed or left out, as references),
`exograph.briefing.themes` (topics and gaps that were left out or dismissed: a
topic is one or two words of the notes, the only words that are stored) and
`exograph.milestones` (the highest milestone of each kind that was shown). The
page says what it keeps and has a button that removes it all.

The visit day moves on once Changes was read whole. After a reading that was
short of changes, or that failed, the start of its window is kept, and no later
window starts after it until one is read whole.

Keys: `j` and `k` move through the items, `Enter` opens the focused item's
evidence.

## 9. Empty, loading and error states

Every view uses the same three patterns. Loading is a `role="status"`
region with a visually hidden label and static skeleton bars (pulsing only
when motion is allowed). Empty is a heading, one sentence, and at most one
action. Error is `role="alert"`, the server's message, the error code, and
Try again when a retry can help.

| View | Empty | Loading | Error |
|---|---|---|---|
| Saved view | Missing items get a dismissible notice. | "Opening saved view…" | Back to Atlas, plus Try again when a retry can help. |
| Changes in a saved view | "No checkpoint yet." and how many entries the view holds, or "Nothing changed" when all of it was read. What was not read is listed. | "Checking this view…" | Alert in the region, plus Try again when a retry can help. Nothing is compared. |
| Atlas | A memory in which the server counts no note, source or unreadable file: "No notes on the map yet" over the map, or beside it when there are repositories to explore, with a prompt for the assistant, where the note will be, and a sample (`ui/src/atlas/onboarding/`). The first note ends it for good, without a reload, and is selected if its write was seen live and that does not cover the map. While these steps are shown, the toolbar, the search field, the vault bar, the dates and the line under the heading are away, so that the prompt and Copy prompt are in sight without scrolling (issue 810). They stay if the person has been in one of them, if Live firing is on, or if the address names a note or a source. On a past date: "No notes on the map at this date" and Back to now. With unreadable files: "No notes you can read yet." Action: New note, if the caller can write. With sources and no other note: "3 notes in sources/ are ready to search." and Open Search too. Until they are counted, or if they cannot be: "No notes on the map yet." | "Loading the atlas" over the canvas, until `/api/graph` returns. | Banner above the canvas; the last good map stays if there is one. With no note on the map, the panel over it tells of the failure instead, unless the index cannot answer yet or code is open over the map. |
| Atlas repositories | "No repository is configured", and the command that adds one (8.7). One without an index is listed as "not indexed yet". | "Loading the repositories". | Alert in the list, with Try again; the vaults stay. While the server fails or asks for time: "The repositories are listed once the server answers." |
| Atlas code | A directory or file with nothing in it says so. A file without symbols shows its text. Unknown place: "Not in the code index". Repository without an index: "Not indexed yet". | "Loading the code" in place of the tiles. | Alert in place of the tiles; the breadcrumb stays. Linked notes and references fail on their own. |
| After a write | n/a | "Superseded (indexing…)" on the original line, re-read for up to 15s. | Pending mark stays, with Retry. |
| Search | No query: "Search notes, code and history." Query with no hits: "No hits for <q>." plus the vaults searched. | "Searching" in the results region. Previous hits stay until the new answer arrives. | Alert above the results. |
| Inspector | No note: "Pick a note to inspect." Action: Open Search. Unknown note: "That note is not in a vault you can read." No line selected: the lineage sentence in 8.3. | "Loading the note". | Alert in the note column. |
| Composer | n/a | Append button shows "Appending" and is disabled. | Alert in the composer; draft kept. |
| Code reader | "This span has no citing notes." | "Reading the span". | Alert in the pane. |
| Activity | "No agent writes yet." | "Loading activity". | Alert above the list. |
| Review | "Nothing to review." | "Loading the inbox". | Alert above the queue. |
| Status | n/a | Skeleton cards. | Alert above the cards; Refresh remains. |
| Setup | “No test note yet” for `not_found`. | “Reading the test note” below the check button. | `not_indexed` asks the person to check again after indexing. Other errors use the shared alert with retry. |
| Live | "No calls yet. Live firing starts when an agent uses this memory." | "Connecting to live activity". | "Live connection lost", with Retry. |
| Trace | "No steps in this session." | Same as Live. | Same as Live. |
| Sign-in | n/a | "Opening the inspector". | Rejected token, or unreachable, with Try again. |
| Atlas filters | "No notes match these filters", over the map. Action: Clear filters. Never a suggestion to save one. | n/a | n/a |
| Search on the map | "No notes match “<q>”." plus the vaults searched, that the field searches notes only, and Find code with the same words. Action: Clear search. With pages still to read: "No matches for “<q>” so far." and Look further. | "Searching the memory…" | Alert under the count, with Try again. If only some connections failed, the results stay and the alert names the notes. |

`not_indexed` says the index cannot answer yet and offers Retry.
`cursor_expired` restarts the listing from the first page and says so.
A `401` returns the tab to sign-in. `ambiguous` opens a picker of the
candidates the server returned, each named by vault and path; the page
does not add candidates of its own. `403` and `refused` show the server's
message. `429` shows the message and enables Retry after the
`Retry-After` delay. `503` says the server is busy and offers Retry, or
that it cannot read its `exograph.toml` (8.7).
An invalid `as_of` is handled as in 8.1.

## 10. Reduced motion

When `prefers-reduced-motion: reduce` is set, or the person turns motion
off with the Motion switch in the keyboard-map dialog (stored as
`exograph.motion`, values `system`, `reduce`, `full`):

- Durations are 0ms. The palette and drawers appear without translation.
- Atlas fly-to jumps. Pan and zoom still follow the hand; only the
  animated camera is removed.
- Live firing does not pulse or travel along edges. Hits, reads and writes
  take a static `--firing` outline for 2s, and the trace drawer still
  lists the step.
- Skeleton bars do not pulse.
- The scrubber jumps between ticks.

Nothing in the product depends on motion to be understood.

## 11. Screen reader labels

- Each view has one `h1`, matching the sidebar title.
- Nav landmark: "Views". Current link: `aria-current="page"`.
- Palette: dialog name "Command palette"; input name "Search commands,
  views and notes"; list name "Commands".
- Theme switch: radio group "Theme".
- Atlas tree: `role="tree"`, name "Vaults you can read". Each vault and
  folder is a `treeitem` with `aria-expanded`, `aria-level`,
  `aria-setsize` and `aria-posinset`, owning a `role="group"` of
  children. A vault is named "<id>, <n> notes". A note is named
  "<title>, <n> lines, <vault>". A selected note's relations are listed
  as "<type> <target title>". Citation glyph: "Cites a source". Code
  glyph: "Anchored to code". Drift: "Code anchor changed", "Code anchor
  gone", or "Code anchor unresolved". The tree may be virtualised.
- Search and Review results are a list of links. The inspector line list
  is a listbox with `aria-activedescendant`. Options contain no links.
  Code anchors are links in the Evidence section.
- Trace log: `role="log"`, `aria-live="off"`.
- Below 1100px the inspector drawer is modal and traps focus.
- Every control has a hit target of at least 24 by 24 CSS pixels.
- Atlas repositories: list named "Repositories"; the search form is "Find code".
- Atlas code: `nav` named "Code path"; the tiles are a list named "In <directory>"
  or "Symbols in <file>"; the panel has regions "Linked notes" and "References in the code".
- Atlas toolbar buttons: "Pan left", "Pan right", "Pan up", "Pan down",
  "Zoom in", "Zoom out", "Fit the atlas".
- Filters panel: region name "Atlas filters".
- Search on the map: field "Search notes on this map". The drawn results are
  decorative (`aria-hidden="true"`); the list beside them has regions
  "Matching notes (n)", "Sources (n)", "Code (n)" and "Context notes (n)",
  and each row is a button with `aria-expanded`. Its count is `role="status"`.
- Sources: button "Sources (n)", region "Sources".
- Saved views: "View name", "Pinned notes", "Local bookmarks" and, on
  hosted servers, "View reference". A bookmark's button "Changes in <name>"
  opens the region of the same name; its first line is `role="status"`.
- Live toggle: "Live firing", `aria-pressed`.
- Trace drawer: `role="log"`, name "Live trace". Pause: "Pause the live
  trace". Replay: "Replay this session".
- As-of banner: `role="status"`.
- Why panel: region (below 1100px, dialog) "Why this line". Its heading is
  the sentence of section 8.3. Section headings: "Author", "Evidence",
  "Time", "Replacement", "Cited by", "Served to the session".
- Activity list: name "Agent writes". Review list: name "Review inbox".
- Composer: each field labelled; error summary `role="alert"` linked to
  invalid fields.
- Provenance chips include the word: "stated", "inferred", "hunch", or
  "no provenance tag".
- Author chips include the kind: "human" or "AI", and the chain.
- Scrubber: slider name "View the brain as of", with `aria-valuetext`
  equal to the resolved date or "Now".
- Live region, polite: append success, search hit count, live call summary
  at most once every 2s.
- Live region, assertive: write errors and lost live connection.
- Icon-only buttons have a visually hidden name.

## 12. Performance budgets

Measured on a loopback server, a production build, and a vault of 1,000
notes and 4,000 lines, in a current desktop browser.

| Budget | Limit |
|---|---|
| First load, shell interactive | 1.5s from navigation to the atlas chrome painted and the palette chord working |
| First load, atlas fit view of 1,000 notes | 3.0s from navigation to the fit view drawn |
| JavaScript, shell, compressed | 180 KiB |
| JavaScript, atlas chunk, compressed | 120 KiB |
| Palette open | 50ms from chord to focused input |
| Local interaction (select, facet toggle, drawer) | 100ms to the next paint |
| Search, after the response arrives | 200ms to the results painted |
| Atlas pan and zoom, 1,000 notes | 60 frames a second; p95 frame at most 16.7ms |
| Live event | 500ms from the tool call finishing to the atlas and the drawer showing it on a stream. A tab without a stream checks every second (section 8.6). |
| Scrubber step | 300ms to the redrawn atlas, after the `as_of` answers arrive |

The shell lazy-loads each view. The atlas draws the fit view from vault
counts and loads a vault's notes when that vault is focused or zoomed,
paging the graph until `more` is false. Search debounce is 120ms. The
page holds at most 2,000 notes in memory. Past that it keeps the rest
unloaded until a vault is focused, and says how many notes are not
drawn. A single vault with more than 2,000 notes asks for a folder
filter and draws the notes of the focused folder.
When a linked note is missing from the loaded map, a notice above the
map offers **Open in Inspector** with the same selection. If Atlas reached
the note limit, the notice says how many notes it can load at a time.

A live event must not block MCP calls. The page never polls faster than
once a second except for the event stream.

## 13. Wireframes

### 13.1 Atlas, fit view

```
+--------+----------------------------------------------------------+
| Atlas  | [ Search or jump to...  Cmd K ]              theme  ada  |
| Search +----------------------------------------------------------+
| Inspect| Filters          sea                                     |
| Activity| vault [x] org     .--------.        .--------.          |
| Review | vault [x] team     | org    |        | team/  |          |
| Status | prov  [ ] stated   |  42    |        | platf. |          |
|        |                    '--------'        |  18    |          |
|        |                                      '--------'          |
|        |                                                          |
|        +----------------------------------------------------------+
|        | as of [========|Now]  2026-06-01          [Now] [Live]   |
+--------+----------------------------------------------------------+
```

With one vault that holds notes:

```
| [ Search notes on this map                             ] [Search] |
| org       500 | org · 500 notes                    [Sources (220)] |
|  decisions 111|    .-----------.   .---------.   .--------.        |
|  glossary   41|    | services  |   |decisions|   |runbooks|        |
|  services  157|    | 157 notes |   |111 notes|   |91 notes|        |
| Filters       |    '-----------'   '---------'   '--------'        |
```

Searched:

```
| [ retry budget                           ] [Search] [Clear search] |
| 3 matching notes for “retry budget” in org                         |
| MATCHING NOTES (3)| [Client retries]--cites--(Outage review)       |
|  Client retries   |        |                       |               |
|  Gateway limits   |    <spend_budget>         [Gateway limits]     |
|  Batch import ... |  Not connected to the others                   |
| SOURCES (1) ...   | [Batch import rules]                           |
```

### 13.2 Atlas, note focused

```
+--------+--------------------------------------+-------------------+
| Atlas  |  team/platform                       | Refund window     |
|        |   DECISIONS                          | team/platform     |
|        |    (o) Refund window  " <>           |                   |
|        |     | depends_on                     | The refund window |
|        |    (o) Payments Platform             | is 45 days        |
|        |                                      | [decision] stated |
|        |                                      | human  ada        |
|        |                                      |                   |
|        |                                      | LINES 2           |
|        |                                      |                   |
|        |                                      | [Correct]         |
+--------+--------------------------------------+-------------------+
| as of [================Now]                                       |
+-------------------------------------------------------------------+
```

### 13.3 Faceted search

```
+--------+----------------------------------------------------------+
| Search | [ refund window as_of:2026-11-30                      ]  |
|        | scope notes  prov stated  vault team/platform  drift     |
|        +----------------------------------------------------------+
|        | 12 hits in team/platform, org                            |
|        |                                                          |
|        | notes  Refund window          team/platform              |
|        |        The refund window is 30 days                      |
|        |        stated   human ada                                |
|        |                                                          |
|        | notes  Payments Platform      team/platform              |
|        |        Refunds go through code://...                     |
|        |        inferred AI           drift changed               |
+--------+----------------------------------------------------------+
```

### 13.4 Inspector

```
+--------+-------------------------------+--------------------------+
| Inspect| Refund window                 | ada stated this          |
|        | team/platform  sha256:ab12... | | The refund window is   |
|        |                               | | 30 days                |
|        | [decision] stated             | [decision] stated        |
|        | The refund window is 30 days  | Replaced on 2026-11-28.  |
|        |                               | [Correct] [Endorse]      |
|        | [supersedes] stated           |                          |
|        | The window becomes 45 days    | Author                   |
|        | replaces #d7e2abc9b87a        | Written by ada, a person |
|        |                               | Evidence                 |
|        |                               | Payments sync Open source|
|        |                               | Time / Replacement /     |
|        |                               | Cited by                 |
|        |                               | Served to the session  3 |
|        | [New observation]             | > Technical details      |
+--------+-------------------------------+--------------------------+
```

### 13.5 Composer: Correct / Supersede

```
+--------------------------------------------------+
| Correct line d7e2abc9b87a                        |
|                                                  |
| Category  [supersedes]                           |
| Text      The window becomes 45 days, replacing  |
|           [[Refund window#^d7e2abc9b87a]]        |
| Evidence  src:[[Pricing review 2026-11-28]]      |
| Provenance stated   (fixed)                      |
| Stamp     you, today                             |
|                                                  |
| Preview                                          |
| - [supersedes] The window becomes 45 days,       |
|   replacing [[Refund window#^d7e2abc9b87a]]      |
|   #stated (by:you today) src:[[Pricing review    |
|   2026-11-28]] (2026-11-28)                      |
|                                                  |
|                         [Cancel]  [Append]       |
+--------------------------------------------------+
```

### 13.6 Agent Activity

```
+--------+----------------------------------------------------------+
| Activity| Agent writes                         [agent] [vault]    |
|        |                                                          |
|        | 14:02  cursor-ada for ada   team/platform                |
|        |        [fact] inferred  Retries are capped in code://    |
|        |                                                          |
|        | 13:51  claude-code for ada  org                          |
|        |        [decision] inferred  Ship the inspector in M2     |
+--------+----------------------------------------------------------+
```

### 13.7 Review Inbox

```
+--------+----------------------------------------------------------+
| Review | 3 defects   2 drifted   5 unreviewed inferences          |
|        |                                                          |
|        | DEFECT  no evidence                                      |
|        | Payments Platform  [note] The whole service was read     |
|        | [Correct] [Open]                                         |
|        |                                                          |
|        | DRIFT  changed                                           |
|        | Refund window  code://.../RefundService.check_window     |
|        | [Endorse] [Correct] [Open]                               |
+--------+----------------------------------------------------------+
```

### 13.8 Live firing and trace drawer

```
+--------+----------------------------------------------------------+
| Atlas  |  (o) Refund window   <pulse>                             |
|        |     \____ links ____/                                    |
|        |  (o) Payments Platform  <glow>                           |
|        +----------------------------------------------------------+
|        | TRACE  cursor-ada  search "refund"  4 hits   14:02:11    |
|        |        cursor-ada  read Refund window        14:02:12    |
|        |        cursor-ada  links line 7eb7...        14:02:12    |
|        |        cursor-ada  note_append 1 line        14:02:14    |
|        |                                      [Replay] [Close]    |
+--------+----------------------------------------------------------+
```

### 13.9 Command palette

```
+--------------------------------------------------+
| Search or jump to...                             |
|--------------------------------------------------|
| GO TO                                            |
|   Atlas                                          |
|   Search                                         |
| ACTIONS                                          |
|   New observation                                |
| NOTES                                            |
|   Refunds are open for 30 days.                  |
|   refund-window · team/platform · human · stated |
|--------------------------------------------------|
| Up Down to move    Enter to run    Esc to close  |
+--------------------------------------------------+
```

### 13.10 Status

```
+--------+----------------------------------------------------------+
| Status | You                                                      |
|        | person:ada    local    writes as human                   |
|        |                                                          |
|        | Vaults you read     org  team/platform  person/ada       |
|        | Vaults you write    person/ada  team/platform  org       |
|        |                                                          |
|        | Notes 128   Lines 540   Defects 3   Drifted 2            |
|        | Rejected authors 0   Left out 1                          |
|        | Search and the Atlas do not show what is left out:       |
|        | - 1 note is larger than 8 MiB, the most the server reads.|
|        |                                                          |
|        | Repository                 Ref   Indexed    Freshness    |
|        | example.test/acme/payments HEAD  3c9d0e1f2a up to date   |
|        | example.test/acme/ledger   HEAD  —          sync failing |
|        |   git: authentication failed (check Git credentials)     |
|        |   Failing since 23/12/2026, 19:04:11                     |
+--------+----------------------------------------------------------+
```

### 13.11 Sign-in

```
+--------------------------------------+
| Exograph                             |
| Sign in to the inspector             |
| Each tab has its own sign-in. Paste  |
| the whole link exograph ui printed,  |
| or paste your credential token.      |
| Token  [                          ]  |
|                        [ Sign in ]   |
+--------------------------------------+
```

### 13.12 Narrow layout

```
+--------------------------------------+
| [ Search or jump to... ]      ada    |
| Atlas Search Inspect Activity ...    |
|                                      |
| view                                 |
|                                      |
+--------------------------------------+
```

### 13.13 As-of banner

```
| Viewing lines valid on 2026-06-01. Edges are current. Writes are off. |
```

### 13.14 Composer: New observation

```
+--------------------------------------------------+
| New observation                                  |
| Writing as person:ada   trust local              |
|                                                  |
| Vault     [person/ada]                           |
| Note      notes/refunds.md                       |
| Category  [decision]                             |
| Text      The refund window is 30 days           |
| Evidence  src:[[Pricing review 2026-11-28]]      |
| Provenance stated   (fixed)                      |
| Stamp     you, today                             |
|                                                  |
|                         [Cancel]  [Append]       |
+--------------------------------------------------+
```

### 13.15 Code reader

```
+--------+----------------------------------------------------------+
| Search | payments/src/refund.rs   commit 3c9d0e1f2a               |
|        |                                                          |
|        | Lines 40–42, all of check_window.                        |
|        | The match is on line 41.                                 |
|        |  40  pub fn check_window(days: u32) -> bool {            |
|        |  41      days <= 30                            (marked)  |
|        |  42  }                                                   |
|        |                                                          |
|        | Cited by                                                 |
|        | Notes that cite any of lines 40–42, or the whole file.   |
|        |   Refund window   team/platform   stated                 |
+--------+----------------------------------------------------------+
```

### 13.16 Keyboard map

```
+--------------------------------------------------+
| Keyboard map                                     |
| Character key shortcuts  [on]                    |
| Motion                   [system]                |
|                                                  |
| Cmd K     Command palette                        |
| /         Search                                 |
| ?         This map                               |
| g a       Atlas                                  |
| j k       Next or previous line                  |
| c or s    Replace the selected line              |
|                                                  |
|                                      [Close]     |
+--------------------------------------------------+
```

### 13.17 Composer: Endorse

```
+--------------------------------------------------+
| Endorse line d7e2abc9b87a                        |
|                                                  |
| Category  [endorsed]                             |
| Text      Still the current window, see          |
|           [[Refund window#^d7e2abc9b87a]]        |
| Evidence  src:[[Pricing review 2026-11-28]]      |
| Provenance stated   (fixed)                      |
| Stamp     you, today                             |
|                                                  |
|                         [Cancel]  [Append]       |
+--------------------------------------------------+
```

## 14. Transport and authentication

- Pages and `/api/*` accept an `Origin` only when its host and port equal
  the validated `Host`, and its scheme is `http` or `https`. Any other
  `Origin` is refused. `/mcp` keeps refusing every `Origin`.
- Page assets are served without a token, because a browser cannot send
  `Authorization` on navigation. The `Host` and `Origin` checks still
  apply. Pages hold no vault data.
- The same `Host` check, `401`, `429` and session limits as the HTTP MCP
  server apply to `/api/*` and `/api/events`.
- The local token and the hosted credential travel only in
  `Authorization: Bearer`. The server sends
  `Referrer-Policy: no-referrer`.
- `/api/events` is read with `fetch`, not `EventSource`.
- Content security policy: `default-src 'self'; script-src 'self';
  style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors
  'none'; base-uri 'none'`.
- `GET /api/session` returns the API version, server name and version,
  mode, caller actor, chain and identity trust, the vaults the caller
  reads and writes, and the tools served under `/api/<tool>`.

## 15. Issue 34 acceptance, as the UI meets it

| Criterion | Where this spec meets it |
|---|---|
| Single binary serves the UI | Sections 1 and 14: same origin, embedded assets, loopback `exograph ui`, token after `#token=`. |
| Every UI write is `note_append` with human provenance, `#stated` | Sections 1 and 8.4: the page and the server both require a person chain and `#stated`. |
| Human edit: stated observations, Correct and Supersede | Section 8.4: one replacement write, draft stripped of stamp tokens, `[[Title#^line_id]]`. |
| `/api/*` and `/api/events` match MCP vault rules | Sections 1, 8.1, 8.6 and 14: unreadable vaults are absent; events follow the chain rule and recheck reach. |
| Streamed stdio and HTTP calls under 500ms | Sections 8.6 and 12. |
| Trace drawer and replay | Section 8.6: drawer fields match the event schema; replay redraws recorded events. |
| Time-travel `as_of` | Section 8.1: scrubber, valid time, writes off while not Now. |
| Agent Activity and Review Inbox | Section 8.5 and the routes in section 16. |
| Disposable index loses no vault data | The page stores theme, motion and shortcut preferences, explicit local bookmarks and their checkpoints, and the references of the briefing and its recap (section 8.9), none of them vault data. Event files sit outside the rebuilt catalog. During a rebuild the page shows `not_indexed` and does not treat a cached note as truth. |
| Keyboard, focus, contrast, reduced motion, empty/loading/error | Sections 3.6, 6, 7, 9, 10 and 11. |
| Atlas at 1,000+ notes, Cmd+K, provenance inspector | Sections 5, 8.1, 8.2 and 8.3. |

## 16. Routes the views need

These routes are part of the UI contract. Each is filtered by the caller's
vault reach, the same way MCP is. Answers are at most 256 KiB and may
carry `cut: true`. Errors use the contract error body. `POST /api/<tool>`
returns the tool's result JSON, not the MCP envelope. A tool error maps
to the HTTP status of that error code.

| Route | Used by | Answer |
|---|---|---|
| `GET /api/session` | frame, sign-in | caller, mode, readable and writable vaults |
| `POST /api/session/new` | composer | `{ "session": "<id>" }` |
| `DELETE /api/session/<id>` | composer cancel | empty success |
| `POST /api/<tool>` | every view | the MCP tool result |
| `GET /api/graph` | Atlas, Briefing | readable vaults, folders, notes, sources, reefs, edges, ticks |
| `GET /api/activity` | Activity, Briefing | AI writes from the catalog `write` table, newest first |
| `GET /api/review` | Review, Briefing | defects, drifted lines, unreviewed inferences |
| `POST /api/review/draft` | Review | a correction draft for one line |
| `POST /api/review/accept` | Review | accept one inbox item |
| `POST /api/review/correct` | Review | correct or supersede one inbox item |
| `POST /api/review/dismiss` | Review | dismiss one inbox item |
| `GET /api/events` | Live, Trace | server-sent events, filtered as in 8.6 |
| `GET /api/trace` | Trace | the same events, newest first, paged back by cursor (`before`, `limit`); its `newest` is where a stream picks up |

`GET` routes take their query object as query parameters.

```ts
type Session = {
  api: 1;
  server: { name: "exograph"; version: string };
  mode: "local" | "hosted";
  caller: { actor: string; chain: string[]; identity_trust: "local" | "credential" };
  vaults: { read: string[]; write: string[] };
  tools: string[];
};

type GraphQuery = { as_of?: string; vault?: string; folder?: string; cursor?: string };
type GraphNote = { vault: string; path: string; title: string; lines: number;
                   valid_lines: number; cites: boolean; anchored: boolean;
                   prov: { stated: number; inferred: number; hunch: number; none: number };
                   kinds: { human: number; ai: number };
                   categories: string[]; drifted: number; superseded: number };
type Graph = { vaults: { id: string; notes: number; folders?: { path: string; notes: GraphNote[] }[];
                         sources?: { path: string; title: string }[] }[];
               reefs: { repo: string }[];
               edges: { kind: "relation" | "citation" | "anchor"; name?: string;
                        from: { vault: string; note: string }; to: { vault?: string; note?: string; repo?: string } }[];
               ticks: string[]; resolved?: { input: string; date: string };
               more: boolean; cursor?: string; cut?: true };

type ActivityQuery = { cursor?: string; limit?: number; agent?: string; vault?: string;
                       provenance?: "stated" | "inferred" | "hunch"; since?: string; until?: string };
type Activity = { writes: { t: string; write_id: string; author: Author; vault: string; note: string;
                            lines: { line_id: string; category: string; provenance: string | null; text: string }[] }[];
                  more: boolean; cursor?: string; cut?: true };

type ReviewQuery = { kind?: "defect" | "drift" | "inference"; cursor?: string; limit?: number };
type Review = { total: number; items: { kind: "defect" | "drift" | "inference"; vault: string; note: string;
                                        line_id: string; reason: string; text: string;
                                        provenance: "stated" | "inferred" | "hunch" | null }[];
                more: boolean; cursor?: string; cut?: true };

type Place = { kind: "note" | "code" | "commit" | "repo"; vault?: string; note?: string;
               line_id?: string; rank?: number; repo?: string; path?: string; symbol?: string;
               commit?: string };
type Event = { seq: number; t: string; session: string; tool: string; ok: boolean; ms: number;
               transport: "stdio" | "http"; via?: "ui"; chain?: string[]; client?: string;
               error?: { code: string; message?: string }; args_summary?: string;
               counts?: { hits?: number; edges?: number; lines?: number };
               subject?: Place; touched?: Place[];
               write?: { vault: string; note: string; line_ids: string[] } };
```

`Author` is the contract author object. `POST /api/session/new` takes an
empty JSON object and returns `{ "session": "<id>" }`. The page sends
the id as `Exograph-Session`. `DELETE /api/session/<id>` ends a write
session. Graph without `vault` returns vault counts, reefs, ticks and
`resolved`, with empty `edges` and no note lists. With `vault`, it
returns that vault's folders, notes, sources and edges, paged by
`cursor`.

Tool error codes map to HTTP status:
`invalid_argument` 400, `refused` 403, `not_found` 404,
`not_indexed` 409, `ambiguous` 409, `stale_checksum` 409,
`invalid_line` 422, `cursor_expired` 410, `internal` 500. Transport
failures stay 401, 413, 415, 429 and 503.

## 17. Implementation notes

- Token names in section 3 are the names components use.
- Do not introduce a colour that is not in section 3.
- Breakpoints: 768px (sidebar becomes a tab bar) and 1100px (inspector
  drawer overlays). Z-index: canvas 0, frame 10, drawer 20, palette 40,
  skip link 50. Below 768px the open vault panel uses 30 so readers can
  pin a note while its drawer is open.
- Icons are inline SVG in the bundle.
- Do not show a vault `GET /api/session` or `status` did not list.
- Do not offer a write while `as_of` is set.
- Do not send `provenance` other than `stated` from the UI.
- Keep the content security policy in section 14.
- Tests cover: Atlas bookmark restart and sharing across readers,
  contrast of the token sheet, palette keyboard, focus
  restore, atlas level of detail at 1,000 notes, scrubber disabling
  writes, composer sending `#stated` and `expected_checksum`, event
  filtering, a page left open while the memory is written to, and the
  empty, loading and error states of each view.

## 18. Contract changes this UI needs

The contract is frozen. These deltas need a decision note and rows in
contract section 7.8 before the matching server work lands:

- Same-origin `Origin` is accepted on UI pages and `/api/*`.
- Local UI identity over HTTP is labelled `local`, as stdio is.
- `exograph ui`, `serve --http --ui`, and the routes in section 16.
- `Exograph-Session`, `POST /api/session/new` and
  `DELETE /api/session/<id>`, with the binding and expiry in section 8.4.
- The HTTP status for each tool error code, as section 16 lists.
- `/api/note_append` refuses a caller that is not a person chain of one,
  and refuses provenance other than `stated`.
- Live events are recorded outside the rebuilt catalog, as section 8.6
  says. A stream rechecks the credential and reach before each event.
