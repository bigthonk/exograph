# The morning recap

"While you were away", at the top of the Briefing: what the viewer's whole memory gained
since the last recap they marked as seen, how much of it was read, a replay on the map, and
the way from each change to its source (issue 695).

**Evaluation question.** briefing-5 of [`eval/briefing`](../../../../eval/briefing/README.md):
after a night of agent work, does the first page show what changed, by whom, and how much of
it was read?

```tsx
import { MorningRecap, useMorning } from '../recap/morning';

const morning = useMorning();
// The page goes by `morning.session`: its vaults are those the viewer may read now.
<MorningRecap morning={morning} />;
```

It needs the session, the router and `ThemeProvider` above it, as every view has. The hook
and the card are apart so that the page can move between its states without a new reading.

## How many runs are behind these reports?

In **Briefing → While you were away**, choose **Group by receipt** when the
recap contains reports in the [writers evaluation](../../../../eval/writers/README.md)
format. Each claim in each vault shows its report count, distinct visible runs
and reports of unknown origin. These totals include **Arrived late**. The four
tiles and replay still cover the usual window.

For example, seven reports that the guard was tested trace to four mentions of
job-17 (pass), one of job-18 (fail) and two unknown origins. Both outcomes stay
visible. Open a run to inspect its exact receipt line or follow **Inspect source**
on an original report. A correction stays visible even with the run closed.
Choose **Group by receipt** again to return to all changes and **Mark as seen**.
Opening and closing groups leaves your seen mark and deferrals alone.

**Partial count** means Activity could not supply all the writes or lines.
Other outcomes may be missing. A readable report in a shortened entry stays
visible with unknown origin. Retry the reading before drawing conclusions.

- Use the same vault for [reports](../../../../eval/writers/reports.md) at
  `sources/reports.md` and [receipts](../../../../eval/writers/runs.md) at
  `sources/runs.md`. Use the exact headings and compact JSON shown there.
  Each agent quotes one report as a stated fact (`- [fact] {…} #stated`) with a resolved
  `src:[[Reports]] @m1` citation for the first record, `@m2` for the second,
  and so on. Other prose stays in all changes.
- Only an exact quote at that message can lead through `run` or a chain of
  `copy_of` IDs within the claim. Missing, inaccessible or conflicting records,
  cycles and unverified citations leave the origin unknown. A missing receipt
  says nothing about success or failure. The recap trusts recorded IDs. It
  cannot authenticate a run, prove statistical independence or check that
  different runs used comparable inputs.
- **Read the recap again** after indexing corrections. Source reads use the
  current viewer and require whole, checksum-matched files (up to 2,000 lines
  each) and Web Crypto. Report citations share the detailed record budget.
  The two source reads per reporting vault have a separate 60-call budget.
  **Read further** raises both limits. Separate reads can see different edits.

## What still needs a decision?

In **Briefing → While you were away**, choose **Unresolved only** to look through all the
agent writes in the recap, including those behind “Show more” and those marked “Arrived late”.
Use **Inspect source** on a question or the decision above it to open that line’s evidence.
Choose **Unresolved only** again to return to all changes. Only there can you mark the
whole recap as seen. Switching views neither saves a mark nor assigns or escalates work.

