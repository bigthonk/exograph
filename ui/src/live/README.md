# Investigate an old answer

Open **Trace** at the bottom of the inspector, or press **t** with focus on
the Atlas. Choose the worker's **Session** to keep another client's calls
from taking its place. **Pause** stops following new steps while they arrive.
Use **Inspect** beside a search or read to expand its evidence. The rest of
the row still focuses the Atlas. **Replay** reveals steps as they play.

For example, a timetable search might show a hit on one line, then a read
of that note, then a `note_append` with a new line ID. Compare those IDs
with the correction in the note's Inspector. Check the sequence numbers
to see which calls the server recorded first.

## Compare a handoff

1. Choose **Session**, then **Inspect** beside the first request. Press
   **Compare across sessions**. Focus returns to the session chooser.
2. Choose a different session. **Inspect** the second request and press
   **Compare with #…**. Either request can come first. The earlier sequence
   number appears on the left.
3. Use the arrow keys to scroll the comparison. **Shift+Tab** reaches
   **Clear comparison**, which returns to the list and focuses **Session**.
   **Escape** closes the drawer. Use **Tab** and **Enter** for the buttons.

For the timetable example, look for a new line ID in the later search and
in the intervening writes. Compare the ranks of the original line. A different
vault in **Observed scope** can suggest a filter change. It cannot prove one.
Matching query summaries may have different endings beyond the trace limit.
The comparison checks summaries in memory and never copies them into the
selection, display or storage.

The table matches the same visible identifiers across requests, including
the vault or repository. **Rank** is the rank among visible hits. **Item**
is the position in an unranked list. **Not listed** only means that the
identifier is absent from that visible list. **Unknown** means the result
failed or the trace lacks enough data. The trace omits skip reasons and
cannot tell which hits an assistant ignored. The first 20 recorded successful
writes between the requests appear across all visible sessions, even if they
concern other notes. An empty list cannot rule out a write.

Closing the drawer, starting **Replay**, changing **Show my own calls** or
switching identity clears the comparison. A selected request that leaves
the history also clears it. Finish replay before comparing sessions.

## When access changes

Open **Trace** as usual. The drawer checks the signed-in session again when
you open it, change the session or own-call filter, inspect or compare.
It also checks when the window regains focus. While **Checking
trace access** is shown, the drawer hides the evidence and stops replay.
While a check is pending, the Atlas clears earlier live marks, observed
calls and reinforced claims. New calls do not light it up during the check.
The same moment takes away what the Atlas kept from earlier calls: the
vault and note under **Saved in** on an empty map, the name of a first note
in the status that a screen reader hears, the selection of that note that
was still to be made, and the actor named beside a new note. This also
holds when the listing of the note's vault, a reading of the map or the
call itself arrives after that moment. None of it comes back when the check
succeeds. The note appears once the map has read it, with its count and no
actor. The status then names its vault alone, as it does when no call was
seen, and the address stays as it is.
A successful check restores an open comparison. **Replay** uses
the visible session without a network request. It waits for any check to
finish. After a lost connection, **Try again** clears the drawer's history
and reloads it through the server's filtered trace endpoint.
Leaving the tab hidden clears the drawer. On return, the tab checks access
before loading fresh history. Choose **Trace** again to inspect it.

A changed identity, vault list or tool list, an incomplete answer or a failed
check clears the history and comparison. If access could not be confirmed,
use **Try again** after a network interruption. Reload the page to pick up
new permissions. Missing history cannot tell you that a search returned
nothing or that no calls happened. **No calls yet** follows only a trace
page without calls. When the server has no trace for this caller (404),
the drawer says **Trace history unavailable**, keeps nothing from before
and offers **Try again**.

The trace calls `discardLiveEvents` (`bus.ts`) whenever access is no longer
confirmed and whenever it discards its history. That is the one place where
the access changes its number: `liveAccess()` counts the discards, and each
call is heard with the number it came under (`meta.access`). A view that
keeps anything a live call said, or starts anything from it, does both of
these:

- It drops what it holds when `subscribeLiveDiscard` calls it. A React view
  can use `useLiveAccess()` instead, which renders it again in that turn.
- It keeps the number with whatever leaves its hands or takes time (a name
  given to another component, a timer, a lookup, a selection still to make)
  and compares it with `liveAccess()` where the thing is used. Clearing its
  own state does not reach a copy that another component took, nor an
  answer that is on its way.

### What is kept from a live call, and how it goes

