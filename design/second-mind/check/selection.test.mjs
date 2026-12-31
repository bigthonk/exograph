// @ts-check
// The selection contract (SELECTION.md) against the captured story. Run with
//   node --test design/second-mind/check/selection.test.mjs

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';
import { test } from 'node:test';

import { currentOf, decisionsOf, idOf, standingOf, supportOf } from '../lib/decisions.mjs';
import {
  NOTHING,
  focusFor,
  levelOf,
  nameIn,
  readSelection,
  searchInVault,
  selectionSearch,
  show,
  step,
} from '../lib/selection.mjs';
import { comparable } from '../fixture/comparable.mjs';
import { lineId, Memory } from '../lib/memory.mjs';

/** @import { Graph, ObsLine, ReadResult } from '../../../ui/src/api/generated.ts' */
/** @import { Loaded, Selection } from '../lib/selection.mjs' */

/** @type {{ states: Record<string, { graph: Graph, reads: Record<string, ReadResult> }> }} */
const story = JSON.parse(readFileSync(new URL('../fixture/story.json', import.meta.url), 'utf8'));
const VAULT = 'person/alice';
const NOTE = 'projects/launch.md';
const launchNotes = [{ path: NOTE, title: 'Launch' }];
/** The day the story was captured: the "now" of these tests. */
const NOW = '2026-12-23';

/** @param {string} state */
function load(state) {
  const { graph, reads } = /** @type {any} */ (story.states[state]);
  /** @type {ObsLine[]} */
  const lines = Object.values(/** @type {Record<string, ReadResult>} */ (reads)).flatMap(
    (read) => read.lines ?? [],
  );
  const decisions = decisionsOf(lines);
  /** @type {Loaded} */
  const data = {
    lines,
    decisions,
    vaults: [VAULT],
    findNotes: (vault, note) =>
      note in reads && (vault === null || vault === VAULT) ? [{ vault: VAULT, note }] : [],
    sourcePath: (_, cited) =>
      /** @type {Graph} */ (graph).vaults[0]?.sources?.find(
        (s) => s.title === cited || s.path === cited,
      )?.path,
  };
  const decision = decisions.find((d) => d.note === NOTE);
  const [thursday, friday] = decision?.lines ?? [];
  const reason = lines.find((l) => l.category === 'reason');
  assert.ok(decision && thursday && reason);
  return { data, lines, decision, thursday, friday, reason };
}

const before = load('before');
const after = load('after');
const { data, lines, decision, thursday, reason } = after;
const friday = /** @type {ObsLine} */ (after.friday);
assert.ok(friday);

/** @param {ObsLine} line @param {Partial<ObsLine>} change @param {string} [id] @returns {ObsLine} */
const like = (line, change, id) => ({
  ...line,
  ...change,
  loc: { ...line.loc, ...change.loc, ...(id ? { line_id: id } : {}) },
});

test('a correction joins its decision and does not change the decision’s id', () => {
  assert.equal(before.decision.id, decision.id);
  assert.deepEqual(before.decision.lines, [before.thursday]);
  assert.deepEqual(decision.lines, [thursday, friday]);
});

test('Friday is current and Thursday replaced; without the correction Thursday is current', () => {
  assert.deepEqual(currentOf(decision, NOW, lines), [friday]);
  assert.equal(standingOf(thursday, NOW, lines), 'replaced');
  assert.deepEqual(currentOf(before.decision, NOW, before.lines), [before.thursday]);
});

test('on the day before the correction Thursday holds and Friday has not started', () => {
  assert.deepEqual(currentOf(decision, '2026-12-15', lines), [thursday]);
  assert.equal(standingOf(friday, '2026-12-15', lines), 'later');
  assert.deepEqual(currentOf(decision, '2026-12-13', lines), []);
});

test('a replacement in a note that is not loaded counts from the day the line ends', () => {
  assert.equal(standingOf(thursday, '2026-12-15', [thursday]), 'current');
  assert.equal(standingOf(thursday, '2026-12-16', [thursday]), 'replaced');
});

test('now has both ends too: a line that has not started, and one past its end', () => {
  assert.equal(standingOf(like(friday, { valid: { from: '2027-01-01' } }), NOW, []), 'later');
  const past = like(friday, { valid: { from: '2026-12-01', to: '2026-12-20' } });
  assert.equal(standingOf(past, NOW, []), 'ended');
  // No range from the server: it has always held, as in the Atlas.
  const { valid: _, ...undated } = friday;
  assert.equal(standingOf(undated, '2026-12-01', []), 'current');
});

