# Issue 34 acceptance: each criterion and the tests that cover it

Every acceptance criterion of issue 34 (the Embedded Brain Inspector UI), with the
capabilities its milestones list and the quality bar `docs/ui/DESIGN.md` sets, mapped to
the tests on `main` that check it. Keep this file current as the streams of issue 34
merge: when a piece lands, its journeys in `ui/e2e/` start running by themselves, and its
row here moves to **covered**.

**Status.** **covered**: the tests below check the whole criterion on `main`, and pass.
**partial**: some of it is checked; the rest is named, with its owner. **missing**: not
on `main` yet; the tests that will check it are written and wait for it.

**Where the tests are.**

| Kind | Where | Run with |
|---|---|---|
| Browser journeys: a real browser against the built binary, nothing mocked | `ui/e2e/*.e2e.ts` | `cd ui && npm run e2e` (see `ui/e2e/README.md`) |
| The binary over HTTP and stdio, from Rust | `tests/ui_acceptance.rs`, `tests/ui_api*.rs`, `tests/live_events.rs` | `cargo test --workspace --locked` |
| The server's modules | `src/mcp/api/*.rs` (`#[cfg(test)]`) | `cargo test --workspace --locked` |
| The UI's components, in jsdom | `ui/src/**/*.test.ts(x)` | `cd ui && npm test` |

The browser journeys do not run in CI yet: the CI job for `ui/` waits on a workflow
change that needs the `workflow` scope. Their results are reported in each pull request
that changes them, from a local run.

## 1. The acceptance criteria of issue 34

| # | Criterion | Status | Tests |
|---|---|---|---|
| A1 | Single binary (`exograph ui`) launches and serves the full UI with zero external runtime dependencies | **partial** | e2e `shell.e2e.ts`: every file the page loads, on every view, comes from the binary's own origin, under the spec's content security policy and `no-referrer`; `/licenses.txt` served; the token leaves the address bar and stays out of local storage and cookies; no token, no data. `src/mcp/api/assets.rs` tests (`the_built_ui_is_served_from_the_binary`, `without_a_built_ui_every_route_says_how_to_build_it`, policy, gzip, caching). `tests/ui_api.rs`: `exograph_ui_*`, `over_http_the_pages_need_no_token_and_carry_their_policy`. **Not yet:** the release archives (Homebrew, `install.sh`, `cargo binstall`) are built without `--features ui` (`.github/workflows/release.yml` builds no UI); owner: the CI/release workflow patch. |
| A2 | Every UI write flows exclusively through `note_append` with verified human provenance (`kind: human`, `#stated`) | **covered** | e2e `review-compose.e2e.ts` `human writes from the browser`: Supersede, Correct (by keyboard), Endorse and New observation (from the Inspector, by keyboard) from the page, each checked on disk: exactly one new line and none edited, `#stated`, stamped with an author record `kind: human`, actor and chain `person:alice`, identity `local`, harness `exograph-ui`, no model; its write log entry read the note first. Each write goes through a real write session: the page opened it with `POST /api/session/new`, its one `note_append` carried `Exograph-Session` with that id, and the server no longer knows the id after the write; New observation also checks that the session's read-set does not hold a note the tab read before the composer opened. These four run on a root of their own, so their writes never change what the other journeys read. e2e `the write rule on the server` and `tests/ui_acceptance.rs` `the_api_refuses_a_write_that_is_not_a_persons_stated_line`: `/api/note_append` refuses an `#inferred` write from the person (400, on `observations[0].provenance`) and a `#stated` one from an agent acting for her, a chain MCP lets write there (403, with the UI's reason), and nothing is written. `tests/ui_acceptance.rs` `a_ui_write_and_an_agent_write_survive_deleting_the_index` (the human author record). `tests/ui_api.rs` (write sessions; the API refuses every other chain in every vault). Unit: `ui/src/compose/human-provenance.test.tsx` (one place calls `note_append`; never another provenance, never a model), `Composer.test.tsx`. |
| A3 | Both `/api/*` and `/api/events` enforce vault access identically to MCP (automated tests) | **covered** | `tests/ui_api.rs` `over_http_every_tool_answers_the_api_as_it_answers_mcp_for_every_caller` (six callers, every tool, every vault), `over_http_a_write_is_accepted_or_refused_alike_in_every_vault`, `exograph_ui_answers_what_the_tools_answer_for_its_person`; `tests/ui_api_graph.rs` and `tests/ui_api_review.rs` (each caller sees exactly what the tools serve it); `tests/live_events.rs` (the stream and the trace page cut per viewer; bob sees none of alice's agent's calls); `tests/ui_acceptance.rs` `over_every_api_route_a_vault_bob_cannot_read_answers_as_one_that_does_not_exist`; e2e `permissions.e2e.ts`: bob's page on every view, the palette typed with alice's words, every `/api/*` answer it received and the trace drawer, after alice's agent has worked in her vaults (its calls are in the trace the drawer can show), name nothing of them; bob's `/api/events` stream carries none of it while alice's carries it all; `/api/<tool>` answers bob exactly what `exograph call` (the MCP tools, run by the CLI) answers him; hosted sign-in with bob's own credential. |
| A4 | Live view shows tool calls from both stdio and HTTP agents in near real time (<500 ms) without slowing MCP calls | **covered** (trace drawer) | e2e `live.e2e.ts`: a stdio agent's and an HTTP agent's calls reach the page's trace drawer within 500 ms of the call's recorded end (measured 10–44 ms); e2e `watching does not slow MCP calls, over stdio or HTTP`: after a warm-up, the median of 20 searches per transport with the atlas and the open trace drawer on the stream is within 1.5 times (plus 10 ms) the median of 20 with no page, taken in alternating blocks of five; every call must answer with a result, and each transport's calls must reach the watching page (measured: HTTP 42.6 and 42.6 ms, stdio 12.0 and 11.8 ms). `tests/live_events.rs` (`a_stdio_agents_calls_reach_its_owner_within_the_budget`, `an_http_agents_calls_reach_its_owner_within_the_budget`, `the_api_streams_an_agents_calls_to_its_owner_alone_within_the_budget`). Unit: `ui/src/live/live.test.tsx`, `stream.test.ts`. The atlas's live firing mode is a separate capability (M4 below). |
| A5 | Disposable index: deleting and rebuilding the SQLite index loses no durable vault data | **covered** | `tests/ui_acceptance.rs` `a_ui_write_and_an_agent_write_survive_deleting_the_index`: after a person's write through the API and an agent's through MCP, `rm -rf index/` and a new `exograph ui`: vault files byte-identical; read, links, search, map, graph (overview and per vault) and review answers identical. e2e `disposable-index.e2e.ts`: the same through the page (every answer a 200, before and after), which then shows the same Review Inbox, text for text, and the atlas lists the vault with all its notes. |
| A6 | All repo gates pass, with frontend lint, typecheck and build in CI | **partial** | `cargo fmt`, `clippy -D warnings`, `cargo test`, `cargo deny` run in CI (`.github/workflows/ci.yml`). `npm run check` and `npm run check:licenses` are run locally and reported in each UI pull request. **Not yet:** the CI job for `ui/` (and for these journeys) waits on a workflow change that needs the `workflow` scope (the repository owner). |

