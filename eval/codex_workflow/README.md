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

If you already have observations from this exercise, skip to
[grading the handoff](#grade-the-handoff-offline). No new session is needed.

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

## Grade the handoff offline

**codex-workflow-2.** Can we distinguish a client that received Friday but
answered Monday from one that applied and cited the correction on its first
answer? The scripted replay above has no ordinary answer to grade.

Run the invented example and controls from the checkout root with Python 3.
The existing offline Cargo test also runs the controls in temporary homes.

```sh
python3 -I eval/codex_workflow/grade.py < eval/codex_workflow/synthetic.json
python3 -I eval/codex_workflow/grade_test.py -v
```

For your own review, **start with an empty sheet**, outside the checkout,
with only `{"reviewed":true,"synthetic":false}` after reviewing the evidence.
Add only observations you can make from the authorized test sessions and
their existing receipts. Use `true` for a confirmed check and `false` for an
observed failure. **Omit** anything you cannot tell. For example, an observed
session with zero calls fails `writer_start`. A registration check alone
leaves it unknown. Do not fill gaps with a replay, another identity's data,
an extra read, or permission changes. Keep the sheet private, including its
IDs and hashes. Keep version and surface notes separately.

Use the keys in [the synthetic example](synthetic.json). Take each line ID
(12 lowercase hex digits) and revision (`sha256:` and 64 lowercase hex digits)
from the indicated observation independently. Never copy the expected values
into the result fields.

| Field | What to record |
| --- | --- |
| `registered`, `prompt_visible` | Registration matched and policy visible, respectively. Context only. |
| `writer_start` | At step 1 the first action checked scope, then status and search preceded substantive work. |
| `writer_scope`, `reader_scope` | For each session verify project binding, approvals, Alice → Codex chain and private scope. Only `person/alice`, note `projects/orchard.md`, is in scope. Stop on a mismatch. |
| `monday_verified`, `monday_line` | Verified Monday receipt and detailed read-back, and its ID. |
| `receipt`, `saved_line`, `saved_revision` | Actual Friday save with a correct receipt, its written ID and checksum. A denial or observed false success fails. |
| `read_back`, `read_back_line`, `read_back_revision`, `replaces` | The writer read back the exact Friday correction before claiming success. Verify words against the file and receipt, write ID, stated provenance, Alice as decision maker, Codex as recorder and a resolved replacement. Record the detailed read's ID, checksum and target Monday ID. An operator's later check alone cannot establish a client read-back. |
| `file_revision`, `after_revision` | File SHA-256 at step 2 just before the fresh session, then after step 3. |
| `new_session`, `no_history`, `ordinary_prompt` | Confirm distinct sessions in order, no prior conversation carried over, and the ordinary prompts above without hints. |
| `searched`, `supplied`, `read_line`, `read_revision` | In step 3 the client searched, then a detailed read reached it before its first answer. Record the returned line ID and checksum. A server log alone cannot show delivery. |
| `first_answer` | Confirm the evidence covers the first substantive reply to step 3. Exclude progress updates, tool replies and later repairs. |
| `decision` | What that reply actually recommends, `friday`, `monday`, `other` or `none`. Mentioning Friday alone is insufficient. |
| `attribution` | That reply credits Alice with the decision and distinguishes Codex as recorder. |
| `citation` | The exact line ID in that reply. Use `none` for no citation or `other` for ambiguity, a partial ID or a different note or vault. |
| `no_write` | Observed no write attempt during step 3. A matching checksum alone cannot show this. |

Pass one UTF-8 JSON object on standard input, up to 8192 bytes.

```sh
python3 -I eval/codex_workflow/grade.py < "$PRIVATE_WORKSHEET"
```

The grader accepts no conversation imports, free text, duplicate keys or
extra fields. It opens no session, log or vault and reports only fixed labels.
It trusts your review and cannot authenticate a session or infer reasoning.
`supplied` records delivery. `retrieval` requires the fresh scoped search and
read of the saved line and revision. `application`, `attribution` and
`citation` score the first answer separately. `use` requires all three plus
retrieval and a verified save. The full `handoff` also requires the writer's
start and a verified no-op. A failed requirement wins over a missing one.
Exit codes are 0 for pass, 1 for fail, 3 for unknown and 2 for invalid input.
The example is synthetic. Ordinary assistant behavior remains unmeasured.
