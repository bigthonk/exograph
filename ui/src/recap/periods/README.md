# A private period review

Mount under the page heading. The host supplies a viewer-scoped snapshot. Both
modes stay private. Presentation hides source details but can still contain
names and sensitive summaries. It is unsuitable for public export.

```tsx
import { PeriodReview, type ReviewInput } from './periods';

const line = {
  vault: 'team/harbor',
  note: 'Quay.md',
  checksum: 'sha256:' + 'a'.repeat(64),
  line_id: '01abcdef2345',
};
const week: ReviewInput = {
  kind: 'week',
  day: '2026-03-11',
  timeZone: 'America/New_York',
  coverage: { from: '2026-03-09', through: '2026-03-15', complete: true },
  evidence: [
    {
      at: '2026-03-10T14:00:00Z',
      theme: 'connection',
      origin: 'new',
      summary: 'Freight adopted the returns team’s checklist to catch missing labels.',
      sources: [line],
    },
  ],
  readSource: (loc) =>
    loc.vault === line.vault &&
    loc.note === line.note &&
    loc.checksum === line.checksum &&
    loc.line_id === line.line_id
      ? { excerpt: 'Freight now uses Returns’ missing-label checklist.', provenance: 'stated' }
      : undefined,
};

<PeriodReview {...week} />;
<PeriodReview {...week} kind="year" mode="presentation" />;
```

The second example covers one week of a partial year. Weeks start on Monday.
All ranges include both endpoints. Use calendar dates (YYYY-MM-DD) or explicit
offset timestamps for `at`. Place an import on the day it entered the graph.
Keep the original effective date in the evidence if relevant.

- Supply the strongest examples first. The first readable example per theme
  wins, with new work preferred over imports. The caller identifies meaningful
  changes, milestones and contrary lines (`conflicts`). Put both sides of a
  changed view in its sources. Keep disputed summaries neutral.
- Include **all** supporting locators for each claim, including aggregates.
  Resolve against the current viewer's exact note revision and line locally.
  Return `undefined` for unavailable evidence. Refresh the input and rerender
  on access changes. Unmount while switching viewers or awaiting authorization.
  An unreadable line withholds the entire dependent claim.
- Optional `metrics` are measured records, never extrapolated from highlights.
  Name the unit and projects in `measure`, such as “handoffs at Harbor”.
  The private `scope` key is used for matching and never displayed.
  Supply at most one value per measure and origin per period. The first two
  unambiguous, readable measures with matching dates and zone are shown. A comparison
  additionally requires complete, equal-length adjacent periods with the
  same measure, scope, zone and origin. A leap year beside an ordinary year
  has no comparison. Mark gaps with `complete: false`.

## Inspect a reversal

In **Briefing**, choose a project, open **Review a week or a year** and
select the period. Leave **Hide sources** unchecked. For example, if the
refund decision said €50 on Monday, a Wednesday correction replaced it with
€80 and a Sunday correction restored €50, **Reversal and restoration** shows
all three steps. Follow each link to its line in the Inspector or use
**Inspect sources** to compare the recorded lines here. Hiding sources also
removes these details and links.

The draft checks every dated change before choosing one highlight per theme.
It follows explicit `[supersedes]` pointers (also the older `[superseded]`).
The words must change and then return exactly, after removing metadata and
replacement pointers. Two reports of €50 alone establish no change. This
checks the recorded wording, not whether two different phrases mean the
same thing or which policy actually applied.

- For a `view`, Briefing supplies the replaced line followed by its replacement.
  Return the full raw lines through `readSource`. The draft can follow an
  earlier pointer to the same title by line ID in the predecessor's exact
  vault, note and revision. It uses the same filtered lookup, with no new
  server requests. It cannot recover a chain whose closing change the
  host omitted, or trace other titles or multiple targets unambiguously.
- The highlight uses the graph-entry day in the review zone. An imported
  line may have been written earlier. The trace requires three stated lines
  with strictly increasing written days inside the covered period. A year
  or month alone leaves the day unknown.
  **Effective** gives the explicit `@effective` dates and
  **Observed** the trailing observation date when present. Neither orders
  the steps. The review does not reconstruct intraday order, endorsements,
  historical access or what someone knew at a particular cutoff.
- **Decision history is incomplete** means coverage is partial or a change
  cannot be checked, for example when a step is unreadable or undated.
  **No explicit reversal and restoration found in the visible evidence**
  applies only to the records checked. It cannot
  rule out missing reports. Keep marking known gaps with `complete: false`.

Run `npm test -- src/recap/periods` from `ui/`.
