# Recent agent activity

Can I tell who acted on a note, for whom and who owned the agent? The test for
`a5` and `a6` in `eval/compare/facts.py` uses its synthetic write `e13`. On
`57d5d5685` the Atlas has no such markers or list. Run
`cd ui && npm test -- src/atlas/presence` after `npm ci`.

## Mount once beside the map

```tsx
import { PresenceList, PresenceOverlay, useAgentPresence } from './presence';

// In the host component, using the existing trace and the current camera
const status = liveEnabled ? trace.status : 'idle';
const rows = useAgentPresence(status, scope);
return (
  <>
    <div className="relative">
      {map}
      <PresenceOverlay rows={rows} project={project} />
    </div>
    <PresenceList status={status} rows={rows} onFollow={onFollow} />
  </>
);
```

- Pass a stable, immutable `PresenceScope`. For example, for a synthetic single
  viewer with access only to the org vault and one agent, use the following
  snapshot. The live bus already applies server and drawer filters. These
  predicates can only narrow them.

  ```ts
  const scope: PresenceScope = {
    allows: (chain) => chain.length === 1 && chain[0] === 'agent:scout',
    visible: (place) => place.vault === 'org',
  };
  ```

  Replace the snapshot on viewer, permission, session filter or “Show my own
  calls” changes. This clears **all** old markers and counts immediately.
  Supply `trace.status` from the host. The bus carries no disconnect, reset
  or permission notifications. The first qualifying call with a new cursor
  epoch clears the old badges. Until then the usual expiry applies. Do not
  open a second connection.

- `presenceCall` adapts a fresh, successful call from the bus. Replay, unknown
  actors, people acting directly, and calls with no visible place do not count.
  The first visible write, subject or touched place wins, in trace order.
  Calls for one actor and session share a badge and count until eight seconds
  of inactivity. Time runs from the recorded finish, assuming comparable
  clocks. A future timestamp up to eight seconds ahead ages from receipt.
  A badge means recent activity, never a claim the agent is still running.
- The count covers the burst. The target, delegation and owner describe
  only the most recently finished qualifying call. The chain ends with the
  actor. Its first identity in a delegation is the
  principal. Only supply `ownerOf` when an authorized author record for that
  call establishes ownership. Live events alone do not carry it.
- Return map-relative CSS pixels from `project(place)` on each camera update,
  or `null` off screen. Targets at one point share a row of badges. Distinct
  points close together can overlap when zoomed out. The list stays readable
  regardless of projection.
  The markers are static in both motion modes. An optional `onFollow` receives
  `{ actor, session, target }` only on button activation. Without it there is
  no Follow control. No session identifiers are displayed or persisted.