test('a correction dated before the line it replaces does not hide the decision', () => {
  const early = like(friday, { valid: { from: '2026-12-13' } });
  const [d] = decisionsOf([thursday, reason, early]);
  assert.equal(d?.id, decision.id);
  assert.deepEqual(d?.lines, [thursday, early]);
  // Thursday never holds, so no day may promise that it will.
  const all = [thursday, reason, early];
  const on = ['2026-12-12', '2026-12-13', '2026-12-14'].map((x) => standingOf(thursday, x, all));
  assert.deepEqual(on, ['later', 'replaced', 'replaced']);
});

test('one line that replaces two decisions makes them one, found by either id', () => {
  const other = like(thursday, {}, 'a'.repeat(12));
  const joined = decisionsOf([thursday, other, friday]);
  assert.equal(joined.length, 1);
  assert.deepEqual(
    joined[0]?.firsts.map((f) => f.id),
    [idOf(thursday), idOf(other)],
  );
  const seen = show(
    { ...NOTHING, vault: VAULT, note: NOTE, decision: idOf(other) },
    { ...data, lines: [thursday, other, friday], decisions: joined },
  );
  assert.equal(seen.selection.decision, decision.id);
  assert.equal(seen.missing, false);
});

test('a line of another category that is replaced with a decision does not name it', () => {
  const beside = like(reason, { superseded_by: [friday.loc] });
  const [d] = decisionsOf([thursday, beside, friday]);
  assert.deepEqual(d?.firsts, [{ note: NOTE, id: idOf(thursday) }]);
  // Nor is it ever what the decision said.
  assert.deepEqual(d?.lines, [thursday, friday]);
});

test('a reason replaced along with each of two decisions does not make them one', () => {
  const fix = like(friday, {}, 'f'.repeat(12));
  const other = like(thursday, { superseded_by: [fix.loc] }, 'a'.repeat(12));
  const shared = like(reason, { superseded_by: [friday.loc, fix.loc] });
  const found = decisionsOf([thursday, shared, other, friday, fix]);
  assert.deepEqual(
    found.map((d) => d.lines),
    [
      [thursday, friday],
      [other, fix],
    ],
  );
});

test('a correction in another note: down, up, into the address and back', () => {
  const elsewhere = like(friday, { loc: { ...friday.loc, note: 'projects/moved.md' } });
  const old = like(thursday, { superseded_by: [elsewhere.loc] });
  const all = [old, elsewhere];
  /** @type {Loaded} */
  const two = {
    ...data,
    lines: all,
    decisions: decisionsOf(all),
    findNotes: (_, note) => [{ vault: VAULT, note }],
  };
  const address = `?vault=person%2Falice&note=projects%2Fmoved.md&line=${idOf(friday)}`;
  const at = show(readSelection(new URLSearchParams(address)), two);
  assert.equal(at.selection.decision, decision.id);
  const above = step(at.selection, { type: 'up' }, at.decision);
  assert.equal(above.note, NOTE);
  // The browser's Back to the decision gives focus to the line that was opened from it.
  const back = {
    to: 'item',
    level: 'line',
    id: idOf(friday),
    vault: VAULT,
    note: 'projects/moved.md',
  };
  const [d] = two.decisions;
  assert.ok(d);
  const decided = { from: at.decision, to: show(atDecision, two).decision };
  assert.deepEqual(focusFor(at.selection, atDecision, undefined, decided), back);
  // Another decision with the same id, in another note, is not the way back.
  const twin = { from: { ...d, note: 'b.md' }, to: d };
  assert.deepEqual(focusFor(at.selection, atDecision, undefined, twin), {
    to: 'panel',
    when: 'covering',
  });
  const again = show(readSelection(new URLSearchParams(selectionSearch(above))), two);
  assert.deepEqual([again.level, again.missing], ['decision', false]);
  assert.deepEqual(again.decision?.lines, all);
});

