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
