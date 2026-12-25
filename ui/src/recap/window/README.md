# Recap window

`loadWindow` reads the signed-in viewer's Activity and the current graph of every
readable vault. Use the session and API client of the same tab. Give each memory
a stable local identifier, never a token. On sign-out or a change of viewer,
abort the request and discard the result. A changed or incomplete session,
401 or failed final session check rejects the read without returning evidence.
Retry from the same acknowledgment after reconnecting and checking the viewer.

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
out of URLs, logs and shared storage. A different memory or identity starts
a fresh window. A change in readable vaults keeps this viewer's cutoff but
disables graph comparisons for that reading. The overlap covers only vaults
readable on both visits.

## Interpreting a result

- Times are Unix milliseconds. A first visit covers the last 24 elapsed hours.
  Otherwise writes are in `(since, until]`, oldest first with a stable ID tie
  break. `late` separately lists previously unseen writes in the preceding day
  through the cutoff, including a newly indexed tie. It contributes nothing
  to interval counts. If the viewer's clock runs ahead of the server, new
  writes may appear in `late`. Longer indexing delays can go undetected. A clock behind
  the cutoff raises `RangeError`. Check the clock and retry when it catches up.
- A `write` has one contributor (the agent actor), its delegation chain and the
  surviving line IDs. Two people using the same agent count as one contributor.
  Open the Inspector with its vault, note and a line ID. `observations` counts
  those lines and `appended` counts the subset on previously present paths.
  Activity omits human-only changes, removed or edited lines, writes to notes
  that moved and writes without indexed observations. A returned write with
  no lines leaves line counts unknown.
- `note` and `link` compare two complete graph listings. They identify newly
  visible derived paths and distinct outgoing relations, citations and repository
  anchors. Graph omits supersessions and endorsements. Inspect the note or
  the edge's endpoints. Their time is the observation
  boundary, never an inferred creation time. Graph has no write ID or author.
  Snapshot differences can include renames, imports or newly resolved links and
  miss additions removed between reads. Routes have no shared atomic snapshot.
  A path added after the cutoff but before its graph page arrives can already
  appear in that snapshot, so its first write can look like an append next time.

## Coverage and recovery

Treat `null` as unknown, including growth on a first visit. A partial list can
offer evidence but has no candidate. An empty night requires an acknowledged
baseline, complete Activity and graph coverage, and empty `changes` and `late`
lists. Show late arrivals even when every interval count is zero.

- For `budget`, retry with a larger positive `activityPages` (default 20 pages
  of up to 100 writes) or `graphPages` (default 30 total across all vaults).
  Keep the acknowledgment and pass a fresh `now` because graph pages are live.
- For `cursor` (missing, repeated or expired) or `unavailable`, restart the
  read from the same acknowledgment when the server and index are stable.
- A graph vault denial suppresses its writes and marks both results `denied`.
  Refresh the session before retrying.
- A shortened answer (`cut`) or inconsistent listing (`incomplete`) may
  persist. Larger page budgets cannot restore omitted data. A complete
  comparison needs the server to return whole answers. Keep the saved
  acknowledgment. Never offer to forget it as a remedy for a graph gap.
  Even a first visit needs the same graph pages and would lose Activity
  older than a day. A persistently cut graph prevents acknowledgment.

Run `cd ui && npm ci && npm test -- src/recap/window` for the synthetic scenarios.
The interrupted read exercises [briefing-3](../../../../eval/briefing/README.md)
at the recap data boundary.
