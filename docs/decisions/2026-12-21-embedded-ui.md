# The embedded web UI and its API

- Date: 2026-12-21
- Decided by: the owner, in issue #34 ("Embedded Brain Inspector UI", owner-requested);
  the shapes below were chosen by the scaffold pull request and are open to review there
- Status: in effect from the merge of the scaffold (milestones M1 and M2 of #34)

## Why

Issue #34 asks for a UI served by the binary itself: a person opens the memory in a
browser, sees what they may see and nothing else, and can tell who wrote each line, for
whom, and on what evidence. The eight tools already answer every question the UI asks,
and the access layer already decides what each caller may read and write. A second path
to the data would be a second place to get access wrong.

## Decision

1. **The UI calls the eight tools, through the same function as MCP.** `POST
   /api/<tool>` takes the tool's arguments (`docs/contract/tools-v2.json`) as a JSON
   body and answers with the tool's result, or with the error body of contract 3.3 and
   an HTTP status for its code. `GET /api/session` says who the caller is and which
   vaults it reads and writes. Each call goes through `Handler::run`, the function that
   serves an MCP `tools/call`, with the caller's chain and the same reach checks. Vault
   permissions match MCP by construction, and `tests/ui_api.rs` checks it for every
   caller of the ten-vault organisation of audit 04a, reads and writes, in every vault.
   The answers are those of MCP, compared as JSON; only the harness of 5.2 differs
   (`exograph-ui <version>`).
2. **The API is versioned and written down**: `docs/contract/api-v1.json`, a JSON
   Schema 2020-12 file listing the routes, the request and answer of each, the error
   statuses, the transport rules and every answer type. `tests/ui_api_contract.rs`
   checks real answers of all eight tools against it, at both verbosities. The UI's
   TypeScript types and route table are generated from it and from `tools-v2.json`
   (`ui/scripts/gen-api.mjs`); `npm run lint` fails when they are out of date. A
   change to an answer that the file does not allow is a new API version.
3. **Two ways to serve it.**
   - `exograph ui [--root <dir>] [--as person:<name>] [--port <n>] [--open]`, for one
     person on their own machine. It binds `127.0.0.1` only (port 4747, or a free port
     when that is taken and `--port` was not given), and makes a random token for the
     run, kept in memory as its SHA-256. The link it prints carries the token after
     `#`, which a browser never sends to a server; the page moves it into the tab's
     session storage and out of the address bar. `--open` writes a redirect page of
     mode 0600 to the temporary directory and opens that, so the token is never on a
     command line. The caller is one person, identity `local`, as in `serve` over
     stdio; an agent connects through `serve`. `[people]` and `[agents]` are read
     again for every request, so a person who left loses access at the next one. It
     never commits a vault (7.7), as `serve` over stdio does not.
   - `exograph serve --http <addr> --ui`, for a shared server: the same pages at `/`,
     and `/api/*` under the bearer credential of each request, with the authentication,
     rate limits, `401` and `Host` rule of 7.4, exactly as `/mcp`. Writes are committed
     with the server's other writes (7.7).
4. **The browser rule.** Contract 7.4 refuses any request with an `Origin` header,
   since no browser client was supported. With `--ui` (and under `exograph ui`), the
   pages and `/api/*` accept an `Origin` that is this server itself (`http://` or
   `https://` and exactly the request's `Host`), and refuse any other. `/mcp` and
   `/credential` keep refusing every `Origin`. Pages need no token: they hold no data,
   and every answer comes from `/api/*`. They are served with a strict content
   security policy (no inline script, `connect-src 'self'`, `frame-ancestors 'none'`).
   The token is sent in an `Authorization` header and never in a cookie, so another
   site cannot make the browser send it.
5. **The UI is built into the binary.** A Cargo feature `ui`, on by default, embeds
   the files of `ui/dist/` with `include_bytes!` (`build.rs`). Without `ui/dist/` (a
   checkout where the UI was never built, or the crate from the registry, which does
   not ship `ui/`) the binary builds anyway: the API is served, and the pages say how
   to build the UI. `EXOGRAPH_REQUIRE_UI=1` turns a missing `ui/dist/` into a build
   error, for release builds. The binary does no compression at run time: the build
   writes a `.gz` beside each file worth compressing.
6. **The API lives in `src/mcp/api/`**, not in a new top-level module: it is a
   transport of the MCP server's tools (KICKOFF rule 1 caps the modules at ten).
7. **The front end** is Vite, React, React Router and Tailwind, in TypeScript, under
   `ui/`, with its lock file committed. Only React, React DOM and React Router (all MIT)
   ship in the bundle; `npm run check:licenses` and the build fail on a shipped package
   outside MIT, ISC, Apache-2.0, BSD-2/3-Clause, 0BSD and Zlib. Each view is a folder
   of its own (`ui/src/<view>/`) registered by one line in `ui/src/app/features.ts`, so
   views can be built side by side.

## Not decided here

The aggregate endpoints the Atlas may need (a graph of notes and links in one call), and
live events (`/api/events`, M4 of #34; the contract reserves the route). Each is a new
route in `api-v1.json` with its own decision.

## Contract

Row 98 of section 7.8 records the browser rule and the new routes; 7.4 points to this
note. No tool's arguments, answers or errors change, and neither does MCP.
