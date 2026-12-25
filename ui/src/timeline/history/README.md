# How the graph changed: a history for a range of days

A bounded reader for a graph timelapse and for before and after comparison (#674). It gives
ordered frames of notes and links for the days on which something changed. It draws nothing
and is not wired into a page: a view imports it from `src/timeline/history`.

**Evaluation question.** `known-feb-20` of [`eval/time_axes`](../../../../eval/time_axes/README.md):
"On 20 February, which refund limit did the notes give for that day?" No tool answers it. A
`knowledge` frame of that day says which line that was, as far as stamps can: the refunds
note has one line, still applying, although the server's `valid.to` for it is 16 February
today. A frame has no text. `applyingIds` names the line, and a `read` of the note has its
words: 50 euros.

## Use

```ts
import { compareFrames, HistoryReader } from '../timeline/history';

// One reader for each session: what it keeps is for that viewer only.
const reader = new HistoryReader(api, session);

const history = await reader.load({
  scope: { vaults: ['team/harbor'] }, // or one vault and a `folder`
  from: '2026-01-01',
  to: '2026-12-31',
  time: 'knowledge', // or 'effective'
  maxFrames: 24,
  maxRequests: 120,
});
for (const frame of history.frames) {
  // Draw frame.nodes at history.places.get(node.id). Say frame.state and frame.coverage.
}
const first = history.frames[0];
const last = history.frames.at(-1);
if (first && last) compareFrames(first, last); // entered, ended, removed, changed, unknown

reader.forget(); // when the memory changed: the next load asks for everything again
reader.dispose(); // when the session or the view ends
```

[`example.ts`](example.ts) turns a history into one line of text for each frame. A new `load`
cancels the one before it, which rejects with an `AbortError`: use a reader for each view.
The reader starts no timer and no animation. A view that plays the frames has to honour
reduced motion, and to let the keyboard step through them.

## The two readings of time

|                               | `effective`                                                           | `knowledge`                                                                     |
| ----------------------------- | --------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| A line counts on a day        | when it applies then, as the vault records it now                     | when its stamp is of that day or before                                         |
| The Harbor correction         | from 16 February, the day it takes effect                             | from 10 March, the day it was written down                                      |
| A replaced line               | goes on the day the replacement starts                                | stops applying on the later of two days: the replacement's stamp, and its start |
| A line with an end of its own | goes on that day, whatever replaced it                                | stops applying on that day, whatever replaced it                                |
| Asked of the server           | `GET /api/graph` with `as_of`, once a frame and page                  | `read` and `links` of each note, once for all frames                            |
| `sourceDates`                 | starts and ends of effect of the lines that apply, of the whole scope | stamps of the lines that count, of the frame's notes                            |
| When requests run short       | fewer frames                                                          | fewer notes, in path order; the others are `budget`                             |

An effective frame is today's record of a day, not what anybody knew then. A knowledge frame
rests on stamps. A stamp is what a line says about when it was written down, and a typed one
proves nothing about when the vault first held the line
([decision record](../../../../docs/decisions/2026-12-23-knowledge-at-time.md)).

## What a frame says

- **Days.** The first and last frame are of the range's ends. The others are of days of
  change. When there are more of those than frames, every so many of them are taken, and
  `skipped` counts those left out before each frame. With one frame, it is the last day.
- **Days of change by date of effect are candidates.** They are the starts and ends of
  effect that the server lists, and nothing need change on one: a line that starts on 1 March
  and was replaced from February never applies, and 1 March still has a frame and is counted
  in `changes.days` or in `skipped`. By stamp, something changes on each.
- **Source dates by date of effect are the scope's.** The server gives them for all of it, so
  one can come from a note that was not listed and that no frame shows.
- **Ids.** A note's id is the Atlas's own key, of its vault and path. A link's id is its
  kind, name and ends. Both are the same in every frame and every load. A renamed note is
  another note.
- **Places.** `places` has one place for each listed note, from the Atlas's layout of the
  listing at the start. Nothing moves within a history. As on the Atlas, a note added to
  the vault can move others in the next load.
- **Coverage.** `whole`, `part` or `none` for each vault, with the reasons. A frame that
  could not be loaded is `missing` and empty: it is never filled from another day.
- **What is not there.** `absent` keeps apart a note with nothing that counts on the day,
  one removed from the vault while it was read, and one that is not known: no access, past
  the pages read, out of requests, a failed call. `compareFrames` reports the last kind as
  `unknown`, never as ended or removed.
- **Ended or removed.** A link that ended is still in the vault: a line that no longer applies
  carries it. One that is in no listing of its note, by `listedLinks`, was `removed`. When the
  vault's links were not all listed, or it changed on the way, the link is `unknown`.
- **Undated links.** `undatedEdges` holds links that may be younger than the day. By date
  of effect these are all relations, since the server lists one as soon as both its notes
  have a line that applies, and whatever is listed before the first date of the scope. By
  stamp they are links of a line with no usable stamp or of no observation line, and links
  to a note outside the scope. When the listing before the first date could not be loaded,
  every link is here, and `coverage` says so.

## Requests, access and what is kept

- At most `maxRequests` in all and four at a time. After a 429 or a 503 nothing more is
  asked, and a load before `retryAfter` has passed sends nothing. A 401 rejects the load.
- A vault that the session does not list is not asked for. When a vault stops being
  readable during a load, everything of it leaves every frame, with the links into it. By
  date of effect only the ends of the range are shown then, since the other days were
  chosen with its dates too: load again for the rest. `requests.sent` counts what was really
  asked, that vault included. A frame shows no link into a vault that it says nothing of.
- The reader keeps what its last load of each reading of time read, and uses it for a minute.
  The next load lists the scope again first, and uses what was kept only if the scope and
  every listing are the same. It is in memory until a later load, `forget()` or `dispose()`.
  Nothing is kept when a vault closed or changed on the way, or when the listing at the start
  was `cut`; nor is a day whose own listing was.
- What two loads read is never put together, since an edit between them need not show in the
  listing. By stamp, notes are kept only when every note of the scope was listed and read to
  its end, with its links. By date of effect, days are used again only when all that are
  wanted were kept. So asking again does not complete a history that its ceiling cut short:
  what is missing says `budget` each time, and a higher `maxRequests` reads it.

## Limits

- The smallest step is a day. Changes of one day are in one frame, in no order.
- Everything is read from today's vault. A line edited since counts as it reads now, and a
  line or a note deleted since is in no frame. Titles are today's.
- A stamp of a month or a year counts from its last day. A line with no stamp counts in no
  knowledge frame (`unplacedLines` says how many there are), and a line with no date in no
  effective frame, which cannot say how many there are.
- Stamps are of the server's local day, and days after today, by the browser's clock, are
  `missing` in a knowledge history.
- A note without observation lines is in no frame. Links that replace or endorse a line are
  left out, as on the map.
- At most 2,000 notes of a vault are listed, fewer when `maxRequests` is small for the
  number of vaults. The rest are counted in `coverage.total`.
- An edit that leaves the vault's listing as it was (a date moved between two days that
  other lines also use, say) is seen after a minute, or after `forget()`. The same edit made
  while a history loads can leave two versions of the note in it, and so date a link that
  moved between a line and the Relations section wrongly. The server gives nothing to tell
  the versions apart by.
- By date of effect, a frame has a note's counts. A line replaced by one of the same category,
  provenance and kind of author changes none of them, so `compareFrames` does not list the
  note as changed. By stamp it does, from `applyingIds`.
- By stamp, a line whose replacement was not read (it is outside the scope, or past the
  ceiling) or has no stamp is `unclear` on every day: nothing says when it stopped applying.
- `changes.known` is false when a line has no stamp, too, and by date of effect when a
  relation goes to a note outside the scope: it comes and goes with that note's lines, whose
  dates are not listed. By date of effect a listing does not tell of lines without a date.
- `absent` and `places` name notes that no frame shows yet. Do not show those names.

## Check it

```sh
cd ui && npm ci
npx vitest run src/timeline/history
# The same case against a real server. Build one first, from the repository root:
#   cargo build --manifest-path rattle/rust/Cargo.toml --bin exograph
EXOGRAPH_BIN=../rattle/rust/target/debug/exograph npx vitest run src/timeline/history/history.server
```

The tests use invented vaults only (`synthetic.ts`, `testing.ts`). The second command writes
the Harbor case to a temporary folder, starts `exograph ui` on it, and holds its frames
against those of the synthetic server: every note, link, id, count and date, and the requests
themselves.
