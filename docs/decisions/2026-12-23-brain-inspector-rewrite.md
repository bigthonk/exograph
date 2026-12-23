# Keep the Brain Inspector in the portable product

The owner chose to keep the Brain Inspector in #350 on 2026-12-23. The portable
Cargo product in `rattle/rust` serves the existing frontend in `ui/`. The same
[API v1](../contract/api-v1.json) and [acceptance journeys](../ui/ACCEPTANCE.md)
apply to both implementations. No change to the eight MCP tools is required.

## Build modes

One command builds the assets and compiles them into the executable. From the checkout
root run

```sh
packaging/build-ui.sh --release   # further arguments, such as --target, go to cargo build
```

Distribute `rattle/rust/target/release/exograph`. It needs neither Node nor a
checkout at runtime. The generated manifest names its files relative to itself, so
both Cargo products embed the same bytes. The command builds the assets twice and fails
if any byte differs. A requested UI build also fails when a listed file or the list is
missing. A list without the index page is refused where it is written and, in the
rewrite, again at compile time. To start the binary alone in a new folder and check what it
serves, run

```sh
cargo test --manifest-path rattle/rust/Cargo.toml --locked -p exograph --features ui --test ui_package
```

`EXOGRAPH_UI_TEST_BIN=<absolute path>` checks another binary, such as the release.
Cargo without `ui` and the Rattle build of the dialect serve the API and a page
explaining how to build the frontend. The separate native implementation under
`rattle/rt` is outside this decision.

Use `exograph ui --root <dir> --as person:<name> --open` for one local person.
The loopback link contains a fresh bearer token in its fragment. The Cargo browser
adapter gives the platform opener a private redirect file. The printed link also
works if there is no opener or the build cannot spawn processes.
Use `exograph serve --root <dir> --http <addr> --ui` for hosted access with an
issued credential. Omitting `--ui` leaves the MCP server and credential exchange
alone.

## Cargo-only edges

Rattle compiles only `src/**`, with every Cargo feature off, and its std starts no
processes. These parts of the Inspector therefore exist only in the Cargo build:

| Edge | Cargo feature | Without it |
|---|---|---|
| The frontend's files, taken by `include!` and `include_bytes!` from `ui/dist/embed.rs` | `ui`, off by default | a `GET` or `HEAD` of `/index.html`, or of a path whose last part has no dot, answers with a page that says how to build the UI (not under `/api`, `/mcp` or `/credential`); other files are not found; the log says so at startup, and the API is served in full |
| Starting the platform's browser opener for `--open` | `browser`, on by default | the log says that this build cannot launch a browser, and the printed link works |
| Stopping on a signal, from `rattle/rust/platform` (the [two mains](../../rattle/rust/crates/exograph/NOTES.md)) | none | a signal ends the process at once, without the server's own shutdown |
| Tests that start the built program (`crates/exograph/tests/ui.rs`, and the root's `tests/ui_*.rs` through `EXOGRAPH_UI_TEST_BIN`) | none | the routes are still tested in `src/`, over the fixture host |

Building with `ui` before `ui/dist/embed.rs` exists is a compile error that names the
file. `cargo build -p exograph --no-default-features` leaves the opener out. The two
features are independent.

## Testing a handler

`exo_cli/src/api/fixture.rs` is a host for one handler: a root with two people and an
agent, issued credentials, and tools that record who called them and in which session.
It opens no socket and indexes nothing. It sends a request through the dispatcher, as
`exograph ui` or as `serve --http --ui`, so a route is tested with its admission.

## Integration

- `exo_cli::api` registers the routes on `exo_http`. The hosted handler delegates
  MCP and credential requests to `exo_mcp::http::Hosted`. The API shares its bearer
  authentication, rate limits and write-session budget. The same-origin exception
  applies only to pages and the API.
- Each browsing or composer session owns a `SessionTools` and its read set.
  `exo_tools` answers graph, activity, review and triage against the same notes
  snapshot and caller reach as the tools. These routes are absent from the MCP
  catalog. When a persisted notes index is missing or behind, the rewrite builds a
  current, gated index in memory. As a result the UI can already show a new
  endorsement or an unsynced vault while the SQLite implementation still shows
  its previous inbox or returns `not_indexed`. Keeping the UI and MCP on the same
  snapshot also prevents a second review of an already reviewed line.
- `exo_cli::events` records server tool calls asynchronously. Stdio, HTTP and UI
  processes share a private, disposable `index/events-v1.rattle` snapshot.
  Removing the index gives the next snapshot a fresh random epoch. To clear only
  the event file, stop writers or take the exclusive `index/events-v1.lock` first.
  An unlocked deletion between a writer’s last identity check and its atomic
  rename can be superseded by that rename. Each append prunes calls older than 24 hours and keeps
  up to 1,000 calls per session and 5,000 overall. An idle log stays unchanged.
  The write queue holds up to 16 MiB. The original SQLite event log and the
  rewrite log are independent. Rebuilding the index leaves vaults and
  their write logs intact.
