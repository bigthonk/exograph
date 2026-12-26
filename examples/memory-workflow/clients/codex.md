# Codex

Use your own absolute paths and name. `agent:codex` must be in the root's `exograph.toml`
with you as its owner; `exograph init` puts it there.

**Look first.** Codex 0.179.0 replaces a server of the same name without asking, also when
`exograph init` of 0.1.0 registers it. From 0.2.0, `init` leaves a server named
`exograph` that is already there, and says how to replace it:

```sh
codex mcp get exograph
```

If there is one, leave it, or check that its `--root` is the memory you mean.

**Register**, only if there is none:

```sh
codex mcp add exograph -- /path/to/exograph serve --root /path/to/root --as agent:codex --for person:alice
```

This writes `[mcp_servers.exograph]` in `~/.codex/config.toml`. Start a new session and
type `/mcp` to see the server. To undo: `codex mcp remove exograph`. Your notes stay.

**Instructions.** Codex reads `AGENTS.md` in the project, and `~/.codex/AGENTS.md` for
every project. Put [WORKFLOW.md](../WORKFLOW.md) in either.

**Approval.** To be asked before each write, add to `~/.codex/config.toml`:

```toml
[mcp_servers.exograph.tools.note_append]
approval_mode = "prompt"
```

Tried: `get`, `add` and `remove`, with 0.179.0 on Linux. The rest is from the
[MCP](https://developers.openai.com/codex/mcp) and
[AGENTS.md](https://developers.openai.com/codex/guides/agents-md) documentation.
