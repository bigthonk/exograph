# Ask once at handoff

Alice is working on the Juniper rollback rehearsal with an assistant. When the
assistant hands the task back, it can offer to save a private entry without
waiting for “remember this.”

A delegated write (`person:alice > agent:codex`) does not by itself tell a
later reader whether Alice chose the option herself, whether the assistant
proposed it while Alice only said “I saw this”, or whether Alice explicitly
adopted that proposal later. The prompt keeps those three roles separate before
confirmation and on disk.

### Direct user choice

```text
Save this direct user decision?
  The Juniper rollback rehearsal is on Tuesday
  Role: direct user choice (records a human decision)
  Attribution: chosen by person:alice; recorded by person:alice > agent:codex
  Destination: person/alice / decisions/juniper/rollback-rehearsal.md
  Category: decision
  Source: unsourced (the user, during this task)
  Uncertainty: stated
Type save 1-b73a to confirm this is your decision, edit, dismiss [default], or annoying:
```

### Assistant proposal (not a decision)

```text
Save this assistant proposal (NOT a decision)?
  The Juniper rollback rehearsal is on Tuesday
  Role: assistant proposal (records an unapproved suggestion; not a human decision)
  Attribution: proposed by agent:codex; recorded by person:alice > agent:codex (not chosen by person:alice)
  Destination: person/alice / decisions/juniper/rollback-rehearsal.md
  Category: proposal
  Source: unsourced (assistant proposal, not adopted by the user)
  Uncertainty: hunch
Type propose 1-4f92 to confirm saving this assistant proposal (not a decision), edit, dismiss [default], or annoying:
```

### Explicit subsequent adoption

```text
Adopt this assistant proposal as your decision?
  The Juniper rollback rehearsal is on Tuesday
  Role: explicit adoption (records a human decision; preserves original proposal #^e3f7653fa1ab as a proposal)
  Original proposal: proposed by agent:codex (hunch) at person/alice / decisions/juniper/rollback-rehearsal.md line 12 #^e3f7653fa1ab
  Attribution: adopted by person:alice; recorded by person:alice > agent:codex
  Destination: person/alice / decisions/juniper/rollback-rehearsal.md
  Category: decision
  Source: unsourced (user adopted assistant proposal, during review)
  Uncertainty: stated
Type adopt 1-8c1d to adopt this exact proposal as your decision, edit, dismiss [default], or annoying:
```

## Try it on a disposable memory

