# A short movie of a graph growing

Makes a silent video, 30 seconds by default, from timed frames of a graph (#693). It runs in
the browser tab: each picture is drawn on a canvas of its own, encoded by the browser
(WebCodecs) and written to a WebM file in memory. It captures no screen and nothing of the
page, makes no request, reads no vault and needs no new package. Nothing in the app uses it
yet; a later change wires it in.

```ts
import { exportMovie, MovieError } from '../sharing/movie';

const stop = new AbortController();
const result = await exportMovie(
  {
    frames: [
      { at: 1, nodes: [{ id: 'a', x: 0, y: 0 }], edges: [] },
      {
        at: 2,
        nodes: [
          { id: 'a', x: 0, y: 0 },
          { id: 'b', x: 80, y: 30 },
        ],
        edges: [{ from: 'b', to: 'a' }],
      },
    ],
    captions: [{ at: 1, text: 'An invented project' }],
  },
  { signal: stop.signal, onProgress: ({ done, total }) => show(done / total) },
);
// result.kind is 'video', or 'still' with result.reason.
// result.blob, result.fileName and result.description are for the save link.
```

`planMovie` and `drawMovie` draw any moment on a canvas of the page, with the code that draws
the file. Use them for the preview: the app's content security policy has no `media-src`, so
a page of the built UI cannot play the `blob:` video itself. Saving it through a link works.

## The input must already be safe to share

The renderer takes whatever it is given as cleared for sharing. It does not know what is
private, so never hand it a live graph: that is the job of the export boundary (#691).
What it does itself:

- It reads only the fields in `types.ts`. A title, path or author on the same objects is
  never looked at. Ids match a point between frames, and are not drawn or written out.
- Frames and captions outside `period` leave no trace: not a point, nor a change of scale. The
  exception is what stands when the period starts: the last frame at or before it is the
  opening picture, and the last caption at or before it is shown until the next one.
- A caption is refused when it looks like an address, a path, a file, an account, an id, a
  full date, a network address or a clock time, or holds characters that do not show. A private name in plain
  words passes: the caller answers for its captions.
- A line to a point that is not in its frame is refused, since it would say that something is
  hidden. An error names a place in the input by number and repeats nothing of it.
- The video holds the size, the length, the codec and the pictures, and "Exograph" as the
  writer the format demands. The PNG holds its pixels: other parts a browser adds are removed.
  File names are always the same.

**What still shows.** The number of points and lines, their shape on the picture and the pace
at which they came are what the movie is about, and can identify a project to somebody who
knows it.

## What it shows

- Frames are placed on the movie in proportion to their `at`. It opens on the first one, for a
  twentieth of its length, and stands complete and still for the last tenth. The last picture
  is the still.
- A point has one place for the whole movie: that of the last frame in the period that has it.
  Nothing pans, turns or zooms. x runs to the right, y down, at one scale. A layout that moves
  its points as it grows is therefore shown at its latest places, not where it stood then.
- What a later frame no longer has fades out. Points of one frame come together: the movie
  suggests no order within a frame. A line from a point to itself is not drawn.
- `motion: 'reduced'` fades points and lines in, with no ring and no line under way. The movie
  itself says nothing about whether it is history or an illustration: say so in a caption.
- There is no sound track.

## Limits, and the still in place of a video

A movie lasts 5 to 60 seconds, at 10 to 60 pictures a second, with at most the pixels of 1920 by 1080. It is
made from at most 1,000 frames, 5,000 points, 10,000 lines and 20 captions, each shown for at
least a second. The work holds one canvas, one picture at a time, at most four waiting for the
encoder, and a file of at most 48 MiB (`maxBytes`). All of it is let go when the export ends,
fails or is cancelled.

Where no video can be made, the result is the closing picture as a PNG (`kind: 'still'`) and
`reason` says why. Say it to the person, as the demo does.

| `reason`         | When                                                                                            |
| ---------------- | ----------------------------------------------------------------------------------------------- |
| `asked-for`      | `format: 'still'`                                                                               |
| `no-encoder`     | The browser has no `VideoEncoder` for VP9 or VP8, or the page is not on a secure address        |
| `low-memory`     | The browser says that the device has less than 2 GB of memory (Chromium says so, others do not) |
| `encoder-failed` | The encoder stopped, lost a picture, or had no memory for one                                   |
| `too-large`      | The file grew past `maxBytes`                                                                   |

The file is WebM. Some programs, mostly on Apple's systems, open only MP4; it has to be
converted for them. The drawing runs on the page's own thread and gives way between two
pictures whenever 12 milliseconds have passed, so a page stays usable. The largest graph takes much longer: see below.

## Check it

```sh
cd ui && npm ci && npx playwright install chromium-headless-shell
npm test -- src/sharing/movie                 # with the real browser check at 320 by 180
node src/sharing/movie/check.mjs --full       # the same check on the 30-second default
node src/sharing/movie/check.mjs --full --keep ../target/movie   # and keeps its files
```

`check.mjs` makes the invented project's movie, takes the file apart with a parser of its
own, decodes every picture and compares it with the drawing for its time. It looks for
planted names in the files, counts what the export holds, cancels one half-way, takes the
encoder away, and works the demo by keyboard. `npm test` skips it where Playwright's Chromium
is not installed, except in CI.

The demo, offline, with an invented project (`fixture.ts`):

```sh
cd ui && npm run dev     # http://localhost:5173/src/sharing/movie/demo/index.html
```

On 2026-12-25, on a shared Linux server without a graphics card, Chromium 161 made the
30-second default of the invented project (91 points) in about 5 seconds, 2.7 MiB, and Firefox
162 in about 32, 1.3 MiB. In Chromium a 5-second movie of 1,000 points and 2,000 lines took 2.7
seconds. At the limit of 5,000 and 10,000 it took 12, with turns of up to 0.3 seconds that a
cancel had to wait for. Safari was not tried.
