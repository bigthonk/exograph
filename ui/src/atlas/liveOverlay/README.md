# Live on the Atlas

One story over the frame's one live stream, from three layers: who was seen
(`../presence/`), what each call did (`../trails/`) and which claim a write reinforced
(`../resonance/`). `AtlasCanvas` mounts `LiveOverlay` while Live is on. There is no second
stream, camera or event model, and unmounting it ends every listener, lookup and frame.

## One highlight for each event

`story.ts` decides once, for each step, which layer draws it.

| Event                                | Drawn by                                                                   |
| ------------------------------------ | -------------------------------------------------------------------------- |
| A search, read, followed link        | A trail                                                                    |
| A write to a note the map has        | A ring (trail)                                                             |
| A write that makes a new note        | Growth (`../growth.ts`), when the index has it                             |
| A link that evidence and growth know | Whichever comes first; growth asks through `EngineInputs.onGrowth`         |
| A place in a vault not loaded        | One ring at the vault, however many of its notes were touched              |
| A call that came late                | Nothing: it is in the words only                                           |
| A live call while a replay plays     | Nothing: it is in the words only                                           |
| A claim reinforced by a live write   | Ink at the claim's note, after the write's own mark. It is news of its own |

A badge says who called last and where. It is no highlight and does not move.

## Files

- `LiveOverlay.tsx`: wires the layers to the scene, the camera, `../../live/bus.ts` and
  `../../live/state.ts` (status, chosen session, own calls, replay).
- `Markers.tsx`: badges and ink, which follow the camera on each frame.
- `Panel.tsx`: the same in words, with Follow, closed at first.
- `reinforce.ts`, `useReinforcement.ts`: at most three `links` calls for a write's new
  lines. A claim is read, with at most 24 calls, only when one of them endorses it, or
  when it is shown already and the write touches it or a note behind it. At most six writes
  wait at once. A replay, a late call, a past day and a failed write ask nothing.

## Limits

- A burst leaves some writes unlooked at, so a reinforced claim can go unmarked. None is
  marked that the records do not show.
- An `endorses` pointer is not in `/api/graph`, so the map draws no line for it.
- A write of more than three lines is looked at for its first three.

## Try it

```sh
cd ui && npm ci && npx vitest run src/atlas/liveOverlay src/live/state.test.tsx
npm run e2e -- live-story --project=local
```
