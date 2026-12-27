# Check a paragraph missing from Search

1. In Inspector or the Atlas, find the note’s vault and its path inside that vault.
2. Open **Status** (`g`, then `t`). Under **Why is a paragraph missing from search?**,
   choose the vault, enter the exact path including `.md`, and paste a distinctive
   phrase from one line. Match the capitalization and spaces.
3. Choose **Check phrase**. Compare the line numbers with the original Markdown.
   After a recent edit, wait for the index to catch up and choose **Check phrase**
   again. Refresh updates the Status counts only.

After a complete search, Status reads the same path once more. Even hits that
agree with the first read can predate a save.
If the note changed during the check, choose **Check phrase** again after
saving. If Status could not verify the version, follow the message before
retrying. For an incomplete note, open it in Inspector. For a missing note,
check the path and your access. When both reads return the same checksum but
search returns a different version or unexpected hits, Status warns that the
index may be behind.

Try the [manual edits example](../../../eval/manual_edits/README.md). With
`marigold`, the source at `sources/stall.md` has text hits on lines 6, 10 and 11.
In `stall.md`, search finds observations 10 and 11. The paragraph on line 6 is
readable but has no hit of its own. With `Kiosk`, both titles match without a
line number. Only the source also has a text hit on line 2. In the ordinary note,
line 2 is title metadata. Metadata, headings, relations and fenced code can
contain the phrase without getting their own line hits.

Hand edits are unsupported. A pasted bullet can inherit an author without a
record of who pasted it. If you can verify a fact and have write access, use
**New observation** in Inspector with authentic evidence in the intended vault.
Keep private notes and their evidence private.

## Limits

- The check uses your current access. It sends a detailed `read`, then a
  case-sensitive, literal `search` scoped to notes at that path in that vault.
  A complete search triggers one more detailed `read` of that path.
  Search’s usual word matching, filters and historical dates do not apply.
  The form keeps the phrase in memory only. Editing a field clears the result.
- Paths containing `*` would expand the search and cannot be checked. Use
  single-line paths and phrases, without spaces at either end of the path.
  Each check uses at most two reads (up to 2,000 lines each) and one search
  page (up to 200 hits). The server’s byte limits also apply.
- An incomplete answer, a change between reads or missing access leaves the
  comparison unconfirmed. A missing note and one outside your access can look
  identical. Check the path, access and **Left out** counts. Those counts
  cover all readable vaults and cannot identify a particular file.
- A match or a complete negative result covers only the version served.
  Both tools can lag behind the file on disk. Equal checksums
  cannot reveal an edit undone between reads. This check cannot inspect disk,
  establish authorship, refresh the index or change a note.
