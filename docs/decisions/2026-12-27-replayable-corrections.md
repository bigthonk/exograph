# Replay a correction from the last state before the write

- Date: 2026-12-27
- Status: internal evaluation contract, version 1, for [#1075](https://github.com/bigthonk/exograph/issues/1075).
  Service capture, retrieval and review are planned. The [frozen v2 tools](2026-12-05-contract-v2-frozen.md) stay unchanged.

A hall holds 40 people. Yesterday the organizers thought it held 80.
Which choices could a second organizer have reviewed at the moment of the
correction? Which did someone actually judge? A link can help answer the
first question. Only an explicit review answers the second. This keeps
[observations, dependencies and choices separate](2026-12-26-better-decisions-first.md).

## Record v1

[The hall replay](../../eval/revision_cases/passing.json) combines a successful
authorized read with `inspected`, the candidate revisions opened by that
reader in the test. The harness supplies this list from the reader's actions.
It is never written to the case. The names are synthetic aliases. This defines
what must survive a replay, leaving the storage layout and transport open.

- **Identity.** A project is a durable service namespace independent of client,
  checkout path and credentials. `scope` identifies the original allowed projection
  within that project, including vaults and any narrower restrictions. Bind every
  reference to that project and scope. A case key is (project, scope, event).
  Assign an opaque event ID once per committed, resolved supersession, using
  the durable write identity and the replacing and replaced occurrences to
  deduplicate retries and recovery. Distinct corrections get distinct IDs even
  with equal text or timestamps. The reader belongs to the delivery context.
- **Boundary.** Serialize commits in project order. Pin the immutable graph
  immediately through the predecessor of the correction commit, including the
  material needed to reconstruct it after restart and index deletion. A digest
  alone cannot reconstruct a graph. All relationships in one atomic write share
  this boundary. Never include a sibling line from that write. Keep the prior
  revision in `before` and the new revision, commit order and server UTC
  `recorded_at` in `correction`. Expose scoped order handles, since global
  sequence numbers could reveal hidden writes. The example numbers only
  its own writes. Observation day records when a fact was said
  or observed. Effective validity is [from, to), with an open end represented
  by null, following [§4.2](../CONTRACT.md#42-lines). Neither orders
  writes. Preserve validity as known then, even if later backdated.
- **Revisions.** Pin an immutable note version by vault, note identity and
  content revision. Pin each line within it by line ID and occurrence (identical
  lines can share an ID). Use opaque scoped handles for those tuples. Prior and
  correction each name a line. For the evaluation include every visible decision
  line at the boundary except the corrected source, recording its revision,
  inclusion reason, observation date and validity, even when no path reaches it.
- **Paths.** Record ordered directed hops from a candidate towards the source,
  each with origin revision, kind and destination revision. Keep whole-note
  targets distinct from lines. Continue from a line of that exact target note
  version. Preserve distinct origins and paths. Keep citations (`src`), mentions
  and served evidence separate. A search hit can establish exposure alone.
  Report limits or truncation. Never infer a verdict from reachability.
- **Delivery.** Bind each opaque cursor to the case, boundary, authenticated
  reader chain, permissions and query, including the review history cutoff
  if paged. Recheck access on every page. Complete means the entire eligible
  set and requested paths were covered without gaps or cuts, and the page
  chain from the initial request to a terminal response was consumed once.
  A missing page invalidates that claim even if the last page arrived.
- **Outcomes.** Keep judgments in a separate history keyed by case and exact
  candidate. Require an explicit `revise`, `retain` or `uncertain`, an authorized
  evidence revision, a stable review ID, server-derived reviewer and UTC time,
  and provenance (human, agent-reported or independently verified). Require
  proof for verification. Reject stale targets. Preserve disagreement and link
  amendments to the prior review ID. Deduplicate retries. Inspection belongs
  to personal progress, outside the case log. Missing judgment remains unknown.
  A later edit alone supplies no label. Only the pre-change projection may
  supply features for replay, excluding outcome and delivery metadata.

## Access and lifetime

1. Collection defaults off. A project administrator must opt in for a defined
   scope and a finite retention period. Apply the same policy across transports.
   Require the ordinary write grant for the correction. Grant case read, review,
   export and purge separately. Review and export also require case read.
2. Intersect original visibility with current authorization for all references,
   including evidence on review write and read. Suppress an entire path if any
   hop is denied. Withhold a review if its evidence is denied. Never disclose
   hidden IDs, text, counts, placeholders or hints through pagination, errors
   or timing metadata. Treat a denied case like an
   absent one. Invalidate cursors when access changes and restart under the
   new projection. Later grants cannot expand the captured scope.
3. Keep the log private and limited to scoped references and metadata. Exclude
   bearer tokens, bodies, prompts and reasoning transcripts. Protect retained
   snapshot material separately under the same access and deletion policy.
   Expire the case and reviews together from commit time. Opt-out stops capture.
   On expiry, explicit purge or deletion of underlying material, invalidate
   affected cases immediately and purge dependent records, pins, caches and
   managed exports. Release shared pins only after their last permitted use.
4. A failed write creates no case. Report unresolved targets, unsupported edits,
   capture failures and missing boundaries as gaps to authorized operators.
   Preserve the successful write acknowledgment. Readers must distinguish
   incomplete, unavailable and expired state where authorized. Never substitute
   the current graph or treat a gap as an empty complete result.

The [offline oracle and v2 probe](../../eval/revision_cases/README.md)
exercise one synthetic projection. They confer no authority and cannot prove
service enforcement of this policy.