test('a decision opened from another of its notes is named by the note it began in', () => {
  /** @param {string} note @param {string} id @param {ObsLine | null} by */
  const at = (note, id, by) =>
    like(thursday, { loc: { ...thursday.loc, note }, superseded_by: by ? [by.loc] : [] }, id);
  const joint = at('b.md', 'c'.repeat(12), null);
  const x = at('a.md', 'a'.repeat(12), joint);
  const twin = at('b.md', 'a'.repeat(12), null);
  const y = at('b.md', 'b'.repeat(12), joint);
  const all = [twin, y, joint, x];
  /** @type {Loaded} */
  const two = {
    ...data,
    lines: all,
    decisions: decisionsOf(all),
    findNotes: (_, note) => [{ vault: VAULT, note }],
  };
  const opened = show({ ...NOTHING, vault: VAULT, note: 'b.md', decision: idOf(y) }, two);
  assert.deepEqual([opened.selection.note, opened.selection.decision], ['a.md', idOf(x)]);
  const dated = step(opened.selection, { type: 'asOf', asOf: NOW });
  assert.deepEqual(show(dated, two).decision, opened.decision);
  // Choosing it again from its own note is choosing what is already chosen.
  const again = step(opened.selection, {
    type: 'decision',
    vault: VAULT,
    note: 'a.md',
    decision: idOf(x),
  });
  assert.deepEqual(focusFor(opened.selection, again, 'decision'), { to: 'panel', when: 'always' });
  // Beside a reason in the other note it stays this decision, over a reload and going up.
  const r = like(reason, { loc: { ...reason.loc, note: 'b.md' } });
  const three = { ...two, lines: [...all, r] };
  const address = { ...NOTHING, vault: VAULT, note: 'b.md', decision: idOf(y), line: idOf(r) };
  const beside = show(address, three);
  assert.deepEqual(beside.decision, opened.decision);
  const later = show(step(beside.selection, { type: 'asOf', asOf: NOW }), three);
  assert.deepEqual(later.decision, opened.decision);
  const up = step(later.selection, { type: 'up' }, later.decision);
  assert.deepEqual([up.note, up.decision], ['a.md', idOf(x)]);
  // The same from the correction, which is the decision's own line in that note.
  const from = show({ ...address, decision: null, line: idOf(joint) }, three);
  const next = step(from.selection, {
    type: 'line',
    vault: VAULT,
    note: 'b.md',
    line: idOf(r),
    decision: null,
  });
  assert.deepEqual(show(next, three).decision, opened.decision);
  // And from the decision, shown under the note it began in: the view names it for b.md.
  const d = opened.decision;
  assert.ok(d);
  const named = nameIn(d, { vault: VAULT, note: 'b.md' }, three.decisions);
  // Decisions worked out again from the same lines are the same decisions.
  assert.equal(nameIn(d, { vault: VAULT, note: 'b.md' }, decisionsOf(all)), named);
  assert.equal(named, idOf(y));
  const across = step(opened.selection, {
    type: 'line',
    vault: VAULT,
    note: 'b.md',
    line: idOf(r),
    decision: named,
  });
  assert.deepEqual(show(across, three).decision, d);
  // From the correction to the overview: this decision, not its twin beside the correction.
  const line = show({ ...NOTHING, vault: VAULT, note: 'b.md', line: idOf(joint) }, two);
  const top = step(line.selection, { type: 'overview' });
  assert.deepEqual(focusFor(line.selection, top, 'overview', { from: line.decision, to: null }), {
    to: 'item',
    level: 'decision',
    id: idOf(x),
    vault: VAULT,
    note: 'a.md',
  });
});

test('beside a line the decision keeps an id that leads to it, wherever it began', () => {
  /** @param {string} note @param {string} id @param {ObsLine[]} by */
  const at = (note, id, by) =>
    like(thursday, { loc: { ...thursday.loc, note }, superseded_by: by.map((l) => l.loc) }, id);
  const joint = at('c.md', 'c'.repeat(12), []);
  const twin = at('c.md', 'a'.repeat(12), []);
  const r = like(reason, { loc: { ...reason.loc, note: 'c.md' } });
  const y = 'b'.repeat(12);
  const all = [at('a.md', 'a'.repeat(12), [joint]), at('b.md', y, [joint]), twin, joint, r];
  const loaded = { ...data, lines: all, decisions: decisionsOf(all) };
  loaded.findNotes = (_, note) => [{ vault: VAULT, note }];
  const address = { ...NOTHING, vault: VAULT, note: 'c.md', decision: y, line: idOf(r) };
  const seen = show(address, loaded);
  assert.equal(seen.decision?.lines.length, 3);
  assert.deepEqual(show(seen.selection, loaded).decision, seen.decision);
});

