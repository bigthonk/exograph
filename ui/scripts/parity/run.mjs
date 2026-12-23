// Runs a program to its end, or to its time limit with everything it started.

import { spawnSync } from 'node:child_process';

/**
 * Like `spawnSync`, but a program that is stopped at its time limit takes the programs it
 * started with it: it runs in a process group of its own, which is ended after it.
 * @param {string} program @param {string[]} args
 * @param {import('node:child_process').SpawnSyncOptions} options
 */
export function runGroup(program, args, options) {
  const own = { ...options, detached: true };
  const done = spawnSync(program, args, { ...own, encoding: 'utf8', maxBuffer: 1 << 28 });
  if (done.pid > 0 && done.signal !== null) {
    try {
      process.kill(-done.pid, 'SIGKILL');
    } catch {
      // Nothing of it is left.
    }
  }
  return done;
}
