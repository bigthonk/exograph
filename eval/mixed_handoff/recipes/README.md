# Client recipes

A recipe says how one client is started without anything of its owner's, and how its own
account of a session is read. What the client did with the servers does not come from here:
`tap.py` writes that down for every client in the same way.

| | [Claude Code](claude_code.py) | [Codex](codex.py) |
| --- | --- | --- |
| Read against | 2.1.354 | 0.179.0 |
| Command | `claude -p`, `stream-json` | `codex exec --json --ephemeral` |
| Its own home | `CLAUDE_CONFIG_DIR` | `CODEX_HOME` |
| Key, from the environment only | `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` | `CODEX_API_KEY` |
| Names the model that answered | yes | no |
| Lists its own tools | when the session starts | with `trial.py probe`, before it |
| Its own tools | switched off with `--tools ""` | shell and web search off. `exec`, `apply_patch`, `view_image`, subagents and a few more stay |
| Price | reported | tokens only |
| Guard of its own | stops at 2 USD | none |

**How far they were tried.** The real Codex 0.179.0 was connected to both servers through
the tap with `trial.py probe`, which asks no model, and got the pinned tools. The probe cannot take the option
`--no-subagents` of `codex exec`, so its list has subagent tools that a session may lack. The form of its
stream is from [its source](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/exec/src/exec_events.rs).
Claude Code's options are those the [continuity evaluation](../../continuity/README.md)
uses. **Neither recipe has run a session with a model.** Look at the first one closely.

## Another client

Add a module and its name in `__init__.py`, and a setup in `protocol.json`. It needs:

- `EXECUTABLE`, `WIRE_NAME` (the name it gives an MCP server), `KEYS` (the environment
  variables passed on to it) and `PROBE` (arguments that connect it without a model, or `None`)
- `files(home, setup, servers)`: the configuration to write, as path and text
- `command(home, setup, servers, prompt)`: the arguments of one fresh session
- `environment(home)`: a home that holds nothing else
- `read(events)`: `session_id`, `spoke` (whether anything came from a model), `models`, `own_tools`, `calls` (server, tool, args and
  error of each MCP call the client shows, with error `None` when it shows no answer),
  `own_calls` (other tools it used, without those that only find or wait for tools), `answer`,
  `stop` (`finished`, `client_limit`, `error` or `no_result`) and `usage`. What the client
  does not report is `None`, never zero. `input` tokens include the cached ones.

`calls` keeps the arguments, because the grader looks for each of these calls on the wire
by name and arguments. Equal numbers of calls would not show that one was refused.