test('an id that two decisions share is not used while another tells them apart', () => {
  /** @param {string} note @param {string} id @param {ObsLine[]} by */
  const at = (note, id, by) =>
    like(thursday, { loc: { ...thursday.loc, note }, superseded_by: by.map((l) => l.loc) }, id);
  const [x, y, z] = ['a', 'b', 'e'].map((c) => c.repeat(12));
  assert.ok(x && y && z);
  const one = at('c.md', 'c'.repeat(12), []);
  const two = at('c.md', 'd'.repeat(12), []);
  const r = like(reason, { loc: { ...reason.loc, note: 'c.md' } });
  const rest = [at('c.md', y, [one]), at('c.md', z, [two]), one, two, r];
  /** @param {ObsLine[]} all @returns {Loaded} */
  const loaded = (all) => ({
    ...data,
    lines: all,
    decisions: decisionsOf(all),
    findNotes: (_, note) => [{ vault: VAULT, note }],
  });
  const a = loaded([at('a.md', x, [one]), at('b.md', x, [two]), ...rest]);
  const b = loaded([at('b.md', x, [two]), at('a.md', x, [one]), ...rest]);
  const address = { ...NOTHING, vault: VAULT, note: 'c.md', decision: y, line: idOf(r) };
  const seen = show(address, a);
  assert.equal(seen.selection.decision, y);
  assert.deepEqual(show(seen.selection, b).decision, seen.decision);
  // An address written before the second correction can hold the shared id. The note opens,
  // and lists both.
  for (const now of [a, b]) {
    const shared = show({ ...address, decision: x, line: null }, now);
    assert.deepEqual([shared.level, shared.missing, shared.decision], ['note', false, null]);
    // A line that it names as well is still open, with the note above it.
    const beside = show({ ...address, decision: x }, now);
    assert.deepEqual([beside.level, beside.missing, beside.decision], ['line', false, null]);
    assert.equal(levelOf(step(beside.selection, { type: 'up' })), 'note');
    // A line of one of the two says which is meant.
    const own = show({ ...address, decision: x, line: idOf(one) }, now);
    assert.deepEqual([own.level, own.missing, own.decision], ['line', false, seen.decision]);
  }
});

test('a decision is found by its line in the note, before one that only shares the id', () => {
  /** @param {string} note @param {string} id @param {ObsLine[]} by */
  const at = (note, id, by) =>
    like(thursday, { loc: { ...thursday.loc, note }, superseded_by: by.map((l) => l.loc) }, id);
  const joint = at('b.md', 'c'.repeat(12), []);
  const x = at('a.md', 'a'.repeat(12), [joint]);
  const y = at('a.md', 'b'.repeat(12), []);
  const all = [x, y, at('b.md', 'b'.repeat(12), [joint]), joint];
  const loaded = { ...data, lines: all, decisions: decisionsOf(all) };
  loaded.findNotes = (_, note) => [{ vault: VAULT, note }];
  const seen = show({ ...NOTHING, vault: VAULT, note: 'a.md', decision: idOf(y) }, loaded);
  assert.deepEqual(seen.decision?.lines, [y]);
});

test('two lines that both replace one are both current', () => {
  const other = like(friday, {}, 'f'.repeat(12));
  const old = like(thursday, { superseded_by: [friday.loc, other.loc] });
  const all = [old, friday, other];
  const [forked] = decisionsOf(all);
  assert.ok(forked);
  assert.deepEqual(currentOf(forked, NOW, all), [friday, other]);
});

test('the inferred reason is unconfirmed, and is not a decision or part of this one', () => {
  assert.equal(supportOf(reason, NOW, lines, launchNotes, () => ''), 'unconfirmed');
  assert.ok(!data.decisions.some((d) => d.lines.includes(reason)));
});

