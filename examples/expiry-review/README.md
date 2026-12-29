# Prioritize expiring assumptions by the decisions they support

A temporary service agreement, rate cap, or estimate can expire before anyone
records a `[supersedes]` line. This read-only example scans a chosen scope of
an Exograph root for upcoming effective end dates, explicitly recorded review
deadlines, and assumptions with unknown validity, then prioritizes them by the
unique active downstream decisions they support and links the shortest relevant
evidence paths.

It uses only Exograph's existing read-only stdio MCP tools (`status`, `search`,
`read`, and `links`). It never calls `note_append`, edits notes, syncs, fetches,
or invalidates observations automatically.

## Try it offline

From the repository root, with Python 3.10+ and the portable Exograph binary:

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
(
  export HOME="$(mktemp -d)"
  root="$HOME/root"
  mkdir -p "$root/vaults/team/shipping/sources"
  cat > "$root/exograph.toml" <<'EOF'
schema = 2
organisation = "harbor-example"

[people.alice]
teams = ["shipping"]
EOF
  printf '# Courier SLA\nm1 Promo rate of 4 EUR/kg ends 2026-04-01.\n' \
    > "$root/vaults/team/shipping/sources/sla.md"
  cat > "$root/vaults/team/shipping/assumptions.md" <<'EOF'
# Shipping Assumptions

## Observations
- [assumption] @effective[2026-01-01,2026-04-01) Promo rate of 4 EUR/kg holds #stated (by:alice 2026-01-01) src:[[Courier SLA]] @m1 (2026-01-01)
EOF
  line_id=$(python3 -c 'import hashlib; s="[assumption] @effective[2026-01-01,2026-04-01) Promo rate of 4 EUR/kg holds #stated (by:alice 2026-01-01) src:[[Courier SLA]] @m1 (2026-01-01)"; print(hashlib.sha256(s.encode()).hexdigest()[:12])')
  cat > "$root/vaults/team/shipping/decisions.md" <<EOF
# Shipping Decisions

## Observations
- [decision] Route priority parcels via ExpressCo [[Shipping Assumptions#^${line_id}]] #stated (by:alice 2026-01-02) (unsourced - owner fiat, ops) (2026-01-02)
EOF
  binary=rattle/rust/target/debug/exograph
  "$binary" sync --root "$root" --no-fetch
  python3 examples/expiry-review/expiry_review.py \
    --binary "$binary" --root "$root" --as person:alice \
    --vault team/shipping --as-of 2026-03-25 --window-days 14
  python3 examples/expiry-review/expiry_review.py \
    --binary "$binary" --root "$root" --as person:alice \
    --vault team/shipping --as-of 2026-04-01 --window-days 14 --json
)
```

On `2026-03-25` the assumption appears under `APPROACHING REVIEW` supporting one
unique decision at 1 hop. On `2026-04-01` (the exclusive effective end date) it
moves to `ALREADY EXPIRED`, while the note itself remains untouched until a
person records a correction or extension.

## Use it from the existing memory workflow

Use this report alongside the [memory workflow](../memory-workflow/WORKFLOW.md)
and the [decision record convention](../decision-record/CONVENTION.md):

1. **Record bounded validity or an explicit review deadline when writing an assumption.**
   - Use Exograph's standard `effective_from` and `effective_to` arguments on
     `note_append` (written as `@effective[from,to)` per
     [Contract §4.2](../../docs/CONTRACT.md#42-lines)).
   - Or add an explicit review deadline marker in the observation text:
     `review-by: YYYY-MM-DD`, `review_by: YYYY-MM-DD`, or `review by YYYY-MM-DD`
     (for example: `Temporary vendor estimate; review-by: 2026-04-15`).
   - Tie downstream rules, reasons, and decisions to the assumption using exact
     line pointers `[[Note Title#^<line_id>]]`.
2. **Run a scoped review on a synced root.**
   - Always pass the same `--root`, `--as`, and any `--for` flags as your normal
     session so Exograph enforces the caller's vault access.
   - Narrow large roots with `--vault` (repeatable, accepts exact vault IDs or
     globs such as `team/*`) and `--path` (a note path or glob such as
     `shipping/**`).
   - Pass `--as-of YYYY-MM-DD` for deterministic dates and `--window-days N`
     (default `30`) for the approaching-review lookahead horizon.
3. **Act on the report through ordinary Exograph writes.**
   - Open the listed observation references and cited sources with `read` before
     changing any decision.
   - To **extend** a temporary assumption, append a `[supersedes]` line pointing
     to `[[Note Title#^<old_line_id>]]` with the new `@effective[from,to)` range
     (starting on or before the old end date so there is no uncovered gap) or
     new `review-by: YYYY-MM-DD`. Downstream decisions that pointed to the
     original line remain linked to the extension through the `supersedes` edge.
   - To **retire or replace** an assumption permanently, append a `[supersedes]`
     line with an open-ended `@effective:YYYY-MM-DD` (or closing date) and no
     review deadline.
   - To **update an impacted decision**, append a `[supersedes]` line on the
     decision note using the normal confirmation flow.

## Status buckets, boundaries, and ordering

The report separates findings into three distinct sections and also groups them
by unique downstream decisions (`by_decision`):

| Section | Meaning | Same-day boundary (`as_of == date`) |
| --- | --- | --- |
| `already_expired` | Explicit `@effective` end date has arrived/passed, or explicit `review-by` deadline has passed | `@effective[from,to)` is **exclusive** (`as_of >= to` is expired). `review-by` is **inclusive** (`as_of > date` is overdue). |
| `approaching_review` | Effective end date (`as_of < to <= as_of + window_days`) or review deadline (`as_of <= date <= as_of + window_days`) falls in the lookahead window | `review-by` on `as_of` is `approaching_review` with `due_today: true` (`days_remaining: 0`). |
| `unknown_validity` | Scoped `[assumption]` / `[estimate]` lines with no effective end date or review deadline (including undated lines), malformed/inverted `@effective` tokens, invalid/imprecise/conflicting `review-by` markers, or ambiguous/undated superseders | Never promoted to `already_expired` from age alone. |

- **Never inferred from age:** an old `[fact]` or `[rule]` with no end date and
  no review deadline is never flagged as expired; an old `[assumption]` or
  `[estimate]` with no end date or review deadline stays in `unknown_validity`.
- **Prioritization within each section:** unique established downstream
  decisions supported (descending), conjectural-only downstream decisions
  (descending), earliest trigger date (ascending), shortest hop count
  (ascending), and canonical reference (`vault:note#^line_id`).
- **Grouping by unique downstream decisions (`by_decision`):** each unique
  active decision record (`[decision]` or an active `[supersedes]` correction
  of a `[decision]`) reached via a genuine downstream path (`hops >= 1`)
  appears once even when multiple paths reach it, linking the shortest relevant
  evidence path (breadth-first search with deterministic tie-breaking, carrying
  each hop's `provenance` and `author`) and setting `has_alternate_paths` when
  another distinct acyclic path also reaches a node along that shortest path.
  A path is conjectural if it starts from or passes through a `#hunch`, a
  non-stated reason, or a non-stated decision. A decision's own provenance
  affects the support it passes on to later decisions. Conjectural-only paths
  appear under `conjectural_decisions` / `conjectural` and participate in the
  shortest-hop tie-breaker. An expiring decision does not
  count itself as a downstream dependency (`is_decision: true` marks it
  separately). Decisions and non-extension intermediates that are already ended
  (`valid.to <= as_of`) or not yet active (`valid.from > as_of`) are excluded.
- **Conflicting superseders:** supersession coverage and inheritance share the
  same established-start rule (explicit non-malformed `@effective` start date,
  else `valid.from`). When a single readable `[supersedes]` line (or
  exactly one replacement active at the deadline: `from <= cutoff < to`, using
  the earliest applicable exclusive end date, or a single shortening
  replacement) covers the deadline, it covers the replaced line's expiry. When
  multiple `[supersedes]` lines are simultaneously active at the cutoff, the
  original line is not suppressed; it is surfaced under `unknown_validity` with
  `conflicting_superseders`.
- **Supported downstream edges:** incoming line-level `mentions` and `endorses`
  edges; outgoing `supersedes` edges from an extension that has an established
  start date on or before `as_of` (`valid.from <= as_of`, verified at each
  chained replacement step) back to the replaced line(s); outgoing `mentions`
  from a reached `[reason]` line to the `[decision]` it explains; and incoming
  note-level `mentions`/`src` edges only when the target note has a single
  unreplaced observation and passed full read verification. `contradicts` edges
  and sibling observations sharing a `sources/` document are never treated as
  downstream support.
- **Corrected reasons** retain the original reason's decision pointer and use
  the correction's provenance. The path shows the correction and links the
  original line in `original_reason`. If several original decisions or reasons
  compete for the same correction, coverage reports `ambiguous_record_role`.

## Access boundaries and missing data vs. negative results

- **Access preservation:** the script never opens vault files directly. It
  verifies `status.server.chain`, `status.server.vaults`, mandatory MCP fields,
  and skipped-file counts at both the start and end of each run, verifies that
  every `search` and `links` response covered the expected readable vaults and
  that read pages are contiguous from line 1, and fails closed if access
  narrows or an unreadable vault is named mid-run. Requesting a `--vault`
  outside the caller's readable vaults returns `status: "unavailable"`
  (`complete: false`, exit `1`) without revealing whether that vault exists.
  The report rejects malformed citations, search locations and one-hop
  relations. Missing observation metadata produces a `note_obs_missing` gap
  and prevents whole-note attribution.
- **Negative result vs. missing data:**
  - Exit code `0` (`status: "complete"`, `complete: true`): `status` was healthy
    with zero skipped files, all searches and reads finished without cuts or
    truncation, and traversal stayed within all budgets. Empty buckets mean no
    matching items exist in the searched readable scope.
  - Exit code `1` (`status: "incomplete"` or `"unavailable"`, `complete: false`):
    the report lists every gap in `coverage.gaps` (for example
    `candidate_limit_reached`, `max_depth_reached`, `max_visits_reached`,
    `vault_skipped_files`, `search_response_cut`, `scope_not_readable`, or
    `server_unavailable`). Never treat an incomplete or unavailable run as proof
    that nothing is expiring.

## Limitations

- **Evidence review** remains a human step. Established paths reflect recorded
  provenance. Open the cited words to check whether they support the reason,
  as described in the [decision record convention](../decision-record/CONVENTION.md).
- **Explicit syntax only:** free-form prose deadlines without `@effective[from,to)`
  or `review-by` / `review_by` / `review by <date>` are not parsed. Ordinary
  prose such as `"review by Alice"` and dates inside `src:[[...]]` titles are
  ignored.
- **Derived notes only:** `sources/` files are immutable text in Exograph and
  are not parsed for observations or validity intervals.
- **Line pointers for multi-observation notes:** whole-note `[[Note]]` links to
  notes containing more than one unreplaced observation are never guessed; they are
  listed under `coverage.unattributed_note_links` so authors can replace them
  with `[[Note#^line_id]]` pointers.
- **Bounded traversal:** configurable CLI budgets cap candidate discovery
  (`--max-candidates`, default `200`; `--max-search-pages`, default `20`),
  note reads (`--max-reads`, default `256`; `--max-read-pages`, default `4`),
  link pagination (`--max-link-pages`, default `4`), and downstream BFS
  (`--max-depth`, default `5`; `--max-visits`, default `64` per assumption;
  `--max-total-visits`, default `500`). Fixed internal protocol page sizes and
  chain caps (100 search hits per page, 2,000 lines per read page, 100 edges
  per links page, supersession chain depth 16, and supersession expansion cap
  200) are not CLI-configurable. Narrow large vaults with `--vault` and
  `--path`.
- **No atomic snapshot across calls:** MCP tools do not share a transaction.
  The client checks note checksums and re-checks readable vaults at the end of
  the run, flagging `note_changed_during_scan` or failing closed on access
  changes. Run `exograph sync --no-fetch` after local edits.
- **Local identity trust:** local `--as` / `--for` flags trust the OS user
  running the binary. Keep report output within the same audience as the vaults
  it read.

## Verify offline

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
EXOGRAPH=rattle/rust/target/debug/exograph python3 -m unittest discover -s examples/expiry-review -v
```

The test suite uses synthetic fixtures in isolated temporary homes and checks
fixed dates, same-day boundaries, extensions (contiguous and gapped), one
widely reused assumption and shared `sources/` file, a high-volume unrelated
project, ordering, traversal limits, access boundaries, negative results vs.
missing data, MCP response shapes, no automatic invalidation, and identical
output after deleting and rebuilding the index.
