// The recap in words. Written from the plan alone, so it says the same whether or not
// anything has played, and names nothing the map does not show.

import { countKinds, instant, type Burst, type Counts, type RecapPlan } from './plan';
import type { RecapChange } from './types';

const NAMES: Record<RecapChange['kind'], string> = {
  note: 'note',
  observation: 'observation',
  edge: 'link',
};
/** The words around the numbers and dates are English, and so are these. */
const LOCALE = 'en';
/** Names listed before the rest are only counted. */
const FEW = 3;

const plural = (n: number, word: string) =>
  `${n.toLocaleString(LOCALE)} ${word}${n === 1 ? '' : 's'}`;

function list(parts: readonly string[]): string {
  return parts.length < 2
    ? (parts[0] ?? '')
    : `${parts.slice(0, -1).join(', ')} and ${parts.at(-1) ?? ''}`;
}

function few(names: readonly string[]): string {
  const rest = names.length - FEW;
  return rest > 0
    ? `${names.slice(0, FEW).join(', ')} and ${rest.toLocaleString(LOCALE)} more`
    : list(names);
}

export function countsText(counts: Counts): string {
  const kinds = ['note', 'observation', 'edge'] as const;
  return list(kinds.filter((k) => counts[k] > 0).map((k) => plural(counts[k], NAMES[k])));
}

function contributors(changes: readonly RecapChange[]): string[] {
  return [
    ...new Set(changes.flatMap((c) => (c.contributor?.trim() ? [c.contributor.trim()] : []))),
  ];
}

/** The instants from `first` to `last`, in the viewer's time zone unless one is given. */
export function rangeText(
  { first, last }: Pick<Burst, 'first' | 'last'>,
  timeZone?: string,
): string {
  if (first === null || last === null) return 'Time not known';
  const zone = timeZone === undefined ? {} : { timeZone };
  const day = new Intl.DateTimeFormat(LOCALE, { month: 'short', day: 'numeric', ...zone });
  const time = new Intl.DateTimeFormat(LOCALE, {
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
    ...zone,
  });
  const [from, to] = [first, last].map((at) => ({ day: day.format(at), time: time.format(at) }));
  if (!from || !to) return '';
  const start = `${from.day}, ${from.time}`;
  if (from.day !== to.day) return `${start} to ${to.day}, ${to.time}`;
  return from.time === to.time ? start : `${start} to ${to.time}`;
}

function nameOf(change: RecapChange): string | undefined {
  if (change.kind !== 'edge') return change.place?.title?.trim() || undefined;
  const from = change.from?.title?.trim();
  const to = change.to?.title?.trim();
  return from && to ? `${from} → ${to}` : undefined;
}

export interface RecapSummary {
  headline: string;
  bursts: Array<{ when: string; counts: string; who: string; what: string }>;
  /** What the map leaves out, or cannot say. */
  limits: string[];
}

export function summarize(plan: RecapPlan, timeZone?: string): RecapSummary {
  const { changes, bursts, hidden } = plan;
  if (changes.length === 0) return { headline: 'No changes to play.', bursts: [], limits: [] };
  const people = contributors(changes);
  const known = bursts.flatMap(({ first, last }) =>
    first === null || last === null ? [] : [{ first, last }],
  );
  const when = known.length
    ? `, ${rangeText(
        {
          first: known.map((b) => b.first).reduce((a, b) => Math.min(a, b)),
          last: known.map((b) => b.last).reduce((a, b) => Math.max(a, b)),
        },
        timeZone,
      )}`
    : '';
  const by = people.length ? ` by ${plural(people.length, 'contributor')}` : '';
  const undated = changes.filter((change) => instant(change.at) === null).length;
  const unnamed = changes.filter((change) => !change.contributor?.trim()).length;
  return {
    headline: `${countsText(countKinds(changes))}${by}${when}.`,
    bursts: bursts.map((burst) => ({
      when: rangeText(burst, timeZone),
      counts: countsText(countKinds(burst.changes)),
      who: few(contributors(burst.changes)),
      what: few([
        ...new Set(
          burst.changes.flatMap((change) => (hidden.has(change) ? [] : (nameOf(change) ?? []))),
        ),
      ]),
    })),
    limits: [
      hidden.size
        ? `Not drawn: ${countsText(countKinds([...hidden]))}, because a note has no place on this map.`
        : '',
      undated
        ? `${plural(undated, 'change')} without an exact time, played in the order given.`
        : '',
      unnamed ? `${plural(unnamed, 'change')} without a named contributor.` : '',
      plan.repeated ? `${plural(plan.repeated, 'repeated change')} left out.` : '',
    ].filter(Boolean),
  };
}
