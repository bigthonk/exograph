# Claude Code

Use your own absolute paths and name. `agent:claude-code` must be in the root's
`exograph.toml` with you as its owner; `exograph init` puts it there.

**Look first:**

```sh
claude mcp get exograph
```

If there is one, check that its `--root` is the memory you mean.

**Register**, for all your projects. If your user settings have a server of that name, this
is refused:

```sh
claude mcp add --scope user exograph -- /path/to/exograph serve --root /path/to/root --as agent:claude-code --for person:alice
```

Start a new session and type `/mcp` to see the server. To undo:
`claude mcp remove --scope user exograph`. Your notes stay.

**Instructions.** Claude Code 2.1.277 and later reads the project's `AGENTS.md` when there
is no `CLAUDE.md` there or in a folder above. If there is one, add the line `@AGENTS.md` to
it. For every project, put [WORKFLOW.md](../WORKFLOW.md) in `~/.claude/CLAUDE.md`.

**Its own memory.** Claude Code keeps notes of its own. Say "Exograph" when you ask it to
remember something, or it may use those.

**Approval.** It asks before it uses a tool. If you allow the reading tools for good,
leave `note_append` out.

Tried: `get`, `add` and `remove`, with 2.1.354 on Linux. The rest is from the
[memory documentation](https://code.claude.com/docs/en/memory).