const reviewCases = new URL('../../../examples/current-answer/review_cases.json', import.meta.url);
for (const c of JSON.parse(readFileSync(reviewCases, 'utf8'))) {
  test(`shared review: ${c.name}`, async () => {
    const answers = structuredClone(/** @type {any} */ (story.states['after']));
    const read = answers.reads[NOTE];
    const raw = c.raw.replaceAll('{id}', idOf(reason));
    const id = await lineId(raw.slice(2) + (c.badDigest ? ' changed' : ''));
    const review = like(friday, {
      category: 'endorsed',
      pointers: [{ type: 'endorses', target: c.target, line_id: idOf(reason), resolved: true }],
    }, id);
    if (c.extraTarget) review.pointers.push({
      type: 'endorses', target: c.extraTarget, line_id: idOf(reason), resolved: true,
    });
    read.lines.push(review);
    read.text = read.text.trimEnd() + '\n' + raw + '\n';
    const n = read.text.trimEnd().split('\n').length;
    review.loc.lines = [n, n];
    const memory = new Memory(answers, []);
    await memory.verifyReviews();
    const path = c.target.endsWith('.md') ? c.target : NOTE;
    const claim = like(reason, { loc: { ...reason.loc, note: path } });
    const support = supportOf(claim, NOW, memory.lines, [{ path, title: 'Harbor shipping' }],
      (line) => memory.raw.get(memory.key(line)));
    assert.equal(support, c.result === 'approved' ? 'confirmed' : 'unconfirmed');
  });
}

test('a review must carry the id of its own words', async () => {
  const answers = structuredClone(/** @type {any} */ (story.states['after']));
  const read = answers.reads[NOTE];
  const raw = `[endorsed] Accepted [[Launch#^${idOf(reason)}]]`;
  const id = await lineId(raw.replace('Accepted', 'Dismissed'));
  const review = like(friday, { category: 'endorsed' }, id);
  read.lines.push(review);
  read.text = read.text.trimEnd() + '\n- ' + raw + '\n';
  const n = read.text.trimEnd().split('\n').length;
  review.loc.lines = [n, n];
  const memory = new Memory(answers, []);
  await memory.verifyReviews();
  assert.equal(memory.raw.get(memory.key(review)), undefined);
});

test('only a person’s endorsement of that line in that note confirms an inference', () => {
  /** @param {ObsLine} by @param {string} target */
  const endorsement = (by, target) =>
    like(
      by,
      {
        category: 'endorsed',
        pointers: [{ type: 'endorses', target, line_id: idOf(reason), resolved: true }],
      },
      'e'.repeat(12),
    );
  /** @param {ObsLine} extra @param {string} [day] @param {string} [raw] */
  const support = (extra, day = NOW, raw = `- [endorsed] Accepted [[${extra.pointers[0]?.target}#^${idOf(reason)}]]`) =>
    supportOf(reason, day, [...lines, extra], launchNotes, () => raw);
  const copy = { ...reason, loc: { ...reason.loc, note: 'Launch.md' } };
  const reviews = [...lines, copy, endorsement(friday, 'Launch')];
  const notes = [...launchNotes, { path: copy.loc.note, title: 'Launch' }];
  const raw = () => `- [endorsed] Accepted [[Launch#^${idOf(reason)}]]`;
  assert.equal(supportOf(reason, NOW, reviews, notes, raw), 'unconfirmed');
  assert.equal(supportOf(copy, NOW, reviews, notes, raw), 'confirmed');
  for (const raw of [
    '', '- [endorsed] Dismissed [[Launch#^abc]]', '- [endorsed] Dismissed earlier',
    '- [endorsed] Dis',
    `- [endorsed] @effective:2026-10-01(unsourced - owner fiat, review) Dismissed [[Launch#^${idOf(reason)}]]`,
    `- [endorsed] Dis(by:alice 2026-10-02)missed [[Launch#^${idOf(reason)}]]`,
    `- [endorsed] Accepted [[Other#^${idOf(reason)}]]`,
    `- [endorsed] (unsourced - owner fiat, see code://demo/src/foo(old).rs@0123456789abcdef) Dismissed [[Launch#^${idOf(reason)}]]`,
    `- [endorsed] src:[[Minutes]] @effective[2026-10-01, 2027-01-01) Dismissed [[Launch#^${idOf(reason)}]] #stated`,
    `- [endorsed] (unsourced - owner fiat, see [[Notes (old)]]) Dismissed [[Launch#^${idOf(reason)}]]`,
  ]) {
    assert.equal(support(endorsement(friday, 'Launch'), NOW, raw), 'unconfirmed');
  }
  assert.equal(support(endorsement(friday, 'Launch')), 'confirmed');
  assert.equal(support(endorsement(friday, NOTE)), 'confirmed');
  assert.equal(support(endorsement(reason, 'Launch')), 'unconfirmed');
  assert.equal(support(endorsement(friday, 'Another note')), 'unconfirmed');
  const ended = like(endorsement(friday, 'Launch'), {
    valid: { from: '2026-12-14', to: '2026-12-16' },
  });
  assert.equal(support(ended, '2026-12-15'), 'confirmed');
  assert.equal(support(ended), 'unconfirmed');
  // Thursday's own endorsement was replaced with it.
  assert.equal(support(endorsement(thursday, 'Launch')), 'unconfirmed');
  const late = like(endorsement(friday, 'Launch'), { valid: { from: '2026-12-20' } });
  assert.equal(support(late, '2026-12-19'), 'unconfirmed');
  assert.equal(support(late, '2026-12-20'), 'confirmed');
});

