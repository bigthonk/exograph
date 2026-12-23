// @ts-check
// The selection contract (SELECTION.md) against the captured story. Run with
//   node --test design/second-mind/check/selection.test.mjs

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

import { currentOf, decisionsOf, idOf, standingOf, supportOf } from '../lib/decisions.mjs';
import {
  NOTHING,
  focusFor,
  levelOf,
  readSelection,
  selectionSearch,
  step,
} from '../lib/selection.mjs';

/** @import { ObsLine, ReadResult } from '../../../ui/src/api/generated.ts' */
/** @import { Selection } from '../lib/selection.mjs' */

const story = JSON.parse(readFileSync(new URL('../fixture/story.json', import.meta.url), 'utf8'));
const NOTE = 'projects/launch.md';

/** @param {'before' | 'after'} state @returns {ObsLine[]} */
const linesOf = (state) =>
  Object.values(/** @type {Record<string, ReadResult>} */ (story.states[state].reads)).flatMap(
    (read) => read.lines ?? [],
  );

/** @param {ObsLine[]} lines */
function launch(lines) {
  const found = decisionsOf(lines).find((d) => d.note === NOTE);
  assert.ok(found);
  const [thursday, friday] = found.lines;
  const reason = lines.find((l) => l.category === 'reason');
  assert.ok(thursday && reason);
  return { decision: found, thursday, friday, reason };
}

const after = linesOf('after');
const { decision, thursday, friday, reason } = launch(after);
assert.ok(friday);

test('a correction joins its decision and does not change the decision’s id', () => {
  const before = launch(linesOf('before'));
  assert.equal(before.decision.id, decision.id);
  assert.deepEqual(before.decision.lines.map(idOf), [idOf(thursday)]);
  assert.deepEqual(decision.lines.map(idOf), [idOf(thursday), idOf(friday)]);
});

test('Friday is current and Thursday replaced; without the correction Thursday is current', () => {
  assert.deepEqual(currentOf(decision, null, after), [friday]);
  assert.equal(standingOf(thursday, null, after), 'replaced');
  const lines = linesOf('before');
  const before = launch(lines);
  assert.deepEqual(currentOf(before.decision, null, lines), [before.thursday]);
});

test('on the day before the correction Thursday holds and Friday has not started', () => {
  assert.deepEqual(currentOf(decision, '2026-12-15', after), [thursday]);
  assert.equal(standingOf(friday, '2026-12-15', after), 'later');
  assert.deepEqual(currentOf(decision, '2026-12-13', after), []);
});

test('the inferred reason is unconfirmed, and is not a decision or part of this one', () => {
  assert.equal(supportOf(reason, after), 'unconfirmed');
  assert.ok(!decision.lines.includes(reason));
  assert.ok(!decisionsOf(after).some((d) => d.lines.includes(reason)));
});

test('a person’s endorsement confirms an inference; an agent’s does not', () => {
  /** @param {ObsLine} by @returns {ObsLine} */
  const endorsement = (by) => ({
    ...by,
    loc: { ...by.loc, line_id: 'e'.repeat(12) },
    category: 'endorsed',
    pointers: [{ type: 'endorses', target: 'Launch', line_id: idOf(reason), resolved: true }],
  });
  assert.equal(supportOf(reason, [...after, endorsement(reason)]), 'unconfirmed');
  assert.equal(supportOf(reason, [...after, endorsement(thursday)]), 'confirmed');
});

test('two lines that both replace one are both current', () => {
  const other = { ...friday, loc: { ...friday.loc, line_id: 'f'.repeat(12) } };
  const old = { ...thursday, superseded_by: [friday.loc, other.loc] };
  const lines = [old, friday, other];
  const [forked] = decisionsOf(lines);
  assert.ok(forked);
  assert.deepEqual(currentOf(forked, null, lines).map(idOf), [idOf(friday), idOf(other)]);
});

/** @type {Selection} */
const atDecision = { ...NOTHING, vault: 'person/alice', note: NOTE, decision: decision.id };

test('down to a source and back up again visits every level once', () => {
  const line = step(atDecision, {
    type: 'line',
    vault: 'person/alice',
    note: NOTE,
    line: idOf(friday),
    decision: decision.id,
  });
  const source = step(line, { type: 'source', source: 'sources/release-check.md' });
  assert.equal(levelOf(source), 'source');
  assert.deepEqual(focusFor(line, source), { to: 'panel' });

  assert.deepEqual(step(source, { type: 'up' }), line);
  assert.deepEqual(focusFor(source, line), {
    to: 'item',
    level: 'source',
    id: 'sources/release-check.md',
  });
  assert.deepEqual(step(line, { type: 'up' }), atDecision);
  assert.deepEqual(focusFor(line, atDecision), { to: 'item', level: 'line', id: idOf(friday) });
  const top = step(atDecision, { type: 'up' });
  assert.equal(levelOf(top), 'overview');
  assert.deepEqual(focusFor(atDecision, top), { to: 'item', level: 'decision', id: decision.id });
  // One step from the deepest level to the overview focuses the same decision.
  assert.deepEqual(step(source, { type: 'overview' }), top);
  assert.deepEqual(focusFor(source, top), { to: 'item', level: 'decision', id: decision.id });
});

test('the unconfirmed reason beside a decision returns to that decision', () => {
  const beside = step(atDecision, {
    type: 'line',
    vault: 'person/alice',
    note: NOTE,
    line: idOf(reason),
    decision: null,
  });
  assert.deepEqual(step(beside, { type: 'up' }), atDecision);
});

test('the address holds the selection and gives it back', () => {
  const full = { ...atDecision, line: idOf(friday), source: 'sources/x.md', asOf: '2026-12-16' };
  assert.deepEqual(readSelection(new URLSearchParams(selectionSearch(full))), full);
  assert.equal(selectionSearch(NOTHING), '');
});

test('the Atlas addresses that exist today read as they do today', () => {
  const params = new URLSearchParams(
    'vault=org&folder=a&note=a%2Fb.md&line=abc&as_of=2026-01-02&live=1',
  );
  const s = readSelection(params);
  assert.deepEqual(s, {
    vault: 'org',
    note: 'a/b.md',
    decision: null,
    line: 'abc',
    source: null,
    asOf: '2026-01-02',
  });
  assert.equal(selectionSearch(s, params), `?${params}`);
  assert.equal(levelOf(readSelection(new URLSearchParams('vault=org&note=n.md'))), 'note');
});

test('the day and live stay through a return to the overview; folder goes with its vault', () => {
  const now = new URLSearchParams('vault=org&folder=a&note=n.md&as_of=2026-01-02&live=1');
  const top = step(readSelection(now), { type: 'overview' });
  assert.equal(selectionSearch(top, now), '?vault=org&folder=a&as_of=2026-01-02&live=1');
  const moved = step(top, { type: 'decision', vault: 'team/x', note: 'm.md', decision: 'd' });
  assert.equal(
    selectionSearch(moved, now),
    '?vault=team%2Fx&note=m.md&decision=d&as_of=2026-01-02&live=1',
  );
});

test('a level without the ones above it is dropped', () => {
  assert.equal(levelOf(readSelection(new URLSearchParams('line=abc&source=s.md'))), 'overview');
  const s = readSelection(new URLSearchParams('vault=org&note=n.md&source=s.md'));
  assert.equal(levelOf(s), 'note');
});

test('changing the day keeps the selection and leaves focus on the day', () => {
  const dated = step(atDecision, { type: 'asOf', asOf: '2026-12-15' });
  assert.equal(dated.decision, decision.id);
  assert.deepEqual(focusFor(atDecision, dated), { to: 'none' });
});
