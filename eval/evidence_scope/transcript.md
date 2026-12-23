# What each line cites, and what its session was served

Printed by `run.py`, which fails when a run differs. `README.md` says what the words mean.
None of them says that a writer read, used or relied on a place.

## One session, then a fresh one

A session searches code, notes and commits for "water". One of the hits is about water
balloons. It writes a line with one source.

> `- [decision] Water the beds before eight. #inferred src:[[Garden walk]] (2026-02-04)`

It reads the first line of `pump.py` and writes again. The source of this line was never
served to it.

> `- [decision] Forty minutes at most code://example.test/garden/pump/pump.py#L1@<commit> #inferred src:[[Frost log]] (2026-02-04)`

A fresh session of the same caller asks `links` what the first line's session was served
and which code `hose.md` cites, then writes.

> `- [decision] Start with the far bed. #inferred src:[[Garden walk]] (2026-02-04)`

| | First write | Second write | Fresh session | By hand | First write, to Bob |
|---|---|---|---|---|---|
| `sources/walk.md`, about watering | cited and served | served, not cited | cited, not recorded as served | unknown | cited and served |
| `sources/party.md`, about balloons | served, not cited | served, not cited | unknown | unknown | served, not cited |
| `pool.md`, Alice's private note | served, not cited | served, not cited | unknown | unknown | unknown |
| the commit, "Water the beds from the pump" | served, not cited | served, not cited | unknown | unknown | served, not cited |
| `pump.py#water_beds` | served, not cited | served, not cited | unknown | unknown | served, not cited |
| `pump.py#L1` | unknown | cited and served | unknown | unknown | unknown |
| `sources/frost.md`, without "water" | unknown | cited, not recorded as served | unknown | cited, serving not recorded | unknown |
| `watering.md`, as the second write left it | unknown | unknown | served, not cited | unknown | unknown |
| `hose.md`, which cites `pump.py#L1` | unknown | unknown | served, not cited | unknown | unknown |
| *calls counted* | search 2 | note_append 1, read 1, search 2 | links 2 | no record | in the log only |

"By hand" is a line typed into a note. "To Bob" is the first line again, reviewed by
someone who may not read Alice's vault: her note is missing, and no tool says so.

## Two sessions of one server

Both belong to one credential and are open at once. The first searches for "balloons"
before the second opens. The second writes without a call, reads the frost log and writes
again.

| | Searched | Opened beside it | Its second write |
|---|---|---|---|
| `sources/party.md`, about balloons | served, not cited | unknown | unknown |
| `sources/walk.md`, about watering | cited, not recorded as served | cited, not recorded as served | cited, not recorded as served |
| `sources/frost.md`, without "water" | unknown | unknown | served, not cited |
| *calls counted* | search 1 | none | note_append 1, read 1 |

## An answer cut by size

40 notes match "mulch". The detailed answer is over the size limit and loses hits from its
end. The session writes, repeats the search with concise results, which fit and hold no
text, and writes again.

| | After the cut answer | After the concise one |
|---|---|---|
| `sources/walk.md`, about watering | cited, not recorded as served | cited, not recorded as served |
| hits the cut answer kept, their text shortened | served, not cited | served, not cited |
| hits it dropped | unknown | served, not cited |
| *calls counted* | search 1 | note_append 1, search 2 |

Another session reads the first 20 lines of a long file and writes. It then asks for the
whole file, gets a text cut before its end, and writes again. The record names the whole
file, not the part that was sent.

| | After its first 20 lines | After the cut text |
|---|---|---|
| `sources/walk.md`, about watering | cited, not recorded as served | cited, not recorded as served |
| `gauge.log#L1-L20` | served, not cited | served, not cited |
| `gauge.log` | unknown | served, not cited |
| *calls counted* | read 1 | note_append 1, read 2 |
