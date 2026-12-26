# Open a citation from the command palette

Press Cmd+K (Ctrl+K outside macOS) and paste one reference. Wait for **Open exact
line** or **Open exact note**, check the vault and path, then press Enter. Escape
returns focus without leaving the page. After opening, use browser Back to return.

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
For a duplicate name, use the arrow keys to pick a vault and path, then Enter to
check it. Press Enter again to open the verified result or choose **Check another
note with this name** to return to the list. When in doubt, copy the
full vault and path. The server gives paths priority over titles and may report
duplicates from just one vault. A vault prefix such as `team/quay/` always names
a vault, even if there is a folder with that name.

The palette reads the current note with your session and checks again on Enter.
It opens the cited line even if another line replaced it. Identical lines share
an ID. The Inspector selects the first. **No exact match** means the title
differed or the note has no such observation. Files in `sources/` have no
observation IDs. Omit the anchor to open one. **Could not verify** includes
unavailable notes, lost access, incomplete replies and checks that would take
more than 25 read requests. It says nothing about whether a private note exists.

Use ordinary words or search facets for general search. The palette does not
follow URLs, expand aliases or run pasted code. Citation visits stay out of
palette recents. The Inspector address still includes the vault, path and any
line ID in browser history.
