# Check a decision before saving

In **Add a memory**, choose **Decision**, type the decision and select
**Check related decisions**. In **New observation** or **New note**, enter
`decision` as the category and use the same button above Preview.
Run the check after filling in the form. Editing the draft or changing
access clears the results.

The check searches notes you can read, including read-only vaults, across
topics. **Same wording** means the decision text matches after ignoring
spacing and code anchors. **Possible overlap** means the lines share
words. They may agree, disagree or concern different
things. Compare amounts, dates and context yourself.

Each result cites its vault, note and line ID. **Open decision** expands
the original line, author and provenance in place. Edit the draft and
check again, cancel, or continue with **Save** or **Append**. The check
never merges lines or writes anything. The destination note's existing
checks still apply.

## Limits

- One search takes up to four seconds and asks for 20 hits. It uses the
  two distinct words starting with a letter, preferring longer words without
  digits. It keeps Q3 but ignores 90days and standalone numbers so a changed
  amount can still match.
  Without such words it searches the wording itself. A draft made entirely
  of code anchors uses their full text. If any line holds both search words,
  lines with only one are left out. The check can miss paraphrases, different
  wording and recent changes.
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
