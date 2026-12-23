# Can I remember a useful paragraph while reading?

Open [index.html](index.html) directly from disk in Chromium. No server, build,
extension, account or connection is needed. The article, Alice and the two
addresses are invented. Use sample text only.

1. Highlight part of the article and choose **Preview selection**. For a keyboard
   example, activate **Select the first paragraph**, then press Enter to preview.
   Without a selection, or with one extending outside the article body, the action
   asks you to select text.
2. Check the quote, address, author and destination. Add a comment such as
   “Survey before breakfast.” Check the consent box and choose **Save to demo**.
   Open the entry under **Saved this visit** to see exactly what was kept.
3. Try the same quote again. The pair of source URL and quote (trimmed at the
   edges) identifies a duplicate, even if the comment changes. Nothing replaces
   the first entry. **Cancel** discards the draft. Switching to **Private journal**
   also discards the draft and blocks both capture routes. The switch models
   page sensitivity using the same passage. It does no real privacy detection.

Only an explicit preview reads the browser selection. There is no background
listener for browsing, selection or clipboard changes. The page keeps entries in
its own document. Reload clears them. It makes no network calls or vault writes.

## Compare with manual entry

Reload between trials. Keep the same first paragraph and comment each time.
For **Enter manually**, copy the address shown above the article into Source URL,
then copy the first paragraph into Quote. Both must match the sample. For
**Preview selection**, highlight the paragraph and review both filled fields.

| Task on this sample | Enter manually | Preview selection |
| --- | --- | --- |
| Supply evidence | Transfer two fields | Select one passage |
| Fix a mismatch | Edit the pasted text | Cancel and select again |
| Finish | Comment, consent, save | Comment, consent, save |

Selection removes two manual transfers, but a truncated highlight can still
change the meaning. This compares steps, with no timing or user study. Keep
manual capture available. Before maintaining an extension, compare completion
time and quote errors with readers and check that they can explain what leaves a
private page and who could see a saved passage.

## Relationship to Exograph

- [Quick capture](../../ui/src/compose/plain.ts) (#375) supplies the personal
  scope wording and topic convention. The comment is Alice’s own text on the
  Orchard topic. The quoted words remain separate.
- [Copy preview](../../examples/import/apply/README.md) (#378) supplies the
  explicit copy and unchanged retry model. Each new URL and excerpt gets its
  own simulated immutable source under `sources/browser/`.
- Under [tools v2](../../docs/contract/tools-v2.json), a real capture would
  first need a source copy, then use the existing composer for a stated
  observation citing that source. A web URL alone is not a source note.
  The mock neither imports files nor constructs a `note_append` request.

## Run the evaluation

At `576f415e3` there was no selection action. The first check failed opening
the missing local page. The [browser evaluation](eval/capture.mjs) uses
the existing UI test dependencies and an installed Playwright Chromium.
From the repository root, with those prerequisites in place, run

```sh
node design/browser-capture/eval/capture.mjs
```

It loads the file offline and checks partial selection, a keyboard preview,
manual entry, consent after edits, cancellation, duplicates in both directions,
the private warning and reload. This check is local and outside CI.
