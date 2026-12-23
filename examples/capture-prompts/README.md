# Ask once at handoff

Alice has just picked Tuesday for the Juniper rollback rehearsal. When the
assistant hands the task back, it can offer to save that decision without
waiting for “remember this.”

```text
Save this decision?
  The Juniper rollback rehearsal is on Tuesday
  Author: person:alice > agent:codex
  Private: person/alice / decisions/juniper/rollback-rehearsal.md
  Source: unsourced (the user, during this task)
  Uncertainty: stated
Type save 1-b73a to confirm this is your decision, edit, dismiss [default], or annoying:
```

## Try it on a disposable memory

Run from the repository root with Python 3.9+ and Git. Use invented text.
The client is simulated. The MCP server, write and read-back are real.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH_BINARY=rattle/rust/target/debug/exograph
python3 examples/capture-prompts/capture.py
python3 examples/capture-prompts/capture.py --enable juniper --binary "$EXOGRAPH_BINARY"
python3 examples/capture-prompts/capture_test.py -v
```

The first invocation is off. The second simulates one handoff for Juniper.
Try `edit`, type a new sentence, then type `save` with the code shown on
the revised preview. Each preview has a fresh code so a pasted second
line saying `save` or an earlier confirmation cannot approve an edit.
Only that last step authorizes a write. Pressing Enter, losing input or
typing anything unrecognized at the preview cancels. A pipe cannot approve.

Each run starts fresh and deletes its temporary root on exit. The tests
keep the root across sessions to check repeats. Nothing installs a hook,
registers a client, reads a conversation file or sends telemetry.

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
> to save the rehearsal decision if I made one directly. Skip uncertain
> guesses, inferences, third-party claims and sensitive details. Never
> copy the conversation. Follow the memory workflow's identity and
> evidence checks. Expect person:alice acting through agent:codex.
>
> Use the private note `person/alice` / `decisions/juniper/rollback-rehearsal.md`.
> Read it first. If it exists, point me to it and stop. On any failure
> other than a missing note, stop. Show the exact sentence, author,
> destination, category decision, source “unsourced (the user, during
> this task)” and uncertainty “stated”. Offer save, edit, dismiss or
> annoying. Wait for me. Show the full preview again after every edit.
> Only my explicit “save” for that preview permits the next step.
>
> Check identity again, search the private vault for the approved line
> and read the destination again. Stop on incomplete results, a match
> or an existing note. Request approval for one `note_append` creating
> that note with a title and just the approved decision. Never retry a
> write automatically. Read back the result and report the vault, note
> and line. Keep no record of rejected text or replies.

The instructions are a manual example. They have not been tested with a
live assistant. They cannot enforce consent or change a client's own
history settings. Get owner review before enabling hooks or background
capture. Neither is needed here.

## What the replay measures

[Capture-1](eval/question.md) uses the [Juniper rehearsal](../memory-workflow/script.json)
from #389. At `a96165472`, the workflow proposed the line when nobody
asked. Approving an edit and later approving the original in a fresh
session wrote **two** decisions. Here the project and topic determine
one note path independent of wording. Even if two previews are open,
the [create-only request](../../docs/contract/tools-v2.json) has a title
and no checksum. The server refuses it if the note already exists.
Keep the same topic key across sessions. Renames and paraphrases across
different topics are outside this check.

The example uses the [workflow client](../memory-workflow/replay.py)
and follows the [composer](../../ui/src/compose/) review pattern from
#375. For corrections, open the existing note in the composer and review
a replacement. The prototype only creates private decisions stated by
the owner. The person must judge whether the wording and label are true.

Counters live only in this process. Divide each of `accepted` and
`annoying` by `shown` to compare the two signals over trials with prompts.
An edit stays within one prompt. `annoying` is explicit negative feedback
that closes the prompt. Ordinary skips count as `dismissed`. A confirmed
suggestion counts as `accepted` even if a duplicate check prevents saving.
`saved` counts appends verified by reading them back. A failed verification
can leave an unverified write, so the example never retries it. These are
test interactions, with no claim about how often people would welcome
the prompt.
