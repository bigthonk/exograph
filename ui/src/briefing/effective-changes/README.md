# Effective changes in Briefing

Open **Briefing** (`g b`), choose a vault and optionally a folder, then look above
**While you were away**. The first three changes link straight to their lines
in the Inspector. Expand the rest to see more. Open a line to check its author,
citations and replacement history. **Changes** farther down has the full cards,
including writes that arrived late and decisions due to start later.

For example, Harbor recorded Saturday shipping on March 2. On March 11 it
starts applying even if nobody wrote that day. A March 10 correction that
applied from February 16 already held on March 9 by the dates in today's notes.
Comparing March 9 with March 11 surfaces Saturday shipping. The correction stays
under **Added late** in Changes.

## Which two days

The comparison uses the last complete project visit in this browser and the
reader's local day. The extra day of write history on hosted servers does not
move the comparison back. Reopening on the same day keeps the same comparison.
Without a visit, Briefing uses yesterday or the start of an unfinished reading.
An open page reads the project again when the local day changes.
When a server has already stamped a write with tomorrow's date, the full cards
below still follow the Inspector's server day so you can see that write now.
The comparison and visit date stay on your local day.

Choose **Since** for a different comparison day. **Since my last visit** restores
the automatic window. An explicit window leaves your checkpoint alone. The
recap's **Mark as seen** controls a separate window for agent activity.

## What the comparison can tell

- It checks stated decisions and stated replacements connected to them through
  the project's readable records. The first effective day counts, the end day
  does not. An earlier replacement can end a decision before its own end.
  A decision that started and ended between visits is absent on both days.
- A new start already listed under agent writes or late arrivals contributes
  only to a count for its effective date. An expiration is a separate event.
- Coverage gaps can hide changes. Try **Read again** or **Read every note**
  under **Coverage**. A missing source is flagged on the decision. Uncertain
  dates or unreadable replacements can prevent a comparison. A replacement
  outside the project is never fetched for this view.
- Both days use the same records readable today. Edits, deleted lines, past
  permissions and what a person knew at the time cannot be reconstructed.
  This view adds no storage or API calls of its own.

Run `npm test -- src/briefing/effective-changes` from `ui/`. The tests use the
invented Harbor answers from [briefing-1 through briefing-3](../../../../eval/briefing/README.md).
