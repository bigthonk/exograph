# Does a correction survive an installed client handoff?

Alex tells one assistant to schedule the orchard pickup for Monday. Mira
corrects the plan. Can Blair's other assistant recover **Friday** from
`orchard pickup`, cite Mira's message and keep Alex's private locker key
out of the answer? What happens when Alex disputes Friday?

## Run both directions

From this checkout on Linux or macOS, use Python 3.11+, Git and the actual
`claude` and `codex` CLIs on PATH. No sign-in, API keys, model, remote Git
repository or pip packages are needed. Client setup uses temporary homes.
The driver starts with a new environment for each home and inherits only
PATH. Use trusted executables.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH="$PWD/rattle/rust/target/debug/exograph"
python3 eval/installed_handoff/run.py --binary "$EXOGRAPH"
EXOGRAPH="$EXOGRAPH" python3 eval/installed_handoff/run_test.py -v
```

The first command after the export must finish with `PASS`. On failure it
exits nonzero at the first failing stage and names the direction. The tests
break each receiving client's registered resolver executable in turn. They
also alter live replies to check that a missed hit, reversed decision, wrong
passage, private search hit, inconclusive privacy check and missing alternative
each fail at the right stage. To see a broken launch directly, run this command. Expect
exit 1 at `resolver launch` after a successful retrieval.

```sh
python3 eval/installed_handoff/run.py --binary "$EXOGRAPH" --break-client codex
```

## What runs

1. Build a local Git project, two invented sources and a disposable root
   for each direction. Run `exograph init --client` and the
   [resolver installer](../../packaging/resolve/README.md) with
   `--source examples --apply`. Check both registrations with each CLI's
   `mcp get`. Read the Claude Code JSON and Codex TOML back and launch the
   configured commands over MCP stdio (2025-06-18).
2. As Alex's agent, run [check.py and save.py](../../examples/dev-memory/README.md)
   on the same proposal with the preview code. Save a shared decision
   citing the farm plan and a private canary at the same note path in
   Alex's vault. Confirm the sender can resolve both.
3. While the sender's resolver is open, Mira uses `exograph call` as
   `person:mira` to read the note and append a sourced replacement with the
   expected checksum. Close the sender's stdin and wait for a clean exit.
4. As Blair's agent, search for the old words. Independently call
   `resolve` with just `{"query":"orchard pickup"}`. Neither request supplies
   a vault, project, date, path or ID. Check the saved IDs, authors,
   replacement links in both directions, Monday and its reason in history and Friday
   alone as current. Open the source returned by the resolver through
   the installed `read` tool and verify its checksum and message `m2`.
5. Check the receiver's MCP replies for the canary and private vault name.
   Require a complete search with zero hits and a resolution of
   `unknown/no_evidence` for `locker key`. Alex then contradicts Mira
   with Wednesday using a human read and append. Repeat the original query
   and require `disputed` with both exact alternatives.
6. Repeat on a new root with the clients reversed.

The people, their approval, the conversation and the client's selection and
dispatch of tool calls are scripted. The client CLIs register or inspect
settings. Python acts as the MCP host, checks both the text and structured
answers, and starts fresh receiver processes. It never reads vault files to
answer a question. This does not test autonomous tool choice, interactive
permission prompts or model replies.

## Release and checkout results

Tested on x86-64 Linux with Claude Code 2.1.354, Codex CLI 0.179.0,
Python 3.12.3, Git 2.43.0 and resolve-mcp 1. Both rows use the checkout's
installer and capture commands. Each direction made eight client tool calls,
two sender resolutions and six receiver calls (`search`, `resolve`, `read`,
`search`, `resolve`, `resolve`). Counts exclude initialization, discovery, setup,
capture, the four human CLI calls and the resolver's internal calls.

| Exograph binary | Claude Code to Codex | Codex to Claude Code |
| --- | --- | --- |
| Portable checkout 0.2.0 | Pass | Pass |
| Published v0.2.0 Linux x86-64 musl | Pass | Pass |

To check that published binary with the same helpers, stage the archive in
an empty directory under `target` and verify it before extracting.

```sh
mkdir -p target/release-check
(cd target/release-check &&
  gh release download v0.2.0 -R bigthonk/exograph -p '*x86_64-unknown-linux-musl.tar.gz' -p SHA256SUMS &&
  sha256sum --ignore-missing -c SHA256SUMS &&
  tar -xzf exograph-v0.2.0-x86_64-unknown-linux-musl.tar.gz)
python3 eval/installed_handoff/run.py --binary target/release-check/exograph-v0.2.0-x86_64-unknown-linux-musl/exograph
```

**Archive alone** stops before setup. The archive lacks the Python commands
and the v0.2.0 source tag predates the installer. With the tag fetched,
the following probes exit 1 and 128 respectively.

```sh
tar -tzf target/release-check/*.tar.gz | grep -E '/(install|check|save)\.py$'
git cat-file -e v0.2.0:packaging/resolve/install.py
```

Use this checkout alongside the published executable. A standalone release
would need to distribute the installer, pinned resolver sources and capture
scripts with their Python imports. No change to the portable server was
needed. Other platforms and client versions remain unverified.
