# Recap window

`loadWindow` reads the signed-in viewer's Activity and the current graph of every
readable vault. Use the session and API client of the same tab. Give each memory
a stable local identifier, never a token. On sign-out or a change of viewer,
abort the request and discard the result. A changed or incomplete session
rejects the read.

```ts
import { loadWindow, type Visit } from './window';

let acknowledged: Visit | null = null;
const recap = await loadWindow(api, {
  root: 'harbor',
  session,
  now: Date.now(),
  acknowledged,
  signal,
});

// Only from the explicit "Mark as seen" action on this reading
function markSeen() {
  if (recap.candidate) acknowledged = recap.candidate;
}
```

The reader never changes storage. A caller can keep the latest acknowledged
`candidate` locally per memory and viewer. Use only a whole candidate from this
reader, never a partial Atlas listing or a time alone. It contains private
references (paths, actor and vault IDs, link and write keys) and times. Keep it
out of URLs, logs and shared storage. A different memory, identity or set of
readable vaults starts a fresh window.

## Interpreting a result

- Times are Unix milliseconds. A first visit covers the last 24 elapsed hours.
  Otherwise writes are in `(since, until]`, oldest first with a stable ID tie
  break. `late` separately lists previously unseen writes in the preceding day
  through the cutoff, including a newly indexed tie. It contributes nothing
  to interval counts. Longer indexing delays can go undetected.
- A `write` has one contributor (the agent actor) and the surviving line IDs.
  Open the Inspector with its vault, note and a line ID. `observations` counts
  those lines and `appended` counts the subset on previously present paths.
  Activity omits human-only changes, removed or edited lines and writes without
  indexed observations. A returned write with no lines leaves line counts unknown.
- `note` and `link` compare two complete graph listings. They identify newly
  visible derived paths and distinct outgoing relations, citations and repository
  anchors. Inspect the note or the edge's endpoints. Their time is the observation
  boundary, never an inferred creation time. Graph has no write ID or author.
  Snapshot differences can include renames, imports or newly resolved links and
  miss additions removed between reads. Routes have no shared atomic snapshot.
- Coverage is per route. A scan follows at most 20 Activity pages of up to 100
  writes and 30 graph pages total. A budget, missing or repeated cursor, cut,
  denial or failed page withholds the candidate. Retry from the same visit.
  Treat `null` as unknown, including growth on a first visit. A partial list
  can still offer evidence. Only a complete comparison supports an empty night.

Run `cd ui && npm ci && npm test -- src/recap/window` for the synthetic scenarios.
The interrupted read exercises [briefing-3](../../../../eval/briefing/README.md)
at the recap data boundary.
