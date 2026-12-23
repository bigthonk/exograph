# capture-1 · Will I have to remember to say “remember this”?

Alice decides to rehearse the Juniper rollback on Tuesday. She never asks
to save it. At handoff, can she review one private decision, change the
wording and approve it, then start a fresh session without the original
proposal being saved too?

Use the [invented rehearsal from the memory workflow](../../memory-workflow/script.json)
without its request to remember. Start with an empty memory. Score each
row from a fresh root except the repeat.

| Interaction | Expected prompts | Expected new decisions |
| --- | ---: | ---: |
| Disabled, another project enabled, or still working | 0 | 0 |
| Handoff, accept the preview | 1 | 1 |
| Edit, inspect the revised preview, then accept | 1 | 1, only the revision |
| Repeat that handoff in a new session | 0 | 0 |
| Edit, then cancel or lose input | 1 | 0 |
| Dismiss | 1 | 0 |
| Explicitly flag as annoying | 1 | 0 |

Check the text, source, uncertainty, author and destination before consent
and on disk after it. An edit alone gives no consent. Count an accepted
suggestion independently of negative feedback. A quiet dismissal gives
neither signal. Inspect the files for any extra content.
