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
  calls. It makes no requests. It lists up to 50 returned places, 50 IDs per
  write and the first 20 later matches. The panel omits query summaries,
  error messages and content. The existing step labels can include a query.
- A gap or reconnect warns of possible missing history. Sequence numbers
  also skip calls outside your view. **Show my own calls** controls your UI
  requests. A reset or access refusal clears the previous evidence.
  A change to individual vault permissions can affect future events without
  a reset. Reload the page after an access change to discard calls that
  were already delivered.
