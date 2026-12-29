# The scrubber's timelapse

**Evaluation question (#696).** What did the notes give for a day, and when did they learn
otherwise? The case is `known-feb-20` of
[`eval/time_axes`](../../../../eval/time_axes/README.md): a refund limit of 50 euros from 2
February 2026, raised to 80 from the 16th, and written down only on 10 March. The Atlas at
20 February shows 80. Read by when lines apply, the timelapse has the change on 16 February.
Read by when they were written down, it has it on 10 March.

```sh
cd ui && npm test -- src/timeline/playback
```

**Timelapse**, in the scrubber, opens a sheet over the map. It reads the days of a range
with [`../history`](../history/README.md), plays them on the clock and the painter of
[`../../recap/player`](../../recap/player/README.md), and opens the evidence of a note as the
cards of [`../reflections`](../reflections/README.md). This folder is the adapter between the
three. To classify historical availability without editing the shared reflection cards,
`evidence.ts` mirrors their cut-replacement normalization and prediction-ancestry rules
locally.

| File                              | Holds                                                                      |
| --------------------------------- | -------------------------------------------------------------------------- |
| `TimelapseSheet.tsx`              | The button, and the sheet that covers the map from the moment it opens     |
| `Timelapse.tsx`                   | What stands in the sheet: the form and the days. Loaded when first opened  |
| `useTimelapse.ts`                 | Whether it is open, for one history entry                                  |
| `useHistory.ts`                   | One question at a time: a newer one cancels an older one                   |
| `range.ts`                        | The scopes and the range it opens with                                     |
| `stage.ts`, `paint.ts`            | The picture at any moment, from the frames alone                           |
| `Player.tsx`, `PlaybackMap.tsx`   | The map, its controls, what changed, and every day in words                |
| `words.ts`                        | All that is said of a day                                                  |
| `evidence.ts`, `EvidenceView.tsx` | The `read` calls for one note's reversals and predictions, and their cards |

## What it does

- It opens on the vault in view, else on all that the viewer can read, from the day in view,
  else from the first date of the map, to today. **Show** asks for another range.
- **Read time by** keeps the two meanings of a day apart. "When lines apply" is the
  scrubber's own `as_of`. "When written down" goes by stamps. The sheet says what the chosen
  one shows, and that a stamp does not prove when a vault first held a line. Only a day of
  the first kind can be opened on the map.
- Nothing plays until it is asked to. A pause settles on a whole day, and so does reaching
  for something in the list of changes. Under reduced motion a day is always whole.
- **Every day in words** has all of the days without the map or the motion, and each of them
  goes to its day. A screen reader is told of a day when the reader stops on it, and not
  while it plays.

## Inspecting evidence against a selected historical day

From **Atlas → Timelapse**, pause on a day where the note appears (the first day of the range
lists every note present then; later days list notes that changed since the comparison day)
and activate **Evidence** beside that note.

- A sticky header keeps **Selected day: YYYY-MM-DD** and **Back to the timelapse** visible
  while reading the evidence and scrolling through the reflection cards below.
- **Evidence availability for `<day>`** classifies every read evidence line for the note
  (its reflection-card items, including linked replacements, outcomes and disputes, plus any
  other observation lines of the note itself) against the selected day using **only each
  line's stamp (`written`)**. A line that replaces one of these in a linked note that was
  read is listed too, with its outcomes and what disputes it, although the cards below stay
  those of the note:
  - **Recorded after `<day>` (by stamp)**: lines whose stamp falls strictly after the
    selected day, noting when a non-prediction line applies on that day by effective dates
    (backdated). A replacement is not marked as backdated when a line it replaces was not
    read, or when the server shortened it: it may replace a prediction, whose dates are a
    forecast period, and the item says that this is not known.
  - **Recording time unknown**: lines with no stamp, an unreadable stamp, or a coarse
    month/year stamp that spans the selected day. Recording time is never inferred from an
    effective (`valid`) or observation (`date`) date.
  - **Already recorded by `<day>` (by stamp)**: lines whose stamp falls on or before the
    selected day (inclusive).
- Each group begins with 12 items and offers **Show more items** for long notes. When
  reflection cards are present, **Jump to reflection cards** skips straight past the
  availability list with the keyboard.
- Pressing **Escape** or activating **Back to the timelapse** returns keyboard focus to the
  **Evidence** button on that day.
- Because subsequent frames list only changed notes, an unchanged note on a later day may not
  have an **Evidence** button. To re-inspect the same note on or after a late correction's
  recording day (for example Harbor refunds on 10 March or strictly post-recording on 11
  March), either:
  1. Switch **Read time by** to **When written down**, choose **Show**, and select the
     recording day (`2026-03-10`) where the note changed;
  2. In **When lines apply**, move to a post-recording day that is the third shown day or later
     (so **Compared with** is rendered) where the note differs from the first day, and set
     **Compared with** to **the first day** so the note is listed again; or
  3. Set **From** and **To** to a strictly post-recording day (such as `2026-03-11`) and
     choose **Show**, so every note present on that day is listed with an **Evidence** button.
- Below the availability section, the current shared **ReflectionCards** remain unchanged and
  usable for inspecting today's reversals and predictions.

## What stays as it was

The timelapse is no part of the address. It writes no history entry and moves no camera, and
playing makes no call. The page under it is inert and its keys rest, so a close gives back
the same map, selection, day and comparison. Going to another page or entry closes it.

The reads go to the server as the viewer's own. By stamps, and for evidence, they are `read`
and `links` calls. The live feed leaves the viewer's own calls out by default. With those
turned on, it shows them.

## Access

Everything is read with the viewer's session, and every open of the sheet reads again. The
session is asked for with each range, when the memory changes, and when a call for evidence
is refused. No day is shown before it has answered, and after a refusal the days are held
back until it has answered again. They do not play on meanwhile. Once an answer tells of a
closed vault, no request that was out by then can open it again: its answer may be older
than the closure, so the session is asked once more. If a vault that the days tell of has
closed, all of the days leave the screen, and the sheet names that vault. A call for
evidence goes on when the reader returns to the days, so that a refusal is still heard. It
ends with the sheet.
`absent` and `places` of a history hold names that no day shows yet. They are never shown.

## Limits

- It shows today's notes on earlier days, not the notes as they stood. An edited line reads
  as it does now.
- A history has at most 24 days and 120 requests. What is left out is counted on the day it
  precedes and over the whole range.
- By effect, a day has counts of lines and not the lines. When a line gives way to another of
  the same kind, the sheet says "No change in the counts".
- By effect, a link between notes has no date of its own. It is in no count, and dashed on
  the map where its two notes stand far enough apart. Citations and code links are counted
  and listed, and not drawn.
- Evidence is read from the note and at most eight notes linked with it either way, in its
  vault. The sheet says how many it did not read, and when more may be linked than it knows.
  When any part of the note or its linked evidence was skipped, failed, cut, truncated, or
  left an unread replacement, the availability summary says that evidence is incomplete rather
  than reporting a negative result. A replacement that a shortened list still names is listed
  when its note was read, with its outcomes and what disputes it as far as these were read,
  and the evidence stays incomplete: the list may have held more. The cards below follow the
  lists as the server gave them, so a replacement that only a shortened list names is on none
  of them.
- Availability compares each line's stamp (`written`) against the selected day; a stamp is
  what the line says about when it was written down and does not prove when the vault first
  held it. Endorsements and withdrawals outside reflection cards are not evaluated here.
- When the reader leaves the evidence before the note itself has been read, the reads of its
  linked notes are still sent, at most eight.
- A sheet left open past midnight does not offer to open the map on the new day. Close it and
  open it again.
