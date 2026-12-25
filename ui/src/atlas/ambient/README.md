# Idle motion for the Atlas

After four quiet seconds the ink of each note fades a little towards the map's paper and
comes back, slowly and out of step with its neighbours (#680). The layer is a transparent
canvas over the map's own. Turn on **Idle motion** under **Display and sound** in Atlas.
`AtlasCanvas` mounts the layer and suspends it during the second-monitor display.

## Mount it

Straight after the map's canvas and before the controls, in the same box (in
`AtlasCanvas.tsx`, where `engine` and `canvasRef` are):

```tsx
import { AmbientCanvas, engineView, type AmbientHandle } from './ambient';

const ambient = useRef<AmbientHandle>(null);
// Among the inputs AtlasCanvas gives its engine; it runs before the camera moves:
//   onCamera: (camera) => { ambient.current?.activity(); inputs.onCamera?.(camera); }

<canvas ref={canvasRef} … />
<AmbientCanvas
  ref={ambient}
  {...inputs}
  enabled={idleMotion}
  exporting={exporting}
  replaying={replaying}
  view={() => engineView(engine.current, canvasRef.current)}
/>
```

- `inputs` are the page's `EngineInputs`. Give the ones the page passed, not the copy
  `AtlasCanvas` makes without the selection while its subgraph is open.
- `enabled` is the person's choice. Keep it off until they make it, and keep the switch
  in reach: motion that starts by itself and lasts needs a way to stop it (WCAG 2.2.2).
- `replaying` is true from the first to the last step of a trace replay, which
  `live/useLiveTrace.ts` knows. It has to be told: a replay passes over evidence lookups
  without publishing them, so it can be silent for longer than the four seconds.
- `exporting` is for a page that is being made into a picture or a file. A copy of the
  map's own canvas never holds the layer, whatever this says.

The engine needs no change. `activity()` is for what the layer cannot hear itself, and it
clears the canvas before it returns. Two things need it:

- a camera the page moves without any input, from `onCamera` as above. As a net under that,
  the layer compares the camera and the size before each of its own frames;
- every call the live stream delivers, whether it writes or only searches and reads, and
  **before the page applies any filter to it**. The place is `onEvent` in
  `live/useLiveTrace.ts`, before it looks at the chosen session, at whose call it is and at
  evidence lookups. The live bus, which the layer hears by itself, comes after those
  filters: with session A chosen in the trace drawer, it says nothing of a search in
  session B. Without `activity()` the layer would run on through that search. Through a
  write it would pause only when the views read again, a quarter of a second later, or
  later still when the server asked for time.

## What it promises

|            |                                                                                                                                                                                                                                                                                                                                                                                                       |
| ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Geometry   | It only fades ink the map has drawn, inside its outline and at its place. Names, counts and the hollow rings of notes without observations are left out (in a closed folder the map draws every note as the same dot, and each breathes). Where a thin line or a sign crosses a note's ink, that spot fades with it.                                                                                  |
| Meaning    | Nothing travels, grows, rings or takes a colour, as a live call does.                                                                                                                                                                                                                                                                                                                                 |
| Faintness  | At most 22% of the paper's colour: `#141414` becomes `#484848` on white, and on the dark map `#eef0f4` becomes `#bdbfc3`. Both keep over 7 to 1.                                                                                                                                                                                                                                                      |
| Input      | The canvas takes no pointer. Its listeners are passive, on `window`, and leave every event to the page.                                                                                                                                                                                                                                                                                               |
| Pause      | Pointer, wheel, key, scroll, focus, resize, a new size of the map, a live or replayed call, a reading after a write, new notes or repository data, a filter, folder or vault clear the canvas inside that event. It stays off while a pointer or a key is down, while a pointer is over something the map highlights, through a replay, and while a note, neighbourhood, source or past day is shown. |
| Off        | Hidden tab, reduced motion (the Motion switch, or the system's where the page has resolved none) and printing: no timer and no frame.                                                                                                                                                                                                                                                                 |
| Scheduling | One timer or one frame at a time, about 12 frames a second. None after it is switched off or unmounted. It asks the server for nothing.                                                                                                                                                                                                                                                               |
| Drift      | A frame depends on the marks and the time since the breath began, never on the frame before.                                                                                                                                                                                                                                                                                                          |

`marks.ts` says which notes may breathe, `breath.ts` how, `layer.ts` when.

## Check it

From `ui/`, after `npm ci` and `npx playwright install chromium-headless-shell`:

```sh
npx vitest run src/atlas/ambient
node src/atlas/ambient/measure.mjs                  # about a minute; --shots <folder> saves pictures
npx vite --port 5180                                # then open the example:
# http://localhost:5180/src/atlas/ambient/example/index.html          the live layer
# http://localhost:5180/src/atlas/ambient/example/index.html?at=4500  one moment, always the same
# …&zoom=0.9  closer      …&vaults=3  as islands
```

The example draws 1,200 invented notes with the real engine and asks no server for
anything. `measure.mjs` builds it for production and checks in Chromium that one moment is
one picture (also a day later), that a breath begins with the still map, that real input
finds the layer blank and reaches the map, that a click selects the same note, that a zoom by the page or
a new size of the map finds the layer blank, that the
veil lies on ink and is never over 22%, also where notes overlap, and that
nothing is left when the layer is switched off. Then it measures.

One run, 1440 by 900 at one device pixel per pixel, headless Chromium drawing in software
on a shared Linux server, so compare the rows and not the absolute times:

| Over 20 s, both at once          | Still map  | Idle motion                            |
| -------------------------------- | ---------- | -------------------------------------- |
| Frames each second               | 0          | 12.4                                   |
| Script of one frame              | none       | 0.1 ms (p50), 0.2 ms (p95), 248 frames |
| Main thread, each second         | 0.04 ms    | 48 ms                                  |
| Whole browser's CPU, each second | under 1 ms | 93 ms                                  |

Beginning a breath took 7 ms, once after each quiet spell. One repaint of the same map by
its engine took 3.7 ms: the layer never causes one. Where notes overlap a frame is painted
in twice as many fills, which cost up to twice as much in an earlier run.

## Limits

- Where the map draws islands only (several vaults, zoomed far out) there is no note to
  breathe, so nothing moves.
- With one vault alone, resting the pointer on a folder highlights it, and that keeps the
  layer off. Beside the folders, or off the map, it runs.
- A key or button held since before the layer was switched on is not known of until it
  moves, repeats or is let go.
- `marks.ts` repeats two sizes of `render.ts`. `marks.test.ts` fails when the map stops
  drawing ink where a mark is.
- The numbers are of one machine without a graphics card, on invented notes. Battery use
  was not measured.
