# Briefing

The page opens with the recap of the whole memory, "While you were away"
([`../recap/morning`](../recap/morning/README.md)). The rest of it, and of this file, is
about one project.

What needs my attention since my last visit? For one project (a vault, or one folder of
it) the page lists:

- **Changes**: decisions and replacements that were written down, or started or stopped
  applying, since the last visit. Each says which: written down late, new, in effect from
  today, starting later, written down with no date of effect, ended, or replaced.
- **Unreviewed inferences**: `#inferred` and `#hunch` lines nobody endorsed or replaced.
- **Open questions**: `[question]` and `[contradiction]` lines that no line has replaced.
- **Stale evidence**: lines whose code anchor drifted, or whose cited source is missing.

Above them are the pins, where the person left off, and a Coverage box that says how much
was read. The evaluation is `eval/briefing/README.md`.

It only reads: `GET /api/graph`, `read` and `GET /api/review`. Endorsing or correcting an
item is done where the item leads, in the Inspector or the Review inbox.

## In the app

`src/app/features.ts` lists the view beside the Atlas, which stays Home (#695). Its chord is
`g b` and its palette command `briefing.open`. With no query the page opens the project it
showed last, or asks which. `home.test.tsx` runs the whole app with it, and
`baseline.test.tsx` opens the Atlas by its own address.

A link to a briefing is `briefingHref(scope, since, show)` from `scope.ts`:
`/briefing?vault=<id>&folder=<path>&since=<YYYY-MM-DD>&show=<part>`.

## Look further back

Under the recap, once a project is chosen, `LookBack.tsx` has a button for each of two
optional parts (#702). One is open at a time, and `show` in the address says which.

- `show=discover`: `DailyDiscovery.tsx` puts the [discovery panel](discover/README.md) on the
  page. `<BriefingPage discovery={Card} />` puts another card there, which gets
  `DiscoveryProps` of `../recap/morning/slot.ts`.
- `show=review`: `private-review/PrivateReview.tsx` puts the
  [private recap](../recap/review/README.md) on the page. `private-review/input.ts` works its
  input out from the reading the page already has.

Both get the page's session, project and reading, and take the day from `useLocalDay`, so
midnight moves them together. The review is held to what the person left out of the older
lines: notes and folders, and each excluded topic. A topic also counts as its word here, because
the milestones and the public picture know no topics. That leaves out every line that holds its
letters, which is more than the cards do.

What the review is told, and what it is not:

- A **decision** is a `#stated` `[decision]` line that holds today or starts later. A
  **changed view** is a `#stated` line in force that replaced another line, with both as its
  sources. A line that answers a question has changed no view. Each stands on the day it was
  written down. One that is about a time 30 days or more before that counts as an import.
- The review shows one highlight of each kind. First come lines that others endorse, then
  lines that cite something, then the newest.
- Open objections go with a claim. A claim is not shown when a line behind it, or against it,
  was not read or was left out.
  For a folder, an objection in another folder is not among what was read, as in the groups
  below.
- Coverage is complete only when the project was read whole, nothing was left out or links
  to what was, and every line that could be a claim has a day.
- Connections and collaboration are not told: the page's reading holds no links between notes
  and no record of which agent wrote. The milestones say of these that they were not looked at.

## Two times, kept apart

`time.ts` decides what a line is to a window of days from two of its three dates:
`written` (the stamp: when it was recorded) and `valid` (when it applies). Write time
decides first, so a line written in the window that started to apply before it is "added
late" and never "new". A line with no stamp, whose effective range does not touch the
window either, is not guessed at: it is counted under "cannot be placed in time". So is a
line whose stamp names only a month or a year around the window's edge. The effective
range needs no such care: the server answers it in days (`@effective:2026-03` as
`2026-03-01`).

A line that no longer applies today says that, whichever date put it in the window:
"ended" when nothing replaces it, "replaced" when a line does. Whether it still applies is
not read from its dates alone. It is what the sentence on its card says, which is the
Inspector's (`standing` in `provenance`), so a badge never says otherwise than that
sentence. Two things the dates do not tell: the server keeps a line's own end
(`@effective[from, to)`) when a replacement starts before it, and a replacement that gives
no date replaces the line all the same. The day a line stopped applying is its own end or
the start of a replacement that was read, whichever came first. Where neither is known
the card says why: the replacing line gives no date, or it was not read, and then the
line may still apply until a day the briefing cannot name.

A replaced line is told under the line that replaces it ("Replaces", and further back
while the lines of the chain are changes of the window that no longer apply), where that
line is among the changes. Where it is not (it sits in another folder or vault, in a note
that was not read, or is old news itself), the replaced line is listed itself, with a
link to the line the server names: otherwise a project would lose a decision without a
word. A line that applies today, or will, keeps its own card when a line that was read
is to replace it on a later day, with a link to that line, whose card says "Will
replace".

## What it reads, and what it leaves out

`load.ts` lists the project's notes, reads them whole, and reads the two review queues. It
does not use `search` with `since`: that selects by the date a line gives for itself and
would miss the late correction. Reading has budgets (60 notes, pinned and decision-bearing
ones first; 10 pages of the list of notes; 5 spans of a note, 2,000 lines at the server's
400 a span; 5 pages of a queue, 1,000 items). Whatever a
budget, a failed call or a shortened answer left out becomes a `Gap`. A gap marks the
groups it can shorten as incomplete, the Coverage box lists it, and "Read every note"
lifts the note budget. A group that may be short never says it is empty.

`gaps.ts` also holds what no reading can tell with the API as it is (`LIMITS`): write time
is a day and nothing selects by it; a deleted line leaves no trace; the review queue has no
project filter; an edited source is not detected; nothing but a folder marks a project.

## What the browser keeps

There is no server route for per-person state, so `memory.ts` keeps it in `localStorage`
under `exograph.briefing`, per signed-in identity: the day of the last visit to each
project, the last project shown, pins, seen marks and the last item opened. These are
references only (vault ids, note paths, line ids, days). No text of a note and no token
is stored, and "Forget what this browser keeps" removes it. It does not follow the person
to another browser. A line's id changes when its words change, so a pin or a seen mark on
an edited line lapses, and the page says so for a pin. A seen mark on a change is for
where the line was in its own life (not in effect yet, in effect, ended): a line seen
while it "starts later" is listed again on the day it takes effect. The window does not
enter into it, so a line seen as "new" stays seen the next day, when the window has moved
and the same line is "added late" to it.

Each identity's entry stays in that browser profile after sign-out, until that person
uses Forget. Anyone who can read the profile's storage can read these references. The
browser keeps it per origin, and the entry is keyed by identity and vault id: a server
started on another port starts from nothing (`exograph ui` uses 4747 unless told
otherwise), and two roots served in turn on one port, with the same identity and vault
ids, share visits and pins.

## The window

It starts on the day of the last visit, that day included, because write time is a day. On
a hosted server it starts a day earlier: the stamp is the server's day, which may be
behind the browser's, and a visit remembered as "the 11th" must not hide a line the server
stamped "the 10th" an hour later. A server started with `exograph ui` is taken to run
beside the browser and to share its day. That is an assumption: reached through a tunnel
from a machine whose day is ahead of the server's, the window can start a day late, and
`since` in the address is the way around it. Coverage says so.

The visit day moves on once Changes was read whole (no gap that could shorten it) with no
`since` in the address. Only Changes depends on the window, so a gap that concerns another
group, such as notes without decisions left unread, does not hold it back. After a
reading that was short of changes, or that failed, the start of its window is kept
instead, and no later window starts after it until one is read whole. So a briefing that
could not be finished is offered again in full, however many days pass.

## Files

| File                                               | What it holds                                  |
| -------------------------------------------------- | ---------------------------------------------- |
| `index.ts`                                         | The `Feature`                                  |
| `BriefingPage.tsx`, `ItemCard.tsx`, `Coverage.tsx` | The page                                       |
| `scope.ts`, `links.ts`                             | The project, its address, and the links onward |
| `time.ts`                                          | Write time against effective time              |
| `load.ts`, `useProject.ts`                         | Reading a project, with budgets and gaps       |
| `digest.ts`                                        | The four groups, pins and the unplaced lines   |
| `memory.ts`                                        | What the browser keeps                         |
| `gaps.ts`                                          | The words for gaps and limits                  |
| `testing.ts`, `fixture/harbor.json`                | The captured server answers, for tests only    |