## 2. The capabilities the milestones list

| Milestone | Capability | Status | Tests |
|---|---|---|---|
| M1 | `exograph ui [--root] [--as person:<name>] [--port] [--open]`, loopback by default | **covered** | `tests/ui_api.rs` `exograph_ui_starts_only_as_a_person_who_may_act`, `exograph_ui_wants_its_own_token_and_serves_nothing_of_mcp`, `exograph_ui_open_hands_the_browser_a_private_page_not_the_token`, `exograph_ui_refuses_a_person_the_config_no_longer_has`; every e2e journey starts it. |
| M1 | `serve --http --ui` | **covered** | `tests/ui_api.rs` (`over_http_*`, `without_ui_the_server_serves_no_page_and_no_api`); e2e `permissions.e2e.ts` hosted sign-in. |
| M1 | `/api/*` mapped onto the eight tools through the existing access layer | **covered** | `tests/ui_api.rs`, `tests/ui_api_contract.rs` (every answer a value of its contract type; error bodies and statuses). |
| M1 | Local mode acts as the person (`kind: human`); hosted mode uses the caller's bearer credential; sealed vaults invisible | **covered** | as A3; `tests/ui_api.rs` `over_http_no_api_route_answers_without_a_good_token`; e2e `shell.e2e.ts` (no token, no data). |
| M2 | Interactive Brain Atlas: vaults as islands, folders as regions, notes as discs, typed relation edges, `src:` citations, `code://` anchors | **covered** | `tests/ui_api_graph.rs`; unit `ui/src/atlas/lod.test.ts`, `geometry.test.ts`, `atlas.e2e.test.tsx`; e2e `atlas.e2e.ts` (every readable vault with its count; the 1,200-note vault loaded in full from the real server). |
| M2 | Smooth pan and zoom at 1,000+ notes | **covered** | e2e `atlas.e2e.ts`: pointer and keyboard pan and zoom over 1,200 notes, from near the fit view to 400%, past the line-mark level (above 120%): the p95 cost of drawing a frame is 1.8 ms against the 16.7 ms budget, the page's JavaScript (handlers, React, the draw, GC, from a CPU profile of the whole walk) averages 1.5 ms per input event, and no animation frame is long (over 50 ms). The browser's own rendering is not held to the budget: headless Chromium on a machine without a GPU rasterises in software. Unit `lod.test.ts` (`plans a frame of 1,000 notes well inside a 16.7ms frame`). |
| M2 | Neighbourhood focus and filtering | **covered** (unit) | `ui/src/atlas/atlas.e2e.test.tsx`, `lod.test.ts` (`filters hide notes by …`). |
| M2 | Time-travel `as_of` scrubber | **covered** | e2e `atlas.e2e.ts` (Home to the oldest tick: banner "Viewing lines valid on …. Edges are current. Writes are off.", URL `as_of`; End back to Now); `tests/ui_api_graph.rs` (`as_of` counts, edges, ticks); unit atlas tests (scrubber disables writes). |
| M2 | Faceted search and `Cmd+K` with live note hits | **covered** | e2e `search-inspect.e2e.ts`: `Cmd+K` lists "Search for …" then live note hits from the real server as the query is typed, and Enter on a hit opens it in the Inspector; the Search view lists hits, `prov=inferred` filters them in the view and says so, Enter opens the hit. e2e `keyboard.e2e.ts` (the palette's keyboard and focus). Unit `ui/src/search/*.test.ts(x)`, `ui/src/app/app.test.tsx`. |
| M2 | Line-level provenance inspector: author chain, sources and evidence, supersedes chain, effective dates, anchor drift | **covered** | e2e `search-inspect.e2e.ts` `the Inspector shows the lineage of an AI line …`: an agent's `#inferred` line, selected with `j`, shows the Author (the agent, for alice, AI), Evidence (its source), Time, Replacement and Cited by sections, and offers Supersede. Unit `ui/src/inspector/*.test.ts(x)`, `ui/src/provenance/*.test.ts(x)` (chains, supersedes, drift, dates). |
| M3 | Append `#stated` observations and create notes, with human provenance | **covered** | e2e `New observation from the Inspector, by keyboard …` (`n`, the fields, `Cmd+Enter`, the line checked on disk and shown on the page); the server side as A2. Unit `Composer.test.tsx` (New observation, create mode, checksum), `ui/src/inspector/compose.test.tsx`. |
| M3 | One-click Correct / Supersede drafting a `[supersedes]` line under human provenance | **covered** | e2e `review-compose.e2e.ts`: Supersede on an agent's `#inferred` line (the draft names the line it replaces; the original's source offered unchecked; the original stays and leaves the queue), Correct on an untagged line by keyboard with an unsourced marker, Endorse on a `#hunch` line, each checked on disk as A2. Unit `Composer.test.tsx`, `ReviewPage.test.tsx`. |
| M3 | Agent Activity: recent AI writes across clients | **partial** | Unit `ui/src/activity/ActivityPage.test.tsx`. **Not yet:** `GET /api/activity` is not served on `main`; the view says "This server does not list agent writes yet". Owner: **server routes**. |
| M3 | Review Inbox: defects and drift triage | **covered** | e2e `review-compose.e2e.ts` `Review triage` (defects and unreviewed inferences of readable vaults, the Correct/Supersede label rule, queues in the URL, `j`/`k` and `Enter` to the Inspector); `tests/ui_api_review.rs`; unit `ReviewPage.test.tsx`. Drift items need a `code://` anchor to a mirrored repository; covered by `tests/ui_api_review.rs`. |
| M4 | Activity event ring buffer in the disposable index, for stdio and HTTP | **covered** | `tests/live_events.rs` (both transports, one file, pruning, reset, gap, a server's last calls written before it exits). |
| M4 | `/api/events` SSE filtered by the viewer's vault permissions | **covered** | as A3 and A4. |
| M4 | Live "neural firing" graph mode | **missing** | Owner: **live** (with **atlas**): no "Live firing" toggle (`aria-pressed`, key `l`) on the atlas, and no firing paint wired to the stream. Waiting: e2e `the atlas fires live …`. |
| M4 | Live Trace Drawer: steps in real time by agent, click-to-focus, replay | **partial** | e2e `live.e2e.ts` (steps by agent, from both transports); unit `live.test.tsx` (log named "Live trace", pause, replay without calling tools, lost connection and Retry, `t`). **Not yet:** click-to-focus on the atlas needs the firing mode above (owner **live**). |

## 3. The quality bar (design spec 3.6, 6, 7, 9, 10, 11, 12)

| Requirement | Status | Tests |
|---|---|---|
| A keyboard path for every action | **covered** for what is on `main` | e2e `search-inspect.e2e.ts` (palette to Inspector, Search hits, Inspector `j`); e2e `keyboard.e2e.ts` (skip link first and to the content; `g` chords to all six views with focus on each `h1` (Search on its field); `Cmd+K` from the Search view's field while typing in it, Escape giving the field back its focus and text, Tab trapped, Escape restores focus, a command runs; `?` and the Character key shortcuts switch (off: `g a` and `?` do nothing while `Cmd+K` works, stored as off; on again: `g a` goes to the Atlas)); e2e `atlas.e2e.ts` (each toolbar button by Enter, checked by its effect: the four pans move the view, Zoom in and out change the zoom, Fit returns to the fit view (within 3% of its pixels); tree by arrows, `]`, scrubber Home and End); e2e `review-compose.e2e.ts` (`j`, `k`, `Enter`; the Correct composer and New observation by keyboard). |
| Visible focus | **covered** | e2e `keyboard.e2e.ts`: every Tab stop of the frame and of each view, until Tab comes back round, draws the 2px focus outline. |
| Contrast, WCAG 2.2 AA, light and dark | **covered** | unit `ui/src/theme/tokens.test.ts` (every ratio of section 3.6); e2e `motion-a11y.e2e.ts`: axe-core (WCAG 2.0, 2.1, 2.2 A and AA) on all six views, the palette, the keyboard map, the trace drawer, a composer and sign-in, in both themes. One routed finding, below. |
| Reduced motion | **covered** | e2e `motion-a11y.e2e.ts`: with the system setting every motion token is 0 and no element on any view, nor the palette, has a running transition or animation; the Motion switch reduces motion when the system does not, and is remembered. |
| Empty, loading and error states | **covered** (unit) | Unit tests per view: `ReviewPage.test.tsx`, `ActivityPage.test.tsx`, `live.test.tsx`, `app.test.tsx` (sign-in, starting, unreachable), `SearchPage.test.tsx`, `inspector.test.tsx`, atlas tests. In a real browser, the Activity view's error state shows on `main` (its route is missing). |
| Performance budgets (section 12) | **partial** | e2e: shell interactive 434 ms (budget 1.5 s), 1,200-note fit view drawn (the vault in the page and a frame on the canvas) 466 ms (3 s), JavaScript as sent: shell 129.8 KiB (180), atlas chunk 23.8 KiB (120), pan and zoom: draw p95 1.8 ms (16.7), JavaScript 1.5 ms per input event, live event 10–44 ms (500). **Not yet measured in the browser:** palette open (50 ms), search paint (200 ms), scrubber step (300 ms). |
| A composer is hidden from a caller that is not one person | **covered** | unit `ReviewPage.test.tsx` (`hides every composer from a caller that is not a single person`). |

## 4. What is missing, by owner

| Owner | Missing | Waiting tests |
|---|---|---|
| server routes | `GET /api/activity` (spec 8.5, 16) | unit tests pass against a stand-in; the view on `main` shows the route as missing |
| live | The atlas Live firing toggle and firing paint (spec 8.6), click-to-focus from the drawer | e2e `the atlas fires live …` |
| atlas | axe `label-content-name-mismatch` (WCAG 2.5.3): a vault row of the tree shows "org 3" and is named "org, 3 notes" | e2e axe journeys (listed in `ui/e2e/support/test.ts` `KNOWN`) |
| CI and release workflows (the repository owner) | The `ui/` CI job and these journeys in CI; release archives built with `--features ui` | — |

## 5. Last local run

On `main` at `2b916bdc` (with Search, the Inspector, curation and the write session
routes merged), 2026-12-21, Linux, Playwright 1.66 headless Chromium
(`chromium-headless-shell`), a debug build of the binary with `--features ui`:

- `npm run e2e`: 35 passed, 1 marked `fixme` (the atlas Live firing journey, owner **live**, section 4), 0 failed, in 82 s with 2 workers, twice in a row. The axe journeys report the one routed atlas finding of section 4.
- `cargo test --test ui_acceptance`: 3 passed.
