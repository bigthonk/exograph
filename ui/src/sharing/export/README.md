# A public picture of a private recap

**Question ([`eval/recap.md`](../../../../eval/recap.md)).** Can I show others how my memory grew
this week or this year, see exactly what they will get, and be sure that no note is in it?

`SharePanel` takes a person from a period to a saved file in four steps: choose, make, look,
save. `../../recap/review` opens it. It joins the [boundary](../privacy/README.md) of #691 to the
[portrait](../portrait/README.md) of #692 and the [movie](../movie/README.md) of #693, and changes
none of them.

```tsx
import { shareReader, SharePanel } from '../sharing/export';

const read = useMemo(() => shareReader(api, [scope]), [api, scope]);
<SharePanel
  session={useReadySession()}
  period={{ before: '2026-12-20', after: '2026-12-25', label: '2026-12-21 – 2026-12-27' }}
  read={read}
  exclusions={{ folders: ['people'] }}
  onClose={() => {}}
/>;
```

## What leaves, and how it is held to that

1. `read.ts` lists the notes of the recap's projects on two days, the day before the period and
   its last day, with `GET /api/session` and `GET /api/graph`. A note counts on a day when one of
   its lines was in effect then, as on the Atlas for a past day.
2. `selection.ts` marks what the person ticked, less source files and exclusions, and asks
   `buildGraphExport`. Each end becomes one of three fixed templates, or nothing.
3. `art.ts` and `file.ts` take templates and no notes. There are three single pictures, nine pairs
   and nine movies, each on light or dark paper. Who made one, and from what, changes nothing.

| Kind             | File                                               | Needs                                        |
| ---------------- | -------------------------------------------------- | -------------------------------------------- |
| One picture      | `graph-portrait.png` or `.svg`                     | ten notes that count in one vault at the end |
| Before and after | `graph-before-after.png` or `.svg`                 | the same at both ends                        |
| Movie            | `graph-timelapse.webm`, else `graph-timelapse.png` | the same at both ends                        |

- **Nothing is ticked at first.** A kind that cannot be made is refused in words. No other kind,
  screenshot or raw data takes its place. The one fallback is the movie's own closing picture, made
  from the same templates, and the preview says why.
- **The notes are listed again twice:** when the selection is approved, before anything is drawn,
  and when Save is pressed. If the viewer, the reach, a day or any counted note differs, or the
  server cannot say, the file is dropped. Nothing is saved.
- **The preview is the file.** A PNG is decoded from the bytes that Save hands over. An SVG is shown
  as its own elements. The app's content security policy plays no `blob:` video, so the movie is
  drawn by the code and the plan that made it, with a slider.
- **One file in memory.** Discard, Back, Cancel and any change stop the work and let go of the file,
  the canvases and the encoder. A saved file is held for ten more seconds for the browser's
  download.

## Limits

- The dots are made up. The renderer prints "6 nodes / 6 links" for a size of 10–49, and lays the
  ring out in its own way, as a closed loop that is not a circle. The panel says so.
- A size can still tell something, and a pair or a movie says whether a memory crossed 50 or 200
  notes in the period. Several exports side by side say more. See the boundary's README.
- The start of the period is worked out from what the server knows today. A note removed since is
  in neither end, and one whose lines give no date counts at neither.
- The steps of the movie are evenly spaced and made up. They say nothing about when notes came.
- A change on the server between the last look and the download is not seen. A copy that was saved
  cannot be called back.
- A listing longer than 50 pages (10,000 notes in one project) is called incomplete.

## Check it

```sh
cd ui && npm ci && npx playwright install chromium-headless-shell
npm test -- src/sharing/export src/recap/review
```
