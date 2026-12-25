# The private recap of a week or a year

`RecapReview` puts the [period review](../periods/README.md) and the
[milestones](../../activity/milestones/README.md) on one page for the signed-in viewer, with one
way out: a [public picture](../../sharing/export/README.md) that holds neither. No page mounts it
yet. The Briefing does in #702.

```tsx
import { RecapReview, shareReader } from '../recap/review';

const readShare = useMemo(() => shareReader(api, [scope]), [api, scope]);
<RecapReview
  session={useReadySession()}
  today="2026-12-25"
  timeZone="Europe/Amsterdam"
  coverage={{ from: '2026-01-01', through: '2026-12-25', complete: true }}
  evidence={evidence}
  readSource={readSource}
  milestones={{ history, topics, now }}
  exclusions={{ folders: ['people'], words: ['salary'] }}
  readShare={readShare}
/>;
```

- `evidence`, `metrics`, `coverage` and `readSource` are those of `../periods`: every claim with
  **all** the lines behind it. Give what was read for the whole time the viewer can go back to, and
  the days it covers. An earlier period outside them says that coverage is unavailable.
- `milestones` is what `Milestones` takes. Keep `history` the same object while nothing changed. A
  milestone that rests on a complete reading also stands among the highlights of its own week and
  year, after the host's own, unless the viewer stopped milestones.
- `exclusions` are those of the [daily memory](../../briefing/rediscovery/README.md). Pass the same.
  A claim goes as a whole when its words, a line behind it or a note it cites is excluded.
  Exclusions that leave out a line also make the history count as incomplete, so no milestone is
  called a first over the gap.
- Rerender with the new `session` when the access changes. That closes an open export and starts the
  view again.

"Hide sources" is for showing the recap on one's own screen. Titles and summaries stay, so it is
not fit to publish. The recap leaves the page while a public picture is made, and nothing of it is
handed over: that part lists the notes itself. The server is asked for nothing until then.

## Check it

```sh
cd ui && npm ci && npx playwright install chromium-headless-shell
npm test -- src/recap/review src/sharing/export
node src/recap/review/check.mjs --keep ../target/recap    # the same browser check, and keeps the files
npm run dev    # http://localhost:5173/src/recap/review/demo/index.html
```

The demo has an invented memory and a server inside the page. **Take away team/harbor** ends the
access behind the page's back. Do it with a preview open and press Save: the file is gone and
nothing is saved.

`check.mjs` builds the demo as the app is built and serves it under the content security policy of
the app's pages. Titles and paths in it hold markup, addresses and planted names. It saves every
kind of file through the browser's own download, searches the files with their metadata for each
planted name, and compares the previews with the files. It cancels a movie, ends the access before
Save, takes the encoder away, counts what stays in memory, goes through it by keyboard with reduced
motion on a phone's width, and runs axe. `npm test` skips it where Playwright's Chromium is not
installed, except in CI.
