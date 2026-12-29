# Dependencies

Policy (KICKOFF.md, rule 4): the project is Apache-2.0. No AGPL, GPL or LGPL code and no
source-available code. Before a dependency is added, its licence is verified from its own
repository and recorded in this file. `cargo deny check` enforces the allowlist in
`deny.toml` on every CI run.

The [release workspace](../rattle/rust/Cargo.toml) uses
[signal-hook](../rattle/rust/platform/Cargo.toml) for platform signals and
embeds the web UI in release archives. See the [cutover inventory](portable-cutover.md)
for the release graph and the checks that still build the original.

## Licence records by date

The original root package added these on 2026-11-30. `Cargo.lock` resolved 216 packages
besides `exograph` itself then; on 2026-12-06 it resolves 232, for all target platforms.

**How these licences were checked, stated plainly.** The "Licence" column is the `license`
field of each crate's manifest as published to the registry, read with `cargo metadata`.
For the six crates first marked *repository* the foundation session also compared that
field with the project's own repository at the commit shown further down. The other sixteen
rows were at first checked against the registry manifest and the licence files shipped in
the package only, which fell short of KICKOFF rule 4 ("verify a dependency's licence from
its own repository"); they were re-checked against their repositories on 2026-12-05, as
described below, and every row now says *repository*.

**`cargo deny` has not been run on this machine** (it is not installed); the foundation
run checked the allowlist in `deny.toml` with a script over `cargo metadata` instead (see
"Transitive licences" below). CI runs the real `cargo deny check` (licences, advisories,
bans, sources) on every push to `main` and every pull request. It has run since the
foundation run: for example, the `main` push of pull request #5 (2026-12-04) passed the
`cargo-deny` job.

**What the review pass added.** A reviewer of this branch ran `cargo-deny` 0.22.2 in a
container against this tree ("advisories ok, bans ok, licenses ok, sources ok", six
duplicate-version warnings) and fetched the licence files at the head of the upstream
repository for 15 of the 16 crates that were then checked against the registry manifest only.

**Re-checked at the release commits on 2026-12-05 (decision D5).** Those 16 rows are now
checked the way the hosted-mode rows below are. Each crate package in the local registry
carries `.cargo_vcs_info.json`, the commit it was published from; the versions are the ones
in `Cargo.lock`. At that commit, through the GitHub API, this pass read the crate's
`Cargo.toml` `license` field (the workspace manifest where the crate inherits it) and the
first lines of its licence files, and confirmed they are the MIT or Apache-2.0 text. Every
`license` field matched the registry manifest. One exception in method: the commit recorded
for `tree-sitter-rust` 0.24.2 (`e2bee853694a`) is not in the GitHub repository, so the
release tag `v0.24.2` (`77a3747266f4`) was read instead; its manifest says version 0.24.2
and `MIT`, and its `LICENSE` is byte-identical to the one in the package. The evidence is in
the table after the notes below. The code of these crates was not audited.

| Crate | Release | Licence | Checked against | Features | Module |
|---|---|---|---|---|---|
| `rusqlite` | 0.43.0 | MIT | repository | `bundled` | store |
| `libsqlite3-sys` (through `rusqlite`; compiles SQLite 3.54.1 into the binary) | 0.40.0 | MIT | repository | | store |
| `regex` | 1.13.2 | MIT OR Apache-2.0 | repository | default | text |
| `gix` | 0.91.0 | MIT OR Apache-2.0 | repository | no defaults; `sha1`, `revision`, `blob-diff`, `blame`, `pack-cache-lru-dynamic`, `parallel` | git |
| `rmcp` | 3.12.0 | Apache-2.0 (older contributions MIT, see below) | repository | no defaults; `server`, `transport-io`, `transport-streamable-http-server` (added 2026-12-03) | mcp |
| `tree-sitter` | 0.27.2 | MIT | repository | default | syntax |
| `tokio` | 1.54.1 | MIT | repository (2026-12-05) | no defaults; `rt`, `io-std`, `io-util`, `net`, `time` (the last two added 2026-12-03), `signal` (added 2026-12-14) | mcp |
| `serde` | 1.0.230 | MIT OR Apache-2.0 | repository (2026-12-05; 1.0.230 on 2026-12-13) | `derive` | all |
| `serde_json` | 1.0.157 | MIT OR Apache-2.0 | repository (2026-12-09) | default | all |
| `toml` | 1.2.3 | MIT OR Apache-2.0 | repository (2026-12-05) | default | store |
| `sha2` | 0.11.3 | MIT OR Apache-2.0 | repository (2026-12-05) | default | util |
| `tree-sitter-rust` | 0.24.2 | MIT | repository (2026-12-05) | | syntax |
| `tree-sitter-python` | 0.25.0 | MIT | repository (2026-12-05) | | syntax |
| `tree-sitter-javascript` | 0.25.0 | MIT | repository (2026-12-05) | | syntax |
| `tree-sitter-go` | 0.25.0 | MIT | repository (2026-12-05) | | syntax |
| `tree-sitter-c` | 0.24.2 | MIT | repository (2026-12-05) | | syntax |
| `tree-sitter-c-sharp` | 0.24.0 | MIT | repository (2026-12-05) | | syntax |
| `tree-sitter-typescript` | 0.23.2 | MIT | repository (2026-12-05); the package itself ships no licence file, the repository has the MIT `LICENSE` | | syntax |
| `tree-sitter-java` | 0.23.5 | MIT | repository (2026-12-05); the package itself ships no licence file, the repository has the MIT `LICENSE` | | syntax |
| `tree-sitter-cpp` | 0.23.4 | MIT | repository (2026-12-05); the package itself ships no licence file, the repository has the MIT `LICENSE` | | syntax |
| `tree-sitter-ruby` | 0.23.1 | MIT | repository (2026-12-05); the package itself ships no licence file, the repository has the MIT `LICENSE` | | syntax |
| `tempfile` (tests only, not in the binary) | 3.27.0 | MIT OR Apache-2.0 | repository (2026-12-05) | | tests |

Notes on this set:

- **gix must not enable `pack-cache-lru-static`.** That feature, on by default, links
  `uluru` (MPL-2.0). gix is built with `default-features = false`; `Cargo.lock` holds no
  `uluru`. The pack cache used instead, `pack-cache-lru-dynamic`, is backed by `clru`
  (MIT).
- **gix `parallel` was added beyond the features first planned.** Without it
  `gix::Repository` is not `Send`, so a mirror could not move to the indexer thread. It
  adds `crossbeam-deque` and `crossbeam-epoch` (both MIT OR Apache-2.0).
- **gix `sha256` is off.** SHA-256 repositories cannot be opened by this build
  (docs/ASSUMPTIONS.md).
- **The tree-sitter runtime and the ten grammars are pinned with `=` versions**, as
  KICKOFF asks. Their parser ABIs are 14 and 15; the runtime accepts 13 to 15. A test
  (`syntax::tests::every_grammar_loads_into_the_runtime`) loads each grammar and parses a
  sample, so a mismatch fails the test run. `tree-sitter-typescript` provides two
  grammars, TypeScript and TSX.
- **Each grammar crate vendors generated C source** (`src/parser.c`, and a hand-written
  `src/scanner.c` in some), compiled by its build script. That source is covered by the
  crate's licence as declared; it was not audited file by file.
- **FTS5 is confirmed in the bundled SQLite**, with the trigram tokenizer and
  `contentless_delete`: tests execute both contract SQL files and query the result.
- **No other direct dependency was added.** There is no `clap`, `chrono` or `anyhow`:
  argument parsing, RFC 3339 formatting and the error type are written in this crate.
  The local date comes from `gix::date`, which gix already links.

Evidence for the sixteen rows re-checked on 2026-12-05, at the commit each package was
published from (`.cargo_vcs_info.json`):

| Crate | Repository at the release commit | What was read |
|---|---|---|
| `tokio` 1.54.1 | `tokio-rs/tokio@b53b2001ed2c` | `tokio/Cargo.toml` `license = "MIT"`; `tokio/LICENSE` MIT |
| `serde` 1.0.229 | `serde-rs/serde@7fc3b4c30c94` | `serde/Cargo.toml` `MIT OR Apache-2.0`; `serde/LICENSE-MIT`, `serde/LICENSE-APACHE` |
| `serde` 1.0.230 | `serde-rs/serde@0233d4172335` | `serde/Cargo.toml` `MIT OR Apache-2.0`; `serde/LICENSE-MIT` and `serde/LICENSE-APACHE` link to the repository root's MIT and Apache-2.0 files. Re-checked on 2026-12-13, when `serde`, `serde_core` and `serde_derive` moved from 1.0.229, which was yanked from crates.io on 2026-12-08 (audit P0, H-13); the `Cargo.toml` requirement `1.0.229` already admits 1.0.230 and was left as it is |
| `serde_json` 1.0.157 | `serde-rs/json@fb0e0849a5f3` | `Cargo.toml` `MIT OR Apache-2.0`; both files. Re-checked on 2026-12-09, when the release was raised from 1.0.154 for RUSTSEC-2026-0649, -0650 and -0659 |
| `toml` 1.2.3+spec-1.1.0 | `toml-rs/toml@23bd8f1290ba` | `crates/toml/Cargo.toml` inherits from the workspace manifest, `MIT OR Apache-2.0`; both files in `crates/toml/` |
| `sha2` 0.11.3 | `RustCrypto/hashes@9efc7ca3478f` | `sha2/Cargo.toml` `MIT OR Apache-2.0`; both files in `sha2/` (none at the monorepo root) |
| `tree-sitter-rust` 0.24.2 | `tree-sitter/tree-sitter-rust@77a3747266f4` (tag `v0.24.2`; the published commit `e2bee853694a` is not in the repository) | `Cargo.toml` `MIT`; `LICENSE` MIT, identical to the package's |
| `tree-sitter-python` 0.25.0 | `tree-sitter/tree-sitter-python@293fdc02038e` | `Cargo.toml` `MIT`; `LICENSE` MIT |
| `tree-sitter-javascript` 0.25.0 | `tree-sitter/tree-sitter-javascript@44c892e0be05` | `Cargo.toml` `MIT`; `LICENSE` MIT |
| `tree-sitter-go` 0.25.0 | `tree-sitter/tree-sitter-go@1547678a9da5` | `Cargo.toml` `MIT`; `LICENSE` MIT |
| `tree-sitter-c` 0.24.2 | `tree-sitter/tree-sitter-c@b780e47fc780` | `Cargo.toml` `MIT`; `LICENSE` MIT |
| `tree-sitter-c-sharp` 0.24.0 | `tree-sitter/tree-sitter-c-sharp@d4bbe18103c3` | `Cargo.toml` `MIT`; `LICENSE` MIT |
| `tree-sitter-typescript` 0.23.2 | `tree-sitter/tree-sitter-typescript@f975a621f4e7` | `Cargo.toml` `MIT`; `LICENSE` MIT (not shipped in the package) |
| `tree-sitter-java` 0.23.5 | `tree-sitter/tree-sitter-java@94703d5a6bed` | `Cargo.toml` `MIT`; `LICENSE` MIT (not shipped in the package) |
| `tree-sitter-cpp` 0.23.4 | `tree-sitter/tree-sitter-cpp@f41e1a044c8a` | `Cargo.toml` `MIT`; `LICENSE` MIT (not shipped in the package) |
| `tree-sitter-ruby` 0.23.1 | `tree-sitter/tree-sitter-ruby@71bd32fb7607` | `Cargo.toml` `MIT`; `LICENSE` MIT (not shipped in the package) |
| `tempfile` 3.27.0 | `Stebalien/tempfile@5c8fa12eb584` | `Cargo.toml` `MIT OR Apache-2.0`; both files |

Evidence recorded by the previous session for the six *repository* rows, on 2026-11-30:

| Crate | Evidence |
|---|---|
| `rusqlite` | Manifest `license = "MIT"`; `LICENSE` is the MIT text. `rusqlite/rusqlite@3040c174b6b2` |
| `libsqlite3-sys` | Manifest at the same commit. SQLite itself is public domain per the design research (`docs/archive/2026-11-design-research.md`); that was not re-checked. |
| `regex` | Manifest; `LICENSE-MIT` and `LICENSE-APACHE` present. `rust-lang/regex@fde4946d4a3c` |
| `gix` | `gix/Cargo.toml`; `LICENSE-MIT` and `LICENSE-APACHE` present. `GitoxideLabs/gitoxide@2ec2b38e55a8` |
| `rmcp` | Workspace manifest `license = "Apache-2.0"`. The repository `LICENSE` says the MCP project is moving from MIT to Apache-2.0: new contributions are Apache-2.0, and older ones whose authors have not agreed to relicense stay MIT. Both are allowed here. `modelcontextprotocol/rust-sdk@c78f27640634` |
| `tree-sitter` | Workspace manifest `license = "MIT"`; `LICENSE` is the MIT text. `tree-sitter/tree-sitter@b5c74b4d907e` |

### Added on 2026-12-03, for hosted mode (contract 7.4)

The HTTP transport is rmcp's own (`transport-streamable-http-server`). hyper serves it,
as rmcp's own tests and examples do; hyper-util only adapts tokio's sockets to hyper.
No web framework (axum) and no HTTP client were added: the tests speak HTTP over
`std::net::TcpStream`. `Cargo.lock` grew from 216 to 232 packages besides `exograph`.

**How these licences were checked.** Each crate package carries
`.cargo_vcs_info.json`, the commit it was published from. For every row below, the
crate's `Cargo.toml` and its licence files were read from its own GitHub repository at
that commit (through the GitHub API), and the files were confirmed to be the MIT or
Apache-2.0 text. The `license` field matched the registry manifest in every case.
`cargo deny` was not run (not installed on this machine); the allowlist script below was
run again instead. The code of these crates was not audited.

| Crate | Release | Licence | Repository at the release commit | Why it is here |
|---|---|---|---|---|
| `hyper` | 1.13.0 | MIT | `hyperium/hyper@55247767429f`, `LICENSE` | direct, no defaults; `server`, `http1` |
| `hyper-util` | 0.1.21 | MIT | `hyperium/hyper-util@23a868965964`, `LICENSE` | direct, no defaults; `tokio` |
| `http` | 1.6.0 | MIT OR Apache-2.0 | `hyperium/http@91b02a18413b`, both files | direct (request and response types); also through rmcp and hyper |
| `http-body-util` | 0.1.5 | MIT | `hyperium/http-body@07838bd97b71`, `http-body-util/LICENSE` | direct (response bodies, the exchange body limit); also through rmcp |
| `getrandom` | 0.4.3 | MIT OR Apache-2.0 | `rust-random/getrandom@5e7cd5733536`, both files | direct (token and id bytes); was already in the tree through gix, so no new package |
| `unicode-normalization` | 0.1.26 | (MIT OR Apache-2.0) AND Unicode-3.0 | not re-read from the repository (no network); the licence is the registry manifest's, already counted under transitive licences | direct (NFD in `util::path_skeleton`, FS-4); was already in the tree through gix and rmcp, so no new package |
| `http-body` | 1.1.0 | MIT | `hyperium/http-body@2fb78de9c875`, `http-body/LICENSE` | through hyper and rmcp |
| `httparse` | 1.10.1 | MIT OR Apache-2.0 | `seanmonstar/httparse@9f29e79f9832`, both files | through hyper |
| `httpdate` | 1.0.3 | MIT OR Apache-2.0 | `pyfisch/httpdate@638da761065d`, both files | through hyper |
| `atomic-waker` | 1.1.2 | Apache-2.0 OR MIT | `smol-rs/atomic-waker@9969a29ccd1f`, both files and `LICENSE-THIRD-PARTY` (code from futures-rs, under the same two licences) | through hyper |
| `async-trait` | 0.1.92 | MIT OR Apache-2.0 | `dtolnay/async-trait@82e7e9edd60f`, both files | through rmcp's session layer |
| `base64` | 0.23.1 | MIT OR Apache-2.0 | `marshallpierce/rust-base64@069bf7067b94`, both files | through rmcp |
| `rand` | 0.10.4 | MIT OR Apache-2.0 | `rust-random/rand@c03e547d051f`, both files | through rmcp (`server-side-http`) |
| `rand_core` | 0.10.1 | MIT OR Apache-2.0 | `rust-random/rand_core@5cd7df496d0b`, both files | through rand |
| `chacha20` | 0.10.2 | MIT OR Apache-2.0 | `RustCrypto/stream-ciphers@6b236b758a02`, `chacha20/` both files | through rand |
| `sse-stream` | 0.2.6 | MIT OR Apache-2.0 | `4t145/sse-stream@3108d1ec2b5b`, both files | through rmcp |
| `tokio-stream` | 0.1.19 | MIT | `tokio-rs/tokio@bc0933ccffb6`, `tokio-stream/LICENSE` | through rmcp |
| `tower-service` | 0.3.3 | MIT | `tower-rs/tower@646804d77eeb`, `tower-service/LICENSE` | through rmcp |

Notes on this set:

- **rmcp gained one feature**, `transport-streamable-http-server`; its `auth` and client
  features, which would bring `reqwest` and `oauth2`, stay off.
- **tokio gained `net` and `time`.** `net` was already enabled through rmcp's
  `transport-io`.
- **Tokens use the operating system's random source** through `getrandom::fill`, not
  `rand`, which comes in only because rmcp's HTTP server uses it.
- **No `subtle` then.** Token hashes were compared in constant time by a ten-line loop
  in `src/access/credential.rs`. `subtle` replaced it on 2026-12-13 (below).

### Added on 2026-12-13: `subtle` (audit P0, H-15)

The audit's check 0.11 asks for token digests to be compared by a maintained
constant-time primitive, not by hand. The owner allowed `subtle` on 2026-12-13.
`same_hash` in `src/access/credential.rs` now calls `ConstantTimeEq::ct_eq`. The values
compared are SHA-256 digests of tokens; the audit measured no timing dependence in the
old loop, so this replaces a hand-written primitive with a reviewed one and changes no
answer.

| Crate | Release | Licence | Repository at the release commit | Features |
|---|---|---|---|---|
| `subtle` | 2.6.1 | BSD-3-Clause | `dalek-cryptography/subtle@5457b5448b02` (from the package's `.cargo_vcs_info.json`): `Cargo.toml` `license = "BSD-3-Clause"`, version 2.6.1; `LICENSE` is the three-clause BSD text, byte-identical to the one in the package; GitHub's licence metadata for the repository says `BSD-3-Clause` | no defaults (`std` and `i128` add only impls this crate does not use) |

Notes:

- **BSD-3-Clause is new to the allowlist.** It is permissive and compatible with
  Apache-2.0; its one obligation for a binary, reproducing the copyright notice and the
  licence, is met by `THIRD-PARTY-LICENSES.txt`, which
  `packaging/third_party_licenses.py` writes from the crate's own `LICENSE`
  (checked on 2026-12-13: `subtle 2.6.1  (BSD-3-Clause)` and its licence text are in the
  output for `aarch64-apple-darwin` and `x86_64-unknown-linux-gnu`, now 186 and 187
  crates). The script needs no change. `subtle` is the only crate under it.
- **No transitive crates.** `subtle` has no dependencies; `Cargo.lock` gained one package.
- **Unsafe code.** `subtle` does not use `core::hint::black_box` by default; its
  optimisation barrier is a volatile read, inside the dependency. The first-party
  `forbid(unsafe_code)` is not affected.
- `cargo deny --locked check` (cargo-deny 0.22.3) after the change: "advisories ok, bans
  ok, licenses ok, sources ok", with six duplicate-version warnings.

### Added on 2026-12-14: tokio's `signal` feature (audit P1, C-10 and U-6)

Both servers stop on SIGTERM and SIGINT the way a stdio server stops at the end of its
input: running tool calls are waited for, no write is left half made, git the indexer
runs is stopped and a clone's temporary directory removed, and a hosted server commits
once more (contract 7.4, 7.7). Without a handler the signal ended the process on the
spot. The owner allowed the feature on 2026-12-14. It brings one new package;
`Cargo.lock` now resolves 234 packages besides `exograph`.

| Crate | Release | Licence | Repository at the release commit | Why it is here |
|---|---|---|---|---|
| `signal-hook-registry` | 1.4.8 | MIT OR Apache-2.0 | `vorner/signal-hook@4d5fd6a6663b` (from the package's `.cargo_vcs_info.json`, path `signal-hook-registry`): `Cargo.toml` `license = "MIT OR Apache-2.0"`, version 1.4.8, read from the repository at that commit; the package ships `LICENSE-MIT` and `LICENSE-APACHE` | through tokio's `signal` feature, which installs the process's signal handlers through it |

Notes:

- **Its dependencies were already in the tree:** `libc` 0.2.191 and `errno` 0.3.15.
- **Unsafe code.** Installing a signal handler needs `unsafe` inside the dependency; the
  first-party `forbid(unsafe_code)` is not affected.
- `cargo deny --locked check` (cargo-deny 0.22.3) after the change: "advisories ok, bans
  ok, licenses ok, sources ok", with six duplicate-version warnings, as before.
  `deny.toml` was left unchanged.

### Added on 2026-12-21: the web UI's npm packages (issue #34)

No crate is added. The UI in `ui/` is built with npm; `ui/package-lock.json` pins every
package. Only the production dependencies are bundled into `ui/dist/`, and so into the
binary; `npm run check:licenses` lists them from the lock file and fails, as the build
does, on a licence outside MIT, ISC, Apache-2.0, BSD-2-Clause, BSD-3-Clause, 0BSD and
Zlib. The build writes their licence texts to `ui/dist/licenses.txt`, served at
`/licenses.txt`. The licences below were read from each project's repository (the
licence file and the `license` field of the package manifest at the default branch,
through the GitHub API, on 2026-12-21), and match the published packages.

| Package | Release | Licence | Checked against | Ships |
|---|---|---|---|---|
| `react` | 19.3.1 | MIT | repository (`facebook/react`) | yes |
| `react-dom` | 19.3.1 | MIT | repository (`facebook/react`) | yes |
| `scheduler` (through `react-dom`) | 0.28.0 | MIT | repository (`facebook/react`) | yes |
| `react-router` | 8.5.5 | MIT | repository (`remix-run/react-router`, tag `react-router@8.5.5`) | yes |
| `@remix-run/route-pattern` (through `react-router`) | 0.22.1 | MIT | repository (`remix-run/remix`) | yes |
| `cookie-es` (through `react-router`) | 3.1.1 | MIT | repository (`unjs/cookie-es`; the GitHub metadata says NOASSERTION, the `LICENSE` file is the MIT text) | yes |

`@types/react`, `@types/react-dom` and `csstype` are types only and emit nothing.

Build-time tools (dev dependencies, run on the build machine, nothing of them in
`ui/dist/`): Vite, Rolldown, Tailwind CSS and its Vite plugin, TypeScript, ESLint and
typescript-eslint, Prettier, Vitest, jsdom and Testing Library. Measured from the lock
file on 2026-12-21: 219 MIT, 18 Apache-2.0, 11 ISC, 7 BSD-2-Clause, 3 BSD-3-Clause, 1
0BSD, 4 BlueOak-1.0.0, 1 CC-BY-4.0 (`caniuse-lite`'s data), and 12 MPL-2.0: `lightningcss`
and its per-platform binaries, which Tailwind runs to compile CSS. MPL-2.0 is not on the
allowlist for code that ships, and none of it does: the CSS it outputs is ours. These
tools are like the CI actions listed under "Build and CI tools" below. `ui/.npmrc` sets
`ignore-scripts=true`, so installing runs no package's install script.

Test-only, for the end-to-end suite in `ui/e2e/` (`npm run e2e`), added on 2026-12-21 and
read from each repository's licence through the GitHub API that day: `@playwright/test`,
`playwright` and `playwright-core` 1.66.1 (Apache-2.0, `microsoft/playwright`), which
drive a real browser against the built binary; `@axe-core/playwright` and `axe-core`
4.14.1 (MPL-2.0, `dequelabs/axe-core-npm` and `dequelabs/axe-core`), which the suite
injects into the page under test to check WCAG 2.2 AA. Like `lightningcss`, none of it
ships: nothing in `ui/dist/` or the binary includes them, and `npm run check:licenses`
still holds the shipped packages to the allowlist. The browser itself is downloaded by
`npx playwright install chromium-headless-shell` on the machine that runs the suite, and
is not part of the repository.

### Added on 2026-12-23: signals for the Rattle-dialect rewrite (issue #349)

The rewrite's workspace, `rattle/rust/`, had no dependency until now. The program cargo
builds from it must stop on SIGTERM and SIGINT as the original does (contract 7.4), and
Rust's standard library cannot wait for a signal. Its cargo-only crate `exo_platform`
uses `signal-hook`, the crate on top of the `signal-hook-registry` that tokio already
brings into the original. `rattle/rust/Cargo.lock` gained six packages: the four below,
and `windows-sys` and `windows-link` (both MIT OR Apache-2.0 by their manifests), which
`errno` names for Windows only. The Rattle build uses none of them.

| Crate | Release | Licence | Checked against | Why it is here |
|---|---|---|---|---|
| `signal-hook` (no defaults; `iterator`) | 0.4.6 | MIT OR Apache-2.0 | `vorner/signal-hook@0a1de6b932a2` (from the package's `.cargo_vcs_info.json`): `Cargo.toml` `license = "MIT OR Apache-2.0"`, version 0.4.6; `LICENSE-MIT` and `LICENSE-APACHE` | catches SIGTERM and SIGINT behind a safe interface |
| `signal-hook-registry` | 1.4.9 | MIT OR Apache-2.0 | `vorner/signal-hook@f618adf1da0b` (path `signal-hook-registry`), read the same way | through `signal-hook` |
| `errno` | 0.3.15 | MIT OR Apache-2.0 | the package's manifest and licence files | through `signal-hook-registry` |
| `libc` | 0.2.192 | MIT OR Apache-2.0 | the package's manifest and licence files | through the three above |

Installing a signal handler needs `unsafe` inside the dependency; the workspace's
`forbid(unsafe_code)` is not affected. When these crates were added, `cargo deny` was
not run on the rewrite. CI checked only the root workspace then. Since #839 it checks
both workspaces against the same `deny.toml`.

## Transitive licences

### This repository's own lock file, again (measured 2026-12-03, hosted mode)

The same kind of script as below, over `cargo metadata --format-version 1 --locked`: 232
packages besides `exograph`, none that the four entries of `deny.toml` do not cover, and
no MPL licence. The only GPL-family name is still `r-efi`'s third alternative, as below.
`deny.toml` was left unchanged.

### This repository's own lock file (measured 2026-11-30, in the foundation run)

A script read the `license` field of every package in `cargo metadata --format-version 1`
(all target platforms, 216 packages besides `exograph`) and tested it against the four
entries in `deny.toml`, counting an `OR` expression as passing when any branch is allowed
and an `AND` expression when every part is.

| Result | Count |
|---|---|
| Packages checked | 216 |
| Packages no allowlist entry covers | 0 |
| Packages with `uluru` or any MPL licence | 0 |

`deny.toml` was therefore left unchanged. Licence expressions seen, by number of packages
(the 217th is `exograph` itself, Apache-2.0):

| Expression | Packages |
|---|---|
| `MIT OR Apache-2.0`, in any spelling (`Apache-2.0 OR MIT`, `MIT/Apache-2.0`, `Apache-2.0 / MIT`) | 155 |
| `MIT` | 37 |
| `Unlicense OR MIT` (`aho-corasick`, `memchr`, `jiff` and its four companion crates, `walkdir`, `same-file`, `winapi-util`): taken under MIT | 10 |
| `Apache-2.0` | 5, one of them `exograph` |
| `Apache-2.0 WITH LLVM-exception OR Apache-2.0 OR MIT` (`rustix`, `linux-raw-sys`, `wasi`) | 3 |
| `Zlib` (`foldhash`, `zlib-rs`) | 2 |
| `(MIT OR Apache-2.0) AND Unicode-3.0` (`unicode-ident`, `unicode-normalization`) | 2 |
| `CC0-1.0 OR MIT-0 OR Apache-2.0` (`dunce`): taken under Apache-2.0 | 1 |
| `MIT OR Apache-2.0 OR LGPL-2.1-or-later` (`r-efi`): taken under MIT or Apache-2.0; built only for UEFI targets | 1 |
| `Zlib OR Apache-2.0 OR MIT` (`tinyvec`) | 1 |

Limits of this measurement: it reads licence fields as published to the registry, which
is also what `cargo deny` reads; it is a script written for this run, not `cargo deny`,
so its reading of an unusual expression could differ; and it says nothing about
advisories.

### Earlier probe (measured 2026-11-30, Session 1, outside this repository)

A throwaway project resolved the five crates then planned at the releases above
(`rusqlite` with `bundled`; everything else with default features) for all target
platforms, and `cargo deny check licenses` (cargo-deny 0.22.2) ran against it with this
repository's `deny.toml`.

| Probe | Packages resolved | Licence rejections |
|---|---|---|
| All default features | 229 | 1: `uluru` 3.1.0, MPL-2.0 |
| Same, with `gix` set to `default-features = false` | 185 | 0 |

That probe is where the rule against `pack-cache-lru-static` comes from. It covered
default feature sets, not the set this repository now enables.

### Notices in the release archives (2026-12-06)

Each archive that `.github/workflows/release.yml` builds carries
`THIRD-PARTY-LICENSES.txt`, written by `packaging/third_party_licenses.py` (Python
standard library, no new dependency). It follows `cargo metadata --filter-platform <target>`
from `exograph` through normal dependencies only (build scripts, proc macros and
dev-dependencies are not in the binary) and copies each crate's own `LICENSE*`,
`LICENCE*`, `COPYING*`, `NOTICE*` and `UNLICENSE*` files from the cargo registry. Run
locally on 2026-12-06: 186 crates for `x86_64-unknown-linux-gnu`, 185 for
`aarch64-apple-darwin`, 1.8 MB of text. Five published crates ship no licence file:
`defmt` 0.3.101, `tree-sitter-cpp`, `tree-sitter-java`, `tree-sitter-ruby` and
`tree-sitter-typescript`. They are listed with their licence expression only; their
upstream repositories' notices are not copied yet.

## Changes to `deny.toml`

- **2026-12-13, audit P0 (H-12): yanked crates and wildcard requirements fail the check.**
  `[advisories]` sets `yanked = "deny"` (cargo-deny's default is `warn`, which let a lock
  holding the yanked serde 1.0.229 pass) and `[bans]` sets `wildcards = "deny"` (the
  default is `allow`). The original has no path dependencies, so `allow-wildcard-paths` is
  not needed. With serde at 1.0.230, `cargo deny --locked check` (cargo-deny 0.22.3)
  answers "advisories ok, bans ok, licenses ok, sources ok", with six duplicate-version
  warnings.

## Build and CI tools (not linked into the binary)

| Tool | Version | Licence | Use |
|---|---|---|---|
| `actions/checkout` | v7.0.1, pinned by commit in `.github/workflows/ci.yml` | MIT (GitHub licence metadata) | CI checkout |
| `EmbarkStudios/cargo-deny-action` | v2.1.5, pinned by commit; ships cargo-deny 0.22.2 | Apache-2.0 (GitHub licence metadata) | CI licence, advisory and source checks |
| Node.js | 22.12 or later (CI pins one release) | MIT | builds the web UI in `ui/`; not part of the binary |
| system `git` | whatever is installed; 2.39.5 on the machine this was built on | GPL-2.0, run as a separate program and not linked | clone, fetch and ls-remote of mirrors; building test fixtures |

## Format references (no code copied)

| Project | Licence | What was used |
|---|---|---|
| Basic Memory | AGPL-3.0 | Its documented Markdown conventions only: observation and relation lines, the `@effective` valid-time qualifier, and the idea of an expected checksum on writes. The public documentation pages for the note format and the v0.24 release notes were read on 2026-11-30. No source code was read or copied. |
