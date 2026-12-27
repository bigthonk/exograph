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

## Choose one policy

Registration alone remains the default. It tells Codex how to connect. It cannot
tell you whether an assistant searched or saved anything.

Check for `exograph codex-workflow --help` first. Release archives and the
checkout use the Cargo build, but older releases lack this command. It supports
one project per Codex CLI profile. Use a trusted project, a dedicated profile if possible and
the same binary on PATH that you registered. From the Git project root, give
the memory root, owner and a unique short project name (lowercase letters,
digits and hyphens). Use the same values for each check.

```sh
exograph codex-workflow check /path/to/root alice orchard
```

This checks Codex's enabled stdio command, binary, root and caller. It starts a
**fresh** server with that launch, inspects initialize, tool discovery, status
and the default write vault, then checks prompt visibility in memory. Starting
the server can update the index. A running client may still be connected
elsewhere. Restart it after changes. No prompt is printed or saved by the check.

| Choice | Command |
| --- | --- |
| Connection only, remove managed instructions if present | `exograph codex-workflow connection-only` |
| Preview every draft and wait for consent | `exograph codex-workflow ask /path/to/root alice orchard` |
| Standing permission for durable private project changes | `exograph codex-workflow private /path/to/root alice orchard` |

Read the preview and type the mode to consent. This edits only the marked
section in the Codex profile's `AGENTS.md`. **Every project using that profile
can see the policy, owner and project path.** Start sessions in the exact
project root. The instructions require a scope check against the working
directory, profile and registration before using memory. This is guidance,
not access control. The server may allow other writes. The policy permits only
`person/alice`, note `projects/orchard.md`. Markdown history and backups can
outlive removal of the instructions. Say “skip memory” or “skip saving” at
any time. Removal needs the profile directory but does not need Codex installed.

Run `check` again. Resolve overrides and competing policies yourself. The
check flags override files, common policy phrases and a missing or edited
block. It cannot interpret all prose, nested instructions, client settings
or later conversation. Use a separate profile if other instructions conflict.
Only local stdio without custom environment or working directory is supported.
Unsupported prompt inspection leaves behavior unverified and prevents setup.
For manual ask-first guidance use [WORKFLOW.md](../WORKFLOW.md) alone.

### Citing a measurement

If the agent timed a cart, put an approved, sanitized report in the same
private vault under `sources/trial.md`, with title `# Timed trial` and a line
`m1 The cart took 12 seconds.` Read the report back before citing it.
An observation for that result can use the frozen v2 form

```json
{"category":"fact","text":"orchard cart took 12 seconds","provenance":"inferred",
 "sources":[{"title":"Timed trial","at":"m1"}]}
```

The server stamps the agent acting for Alice. Missing report or inaccessible
evidence means skip. Reserve `unsourced` for a direct owner decision or rule.

**Approval.** To be asked before each write, add to `~/.codex/config.toml`:

```toml
[mcp_servers.exograph.tools.note_append]
approval_mode = "prompt"
```

See the [offline evaluation and real-client test](../../../eval/codex_workflow/README.md)
for measured coverage with Codex CLI 0.179.0 on Linux. The approval setting comes from the
[MCP](https://developers.openai.com/codex/mcp) and
[AGENTS.md](https://developers.openai.com/codex/guides/agents-md) documentation.
