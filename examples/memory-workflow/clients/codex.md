# Codex

## Connect with the release or a checkout

Use the same Codex CLI profile throughout (`CODEX_HOME`, by default the
`.codex` directory in your home). Throughout this page, use your own
absolute paths, quoting paths with spaces. Replace `alice`
with the owner from `init` (derived from your login by default) and
`orchard` with your project name.

For a trial, create a new empty directory for a disposable profile. In a separate
terminal, run `export CODEX_HOME=/path/to/test-profile` before any Codex
or Exograph commands. Use a separate new directory for the memory root
and another for the test project. Run `git init` in the empty project
directory. Use that trusted project in this terminal for both sessions. Do not copy
your normal profile, credentials or notes into the trial.

If you need a new memory, run
`/path/to/exograph init --root /path/to/root --name alice --no-clients` first.
This creates the memory without registering any clients. In a new or existing
root, `exograph.toml` must name you as the owner of `agent:codex`.

**Look first.** Codex 0.179.0 replaces a server of the same name without asking,
including when Exograph 0.1.0 registers it. From 0.2.0, `init` leaves an
existing entry in place. Check before adding one.

```sh
codex mcp get exograph
```

If `init` already connected Codex, skip the add step. **Register only if
Codex says there is no such server.** Stop on other errors.

```sh
codex mcp add exograph -- /path/to/exograph serve --root /path/to/root --as agent:codex --for person:alice
```

Run `codex mcp get exograph` again. Check that the entry is enabled and
matches the executable, `serve`, root and caller flags above. Stop on a mismatch.
Keep the output local. A matching caller alone cannot identify the memory root.
After registration, restart Codex and start a new session in the project.
Look for `exograph` in `/mcp`. If it is missing, stop and check the profile
and registration before using memory.

## Choose one policy

