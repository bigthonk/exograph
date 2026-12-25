/** Inclusive calendar days in the review's time zone. */
export interface Coverage {
  from: string;
  through: string;
  /** No missing pages, inaccessible intervals or other known gaps within these dates. */
  complete: boolean;
}

export interface Period {
  kind: 'week' | 'year';
  /** A calendar day in the requested Monday–Sunday week or calendar year. */
  day: string;
  timeZone: string;
  coverage: Coverage;
}

function validDay(day: string) {
  if (!/^[1-9]\d{3}-\d{2}-\d{2}$/.test(day)) return false;
  const date = new Date(day);
  return Number.isFinite(date.valueOf()) && date.toISOString().startsWith(day);
}

// Arithmetic on calendar labels only. Adding 24 hours to an instant would skip
// or repeat a local date at daylight-saving boundaries.
function shift(day: string, days: number) {
  const date = new Date(day);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

function bounds(kind: Period['kind'], day: string) {
  if (kind === 'year') {
    const year = day.slice(0, 4);
    return { from: year + '-01-01', through: year + '-12-31' };
  }
  const monday = shift(day, -((new Date(day).getUTCDay() + 6) % 7));
  return { from: monday, through: shift(monday, 6) };
}

function localDay(at: string, format: Intl.DateTimeFormat) {
  if (validDay(at)) return at;
  // Never fall back to the host's time zone or normalize impossible dates.
  if (
    !/^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?:Z|[+-]\d\d:\d\d)$/i.test(
      at,
    ) ||
    !validDay(at.slice(0, 10))
  )
    return null;
  const time = Date.parse(at);
  if (!Number.isFinite(time)) return null;
  const parts = format.formatToParts(time);
  const field = (name: string) => parts.find((part) => part.type === name)?.value;
  return [field('year'), field('month'), field('day')].join('-');
}

export function reviewPeriod({ kind, day, timeZone, coverage }: Period) {
  if (
    !validDay(day) ||
    !validDay(coverage.from) ||
    !validDay(coverage.through) ||
    coverage.from > coverage.through
  )
    return null;
  let format;
  try {
    format = new Intl.DateTimeFormat('en-US', {
      timeZone,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    });
  } catch {
    return null;
  }
  const period = bounds(kind, day);
  if (!validDay(period.from) || !validDay(period.through)) return null;
  const from = coverage.from > period.from ? coverage.from : period.from;
  const through = coverage.through < period.through ? coverage.through : period.through;
  if (from > through) return null;
  const full = coverage.complete && from === period.from && through === period.through;
  const previous = bounds(kind, shift(period.from, -1));
  const sameLength =
    Date.parse(period.through) - Date.parse(period.from) ===
    Date.parse(previous.through) - Date.parse(previous.from);
  return {
    period,
    from,
    through,
    full,
    previous: full && sameLength ? previous : null,
    place(at: string) {
      const date = localDay(at, format);
      return date && date >= from && date <= through ? date : null;
    },
  };
}
