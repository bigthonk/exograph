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

- **Observed scope** names the vaults and repositories visible on the target
  and returned places. The trace omits the full filters. A count of **0 visible
  hits** describes what this viewer can see. A missing count, a failed request
  or no lookup in this window cannot establish a miss.
- A hit alone says nothing about a read. A later successful read names the
  same note or file, possibly a different span. Only matching successful
  reads and recorded writes in this session appear below the request.
  Another session's correction must be inspected separately. A write can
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
