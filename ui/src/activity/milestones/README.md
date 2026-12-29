# Milestones and the depth of a topic

**Evaluation question (#683).** What has this memory durably kept and settled, since when, and
what does each topic rest on?

Activity lists the newest writes of agents. A count of writes cannot tell whether a disagreement
is still settled. The standalone view below uses the lines and links themselves.

```sh
cd ui && npm ci && npx vitest run src/activity/milestones
```

The app shows it in the private recap of the Briefing (`../../recap/review`), without the feeds
of links and handoffs. It asks the server for
nothing and writes no note.

## Use it

```tsx
import { folderTopics, Milestones, type History } from './milestones';

function ProjectMilestones({ loaded, links, readAt }: Props) {
  const session = useReadySession();
  // Keep the object while nothing changed: the report is made from it.
  const history = useMemo<History>(
    () => ({
      scope: loaded.scope,
      // `Loaded` of src/briefing/load.ts. Complete only when it left no gap.
      notes: { records: loaded.notes, complete: loaded.gaps.length === 0 },
      // The `relation` edges of `links` for every note given, paged to the end.
      links: { records: links, complete: true },
    }),
    [loaded, links],
  );
  const topics = useMemo(() => folderTopics(loaded.notes), [loaded]);
  return <Milestones session={session} history={history} topics={topics} now={readAt} />;
}
```

- `now` is when the history was read. Anything later is left out.
- `links` says exactly which line or source a pointer means. Without it there are no connections, no
  resolved conflicts and no count of sources, and the view says so.
- `handoffs` comes from the detector of #677. Left out, it is reported as not looked at.
- For a folder, also give the notes outside it that its links, handoffs and corrections name. While one
  is missing, the milestones it could change stay provisional.

`Example.tsx` renders the view on invented records. `milestonesOf` and `topicDepth` give the same
facts as plain data, without React.

## Check a past settlement

Supply the detailed notes and relation links in the example above, including later objections,
corrections and withdrawals. The Briefing’s private recap currently supplies notes alone.
There, a missing conflict milestone means the links were not checked. This component does
not fetch them or add a route to Activity.

1. Open **History, depth and choices**, find the first resolved conflict and choose **Show**
   or **Show again**. Its date and first three Inspector links describe the original settlement.
2. Read the status underneath. **Open again** means a settlement ended, a stated line replaced
   it, a stated `[withdrawal]` cited its source, or a fresh `[contradiction]` challenged the
   outcome, its replacement or an original side. Follow the dated links to inspect those lines.
3. To record agreement again, use the usual `[supersedes]` correction with stated provenance
   and pointers to both sides. For a fresh objection include that objection and the line it
   disputes. Replacing just the old settlement or its withdrawal cannot show renewed agreement.
   Unanswered objections stay open. Topic depth counts each objection once, so a withdrawal
   and a fresh objection can leave two open.
4. Recompute with `now` on an earlier UTC day to compare. For example, in
   [the regression](reopening.test.tsx), a January 3 settlement reopens on January 6 when a
   backdated correction is written. Its January 4 effective date supplies the previous line’s
   `valid.to`, so that derived end does not reopen the disagreement on January 4. An explicit
   January 4 end in the line’s own text would. A January 7 objection is settled on January 10
   when the new joint correction takes effect. The milestone stays on January 3 throughout.
   `milestonesOf` returns the cutoff, state and later evidence in `current` on the conflict.

**Status uncertain** means the records cannot establish the answer. Check for incomplete
feeds, missing readable steps, cut lines, unconfirmed replacements or changes whose dates
cannot be ordered. Supply fresh data with the viewer’s current access. An excluded vault
contributes no evidence. The result covers only the visible record. A past cutoff cannot
restore edited lines, deleted records or earlier permissions. Inspector opens the line with
today’s access.

A separate withdrawal follows the [result-impact example](../../../../examples/result-impact/README.md).
Its single whole-source citation must match a direct `src` link from the settlement by vault and
path. The view cannot follow indirect policy dependencies or infer intent from wording, names,
endorsements or the amount of activity.

## What each milestone claims

| Id           | Claim                                                                                                                                                                                          | Its day                                             |
| ------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------- |
| `handoff`    | One actor's line cites a line of another actor, or a later act of theirs names it. Both lines are here to open. A read alone does not count.                                                   | The UTC day of the use                              |
| `connection` | A line links to a line in another note, written down at least 180 days before it. A link to a whole note takes the last line written there before the link.                                    | The later line's                                    |
| `conflict`   | A `[contradiction]` of the scope and the line it objects to were both replaced by one stated line, here or elsewhere, as `examples/context-export` settles a dispute. A guess settles nothing. | When that line was written, or took effect if later |
| `years:<n>`  | The oldest line still here is `n` whole years old. Quiet years take nothing away.                                                                                                              | The anniversary                                     |
| `size:<n>`   | `n` notes hold a line that was new when written. Only for a viewer who ticked the box.                                                                                                         | When note `n` got its first such line               |

**On record, never first ever.** Each milestone says how far it reaches. When something that bears on
it and could be earlier was not read, a first is titled "Earliest ... found so far" and gets no card.
When a rival has no day the server recorded, it is the "First ... with a recorded day". `since` says where
a record itself begins, such as an event log started in spring.

**Imports are not history.** Only a line with a `write_id` has a day, the day of its stamp: the
server wrote that stamp and logged the write. An observation date or an effective date never makes a
line older, so an archive of 2019 imported today counts from today. A stamp typed by hand, or copied
in with a file, dates nothing, and the view says how many lines that leaves out. The milestones use
those two dates for two things only. A line about something 30 days or more before it was written down
is taken for material brought in: a link in it connects nothing, and it does not count towards a size.
A later line that links to it does connect: the material has been here since it was brought in. A
replacement settles a conflict on the day it takes effect, if that is after it was written, and never
if it was itself replaced before then. A conflict belongs to the scope its objection is in.

## What a topic shows

Three measures side by side, each with its explanation and its lines, and no total:

- **What it rests on.** Different sources and code files cited by the lines that still hold.
- **Over how long.** Months in which the server recorded a line that is still here. Not known,
  rather than zero, when no record says.
- **Still open.** Questions nothing has replaced and objections still open or reopened after
  settlement. A fresh challenge can reopen the original objection in its topic and count in its
  own topic too. An objection whose settlement cannot be checked is listed as not checked.

## Once for each viewer and scope

A visit shows at most one card. A milestone counts as shown when its card is on a visible page, also
while not everything was read, and does not come back by itself, dismissed or not. The list keeps every
one reached, each year and size too, and shows any again. **Stop showing milestones** ends the cards for
that viewer in every scope.

The browser remembers this under `exograph.milestones`: the viewer's identity, the vault and the
folder's path, the kinds shown with their level, and the two choices. It keeps no note's path, line,
date or text. A milestone is remembered by kind and level, so a backfill or a lost source that moves
its date does not show it again. Two pages open side by side can each show the same card, if both
chose it at once.

A card leaves the page when the lines behind it go out of reach or change. One nobody asked for also
leaves when the history is no longer whole, so give the view a new `history` only once it has been read
to its end.

There is no streak, target, ranking or score, and nothing here is offered to agents. A size landmark
is off until the viewer asks, and is shown to that viewer alone.

## Limits

- A line edited or removed is gone from the record. A milestone can move or go when that happens.
- A stamp is a day in the server's time zone, and an instant is shown as its UTC day. The two can
  differ by one day. Other landmarks such as note counts allow a next-day stamp to account
  for that difference. Disagreements use a strict UTC day cutoff for both the recorded write
  and the start of validity. A correction stamped tomorrow or an objection taking effect
  tomorrow waits until tomorrow, even if the server is ahead. The viewer’s time zone changes nothing.
- A line under `## Relations` has no stamp, so a link from one cannot be placed in time.
- An import that gives its lines no older observation date looks like new work.
- Two things on one day are told apart by the hour only for handoffs. Stamps are days.
- Whether a use was observed is the detector's to say. A handoff is only checked against its two lines:
  both are readable, their authors are the two named and differ, and their days fit the time given.
- A link to a whole note cannot be placed in time while that note holds a line with no server record:
  that line may be the last one before the link.
- A first can be worded more carefully than it needs to be: provisional while a later correction of its
  settlement, or the claim of an objection that was replaced later, was not read, and "with a recorded
  day" beside a hand-typed link to a line that is too young to connect distant periods.
- When the browser cannot store anything, **Stop showing milestones** lasts until the page is reloaded.
- Two sources that copy each other count as two.