/** @type {Selection} */
const atDecision = { ...NOTHING, vault: VAULT, note: NOTE, decision: decision.id };
/** @param {ObsLine} line @param {string | null} d */
const choose = (line, d) =>
  /** @type {const} */ ({ type: 'line', vault: VAULT, note: NOTE, line: idOf(line), decision: d });
const atFriday = step(atDecision, choose(friday, decision.id));
const RELEASE_CHECK = 'sources/release-check.md';
const atSource = step(atFriday, { type: 'source', source: RELEASE_CHECK });

test('down to a source and back up again visits every level once', () => {
  assert.equal(levelOf(atSource), 'source');
  assert.deepEqual(focusFor(atFriday, atSource), { to: 'panel', when: 'covering' });

  assert.deepEqual(step(atSource, { type: 'up' }), atFriday);
  assert.deepEqual(focusFor(atSource, atFriday), {
    to: 'item',
    level: 'source',
    id: RELEASE_CHECK,
    vault: VAULT,
    note: NOTE,
  });
  assert.deepEqual(step(atFriday, { type: 'up' }), atDecision);
  assert.deepEqual(focusFor(atFriday, atDecision), {
    to: 'item',
    level: 'line',
    id: idOf(friday),
    vault: VAULT,
    note: NOTE,
  });
  const top = step(atDecision, { type: 'up' });
  assert.equal(levelOf(top), 'overview');
  assert.deepEqual(focusFor(atDecision, top), {
    to: 'item',
    level: 'decision',
    id: decision.id,
    vault: VAULT,
    note: NOTE,
  });
  // One step from the deepest level to the overview focuses the same decision.
  assert.deepEqual(step(atSource, { type: 'overview' }), top);
  assert.deepEqual(focusFor(atSource, top), {
    to: 'item',
    level: 'decision',
    id: decision.id,
    vault: VAULT,
    note: NOTE,
  });
});

test('another line chosen while a source is open is a move across, not up', () => {
  const across = step(atSource, choose(thursday, decision.id));
  assert.deepEqual(focusFor(atSource, across), { to: 'panel', when: 'covering' });
});

test('choosing the line again while its source is open is not the way back', () => {
  assert.deepEqual(focusFor(atSource, atFriday, 'line'), { to: 'panel', when: 'covering' });
  assert.equal(focusFor(atSource, atFriday, 'up').to, 'item');
});

test('two decisions in two notes made one: the order the notes load in does not matter', () => {
  const b = like(thursday, { loc: { ...thursday.loc, note: 'a.md' } }, 'b'.repeat(12));
  const one = decisionsOf([thursday, b, friday]);
  const two = decisionsOf([b, friday, thursday]);
  assert.deepEqual(one, two);
  assert.equal(one[0]?.id, 'b'.repeat(12));
});

test('the lines and the decisions may come from separate copies of an answer', () => {
  const copy = { ...data, decisions: decisionsOf(structuredClone(lines)) };
  assert.equal(show({ ...atFriday, decision: null }, copy).selection.decision, decision.id);
});

test('a line kept until the index catches up joins its decision', () => {
  const old = like(before.thursday, { superseded_by: [friday.loc] });
  const all = [old, before.reason, friday];
  const [d] = decisionsOf(all);
  assert.ok(d);
  assert.deepEqual(currentOf(d, NOW, all), [friday]);
});

test('after a correction the new line is chosen and its heading takes focus', () => {
  const at = step(atDecision, choose(thursday, decision.id));
  const action = /** @type {const} */ ({
    type: 'corrected',
    line: idOf(friday),
    decision: decision.id,
  });
  assert.deepEqual(step(at, action), atFriday);
  assert.deepEqual(focusFor(at, atFriday, action.type), { to: 'panel', when: 'always' });
});

test('the unconfirmed reason beside a decision returns to that decision', () => {
  const beside = step(atDecision, choose(reason, null));
  assert.equal(show(beside, data).selection.decision, decision.id);
  assert.deepEqual(step(beside, { type: 'up' }), atDecision);
});

