# An Atlas handoff

For the [Juniper handoff](../../../../eval/handoff/case.json) question `next`, can a
reader trace the rollback task from its author to the next agent, and tell whether
that agent only read it or later cited it? The examples invent the second note and
the events. They make no claim about a benchmark run.

Mount under `ThemeProvider`. Put the explanation beside the map. The component
places its decorative SVG inside the positioned map container via a portal.

```tsx
import { Handoff } from './handoffs';
import { citationExample, readExample } from './handoffs/examples';

<Handoff
  transfer={showUse ? citationExample : readExample}
  map={mapElement}
  viewport={{ width: 320, height: 160 }}
  camera={camera}
  isReadable={canView}
  onOpen={showSampleRecord}
  onReturn={restoreCamera}
/>;
```

- Pass only the current viewer's authorized event. Use a stable, viewer-specific
  event ID, RFC 3339 times and projected CSS pixels relative to the map. Update
  the points and viewport together. `canView` is a synchronous local check.
  Clear the selection with `null` when the viewer changes or evidence disappears.
- The caller establishes the strength and chronology. A read has no destination.
  A citation or linked action also needs a matching existing graph citation or
  evidence link from destination to source. For a `src` citation pass the
  graph's `citation` edge. The `links` tool groups citations with other
  `relation` edges, which this component rejects. A note-level edge alone cannot
  establish which line was used. Supply exact authorized locators from the
  detector. An absent, cut or mismatched edge hides the presentation.
- Select once the camera has settled. Keep the selection mounted while
  opening records to retain the original camera. Withdrawal resets the
  selection, so a routine refresh should keep the currently authorized edge
  until replaced, unless evidence or permission is lost. Map navigation and
  opening a record stop the overlay.
  Only **Return to original view** asks the host to restore that camera.
  Use local callbacks for the examples and keep them out of live navigation.

From `ui/`, run `npm test -- src/atlas/handoffs`.