This asks [briefing-1](../../../../eval/briefing/README.md) of the morning recap (#974).
It covers explicit `[question]` and `[contradiction]` lines in this window and questions
you deferred here. Other older questions and questions written by hand may appear in
the project’s Open questions instead.

- A link like `[[Berth plan#^abcdef123456]]` groups questions under that exact decision
  or correction, even if it predates the recap. The listing must identify one note in
  the same vault and the record must contain the line. A question can concern several
  decisions. Without a verified decision link it stays under its own note.
- A question leaves when it ends or its replacement takes effect. As in the project
  briefing, a disagreement also leaves when every line it disputes has been replaced.
  A future correction waits for its start day. Ordinary replies, similar wording and
  silence prove nothing about resolution.
- Missing support flags absent evidence, a source that did not resolve, or a missing
  or unresolved code anchor. An explicit owner statement can stand on its own.
  A failed read leaves the status uncertain. A partial list cannot establish that
  nothing remains. Use “Read further” for a reading limit or “Read the recap again”
  after access or records change.

## Bring a question back later

In **Unresolved only**, pick a future date under **Defer until** beside a question
or disagreement, then choose **Defer**. Review **Your deferrals** below the list,
inspect a source or choose **Undo defer**. Deferring leaves the original write in
all changes. It neither marks anything seen nor changes the shared memory.

- The question returns on that day in your browser’s time zone, even on an open
  page. A changed record brings it back earlier. Look for the reminder beside
  **Unresolved only**. A confirmed answer appears as **No longer open** in your
  deferrals. Remove the reminder with **Undo defer**, or set a new date on a
  question that is still open. Once removed, an older question leaves the next
  reading if it falls outside the recap window.
- On each reading, including after **Mark as seen**, the recap checks the exact
  vault, path and line again. It checks explicit line citations, replacements,
  incoming reviews (including rebuttals), linked source checksums and code drift
  status. An unrelated write or a link between whole notes, without a
  reference to the line, leaves the question deferred.
  There is no background job. Changes appear after indexing and a fresh reading
  (live refresh, reopening the page or **Read the recap again**). Edits that
  change a line ID and moves cannot be followed automatically. If the same
  reference now returns a line outside the question and contradiction
  categories, **Line changed** links to it.
- A gap in Activity or the graph pauses all deferrals, including unknown
  observation counts and late writes with no line IDs. So do a change in
  readable vaults since the last seen mark, a failed reading or unreadable
  deferral storage. The recap can still check a saved line directly when an
  incomplete graph omits its note. It resolves decision titles only in
  vaults whose note listings are complete.
  A gap in detailed records, replacement checks or links pauses only the
  questions that depend on them. A confirmed missing source or a code anchor
  reported gone counts as a change. Missing records stay unavailable, with
  no saved words to display. Losing access hides a vault’s reminders. They
  stay in the browser and are checked again if access returns.
  **Read further** increases the budgets for detailed records and relation
  checks (60 calls each to start). A relation answer with more than one page
  (up to 100 edges per line), a cut answer or missing Web Crypto prevents
  verification.
- The browser keeps `exograph.recap.deferred:<viewer>` separately from the seen
  mark. It contains references, days and revision fingerprints, with the same
  viewer and origin limits as the mark below. Clearing browser storage or using
  **Forget what this browser keeps** in Briefing removes both. If the browser
  refuses to remove deferrals, the recap reports this and offers **Clear deferrals**
  to try again. **Forget the last recap** alone leaves deferrals in place.

## How it is put together

| File               | What it holds                                                                                                                                                              |
| ------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `read.ts`          | One reading: [`../window`](../window/README.md) for what changed, and the titles, lines and places from the same answers, as [`../player`](../player/README.md) takes them |
| `questions.ts`     | The question and citation records to check, and which still need a look                                                                                                    |
| `reports.ts`       | How quoted reports trace through copies to visible execution receipts                                                                                                      |
| `deferred.ts`      | Personal references and dates in this browser                                                                                                                              |
| `evidence.ts`      | Line revisions from detailed records and one hop of `links`                                                                                                                |
| `queue.ts`         | Which questions are deferred, due or changed                                                                                                                               |
| `replaced.ts`      | What became of the lines the recap shows: whether a later line replaced one, and which holds instead                                                                       |
| `seen.ts`          | The last recap marked as seen, in `localStorage`                                                                                                                           |
| `useMorning.ts`    | The viewer's access as it is now, and the reading that goes with it                                                                                                        |
| `MorningRecap.tsx` | The card                                                                                                                                                                   |
| `slot.ts`          | `DiscoveryCard`, the type of an optional card under the recap. The page shows it when it is asked for: the discovery panel, or `<BriefingPage discovery={Card} />`         |
| `testing.ts`       | An invented night, for tests only                                                                                                                                          |

- **The map** is the Atlas's own layout of the same listings, with the relations between
  notes. Citations and code anchors are drawn only where they are new.
- **Order.** A line plays at its write. A new note or connection has no recorded time or
  author, and is given none: it plays with the first agent write to its note, or last.
  A write that Activity shortened, or whose author it shortened, has no name on its
  card and none in the replay. The replay counts it among the changes without a named
  contributor.
- **Replaced lines.** Activity does not say that a line was replaced, and lists no line a
  person wrote. So the notes of the writes are read (`read`, at `detailed`) for their
  `superseded_by`, skipping notes whose listings count no replaced line unless a question
  or its citation needs a detailed record. These checks share the same budget. A replaced line is
  marked "superseded" and struck out, and the words of the line that holds instead stand
  under it, with a link: the correction may be many writes further down, or in none. A line
  corrected twice leads to the last correction. A replacement that starts on a later day is
  named with that day, and the line is not marked until then.
- **What was not checked says so.** A recap makes at most 60 of these reads, in the order of
  the page, and "Read further" allows more. A line whose record could not be read says "Not
  checked for a replacement", and the card says why. The counts do not rest on these reads,
  so such a recap can be marked as seen.
- **Late writes**, indexed after the last recap though made before it, are listed apart.
  They are not in the counts or the replay.

## What moves the start of the next recap

Only "Mark as seen". Opening the page, watching, leaving in the middle of the replay and a
reload change nothing, so no part of a night is lost. The replay itself starts from the
beginning again: how far it had played is not kept.

A reading that is not whole cannot be marked. When a tab with an older recap marks it after
another tab marked a later one, the later one stays.

`exograph.recap:<viewer>` holds the `Visit` of the window reader: the time, the readable
vaults, note paths, the ends and names of links, and the write ids of the last day. No note
text, no title and no token. "Forget the last recap", and the Briefing's own Forget, remove
it. As with the rest of the Briefing's memory, the browser keeps it per origin: two roots
served in turn on one port to the same identity share it, and then notes of the other root
look new when the vault ids are the same.

The entry grows with the memory. A browser gives an origin about 5 million characters.
When it refuses the entry, the mark holds for as long as the page and the card says so.

## Access

The page asks `GET /api/session` again whenever the memory may have changed (a write in the
live stream, the window coming back to the front). A replay starts only once the server has
answered that the access is still the same.

When the readable vaults changed, everything read before leaves the page at once, and it
reads again from the same start. It also leaves when a new reading finds the change itself,
and when the server now names another viewer for this tab. Until such a moment a page that
is left open keeps what it shows, as every view does. A credential that is refused signs the
tab out.

## Try it

```sh
cd ui && npm ci && npm test -- src/recap src/briefing     # no server and no network
npm run e2e -- briefing.e2e.ts                            # a real server and browser
```

The journey is `ui/e2e/briefing.e2e.ts`: an evening's recap is marked as seen, two agents
write through the real server, and the browser's clock moves on by ten hours.
