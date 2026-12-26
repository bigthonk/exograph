# Search results by recorded origin

A decision that ten notes copied fills the first page and pushes a competing account down.
**Group by origin**, beside **Show on Atlas** above the results, lists the copies under the
best ranked of them, so each other source moves up. The list by rank stays the default.

## Use it

1. Search as before, and set the facets. Only the hits they leave are grouped.
2. Choose **Group by origin**. It adds `group=origin` to the address, so Back, a reload and a
   link open the grouped list. Choose it again for the list by rank. Neither searches again.
3. Each row says which hit it is by rank. Under it stand the origins its line leads to, and
   **Show 9 more hits with this origin** lists the others. The arrow keys follow what is
   listed.
4. **Disagreement** and **Correction** name a line that contradicts or replaces hits of the
   group, whether or not the search found it. "hit 14" selects it here; the name opens it in
   the Inspector.

Back from the Inspector restores the unfolded groups, the selection, the focus and the scroll
position. A group that holds the selected hit is never folded.

## What shares an origin

The rules are those of [resonance](../atlas/resonance/README.md#what-counts). `src` citations
and code anchors are followed to a source, a code file or a commit, also through another note.
Hits are one group when they lead to the same set of origins, every citation could be
followed, and they contradict and replace the same lines. A line of a source counts as that
source.

Words, titles, authors and dates never put two hits together, and neither do two source files
with the same bytes. A line that disagrees or corrects is never folded under the line it speaks
against, even when both cite the same source. Two such lines are one group only when they say it
of the same lines and lead to the same origins.

| A row says                | Meaning                                                               | Grouped   |
| ------------------------- | --------------------------------------------------------------------- | --------- |
| Origin: `harbour-minutes` | Every citation led there                                              | yes       |
| No origin recorded        | The line cites nothing. The record says so                            | no        |
| Origin not fully known    | A citation is missing, not yours to open, unclear or too long a chain | no        |
| Origin not known          | Its records could not be read, or are gone since the search           | no        |
| Origin not checked yet    | The lookup is on its way                                              | as before |
| … could not all be read   | A contradiction or correction may be recorded that is not named here  | no        |
| nothing                   | Code, history or a whole note: there is no line to trace              | no        |

## Limits

- One origin can hold different claims: ten decisions of one meeting are one group. Unfold it
  before you take the first row for all of them.
- Separate origins are recorded apart. They are not proved independent: one may draw on the
  other without saying so.
- Only recorded pointers count as disagreement. No mark means none is recorded that you may
  see, not that everybody agrees.
- A disagreement is named also when its line, or the hit, was replaced since. The row of a line
  says that, and so does the Inspector.
- A source belongs to one vault, and citations stay within it: copies in two vaults are two
  groups. Lines of two vaults that cite the same code file or commit are one.
- A source you may not open looks the same as one that is missing. What stands under the row names
  neither; the line itself is given as it is written, here and in the list by rank.
- After a write, the origins are looked up again with the search. What was found stays until the
  answers are in, and when they fail, as the hits do. So what stands under a row can be as old as
  the row.
- When the server refuses a lookup, an alert says so, and nothing more is looked up until
  **Try again**. One that follows a write fails quietly, and the next reading asks again.
- The links are those of today, so a search with `as_of` is listed by rank.
- Only the hits read so far are grouped. **More** adds to the groups.
- It costs one `links` call for each line hit, one more for each further 200 links of it, and the
  calls that follow its citations through other notes. After 12 calls a hit is left as not fully
  known. The list by rank makes none.

## Files

| File             | Holds                                                                                           |
| ---------------- | ----------------------------------------------------------------------------------------------- |
| `origins.ts`     | Following a hit to its origins, the groups, and the address. Pure but for the calls it is given |
| `useOrigins.ts`  | When the hits shown are looked up, and what stays meanwhile                                     |
| `GroupNotes.tsx` | What stands under the first row of a group                                                      |
| `testing.ts`     | The invented memory of the tests                                                                |

From `ui/`: `npx vitest run src/search`, and the browser journey
`npm run e2e -- search-origins.e2e.ts`.
