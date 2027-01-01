# Exograph web UI: the Brain Inspector

A single-page app built into the `exograph` binary. It shows a person what they may read
of the memory, and who wrote each line, for whom, and on what evidence. It reads and
writes only through `/api/*`, the eight tools as `docs/contract/api-v1.json` specifies
them, so it sees exactly what the same caller sees over MCP
(`docs/decisions/2026-12-21-embedded-ui.md`).

## Use it

```sh
exograph ui --open                       # you, on 127.0.0.1, in your browser
exograph serve --http 127.0.0.1:8080 --ui   # a shared server: each person signs in
```

`exograph ui` prints a link with a token for this run after `#`; the page keeps the
token in the tab's session storage and takes it out of the address bar. On a shared
server, paste the token of your own credential (`exograph credential issue`).

## Choose an Atlas skin

In Atlas, choose **Skin → Constellation** to explore the loaded notes, their
cited sources and linked repositories. Search by title or path, choose a point
to follow its links, or open a note in Inspector. The browser remembers the
skin for this site. **Classic** is the default and has the full filter panel,
folder navigation and code explorer.

**Replay** follows connections outward from the selected point, then visits
the other components. Motion illustrates the structure. To see what was valid
on a particular date, use **As of**. Reduced motion disables the animation.
Atlas uses the same readable graph and note limit in both skins.

## Connect just one assistant

For a fresh local root, start with `exograph init --no-clients`. For an existing
root, skip initialization. Run `exograph ui --open` with the same `--root` and
choose **Setup** (`g`, then `c`). This requires a build with the UI embedded.

1. Choose your OS and client. Check the existing server entry before registering.
   Codex can overwrite a same-name entry even if it points to another root.
2. Keep Setup open and send its test prompt once in a new conversation. The
   assistant writes a real decision in your personal vault.
3. Choose **Check saved note**. Open the result in Inspector to see the saved line.
   Removing the registration leaves the note, author record and write log in the vault.

## Develop it

Node 22.12 or later. Everything stays in this folder; nothing is installed globally.

```sh
npm ci                 # from package-lock.json; runs no install scripts (.npmrc)
exograph ui --port 4747 &   # a server to talk to; copy the token from its link
npm run dev            # Vite on http://localhost:5173, /api proxied to 127.0.0.1:4747
npm run check          # lint, typecheck, unit tests, build
npm run build          # writes dist/ and dist/embed.rs: `cargo build --features ui` embeds them
```

For the complete web checks, including the offline demo and browser journeys
against the portable binary, see [CONTRIBUTING.md](../CONTRIBUTING.md).

Open `http://localhost:5173/#token=<the token>` to sign the dev page in.
`EXOGRAPH_URL=http://127.0.0.1:9000 npm run dev` points the proxy at another server.

| Script                   | Does                                                                                                                                                   |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `npm run gen:api`        | Regenerates `src/api/generated.ts` from `docs/contract/api-v1.json` and `tools-v2.json`                                                                |
| `npm run lint`           | Fails if `generated.ts` is out of date, then ESLint (type-checked rules) and Prettier                                                                  |
| `npm run typecheck`      | `tsc` in strict mode, app and scripts                                                                                                                  |
| `npm test`               | Vitest in jsdom: the client, the token, palette matching and keyboard, routing, theme                                                                  |
| `npm run build`          | `vite build`, then `.gz` copies, `dist/licenses.txt` and `dist/embed.rs`, the file list `cargo build --features ui` includes (`scripts/postbuild.mjs`) |
| `npm run check:bundle`   | Builds twice and fails if any file of `dist/` differs; leaves the build in place                                                                       |
| `npm run check:licenses` | Fails if a bundled package has a licence outside the allowlist                                                                                         |

## Layout

| Path              | Holds                                                                                                                         |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `src/api/`        | The typed client (`client.ts`, the only code that calls `fetch`), the generated contract types, the tab token, `useToolQuery` |
| `src/app/`        | The session (who the tab is signed in as), the router, the shell (sidebar, top bar, palette), sign-in, the list of views      |
| `src/command/`    | The command palette (Cmd+K or Ctrl+K): ranking, keyboard, built-in commands                                                   |
| `src/theme/`      | Light and dark design tokens (`tokens.css`) and the theme switch                                                              |
| `src/components/` | Shared pieces: buttons, icons, page frame, empty, loading and error states                                                    |
| `src/<view>/`     | One folder per view: `atlas`, `search`, `inspector`, `activity`, `review`, `status`, `setup`, `briefing`                      |
| `src/timeline/`   | The scrubber's comparison of one change as a before and after pair, and its timelapse of a range of days (`playback/`)        |

**Adding a view** touches its own folder and one line of `src/app/features.ts`. A view's
`index.ts` exports a `Feature` (`src/app/feature.ts`): its path, title, icon, lazily
loaded page and its palette commands. Everything below its path belongs to it, so views
are built side by side without touching each other. Add the line when the view is ready:
until then its folder can be merged without it, and nobody is shown a link to it. A view
that shows a note, line or day from the shared selection says so with `selects`; the
frame's links then bring the selection along (`src/app/selection.ts`).

**Calling the server**: `useToolQuery('search', { query })` in a component, or
`useApi().call('read', args)`; a view's read route with `useApi().get('graph', { vault })`
(`GET /api/graph`, `GET /api/review`). A composer writes in a session of its own: `const id =
await api.openSession()`, then its reads and its `note_append` with `{ session: id }`, and
`api.closeSession(id)` if cancelled. Arguments and answers are typed from the contract. A
failed call is an `ApiError` with the contract's `code`, `message`, `field` and HTTP
`status`; a `401` signs the tab out.

**Design tokens**: colours are semantic (`bg`, `surface`, `fg-muted`, `accent`,
`prov-stated`, `prov-inferred`, `prov-hunch`, `author-human`, `author-ai`, `drift-changed`, ...)
and defined for both themes in `src/theme/tokens.css`; use them as Tailwind classes
(`bg-surface`, `text-prov-hunch`). Do not write raw colours in components.

**Rules**: the page loads only its own scripts, styles and images, with nothing inline
and no `data:` URL (the server's content security policy, from `docs/ui/DESIGN.md`
section 14, refuses anything else; a `style` prop set by React is fine); no request to any
other origin; no new runtime dependency
without a licence check recorded in `docs/DEPENDENCIES.md`.
