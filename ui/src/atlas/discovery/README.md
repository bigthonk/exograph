# A journey between two ideas (#685)

Shows on the map why two dated notes were put together: first the overview, then the two
ideas, then each step between them with its evidence. It borrows the map's camera and the
focus and gives both back. It calls no server and writes nothing. No page uses it yet.

## Use it

Put `Journey` in the map's own positioned box, above the canvas, while a suggestion is open:

```tsx
import { Journey, mapOf, type CameraPort, type Suggestion } from './discovery';

{
  open ? (
    <Journey
      suggestion={open}
      access={{ vaults: new Set(session.vaults.read), checksums }}
      map={map} // useMemo(() => mapOf(scene), [scene])
      camera={camera}
      onInspect={(loc) => navigate('note' in loc ? inspectLineHref(loc) : codeHref(loc))}
      onDismiss={(id) => forget(id)}
      onReview={(suggestion) => openComposer(suggestion)}
      onExit={() => setOpen(null)}
    />
  ) : null;
}
```

`JourneyText` takes `suggestion`, `access` and the three callbacks, and shows the same words
and evidence with no map, camera or motion. `example/testing.ts` has a suggestion of every
kind, and `example/Example.tsx` is a complete host.

**The camera.** A `CameraPort` reads the camera, shows one at once, and reports each camera
the journey did not ask for. The Atlas engine does not offer this yet: the integration has to
expose its camera, call `setCamera` without animation for `move`, and report the person's
pans and zooms. A `move` must not be reported back, or the journey takes it for the person's.

**Access.** Pass the vaults the viewer reads now, and the current checksum of each note named
in the suggestion, null for one that cannot be read any more. A note without an entry is
shown as "Not checked for changes".

## What it claims

| Step         | When                                                                                                           | Line                                |
| ------------ | -------------------------------------------------------------------------------------------------------------- | ----------------------------------- |
| Established  | The graph has the link, its line is not `#inferred` or `#hunch`, and its evidence is there and has not changed | Solid, in the colour of its kind    |
| Unconfirmed  | The graph has the link, but one of these fails                                                                 | Dashed, with `!`                    |
| Inferred gap | No link was given between the two                                                                              | Dotted, with `?` and "Inferred gap" |

The panel says the same in words, with the suggestion's uncertainty. The heading says the
ideas connect only if every step is established.

A link with an end the viewer cannot read is left out before the route is planned. What
remains is the page there would be without that link, so a gap does not show that a hidden
note exists. If either idea is out of reach, the journey names neither and leaves the map
alone. If that happens on the way, it gives the map back at once.

## Interrupting it

- Panning or zooming stops the journey where it is. Play goes back to its step.
- Choosing a step, or reading in the list, stops it from going on by itself.
- Escape, wherever the focus is, or Close flies back. A second press is there at once, and moving the map on the way
  back leaves it where the person put it.
- With reduced motion it does not play by itself, and each step jumps.

## Check it

```sh
cd ui && npm ci
npx vitest run src/atlas/discovery
npm run dev   # then open http://localhost:5173/src/atlas/discovery/example/index.html
```

The page needs no server. Its buttons open each case: links and a gap, every link stated, no
path, a long path, a hidden note between, a changed source, an idea out of reach.

## Limits

- `explanation`, `uncertainty.reason`, titles and quotes are shown as given. Whoever makes the
  suggestion must keep notes out of them that the viewer cannot read.
- A checksum is of the whole note, so any edit to it makes its links unconfirmed.
- A link with no provenance tag counts as established, and the panel says it has no tag.
- Places the map has not loaded are not drawn. The panel names them.
- Two files of one repository are drawn at the same place, joined by a loop.
