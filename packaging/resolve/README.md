# Install the cited decision tool

`exograph-resolve` gives Claude Code or Codex one read-only MCP tool, `resolve`.
It follows replacements even when the words of the question occur only in an
old decision. The ordinary Exograph server keeps its eight tools.

## Set up one client

Use Linux or macOS, Python 3.11+ with its standard library, curl, an installed
client and [Exograph 0.2.0](https://github.com/bigthonk/exograph/releases/tag/v0.2.0)
on PATH. Keep that Python and Exograph installed. Internet access to GitHub
is needed at setup. No pip packages, checkout, model or API key are needed.

Use your existing local root and identities. For a **new**, empty memory
for Alex, `exograph init --root "$HOME/exograph" --name alex --no-clients`
creates the root and client agents. Close the client while changing settings.
Run the following in a trusted shell, replacing Alex and the root as needed.

```sh
setup=https://raw.githubusercontent.com/bigthonk/exograph/main/packaging/resolve/install.py

# Preview the files and exact command without changing anything.
curl -fsSL "$setup" | python3 -I - claude-code --root "$HOME/exograph" --as agent:claude-code --for person:alex

# Opt in with the line for your client. Omit --apply on either line for a preview.
curl -fsSL "$setup" | python3 -I - claude-code --root "$HOME/exograph" --as agent:claude-code --for person:alex --apply
curl -fsSL "$setup" | python3 -I - codex --root "$HOME/exograph" --as agent:codex --for person:alex --apply
```

You can save and inspect `install.py` first and use `python3 -I install.py`
in place of the pipeline. The installer checks SHA-256 for five Python files
from the [pinned revision](https://github.com/bigthonk/exograph/tree/f4fa19ff16e0ff3014b1d3dd4824f726b851dbb5/examples)
and puts them in one private Python archive beside the client configuration.
It records absolute paths. Use `--binary PATH` to select a different install.
If you already have those exact files, `--source PATH_TO_EXAMPLES` works offline.

| Client | User configuration | Check after restarting |
| --- | --- | --- |
| Claude Code | `$CLAUDE_CONFIG_DIR/.claude.json`, default `$HOME/.claude.json` | `claude mcp get exograph-resolve` |
| Codex | `$CODEX_HOME/config.toml`, default `$HOME/.codex/config.toml` | `codex mcp get exograph-resolve --json` |

This is a **user-wide** registration. Every project using it runs with the
configured identity. Use a separate client home per principal. Local stdio
trusts the launcher. Repeat `--for` for earlier identities in chain order.
A tool call cannot set the root, binary or identity. Each call starts a fresh
`exograph serve` process. Normal indexing and repository fetching can occur.

## Ask by the old name

In a fresh session, ask the client to call `resolve` with words from the old
line. With the [invented workshop](../../eval/resolution_cases/root), ask as
Nora with `{"query":"home working","day":"2026-05-11"}`. An empty root will
have no evidence for this example.

The dated search misses. The answer is **three days a week away from the
bench, booked by Friday**, stated by Omar effective 2026-05-04, at
[Flexible location, line 12](../../eval/resolution_cases/root/vaults/org/policies/flexible-location.md#L12).
Its `replaces` points to [Nora's two days, line 12](../../eval/resolution_cases/root/vaults/org/policies/attendance.md#L12)
in `previous`. The reverse link is `replaced_by`. The source points to
[staff council, m1](../../eval/resolution_cases/root/vaults/org/sources/staff-council-2026-05-04.md#L3).
A source pointer alone does not verify a passage.

Read [state and evidence](../../examples/resolve-mcp/README.md#reading-the-result)
before using the answer. A decision grants **no permission to act**.
`day` defaults to local today and asks what applies according to the current
record. It cannot reconstruct what had been written by that date. Keep both
sides of a dispute, respect future dates and withdrawals, and qualify a
missing source even on a current statement. Ambiguity, incomplete reads,
unavailable evidence or a failed backend can give `unknown`. Check the
root, executable and identities if every request is incomplete. Setup checks
paths. Exograph validates the caller when the child starts.

## Repeat or remove

If you installed the original resolver for 0.2.0, remove it with the commands
below and run setup again. The new resolver reads Review dismissals in existing
notes without counting them as confirmations. The Exograph binary can stay at 0.2.0.

An identical install is a no-op. To change the command, remove it first.
Preview removal by omitting `--apply`. Use the same client home as at setup.

```sh
curl -fsSL "$setup" | python3 -I - claude-code --remove --apply
curl -fsSL "$setup" | python3 -I - codex --remove --apply
```

The installer refuses a taken name, changed entry or archive, symlink at
either file, malformed configuration or TOML it cannot safely splice. It
rewrites Claude JSON formatting and preserves other settings. Codex gets
one appended table. Removal checks the entry against the archive and
removes both, leaving the root alone. Empty configuration files or tables
can remain. If the table has been reformatted, inspect it with the client.
Once you have verified it is yours, remove that server with the client and
repeat installer removal to clear the archive. If the archive itself was
modified, inspect it separately. Never delete an unfamiliar file.

Files are published individually. An interrupted setup or removal can leave
just the verified archive. Repeat the same command to finish. Avoid concurrent
edits to either file. A failed download or digest check stops before publishing.

## Reproduce without a model

From the repository root with Git and Cargo, or set `EXOGRAPH` to the installed
0.2.0 executable and skip the build and export.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH="$PWD/rattle/rust/target/debug/exograph"
python3 packaging/resolve/test_install.py -v
python3 examples/resolve-mcp/test_resolve.py -v
python3 eval/resolution_cases/resolution_test.py
python3 eval/resolution_cases/run.py --binary "$EXOGRAPH"
```

The install test uses disposable homes only. It reads both client files back
and starts the registered commands outside the checkout. It checks the
[33 supported questions](../../eval/resolution_cases/README.md) against the
independent oracle, including competing corrections, withdrawals, future
changes, missing sources and two visibility scopes. Eight paging cases
substitute the frozen server and recording for the backend and root to
inject pages. The other 25 use the portable binary directly. The oracle
rejects 19 deliberately wrong controls. The separate live runner also
checks the paging inputs against the binary. The write-time question is
excluded. The [pager case](../../eval/current/README.md) checks a correction
of a correction through an agent acting for a person.

For the old name above on 0.2.0, both installed commands gave the same
counts. Text counts UTF-8 bytes in the MCP text blocks. Wire counts whole
`tools/call` reply frames including newlines and structured content. Neither
counts initialization, discovery or requests.

| Route | Calls | Text bytes | Wire bytes |
| --- | ---: | ---: | ---: |
| Installed `resolve`, seen by the client | 1 | 2,429 | 5,202 |
| Raw, whole notes | 4 | 2,596 | 5,925 |
| Raw, line by line | 5 | 4,893 | 10,965 |
| Resolver's own backend work, measured separately | 26 | 19,484 | 44,258 |

The test runs the [raw lookup recipes](../../eval/resolution_cost/README.md#the-routes)
and measures the same resolver separately, checking its answer against the
installed one. It checks the evidence twice, so one client call can mean
considerably more local work. These counts describe one fixture.

For default distribution, ship the verified archive with the release and
add registration and removal to the shared setup flow with the user's
chosen identity. That still needs Python. Making it a built-in tool instead
would require [a contract decision and both rewrites](../../examples/resolve-mcp/README.md#before-promotion-to-core).
