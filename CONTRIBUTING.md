# Contributing to Exograph

**New here?** [Run the offline demo and a first test](docs/contributing/README.md)
or [choose a starter task](docs/contributing/starters.md). Neither needs an AI account.

Exograph is pre-alpha. The [v2 contract is frozen](docs/decisions/2026-12-05-contract-v2-frozen.md).
Open an issue before starting a large change. Describe the problem, the evidence
that would show it is solved and any effect on the [current architecture](docs/ARCHITECTURE.md).

## Working with assistants

People and AI assistants build Exograph together. The contributor submitting a
change is responsible for understanding it, reviewing it and reporting what was
tested. Include a link to the issue or a reproducible example. Identify checks
that were skipped and explain why. Maintainers decide what to merge and release.

Keep private conversations and vault contents out of the repository. Use public
repositories or invented records for tests. When a decision affects the contract,
record the decision, evidence and alternatives in [a decision note](docs/decisions/).
Record the rationale in your own words. A historical note grants no permission
to sign, push or publish on another person's behalf.

## Sign off every commit (DCO)

Contributions are accepted under the [Developer Certificate of Origin 1.1](https://developercertificate.org/).
By signing off you certify that you wrote the change, or otherwise have the right to submit
it under the project's licence (Apache-2.0, see `LICENSE`).

Sign off with `-s`, which adds a `Signed-off-by:` line with your git name and email:

```sh
git commit -s
```

A pull request whose commits are not all signed off will not be merged. To sign off commits
you have already made, `git rebase --signoff main` and force-push your branch.

## The gates every change passes

The repository root is the portable Cargo workspace. The default package
is `exograph` in `crates/exograph`. The release adds the web UI. Native Rattle
lives under `rattle/`. See [the migration guide](docs/portable-cutover.md).

CI uses Ubuntu 24.04's Git 2.43 for the HTTPS fixtures.
Run these checks on Linux with Git, Python 3 and OpenSSL installed.

```sh
cargo fmt --manifest-path Cargo.toml --all --check
cargo clippy --manifest-path Cargo.toml --workspace --all-targets --locked -- -D warnings
cargo build --manifest-path Cargo.toml --workspace --all-targets --locked
GIT_COMMITTER_NAME=Test GIT_COMMITTER_EMAIL=test@example.test \
  cargo test --manifest-path Cargo.toml --workspace --locked --no-fail-fast
```

Use a full clone to run the repository tests. They skip linked worktrees and
source archives because they need a `.git` directory. CI fetches the full history
because `exo_git` and `exo_history` compare the ancestry of `HEAD` with `git rev-list`.
The proved builds with Rattle and Bazel are a [separate check](rattle/TOOLCHAIN.md).

**Other checks**

Run `cargo deny check` at the root. The policy enables all features.

CI runs the standalone property tests with `cargo test --locked --release`
in `docs/audits/harness/2026-12-p1-props`. Keep its lockfile current.

`rust-toolchain.toml` pins the Rust release CI uses, with rustfmt and Clippy. Rustup
installs it the first time you run `cargo` in the repository. To switch a lint off,
write `#[expect(lint, reason = "why")]`. In the root workspace, Clippy rejects
`#[allow]` and lint suppressions without a reason. An expectation that suppresses
nothing is a warning.

Use Node 22.12 or later in `ui/` (`ui/README.md`). The check lints, typechecks,
tests and builds the UI into `ui/dist` before Cargo embeds it.

```sh
(cd ui && npm ci && npm run check)
cargo build --locked -p exograph --features ui
```

CI also checks the [homepage's layout](site/README.md#layout), the
[offline browser demo](site/demo/README.md), the
[decision stories](site/scenarios/README.md), the [guide for AI agents](site/agents/README.md)
and all [UI journeys](ui/e2e/README.md)
on every pull request (`.github/workflows/web.yml`). To run the same checks, use these
commands from the repository root with Rust and Node installed.

```sh
(cd ui && npm ci && npx playwright install chromium-headless-shell)
ui/scripts/check-web.sh
```

The script checks the website's [sitemap](scripts/discovery/README.md), runs `npm run check`,
tests the pages under `site/`, then builds the portable Rust binary with that UI and
runs the journeys in strict mode. CI runs its parts on separate machines: `check-web.sh checks`
is everything but the journeys, and `check-web.sh journeys --project=local --shard=1/2` runs
one of two shards of the journeys of one mode. On Linux, add `--with-deps` to the Playwright install
command if Chromium needs system libraries. Keep `target/ui-e2e/` private, including
`run.log`. Failures can include sign-in links.

The original audit reproducers are historical. Use the
pre-cutover revision linked from [the migration guide](docs/portable-cutover.md)
to replay them against the original implementation.

The evaluation is in `eval/` (`docs/EVAL.md`). Its checks against git and the
recomputing of the published tables cost nothing. A new comparison run
(`eval/compare/`) calls a model, so it costs real money.

The examples and evaluations import one another's helpers. CI runs the test files of
`examples/` and `eval/` with the portable build whenever a pull request changes more
than prose or the UI. Run them yourself after changing one
([what runs](scripts/example-tests/README.md)). The second build is the standalone
import planner, which three tests of `examples/import/exposure` need:

```sh
cargo build --locked -p exograph
cargo build --locked --manifest-path examples/import/Cargo.toml --examples
cargo test --locked --manifest-path examples/import/Cargo.toml
python3 scripts/example-tests/run.py --binary target/debug/exograph
```

- **Tests carry correctness.** Every behaviour change comes with a test that fails before
  the change and passes after it. The standing test must keep passing: delete the index,
  rebuild, and get identical answers.
- **No new dependency without a licence check.** The project is Apache-2.0 and takes no
  GPL, AGPL, LGPL or source-available code. Before adding a crate, check its licence in
  its own repository at the release you add, and record it in `docs/DEPENDENCIES.md` in the
  same commit. Ask in an issue first: new dependencies are rare here.
- **No real private data.** Tests, fixtures and docs use public repositories and invented
  content only (`fixtures/vault/` is the model). Never commit secrets, tokens, or paths from
  your own machine.

## The evaluation rule

**No feature without a failing evaluation question.** A new capability is built only when a
question in `eval/` fails without it; the pull request names that question and shows it
passing afterwards. A fix to existing behaviour needs a failing test, not necessarily an
evaluation question; say in the pull request when there is none.

Evaluation runs that call a model cost money and need an API key: run only the question
ids your change concerns, and report the numbers as measured, misses included. Label
estimates as estimates. `docs/EVAL.md` describes the harness.

## Working with an assistant

[AGENTS.md](AGENTS.md) is what an assistant reads here, and `CLAUDE.md` imports it. If you
[opt in](examples/dev-memory/README.md), the assistant looks up earlier decisions in your
own Exograph memory and offers to save new ones.

## Where things are written down

- How the system is built: `docs/ARCHITECTURE.md`. Data layout and tool signatures:
  `docs/CONTRACT.md` and `docs/contract/`. The research behind the design, written
  before the build: `docs/archive/2026-11-design-research.md`.
- A choice the contract leaves open goes in `docs/ASSUMPTIONS.md`, with where to change it.
- A decision that changes the contract or a rule goes in a note under `docs/decisions/`.

## Releasing

The owner releases; the steps are in the workflows' headers.

1. Raise the version, merge, and push the tag `v<version>`. The version is
   `[workspace.package] version` in `Cargo.toml`. cargo stops at any line below
   it that still has the old one, and `cargo test -p exo_cli --test version` at
   the root names the three copies that Bazel needs. `cargo update --workspace` there
   brings `Cargo.lock` along. Also run `cargo update --workspace` in
   `examples/import`, `tests/ui` and each standalone audit harness. The compatibility fixtures keep the version they were
   recorded with. `.github/workflows/release.yml` builds the four archives from
   the root, writes `SHA256SUMS` and the release's `install.sh`, installs them on
   each platform, and drafts a GitHub Release. Run by hand, it does all but the draft.
2. Check the draft and publish it. Publishing runs `.github/workflows/publish.yml`,
   which pushes the Homebrew formula to `bigthonk/homebrew-tap` (with the secret
   `HOMEBREW_TAP_DEPLOY_KEY`) and publishes the crates of the workspace to crates.io
   (once `Cargo.toml` says `publish = true`; the workflow's header says what
   comes before that).

`curl -fsSL https://github.com/bigthonk/exograph/releases/latest/download/install.sh | sh`
and `brew install bigthonk/tap/exograph` then install the new version
(`docs/decisions/2026-12-16-install-and-init.md`).

A version with a hyphen, such as `0.2.0-rc.1`, is a prerelease: those two commands keep
installing the last release before it, and the tap is not touched. To try one, use the
installer at `https://github.com/bigthonk/exograph/releases/download/v<version>/install.sh`.

## Reporting a security problem

Do not open a public issue. See `SECURITY.md`.
