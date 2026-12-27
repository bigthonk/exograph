# Check a decision before saving

In **Add a memory**, choose **Decision**, type the decision and select
**Check related decisions**. In **New observation** or **New note**, enter
`decision` as the category and use the same button above Preview.
Run the check after filling in the form. Editing the draft or changing
access clears the results.

The check searches notes you can read, including read-only vaults, across
topics. **Same wording** means the decision text matches after ignoring
spacing and code anchors. **Possible overlap** means the lines share
words. They may agree, disagree or concern different things. Compare
amounts, dates and context yourself.

Each result cites its vault, note and line ID. Select **Open decision**
to compare the original line, author and provenance with your draft.
The comparison shows the search snapshot. It does not follow corrections.
Press **Escape** or choose **Back to draft** to return to the text and
selection you left. The topic or note, vault, sources and other fields stay
in the form. Run **Check related decisions** again for a fresh search.

On return, **Save** or **Append** waits while the app checks your access
and reads the destination again. If the note changed, review **What
changed** and select **Keep this destination** or choose another. If an
existing note is missing, inaccessible or points somewhere else, check the
path and permissions and try again. A new note can still be created at an
unused path. No comparison or confirmation writes or merges anything.
Use **Save** or **Append** to write once, or **Cancel** to discard the draft.

The draft stays in the open form for this signed-in person. Closing the
form, switching callers, signing out or reloading the page discards it.

## Limits

- One search takes up to four seconds and asks for 20 hits. It uses up to
  two of the longest distinct words made of letters. For example,
  “Pay USD500” searches for “Pay” so it can also find “Pay USD750”.
  Without letter-only words it tries words like Q3, then the wording itself.
  Anchors alone, even with punctuation, use the full literal text. If any
  line holds both search words, lines with only one are left out. The check
  can miss paraphrases, different wording and recent changes.
- Up to three matching `decision` lines are shown. Other than exact repeats,
  they must share at least two thirds of the larger set of distinct words.
  For this comparison, digits in a word can vary, as in USD500 and USD750.
  Unreplaced lines come first, then history. Within each group, identical
  wording comes first.
- Corrections are filed as `supersedes`. When an original decision matches,
  the check cites up to three replacements in its vault and marks a known
  future start date. It does not search the corrections themselves. Check
  the cited line in the Inspector for the new wording.
- An incomplete check, timeout or error leaves the draft available. Try
  again with the same button. Even a completed check with no close matches
  cannot establish that the decision is unique.

## Narrow-screen keyboard check

After `ui/scripts/check-web.sh checks`, run this from the repository root
with the same Chromium installation. It uses temporary local and hosted
roots and checks focus, selection, a concurrent edit and one append at
360 × 740.

```sh
EXOGRAPH_BIN="$PWD/target/portable/$(rustc --print host-tuple)/debug/exograph" \
  node --experimental-strip-types ui/src/compose/decision-keyboard.mjs
```
