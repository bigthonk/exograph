# Observed retrieval and evidence paths

An overlay for the Atlas that shows what an assistant's recorded calls did: which notes a
search found, which note was read, which links were followed, and what a write recorded as
its evidence. It shows recorded calls. It knows nothing of an assistant's reasoning, and
does not guess at it.

Nothing in the app mounts it yet. That is a separate task.

## Use it

```tsx
import { TrailOverlay, TrailText, linkedBy, sceneProject, useTrails } from './trails';

const { reducedMotion } = useTheme();
const { steps, clear } = useTrails(live, api); // in place of useLiveFiring(live, api)
const project = useMemo(
  () => sceneProject(scene, engine, filters, focusedVault),
  [scene, engine, filters, focusedVault],
);
const linked = useMemo(() => linkedBy(scene.edges, asOf), [scene, asOf]);

// Over the canvas, in the same positioned box:
<TrailOverlay steps={steps} project={project} linked={linked} still={reducedMotion} />;
// Beside it:
<TrailText steps={steps} project={project} linked={linked} onClear={() => clear()} />;
```

- **Use it in place of `useLiveFiring`, not beside it.** Each counts the pulses of a region
  for itself, so both together would paint every call twice, past the limit.
- `engine` is an `AtlasEngine`: `project` and `zoom` are read again for every frame, so
  marks follow the camera. A place that is not on the map must be `missing`, not its
  vault's centre.
- `clear('replay')` ends what a stopped replay left and keeps the live steps. The live bus
  does not say that a replay was stopped, so the page has to call it.
- Another viewer's token is noticed with the next call. The app takes the Atlas away when
  someone signs out, and the steps go with it. A page that stays has to call `clear()`.

## What it draws

| Call          | Mark                                                                                  | Stays |
| ------------- | ------------------------------------------------------------------------------------- | ----- |
| `search`      | A dotted ring opens at each hit, in the order of rank                                 | 0.7s  |
| `read`        | A ring is drawn round the note read                                                   | 1.8s  |
| `links`       | A thin line runs to each place the map holds a direct link to, and a ring opens there | 4.5s  |
| `note_append` | A ring grows at the note                                                              | 1.8s  |
| Its evidence  | A dashed line runs from the note back to each evidence place                          | 6.5s  |
| Refused       | A ring with a bar at the caller's vault                                               | 1.4s  |

`map`, `symbol` and `history` are drawn as a read. Reduced motion keeps rings as still
outlines for 2s and shows lines whole.

**No line joins two calls because one followed the other.** Lines come from two places
only: a `links` call, when the map has the link, and the evidence `links` answers for a
write's lines. A place `links` reached without a direct link on the map gets a ring alone.

**An end that is not drawn** leaves a short tick at the end that is: dotted, up to the
right, when the map does not show it, and with a bar, up to the left, when the viewer may
not read it. The direction never changes, so it does not hint at where the place is.
`TrailText` names the first kind and only counts the second.

At most 3 rings a second open in one vault or repository, as in the Atlas engine. A line
past that limit is drawn whole, without movement. The text lists every place.

## What the data cannot say

- A `links` event lists the places it touched, not which edge led to which, nor how deep it
  went. So a line needs a link the map has loaded. A direct link the map has not loaded, or
  does not draw, gets no line.
- Evidence is looked up for the first 3 lines of a write, 50 links a line, and is retried for
  about 15 seconds while the write is indexed. A lookup that fails or finds nothing adds no step.
  Its places are whole notes and repositories, so its links open those, not the exact line.
- A replay makes no call. It shows evidence only when the live write's answer was kept.
- An event has at most 50 places. Steps are kept in this tab's memory, the newest 24.

## Check it

```sh
npx vitest run src/atlas/trails
npm run dev   # then open http://localhost:5173/src/atlas/trails/example/index.html
```

The example page plays an invented session. It needs no server.
