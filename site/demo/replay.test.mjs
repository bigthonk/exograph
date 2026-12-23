import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

test('the offline script contains exactly the public replay and its control', () => {
  const fixture = new URL('../../demo/memory/replay-v1.json', import.meta.url);
  const script = new URL('replay.js', import.meta.url);
  assert.equal(readFileSync(script, 'utf8'), 'const replay = ' + readFileSync(fixture, 'utf8'));
});
