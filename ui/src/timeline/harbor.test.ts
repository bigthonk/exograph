// The fixture is the case of eval/time_axes (#396): the same line ids, and for each line
// the dates and pointers its `after` gives, as `read` returns them once the correction
// is written. A change to the case without one here fails.

import { expect, it } from 'vitest';

import caseText from '../../../eval/time_axes/case.json?raw';
import { HARBOR_LINES, HARBOR_NOTE, HARBOR_READ, HARBOR_VAULT } from './harbor';

interface CaseLine {
  line_id: string;
  date: string | null;
  written: string | null;
  after: { valid: { from: string; to?: string } | null; superseded_by: string[] };
}
const harbor = JSON.parse(caseText) as {
  vault: string;
  note: string;
  correction: { line: string };
  lines: Record<keyof typeof HARBOR_LINES, CaseLine>;
};

it('holds the lines of eval/time_axes/case.json after the correction', () => {
  expect(HARBOR_VAULT).toBe(harbor.vault);
  expect(HARBOR_NOTE).toBe(harbor.note);
  expect(HARBOR_READ.text).toContain(harbor.correction.line);
  const lines = HARBOR_READ.lines ?? [];
  expect(lines).toHaveLength(Object.keys(harbor.lines).length);
  for (const [name, expected] of Object.entries(harbor.lines)) {
    expect(HARBOR_LINES[name as keyof typeof HARBOR_LINES]).toBe(expected.line_id);
    const line = lines.find((l) => l.loc.line_id === expected.line_id);
    expect(line, name).toBeDefined();
    // "Unknown stays unknown": a date the case gives as null is absent, not filled.
    expect(line?.date ?? null, `${name} date`).toBe(expected.date);
    expect(line?.written ?? null, `${name} written`).toBe(expected.written);
    expect(line?.valid ?? null, `${name} valid`).toEqual(expected.after.valid);
    expect(
      (line?.superseded_by ?? []).map((by) => by.line_id),
      `${name} superseded_by`,
    ).toEqual(
      expected.after.superseded_by.map(
        (by) => harbor.lines[by as keyof typeof HARBOR_LINES].line_id,
      ),
    );
  }
});