Run from the repository root with Python 3.9+ and Git. Use invented text.
The client is simulated. The MCP server, write and read-back are real.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH_BINARY=rattle/rust/target/debug/exograph
python3 examples/capture-prompts/capture.py
python3 examples/capture-prompts/capture.py --enable juniper --binary "$EXOGRAPH_BINARY"
python3 examples/capture-prompts/capture.py --enable juniper --mode proposal --binary "$EXOGRAPH_BINARY"
python3 examples/capture-prompts/capture.py --enable juniper --mode adopt --binary "$EXOGRAPH_BINARY"
python3 examples/capture-prompts/capture.py --replay --binary "$EXOGRAPH_BINARY"
python3 examples/capture-prompts/capture_test.py -v
```

The first invocation is off. `--mode direct` (default), `--mode proposal` and
`--mode adopt` run interactive handoff prompts on a disposable root. In
`--mode adopt`, the script first seeds one synthetic assistant proposal inside
that disposable root so there is a recorded proposal to review; that fixture
setup is announced before the prompt and excluded from the printed prompt
counters (`shown`, `accepted`, `annoying`, `dismissed`, `saved`).
`--replay` runs the non-interactive verification suite in fresh disposable
memories and reads back recorded roles and decision counts for direct
selection, “I saw this”, explicit adoption, edits after preview, access
boundaries and missing-note checks.

Try `edit`, type a new sentence, then type the fresh confirmation code shown on
the revised preview. Each preview has a fresh code bound to the displayed role,
text, destination and note revision so a pasted second line saying `save`, an
earlier code, or a reply such as `I saw this`, `ok`, `noted`, `thanks` or `yes`
cannot approve a write or adopt a proposal. Editing a proposal keeps it a
proposal (`propose`). Editing during an adoption preview cancels adoption of
the original proposal and switches to a separate direct-choice preview (`save`)
requiring fresh confirmation. Only the exact current code authorizes a write.
Pressing Enter, losing input or typing anything unrecognized cancels. A pipe
cannot approve an interactive prompt.

Each run starts fresh and deletes its temporary root on exit. The tests keep
their temporary root across sessions to check repeats and index rebuilds.
Nothing installs a hook, registers a client, reads a conversation file or sends
telemetry.

## Opt in for one project in a client

For a manual trial, use the [memory workflow](../memory-workflow/README.md)
and its [Codex setup](../memory-workflow/clients/codex.md). Check the
registered root and identity. Require [MCP tool approval](https://developers.openai.com/codex/mcp)
for `note_append`. Keep the client interactive. Add the block below to
your local [project instructions](https://developers.openai.com/codex/guides/agents-md)
only for Juniper. Keep it out of shared or global instructions. To disable,
remove the block and start a new session. Adapt the project, topic and
identity to your trial before opting in.

> At the final handoff of a Juniper rollback rehearsal task, offer once
> to capture either:
> 1. a **direct user decision** if I chose the option myself,
> 2. an **assistant proposal** if you suggested the option and I have not
>    adopted it, or
> 3. an **explicit adoption** of an already recorded assistant proposal
>    in this note.
>
> Skip third-party claims and sensitive details. Never copy the
> conversation. Follow the memory workflow's identity and evidence
> checks. Expect `person:alice` acting through `agent:codex` (or
> `person:alice` alone for direct adoption).
>
> Use only the private note `person/alice` / `decisions/juniper/rollback-rehearsal.md`.
> Verify `person/alice` is in `status.server.vaults` and
> `status.server.write_vaults`, then `read` the note first. If `read`
> returns `not_found` for that verified accessible vault, skip `links`
> and treat the note as missing (proceeding to preview a new note for a
> direct decision or assistant proposal, or stopping for an adoption
> because no proposal exists yet). If the note exists, inspect its
> relation links too; if a decision, a future-effective line, or any
> unrecognized line already exists, point me to the note and stop. On
> any other failure, inaccessible vault or truncated reply, stop and
> treat the state as unavailable rather than absent.
>
> Before asking for confirmation, show the exact sentence, role and
> intended meaning (whether it counts as a decision), attribution (who
> proposed vs who decided and who records it), destination vault and
> note, category, source marker and uncertainty:
> - Direct user decision: category `decision`, provenance `stated`,
>   unsourced `the user, during this task`.
> - Assistant proposal: category `proposal`, provenance `hunch`,
>   unsourced `assistant proposal, not adopted by the user`.
> - Explicit adoption: category `decision`, provenance `stated`,
>   unsourced `user adopted assistant proposal, during review`, with
>   `[[juniper rollback-rehearsal#^<proposal-line-id>]]` appended to the
>   exact proposal text and `expected_checksum` pinned to the read note.
>
> Offer the role-specific confirmation code (`save`, `propose`, or
> `adopt`), `edit`, `dismiss`, or `annoying`. Wait for me. Never treat
> dismissal, silence, or ambiguous acknowledgements (`I saw this`,
> `noted`, `ok`, `thanks`, `yes`) as consent or adoption. Show the full
> preview again with a fresh code after every edit. Editing a proposal
> keeps it a proposal; editing during adoption cancels adoption of the
> original proposal and requires a fresh direct-choice confirmation.
>
> Check identity and destination state again, search only the private
> vault for duplicates, and request approval for one `note_append`
> (create-only with `title` for a new note, or `expected_checksum` when
> appending alongside existing proposal lines). Never edit or supersede
> the original proposal when adopting it, and never retry a write
> automatically. Read back the written line, confirm the original
> proposal stayed intact and linked on adoption, and report the vault,
> note, line and role. Keep no record of rejected text or replies.

The instructions are a manual example. They have not been tested with a
live assistant. They cannot enforce consent or change a client's own
history settings. Get owner review before enabling hooks or background
capture. Neither is needed here.

## How roles, access boundaries and missing data read back

`inspect_topic` reads a topic note and its relation links through a fresh
verified session and returns one of three statuses:

| Status | Meaning | Decision count |
| --- | --- | --- |
| `recorded` | Caller has read access; note and relation links were read in full. | Exact integer (`direct_choices + adopted_proposals`). Unadopted proposals count as `0` decisions. |
| `missing` | Caller has read access (`vault` is in `status.server.vaults`); note does not exist. | `0` (nothing recorded yet; distinct from a recorded proposal or rejection). |
| `unavailable` | Vault is not readable by this caller, or identity, `read`, `links` or frontmatter verification failed or was truncated. | `null` / `None` (never reported as `0`). |

Every write verifies that the caller chain begins with `person:<name>` and
restricts capture to that caller's own private vault (`person/<name>`). A
caller without read access to another user's private vault receives
`unavailable` with no private text leaked, even though Exograph itself answers
cross-vault `read` calls with `not_found` to hide existence.

## What the replay measures

[Capture-1](eval/question.md) uses the [Juniper rehearsal](../memory-workflow/script.json)
from #389. [Capture-2](eval/capture-2.md) extends it for #1333 and #1264 to
verify that direct user choices, assistant proposals and explicit subsequent
adoptions remain distinct before confirmation and on read-back, including after
deleting and rebuilding the index.

The project and topic determine one private note path independent of wording.
New notes use a [create-only request](../../docs/contract/tools-v2.json) with
`title` and no checksum; appends alongside existing proposal lines pin
`expected_checksum` to the exact revision shown in the preview so concurrent
edits are refused.

The example uses the [workflow client](../memory-workflow/replay.py)
and follows the [composer](../../ui/src/compose/) review pattern from
#375. For corrections to a recorded decision, open the existing note in the
composer and review a `supersedes` replacement.

Counters live only in this process. Divide each of `accepted` and
`annoying` by `shown` to compare the two signals over trials with prompts.
An edit stays within one prompt. `annoying` is explicit negative feedback
that closes the prompt. Ordinary skips, closed input and ambiguous
acknowledgements (`I saw this`, `ok`, `yes`) count as `dismissed`. A confirmed
prompt counts as `accepted` even if a duplicate check prevents saving.
`saved` counts appends verified by reading them back. Decision counts come from
reading back the verified roles in memory, not from `saved` (saving an
assistant proposal increments `saved` by 1 while decision count stays 0).

## Limitations

- **Frozen `unsourced` wire format.** Exograph's v2 `note_append` contract
  requires either a `sources/` note, a `code://` anchor, or `unsourced`, and
  renders every `unsourced` marker with the literal prefix
  `(unsourced - owner fiat, <where>)`. Readers must inspect `category`,
  `provenance`, `author`, `unsourced` and resolved relation links rather than
  treating the literal `owner fiat` text alone as a human decision.
- **No cryptographic human authentication.** Local Exograph trusts `--as` and
  `--for` launch flags and terminal input. The script verifies the server's
  reported chain and binds confirmation to the displayed preview, but cannot
  prove who typed at the terminal or verify live model behavior.
- **Same-vault pointers.** Exograph resolves `[[Title#^<line-id>]]` pointers
  only within one vault (`docs/CONTRACT.md` section 4.4), so proposals and
  their adoptions live in the same private topic note.
- **Scope.** The prototype handles private single-sentence entries without wiki
  links in the sentence body. Renames, paraphrases across different topic keys,
  shared-vault approvals and notes too large to read within the page budget are
  outside this flow. A failed read-back verification can leave an unverified
  write, so the example never retries automatically.