test('changing the day keeps the selection and leaves focus on the day', () => {
  const dated = step(atDecision, { type: 'asOf', asOf: '2026-12-15' });
  assert.equal(dated.decision, decision.id);
  assert.deepEqual(focusFor(atDecision, dated), { to: 'stay' });
});

test('an address with only a note opens on its one decision', () => {
  const seen = show(readSelection(new URLSearchParams(`note=${NOTE}`)), data);
  assert.deepEqual(seen.selection, atDecision);
  assert.equal(seen.missing, false);
});

test('choosing what is chosen leads into the panel; Back to the same place does not', () => {
  assert.deepEqual(focusFor(atDecision, atDecision, 'decision'), { to: 'panel', when: 'always' });
  assert.deepEqual(focusFor(atDecision, atDecision), { to: 'stay' });
});

test('a source the line does not cite is not shown; one it cites is', () => {
  assert.deepEqual(show(atSource, data).selection, atSource);
  const wrong = { ...atFriday, source: 'sources/launch-plan.md' };
  assert.deepEqual(show(wrong, data).selection, atFriday);
  // A citation can name its source by path.
  const byPath = like(friday, { sources: [{ target: RELEASE_CHECK, resolved: true }] });
  const all = [thursday, byPath];
  const named = { ...data, lines: all, decisions: decisionsOf(all) };
  assert.deepEqual(show(atSource, named).selection, atSource);
  // The pricing line's source is gone.
  const pricing = lines.find((l) => l.loc.note === 'business/pricing.md');
  assert.ok(pricing);
  const gone = show(
    {
      ...NOTHING,
      vault: VAULT,
      note: pricing.loc.note,
      line: idOf(pricing),
      source: 'sources/pricing-call.md',
    },
    data,
  );
  assert.deepEqual([gone.level, gone.missing], ['line', false]);
});

test('a name that is not here is said to be missing, and the level above is shown', () => {
  const line = show({ ...atDecision, line: '0'.repeat(12) }, data);
  assert.deepEqual([line.missing, line.selection], [true, atDecision]);
  // The line is shown, and the decision the address names is still said to be missing.
  const wrong = show({ ...atFriday, decision: '0'.repeat(12) }, data);
  assert.deepEqual([wrong.missing, wrong.selection], [true, atFriday]);
  const note = show({ ...atDecision, note: 'gone.md' }, data);
  assert.deepEqual([note.missing, note.level], [true, 'overview']);
  // Friday's line does not exist without the correction.
  assert.equal(show(atFriday, before.data).missing, true);
});

test('a vault the person cannot read is not kept, nor its folder', () => {
  const params = new URLSearchParams('vault=team%2Fprivate&folder=plans');
  const seen = show(readSelection(params), data);
  assert.deepEqual([seen.missing, seen.selection], [true, NOTHING]);
  const dated = step(seen.selection, { type: 'asOf', asOf: '2026-12-15' });
  assert.equal(selectionSearch(dated, params, seen.selection.vault), '?as_of=2026-12-15');
  // One that is empty is.
  const empty = { ...data, vaults: [VAULT, 'org'] };
  assert.equal(show({ ...NOTHING, vault: 'org' }, empty).selection.vault, 'org');
});

test('a path in two vaults, in an address without one, is asked about', () => {
  const both = ['org', VAULT].map((vault) => ({ vault, note: NOTE }));
  for (const found of [both, both.toReversed()]) {
    const all = { ...data, vaults: [VAULT, 'org'], findNotes: () => found };
    const seen = show({ ...atDecision, vault: null }, all);
    assert.deepEqual([seen.level, seen.missing, seen.several], ['overview', false, found]);
  }
  assert.equal(show(atDecision, data).several, undefined);
  // A note still loaded from a vault that can no longer be read is not one of them.
  const kept = { ...data, findNotes: () => both };
  assert.deepEqual(show({ ...atDecision, vault: null }, kept).selection, atDecision);
  assert.equal(show({ ...atDecision, vault: null }, { ...kept, vaults: [] }).missing, true);
  // The answer keeps all of the address: the folder, the line and its source.
  const { vault: _, ...rest } = atSource;
  const params = new URLSearchParams({ folder: 'projects' });
  for (const [name, value] of Object.entries(rest)) if (value) params.set(name, value);
  const answered = new URLSearchParams(searchInVault(VAULT, params));
  assert.equal(answered.get('folder'), 'projects');
  assert.deepEqual(show(readSelection(answered), data).selection, atSource);
});

