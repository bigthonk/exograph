# Checking a decision before saving (#886)

**capture-1.** I am about to record a refund limit under a new topic.
Can I see another person's decision about that limit, even if the amount
differs, open the cited line and still save my own draft exactly once?

Use the invented decisions in `ui/src/compose/DecisionCheck.test.tsx`.
Expect the identical wording and the other amount in the readable vault,
with neither described as a contradiction. A different policy that shares
a few words and a decision outside the reader's vaults must stay out.
An incomplete lookup must say so. Opening a line must write nothing.

Run `cd ui && npx vitest run src/compose/DecisionCheck.test.tsx`.
On `c42d6ea9d`, Add a memory can check the destination note on save,
but offers no way to check across topics before saving.
