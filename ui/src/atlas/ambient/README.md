# Idle motion for the Atlas

After four quiet seconds the ink of each note lightens a little and darkens again, slowly
and out of step with its neighbours (#680). The layer is a transparent canvas over the
map's own. It is opt in, and nothing in the app mounts it yet: that is #701.

## Mount it

Straight after the map's canvas and before the controls, in the same box (in
`AtlasCanvas.tsx`, where `engine` and `canvasRef` are):

```tsx
import { AmbientCanvas, engineView } from './ambient';

<canvas ref={canvasRef} … />
<AmbientCanvas
  {...inputs}
  enabled={idleMotion}
  exporting={exporting}
  view={() => engineView(engine.current, canvasRef.current)}
/>
```

- `inputs` are the page's `EngineInputs`. Give the ones the page passed, not the copy
  `AtlasCanvas` makes without the selection while its subgraph is open.
- `enabled` is the person's choice. Keep it off until they make it, and keep the switch
  in reach: motion that starts by itself and lasts needs a way to stop it (WCAG 2.2.2).
- `exporting` is for a page that is being made into a picture or a file. A copy of the
  map's own canvas never holds the layer, whatever this says.

The engine needs no change. A move of the camera that nobody pressed, typed or asked for
over the Atlas's own door (`firing.ts`) is noticed at the layer's next frame, at most a
tenth of a second later.

## What it promises

|            |                                                                                                                                                                                                                                                                                        |
| ---------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Geometry   | It only lightens ink the map has drawn, inside its outline and at its place. Names, counts, edges, repositories and hollow notes (no observations) are never painted over.                                                                                                             |
| Meaning    | Nothing travels, grows, rings or takes a colour, as a live call does.                                                                                                                                                                                                                  |
| Faintness  | At most 22% of the ground's colour: `#222` becomes `#535353`, still over 7 to 1 on white.                                                                                                                                                                                              |
| Input      | The canvas takes no pointer. Its listeners are passive, on `window`, and leave every event to the page.                                                                                                                                                                                |
| Pause      | Pointer, wheel, key, scroll, focus, resize, a live or replayed call, new notes, a filter, folder or vault clear the canvas inside that event. It stays off while a pointer is down or over something the map highlights, and while a note, neighbourhood, source or past day is shown. |
| Off        | Hidden tab, reduced motion (the Motion switch, or the system's where the page has resolved none) and printing: no timer and no frame.                                                                                                                                                  |
| Scheduling | One timer or one frame at a time, about 12 frames a second. None after it is switched off or unmounted. It asks the server for nothing.                                                                                                                                                |
| Drift      | A frame depends on the marks and the time since the breath began, never on the frame before.                                                                                                                                                                                           |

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
finds the layer blank and reaches the map, that a click selects the same note, and that
nothing is left when the layer is switched off. Then it measures.

One run, 1440 by 900 at one device pixel per pixel, headless Chromium drawing in software
on a shared Linux server, so compare the rows and not the absolute times:

| Over 20 s, both at once          | Still map  | Idle motion                            |
| -------------------------------- | ---------- | -------------------------------------- |
| Frames each second               | 0          | 12.3                                   |
| Script of one frame              | none       | 0.1 ms (p50), 0.2 ms (p95), 247 frames |
| Main thread, each second         | 0.05 ms    | 60 ms                                  |
| Whole browser's CPU, each second | under 1 ms | 107 ms                                 |

Beginning a breath took 10.0 ms, once after each quiet spell. One repaint of the same map
by its engine took 4.4 ms: the layer never causes one.

## Limits

- Where the map draws islands only (several vaults, zoomed far out) there is no note to
  breathe, so nothing moves.
- With one vault alone, resting the pointer on a folder highlights it, and that keeps the
  layer off. Beside the folders, or off the map, it runs.
- Letting go of a key is an activity, holding one without repeats (Shift alone) is not.
- `marks.ts` repeats two sizes of `render.ts`. `marks.test.ts` fails when the map stops
  drawing ink where a mark is.
- The numbers are of one machine without a graphics card, on invented notes. Battery use
  was not measured.
