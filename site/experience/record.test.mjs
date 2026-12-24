// Does the page quote its public sources word for word? record.json keeps the excerpts, and
// the ones from commits are compared with this repository's history where it is at hand.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const html = readFileSync(new URL('index.html', import.meta.url), 'utf8');
const record = JSON.parse(readFileSync(new URL('record.json', import.meta.url)));
const fold = text => text.split(/\s+/).join(' ').trim();
const words = markup => fold(markup.replace(/<\/p>/g, ' ').replace(/<[^>]*>/g, ''));

test('the page quotes the record word for word and marks each cut', () => {
  const quoted = [...html.matchAll(/<blockquote cite="([^"]*)">(.*?)<\/blockquote>/gs)];
  assert.equal(quoted.length, record.quotations.length);
  for (const [n, { step, source, text }] of record.quotations.entries()) {
    const [, cite, markup] = quoted[n];
    assert.equal(cite, record.repository + source);
    assert.ok(record.sources[step].includes(source), `#${step} links to its quotation's source`);
    const shown = words(markup);
    if (shown.endsWith(' …')) assert.ok(text.startsWith(shown.slice(0, -2)), shown);
    else assert.equal(shown, text);
  }
});

test('the page lists rounds 36 to 48, and the record says that none had a blocker', () => {
  const listed = [...html.matchAll(/<li><a href="([^"]*)">Round (\d+) ↗<\/a><\/li>/g)];
  assert.deepEqual(listed.map(([, href, round]) => [Number(round), href]),
    record.rounds.map(({ round, source }) => [round, record.repository + source]));
  assert.deepEqual(record.rounds.map(row => row.round), Array.from({ length: 13 }, (_, n) => 36 + n));
  for (const { round, says } of record.rounds) {
    assert.match(says, /which found no blocker$|the first without a blocker$|^Round 48 \(no blocker;/, `${round}`);
  }
});

// The descriptions of pull requests are in no commit, so those excerpts are not compared.
test('the excerpts from commits are what the history has', t => {
  const git = (...args) => spawnSync('git', args, {
    cwd: fileURLToPath(new URL('.', import.meta.url)), encoding: 'utf8',
  });
  const show = (...args) => {
    const { status, stdout, stderr } = git('show', ...args);
    assert.equal(status, 0, stderr);
    return stdout;
  };
  const pinned = [...record.quotations, ...record.rounds].filter(row => !row.source.startsWith('pull/'));
  assert.equal(pinned.length, 2 + 12);
  // With the whole history at hand, a commit that is missing is a mistake in the record.
  if (git('rev-parse', '--is-shallow-repository').stdout?.trim() !== 'false') {
    return t.skip('this copy of the repository does not have the whole history');
  }
  for (const { source, text, says } of pinned) {
    if (says) {
      assert.ok(fold(show('-s', '--format=%B', source.split('/')[1])).includes(says), says);
      continue;
    }
    const [, commit, file, first, last] = source.match(/^blob\/(\w+)\/(.+)\?plain=1#L(\d+)-L(\d+)$/);
    const lines = show(`${commit}:${file}`).split('\n').slice(first - 1, last);
    assert.equal(fold(lines.join(' ')), text);
  }
});
