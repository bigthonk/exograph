import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { runInNewContext } from 'node:vm';

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8');
const registry = runInNewContext(read('registry.js') + '\nscenarios');

function checkAuthor(step, actor) {
  assert.equal(step.by.split(' · ')[0].toLowerCase(), actor.split(':')[1]);
}

test('launch replay follows the correction and preserves the inference', () => {
  const { events, expected } = runInNewContext(read('../demo/replay.js') + '\nreplay');
  const [plan, guess, correction] = registry.get('launch-reversal').steps;
  const event = id => events.find(row => row.id === id);
  const current = event(expected.handoff.current);
  checkAuthor(plan, event(current.supersedes).actor);
  checkAuthor(guess, event(expected.handoff.unconfirmed[0]).actor);
  checkAuthor(correction, current.actor);
  assert.equal(plan.evidence, event(current.supersedes).text);
  assert.equal(guess.evidence, event(expected.handoff.unconfirmed[0]).text);
  assert.equal(correction.evidence, current.text);
});

test('the inferred date conflicts with its cited calendar and launch review', () => {
  const { steps, sources } = JSON.parse(read('../../demo/scenario/larkspur.json'));
  const [claim, citation, review] = registry.get('disputed-inference').steps;
  const triage = steps.find(step => step.id === 's12');
  checkAuthor(claim, triage.as);
  const inferred = triage.append.observations.find(row => row.key === 'heron-launch-3');
  assert.equal(inferred.provenance, 'inferred');
  assert.equal(claim.evidence, inferred.text);
  assert.equal(citation.by, inferred.sources[0].title);
  assert.ok(sources.find(row => row.title === citation.by).body.includes('| ' + citation.evidence + ' |'));
  assert.ok(claim.evidence.includes('2027-02-03'));
  assert.ok(citation.evidence.includes('2027-06-02'));
  assert.ok(claim.detail.includes('four months earlier'));
  const meeting = steps.find(step => step.id === 's18');
  checkAuthor(review, meeting.as);
  const question = meeting.append.observations.find(row => row.key === 'review-question');
  assert.ok(question.text.endsWith(review.evidence.slice(1)));
});

test('the retry policy is replaced by a correction, independently of drift', () => {
  const [policy, drift, update] = registry.get('stale-decision').steps;
  const { decision, revisions, correction } = JSON.parse(read('../../demo/decision/expected.json'));
  const notes = read('../../demo/decision/root/vaults/org/retries.md');
  checkAuthor(policy, decision.author);
  checkAuthor(update, correction.author);
  assert.ok(notes.includes('[decision] ' + policy.evidence));
  assert.ok(decision.pinned_text.trim().endsWith('return 30'));
  assert.ok(policy.detail.includes('retry_delay, which returned 30'));
  const doubled = revisions.find(row => row.name === 'doubled');
  assert.ok(drift.by.startsWith(doubled.author));
  assert.ok(drift.by.endsWith(doubled.drift.decision));
  assert.ok(correction.pinned_text.includes(drift.evidence));
  const [replacement] = JSON.parse(read('../../demo/decision/correction.json')).observations;
  assert.equal(replacement.date, correction.from);
  const date = new Date(replacement.date).toLocaleDateString('en-GB', { dateStyle: 'long', timeZone: 'UTC' });
  assert.ok(update.detail.includes(date));
  assert.equal(replacement.category, 'supersedes');
  assert.ok(replacement.text.startsWith(update.evidence + ' [[Webhook retries#^' + decision.line_id + ']]'));
});
