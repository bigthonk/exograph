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
vault and note under **Saved in** on an empty map, and the actor named
beside a new note. Neither comes back when the check succeeds. The note
appears once the map has read it, with its count and no actor.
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

A view that keeps anything a live call said subscribes with
`subscribeLiveDiscard` (`bus.ts`) and drops it when called. The trace calls
`discardLiveEvents` whenever access is no longer confirmed and whenever it
discards its history.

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
