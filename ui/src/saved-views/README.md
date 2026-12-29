# Saved views

A saved view is a named bookmark of the Atlas: its filters, selection, date and up to
twelve pinned notes. It is opened, removed and shared from **Saved views** above the vault
tree ([the storage and reference decision](../../../docs/decisions/2026-12-23-saved-views.md)).
This page is about what changed in one since you last checked it (issue 888).

## Follow a small set of decisions

1. On the Atlas, open each note you follow and press **Pin selected note**. Name the view
   and press **Save view**.
2. Under **Local bookmarks**, press **Changes** beside its name, then **Set checkpoint**.
3. When you return, press **Changes** again. It lists what is new, what changed and what is
   no longer visible since the checkpoint. The words of an entry open its line on the map,
   **Evidence** opens it in the Inspector with its sources and author, and **Newer line**
   opens the line that replaces it. A note whose entry was edited or removed opens by its title.
4. When you are done, press **Move checkpoint here**. Until then every check compares with
   the same checkpoint.

Only **Set checkpoint** and **Move checkpoint here** mark anything as seen. Opening the view,
checking, following a link, live activity and a reload do not. A check runs when you ask for
it, so an open panel shows the moment it was read; **Check again** reads anew. The checkpoint
is of what the panel shows, so an entry written after that check is new at the next one.

**Remove checkpoint** starts over, also when a check fails. Removing the bookmark removes
its checkpoint too, even when the panel cannot be loaded.

## What counts as an entry

An entry is one observation line.

- **A view with pins or a selected note** covers those notes, wherever they are.
- **Any other view** covers the notes of its vault and folder, or of every vault it does not
  hide when it has no vault.
- The view's filters for category, provenance, author, drift and replaced lines choose
  among the lines. On the map the same filters choose notes. A view of a past day has the
  lines that hold on that day.

An entry is shown by its words. Where they point at another line, as in
`Block [[Legacy API#^…]] deployments`, the title of that line's note stands in its place,
without the id: "Block Legacy API deployments". Only the pointers that a `[supersedes]` line
ends with are left out, since they name the lines it replaces and are no part of what it says.

| The panel says             | It means                                                                                                                                                                                           |
| -------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| New in this view           | The checkpoint does not have the line. It may be a correction with an old date, or an older line that the filters let through now                                                                  |
| Changed                    | The same line is now replaced, started or ceased to hold, or the code it cites compares differently                                                                                                |
| Code not compared          | Code the line cites is not available here now, or was not at the checkpoint. Whether it changed is not known                                                                                       |
| No longer in this view     | The line is still in its note, but not on the view's day or not within its filters                                                                                                                 |
| Edited or removed          | Its note was read whole and does not hold the line as it was. An edited line has a new id, so its new words are another entry, unless the note had the same ones already. The title opens the note |
| No longer listed           | A complete listing does not name the note. It may have been removed, renamed or moved, or the server may leave it out, as it does a note over 8 MiB                                                |
| In a vault you cannot open | The vault is not among those you can read now. Nothing is said about whether the entry still exists                                                                                                |
| Not checked                | The reading did not get there: a page or size limit, or a note that could not be read                                                                                                              |
| Visible since then         | The entry is in a vault that was not open to you at the checkpoint, so it may be older than that                                                                                                   |

"Nothing changed" is said only after the whole view was read. A reading that fell short says
what is missing, and no checkpoint can be set from it, since old entries would look new
later. Nor can one be set from a view that holds no entry.

## What is stored

`localStorage` has one entry for each checkpoint, `exograph.checkpoints.1.<bookmark id>`:
a time, and digests of the reader, the open vaults, the notes, the lines, how each line
stood and which write made it. The digests are SHA-256 with the random salt of the
bookmark's own reference, cut to 128 bits (64 for how a line stood and its write, 32 for
each of its code anchors). There is no text, title, path, vault, line id, name or token, so
an entry that is gone can be counted but not named. The digests are no encryption: someone
with this browser profile can test a guess, and can see how many notes and lines there are,
and when the checkpoint was set. The bookmark beside it holds the name you gave it and your
actor and chain, as before.

- **Identity.** A bookmark and its checkpoint belong to one mode, actor and chain. Another
  person or agent chain on the same browser sees neither.
- **Root.** The server gives no id of its root, so two roots served in turn on one address
  look alike. The browser keeps storage apart by origin; beyond that, a check has to meet at
  least one line of the checkpoint, by its place, words and write, before it calls anything
  new or gone. When it meets none it says that this may be another root, and lists what is
  there without a claim. When no line of the checkpoint has a recorded write, as in notes
  written by hand, place and words have to do, and the panel says so. A copy of a root
  cannot be told from the original.
- **Access.** The server is asked who you are and what you can read before and after each
  reading. If that changed, the page starts again with the new access and shows none of it.

## Limits

- One check lists at most 64 pages of notes and reads at most 100 notes, those of the
  checkpoint first. A checkpoint holds at most 2,000 entries. Pin the notes that matter and
  save them as a view of their own when a view is larger.
- A line that disputes another is listed only if it belongs to the view itself.
- Without a date of its own, a view is judged on this device's day. A server elsewhere may
  be a day ahead.
- Identical lines of one note share an id, and count as one entry.
- A replaced line that has an end of its own does not say from which day it is replaced. The
  panel says that a newer line is recorded and links to it. It reports neither that day nor
  the line's own end as a change.
- A word that introduces the pointers at the end of a `[supersedes]` line stays in the words
  shown: "Refunds take 45 days, replacing".
- Checkpoints stay in this browser. They do not follow you to another device or port.

## The files

| File               | What it holds                                                                |
| ------------------ | ---------------------------------------------------------------------------- |
| `SavedViews.tsx`   | The panel above the vault tree, and opening a bookmark or a shared reference |
| `bookmarks.ts`     | The bookmarks in `localStorage`                                              |
| `reference.ts`     | A view as a reference of salted selectors, and back with the reader's access |
| `ChangesPanel.tsx` | **Changes**: one check, what it found, and the buttons of the checkpoint     |
| `reading.ts`       | What a view holds now, and what could not be read                            |
| `compare.ts`       | A checkpoint against a reading                                               |
| `checkpoint.ts`    | The checkpoint in `localStorage`                                             |
| `testing.ts`       | An invented memory for the tests                                             |

```sh
cd ui && npm test -- src/saved-views     # no server and no network
npm run e2e -- saved-views.e2e.ts        # a real server and browser
```