test('a decision opened from another note is not above by way of that note alone', () => {
  const alone = { ...NOTHING, vault: VAULT, note: NOTE };
  assert.deepEqual(focusFor(atFriday, alone), { to: 'panel', when: 'covering' });
  assert.equal(focusFor({ ...atFriday, decision: null }, alone).to, 'item');
  // Nor is the overview of another vault; that of every vault is.
  assert.deepEqual(focusFor(atDecision, { ...NOTHING, vault: 'org' }), { to: 'stay' });
  assert.equal(focusFor(atDecision, NOTHING).to, 'item');
});

test('an unknown decision is not taken for the only one in its note', () => {
  const seen = show({ ...atDecision, decision: '0'.repeat(12) }, data);
  assert.deepEqual([seen.missing, seen.level, seen.decision], [true, 'overview', null]);
});

test('a day refused with none before it is Now', () => {
  const params = new URLSearchParams(`note=${NOTE}&as_of=invalid`);
  const seen = show({ ...readSelection(params), asOf: null }, data);
  assert.equal(selectionSearch(seen.selection), selectionSearch(atDecision));
  assert.equal(standingOf(thursday, seen.selection.asOf ?? NOW, lines), 'replaced');
  assert.equal(standingOf(friday, seen.selection.asOf ?? NOW, lines), 'current');
});

test('the folder of an address without a vault stays with the vault it stands for', () => {
  const params = new URLSearchParams(`folder=projects&note=${NOTE}&live=1`);
  const seen = show(readSelection(params), data);
  const dated = step(seen.selection, { type: 'asOf', asOf: '2026-12-15' });
  /** @param {Selection} next */
  const folder = (next) =>
    new URLSearchParams(selectionSearch(next, params, seen.selection.vault)).get('folder');
  assert.equal(folder(dated), 'projects');
  assert.equal(folder(step(seen.selection, { type: 'overview' })), 'projects');
  // The same path in another vault is another vault.
  assert.equal(folder(step(seen.selection, { type: 'note', vault: 'org', note: NOTE })), null);
});

test('the address holds a selection and gives it back', () => {
  const full = { ...atSource, asOf: '2026-12-16' };
  assert.deepEqual(readSelection(new URLSearchParams(selectionSearch(full))), full);
  assert.equal(selectionSearch(NOTHING), '');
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

test('addresses without the new parameters read and write as the Atlas’s own code does', async () => {
  // ui/src/atlas/url.ts itself, without its import of the Inspector's link builder.
  const url = new URL('../../../ui/src/atlas/url.ts', import.meta.url);
  // Relative imports need an absolute address inside the data URL below.
  const code = stripTypeScriptTypes(readFileSync(url, 'utf8'))
    .replace(/^import .*'\.\.\/provenance';$/m, 'const inspectHref = () => "";')
    .replace("'./code/place'", JSON.stringify(new URL('./code/place.ts', url).href));
  const atlas = await import(`data:text/javascript,${encodeURIComponent(code)}`);
  for (const text of [
    '',
    'note=n.md',
    'note=n.md&line=abc',
    'vault=org&line=abc',
    'vault=&note=n.md&line=',
    'vault=org&folder=a&note=a%2Fb+c.md&line=abc&as_of=2026-01-02&live=1',
    'live=0&as_of=2026-01-02T03:04:05Z&vault=team%2Fx',
    'line=1&note=a.md&note=b.md&vault=org',
  ]) {
    const params = new URLSearchParams(text);
    const theirs = atlas.readAtlasLocation(params);
    const ours = readSelection(params);
    const { vault, note, line, asOf } = theirs;
    assert.deepEqual(ours, { vault, note, line, asOf, decision: null, source: null }, text);
    assert.equal(selectionSearch(ours, params), atlas.atlasSearch(theirs), text);
  }
});

test('captures of two days compare equal, and a changed word does not', () => {
  const text = JSON.stringify(story);
  const nextDay = JSON.parse(text.replaceAll(NOW, '2026-12-24'));
  assert.deepEqual(comparable(nextDay), comparable(story));
  const changed = JSON.parse(text.replaceAll('The launch is Friday', 'The launch is Monday'));
  assert.notDeepEqual(comparable(changed), comparable(story));
});
