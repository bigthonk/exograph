# Upcoming decisions in Briefing

Open **Briefing** with `g b` and choose a vault and, optionally, a folder.
Look under **Effective changes** for **Upcoming decisions**. The next three
changes appear first. Expand the rest and follow a link to check the exact line
in the Inspector, including its sources and replacement history.

The preview covers the next 30 days, starting tomorrow on your local calendar.
For example, on March 11 it includes April 10. A rule due to start on April 1
and stop on April 3 appears twice. April 3 is the first day it no longer applies.
An earlier replacement can shorten the rule or cancel it before it starts.
When a replacement takes effect, the old rule stops and the new one starts.

- **Since** changes the comparison with today. The preview always looks forward
  from today, even when someone recorded a change before **Since** or an agent
  already reported the write. An open page reads the project again at local
  midnight. Today's changes belong in **Effective changes**.
- Previewing, expanding and following a link leave seen marks alone. The usual
  complete Briefing visit still records today. An explicit **Since** leaves
  that checkpoint alone too.
- The preview uses the same reading as [Effective changes](../effective-changes/README.md).
  It covers stated decisions and stated replacements connected to decisions in
  this project. It never fetches a replacement outside the reading. A missing
  cited source is flagged beside the link.
- An incomplete preview can omit changes. Check **Coverage** and try **Read
  again** or **Read every note**. Missing dates or unread replacements may
  prevent a reliable forecast. An empty listing gives no answer. Even a complete
  reading shows only what the notes say now. Schedules can change.

## Will the approval still apply?

In **Upcoming decisions**, look below a start date. Follow the review link to
the exact approval in the Inspector. A withdrawal has its own link. Check the
dates and ask the reviewer to confirm or renew the approval before relying on it.

For example, Harbor's Quay shipping decision starts on April 1. A reviewer can
record an endorsement in the same project using the decision's line ID. This
example uses the [Harbor fixture](../../../../eval/briefing/README.md).

```md
- [endorsed] @effective[2026-03-10,2026-04-01) Quay review [[Harbor shipping#^ec366db4bb10]] #stated (by:alice@8f5c015b 2026-03-10) src:[[Harbor sync 2026-03-02]] @m2 (2026-03-10)
```

- **Approval gap** means the dated approvals in this reading miss the start.
  April 1 is already outside the example's range. A stated human
  `[supersedes]` pointing at the endorsement can withdraw it earlier.
- **Recorded approval** means at least one stated human endorsement covers
  the start. A second endorsement of the same decision starting April 1
  leaves no gap. A replacement decision needs its own endorsement.
- **Approval coverage unknown** means the reading, dates, links or cited
  evidence are incomplete. A skipped note can hold the only review or a
  renewal. Use **Read every note** under **Coverage** for skipped notes.
  For missing dates or broken citations, check the record with its author.
  An approval or withdrawal with no `src:` citation, no `code://` anchor and
  no unsourced marker gives no evidence, and Review lists it as a defect. A
  marker such as `(unsourced - owner fiat, chat)` is the owner's word and counts.
  For a period that starts on or before activation, an empty or reversed
  range needs checking unless a visible withdrawal explains the cancellation.
  A later start already misses activation, even if that approval is cancelled.
- **Confirmation needed** means the record needs a person to check it.
  Examples include an inference, a future write stamp or changed code.

Only direct `[endorsed]` pointers to the scheduled note and line count.
An ID alone cannot identify the note when a line has been copied. An ordinary
mention or a planned review says nothing about coverage. A complete reading
with no visible pointer gives no assessment. The preview checks the start day alone.
It cannot tell which people must approve, enforce a quorum or see reviews
outside the selected project. It makes no additional requests or writes.

**Dismiss** in Review also writes an `[endorsed]` line, starting with
`Dismissed`. It sets a finding about the line aside and approves nothing, so
the preview leaves out every endorsement whose text starts with that word.

A pointer counts only when its name is sure to mean the scheduled note. The
server looks a name up in the whole vault: a path first, then a title, then a
file name, and of several notes the first in path order that holds the line.
The preview knows the names of the selected project alone.

- A path always counts: `[[decisions/harbor-shipping#^ec366db4bb10]]`.
- A title counts when no note outside the project can take it. The vault's
  top must hold no notes, no earlier folder may hold any, and the note must
  sort before `sources/`. In Harbor, `decisions/` comes before `ops/` and
  `sources/`, so `[[Harbor shipping#^ec366db4bb10]]` counts. After a copy to
  `Harbor shipping.md` at the top of the vault it gives **Approval coverage
  unknown**, because the server means the copy.
- A file name, a name followed by a heading and a name two notes of the
  project share give unknown coverage. Write the path instead.

Run `npm test -- src/briefing/upcoming` from `ui/` for the calendar, approval
and access cases.
