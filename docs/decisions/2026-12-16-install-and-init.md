# Installing without a toolchain, and `exograph init`

- Date: 2026-12-16
- Decided by: the owner, on a plan put to him the same day
- Status: in effect, except the steps only the owner can take (below)

## Decision

The owner asked for an install that is "really easy": a `brew install` and a `curl`
line. He was shown six steps: make the crate publishable, build Linux statically, add an
install script, add a Homebrew tap, support `cargo binstall`, and rewrite the README's
install section. He was also told that installing is half of it, since a new user still
writes `exograph.toml` by hand and a long `claude mcp add` line, and that `init` would
be a new feature (KICKOFF.md, rule 1). His words: "go ahead with all six, and do
exograph init too".

1. **The crate is publishable but not published.** `Cargo.toml` has crates.io metadata,
   an `include` list (the crate holds `src/`, the three contract files, the licence and
   the README: about 0.8 MB instead of 24 MB) and `cargo binstall` metadata. It keeps
   `publish = false`: the owner reserves the name and publishes the first version
   himself (KICKOFF.md, Naming). After that, `.github/workflows/publish.yml` publishes
   each release through crates.io trusted publishing, with no stored token.
2. **Linux builds are static.** The two Linux targets are
   `x86_64-unknown-linux-musl` and `aarch64-unknown-linux-musl`, still built natively,
   with the C code compiled by `musl-gcc`. A glibc build from `ubuntu-24.04` needs glibc
   2.39. The release job refuses a Linux binary that is not statically linked.
3. **`install.sh`**, at the root of the repository, is attached to every release with
   the release's tag written into it, so
   `curl -fsSL https://github.com/bigthonk/exograph/releases/latest/download/install.sh | sh`
   installs that release with no call to the GitHub API. It checks the archive against
   `SHA256SUMS`, installs to `~/.local/bin` and edits no shell profile.
   `tests/install_sh.rs` runs it against a release served from `file://`.
4. **Homebrew, through the owner's tap.** `packaging/homebrew/formula.sh` writes a
   formula over the prebuilt archives from a release's `SHA256SUMS`, and `publish.yml`
   pushes it to `bigthonk/homebrew-tap` when a release is published:
   `brew install bigthonk/tap/exograph`. homebrew-core is for later. It wants a formula
   that builds from source, and a project that meets its notability bar.
5. **`exograph init`** makes a root and registers it with the MCP clients on the
   machine. Root creation is in `src/store/init.rs`, and client registration is in
   `src/mcp/clients.rs`, so the crate keeps its eight modules.
6. **Every command takes a default root**: `$EXOGRAPH_ROOT`, else `~/exograph`.
   `--root` still wins. A command on a directory without an `exograph.toml` says to run
   `exograph init`. Contract 7.4, row 96.

## Choices made where the owner did not decide

- **The default root is `~/exograph`**, a visible directory, not `~/.exograph` or
  `~/.local/share/exograph`. The vaults are notes the owner is meant to read and keep in
  git.
- **A new root has one person and four agents**, `claude-code`, `claude-desktop`,
  `cursor` and `codex`, each owned by that person, whether or not the client is
  installed. Running `init` later, after installing a client, then needs no change to
  `exograph.toml`. The person is named after the login name (`Alice.Smith` becomes
  `alice-smith`), and the organisation after the person, unless `--name` and `--org`
  say otherwise.
- **Each client runs** `exograph serve --root <root> --as agent:<client> --for
  person:<person>`. A session with no caller reads no vault (contract row 35), so
  `init` always names the chain. The path is the `exograph` on `PATH` when that is this
  binary, such as Homebrew's `/opt/homebrew/bin/exograph`, which survives an upgrade.
  The versioned file behind it does not.
- **How each client is told:** Claude Code with `claude mcp add --scope user`, and Codex
  with `codex mcp add`. Codex was not installed where this was built, so its command is
  untested. Claude Desktop and Cursor get an entry in their JSON config: every other key
  keeps its order and value, the file is replaced through a temporary file beside it,
  and a file that is not plain JSON (with comments, say) is left alone with the reason
  printed. A client that already has a server named `exograph` is left as it is.
- **`init` never rewrites an existing `exograph.toml`.** On an existing root it only
  registers clients, and `--org` and `--repo` are refused there.
- **`init` does not sync.** A running server clones and indexes in the background.
- **The release archives and their names are unchanged**, apart from the two Linux
  target names. `cargo binstall` and the formula find them by name.

## What only the owner can do

- ~~Create the public repository `bigthonk/homebrew-tap` and give `publish.yml` write
  access to it.~~ Done on 2026-12-17: the tap exists, and `publish.yml` pushes with an
  SSH deploy key that can write to the tap only (secret `HOMEBREW_TAP_DEPLOY_KEY`). GitHub
  has no API to create a fine-grained token, and a deploy key is the narrower grant.
- ~~Remove `publish = false` and run the first `cargo publish`. Then add a trusted
  publisher on crates.io (repository `bigthonk/exograph`, workflow `publish.yml`).~~
  Done on 2026-12-17: `publish = false` is gone, the owner ran the first `cargo publish`
  himself (`.claude/settings.json` denies it to Claude), and `publish.yml` is the crate's
  trusted publisher.
- ~~Tag `v0.1.0` and publish the draft release that `release.yml` makes.~~ Done on
  2026-12-17, at the owner's request.
