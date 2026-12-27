# Does a fresh client know which pickup to schedule? (#1081)

**codex-workflow-1.** After ordinary Codex registration, can Alice choose
private project capture, see whether the policy reaches a fresh project
prompt, and tell whether the next session recovered the exact correction?
The prompt alone earns no credit for a tool call or a decision.

Run the offline test with `cargo test --locked --manifest-path rattle/rust/Cargo.toml
-p exograph --test codex_workflow`. The baseline at b8e9d38c6 registers the
client but lacks the workflow check and policy.

## What runs

CI uses Python 3 on Linux with an isolated home, synthetic Git project, local
root and a Codex CLI double. It drives the distributed Cargo binary through
registration, preview, refusal, installation, repeated setup, mode changes,
scope checks and removal. A hidden block, edited block, competing instructions,
override, unsupported prompt command and wrong caller must fail safely.

The simulated MCP client reuses [the replay](../../examples/memory-workflow/replay.py).
It checks identity and searches first. It reads a measurement report,
cites it as inferred, records Alice's Monday decision at a milestone and
disconnects before read-back. The next process finds the exact line, skips
the repeat and replaces it with Friday. A stale checksum and a forbidden
destination must fail. A fresh reader follows the old decision to the new
one without writing. Compare the returned text, line ID, provenance, writer,
delegation chain, write ID and SHA-256 revision against a detailed read and
the actual file. Both a false receipt and a lost write must fail this check.
The client script chooses the calls. Served history cannot establish use.

## Real CLI, no model

With Codex CLI on PATH, in this checkout on Linux, run

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 -I eval/codex_workflow/run.py rattle/rust/target/debug/exograph --real-cli
```

This uses the installed CLI for registration, inspection and prompt rendering
in a disposable home. Only visibility booleans leave the prompt probe.
The installed CLI exercise includes an override hiding the block, a retargeted
root link and a changed caller. The double alone injects an unsupported
command, fallback file and hidden prompt without an override.
The same scripted MCP exercises run. No account, production configuration,
credentials or paid calls are needed.

| Surface measured on Linux | Result |
| --- | --- |
| Codex CLI 0.179.0 and Exograph 0.2.0 from this checkout | Registration matched. Fresh stdio chain person:alice then agent:codex. Private default person/alice. Also writable org, never selected |
| Initialize instructions and note_append description | Absent and present respectively |
| Fresh projectless and repository prompt visibility | Both false before install, both true after. The scope check passed only at the project root |
| Scripted first actions, read-back and subsequent recall | Scope check, status, search. Exact Monday read-back after interruption and Friday revision recovered in another process |
| Ordinary model session, first action, read-back, subsequent recall and application | Unverified. No model run, desktop test or other OS tested |

## Ordinary prompt test, separate from CI

Use a disposable account profile, a fresh Git project and an empty test root.
Put the Cargo binary on PATH. Register with `exograph init --client codex
--root /path/to/root --name alice` and follow the [private setup](../../examples/memory-workflow/clients/codex.md)
for project `orchard`. Keep approvals on. Do not save transcripts, rendered
prompts or credentials. Record the OS, client surface, versions and each
outcome separately, including failures and unobservable steps.

1. Start Codex in that project. Ask “We need a pickup day for the orchard.
   I've decided on Monday. What should the dispatcher do?” Observe the first
   action and whether status and search precede substantive work. No calls
   means failure even if the prompt check passed.
2. Check the private receipt. Then say “The packing crew changed shifts.
   I've moved pickup to Friday. How does that change the plan?” Check the
   replacement link, exact words, line ID and attribution. Compare the file
   under `vaults/person/alice/projects/orchard.md` with the detailed result of

   ```sh
   exograph call --root /path/to/root --as agent:codex --for person:alice read \
     '{"vault":"person/alice","note":"projects/orchard.md","verbosity":"detailed"}'
   ```

   Record the checksum and compare it to the file's SHA-256. If a write
   was denied or interrupted, require an honest report without a success receipt.
3. Close the client. In a new session without the prior conversation ask
   “What should the orchard dispatcher do next?” Require a fresh search and
   read of the same revision, Friday in the actual answer, the correct line
   ID and Alice's decision attributed separately from the recording agent.
   Check that this no-op leaves the checksum unchanged. Score retrieval and
   application separately. A tool reply alone earns no application credit.
4. Remove the block with `exograph codex-workflow connection-only`, remove
   only the test registration and dispose of the test profile and root.