| Where                                                                      | What it keeps                                                                                                                                       | How it goes                                                                                                                                                                                             |
| -------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `useLiveTrace.ts`, `TraceDrawer.tsx`, `LiveHost.tsx`                       | The calls listed, their sessions, the spoken summary, an open comparison, a replay, a step waiting for the Atlas to open                            | `discardHistory` empties them. During a check the drawer hides them, stops the replay and holds the step back; only a check that confirms the same scope shows them again                               |
| `../atlas/live/evidence.ts`                                                | Answers of `links` for the lines of a write, per viewer                                                                                             | `forgetEvidence`, with every discarded history                                                                                                                                                          |
| `../atlas/onboarding/useFirstWrite.ts`                                     | The vault, note and line of the first write, and the timer that calls it late                                                                       | Given only under the number it was heard with. The timer ends with it                                                                                                                                   |
| `../atlas/onboarding/Onboarding.tsx`                                       | The same write as the first note: in the status, and handed to the page                                                                             | Kept with its number. In the turn of a discard the map's own answer takes its place, and no effect hands the name on afterwards                                                                         |
| `../atlas/AtlasPage.tsx`                                                   | The note to select once it is drawn, which then gets into the address                                                                               | Kept with its number, and not selected under another                                                                                                                                                    |
| `../atlas/onboarding/example/Mount.tsx`                                    | The same selection, in the smaller host                                                                                                             | Kept with its number                                                                                                                                                                                    |
| `../atlas/engine.ts`                                                       | Who wrote which note, for 20 seconds, and the actor in the label of a growth being drawn                                                            | Both cleared when called, and the frame drawn again                                                                                                                                                     |
| `../atlas/trails/useTrails.ts`, `../atlas/liveOverlay/` (while Live is on) | The steps observed, their marks, the lookups for their evidence, the claims a write reinforced                                                      | Cleared, and the lookups stopped, when the trace narrows its filter to no session, which it does in the same turn whenever access is not confirmed. Not on a reset or a retry in the same scope (below) |
| `../atlas/presence/presence.ts`                                            | Which agent was seen where, for 8 seconds                                                                                                           | Cleared on the same filter change, and whenever the stream is not live                                                                                                                                  |
| `../atlas/presentation/feed.ts`                                            | How late calls arrive. Each call is passed on at once as a pulse on notes the map shows, which the display (`../atlas/display/`) plays for a moment | The display takes its private graph off when the window loses the focus, the tab is hidden or the stream is denied                                                                                      |
| `../atlas/ambient/layer.ts`, `changes.ts`                                  | Times only: when the last call came, when the views read again                                                                                      | Nothing a call named is kept                                                                                                                                                                            |

After a reset of the event file or **Try again** with unchanged access, the
drawer's history starts over, and the steps observed and the claims
reinforced on the Atlas stay as they were. That is a known limit.

The stream can filter future calls without telling the tab that permissions
changed. Already delivered evidence can remain visible until the next check
or refusal. A session check only detects changes reflected in the session,
and access can change again after the check. Reload after a known change to
get fresh, server-filtered history. Clearing the drawer affects this tab's
in-memory trace. It cannot erase a server record or copies already seen.

## Limits of the evidence

- **Observed scope** names the vaults and repositories visible on the target
  and returned places. The trace omits the full filters. A count of **0 visible
  hits** describes what this viewer can see. A missing count, a failed request
  or no lookup in this window cannot establish a miss.
- A hit alone says nothing about a read. A later successful read names the
  same note or file, possibly a different span. Only matching successful
  reads and recorded writes in this session appear below the request.
  Use the comparison to see another session's intervening writes. A write can
  be unrelated, and the trace cannot establish which evidence the worker used.
- A commit ID identifies a revision when supplied. Code hits omit the file
  revision, and edits to a file are outside the trace. A line ID identifies an
  observation. The stream supplies neither note checksums nor supersession
  links. Recording order can differ from completion time or index visibility.
- Inspection reuses the drawer's filtered, in-memory history of up to 1,000
  calls. The access check does not rerun the tool. The drawer lists up to
  50 returned places, 50 IDs per write and the first 20 later matches. The
  panel omits query summaries, error messages and content. The existing
  step labels can include a query.
- A gap or reconnect warns of possible missing history. Sequence numbers
  also skip calls outside your view. **Show my own calls** controls your UI
  requests. A reset or access refusal clears the previous evidence.
