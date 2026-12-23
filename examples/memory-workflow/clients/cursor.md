# Cursor

Use your own absolute paths and name. `agent:cursor` must be in the root's `exograph.toml`
with you as its owner; `exograph init` puts it there.

**Look first** for an `exograph` entry in `~/.cursor/mcp.json` and in the project's
`.cursor/mcp.json`. If there is one, leave it, and check that its `--root` is the memory you
mean.

**Register** in `~/.cursor/mcp.json`. If the file exists, add only the `exograph` entry to
its `mcpServers`:

```json
{
  "mcpServers": {
    "exograph": {
      "command": "/path/to/exograph",
      "args": ["serve", "--root", "/path/to/root", "--as", "agent:cursor", "--for", "person:alice"]
    }
  }
}
```

Restart Cursor and check that the server is listed and on in its MCP settings. To undo,
remove the entry. Your notes stay.

**Instructions.** Put [WORKFLOW.md](../WORKFLOW.md) in the project's `AGENTS.md`.

**Approval.** Keep the prompt on for `note_append`.

Not tried: Cursor was not run for this page. The file and its format are from
[Cursor's MCP guide](https://cursor.com/guides/coding-agent-mcp).
