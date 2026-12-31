# Check a save after a lost reply

If **Save** or **Append** gets no clear reply while adding one observation
to an existing note, keep the form open. Choose **Check last save** above
the draft. The check only reads. You can edit the draft and check again.
It still checks the fields you sent, including citations and dates.

- **One new observation** shows the recorded line, its number, line ID
  and write ID. Follow the link to inspect it. Identical lines can share
  an ID, so in that case the link opens the note and tells you which line
  to find. Opening the link leaves the form. Copy any further edits first.
- **Unchanged** means the original revision was still there at the time
  of the check. An earlier copy does not count. A request may still be
  in flight. If the note changed, review the new lines before deciding
  whether to save again.
- Multiple matches, a different author, a changed history, or incomplete
  write details leave the save unresolved. If offline, missing access or
  waiting for indexing, try the check again once reads are available.
  A missing note cannot establish that the save failed.

The check compares a complete detailed read with the original vault,
path, checksum and ordered observations. It looks for one matching write
immediately after that revision by the same signed-in person and UI version.
It cannot distinguish another session sending the same request as that
person, reconstruct manual edits, or tell whether a later correction
replaced the line. A new submission replaces the previous check. Closing
the form, reloading or switching identities discards it. New notes have
no original revision to check.

When a detailed page is too large, the check requests smaller pages.
If even one observation exceeds the limit, the ordinary text comparison
can still work. Without the original write details, the check can only
tell you whether the revision is unchanged. A previously unindexed line
can gain a write ID without counting as a new observation. After a match,
a later unrelated line can still be awaiting indexing. A possible
duplicate with missing details leaves the save unresolved.

To exercise lost replies with disposable test homes after
`ui/scripts/check-web.sh checks`, run from the repository root.

```sh
export EXOGRAPH_BIN="$PWD/target/portable/$(rustc --print host-tuple)/debug/exograph"
for mode in local hosted; do
  node --experimental-strip-types ui/src/compose/lost-reply.mjs "$mode"
done
```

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
The comparison shows the search snapshot, with citations for corrections.
Press **Escape** or choose **Back to draft** to return to the text and
selection you left. The topic or note, vault, sources and other fields stay
in the form. Run **Check related decisions** again for a fresh search.

On return, **Save** or **Append** waits while the app checks your access
and reads the destination again. If the note changed, review **What
changed** and select **Keep this destination** or choose another. If an
existing note is missing, inaccessible or points somewhere else, check the
path and permissions and try again. A new note can still be created at an
unused path.

## If the compared decision changes

**Save** and **Append** recheck the last decision you opened, even after
edits to your draft or a change of category. Searching alone selects
nothing. Opening another result replaces the selection.

- If someone corrected the decision, **Updated comparison** shows the
  reviewed line, the new replacement information and your unsaved text.
  Read them together and choose **Use updated comparison**.
- If the original line ID is gone from the readable note, choose
  **Continue without this comparison** to release that selection. An edit
  by hand can change the ID. Search again to find the new wording.
- If the app cannot verify access or read the required details, it keeps
  your draft. Check access and try saving again. A missing or inaccessible
  note cannot establish whether a decision was withdrawn.

Comparison and confirmation never write. Use **Save** or **Append** again
to submit the draft. Each attempt checks the selected decision again.

The draft stays in the open form for this signed-in person. Closing the
form, switching callers, signing out or reloading the page discards it.

If the server rejects the tab’s token while **Add a memory**,
**Correct a memory**, an Inspector composer (**Correct** / **Supersede**,
**Endorse**, or **New observation**), or a Review dialog (**Endorse**,
**Correct** / **Supersede**, or **Dismiss**) is open with unsaved edits,
paste the new link or credential into the sign-in form in that tab.
The tab keeps the person’s inputs (text, topic or note path, kind or
category, vault, evidence choice, where it was said, optional dates,
and for corrections the target line) in memory until the next successful
sign-in. It reopens the form only for the same caller with read and write
access to that vault in the same memory root. A page reload, including
following a link that loads a new page, loses the draft.

The UI sends `Exograph-Root-Id: request` when fetching the session.
Only a signed-in response can return the identifier in that header.
The server stores a random identifier in `.exograph-root-id`
at the root. Moving, restoring or copying the root with this file keeps
its identity. Without the file a new identity is created. If either
session lacks the identifier, including on older servers, the tab cannot
recover the draft.

The restored form resolves the topic or target line again, then reads
the target note in a new write session before saving. In **Add a memory**,
choose any source or ambiguous note again. In corrections and Inspector
composers, added source citations are kept as unconfirmed inputs to review
and validate again before writing, while original line sources stay
unchecked so you confirm each one again. Repeat any comparisons. If you
already tried to save, check the note before saving again. Recovery never
submits a write.

Review opens the same action and asks for a fresh draft of the line.
It keeps both the source title and where the owner stated it, even if
you switched evidence choices. Confirm any original sources again.
If the line cannot be read, you can copy your text or try again.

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
  the cited line in the Inspector for the new wording. The save check
  compares the original line and all its direct replacement IDs. A result
  missing replacement details cannot be opened. The check ignores unrelated
  edits to the note and shows up to three direct corrections, new ones first.
  Follow further corrections in the Inspector.
- The check and the write are separate requests. A correction can still
  arrive between them. Only the destination has a checksum enforced
  by the write itself.
- An incomplete check, timeout or error leaves the draft available. Try
  again with the same button. Even a completed check with no close matches
  cannot establish that the decision is unique.

## Narrow-screen keyboard check

After `ui/scripts/check-web.sh checks`, run this from the repository root
with the same Chromium installation. It uses temporary local and hosted
roots. A second session edits the destination, then corrects the compared
decision from a third note. The check covers focus, selection and one deliberate
append after renewed review at 360 × 740.

```sh
EXOGRAPH_BIN="$PWD/target/portable/$(rustc --print host-tuple)/debug/exograph" \
  node --experimental-strip-types ui/src/compose/decision-keyboard.mjs
```
