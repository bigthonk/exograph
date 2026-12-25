// The movie in a real browser, as part of `npm test`: check.mjs says what it checks. Vitest
// runs its tests in jsdom, which has no canvas and no encoder, so the check is a process of
// its own.

import { execFile } from 'node:child_process';
import { join } from 'node:path';

import { expect, it } from 'vitest';

it('makes, plays and cancels the movie in Chromium', { timeout: 120_000 }, async (test) => {
  const check = join(import.meta.dirname, 'check.mjs');
  const { code, said } = await new Promise((done) => {
    // Vitest's own settings would change what Vite serves.
    const { NODE_ENV: _mode, VITEST: _vitest, ...env } = process.env;
    execFile(process.execPath, [check], { env, timeout: 110_000 }, (error, out, err) =>
      done({ code: error ? error.code : 0, said: out + err }),
    );
  });
  // CI installs the browser. Elsewhere the check needs it, and the other tests do not.
  test.skip(code === 3 && !process.env.CI, said);
  expect(said).toContain('150 pictures of 320 by 180');
  expect(code).toBe(0);
});
