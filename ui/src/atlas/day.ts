/**
 * The day an `as_of` names, as GET /api/graph reads it: a date is itself, and an
 * RFC 3339 time is the UTC day it falls on (`2026-03-01T23:30:00-02:00` is
 * `2026-03-02`). Null when it is neither.
 */
export function asOfDay(asOf: string): string | null {
  const parts =
    /^(\d{4}-\d{2}-\d{2})(?:[Tt ](\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)([Zz]|[+-]\d{2}:\d{2}))?$/.exec(
      asOf.trim(),
    );
  const date = parts?.[1];
  if (date === undefined) return null;
  const parsed = new Date(`${date}T00:00:00Z`);
  if (Number.isNaN(parsed.getTime()) || parsed.toISOString().slice(0, 10) !== date) return null;
  const time = parts?.[2];
  if (time === undefined) return date;
  const zone = parts?.[3]?.toUpperCase() ?? 'Z';
  const at = new Date(`${date}T${time}${zone}`);
  return Number.isNaN(at.getTime()) ? null : at.toISOString().slice(0, 10);
}
