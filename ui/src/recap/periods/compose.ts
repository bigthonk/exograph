import type { NoteLoc, Provenance } from '../../api/generated';
import { decisionHistory, type Report } from './history';
import { reviewPeriod, type Coverage, type Period } from './period';

export const themes = {
  decision: 'A decision that mattered',
  view: 'A change of mind',
  connection: 'Across projects',
  collaboration: 'Working together',
  milestone: 'A personal milestone',
};

interface Claim {
  origin: 'new' | 'import';
  /** All lines needed to support this claim, including any names in the summary. */
  sources: readonly NoteLoc[];
}

export interface Evidence extends Claim {
  theme: keyof typeof themes;
  /** When the change entered the graph. Date or ISO instant with an explicit offset. */
  at: string;
  summary: string;
  /** Contrary lines travel with the claim, even when the sources disagree. */
  conflicts?: readonly NoteLoc[];
}

export interface MetricRecord extends Claim {
  /** Stable display name including the unit and covered project(s). */
  measure: string;
  /** Identifies the viewer, covered projects, filters and counting rule. */
  scope: string;
  timeZone: string;
  coverage: Coverage;
  value: number;
}

export interface ReviewInput extends Period {
  /** In editorial order within each theme. */
  evidence: readonly Evidence[];
  metrics?: readonly MetricRecord[];
  /** Synchronous lookup against this viewer's current local snapshot. */
  readSource: (loc: NoteLoc) => { excerpt: string; provenance: Provenance } | undefined;
}

export interface Citation {
  loc: NoteLoc;
  excerpt: string;
  provenance: Provenance;
  contrary: boolean;
}

function citations(
  read: ReviewInput['readSource'],
  sources: readonly NoteLoc[],
  conflicts: readonly NoteLoc[] = [],
) {
  if (!sources.length) return null;
  const result: Citation[] = [];
  for (const loc of [...sources, ...conflicts]) {
    const line = read(loc);
    if (loc.cut || !line?.excerpt.trim()) return null;
    result.push({ loc, ...line, contrary: result.length >= sources.length });
  }
  return result;
}

type Window = NonNullable<ReturnType<typeof reviewPeriod>>;

function evidenceOf(input: ReviewInput, window: Window) {
  type Highlight = {
    theme: Evidence['theme'];
    summary: string;
    day: string;
    origin: Claim['origin'];
    sources: Citation[];
  };
  const selected = new Map<string, Highlight>();
  const reports: Report[] = [];
  for (const item of input.evidence) {
    const { theme, origin, summary } = item;
    const existing = selected.get(theme);
    const decision = theme === 'view' || theme === 'decision';
    const skip = existing && (existing.origin === 'new' || origin === 'import');
    if (skip && !decision) continue;
    const day = window.place(item.at);
    if (!day || !summary.trim()) continue;
    const sources = citations(input.readSource, item.sources, item.conflicts);
    if (decision) reports.push({ day, sources, item });
    if (!skip && sources) selected.set(theme, { theme, origin, summary, day, sources });
  }
  return {
    highlights: Object.keys(themes).flatMap((theme) => selected.get(theme) ?? []),
    history: decisionHistory(reports, window, input.readSource),
  };
}

function context(input: ReviewInput, window: Window) {
  // Never derive totals from the handful of chosen examples. Ambiguous or
  // incomplete series cannot establish a comparison.
  const records = (input.metrics ?? []).filter(
    (record) =>
      record.timeZone === input.timeZone &&
      record.measure.trim() &&
      record.scope.trim() &&
      Number.isFinite(record.value),
  );
  function forRange({ from, through }: Pick<Coverage, 'from' | 'through'>) {
    return records.filter((r) => r.coverage.from === from && r.coverage.through === through);
  }
  function resolve(record: MetricRecord) {
    const sources = citations(input.readSource, record.sources);
    return sources ? { ...record, sources } : null;
  }
  const current = forRange(window);
  const prior = window.previous ? forRange(window.previous) : [];
  return current
    .flatMap((candidate) => {
      // Losing access to one side of a disagreement cannot resolve it.
      const sameLabel = (other: MetricRecord) =>
        other.measure === candidate.measure && other.origin === candidate.origin;
      if (current.filter(sameLabel).length !== 1) return [];
      const record = resolve(candidate);
      if (!record) return [];
      const matches = prior.filter((other) => sameLabel(other) && other.scope === record.scope);
      const previous =
        record.coverage.complete && matches.length === 1 && matches[0]?.coverage.complete
          ? resolve(matches[0])
          : null;
      return [{ record, previous }];
    })
    .slice(0, 2);
}

export function composeReview(input: ReviewInput) {
  const window = reviewPeriod(input);
  if (!window) return null;
  return { window, ...evidenceOf(input, window), metrics: context(input, window) };
}
