# Open a citation from the command palette

Press Cmd+K (Ctrl+K outside macOS) and paste one reference. Wait for **Open exact
line** or **Open exact note**, check the vault and path, then press Enter. Escape
returns focus without leaving the page. After opening, use browser Back to return.
For a line ID, the palette checks up to 25 pages of the note for other
occurrences. A unique line still takes one Enter to open.

| Example                                           | What it checks                           |
| ------------------------------------------------- | ---------------------------------------- |
| `org:policies/flexible-location.md#^974d9ed39090` | The cited observation in the named vault |
| `team/quay/projects/crew.md`                      | A note in a team vault                   |
| `policies/flexible-location.md`                   | A path in the vaults you can read        |
| `[[Flexible location#^974d9ed39090]]`             | An exact title and observation ID        |
| `[[Flexible location]]`                           | An exact title                           |

Use `:` or `/` after the vault. A line ID is 12 hexadecimal digits after `#^`.
Put a path with spaces in `[[double brackets]]` when it has no vault or line ID.
This leaves questions like “who wrote README.md” in general search.

## Compare notes with the same title

1. Paste a reference such as `[[Flexible location#^974d9ed39090]]`. If several
   notes match, use the arrow keys to choose a vault and path. Enter on the
   instructions does nothing. Enter on **Preview** checks just that note.
2. Compare the cited line with the nearest nonblank line above and below it.
   For a duplicate, the preview also looks for the closest `[decision]` or
   `[supersedes]` observation on each side, even across read spans. These are
   nearby statements and may concern a different topic. Without an ID, the
   preview starts at the first observation if one was read. Looking for a
   later decision can take extra time on a long note. For a title without
   a line ID, **More context may follow** means you can open the verified
   note even though the preview stopped at the read limit.
3. Choose **Check another note with this name** to compare another result, or
   press Enter on **Open exact line** or **Open exact note** to open this one.
   A fresh read checks access, the match and the note version. If the note
   changed, choose **Check another note with this name** and select the same
   path again, or clear the field and paste the citation again.

A title alone cannot identify the sender's vault. When in doubt, ask for the
full vault and path. The server gives paths priority over titles and may report
duplicates from just one vault. A vault prefix such as `team/quay/` always names
a vault, even if there is a folder with that name.

## Compare repeated lines in one note

Identical observations can share a line ID, even across separate writes.
When the ID repeats, use the arrow keys to compare **Occurrence** rows in
file order. Each shows the vault, path, file line number, nearby text up to
the next copy, and available write ID, actor, stamp date and provenance.
**Write ID unavailable** means the read supplied no ID. Neither a date nor a
shared write ID proves which copy the sender meant.

The Inspector link accepts only the line ID and could select the first copy.
Enter on a preview does nothing. Choose **Open note without selecting a line**
to recheck the note and open it without a line ID. In the Inspector, compare
the line number and write ID under **Technical details**. Ask the sender for
those details if the context is inconclusive. If the order, provenance or note
version changes during the recheck, paste the citation again. A later edit
can still change what the Inspector reads.

If the note continues after 25 reads, the palette shows any occurrences found
so far and cannot verify uniqueness. It offers no link for that citation.
Remove the anchor to open the note itself.

## Access and history

The palette reads the current note with your session.
It opens a unique line even if another line replaced it. **No exact match** means the title
differed or the note has no such observation. Files in `sources/` have no
observation IDs. Omit the anchor to open one. **Could not verify** includes
unavailable notes, lost access, changed previews, incomplete replies and checks
that could not verify the title or cited line within 25 read requests. It
says nothing about whether a private note exists.

Use ordinary words or search facets for general search. The palette does not
follow URLs, expand aliases or run pasted code. Previews leave the current page
and search history alone. Citation visits stay out of palette recents. Browser
history includes the opened Inspector address with the vault, path and any
line ID.