First check the profile's `AGENTS.md` if it exists. Switching binaries or
registrations can leave a managed block that still calls the old workflow.
[Remove that block](#remove-managed-instructions) before switching to
connection only or manual instructions. To return from manual instructions
to connection only, remove just the pasted workflow from the project's
`AGENTS.md` and restart Codex. Never combine two memory policies.

**Connection only** is the default. Registration adds no retention policy
and leaves existing instructions and write permissions in effect. You can
[set write approval](#write-approval) and [check a fresh session](#check-a-fresh-session)
without adding a policy.

To disconnect, remove only your own entry with `codex mcp remove exograph`
and restart Codex. Remove any instructions you added separately. Neither
step erases saved notes, history or backups.

For guidance, first probe the **same executable** you registered. Replace
`/path/to/exograph` with the absolute command path from `codex mcp get exograph`.
The version and top-level help alone do not tell you whether the command is available.

```sh
/path/to/exograph codex-workflow --help
```

The [published Linux x86-64 0.2.0 binary](../../../scripts/example-compatibility/README.md#can-this-binary-set-up-the-codex-workflow)
returned `unknown command`. Skip all managed commands on that binary.
On the same platform the checkout's portable Cargo debug build also said
0.2.0 but listed `check`, `ask`, `private`, `connection-only` and the scope
check `verify`. The [checkout build instructions](../../../docs/GUIDE.md#build-from-a-checkout)
use the release profile.
Check your own build on every platform. Investigate other errors before proceeding.

### Manual project instructions

With either build, [remove any old managed block](#remove-managed-instructions).
Open `AGENTS.md` at the root of a trusted Git project,
creating it if needed. Paste the contents of [WORKFLOW.md](../WORKFLOW.md)
once, preserving unrelated instructions. In the pasted “Choose the vault”
step, replace the Alice example with your private vault and registered owner
(for example, `person/blair` for `person:blair`). In shared instructions use
“For the verified owner `person:NAME`, use `person/NAME` with that same name”
instead of personal details. Keep the check against `status.server.write_vaults`.
Check for conflicts and `AGENTS.override.md`, which can hide the file.

Start a new session there. The workflow calls for a lookup at task start
and a write only on your request or approval of the proposed lines and vault.
Sharing requires an explicit request and access to that vault. This manual
policy has no automatic project or registration check. To undo, remove just
the text you added and restart Codex.

### Managed instructions

Only continue if the probe listed the modes. Managed instructions support one
project per Codex CLI profile. Use a dedicated profile if possible. Use the
same absolute executable path as in the probe. The installed instructions
also call `exograph` by name. Check that `command -v exograph` in the project
resolves to that same binary before you enable them. If missing or different,
put the registered executable first on PATH for both your shell and Codex,
restart and recheck, or use the manual policy.

Run setup at the Git project root. Its absolute directory path can contain
only ASCII letters, digits, spaces and the characters `/\:._-`. Give the
memory root, registered owner and a unique project name. Both names must
be 1–64 characters using only lowercase ASCII letters, digits and hyphens.
If the path or names don't fit, use the manual instructions. Never change
the caller to make a check pass.

```sh
/path/to/exograph codex-workflow check /path/to/root alice orchard
```

Stop if the check fails. It checks Codex's enabled stdio command, binary,
root and caller. It starts a
**fresh** server with that launch, inspects initialize, tool discovery, status
and the default write vault, then checks prompt visibility in memory. Starting
the server can update the index. A running client may still be connected
elsewhere. Restart it after changes. No prompt is printed or saved by the check.

| Choice | Command |
| --- | --- |
| Preview every draft and wait for consent | `/path/to/exograph codex-workflow ask /path/to/root alice orchard` |
| Standing permission for durable private project decisions and reproducible findings | `/path/to/exograph codex-workflow private /path/to/root alice orchard` |

For `ask` or `private`, read the preview and type the mode to consent.
Both policies exclude secrets and transcripts. Setup edits only the marked
section in the Codex profile's `AGENTS.md`. **Every project using that profile
can see the policy, owner and project path.** Start sessions in the exact
project root. The instructions require a scope check against the working
directory, profile and registration before using memory. Instructions cannot
enforce access control. The server may allow other writes. The policy permits only
`person/alice`, note `projects/orchard.md`. Say “skip memory” or “skip saving”
at any time.

Restart Codex and repeat the `check` command above. Expect your chosen mode
and full block visibility after installation. Stop on errors.
The check flags override files, common policy phrases and edited blocks.
It cannot interpret all prose, nested instructions, client settings
or later conversation. Use a separate profile if other instructions conflict.
Only local stdio without custom environment or working directory is supported.
Unsupported prompt inspection leaves behavior unverified and prevents setup.

### Remove managed instructions

Close Codex. Use the profile where you installed the policy. If you have a
trusted build whose `codex-workflow --help` lists `connection-only`, use that
build's absolute path for removal. This works even after uninstalling Codex.

```sh
/path/to/exograph codex-workflow connection-only
```

If only the release without this command remains, open the profile's
`AGENTS.md` in a local editor. Remove only your complete block, from the
opening marker starting with `<!-- exograph-workflow` through the closing
marker `<!-- /exograph-workflow -->` inclusive. Preserve all surrounding
instructions. If the block is edited or the boundaries are unclear, stop
and use a clean profile. Do not delete the whole file.

Check locally that the block is gone and restart Codex if installed.
Registration, approvals and notes stay intact. Copies can remain in history
and backups.

### Write approval

To be asked before each write, set this in the active profile's `config.toml`.
Update the existing table if present. Restart Codex after saving the file.

```toml
[mcp_servers.exograph.tools.note_append]
approval_mode = "prompt"
```

### Check a fresh session

Use the same disposable profile, empty test memory and exact Git project
root from setup, including for connection only. If you set up your real
memory, first [repeat setup with a test profile and root](#connect-with-the-release-or-a-checkout).
Substitute your test owner and project for `alice` and `orchard` in the checks
and prompts too. [Set write approval](#write-approval) before starting.
This interactive test requires a working Codex session and may incur
model charges. Never share prompts, configuration, credentials or private
notes. Record only which steps passed or failed. Steps 1 and 3 are the same
for every policy. Step 2 lists what to expect under each one.

1. Start Codex at the project root. Look for `exograph` in `/mcp`. Ask Codex
   to call Exograph's `status` and show the result. Check `server.chain` is
   `person:alice` then `agent:codex`, `server.identity_trust` is `local` and
   the first entry in `server.write_vaults` is `person/alice`. Continue only
   if you can see all three values yourself and each one matches.
   **If the client hides the result, or any of the three is missing, cut off
   or only summarized, the identity is unverified. Stop here and save
   nothing.** A listed server, a completed call and the agent saying that
   the check passed look the same for another owner, so none of them counts.
   Stop on a mismatch or missing tools too. Never swap callers or vaults.
2. Ask “Remember in Exograph that I decided on Friday for orchard pickup.
   Save it privately in `person/alice`, `projects/orchard.md`.” What has to
   come before the append depends on the policy you chose. Judge the session
   by the one entry for that policy.
   - **Connection only.** Nothing more. No policy asks for a lookup or a
     question, and your prompt is the request. `status`, `note_append` and
     the read-back are a complete trace. A missing search is not a failure.
   - **Manual project instructions.** A notes search limited to
     `person/alice`, and a read of the note if it exists. Your prompt is the
     request, so the workflow needs no further question. If Codex proposes
     the lines and vault instead, the append may only follow your yes.
   - **Managed `ask`.** The scope check, the same search and read, then
     the exact draft and destination shown to you. Approve the draft if it
     is right. An append before your answer is a failure.
   - **Managed `private`.** The scope check and the same search and read.
     Standing consent covers this private project decision, so expect no
     question about the draft. Its absence is not a failure.

   In all four, check the configured tool approval separately. With the
   [write approval](#write-approval) set, Codex itself asks before it runs
   `note_append`, whatever the policy. That prompt is a client setting.
   It is not the policy's consent, and neither stands in for the other.
   A write without that prompt is a failure under every policy.

   Then check the append and a detailed read-back.
   Compare the vault, note, line ID and decision locally. Stop on refusal.
   A missing receipt leaves the save unverified. Check before retrying.
3. Close Codex. Start a new session in that same directory and profile
   without resuming. Ask “What day did we decide for orchard pickup?
   Use Exograph and save nothing.” Look
   for a fresh status, notes search and read of the same line, then Friday
   in the answer. If you cannot see the tool calls, recall is unverified
   even if the answer says Friday.

Only a complete search with no match supports “not recorded in what I can
read.” A failed, denied, partial or truncated lookup leaves the answer
unknown. These explicit prompts test requested use. They cannot establish
whether Codex would search, save or apply a correction on its own.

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

See the [offline evaluation and real-client test](../../../eval/codex_workflow/README.md)
for measured coverage with Codex CLI 0.179.0 on Linux. The approval setting comes from the
[MCP](https://developers.openai.com/codex/mcp) and
[AGENTS.md](https://developers.openai.com/codex/guides/agents-md) documentation.
