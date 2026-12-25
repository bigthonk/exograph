// The two promises that matter most, over random histories: a read that is reported did send
// the line, and records the viewer may not read change nothing.

import { describe, expect, it } from 'vitest';

import { classifyTransfers } from '.';
import { author, LAUNCH, LOG, story, VAULT, type StoryLine, type StoryRead } from './fixture';

const AGENTS = ['agent:a', 'agent:b', 'agent:c'].map((actor) => author(actor));
const HIDDEN = 'team/secret';
/** The first observation of a note made by `story` is on this line. */
const FIRST = 5;

/** A small generator with a seed, so that a failure can be run again (mulberry32). */
function random(seed: number) {
  let state = seed;
  const next = () => {
    state = (state + 0x6d2b79f5) | 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  return { next, below: (n: number) => Math.floor(next() * n) };
}

function history(seed: number) {
  const { next, below } = random(seed);
  const lines: StoryLine[] = [];
  const calls: StoryRead[] = [];
  /** Each line that each agent was really sent, by the time of the call that sent it. */
  const sent = new Set<string>();
  for (let step = 0; step < 25; step += 1) {
    const second = String(step).padStart(2, '0');
    const by = AGENTS[below(AGENTS.length)] ?? author('agent:a');
    const vault = next() < 0.3 ? HIDDEN : VAULT;
    const note = next() < 0.6 ? LAUNCH : LOG;
    const inVault = lines.filter((line) => line.vault === vault);
    const inNote = inVault.filter((line) => line.note === note);
    const old = inNote[below(inNote.length)];
    if (old && next() < 0.15) {
      // Its author writes a line again, under another model.
      const id = `${String(seed).padStart(6, '0')}${second.padStart(6, '0')}`;
      const model = `example/${second}`;
      const again = author(old.by.actor, { model });
      lines.push({ ...old, id, by: again, t: `2026-12-01T10:00:${second}Z` });
      continue;
    }
    if (step < 4 || next() < 0.5) {
      const id = `${String(seed).padStart(6, '0')}${second.padStart(6, '0')}`;
      const to = inVault[below(inVault.length)];
      const name = ['mentions', 'supersedes', 'endorses'][below(3)] ?? 'mentions';
      const points = to && next() < 0.6 ? [{ name, to: to.id }] : [];
      const replaces = points.some((point) => point.name === 'supersedes');
      lines.push({
        id,
        by,
        vault,
        note,
        category: replaces ? 'supersedes' : 'fact',
        text: `Line ${second}${to && points.length > 0 ? ` [[N#^${to.id}]]` : ''}`,
        t: `2026-12-01T10:00:${second}Z`,
        points,
      });
      continue;
    }
    if (inNote.length === 0) continue;
    const length = FIRST - 1 + inNote.length;
    const from = next() < 0.4 ? 1 : 1 + below(length);
    const to = from === 1 && next() < 0.5 ? length : from + below(length - from + 1);
    const span = inNote.filter((_, i) => from <= FIRST + i && FIRST + i <= to);
    for (const line of span) sent.add(`${by.actor} ${second} ${line.id}`);
    const replacing = inNote.filter((line) =>
      line.points?.some((p) => p.name === 'supersedes' && span.some((old) => old.id === p.to)),
    );
    const named = next() < 0.5 ? [...replacing, ...span] : replacing;
    calls.push({
      by: by.actor,
      t: `2026-12-01T10:00:${second}.500Z`,
      vault,
      note,
      lines: to - from + 1,
      names: [...new Set(named.map((line) => line.id))],
    });
  }
  return { lines, calls, sent };
}

/** The history, where the lines that name nothing were not asked about. */
const unasked = (lines: StoryLine[]) => ({
  ...story(lines),
  notAsked: lines
    .filter((line) => !line.points?.length)
    .map(({ id, vault = VAULT, note = LAUNCH }) => ({ vault, note, line_id: id })),
});

describe('over random histories', () => {
  it('never reports a read that did not send the line', () => {
    let reported = 0;
    for (let seed = 1; seed <= 400; seed += 1) {
      const { lines, calls, sent } = history(seed);
      const input = { ...story(lines, calls), readable: [VAULT, HIDDEN] };
      for (const { receiver, source, support, time, kind } of classifyTransfers(input).transfers) {
        for (const proof of support) {
          if (proof.kind !== 'read' || proof.shown === 'note') continue;
          reported += 1;
          const second = proof.t.slice(17, 19);
          expect(sent, `seed ${seed}`).toContain(`${receiver.actor} ${second} ${source.line_id}`);
          if (kind === 'read') expect(proof.t).toBe(time.at);
        }
      }
    }
    expect(reported).toBeGreaterThan(1000);
  });

  it('gives the same citations for a time as if nothing had been written since', () => {
    let compared = 0;
    for (let seed = 1; seed <= 400; seed += 1) {
      const { lines } = history(seed);
      const asOf = '2026-12-01T10:00:15Z';
      const now = classifyTransfers(unasked(lines), { asOf: '2026-12-01T10:00:15.999Z' });
      const then = classifyTransfers(unasked(lines.filter((line) => (line.t ?? '') <= asOf)));
      compared += then.transfers.length;
      expect(now, `seed ${seed}`).toEqual(then);
    }
    expect(compared).toBeGreaterThan(200);
  });

  it('gives the same as if what the viewer may not read did not exist', () => {
    for (let seed = 1; seed <= 400; seed += 1) {
      const { lines, calls } = history(seed);
      const all = story(lines, calls);
      const open = story(
        lines.filter((line) => line.vault === VAULT),
        calls.filter((call) => call.vault === VAULT),
      );
      // Only the place of a call in the trace tells of others, as it does in the trace itself.
      const seq = new Map((all.calls ?? []).map((call) => [call.t, call.seq]));
      const without = {
        ...open,
        calls: (open.calls ?? []).map((call) => ({ ...call, seq: seq.get(call.t) ?? 0 })),
      };
      expect(classifyTransfers(all), `seed ${seed}`).toEqual(classifyTransfers(without));
    }
  });
});
